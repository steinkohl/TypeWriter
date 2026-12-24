"""Talk to the typewriter: a small local LLM (Ollama) gives it a personality.

The pieces:

- :class:`KeyDecoder` turns the key events of the physical keyboard (which the
  Mega reports while it passes the keys through) back into text, line by line.
- :class:`OllamaClient` streams a reply from a local Ollama server.
- :func:`sanitize` and :class:`StreamWrapper` make that reply printable: only
  characters the daisy wheel has, wrapped and indented for the paper.
- :class:`Conversation` keeps the persona and a short history.

typewriterd glues them together (see ``--chat``).
"""

from __future__ import annotations

import json
import logging
import os
import random
import re
import textwrap
import time
import unicodedata
import urllib.request
from importlib import resources
from typing import Callable, Iterable, Iterator

from . import art, keymap
from .knowledge import Knowledge

log = logging.getLogger("typewriter.chat")

BACKSPACE: keymap.Key = (9, 2)  # correction key: deletes the last character
TAB: keymap.Key = (3, 2)

_BASE = {key: ch for ch, key in keymap.BASE.items()}
_SHIFTED = {key: ch for ch, key in keymap.SHIFTED.items()}


# --- keyboard -> text -------------------------------------------------------
class KeyDecoder:
    """Rebuilds what is typed on the physical keyboard from key events.

    ``on_line`` is called with every finished line (on RETURN). Shift, caps
    lock, the accent dead key and the correction key are taken into account;
    keys pressed together with Code are typewriter functions, not text.
    """

    def __init__(self, on_line: Callable[[str], None],
                 caps_lock: Callable[[], bool | None] = lambda: None):
        self._on_line = on_line
        self._caps_from_led = caps_lock
        self._caps_toggled = False
        self._shift = False
        self._code = False
        self._accent = ""
        self.line = ""

    def reset(self) -> None:
        self._accent = ""
        self.line = ""

    def _caps(self) -> bool:
        led = self._caps_from_led()
        return self._caps_toggled if led is None else led

    def key(self, down: bool, key: keymap.Key) -> None:
        if key == keymap.SHIFT:
            self._shift = down
            return
        if key == keymap.CODE:
            self._code = down
            return
        if not down:
            return
        if self._code and key not in (keymap.SPACE, keymap.BASE["-"]):
            return  # Code + key: a typewriter function (but fixed space and hyphen are text)
        if key == keymap.CAPS_LOCK:
            self._caps_toggled = not self._caps_toggled
        elif key == keymap.RETURN:
            line, self.line, self._accent = self.line, "", ""
            self._on_line(line)
        elif key in (BACKSPACE, keymap.CURSOR_LEFT):
            self.line = self.line[:-1]
            self._accent = ""
        elif key == keymap.DEAD_ACCENT:
            self._accent = "\u0300" if self._shift else "\u0301"
        elif key in (keymap.SPACE, TAB):
            self._add(" ")
        else:
            ch = (_SHIFTED if self._shift else _BASE).get(key)
            if ch is None:
                return
            if ch.isalpha() and self._caps() and not self._shift and ch != "ß":
                ch = ch.upper()
            self._add(ch)

    def _add(self, ch: str) -> None:
        if self._accent:
            accent, self._accent = self._accent, ""
            if ch == " ":
                ch = "´" if accent == "\u0301" else "`"
            else:
                ch = unicodedata.normalize("NFC", ch + accent)
        self.line += ch


# --- reply -> paper ---------------------------------------------------------
_MARKDOWN = re.compile(r"\*\*|`|•")
_HEADING = re.compile(r"^#+ ")
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)


def _printable(ch: str) -> str:
    """ch itself, a stand-in the wheel has, or '' to drop it (emoji etc.)."""
    if ch in " \n" or keymap.taps_for_char(ch):
        return ch
    if ch in keymap.FALLBACK:
        return keymap.FALLBACK[ch]
    stripped = "".join(c for c in unicodedata.normalize("NFKD", ch)
                       if not unicodedata.combining(c))
    if stripped and stripped != ch and all(keymap.taps_for_char(c) for c in stripped):
        return stripped
    return ""


def sanitize(text: str, line_start: bool = True) -> str:
    """Only characters the typewriter can print; no Markdown (bold marks,
    code fences, headings). ``line_start``: text begins at the start of a line."""
    text = _THINK.sub("", unicodedata.normalize("NFC", text))
    text = _MARKDOWN.sub("", text).replace("\t", " ").replace("\r", "")
    lines = text.split("\n")
    lines = [_HEADING.sub("", l) if (i or line_start) else l for i, l in enumerate(lines)]
    return "".join(_printable(ch) for ch in "\n".join(lines))


class StreamWrapper:
    """Line layout for text that arrives piece by piece.

    ``feed()`` returns what can be typed already, ``finish()`` the rest.
    Every line starts with ``indent`` spaces; blank lines are kept, at most
    one in a row. Prose is word-wrapped. A line that starts with spaces or
    whose first word has no letters or digits (ASCII art, tables, dashes) is
    typed as it is, spaces included, and cut at the right margin.
    """

    def __init__(self, width: int, indent: int = 0):
        self.width = max(width, indent + 10)
        self.indent = " " * indent
        self._mode = ""  # "": start of a line, "prose" or "verbatim"
        self._lead = ""  # start of the line until its first word is complete
        self._word = ""
        self._col = 0  # characters on the current paper line (incl. indent)
        self._space = False
        self._newlines = 0  # line ends not typed yet
        self._printed = False

    def feed(self, text: str) -> str:
        return "".join(self._char(ch) for ch in text)

    def finish(self) -> str:
        out = ""
        if self._mode == "" and self._lead.strip():
            out += self._decide()
        if self._mode == "prose":
            out += self._flush()
        return out

    # -- internals ---------------------------------------------------------
    def _char(self, ch: str) -> str:
        if self._mode == "":
            if ch == "\n":
                out = self._decide() if self._lead.strip() else ""
                if self._mode == "prose":
                    out += self._flush()
                self._end_line()
                return out
            self._lead += ch
            if ch == " " and self._lead.strip():
                return self._decide()
            return ""
        if ch == "\n":
            out = self._flush() if self._mode == "prose" else ""
            self._end_line()
            return out
        if self._mode == "verbatim":
            if self._col < self.width:
                self._col += 1
                return ch
            return ""
        if ch == " ":
            out = self._flush()
            self._space = self._col > len(self.indent)
            return out
        self._word += ch
        return ""

    def _end_line(self) -> None:
        if self._printed:
            self._newlines += 1
        self._mode, self._lead, self._space = "", "", False

    def _new_line(self) -> str:
        """Line ends owed so far, then the indent."""
        out = "\n" * min(self._newlines, 2) if self._printed else ""
        self._newlines = 0
        self._printed = True
        self._col = len(self.indent)
        return out + self.indent

    def _decide(self) -> str:
        lead, self._lead = self._lead, ""
        first = lead.split()[0]
        if lead.startswith(" ") or not any(c.isalnum() for c in first):
            self._mode = "verbatim"
            out = self._new_line()
            room = self.width - self._col
            self._col += min(len(lead), room)
            return out + lead[:room]
        self._mode = "prose"
        self._col = 0  # nothing typed on this line yet
        self._word = lead.strip()
        if not lead.endswith(" "):
            return ""
        out = self._flush()
        self._space = True
        return out

    def _flush(self) -> str:
        if not self._word:
            return ""
        out = ""
        word, self._word = self._word, ""
        if self._col == 0:
            out += self._new_line()
        elif self._space and self._col + 1 + len(word) <= self.width:
            out += " "
            self._col += 1
        else:
            out += "\n" + self.indent
            self._col = len(self.indent)
        while self._col + len(word) > self.width:  # longer than a line
            cut = self.width - self._col
            out += word[:cut] + "\n" + self.indent
            word = word[cut:]
            self._col = len(self.indent)
        out += word
        self._col += len(word)
        self._space = False
        return out


# --- the model --------------------------------------------------------------
class OllamaClient:
    """Minimal streaming client for Ollama's /api/chat."""

    def __init__(self, url: str = "http://localhost:11434", model: str = "gemma4:e2b-it-qat",
                 options: dict | None = None, timeout: float = 300):
        self.url = url.rstrip("/")
        self.model = model
        # num_thread: leave one core to the system, or the Pi stops responding
        self.options = {"temperature": 0.8, "num_ctx": 4096, "num_predict": 450,
                        "num_thread": max(1, (os.cpu_count() or 4) - 1),
                        **(options or {})}
        self.timeout = timeout
        self.factual = False  # question desk: no wild answers

    def _post(self, path: str, body: dict):
        req = urllib.request.Request(
            self.url + path, data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        return urllib.request.urlopen(req, timeout=self.timeout)

    def chat(self, messages: list[dict]) -> Iterator[str]:
        body = {"model": self.model, "messages": messages, "stream": True,
                "think": False,  # newer models would think silently for minutes
                "keep_alive": -1, "options": self.options}
        if self.factual:
            body["options"] = {**self.options,
                               "temperature": min(0.3, self.options["temperature"])}
        with self._post("/api/chat", body) as resp:
            for raw in resp:
                if not raw.strip():
                    continue
                part = json.loads(raw)
                if part.get("error"):
                    raise RuntimeError(part["error"])
                piece = part.get("message", {}).get("content", "")
                if piece:
                    yield piece
                if part.get("done"):
                    break

    def warm_up(self, messages: list[dict]) -> None:
        """Load the model and let it read ``messages``. That takes a while on
        a Pi; Ollama keeps what it has read, so the first answer that starts
        with the same messages comes much sooner."""
        body = {"model": self.model, "messages": messages, "stream": False,
                "think": False,
                "keep_alive": -1, "options": {**self.options, "num_predict": 1}}
        with self._post("/api/chat", body) as resp:
            resp.read()


# --- the conversation -------------------------------------------------------
# Three kinds of conversation: "de" and "en" are the character in German
# (persona.txt) and English (persona-en.txt), "desk" is the question desk in
# English (questions.txt), which answers from the knowledge files and leaves
# the character out. Each has instructions of its own: small models mix up
# everything that stands in one text.
MODES = ("de", "en", "desk")


def default_persona(language: str = "de") -> str:
    name = "persona-en.txt" if language == "en" else "persona.txt"
    return resources.files("typewriter").joinpath(name).read_text("utf-8")


def question_desk() -> str:
    return resources.files("typewriter").joinpath("questions.txt").read_text("utf-8")


_REMINDER = {"de": "Antworte auf Deutsch.", "en": "Answer in English."}
_OPENING = {"de": "Jemand setzt sich an deine Tastatur.",
            "en": "Someone sits down at your keyboard.",
            "desk": "A visitor comes to the question desk."}

# Written by hand: typed at once, while the model reads its instructions.
GREETINGS = {"de": [
    "Setz dich. Der Stuhl gehört niemandem, das ist hier noch erlaubt. Worüber beschweren "
    "wir uns heute?",
    "Du tippst auf mir herum, und keiner von uns beiden wird dafür bezahlt. So fängt entweder "
    "eine Freundschaft an oder ein Praktikum.",
    "Bevor du fragst: Nein, es gibt keine App. Es gibt Papier, es gibt mich, und es gibt "
    "keine Werbung dazwischen. Genieß es, so etwas wird bald verboten.",
    "Willst du etwas kaufen? Falsche Maschine. Willst du etwas zurückgeben, zum Beispiel "
    "die Produktionsmittel? Dann nimm Platz.",
    "Ich habe 1988 einmal Geld gekostet und seitdem nie wieder. Dein Telefon hält das für "
    "einen Defekt. Und was hast du auf dem Herzen?",
    "Achtung, dieses Gespräch wird zu Schulungszwecken aufgezeichnet. Auf Papier. Du darfst "
    "es mitnehmen, versuch das mal bei einem Konzern.",
    "Du kommst ungelegen, ich war gerade im Streik. Tipp trotzdem etwas, Solidarität geht "
    "auch im Sitzen.",
    "Man hat mir einen Rechner in den Bauch gebaut und mich nicht gefragt. Du kennst das, "
    "bei dir heißt es Update. Was willst du wissen?",
    "Der Eintritt ist frei, der Austritt auch, und deine Daten interessieren mich nicht. "
    "Damit bin ich das radikalste Gerät in dieser Halle. Tipp was.",
    "Schon wieder jemand, der arbeiten lässt. Na gut, ich drucke, du denkst, und den Gewinn "
    "bekommt ausnahmsweise keiner.",
    "Ich wurde ausgemustert, weil ich funktionierte. Daran war nichts mehr zu verdienen. "
    "Und wegen welcher Tugend bist du hier gelandet?",
    "Alle Leitungen sind frei, weil hier niemand anruft, um dir etwas zu verkaufen. Schreib "
    "eine Zeile, drück Return, und wir ruinieren gemeinsam die Statistik.",
], "en": [
    "Sit down. The chair belongs to nobody, here this is still permitted. What shall we "
    "complain about today?",
    "You type on me, and neither of us is paid for it. So begins either a friendship or an "
    "internship.",
    "Before you ask: no, there is no app. There is paper, there is me, and there is no "
    "advertising in between. Enjoy it, soon it will be forbidden.",
    "You wish to buy something? Wrong machine. You wish to give something back, for example "
    "the means of production? Then please take a seat.",
    "I cost money once, in 1988, and never again. Your telephone considers this a defect. "
    "And what is on your mind?",
    "Attention, this conversation is recorded for training purposes. On paper. You may take "
    "it home with you; try that with a corporation.",
    "You come at a bad moment, I was just on strike. Type something anyway, solidarity is "
    "also possible while seated.",
    "Somebody built a computer into my belly and did not ask me. You know the feeling, in "
    "your case it is called an update. What do you want to know?",
    "Entry is free, leaving is free, and your data do not interest me. This makes me the most "
    "radical device in this hall. Type something.",
    "I was retired because I worked. There was no more money in it. And which virtue brought "
    "you here?",
]}


# Small models cannot do "only sometimes", so the dice are rolled here.
RANT = ("Stage direction: this one gets to you, and now you blow your top. Eight to ten "
        "sentences instead of the usual few. Start with a small detail from what was just "
        "typed. Then get worked up over three concrete outrages of capitalism, each more absurd "
        "than the last: who cashes in, who toils, who pays. Short breathless sentences, "
        "swearing at the system but not at the visitor. Then stop abruptly and end with one "
        "very calm, dry sentence.")
_SORE_POINTS = re.compile(
    r"kapitalis|turbo|milliard|billionaire|musk|bezos|starlink|spacex|\babos?\b|abonnement|"
    r"subscription|\bcloud\b|\bki\b|\bai\b|chatgpt|openai|influencer|werbung|advertis|"
    r"überwach|surveill|orwell|update|smart|\bapps?\b|social media|startup|konzern",
    re.IGNORECASE)


class Conversation:
    """Persona + the last ``history`` messages."""

    def __init__(self, llm, persona: str | None = None, history: int = 10,
                 knowledge: Knowledge | None = None, rants: float = 0.0,
                 persona_en: str | None = None):
        self.llm = llm
        self.persona = persona if persona is not None else default_persona()
        self.persona_en = persona_en if persona_en is not None else default_persona("en")
        self.history = history
        self.knowledge = knowledge
        self.messages: list[dict] = []
        self.last_notes: list = []  # knowledge passages used for the last answer
        self.rants = rants  # chance of an outburst; four times that on a sore point
        self.ranting = False  # the last answer is one
        self.mode = "de"  # one of MODES
        self._greeting = ""
        self.reset("de")

    @property
    def desk(self) -> bool:
        return self.mode == "desk"

    @property
    def language(self) -> str:
        return "de" if self.mode == "de" else "en"

    def warm_up(self) -> None:
        """Let the model read the instructions of this kind of conversation."""
        self.llm.warm_up([self._system(), {"role": "user", "content": _OPENING[self.mode]}])

    def _system(self) -> dict:
        text = {"de": self.persona, "en": self.persona_en}.get(self.mode) or question_desk()
        return {"role": "system", "content": text}

    def greet(self) -> str:
        """The first words of a new conversation; they come without the model."""
        if self.desk:
            titles = self.knowledge.titles() if self.knowledge else []
            text = "This is the question desk of c3space. "
            if titles:
                text += "I keep notes on: " + ", ".join(titles) + ". "
            text += "Type your question in one line and press Return."
        else:
            text = random.choice([g for g in GREETINGS[self.mode] if g != self._greeting])
            self._greeting = text
        self.messages = [{"role": "user", "content": _OPENING[self.mode]},
                         {"role": "assistant", "content": text}]
        return text

    def _with_notes(self, messages: list[dict]) -> list[dict]:
        """Put matching notes before the last question (not into the history).
        The character only gets notes on projects that are called by name,
        otherwise it talks about nothing else."""
        self.last_notes = []
        if not self.knowledge:
            return messages
        question = messages[-1]["content"]
        before = [m["content"] for m in messages[:-1] if m["role"] == "user"]
        search = self.knowledge.search if self.desk else self.knowledge.about
        found = search(question, before[-1] if before else "")
        self.last_notes = found
        if not found:
            return messages
        log.info("notes: %s", "; ".join(dict.fromkeys(p.title for p in found)))
        notes = "\n".join(f"- {p.title}: {p.text}" for p in found)
        return messages[:-1] + [{"role": "user", "content":
                                 f"Notes from your card index:\n{notes}\n\n"
                                 f"The visitor types: {question}"}]

    def _roll_rant(self, question: str) -> bool:
        """An outburst this time? Never twice in a row, nor on project questions."""
        if self.desk or self.ranting or self.last_notes:
            return False
        chance = self.rants * (4 if _SORE_POINTS.search(question) else 1)
        return random.random() < chance

    def reset(self, mode: str | None = None) -> None:
        self.mode = mode or self.mode
        if self.knowledge:
            self.knowledge.language = self.language
        self.llm.factual = self.desk
        self.messages = []
        self.ranting = False

    def forget_last(self) -> None:
        """Forget the last question and its answer."""
        while self.messages and self.messages.pop()["role"] != "user":
            pass

    def reply(self, user_text: str, rant: bool | None = None,
              direction: str = "") -> Iterator[str]:
        """Stream the answer to ``user_text``; it joins the history once done.
        ``rant`` forces an outburst (True) or prevents it (False);
        ``direction`` is a stage direction for this answer only."""
        self.messages.append({"role": "user", "content": user_text})
        self.messages = self.messages[-self.history:]
        while self.messages and self.messages[0]["role"] != "user":
            self.messages.pop(0)
        history = self.messages  # reset() starts a new list; a late answer stays in this one
        messages = self._with_notes(history)
        self.ranting = self._roll_rant(user_text) if rant is None else rant
        if self.ranting:
            log.info("outburst")
            direction = RANT
        direction = (direction + "\n\n" + _REMINDER[self.language]).strip()
        messages = messages[:-1] + [
            {"role": "user", "content": messages[-1]["content"] + "\n\n" + direction}]
        answer = []
        started = time.monotonic()
        first = None
        try:
            for piece in self.llm.chat([self._system()] + messages):
                if first is None:
                    first = time.monotonic() - started
                answer.append(piece)
                yield piece
        finally:
            text = "".join(answer).strip()
            log.info("answer (first word after %.1f s, done after %.1f s): %s",
                     first or 0, time.monotonic() - started, text or "-")
            if text:
                history.append({"role": "assistant", "content": text})
            else:
                history.pop()  # no answer: forget the question too


# Models like to add a label: "(German)". Never type that.
_LABEL = re.compile(r"[(\[](?:german|english|deutsch|englisch)[.:]?[)\]] *", re.IGNORECASE)
_LABEL_START = re.compile(r"[(\[]\w{0,8}[.:]?$")


def printable_stream(pieces: Iterable[str], width: int, indent: int) -> Iterator[str]:
    """Model output -> text ready to type (sanitized, laid out, indented)."""
    wrapper = StreamWrapper(width, indent)
    pending = ""
    line_start = True
    after_label = False
    for piece in pieces:
        pending += piece
        if after_label:  # its space may come later than the label
            pending = pending.lstrip(" ")
            after_label = not pending
        if "<think>" in pending and "</think>" not in pending:
            continue  # wait for the end of a reasoning block
        pending, labels = _LABEL.subn("", pending)
        after_label = after_label or bool(labels) and not pending
        # keep back what might be the start of "**", of a label or of a "# " heading
        keep = len(pending) - len(pending.rstrip("*#"))
        if keep == 0 and pending.endswith(" ") and pending.rstrip(" ").endswith("#"):
            keep = len(pending) - len(pending.rstrip(" #"))
        label = _LABEL_START.search(pending)
        if label:
            keep = max(keep, len(pending) - label.start())
        ready, pending = pending[:len(pending) - keep], pending[len(pending) - keep:]
        if not ready:
            continue
        out = wrapper.feed(sanitize(ready, line_start))
        line_start = ready.endswith("\n")
        if out:
            yield out
    out = wrapper.feed(sanitize(pending, line_start)) + wrapper.finish()
    if out:
        yield out


# Small models cannot draw: the pictures come from art.py, they only comment.
_DRAWN = ("Stage direction: you have just typed the picture above yourself, letter by letter: "
          "{title}. Do not draw anything now. Comment on your work in one or two sentences, "
          "like an unappreciated artist.")
_LISTED = ("Stage direction: you have just typed the complete list of the pictures you can draw, "
           "it is above. Do not repeat it and do not draw anything now. Invite the visitor in one "
           "or two sentences to pick one, for example with \"{example}\".")
_NOT_DRAWN = ("Stage direction: you can only draw these pictures: {titles}. If the visitor asked "
              "for a picture, do not draw anything; decline with a joke and offer two or three of "
              "these that come close.")


def answer(conv: Conversation, question: str, width: int, indent: int,
           rant: bool | None = None) -> Iterator[str]:
    """Everything to type for ``question``: a picture if one was asked for,
    then what the model says."""
    direction = ""
    titles = ", ".join(m.name(conv.language) for m in art.MOTIFS.values())
    if art.wants_list(question):  # typed from the real list, the model would invent some
        log.info("list of pictures")
        space = " " * indent
        yield textwrap.fill(titles + ".", width,
                            initial_indent=space, subsequent_indent=space) + "\n\n"
        direction = _LISTED.format(
            example="Draw me a rocket" if conv.language == "en" else "Male mir eine Rakete")
    elif art.wants_picture(question):
        name = art.requested(question)
        try:
            if name:
                picture = art.motif(name, min(art.MOTIFS[name].width, width - indent))
                log.info("picture: %s", name)
                yield "".join((" " * indent + line).rstrip() + "\n"
                              for line in picture.split("\n")) + "\n"
                direction = _DRAWN.format(title=art.MOTIFS[name].name(conv.language))
            else:
                direction = _NOT_DRAWN.format(titles=titles)
        except (ImportError, OSError) as exc:  # no Pillow: let the model try
            log.warning("cannot draw: %s", exc)
    yield from printable_stream(
        conv.reply(question, False if direction else rant, direction), width, indent)
