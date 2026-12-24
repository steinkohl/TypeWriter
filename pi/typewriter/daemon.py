"""typewriterd - the brain on the Raspberry Pi.

Owns the serial link to the Mega and offers the typewriter as a network
printer: every TCP connection on port 9100 (raw / AppSocket / "JetDirect")
is one plain-text print job. CUPS, ``nc`` and ``typewriter-print`` can all
talk to that.

While no job is running, the Mega passes the physical keyboard through to
the typewriter. During a job the keyboard is locked; pressing the Code key
cancels the job.

Code + Q stops everything: the running job, all queued ones and the
conversation. After that it is an ordinary typewriter again.

Sheets are put in by hand. When one is full, typewriterd waits until Code + N
says that a new one is in place.

With ``--chat`` the typewriter can also talk (see chat.py): Code + A starts a
conversation with a grumpy character in German, Code + S one in English, and
Code + F opens the question desk (in English), which knows the projects. Then every line typed on the keyboard is
answered by a local LLM.
"""

from __future__ import annotations

import argparse
import logging
import os
import queue
import socketserver
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import keymap
from .link import Link, LinkError
from .text import decode, prepare
from . import chat, knowledge

log = logging.getLogger("typewriterd")

MAX_JOB_BYTES = 1 << 20
PERSONA_FILE = "/etc/typewriter/persona.txt"  # used instead of the built-in one if it exists

# Together with Code; these have no function on the KX-R191 (manual, 4-1).
CHAT_KEYS: dict[keymap.Key, str] = {keymap.BASE["a"]: "de", keymap.BASE["s"]: "en",
                                    keymap.BASE["f"]: "desk"}  # chat.MODES
QUIT_KEY: keymap.Key = keymap.BASE["q"]
SHEET_KEY: keymap.Key = keymap.BASE["n"]


@dataclass
class Config:
    device: str = "auto"
    host: str = "0.0.0.0"
    port: int = 9100
    width: int = 70
    # The typewriter buffers keys. Typed too fast (above all during a long
    # carriage return) it catches up at full speed, and its stepper motor can
    # lose steps: wrong characters until it is switched off and on again.
    key_gap_ms: int = 110
    return_gap_ms: int = 400
    return_gap_per_col_ms: int = 12
    hold_scans: int = 2
    leading_newline: bool = True
    page_lines: int = 60  # then wait for a new sheet (A4: 60); 0 = never
    simulate: bool = False
    # Morse code on the caps lock LED ("" = silent)
    morse_unit_ms: int = 120
    morse_on_connect: str = "HI"
    morse_on_done: str = ""
    morse_on_cancel: str = "SOS"
    morse_on_error: str = ""
    # conversation mode (local LLM via Ollama)
    chat: bool = False
    chat_start_on: bool = False
    chat_url: str = "http://localhost:11434"
    chat_model: str = "gemma4:e2b-it-qat"
    chat_persona: str = ""  # file with the persona, "" = PERSONA_FILE or built-in
    chat_indent: int = 4
    chat_history: int = 10
    chat_temperature: float = 0.8  # higher = wilder answers
    chat_rants: float = 0.1  # chance of an outburst, four times that on sore points
    chat_threads: int = 0  # 0 = all cores but one
    chat_ctx: int = 4096
    chat_knowledge: str = knowledge.DEFAULT_DIR  # folder with text files, "" = none
    chat_wiggle: int = 4  # carriage steps back and forth while thinking, 0 = still


@dataclass
class ChatTurn:
    """A queued conversation step: a typed line, or the start of a conversation."""

    kind: str  # "line" or "start"
    text: str = ""  # the line, or the language ("de", "en")


class JobCancelled(Exception):
    pass


def persona_path(config: Config) -> str:
    """The persona file in use, "" = the built-in persona."""
    return config.chat_persona or (PERSONA_FILE if os.path.exists(PERSONA_FILE) else "")


def load_persona(config: Config) -> str:
    path = persona_path(config)
    if not path:
        return chat.default_persona()
    with open(path, encoding="utf-8") as f:
        return f.read()


def load_english_persona(german: str | Path) -> str | None:
    """persona-en.txt next to a persona.txt of your own; None = the built-in one."""
    path = Path(german)
    path = path.with_name(path.stem + "-en" + path.suffix)
    return path.read_text("utf-8") if str(german) and path.is_file() else None


def make_conversation(config: Config, llm=None) -> chat.Conversation:
    if llm is None:
        options = {"num_ctx": config.chat_ctx, "temperature": config.chat_temperature}
        if config.chat_threads:
            options["num_thread"] = config.chat_threads
        llm = chat.OllamaClient(config.chat_url, config.chat_model, options)
    return chat.Conversation(
        llm, load_persona(config), config.chat_history,
        knowledge.Knowledge(config.chat_knowledge) if config.chat_knowledge else None,
        rants=config.chat_rants,
        persona_en=load_english_persona(persona_path(config) or PERSONA_FILE))


class Typewriter:
    """Types print jobs, one after the other."""

    def __init__(self, config: Config, port=None, llm=None):
        self.config = config
        self._port = port  # injected fake port (tests / --simulate)
        self._link: Link | None = None
        # jobs with the number of times Code + Q had been pressed before them
        self._jobs: queue.Queue[tuple[int, str | ChatTurn]] = queue.Queue()
        self._quits = 0
        self._job_quits = 0  # that number for the job being typed
        self._cancel = threading.Event()
        self._code_held = False
        # the sheet: Code + N starts a new one
        self._line = 0  # lines used, by the Pi or on the keyboard
        self._column = 0
        self._paper_asked = False  # the request for a new sheet is already typed
        self._awaiting_paper = False
        self._sheet_in = threading.Event()
        self._printing = False
        self._model_loaded = False  # chat: model in memory (loaded at start)
        self._model_lock = threading.Lock()
        self._stop = threading.Event()
        self.chatting = False
        self._conversation: chat.Conversation | None = None
        self._decoder: chat.KeyDecoder | None = None
        if config.chat:
            self._conversation = make_conversation(config, llm)
            self._decoder = chat.KeyDecoder(
                self._on_chat_line, lambda: self._link.caps_lock if self._link else None
            )
            if config.chat_start_on:
                self._start_chat("de")

    # -- public ------------------------------------------------------------
    def submit(self, data: bytes) -> None:
        text = prepare(decode(data), self.config.width)
        if not text:
            log.info("empty job ignored")
            return
        log.info("job queued: %d characters", len(text))
        self._put(text)

    def quit(self) -> None:
        """Code + Q: stop typing, drop everything queued, end the conversation."""
        log.info("Code + Q: everything stopped")
        self._quits += 1  # whatever was queued before this is void
        self.chatting = False
        if self._decoder:
            self._decoder.reset()
            self._conversation.reset()

    def _put(self, job: str | ChatTurn) -> None:
        self._jobs.put((self._quits, job))

    def _cancelled(self) -> bool:
        return self._cancel.is_set() or self._job_quits != self._quits

    def stop(self) -> None:
        self._stop.set()
        self._cancel.set()

    def wait_idle(self) -> None:
        self._jobs.join()

    def run(self) -> None:
        """Worker loop: keep the link up and type queued jobs."""
        while not self._stop.is_set():
            try:
                self._job_quits, text = self._jobs.get(timeout=0.5)
            except queue.Empty:
                self._ensure_link(quiet=True)
                continue
            try:
                if self._job_quits != self._quits:
                    log.info("queued job dropped")
                elif isinstance(text, ChatTurn):
                    self._chat_turn(text)
                else:
                    self._print(text)
            except JobCancelled:
                log.warning("job cancelled from the keyboard")
                self.morse(self.config.morse_on_cancel)
            except LinkError as exc:
                log.error("job aborted: %s", exc)
                if not self.morse(self.config.morse_on_error):
                    self._drop_link()  # link itself is broken, reconnect
            finally:
                self._jobs.task_done()
        self._drop_link()

    # -- link handling -----------------------------------------------------
    def _ensure_link(self, quiet: bool = False) -> Link | None:
        if self._link:
            return self._link
        try:
            if self._port is not None:
                link = Link(self._port, self._on_key)
                if not link.wait_hello(5):
                    raise LinkError("no greeting from firmware")
            else:
                link = Link.open(self.config.device, self._on_key)
            link.set_hold_scans(self.config.hold_scans)
            link.set_passthrough(True)
        except Exception as exc:
            if not quiet:
                log.error("cannot reach the Mega: %s", exc)
            else:
                log.debug("cannot reach the Mega: %s", exc)
                self._stop.wait(3)
            return None
        log.info("connected to the Mega")
        try:
            if link.query_status().get("minimal") == "1":
                log.warning("the MINIMAL firmware is on the Mega: no keyboard passthrough, "
                            "no conversation mode. Flash the full one: "
                            "cd firmware && pio run -t upload")
        except LinkError:
            pass
        self._link = link
        self.morse(self.config.morse_on_connect)
        return link

    def _drop_link(self) -> None:
        if self._link:
            self._link.close()
            self._link = None

    def morse(self, text: str) -> bool:
        """Blink text on the caps lock LED; True if the Mega answered."""
        if not self._link:
            return False
        try:
            if text:
                self._link.morse(text, self.config.morse_unit_ms)
            else:
                self._link.query_status()
            return True
        except LinkError as exc:
            log.debug("morse failed: %s", exc)
            return False

    def _on_key(self, down: bool, key: keymap.Key) -> None:
        log.debug("key %s %s", "down" if down else "up", key)
        if down and key == keymap.CODE and self._printing:
            self._cancel.set()
        if key == keymap.CODE:
            self._code_held = down
        if down and key == QUIT_KEY and self._code_held:
            self.quit()
            return
        if down and key == SHEET_KEY and self._code_held:
            log.info("Code + N: new sheet")
            self._line, self._paper_asked = 0, False
            self._sheet_in.set()
            return
        if down and key == keymap.RETURN and not self._printing:
            self._line += 1  # typed by hand
        dec = self._decoder
        if dec is None:
            return
        if down and key in CHAT_KEYS and self._code_held:
            self._start_chat(CHAT_KEYS[key])
        elif self.chatting and not self._printing and not self._awaiting_paper:
            dec.key(down, key)
        elif key in (keymap.SHIFT, keymap.CODE):
            dec.key(down, key)  # keep track of the modifiers anyway

    # -- conversation ------------------------------------------------------
    def _start_chat(self, mode: str) -> None:
        """A new conversation, also in the middle of another one."""
        self.chatting = True
        log.info("conversation started (%s)", mode)
        self._decoder.reset()
        if self._awaiting_paper:
            self._cancel.set()  # the rest of the old answer
        self._put(ChatTurn("start", mode))

    def _on_chat_line(self, line: str) -> None:
        if line.strip():
            log.info("typed: %s", line)
            self._put(ChatTurn("line", line))

    def ensure_model(self) -> None:
        """Load the model into memory (minutes on a Pi). Called at start in
        the background and by the first conversation; the second caller waits
        for the first."""
        with self._model_lock:
            if self._model_loaded:
                return
            log.info("loading language model %s", self.config.chat_model)
            started = time.monotonic()
            self._conversation.warm_up()
            self._model_loaded = True
            log.info("language model loaded after %.0f s", time.monotonic() - started)

    def _read_instructions(self) -> None:
        """While the greeting is typed, the model reads the instructions for
        this kind of conversation, so the first answer comes sooner."""
        def read():
            try:
                self._conversation.warm_up()
            except (OSError, RuntimeError, ValueError) as exc:
                log.debug("warm-up failed: %s", exc)
        if self._model_loaded:
            threading.Thread(target=read, name="llm-warm-up", daemon=True).start()

    def _wait_for_model(self) -> None:
        """The first question comes while the model is still loading: type a line,
        then move the carriage until it is ready."""
        def load():
            self.ensure_model()
            yield from ()
        self._type_stream(load(), before=LOADING_TEXT[self._conversation.language],
                          after="\n")

    def _chat_turn(self, turn: ChatTurn) -> None:
        conv = self._conversation
        if turn.kind == "start":
            conv.reset(turn.text)
            self._read_instructions()
            self._type_stream(
                chat.printable_stream([conv.greet()], self.config.width, self.config.chat_indent),
                before="\n", after="\n\n")
            return
        if not self._model_loaded:
            try:
                self._wait_for_model()
            except (OSError, RuntimeError, ValueError) as exc:
                log.error("language model did not load: %s", exc)
                self._type_stream(iter([NO_ANSWER_TEXT[conv.language]]), after="\n\n")
                return
        cfg = self.config
        try:
            pieces = chat.answer(conv, turn.text, cfg.width, cfg.chat_indent)
            self._type_stream(pieces, after="\n\n")
        except (OSError, RuntimeError, ValueError) as exc:  # LLM not reachable etc.
            log.error("no answer from the language model: %s", exc)
            self._type_stream(iter([" " * cfg.chat_indent + NO_ANSWER_TEXT[conv.language]]),
                              after="\n\n")

    def _type_stream(self, pieces, before: str = "", after: str = "") -> None:
        """Type text as it arrives (keyboard locked meanwhile, Code cancels)."""
        link = self._ensure_link()
        if link is None:
            raise LinkError("typewriter not connected")
        cfg = self.config
        self._cancel.clear()
        self._printing = True
        link.set_passthrough(False)
        self._column = 0
        # The model is slow: read it in a thread, so the carriage can move
        # back and forth while there is nothing to type yet ("thinking").
        texts: queue.Queue = queue.Queue()
        done = object()
        stopped = threading.Event()

        def produce():
            try:
                for text in _chain([before], pieces, [after]):
                    if stopped.is_set():
                        break
                    texts.put(text)
                if hasattr(pieces, "close"):
                    pieces.close()  # cancelled: the model must not go on talking
            except Exception as exc:
                texts.put(exc)
            texts.put(done)

        threading.Thread(target=produce, name="llm-stream", daemon=True).start()
        wiggle = _Wiggle(link, cfg.chat_wiggle, cfg.key_gap_ms)
        idle_since = time.monotonic()
        try:
            while True:
                if self._cancelled():
                    wiggle.home()
                    link.cancel()
                    raise JobCancelled()
                try:
                    item = texts.get(timeout=0.2)
                except queue.Empty:
                    if time.monotonic() - idle_since > 0.8:
                        wiggle.step()
                    continue
                wiggle.home()
                if item is done:
                    break
                if isinstance(item, Exception):
                    raise item
                self._keep_together(item)
                self._type(link, keymap.taps_for_text(item))
                idle_since = time.monotonic()
        finally:
            stopped.set()
            self._printing = False
            try:
                link.set_passthrough(True)
            except LinkError:
                pass

    # -- typing, sheet by sheet --------------------------------------------
    def _type(self, link: Link, taps, own_pages: bool = False) -> None:
        cfg = self.config
        limit = 0 if own_pages else cfg.page_lines
        fed = False  # after \f: the next character needs a new sheet
        for tap in taps:
            if self._cancelled():
                link.cancel()
                raise JobCancelled()
            if tap.is_return and len(tap.keys) > 1:  # \f: this sheet is done
                self._line = max(self._line, cfg.page_lines)
                fed = True
                if not self._column:
                    continue
                tap = keymap.Tap((keymap.RETURN,), is_return=True)  # no paper feed
            elif cfg.page_lines and (fed or (limit and self._line >= limit)):
                if tap.is_return:
                    continue  # no blank lines at the end of a sheet
                self._new_sheet(link)
                fed = False
            if tap.is_return:
                gap = cfg.return_gap_ms + cfg.return_gap_per_col_ms * self._column
                self._column = 0
                self._line += 1
            else:
                gap = cfg.key_gap_ms
                self._column += 1
            link.tap(tap.keys, gap)

    def _keep_together(self, text: str) -> None:
        """A picture or short job that would fit on one sheet, but not on the
        rest of this one, starts on a new sheet."""
        lines, limit = text.count("\n"), self.config.page_lines
        if limit and 8 <= lines <= limit < self._line + lines:
            self._line = limit

    def _new_sheet(self, link: Link) -> None:
        """Wait until somebody has put in a new sheet by hand and pressed
        Code + N. The keyboard works meanwhile, to line up the paper."""
        cfg = self.config
        if not self._paper_asked:
            language = self._conversation.language if self.chatting else "de"
            for tap in keymap.taps_for_text(NEW_SHEET_TEXT[language] + "\n"):
                if self._cancelled():
                    link.cancel()
                    raise JobCancelled()
                link.tap(tap.keys, cfg.return_gap_ms + 70 * cfg.return_gap_per_col_ms
                         if tap.is_return else cfg.key_gap_ms)
        self._paper_asked = True
        self._sheet_in.clear()
        log.info("waiting for a new sheet of paper (Code + N)")
        self._awaiting_paper = True
        self._printing = False
        link.set_passthrough(True)
        try:
            while not self._sheet_in.is_set() or self._code_held:
                if self._cancelled():
                    raise JobCancelled()
                self._stop.wait(0.05)
        finally:
            self._awaiting_paper = False
        self._printing = True
        link.set_passthrough(False)
        self._line = self._column = 0
        self._paper_asked = False

    # -- printing ----------------------------------------------------------
    def _print(self, text: str) -> None:
        link = self._ensure_link()
        if link is None:
            raise LinkError("typewriter not connected, job dropped")
        cfg = self.config
        if cfg.leading_newline:
            text = "\n" + text
        taps = keymap.taps_for_text(text)
        log.info("printing: %d key presses", len(taps))
        self._cancel.clear()
        self._printing = True
        link.set_passthrough(False)
        started = time.monotonic()
        try:
            self._column = 0
            own_pages = "\x0c" in text  # a job with page feeds has its own page length
            if not own_pages:
                self._keep_together(text)
            self._type(link, taps, own_pages)
        finally:
            self._printing = False
            try:
                link.set_passthrough(True)
            except LinkError:
                pass
        log.info("job done in %.0f s", time.monotonic() - started)
        self.morse(cfg.morse_on_done)


LOADING_TEXT = {
    "de": "Moment, ich muss erst warm werden. Hol dir so lange einen Kaffee.",
    "en": "One moment, I must first warm up. Kindly fetch yourself a coffee.",
}
NEW_SHEET_TEXT = {
    "de": "(Blatt voll. Neues einlegen, dann Code + N.)",
    "en": "(Sheet full. Insert a new one, then press Code + N.)",
}
NO_ANSWER_TEXT = {
    "de": "(Kein Anschluss unter dieser Nummer: das Sprachmodell antwortet nicht.)",
    "en": "(No connection under this number: the language model does not answer.)",
}


class _Wiggle:
    """Moves the carriage a few steps right and back (space / cursor left)
    while the model is thinking, and back to where it started."""

    def __init__(self, link: Link, steps: int, gap_ms: int):
        self.link, self.steps, self.gap = link, steps, gap_ms
        self.offset = 0
        self.forward = True

    def step(self) -> None:
        if self.steps <= 0:
            return
        if self.forward:
            self.link.tap((keymap.SPACE,), self.gap)
            self.offset += 1
            self.forward = self.offset < self.steps
        else:
            self.link.tap((keymap.CURSOR_LEFT,), self.gap)
            self.offset -= 1
            self.forward = self.offset <= 0

    def home(self) -> None:
        while self.offset > 0:
            self.link.tap((keymap.CURSOR_LEFT,), self.gap)
            self.offset -= 1
        self.forward = True


def _chain(*parts):
    for part in parts:
        yield from part


class _JobHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        self.request.settimeout(30)
        chunks: list[bytes] = []
        size = 0
        try:
            while size <= MAX_JOB_BYTES:
                chunk = self.request.recv(65536)
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
        except OSError as exc:
            log.warning("receiving job from %s failed: %s", self.client_address[0], exc)
            return
        if size > MAX_JOB_BYTES:
            log.warning("job from %s too large, rejected", self.client_address[0])
            return
        log.info("job received from %s (%d bytes)", self.client_address[0], size)
        self.server.typewriter.submit(b"".join(chunks))  # type: ignore[attr-defined]


class JobServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address, typewriter: Typewriter):
        super().__init__(address, _JobHandler)
        self.typewriter = typewriter


def parse_args(argv=None) -> Config:
    d = Config()
    p = argparse.ArgumentParser(description="Panasonic KX-R191 typewriter print server")
    p.add_argument("--device", default=d.device, help="serial port of the Mega, or auto (%(default)s)")
    p.add_argument("--host", default=d.host, help="listen address (%(default)s)")
    p.add_argument("--port", type=int, default=d.port, help="listen port (%(default)s)")
    p.add_argument("--width", type=int, default=d.width, help="characters per line (%(default)s)")
    p.add_argument("--key-gap", type=int, default=d.key_gap_ms, metavar="MS",
                   help="pause after each character (%(default)s)")
    p.add_argument("--return-gap", type=int, default=d.return_gap_ms, metavar="MS",
                   help="pause after a carriage return (%(default)s)")
    p.add_argument("--return-gap-per-col", type=int, default=d.return_gap_per_col_ms, metavar="MS",
                   help="extra return pause per character of the line (%(default)s)")
    p.add_argument("--hold-scans", type=int, default=d.hold_scans,
                   help="typewriter scan cycles a key is held (%(default)s)")
    p.add_argument("--no-leading-newline", action="store_true",
                   help="do not start a job with a carriage return")
    p.add_argument("--page-lines", type=int, default=d.page_lines, metavar="LINES",
                   help="lines per sheet, then wait for a new one; 0 = never (%(default)s)")
    p.add_argument("--morse-unit", type=int, default=d.morse_unit_ms, metavar="MS",
                   help="length of a Morse dot on the caps lock LED (%(default)s)")
    for event, help_text in (("connect", "after connecting to the Mega"),
                             ("done", "after a finished job"),
                             ("cancel", "after a job was cancelled"),
                             ("error", "after a job failed, e.g. typewriter off")):
        attr = f"morse_on_{event}"
        p.add_argument(f"--morse-on-{event}", default=getattr(d, attr), metavar="TEXT",
                       help=f"Morse this on the LED {help_text} ('%(default)s', '' = off)")
    g = p.add_argument_group("conversation mode (local LLM)")
    g.add_argument("--chat", action="store_true",
                   help="Code + A starts a conversation in German, Code + S one in English, "
                        "Code + F the question desk, "
                        "Code + Q ends it")
    g.add_argument("--chat-start-on", action="store_true", help="start in conversation mode")
    g.add_argument("--chat-url", default=d.chat_url, help="Ollama server (%(default)s)")
    g.add_argument("--chat-model", default=d.chat_model, help="Ollama model (%(default)s)")
    g.add_argument("--chat-persona", default=d.chat_persona, metavar="FILE",
                   help=f"text file with the personality (default: {PERSONA_FILE} if it "
                        "exists, otherwise built-in)")
    g.add_argument("--chat-temperature", type=float, default=d.chat_temperature,
                   help="higher = wilder answers, lower = more predictable (%(default)s)")
    g.add_argument("--chat-indent", type=int, default=d.chat_indent,
                   help="indent of the typewriter's answers (%(default)s)")
    g.add_argument("--chat-history", type=int, default=d.chat_history,
                   help="messages the typewriter remembers (%(default)s)")
    g.add_argument("--chat-rants", type=float, default=d.chat_rants, metavar="CHANCE",
                   help="chance (0 to 1) that an answer becomes a long outburst; four times "
                        "that when capitalism, AI, subscriptions etc. come up (%(default)s)")
    g.add_argument("--chat-threads", type=int, default=d.chat_threads,
                   help="CPU cores the model may use (default: all but one)")
    g.add_argument("--chat-ctx", type=int, default=d.chat_ctx,
                   help="context window in tokens; more needs more RAM (%(default)s)")
    g.add_argument("--chat-knowledge", default=d.chat_knowledge, metavar="DIR",
                   help="folder with text files the typewriter knows about (%(default)s)")
    g.add_argument("--chat-wiggle", type=int, default=d.chat_wiggle, metavar="STEPS",
                   help="move the carriage this many steps back and forth while the "
                        "model is thinking, 0 = keep still (%(default)s)")
    p.add_argument("--simulate", action="store_true",
                   help="no hardware: print to the terminal instead")
    p.add_argument("-v", "--verbose", action="store_true")
    a = p.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if a.verbose else logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
    )
    return Config(
        device=a.device, host=a.host, port=a.port, width=a.width, key_gap_ms=a.key_gap,
        return_gap_ms=a.return_gap, return_gap_per_col_ms=a.return_gap_per_col,
        hold_scans=a.hold_scans, leading_newline=not a.no_leading_newline,
        page_lines=a.page_lines, simulate=a.simulate,
        morse_unit_ms=a.morse_unit, morse_on_connect=a.morse_on_connect,
        morse_on_done=a.morse_on_done, morse_on_cancel=a.morse_on_cancel,
        morse_on_error=a.morse_on_error,
        chat=a.chat or a.chat_start_on, chat_start_on=a.chat_start_on,
        chat_url=a.chat_url,
        chat_model=a.chat_model, chat_persona=a.chat_persona, chat_indent=a.chat_indent,
        chat_history=a.chat_history, chat_temperature=a.chat_temperature, chat_rants=a.chat_rants,
        chat_threads=a.chat_threads, chat_ctx=a.chat_ctx,
        chat_wiggle=a.chat_wiggle, chat_knowledge=a.chat_knowledge,
    )


def main(argv=None) -> None:
    config = parse_args(argv)
    port = None
    if config.simulate:
        from .sim import FakeMega

        port = FakeMega(echo=True)
    typewriter = Typewriter(config, port)
    if config.chat:
        def preload():
            # Ollama may still be starting (boot): keep trying for a while.
            # Nothing is typed before somebody starts a conversation.
            for attempt in range(60):
                try:
                    typewriter.ensure_model()
                    return
                except Exception as exc:
                    if attempt == 0:
                        log.warning("language model not ready yet (%s), retrying; is Ollama "
                                    "running and the model pulled?  ollama pull %s",
                                    exc, config.chat_model)
                    if typewriter._stop.wait(10):
                        return
            log.error("language model %s did not load", config.chat_model)
        threading.Thread(target=preload, name="llm-preload", daemon=True).start()
    server = JobServer((config.host, config.port), typewriter)
    threading.Thread(target=server.serve_forever, name="job-server", daemon=True).start()
    log.info("listening on %s:%d", config.host, config.port)
    try:
        typewriter.run()
    except KeyboardInterrupt:
        pass
    finally:
        typewriter.stop()
        server.shutdown()


if __name__ == "__main__":
    main()
