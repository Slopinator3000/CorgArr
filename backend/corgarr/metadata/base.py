"""Metadata provider interface and the code that writes provider data into the library."""
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from ..models import Edition, EditionIssue, Issue, Series, sort_key

USER_AGENT = "CorgArr/0.1 (self-hosted library manager)"


@dataclass
class IssueData:
    number: str
    title: str | None = None
    release_date: str | None = None


@dataclass
class EditionData:
    format: str
    title: str
    number: str | None = None
    issue_numbers: list[str] = field(default_factory=list)
    provider_id: str | None = None


@dataclass
class SeriesResult:
    provider: str
    provider_id: str
    kind: str
    title: str
    year: int | None = None
    publisher: str | None = None
    cover_url: str | None = None
    description: str | None = None
    issue_count: int | None = None
    banner_url: str | None = None  # a wide picture, for backdrops
    genres: list[str] = field(default_factory=list)
    score: int | None = None  # readers' average, out of 100


@dataclass
class SeriesData(SeriesResult):
    issues: list[IssueData] = field(default_factory=list)
    editions: list[EditionData] = field(default_factory=list)
    aliases: list[str] = field(default_factory=list)  # other names it is released under
    authors: str | None = None


class RateLimited(RuntimeError):
    """The source asks to be left alone for a while."""


_resting: dict[str, float] = {}  # source name -> when it may be asked again


def check_rest(name: str, label: str) -> None:
    """Call before asking a source. Raises while it is to be left alone."""
    import time

    wait = _resting.get(name, 0) - time.time()
    if wait > 0:
        raise RateLimited(f"{label} is limiting requests. Try again in about {int(wait // 60) + 1} minute(s).")


def note_refusal(name: str, label: str, response) -> None:
    """Call with every answer. A 429 is respected for as long as the source says, at least a minute."""
    import time

    if response.status_code == 429:
        asked = response.headers.get("Retry-After", "")
        _resting[name] = time.time() + max(60, min(int(asked) if asked.isdigit() else 300, 3600))
        check_rest(name, label)


class Provider:
    name: str
    kind: str

    def counts(self, provider_ids: list[str]) -> dict[str, int] | None:
        """Issue counts for many series at once, or None when the source cannot give them."""
        return None

    def search(self, query: str) -> list[SeriesResult]:
        raise NotImplementedError

    def fetch(self, provider_id: str) -> SeriesData:
        raise NotImplementedError

    def discover(self) -> dict[str, list[SeriesResult]]:
        """Lists for the Discover page, by heading. Empty when the source has none."""
        return {}


GENRES = ("Action", "Adventure", "Comedy", "Drama", "Fantasy", "Horror", "Mystery", "Psychological", "Romance",
          "Sci-Fi", "Slice of Life", "Sports", "Supernatural", "Thriller")
_genre_cache: dict[str, tuple[float, list[SeriesResult]]] = {}


def by_genre(genre: str) -> list[SeriesResult]:
    """The most popular manga of a genre, cached like the Discover lists. Comic sources know no genres."""
    import time

    from .anilist import AniList

    cached = _genre_cache.get(genre)
    if not cached or time.time() - cached[0] > DISCOVER_TTL:
        cached = _genre_cache[genre] = (time.time(), AniList().by_genre(genre))
    return cached[1]


_discover_cache: dict[str, tuple[float, dict[str, list[SeriesResult]]]] = {}
DISCOVER_TTL = 6 * 3600


def discover(settings: dict[str, str]) -> tuple[dict[str, list[SeriesResult]], list[str]]:
    """Discover lists from every configured source, cached for six hours."""
    import time

    sections: dict[str, list[SeriesResult]] = {}
    errors = []
    for name, provider in providers(settings).items():
        cached = _discover_cache.get(name)
        if not cached or time.time() - cached[0] > DISCOVER_TTL:
            try:
                cached = (time.time(), provider.discover())
                _discover_cache[name] = cached
            except Exception as exc:
                from ..util import safe_error

                # Not asked again for five minutes; until then the older lists show, if there are any.
                stale = cached[1] if cached else {}
                cached = _discover_cache[name] = (time.time() - DISCOVER_TTL + 300, stale)
                errors.append(f"{name}: {safe_error(exc)}"[:300])
        sections.update(cached[1])
    return sections, errors


def providers(settings: dict[str, str]) -> dict[str, Provider]:
    from .anilist import AniList
    from .comicvine import ComicVine
    from .metron import Metron

    out: dict[str, Provider] = {"anilist": AniList()}
    if settings.get("comicvine_api_key"):
        out["comicvine"] = ComicVine(settings["comicvine_api_key"])
    if settings.get("metron_username"):
        out["metron"] = Metron(settings["metron_username"], settings["metron_password"])
    return out


_fetched: dict[tuple[str, str], tuple[float, SeriesData]] = {}


def fetch_recent(provider: Provider, provider_id: str) -> SeriesData:
    """A series' data, read at most once in ten minutes: a preview and the import that follows share it."""
    import time

    key = (provider.name, provider_id)
    if key not in _fetched or time.time() - _fetched[key][0] > 600:
        _fetched[key] = (time.time(), provider.fetch(provider_id))
    return _fetched[key][1]


def apply(db: Session, series: Series, data: SeriesData, monitor_new: bool) -> None:
    """Upsert provider data into a series. What a person changed, removed or set by hand stays that way."""
    series.title, series.year = data.title, data.year
    series.publisher, series.description, series.cover_url = data.publisher, data.description, data.cover_url
    if data.authors:
        series.authors = data.authors
    if data.aliases:
        series.aliases = "\n".join(data.aliases)
    by_number = {i.number: i for i in series.issues}
    for item in data.issues:
        issue = by_number.get(item.number)
        if not issue:
            issue = Issue(number=item.number, sort=sort_key(item.number), monitored=monitor_new)
            series.issues.append(issue)
            by_number[item.number] = issue
        issue.title, issue.release_date = item.title or issue.title, item.release_date or issue.release_date
    db.flush()
    if data.issues:
        _drop_unlisted(db, series, {i.number for i in data.issues})
        by_number = {i.number: i for i in series.issues}
    by_key = {e.source_key: e for e in series.editions if e.source_key}
    unkeyed = {(e.format, e.number): e for e in series.editions if not e.version and not e.source_key}
    dropped = set((series.dropped_editions or "").splitlines())
    for item in data.editions:
        key = f"{item.format}:{item.number or item.title}"
        if key in dropped:
            continue
        edition = by_key.get(key) or unkeyed.get((item.format, item.number))
        if not edition:
            edition = Edition(format=item.format, title=item.title, number=item.number, provider_id=item.provider_id)
            series.editions.append(edition)
            db.flush()
        edition.source_key = key
        if edition.by_hand is None and not edition.issue_links:
            edition.by_hand = False
        inside = {by_number[n].id for n in item.issue_numbers if n in by_number}
        if edition.by_hand is False and inside and inside != set(edition.issue_ids):
            edition.issue_links.clear()
            db.flush()
            edition.issue_links.extend(EditionIssue(issue_id=i) for i in sorted(inside))
    db.flush()
    from .combined import fill

    fill(db, series)


def drop_edition(series: Series, edition: Edition) -> None:
    """Remember that an admin removed this edition, so a refresh does not bring it back."""
    key = edition.source_key or (None if edition.by_hand or edition.version else f"{edition.format}:{edition.number or edition.title}")
    if key:
        series.dropped_editions = "\n".join(sorted({*(series.dropped_editions or "").splitlines(), key}))


def _drop_unlisted(db: Session, series: Series, listed: set[str]) -> None:
    """Issues the source no longer lists, for example after it renumbered one.

    One nothing refers to is removed; one with a file, a download, a request or a place in a
    collection stays, without its tick. Many at once look like a fault at the source: nothing is done.
    """
    from ..models import CollectionEntry, Grab, LibraryFile, Request, TorrentFile

    gone = [i for i in series.issues if i.number not in listed]
    if not gone or len(gone) > max(3, len(series.issues) // 10):
        return
    hand_set = {link.issue_id for e in series.editions if e.by_hand for link in e.issue_links}
    for issue in gone:
        if issue.id in hand_set or any(db.query(t).filter(t.issue_id == issue.id).count()
                                       for t in (LibraryFile, Grab, Request, CollectionEntry)):
            issue.monitored = False
            continue
        for edition in series.editions:
            edition.issue_links[:] = [link for link in edition.issue_links if link.issue_id != issue.id]
        db.query(TorrentFile).filter_by(issue_id=issue.id).update({"issue_id": None, "manual": False})
        series.issues.remove(issue)
    db.flush()


def set_edition_range(db: Session, edition: Edition, series: Series, first: float, last: float) -> None:
    """Set an edition's contents to every issue numbered first..last."""
    edition.issue_links.clear()
    db.flush()
    for issue in series.issues:
        if issue.sort is not None and first <= issue.sort <= last:
            edition.issue_links.append(EditionIssue(issue_id=issue.id))
