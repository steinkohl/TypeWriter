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
MB_COL_PINS_NORMAL = {0: 53, 1: 52, 2: 51, 3: 50, 4: 10, 5: 11, 6: 12, 7: 13, 8: 15, 9: 14}
MB_COL_PINS: dict = dict(MB_COL_PINS_NORMAL)
MAINBOARD_SWAP: tuple[int, int] | None = None
KB_ROW_PINS_NORMAL = {0: 37, 1: 36, 2: 35, 3: 34, 6: 33, 7: 32, 8: 31, 9: 30}
KB_COL_PINS_NORMAL = {c: 49 - c for c in range(10)}
# keyboard plug turned by 180° and the firmware told so (K 1)
KB_ROW_PINS_ROTATED = {0: 40, 1: 41, 2: 42, 3: 43, 6: 46, 7: 47, 8: 48, 9: 49}
KB_COL_PINS_ROTATED = {0: 30, 1: 31, 2: 32, 3: 33, 4: 39, 5: "GND", 6: 34, 7: 35, 8: 36, 9: 37}

KB_ROW_PINS: dict = {}
KB_COL_PINS: dict = {}
PIN_NAMES: dict = {}
KEYBOARD_ROTATED = False


def use_keyboard_wiring(rotated: bool) -> None:
    """Switch the keyboard pin tables to what the firmware uses (status kb=)."""
    global KEYBOARD_ROTATED
    KEYBOARD_ROTATED = rotated
    KB_ROW_PINS.clear()
    KB_ROW_PINS.update(KB_ROW_PINS_ROTATED if rotated else KB_ROW_PINS_NORMAL)
    KB_COL_PINS.clear()
    KB_COL_PINS.update(KB_COL_PINS_ROTATED if rotated else KB_COL_PINS_NORMAL)
    PIN_NAMES.clear()
    for r, p in MB_ROW_PINS.items():
        PIN_NAMES[p] = f"Mainboard R{r}"
    for c, p in MB_COL_PINS.items():
        PIN_NAMES[p] = f"Mainboard L{c}"
    for r, p in KB_ROW_PINS.items():
        PIN_NAMES[p] = f"Keyboard R{r}"
    for c, p in KB_COL_PINS.items():
        PIN_NAMES[p] = f"Keyboard L{c}"


use_keyboard_wiring(False)


def use_mainboard_swap(pair: tuple[int, int] | None) -> None:
    """Mainboard column wires swapped in the firmware (status mbswap=, command Y)."""
    global MAINBOARD_SWAP
    MAINBOARD_SWAP = pair
    MB_COL_PINS.clear()
    MB_COL_PINS.update(MB_COL_PINS_NORMAL)
    if pair:
        a, b = pair
        MB_COL_PINS[a], MB_COL_PINS[b] = MB_COL_PINS_NORMAL[b], MB_COL_PINS_NORMAL[a]
    use_keyboard_wiring(KEYBOARD_ROTATED)  # rebuild PIN_NAMES


def parse_swap(value: str | None) -> tuple[int, int] | None:
    if value and len(value) == 2 and value.isdigit() and value[0] != value[1]:
        return int(value[0]), int(value[1])
    return None


def detected_swap(scan: dict[str, str]) -> tuple[int, int] | None:
    """Two mainboard column wires on each other's pins, as seen in the strobe order."""
    cycle = _cycle([int(ch) for ch in scan.get("order", "")])
    wrong = {p: m for p, m in _column_wiring(cycle).items() if p != m} if cycle else {}
    if len(wrong) == 2:
        (a, b), (c, d) = sorted(wrong.items())
        if a == d and b == c:
            return a, b
    return None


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
            if PIN_NAMES.get(a, "").startswith("Keyboard R") and PIN_NAMES.get(b, "").startswith(
                "Keyboard L"
            ):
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
        info.append("Strobe order: " + " ".join(f"L{c}" for c in cycle))
        mapping = _column_wiring(cycle)
        wrong = {phys: mega for phys, mega in mapping.items() if phys != mega}
        if wrong:
            moves = "; ".join(
                f"Mainboard L{phys} is wired to D{MB_COL_PINS[mega]} (belongs on "
                f"D{MB_COL_PINS[phys]})"
                for phys, mega in sorted(wrong.items(), reverse=True)
            )
            hint = ""
            if detected_swap(scan):
                a, b = detected_swap(scan)
                hint = (f" Swap the two wires, or let the firmware swap them "
                        f"(Y {a}{b}, the test offers it).")
            problems.append(
                "The typewriter strobes its columns from L9 down to L0, the Mega sees them "
                f"in another order. Most likely: {moves}.{hint}"
            )
    return problems, info


def _column_wiring(cycle: list[int]) -> dict[int, int]:
    """Best guess which physical column arrives on which Mega column input.

    The typewriter strobes L9 -> L0 (possibly skipping one, usually L6, which
    has no keys). Tries every alignment of the seen cycle and keeps the one
    with the most columns on their intended pin.
    """
    best: tuple[int, bool, dict[int, int]] | None = None
    if len(cycle) not in (9, 10) or len(set(cycle)) != len(cycle):
        return {}
    skips = [None] if len(cycle) == 10 else list(range(10))
    for skip in skips:
        phys = [c for c in range(9, -1, -1) if c != skip]
        for r in range(len(cycle)):
            mapping = dict(zip(phys, cycle[r:] + cycle[:r]))
            score = sum(p == m for p, m in mapping.items())
            candidate = (score, skip == 6, mapping)
            if best is None or candidate[:2] > best[:2]:
                best = candidate
    return best[2] if best else {}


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
        if KEYBOARD_ROTATED:
            return [
                "The keyboard is rotated by 180° compared to what the firmware expects: the "
                "firmware is set to the rotated keyboard plug (K 1), but the plug is connected "
                "the normal way. Switch the firmware back with K 0."
            ]
        return [
            "The keyboard plug is connected rotated by 180°: keyboard column L<n> arrives as "
            "row R<9-n> and keyboard row R<n> as column L<9-n> (both keyboard connectors "
            "swapped and mirrored). Turn the keyboard connector around, or swap the wires: "
            "keyboard left pin 0 belongs to D49, left pin 9 to D40, right pin 0 to D37, right "
            "pin 9 to D30. That also puts the keyboard's GND and LED pins (right 4/5) on the "
            "right wires again. Or leave the wires and let the firmware handle the rotated "
            "plug (K 1)."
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
        scan = self.link.scan_diag(500)
        problems, info = analyze_scan(scan)
        pair = detected_swap(scan)
        if pair:
            a, b = pair
            if MAINBOARD_SWAP is None:
                new, question = pair, (f"   Let the firmware swap mainboard L{a} and L{b} "
                                       f"(no rewiring)?")
            elif set(MAINBOARD_SWAP) == set(pair):
                new, question = None, (f"   The firmware already swaps L{a}/L{b}, so the wires "
                                       f"are right now. Switch the software swap off?")
            else:
                new, question = None, ""
            if question and self.ask(question) == "y":
                self.link.set_column_swap(new)
                use_mainboard_swap(new)
                problems = [p for p in problems if "another order" not in p] + [
                    "Firmware column swap changed (kept in the Mega's EEPROM): run this "
                    "step again"
                ]
        self.report("scan", problems, info)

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
        self.report("keyboard", self.offer_rotation(analyze_keys(results)))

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


    def offer_rotation(self, problems: list[str]) -> list[str]:
        """If the keyboard arrived rotated, offer to switch the firmware over."""
        if not any("rotated by 180" in p for p in problems):
            return problems
        target = not KEYBOARD_ROTATED
        question = (
            "   The keyboard arrives rotated by 180°. Let the firmware use the rotated plug "
            "wiring (no rewiring needed)?" if target else
            "   The firmware is set to the rotated plug, but the keyboard is wired normally. "
            "Switch the firmware back to the normal wiring?"
        )
        if self.ask(question) != "y":
            return problems
        self.link.set_keyboard_rotated(target)
        use_keyboard_wiring(target)
        self.say("   Done (kept in the Mega's EEPROM). Run this step again to check.")
        return [p for p in problems if "rotated by 180" not in p] + [
            f"Firmware switched to the {'rotated' if target else 'normal'} keyboard wiring "
            f"(K {int(target)}): run the step again"
        ]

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
        self.report("scanner", self.offer_rotation(problems), info)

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
EXTRA_STEPS = ["scanner", "printer"]  # key-by-key, only when named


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
        if int(status.get("fw", "0")) < 5:
            sys.exit(f"Firmware {status.get('fw')} is too old for this test, flash the current "
                     f"one: cd firmware && pio run -t upload")
        use_keyboard_wiring(status.get("kb") == "1")
        use_mainboard_swap(parse_swap(status.get("mbswap")))
        if KEYBOARD_ROTATED:
            print("Keyboard wiring: rotated plug (firmware K 1)")
        if MAINBOARD_SWAP:
            print(f"Mainboard columns L{MAINBOARD_SWAP[0]}/L{MAINBOARD_SWAP[1]} swapped "
                  f"in the firmware (Y {MAINBOARD_SWAP[0]}{MAINBOARD_SWAP[1]})")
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
