"""Parse comic and manga release file names into series, number, year and format."""
import re
from dataclasses import dataclass
from pathlib import PurePosixPath

EXTENSIONS = {".cbz", ".cbr", ".cb7", ".cbt", ".pdf", ".epub", ".zip", ".rar", ".7z"}
# Plain archives are comic archives under another name; they get the comic extension in the library.
COMIC_EXTENSION = {".zip": ".cbz", ".rar": ".cbr", ".7z": ".cb7"}

_BRACKETS = re.compile(r"[\(\[\{]([^\)\]\}]*)[\)\]\}]")
_YEAR = re.compile(r"\b(19[3-9]\d|20\d\d)\b")
# "Book 2" and "Tome 3" mark a volume; "Comic Book 001" is issue 1 of a title ending in "Book".
_VOLUME = re.compile(r"\b(?:(?:v|vol|vol\.|volume)\s*\.?\s*(\d{1,3})|(?:book|tome)\s+([1-9]\d?))\b", re.I)
_CHAPTER = re.compile(r"\b(?:c|ch|ch\.|chap|chapter|issue|ep|episode)\s*\.?\s*(\d{1,4}(?:\.\d+)?)\b", re.I)
_HASH = re.compile(r"#\s*(\d{1,4}(?:\.\d+)?)")
_TRAILING = re.compile(r"(?:^|\s)(\d{1,4}(?:\.\d+)?)\s*$")
_OF = re.compile(r"\s*\(?\bof\s+\d+\)?", re.I)

# "Absolute" alone is not a format: DC's Absolute Batman, Absolute Power etc. are ordinary series.
_FORMAT_WORDS = [
    ("omnibus", re.compile(r"\b(omnibus|absolute edition|compendium|library edition)\b", re.I)),
    # "Deluxe" alone is not a format: The Walking Dead Deluxe is a series of single issues.
    ("hardcover", re.compile(r"\b(hc|hardcover|deluxe edition|ohc)\b", re.I)),
    ("tpb", re.compile(r"\b(tpb|trade paperback|collected edition|gn|graphic novel)\b", re.I)),
]


@dataclass
class Parsed:
    series: str
    number: str | None  # issue or chapter number, or the edition number for collected releases
    volume: str | None  # run or volume marker (v2, Vol. 3)
    year: int | None
    format: str  # issue | tpb | volume | hardcover | omnibus
    extra: str | None = None  # a variant label next to the number: "Noir Edition", "Director's Cut"
    version: str | None = None  # a printing with its own numbering: "2-in-1"
    folder_year: int | None = None  # first year in brackets on the nearest folder that has one

    @property
    def is_collected(self) -> bool:
        return self.format != "issue"


def _parent_title(p: PurePosixPath) -> str:
    """The folder name as a series name: no brackets, and "_" (Windows' stand-in for ":") as a space."""
    name = _BRACKETS.sub(" ", p.parent.name.replace("_", " "))
    return re.sub(r"\s+", " ", name).strip(" -.")


def _num(text: str) -> str:
    """'003' -> '3', '012.5' -> '12.5'."""
    value = float(text)
    return str(int(value)) if value == int(value) else str(value)


def normalize(title: str) -> str:
    """Comparison key for series titles."""
    title = title.lower().replace("&", " and ").replace("_", " ")
    title = re.sub(r"(?<=\w)['\u2019\u2018](?=\w)", "", title)  # "Li'l" and "Lil" are the same word
    title = re.sub(r"[^\w\s]", " ", title)
    title = re.sub(r"\b(the|a|an)\b", " ", title)
    return re.sub(r"\s+", " ", title).strip()


def _folder_year(p: PurePosixPath) -> int | None:
    for folder in p.parents:
        if m := _YEAR.search(" ".join(_BRACKETS.findall(folder.name))):
            return int(m.group(1))
    return None


_COMBINED = re.compile(r"\b([2-9])[\s-]*in[\s-]*1\b(?:\s+(?:edition|omnibus))?", re.I)


def combined_version(text: str) -> str | None:
    """"2-in-1" when a name says it is a printing with several volumes per book."""
    m = _COMBINED.search(text)
    return f"{m.group(1)}-in-1" if m else None


def parse(path: str) -> Parsed | None:
    """Parse one file path. Returns None for files that are not comic archives."""
    p = PurePosixPath(path.replace("\\", "/"))
    version = combined_version(p.stem.replace("_", " "))
    if not version:
        parsed = _parse(path)
        if parsed:
            parsed.folder_year = _folder_year(p)
        return parsed
    parsed = _parse((p.parent / (_COMBINED.sub(" ", p.stem.replace("_", " ")) + p.suffix)).as_posix())
    if parsed:
        parsed.version, parsed.format, parsed.folder_year = version, "omnibus", _folder_year(p)
    return parsed


def _parse(path: str) -> Parsed | None:
    p = PurePosixPath(path.replace("\\", "/"))
    if p.suffix.lower() not in EXTENSIONS:
        return None
    # "06_Infinite Crisis 01": digits and an underscore in front are a reading-order number.
    stem = re.sub(r"^\d{1,3}_+(?=\D)", "", p.stem).replace("_", " ")

    tags = " ".join(_BRACKETS.findall(stem))
    year_match = _YEAR.search(tags)
    year = int(year_match.group(1)) if year_match else None
    # "03 (of 05)": an issue of a limited series, whatever edition words the name carries.
    limited = bool(re.search(r"\d\s*\(?\s*of\s+\d+", stem, re.I))
    body = _BRACKETS.sub(" ", stem)
    body = _OF.sub(" ", body)
    body = re.sub(r"[()\[\]{}]", " ", body)  # a bracket left without its partner
    body = re.sub(r"\s+", " ", body).strip(" -.")

    fmt = None
    for name, pattern in _FORMAT_WORDS:
        if pattern.search(body) or pattern.search(tags):
            fmt = name
            break

    volume = number = extra = None
    cut = len(body)
    if m := _VOLUME.search(body):
        volume = _num(m.group(1) or m.group(2))
        cut = min(cut, m.start())
    # Blank the volume marker out, keeping offsets equal to those in body.
    rest = body[: m.start()] + " " * (m.end() - m.start()) + body[m.end():] if m else body
    rest = rest.rstrip()
    for pattern in (_HASH, _CHAPTER, _TRAILING):
        if m2 := pattern.search(rest):
            if pattern is _TRAILING and _YEAR.fullmatch(m2.group(1)):
                # "Annual 2025", "Special 2024": a year in the title, not issue 2025.
                year = year or int(m2.group(1))
                break
            number = _num(m2.group(1))
            cut = min(cut, m2.start())
            extra = re.sub(r"\s+", " ", rest[m2.end():]).strip(" -.,:") or None
            break

    series = body[:cut]
    for _, pattern in _FORMAT_WORDS:
        series = pattern.sub(" ", series)
    series = re.sub(r"\s+", " ", series).strip(" -.,:")
    if series.startswith("#"):
        # "Absolute Batman (2024-)/#Annual 2025.cbz": the folder holds the series name.
        parent = _parent_title(p)
        extra = extra or series.lstrip("# ")
        series = f"{parent} {series.lstrip('# ')}".strip()
    if not series:
        # "Batman/001.cbz": fall back to the folder name.
        parent = _parent_title(p)
        if not parent:
            return None
        series = parent

    if limited and number is not None:
        return Parsed(series, number, volume, year, "issue", extra)
    if number is None and volume is not None:
        # Only a volume marker: a collected release. The volume is its number.
        return Parsed(series, volume, volume, year, fmt or "volume", extra)
    if fmt and number is None:
        return Parsed(series, None, volume, year, fmt, extra)
    if fmt and number is not None and volume is None:
        # "Saga TPB 03", "Invincible Compendium 2"
        return Parsed(series, number, None, year, fmt, extra)
    return Parsed(series, number, volume, year, fmt or "issue", extra)
