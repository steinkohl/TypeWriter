"""Serial link to the Mega (protocol: docs/protocol.md)."""

from __future__ import annotations

import glob
import logging
import queue
import re
import threading
import unicodedata
from typing import Callable, Iterable

from .keymap import Key

log = logging.getLogger(__name__)

BAUDRATE = 115200
MORSE_MAX_TEXT = 60
LED_MODES = {"auto": "A", "off": "0", "on": "1"}
KeyHandler = Callable[[bool, Key], None]
CapsHandler = Callable[[bool], None]


class LinkError(Exception):
    pass


def find_device() -> str | None:
    """Serial port of the Mega: genuine boards show up as ttyACM, clones with
    a CH340 USB chip as ttyUSB. Prefers stable /dev/serial/by-id names."""
    by_id = sorted(glob.glob("/dev/serial/by-id/*"))
    for pattern in ("Arduino", "1a86", "CH340", "FTDI", ""):
        for path in by_id:
            if pattern.lower() in path.lower():
                return path
    for pattern in ("/dev/ttyACM*", "/dev/ttyUSB*"):
        found = sorted(glob.glob(pattern))
        if found:
            return found[0]
    return None


def resolve_device(device: str) -> str:
    """``auto`` -> the detected port; anything else unchanged."""
    if device != "auto":
        return device
    found = find_device()
    if not found:
        raise LinkError("no serial port found: is the Mega plugged in? (ls /dev/serial/by-id/)")
    return found


def morse_text(text: str) -> str:
    """Reduce text to what the firmware can blink: A-Z, 0-9 and spaces."""
    for umlaut, spelled in (("Ä", "AE"), ("Ö", "OE"), ("Ü", "UE"), ("ß", "SS")):
        text = text.replace(umlaut, spelled).replace(umlaut.lower(), spelled)
    text = "".join(
        c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)
    ).upper()
    text = re.sub(r"[^A-Z0-9]+", " ", text).strip()
    return text[:MORSE_MAX_TEXT].rstrip()


class Link:
    """Stop-and-wait command channel plus asynchronous key events.

    ``port`` is anything with ``readline()``, ``write()`` and ``close()``;
    ``readline()`` must return ``b""`` after a short timeout.
    """

    def __init__(
        self, port, on_key: KeyHandler | None = None, on_caps: CapsHandler | None = None
    ):
        self._port = port
        self._on_key = on_key
        self._on_caps = on_caps
        self._replies: queue.Queue[str] = queue.Queue()
        self._hello = threading.Event()
        self._lock = threading.Lock()
        self._closed = False
        self.status: dict[str, str] = {}
        self.caps_lock: bool | None = None  # as shown by the typewriter's LED
        self._info: list[str] = []  # report lines of the running command
        self._reader = threading.Thread(target=self._read_loop, name="link-reader", daemon=True)
        self._reader.start()

    @classmethod
    def open(
        cls,
        device: str,
        on_key: KeyHandler | None = None,
        timeout: float = 10.0,
        on_caps: CapsHandler | None = None,
    ) -> "Link":
        import serial  # pyserial; imported late so tests run without it

        # exclusive: a second program on the same port would steal replies
        device = resolve_device(device)
        port = serial.Serial(device, BAUDRATE, timeout=0.2, exclusive=True)
        link = cls(port, on_key, on_caps)
        # Opening the port resets the Mega; wait for its greeting.
        if not link.wait_hello(timeout):
            link.close()
            raise LinkError(f"no greeting from firmware on {device}")
        return link

    # -- reader thread -----------------------------------------------------
    def _read_loop(self) -> None:
        try:
            while not self._closed:
                raw = self._port.readline()
                if not raw:
                    continue
                line = raw.decode("ascii", "replace").strip()
                if line:
                    self._handle(line)
        except Exception as exc:  # port vanished (USB unplugged, ...)
            if not self._closed:
                log.error("serial link lost: %s", exc)
                self._replies.put(f"err link {exc}")

    def _handle(self, line: str) -> None:
        if line == "ok" or line.startswith("err"):
            self._replies.put(line)
        elif len(line) == 3 and line[0] in "DU" and line[1:].isdigit():
            if self._on_key:
                try:
                    self._on_key(line[0] == "D", (int(line[1]), int(line[2])))
                except Exception:
                    log.exception("key handler failed")
        elif line in ("C0", "C1"):
            self.caps_lock = line == "C1"
            if self._on_caps:
                try:
                    self._on_caps(self.caps_lock)
                except Exception:
                    log.exception("caps handler failed")
            log.debug("caps lock %s", "on" if self.caps_lock else "off")
        elif line.startswith("hello"):
            log.info("firmware: %s", line)
            self._hello.set()
        elif line.startswith("status"):
            self.status = dict(item.split("=", 1) for item in line.split()[1:] if "=" in item)
        elif line.startswith(("scan ", "low ", "short ")):
            self._info.append(line)
        else:
            log.debug("firmware says: %s", line)

    # -- commands ----------------------------------------------------------
    def wait_hello(self, timeout: float) -> bool:
        return self._hello.wait(timeout)

    def command(self, line: str, timeout: float = 2.0) -> None:
        with self._lock:
            while not self._replies.empty():  # stale replies
                self._replies.get_nowait()
            try:
                self._port.write(line.encode("ascii") + b"\n")
            except Exception as exc:
                raise LinkError(f"write failed: {exc}") from exc
            try:
                reply = self._replies.get(timeout=timeout)
            except queue.Empty:
                raise LinkError(f"no reply to {line!r}") from None
            if reply != "ok":
                raise LinkError(f"{line!r} -> {reply}")

    def tap(self, keys: Iterable[Key], gap_ms: int) -> None:
        """Press a key (preceded by its modifiers) and wait until it is done."""
        code = "".join(f"{row}{col}" for row, col in keys)
        self.command(f"T {code} {int(gap_ms)}", timeout=3.0 + gap_ms / 1000)

    def set_passthrough(self, on: bool) -> None:
        self.command(f"P {1 if on else 0}")

    def set_hold_scans(self, scans: int) -> None:
        self.command(f"H {scans}")

    def set_keyboard_rotated(self, rotated: bool) -> None:
        """Keyboard plug wired rotated by 180° (firmware 5, kept in its EEPROM)."""
        self.command(f"K {1 if rotated else 0}")

    def set_column_swap(self, pair: tuple[int, int] | None) -> None:
        """Two mainboard column wires swapped (firmware 5, kept in its EEPROM)."""
        self.command(f"Y {pair[0]}{pair[1]}" if pair else "Y -")

    def set_led(self, mode: str) -> None:
        """Caps lock LED: "auto" (mirrors the typewriter), "on" or "off"."""
        self.command(f"L {LED_MODES[mode]}")

    def morse(self, text: str, unit_ms: int = 0) -> None:
        """Blink text as Morse code on the caps lock LED (returns at once).

        Empty text stops a running message. ``unit_ms`` is the length of a
        dot (0: firmware default).
        """
        text = morse_text(text)
        if text and unit_ms:
            self.command(f"M {int(unit_ms)} {text}")
        else:
            self.command(f"M {text}".rstrip())

    def cancel(self) -> None:
        self.command("X")

    def command_lines(self, line: str, timeout: float = 2.0) -> list[str]:
        """Run a command and return the report lines it printed before ``ok``."""
        self._info = []
        self.command(line, timeout)
        return list(self._info)

    def scan_diag(self, ms: int = 500) -> dict[str, str]:
        """Watch the typewriter's column strobes (firmware 3+)."""
        lines = self.command_lines(f"S {int(ms)}", timeout=3.0 + ms / 1000)
        if not lines:
            raise LinkError("no scan report (firmware too old?)")
        return dict(item.split("=", 1) for item in lines[-1].split()[1:] if "=" in item)

    def wiring_test(self) -> list[str]:
        """Electrical self test: "low <pin>" / "short <pin> <pin>" lines."""
        return self.command_lines("W", timeout=3.0)

    def query_status(self) -> dict[str, str]:
        self.command("?")
        return self.status

    def close(self) -> None:
        self._closed = True
        try:
            self._port.close()
        except Exception:
            pass
