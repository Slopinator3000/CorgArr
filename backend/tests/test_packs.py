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
    assert torrent_packs.rematch(db) == 13  # 12 singles, and the TPB as a new collected edition
    assert [(e.format, e.number) for e in series.editions] == [("tpb", "1")]
    assert db.query(TorrentFile).filter(TorrentFile.issue_id.isnot(None)).count() == 12


def _manga(db, volumes=6):
    from corgarr.models import Edition, Series, sort_key

    series = Series(kind="manga", title="Vinland Saga", year=2005, provider="anilist", provider_id="30642")
    series.issues = [Issue(number=str(n), sort=sort_key(str(n))) for n in range(1, 31)]
    series.editions = [Edition(format="volume", title=f"Vol. {n}", number=str(n)) for n in range(1, volumes + 1)]
    db.add(series)
    db.commit()
    return series


def test_two_in_one_books_become_their_own_editions_with_the_right_chapters(db, tmp_path):
    from corgarr.metadata import base, combined

    series = _manga(db)
    names = [f"Vinland Saga/Vinland Saga v{n:02d} (2014) (2-in-1 Edition) (Digital) (lfp-DCP).cbz" for n in (1, 2, 3)]
    qb = FakeQBit(tmp_path / "dl", names)
    torrent = torrent_packs.add_pack(db, qb, "corgarr", torrent=TORRENT)
    # As an earlier version left it: book 2 matched to single volume 2.
    torrent_packs.index_pending(db, qb)
    second = next(f for f in torrent.files if " v02 " in f.path)
    second.edition_id = next(e.id for e in series.editions if e.number == "2" and not e.version)
    db.commit()
    torrent_packs.rematch(db)
    db.expire_all()
    books = sorted((e for e in series.editions if e.version), key=lambda e: e.number)
    assert [(e.title, e.format) for e in books] == [(f"Vol. {n} (2-in-1)", "omnibus") for n in (1, 2, 3)]
    assert second.edition_id == books[1].id and books[1].issue_ids == []

    # Five chapters a volume: book 2 is volumes 3 and 4, so chapters 11 to 20.
    for e in [e for e in series.editions if not e.version]:
        base.set_edition_range(db, e, series, int(e.number) * 5 - 4, int(e.number) * 5)
    db.flush()
    assert combined.fill(db, series) == 3
    numbers = {i.id: int(i.number) for i in series.issues}
    assert sorted(numbers[i] for i in books[1].issue_ids) == list(range(11, 21))
    assert pipeline.library_path(series, None, books[1], ".cbz").name == "Vinland Saga v02 (2-in-1).cbz"


def test_release_volume_numbers_are_read_in_the_right_version(db):
    from corgarr.metadata import base
    from corgarr.parsing import release
    from corgarr.sources import indexers

    series = _manga(db)
    for e in series.editions:
        base.set_edition_range(db, e, series, int(e.number) * 5 - 4, int(e.number) * 5)
    db.flush()
    assert len(indexers.issues_in(series, release.read("Vinland Saga", "Vinland Saga v01-02 (Digital)"))) == 10
    assert indexers.issues_in(series, release.read("Vinland Saga", "Vinland Saga v01-02 (Omnibus Edition) (Digital)")) == set()


def test_mangadex_ranges_are_only_used_where_they_agree():
    from corgarr.metadata.mangadex import consistent

    chapters = lambda a, b: list(range(a, b + 1))
    # A stray 232 in volume 1, and a lone chapter tagged volume 24.
    assert consistent({1: chapters(1, 7) + [232], 2: chapters(8, 16), 3: chapters(17, 25), 24: [230]}) == {1: (1, 7), 2: (8, 16), 3: (17, 25)}
    # Two numberings mixed: volumes that overlap are dropped.
    assert consistent({9: chapters(37, 63), 10: chapters(48, 74), 11: chapters(75, 85), 12: chapters(86, 95)}) == {11: (75, 85), 12: (86, 95)}
    assert consistent({29: [219, 220]}) == {}


def test_an_older_database_gains_new_columns(tmp_path):
    import sqlite3

    from corgarr import db as dbmod
    from corgarr.models import Edition

    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE editions (id INTEGER PRIMARY KEY, series_id INTEGER, format VARCHAR(16), title VARCHAR(256), number VARCHAR(32), provider_id VARCHAR(64))")
    old.execute("INSERT INTO editions VALUES (1, 1, 'volume', 'Vol. 1', '1', NULL)")
    old.commit()
    old.close()
    for _ in range(2):  # and starting again changes nothing
        engine = dbmod.init_engine(f"sqlite:///{path.as_posix()}")
        with dbmod.SessionLocal() as s:
            assert (s.get(Edition, 1).title, s.get(Edition, 1).version) == ("Vol. 1", None)
        engine.dispose()
