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
    # Other names of a manga (romaji, English) count where no series has that very title.
    others: Index = {}
    for series in db.query(Series).filter(Series.aliases.isnot(None)):
        for key in {normalize(name) for name in series.names} - {normalize(series.title)}:
            others.setdefault(key, []).append(series)
    return {**others, **out}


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
    """Whether a file's year fits this issue: the year it came out, or the run's first year.

    Batman 001 (2016) is not issue 1 of the run that began in 2011. Manga chapters have no
    release dates here and are printed years later, so they are not checked.
    """
    if series.kind != "comic" or not _years_of(issue.release_date):
        return True
    years = {y for y in (parsed.year, parsed.folder_year) if y}
    first = min((i.release_date for i in series.issues if _years_of(i.release_date)), default=None)
    return not years or bool(years & (_years_of(issue.release_date) | _years_of(first) | {series.year}))


def _years_of(date: str | None) -> set[int]:
    """The years an issue can carry. The date on a cover runs months ahead of the sale, so around
    New Year there are two. Otherwise one: Amazing Spider-Man began anew in 2014 and in 2015."""
    if not (date or "")[:4].isdigit():
        return set()
    year, month = int(date[:4]), int(date[5:7]) if date[5:7].isdigit() else 0
    return {year} | ({year + 1} if month >= 10 or not month else set()) | ({year - 1} if month <= 3 else set())


def is_annual(title: str) -> bool:
    return "annual" in normalize(title).split()


def match(db: Session, parsed: Parsed, by_title: Index | None = None) -> tuple[Issue | None, Edition | None]:
    """Return (issue, edition); at most one is set."""
    if parsed.span:
        return None, None  # "v01-03" is not volume 1
    for series in _runs(db, parsed, by_title):
        if parsed.annual != is_annual(series.title):
            continue  # "Batman 001 Annual" is not Batman 1
        if parsed.number is None and parsed.format == "issue" and not parsed.special and series.kind == "manga":
            # "Look Back (2022) (Digital)": a work of one volume, or of one chapter, needs no number.
            books = [e for e in series.editions if e.format == "volume" and not e.version]
            if len(books) == 1 and not parsed.one_shot:
                return None, books[0]
            if len(series.issues) == 1 and not books:
                return series.issues[0], None
        if parsed.is_collected:
            editions = [e for e in series.editions if e.version == parsed.version and e.number == parsed.number
                        and (parsed.number or normalize(e.title) == normalize(parsed.series))]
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
    series = find_series(db, parsed) if parsed.is_collected and parsed.number and not parsed.span else None
    if not series or parsed.annual != is_annual(series.title):
        return None
    title = f"Vol. {parsed.number} ({parsed.version})" if parsed.version else f"{LABEL[parsed.format]} {parsed.number}"
    edition = Edition(format=parsed.format, title=title, number=parsed.number, version=parsed.version)
    series.editions.append(edition)
    db.flush()
    return edition
