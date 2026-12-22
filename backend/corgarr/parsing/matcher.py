"""Link parsed file names to library issues and editions."""
from sqlalchemy.orm import Session

from ..models import Edition, Issue, Series, sort_key
from .filename import Parsed, normalize


Index = dict[str, list[Series]]


def index(db: Session) -> Index:
    """Library series by comparable title. Build it once to match many files."""
    out: Index = {}
    for series in db.query(Series):
        out.setdefault(normalize(series.title), []).append(series)
    return out


def _runs(db: Session, parsed: Parsed, by_title: Index | None = None) -> list[Series]:
    """Library series a file can belong to, the likeliest first.

    Several runs share a title: Batman began in 1940, 2011 and 2016. A file cannot be older
    than its run. With no year to go by, a title the library has twice is left unmatched.
    """
    hits = (by_title if by_title is not None else index(db)).get(normalize(parsed.series), [])
    year = parsed.year or parsed.folder_year
    if not year:
        return hits if len(hits) == 1 else []
    # Cover dates run ahead of sale dates, so a year either way is the same run.
    fits = [s for s in hits if not s.year or s.year <= year + 1]
    return sorted(fits, key=lambda s: (s.year or 0) > year or -(s.year or 0))


def find_series(db: Session, parsed: Parsed) -> Series | None:
    runs = _runs(db, parsed)
    return runs[0] if runs else None


def _right_run(series: Series, issue: Issue, parsed: Parsed) -> bool:
    """Whether a file's year fits this issue: near its release, or naming the run's first year.

    Batman 001 (2016) is not issue 1 of the run that began in 2011. Manga chapters have no
    release dates here and are printed years later, so they are not checked.
    """
    released = int(issue.release_date[:4]) if (issue.release_date or "")[:4].isdigit() else None
    if series.kind != "comic" or not released:
        return True
    years = [y for y in (parsed.year, parsed.folder_year) if y]
    return not years or any(abs(y - start) <= 1 for y in years for start in (released, series.year or released))


def match(db: Session, parsed: Parsed, by_title: Index | None = None) -> tuple[Issue | None, Edition | None]:
    """Return (issue, edition); at most one is set."""
    for series in _runs(db, parsed, by_title):
        if parsed.is_collected:
            editions = [e for e in series.editions
                        if e.version == parsed.version and (parsed.number is None or e.number == parsed.number)]
            same_format = [e for e in editions if e.format == parsed.format]
            if same_format:
                return None, same_format[0]
            # A bare "v03" parses as "volume"; accept the only edition with that number.
            if parsed.format == "volume" and len(editions) == 1:
                return None, editions[0]
        elif parsed.number is not None:
            target = sort_key(parsed.number)
            for issue in series.issues:
                if (issue.number == parsed.number or (target is not None and issue.sort == target)) \
                        and _right_run(series, issue, parsed):
                    return issue, None
    return None, None


LABEL = {"tpb": "TPB", "volume": "Vol.", "hardcover": "Hardcover", "omnibus": "Omnibus"}


def add_edition(db: Session, parsed: Parsed) -> Edition | None:
    """Make the collected edition a numbered file is, when its series is in the library."""
    series = find_series(db, parsed) if parsed.is_collected and parsed.number else None
    if not series:
        return None
    title = f"Vol. {parsed.number} ({parsed.version})" if parsed.version else f"{LABEL[parsed.format]} {parsed.number}"
    edition = Edition(format=parsed.format, title=title, number=parsed.number, version=parsed.version)
    series.editions.append(edition)
    db.flush()
    return edition
