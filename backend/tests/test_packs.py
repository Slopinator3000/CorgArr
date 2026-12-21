"""End-to-end pack flow against a fake qBittorrent: index, select, import, upgrade."""
import hashlib
from pathlib import Path

import pytest

from conftest import FakeQBit
from corgarr.config import get_settings
from corgarr.decision import engine
from corgarr.importer import pipeline
from corgarr.jobs import tasks
from corgarr.models import Grab, Issue, LibraryFile, Request, TorrentFile, User
from corgarr.sources import torrent_packs
from corgarr.sources.qbittorrent import map_path

INFO = b"d6:lengthi10e4:name8:test.cbz12:piece lengthi16384e6:pieces20:" + b"a" * 20 + b"e"
TORRENT = b"d8:announce14:http://tracker4:info" + INFO + b"e"
NAMES = [f"Saga (2012)/Saga {n:03d} (2012) (Digital).cbz" for n in range(1, 13)] + [
    "Saga (2012)/Saga v01 (2012) (Digital TPB).cbz",
    "Saga (2012)/readme.txt",
    "Other/Unknown Book 001.cbz",
]


def test_infohash():
    assert torrent_packs.infohash_from_torrent(TORRENT) == hashlib.sha1(INFO).hexdigest()
    with pytest.raises(ValueError):
        torrent_packs.infohash_from_torrent(b"not a torrent")
    hexhash = "c12fe1c06bba254a9dc9f519b335aa7c1367a88a"
    assert torrent_packs.infohash_from_magnet(f"magnet:?xt=urn:btih:{hexhash.upper()}&dn=x") == hexhash
    assert torrent_packs.infohash_from_magnet("magnet:?xt=urn:btih:YEX6DQDLXISUVHOJ6UM3GNNKPQJWPKEK") == hexhash


def test_path_mapping():
    settings = {"qbit_path_map": "/data/torrents=>/downloads; D:\\dl => /mnt/dl"}
    assert map_path(settings, "/data/torrents/Pack/a.cbz") == "/downloads/Pack/a.cbz"
    assert map_path(settings, "D:\\dl\\a.cbz") == "/mnt/dl/a.cbz"
    assert map_path(settings, "/elsewhere/a.cbz") == "/elsewhere/a.cbz"


def _load(db, tmp_path):
    qb = FakeQBit(tmp_path / "downloads", NAMES)
    torrent = torrent_packs.add_pack(db, qb, "corgarr", torrent=TORRENT)
    assert torrent.state == "loading"
    assert torrent_packs.index_pending(db, qb) == 1
    return qb, torrent


def _complete(db, qb, settings):
    def done(g: Grab, local: Path):
        series, issue, edition = tasks._targets(db, g)
        pipeline.import_file(db, settings, local, series, issue, edition, g.format, "pack")
        g.status = "done"

    qb.finish_selected()
    torrent_packs.poll(db, qb, settings, done)


def test_index_sets_everything_to_skip_and_matches(db, saga, tmp_path):
    qb, torrent = _load(db, tmp_path)
    assert all(r["priority"] == 0 for r in qb.rows)
    assert not qb.started
    files = {f.path: f for f in torrent.files}
    assert len(files) == len(NAMES)
    assert files[NAMES[0]].issue_id == saga.issues[0].id
    assert files[NAMES[12]].edition_id == saga.editions[0].id
    assert files[NAMES[13]].issue_id is None and files[NAMES[14]].issue_id is None
    # Loading the same torrent again reuses the index.
    assert torrent_packs.add_pack(db, qb, "corgarr", torrent=TORRENT).id == torrent.id


def test_selective_download_prefers_the_tpb(db, saga, tmp_path):
    qb, _ = _load(db, tmp_path)
    settings = get_settings(db)
    assert tasks.search_series(db, settings, saga, qb=qb) == 7  # TPB for 1-6, singles for 7-12
    selected = sorted(r["name"] for r in qb.rows if r["priority"] > 0)
    assert selected == sorted(NAMES[6:13])
    assert qb.started
    # A second search starts nothing new while those are in flight.
    assert tasks.search_series(db, settings, saga, qb=qb) == 0

    _complete(db, qb, settings)
    assert db.query(Grab).filter_by(status="done").count() == 7
    cov = engine.coverage(db, saga)
    assert [cov[i.id] for i in saga.issues] == [1] * 6 + [0] * 6
    assert (tmp_path / "library" / "comics" / "Saga (2012)" / "Saga #007.cbz").is_file()
    assert (tmp_path / "library" / "comics" / "Saga (2012)" / "Saga v01 (TPB).cbz").is_file()


def test_only_requested_issues_download(db, saga, tmp_path):
    for issue in saga.issues:
        issue.monitored = issue.number in ("3", "9")
    db.commit()
    qb, _ = _load(db, tmp_path)
    tasks.search_series(db, get_settings(db), saga, qb=qb)
    # Issue 3 is in the TPB, the better format, so the TPB is taken instead of the single.
    assert sorted(r["name"] for r in qb.rows if r["priority"] > 0) == [NAMES[8], NAMES[12]]
    assert sum(r["priority"] == 0 for r in qb.rows) == len(NAMES) - 2


def test_only_requested_issues_download_without_collected_editions(db, saga, tmp_path):
    for issue in saga.issues:
        issue.monitored = issue.number in ("3", "9")
    db.commit()
    qb = FakeQBit(tmp_path / "downloads", NAMES[:12])
    torrent_packs.add_pack(db, qb, "corgarr", torrent=TORRENT)
    torrent_packs.index_pending(db, qb)
    tasks.search_series(db, get_settings(db), saga, qb=qb)
    assert sorted(r["name"] for r in qb.rows if r["priority"] > 0) == [NAMES[2], NAMES[8]]


def test_upgrade_recycles_single_issues(db, saga, tmp_path):
    """Singles first, then a pack with the TPB arrives: grab it and recycle issues 1-6."""
    settings = get_settings(db)
    singles = FakeQBit(tmp_path / "downloads", NAMES[:12])
    db.add(User(username="reader", pw_hash="x"))
    db.flush()
    db.add(Request(user_id=1, series_id=saga.id, status="approved"))
    torrent_packs.add_pack(db, singles, "corgarr", torrent=TORRENT)
    torrent_packs.index_pending(db, singles)
    assert tasks.search_series(db, settings, saga, qb=singles) == 12
    _complete(db, singles, settings)
    assert db.query(Request).one().status == "available"

    other = TORRENT.replace(b"test.cbz", b"tpbs.cbz")
    tpbs = FakeQBit(tmp_path / "downloads2", [NAMES[12]])
    torrent_packs.add_pack(db, tpbs, "corgarr", torrent=other)
    torrent_packs.index_pending(db, tpbs)
    assert tasks.search_series(db, settings, saga, qb=tpbs) == 1
    _complete(db, tpbs, settings)

    recycled = db.query(LibraryFile).filter_by(recycled=True).all()
    assert len(recycled) == 6
    assert all(Path(f.path).parent.name == ".recycle" and Path(f.path).is_file() for f in recycled)
    assert not (tmp_path / "library" / "comics" / "Saga (2012)" / "Saga #001.cbz").exists()
    assert (tmp_path / "library" / "comics" / "Saga (2012)" / "Saga #007.cbz").is_file()
    cov = engine.coverage(db, saga)
    assert [cov[i.id] for i in saga.issues] == [1] * 6 + [0] * 6


def test_rematch_after_series_is_added(db, tmp_path):
    qb, torrent = _load(db, tmp_path)  # library is empty: nothing matches
    assert not any(f.issue_id for f in torrent.files)
    from conftest import Series, sort_key

    series = Series(kind="comic", title="Saga", year=2012, provider="test", provider_id="1")
    series.issues = [Issue(number=str(n), sort=sort_key(str(n))) for n in range(1, 13)]
    db.add(series)
    db.commit()
    assert torrent_packs.rematch(db) == 12
    assert db.query(TorrentFile).filter(TorrentFile.issue_id.isnot(None)).count() == 12
