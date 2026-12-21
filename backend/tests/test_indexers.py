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
