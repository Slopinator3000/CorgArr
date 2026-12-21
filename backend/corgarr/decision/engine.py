"""Decide what to download: best available format first, upgrades until the profile cutoff."""
from dataclasses import dataclass

from sqlalchemy.orm import Session

from ..models import DEFAULT_RANKING, Edition, EditionIssue, FormatProfile, Grab, Issue, LibraryFile, Series


@dataclass(frozen=True)
class Candidate:
    source: str  # pack | suwayomi
    ref: str  # torrent_file id | suwayomi chapter id
    format: str
    issue_ids: frozenset[int]  # every issue this release contains
    title: str = ""
    issue_id: int | None = None
    edition_id: int | None = None


def default_profile(db: Session) -> FormatProfile:
    profile = db.query(FormatProfile).order_by(FormatProfile.id).first()
    if not profile:
        profile = FormatProfile(name="Default", ranking=list(DEFAULT_RANKING), cutoff="omnibus", upgrade=True)
        db.add(profile)
        db.commit()
    return profile


def profile_for(db: Session, series: Series) -> FormatProfile:
    return series.profile or default_profile(db)


def coverage(db: Session, series: Series, include_pending: bool = False) -> dict[int, int]:
    """Best format rank held for each issue of the series. -1 means nothing on disk.

    An issue is covered by its own file or by any edition file that contains it.
    With include_pending, downloads in flight count as if they were on disk.
    """
    profile = profile_for(db, series)
    issue_ids = [i.id for i in series.issues]
    cov = {iid: -1 for iid in issue_ids}
    if not issue_ids:
        return cov
    contents: dict[int, list[int]] = {}
    for link in db.query(EditionIssue).filter(EditionIssue.issue_id.in_(issue_ids)):
        contents.setdefault(link.edition_id, []).append(link.issue_id)

    def apply(issue_id, edition_id, fmt):
        r = profile.rank(fmt)
        targets = [issue_id] if issue_id else contents.get(edition_id, [])
        for iid in targets:
            if iid in cov:
                cov[iid] = max(cov[iid], r)

    files = db.query(LibraryFile).filter(LibraryFile.recycled.is_(False)).filter(
        LibraryFile.issue_id.in_(issue_ids) | LibraryFile.edition_id.in_(list(contents) or [-1])
    )
    for f in files:
        apply(f.issue_id, f.edition_id, f.format)
    if include_pending:
        for g in db.query(Grab).filter(Grab.series_id == series.id, Grab.status == "pending"):
            apply(g.issue_id, g.edition_id, g.format)
    return cov


def plan(profile: FormatProfile, wanted: set[int], cov: dict[int, int], candidates: list[Candidate]) -> list[Candidate]:
    """Pick the releases to grab. Pure function: no database, no network.

    wanted: monitored issue ids. cov: current rank per issue (mutated as picks are made).
    A release is picked when it raises the rank of at least one wanted issue that is
    still below the cutoff. Missing issues are always eligible; issues already on disk
    only when the profile allows upgrades. Best format goes first, so an omnibus beats
    the single issues it contains.
    """
    cutoff = profile.rank(profile.cutoff)
    if cutoff < 0:
        cutoff = len(profile.ranking) - 1

    def eligible(iid: int) -> bool:
        have = cov.get(iid, -1)
        return iid in wanted and (have == -1 or (profile.upgrade and have < cutoff))

    def gain(c: Candidate) -> int:
        r = profile.rank(c.format)
        return sum(1 for iid in c.issue_ids if eligible(iid) and cov.get(iid, -1) < r)

    picked: list[Candidate] = []
    ordered = sorted(candidates, key=lambda c: (-profile.rank(c.format), -len(c.issue_ids & wanted)))
    for c in ordered:
        r = profile.rank(c.format)
        if r < 0 or gain(c) == 0:
            continue
        picked.append(c)
        for iid in c.issue_ids:
            cov[iid] = max(cov.get(iid, -1), r)
    return picked


def wanted_ids(series: Series) -> set[int]:
    return {i.id for i in series.issues if i.monitored}


def superseded_files(db: Session, edition: Edition, profile: FormatProfile) -> list[LibraryFile]:
    """Single-issue files made redundant by an edition file of a better format."""
    r = profile.rank(edition.format)
    ids = edition.issue_ids
    if not ids:
        return []
    files = db.query(LibraryFile).filter(LibraryFile.recycled.is_(False), LibraryFile.issue_id.in_(ids)).all()
    return [f for f in files if profile.rank(f.format) < r]


def refresh_requests(db: Session, series: Series) -> None:
    """Mark approved requests available once everything they asked for is on disk."""
    from ..models import Request

    cov = coverage(db, series)
    for req in db.query(Request).filter(Request.series_id == series.id, Request.status == "approved"):
        if req.issue_id:
            targets = [req.issue_id]
        elif req.edition_id:
            edition = db.get(Edition, req.edition_id)
            targets = edition.issue_ids if edition else []
        else:
            targets = [i.id for i in db.query(Issue).filter(Issue.series_id == series.id)]
        if targets and all(cov.get(i, -1) >= 0 for i in targets):
            req.status = "available"
