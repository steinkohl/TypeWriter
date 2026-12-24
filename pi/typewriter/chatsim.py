"""Talk to the typewriter's personality in a terminal: no paper, no ribbon.

Uses the same code, model, knowledge and options (/etc/default/typewriterd)
as the real conversation mode, and shows the answers the way they would be
typed. The persona file is read again before every question, so it can be
edited in a second window (or with /edit) while the conversation goes on.
"""

from __future__ import annotations

import argparse
import logging
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

from . import chat, daemon

OPTIONS_FILE = "/etc/default/typewriterd"
HELP = """\
/again       ask the last question again (another roll of the dice)
/rant        ask the last question again and get an outburst
/new         forget the conversation, like switching the mode off and on
/de, /en     the character in German (Code + A) or English (Code + S)
/desk        the question desk (Code + F)
/edit        edit the (German) persona file ($EDITOR, otherwise nano)
/temp 1.0    temperature: higher = wilder, lower = more predictable
/notes       show or hide the notes from the knowledge folder
/quit        leave (also Ctrl-D); Ctrl-C stops an answer"""


def daemon_options(path: str = OPTIONS_FILE) -> list[str]:
    """TYPEWRITERD_OPTS from the service's configuration."""
    try:
        lines = Path(path).read_text("utf-8").splitlines()
    except OSError:
        return []
    options: list[str] = []
    for line in lines:
        if line.strip().startswith("TYPEWRITERD_OPTS="):
            value = shlex.split(line.strip().split("=", 1)[1])
            options = shlex.split(value[0]) if value else []
    return options


class Simulator:
    def __init__(self, config: daemon.Config, persona_file: Path | None = None,
                 llm=None, out=None):
        self.config = config
        self.persona_file = persona_file
        self.out = out or sys.stdout
        self.conversation = daemon.make_conversation(config, llm)
        self.show_notes = False
        self.last = ""

    def say(self, text: str) -> None:
        print(text, file=self.out, flush=True)

    def ask(self, question: str, rant: bool | None = None) -> None:
        conv = self.conversation
        if self.persona_file:
            conv.persona = self.persona_file.read_text("utf-8")
            conv.persona_en = (daemon.load_english_persona(self.persona_file)
                               or chat.default_persona("en"))
        self.last = question
        started = time.monotonic()
        first = None
        pieces = chat.answer(conv, question, self.config.width, self.config.chat_indent, rant)
        try:
            for text in pieces:
                if first is None:
                    first = time.monotonic() - started
                self.out.write(text)
                self.out.flush()
        except KeyboardInterrupt:
            self.out.write(" [stopped]")
        except (OSError, RuntimeError, ValueError) as exc:
            self.say(f"[no answer from {self.config.chat_model}: {exc}]")
            return
        self.say("\n")
        titles = ", ".join(dict.fromkeys(p.title for p in conv.last_notes)) or "none"
        self.say(f"[{first or 0:.1f} s to the first word, {time.monotonic() - started:.1f} s "
                 f"in all; notes: {titles}"
                 f"{'; outburst' if conv.ranting else ''}]")
        if self.show_notes:
            for p in conv.last_notes:
                self.say(f"[{p.title}] {p.text}")

    def greet(self) -> None:
        self.conversation.reset()
        text = self.conversation.greet()
        self.say("".join(chat.printable_stream([text], self.config.width,
                                               self.config.chat_indent)))

    def command(self, line: str) -> bool:
        """Handle "/..."; False = leave."""
        name, _, value = line.partition(" ")
        options = self.conversation.llm.options
        if name == "/quit":
            return False
        if name[1:] in chat.MODES:
            self.conversation.reset(name[1:])
            self.greet()
        elif name == "/new":
            self.greet()
        elif name in ("/again", "/rant") and self.last:
            self.conversation.forget_last()
            self.conversation.ranting = False
            self.ask(self.last, True if name == "/rant" else None)
        elif name == "/notes":
            self.show_notes = not self.show_notes
            self.say(f"[notes {'shown' if self.show_notes else 'hidden'}]")
        elif name == "/temp":
            try:
                if value:
                    options["temperature"] = float(value.replace(",", "."))
            except ValueError:
                self.say(f"[not a number: {value}]")
            self.say(f"[temperature {options['temperature']}]")
        elif name == "/edit":
            if self.persona_file:
                editor = shlex.split(os.environ.get("EDITOR") or "nano")
                try:
                    subprocess.call(editor + [str(self.persona_file)])
                except OSError as exc:
                    self.say(f"[cannot start the editor: {exc}]")
            else:
                self.say("[start with --persona FILE to edit the persona]")
        else:
            self.say(HELP)
        return True

    def run(self, lines, echo: bool = False) -> None:
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if echo:
                self.say(f"\n> {line}")
            if line.startswith("/"):
                if not self.command(line):
                    return
            else:
                self.ask(line)


def _typed_lines():
    try:
        import readline  # noqa: F401  (line editing and history for input())
    except ImportError:
        pass
    while True:
        try:
            yield input("\n> ")
        except EOFError:
            print()
            return
        except KeyboardInterrupt:
            print("\n[/quit to leave]")


def main(argv=None) -> None:
    p = argparse.ArgumentParser(
        description="Talk to the typewriter's personality in the terminal. Questions can also "
                    "be piped in, one per line: typewriter-chat < questions.txt")
    p.add_argument("--persona", type=Path, metavar="FILE",
                   help="persona to try; created from the current one if it does not exist")
    p.add_argument("--model", help="another Ollama model")
    p.add_argument("--temperature", type=float, help="0 = predictable, 1 and more = wild")
    p.add_argument("--no-greeting", action="store_true", help="start without the greeting")
    a = p.parse_args(argv)

    config = daemon.parse_args(daemon_options())
    logging.getLogger("typewriter").setLevel(logging.WARNING)  # keep the page clean
    if a.model:
        config.chat_model = a.model
    if a.temperature is not None:
        config.chat_temperature = a.temperature
    if a.persona and not a.persona.exists():
        a.persona.write_text(daemon.load_persona(config), "utf-8")
        print(f"[created {a.persona}]")
    source = a.persona or daemon.persona_path(config)
    sim = Simulator(config, Path(source) if source else None)
    print(f"[model {config.chat_model}, temperature {config.chat_temperature}, "
          f"persona {source or 'built-in'}]")
    print("[the first answer can take minutes if the model has to be loaded; /help for commands]\n")
    interactive = sys.stdin.isatty()
    try:
        if interactive and not a.no_greeting:
            sim.greet()
        sim.run(_typed_lines() if interactive else sys.stdin, echo=not interactive)
    except KeyboardInterrupt:
        print()
    if interactive and a.persona:
        print(f"To use this persona on the typewriter:\n"
              f"  sudo install -m 644 {shlex.quote(str(a.persona))} {daemon.PERSONA_FILE} && "
              f"sudo systemctl restart typewriterd")


if __name__ == "__main__":
    main()
