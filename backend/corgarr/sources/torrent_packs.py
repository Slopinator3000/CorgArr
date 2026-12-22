"""Torrent pack index: load big multi-issue torrents, map files to issues, download only what is needed."""
import base64
import hashlib
import logging
import re
import time
from datetime import timedelta
from pathlib import Path

import httpx
from sqlalchemy.orm import Session

from ..decision.engine import Candidate, wanted_ids
from ..importer.convert import Damaged
from ..importer.pipeline import LibraryOffline
from ..models import Edition, Grab, Series, Torrent, TorrentFile, log, naive_now, sort_key
from ..metadata import base as metadata
from ..metadata import combined
from ..parsing import filename, matcher, release
from ..util import safe_error
from . import blocklist
from .qbittorrent import QBit, map_path

logger = logging.getLogger("corgarr.packs")
SMALLEST_VOLUME = 12 * 1024 ** 2  # a manga volume smaller than this is a novel, or damaged


def infohash_from_torrent(data: bytes) -> str:
    """SHA-1 of the bencoded info dictionary (BitTorrent v1 infohash)."""
    span: dict[str, tuple[int, int]] = {}

    def skip(i: int, depth: int) -> int:
        c = data[i:i + 1]
        if c == b"i":
            return data.index(b"e", i) + 1
        if c == b"l":
            i += 1
            while data[i:i + 1] != b"e":
                i = skip(i, depth + 1)
            return i + 1
        if c == b"d":
            i += 1
            while data[i:i + 1] != b"e":
                colon = data.index(b":", i)
                key_end = colon + 1 + int(data[i:colon])
                key = data[colon + 1:key_end]
                end = skip(key_end, depth + 1)
                if depth == 0 and key == b"info":
                    span["info"] = (key_end, end)
                i = end
            return i + 1
        if c.isdigit():
            colon = data.index(b":", i)
            return colon + 1 + int(data[i:colon])
        raise ValueError("not a torrent file")

    try:
        skip(0, 0)
    except (ValueError, IndexError):
        raise ValueError("not a torrent file")
    if "info" not in span:
        raise ValueError("torrent has no info dictionary")
    start, end = span["info"]
    return hashlib.sha1(data[start:end]).hexdigest()


def infohash_from_magnet(uri: str) -> str:
    m = re.search(r"xt=urn:btih:([0-9a-fA-F]{40}|[A-Za-z2-7]{32})(?:&|$)", uri)
    if not m:
        raise ValueError("magnet link has no BitTorrent v1 infohash")
    value = m.group(1)
    return value.lower() if len(value) == 40 else base64.b32decode(value.upper()).hex()


def add_pack(db: Session, qb: QBit, category: str, *, magnet: str | None = None, torrent: bytes | None = None) -> Torrent:
    infohash = infohash_from_torrent(torrent) if torrent is not None else infohash_from_magnet(magnet)
    existing = db.query(Torrent).filter_by(infohash=infohash).first()
    if existing and existing.state != "gone":
        return existing
    qb.add(magnet=magnet, torrent=torrent, category=category)
    if existing:  # it was removed from qBittorrent and comes back: index it afresh
        forget_grabs(db, existing)
        existing.files.clear()
        existing.state, existing.added = "loading", naive_now()
        db.commit()
        return existing
    row = Torrent(infohash=infohash, state="loading")
    db.add(row)
    log(db, "pack", f"Pack {infohash[:8]} sent to qBittorrent")
    db.commit()
    return row


def forget_grabs(db: Session, torrent: Torrent) -> None:
    """Drop open downloads of a pack whose file records go away: those ids are used again for other files."""
    ids = [str(f.id) for f in torrent.files] or ["-"]
    db.query(Grab).filter(Grab.source == "pack", Grab.status != "done", Grab.ref.in_(ids)).delete(synchronize_session=False)


def _match_file(db: Session, tf: TorrentFile, by_title: matcher.Index | None = None, pieces: set[str] = frozenset()) -> None:
    parsed = filename.parse(tf.path)
    tf.issue_id = tf.edition_id = None
    if not parsed or (parsed.chapters and tf.path in pieces):
        return
    tf.parsed_series, tf.parsed_number = parsed.series, parsed.number
    tf.parsed_year, tf.parsed_format = parsed.year, parsed.format
    if Path(tf.path).suffix.lower() in (".epub", ".pdf") and tf.size < SMALLEST_VOLUME and parsed.is_collected:
        return  # a novel: manga volumes are far larger
    issue, edition = matcher.match(db, parsed, by_title)
    if not issue and not edition:
        edition = matcher.add_edition(db, parsed)
        if edition:
            combined.fill(db, edition.series)
    if edition and not edition.issue_links and edition.series.kind == "manga" and not edition.by_hand:
        # Names can tell which chapters a volume holds: "v67 c657-667", "001-006 as v01".
        run = parsed.chapters
        if not run and tf.torrent and (info := release.read(parsed.series, tf.torrent.name or "")) \
                and len(info.compiled) == 1 and info.volumes == [(sort_key(edition.number), sort_key(edition.number))]:
            run = info.compiled[0]
        if run:
            metadata.set_edition_range(db, edition, edition.series, *run)
    tf.issue_id = issue.id if issue else None
    tf.edition_id = edition.id if edition else None


def check_present(db: Session, qb: QBit) -> None:
    """Notice packs that were removed from qBittorrent, and ones that came back."""
    present = qb.hashes()
    for torrent in db.query(Torrent).all():
        here = torrent.infohash.lower() in present
        if here and torrent.state == "gone":
            torrent.state = "indexed" if torrent.files else "loading"
        elif not here and torrent.state != "gone" and naive_now() - torrent.added > timedelta(minutes=2):
            torrent.state = "gone"
            log(db, "pack", f"Pack '{torrent.name or torrent.infohash}' is no longer in qBittorrent")
            files = {str(f.id): f for f in torrent.files if f.status == "selected"}
            for g in db.query(Grab).filter(Grab.source == "pack", Grab.status == "pending", Grab.ref.in_(list(files) or ["-"])):
                g.status, g.error = "failed", "The torrent was removed from qBittorrent"
            for tf in files.values():
                tf.status, tf.progress = "indexed", 0.0
    db.commit()


def index_pending(db: Session, qb: QBit) -> int:
    """Index packs whose metadata has arrived. Every file is set to 'do not download' first."""
    done = 0
    for torrent in db.query(Torrent).filter_by(state="loading").all():
        try:
            files = qb.files(torrent.infohash)
            if not files:
                continue  # magnet metadata not there yet
            qb.set_priority(torrent.infohash, [f["index"] for f in files], 0)
            info = qb.info(torrent.infohash) or {}
            torrent.name = info.get("name") or torrent.infohash
            torrent.save_path = info.get("save_path")
            by_title, pieces = matcher.index(db), filename.split_volumes([f["name"] for f in files])
            for f in files:
                tf = TorrentFile(torrent=torrent, index=f["index"], path=f["name"], size=f.get("size", 0))
                db.add(tf)
                _match_file(db, tf, by_title, pieces)
            torrent.state = "indexed"
            matched = sum(1 for f in torrent.files if f.issue_id or f.edition_id)
            log(db, "pack", f"Indexed pack '{torrent.name}': {len(files)} files, {matched} matched")
            db.commit()
            done += 1
        except Exception as exc:  # one bad torrent must not keep the others waiting
            db.rollback()
            logger.warning("could not index a pack: %s", safe_error(exc))
    return done


def rematch(db: Session) -> int:
    """Match files that are not in use again. Call after the library changes.

    Returns how many gained a match. Files matched before are checked too, so a match that
    an earlier version got wrong is put right. Matches set by hand stay.
    """
    by_title, pieces = matcher.index(db), {}
    count = 0
    for tf in db.query(TorrentFile).filter(TorrentFile.status == "indexed", TorrentFile.manual.is_(False)).all():
        before = tf.issue_id or tf.edition_id
        if tf.torrent_id not in pieces:
            pieces[tf.torrent_id] = filename.split_volumes([f.path for f in tf.torrent.files])
        _match_file(db, tf, by_title, pieces[tf.torrent_id])
        count += bool(not before and (tf.issue_id or tf.edition_id))
    db.commit()
    return count


def _best_first(series: Series, tf: TorrentFile) -> tuple:
    """Sort key among files of the same thing. The planner keeps this order for equal formats."""
    name = f"{tf.torrent.name}/{tf.path}"
    return (filename.quality(name) if series.kind == "manga" else (), Path(tf.path).suffix.lower() in (".cbz", ".cbr"))


def candidates(db: Session, series: Series) -> list[Candidate]:
    """Files in loaded packs that hold something of this series, the better copy first."""
    issue_ids = [i.id for i in series.issues]
    editions = {e.id: e for e in series.editions}
    out = []
    blocked = blocklist.keys(db)
    query = db.query(TorrentFile).join(Torrent).filter(TorrentFile.status == "indexed", Torrent.state == "indexed").filter(
        TorrentFile.issue_id.in_(issue_ids or [-1]) | TorrentFile.edition_id.in_(list(editions) or [-1])
    )
    for tf in sorted(query, key=lambda tf: _best_first(series, tf), reverse=True):
        if blocklist.file_key(tf.torrent.infohash, tf.index) in blocked:
            continue
        if tf.edition_id:
            edition: Edition = editions[tf.edition_id]
            out.append(Candidate("pack", str(tf.id), edition.format, frozenset(edition.issue_ids),
                                 title=tf.path, edition_id=edition.id))
        else:
            out.append(Candidate("pack", str(tf.id), "issue", frozenset([tf.issue_id]),
                                 title=tf.path, issue_id=tf.issue_id))
    return out


def grab(db: Session, qb: QBit, series: Series, cand: Candidate) -> Grab:
    """Turn one file on inside its torrent and start the torrent."""
    tf = db.get(TorrentFile, int(cand.ref))
    qb.set_priority(tf.torrent.infohash, [tf.index], 1)
    qb.start(tf.torrent.infohash)
    tf.status = "selected"
    db.query(Grab).filter_by(source="pack", ref=str(tf.id), status="failed").delete()
    g = Grab(source="pack", ref=str(tf.id), series_id=series.id, issue_id=cand.issue_id,
             edition_id=cand.edition_id, format=cand.format, title=Path(tf.path).name)
    db.add(g)
    log(db, "grab", f"Selected '{Path(tf.path).name}' in pack '{tf.torrent.name}'")
    return g


# States in which qBittorrent is not trying to download, so no progress says nothing.
_WAITING = ("queued", "stopped", "paused", "checking", "moving", "meta")


# When each source was last looked at. After a gap, "no progress" says nothing about the download.
_looked: dict[str, float] = {}


def after_gap(source: str) -> bool:
    """True when this is the first look in five minutes: the server was off, or could not be reached."""
    before, _looked[source] = _looked.get(source), time.time()
    return before is None or time.time() - before > 300


def poll(db: Session, qb: QBit, settings: dict[str, str], on_complete, again: dict[int, set[int]] | None = None) -> dict[int, set[int]]:
    """Update progress of selected files; hand finished ones to on_complete(grab, local_path).

    Every torrent and file is dealt with and saved by itself. Fills and returns again: the
    issues, by series, that need another release because one was damaged or stalled.
    """
    again = {} if again is None else again
    by_torrent: dict[int, list[int]] = {}
    for g in db.query(Grab).filter_by(source="pack", status="pending").all():
        tf = db.get(TorrentFile, int(g.ref))
        if tf:
            by_torrent.setdefault(tf.torrent_id, []).append(g.id)
        else:
            g.status, g.error = "failed", "Its pack was forgotten"
    db.commit()
    fresh = after_gap("pack")
    for torrent_id, grab_ids in by_torrent.items():
        try:
            _poll_torrent(db, qb, settings, on_complete, db.get(Torrent, torrent_id), grab_ids, fresh, again)
        except (httpx.TransportError, LibraryOffline):
            raise  # nothing else will work either
        except Exception as exc:
            db.rollback()
            logger.warning("could not check a pack: %s", safe_error(exc))
    return again


def _local_path(settings: dict[str, str], info: dict, torrent: Torrent, name: str) -> Path:
    """Where a finished file is. With a folder for incomplete downloads it stays there until the torrent is done."""
    folders = [info.get("save_path") or torrent.save_path or "", info.get("download_path") or ""]
    paths = [Path(map_path(settings, f"{folder.rstrip('/')}/{name}")) for folder in folders if folder]
    return next((p for p in paths if p.is_file()), paths[0] if paths else Path(name))


def _poll_torrent(db: Session, qb: QBit, settings: dict[str, str], on_complete, torrent: Torrent,
                  grab_ids: list[int], fresh: bool, again: dict[int, set[int]]) -> None:
    progress = {f["index"]: f for f in qb.files(torrent.infohash)}
    info = qb.info(torrent.infohash)
    if not progress or info is None:
        return  # gone, or still being checked in: check_present decides
    state_name = str(info.get("state", "")).lower()
    waiting = fresh or any(word in state_name for word in _WAITING)
    for grab_id in grab_ids:
        g = db.get(Grab, grab_id)
        tf = db.get(TorrentFile, int(g.ref))
        state = progress.get(tf.index)
        if not state:
            g.status, g.error, tf.status = "failed", "File is no longer in the torrent", "indexed"
            log(db, "error", f"'{g.title}' is no longer in its torrent")
            db.commit()
            continue
        now_at = float(state.get("progress", 0))
        if waiting or g.moved is None or now_at > g.progress:
            g.moved = naive_now()
        tf.progress = g.progress = now_at
        db.commit()
        if now_at >= 1:
            if "moving" in state_name:
                continue  # its files are between two folders
            wanted = again_for(db, g)
            try:
                on_complete(g, _local_path(settings, info, torrent, state["name"]))
                tf.status = "imported"
                db.commit()
            except LibraryOffline:
                db.rollback()
                raise
            except Exception as exc:  # keep going with the other files
                db.rollback()
                if fail(db, db.get(Grab, grab_id), exc):
                    again.setdefault(wanted[0], set()).update(wanted[1])
        elif stalled(g, settings):
            wanted = again_for(db, g)
            qb.set_priority(torrent.infohash, [tf.index], 0)
            tf.status = "indexed"
            drop_stalled(db, g, settings)
            again.setdefault(wanted[0], set()).update(wanted[1])


def again_for(db: Session, g: Grab) -> tuple[int, set[int]]:
    """(series, issues) to find another release for when this download is given up.

    For an edition those are its wanted issues, or all of them when a person asked for an edition
    nobody ticked.
    """
    if g.issue_id:
        return g.series_id, {g.issue_id}
    edition, series = db.get(Edition, g.edition_id) if g.edition_id else None, db.get(Series, g.series_id)
    ids = set(edition.issue_ids) if edition else set()
    return g.series_id, (ids & wanted_ids(series) if series else set()) or ids


def fail(db: Session, g: Grab, exc: Exception) -> bool:
    """Record a failed import. A damaged release is blocked, and True is returned: look for another."""
    reason = safe_error(exc)
    log(db, "error", f"Import failed for '{g.title}': {reason}")
    damaged = isinstance(exc, Damaged)
    if damaged:
        blocklist.block(db, g, reason)
        if g.source == "pack" and (tf := db.get(TorrentFile, int(g.ref))):
            tf.status = "indexed"
        db.delete(g)
    else:
        g.status, g.error = "failed", reason
    db.commit()
    return damaged


def stalled(g: Grab, settings: dict[str, str]) -> bool:
    try:
        minutes = int(settings.get("stall_minutes") or 0)
    except ValueError:
        return False
    return minutes > 0 and g.moved is not None and naive_now() - g.moved > timedelta(minutes=minutes)


def drop_stalled(db: Session, g: Grab, settings: dict[str, str]) -> None:
    blocklist.block(db, g, f"No progress for {settings['stall_minutes']} minutes")
    db.delete(g)
    db.commit()
