"""Key-by-key tests over the whole keyboard, in the order of the physical
keyboard: top row to bottom row, left to right.

``typewriter-test scanner``: keyboard -> Mega. You press each key and then
Enter; the Mega shows which row and column pins it sees (the typewriter does
not react meanwhile).

``typewriter-test printer``: Mega -> typewriter. The Mega prints every
character key as a grid, one line per keyboard row, so the page can be
compared with the reference (or photographed). The function keys and the
matrix positions without a key are then tried one by one, so every row pin
has been tested against every column pin.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from . import keymap

Key = keymap.Key


@dataclass(frozen=True)
class WalkKey:
    label: str
    key: Key
    expect: str  # what the typewriter should do when the Mega presses it
    taps: tuple[tuple[Key, ...], ...] = ()  # what the Mega presses (default: the key)
    risky: bool = False  # ask before the Mega presses it
    note: str = ""
    printed: str = ""  # character on the paper (character keys only)

    def tap_sequence(self) -> tuple[tuple[Key, ...], ...]:
        return self.taps or ((self.key,),)


def _char(ch: str) -> WalkKey:
    return WalkKey(ch, keymap.BASE[ch], f"prints '{ch}'", printed=ch)


SHIFT_TEST = ((keymap.SHIFT, keymap.BASE["e"]),)

# Keyboard of the KX-R191 (German), row by row as on the machine.
LAYOUT: list[list[WalkKey]] = [
    [
        WalkKey("<|> (margin release)", (1, 0), "margin release: nothing visible"),
        *[_char(c) for c in "1234567890ß"],
        WalkKey("´ (accent key)", keymap.DEAD_ACCENT,
                "dead key: ´ appears together with the following space",
                taps=((keymap.DEAD_ACCENT,), (keymap.SPACE,)), printed="´"),
        WalkKey("← (arrow left)", keymap.CURSOR_LEFT, "carriage moves one step back"),
        WalkKey("PRINT", (9, 1), "PRINT function of the typewriter", risky=True),
    ],
    [
        WalkKey("TAB (->| D TAB)", (3, 2),
                "carriage jumps right to the next tab stop (or the right margin), then the "
                "Mega presses RETURN to bring it back",
                taps=(((3, 2),), (keymap.RETURN,))),
        *[_char(c) for c in "qwertzuiopü+"],
        WalkKey("<x] (correction)", (9, 2), "correction: one step back, may erase"),
    ],
    [
        WalkKey("CAPS LOCK", keymap.CAPS_LOCK,
                "caps lock LED goes on and off again (pressed twice)",
                taps=((keymap.CAPS_LOCK,), (keymap.CAPS_LOCK,))),
        *[_char(c) for c in "asdfghjklöä#"],
        WalkKey("RETURN", keymap.RETURN, "carriage return to a new line"),
    ],
    [
        WalkKey("SHIFT (left)", keymap.SHIFT, "tested as Shift + e: prints 'E'", taps=SHIFT_TEST,
                printed="E"),
        *[_char(c) for c in "yxcvbnm,.-"],
        WalkKey("SHIFT (right)", keymap.SHIFT, "tested as Shift + e: prints 'E'", taps=SHIFT_TEST,
                note="assumed to be on the same pins as the left Shift"),
    ],
    [
        WalkKey("↨ (paper up/down)", (9, 9), "paper feed"),
        WalkKey("CODE", keymap.CODE, "tested as Code + H: half space step",
                taps=((keymap.CODE, keymap.BASE["h"]),)),
        WalkKey("TAB+ / TAB-", (6, 9), "sets a tab stop, nothing printed"),
        WalkKey("SPACE", keymap.SPACE, "one step to the right"),
        WalkKey("QUICK ERASE LINE", (8, 9), "erases the current line!", risky=True),
        WalkKey("RELOC", (9, 8), "relocate: carriage goes back to the last typing position"),
    ],
]

ROWS = [0, 1, 2, 3, 6, 7, 8, 9]


def all_keys() -> list[WalkKey]:
    return [k for row in LAYOUT for k in row]


def print_grid() -> list[list[WalkKey]]:
    """The character keys, one list per keyboard row."""
    return [[k for k in row if k.printed] for row in LAYOUT]


def function_keys() -> list[WalkKey]:
    """Keys that do not print a character (each matrix position once)."""
    printed = {k.key for k in all_keys() if k.printed}
    seen: set[Key] = set()
    keys = []
    for k in all_keys():
        if k.key in printed or k.key in seen:
            continue
        seen.add(k.key)
        keys.append(k)
    return keys


GRID_SEPARATOR = "  "


def grid_reference(grid: list[list[WalkKey]], mb_rows: dict, mb_cols: dict) -> list[str]:
    """What the grid printout should look like, with the pins of every key."""
    lines = ["Expected on the paper:", ""]
    for row in grid:
        lines.append("    " + GRID_SEPARATOR.join(k.printed for k in row))
    lines += ["", "Line  pos  char  key                  mainboard pins"]
    for n, row in enumerate(grid, 1):
        for i, k in enumerate(row, 1):
            r, c = k.key
            label = k.label if k.label != k.printed else ""
            lines.append(f"{n:>4}.{i:<3} R{r}L{c}  {k.printed:<4}  {label:<20} "
                         f"D{mb_rows[r]} + D{mb_cols[c]}")
    return lines


def free_positions() -> list[Key]:
    """Matrix positions without a key on the keyboard."""
    used = {k.key for k in all_keys()}
    return [(r, c) for r in ROWS for c in range(10) if (r, c) not in used]


@dataclass
class WalkResult:
    keyboard: list[tuple[WalkKey, list[Key]]] = field(default_factory=list)
    # (key, what happened instead; "" = it did what it should)
    typewriter: list[tuple[WalkKey, str]] = field(default_factory=list)
    free: list[tuple[Key, str]] = field(default_factory=list)


def _dpin(p) -> str:
    return f"D{p}" if isinstance(p, int) else str(p)


def _line_hints(tested: list[Key], failed: list[Key], rows: dict, cols: dict, side: str) -> list[str]:
    """Name wires on which every tested key failed (at least two keys)."""
    hints = []
    for index, pins, name in ((0, rows, "R"), (1, cols, "L")):
        total = Counter(k[index] for k in tested)
        bad = Counter(k[index] for k in failed)
        for line, n in sorted(bad.items()):
            if n >= 2 and n == total[line]:
                hints.append(f"every key on {side} {name}{line} failed: check the {side} "
                             f"{name}{line} wire on {_dpin(pins[line])}")
    return hints


def analyze_walk(result: WalkResult, kb_rows: dict, kb_cols: dict, mb_rows: dict,
                 mb_cols: dict, analyze_keys) -> tuple[list[str], list[str]]:
    """Returns (problems, information)."""
    problems: list[str] = []
    info: list[str] = []

    # keyboard -> Mega
    pressed = [(wk, seen) for wk, seen in result.keyboard]
    if pressed:
        kb_problems = analyze_keys([(wk.label, wk.key, seen) for wk, seen in pressed])
        notes = {wk.label: wk.note for wk, _ in pressed if wk.note}
        for i, p in enumerate(kb_problems):
            for label, note in notes.items():
                if p.startswith(f"'{label}'"):
                    kb_problems[i] = (f"{p} ({note}; if only this key is off, the keyboard "
                                      f"may simply wire it elsewhere)")
        problems += kb_problems
        if not any("rotated by 180" in p for p in kb_problems):
            failed = [wk.key for wk, seen in pressed if seen[:1] != [wk.key]]
            problems += _line_hints([wk.key for wk, _ in pressed], failed, kb_rows, kb_cols,
                                    "keyboard")

    # Mega -> typewriter
    tested = list(result.typewriter)
    for wk, what in tested:
        if what:
            r, c = wk.key
            instead = "" if what == "n" else f", did instead: {what}"
            problems.append(
                f"Typewriter did not do it for '{wk.label}' (R{r}/L{c}, mainboard pins "
                f"D{mb_rows[r]} and D{mb_cols[c]}): expected {wk.expect}{instead}"
            )
    failed = [wk.key for wk, what in tested if what]
    problems += _line_hints([wk.key for wk, _ in tested], failed, mb_rows, mb_cols, "mainboard")
    if tested:
        info.append(f"{len(tested) - len(failed)} of {len(tested)} keys worked on the typewriter")

    # positions without a key
    for (r, c), what in result.free:
        if what:
            info.append(f"R{r}/L{c} (no key on the keyboard, D{mb_rows[r]}/D{mb_cols[c]}) "
                        f"did: {what}")
    return problems, info
