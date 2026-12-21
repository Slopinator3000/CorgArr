"""Background jobs: find wanted issues, start downloads, import what finished."""
import logging
import threading
from pathlib import Path

from sqlalchemy.orm import Session

from ..config import flag, get_settings
from ..db import SessionLocal
from ..decision import engine
from ..importer import pipeline
from ..models import Edition, Grab, Issue, Series, log
from ..sources import indexers, qbittorrent, suwayomi, torrent_packs
from ..util import safe_error

logger = logging.getLogger("corgarr.jobs")
_lock = threading.Lock()  # jobs touch the same rows; run one at a time


def search_series(db: Session, settings: dict[str, str], series: Series, qb=None, sw=None) -> int:
    """Run the decision engine for one series and start the downloads it picks."""
    wanted = engine.wanted_ids(series)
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
    if qb and flag(settings, "indexer_auto_search") and any(cov[i] == -1 for i in wanted):
        indexers.auto_search(db, qb, settings["qbit_category"], series)
    return len(picked)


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

        def pack_done(g: Grab, local: Path) -> None:
            series, issue, edition = _targets(db, g)
            pipeline.import_file(db, settings, local, series, issue, edition, g.format, "pack")
            g.status, g.progress = "done", 1.0

        def chapter_done(g: Grab, sw: suwayomi.Suwayomi) -> None:
            series, issue, edition = _targets(db, g)
            dest = pipeline.library_path(series, issue, edition, ".cbz")
            sw.save_cbz(int(g.ref), dest)
            pipeline.register(db, settings, series, issue, edition, dest, g.format, "suwayomi", write_comicinfo=True)
            g.status, g.progress = "done", 1.0

        qb = qbittorrent.from_settings(settings)
        if qb:
            try:
                if torrent_packs.index_pending(db, qb):
                    threading.Thread(target=search_wanted, daemon=True).start()
                torrent_packs.poll(db, qb, settings, pack_done)
            except Exception:
                db.rollback()
                logger.exception("qBittorrent sync failed")
        sw = suwayomi.from_settings(settings)
        if sw and db.query(Grab).filter_by(source="suwayomi", status="pending").count():
            try:
                suwayomi.poll(db, sw, chapter_done)
            except Exception:
                db.rollback()
                logger.exception("Suwayomi sync failed")


def scan_library() -> int:
    with _lock, SessionLocal() as db:
        return pipeline.scan_library(db, get_settings(db))


def library_changed() -> None:
    """Call after series, issues or editions change: re-match packs, then search."""
    def run():
        with _lock, SessionLocal() as db:
            torrent_packs.rematch(db)
        search_wanted()

    threading.Thread(target=run, daemon=True).start()


TASKS = {"search": search_wanted, "sync": sync_downloads, "scan": scan_library}
