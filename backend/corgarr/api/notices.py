"""What needs an admin's attention, shown at the top of every page. Only things that are wrong."""
from datetime import timedelta

from sqlalchemy.orm import Session

from ..config import get_settings
from ..jobs import tasks
from ..metadata import base as metadata
from ..models import Grab, Request, Series, Torrent, naive_now


def notices(db: Session) -> list[dict]:
    settings = get_settings(db)
    out = []

    def add(level: str, text: str, link: str, action: str) -> None:
        out.append({"level": level, "text": text, "link": link, "action": action})

    services = tasks.services
    if services["library"]:
        add("error", services["library"], "/activity/history", "Open History")
    has_qbit = bool(settings["qbit_url"])
    linked = db.query(Series).filter(Series.suwayomi_manga_id.isnot(None)).count() > 0
    if not has_qbit and not linked:
        add("error", "Nothing can be downloaded yet: qBittorrent is not set up, and no series is linked to a Suwayomi source.",
            "/settings#client", "Set up qBittorrent")
    if has_qbit and services["qbittorrent"]:
        add("error", f"qBittorrent cannot be reached: {services['qbittorrent']}", "/settings#client", "Check the settings")
    if services["suwayomi"]:
        add("error", f"Suwayomi cannot be reached: {services['suwayomi']}", "/settings#suwayomi", "Check the settings")
    if not any(p.kind == "comic" for p in metadata.providers(settings).values()):
        add("warning", "Comics cannot be searched or added yet: no comic source is set up. Manga works.",
            "/settings#metadata", "Add a ComicVine key")
    unsure = [s for s in db.query(Series).filter_by(link_state="unsure", monitored=True).order_by(Series.title) if not s.suwayomi_manga_id]
    if unsure:
        rest = f" and {len(unsure) - 1} more" if len(unsure) > 1 else ""
        add("warning", f"“{unsure[0].title}”{rest} may be on your Suwayomi sources, but CorgArr is not sure enough to link by itself.",
            f"/series/{unsure[0].id}", "Choose the source")
    failed = db.query(Grab).filter_by(status="failed").count()
    if failed:
        add("warning", f"{failed} download{'s' if failed > 1 else ''} failed and wait{'' if failed > 1 else 's'} for you.",
            "/activity", "Open the queue")
    day_ago = naive_now() - timedelta(days=1)
    stuck = db.query(Grab).filter(Grab.status == "pending", Grab.moved.isnot(None), Grab.moved < day_ago).count()
    if stuck:
        add("warning", f"{stuck} download{'s have' if stuck > 1 else ' has'} made no progress for a day.", "/activity", "Open the queue")
    waiting = db.query(Torrent).filter(Torrent.state == "loading", Torrent.added < naive_now() - timedelta(hours=1)).count()
    if waiting:
        add("warning", f"{waiting} pack{'s are' if waiting > 1 else ' is'} still waiting for a file list. A magnet link needs a peer that has it.",
            "/activity/packs", "Open Packs")
    return out


def summary(db: Session) -> dict:
    return {"notices": notices(db),
            "requests": db.query(Request).filter_by(status="pending").count(),
            "failed": db.query(Grab).filter_by(status="failed").count()}
