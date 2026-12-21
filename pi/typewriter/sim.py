"""A fake Mega + typewriter for tests and ``typewriterd --simulate``.

Speaks the firmware's serial protocol and turns the key taps it receives
back into text, so the whole Pi side can run without hardware.
"""

from __future__ import annotations

import queue
import sys

from . import keymap


def _reverse() -> dict[tuple[keymap.Key, ...], str]:
    table: dict[tuple[keymap.Key, ...], str] = {}
    for ch, key in keymap.BASE.items():
        table[(key,)] = ch
    for ch, key in keymap.SHIFTED.items():
        table[(keymap.SHIFT, key)] = ch
    for ch, key in keymap.CODED.items():
        table[(keymap.CODE, key)] = ch
    for ch, key in keymap.FUNCTIONS.items():
        table[(keymap.CODE, key)] = ch
    table[(keymap.RETURN,)] = "\n"
    table[(keymap.DEAD_ACCENT,)] = "´"
    table[(keymap.SHIFT, keymap.DEAD_ACCENT)] = "`"
    table[(keymap.CURSOR_LEFT,)] = "\b"
    return table


class FakeMega:
    """File-like object usable as the ``port`` of :class:`typewriter.link.Link`."""

    def __init__(self, echo: bool = False, scanning: bool = True):
        self._out: queue.Queue[bytes] = queue.Queue()
        self._reverse = _reverse()
        self._echo = echo
        self.scanning = scanning  # False: typewriter switched off
        self.passthrough = True
        self.hold_scans = 2
        self.led = "A"
        self.keyboard_rotated = False
        self.column_swap = "-"
        self.morsed: list[str] = []
        self.wiring_findings: list[str] = []
        self.typed: list[str] = []
        self.commands: list[str] = []
        self.gaps: list[int] = []
        self._say("hello typewriter-bridge 6")

    # -- serial port interface --------------------------------------------
    def readline(self) -> bytes:
        try:
            return self._out.get(timeout=0.05)
        except queue.Empty:
            return b""

    def write(self, data: bytes) -> int:
        for line in data.decode("ascii").splitlines():
            self.commands.append(line)
            self._command(line.strip())
        return len(data)

    def close(self) -> None:
        pass

    # -- test helpers ------------------------------------------------------
    def press(self, key: keymap.Key, down: bool = True) -> None:
        """Simulate a key of the physical keyboard."""
        self._say(f"{'D' if down else 'U'}{key[0]}{key[1]}")

    def caps(self, on: bool) -> None:
        """Simulate the typewriter switching its caps lock LED."""
        self._say("C1" if on else "C0")

    @property
    def text(self) -> str:
        return "".join(self.typed)

    # -- firmware behaviour ------------------------------------------------
    def _say(self, line: str) -> None:
        self._out.put(line.encode("ascii") + b"\n")

    def _command(self, line: str) -> None:
        if not line:
            return
        cmd, _, arg = line.partition(" ")
        arg = arg.strip()
        if cmd == "T":
            self._tap(arg)
        elif cmd == "P" and arg in ("0", "1"):
            self.passthrough = arg == "1"
            self._say("ok")
        elif cmd == "H" and arg.isdigit() and 1 <= int(arg) <= 50:
            self.hold_scans = int(arg)
            self._say("ok")
        elif cmd == "L" and arg in ("A", "0", "1"):
            self.led = arg
            self._say("ok")
        elif cmd == "M":
            self.morsed.append(arg)
            if self._echo and arg:
                sys.stdout.write(f"[LED morses: {arg}]\n")
                sys.stdout.flush()
            self._say("ok")
        elif cmd == "S":
            order = "9876543210" * 4
            counts = " ".join(f"c{c}=40" for c in range(10))
            self._say(f"scan ms=500 {counts} multi=0 overlap_us=0 low_us=196-204 gap_us=8 "
                      + " ".join(f"u{c}=196-204" for c in range(10)) + f" order={order}")
            self._say("ok")
        elif cmd == "W":
            for finding in self.wiring_findings:
                self._say(finding)
            self._say("ok")
        elif cmd == "K":
            if arg not in ("0", "1"):
                self._say("err arg")
            else:
                self.keyboard_rotated = arg == "1"
                self._say("ok")
        elif cmd == "Y":
            if arg == "-":
                self.column_swap = "-"
                self._say("ok")
            elif len(arg) == 2 and arg.isdigit() and arg[0] != arg[1]:
                self.column_swap = arg
                self._say("ok")
            else:
                self._say("err arg")
        elif cmd == "X":
            self._say("ok")
        elif cmd == "?":
            self._say(
                f"status fw=6 passthrough={int(self.passthrough)} "
                f"scans={self.hold_scans} busy=0 led={self.led} morse=0 caps=0 "
                f"kb={int(self.keyboard_rotated)} mbswap={self.column_swap}"
            )
            self._say("ok")
        else:
            self._say("err cmd")

    def _tap(self, arg: str) -> None:
        code, _, gap = arg.partition(" ")
        if not code or len(code) % 2 or not code.isdigit() or len(code) > 8:
            self._say("err keys")
            return
        keys = tuple((int(code[i]), int(code[i + 1])) for i in range(0, len(code), 2))
        if any(row in (4, 5) for row, _ in keys):
            self._say("err row")
            return
        if not self.scanning:
            self._say("err noscan")
            return
        ch = self._reverse.get(keys, "�")
        self.typed.append(ch)
        self.gaps.append(int(gap) if gap.strip() else 75)
        if self._echo:
            sys.stdout.write(ch)
            sys.stdout.flush()
        self._say("ok")
