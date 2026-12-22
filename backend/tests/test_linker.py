"""Finding a series on Suwayomi sources: right book or none."""
from datetime import timedelta

import pytest

from corgarr.api import notices
from corgarr.config import set_settings
from corgarr.jobs import tasks
from corgarr.models import Grab, History, Issue, Request, Series, Torrent, naive_now
from corgarr.sources import indexers, linker, suwayomi
from test_api import _admin, client  # noqa: F401
from test_workflow import quiet  # noqa: F401


class FakeSources:
    """Suwayomi with sources: {source id: {manga id: (title, author, chapters)}}."""

    def __init__(self, shelves, langs=None, broken=()):
        self.shelves, self.langs, self.broken, self.enqueued, self.asked = shelves, langs or {}, broken, [], []
        self.books = {i: b for shelf in shelves.values() for i, b in shelf.items()}

    def sources(self):
        return [{"id": s, "name": s, "displayName": s, "lang": self.langs.get(s, "en")} for s in self.shelves]

    def search(self, source, text, pages=1):
        self.asked.append(source)
        if source in self.broken:
            raise RuntimeError("503")
        return [{"id": i, "title": b[0]} for i, b in self.shelves[source].items()]

    def details(self, manga_id):
        return {"author": self.books[manga_id][1], "artist": None}

    def fetch_chapters(self, manga_id):
        return [{"id": manga_id * 1000 + n, "name": f"Ch. {n}", "chapterNumber": float(n), "sourceOrder": n}
                for n in range(1, self.books[manga_id][2] + 1)]

    def enqueue(self, ids):
        self.enqueued += ids


@pytest.fixture()
def manga(db):
    series = Series(kind="manga", title="Chainsaw Man", aliases="Chensō Man\nCSM Densho", year=2018, authors="Tatsuki Fujimoto",
                    provider="test", provider_id="9", monitored=True, link_state="wanted")
    series.issues = [Issue(number=str(n), sort=float(n), monitored=True) for n in range(1, 41)]
    db.add(series)
    db.commit()
    return series


def _use(monkeypatch, sw):
    suwayomi._chapters.clear()
    monkeypatch.setattr(tasks.suwayomi, "from_settings", lambda s: sw)
    return sw


def _want(**changes):
    return linker.Wanted(**{"kind": "manga", "names": ["Tokyo Ghoul", "Toukyou Kushu", "TG Story"], "year": 2011, "authors": "Sui Ishida",
                            "missing": {float(n) for n in range(1, 144)}, "last": 143.0} | changes)


ALL = [float(n) for n in range(1, 144)]


@pytest.mark.parametrize("title, author, chapters, sure", [
    ("Tokyo Ghoul", "ISHIDA Sui", ALL, True),
    ("Tokyo Ghoul (Official)", None, ALL, True),
    ("Toukyou Ghoul", "Ishida Sui", ALL, True),
    ("Toukyou Ghoul", None, ALL, False),         # spelled by rule, nobody to confirm it
    ("TG Story", None, ALL, False),              # a vague other name
    ("Tokyo Ghoul", "Somebody Else", ALL, False),
    ("Tokyo Ghoul", "Sui Ishida", [1.0], False),  # the one-shot before the series
    ("Tokyo Ghoul", "Sui Ishida", [float(n) for n in range(1, 600)], False),
    ("Tokyo Ghoul", None, [1.0, 2.0, 3.0], False),
    ("Tokyo Ghoul:re", "Sui Ishida", ALL, None),
    ("Tokyo Ghoul (Colored)", "Sui Ishida", ALL, None),
    ("Tokyo Ghoul", "Sui Ishida", [], None),
])
def test_a_title_is_linked_only_when_more_than_the_name_agrees(title, author, chapters, sure):
    verdict = linker.judge(_want(), title, author, chapters)
    assert (verdict[0] if verdict else None) is sure, verdict


@pytest.mark.parametrize("title, author, sure", [
    ("Batman (2016)", None, True),
    ("Batman (2016-Present)", "Tom King", True),
    ("Batman 2016", None, True),
    ("Batman (2016)", "Tom Scott, John King", False),  # shares first and last names, but no person
    ("Batman (2015)", None, False),
    ("Batman (2011)", None, None),
    ("Batman", None, False),
    ("Batman Vol. 3", None, False),
    ("Batman Beyond (2016)", None, None),
    ("Batman Annual (2016)", None, None),
])
def test_a_comic_needs_the_right_run(title, author, sure):
    want = _want(kind="comic", names=["Batman"], year=2016, authors="Tom King, David Finch, Scott Snyder, John Romita Jr.")
    verdict = linker.judge(want, title, author, ALL)
    assert (verdict[0] if verdict else None) is sure, verdict


def test_a_year_in_the_name_is_not_the_run():
    want = _want(kind="comic", names=["Spider-Man 2099"], year=1992, authors=None)
    assert linker.judge(want, "Spider-Man 2099 (1992)", None, ALL)[0] is True
    assert linker.judge(want, "Spider-Man 2099 (2014)", None, ALL) is None


def test_annuals_and_collections_are_not_issues():
    def number(name, title="Batman"):
        return suwayomi.issue_number(None, {"name": name, "chapterNumber": 1.0}, "comic", title)

    assert [number(n) for n in ("Issue #1", "Batman (2016) #1", "#1: Special Delivery", "1")] == [1.0] * 4
    assert [number(n) for n in ("Annual 1", "Batman (2016) Annual #1", "Issue TPB 1 (Part 1)", "_Special 1")] == [None] * 4
    assert number("Annual 1", "Batman Annual") == 1.0


def test_common_family_names_prove_nothing():
    assert linker.same_people("Kim Carnby", "Kim Junggi") is None or not linker.same_people("Kim Carnby", "Kim Junggi")
    assert linker.same_people("Kentarou Miura", "MIURA Kentaro") is True


def test_a_wanted_series_is_linked_and_downloads(db, manga, monkeypatch):
    sw = _use(monkeypatch, FakeSources({
        "Small": {1: ("Chainsaw Man", "Fujimoto Tatsuki", 10)},
        "Full": {2: ("Chainsaw-Man", "Fujimoto Tatsuki", 40), 3: ("Chainsaw Man Buddy Stories", "Fujimoto Tatsuki", 4)},
        "Raws": {4: ("Chainsaw Man", "Fujimoto Tatsuki", 40)}}, langs={"Raws": "ja"}, broken=()))
    tasks.search_wanted()
    db.expire_all()
    assert (manga.suwayomi_manga_id, manga.link_state) == (2, "auto") and "Full" in manga.link_info["note"]
    assert db.query(Grab).count() == 40 == len(sw.enqueued) and "Raws" not in sw.asked


def test_torrents_go_first(db, manga, monkeypatch):
    sw = _use(monkeypatch, FakeSources({"Full": {2: ("Chainsaw Man", "Fujimoto", 40)}}))
    monkeypatch.setattr(tasks, "_search_known", lambda *a, **k: (0, 1))
    tasks.search_wanted()
    assert sw.asked == []
    db.add(Torrent(infohash="b" * 40, state="loading", for_series=manga.id, added=naive_now()))
    db.commit()
    assert not tasks.link_series(manga.id)
    db.query(Torrent).update({"added": naive_now() - timedelta(hours=1)})
    db.commit()
    assert tasks.link_series(manga.id)


def test_in_doubt_an_admin_chooses(client, db, manga, monkeypatch, quiet):
    _admin(client)
    sw = _use(monkeypatch, FakeSources({"Full": {2: ("Chainsaw Man", "Somebody Else", 40)}}))
    tasks.search_wanted()
    tasks.search_wanted()
    assert sw.asked.count("Full") <= linker.MAX_NAMES  # asked in one go, not again
    db.expire_all()
    detail = client.get(f"/api/series/{manga.id}").json()
    assert manga.suwayomi_manga_id is None and detail["link"]["state"] == "unsure"
    assert detail["link"]["options"][0]["manga_id"] == 2 and "Somebody Else" in detail["link"]["options"][0]["why"]
    assert any("Chainsaw Man" in n["text"] for n in notices.notices(db))
    client.patch(f"/api/series/{manga.id}", json={"suwayomi_manga_id": 2})
    assert client.get(f"/api/series/{manga.id}").json()["link"]["state"] == "hand"
    client.patch(f"/api/series/{manga.id}", json={"unlink_suwayomi": True})
    assert not tasks.link_series(manga.id)  # what a person unlinked stays so


def test_failing_and_empty_sources_are_asked_again_later(db, manga, monkeypatch):
    _use(monkeypatch, FakeSources({"Down": {}, "Empty": {}}, broken=("Down",)))
    tasks.search_wanted()
    db.expire_all()
    assert manga.link_state == "wanted" and not tasks._link_due(db, tasks.get_settings(db), manga)
    assert any("Down" in h.message for h in db.query(History))
    manga.link_checked = naive_now() - timedelta(hours=7)
    db.commit()
    sw = _use(monkeypatch, FakeSources({"Empty": {}}))
    tasks.search_wanted()
    db.expire_all()
    assert manga.link_state == "none" and sw.asked


def test_what_is_left_alone(db, manga, monkeypatch):
    sw = _use(monkeypatch, FakeSources({"Full": {2: ("Chainsaw Man", "Fujimoto", 40)}}))
    manga.link_state = None  # from before this existed
    db.commit()
    assert not tasks.link_series(manga.id)
    manga.link_state, manga.monitored = "wanted", False
    db.commit()
    assert not tasks.link_series(manga.id)
    manga.monitored = True
    set_settings(db, {"suwayomi_auto_link": "false"})
    assert not tasks.link_series(manga.id) and not sw.asked
    db.add(Series(kind="manga", title="Other", provider="test", provider_id="10", suwayomi_manga_id=2))
    db.commit()
    assert not tasks.link_series(manga.id, force=True)  # one title cannot be two series
    db.expire_all()
    assert manga.link_state == "unsure"


def test_approving_starts_both_searches_afresh(client, db, manga, quiet):
    from corgarr.models import SeriesSearch, now

    _admin(client)
    manga.link_state = None
    db.add(SeriesSearch(series_id=manga.id, at=now()))
    db.commit()
    assert client.post("/api/requests", json={"series_id": manga.id}).json()["status"] == "approved"
    db.expire_all()
    assert manga.link_state == "wanted" and not db.query(SeriesSearch).count()


def test_neighbouring_runs_keep_their_files(db):
    """Amazing Spider-Man began anew in April 2014 and again in October 2015."""
    from corgarr.parsing import filename, matcher

    runs = {}
    for year, dates in ((2014, {1: "2014-04-30", 10: "2014-11-26", 12: "2015-01-14"}), (2015, {1: "2015-10-07", 10: "2016-04-06"})):
        runs[year] = Series(kind="comic", title="The Amazing Spider-Man", year=year, provider="test", provider_id=str(year))
        runs[year].issues = [Issue(number=str(n), sort=float(n), release_date=d) for n, d in dates.items()]

    def owner(name):
        issue, _ = matcher.match(db, filename.parse(name))
        return issue and (issue.series.year, issue.number)

    db.add(runs[2014])
    db.commit()
    assert owner("Amazing Spider-Man 001 (2014) (Digital).cbz") == (2014, "1")
    assert owner("Amazing Spider-Man 001 (2015) (Digital).cbz") is None  # the other run, which is not in the library
    assert owner("Amazing Spider-Man 010 (2015) (Digital).cbz") == (2014, "10")  # on sale in November, dated January
    db.add(runs[2015])
    db.commit()
    assert owner("Amazing Spider-Man 001 (2015) (Digital).cbz") == (2015, "1")
    assert owner("Amazing Spider-Man 001 (2014) (Digital).cbz") == (2014, "1")


def test_a_pack_of_a_later_run_is_not_loaded(db):
    series = Series(kind="comic", title="Batman", year=2011, provider="test", provider_id="11")
    series.issues = [Issue(number=str(n), sort=float(n)) for n in range(1, 53)]
    assert indexers.read(series, "Batman 001-085 (2016-2020) (Digital)") is None
    assert indexers.read(series, "Batman 001-052 (2011-2016) (Digital)")
    assert indexers.read(series, "Batman 050-052 (2016) (Digital)")


def test_comicvine_tells_who_made_a_run(monkeypatch):
    from corgarr.metadata.comicvine import ComicVine

    volume = {"id": 1, "name": "Batman", "start_year": "2016", "people": [{"name": "A Letterer", "count": "3"}, {"name": "Tom King", "count": "85"}]}
    monkeypatch.setattr(ComicVine, "_get", lambda self, path, **p: {"results": volume if path.startswith("volume/") else []})
    assert ComicVine("x").fetch("1").authors == "Tom King, A Letterer"


def test_a_search_a_person_starts_shows_at_once(client, db, manga, monkeypatch, quiet):
    _admin(client)
    _use(monkeypatch, FakeSources({"Full": {2: ("Chainsaw Man", "Fujimoto Tatsuki", 40)}}))
    started = []
    monkeypatch.setattr(tasks.threading, "Thread", lambda target, daemon: type("T", (), {"start": lambda self: started.append(target)})())
    assert client.post(f"/api/series/{manga.id}/suwayomi/find").json() == {"ok": True}
    assert client.get(f"/api/series/{manga.id}").json()["link"]["looking"] is True
    started[0]()
    db.expire_all()
    assert manga.suwayomi_manga_id == 2 and not tasks.linking and {manga.id} in quiet
