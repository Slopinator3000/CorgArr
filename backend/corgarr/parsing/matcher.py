"""Link parsed file names to library issues and editions."""
from sqlalchemy.orm import Session

from ..models import Edition, Issue, Series, sort_key
from .filename import Parsed, normalize


def find_series(db: Session, parsed: Parsed) -> Series | None:
    key = normalize(parsed.series)
    hits = [s for s in db.query(Series).all() if normalize(s.title) == key]
    if not hits:
        return None
    if len(hits) > 1 and parsed.year:
        # Several runs share a title: take the latest one that started on or before the file's year.
        started = [s for s in hits if s.year and s.year <= parsed.year]
        if started:
            return max(started, key=lambda s: s.year)
    return hits[0]


def match(db: Session, parsed: Parsed) -> tuple[Issue | None, Edition | None]:
    """Return (issue, edition); at most one is set."""
    series = find_series(db, parsed)
    if not series:
        return None, None
    if parsed.is_collected:
        editions = [e for e in series.editions if parsed.number is None or e.number == parsed.number]
        same_format = [e for e in editions if e.format == parsed.format]
        if same_format:
            return None, same_format[0]
        # A bare "v03" parses as "volume"; accept the only edition with that number.
        if parsed.format == "volume" and len(editions) == 1:
            return None, editions[0]
        return None, None
    if parsed.number is None:
        return None, None
    target = sort_key(parsed.number)
    for issue in series.issues:
        if issue.number == parsed.number or (target is not None and issue.sort == target):
            return issue, None
    return None, None
