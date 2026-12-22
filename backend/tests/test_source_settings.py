"""Settings of the Suwayomi sources themselves."""
import json

import httpx
import pytest

from corgarr.api import routes
from corgarr.config import MASK
from corgarr.models import Series
from corgarr.sources import source_settings, suwayomi
from corgarr.sources.suwayomi import Suwayomi
from test_api import _admin, client  # noqa: F401


def _pref(kind, key, value, **more):
    field = source_settings.TYPES[kind][1]
    return {"__typename": kind, "key": key, "title": key, "summary": "", "visible": True, "enabled": True, field: value} | more


class Server:
    """Suwayomi as far as settings go. A login mode brings up a password above the other settings."""

    def __init__(self):
        self.values = {"Address": "http://old", "Mode": "none", "Password": "hunter22", "Languages": ["en"], "Covers": True,
                       "Headers": "", "Fixed": "x", "Quality": False}
        self.sent, self.stubborn = [], None

    def prefs(self):
        v = self.values
        login = [_pref("EditTextPreference", "Password", v["Password"], summary=f"Now: {v['Password']}", dialogMessage="For your account")]
        return [
            _pref("EditTextPreference", "Address", v["Address"], summary=v["Address"], dialogMessage="Such as http://host/%s"),
            _pref("ListPreference", "Mode", v["Mode"], summary="Chosen: %s", entries=["None", "Simple"], entryValues=["none", "simple"]),
            *(login if v["Mode"] == "simple" else []),
            _pref("MultiSelectListPreference", "Languages", v["Languages"], dialogMessage=None, entries=["English", "German"], entryValues=["en", "de"]),
            _pref("SwitchPreference", "Covers", v["Covers"], summary=None),
            _pref("CheckBoxPreference", "Quality", v["Quality"]),
            _pref("EditTextPreference", "Headers", v["Headers"], dialogMessage="One per line"),
            _pref("EditTextPreference", "Fixed", v["Fixed"], dialogMessage=None, enabled=False),
            _pref("EditTextPreference", "Hidden", "", dialogMessage=None, visible=False),
            _pref("SwitchPreference", None, False, title="Read the manual"),
        ]

    def __call__(self, request):
        body = json.loads(request.content)
        query, v = body["query"], body["variables"]
        source = lambda: {"id": v["s"], "displayName": "Komga (EN)", "preferences": self.prefs()}  # noqa: E731
        if "POPULAR" in query:
            return httpx.Response(200, json={"errors": [{"message": "Exception while fetching data (/fetchSourceManga) : HTTP error 401"}]}
                                  if self.values["Address"] == "http://old" else {"data": {"fetchSourceManga": {"mangas": [{"id": 1}, {"id": 2}]}}})
        if "updateSourcePreference" in query:
            pref = self.prefs()[v["p"]]
            field, gql_type = source_settings.TYPES[pref["__typename"]][2:]
            assert f"{field}: $v" in query and f"$v: {gql_type}!" in query
            self.sent.append((pref["key"], v["v"]))
            if pref["key"] != self.stubborn:
                self.values[pref["key"]] = v["v"]
            return httpx.Response(200, json={"data": {"updateSourcePreference": {"source": source()}}})
        return httpx.Response(200, json={"data": {"source": source()}})


@pytest.fixture
def server(monkeypatch):
    server = Server()
    monkeypatch.setattr(routes, "_sw", lambda db: Suwayomi("http://sw:4567", transport=httpx.MockTransport(server)))
    return server


URL = "/api/suwayomi/sources/77/settings"


def _by_key(answer):
    return {s["key"]: s for s in answer["settings"]}


def test_settings_are_shown_in_plain_terms(client, server):
    _admin(client)
    out = client.get(URL).json()
    s = _by_key(out)
    assert out["name"] == "Komga (EN)" and "Hidden" not in s and "Password" not in s
    assert (s["Address"]["kind"], s["Address"]["value"], s["Address"]["help"]) == ("text", "http://old", "Such as http://host/%s")
    assert s["Mode"]["help"] == "Chosen: None" and s["Mode"]["options"][1] == {"value": "simple", "label": "Simple"}
    assert (s["Languages"]["kind"], s["Languages"]["value"], s["Covers"]["kind"], s["Quality"]["value"]) == ("choices", ["en"], "toggle", False)
    assert s["Headers"]["lines"] is True and s["Address"]["lines"] is False and s["Fixed"]["enabled"] is False
    assert s[None]["kind"] == "note"


def test_every_kind_is_saved_although_places_move(client, server):
    _admin(client)
    # The new mode puts the password third, so everything below it moves one place down.
    out = client.put(URL, json={"values": {"Quality": True, "Covers": False, "Languages": ["de", "en"], "Mode": "simple", "Address": "http://new"}}).json()
    assert server.sent == [("Address", "http://new"), ("Mode", "simple"), ("Languages", ["de", "en"]), ("Covers", False), ("Quality", True)]
    assert out["refused"] == [] and _by_key(out)["Quality"]["value"] is True
    assert client.put(URL, json={"values": {"Languages": ["en", "de"], "Address": "http://new"}}).json()["changed"] is False  # as it was
    assert client.put(URL, json={"values": {"Languages": [], "Address": ""}}).json()["changed"] is True  # both can be emptied
    assert server.values["Languages"] == [] and server.values["Address"] == ""


def test_a_password_never_comes_back(client, server):
    _admin(client)
    server.values["Mode"] = "simple"
    answer = client.get(URL)
    s = _by_key(answer.json())["Password"]
    assert "hunter22" not in answer.text and s["value"] == MASK and s["secret"] and s["help"] == "For your account"
    server.values["Password"] = "hunter22 "  # pasted with a space at its end
    assert "hunter22" not in client.get(URL).text
    server.values["Password"] = "hunter22"
    client.put(URL, json={"values": {"Password": MASK, "Covers": False}})
    assert server.values["Password"] == "hunter22" and server.values["Covers"] is False
    assert "s3cret" not in client.put(URL, json={"values": {"Password": "s3cret"}}).text and server.values["Password"] == "s3cret"


def test_secrets_are_known_by_name_and_keep_their_length():
    def shown(key, **more):
        return source_settings._shown(_pref("EditTextPreference", key, "abc123", dialogMessage=None, **more))

    assert shown("Address", title="OPDS url")["value"] == shown("X", title="API key")["value"] == shown("auth_token")["value"] == MASK
    assert shown("Address", title="Address")["value"] == "abc123" and [shown("Password", summary=c * 6)["help"] for c in "*•●"] == [""] * 3


@pytest.mark.parametrize("values", [{"Mode": "other"}, {"Languages": ["fr"]}, {"Covers": "true"}, {"Address": True}, {"Nothing": "x"}, {"Languages": "en"}])
def test_a_wrong_value_changes_nothing(client, server, values):
    _admin(client)
    assert client.put(URL, json={"values": {"Address": "http://new"} | values}).status_code == 422
    assert server.sent == []


def test_what_a_source_does_not_take_is_told(client, server):
    _admin(client)
    server.stubborn = "Address"
    out = client.put(URL, json={"values": {"Address": "nonsense", "Fixed": "y", "Covers": False}}).json()
    assert out["refused"] == ["Address", "Fixed"] and server.values["Covers"] is False


def test_a_source_that_was_set_up_is_searched_again(client, server, db):
    _admin(client)
    from corgarr.models import naive_now
    for n, state in enumerate(("none", "wanted", "off", "unsure")):
        db.add(Series(kind="manga", title=state, provider="t", provider_id=str(n), link_state=state, link_checked=naive_now()))
    db.commit()
    suwayomi._chapters[5] = (9e9, [])
    client.put(URL, json={"values": {"Address": "http://old"}})
    assert 5 in suwayomi._chapters  # nothing was changed
    client.put(URL, json={"values": {"Address": "http://new"}})
    db.expire_all()
    assert {s.title for s in db.query(Series) if s.link_checked is None} == {"none", "wanted"} and not suwayomi._chapters


def test_a_source_can_be_tried(client, server):
    _admin(client)
    r = client.post("/api/suwayomi/sources/77/test")
    assert r.status_code == 502 and r.json()["detail"] == "HTTP error 401"
    client.put(URL, json={"values": {"Address": "http://new"}})
    assert client.post("/api/suwayomi/sources/77/test").json() == {"titles": 2}


def test_a_suwayomi_that_is_still_starting_is_told(client, monkeypatch):
    def refuse(request):
        raise httpx.ConnectError("[Errno 111] Connection refused")

    _admin(client)
    monkeypatch.setattr(routes, "_sw", lambda db: Suwayomi("http://sw:4567", transport=httpx.MockTransport(refuse)))
    r = client.get(URL)
    assert r.status_code == 502 and r.json()["detail"].startswith("Suwayomi does not answer")


def test_only_admins_see_them(client, server):
    _admin(client)
    client.post("/api/users", json={"username": "reader", "password": "password2", "role": "user"})
    client.cookies.clear()
    client.post("/api/auth/login", json={"username": "reader", "password": "password2"})
    assert [client.get(URL).status_code, client.put(URL, json={"values": {}}).status_code,
            client.post("/api/suwayomi/sources/77/test").status_code] == [403] * 3
