"""typewriter-testpage - a test page for DIN A4 or DIN A3 paper.

The page shows whether the text fits the sheet (rulers across the full line
width, numbered lines down to the last line that fits), whether every
character of the daisy wheel prints right, and bold / underline.

Sizes: the typewriter types ``pitch`` characters per inch (10, 12 or 15, set
on the machine) and 6 lines per inch. The page is laid out for the given
margins; the left margin itself is set on the typewriter (the text starts
where the carriage starts). typewriterd puts an empty line before every job
(--no-leading-newline switches that off), which shifts everything down by one.

--howto types a page for visitors instead: how to talk to the typewriter, in
German and English, to lay next to the machine.
"""

from __future__ import annotations

import argparse
import datetime
import socket
import sys

from . import art, keymap

MM_PER_INCH = 25.4
LINES_PER_INCH = 6
PAPER_MM = {"a4": (210, 297), "a3": (297, 420)}  # portrait: width, height

BOLD = "\x0e"  # bold on/off (keymap.FUNCTIONS)
UNDERLINE = "\x0f"  # underline on/off

PANGRAMS = [
    "Zwölf Boxkämpfer jagen Viktor quer über den großen Sylter Deich.",
    "Falsches Üben von Xylophonmusik quält jeden größeren Zwerg.",
    "The quick brown fox jumps over the lazy dog.",
    "Portez ce vieux whisky au juge blond qui fume. Là, où, déjà, fête, côté.",
]


def page_size(paper: str, pitch: int, margin_mm: tuple[float, float, float, float]
              ) -> tuple[int, int]:
    """Characters per line and lines per page for the paper and margins
    (left, right, top, bottom in mm)."""
    width_mm, height_mm = PAPER_MM[paper]
    left, right, top, bottom = margin_mm
    cols = int((width_mm - left - right) / MM_PER_INCH * pitch)
    lines = int((height_mm - top - bottom) / MM_PER_INCH * LINES_PER_INCH)
    return cols, lines


def ruler(width: int) -> str:
    """....+....1....+....2 ... exactly ``width`` characters."""
    out = []
    for i in range(1, width + 1):
        if i % 10 == 0:
            out.append(str(i // 10 % 10))
        elif i % 5 == 0:
            out.append("+")
        else:
            out.append(".")
    return "".join(out)


def charset() -> list[str]:
    """Every character the typewriter can print, grouped."""
    base = "".join(ch for ch in keymap.BASE if ch != " ")
    shifted = "".join(ch for ch in keymap.SHIFTED if not ch.isalpha() or ch in "ÄÖÜ")
    upper = "".join(ch for ch in keymap.SHIFTED if ch.isalpha() and ch not in "ÄÖÜ")
    coded = "".join(keymap.CODED)
    accents = "éèêáàâóòôúùûíìî ÉÈÊ"
    return [base, upper, shifted + " " + coded, accents]


def _wrap(text: str, width: int) -> list[str]:
    words, lines, line = text.split(" "), [], ""
    for w in words:
        while len(w) > width:  # a group of characters longer than the line
            if line:
                lines.append(line)
                line = ""
            lines.append(w[:width])
            w = w[width:]
        if not line:
            line = w
        elif len(line) + 1 + len(w) <= width:
            line += " " + w
        else:
            lines.append(line)
            line = w
    if line:
        lines.append(line)
    return lines


def build(paper: str = "a4", pitch: int = 10,
          margin_mm: tuple[float, float, float, float] = (20, 15, 20, 20),
          date: str | None = None, feed: bool = True) -> str:
    cols, rows = page_size(paper, pitch, margin_mm)
    if cols < 30 or rows < 20:
        raise ValueError("page too small for the test page")
    date = date or datetime.date.today().isoformat()
    head: list[str] = []
    head.append(f"TEST PAGE  DIN {paper.upper()}  {pitch} cpi  {cols} x {rows}"[:cols])
    head.append(f"Panasonic KX-R191  {date}  margins L{margin_mm[0]:g} R{margin_mm[1]:g} "
                f"T{margin_mm[2]:g} B{margin_mm[3]:g} mm"[:cols])
    head.append("")
    head.append(ruler(cols))
    head.append("")
    head.append("Characters:")
    for group in charset():
        head += _wrap(group, cols)
    head.append("")
    for p in PANGRAMS:
        head += _wrap(p, cols)
    head.append("")
    head.append(f"Normal, {BOLD}bold{BOLD}, {UNDERLINE}underlined{UNDERLINE}, "
                f"{BOLD}{UNDERLINE}both{UNDERLINE}{BOLD}.")
    head.append("")
    head.append(("H" * cols))
    head.append(("0123456789" * (cols // 10 + 1))[:cols])
    head.append("")

    # numbered lines down to the last one that fits, closing ruler at the end
    body: list[str] = []
    remaining = rows - len(head) - 2
    for _ in range(max(remaining, 0)):
        n = len(head) + len(body) + 1
        label = f"{n:3d} "
        body.append(label + " " * (cols - len(label) - 4) + f" {n:3d}")
    tail = [ruler(cols), f"LAST LINE {rows}: everything above must be on the sheet."[:cols]]
    text = "\n".join(head + body + tail) + "\n"
    if feed:
        text += "\x0c"
    return text


# (keys, German, English); the keys are those of daemon.py
HOWTO_KEYS = [
    ("CODE + A", "Plaudern auf Deutsch", "chat in German"),
    ("CODE + S", "Plaudern auf Englisch", "chat in English"),
    ("CODE + F", "Fragen zu Projekten (Englisch)", "ask about the projects"),
    ("CODE", "Antwort abbrechen", "stop the answer"),
    ("CODE + N", "neues Blatt ist eingelegt", "new sheet is in place"),
    ("CODE + Q", "Schluss, nur noch tippen", "quit, just a typewriter"),
]
HOWTO_TEXT = [
    ("SO GEHT ES", [
        "CODE gedrückt halten und A antippen. Die Maschine begrüßt dich.",
        "Eine Zeile tippen, dann RETURN drücken.",
        "Warten. Wackelt der Wagen, denkt sie nach. Solange sie denkt und tippt, "
        "ist die Tastatur gesperrt.",
        "Antworten, widersprechen, weiterstreiten. Für die Nächsten wieder CODE + A.",
    ], 'Sie malt auch: "Welche Motive hast du?" oder "Male mir eine Rakete".'),
    ("HOW IT WORKS", [
        "Hold CODE and tap S. The machine greets you.",
        "Type one line, then press RETURN.",
        "Wait. If the carriage wiggles, it is thinking. The keyboard is locked while it "
        "thinks and types.",
        "Answer, disagree, argue on. For the next visitor press CODE + S again.",
    ], 'It also draws: "What can you draw?" or "Draw me a rocket".'),
]
HOWTO_PAPER = [
    "Blatt voll? Neues von Hand einlegen, Wagen an den Zeilenanfang, CODE + N.",
    "Sheet full? Put in a new one by hand, carriage to the start of the line, CODE + N.",
]
HOWTO_END = [
    "Das Sprachmodell läuft in der Maschine, ohne Internet. Es irrt sich gern.",
    "The language model runs inside the machine, offline. It is often wrong.",
]


def build_howto(paper: str = "a4", pitch: int = 10,
                margin_mm: tuple[float, float, float, float] = (20, 15, 20, 20),
                feed: bool = True) -> str:
    """How to talk to the typewriter, for visitors."""
    cols, rows = page_size(paper, pitch, margin_mm)
    width = min(cols, 70)  # longer lines are hard to read, and typewriterd wraps them
    if width < 60:
        raise ValueError("page too small for the how-to page")
    lines = art.banner("HOW TO", width, stretch=True).split("\n")
    lines += ["", f"{BOLD}{'SCHREIBMASCHINE'.center(width).rstrip()}{BOLD}", ""]
    for title, steps, extra in HOWTO_TEXT:
        lines.append(f"{BOLD}{title}{BOLD}")
        for n, step in enumerate(steps, 1):
            first, *rest = _wrap(step, width - 3)
            lines += [f"{n}. {first}"] + ["   " + line for line in rest]
        lines += _wrap(extra, width) + [""]
    lines.append(f"{BOLD}TASTEN / KEYS{BOLD}")
    for keys, german, english in HOWTO_KEYS:
        lines.append(f"{BOLD}{keys}{BOLD}{' ' * (10 - len(keys))}{german:<32}{english}")
    lines.append("")
    for text in HOWTO_PAPER:
        lines += _wrap(text, width)
    lines.append("")
    for text in HOWTO_END:
        lines += _wrap(text, width)
    if len(lines) > rows:
        raise ValueError("page too small for the how-to page")
    return "\n".join(lines) + "\n" + ("\x0c" if feed else "")


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="Print a test page for DIN A4 or A3 paper")
    p.add_argument("paper", nargs="?", choices=sorted(PAPER_MM), default="a4",
                   help="paper size, portrait (%(default)s)")
    p.add_argument("--pitch", type=int, choices=(10, 12, 15), default=10,
                   help="characters per inch set on the typewriter (%(default)s)")
    p.add_argument("--margins", default="20,15,20,20", metavar="L,R,T,B",
                   help="margins in mm: left, right, top, bottom (%(default)s)")
    p.add_argument("--no-feed", action="store_true", help="do not mark the sheet as full at the end")
    p.add_argument("--howto", action="store_true",
                   help="instead: how to talk to the typewriter, for visitors (German and English)")
    p.add_argument("--stdout", action="store_true", help="only print the page here")
    p.add_argument("--host", default="localhost", help="host running typewriterd (%(default)s)")
    p.add_argument("--port", type=int, default=9100)
    a = p.parse_args(argv)
    try:
        margins = tuple(float(x) for x in a.margins.split(","))
        if len(margins) != 4:
            raise ValueError
    except ValueError:
        p.error("--margins needs four numbers: left,right,top,bottom")
    try:
        page = (build_howto if a.howto else build)(a.paper, a.pitch, margins, feed=not a.no_feed)
    except ValueError as exc:
        p.error(str(exc))

    if a.stdout:
        sys.stdout.write(page.replace(BOLD, "").replace(UNDERLINE, "").replace("\x0c", ""))
        return
    cols, rows = page_size(a.paper, a.pitch, margins)
    print(f"DIN {a.paper.upper()}, {a.pitch} cpi: {cols} characters x {rows} lines.")
    if cols > 70 and not a.howto:
        print(f"Note: typewriterd wraps at --width (default 70). For full lines start it with "
              f"--width {cols} (TYPEWRITERD_OPTS in /etc/default/typewriterd).")
    if a.paper == "a3":
        print("A3 portrait is 297 mm wide: check that the sheet fits the carriage.")
    with socket.create_connection((a.host, a.port), timeout=10) as sock:
        sock.sendall(page.encode("utf-8"))
    print("Sent to the typewriter.")


if __name__ == "__main__":
    main()
