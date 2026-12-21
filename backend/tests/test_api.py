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
    monkeypatch.setattr(tasks, "library_changed", lambda: None)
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
