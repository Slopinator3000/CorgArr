"""Read torrent release titles: which series one is for, and which volumes and chapters it holds.

File names describe one book; release titles describe a set, for example:
    Tongari Boushi no Atelier / Witch Hat Atelier v01-14,082-095 (2019-2026) (Digital) (LuCaZ)
    Chainsaw Man v01-20 + 187-230 (2020-2025) (Digital) (1r0n)
    Vinland Saga (2013-2025) (Digital) (lfp-DCP, Rillant)
"""
import re
from dataclasses import dataclass, field

from .filename import COLORED, SPECIAL_EDITION, combined_version, normalize, quality

Range = tuple[float, float]

_NOT_COMICS = re.compile(r"\b(audiobooks?|light novels?|web novels?|LN|WN|soundtrack|OST)\b", re.I)
# Novels are named "Title v01-07 [Yen Press] [Stick]"; manga from the same publishers say "(Digital)".
_NOVEL_PUBLISHER = re.compile(
    r"\[(?:yen (?:press|on)|seven seas|airship|viz media|vertical|hanashi media|j-novel|mtbbooks|cross infinite|one peace"
    r"|tentai|kodansha usa|dark horse books|square enix books|sol press|penguin|del rey)\b[^\]]*\]", re.I)
_COMIC_SIGN = re.compile(r"\b(digital|manga|manhwa|manhua|webtoon|comics?|cb[zr]|c2c|scans?|scanlation|chapters?|colou?r(?:ed)?)\b", re.I)
_OTHER_LANGUAGE = re.compile(
    r"[(\[{][^)\]}]*\b(raws?|japanese|chinese|korean|german|deutsch|french|fran[cç]ais|spanish|espa[nñ]ol|italian|ita|portuguese|pt-br|russian|polish"
    r"|indonesian|vietnamese|thai|arabic|turkish)\b[^)\]}]*[)\]}]", re.I)
_ENGLISH = re.compile(r"\b(eng|english)\b", re.I)
_EPUB = re.compile(r"\bepubs?\b", re.I)
# What may follow the series name. Any other word means a different series ("Berserk of Gluttony").
_AFTER_TITLE = re.compile(
    r"(?:\d|(?:v|vol|vols|volume|volumes|c|ch|chap|chapter|chapters|issue|issues|tome|book|season|seasons)\s*\d"
    r"|(?:the\s+)?(?:vol|vols|volume|volumes|ch|chapter|chapters|omnibus|deluxe|compendium|tpb|hc|hardcover|digital|colou?red|color"
    r"|full\s+colou?r|\S+\s+edition|(?:classic|complete|official)\s+(?:manga\s+)?collection|complete|completed|ongoing|batch|bundle|collection|collected|pack|megapack|series|comics?|manga|chronology|official|fan)\b)")
# "Zatch Bell! 2 v01-07": the number belongs to the name of a sequel.
_SEQUEL = re.compile(r"\d{1,2}\s+(?:v|vols?|volumes?|c|ch|chapters?)\.?\s*\d", re.I)
_PART = re.compile(r"\bpart\s*0*(\d+)", re.I)
_NUM = r"(\d{1,4}(?:\.\d{1,2})?)"
_VOLUMES = re.compile(rf"\b(?:v|vols?|volumes?|tome)\.?\s*{_NUM}(?:\s*[-~–]\s*(?:v|vol\.?)?\s*{_NUM})?", re.I)
_CHAPTERS = re.compile(rf"(?<![\w.]){_NUM}(?:\s*[-~–]\s*(?:c|ch\.?)?\s*{_NUM})?(?![\w])", re.I)
# "001-021 as v01-05": chapters an uploader put together into volumes.
_AS_VOLUMES = re.compile(rf"{_NUM}(?:\s*[-~–]\s*{_NUM})?\s+as\s+(?=v)", re.I)
# The numbers at the very end of an alternative name: "Kaiju No. 8 v01-15 + 119-129".
_LAST_NUMBERS = re.compile(
    r"(?:(?:\b(?:v|vols?|volumes?|c|ch|chapters?)\.?\s*|(?<![\w.])|#)\d{1,4}(?:\.\d{1,2})?(?![\w])|\s|[-~–,+&]|\bas\b)+$", re.I)
# What uploaders write behind the numbers.
_CLOSING = re.compile(r"(?:\s+(?:completed?|finished|ongoing|batch|end|full|\+\s*(?:fanbook|extras?|artbook)))+\s*$", re.I)
_GROUP = re.compile(r"[(\[{]([^)\]}]*)[)\]}]")
# "(V2)" is a second revision, "(v01-v04)" is contents.
_USEFUL_GROUP = re.compile(r"(?!\s*v\d(?:\.\d+)?\s*$)\s*(?:v|vols?|volumes?|c|ch|chapters?)\.?\s*\d+(?![a-z])", re.I)


@dataclass
class ReleaseInfo:
    volumes: list[Range] = field(default_factory=list)
    chapters: list[Range] = field(default_factory=list)
    omnibus: bool = False  # its volume numbers count omnibus books, not single volumes
    version: str | None = None
    compiled: list[Range] = field(default_factory=list)  # chapters that are inside its volumes, not files of their own
    special: bool = False  # deluxe, collector's: its numbers are not those of the normal volumes
    colored: bool = False
    quality: tuple = ()  # the higher, the better the source

    @property
    def whole_series(self) -> bool:
        """The title names no numbers: a pack of the whole series, as far as it says."""
        return not self.volumes and not self.chapters

    def has_chapter(self, number: float | None) -> bool:
        return number is not None and any(a <= number <= b for a, b in self.chapters if (a, b) not in self.compiled)

    def has_volume(self, number: float | None) -> bool:
        return number is not None and any(a <= number <= b for a, b in self.volumes)

    def label(self) -> str:
        def show(ranges: list[Range]) -> str:
            return ", ".join(f"{a:g}" if a == b else f"{a:g}-{b:g}" for a, b in ranges)

        parts = []
        if self.volumes:
            kind = f"{self.version} " if self.version else "omnibus " if self.omnibus else "deluxe " if self.special else ""
            parts.append(f"{kind}vol. {show(self.volumes)}")
        if self.chapters:
            parts.append(f"#{show(self.chapters)}")
        return (" + ".join(parts) or "whole series") + (", colored" if self.colored else "")


def _clean(title: str) -> str:
    title = title.replace("_", " ").replace("×", " x ")
    if " " not in title.strip():  # Dotted.Release.Name
        title = title.replace(".", " ")
    return title


def _key(name: str) -> str:
    return re.sub(r"\bpart 0+(?=\d)", "part ", normalize(name.replace("×", " x ")))


def _name_end(wanted: set[str], title: str, start: int) -> int | None:
    """Where a name of the series that begins at start ends."""
    for end in range(start + 1, len(title) + 1):
        if end < len(title) and title[end].isalnum() and title[end - 1].isalnum():
            continue  # inside a word
        if _key(title[start:end]) in wanted:
            return end
    return None


def _after_series(names: list[str], title: str) -> str | None:
    """The part of a release title behind the series name, or None when it is another series."""
    wanted = {_key(n) for n in names} - {""}
    # The name can follow [group] tags or be in brackets itself ("[Oshi No Ko]"). Alternative
    # names are separated by " / ", " | " or "aka".
    starts = [0, 1] if title[:1] in "[(" else [0]
    for m in re.finditer(r"\s*(?:-\s*)?[\[(][^\])]*[\])]\s*", title):
        if m.start() != starts[-1] and m.start() != 0:
            break
        starts.append(m.end())
    starts += [m.end() for m in re.finditer(r"\s(?:[/|]|aka)\s", title)]
    for start in starts:
        end = _name_end(wanted, title, start)
        if end is None:
            continue
        rest = title[end:]
        following = rest.lstrip(" -–—:,.#+!?~～_'\"’”])")
        # "Hell's Paradise - Jigokuraku": the same series by its other name.
        if following and (again := _name_end(wanted, following, 0)):
            rest = following[again:]
            following = rest.lstrip(" -–—:,.#+!?~～_'\"’”])")
        if _SEQUEL.match(following):
            continue
        if not following or following[0] in "([{/|=" or following.startswith("aka ") or _AFTER_TITLE.match(following.lower()):
            return rest
    return None


def _ranges(pattern: re.Pattern, text: str) -> list[Range]:
    out = []
    for m in pattern.finditer(text):
        first = float(m.group(1))
        last = float(m.group(2)) if m.group(2) else first
        out.append((first, max(first, last)))
    return out


def is_novel(title: str) -> bool:
    if _COMIC_SIGN.search(title):
        return False
    return bool(_NOVEL_PUBLISHER.search(title) or _EPUB.search(title))


def other_language(title: str) -> bool:
    """Tagged as untranslated, or as a translation that is not English."""
    return bool(_OTHER_LANGUAGE.search(title)) and not _ENGLISH.search(title)


def read(series_title: str, release_title: str, aliases: list[str] | tuple = ()) -> ReleaseInfo | None:
    """What a release holds of this series. None: not this series, or not a comic."""
    if _NOT_COMICS.search(release_title) or is_novel(release_title):
        return None
    names = [series_title, *aliases]
    rest = _after_series(names, _clean(release_title))
    if rest is None:
        return None
    # "Vol(1-10)" and "(Chapters 141-147)" carry contents; other brackets hold years, groups, tags.
    rest = re.sub(r"\b(vols?|volumes?|ch|chapters?)\.?\s*[(\[]([^)\]]*)[)\]]", r" \1 \2 ", rest, flags=re.I)
    rest = _GROUP.sub(lambda m: f" {m.group(1)} " if _USEFUL_GROUP.match(m.group(1)) else "  ", rest)
    rest = re.sub(r"(?<=\d)\s+(?:to|through)\s+(?=\d)", "-", rest, flags=re.I)
    rest = re.sub(r"\b(?:seasons?|episodes?|weeks?)\s*\d+(?:\s*[-&+,]\s*\d+)*", " ", rest, flags=re.I)
    first, *others = re.split(r"\s(?:[/|]|aka)\s", f" {rest} ")
    for other in others:
        # Books that number each part by itself: "Bookworm - Part 04 v01-07" is not volume 1 of part 1.
        if (part := _PART.search(other)) and not any(re.search(rf"\bpart {part.group(1)}\b", _key(n)) for n in names):
            return None
        first += " " + (m.group(0) if (m := _LAST_NUMBERS.search(_CLOSING.sub("", other.rstrip()))) else "")
    rest = re.sub(r"(?<=\d)x\d\b", "", first)  # "037x1": chapter 37 and an extra
    rest = re.sub(r"(\bv(?:ols?\.?|olumes?)?\s*\d+)\+(\d+)\b", r"\1 v\2", rest, flags=re.I)
    # "v01-07 + 31-37", "v01+72": two digits after volumes are volumes; chapters have three.
    rest = re.sub(r"(\bv(?:ols?\.?|olumes?)?\s*\d+(?:\s*-\s*v?\d+)?)\s*[+,]\s*(\d{2}(?:\s*-\s*\d{2})?)(?![\d.])", r"\1 v\2", rest, flags=re.I)
    rest = re.sub(r"\bparts?\s*\d+(?:\s*[-&+,]\s*\d+)*", " ", rest, flags=re.I)
    rest = re.sub(r"\bv\d+ ?(?=c\d+(?![\w]|\s*-))", " ", rest, flags=re.I)  # "v38c336" is a chapter
    compiled = _ranges(_AS_VOLUMES, rest)
    rest = _AS_VOLUMES.sub(" ", rest)
    volumes = _ranges(_VOLUMES, rest)
    rest = _VOLUMES.sub(" ", rest)
    rest = re.sub(r"\b(?:c|ch|chap|chapters?|issues?)\.?\s*(?=\d)|#", " ", rest, flags=re.I)
    version = combined_version(release_title)
    # "(= Vinland Saga Omnibus 13)" names the omnibus a single volume equals; it is not one.
    omnibus = bool(version or re.search(r"\bomnibus\b", re.sub(r"\(\s*=[^)]*\)", " ", release_title), re.I))
    return ReleaseInfo(volumes, compiled + _ranges(_CHAPTERS, rest), omnibus, version, compiled,
                       bool(SPECIAL_EDITION.search(release_title)), bool(COLORED.search(release_title)), quality(release_title))


def search_text(title: str) -> str:
    """A series title as a query. On nyaa '-word' excludes a word, and | ( ) " are operators."""
    title = title.translate({0x2019: "'", 0x2018: "'", 0x201C: " ", 0x201D: " ", 0xD7: " x "})
    title = re.sub(r'[|()"~:;,/]', " ", title)
    title = re.sub(r"(?<!\w)-+|-+(?!\w)", " ", title)
    return re.sub(r"\s+", " ", title).strip()
