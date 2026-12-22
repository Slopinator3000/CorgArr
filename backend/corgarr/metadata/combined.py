"""Contents of printings that put several volumes in one book ("2-in-1", "3-in-1")."""
import re

from sqlalchemy.orm import Session

from ..models import EditionIssue, Series


def fill(db: Session, series: Series) -> int:
    """Give each N-in-1 edition the chapters of the single volumes it holds. Returns how many changed.

    They follow the volumes when those are corrected. Contents set by hand are left alone.
    """
    single = {e.number: e for e in series.editions if e.format == "volume" and not e.version}
    changed = 0
    for edition in series.editions:
        size = re.match(r"(\d)-in-1$", edition.version or "")
        if edition.by_hand or not size or not (edition.number or "").isdigit():
            continue
        n, book = int(size.group(1)), int(edition.number)
        ids: set[int] = set()
        for volume in range(n * (book - 1) + 1, n * book + 1):
            if str(volume) in single:
                ids.update(single[str(volume)].issue_ids)
        if ids and ids != set(edition.issue_ids):
            edition.issue_links = [link for link in edition.issue_links if link.issue_id in ids]
            have = set(edition.issue_ids)
            edition.issue_links.extend(EditionIssue(issue_id=i) for i in sorted(ids - have))
            changed += 1
    db.flush()
    return changed
