"""Faults found in review: each of these did the wrong thing once."""
from datetime import timedelta

import httpx
import pytest

from conftest import comic_file
from corgarr.config import get_settings, set_settings
from corgarr.decision import engine
from corgarr.importer import convert, pipeline
from corgarr.jobs import tasks
from corgarr.metadata import base as metadata
from corgarr.metadata.base import EditionData, IssueData, SeriesData
from corgarr.models import (Blocked, Edition, Grab, Indexer, IndexerSeen, LibraryFile, Request, SeriesSearch, Torrent,
                            TorrentFile, User)
from corgarr.sources import indexers, torrent_packs
from test_api import _admin, client  # noqa: F401
from test_workflow import _pack, _sync, quiet  # noqa: F401


def _reader(client, db, name="reader"):
    """Make a normal user and sign in as them."""
    client.post("/api/users", json={"username": name, "password": "reader-pass-1"})
    client.post("/api/auth/login", json={"username": name, "password": "reader-pass-1"})
    return db.query(User).filter_by(username=name).one()


def _data(numbers, editions=()):
    return SeriesData(provider="test", provider_id="1", kind="comic", title="Saga", year=2012, issue_count=len(numbers),
                      issues=[IssueData(n) for n in numbers], editions=list(editions))


# Accounts and authority ---------------------------------------------------------------
def test_a_removed_users_session_does_not_become_the_next_users(client, db):
    _admin(client)
    admin = client.cookies.get("corgarr_session")
    bob = _reader(client, db, "bob")
    old, bob_id = client.cookies.get("corgarr_session"), bob.id
    client.cookies.clear()
    client.cookies.set("corgarr_session", admin)
    client.delete(f"/api/users/{bob_id}")
    client.post("/api/users", json={"username": "boss", "password": "boss-pass-12", "role": "admin"})
    db.expire_all()
    assert db.query(User).filter_by(username="boss").one().id == bob_id  # SQLite gives the id out again
    client.cookies.clear()
    client.cookies.set("corgarr_session", old)
    assert client.get("/api/settings").status_code == 401


def test_a_user_cannot_switch_a_series_back_on(client, db, saga, quiet):
    _admin(client)
    db.add(Request(user_id=1, series_id=saga.id, status="approved"))
    for i in saga.issues:
        i.monitored = False
    saga.monitored = False
    db.commit()
    _reader(client, db)
    r = client.post("/api/requests", json={"series_id": saga.id}).json()
    db.expire_all()
    assert r["status"] == "pending" and not saga.monitored and not any(i.monitored for i in saga.issues)


def test_approving_one_issue_leaves_other_approved_ones_alone(client, db, saga, quiet):
    _admin(client)
    first, second = saga.issues[0], saga.issues[1]
    db.add(Request(user_id=1, series_id=saga.id, issue_id=first.id, status="approved"))
    waiting = Request(user_id=1, series_id=saga.id, issue_id=second.id)
    db.add(waiting)
    saga.monitored, saga.monitor_new = False, True
    db.commit()
    client.post(f"/api/requests/{waiting.id}/approve")
    db.expire_all()
    assert engine.wanted_ids(saga) == {first.id, second.id} and not saga.monitor_new


def test_one_persons_request_for_an_issue_does_not_mark_the_series_for_others(client, db, saga, quiet):
    _admin(client)
    db.add(Request(user_id=1, series_id=saga.id, issue_id=saga.issues[0].id))
    saga.monitored = False
    db.commit()
    _reader(client, db)
    from corgarr.api.routes import _statuses
    assert _statuses(db, db.query(User).filter_by(username="reader").one()) == {}


# Good releases stay usable ------------------------------------------------------------
def test_a_full_disk_blocks_nothing(db, saga, tmp_path, monkeypatch, quiet):
    qb = _pack(db, tmp_path, ["A/Saga 001 (2012).cbz", "B/Saga 001 (2012).cbz"])
    tasks.search_series(db, get_settings(db), saga, qb=qb, only={saga.issues[0].id})
    qb.finish_selected()

    def full(path):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(convert.zipfile, "ZipFile", full)
    _sync(monkeypatch, qb=qb)
    db.expire_all()
    assert db.query(Blocked).count() == 0 and "No space left" in db.query(Grab).one().error


def test_a_failed_import_waits_and_takes_no_other_copy(db, saga, tmp_path, monkeypatch, quiet):
    qb = _pack(db, tmp_path, ["A/Saga 001 (2012).cbz", "B/Saga 001 (2012).cbz"])
    tasks.search_series(db, get_settings(db), saga, qb=qb)
    for row in qb.rows:
        row["progress"] = 1.0  # not where CorgArr looks
    _sync(monkeypatch, qb=qb)
    for _ in range(3):
        tasks.search_wanted()
    db.expire_all()
    assert [g.status for g in db.query(Grab)] == ["failed"]


def test_an_outage_does_not_rule_out_a_release(db, saga, monkeypatch):
    db.add(Indexer(name="n", kind="nyaa", url="http://x"))
    db.commit()
    found = [indexers.Release(1, "n", "g1", "Saga 001-012 (2012)", seeders=5, magnet="magnet:?xt=urn:btih:" + "a" * 40)]
    monkeypatch.setattr(indexers, "search", lambda *a: (found, []))

    def down(*a, **k):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(indexers, "load", down)
    assert indexers.auto_search(db, None, "c", saga, force=True) == 0 and db.query(IndexerSeen).count() == 0


def test_a_cut_off_cbz_does_not_replace_a_good_file(db, saga, tmp_path):
    set_settings(db, {"convert_to_cbz": "false"})
    good, bad = tmp_path / "Saga 001.cbz", tmp_path / "bad.cbz"
    good.write_bytes(comic_file())
    bad.write_bytes(comic_file()[:-60])
    kept = pipeline.import_file(db, get_settings(db), good, saga, saga.issues[0], None, "issue", "pack")
    with pytest.raises(convert.Damaged):
        pipeline.import_file(db, get_settings(db), bad, saga, saga.issues[0], None, "issue", "pack")
    convert.check_zip(kept_path := __import__("pathlib").Path(kept.path))
    assert kept_path.exists()


# One bad torrent, and rows that changed ------------------------------------------------
def test_one_torrent_that_errors_does_not_stop_the_other(db, saga, tmp_path, monkeypatch, quiet):
    qb = _pack(db, tmp_path, ["Saga 001 (2012).cbz"], "a" * 40)
    other = _pack(db, tmp_path, ["Saga 002 (2012).cbz"], "b" * 40)
    qb.hashes = lambda: {"a" * 40, "b" * 40}
    mine = qb.files

    def files(infohash):
        if infohash[0] == "a":
            raise httpx.HTTPStatusError("500", request=httpx.Request("GET", "http://x"), response=httpx.Response(500))
        return other.files(infohash)

    tasks.search_series(db, get_settings(db), saga, qb=qb)
    for q in (qb, other):
        for r in q.rows:
            r["priority"] = 1
        q.finish_selected()
    qb.files = files
    _sync(monkeypatch, qb=qb)
    db.expire_all()
    assert {g.title: g.status for g in db.query(Grab)} == {"Saga 001 (2012).cbz": "pending", "Saga 002 (2012).cbz": "done"}
    assert mine and tasks.services["qbittorrent"] is None


def test_a_download_that_finished_meanwhile_is_not_blocked(db, saga, tmp_path, monkeypatch, quiet):
    _pack(db, tmp_path, ["Saga 001 (2012).cbz"])
    g = Grab(source="pack", ref="1", series_id=saga.id, issue_id=saga.issues[0].id, format="issue", status="done")
    db.add(g)
    db.commit()
    for action in (tasks.block_grab, tasks.stop_grab, tasks.retry_grab):
        with pytest.raises(tasks.Busy):
            action(g.id)
    assert db.query(Blocked).count() == 0 and saga.issues[0].monitored


def test_forgetting_a_pack_takes_its_failed_downloads_along(client, db, saga, tmp_path, quiet):
    _admin(client)
    _pack(db, tmp_path, ["Saga 001 (2012).cbz"])
    db.add(Grab(source="pack", ref=str(db.query(TorrentFile).one().id), series_id=saga.id, issue_id=saga.issues[0].id,
                format="issue", status="failed"))
    db.commit()
    assert client.delete(f"/api/packs/{db.query(Torrent).one().id}").status_code == 200
    assert db.query(Grab).count() == 0  # its file id is given out again


# Asking before replacing ---------------------------------------------------------------
def test_a_held_release_that_fills_a_gap_is_shown_and_not_searched_around(client, db, saga, tmp_path, monkeypatch, quiet):
    _admin(client)
    set_settings(db, {"ask_before_upgrade": "true", "qbit_url": "http://qb"})
    qb = _pack(db, tmp_path, ["Saga TPB 01 (2012).cbz"])
    for i in saga.issues[:5]:
        db.add(LibraryFile(path=f"/x/{i.number}", issue_id=i.id, format="issue", source="scan"))
    for i in saga.issues[6:]:
        i.monitored = False
    db.commit()
    asked = []
    monkeypatch.setattr(indexers, "auto_search", lambda *a, **k: asked.append(k["missing"]) or 0)
    assert tasks.search_series(db, get_settings(db), saga, qb=qb) == 0 and not asked
    assert client.get("/api/wanted").json()["upgrades"][0]["available"][0]["replaces"] == 5


# Metadata refresh ----------------------------------------------------------------------
def test_a_refresh_keeps_what_an_admin_removed_or_changed(client, db, saga, quiet):
    _admin(client)
    numbers = [str(n) for n in range(1, 13)]
    tpbs = [EditionData("tpb", "Saga Vol. 1", "1", numbers[:6]), EditionData("tpb", "Saga Vol. 2", "2", numbers[6:])]
    metadata.apply(db, saga, _data(numbers, tpbs), False)
    db.commit()
    first, second = saga.editions
    client.put(f"/api/editions/{first.id}", json={"format": "hardcover", "title": "Saga HC", "number": "1", "first_issue": 1, "last_issue": 6})
    client.delete(f"/api/editions/{second.id}")
    db.expire_all()
    metadata.apply(db, saga, _data(numbers, tpbs), False)
    assert [(e.format, len(e.issue_ids)) for e in saga.editions] == [("hardcover", 6)]


def test_volume_contents_follow_the_source_until_set_by_hand(db, saga):
    numbers = [str(n) for n in range(1, 13)]
    for upto in (9, 12):
        metadata.apply(db, saga, _data(numbers, [EditionData("volume", "Vol. 2", "2", numbers[6:upto])]), False)
    assert len(next(e for e in saga.editions if e.format == "volume").issue_ids) == 6


def test_an_issue_the_source_dropped_goes_unless_it_is_used(db, saga):
    db.add(LibraryFile(path="/x/12", issue_id=saga.issues[11].id, format="issue", source="scan"))
    db.commit()
    metadata.apply(db, saga, _data([str(n) for n in range(1, 11)]), True)
    assert [i.number for i in saga.issues][-2:] == ["10", "12"] and not saga.issues[-1].monitored
    metadata.apply(db, saga, _data(["1"]), True)  # nearly everything gone: a fault there, not here
    assert len(saga.issues) == 11


def test_a_source_that_says_stop_is_left_alone(monkeypatch):
    from corgarr.metadata.anilist import AniList

    asked = []
    source = AniList()
    source.http = httpx.Client(transport=httpx.MockTransport(lambda r: asked.append(1) or httpx.Response(429, headers={"Retry-After": "90"})))
    try:
        for _ in range(4):
            with pytest.raises(metadata.RateLimited):
                source.search("x")
        assert len(asked) == 1
    finally:
        metadata._resting.clear()


# Removing a series, and lost files ------------------------------------------------------
def test_a_new_series_starts_without_the_old_ones_limits(client, db, saga, quiet):
    _admin(client)
    db.add_all([SeriesSearch(series_id=saga.id), Torrent(infohash="c" * 40, state="indexed", for_series=saga.id),
                Blocked(key="k", source="pack", series_id=saga.id)])
    db.commit()
    assert client.delete(f"/api/series/{saga.id}").status_code == 200
    db.expire_all()
    assert not db.query(SeriesSearch).count() and db.query(Torrent).one().for_series is None and db.query(Blocked).one().series_id is None


def test_most_files_missing_forgets_nothing_in_a_small_library_too(db, saga, tmp_path):
    pipeline.require_library(db)
    here = tmp_path / "library" / "1.cbz"
    here.write_bytes(b"x")
    for n, i in enumerate(saga.issues[:4]):
        db.add(LibraryFile(path=str(here) if n == 0 else f"/gone/{n}", issue_id=i.id, format="issue", source="scan"))
    db.commit()
    assert pipeline.forget_missing(db) == 0


def test_a_request_opens_again_when_its_file_is_lost(db, saga, tmp_path):
    user = User(username="u", pw_hash="x", role="user")
    db.add(user)
    db.flush()
    db.add(Request(user_id=user.id, series_id=saga.id, issue_id=saga.issues[0].id, status="available"))
    db.commit()
    engine.refresh_requests(db, saga)
    assert db.query(Request).one().status == "available"
    engine.refresh_requests(db, saga, reopen=True)
    assert db.query(Request).one().status == "approved"


# Found by the second review, in the running app -------------------------------------------
def test_a_range_without_issues_changes_nothing(client, db, saga, quiet):
    _admin(client)
    tpb = {"format": "tpb", "title": "Saga Vol. 1", "number": "1"}
    edition = saga.editions[0]
    for first, last in ((6, 1), (900, 950)):
        assert client.put(f"/api/editions/{edition.id}", json=tpb | {"first_issue": first, "last_issue": last}).status_code == 422
        assert client.post(f"/api/series/{saga.id}/editions", json=tpb | {"first_issue": first, "last_issue": last}).status_code == 422
    for ends in ([5, 900], [5, 5.5]):
        assert client.post(f"/api/series/{saga.id}/editions/contents", json={"last_chapters": ends}).status_code == 422
    db.expire_all()
    assert len(saga.editions) == 1 and len(edition.issue_ids) == 6 and not edition.by_hand


def test_an_approved_request_nobody_works_on_says_so_and_can_be_asked_again(client, db, saga, quiet):
    from corgarr.api.routes import _statuses

    _admin(client)
    reader = _reader(client, db)
    ask = {"series_id": saga.id}
    assert client.post("/api/requests", json=ask).json()["status"] == "approved"  # an admin has it all looked for already
    assert _statuses(db, reader)[saga.id] == "requested"
    saga.monitored = False
    db.commit()
    row = client.get("/api/requests").json()[0]
    assert row["detail"]["looking"] is False and saga.id not in _statuses(db, reader)
    again = client.post("/api/requests", json=ask).json()
    assert (again["id"], again["status"]) == (row["id"], "pending")


def test_asking_again_after_a_denial_keeps_one_request(client, db, saga, quiet):
    _admin(client)
    saga.monitored = False
    db.commit()
    reader = _reader(client, db)
    db.add(Request(user_id=reader.id, series_id=saga.id, status="denied"))
    db.commit()
    assert client.post("/api/requests", json={"series_id": saga.id}).json()["status"] == "pending"
    assert db.query(Request).count() == 1


def test_small_faults_in_settings_and_downloads(client, db, saga, quiet):
    _admin(client)
    assert client.put("/api/settings", json={"stall_minutes": "1.5"}).status_code == 422
    first = client.get("/api/profiles").json()[0]
    body = {k: first[k] for k in ("ranking", "cutoff", "upgrade")}
    assert client.post("/api/profiles", json=body | {"name": first["name"]}).status_code == 409
    assert client.post("/api/profiles", json=body | {"name": " "}).status_code == 422
    other = client.post("/api/profiles", json=body | {"name": "Other"}).json()
    client.patch(f"/api/series/{saga.id}", json={"profile_id": other["id"]})
    assert client.delete(f"/api/profiles/{other['id']}").status_code == 409 == client.delete(f"/api/profiles/{first['id']}").status_code
    c = client.post("/api/collections", json={"name": "日本 test"}).json()
    assert "%E6%97%A5" in client.get(f"/api/collections/{c['id']}/cbl").headers["content-disposition"]
    assert "qBittorrent is not set up" in tasks._describe_search({"series": 1, "grabbed": 0, "loaded": 0, "failed": 0})
