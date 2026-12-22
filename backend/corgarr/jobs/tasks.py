"""Background jobs: find wanted issues, start downloads, import what finished."""
import logging
import threading
from pathlib import Path

from sqlalchemy.orm import Session

from ..config import flag, get_settings
from ..db import SessionLocal
from ..decision import engine
from ..importer import convert, pipeline
from ..models import Edition, Grab, History, Issue, Series, log  # noqa: F401  (Issue is used by search_now)
from ..sources import indexers, qbittorrent, suwayomi, torrent_packs
from ..util import safe_error

logger = logging.getLogger("corgarr.jobs")
_lock = threading.Lock()  # jobs touch the same rows; run one at a time


def search_series(db: Session, settings: dict[str, str], series: Series, qb=None, sw=None,
                  only: set[int] | None = None, force: bool = False, issue_number: str | None = None) -> int:
    """Run the decision engine for one series and start the downloads it picks.

    By default it covers the monitored issues. only limits it to given issues, monitored or
    not (a search the user asked for). force also searches the indexers now, whatever the
    setting and however recently they were searched.
    """
    wanted = set(only) if only else engine.wanted_ids(series)
    if not wanted:
        return 0
    profile = engine.profile_for(db, series)
    cov = engine.coverage(db, series, include_pending=True)
    cutoff = profile.rank(profile.cutoff)
    if not any(cov[i] == -1 or (profile.upgrade and cov[i] < cutoff) for i in wanted):
        return 0
    cands = torrent_packs.candidates(db, series) if qb else []
    if sw and series.suwayomi_manga_id and any(cov[i] == -1 for i in wanted):
        try:
            cands += suwayomi.candidates(sw, series)
        except Exception as exc:
            log(db, "error", f"Suwayomi lookup failed for '{series.title}': {exc}")
    picked = engine.plan(profile, wanted, cov, cands)
    for cand in (c for c in picked if c.source == "pack"):
        torrent_packs.grab(db, qb, series, cand)
    suwayomi.grab(db, sw, series, [c for c in picked if c.source == "suwayomi"])
    db.commit()
    # plan() raised cov for everything it picked; what is still -1 has no known release.
    if qb and (force or flag(settings, "indexer_auto_search")) and any(cov[i] == -1 for i in wanted):
        search_series.loaded = indexers.auto_search(db, qb, settings["qbit_category"], series, force=force,
                                                     missing={i for i in wanted if cov[i] == -1}, issue_number=issue_number)
    return len(picked)


search_series.loaded = 0  # packs the last call loaded from indexers


def search_now(series_id: int, issue_id: int | None = None) -> dict:
    """A search the user asked for: one series, or one issue of it. Returns what it started."""
    with _lock, SessionLocal() as db:
        settings = get_settings(db)
        series = db.get(Series, series_id)
        qb, sw = qbittorrent.from_settings(settings), suwayomi.from_settings(settings)
        only = number = None
        if issue_id:
            issue = db.get(Issue, issue_id)
            only = {issue.id}
            number = issue.number
        search_series.loaded = 0
        grabbed = search_series(db, settings, series, qb, sw, only=only, force=True, issue_number=number)
        wanted = only or engine.wanted_ids(series)
        cov = engine.coverage(db, series, include_pending=True)
        return {"grabbed": grabbed, "loaded": search_series.loaded,
                "still_missing": sum(1 for i in wanted if cov.get(i, -1) == -1),
                "qbittorrent": bool(qb), "monitored": len(wanted)}


def search_wanted() -> int:
    with _lock, SessionLocal() as db:
        settings = get_settings(db)
        qb, sw = qbittorrent.from_settings(settings), suwayomi.from_settings(settings)
        total = 0
        for series in db.query(Series).all():
            try:
                total += search_series(db, settings, series, qb, sw)
            except Exception as exc:
                db.rollback()
                logger.exception("search failed for series %s", series.id)
                log(db, "error", f"Search failed for '{series.title}': {safe_error(exc)}")
                db.commit()
        return total


def _targets(db: Session, g: Grab):
    return db.get(Series, g.series_id), (db.get(Issue, g.issue_id) if g.issue_id else None), \
        (db.get(Edition, g.edition_id) if g.edition_id else None)


def sync_downloads() -> None:
    with _lock, SessionLocal() as db:
        settings = get_settings(db)
        ready = True
        if db.query(Grab).filter_by(status="pending").count():
            try:
                pipeline.require_library(db)
            except pipeline.LibraryOffline as exc:
                ready = False  # downloads wait; nothing is imported into an empty mount point
                last = db.query(History).order_by(History.id.desc()).first()
                message = f"Imports are paused. {exc}"
                if not last or last.message != message:
                    log(db, "error", message)
            db.commit()

        def pack_done(g: Grab, local: Path) -> None:
            series, issue, edition = _targets(db, g)
            pipeline.import_file(db, settings, local, series, issue, edition, g.format, "pack")
            g.status, g.progress = "done", 1.0

        def chapter_done(g: Grab, sw: suwayomi.Suwayomi) -> None:
            series, issue, edition = _targets(db, g)
            dest = pipeline.library_path(series, issue, edition, ".cbz")
            staged = pipeline.staging_path(dest)
            try:
                sw.save_cbz(int(g.ref), staged)
                convert.check_zip(staged)
                pipeline.install(db, settings, series, issue, edition, staged, dest, g.format, "suwayomi",
                                 own_copy=True, checked=True)
            finally:
                staged.unlink(missing_ok=True)
            g.status, g.progress = "done", 1.0

        qb = qbittorrent.from_settings(settings)
        if qb:
            try:
                if torrent_packs.index_pending(db, qb):
                    threading.Thread(target=search_wanted, daemon=True).start()
                if ready:
                    torrent_packs.poll(db, qb, settings, pack_done)
            except Exception:
                db.rollback()
                logger.exception("qBittorrent sync failed")
        sw = suwayomi.from_settings(settings)
        if sw and ready and db.query(Grab).filter_by(source="suwayomi", status="pending").count():
            try:
                suwayomi.poll(db, sw, chapter_done)
            except Exception:
                db.rollback()
                logger.exception("Suwayomi sync failed")


def scan_library() -> int:
    with _lock, SessionLocal() as db:
        return pipeline.scan_library(db, get_settings(db))


def rematch_packs() -> None:
    """Match indexed pack files again; at startup this applies what a new version can tell apart."""
    try:
        with _lock, SessionLocal() as db:
            torrent_packs.rematch(db)
    except Exception:
        logger.exception("matching pack files failed")


def library_changed() -> None:
    """Call after series, issues or editions change: re-match packs, then search."""
    def run():
        with _lock, SessionLocal() as db:
            torrent_packs.rematch(db)
        search_wanted()

    threading.Thread(target=run, daemon=True).start()


TASKS = {"search": search_wanted, "sync": sync_downloads, "scan": scan_library}
