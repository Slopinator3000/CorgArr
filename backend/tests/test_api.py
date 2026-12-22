import pytest
from fastapi.testclient import TestClient

from corgarr.jobs import tasks
from corgarr.main import app
from corgarr.metadata import base as metadata
from corgarr.metadata.base import EditionData, IssueData, Provider, SeriesData, SeriesResult


class FakeProvider(Provider):
    name, kind = "fake", "comic"

    def search(self, query):
        return [SeriesResult("fake", "7", "comic", "Saga", 2012)]

    def fetch(self, provider_id):
        return SeriesData("fake", provider_id, "comic", "Saga", 2012,
                          issues=[IssueData(str(n)) for n in range(1, 7)],
                          editions=[EditionData("tpb", "Saga Vol. 1", "1", ["1", "2", "3"])])


@pytest.fixture()
def client(db, monkeypatch):
    monkeypatch.setattr(metadata, "providers", lambda settings: {"fake": FakeProvider()})
    monkeypatch.setattr(tasks, "library_changed", lambda *ids: None)
    return TestClient(app)


def _admin(client):
    assert client.get("/api/auth/status").json() == {"needs_setup": True}
    assert client.post("/api/auth/setup", json={"username": "admin", "password": "password1"}).status_code == 200


def test_auth_is_required(client):
    assert client.get("/api/series").status_code == 401
    _admin(client)
    assert client.post("/api/auth/setup", json={"username": "x", "password": "password1"}).status_code == 409
    assert client.get("/api/auth/me").json()["role"] == "admin"
    client.cookies.clear()
    assert client.post("/api/auth/login", json={"username": "admin", "password": "wrong"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "admin", "password": "password1"}).status_code == 200


def test_series_editions_and_settings(client):
    _admin(client)
    found = client.get("/api/search", params={"q": "saga", "kind": "comic"}).json()
    assert found["results"][0]["title"] == "Saga" and found["results"][0]["series_id"] is None
    detail = client.post("/api/series", json={"provider": "fake", "provider_id": "7"}).json()
    assert len(detail["issues"]) == 6 and all(i["monitored"] for i in detail["issues"])
    assert len(detail["editions"][0]["issue_ids"]) == 3

    made = client.post(f"/api/series/{detail['id']}/editions", json={
        "format": "omnibus", "title": "Saga Compendium", "number": "1", "first_issue": 1, "last_issue": 6}).json()
    omnibus = next(e for e in made["editions"] if e["format"] == "omnibus")
    assert len(omnibus["issue_ids"]) == 6

    saved = client.put("/api/settings", json={"qbit_url": "http://qbit:8080", "qbit_password": "hunter22"}).json()
    assert saved["qbit_url"] == "http://qbit:8080" and saved["qbit_password"] == "********"
    # Sending the mask back must not overwrite the stored secret.
    client.put("/api/settings", json={"qbit_password": "********"})
    from corgarr.config import get_settings
    from corgarr.db import SessionLocal
    with SessionLocal() as s:
        assert get_settings(s)["qbit_password"] == "hunter22"


def test_request_flow(client):
    _admin(client)
    client.post("/api/users", json={"username": "reader", "password": "password2"})
    client.cookies.clear()
    client.post("/api/auth/login", json={"username": "reader", "password": "password2"})
    assert client.post("/api/series", json={"provider": "fake", "provider_id": "7"}).status_code == 403
    req = client.post("/api/requests", json={"provider": "fake", "provider_id": "7"}).json()
    assert req["status"] == "pending"
    detail = client.get(f"/api/series/{req['series_id']}").json()
    assert not any(i["monitored"] for i in detail["issues"])
    assert client.post(f"/api/requests/{req['id']}/approve").status_code == 403

    client.cookies.clear()
    client.post("/api/auth/login", json={"username": "admin", "password": "password1"})
    assert client.post(f"/api/requests/{req['id']}/approve").json()["status"] == "approved"
    detail = client.get(f"/api/series/{req['series_id']}").json()
    assert all(i["monitored"] for i in detail["issues"])


def test_discover_shows_sections_and_request_status(client, monkeypatch):
    monkeypatch.setattr(metadata, "discover", lambda settings: ({"Trending": [SeriesResult("fake", "7", "comic", "Saga", 2012)]}, []))
    _admin(client)
    client.post("/api/users", json={"username": "reader", "password": "password2"})
    client.cookies.clear()
    client.post("/api/auth/login", json={"username": "reader", "password": "password2"})
    (section,) = client.get("/api/discover").json()["sections"]
    assert section["title"] == "Trending" and section["items"][0]["status"] is None

    client.post("/api/requests", json={"provider": "fake", "provider_id": "7"})
    item = client.get("/api/discover").json()["sections"][0]["items"][0]
    assert item["status"] == "pending" and item["series_id"]
    assert client.get("/api/search", params={"q": "saga"}).json()["results"][0]["status"] == "pending"


def test_edition_filed_by_mistake_becomes_an_issue(client, db):
    from pathlib import Path

    from corgarr.config import env
    from corgarr.models import Edition, LibraryFile, Series

    _admin(client)
    detail = client.post("/api/series", json={"provider": "fake", "provider_id": "7"}).json()
    series = db.get(Series, detail["id"])
    wrong = Edition(format="hardcover", title="Saga HC 2", number="2")
    series.editions.append(wrong)
    db.flush()
    path = env.library_dir / "comics" / "Saga (2012)" / "Saga v02 (HC).cbz"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"x")
    db.add(LibraryFile(path=str(path), edition_id=wrong.id, format="hardcover", source="import", size=1))
    db.commit()

    after = client.post(f"/api/editions/{wrong.id}/to-issue").json()
    assert [e["title"] for e in after["editions"]] == ["Saga Vol. 1"]
    assert {i["number"]: i["have"] for i in after["issues"]}["2"] == "issue"
    assert not path.exists() and (path.parent / "Saga #002.cbz").is_file()
    db.expire_all()
    assert Path(db.query(LibraryFile).one().path).name == "Saga #002.cbz"


def test_collections_order_entries_across_series_and_export_cbl(client):
    _admin(client)
    detail = client.post("/api/series", json={"provider": "fake", "provider_id": "7"}).json()
    one, two = detail["issues"][0]["id"], detail["issues"][1]["id"]
    made = client.post("/api/collections", json={"name": "The Will & Lying Cat"}).json()
    assert client.post("/api/collections", json={"name": "The Will & Lying Cat"}).status_code == 409
    cid = made["id"]
    client.post(f"/api/collections/{cid}/entries", json={"issue_id": two})
    client.post(f"/api/collections/{cid}/entries", json={"issue_id": one})
    got = client.post(f"/api/collections/{cid}/entries", json={"edition_id": detail["editions"][0]["id"]}).json()
    assert [e["linked"] for e in got["entries"]] == ["Saga #2", "Saga #1", "Saga: Saga Vol. 1"]

    last = got["entries"][2]["id"]
    moved = client.patch(f"/api/collections/entries/{last}", json={"move": 1}).json()
    assert [(e["position"], e["linked"]) for e in moved["entries"]] == [(1, "Saga: Saga Vol. 1"), (2, "Saga #2"), (3, "Saga #1")]
    after = client.delete(f"/api/collections/entries/{moved['entries'][1]['id']}").json()
    assert [(e["position"], e["linked"]) for e in after["entries"]] == [(1, "Saga: Saga Vol. 1"), (2, "Saga #1")]

    cbl = client.get(f"/api/collections/{cid}/cbl")
    assert cbl.headers["content-type"].startswith("application/xml")
    assert "<Name>The Will &amp; Lying Cat</Name>" in cbl.text
    assert '<Book Series="Saga" Number="1" Volume="2012" Year="2012" />' in cbl.text
    assert client.get("/api/collections").json()[0]["entry_count"] == 2


def test_interactive_search_lists_releases_and_grabs_by_hand(client, db, tmp_path, monkeypatch):
    from conftest import FakeQBit
    from corgarr.api import routes
    from corgarr.models import Grab
    from corgarr.sources import qbittorrent, torrent_packs
    from test_packs import NAMES, TORRENT

    _admin(client)
    detail = client.post("/api/series", json={"provider": "fake", "provider_id": "7", "monitor": "none"}).json()
    sid = detail["id"]
    qb = FakeQBit(tmp_path / "dl", NAMES)
    torrent_packs.add_pack(db, qb, "corgarr", torrent=TORRENT)
    torrent_packs.index_pending(db, qb)
    monkeypatch.setattr(routes, "_qbit", lambda db: qb)
    monkeypatch.setattr(qbittorrent, "from_settings", lambda settings: qb)

    # Nothing is monitored, so nothing is wanted...
    assert client.get("/api/wanted").json()["missing"] == []
    # ...but interactive search still shows what could be grabbed: six singles and the TPB.
    found = client.get(f"/api/series/{sid}/releases").json()
    assert found["indexer"] == [] and found["has_indexers"] is False
    assert [r["format"] for r in found["local"]][0] == "tpb" and len(found["local"]) == 7
    assert found["local"][0]["covers"] == "#1 to #3 (3)"

    # For one issue: its own file, and the TPB that contains it.
    two = next(i["id"] for i in detail["issues"] if i["number"] == "2")
    for_two = client.get(f"/api/series/{sid}/releases", params={"issue_id": two}).json()["local"]
    assert sorted(r["format"] for r in for_two) == ["issue", "tpb"]

    # Manual grab of the single, though the automatic search would take the TPB.
    single = next(r for r in for_two if r["format"] == "issue")
    assert client.post("/api/releases/grab", json={"series_id": sid, "source": "pack", "ref": single["ref"]}).status_code == 200
    assert [r["name"] for r in qb.rows if r["priority"] > 0] == [NAMES[1]] and qb.started
    assert client.post("/api/releases/grab", json={"series_id": sid, "source": "pack", "ref": single["ref"]}).status_code in (404, 409)
    db.expire_all()
    assert db.query(Grab).filter_by(status="pending").count() == 1

    # Automatic search for one unmonitored issue grabs the best release for it: the TPB (issue 2 is on its way as a single).
    five = next(i["id"] for i in detail["issues"] if i["number"] == "5")
    result = client.post(f"/api/issues/{five}/search").json()
    assert result["grabbed"] == 1 and result["still_missing"] == 0
    assert NAMES[4] in [r["name"] for r in qb.rows if r["priority"] > 0]

    # Monitoring the series makes the rest wanted; the series search grabs what is left.
    client.patch(f"/api/series/{sid}", json={"monitored": True, "set_issues": "all"})
    wanted = client.get("/api/wanted").json()["missing"][0]
    assert wanted["missing_count"] == 6 and wanted["downloading_count"] == 2
    result = client.post(f"/api/series/{sid}/search").json()
    assert result["grabbed"] >= 3 and result["still_missing"] == 0


def test_suwayomi_sources_have_a_kind_and_chapters_download(client, monkeypatch):
    from corgarr.api import routes

    class FakeSuwayomi:
        queued: list = []

        def sources(self):
            return [{"id": "0", "displayName": "Local source"}, {"id": "11", "displayName": "Weeb Central (EN)"},
                    {"id": "22", "displayName": "Read Comics Online (EN)"}]

        def fetch_chapters(self, manga_id):
            return [{"id": 100 + n, "name": f"Chapter {n}", "chapterNumber": float(n), "sourceOrder": n, "scanlator": None}
                    for n in (1, 2, 3, 9)] + [{"id": 150, "name": "Chapter 2 (other group)", "chapterNumber": 2.0, "sourceOrder": 50, "scanlator": "x"}]

        def enqueue(self, ids):
            FakeSuwayomi.queued += ids

    monkeypatch.setattr(routes, "_sw", lambda db: FakeSuwayomi())
    _admin(client)
    assert [s["kind"] for s in client.get("/api/suwayomi/sources").json()] == ["both", "both"]  # local source is hidden
    client.put("/api/suwayomi/sources/11/kind", json={"kind": "manga"})
    client.put("/api/suwayomi/sources/22/kind", json={"kind": "comic"})
    assert [s["id"] for s in client.get("/api/suwayomi/sources", params={"kind": "comic"}).json()] == ["22"]
    assert [s["id"] for s in client.get("/api/suwayomi/sources", params={"kind": "manga"}).json()] == ["11"]
    assert client.put("/api/suwayomi/sources/11/kind", json={"kind": "anime"}).status_code == 422

    sid = client.post("/api/series", json={"provider": "fake", "provider_id": "7", "monitor": "none"}).json()["id"]
    assert client.get(f"/api/series/{sid}/suwayomi/chapters").json() == {"linked": False, "chapters": []}
    client.patch(f"/api/series/{sid}", json={"suwayomi_manga_id": 5})
    chapters = client.get(f"/api/series/{sid}/suwayomi/chapters").json()["chapters"]
    assert [(c["number"], c["issue_number"], c["duplicate"]) for c in chapters] == [
        (1.0, "1", False), (2.0, "2", False), (2.0, "2", True), (3.0, "3", False), (9.0, None, False)]

    # One chapter by hand, then everything still missing: no duplicates, nothing queued twice.
    assert client.post(f"/api/series/{sid}/suwayomi/download", json={"chapter_ids": [102]}).json() == {"queued": 1}
    assert client.post(f"/api/series/{sid}/suwayomi/download", json={}).json() == {"queued": 2}
    assert FakeSuwayomi.queued == [102, 101, 103]
    assert client.post(f"/api/series/{sid}/suwayomi/download", json={"chapter_ids": [109]}).status_code == 422
    # Interactive search is torrents only.
    assert client.get(f"/api/series/{sid}/releases").json()["local"] == []


def test_removing_a_series_can_keep_recycle_or_delete_its_files(client, db):
    from pathlib import Path

    from corgarr.config import env
    from corgarr.models import Issue, LibraryFile, Series

    _admin(client)

    def series_with_file(name: str):
        detail = client.post("/api/series", json={"provider": "fake", "provider_id": "7"}).json()
        folder = env.library_dir / "comics" / name
        folder.mkdir(parents=True)
        path = folder / "Saga #001.cbz"
        path.write_bytes(b"x")
        (folder / "notes.txt").write_text("mine") if name == "Kept" else None
        db.add(LibraryFile(path=str(path), issue_id=detail["issues"][0]["id"], format="issue", source="import", size=1))
        db.commit()
        return detail["id"], path

    sid, path = series_with_file("Kept")
    assert client.delete(f"/api/series/{sid}", params={"files": "bogus"}).status_code == 422
    assert client.delete(f"/api/series/{sid}").status_code == 200
    assert path.is_file() and db.query(Series).count() == 0 and db.query(LibraryFile).count() == 0

    sid, path = series_with_file("Recycled")
    assert client.delete(f"/api/series/{sid}", params={"files": "recycle"}).status_code == 200
    assert not path.exists() and (env.library_dir / ".recycle" / "Saga #001.cbz").is_file()
    assert not path.parent.exists()  # the emptied series folder goes too

    sid, path = series_with_file("Deleted")
    assert client.delete(f"/api/series/{sid}", params={"files": "delete"}).status_code == 200
    assert not path.exists() and not path.parent.exists()
    # A file CorgArr has no record of is never touched.
    assert (env.library_dir / "comics" / "Kept" / "notes.txt").is_file()


def test_suwayomi_errors_are_readable():
    from corgarr.sources.suwayomi import readable

    raw = ("Exception while fetching data (/fetchSourceManga) : Cloudflare bypass currently disabled java.io.IOException: "
           "Cloudflare bypass currently disabled at keiyoushi.b.v.a(Unknown Source) at keiyoushi.b.v.a(Unknown Source)")
    assert readable(raw).startswith("This source is behind Cloudflare") and "Unknown Source" not in readable(raw)
    other = "Exception while fetching data (/fetchChapters) : HTTP error 404 java.lang.Exception: HTTP error 404 at a.b.c(Unknown Source)"
    assert readable(other) == "HTTP error 404"
    assert readable("Source not found") == "Source not found"

    def chain(*causes):
        return ("Exception while fetching data (/fetchSourceManga) : An exception happened\r\n\r\ncom.a.a.b.g: An exception happened\n"
                "\tat com.a.a.a.n.a(Unknown Source)\n" + "".join(f"Caused by: {c}\n\tat b.c(Unknown Source)\n\t... 5 more\n" for c in causes))

    network = "com.a.a.b.d: Failed to execute GraphQL http network request"
    assert "Nothing answers at 127.0.0.1:1." in readable(chain(
        network, "java.net.ConnectException: Failed to connect to /127.0.0.1:1", "java.net.ConnectException: Connection refused (connect failed)"))
    assert "“no-such-host”" in readable(chain(network, "java.net.UnknownHostException: no-such-host: Name or service not known"))
    assert readable(chain("com.a.a.b.c: Http request failed with status code `405`")) == "Http request failed with status code `405`"
    assert readable(chain()) == "An exception happened"
    login = ("Exception while fetching data (/fetchSourceManga) : Login Failed. Check Address and Credentials\r\n\r\njava.io.IOException: Login Failed. "
             "Check Address and Credentials\n\tat a.b.c(Unknown Source)\n\tat eu.kanade.tachiyomi.network.interceptor.CloudflareInterceptor.intercept(CloudflareInterceptor.kt:44)")
    assert readable(login) == "Login Failed. Check Address and Credentials"


def test_flaresolverr_settings_push_to_suwayomi():
    import httpx

    from corgarr.sources.suwayomi import Suwayomi, SuwayomiError

    sent = {}

    def handler(request: httpx.Request):
        import json as _json
        sent.update(_json.loads(request.content))
        return httpx.Response(200, json={"data": {"setSettings": {"clientMutationId": None}}})

    sw = Suwayomi("http://sw:4567", transport=httpx.MockTransport(handler))
    sw.apply_flaresolverr({"flaresolverr_enabled": "true", "flaresolverr_url": "http://fs:8191", "flaresolverr_timeout": "45"})
    assert sent["variables"] == {"on": True, "url": "http://fs:8191", "t": 45000}  # seconds to milliseconds

    sw.apply_flaresolverr({"flaresolverr_enabled": "false", "flaresolverr_url": "", "flaresolverr_timeout": "x"})
    assert sent["variables"]["on"] is False and sent["variables"]["t"] == 60000  # bad timeout falls back

    import pytest
    with pytest.raises(SuwayomiError, match="address"):
        sw.apply_flaresolverr({"flaresolverr_enabled": "true", "flaresolverr_url": " "})


def test_flaresolverr_ping(monkeypatch):
    import httpx

    from corgarr.api import routes

    def ready(url, timeout):
        return httpx.Response(200, json={"msg": "FlareSolverr is ready!", "version": "3.3.21"},
                              request=httpx.Request("GET", url))

    monkeypatch.setattr(routes.__dict__["_flaresolverr_ping"].__globals__["httpx"] if False else __import__("httpx"), "get", ready)
    assert routes._flaresolverr_ping("http://fs:8191/").startswith("OK, FlareSolverr is ready!")
    assert "v3.3.21" in routes._flaresolverr_ping("http://fs:8191")
    assert routes._flaresolverr_ping("") == "No address set"

    def refuse(url, timeout):
        raise httpx.ConnectError("Connection refused")

    monkeypatch.setattr(__import__("httpx"), "get", refuse)
    msg = routes._flaresolverr_ping("http://fs:8191")
    assert "Cannot reach http://fs:8191" in msg and "same Docker network" in msg


def test_nyaa_is_recognised_however_it_is_pasted(client):
    _admin(client)
    for kind, url, category in (("torznab", "https://nyaa.si/?page=rss&q=x&c=3_0&f=0", "3_0"), ("nyaa", "nyaa.si", "3_1"),
                                ("torznab", "https://nyaa.si", "3_1")):
        made = client.post("/api/indexers", json={"name": "n", "kind": kind, "url": url, "categories": "3_1" if kind == "nyaa" else "7030"}).json()
        assert (made["kind"], made["url"], made["categories"]) == ("nyaa", "https://nyaa.si", category)
    jackett = "http://192.168.1.71:9117/api/v2.0/indexers/nyaasi/results/torznab/"
    assert client.post("/api/indexers", json={"name": "j", "kind": "torznab", "url": jackett}).json()["kind"] == "torznab"


def test_all_volume_contents_in_one_go(client):
    _admin(client)
    sid = client.post("/api/series", json={"provider": "fake", "provider_id": "7", "monitor": "none"}).json()["id"]
    client.post(f"/api/series/{sid}/editions", json={"format": "omnibus", "title": "Vol. 1 (2-in-1)", "number": "1", "version": "2-in-1"})
    got = client.post(f"/api/series/{sid}/editions/contents", json={"last_chapters": [2, 4, 6]}).json()
    number = {i["id"]: i["number"] for i in got["issues"]}
    assert {e["title"]: sorted(number[i] for i in e["issue_ids"]) for e in got["editions"]} == {
        "Saga Vol. 1": ["1", "2", "3"], "Vol. 1": ["1", "2"], "Vol. 2": ["3", "4"], "Vol. 3": ["5", "6"],
        "Vol. 1 (2-in-1)": ["1", "2", "3", "4"]}
    assert client.post(f"/api/series/{sid}/editions/contents", json={"last_chapters": [4, 2]}).status_code == 422


def test_discover_rows_come_in_order_and_genres_are_listed(client, monkeypatch):
    from corgarr.metadata import base
    from corgarr.metadata.anilist import AniList

    def answer(self, query, variables):
        media = [{"id": 1, "title": {"romaji": "Berserk"}, "genres": ["Horror"], "bannerImage": "b.jpg", "averageScore": 93}]
        return {k: {"media": media} for k in ("trending", "popular", "fresh", "top", "Page")}

    monkeypatch.setattr(AniList, "_gql", answer)
    monkeypatch.setattr(base, "_discover_cache", {})
    monkeypatch.setattr(base, "_genre_cache", {})
    _admin(client)
    lists = AniList().discover()
    monkeypatch.setattr(metadata, "discover", lambda settings: (dict(reversed(lists.items())), []))
    body = client.get("/api/discover").json()
    assert [s["title"] for s in body["sections"]] == ["Trending manga", "Popular manga", "New manga", "Top rated manga"]
    item = client.get("/api/discover/genre/Horror").json()["results"][0]
    assert (item["title"], item["banner_url"], item["score"], item["status"]) == ("Berserk", "b.jpg", 93, None)
    assert client.get("/api/discover/genre/Nonsense").status_code == 404
