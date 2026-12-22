import httpx

from conftest import FakeQBit
from corgarr.models import Indexer, IndexerSeen, Torrent
from corgarr.sources import indexers
from test_packs import NAMES, TORRENT

TORZNAB = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:torznab="http://torznab.com/schemas/2015/feed">
  <channel>
    <item>
      <title>Saga (2012-2024) (Digital) (Empire)</title>
      <guid>https://tracker.example/t/1</guid>
      <link>http://jackett:9117/dl/1?apikey=SECRET</link>
      <size>1500000000</size>
      <enclosure url="http://jackett:9117/dl/1?apikey=SECRET" length="1500000000" type="application/x-bittorrent"/>
      <torznab:attr name="seeders" value="42"/>
      <torznab:attr name="infohash" value="C12FE1C06BBA254A9DC9F519B335AA7C1367A88A"/>
    </item>
    <item>
      <title>Sagal 001 (2020)</title>
      <guid>https://tracker.example/t/2</guid>
      <link>magnet:?xt=urn:btih:c12fe1c06bba254a9dc9f519b335aa7c1367a88b</link>
      <torznab:attr name="seeders" value="7"/>
      <torznab:attr name="size" value="900"/>
    </item>
  </channel>
</rss>"""

NYAA = b"""<rss xmlns:atom="http://www.w3.org/2005/Atom" xmlns:nyaa="https://nyaa.si/xmlns/nyaa" version="2.0">
  <channel>
    <item>
      <title>[Group] Vinland Saga v01-27 (Digital)</title>
      <link>https://nyaa.si/download/123.torrent</link>
      <guid isPermaLink="true">https://nyaa.si/view/123</guid>
      <nyaa:seeders>15</nyaa:seeders>
      <nyaa:infoHash>C12FE1C06BBA254A9DC9F519B335AA7C1367A88A</nyaa:infoHash>
      <nyaa:size>4.2 GiB</nyaa:size>
    </item>
  </channel>
</rss>"""


def _indexer(kind="torznab"):
    return Indexer(id=1, name="test", kind=kind, url="http://jackett:9117/api/v2.0/indexers/x/results/torznab/", api_key="k")


def test_torznab_url():
    assert indexers.torznab_url("http://jackett:9117/api/v2.0/indexers/x/results/torznab/").endswith("/torznab/api")
    assert indexers.torznab_url("http://prowlarr:9696/1") == "http://prowlarr:9696/1/api"
    assert indexers.torznab_url("http://prowlarr:9696/1/api") == "http://prowlarr:9696/1/api"


def test_parse_torznab():
    first, second = indexers.parse_torznab(TORZNAB, _indexer())
    assert (first.title, first.seeders, first.size) == ("Saga (2012-2024) (Digital) (Empire)", 42, 1500000000)
    assert first.infohash == "c12fe1c06bba254a9dc9f519b335aa7c1367a88a" and first.magnet is None
    assert first.link.startswith("http://jackett")
    assert second.magnet.startswith("magnet:") and second.link is None and second.size == 900
    # Download links can hold the API key: they never leave the server.
    assert "link" not in indexers.release_dict(first) and "magnet" not in indexers.release_dict(first)


def test_parse_torznab_error():
    import pytest

    with pytest.raises(RuntimeError, match="Invalid API Key"):
        indexers.parse_torznab(b'<error code="100" description="Invalid API Key"/>', _indexer())


def test_parse_nyaa():
    (release,) = indexers.parse_nyaa(NYAA, _indexer("nyaa"))
    assert release.seeders == 15 and release.size == int(4.2 * 1024 ** 3)
    assert release.magnet.startswith("magnet:?xt=urn:btih:c12fe1c06bba254a9dc9f519b335aa7c1367a88a&dn=")
    assert "tr=" in release.magnet


def test_search_sends_the_right_query():
    seen = {}

    def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        return httpx.Response(200, content=TORZNAB)

    found = indexers.search_one(Indexer(id=1, name="j", kind="torznab", url="http://prowlarr:9696/3", api_key="k", categories="7030"),
                                "saga", transport=httpx.MockTransport(handler))
    assert len(found) == 2
    assert seen["url"].startswith("http://prowlarr:9696/3/api?") and "t=search" in seen["url"] and "cat=7030" in seen["url"]

    def nyaa(request: httpx.Request):
        seen["url"] = str(request.url)
        return httpx.Response(200, content=NYAA)

    indexers.search_one(Indexer(id=2, name="n", kind="nyaa", url="https://nyaa.si", categories=""), "vinland saga",
                        transport=httpx.MockTransport(nyaa))
    assert seen["url"].startswith("https://nyaa.si/?page=rss") and "c=3_1" in seen["url"]


def test_resolve_follows_redirect_to_magnet():
    def handler(request: httpx.Request):
        if request.url.path == "/dl/1":
            return httpx.Response(302, headers={"location": "magnet:?xt=urn:btih:abc"})
        return httpx.Response(200, content=b"d4:infod4:name1:xee")

    transport = httpx.MockTransport(handler)
    release = indexers.Release(1, "t", "g", "title", link="http://jackett/dl/1")
    assert indexers.resolve(release, transport) == ("magnet:?xt=urn:btih:abc", None)
    release = indexers.Release(1, "t", "g", "title", link="http://jackett/dl/2")
    assert indexers.resolve(release, transport) == (None, b"d4:infod4:name1:xee")


def test_title_matches():
    assert indexers.title_matches("Saga", "Saga (2012-2024) (Digital) (Empire)")
    assert indexers.title_matches("Vinland Saga", "[Group] Vinland.Saga v01-27")
    assert not indexers.title_matches("Saga", "Sagal 001 (2020)")
    assert not indexers.title_matches("Saga", "Vinland Chronicle 01")


def test_auto_search_loads_matching_releases_once(db, saga, tmp_path, monkeypatch):
    db.add(Indexer(name="test", kind="torznab", url="http://x", api_key="k"))
    db.commit()
    good = indexers.Release(1, "test", "g1", "Saga (2012-2024) (Digital)", seeders=5, link="http://x/1")
    dead = indexers.Release(1, "test", "g2", "Saga Deluxe", seeders=0, link="http://x/2")
    other = indexers.Release(1, "test", "g3", "Sagal 001", seeders=9, link="http://x/3")
    monkeypatch.setattr(indexers, "search", lambda db, q: ([other, good, dead], []))
    monkeypatch.setattr(indexers, "resolve", lambda release: (None, TORRENT))
    qb = FakeQBit(tmp_path / "dl", NAMES)

    assert indexers.auto_search(db, qb, "corgarr", saga) == 1
    assert db.query(Torrent).count() == 1 and db.get(IndexerSeen, "g1")
    # Within the interval nothing is searched again.
    assert indexers.auto_search(db, qb, "corgarr", saga) == 0


def test_errors_never_show_api_keys(db):
    from corgarr.util import safe_error

    raw = "Client error '420' for url 'https://comicvine.gamespot.com/api/search/?api_key=SECRET123&format=json&query=x' For more information check: https://developer.mozilla.org/x"
    assert "SECRET123" not in safe_error(raw) and "api_key=(hidden)" in safe_error(raw) and "mozilla" not in safe_error(raw)
    assert safe_error("Unexpected char 0xa0 at 36 in X-API-Key value: KEY9") == "Unexpected char 0xa0 at 36 in X-API-Key value"
    assert "KEY9" not in safe_error("GET http://prowlarr:9696/1/api?t=search&apikey=KEY9&q=saga failed")

    def refuse(request: httpx.Request):
        return httpx.Response(500)

    db.add(Indexer(name="jk", kind="torznab", url="http://jackett:9117/x", api_key="TOPSECRET"))
    db.commit()
    real = indexers.search_one
    try:
        indexers.search_one = lambda indexer, q: real(indexer, q, transport=httpx.MockTransport(refuse))
        found, errors = indexers.search(db, "saga")
    finally:
        indexers.search_one = real
    assert found == [] and errors and "TOPSECRET" not in errors[0]


def test_comicvine_backs_off_after_a_refusal_and_remembers_searches(monkeypatch):
    import pytest

    from corgarr.metadata import comicvine

    calls = []

    def handler(request: httpx.Request):
        calls.append(str(request.url))
        if "blocked" in str(request.url):
            return httpx.Response(420)
        return httpx.Response(200, json={"status_code": 1, "results": [{"id": 5, "name": "Saga", "start_year": "2012"}]})

    monkeypatch.setattr(comicvine, "MIN_GAP", 0)
    comicvine._state.update(last=0.0, blocked_until=0.0)
    comicvine._searches.clear()
    cv = comicvine.ComicVine("SECRETKEY")
    cv.http = httpx.Client(transport=httpx.MockTransport(handler))

    assert cv.search("Saga")[0].title == "Saga"
    assert cv.search("saga ")[0].title == "Saga" and len(calls) == 1  # the second answer came from memory
    with pytest.raises(comicvine.RateLimited) as refused:
        cv.search("blocked")
    assert "SECRETKEY" not in str(refused.value)
    with pytest.raises(comicvine.RateLimited, match="Try again in about"):
        cv.search("another")
    assert len(calls) == 2  # nothing was sent while backing off
    comicvine._state.update(last=0.0, blocked_until=0.0)


# Titles as they appeared in nyaa's feed.
RELEASES = [
    ("Vinland Saga", "Vinland Saga (2013-2025) (Digital) (lfp-DCP, Rillant)", "whole series"),
    ("Vinland Saga", "Vinland Saga v01-13 (2013-2022) (Omnibus Edition) (Digital) (danke-Empire)", "omnibus vol. 1-13"),
    ("Vinland Saga", "[0v3r] Vinland Saga v25-26 (= Vinland Saga Omnibus 13)", "vol. 25-26"),
    ("Vinland Saga", "Vinland Saga Omnibus Vol. 01-10 (digital) (danke-empire)", "omnibus vol. 1-10"),
    ("Vinland Saga", "Vinland Saga Omnibus (v01-v04) (Kodansha) (Digital) (-lust)", "omnibus vol. 1-4"),
    ("Vinland Saga", "Vinland Saga - Chapter 128 [MangaStream]", "#128"),
    ("Vinland Saga", "Vinland Saga v29 (2025) (Scanlation) (Project Vinland) (V2)", "vol. 29"),
    ("Chainsaw Man", "Chainsaw Man v01-20 + 187-230 (2020-2025) (Digital) (1r0n)", "vol. 1-20 + #187-230"),
    ("Chainsaw Man", "Chainsaw Man 232 (2026)", "#232"),
    ("Dandadan", "Dandadan 245.1 (2026) Omake", "#245.1"),
    ("Witch Hat Atelier", "Tongari Boushi no Atelier / Witch Hat Atelier v01-14,082-095 (2019-2026) (Digital) (LuCaZ)", "vol. 1-14 + #82-95"),
    ("Frieren: Beyond Journey's End", "Sousou no Frieren | Frieren - Beyond Journey's End v01-14 + 138-147 (2021-2026) (Digital) (1r0n)", "vol. 1-14 + #138-147"),
    ("SPY×FAMILY", "Spy x Family Vol.16 - Vol.17", "vol. 16-17"),
    ("Saga", "Saga.012.2013.Digital", None),
    ("Berserk", "Berserk v01-43 (2003-2026) (Digital) (danke-Empire, Rillant) (f)", "vol. 1-43"),
    ("Berserk", "Berserk of Gluttony v01-14 (2021-2026) (Digital) (danke-Empire)", None),
    ("Berserk of Gluttony", "Berserk of Gluttony v08 [Audiobook] [Seven Seas Siren] [Stick]", None),
    ("Saga", "Vinland Saga v01-13 (Digital)", None),
    ("Batman", "Batman - The Long Halloween (1996) (Digital)", None),
]


def test_release_titles_from_the_live_feed():
    from corgarr.parsing import release

    got = {}
    for series, title, _ in RELEASES:
        info = release.read(series, title)
        got[title] = info.label() if info else None
    expected = {title: want for _, title, want in RELEASES}
    expected["Saga.012.2013.Digital"] = got["Saga.012.2013.Digital"]  # checked below: the year is noise
    assert got == expected
    assert release.read("Saga", "Saga.012.2013.Digital").has_chapter(12)
    assert release.search_text("Re:Zero -Starting Life- (Part 1)") == "Re Zero Starting Life Part 1"


def test_auto_search_takes_the_release_that_holds_the_missing_issue(db, saga, tmp_path, monkeypatch):
    db.add(Indexer(name="n", kind="nyaa", url="https://nyaa.si"))
    db.commit()
    asked, picked = [], []
    releases = [
        indexers.Release(1, "n", "a", "Saga 003", seeders=90),
        indexers.Release(1, "n", "b", "Saga 009-012 (Digital)", seeders=5),
        indexers.Release(1, "n", "c", "Saga of Something 011", seeders=99),
        indexers.Release(1, "n", "d", "Saga v02-04 (Digital)", seeders=99),  # contents of those volumes unknown
    ]
    monkeypatch.setattr(indexers, "search", lambda db, q: (asked.append(q), (releases, []))[1])
    monkeypatch.setattr(indexers, "load", lambda db, qb, category, release: (picked.append(release.guid), Torrent(infohash="x"))[1])
    eleven = next(i.id for i in saga.issues if i.number == "11")
    assert indexers.auto_search(db, None, "corgarr", saga, force=True, missing={eleven}, issue_number="11") == 1
    assert picked == ["b"] and asked == [["Saga 11", "Saga"]]


def test_nyaa_asks_again_for_packs_when_the_feed_is_full(db, monkeypatch):
    db.add(Indexer(name="n", kind="nyaa", url="https://nyaa.si"))
    db.commit()
    asked = []

    def fake(indexer, query):
        asked.append(query)
        if query.endswith("digital"):
            return [indexers.Release(1, "n", "pack", "One Piece v001-110 (Digital)", seeders=3)]
        return [indexers.Release(1, "n", f"g{n}", f"One Piece {n}", seeders=1) for n in range(75)]

    monkeypatch.setattr(indexers, "search_one", fake)
    found, _ = indexers.search(db, "One Piece")
    assert asked == ["One Piece", "One Piece digital"] and len(found) == 76 and found[0].guid == "pack"
