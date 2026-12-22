"""Read torrent release titles: which series one is for, and which volumes and chapters it holds.

File names describe one book; release titles describe a set, for example:
    Tongari Boushi no Atelier / Witch Hat Atelier v01-14,082-095 (2019-2026) (Digital) (LuCaZ)
    Chainsaw Man v01-20 + 187-230 (2020-2025) (Digital) (1r0n)
    Vinland Saga (2013-2025) (Digital) (lfp-DCP, Rillant)
"""
import re
from dataclasses import dataclass, field

from .filename import combined_version, normalize

Range = tuple[float, float]

_NOT_COMICS = re.compile(r"\b(audiobooks?|light novels?|web novels?|LN|WN|soundtrack|OST)\b", re.I)
# What may follow the series name. Any other word means a different series ("Berserk of Gluttony").
_AFTER_TITLE = re.compile(
    r"(?:\d|(?:v|vol|vols|volume|volumes|c|ch|chap|chapter|chapters|issue|issues|tome|book)\s*\d"
    r"|(?:vol|vols|volume|volumes|ch|chapter|chapters|omnibus|deluxe|compendium|tpb|hc|hardcover|digital|colou?red|color"
    r"|complete|collection|collected|pack|megapack|series|comics?|manga|chronology|official|fan)\b)")
_NUM = r"(\d{1,4}(?:\.\d{1,2})?)"
_VOLUMES = re.compile(rf"\b(?:v|vols?|volumes?|tome)\.?\s*{_NUM}(?:\s*[-~–]\s*(?:v|vol\.?)?\s*{_NUM})?", re.I)
_CHAPTERS = re.compile(rf"(?<![\w.]){_NUM}(?:\s*[-~–]\s*(?:c|ch\.?)?\s*{_NUM})?(?![\w])", re.I)
_GROUP = re.compile(r"[(\[{]([^)\]}]*)[)\]}]")
# "(V2)" is a second revision, "(v01-v04)" is contents.
_USEFUL_GROUP = re.compile(r"(?!\s*v\d\s*$)\s*(?:v|vols?|volumes?|c|ch|chapters?)\.?\s*\d", re.I)


@dataclass
class ReleaseInfo:
    volumes: list[Range] = field(default_factory=list)
    chapters: list[Range] = field(default_factory=list)
    omnibus: bool = False  # its volume numbers count omnibus books, not single volumes
    version: str | None = None

    @property
    def whole_series(self) -> bool:
        """The title names no numbers: a pack of the whole series, as far as it says."""
        return not self.volumes and not self.chapters

    def has_chapter(self, number: float | None) -> bool:
        return number is not None and any(a <= number <= b for a, b in self.chapters)

    def has_volume(self, number: float | None) -> bool:
        return number is not None and any(a <= number <= b for a, b in self.volumes)

    def label(self) -> str:
        def show(ranges: list[Range]) -> str:
            return ", ".join(f"{a:g}" if a == b else f"{a:g}-{b:g}" for a, b in ranges)

        parts = []
        if self.volumes:
            kind = f"{self.version} " if self.version else "omnibus " if self.omnibus else ""
            parts.append(f"{kind}vol. {show(self.volumes)}")
        if self.chapters:
            parts.append(f"#{show(self.chapters)}")
        return " + ".join(parts) or "whole series"


def _clean(title: str) -> str:
    title = title.replace("_", " ").replace("×", " x ")
    if " " not in title.strip():  # Dotted.Release.Name
        title = title.replace(".", " ")
    return title


def _after_series(series_title: str, title: str) -> str | None:
    """The part of a release title behind the series name, or None when it is another series."""
    want = normalize(series_title.replace("×", " x "))
    if not want:
        return None
    # Leading [group] tags, then alternative names separated by " / " or " | ".
    offset = len(title) - len(re.sub(r"^\s*(?:[\[(][^\])]*[\])]\s*)+", "", title))
    starts = [offset] + [m.end() for m in re.finditer(r"\s[/|]\s", title)]
    for start in starts:
        for end in range(start + 1, len(title) + 1):
            if end < len(title) and title[end].isalnum() and title[end - 1].isalnum():
                continue  # inside a word
            if normalize(title[start:end]) != want:
                continue
            rest = title[end:]
            following = rest.lstrip(" -–:,.#+")
            if not following or following[0] in "([{/|=" or _AFTER_TITLE.match(following.lower()):
                return rest
            break
    return None


def _ranges(pattern: re.Pattern, text: str) -> list[Range]:
    out = []
    for m in pattern.finditer(text):
        first = float(m.group(1))
        last = float(m.group(2)) if m.group(2) else first
        out.append((first, max(first, last)))
    return out


def read(series_title: str, release_title: str) -> ReleaseInfo | None:
    """What a release holds of this series. None: not this series, or not a comic."""
    if _NOT_COMICS.search(release_title):
        return None
    rest = _after_series(series_title, _clean(release_title))
    if rest is None:
        return None
    # "Vol(1-10)" and "(Chapters 141-147)" carry contents; other brackets hold years, groups, tags.
    rest = re.sub(r"\b(vols?|volumes?|ch|chapters?)\.?\s*[(\[]([^)\]]*)[)\]]", r" \1 \2 ", rest, flags=re.I)
    rest = _GROUP.sub(lambda m: f" {m.group(1)} " if _USEFUL_GROUP.match(m.group(1)) else " ", rest)
    volumes = _ranges(_VOLUMES, rest)
    rest = _VOLUMES.sub(" ", rest)
    rest = re.sub(r"\b(?:c|ch|chap|chapters?|issues?)\.?\s*(?=\d)|#", " ", rest, flags=re.I)
    version = combined_version(release_title)
    # "(= Vinland Saga Omnibus 13)" names the omnibus a single volume equals; it is not one.
    omnibus = bool(version or re.search(r"\bomnibus\b", re.sub(r"\(\s*=[^)]*\)", " ", release_title), re.I))
    return ReleaseInfo(volumes, _ranges(_CHAPTERS, rest), omnibus, version)


def search_text(title: str) -> str:
    """A series title as a query. On nyaa '-word' excludes a word, and | ( ) " are operators."""
    title = title.translate({0x2019: "'", 0x2018: "'", 0x201C: " ", 0x201D: " ", 0xD7: " x "})
    title = re.sub(r'[|()"~:;,/]', " ", title)
    title = re.sub(r"(?<!\w)-+|-+(?!\w)", " ", title)
    return re.sub(r"\s+", " ", title).strip()
