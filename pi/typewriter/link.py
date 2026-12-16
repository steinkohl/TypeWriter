"""Serial link to the Mega (protocol: docs/protocol.md)."""

from __future__ import annotations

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


class LinkError(Exception):
    pass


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

    def __init__(self, port, on_key: KeyHandler | None = None):
        self._port = port
        self._on_key = on_key
        self._replies: queue.Queue[str] = queue.Queue()
        self._hello = threading.Event()
        self._lock = threading.Lock()
        self._closed = False
        self.status: dict[str, str] = {}
        self.caps_lock: bool | None = None  # as shown by the typewriter's LED
        self._reader = threading.Thread(target=self._read_loop, name="link-reader", daemon=True)
        self._reader.start()

    @classmethod
    def open(cls, device: str, on_key: KeyHandler | None = None, timeout: float = 10.0) -> "Link":
        import serial  # pyserial; imported late so tests run without it

        port = serial.Serial(device, BAUDRATE, timeout=0.2)
        link = cls(port, on_key)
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
            log.debug("caps lock %s", "on" if self.caps_lock else "off")
        elif line.startswith("hello"):
            log.info("firmware: %s", line)
            self._hello.set()
        elif line.startswith("status"):
            self.status = dict(item.split("=", 1) for item in line.split()[1:] if "=" in item)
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

    def query_status(self) -> dict[str, str]:
        self.command("?")
        return self.status

    def close(self) -> None:
        self._closed = True
        try:
            self._port.close()
        except Exception:
            pass
