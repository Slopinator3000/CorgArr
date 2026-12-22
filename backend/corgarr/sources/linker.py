"""Finds the page of a series on the installed Suwayomi sources, so nobody has to link it by hand.

A wrong link downloads the wrong book, so a title is linked only when its name is the series'
own name and something else agrees: the author, or a chapter list that fits. Anything less is
kept as a suggestion for an admin.
"""
import re
import unicodedata
from dataclasses import dataclass, field

from ..parsing.filename import normalize

LANGUAGES = ("en", "all")  # CorgArr reads English releases only
MAX_SOURCES = 8
MAX_NAMES = 3  # names of a series tried on a source, until one gives the title
MAX_DETAILS = 3  # titles of a source looked at more closely

# Family names so common that sharing one says nothing.
_COMMON = {"kim", "lee", "park", "jung", "choi", "kang", "yoon", "cho", "jang", "lim", "wang", "zhang", "chen", "liu"}

# What a site adds to a title without meaning another book. Anything else in brackets does.
_NEUTRAL = re.compile(r"\s*[(\[](?:official|english|eng?|digital|hd|scans?|uncensored|manga|manhwa|manhua|webtoon|comic|"
                      r"(?:19|20)\d\d(?:\s*[-\u2013]\s*(?:(?:19|20)\d\d|present)?)?)[)\]]", re.I)
_YEAR = re.compile(r"[(\[]((?:19|20)\d\d)\b[^)\]]*[)\]]")
_VOLUME = re.compile(r"\s*[(\[]?\bv(?:ol(?:ume)?)?\.?\s*\d{1,2}[)\]]?\s*$", re.I)  # "Batman Vol. 3" names a run without its year
PAGES = 3  # pages of results read for a comic: hundreds of series are called Batman something


def key(title: str) -> str:
    """Comparison key: no accents, punctuation, articles or spaces ("Dan Da Dan" is "Dandadan")."""
    plain = unicodedata.normalize("NFKD", _NEUTRAL.sub("", title))
    plain = "".join(ch for ch in plain if not unicodedata.combining(ch))
    return normalize(plain).replace(" ", "")


def loose(title: str) -> str:
    """The same for Japanese in Latin letters, which every site spells its own way: "Toukyou wo" is "Tokyo o"."""
    text = unicodedata.normalize("NFKD", _NEUTRAL.sub("", title).lower())
    text = re.sub(r"\bwo\b", "o", "".join(ch for ch in text if not unicodedata.combining(ch)))
    return re.sub(r"ou|oo|oh(?![aeiou])", "o", key(text)).replace("uu", "u")


def _people(text: str) -> set[str]:
    """The words of authors' names, spelled alike: "Tatsuki Fujimotō" and "FUJIMOTO Tatsuki" are one person."""
    plain = unicodedata.normalize("NFKD", text.lower())
    plain = "".join(ch for ch in plain if not unicodedata.combining(ch))
    words = {re.sub(r"ou|oo|oh(?![aeiou])", "o", w).replace("uu", "u") for w in re.findall(r"[^\W\d_]+", plain)}
    return {w for w in words if len(w) > 2} - {"studio", "studios", "various", "unknown", "updating", "and", "the", "art", "story"} - _COMMON


def same_makers(ours: str | None, theirs: str | None) -> bool | None:
    """The same for comics, by whole names: half the business is called John or Scott."""
    def names(text: str | None) -> set[frozenset[str]]:
        people = (_people(part) for part in re.split(r"[,;/&|]|\band\b", text or ""))
        return {frozenset(p) for p in people if len(p) > 1}

    a, b = names(ours), names(theirs)
    return bool(a & b) if a and b else None


def comic_run(title: str, want: "Wanted") -> int | None:
    """How many years off the run a source's title names. -1: it does not say. None: another series."""
    bare = re.search(r"\s((?:19|20)\d\d)$", title)
    if bare and want.year and int(bare.group(1)) == want.year and key(title) != key(want.names[0]):
        title = f"{title[:bare.start()]} ({bare.group(1)})"  # "Batman 2016", but not "Spider-Man 2099"
    if key(title) != key(want.names[0]):
        return -1 if key(_VOLUME.sub("", _NEUTRAL.sub("", title))) == key(want.names[0]) else None
    found = _YEAR.search(title)
    return abs(int(found.group(1)) - want.year) if found and want.year else -1


def same_people(ours: str | None, theirs: str | None) -> bool | None:
    """Whether two credits share a person. None when either side does not say."""
    a, b = _people(ours or ""), _people(theirs or "")
    if not a or not b:
        return None
    return bool(a & b)


@dataclass
class Match:
    source_id: str
    source: str
    manga_id: int
    title: str
    sure: bool
    why: str
    covers: int = 0  # missing issues it has
    people: bool | None = None
    lang: str = "en"

    def as_dict(self) -> dict:
        return {"source": self.source, "manga_id": self.manga_id, "title": self.title, "why": self.why, "covers": self.covers}


@dataclass
class Outcome:
    best: Match | None = None
    options: list[Match] = field(default_factory=list)  # not sure enough: for a person to choose from
    errors: list[str] = field(default_factory=list)
    asked: int = 0  # sources that answered


@dataclass
class Wanted:
    """What is looked for. Plain values: no database session is held while sources are slow."""
    kind: str
    names: list[str]
    year: int | None
    authors: str | None
    missing: set[float]  # issue numbers without a file
    last: float  # highest known issue number


def _judge_comic(want: Wanted, title: str, makers: str | None, numbers: set[float]) -> tuple[bool, str] | None:
    """Runs share a title, so the year decides. Relaunches can be a year apart: it has to be the exact one."""
    off = comic_run(title, want)
    if off is None or off > 1:
        return None
    if off == -1:
        return False, "same title, but the source does not say which run it is"
    if off:
        return False, f"same title, but this run began in {want.year}"
    if same_makers(want.authors, makers) is False:
        return False, f"same title and year, but by {makers}"
    if max(numbers) > max(want.last * 1.5, want.last + 30):
        return False, "same title and year, but far more issues"
    return True, "same title, year and makers" if same_makers(want.authors, makers) else "same title and year"


def judge(want: Wanted, title: str, author: str | None, chapters: list[float], twins: bool = False) -> tuple[bool, str] | None:
    """(sure, why) for one title of a source, or None when it is another book.

    twins: the source has several titles with this very name, so the name alone proves nothing.
    """
    numbers = {float(c) for c in chapters}
    held = numbers & want.missing
    if want.kind == "comic":
        verdict = _judge_comic(want, title, author, numbers) if numbers else None
        return (False, "same title, but none of the missing issues") if verdict and not held else verdict
    if loose(title) not in {loose(n) for n in want.names}:
        return None
    people = same_people(want.authors, author)
    # Other names of a series are shorter and vaguer than its title; spelling rules can join two words.
    # Either is enough only together with the author.
    plain = key(title) in {key(n) for n in want.names[:2]}
    if not held:
        return (False, "same title, but none of the missing chapters") if numbers else None
    if people is False:
        return False, f"same title, but by {author}"
    # Metadata often lags behind a running series, so only a list that is far longer speaks against it.
    fits = max(numbers) <= max(want.last * 1.5, want.last + 30)
    if want.last > 10 and max(numbers) <= 2:
        return False, "same title, but only one or two chapters: perhaps the one-shot before the series"
    if people:
        return (True, "same title and author") if fits else (False, "same title and author, but far more chapters")
    if not plain:
        return False, "a similar name, and the author is not known"
    if twins:
        return False, "several titles on this source have this name"
    if not fits:
        return False, "same title, but far more chapters"
    # Without an author the chapter list has to look like this series and not like a one-shot of that name.
    if want.last > 5 and max(numbers) < want.last * 0.3:
        return False, "same title, but far fewer chapters"
    return True, "same title and a chapter list that fits"


def search(sw, sources: list[dict], want: Wanted, clock=None, budget: float = 240) -> Outcome:
    """Ask the sources one after another. One that fails does not stop the rest."""
    import time

    from ..util import safe_error
    from .suwayomi import chapters_of, issue_number

    clock = clock or time.monotonic
    comic = want.kind == "comic"
    out, started = Outcome(), clock()
    keys = {loose(n) for n in want.names}

    def distance(title: str) -> int | None:
        """0 is best; None is another book."""
        if comic:
            off = comic_run(title, want)
            return None if off is None or off > 1 else 2 if off == -1 else off
        return None if loose(title) not in keys else 0 if key(title) in {key(n) for n in want.names[:2]} else 1

    texts = [f"{want.names[0]} ({want.year})", want.names[0]] if comic and want.year else list(dict.fromkeys(re.sub(r"\s*\([^)]*\)", "", n).strip() or n for n in want.names))[:MAX_NAMES]
    for source in sources[:MAX_SOURCES]:
        if clock() - started > budget:
            out.errors.append(f"{source['displayName']}: not asked, the search took too long")
            continue
        try:
            exact: dict[int, str] = {}
            for text in texts:
                for m in sw.search(source["id"], text, PAGES if comic else 1):
                    if distance(m["title"]) is not None:
                        exact[m["id"]] = m["title"]
                if any(distance(t) == 0 for t in exact.values()):
                    break
            for manga_id, title in sorted(exact.items(), key=lambda e: distance(e[1]))[:MAX_DETAILS]:
                author = None
                try:
                    info = sw.details(manga_id)
                    author = ", ".join(dict.fromkeys(filter(None, (info.get("author"), info.get("artist")))))
                except Exception:  # the chapter list can still settle it
                    pass
                numbers = [issue_number(None, c, want.kind, want.names[0]) for c in chapters_of(sw, manga_id, now=True)]
                chapters = [n for n in numbers if n is not None]
                verdict = judge(want, title, author, chapters, twins=len(exact) > 1)
                if verdict:
                    match = Match(str(source["id"]), source["displayName"], manga_id, title, *verdict,
                                  covers=len({float(c) for c in chapters} & want.missing),
                                  people=(same_makers if comic else same_people)(want.authors, author), lang=source.get("lang") or "all")
                    out.options.append(match)
            out.asked += 1
        except Exception as exc:
            out.errors.append(f"{source['displayName']}: {safe_error(exc)}"[:200])
    sure = [m for m in out.options if m.sure]
    if sure:
        most = max(m.covers for m in sure)
        # Lists within a tenth of the longest count as equal; then a known author, then English only.
        out.best = max(sure, key=lambda m: (m.covers >= most * 0.9, bool(m.people), m.lang == "en", m.covers))
    out.options.sort(key=lambda m: (-m.sure, -m.covers))
    return out
