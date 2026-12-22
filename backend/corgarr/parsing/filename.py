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
_VOLUME = re.compile(r"\b(?:(?:v|vol|vol\.|volume)\s*\.?\s*(\d{1,3}(?:\.\d{1,2})?)(?:f\d?)?|(?:book|tome)\s+([1-9]\d?))\b", re.I)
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


# Printings that are numbered by themselves: volume 1 of a deluxe edition is not volume 1.
SPECIAL_EDITION = re.compile(r"\b(?:deluxe|collector'?s|master|perfect|ultimate|star|kanzenban)\s+edition\b|\bkanzenban\b", re.I)
COLORED = re.compile(
    r"\b(?:(?:digital\s+|full[\s-]+|official\s+)+colou?r(?:ed)?|colou?red)(?:\s+(?:comics|edition|selection|version|ver))?\b", re.I)
_NOT_COMIC = re.compile(r"[(\[](?:light novels?|novels?|audiobooks?)[)\]]|lightnovel|audiobook", re.I)
_ONE_SHOT = re.compile(r"\s+-\s+one-?shot$", re.I)
_REVISION = re.compile(r"[(\[{](?:f|v|r|rev|fixed)\s*(\d?)[)\]}]", re.I)
_CHAPTER_RUN = re.compile(r"\b(?:c|ch|chapters?)\.?\s*(\d{1,4})\s*-\s*c?(\d{1,4})\b", re.I)
_ONE_VOLUME = re.compile(r"\b(?:v|vol\.?|volume)\s*(\d{1,3})\b(?!\s*-\s*v?\d)", re.I)


def quality(text: str) -> tuple:
    """How good a manga release is by its name; the higher tuple is the better one.

    In this order: black and white as published, a real volume instead of chapters an uploader
    joined, images every reader can open, a digital source, the later correction.
    """
    low = text.lower()
    source = 1 if "digital sd" in low else 2 if "(digital" in low or "{digital" in low else 0
    fixes = [int(n or 1) for n in _REVISION.findall(text)]
    return (not COLORED.search(text), "digital-compilation" not in low, not re.search(r"jxl|jpeg-xl|avif", low), source,
            max(fixes, default=0))


def split_volumes(paths: list[str]) -> set[str]:
    """Files that are only a piece of a volume: "v02 c05-06" beside "v02 c07" in the same folder."""
    pieces: dict[tuple[str, str], list[str]] = {}
    for path in paths:
        p = PurePosixPath(path.replace("\\", "/"))
        books = _ONE_VOLUME.findall(p.stem)
        if len(books) == 1 and p.suffix.lower() in EXTENSIONS and re.search(r"\b(?:c|ch|chapters?)\.?\s*\d", p.stem, re.I):
            pieces.setdefault((p.parent.as_posix(), str(int(books[0]))), []).append(path)
    return {path for group in pieces.values() if len(group) > 1 for path in group}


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
    annual: bool = False  # the name says "annual"
    chapters: tuple[int, int] | None = None  # chapters the name says this volume holds
    one_shot: bool = False
    special: bool = False  # an extra numbered after a chapter ("024x1")
    span: bool = False  # covers a range ("v01-03"); its first number is not what it is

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


# "v01-03", "#1-6", "c001-010": both ends are numbers, unlike "2015-2016" or "012-Title".
_SPAN = re.compile(r"(?:\b(?:v|vol\.?|volumes?|c|ch\.?|chapters?|issues?)\s*|#\s*|\s)(\d{1,4})\s*-\s*(?:v|c|#)?\s*(\d{1,4})\s*(?=$|[\s(\[])", re.I)


def _covers_range(stem: str) -> bool:
    bare = _BRACKETS.sub(" ", stem.replace("_", " "))
    return any(int(a) < int(b) and not (_YEAR.fullmatch(a) and _YEAR.fullmatch(b)) for a, b in _SPAN.findall(bare))


def parse(path: str) -> Parsed | None:
    """Parse one file path. Returns None for files that are not comic archives."""
    if _NOT_COMIC.search(path):
        return None
    parsed = _parse_named(path)
    if parsed:
        stem = PurePosixPath(path.replace("\\", "/")).stem
        parsed.annual = bool(re.search(r"\bannual\b", stem.replace("_", " "), re.I))
        parsed.span = not parsed.chapters and _covers_range(stem)
    return parsed


def _parse_named(path: str) -> Parsed | None:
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


def _titled_chapter(p: PurePosixPath, body: str, year: int | None) -> Parsed | None:
    """A chapter whose name goes on after its number: "Centuria 026 - Mother and Son"."""
    parent = _parent_title(p)
    if re.match(r"(?:#|(?:c|ch|chap|chapter|ep|episode|issue)\b)", body, re.I):
        return None  # "Chapter 129 - Season 1 End": the folder holds the series name
    if m := re.match(r"(.+?)\s+(\d{1,4})x\d+$", body):
        return Parsed(m.group(1).strip(" -"), None, None, year, "issue", special=True)
    if m := re.match(r"(.+?)\s+#?(\d{1,4}(?:\.\d+)?)\s+-\s+\S", body):
        digits = m.group(2).split(".")[0]
        if normalize(m.group(1)) == normalize(parent) or (len(digits) >= 3 and not _YEAR.fullmatch(digits)):
            return Parsed(m.group(1).strip(" -"), _num(m.group(2)), None, year, "issue")
    # "Made in Abyss - (Chapters 72-74)/72 - Windows to Myth"
    folder = re.search(r"\b(?:c|ch|chapters?)\.?\s*(\d{1,4})\s*-\s*(\d{1,4})", p.parent.name, re.I)
    if folder and (m := re.match(r"(\d{1,4}(?:\.\d+)?)(?:\s+-\s+\S|$)", body)) \
            and int(folder.group(1)) <= float(m.group(1)) <= int(folder.group(2)) and parent:
        return Parsed(re.sub(r"\s*-?\s*\b(?:c|ch|chapters?)\.?\s*\d.*$", "", parent, flags=re.I).strip(" -"), _num(m.group(1)), None, year, "issue")
    return None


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

    # "One Piece v67 c657-667": a volume, and what it holds. "(1 of 2)" marks half of one.
    run, books = _CHAPTER_RUN.search(stem), _ONE_VOLUME.findall(stem)
    if run and len(books) == 1 and int(run.group(1)) < int(run.group(2)) and not limited:
        name = _BRACKETS.sub(" ", stem[: min(run.start(), _ONE_VOLUME.search(stem).start())])
        name = re.sub(r"\s+", " ", re.sub(r"[()\[\]{}]", " ", name)).strip(" -.,") or _parent_title(p)
        return Parsed(name, _num(books[0]), _num(books[0]), year, "volume", chapters=(int(run.group(1)), int(run.group(2))))

    plain = re.sub(r"\s+", " ", COLORED.sub(" ", body)).strip(" -.")
    body = plain or body
    one_shot = bool(_ONE_SHOT.search(body))
    body = _ONE_SHOT.sub("", body)
    if not _VOLUME.search(body) and (found := _titled_chapter(p, body, year)):
        return found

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
        if SPECIAL_EDITION.search(body[:cut]):
            fmt = "hardcover" if fmt != "omnibus" else fmt
    # Blank the volume marker out, keeping offsets equal to those in body.
    rest = body[: m.start()] + " " * (m.end() - m.start()) + body[m.end():] if m else body
    rest = rest.rstrip()
    for pattern in (_HASH, _CHAPTER, _TRAILING):
        if m2 := pattern.search(rest):
            if m and m2.start() < m.start() and m2.group(0).lower().startswith("ep"):
                continue  # "Umineko - Episode 4 - Alliance v03": the episode is part of the name
            if m and pattern is _TRAILING and "annual" not in body.lower():
                if m2.start() >= m.end() and re.search(r"\w", rest[m.end():m2.start(1)]):
                    continue  # "Solo Leveling v14 - Side Stories 1" is volume 14
                if m2.start() < m.start() and re.search(r"\b(?:season|part|year)\s*$", rest[:m2.start(1)], re.I):
                    continue  # "Rose Guns Days Season 3 v01" is volume 1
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
    if m:
        series = SPECIAL_EDITION.sub(" ", series)
    series = re.sub(r"\s+", " ", series).strip(" -.,:")
    if series.startswith("#") and normalize(series) == normalize(_parent_title(p)):
        series = _parent_title(p)  # "#Gal x Gal Yuri" is a title
    elif series.startswith("#"):
        # "Absolute Batman (2024-)/#Annual 2025.cbz": the folder holds the series name.
        parent = _parent_title(p)
        extra = extra or series.lstrip("# ")
        series = f"{parent} {series.lstrip('# ')}".strip()
    folder = _parent_title(p)
    if folder and len(normalize(series).split()) < len(normalize(folder).split()) \
            and normalize(series).replace(" ", "") == normalize(folder).replace(" ", ""):
        series = folder  # "Attack on Titan/attackontitan_vol27"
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
    return Parsed(series, number, volume, year, fmt or "issue", extra, one_shot=one_shot)
