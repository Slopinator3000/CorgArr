"""Torrent pack index: load big multi-issue torrents, map files to issues, download only what is needed."""
import base64
import hashlib
import re
from pathlib import Path

from sqlalchemy.orm import Session

from ..decision.engine import Candidate
from ..models import Edition, Grab, Series, Torrent, TorrentFile, log
from ..metadata import combined
from ..parsing import filename, matcher
from .qbittorrent import QBit, map_path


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
    if existing:
        return existing
    qb.add(magnet=magnet, torrent=torrent, category=category)
    row = Torrent(infohash=infohash, state="loading")
    db.add(row)
    log(db, "pack", f"Pack {infohash[:8]} sent to qBittorrent")
    db.commit()
    return row


def _match_file(db: Session, tf: TorrentFile, by_title: matcher.Index | None = None) -> None:
    parsed = filename.parse(tf.path)
    tf.issue_id = tf.edition_id = None
    if not parsed:
        return
    tf.parsed_series, tf.parsed_number = parsed.series, parsed.number
    tf.parsed_year, tf.parsed_format = parsed.year, parsed.format
    issue, edition = matcher.match(db, parsed, by_title)
    if not issue and not edition:
        edition = matcher.add_edition(db, parsed)
        if edition:
            combined.fill(db, edition.series)
    tf.issue_id = issue.id if issue else None
    tf.edition_id = edition.id if edition else None


def index_pending(db: Session, qb: QBit) -> int:
    """Index packs whose metadata has arrived. Every file is set to 'do not download' first."""
    done = 0
    for torrent in db.query(Torrent).filter_by(state="loading"):
        files = qb.files(torrent.infohash)
        if not files:
            continue  # magnet metadata not there yet
        qb.set_priority(torrent.infohash, [f["index"] for f in files], 0)
        info = qb.info(torrent.infohash) or {}
        torrent.name = info.get("name") or torrent.infohash
        torrent.save_path = info.get("save_path")
        by_title = matcher.index(db)
        for f in files:
            tf = TorrentFile(torrent=torrent, index=f["index"], path=f["name"], size=f.get("size", 0))
            db.add(tf)
            _match_file(db, tf, by_title)
        torrent.state = "indexed"
        matched = sum(1 for f in torrent.files if f.issue_id or f.edition_id)
        log(db, "pack", f"Indexed pack '{torrent.name}': {len(files)} files, {matched} matched")
        done += 1
    db.commit()
    return done


def rematch(db: Session) -> int:
    """Match files that are not in use again. Call after the library changes.

    Returns how many gained a match. Files matched before are checked too, so a match that
    an earlier version got wrong is put right. Matches set by hand stay.
    """
    by_title = matcher.index(db)
    count = 0
    for tf in db.query(TorrentFile).filter(TorrentFile.status == "indexed", TorrentFile.manual.is_(False)).all():
        before = tf.issue_id or tf.edition_id
        _match_file(db, tf, by_title)
        count += bool(not before and (tf.issue_id or tf.edition_id))
    db.commit()
    return count


def candidates(db: Session, series: Series) -> list[Candidate]:
    issue_ids = [i.id for i in series.issues]
    editions = {e.id: e for e in series.editions}
    out = []
    query = db.query(TorrentFile).filter(TorrentFile.status == "indexed").filter(
        TorrentFile.issue_id.in_(issue_ids or [-1]) | TorrentFile.edition_id.in_(list(editions) or [-1])
    )
    for tf in query:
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
    g = Grab(source="pack", ref=str(tf.id), series_id=series.id, issue_id=cand.issue_id,
             edition_id=cand.edition_id, format=cand.format, title=Path(tf.path).name)
    db.add(g)
    log(db, "grab", f"Selected '{Path(tf.path).name}' in pack '{tf.torrent.name}'")
    return g


def poll(db: Session, qb: QBit, settings: dict[str, str], on_complete) -> None:
    """Update progress of selected files; hand finished ones to on_complete(grab, local_path)."""
    pending = db.query(Grab).filter_by(source="pack", status="pending").all()
    by_torrent: dict[int, list[tuple[Grab, TorrentFile]]] = {}
    for g in pending:
        tf = db.get(TorrentFile, int(g.ref))
        if tf:
            by_torrent.setdefault(tf.torrent_id, []).append((g, tf))
    for torrent_id, pairs in by_torrent.items():
        torrent = db.get(Torrent, torrent_id)
        progress = {f["index"]: f for f in qb.files(torrent.infohash)}
        info = qb.info(torrent.infohash) or {}
        save_path = info.get("save_path") or torrent.save_path or ""
        for g, tf in pairs:
            state = progress.get(tf.index)
            if not state:
                g.status, g.error = "failed", "File is no longer in qBittorrent"
                tf.status = "indexed"
                continue
            tf.progress = g.progress = float(state.get("progress", 0))
            if tf.progress >= 1:
                local = Path(map_path(settings, f"{save_path.rstrip('/')}/{state['name']}"))
                try:
                    on_complete(g, local)
                    tf.status = "imported"
                except Exception as exc:  # keep going with the other files
                    g.status, g.error = "failed", str(exc)
                    log(db, "error", f"Import failed for '{tf.path}': {exc}")
    db.commit()
