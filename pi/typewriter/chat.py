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
def default_persona() -> str:
    return resources.files("typewriter").joinpath("persona.txt").read_text("utf-8")


# The language is chosen with the key that starts the conversation. The model is
# reminded with every message, at the end: small models listen to that best.
GREETINGS = {
    lang: ("[Someone has just switched on the conversation mode and is now sitting at your "
           f"keyboard. Greet them in {name}, in two or three sentences: something odd and "
           "funny of your own that makes them want to type back. No welcome phrase.]")
    for lang, name in (("de", "German"), ("en", "English"))
}
_LANGUAGE = {
    "de": "[Answer in German, whatever language the message is in.]",
    "en": "[Answer in English, even if the message or the notes are in German.]",
}


# Small models cannot do "only sometimes", so the dice are rolled here.
RANT = ("[Stage direction: this one gets to you, and now you blow your top. Eight to ten "
        "sentences instead of the usual few. Start with a small detail from what was just "
        "typed, get worked up over three concrete outrages, each more absurd than the last, "
        "short breathless sentences, swearing at the system but not at the visitor. Then "
        "stop abruptly and end with one very calm, dry sentence.]")
_SORE_POINTS = re.compile(
    r"kapitalis|turbo|milliard|billionaire|musk|bezos|starlink|spacex|\babos?\b|abonnement|"
    r"subscription|\bcloud\b|\bki\b|\bai\b|chatgpt|openai|influencer|werbung|advertis|"
    r"überwach|surveill|orwell|update|smart|\bapps?\b|social media|startup|konzern",
    re.IGNORECASE)


class Conversation:
    """Persona + the last ``history`` messages."""

    def __init__(self, llm, persona: str | None = None, history: int = 10,
                 knowledge: Knowledge | None = None, rants: float = 0.0):
        self.llm = llm
        self.persona = persona if persona is not None else default_persona()
        self.history = history
        self.knowledge = knowledge
        self.messages: list[dict] = []
        self.last_notes: list = []  # knowledge passages used for the last answer
        self.rants = rants  # chance of an outburst; four times that on a sore point
        self.ranting = False  # the last answer is one
        self.language = "de"  # or "en"

    def warm_up(self) -> None:
        self.llm.warm_up([self._system(), {"role": "user", "content": GREETINGS["de"]}])

    def _system(self) -> dict:
        titles = self.knowledge.titles() if self.knowledge else []
        text = self.persona
        if titles:
            text += "\n\nYour card index has notes on: " + "; ".join(titles) + "."
        return {"role": "system", "content": text}

    def _with_notes(self, messages: list[dict]) -> list[dict]:
        """Put matching notes before the last question (not into the history)."""
        self.last_notes = []
        question = messages[-1]["content"]
        if not self.knowledge or question in GREETINGS.values():
            return messages
        before = [m["content"] for m in messages[:-1]
                  if m["role"] == "user" and m["content"] not in GREETINGS.values()]
        found = self.knowledge.search(question, before[-1] if before else "")
        self.last_notes = found
        if not found:
            return messages
        log.info("notes: %s", "; ".join(dict.fromkeys(p.title for p in found)))
        notes = "\n".join(f"- {p.title}: {p.text}" for p in found)
        return messages[:-1] + [{"role": "user", "content":
                                 f"[Notes from your card index:\n{notes}]\n\n{question}"}]

    def _roll_rant(self, question: str) -> bool:
        """An outburst this time? Never twice in a row, nor on project questions."""
        if self.ranting or self.last_notes or question in GREETINGS.values():
            return False
        chance = self.rants * (4 if _SORE_POINTS.search(question) else 1)
        return random.random() < chance

    def reset(self, language: str | None = None) -> None:
        self.language = language or self.language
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
        if user_text not in GREETINGS.values():
            direction = (direction + "\n" + _LANGUAGE[self.language]).strip()
        if direction:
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


def printable_stream(pieces: Iterable[str], width: int, indent: int) -> Iterator[str]:
    """Model output -> text ready to type (sanitized, laid out, indented)."""
    wrapper = StreamWrapper(width, indent)
    pending = ""
    line_start = True
    for piece in pieces:
        pending += piece
        if "<think>" in pending and "</think>" not in pending:
            continue  # wait for the end of a reasoning block
        # keep back what might be the start of "**" or of a "# " heading
        keep = len(pending) - len(pending.rstrip("*#"))
        if keep == 0 and pending.endswith(" ") and pending.rstrip(" ").endswith("#"):
            keep = len(pending) - len(pending.rstrip(" #"))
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
_DRAWN = ("[Stage direction: you have just typed the picture above yourself, letter by letter: "
          "{title}. Do not draw anything now. Comment on your work in one or two sentences, "
          "like an unappreciated artist.]")
_LISTED = ("[Stage direction: you have just typed the complete list of the pictures you can draw, "
           "it is above. Do not repeat it and do not draw anything now. Invite the visitor in one "
           "or two sentences to pick one, for example with \"{example}\".]")
_NOT_DRAWN = ("[Stage direction: you can only draw these pictures: {titles}. If the visitor asked "
              "for a picture, do not draw anything; decline with a joke and offer two or three of "
              "these that come close.]")


def answer(conv: Conversation, question: str, width: int, indent: int,
           rant: bool | None = None) -> Iterator[str]:
    """Everything to type for ``question``: a picture if one was asked for,
    then what the model says."""
    direction = ""
    titles = ", ".join(m.name(conv.language) for m in art.MOTIFS.values())
    if question in GREETINGS.values():
        pass
    elif art.wants_list(question):  # typed from the real list, the model would invent some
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
