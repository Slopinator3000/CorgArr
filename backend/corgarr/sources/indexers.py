"""Indexers: Torznab (Jackett, Prowlarr) and nyaa.si RSS.

An indexer only finds torrents. A found torrent is loaded into qBittorrent as a pack with
nothing downloading; the pack index then picks the files the library needs.
"""
import re
from dataclasses import asdict, dataclass
from urllib.parse import quote

import httpx
from defusedxml import ElementTree
from sqlalchemy.orm import Session

from ..models import Indexer, IndexerSeen, Series, SeriesSearch, log, now
from ..parsing.filename import normalize
from ..util import safe_error
from . import torrent_packs
from .qbittorrent import QBit

TORZNAB_NS = "{http://torznab.com/schemas/2015/feed}"
NYAA_NS = "{https://nyaa.si/xmlns/nyaa}"
# Announce URLs for magnets built from a nyaa infohash.
NYAA_TRACKERS = [
    "http://nyaa.tracker.wf:7777/announce",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.opentrackr.org:1337/announce",
]
USER_AGENT = "CorgArr/0.1"
SEARCH_EVERY_HOURS = 12
MAX_AUTO_LOADS = 2  # torrents loaded per series per automatic search


# The last search's releases, so the UI can load one without download links leaving the server.
_recent: dict[tuple[int, str], "Release"] = {}


def recent(indexer_id: int, guid: str) -> "Release | None":
    return _recent.get((indexer_id, guid))


@dataclass
class Release:
    indexer_id: int
    indexer: str
    guid: str
    title: str
    size: int = 0
    seeders: int | None = None
    link: str | None = None  # http(s) link to a .torrent, or a link that redirects to a magnet
    magnet: str | None = None
    infohash: str | None = None


def _int(value) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _size(text: str | None) -> int:
    """'1.4 GiB' -> bytes."""
    m = re.match(r"([\d.]+)\s*([KMGT]?)i?B", text or "", re.I)
    if not m:
        return 0
    return int(float(m.group(1)) * 1024 ** " KMGT".index(m.group(2).upper() or " "))


def torznab_url(base: str) -> str:
    """Jackett's 'Torznab feed' URL and Prowlarr's indexer URL both take the query at <base>/api."""
    base = base.strip().rstrip("/")
    return base if base.endswith("/api") else base + "/api"


def parse_torznab(xml: bytes, indexer: Indexer) -> list[Release]:
    root = ElementTree.fromstring(xml)
    if root.tag == "error":
        raise RuntimeError(f"{indexer.name}: {root.get('description') or 'indexer error'}")
    out = []
    for item in root.iter("item"):
        attrs = {a.get("name"): a.get("value") for a in item.iter(f"{TORZNAB_NS}attr")}
        enclosure = item.find("enclosure")
        link = (enclosure.get("url") if enclosure is not None else None) or item.findtext("link")
        magnet = attrs.get("magneturl") or (link if (link or "").startswith("magnet:") else None)
        out.append(Release(
            indexer_id=indexer.id, indexer=indexer.name,
            guid=item.findtext("guid") or link or item.findtext("title") or "",
            title=item.findtext("title") or "",
            size=_int(item.findtext("size")) or _int(attrs.get("size")) or 0,
            seeders=_int(attrs.get("seeders")),
            link=None if (link or "").startswith("magnet:") else link,
            magnet=magnet,
            infohash=(attrs.get("infohash") or "").lower() or None,
        ))
    return out


def parse_nyaa(xml: bytes, indexer: Indexer) -> list[Release]:
    root = ElementTree.fromstring(xml)
    out = []
    for item in root.iter("item"):
        title = item.findtext("title") or ""
        infohash = (item.findtext(f"{NYAA_NS}infoHash") or "").lower() or None
        magnet = None
        if infohash:
            trackers = "".join(f"&tr={quote(t, safe='')}" for t in NYAA_TRACKERS)
            magnet = f"magnet:?xt=urn:btih:{infohash}&dn={quote(title, safe='')}{trackers}"
        out.append(Release(
            indexer_id=indexer.id, indexer=indexer.name,
            guid=item.findtext("guid") or item.findtext("link") or title, title=title,
            size=_size(item.findtext(f"{NYAA_NS}size")),
            seeders=_int(item.findtext(f"{NYAA_NS}seeders")),
            link=item.findtext("link"), magnet=magnet, infohash=infohash,
        ))
    return out


def search_one(indexer: Indexer, query: str, transport=None) -> list[Release]:
    with httpx.Client(timeout=45, headers={"User-Agent": USER_AGENT}, transport=transport, follow_redirects=True) as http:
        if indexer.kind == "nyaa":
            params = {"page": "rss", "q": query, "c": indexer.categories or "3_1", "f": "0"}
            r = http.get(indexer.url.strip().rstrip("/") + "/", params=params)
            r.raise_for_status()
            return parse_nyaa(r.content, indexer)
        params = {"t": "search", "q": query, "apikey": indexer.api_key or ""}
        if indexer.categories:
            params["cat"] = indexer.categories
        r = http.get(torznab_url(indexer.url), params=params)
        r.raise_for_status()
        return parse_torznab(r.content, indexer)


def search(db: Session, query: str) -> tuple[list[Release], list[str]]:
    """Search every enabled indexer. Returns (releases, error messages); best seeded first."""
    found, errors = [], []
    for indexer in db.query(Indexer).filter_by(enabled=True):
        try:
            found += search_one(indexer, query)
        except Exception as exc:
            errors.append(f"{indexer.name}: {type(exc).__name__}: {safe_error(exc)}"[:300])
    found.sort(key=lambda r: -(r.seeders or 0))
    _recent.clear()
    _recent.update({(r.indexer_id, r.guid): r for r in found})
    return found, errors


def resolve(release: Release, transport=None) -> tuple[str | None, bytes | None]:
    """Turn a release into (magnet, torrent bytes); exactly one is set.

    Torznab download links are served by Jackett or Prowlarr and either return the
    .torrent or redirect to a magnet link.
    """
    if release.magnet:
        return release.magnet, None
    url = release.link
    with httpx.Client(timeout=45, headers={"User-Agent": USER_AGENT}, transport=transport) as http:
        for _ in range(5):
            if not url:
                break
            if url.startswith("magnet:"):
                return url, None
            r = http.get(url)
            if r.is_redirect:
                url = r.headers.get("location")
                continue
            r.raise_for_status()
            return None, r.content
    raise RuntimeError("The indexer gave no usable download link")


def load(db: Session, qb: QBit, category: str, release: Release):
    """Load a release into qBittorrent as a pack. Nothing downloads until files are selected."""
    magnet, data = resolve(release)
    torrent = torrent_packs.add_pack(db, qb, category, magnet=magnet, torrent=data)
    if not db.get(IndexerSeen, release.guid[:512]):
        db.add(IndexerSeen(guid=release.guid[:512]))
    db.commit()
    return torrent


def title_matches(series_title: str, release_title: str) -> bool:
    """True when the release name contains the series name as whole words."""
    want, have = normalize(series_title), normalize(release_title.replace("_", " ").replace(".", " "))
    return bool(want) and f" {want} " in f" {have} "


def auto_search(db: Session, qb: QBit, category: str, series: Series, force: bool = False,
                query: str | None = None) -> int:
    """Look for packs for a series that still misses issues.

    The scheduled search runs at most twice a day per series. force is a search the user
    asked for: it runs now. query narrows it, for example to one issue ("Saga 12").
    """
    if not db.query(Indexer).filter_by(enabled=True).count():
        return 0
    stamp = db.get(SeriesSearch, series.id)
    recent = stamp and (now().replace(tzinfo=None) - stamp.at.replace(tzinfo=None)).total_seconds() < SEARCH_EVERY_HOURS * 3600
    if recent and not force:
        return 0
    if stamp:
        stamp.at = now()
    else:
        db.add(SeriesSearch(series_id=series.id, at=now()))
    releases, errors = search(db, query or series.title)
    for message in errors:
        log(db, "error", f"Indexer search failed: {message}")
    loaded = 0
    for release in releases:
        if loaded >= MAX_AUTO_LOADS:
            break
        if not title_matches(series.title, release.title) or release.seeders == 0:
            continue
        if db.get(IndexerSeen, release.guid[:512]):
            continue
        try:
            load(db, qb, category, release)
            log(db, "indexer", f"Loaded '{release.title}' from {release.indexer} for '{series.title}'")
            loaded += 1
        except Exception as exc:
            db.rollback()
            db.add(IndexerSeen(guid=release.guid[:512]))  # do not retry a broken release every run
            log(db, "error", f"Could not load '{release.title}': {safe_error(exc)}")
    db.commit()
    return loaded


def release_dict(release: Release) -> dict:
    data = asdict(release)
    data.pop("link"), data.pop("magnet")  # links can carry the indexer's API key
    return data
