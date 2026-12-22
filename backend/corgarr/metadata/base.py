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


@dataclass
class SeriesData(SeriesResult):
    issues: list[IssueData] = field(default_factory=list)
    editions: list[EditionData] = field(default_factory=list)


class Provider:
    name: str
    kind: str

    def search(self, query: str) -> list[SeriesResult]:
        raise NotImplementedError

    def fetch(self, provider_id: str) -> SeriesData:
        raise NotImplementedError

    def discover(self) -> dict[str, list[SeriesResult]]:
        """Lists for the Discover page, by heading. Empty when the source has none."""
        return {}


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

                errors.append(f"{name}: {safe_error(exc)}"[:300])
                if not cached:
                    continue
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


def apply(db: Session, series: Series, data: SeriesData, monitor_new: bool) -> None:
    """Upsert provider data into a series. Never removes issues or hand-made editions."""
    series.title, series.year = data.title, data.year
    series.publisher, series.description, series.cover_url = data.publisher, data.description, data.cover_url
    by_number = {i.number: i for i in series.issues}
    for item in data.issues:
        issue = by_number.get(item.number)
        if not issue:
            issue = Issue(number=item.number, sort=sort_key(item.number), monitored=monitor_new)
            series.issues.append(issue)
            by_number[item.number] = issue
        issue.title, issue.release_date = item.title or issue.title, item.release_date or issue.release_date
    db.flush()
    existing = {(e.format, e.number): e for e in series.editions if not e.version}
    for item in data.editions:
        edition = existing.get((item.format, item.number))
        if not edition:
            edition = Edition(format=item.format, title=item.title, number=item.number, provider_id=item.provider_id)
            series.editions.append(edition)
            db.flush()
        have = set(edition.issue_ids)
        for number in [] if have else item.issue_numbers:  # contents already known or set by hand stay
            issue = by_number.get(number)
            if issue and issue.id not in have:
                edition.issue_links.append(EditionIssue(issue_id=issue.id))
                have.add(issue.id)
    db.flush()
    from .combined import fill

    fill(db, series)


def set_edition_range(db: Session, edition: Edition, series: Series, first: float, last: float) -> None:
    """Set an edition's contents to every issue numbered first..last."""
    edition.issue_links.clear()
    db.flush()
    for issue in series.issues:
        if issue.sort is not None and first <= issue.sort <= last:
            edition.issue_links.append(EditionIssue(issue_id=issue.id))
