"""Pictures made of type: images, 40C3 motifs and big lettering.

    typewriter-art rocket                    # show it in the terminal
    typewriter-art rocket --print            # type it
    typewriter-art logo --width 60 --fill MODELCITIZENS --print
    typewriter-art photo.png --width 70      # any image file
    typewriter-art --text C3SPACE            # big letters

Every cell of the picture is compared with the shapes of the characters on
the daisy wheel (motifs/glyphs.txt: how much ink a character puts where), so
edges come out as edges, not just as light and dark.

The motifs are from the 40C3 style guide (CC0 1.0, events.ccc.de/congress/
2026/infos/styleguide); the satellite is our own. The logos of BEECON, the
Libre Space Foundation and SIDLOC belong to their projects.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from . import cli

CELL_W, CELL_H = 6, 10  # grid in which shapes are compared
GAIN = 2.4  # the blackest characters cover about 40 % of their cell: count that as black
LINES_PER_INCH = 6


@dataclass(frozen=True)
class Motif:
    title: str
    english: str
    words: str  # what people may call it (regular expression)
    width: int  # characters, a good small size

    def name(self, language: str = "de") -> str:
        return self.english if language == "en" else self.title


MOTIFS: dict[str, Motif] = {
    "logo": Motif("das Logo des 40C3", "the logo of the 40C3",
                  r"40c3|congress|kongress|würfel|cube|"
                  r"(?:das|dein|euer|ein|the|your|a)\s+logo(?=\W*(?:malen|zeichnen|drucken|$))", 36),
    "beecon": Motif("das Logo von BEECON", "the BEECON logo", r"beecon\w*|biene\w*|bees?", 60),
    "lsf": Motif("das Logo der Libre Space Foundation", "the logo of the Libre Space Foundation",
                  r"libre\s*space\w*|lsf", 52),
    "sidloc": Motif("das Logo von SIDLOC", "the SIDLOC logo", r"sidloc\w*", 66),
    "esd": Motif("das ESD-Warnzeichen", "the ESD warning sign",
                  r"esd\w*|warnzeichen|warnschild|elektrostat\w*", 44),
    "rocket": Motif("eine Rakete", "a rocket",
                  r"rakete\w*|rocket\w*|raumschiff\w*|spaceship\w*", 26),
    "satellite": Motif("ein Satellit", "a satellite",
                  r"satellit\w*|satellite\w*|cubesat\w*|beesat\S*|sonde|probe", 44),
    "star": Motif("ein Stern", "a star", r"sterne?|stars?", 28),
    "cat": Motif("eine sitzende Katze", "a sitting cat", r"kater|sitzende katze|sitting cat", 34),
    "kitty": Motif("ein Katzenkopf", "a cat's head", r"katzen?\w*|kätzchen|cats?|kitty|kitten", 40),
    "maneki": Motif("eine Winkekatze", "a lucky cat",
                  r"winkekatze\w*|glückskatze\w*|maneki\S*|lucky cat", 40),
    "unicorn": Motif("ein Pferdekopf", "a horse's head", r"pferd\w*|horse|zebra", 44),
    "mona": Motif("Mona (das Einhorn)", "Mona (the unicorn)", r"mona|einhorn\w*|unicorns?", 44),
    "bep": Motif("bep (der Erzfeind von bip)", "bep (the arch enemy of bip)", r"bep", 34),
    "bip": Motif("bip (das Platinenwesen)", "bip (the circuit board creature)",
                  r"bip|platine\w*|circuit", 48),
    "adam": Motif("Adam (das Dreieck)", "Adam (the triangle)", r"adam|dreieck|triangle", 40),
    "barbara": Motif("Barbara (der Kreis)", "Barbara (the circle)", r"barbara|kreis|circle", 40),
    "heart": Motif("ein Herz", "a heart", r"herz\w*|hearts?", 26),
    "phone": Motif("ein Telefon", "a telephone", r"telefon\w*|(?:tele)?phone", 44),
    "mate": Motif("eine Flasche Mate", "a bottle of Mate", r"mate|flasche|bottle|getränk", 14),
    "tv": Motif("ein Fernseher", "a television set", r"fernseher|tv|television", 36),
    "shark": Motif("ein Hai", "a shark", r"hai|haifisch|shark", 38),
    "skull": Motif("ein Posthorn mit Totenkopf", "a post horn with a skull",
                  r"totenkopf|schädel|skull|posthorn|pirat\w*", 44),
    "person": Motif("ein Pixelmännchen", "a pixel person", r"männchen|mensch|person|human", 22),
    "glasses": Motif("eine Schutzbrille", "safety goggles", r"\w*brille|goggles|glasses", 54),
    "robot": Motif("ein Roboter", "a robot", r"roboter\w*|robots?", 20),
}

_DRAW = re.compile(
    r"^\s*(?:bitte\s+)?mal\b|\b(?:male|malen|malst|zeichne\w*|draw|paint|sketch|ascii\S*|bild|"
    r"picture)\b"
    r"|\b(?:zeig\w*|druck\w*|tipp\w*|show|print|type)\b.*logos?\b", re.IGNORECASE)


# Orders like "Print the lucky cat", "Kannst du mir eine Rakete drucken?"
_POLITE = (r"^\W*(?:(?:please|bitte|now|jetzt|and|und|can you|could you|would you|kannst du|"
           r"könntest du)\s+)*")
_PRINT = re.compile(
    _POLITE + r"(?:print|druck\w*)\b|^\W*(?:bitte\s+)?(?:kannst|könntest)\s+du\b.*\bdrucken\b",
    re.IGNORECASE)
# These say less: only with the name of a motif, and "Show me how a satellite
# works" is a question. Logos need the word "logo" here (see _DRAW), because
# "Show me BEECON" may ask for the project.
_SHOW = re.compile(_POLITE + r"(?:show|give|type|make|zeig\w*|gib|tipp\w*|mach\w*)\b"
                   r"(?!.*\b(?:how|what|why|where|when|who|wie|was|warum|wo|wann|wer|about|über)\b)",
                   re.IGNORECASE)
_LOGOS = ("logo", "beecon", "lsf", "sidloc", "esd")


def _named(text: str) -> str | None:
    """The motif whose name is in the text; "the 40C3 lucky cat" is the cat."""
    for name in sorted(MOTIFS, key=lambda n: (n == "logo") - (n == "maneki")):
        if re.search(rf"\b(?:{MOTIFS[name].words})\b", text, re.IGNORECASE):
            return name
    return None


def wants_picture(text: str) -> bool:
    if _DRAW.search(text) or _PRINT.search(text):
        return True
    return bool(_SHOW.search(text)) and (_named(text) or "logo") not in _LOGOS


_LIST = re.compile(
    r"\b(?:motive|motifs?)\b"
    r"|\b(?:welche|was für|which|what)\s+(?:\w+\s+)?(?:bilder|pictures|drawings|ascii\S*)\b"
    r"|\bwas\s+(?:\w+\s+){0,3}(?:malen|zeichnen)\b|\bwhat\s+(?:\w+\s+){0,3}(?:draw|paint)\b"
    r"|\bkannst du\s+(?:auch\s+)?(?:bilder\s+|was\s+|etwas\s+)?(?:malen|zeichnen)\b"
    r"|\bcan you\s+(?:draw|paint)(?:\s+(?:pictures|something|anything))?\s*\?",
    re.IGNORECASE)


def wants_list(text: str) -> bool:
    """Somebody asks what there is: "Welche Motive kannst du malen?\""""
    return bool(_LIST.search(text)) and not requested(text)


def requested(text: str) -> str | None:
    """The motif somebody asks for: "Male mir eine Rakete" -> "rocket"."""
    return _named(text) if wants_picture(text) else None


# --- pictures ---------------------------------------------------------------
def _blur(cell) -> list[float]:
    """Soften a cell a little: a line that is slightly off still counts."""
    out = []
    for y in range(CELL_H):
        for x in range(CELL_W):
            total = weight = 0.0
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    k = (2 - abs(dx)) * (2 - abs(dy))
                    weight += k
                    if 0 <= x + dx < CELL_W and 0 <= y + dy < CELL_H:
                        total += k * cell[(y + dy) * CELL_W + x + dx]
            out.append(total / weight)
    return out


def _load_glyphs() -> dict[str, list[float]]:
    text = resources.files("typewriter").joinpath("motifs/glyphs.txt").read_text("utf-8")
    return {line[0]: [min(1.0, GAIN * v) for v in _blur([int(h, 16) / 15 for h in line[2:]])]
            for line in text.splitlines()}


_glyphs: dict[str, list[float]] = {}


def convert(image, width: int, pitch: int = 10, fill: str = "", invert: bool = False) -> str:
    """A Pillow image as text. ``fill``: black areas spell out this text."""
    from PIL import Image, ImageOps

    if not _glyphs:
        _glyphs.update(_load_glyphs())
    if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
        image = image.convert("RGBA")
        paper = Image.new("RGBA", image.size, "white")
        image = Image.alpha_composite(paper, image)
    image = ImageOps.exif_transpose(image).convert("L")
    if invert:
        image = ImageOps.invert(image)
    rows = max(1, round(width * image.height / image.width * LINES_PER_INCH / pitch))
    image = image.resize((width * CELL_W, rows * CELL_H), Image.Resampling.BOX)
    pixels = image.load()
    best: dict[tuple, str] = {}
    lines, filled = [], 0
    for row in range(rows):
        line = ""
        for col in range(width):
            cell = tuple(round((255 - pixels[col * CELL_W + x, row * CELL_H + y]) / 64)
                         for y in range(CELL_H) for x in range(CELL_W))
            if fill and sum(cell) >= 0.93 * 4 * len(cell):
                line += fill[filled % len(fill)]
                filled += 1
                continue
            if cell not in best:
                target = _blur([v / 4 for v in cell])
                best[cell] = min(_glyphs, key=lambda c: sum(
                    (a - b) ** 2 for a, b in zip(target, _glyphs[c])))
            line += best[cell]
        lines.append(line.rstrip())
    while lines and not lines[0]:
        lines.pop(0)
    return "\n".join(lines).rstrip("\n")


def motif(name: str, width: int = 0, **options) -> str:
    from PIL import Image

    with resources.files("typewriter").joinpath(f"motifs/{name}.png").open("rb") as f:
        return convert(Image.open(f), width or MOTIFS[name].width, **options)


# --- big letters ------------------------------------------------------------
_FONT = {  # 5 x 7, one number per row
    "A": "14 17 17 31 17 17 17", "B": "30 17 17 30 17 17 30", "C": "14 17 16 16 16 17 14",
    "D": "30 17 17 17 17 17 30", "E": "31 16 16 30 16 16 31", "F": "31 16 16 30 16 16 16",
    "G": "14 17 16 23 17 17 14", "H": "17 17 17 31 17 17 17", "I": "31 4 4 4 4 4 31",
    "J": "7 2 2 2 2 18 12", "K": "17 18 20 24 20 18 17", "L": "16 16 16 16 16 16 31",
    "M": "17 27 21 21 17 17 17", "N": "17 25 25 21 19 19 17", "O": "14 17 17 17 17 17 14",
    "P": "30 17 17 30 16 16 16", "Q": "14 17 17 17 21 18 13", "R": "30 17 17 30 20 18 17",
    "S": "15 16 16 14 1 1 30", "T": "31 4 4 4 4 4 4", "U": "17 17 17 17 17 17 14",
    "V": "17 17 17 17 17 10 4", "W": "17 17 17 21 21 27 17", "X": "17 17 10 4 10 17 17",
    "Y": "17 17 10 4 4 4 4", "Z": "31 1 2 4 8 16 31", "0": "14 17 19 21 25 17 14",
    "1": "4 12 20 4 4 4 31", "2": "14 17 1 2 4 8 31", "3": "30 1 1 14 1 1 30",
    "4": "2 6 10 18 31 2 2", "5": "31 16 30 1 1 17 14", "6": "6 8 16 30 17 17 14",
    "7": "31 1 2 4 8 8 8", "8": "14 17 17 14 17 17 14", "9": "14 17 17 15 1 2 12",
    "Ä": "17 0 14 17 31 17 17", "Ö": "17 0 14 17 17 17 14", "Ü": "17 0 17 17 17 17 14",
    " ": "0 0 0 0 0 0 0", ".": "0 0 0 0 0 12 12", ",": "0 0 0 0 12 4 8", "!": "4 4 4 4 4 0 4",
    "?": "14 17 1 2 4 0 4", "-": "0 0 0 31 0 0 0", "_": "0 0 0 0 0 0 31", "+": "0 4 4 31 4 4 0",
    "/": "1 1 2 4 8 16 16", ":": "0 12 12 0 12 12 0", "#": "10 10 31 10 31 10 10",
}


# Which of the 5 columns / 7 rows of a letter get the extra characters when it
# is not stretched by a whole number: the strokes at the edges first.
_EXTRA = {
    5: ((), (2,), (0, 4), (0, 2, 4), (0, 1, 3, 4)),
    7: ((), (3,), (0, 6), (0, 3, 6), (0, 1, 5, 6), (0, 1, 3, 5, 6), (0, 1, 2, 4, 5, 6)),
}


def _spread(dots: int, size: int) -> list[int]:
    """How often to repeat each of ``dots`` columns or rows to fill ``size``."""
    times, rest = divmod(max(size, dots), dots)
    return [times + (i in _EXTRA[dots][rest]) for i in range(dots)]


def banner(text: str, width: int = 70, fill: str = "", stretch: bool = False,
           height: int = 7) -> str:
    """Big letters, made of the text itself unless ``fill`` is given.

    ``width`` is the limit; with ``stretch`` every line is exactly that wide:
    all letters get the same width, what is left goes between them.
    """
    text = text.upper().replace("ß", "SS").replace("ẞ", "SS")
    fill = (fill or text).replace(" ", "") or "#"
    out: list[str] = []
    for word_line in _wrap(text.split(), width):
        glyphs = [[int(n) for n in _FONT.get(c, _FONT["?"]).split()] for c in word_line]
        count = len(glyphs)
        gaps = [2 if count * 12 - 2 <= width else 1] * (count - 1)
        letter = 5 * (2 if count * 12 - 2 <= width else 1)
        if stretch:
            gap = max(1, round(width / (6 * count - 1)))
            letter, rest = divmod(width - gap * (count - 1), count)
            if letter < 5:
                gap = 1
                letter, rest = divmod(width - (count - 1), count)
            gaps = [gap + ((i + 1) * rest // (count - 1) - i * rest // (count - 1))
                    for i in range(count - 1)]
        columns = _spread(5, letter)
        if out:
            out.append("")
        for row, times in enumerate(_spread(7, height)):
            for _ in range(times):
                line, n = "", len(out)
                for g, gap in zip(glyphs, gaps + [0]):
                    for dot, wide in zip(format(g[row], "05b"), columns):
                        for _ in range(wide):
                            line += fill[n % len(fill)] if dot == "1" else " "
                            n += dot == "1"
                    line += " " * gap
                out.append(line.rstrip())
    return "\n".join(out)


def center(lines: list[str], columns: int) -> list[str]:
    """Move the picture as a whole to the middle of a line."""
    left = min((len(line) - len(line.lstrip()) for line in lines if line), default=0)
    lines = [line[left:] for line in lines]
    space = " " * max(0, (columns - max(map(len, lines), default=0)) // 2)
    return [(space + line).rstrip() for line in lines]


def _wrap(words: list[str], width: int) -> list[str]:
    """Lines of whole words; one letter takes at least 6 columns."""
    most = max(1, (width + 1) // 6)
    lines: list[str] = []
    for word in words:
        if lines and len(lines[-1]) + 1 + len(word) <= most:
            lines[-1] += " " + word
        else:
            while len(word) > most:
                lines.append(word[:most])
                word = word[most:]
            lines.append(word)
    return lines


# --- command line -----------------------------------------------------------
def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="Pictures made of type for the typewriter")
    p.add_argument("picture", nargs="?", help="a motif (see --list) or an image file")
    p.add_argument("--text", help="big letters instead of a picture")
    p.add_argument("--list", action="store_true", help="list the motifs")
    p.add_argument("--width", type=int, default=0, help="characters per line")
    p.add_argument("--stretch", type=int, default=0, metavar="COLUMNS",
                   help="with --text: pull every line to exactly this many characters")
    p.add_argument("--height", type=int, default=7, metavar="LINES",
                   help="with --text: height of the letters, at least 7 (%(default)s)")
    p.add_argument("--indent", type=int, default=0, help="spaces before every line")
    p.add_argument("--center", type=int, nargs="?", const=70, default=0, metavar="COLUMNS",
                   help="centre it on a line of this many characters (%(const)s if not given); "
                        "--indent then shifts it, also to the left with a negative number")
    p.add_argument("--pitch", type=int, default=10, choices=(10, 12, 15),
                   help="characters per inch set on the typewriter (%(default)s)")
    p.add_argument("--fill", default="", help="text that fills the black areas")
    p.add_argument("--invert", action="store_true", help="swap black and white")
    p.add_argument("--print", action="store_true", dest="to_typewriter",
                   help="type it (default: only show it here)")
    p.add_argument("--host", default="localhost", help="host running typewriterd (%(default)s)")
    p.add_argument("--port", type=int, default=9100)
    a = p.parse_args(argv)
    if a.list:
        for name, m in MOTIFS.items():
            print(f"{name:10} {m.title}")
        return
    if a.width < 0:
        p.error("--width must be positive")
    fill = "".join(a.fill.split())
    if a.text:
        if a.stretch and a.stretch < 5:
            p.error("--stretch needs at least 5 characters")
        text = banner(a.text, a.stretch or a.width or 70, fill, bool(a.stretch), a.height)
    elif a.picture in MOTIFS:
        text = motif(a.picture, a.width, pitch=a.pitch, fill=fill, invert=a.invert)
    elif a.picture and Path(a.picture).is_file():
        from PIL import Image

        with Image.open(a.picture) as image:
            text = convert(image, a.width or 60, a.pitch, fill, a.invert)
    elif a.picture:
        p.error(f"no such motif or file: {a.picture} (see --list)")
    else:
        p.error("name a motif, an image file or --text")
    lines = text.split("\n")
    if a.center:
        lines = center(lines, a.center)
    if a.indent >= 0:
        lines = [(" " * a.indent + line).rstrip() for line in lines]
    else:  # to the left, but never cut anything off
        room = min((len(line) - len(line.lstrip()) for line in lines if line), default=0)
        lines = [line[min(-a.indent, room):] for line in lines]
    text = "\n".join(lines) + "\n"
    if a.to_typewriter:
        cli.send(text.encode("utf-8"), a.host, a.port)
        print(f"sent {len(text.splitlines())} lines, {len(text)} characters")
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
