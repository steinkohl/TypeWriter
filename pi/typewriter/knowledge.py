"""Knowledge for the conversation mode: a folder of plain text files.

Every ``*.md`` / ``*.txt`` file is one subject (a project, say). Its first
``# heading`` is the title. For each question the few best matching passages
are looked up and given to the language model along with the question, so the
folder can be much larger than the model's context window.

The search compares words by their letter triples, which copes with German
compounds ("Bodenstation" / "Bodenstationen"), and with typos. It does not
know synonyms or translations: add a line ``Keywords: rocket, launcher, ...``
to a file for words that people may use but the text does not contain (below
a ``## heading`` it counts for that section only).

Files are read again for every question, so edits work without a restart.
Files starting with ``_`` are ignored. The subfolder ``en`` holds English
versions under the same file names for the question mode; a file without one
is used in German there. Files that only exist in ``en`` are not used. Try a search without the typewriter:

    python -m typewriter.knowledge "Was macht ihr mit Satelliten?"
"""

from __future__ import annotations

import logging
import math
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger("typewriter.knowledge")

DEFAULT_DIR = "/etc/typewriter/knowledge"
MAX_PASSAGE = 700  # characters
MAX_TITLES = 40

_KEYWORDS = re.compile(r"^(keywords|stichworte|stichwörter)\s*:\s*(.*)$", re.IGNORECASE)
_HEADING = re.compile(r"^(#+)\s+(.*)$")
_STOPWORDS = set("""
aber alle alles als also am an auch auf aus bei bin bist bitte da damit dann das dass
dein deine dem den denn der des die dies diese dieser dieses dir doch du ein eine einem
einen einer er erzaehl erzaehle es etwas euch euer eure fuer gibt hab habe haben hast
hat hier ich ihr im in ist ja kann kannst koennen koennt mach machen macht machst man
mal mehr mein mich mir mit nach nein nicht noch nun nur ob oder schon sein sich sie
sind so soll ueber um und uns unser vom von vor war warum was weisst welche welcher
welches wem wen wenn wer werden wie wieso wieviel wird wo wohl wozu zu zum zur
a about all an and any are as at be been but by can could did do does explain for from
get has have he here how i if in into is it its just know like many me much my no not
of on one or our out she so some tell than that the their them then there these they
bald bisschen echt eigentlich ende endet endlich finde findest ganz genau glaube gut immer
inzwischen jetzt langsam leider leute meinst schlecht schlimm schlimmer waere wirklich
wuenschte wuerde zeit bad good really think time
geht gehts hallo hello hey project projects projekt projekte projekten viel viele vielen
this to up us was we were what when where which who why will with would you your
""".split())


def _fold(text: str) -> str:
    text = text.lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.replace(a, b)
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c))


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", _fold(text))
            if len(w) > 1 and w not in _STOPWORDS}


def _triples(word: str) -> set[str]:
    return {word[i:i + 3] for i in range(len(word) - 2)}


def _similarity(asked: str, word: str) -> float:
    """1 = same word; less for a part of a compound, an inflection, a typo."""
    if asked == word:
        return 1.0
    if min(len(asked), len(word)) < 4:
        return 0.0
    a, b = _triples(asked), _triples(word)
    common = len(a & b)
    share = common / min(len(a), len(b))
    if share < 0.6 or (common < 3 and asked not in word and word not in asked):
        return 0.0
    return 0.8 * share


@dataclass
class Passage:
    title: str
    text: str
    words: set[str] = field(default_factory=set)  # of the passage itself
    subject: set[str] = field(default_factory=set)  # of the title and keywords
    first: bool = False  # the introduction of its file
    names: set[str] = field(default_factory=set)  # words that can only mean this subject


def split_file(text: str, name: str) -> list[Passage]:
    """One file -> passages of whole paragraphs, each at most about MAX_PASSAGE."""
    title, section = name, ""
    keywords: dict[str, str] = {}  # section -> its keywords; "" = whole file
    blocks: list[tuple[str, str]] = []  # (section, paragraph)
    para: list[str] = []
    titled = False

    def end_paragraph():
        if para:
            blocks.append((section, " ".join(para)))
            para.clear()

    for line in text.splitlines():
        line = line.strip()
        heading, keyword = _HEADING.match(line), _KEYWORDS.match(line)
        if heading or keyword or not line:
            end_paragraph()
        if heading and not titled:
            title, titled = heading.group(2), True
        elif heading:
            section = heading.group(2)
        elif keyword:
            keywords[section] = keywords.get(section, "") + " " + keyword.group(2)
        elif line:
            para.append(line)
    end_paragraph()

    about = title + " " + keywords.pop("", "")
    subject = _words(about)
    names = {_fold(n) for n in _NAME.findall(about) if not n.isdigit()} - _NO_NAMES
    passages: list[Passage] = []
    last = None
    for section, paragraph in blocks:
        for piece in _cut(paragraph):
            if (section == last and passages
                    and len(passages[-1].text) + len(piece) < MAX_PASSAGE):
                passages[-1].text += " " + piece
            else:
                passages.append(Passage(title, (section + ": " if section else "") + piece,
                                        _words(keywords.get(section, ""))))
            last = section
    for i, p in enumerate(passages):
        p.words |= _words(p.text)
        p.subject, p.first, p.names = subject, i == 0, names
    return passages


def _cut(paragraph: str) -> list[str]:
    """Split a very long paragraph between sentences."""
    out = [""]
    for sentence in re.split(r"(?<=[.!?])\s+", paragraph):
        if out[-1] and len(out[-1]) + len(sentence) > MAX_PASSAGE:
            out.append("")
        out[-1] = (out[-1] + " " + sentence).strip()
    return out


# Words that name a project: capitals or digits inside, like SatNOGS or 40C3 ...
_NAME = re.compile(r"\b(?=\w{3})\w*(?:\d|\w[A-Z])\w*\b")
# ... but not these, they are talked about without meaning one.
_NO_NAMES = {"wlan", "uhf", "iss", "llm", "ccc", "usb", "sdr", "oscar"}
_OVERVIEW = re.compile(r"\b(?:projekten?|projects|assembly)\b", re.IGNORECASE)


class Knowledge:
    def __init__(self, folder: str | Path):
        self.folder = Path(folder)
        self.language = "de"

    def passages(self) -> list[Passage]:
        out: list[Passage] = []
        if not self.folder.is_dir():
            return out
        for path in sorted(self.folder.iterdir()):
            if path.suffix.lower() not in (".md", ".txt") or path.name.startswith(("_", ".")):
                continue
            translated = self.folder / self.language / path.name
            if translated.is_file():
                path = translated
            try:
                out += split_file(path.read_text("utf-8"), path.stem)
            except (OSError, UnicodeDecodeError) as exc:
                log.warning("cannot read %s: %s", path, exc)
        return out

    def titles(self) -> list[str]:
        return list(dict.fromkeys(p.title for p in self.passages()))[:MAX_TITLES]

    def named(self, question: str) -> set[str]:
        """Titles of the subjects that the question calls by name. Unlike
        search() this does not guess: small talk finds nothing."""
        asked = re.findall(r"[a-z0-9]+", _fold(question))
        text = " " + " ".join(asked) + " "
        found = set()
        for p in self.passages():
            if any(name in asked for name in p.names) or f" {_fold(p.title)} " in text:
                found.add(p.title)
            elif p.title == "c3space" and _OVERVIEW.search(question):
                found.add(p.title)
        return found

    def about(self, question: str, previous: str = "", count: int = 2) -> list[Passage]:
        """The best passages on the subjects called by name, if there are any.
        A short follow-up question means the subject of the one before."""
        named = self.named(question)
        if not named and question.rstrip().endswith("?") and len(_words(question)) <= 2:
            named = self.named(previous)
        if not named:
            return []
        found = [p for p in self.search(question, previous, 1000) if p.title in named]
        texts = {p.text for p in found}
        found += [p for p in self.passages() if p.title in named and p.text not in texts]
        return found[:count]

    def search(self, question: str, previous: str = "", count: int = 3) -> list[Passage]:
        """The passages that fit the question best, best first. ``previous``
        (the question before) counts less, and only if this one is a question
        with hardly any words of its own, like "And who built it?"."""
        passages = self.passages()
        follow_up = question.rstrip().endswith("?") and len(_words(question)) <= 2
        asked = {w: 0.4 for w in _words(previous)} if follow_up else {}
        asked.update({w: 1.0 for w in _words(question)})
        scores = [0.0] * len(passages)
        for word, weight in asked.items():
            hits = [max((_similarity(word, w) for w in p.words), default=0.0)
                    + 1.5 * max((_similarity(word, w) for w in p.subject), default=0.0)
                    for p in passages]
            found = sum(1 for h in hits if h)
            if found:  # rare words say more than common ones
                rarity = math.log(1 + len(passages) / found)
                scores = [s + weight * rarity * h for s, h in zip(scores, hits)]
        now = _words(question)
        for i, p in enumerate(passages):
            if scores[i]:
                title = _words(p.title)  # "SatNOGS" rather than "SatNOGS-COMMS"
                scores[i] *= 1 + 0.5 * len(title & now) / max(1, len(title)) + 0.1 * p.first
        best = max(scores, default=0.0)
        ranked = sorted(range(len(passages)), key=lambda i: -scores[i])
        return [passages[i] for i in ranked[:count] if scores[i] > 0.4 * best > 0]


def main() -> None:
    args = sys.argv[1:]
    folder = DEFAULT_DIR
    if len(args) >= 2 and args[0] == "--dir":
        folder, args = args[1], args[2:]
    kb = Knowledge(folder)
    if not args:
        print(f"{folder}: {len(kb.passages())} passages")
        print("\n".join("- " + t for t in kb.titles()))
        return
    found = kb.search(" ".join(args))
    for p in found:
        print(f"[{p.title}]\n{p.text}\n")
    if not found:
        print("nothing found")


if __name__ == "__main__":
    main()
