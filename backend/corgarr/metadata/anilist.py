"""AniList provider for manga. Chapter counts for ongoing series come from MangaUpdates."""
import re
from datetime import date, timedelta

import httpx

from .base import USER_AGENT, EditionData, IssueData, Provider, SeriesData, SeriesResult, check_rest, note_refusal
from .mangadex import volume_ranges
from .mangaupdates import latest_chapter

URL = "https://graphql.anilist.co"
FIELDS = "id title { romaji english } synonyms startDate { year } chapters volumes coverImage { extraLarge large } "\
         "bannerImage genres averageScore description(asHtml: false)"
SEARCH = f"query ($q: String) {{ Page(perPage: 20) {{ media(search: $q, type: MANGA) {{ {FIELDS} }} }} }}"
# Novels are left out: CorgArr files comics and manga only.
LISTED = "type: MANGA, isAdult: false, format_not: NOVEL"
LISTS = (("trending", "Trending manga", "sort: TRENDING_DESC"), ("popular", "Popular manga", "sort: POPULARITY_DESC"),
         ("fresh", "New manga", "sort: POPULARITY_DESC, startDate_greater: $since"), ("top", "Top rated manga", "sort: SCORE_DESC"))
DISCOVER = "query ($since: FuzzyDateInt) { " + " ".join(
    f"{key}: Page(perPage: 24) {{ media({LISTED}, {rule}) {{ {FIELDS} }} }}" for key, _, rule in LISTS) + " }"
GENRE = f"query ($genre: String) {{ Page(perPage: 48) {{ media({LISTED}, genre: $genre, sort: POPULARITY_DESC) {{ {FIELDS} }} }} }}"
ONE = f"query ($id: Int) {{ Media(id: $id, type: MANGA) {{ {FIELDS} staff(perPage: 8) {{ edges {{ role node {{ name {{ full }} }} }} }} }} }}"


class AniList(Provider):
    name, kind = "anilist", "manga"

    def __init__(self):
        self.http = httpx.Client(timeout=30, headers={"User-Agent": USER_AGENT})

    def _gql(self, query: str, variables: dict) -> dict:
        check_rest("anilist", "AniList")
        r = self.http.post(URL, json={"query": query, "variables": variables})
        note_refusal("anilist", "AniList", r)
        r.raise_for_status()
        return r.json()["data"]

    @staticmethod
    def _result(m: dict) -> dict:
        description = re.sub(r"<[^>]+>", "", m.get("description") or "").strip() or None
        return dict(
            provider="anilist", provider_id=str(m["id"]), kind="manga",
            title=m["title"].get("english") or m["title"].get("romaji") or "",
            year=(m.get("startDate") or {}).get("year"),
            cover_url=(m.get("coverImage") or {}).get("extraLarge") or (m.get("coverImage") or {}).get("large"),
            description=description, issue_count=m.get("chapters"),
            banner_url=m.get("bannerImage"), genres=m.get("genres") or [], score=m.get("averageScore"),
        )

    def search(self, query: str) -> list[SeriesResult]:
        return [SeriesResult(**self._result(m)) for m in self._gql(SEARCH, {"q": query})["Page"]["media"]]

    def discover(self) -> dict[str, list[SeriesResult]]:
        """All lists in one request. New means started within the last year."""
        since = date.today() - timedelta(days=365)
        data = self._gql(DISCOVER, {"since": int(since.strftime("%Y%m%d"))})
        return {heading: [SeriesResult(**self._result(m)) for m in data[key]["media"]] for key, heading, _ in LISTS}

    def by_genre(self, genre: str) -> list[SeriesResult]:
        return [SeriesResult(**self._result(m)) for m in self._gql(GENRE, {"genre": genre})["Page"]["media"]]

    def fetch(self, provider_id: str) -> SeriesData:
        m = self._gql(ONE, {"id": int(provider_id)})["Media"]
        base = self._result(m)
        chapters = m.get("chapters")
        if not chapters:
            # AniList has no chapter count until a series ends.
            for title in (m["title"].get("english"), m["title"].get("romaji")):
                if title and (chapters := latest_chapter(title)):
                    break
        issues = [IssueData(str(n)) for n in range(1, (chapters or 0) + 1)]
        # MangaDex says which chapters a volume holds, where it knows; the rest is set in the UI.
        ranges = volume_ranges(m["title"].get("romaji") or base["title"], provider_id)
        count = max(m.get("volumes") or 0, max(ranges, default=0))
        editions = [EditionData("volume", f"Vol. {n}", str(n),
                                [str(c) for c in range(ranges[n][0], ranges[n][1] + 1)] if n in ranges else [])
                    for n in range(1, count + 1)]
        base["issue_count"] = len(issues)
        names = [m["title"].get("romaji"), m["title"].get("english"), *(n for n in m.get("synonyms") or [] if n.isascii())]
        # Release names use plain Latin letters. Very short synonyms ("OP") would match other things.
        aliases = [n for n in dict.fromkeys(names) if n and n != base["title"] and len(re.findall(r"[A-Za-z]", n)) >= 4]
        staff = (m.get("staff") or {}).get("edges") or []
        makers = [e["node"]["name"]["full"] for e in staff if re.search(r"story|art|original", e["role"], re.I)
                  and not re.search(r"assist|translat|letter", e["role"], re.I)]
        return SeriesData(**base, issues=issues, editions=editions, aliases=aliases, authors=", ".join(dict.fromkeys(makers)) or None)
