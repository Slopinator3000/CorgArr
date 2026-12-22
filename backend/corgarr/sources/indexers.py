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

from ..models import Indexer, IndexerSeen, Series, SeriesSearch, Torrent, log, now, sort_key
from ..parsing import release as release_names
from ..parsing.matcher import is_annual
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
NYAA_FEED_SIZE = 75  # entries nyaa puts in one feed
MAX_FRUITLESS = 4  # after this many packs that gave nothing, only a person can load more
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
    with httpx.Client(timeout=20, headers={"User-Agent": USER_AGENT}, transport=transport, follow_redirects=True) as http:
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


def search(db: Session, query: str | list[str]) -> tuple[list[Release], list[str]]:
    """Search every enabled indexer. Returns (releases, error messages); best seeded first."""
    wanted = [query] if isinstance(query, str) else list(query)
    by_guid: dict[tuple[int, str], Release] = {}
    errors = []
    for indexer in db.query(Indexer).filter_by(enabled=True):
        try:
            for text in wanted:
                results = search_one(indexer, text)
                if indexer.kind == "nyaa" and len(results) >= NYAA_FEED_SIZE:
                    # The feed holds only the newest entries and cannot be sorted or paged. For a
                    # running series those are single chapters; packs are tagged "Digital".
                    results += search_one(indexer, f"{text} digital")
                by_guid.update({(r.indexer_id, r.guid): r for r in results})
        except Exception as exc:
            errors.append(f"{indexer.name}: {type(exc).__name__}: {safe_error(exc)}"[:300])
    found = list(by_guid.values())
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
    with httpx.Client(timeout=20, headers={"User-Agent": USER_AGENT}, transport=transport) as http:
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
    """True when the release is for this series, not one that merely shares words with it."""
    return release_names.read(series_title, release_title) is not None


def read(series: Series, title: str) -> "release_names.ReleaseInfo | None":
    """What a release holds of this very series: the right name and, for comics, the right run."""
    if is_annual(title) != is_annual(series.title):
        return None
    info = release_names.read(series.title, title, series.names[1:])
    years = [int(y) for y in re.findall(r"(?<!\d)(?:19[3-9]\d|20\d\d)(?!\d)", " ".join(re.findall(r"[(\[]([^)\]]*)", title)))]
    if info and years and series.year:
        if max(years) < series.year - 1:
            return None  # older than the series
        if series.kind == "comic" and min(years) < series.year - 1:
            return None  # "Batman (1940-2011)": an earlier run, or several
        if series.kind == "comic" and min(years) > series.year + 1 and (info.whole_series or info.has_chapter(1)):
            return None  # "Batman 001-085 (2016-2020)" starts later than this run did
    return info


def queries(series: Series, issue_number: str | None = None) -> list[str]:
    """What to ask the indexers. Packs are titled by range, so one issue is also looked for by series."""
    title = release_names.search_text(series.title)
    texts = [f"{title} {issue_number}", title] if issue_number else [title]
    # Manga is also released under its Japanese name alone.
    other = next((release_names.search_text(n) for n in series.names[1:]), None)
    return texts + ([other] if other and other.lower() != title.lower() else [])


def issues_in(series: Series, info: "release_names.ReleaseInfo") -> set[int]:
    """Issues of the series a release holds, as far as its title and the known editions tell."""
    if info.whole_series and not (series.kind == "manga" and (info.special or info.omnibus)):
        return {i.id for i in series.issues}
    out = {i.id for i in series.issues if info.has_chapter(i.sort)}
    for edition in series.editions:
        if (edition.format == "omnibus") != info.omnibus or (info.version and info.version != edition.version):
            continue
        if series.kind == "manga" and (edition.format == "hardcover") != info.special and not info.omnibus:
            continue  # deluxe volume 1 is not volume 1
        if info.has_volume(sort_key(edition.number)):
            out.update(edition.issue_ids)
    return out


def _acceptable(series: Series, release: Release, info: "release_names.ReleaseInfo") -> bool:
    """Whether the automatic search may load it. A person can load anything."""
    if release.seeders == 0:
        return False
    if release_names.other_language(release.title):
        return False
    if series.kind != "manga":
        return True
    if info.colored and not release_names.COLORED.search(series.title):
        return False  # another edition: a choice, not a replacement
    books = sum(b - a + 1 for a, b in info.volumes)
    return not (books and release.size and release.size / books < torrent_packs.SMALLEST_VOLUME)  # a novel by the same name


def _best(series: Series, options: list, left: set[int]):
    """The release to load next.

    First how much it holds of what is missing: releases within a tenth of the most count as
    equal. Then the format the profile likes better, the better source, and the seeders.
    """
    most = max(len(holds & left) for _, holds, _ in options)

    def key(option):
        release, holds, info = option
        good = release_names.quality(release.title) if series.kind == "manga" else ()
        return (len(holds & left) >= most * 0.9, (release.seeders or 0) >= 3, bool(info.volumes) and series.kind == "manga",
                good, len(holds & left), release.seeders or 0)

    return max(options, key=key)


def fruitless(db: Session, series: Series) -> int:
    """Packs an automatic search loaded for this series that never gave it a file."""
    return sum(1 for t in db.query(Torrent).filter_by(for_series=series.id, state="indexed")
               if all(f.status == "indexed" for f in t.files))


def due(db: Session, series: Series, force: bool = False) -> bool:
    """Whether the indexers may be asked for this series now. The schedule asks at most twice a day."""
    if not db.query(Indexer).filter_by(enabled=True).count():
        return False
    stamp = db.get(SeriesSearch, series.id)
    recent = stamp and (now().replace(tzinfo=None) - stamp.at.replace(tzinfo=None)).total_seconds() < SEARCH_EVERY_HOURS * 3600
    return force or not (recent or fruitless(db, series) >= MAX_FRUITLESS)


def auto_search(db: Session, qb: QBit, category: str, series: Series, force: bool = False,
                missing: set[int] | None = None, issue_number: str | None = None,
                for_issue: int | None = None, found: tuple[list[Release], list[str]] | None = None) -> int:
    """Look for packs that hold missing issues of a series.

    The scheduled search runs at most twice a day per series. force is a search the user
    asked for: it runs now. missing: issue ids to find (default: all). issue_number also
    looks for a release of that one issue. found: what search() returned, when it ran already.
    """
    if not due(db, series, force):
        return 0
    stamp = db.get(SeriesSearch, series.id)
    if stamp:
        stamp.at = now()
    else:
        db.add(SeriesSearch(series_id=series.id, at=now()))
    releases, errors = found or search(db, queries(series, issue_number))
    for message in errors:
        log(db, "error", f"Indexer search failed: {message}")
    left = {i.id for i in series.issues} if missing is None else set(missing)
    options = []
    for release in releases:
        info = read(series, release.title)
        if info and _acceptable(series, release, info) and not db.get(IndexerSeen, release.guid[:512]):
            options.append((release, issues_in(series, info), info))
    loaded = 0
    while options and left and loaded < MAX_AUTO_LOADS:
        best = _best(series, options, left)
        options.remove(best)
        release, holds, _ = best
        if not holds & left:
            break
        try:
            torrent = load(db, qb, category, release)
            torrent.for_series, torrent.for_issue = series.id, for_issue
            log(db, "indexer", f"Loaded '{release.title}' from {release.indexer} for '{series.title}'")
            loaded += 1
            left -= holds
        except Exception as exc:
            db.rollback()
            if not isinstance(exc, httpx.HTTPError):  # an outage says nothing about the release
                db.merge(IndexerSeen(guid=release.guid[:512]))  # do not retry a broken release every run
            log(db, "error", f"Could not load '{release.title}': {safe_error(exc)}")
    db.commit()
    return loaded


def release_dict(release: Release) -> dict:
    data = asdict(release)
    data.pop("link"), data.pop("magnet")  # links can carry the indexer's API key
    return data
