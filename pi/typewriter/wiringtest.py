"""typewriter-test - check the wiring step by step.

Talks to the Mega directly (stop typewriterd first) and walks through:

  1. shorts    electrical self test of the wires (no key pressed)
  2. scan      does the typewriter strobe all ten columns, in order?
  3. keyboard  press keys on the keyboard, compare with what the Mega sees
  4. print     the Mega types test keys, you type in what appeared on paper
  5. led       caps lock LED and Morse

and, only when asked for (typewriter-test keys):

  keys      every key of the keyboard, top row to bottom row, one at a time:
            press it, then the Mega presses it towards the typewriter

Each step explains what is wrong, in terms of wires and Mega pins.
"""

from __future__ import annotations

import argparse
import queue
import select
import subprocess
import sys
import time

from . import keymap, keywalk
from .link import Link, LinkError, resolve_device

# --- wiring (keep in sync with docs/wiring.md and the firmware) -------------
MB_ROW_PINS = {0: 22, 1: 23, 2: 24, 3: 25, 6: 26, 7: 27, 8: 28, 9: 29}
MB_COL_PINS = {0: 53, 1: 52, 2: 51, 3: 50, 4: 10, 5: 11, 6: 12, 7: 2, 8: 15, 9: 14}
KB_ROW_PINS = {0: 40, 1: 41, 2: 42, 3: 43, 6: 46, 7: 47, 8: 48, 9: 49}
KB_COL_PINS = {0: 30, 1: 31, 2: 32, 3: 33, 4: 39, 5: "GND", 6: 34, 7: 35, 8: 36, 9: 37}

PIN_NAMES: dict = {}
for _r, _p in MB_ROW_PINS.items():
    PIN_NAMES[_p] = f"Mainboard R{_r}"
for _c, _p in MB_COL_PINS.items():
    PIN_NAMES[_p] = f"Mainboard L{_c}"
for _r, _p in KB_ROW_PINS.items():
    PIN_NAMES[_p] = f"Keyboard R{_r}"
for _c, _p in KB_COL_PINS.items():
    PIN_NAMES[_p] = f"Keyboard L{_c}"
PIN_NAMES.setdefault(44, "Keyboard R4 (GND)")
PIN_NAMES.setdefault(45, "Keyboard R5 (LED)")
PIN_NAMES.setdefault(13, "unused")
PIN_NAMES.setdefault(38, "unused")


def analyze_bridges(lines: list[str]) -> tuple[list[str], list[str]]:
    """Mainboard harness with every column wire Lk joined to row wire Rk
    (mainboard plugs off): R4 is GND, so L4 must read low; R5 is free, so L5
    must be connected to nothing. Returns (problems, information)."""
    low = {int(l.split()[1]) for l in lines if l.startswith("low ")}
    groups: dict[int, set[int]] = {}
    for l in lines:
        if l.startswith("short "):
            a, b = (int(x) for x in l.split()[1:3])
            g = groups.get(a, {a}) | groups.get(b, {b})
            for p in g:
                groups[p] = g
    def partners(p):
        return sorted(groups.get(p, {p}) - {p})
    problems, info = [], []
    for k in range(10):
        col = MB_COL_PINS[k]
        if k == 4:
            ok = col in low and not partners(col)
            want = "GND (mainboard R4)"
        elif k == 5:
            ok = col not in low and not partners(col)
            want = "nothing (R5 stays free)"
        else:
            ok = partners(col) == [MB_ROW_PINS[k]] and col not in low
            want = pin(MB_ROW_PINS[k])
        found = [pin(p) for p in partners(col)] + (["GND"] if col in low else [])
        text = (f"{pin(col)}: expected {want}, found "
                f"{', '.join(found) if found else 'nothing'}")
        (info if ok else problems).append(("✓ " if ok else "") + text)
    expected = {MB_COL_PINS[k] for k in range(10)} | set(MB_ROW_PINS.values())
    for p in sorted(low - {MB_COL_PINS[4]}):
        if p not in expected:
            problems.append(f"{pin(p)} is low on its own (GND?)")
    seen = set()
    for p, g in groups.items():
        key = frozenset(g)
        if key in seen or g <= expected:
            continue
        seen.add(key)
        problems.append("connected: " + ", ".join(pin(x) for x in sorted(g)))
    return problems, info


def dpin(p) -> str:
    """D<n> for a Mega pin, the name itself otherwise (e.g. GND)."""
    return f"D{p}" if isinstance(p, int) else str(p)


def pin(p) -> str:
    return f"{PIN_NAMES.get(p, '?')} ({dpin(p)})"


# Keys used by the tests: together they cover every row and every column
# that has keys (column 6 has none).
KEYBOARD_KEYS: list[tuple[str, keymap.Key]] = [
    ("1", (0, 0)), ("2", (0, 1)), ("q", (1, 2)), ("z", (2, 3)), ("a", (3, 4)),
    ("ö", (6, 5)), ("y", (7, 7)), ("m", (2, 8)), ("Space", (3, 9)), ("+", (8, 2)),
    ("Backspace", (9, 2)),
]  # fmt: skip
PRINT_KEYS = ["1", "2", "q", "z", "a", "ö", "y", "m", "+"]

_POS_TO_CHAR = {key: ch for ch, key in keymap.BASE.items() if ch != " "}


def describe_key(key: keymap.Key) -> str:
    name = _POS_TO_CHAR.get(key)
    if key == keymap.SPACE:
        name = "Space"
    return f"R{key[0]}/L{key[1]}" + (f" ('{name}')" if name else "")


# --- analysis (pure functions, unit tested) ----------------------------------
def analyze_wiring(lines: list[str]) -> list[str]:
    problems = []
    for line in lines:
        parts = line.split()
        if parts[0] == "low":
            p = int(parts[1])
            problems.append(
                f"{pin(p)} is low on its own: shorted to GND, a key is held, "
                f"or (mainboard rows) the typewriter is off"
            )
        elif parts[0] == "short":
            a, b = int(parts[1]), int(parts[2])
            hint = ""
            kinds = {PIN_NAMES.get(a, "")[:10], PIN_NAMES.get(b, "")[:10]}
            if kinds == {"Keyboard R", "Keyboard L"}:
                hint = " (or a key is held down)"
            problems.append(f"{pin(a)} and {pin(b)} are connected{hint}")
    return problems


def analyze_scan(scan: dict[str, str]) -> tuple[list[str], list[str]]:
    """Returns (problems, information)."""
    problems, info = [], []
    counts = {c: int(scan.get(f"c{c}", "0")) for c in range(10)}
    total = sum(counts.values())
    ms = int(scan.get("ms", "0")) or 1
    if total == 0:
        return (
            ["No column is strobed at all: typewriter switched off, or the mainboard "
             "column wires (left connector) are not connected."],
            [],
        )
    expected = max(counts.values())
    for c, n in counts.items():
        if n == 0 and c == 6:
            info.append(f"{pin(MB_COL_PINS[6])} is never strobed. Column 6 has no keys, so the "
                        f"typewriter may well skip it (or the optional wire is missing): fine.")
        elif n == 0:
            problems.append(f"{pin(MB_COL_PINS[c])} is never strobed: wire missing or on "
                            f"the wrong pin")
        elif n < expected * 0.8:
            problems.append(f"{pin(MB_COL_PINS[c])} is strobed only {n}x instead of ~{expected}x: "
                            f"loose contact?")
    multi = int(scan.get("multi", "0"))
    overlap = int(scan.get("overlap_us", "-1"))
    if multi and 0 <= overlap <= 30:
        info.append(
            f"The previous column still looks low for up to {overlap} µs after the next one "
            f"starts ({multi}x): the typewriter only pulls columns low and the line rises "
            f"slowly. The firmware handles that; 4.7 kΩ pull-ups from each mainboard column "
            f"wire to 5 V would make the signal cleaner."
        )
    elif multi:
        problems.append(
            f"Several columns were low at the same time ({multi}x"
            + (f", up to {overlap} µs" if overlap >= 0 else "")
            + "): two mainboard column wires shorted?"
        )
    info.append(f"{expected * 1000 // ms} scans per second, strobe {scan.get('low_us')} µs, "
                f"shortest gap to the next column {scan.get('gap_us')} µs")

    order = [int(ch) for ch in scan.get("order", "")]
    cycle = _cycle(order)
    if cycle:
        info.append("Strobe order: " + " ".join(f"L{c}" for c in cycle)
                    + " (the firmware learns it; it is not a wiring check)")
    timings = []
    for c in range(10):
        lo, _, hi = scan.get(f"u{c}", "").partition("-")
        if lo.isdigit() and hi.isdigit() and int(hi):
            timings.append(f"L{c} {lo}-{hi}")
    if timings:
        info.append("Strobe length per column (µs): " + ", ".join(timings))
    held = [c for c in range(10) if scan.get(f"u{c}", "").partition("-")[2].isdigit()
            and int(scan[f"u{c}"].partition("-")[2]) > 1000]
    if held:
        problems.append(
            "Column " + ", ".join(f"L{c}" for c in held) + " stays low for more than 1 ms. "
            "A healthy KX-R191 strobes every column L9 … L0 for about 200 µs each. A column "
            "held low means the typewriter believes a key is pressed: something pulls a "
            "mainboard row (right connector) low, or the typewriter just scans that way "
            "when idle. The scan with released rows tells which."
        )
    return problems, info


def _strobe_max(scan: dict[str, str], c: int) -> int:
    hi = scan.get(f"u{c}", "").partition("-")[2]
    return int(hi) if hi.isdigit() else 0


def scan_differences(driven: dict[str, str], released: dict[str, str]) -> list[str]:
    """How the scan with driven rows differs from the one with released rows."""
    diffs = []
    for c in range(10):
        n_d, n_r = int(driven.get(f"c{c}", "0")), int(released.get(f"c{c}", "0"))
        if n_r and n_d < n_r * 0.8:
            diffs.append(f"L{c} strobed {n_d}x instead of {n_r}x")
    longer = [f"L{c} up to {_strobe_max(driven, c)} instead of {_strobe_max(released, c)} µs"
              for c in range(9)
              if _strobe_max(released, c) and _strobe_max(driven, c) > _strobe_max(released, c) + 20]
    if longer:
        diffs.append("strobes longer: " + ", ".join(longer))
    return diffs


def _cycle(order: list[int]) -> list[int]:
    """The repeating strobe sequence (one full scan) or [] if unclear."""
    if len(order) < 12:
        return []
    first = order[0]
    try:
        n = order.index(first, 1)
    except ValueError:
        return []
    return order[:n]


def analyze_keys(results: list[tuple[str, keymap.Key, list[keymap.Key]]]) -> list[str]:
    """results: (label, expected position, positions the Mega reported)."""
    answered = [(e, s[0]) for _, e, s in results if s]
    rotated = [1 for (er, ec), (sr, sc) in answered if (sr, sc) == (9 - ec, 9 - er)]
    if len(answered) >= 3 and len(rotated) >= 0.75 * len(answered):
        return [
            "The keyboard plug is turned by 180° compared to docs/wiring.md: keyboard "
            "column L<n> arrives as row R<9-n> and row R<n> as column L<9-n>. Turn the "
            "keyboard plug around."
        ]
    problems = []
    for label, (er, ec), seen in results:
        if not seen:
            problems.append(
                f"'{label}' (R{er}/L{ec}): nothing arrived. Check {pin(KB_ROW_PINS[er])} and "
                f"{pin(KB_COL_PINS[ec])}"
            )
            continue
        if len(seen) > 1:
            problems.append(
                f"'{label}': one press gave several keys "
                f"{', '.join(describe_key(k) for k in seen)}: shorted keyboard wires?"
            )
        sr, sc = seen[0]
        if sr != er:
            problems.append(
                f"'{label}': keyboard row R{er} should arrive on {dpin(KB_ROW_PINS[er])}, "
                f"but arrives on {dpin(KB_ROW_PINS.get(sr, '?'))} (R{sr}): row wires swapped"
            )
        if sc != ec:
            problems.append(
                f"'{label}': keyboard column L{ec} should arrive on {dpin(KB_COL_PINS[ec])}, "
                f"but arrives on {dpin(KB_COL_PINS.get(sc, '?'))} (L{sc}): column wires swapped"
            )
    return problems


def analyze_printout(typed: str) -> list[str]:
    expected = "".join(PRINT_KEYS)
    spaces = typed.count(" ")
    got = typed.replace(" ", "").strip()
    problems = []
    if spaces == 0 and len(got) > 1:
        problems.append(
            f"No spaces were printed: Space is R3/L9, check {pin(MB_COL_PINS[9])}"
        )
    if got == expected:
        return problems
    if len(got) != len(expected):
        problems.append(
            f"Expected {len(expected)} characters '{expected}', got {len(got)} '{got}': "
            f"characters missing or extra (ghost keys?)"
        )
        return problems
    odd = []
    for want, have in zip(expected, got):
        if want == have:
            continue
        er, ec = keymap.BASE[want]
        if have not in keymap.BASE:
            odd.append(want)
            continue
        sr, sc = keymap.BASE[have]
        what = []
        if sr != er:
            what.append(f"row R{er} ({pin(MB_ROW_PINS[er])}) arrives as R{sr}")
        if sc != ec:
            what.append(f"column L{ec} ({pin(MB_COL_PINS[ec])}) arrives as L{sc}")
        problems.append(f"'{want}' printed as '{have}': " + ", ".join(what))
    if odd:
        problems.append(
            f"Unreadable or odd strikes for {', '.join(repr(c) for c in odd)}: the typewriter "
            f"probably saw two keys at once. Look at the shorts and scan steps; if those are "
            f"fine, it is a timing problem in the firmware."
        )
    return problems


# --- interactive steps -------------------------------------------------------
class Tester:
    def __init__(self, link: Link, events: queue.Queue):
        self.link = link
        self.events = events
        self.problems: list[str] = []
        self.info: list[str] = []

    # helpers
    def say(self, text: str = "") -> None:
        print(text, flush=True)

    def ask(self, question: str, answers: str = "yn") -> str:
        while True:
            reply = input(f"{question} [{'/'.join(answers)}] ").strip().lower()
            if reply[:1] in answers:
                return reply[:1]

    def report(self, step: str, problems: list[str], info: list[str] = ()) -> None:
        for line in info:
            self.say(f"   {line}")
        self.info += [f"[{step}] {line}" for line in info]
        if problems:
            for p in problems:
                self.say(f"   ✗ {p}")
            self.problems += [f"[{step}] {p}" for p in problems]
        else:
            self.say("   ✓ OK")

    def _keys_still_down(self) -> set:
        """Keys pressed and not released according to the queued events."""
        down = set()
        while not self.events.empty():
            kind, key = self.events.get_nowait()
            if kind == "D":
                down.add(key)
            elif kind == "U":
                down.discard(key)
        return down

    def drain(self) -> None:
        while not self.events.empty():
            self.events.get_nowait()

    def wait_event(self, kinds: str, timeout: float) -> tuple[str, object] | None:
        """Wait for a key or caps event; Enter on the terminal skips."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                kind, value = self.events.get(timeout=0.1)
            except queue.Empty:
                if sys.stdin in select.select([sys.stdin], [], [], 0)[0]:
                    sys.stdin.readline()
                    return None
                continue
            if kind in kinds:
                return kind, value
        return None

    # steps
    def step_shorts(self) -> None:
        self.say("\n1) Wiring self test")
        self.say("   Typewriter ON, do not touch the keyboard.")
        input("   Press Enter to start...")
        self.report("shorts", analyze_wiring(self.link.wiring_test()))

    def step_scan(self) -> None:
        self.say("\n2) Column strobes of the typewriter (mainboard, left connector)")
        self.say("   Typewriter ON, do not touch the keyboard.")
        input("   Press Enter to start...")
        # Alternating, so a change over time cannot pass for a difference
        # between the two modes. The rows are released in both (firmware 10+
        # only pulls rows low for a key); "normal" keeps the Mega's column
        # interrupts running, "released" switches them off.
        runs = []
        for n in range(2):
            runs.append(("released", self.link.scan_diag(500, released=True)))
            runs.append(("normal", self.link.scan_diag(500)))
        held = sorted(self._keys_still_down())
        if held:
            self.report("scan", [f"The Mega sees keyboard keys pressed although nobody touches "
                                 f"the keyboard: {', '.join(describe_key(k) for k in held)}"])
        problems, info = analyze_scan(runs[1][1])
        self.say("   -- normal operation --")
        self.report("scan", problems, info)
        self.say("   -- strobes per column in each run (released = Mega interrupts off) --")
        for n, (mode, scan) in enumerate(runs, 1):
            counts = " ".join(f"L{c}={scan.get(f'c{c}', '0')}" for c in range(10) if c != 6)
            longest = max(_strobe_max(scan, c) for c in range(9))
            line = (f"run {n} {mode:8} {counts}  longest strobe (L0-L8) {longest} µs  "
                    f"rows_driven={scan.get('rows_driven', '?')} porta={scan.get('porta', '?')} "
                    f"isr={scan.get('isr', '?')} rows_low={scan.get('rows_low', '?')} "
                    f"row_events={scan.get('row_events', '?')}")
            self.say(f"   {line}")
            self.info.append(f"[scan] {line}")
        def fewer(a, b):  # columns strobed clearly less often in a than in b
            return [c for c in range(10)
                    if int(a.get(f"c{c}", "0")) < 0.8 * int(b.get(f"c{c}", "0"))]
        rel = [scan for mode, scan in runs if mode == "released"]
        nor = [scan for mode, scan in runs if mode == "normal"]
        if all(fewer(n, r) for n in nor for r in rel) and not fewer(rel[0], rel[1]) \
                and not fewer(rel[1], rel[0]):
            cols = ", ".join(f"L{c}" for c in fewer(nor[0], rel[0]))
            self.report("scan", [], [
                f"{cols} show up less often in every run with the Mega's interrupts on, and "
                "regularly in every run with them off. rows_driven=0 means the Mega did not "
                "pull any row low meanwhile."])
        else:
            self.report("scan", [], ["No consistent difference between the modes."])

    def step_keyboard(self) -> None:
        self.say("\n3) Keyboard -> Mega")
        self.say("   Press each key shown and release it. Nothing is typed meanwhile.")
        self.say("   (Enter skips a key.)")
        self.link.set_passthrough(False)
        results = []
        try:
            for label, expected in KEYBOARD_KEYS:
                self.drain()
                self.say(f"   Press: {label}")
                first = self.wait_event("D", 30)
                if first is None:
                    self.say("     skipped / nothing received")
                    results.append((label, expected, []))
                    continue
                seen = [first[1]]
                while (extra := self.wait_event("D", 0.3)) is not None:
                    seen.append(extra[1])
                held = set(seen)  # wait until everything is released again
                end = time.monotonic() + 5
                while held and time.monotonic() < end:
                    try:
                        kind, key = self.events.get(timeout=0.1)
                    except queue.Empty:
                        continue
                    if kind == "U":
                        held.discard(key)
                status = "✓" if seen == [expected] else "✗"
                self.say(f"     {status} Mega saw {', '.join(describe_key(k) for k in seen)}")
                results.append((label, expected, seen))
                time.sleep(0.3)
        finally:
            self.link.set_passthrough(True)
        self.report("keyboard", analyze_keys(results))

    def step_timing(self) -> None:
        self.say("\nTiming experiment (minimal firmware): the same line with different timings.")
        self.say(f"   Each line should read  {TIMING_TEXT}")
        self.say("   A wrong key can switch the typewriter into another mode (CODE, caps,")
        self.say("   shift lock), which spoils the following lines. So: switch the typewriter")
        self.say("   OFF and ON again before EVERY line.")
        lines = []
        try:
            for n, (label, delay, hold, presses, pp) in enumerate(TIMING_VARIANTS, 1):
                answer = input(f"\n   Line {n}: {label}\n   Typewriter off and on, then "
                               f"Enter = print, s = skip, q = stop: ")
                if answer.strip().lower() == "q":
                    break
                if answer.strip().lower() == "s":
                    continue
                self.link.command(f"D {delay} {hold} {presses} {pp}")
                self.link.tap([keymap.RETURN], 400)
                for ch in TIMING_TEXT:
                    try:
                        self.link.tap([keymap.BASE[ch]], 250)
                    except LinkError as exc:
                        self.say(f"     {ch}: {exc}")
                self.link.tap([keymap.RETURN], 400)
                printed = input("   What is on the paper? ('|' for a strike between letters): ")
                lines.append(f"line {n} ({label}): {printed.strip()}")
        finally:
            self.link.command("D 0 0 2 0")
        self.report("timing", [], lines)

    def step_bridge(self) -> None:
        self.say("\nHarness test: mainboard plugs OFF, each column wire Lk joined to row wire Rk")
        self.say("   (L4 meets the GND wire R4, L5 meets the free position R5).")
        input("   Press Enter to start...")
        problems, info = analyze_bridges(self.link.command_lines("W", timeout=5.0))
        self.report("bridge", problems, info)

    def step_static(self) -> None:
        self.say("\nStatic connections of the keyboard: keyboard plugged into the Mega,")
        self.say("   mainboard plugs OFF the mainboard, no key pressed.")
        self.say("   A plain keyboard matrix shows nothing here; anything listed is a fixed")
        self.say("   link (wire, diode, LED) the typewriter may read as a setting.")
        input("   Press Enter to start...")
        lines = self.link.command_lines("W", timeout=5.0)
        found = []
        for l in lines:
            parts = l.split()
            if parts[0] == "low":
                found.append(f"{pin(int(parts[1]))} is low (GND)")
            elif parts[0] == "short":
                found.append(f"{pin(int(parts[1]))} <-> {pin(int(parts[2]))}")
        if not found:
            found = ["nothing connected"]
        self.report("static", [], found)

    def step_type(self) -> None:
        self.say("\nType test: the Mega types what you enter, one line at a time.")
        self.say("   Switch the typewriter off and on before each line. Empty line = stop.")
        lines = []
        while True:
            text = input("\n   Text to type: ")
            if not text:
                break
            self.link.tap([keymap.RETURN], 400)
            for t in keymap.taps_for_text(text):
                try:
                    self.link.tap(list(t.keys), 250)
                except LinkError as exc:
                    self.say(f"     {exc}")
            self.link.tap([keymap.RETURN], 400)
            printed = input("   What is on the paper? ('|' for a strike between letters): ")
            lines.append(f"typed {text!r}, printed {printed.strip()!r}")
        self.report("type", [], lines)

    def step_print(self) -> None:
        self.say("\n4) Mega -> typewriter")
        self.say("   Paper in, typewriter ON. The Mega will type:  " + " ".join(PRINT_KEYS))
        input("   Press Enter to start...")
        self.link.tap([keymap.RETURN], 400)
        for i, ch in enumerate(PRINT_KEYS):
            self.link.tap([keymap.BASE[ch]], 250)
            if i < len(PRINT_KEYS) - 1:
                self.link.tap([keymap.SPACE], 250)
        self.link.tap([keymap.RETURN], 400)
        self.say("   Type what is on the paper (letters as printed, '?' for odd strikes).")
        self.say("   Expected: " + " ".join(PRINT_KEYS))
        typed = input("   Printed:  ")
        problems = analyze_printout(typed)

        self.say("   Now Shift+e, which should print a capital E.")
        input("   Press Enter...")
        self.link.tap([keymap.SHIFT, keymap.BASE["e"]], 400)
        reply = self.ask("   What happened? E printed / other character / beep", "eob")
        if reply != "e":
            problems.append(
                "Shift+e did not print 'E'" + (" (beep: typewriter saw an invalid key "
                                                "combination)" if reply == "b" else "")
                + f". Shift is R8/L7: check {pin(MB_ROW_PINS[8])} and {pin(MB_COL_PINS[7])}"
            )

        self.say("   Now the key ← (R9/L0), which should move the carriage one step back.")
        input("   Press Enter...")
        self.link.tap([keymap.CURSOR_LEFT], 400)
        if self.ask("   Did the carriage move back one step?") == "n":
            problems.append(f"← (R9/L0) did nothing: check {pin(MB_ROW_PINS[9])}")
        self.link.tap([keymap.RETURN], 400)
        self.report("print", problems)

    def step_led(self) -> None:
        self.say("\n5) Caps lock LED")
        problems = []
        self.link.set_led("on")
        if self.ask("   Is the caps lock LED on now?") == "n":
            problems.append("LED does not light: check D39 -> 330 Ω -> keyboard R5, and that "
                            "keyboard R4 is on GND")
        self.link.set_led("off")
        if self.ask("   Is it off now?") == "n":
            problems.append("LED stays on: CAPS_LED_ON_LEVEL is probably the wrong way round")
        self.link.set_led("auto")

        self.say("   Press Caps Lock on the keyboard (Enter skips).")
        self.drain()
        event = self.wait_event("C", 20)
        if event is None:
            problems.append("No caps lock change seen on D38: check mainboard R5 -> D38 and the "
                            "10 kΩ to GND (or the typewriter has no LED signal there)")
        else:
            lit = self.ask("   Does the LED show caps lock now?")
            if lit == "n":
                problems.append("Caps lock seen, but the LED does not follow: check D39 wiring")
            self.say("   Press Caps Lock again to switch it off.")
            self.wait_event("C", 20)

        self.link.morse("test", 120)
        if self.ask("   The LED blinks T-E-S-T in Morse (- . ... -). Seen it?") == "n":
            problems.append("No Morse on the LED")
        self.report("led", problems)


    # --- key walk ------------------------------------------------------------
    def _read_line_showing_keys(self, wk: keywalk.WalkKey) -> tuple[str, list[keymap.Key]]:
        """Show every key the Mega reports until Enter; returns (line, keys seen)."""
        seen: list[keymap.Key] = []
        while True:
            while not self.events.empty():
                kind, key = self.events.get_nowait()
                if kind != "D":
                    continue
                r, c = key
                mark = "✓" if key == wk.key else f"✗ (expected R{wk.key[0]}/L{wk.key[1]})"
                self.say(f"     Mega sees R{r}/L{c}  [keyboard pins {dpin(KB_ROW_PINS.get(r, '?'))} "
                         f"+ {dpin(KB_COL_PINS.get(c, '?'))}]  {mark}")
                if key not in seen:
                    seen.append(key)
            if sys.stdin in select.select([sys.stdin], [], [], 0.1)[0]:
                return sys.stdin.readline().strip().lower(), seen

    def step_scanner(self) -> None:
        keys = keywalk.all_keys()
        self.say("\nScanner test (keyboard -> Mega): every key, top row to bottom row, left to right.")
        self.say("   Press the key shown, then Enter (q + Enter = stop). The typewriter does not")
        self.say("   react meanwhile; the Mega shows which pins it sees.")
        result = keywalk.WalkResult()
        self.link.set_passthrough(False)
        try:
            number = 0
            for row_index, row in enumerate(keywalk.LAYOUT, 1):
                self.say(f"\n   --- keyboard row {row_index} of {len(keywalk.LAYOUT)} ---")
                stop = False
                for wk in row:
                    number += 1
                    r, c = wk.key
                    self.say(f"\n   [{number}/{len(keys)}] {wk.label}   (R{r}/L{c}: keyboard "
                             f"pins {dpin(KB_ROW_PINS[r])} + {dpin(KB_COL_PINS[c])})")
                    self.drain()
                    line, seen = self._read_line_showing_keys(wk)
                    if line == "q":
                        stop = True
                        break
                    if not seen:
                        self.say("     (nothing seen)")
                    result.keyboard.append((wk, seen))
                if stop:
                    break
        finally:
            self.link.set_passthrough(True)

        problems, info = keywalk.analyze_walk(
            result, KB_ROW_PINS, KB_COL_PINS, MB_ROW_PINS, MB_COL_PINS, analyze_keys
        )
        ok = sum(1 for wk, seen in result.keyboard if seen[:1] == [wk.key])
        info.insert(0, f"{ok} of {len(result.keyboard)} keys arrived on the right pins")
        self.say("")
        self.report("scanner", problems, info)

    def _ask_result(self, question: str) -> str:
        """Enter = OK (""), otherwise the answer; r presses RETURN and asks again."""
        while True:
            reply = input(question).strip()
            if reply.lower() != "r":
                return reply
            self.link.tap([keymap.RETURN], 400)

    def step_printer(self) -> None:
        grid = keywalk.print_grid()
        self.say("\nPrinter test (Mega -> typewriter).")
        self.say("   Paper in, typewriter ON, carriage at the left margin. Do not type.")
        self.say("   Part 1: the Mega prints every character key, one line per keyboard row.")
        self.say("   Part 2: the function keys, one by one.")
        self.say("   Part 3 (optional): the matrix positions without a key.")
        input("   Press Enter to start...")
        result = keywalk.WalkResult()

        # part 1: the grid, compared later (or photographed)
        self.link.tap([keymap.RETURN], 400)
        for row in grid:
            for i, wk in enumerate(row):
                for tap in wk.tap_sequence():
                    self.link.tap(list(tap), 250)
                if i < len(row) - 1:
                    for _ in keywalk.GRID_SEPARATOR:
                        self.link.tap([keymap.SPACE], 150)
            self.link.tap([keymap.RETURN], 400)
        self.link.tap([keymap.RETURN], 400)
        reference = keywalk.grid_reference(grid, MB_ROW_PINS, MB_COL_PINS)
        self.say("")
        for line in reference:
            self.say("   " + line)
        self.say("   (Each character key is printed once, separated by two spaces; ´ comes with")
        self.say("   a space. Odd strikes or missing characters point at the pins in the table.)")
        input("\n   Take a photo of the page if you like, then press Enter for part 2...")

        # part 2: keys without a character
        self.say("   For each key: Enter = it did that, otherwise type what it did instead")
        self.say("   (e.g. 'beep', 'nothing'); r = Mega presses RETURN, q = stop.")
        stopped = False
        for wk in keywalk.function_keys():
            r, c = wk.key
            self.say(f"\n   {wk.label}   (R{r}/L{c}: mainboard D{MB_ROW_PINS[r]} + D{MB_COL_PINS[c]})")
            if wk.risky and self.ask(f"     Let the Mega press it ({wk.expect})?") != "y":
                continue
            for tap in wk.tap_sequence():
                self.link.tap(list(tap), 400)
            reply = self._ask_result(f"     Should: {wk.expect}.\n     Enter = OK, else what it did: ")
            if reply.lower() == "q":
                stopped = True
                break
            result.typewriter.append((wk, reply))

        # part 3: matrix positions without a key (column 6 is never scanned)
        free = [(r, c) for r, c in keywalk.free_positions() if c != 6]
        if not stopped and self.ask(
            f"\n   Also press the {len(free)} matrix positions without a key (every row pin "
            f"against every column pin)?"
        ) == "y":
            for r, c in free:
                self.say(f"\n   R{r}/L{c}  (mainboard D{MB_ROW_PINS[r]}+D{MB_COL_PINS[c]})")
                try:
                    self.link.tap([(r, c)], 400)
                except LinkError as exc:
                    self.say(f"     could not press it: {exc}")
                    continue
                what = self._ask_result("     Enter = nothing happened, otherwise what happened "
                                        "(r = RETURN, q = stop): ")
                if what.lower() == "q":
                    break
                result.free.append(((r, c), what))

        problems, info = keywalk.analyze_walk(
            result, KB_ROW_PINS, KB_COL_PINS, MB_ROW_PINS, MB_COL_PINS, analyze_keys
        )
        info.insert(0, "Character keys: compare the printed grid with the reference above")
        self.say("")
        self.report("printer", problems, info)

STEPS = ["shorts", "scan", "keyboard", "print", "led"]
EXTRA_STEPS = ["scanner", "printer", "timing", "type", "bridge", "static"]  # only when named

# Timing experiment (minimal firmware, command D): which press timing
# makes the typewriter read the keys right? (label, delay_us, hold_us,
# presses, push_pull); hold 0 = until the column rises.
TIMING_VARIANTS = [
    ("as now: press at strobe start, release at strobe end, 2x", 0, 0, 2, 0),
    ("release 120 us after strobe start", 0, 120, 2, 0),
    ("release 100 us after strobe start", 0, 100, 2, 0),
    ("release 80 us after strobe start", 0, 80, 2, 0),
    ("release 60 us after strobe start", 0, 60, 2, 0),
    ("pressed 1x", 0, 0, 1, 0),
    ("pressed 3x", 0, 0, 3, 0),
    ("rows driven high when released (original project)", 0, 0, 2, 1),
]
# Earlier run: pressing 30 us late or releasing after 40 us printed nothing,
# so the typewriter reads the rows somewhere between ~10 and ~80 us.
TIMING_TEXT = "1234567890"


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="Check the typewriter wiring step by step")
    p.add_argument("steps", nargs="*", metavar="STEP",
                   help=f"steps to run (default: {', '.join(STEPS)}; "
                        f"also available: {', '.join(EXTRA_STEPS)})")
    p.add_argument("--device", default="auto", help="serial port of the Mega (%(default)s)")
    a = p.parse_args(argv)
    steps = a.steps or STEPS
    unknown = [s for s in steps if s not in STEPS + EXTRA_STEPS]
    if unknown:
        p.error(f"unknown step(s): {', '.join(unknown)}")

    try:
        active = subprocess.run(["systemctl", "is-active", "--quiet", "typewriterd"]).returncode
    except FileNotFoundError:
        active = 1
    if active == 0:
        sys.exit("typewriterd is running and holds the serial port. Stop it first:\n"
                 "  sudo systemctl stop typewriterd")

    events: queue.Queue = queue.Queue()
    try:
        device = resolve_device(a.device)
        print(f"Connecting to the Mega on {device} ...")
        link = Link.open(
            device,
            on_key=lambda down, key: events.put(("D" if down else "U", key)),
            on_caps=lambda on: events.put(("C", on)),
        )
    except Exception as exc:
        sys.exit(f"Cannot talk to the Mega: {exc}")

    try:
        status = link.query_status()
        if int(status.get("fw", "0")) < 12:
            sys.exit(f"Firmware {status.get('fw')} is too old for this test (column 7 must be "
                     f"read on D2), flash the current one: cd firmware && pio run -t upload")
        if status.get("minimal") == "1" and set(steps) - {"printer", "timing", "type", "bridge", "static"}:
            sys.exit("The minimal firmware is on the Mega. It can only type (steps 'printer' "
                     "and 'timing'). "
                     "Flash the full one for the other steps: cd firmware && pio run -t upload")
        if "timing" in steps and status.get("minimal") != "1":
            sys.exit("The step 'timing' needs the minimal firmware: "
                     "cd firmware-minimal && pio run -t upload")
        tester = Tester(link, events)
        for step in steps:
            try:
                getattr(tester, f"step_{step}")()
            except LinkError as exc:
                tester.report(step, [f"serial link error: {exc}"])
    except KeyboardInterrupt:
        print("\nAborted.")
        return
    finally:
        try:
            link.set_passthrough(True)
            link.set_led("auto")
        except LinkError:
            pass
        link.close()

    print("\n" + "=" * 70)
    if tester.info:
        print("Measurements:")
        for line in tester.info:
            print(f" - {line}")
    if tester.problems:
        print("Problems found:")
        for problem in tester.problems:
            print(f" - {problem}")
    else:
        print("No problems found.")


if __name__ == "__main__":
    main()
