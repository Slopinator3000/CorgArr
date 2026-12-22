"""Releases CorgArr will not use again: damaged, stalled, or blocked by an admin."""
from sqlalchemy.orm import Session

from ..models import Blocked, Grab, TorrentFile, log


def file_key(infohash: str, index: int) -> str:
    return f"pack:{infohash}:{index}"


def chapter_key(chapter_id: str | int) -> str:
    return f"suwayomi:{chapter_id}"


def grab_key(db: Session, grab: Grab) -> str | None:
    if grab.source == "suwayomi":
        return chapter_key(grab.ref)
    tf = db.get(TorrentFile, int(grab.ref))
    return file_key(tf.torrent.infohash, tf.index) if tf else None


def keys(db: Session) -> set[str]:
    return {row.key for row in db.query(Blocked.key)}


def block(db: Session, grab: Grab, reason: str) -> None:
    """Block the release of a download, so another one is chosen for its issues."""
    key = grab_key(db, grab)
    if key and not db.query(Blocked).filter_by(key=key).first():
        db.add(Blocked(key=key, title=grab.title, source=grab.source, reason=reason[:500], series_id=grab.series_id))
        log(db, "blocked", f"Blocked '{grab.title}': {reason}")
