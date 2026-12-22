"""Background jobs: find wanted issues, start downloads, import what finished, keep series current."""
import logging
import threading
import time
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from ..config import flag, get_settings
from ..db import SessionLocal
from ..decision import engine
from ..importer import convert, pipeline
from ..metadata import base as metadata
from ..models import Edition, Grab, Issue, Series, Torrent, TorrentFile, log, naive_now
from ..sources import blocklist, indexers, linker, qbittorrent, suwayomi, torrent_packs
from ..util import safe_error

logger = logging.getLogger("corgarr.jobs")
_lock = threading.Lock()  # jobs touch the same rows; run one at a time

# What the last contact with each service said: None when it worked, else the error. Read by the notices.
services: dict[str, str | None] = {"qbittorrent": None, "suwayomi": None, "library": None}


class Busy(RuntimeError):
    pass


@contextmanager
def exclusive(wait: float = 25):
    """The job lock for a web request: give up with a clear message instead of hanging."""
    if not _lock.acquire(timeout=wait):
        raise Busy("CorgArr is busy importing or searching. Try again in a moment.")
    try:
        yield
    finally:
        _lock.release()


# Searching ---------------------------------------------------------------------------
def _replaces(cand: engine.Candidate, on_disk: dict[int, int], profile) -> list[int]:
    """Issues whose file on disk this release would replace with a better format."""
    rank = profile.rank(cand.format)
    return [i for i in cand.issue_ids if -1 < on_disk.get(i, -1) < rank]


def _held(settings: dict[str, str], cands: list, on_disk: dict[int, int], profile) -> list:
    """Releases that wait for a person, because they would replace files and CorgArr is set to ask first."""
    return [c for c in cands if _replaces(c, on_disk, profile)] if flag(settings, "ask_before_upgrade") else []


def _failed_issues(db: Session, series: Series) -> set[int]:
    """Issues with a failed download. The schedule leaves them alone until an admin decides."""
    out: set[int] = set()
    for g in db.query(Grab).filter_by(series_id=series.id, status="failed"):
        edition = db.get(Edition, g.edition_id) if g.edition_id else None
        out |= {g.issue_id} if g.issue_id else set(edition.issue_ids) if edition else set()
    return out


def search_series(db: Session, settings: dict[str, str], series: Series, qb=None, sw=None,
                  only: set[int] | None = None, force: bool = False, issue_number: str | None = None,
                  upgrades: bool = False, chapters: list[dict] | None = None, ask_indexers: bool = True) -> int:
    """Run the decision engine for one series and start the downloads it picks.

    By default it covers the ticked issues of a monitored series. only limits it to given
    issues, ticked or not (a search a person asked for). force asks the indexers now,
    whatever the setting and however recently they were asked. upgrades allows replacing
    files on disk even when CorgArr is set to ask first. chapters: the linked source's list,
    when it was read already. ask_indexers=False leaves what they should be asked for in
    search_series.missing.
    """
    search_series.loaded, search_series.missing = 0, set()
    wanted = set(only) if only else engine.wanted_ids(series)
    if not force and not only:
        wanted -= _failed_issues(db, series)
    if not wanted:
        return 0
    profile = engine.profile_for(db, series)
    on_disk = engine.coverage(db, series)
    cov = engine.coverage(db, series, include_pending=True)
    cutoff = profile.rank(profile.cutoff)
    if not any(cov[i] == -1 or (profile.upgrade and cov[i] < cutoff) for i in wanted):
        return 0
    cands = torrent_packs.candidates(db, series) if qb else []
    if sw and series.suwayomi_manga_id and any(cov[i] == -1 for i in wanted):
        try:
            cands += suwayomi.candidates(db, sw, series, chapters)
            services["suwayomi"] = None
        except Exception as exc:
            _log_once(db, f"Suwayomi lookup failed for '{series.title}': {safe_error(exc)}")
    held = [] if upgrades else _held(settings, cands, on_disk, profile)
    cands = [c for c in cands if c not in held]
    picked = engine.plan(profile, wanted, cov, cands)
    series_id, title, started = series.id, series.title, 0
    chapters = [c for c in picked if c.source == "suwayomi"]
    for cand in (c for c in picked if c.source == "pack"):
        try:  # one unusable torrent must not stop the rest
            torrent_packs.grab(db, qb, series, cand)
            db.commit()
            started += 1
        except Exception as exc:
            db.rollback()
            for issue in cand.issue_ids:
                cov[issue] = on_disk.get(issue, -1)
            _log_once(db, f"Could not start '{Path(cand.title).name}' for '{title}': {safe_error(exc)}")
            series = db.get(Series, series_id)
    try:
        suwayomi.grab(db, sw, series, chapters)
        db.commit()
        started += len(chapters)
    except Exception as exc:
        db.rollback()
        for cand in chapters:
            cov[cand.issue_id] = on_disk.get(cand.issue_id, -1)
        _log_once(db, f"Suwayomi did not take the downloads for '{title}': {safe_error(exc)}")
        series = db.get(Series, series_id)
    # plan() raised cov for everything it picked; what is still -1 has no known release.
    missing = {i for i in wanted if cov[i] == -1}
    if not force:  # what a held release would bring needs no other one
        missing -= {i for c in held for i in c.issue_ids}
    if qb and missing and (force or flag(settings, "indexer_auto_search")):
        search_series.missing = missing
        if ask_indexers:
            search_series.loaded = indexers.auto_search(db, qb, settings["qbit_category"], series, force=force,
                                                        missing=missing, issue_number=issue_number,
                                                        for_issue=_single(only))
    return started


search_series.loaded = 0  # packs the last call loaded from indexers
search_series.missing = set()  # issues the last call would ask the indexers for


def _single(only: set[int] | None) -> int | None:
    return next(iter(only)) if only and len(only) == 1 else None


# Linking to a Suwayomi source ----------------------------------------------------------
LINK_AGAIN = {"wanted": timedelta(hours=6), "none": timedelta(days=3)}  # after sources failed; after nothing was found
PACK_FIRST = timedelta(minutes=30)  # how long a pack that was just loaded may take to show its files
linking: set[int] = set()  # series being looked for right now


def _link_due(db: Session, settings: dict[str, str], series: Series) -> bool:
    """Whether to look for this series on the sources by itself. Torrents, with their better formats, go first."""
    if series.suwayomi_manga_id or series.link_state not in LINK_AGAIN or not flag(settings, "suwayomi_auto_link"):
        return False
    if series.link_checked and naive_now() - series.link_checked < LINK_AGAIN[series.link_state]:
        return False
    return not db.query(Torrent).filter(Torrent.for_series == series.id, Torrent.state == "loading",
                                        Torrent.added > naive_now() - PACK_FIRST).count()


def link_series(series_id: int, force: bool = False) -> bool:
    """Find a series on the installed sources and link it. force: a person asked. True when it was linked.

    Sources are asked without the job lock; they can take minutes.
    """
    with SessionLocal() as db:
        settings, series = get_settings(db), db.get(Series, series_id)
        sw = suwayomi.from_settings(settings)
        if not sw or not series or series.suwayomi_manga_id or not (force or _link_due(db, settings, series)):
            return False
        cov = engine.coverage(db, series, include_pending=not force)
        ids = set(cov) if force else engine.wanted_ids(series)
        missing = {i.sort for i in series.issues if i.id in ids and i.sort is not None and cov.get(i.id, -1) == -1}
        if not missing:
            return False
        want = linker.Wanted(series.kind, series.names, series.year, series.authors, missing,
                             max((i.sort for i in series.issues if i.sort is not None), default=0))
        title = series.title
        try:
            sources = suwayomi.sources_for(sw, settings, series.kind)
        except Exception as exc:
            _log_once(db, f"Suwayomi could not be asked for '{title}': {safe_error(exc)}")
            return False
    if not sources or (series_id in linking and not force):  # find_link has marked it already
        return False
    linking.add(series_id)
    try:
        # English first, then sources for several languages, and none that serve another language only.
        order = {"en": 0, "all": 1}
        found = linker.search(sw, sorted((s for s in sources if s.get("lang", "all") in order), key=lambda s: order[s.get("lang", "all")]), want)
        with _lock, SessionLocal() as db:
            return _save_link(db, series_id, found, len(missing))
    finally:
        linking.discard(series_id)


def _save_link(db: Session, series_id: int, found: "linker.Outcome", missing: int) -> bool:
    series = db.get(Series, series_id)
    if not series or series.suwayomi_manga_id:
        return False  # removed, or linked by a person meanwhile
    unit = "chapter" if series.kind == "manga" else "issue"
    series.link_checked, best = naive_now(), found.best
    if best and db.query(Series).filter_by(suwayomi_manga_id=best.manga_id).count():
        best.sure, best.why, best = False, "another series is linked to it already", None
    for message in found.errors:
        _log_once(db, f"Looking for '{series.title}' on the sources: {message}")
    if best:
        note = f"“{best.title}” on {best.source}: {best.why}, {best.covers} of {missing} missing {unit}(s)"
        series.suwayomi_manga_id, series.link_state, series.link_info = best.manga_id, "auto", {"note": note, "options": []}
        log(db, "series", f"Linked '{series.title}' to {note}")
    elif found.options:
        series.link_state = "unsure"
        series.link_info = {"note": None, "options": [m.as_dict() for m in found.options[:8]]}
        log(db, "series", f"Found '{series.title}' on the sources, but not surely enough to link it. Choose on its page.")
    else:
        # A source that failed may have it, so that is asked again sooner.
        series.link_state, series.link_info = ("wanted" if found.errors else "none"), None
    db.commit()
    return bool(best)


def find_link(series_id: int) -> None:
    """The same, started by a person, in the background."""
    if series_id in linking:
        return
    linking.add(series_id)  # at once, so that the page shows it

    def run() -> None:
        try:
            if link_series(series_id, force=True):
                library_changed(series_id)
        except Exception:
            logger.exception("linking failed for series %s", series_id)
        finally:
            linking.discard(series_id)

    threading.Thread(target=run, daemon=True).start()


def _search(series_id: int, lock, only: set[int] | None = None, force: bool = False, upgrades: bool = False,
            problems: list[str] | None = None, link: bool = False) -> tuple[int, int]:
    """Search one series. link: when torrents brought nothing for what is missing, find it on a Suwayomi source."""
    started, loaded = _search_known(series_id, lock, only, force, upgrades, problems)
    if link and not loaded and link_series(series_id):
        started += _search_known(series_id, lock, only, False, upgrades, problems)[0]
    return started, loaded


def _search_known(series_id: int, lock, only: set[int] | None = None, force: bool = False, upgrades: bool = False,
                  problems: list[str] | None = None) -> tuple[int, int]:
    """Search one series. Returns (downloads started, packs loaded); problems collects sources that failed.

    The job lock is taken twice, briefly. Sources are asked without it, so a slow one holds up
    only this search, not the imports.
    """
    with SessionLocal() as db:
        settings, series = get_settings(db), db.get(Series, series_id)
        if not series:
            return 0, 0
        qb, sw = qbittorrent.from_settings(settings), suwayomi.from_settings(settings)
        wanted, cov = only or engine.wanted_ids(series), engine.coverage(db, series, include_pending=True)
        manga_id, title = series.suwayomi_manga_id, series.title
        numbers = [i.number for i in series.issues if only and i.id in only]
        chapters = []
        if sw and manga_id and any(cov.get(i, -1) == -1 for i in wanted):
            try:
                chapters = suwayomi.chapters_of(sw, manga_id, now=force)
                services["suwayomi"] = None
            except Exception as exc:
                _log_once(db, f"Suwayomi lookup failed for '{title}': {safe_error(exc)}")
                if problems is not None:
                    problems.append("Suwayomi")
    number = numbers[0] if len(numbers) == 1 else None
    with lock(), SessionLocal() as db:
        series = db.get(Series, series_id)
        if not series:
            return 0, 0
        started = search_series(db, settings, series, qb, sw, only=only, force=force, issue_number=number,
                                upgrades=upgrades, chapters=chapters, ask_indexers=False)
        missing = search_series.missing
        if not missing or not indexers.due(db, series, force):
            return started, 0
        texts = indexers.queries(series, number)
    with SessionLocal() as db:
        found = indexers.search(db, texts)
    if problems is not None:
        problems += [message.split(":")[0] for message in found[1]]
    with lock(), SessionLocal() as db:
        series = db.get(Series, series_id)
        if not series:
            return started, 0
        cov = engine.coverage(db, series, include_pending=True)
        missing = {i for i in missing if cov.get(i, 0) == -1}  # something may have come in meanwhile
        loaded = indexers.auto_search(db, qb, settings["qbit_category"], series, force=force, missing=missing,
                                      issue_number=number, for_issue=_single(only), found=found) if missing else 0
    return started, loaded


def _log_once(db: Session, message: str) -> None:
    """Log an error unless the same one is among the latest entries; repeated jobs repeat errors."""
    from ..models import History

    recent = db.query(History.message).order_by(History.id.desc()).limit(50)
    if message not in {row.message for row in recent}:
        log(db, "error", message)
    db.commit()


def search_now(series_id: int, issue_id: int | None = None, upgrades: bool = False) -> dict:
    """A search a person asked for: one series, or one issue of it. Returns what it started."""
    return _search_now(series_id, {issue_id} if issue_id else None, upgrades)


def _search_now(series_id: int, only: set[int] | None, upgrades: bool = False) -> dict:
    problems: list[str] = []
    grabbed, loaded = _search(series_id, exclusive, only=only, force=True, upgrades=upgrades, problems=problems)
    with SessionLocal() as db:
        series = db.get(Series, series_id)
        wanted = only or (engine.wanted_ids(series) if series else set())
        cov = engine.coverage(db, series, include_pending=True) if series else {}
        return {"grabbed": grabbed, "loaded": loaded, "still_missing": sum(1 for i in wanted if cov.get(i, -1) == -1),
                "qbittorrent": bool(get_settings(db)["qbit_url"]), "monitored": len(wanted),
                "failed": problems}


def search_wanted(force: bool = False, series_ids: set[int] | None = None, progress=None) -> dict:
    """Search every monitored series, or the ones given. One that fails does not stop the rest."""
    with SessionLocal() as db:
        ids = [row.id for row in db.query(Series.id).filter(Series.monitored.is_(True)).order_by(Series.title)
               if series_ids is None or row.id in series_ids]
    total = {"grabbed": 0, "loaded": 0, "failed": 0, "series": len(ids)}
    for n, series_id in enumerate(ids, 1):
        try:
            started, loaded = _search(series_id, lambda: _lock, force=force, link=True)
            total["grabbed"] += started
            total["loaded"] += loaded
        except Exception as exc:
            total["failed"] += 1
            logger.exception("search failed for series %s", series_id)
            with SessionLocal() as db:
                series = db.get(Series, series_id)
                _log_once(db, f"Search failed for '{series.title if series else series_id}': {safe_error(exc)}")
        if progress:
            progress(n, len(ids))
    return total


def upgrades_for(db: Session, series: Series) -> list[dict]:
    """Better releases in loaded packs that would replace files on disk, as the engine would pick them."""
    profile = engine.profile_for(db, series)
    wanted = engine.wanted_ids(series)
    if not wanted:
        return []
    on_disk = engine.coverage(db, series)
    cov = engine.coverage(db, series, include_pending=True)
    out = []
    for cand in engine.plan(profile, wanted, cov, torrent_packs.candidates(db, series)):
        replaced = _replaces(cand, on_disk, profile)
        if replaced:
            out.append({"title": Path(cand.title).name, "format": cand.format, "issue_ids": sorted(cand.issue_ids),
                        "replaces": len(replaced)})
    return out


# Downloads ---------------------------------------------------------------------------
def _targets(db: Session, g: Grab):
    return db.get(Series, g.series_id), (db.get(Issue, g.issue_id) if g.issue_id else None), \
        (db.get(Edition, g.edition_id) if g.edition_id else None)


def _finished(db: Session, g: Grab) -> None:
    """A download is in the library: earlier failures for the same thing no longer matter."""
    g.status, g.progress, g.error = "done", 1.0, None
    db.flush()
    series = db.get(Series, g.series_id)
    cov, profile = engine.coverage(db, series), engine.profile_for(db, series)
    for old in db.query(Grab).filter_by(status="failed", series_id=g.series_id).all():
        edition = db.get(Edition, old.edition_id) if old.edition_id else None
        ids = [old.issue_id] if old.issue_id else edition.issue_ids if edition else []
        if (old.issue_id, old.edition_id) == (g.issue_id, g.edition_id) or \
                (ids and all(cov.get(i, -1) >= profile.rank(old.format) for i in ids)):
            db.delete(old)


def sync_downloads() -> None:
    """Index new packs, update progress, import what finished. Runs every 15 seconds."""
    indexed: set[int] = set()  # series that got new pack files
    again: dict[int, set[int]] = {}  # issues whose release was given up
    with _lock, SessionLocal() as db:
        settings = get_settings(db)
        ready = True
        try:
            pipeline.require_library(db)
            services["library"] = None
        except pipeline.LibraryOffline as exc:
            ready = False  # downloads wait; nothing is imported into an empty mount point
            services["library"] = str(exc)
            if db.query(Grab).filter_by(status="pending").count():
                _log_once(db, f"Imports are paused. {exc}")
        db.commit()

        def pack_done(g: Grab, local: Path) -> None:
            series, issue, edition = _targets(db, g)
            pipeline.import_file(db, settings, local, series, issue, edition, g.format, "pack")
            _finished(db, g)

        def chapter_done(g: Grab, sw: suwayomi.Suwayomi) -> None:
            series, issue, edition = _targets(db, g)
            pipeline.require_library(db)
            dest = pipeline.library_path(series, issue, edition, ".cbz")
            staged = pipeline.staging_path(dest)
            try:
                sw.save_cbz(int(g.ref), staged)
                convert.check_zip(staged)
                pipeline.install(db, settings, series, issue, edition, staged, dest, g.format, "suwayomi",
                                 own_copy=True, checked=True)
            finally:
                staged.unlink(missing_ok=True)
            _finished(db, g)

        qb = qbittorrent.from_settings(settings)
        services["qbittorrent"] = None if not qb else services["qbittorrent"]
        if qb:
            try:
                torrent_packs.check_present(db, qb)
                services["qbittorrent"] = None
                indexed |= _index_packs(db, settings, qb)
                if ready:
                    torrent_packs.poll(db, qb, settings, pack_done, again)
            except Exception as exc:
                db.rollback()
                services["qbittorrent"] = safe_error(exc)
                logger.warning("qBittorrent sync failed: %s", safe_error(exc))
        sw = suwayomi.from_settings(settings)
        if sw and ready and db.query(Grab).filter_by(source="suwayomi", status="pending").count():
            try:
                suwayomi.poll(db, sw, settings, chapter_done, again)
                services["suwayomi"] = None
            except Exception as exc:
                db.rollback()
                services["suwayomi"] = safe_error(exc)
                logger.warning("Suwayomi sync failed: %s", safe_error(exc))
    if indexed:
        library_changed(*indexed)
    for series_id, issue_ids in again.items():
        try:  # the next best release, ticked or not: someone wanted these
            _search(series_id, lambda: _lock, only=issue_ids)
        except Exception as exc:
            logger.warning("could not look for another release: %s", safe_error(exc))


def _index_packs(db: Session, settings: dict[str, str], qb) -> set[int]:
    """Index packs whose file list has arrived. Returns the series to search again."""
    loading = [t.id for t in db.query(Torrent).filter_by(state="loading")]
    if not loading or not torrent_packs.index_pending(db, qb):
        return set()
    series_ids: set[int] = set()
    for torrent in db.query(Torrent).filter(Torrent.id.in_(loading), Torrent.state == "indexed").all():
        for tf in torrent.files:
            owner = db.get(Issue, tf.issue_id) if tf.issue_id else db.get(Edition, tf.edition_id) if tf.edition_id else None
            if owner:
                series_ids.add(owner.series_id)
        # Loaded for one issue a person asked for: finish that search, whether it is ticked or not.
        issue = db.get(Issue, torrent.for_issue) if torrent.for_issue else None
        if issue:
            torrent.for_issue = None
            search_series(db, settings, issue.series, qb, None, only={issue.id})
    return series_ids


def check_suwayomi() -> None:
    """See whether the Suwayomi server answers, when a series depends on it."""
    with SessionLocal() as db:
        sw = suwayomi.from_settings(get_settings(db))
        if not sw or not db.query(Series).filter(Series.suwayomi_manga_id.isnot(None)).count():
            services["suwayomi"] = None
            return
    try:
        sw.queue()
        services["suwayomi"] = None
    except Exception as exc:
        services["suwayomi"] = safe_error(exc)


def halt_all(db: Session, grabs: list[Grab]) -> None:
    """Stop these downloads and remove them, before what they belong to is changed or deleted."""
    for g in grabs:
        _halt(db, g)  # asks the network: nothing is written yet that others would wait for
    for g in grabs:
        db.delete(g)
    db.commit()


def _open(db: Session, grab_id: int, *states: str) -> Grab:
    """A download, checked under the job lock: it can finish while an admin's click waits for it."""
    g = db.get(Grab, grab_id)
    if not g or g.status not in states:
        raise Busy("This download has changed since the page was loaded.")
    return g


def _halt(db: Session, g: Grab) -> None:
    """Stop a download at its source. A source that does not answer does not prevent it."""
    settings = get_settings(db)
    try:
        if g.source == "pack":
            tf, qb = db.get(TorrentFile, int(g.ref)), qbittorrent.from_settings(settings)
            if tf:
                tf.status, tf.progress = "indexed", 0.0
                if qb and tf.torrent.state == "indexed":
                    qb.set_priority(tf.torrent.infohash, [tf.index], 0)
        elif g.status == "pending":
            sw = suwayomi.from_settings(settings)
            if sw:
                sw.dequeue(int(g.ref))
    except Exception as exc:
        logger.warning("could not stop download %s: %s", g.id, safe_error(exc))


def stop_grab(grab_id: int) -> None:
    """Stop a download and take the tick off its issues, so it does not start again."""
    with exclusive(), SessionLocal() as db:
        g = _open(db, grab_id, "pending", "failed")
        _halt(db, g)
        ids = [g.issue_id] if g.issue_id else db.get(Edition, g.edition_id).issue_ids if g.edition_id else []
        db.query(Issue).filter(Issue.id.in_(ids or [-1])).update({"monitored": False}, synchronize_session=False)
        log(db, "stopped", f"Stopped '{g.title}'. {len(ids)} issue(s) are no longer ticked.")
        db.delete(g)
        db.commit()


def block_grab(grab_id: int, reason: str = "Blocked by an admin") -> dict:
    """Block a download's release and look for another one for the same issues."""
    with exclusive(), SessionLocal() as db:
        g = _open(db, grab_id, "pending", "failed")
        series_id, issue_ids = torrent_packs.again_for(db, g)
        _halt(db, g)
        blocklist.block(db, g, g.error or reason)
        db.delete(g)
        db.commit()
    return _search_now(series_id, issue_ids or None)


def retry_grab(grab_id: int) -> None:
    """Fetch the same release once more, for the same issue or edition."""
    with exclusive(), SessionLocal() as db:
        _retry(db, _open(db, grab_id, "failed"))


def _retry(db: Session, g: Grab) -> None:
    settings, series = get_settings(db), db.get(Series, g.series_id)
    edition = db.get(Edition, g.edition_id) if g.edition_id else None
    ids = frozenset(edition.issue_ids if edition else [g.issue_id])
    cand = engine.Candidate(g.source, g.ref, g.format, ids, title=g.title, issue_id=g.issue_id, edition_id=g.edition_id)
    db.delete(g)
    db.flush()
    if g.source == "pack":
        qb, tf = qbittorrent.from_settings(settings), db.get(TorrentFile, int(g.ref))
        if not qb:
            raise ValueError("qBittorrent is not set up.")
        if not tf or tf.torrent.state != "indexed":
            raise ValueError("This pack is no longer available. Block the release to try another.")
        torrent_packs.grab(db, qb, series, cand)
    else:
        suwayomi.grab(db, suwayomi.from_settings(settings), series, [cand])
    db.commit()


def retry_all() -> dict:
    """Retry every failed download. Returns how many started again."""
    with exclusive(), SessionLocal() as db:
        ids = [g.id for g in db.query(Grab).filter_by(status="failed")]
        done = 0
        for grab_id in ids:
            try:
                _retry(db, db.get(Grab, grab_id))
                done += 1
            except Exception as exc:
                db.rollback()
                logger.info("retry of %s failed: %s", grab_id, safe_error(exc))
        return {"retried": done, "failed": len(ids) - done}


# Metadata refresh --------------------------------------------------------------------
REFRESH_AFTER = timedelta(hours=24)
FULL_AFTER = timedelta(days=30)
PER_RUN = 25  # series read in full in one run, per source


def refresh_series(db: Session, series: Series, data: metadata.SeriesData) -> list[str]:
    """Write fresh metadata into a series. Returns the numbers of issues that are new."""
    before = {i.number for i in series.issues}
    metadata.apply(db, series, data, monitor_new=bool(series.monitor_new))
    series.refreshed = series.refreshed_full = naive_now()
    series.source_issue_count = data.issue_count
    new = [i.number for i in series.issues if i.number not in before]
    if new:
        shown = ", ".join(f"#{n}" for n in new[:10]) + (f" and {len(new) - 10} more" if len(new) > 10 else "")
        log(db, "series", f"'{series.title}' has {len(new)} new issue(s): {shown}")
    db.commit()
    return new


def refresh_due() -> int:
    """Refresh series not looked at for a day, oldest first. Runs every hour. Returns how many changed."""
    changed: set[int] = set()
    cutoff = naive_now() - REFRESH_AFTER
    with SessionLocal() as db:
        sources = metadata.providers(get_settings(db))
        due: dict[str, list[tuple]] = {}
        rows = db.query(Series).filter((Series.refreshed.is_(None)) | (Series.refreshed < cutoff)).all()
        for s in sorted(rows, key=lambda s: (s.refreshed is not None, s.refreshed or cutoff)):
            due.setdefault(s.provider, []).append((s.id, s.provider_id, s.title, s.source_issue_count, s.refreshed_full))
    for name, series in due.items():
        source = sources.get(name)
        if not source:
            continue
        try:
            series = series[:300]
            counts = source.counts([row[1] for row in series])
        except Exception as exc:
            logger.info("%s refresh put off: %s", name, safe_error(exc))
            continue
        full = 0
        for series_id, provider_id, title, known, read_full in series:
            fresh = counts is not None and known is not None and counts.get(provider_id) == known \
                and read_full and naive_now() - read_full < FULL_AFTER
            data = None
            if not fresh:
                if full >= PER_RUN:
                    continue  # its turn comes in a later run
                full += 1
                try:
                    data = source.fetch(provider_id)  # no lock while waiting for the network
                except metadata.RateLimited:
                    break
                except Exception as exc:
                    with _lock, SessionLocal() as db:
                        _log_once(db, f"Could not refresh '{title}': {safe_error(exc)}")
            with _lock, SessionLocal() as db:
                row = db.get(Series, series_id)
                if row and data:
                    if refresh_series(db, row, data):
                        changed.add(series_id)
                elif row:
                    row.refreshed = naive_now()
                    db.commit()
    if changed:
        library_changed(*changed)
    return len(changed)


# Library -----------------------------------------------------------------------------
def scan_library() -> dict:
    with _lock, SessionLocal() as db:
        return pipeline.scan_library(db, get_settings(db))


def rematch_packs() -> None:
    """Match indexed pack files again; at startup this applies what a new version can tell apart."""
    try:
        with _lock, SessionLocal() as db:
            torrent_packs.rematch(db)
    except Exception:
        logger.exception("matching pack files failed")


_changes: set[int | None] = set()
_changes_lock = threading.Lock()
_worker: threading.Thread | None = None


def library_changed(*series_ids: int) -> None:
    """Call after series, issues or editions change: match packs again, then search those series.

    With no ids it covers every series. Calls that come close together are handled in one go.
    """
    global _worker
    with _changes_lock:
        _changes.update(series_ids or {None})
        if _worker and _worker.is_alive():
            return
        _worker = threading.Thread(target=_handle_changes, daemon=True)
        _worker.start()


def _handle_changes() -> None:
    global _worker
    while True:
        time.sleep(1.5)
        with _changes_lock:
            if not _changes:
                _worker = None
                return
            ids = set(_changes)
            _changes.clear()
        try:
            rematch_packs()
            search_wanted(series_ids=None if None in ids else ids)
        except Exception:
            logger.exception("handling library changes failed")


# Jobs a person starts ------------------------------------------------------------------
jobs: dict[str, dict] = {}


def _describe_search(r: dict) -> str:
    if not r["series"]:
        return "No series is monitored, so there was nothing to search for."
    parts = [f"started {r['grabbed']} download(s)" if r["grabbed"] else "",
             f"loaded {r['loaded']} pack(s)" if r["loaded"] else ""]
    done = " and ".join(p for p in parts if p) or "found nothing new"
    with SessionLocal() as db:
        ready = bool(get_settings(db)["qbit_url"])
    return f"Searched {r['series']} series: {done}." + (f" {r['failed']} could not be searched; see History." if r["failed"] else "") \
        + ("" if ready else " qBittorrent is not set up, so packs and indexers were skipped.")


def _describe_scan(r: dict) -> str:
    return f"Library folder checked: {r['added']} new file(s) recorded, {r['removed']} missing file(s) forgotten."


JOBS = {
    "search": lambda progress: _describe_search(search_wanted(force=True, progress=progress)),
    "scan": lambda progress: _describe_scan(scan_library()),
}


def start_job(name: str) -> dict:
    """Run a job in the background. Starting one that is running returns the running one."""
    if jobs.get(name, {}).get("running"):
        return jobs[name]
    state = jobs[name] = {"running": True, "done": 0, "of": 0, "message": None, "ok": None, "finished": None}

    def progress(done: int, of: int) -> None:
        state.update(done=done, of=of)

    def run() -> None:
        try:
            state.update(message=JOBS[name](progress), ok=True)
        except Exception as exc:
            state.update(message=safe_error(exc), ok=False)
        state.update(running=False, finished=naive_now().isoformat())

    threading.Thread(target=run, daemon=True).start()
    return state
