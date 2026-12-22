"""The rules in docs/DESIGN.md: one bad item stops nothing, monitoring, requests, blocking, refresh."""
from datetime import timedelta
from pathlib import Path

import pytest

from conftest import FakeQBit, comic_file
from corgarr.api import notices
from corgarr.config import get_settings, set_settings
from corgarr.decision import engine
from corgarr.jobs import tasks
from corgarr.metadata import base as metadata
from corgarr.metadata.base import IssueData, Provider, SeriesData
from corgarr.models import (Blocked, Edition, Grab, History, Issue, LibraryFile, Request, Series, Torrent, TorrentFile,
                            User, naive_now, sort_key)
from corgarr.parsing import filename, matcher
from corgarr.sources import indexers, suwayomi, torrent_packs
from test_api import FakeProvider, _admin, client  # noqa: F401
from test_packs import TORRENT


@pytest.fixture()
def quiet(monkeypatch):
    """Collect the series that would be searched again instead of starting threads."""
    calls = []
    monkeypatch.setattr(tasks, "library_changed", lambda *ids: calls.append(set(ids)))
    return calls


def _pack(db, tmp_path, names, infohash="a" * 40):
    qb = FakeQBit(tmp_path / "dl", names)
    qb.added = True
    qb.hashes = lambda: {infohash}
    db.add(Torrent(infohash=infohash, state="loading"))
    db.commit()
    torrent_packs.index_pending(db, qb)
    return qb


def _sync(monkeypatch, qb=None, sw=None):
    monkeypatch.setattr(tasks.qbittorrent, "from_settings", lambda s: qb)
    monkeypatch.setattr(tasks.suwayomi, "from_settings", lambda s: sw)
    tasks.sync_downloads()


class FakeSuwayomi:
    def __init__(self, chapters, queue=None):
        self.chapters, self.entries, self.enqueued, self.removed = chapters, queue or {}, [], []

    def fetch_chapters(self, manga_id):
        return [{"id": n, "name": f"Chapter {n}", "chapterNumber": float(n), "sourceOrder": n} for n in self.chapters]

    def queue(self):
        return self.entries

    def chapter(self, n):
        return self.chapters.get(n)

    def enqueue(self, ids):
        self.enqueued += ids

    def dequeue(self, n):
        self.removed.append(n)

    def save_cbz(self, n, dest):
        Path(dest).write_bytes(comic_file())


# One bad item stops nothing else ------------------------------------------------------
def test_a_chapter_the_source_dropped_does_not_block_the_others(db, saga, monkeypatch, quiet):
    sw = FakeSuwayomi({1: {"isDownloaded": True}, 2: None, 3: {"isDownloaded": True}})
    for n in (1, 2, 3):
        db.add(Grab(source="suwayomi", ref=str(n), series_id=saga.id, issue_id=saga.issues[n - 1].id, format="issue", title=f"c{n}"))
    db.commit()
    _sync(monkeypatch, sw=sw)
    db.expire_all()
    assert [g.status for g in db.query(Grab).order_by(Grab.id)] == ["done", "failed", "done"]
    assert "no longer has" in db.query(Grab).filter_by(status="failed").one().error
    assert db.query(LibraryFile).count() == 2


def test_a_failed_chapter_waits_instead_of_being_queued_again(db, saga):
    saga.suwayomi_manga_id = 1
    db.add(Grab(source="suwayomi", ref="2", series_id=saga.id, issue_id=saga.issues[1].id, format="issue", status="failed"))
    db.commit()
    found = suwayomi.candidates(db, FakeSuwayomi({1: {}, 2: {}, 3: {}}), saga)
    assert [c.ref for c in found] == ["1", "3"]


def test_an_unusable_torrent_does_not_stop_the_search(db, saga, tmp_path, monkeypatch):
    good = _pack(db, tmp_path, ["Saga 002 (2012).cbz"], "a" * 40)
    _pack(db, tmp_path, ["Saga 001 (2012).cbz"], "b" * 40)

    def priority(infohash, indexes, value):
        if infohash[0] == "b":
            raise RuntimeError("filePrio failed (404)")

    good.set_priority = priority
    asked = []
    monkeypatch.setattr(indexers, "auto_search", lambda *a, **k: asked.append(k["missing"]) or 0)
    for _ in range(2):
        tasks.search_series(db, get_settings(db), saga, qb=good)
    assert [Path(g.title).name for g in db.query(Grab)] == ["Saga 002 (2012).cbz"]
    assert saga.issues[0].id in asked[0]  # what could not start counts as missing
    assert db.query(History).filter(History.message.like("Could not start%")).count() == 1  # said once, not every time


def test_a_torrent_removed_from_the_client_and_back(db, saga, tmp_path, monkeypatch, quiet):
    qb = _pack(db, tmp_path, ["Saga 001 (2012).cbz"])
    tasks.search_series(db, get_settings(db), saga, qb=qb)
    torrent = db.query(Torrent).one()
    torrent.added = naive_now() - timedelta(hours=1)
    db.commit()
    qb.hashes = lambda: set()
    _sync(monkeypatch, qb=qb)
    db.expire_all()
    assert torrent.state == "gone" and db.query(Grab).one().status == "failed"
    assert torrent_packs.candidates(db, saga) == []
    qb.hashes = lambda: {"a" * 40}
    _sync(monkeypatch, qb=qb)
    db.expire_all()
    assert torrent.state == "indexed" and len(torrent_packs.candidates(db, saga)) == 1


# Failed and blocked -------------------------------------------------------------------
def test_a_damaged_file_is_blocked_and_the_next_one_is_tried(db, saga, tmp_path, monkeypatch, quiet):
    qb = _pack(db, tmp_path, ["A/Saga 001 (2012).cbz", "B/Saga 001 (2012).cbz"])
    tasks.search_series(db, get_settings(db), saga, qb=qb, only={saga.issues[0].id})
    qb.finish_selected()
    first = next(r for r in qb.rows if r["priority"])
    (tmp_path / "dl" / first["name"]).write_bytes(b"rubbish")
    _sync(monkeypatch, qb=qb)
    db.expire_all()
    assert db.query(Blocked).one().key.endswith(f":{first['index']}")
    other = db.query(Grab).one()  # the second copy started at once
    assert other.status == "pending" and db.get(TorrentFile, int(other.ref)).index != first["index"]


def test_a_problem_on_our_side_waits_for_retry(db, saga, tmp_path, monkeypatch, quiet):
    qb = _pack(db, tmp_path, ["Saga 001 (2012).cbz"])
    tasks.search_series(db, get_settings(db), saga, qb=qb)
    qb.rows[0]["progress"] = 1.0  # finished there, but not where CorgArr looks: a wrong path mapping
    _sync(monkeypatch, qb=qb)
    db.expire_all()
    g = db.query(Grab).one()
    assert g.status == "failed" and "path mapping" in g.error and db.query(Blocked).count() == 0
    qb.finish_selected()
    tasks.retry_grab(g.id)
    _sync(monkeypatch, qb=qb)
    db.expire_all()
    assert [x.status for x in db.query(Grab)] == ["done"]


def test_block_and_stop(db, saga, tmp_path, monkeypatch, quiet):
    qb = _pack(db, tmp_path, ["A/Saga 001 (2012).cbz", "B/Saga 001 (2012).cbz"])
    monkeypatch.setattr(tasks.qbittorrent, "from_settings", lambda s: qb)
    monkeypatch.setattr(tasks.suwayomi, "from_settings", lambda s: None)
    one = {saga.issues[0].id}
    tasks.search_series(db, get_settings(db), saga, qb=qb, only=one)
    first = db.query(Grab).one()
    result = tasks.block_grab(first.id)
    db.expire_all()
    assert result["grabbed"] == 1 and db.query(Blocked).count() == 1
    assert sum(r["priority"] > 0 for r in qb.rows) == 1  # the blocked one was switched off
    tasks.stop_grab(db.query(Grab).one().id)
    db.expire_all()
    assert db.query(Grab).count() == 0 and not saga.issues[0].monitored
    assert not any(r["priority"] for r in qb.rows)


def test_stall_timeout_only_counts_time_spent_trying(db, saga, tmp_path):
    qb = _pack(db, tmp_path, ["Saga 001 (2012).cbz"])
    tasks.search_series(db, get_settings(db), saga, qb=qb)
    state = {"state": "queuedDL"}
    qb.info = lambda h: {"name": "p", "save_path": qb.save_path, **state}
    settings = get_settings(db) | {"stall_minutes": "60"}

    def poll():
        g = db.query(Grab).first()
        g.moved = naive_now() - timedelta(hours=3)
        db.commit()
        return torrent_packs.poll(db, qb, settings, lambda *a: None)

    assert poll() == {} and db.query(Grab).count() == 1  # queued in the client
    state["state"] = "stalledDL"
    torrent_packs._looked.clear()
    assert poll() == {} and db.query(Grab).count() == 1  # the first look after a gap: the server was off
    assert torrent_packs.poll(db, qb, settings | {"stall_minutes": "0"}, lambda *a: None) == {}
    assert poll() == {saga.id: {saga.issues[0].id}} and db.query(Grab).count() == 0 and "60 minutes" in db.query(Blocked).one().reason


# Monitoring ---------------------------------------------------------------------------
def test_the_series_switch_keeps_the_ticks(client, db, saga):
    _admin(client)
    saga.issues[0].monitored = False
    db.commit()
    off = client.patch(f"/api/series/{saga.id}", json={"monitored": False}).json()
    assert sum(i["monitored"] for i in off["issues"]) == 11 and not off["monitored"]
    db.expire_all()
    assert engine.wanted_ids(saga) == set()
    client.patch(f"/api/series/{saga.id}", json={"monitored": True})
    db.expire_all()
    assert len(engine.wanted_ids(saga)) == 11
    some = client.patch(f"/api/series/{saga.id}", json={"set_issues": "none", "monitor_new": False}).json()
    assert not any(i["monitored"] for i in some["issues"]) and some["monitor_new"] is False


@pytest.mark.parametrize("choice,switch,ticks", [("all", True, 6), ("new", True, 0), ("none", False, 0)])
def test_what_to_monitor_is_chosen_when_adding(client, choice, switch, ticks):
    _admin(client)
    made = client.post("/api/series", json={"provider": "fake", "provider_id": "7", "monitor": choice}).json()
    assert (made["monitored"], made["monitor_new"], sum(i["monitored"] for i in made["issues"])) == (switch, switch, ticks)


def test_approving_one_issue_starts_nothing_else(client, db, saga):
    _admin(client)
    saga.monitored = False  # twelve old ticks remain
    db.commit()
    client.post("/api/requests", json={"series_id": saga.id, "issue_id": saga.issues[3].id})
    db.expire_all()
    assert engine.wanted_ids(saga) == {saga.issues[3].id}


def test_an_older_database_keeps_monitoring_as_it_was(tmp_path):
    from sqlalchemy import text

    from corgarr import db as dbmod

    url = f"sqlite:///{(tmp_path / 'old.db').as_posix()}"
    engine_ = dbmod.init_engine(url)
    with engine_.begin() as c:
        for n, (on, tick) in enumerate([(1, 1), (0, 1), (0, 0)], 1):
            c.execute(text(f"INSERT INTO series (id, kind, title, provider, provider_id, monitored) VALUES ({n}, 'comic', 's', 'p', '{n}', {on})"))
            c.execute(text(f"INSERT INTO issues (series_id, number, monitored) VALUES ({n}, '1', {tick})"))
    engine_.dispose()
    engine_ = dbmod.init_engine(url)
    with engine_.begin() as c:
        assert [tuple(r) for r in c.execute(text("SELECT monitored, monitor_new FROM series ORDER BY id"))] == [(1, 1), (1, 0), (0, 0)]
    engine_.dispose()


# Requests -----------------------------------------------------------------------------
def _reader(client, name="reader"):
    client.post("/api/users", json={"username": name, "password": "password2"})
    client.cookies.clear()
    client.post("/api/auth/login", json={"username": name, "password": "password2"})


def _as_admin(client):
    client.cookies.clear()
    client.post("/api/auth/login", json={"username": "admin", "password": "password1"})


def test_asking_twice_returns_the_same_request(client, db):
    _admin(client)
    _reader(client)
    ask = {"provider": "fake", "provider_id": "7"}
    first, second = client.post("/api/requests", json=ask).json(), client.post("/api/requests", json=ask).json()
    assert first["id"] == second["id"] and db.query(Request).count() == 1
    detail = client.get(f"/api/series/{first['series_id']}").json()
    assert detail["requests"] == [{"id": first["id"], "status": "pending", "issue_id": None, "edition_id": None}]
    _as_admin(client)
    _reader(client, "second")
    client.post("/api/requests", json=ask)
    _as_admin(client)
    client.post(f"/api/requests/{first['id']}/approve")
    assert {r["status"] for r in client.get("/api/requests").json()} == {"approved"}  # both asked for the same
    assert client.post(f"/api/requests/{first['id']}/deny").status_code == 409


def test_a_denied_request_can_be_approved_later(client):
    _admin(client)
    _reader(client)
    made = client.post("/api/requests", json={"provider": "fake", "provider_id": "7"}).json()
    _as_admin(client)
    assert client.post(f"/api/requests/{made['id']}/deny").json()["status"] == "denied"
    done = client.post(f"/api/requests/{made['id']}/approve").json()
    assert done["status"] == "approved" and done["detail"] == {"have": 0, "of": 6, "downloading": 0, "kept": False, "looking": True}


def test_an_edition_request_wants_the_edition(client, db, saga):
    _admin(client)
    tpb = saga.editions[0]
    for i in saga.issues[:6]:
        db.add(LibraryFile(path=f"/x/{i.number}", issue_id=i.id, format="issue", source="t", size=1))
    db.commit()
    made = client.post("/api/requests", json={"series_id": saga.id, "edition_id": tpb.id}).json()
    assert made["status"] == "approved" and made["target"] == "Saga Vol. 1"  # singles are not the volume
    db.add(LibraryFile(path="/x/tpb", edition_id=tpb.id, format="tpb", source="t", size=1))
    db.flush()
    engine.refresh_requests(db, saga)
    db.commit()
    assert client.get("/api/requests").json()[0]["status"] == "available"
    empty = Edition(format="tpb", title="Saga Vol. 9", number="9")
    saga.editions.append(empty)
    db.commit()
    assert client.post("/api/requests", json={"series_id": saga.id, "edition_id": empty.id}).status_code == 409


# Matching -----------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["Saga 001 Annual (2012).cbz", "Saga Annual 001 (2012).cbz", "Saga v01-03 (2012).cbz",
                                  "Saga #1-6 (2012).cbz", "Saga c001-010.cbz"])
def test_annuals_and_ranges_are_not_taken_for_an_issue(db, saga, name):
    assert matcher.match(db, filename.parse(name)) == (None, None)


def test_names_with_a_dash_that_are_not_ranges(db, saga):
    for name in ("Saga 001 (2012-2013).cbz", "Saga - 001 (2012).cbz", "Saga #1 - The Will.cbz"):
        issue, _ = matcher.match(db, filename.parse(name))
        assert issue and issue.number == "1", name


# Upgrades -----------------------------------------------------------------------------
def test_ask_before_replacing_files(db, saga, tmp_path):
    set_settings(db, {"ask_before_upgrade": "true"})
    for i in saga.issues[:6]:
        db.add(LibraryFile(path=f"/x/{i.number}", issue_id=i.id, format="issue", source="t", size=1))
    db.commit()
    qb = _pack(db, tmp_path, ["Saga v01 (TPB) (2012).cbz", "Saga 007 (2012).cbz"])
    assert tasks.search_series(db, get_settings(db), saga, qb=qb) == 1  # the missing issue only
    (offer,) = tasks.upgrades_for(db, saga)
    assert offer["replaces"] == 6 and offer["format"] == "tpb"
    assert tasks.search_series(db, get_settings(db), saga, qb=qb, upgrades=True) == 1


# Keeping up to date -------------------------------------------------------------------
class Running(Provider):
    name, kind = "run", "comic"

    def __init__(self):
        self.numbers, self.reads, self.asked = ["1", "2"], [], []
        self.fail_on = None

    def counts(self, ids):
        self.asked.append(ids)
        return {i: len(self.numbers) for i in ids}

    def fetch(self, provider_id):
        if provider_id == self.fail_on:
            raise RuntimeError("down")
        self.reads.append(provider_id)
        return SeriesData("run", provider_id, "comic", f"S{provider_id}", 2020, issue_count=len(self.numbers),
                          issues=[IssueData(n) for n in self.numbers])


def test_new_issues_of_a_running_series_appear(db, monkeypatch, quiet):
    source = Running()
    monkeypatch.setattr(metadata, "providers", lambda s: {"run": source})
    for n, new in ((1, True), (2, False)):
        db.add(Series(kind="comic", title=f"S{n}", provider="run", provider_id=str(n), monitored=True, monitor_new=new))
    db.commit()
    assert tasks.refresh_due() == 2 and source.reads == ["1", "2"]
    assert tasks.refresh_due() == 0 and len(source.asked) == 1  # not due for a day

    def a_day_later():
        db.query(Series).update({"refreshed": naive_now() - timedelta(hours=25)})
        db.commit()

    a_day_later()
    source.reads.clear()
    assert tasks.refresh_due() == 0 and source.reads == []  # same count: nothing is read in full
    a_day_later()
    source.numbers.append("3")
    quiet.clear()
    assert tasks.refresh_due() == 2 and quiet == [{1, 2}]
    db.expire_all()
    ticks = {s.provider_id: [i.number for i in s.issues if i.monitored] for s in db.query(Series)}
    assert ticks == {"1": ["1", "2", "3"], "2": []}
    a_day_later()
    source.numbers.append("4")
    source.fail_on = "1"
    assert tasks.refresh_due() == 1  # the other one is still done


# A pack loaded for one issue ------------------------------------------------------------
def test_a_search_for_one_issue_finishes_when_its_pack_arrives(db, saga, tmp_path, monkeypatch, quiet):
    saga.monitored = False
    db.add(Torrent(infohash="a" * 40, state="loading", for_issue=saga.issues[4].id, for_series=saga.id))
    db.commit()
    qb = FakeQBit(tmp_path / "dl", ["Saga 004 (2012).cbz", "Saga 005 (2012).cbz"])
    qb.added, qb.hashes = True, lambda: {"a" * 40}
    _sync(monkeypatch, qb=qb)
    db.expire_all()
    assert [g.issue_id for g in db.query(Grab)] == [saga.issues[4].id]


def test_packs_that_give_nothing_are_not_loaded_without_end(db, saga, monkeypatch):
    from corgarr.models import Indexer

    db.add(Indexer(name="n", kind="nyaa", url="https://nyaa.si"))
    for n in range(4):
        db.add(Torrent(infohash=str(n) * 40, state="indexed", for_series=saga.id))
    db.commit()
    monkeypatch.setattr(indexers, "search", lambda db, q: pytest.fail("asked the indexers again"))
    assert indexers.auto_search(db, None, "c", saga) == 0


# Notices ------------------------------------------------------------------------------
def test_notices_name_what_is_wrong_and_nothing_else(db, saga):
    tasks.services.update(qbittorrent=None, suwayomi=None, library=None)
    texts = [n["text"] for n in notices.notices(db)]
    assert len(texts) == 2 and "Nothing can be downloaded" in texts[0] and "Comics cannot be searched" in texts[1]
    set_settings(db, {"qbit_url": "http://q", "comicvine_api_key": "k"})
    assert notices.notices(db) == []
    tasks.services["qbittorrent"] = "refused"
    db.add(Grab(source="pack", ref="1", series_id=saga.id, format="issue", status="failed"))
    db.commit()
    assert [n["level"] for n in notices.notices(db)] == ["error", "warning"]
    tasks.services["qbittorrent"] = None


def test_a_preview_does_not_add_the_series(client, db):
    from corgarr.config import env
    from corgarr.importer import library_import

    _admin(client)
    path = env.library_dir / "Saga" / "Saga 001.cbz"
    path.parent.mkdir(parents=True)
    path.write_bytes(comic_file())
    row = client.get("/api/import/folders").json()["rows"][0]
    body = {"folder_id": row["folder_id"], "key": row["key"], "provider": "fake", "provider_id": "7"}
    assert len(client.post("/api/import", json=body | {"dry_run": True}).json()["moved"]) == 1
    assert db.query(Series).count() == 0 and path.is_file()
    client.post("/api/import", json=body | {"dry_run": False})
    assert db.query(Series).count() == 1 and not path.exists()
