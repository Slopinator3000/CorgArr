"""Nothing good may be lost: imports check first, never overwrite, and know an offline share."""
from pathlib import Path

import pytest

from conftest import comic_file
from corgarr.config import env, get_settings
from corgarr.decision import engine
from corgarr.importer import convert, pipeline
from corgarr.jobs import tasks
from corgarr.models import Edition, Grab, History, Issue, LibraryFile, Series, Torrent, TorrentFile, sort_key
from corgarr.parsing import filename, matcher
from corgarr.sources import indexers, torrent_packs


def _file(path: Path, data: bytes | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(comic_file() if data is None else data)
    return path


def _bin() -> list[str]:
    folder = env.library_dir / ".recycle"
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


def _leftovers() -> list[str]:
    return [p.name for p in env.library_dir.rglob("*.part")]


def _import(db, series, src, issue=None, edition=None, **settings):
    fmt = edition.format if edition else "issue"
    return pipeline.import_file(db, get_settings(db) | settings, src, series, issue, edition, fmt, "pack")


def _broken_zip() -> bytes:
    data = bytearray(comic_file())
    data[60] ^= 0xFF  # inside the first page: its checksum no longer fits
    return bytes(data)


def test_a_file_nobody_recorded_is_kept_in_the_recycle_folder(db, saga, tmp_path):
    mine = _file(env.library_dir / "comics/Saga (2012)/Saga #001.cbz", b"my own copy")
    _import(db, saga, _file(tmp_path / "dl/new.cbz"), issue=saga.issues[0])
    assert (env.library_dir / ".recycle/Saga #001.cbz").read_bytes() == b"my own copy"
    assert convert.is_zip(mine) and _leftovers() == []


@pytest.mark.parametrize("name,data", [("bad.cbz", _broken_zip()), ("bad.cbr", b"0123456789"), ("empty.cbz", comic_file(0))])
def test_a_damaged_download_changes_nothing(db, saga, tmp_path, name, data):
    good = _import(db, saga, _file(tmp_path / "dl/good.cbz"), issue=saga.issues[0])
    before = Path(good.path).read_bytes()
    with pytest.raises(convert.ConvertError):
        _import(db, saga, _file(tmp_path / "dl" / name, data), issue=saga.issues[0])
    with pytest.raises(convert.ConvertError):  # as a volume: the single it would replace stays
        _import(db, saga, _file(tmp_path / "dl" / name, data), edition=saga.editions[0])
    assert Path(good.path).read_bytes() == before and _bin() == [] and _leftovers() == []
    assert [f.path for f in db.query(LibraryFile).filter_by(recycled=False)] == [good.path]


def test_an_unchecked_volume_does_not_replace_singles(db, saga, tmp_path):
    single = _import(db, saga, _file(tmp_path / "dl/1.cbz"), issue=saga.issues[0])
    _import(db, saga, _file(tmp_path / "dl/v1.pdf", b"%PDF-1.4"), edition=saga.editions[0])
    assert Path(single.path).is_file() and not single.recycled
    _import(db, saga, _file(tmp_path / "dl/v1.cbz"), edition=saga.editions[0])  # a checked one does
    assert single.recycled and _bin() == ["Saga #001.cbz"]


def test_an_offline_share_is_left_alone_until_it_returns(db, saga, tmp_path):
    src = _file(tmp_path / "dl/v1.cbz")
    single = _import(db, saga, _file(tmp_path / "dl/1.cbz"), issue=saga.issues[0])
    db.commit()
    real = env.library_dir
    real.rename(tmp_path / "share")
    real.mkdir()  # what stays behind when a share drops: an empty folder
    with pytest.raises(pipeline.LibraryOffline, match="offline"):
        _import(db, saga, src, edition=saga.editions[0])
    with pytest.raises(pipeline.LibraryOffline):
        pipeline.scan_library(db, get_settings(db))
    assert list(real.iterdir()) == [] and not single.recycled and db.query(LibraryFile).count() == 1
    real.rmdir()
    (tmp_path / "share").rename(real)
    _import(db, saga, src, edition=saga.editions[0])
    assert single.recycled


def test_a_library_from_before_the_marker_is_recognised(db, saga):
    path = _file(env.library_dir / "comics/Saga (2012)/Saga #001.cbz")
    db.add(LibraryFile(path=str(path), issue_id=saga.issues[0].id, format="issue", source="import", size=1))
    db.commit()
    pipeline.require_library(db)
    assert (env.library_dir / pipeline.MARKER).is_file()


def test_sync_pauses_and_says_so_once_while_the_share_is_offline(db, saga, monkeypatch):
    db.add(LibraryFile(path=str(env.library_dir / "gone.cbz"), issue_id=saga.issues[0].id, format="issue", source="import", size=1))
    db.add(Grab(source="pack", ref="1", series_id=saga.id, issue_id=saga.issues[1].id, format="issue"))
    db.commit()
    monkeypatch.setattr(tasks.qbittorrent, "from_settings", lambda s: object())
    monkeypatch.setattr(tasks.torrent_packs, "index_pending", lambda db, qb: 0)
    monkeypatch.setattr(tasks.torrent_packs, "poll", lambda *a: pytest.fail("imported into an offline share"))
    tasks.sync_downloads()
    tasks.sync_downloads()
    db.expire_all()
    assert db.query(Grab).one().status == "pending"
    assert [h.message.startswith("Imports are paused") for h in db.query(History)] == [True]


def _batman(db, year, first=1, last=5):
    series = Series(kind="comic", title="Batman", year=year, provider="t", provider_id=str(year))
    series.issues = [Issue(number=str(n), sort=sort_key(str(n)), release_date=f"{year + (n - 1) // 12}-06-01")
                     for n in range(first, last + 1)]
    db.add(series)
    db.commit()
    return series


def _match(db, path):
    issue, edition = matcher.match(db, filename.parse(path))
    return (issue.series.year, issue.number) if issue else None


def test_runs_that_share_a_title_are_told_apart(db):
    _batman(db, 2016, last=60)
    assert _match(db, "Batman 001 (1940).cbz") is None
    assert _match(db, "Batman (1940-2011)/Batman 001.cbz") is None
    assert _match(db, "Batman 001 (2011) (Digital).cbz") is None
    assert _match(db, "Batman 050 (2020).cbz") == (2016, "50")  # its cover date
    assert _match(db, "Batman (2016)/Batman 050.cbz") == (2016, "50")  # named after the run
    assert _match(db, "Batman 050 (2016).cbz") == (2016, "50")
    assert _match(db, "Batman 001.cbz") == (2016, "1")  # nothing speaks against it
    _batman(db, 2011, last=52)
    assert _match(db, "Batman 001 (2011) (Digital).cbz") == (2011, "1")
    assert _match(db, "Batman 001 (2016).cbz") == (2016, "1")
    assert _match(db, "Batman 040 (2014).cbz") == (2011, "40")
    assert _match(db, "Batman 001.cbz") is None  # two runs and no year: not a guess to make


def test_a_later_run_is_not_taken_for_an_earlier_one(db):
    _batman(db, 2011, last=52)
    assert _match(db, "Batman 001 (2016).cbz") is None


def test_releases_of_another_run_are_refused(db, saga):
    batman = _batman(db, 2016)
    assert indexers.read(batman, "Batman (1940-2011) (Digital)") is None
    assert indexers.read(batman, "Batman 001-713 (1940-2011)") is None
    assert indexers.read(batman, "Batman (2016-2023) (Digital)") is not None
    manga = Series(kind="manga", title="Vinland Saga", year=2005, provider="t", provider_id="v")
    assert indexers.read(manga, "Vinland Saga (2013-2025) (Digital)") is not None


def test_a_wrong_match_from_an_earlier_version_is_undone(db):
    batman = _batman(db, 2016)
    torrent = Torrent(infohash="a" * 40, state="indexed")
    for n, manual in ((1, False), (2, True)):
        torrent.files.append(TorrentFile(index=n, path=f"Batman 00{n} (1940).cbz", issue_id=batman.issues[n - 1].id, manual=manual))
    db.add(torrent)
    db.commit()
    torrent_packs.rematch(db)
    assert [f.issue_id for f in torrent.files] == [None, batman.issues[1].id]  # one set by hand stays


def test_two_in_one_follows_corrected_volumes_but_not_a_hand_edit(db):
    from corgarr.metadata import base, combined

    series = Series(kind="manga", title="M", provider="t", provider_id="m")
    series.issues = [Issue(number=str(n), sort=float(n)) for n in range(1, 31)]
    series.editions = [Edition(format="volume", title="1", number="1"), Edition(format="volume", title="2", number="2"),
                       Edition(format="omnibus", title="b", number="1", version="2-in-1")]
    db.add(series)
    db.flush()
    one, two, book = series.editions

    def held():
        return len(book.issue_ids)

    base.set_edition_range(db, one, series, 1, 10), base.set_edition_range(db, two, series, 11, 20)
    combined.fill(db, series)
    assert held() == 20
    base.set_edition_range(db, one, series, 1, 8), base.set_edition_range(db, two, series, 9, 16)
    combined.fill(db, series)
    assert held() == 16
    base.set_edition_range(db, book, series, 1, 12)
    book.by_hand = True
    combined.fill(db, series)
    assert held() == 12


def test_a_series_added_again_finds_its_files(db, saga):
    from corgarr.api.routes import _adopt_files

    _file(env.library_dir / "comics/Saga (2012)/Saga #003.cbz")
    _adopt_files(db, saga)
    cov = engine.coverage(db, saga)
    assert [i.number for i in saga.issues if cov[i.id] >= 0] == ["3"]
