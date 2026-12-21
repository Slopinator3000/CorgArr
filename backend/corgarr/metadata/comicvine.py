import re

import httpx

from .base import USER_AGENT, IssueData, Provider, SeriesData, SeriesResult

BASE = "https://comicvine.gamespot.com/api"


def _strip_html(text: str | None) -> str | None:
    return re.sub(r"<[^>]+>", "", text).strip() if text else None


class ComicVine(Provider):
    name, kind = "comicvine", "comic"

    def __init__(self, api_key: str):
        self.http = httpx.Client(timeout=30, headers={"User-Agent": USER_AGENT})
        self.key = api_key

    def _get(self, path: str, **params) -> dict:
        r = self.http.get(f"{BASE}/{path}/", params={"api_key": self.key, "format": "json", **params})
        r.raise_for_status()
        body = r.json()
        if body.get("status_code") != 1:
            raise RuntimeError(f"ComicVine: {body.get('error')}")
        return body

    @staticmethod
    def _result(v: dict) -> dict:
        year = v.get("start_year")
        return dict(
            provider="comicvine",
            provider_id=str(v["id"]),
            kind="comic",
            title=v.get("name") or "",
            year=int(year) if year and str(year).isdigit() else None,
            publisher=(v.get("publisher") or {}).get("name"),
            cover_url=(v.get("image") or {}).get("medium_url"),
            description=v.get("deck") or _strip_html(v.get("description")),
            issue_count=v.get("count_of_issues"),
        )

    def search(self, query: str) -> list[SeriesResult]:
        body = self._get("search", resources="volume", query=query, limit=50)
        return [SeriesResult(**self._result(v)) for v in body["results"]]

    def discover(self) -> dict[str, list[SeriesResult]]:
        """Series with an issue on sale in the last two weeks. ComicVine has no trending list."""
        from datetime import date, timedelta

        today = date.today()
        body = self._get(
            "issues", filter=f"store_date:{today - timedelta(days=14)}|{today}", sort="store_date:desc",
            limit=100, field_list="volume,image,store_date",
        )
        seen, out = set(), []
        for issue in body["results"]:
            volume = issue.get("volume") or {}
            if not volume.get("id") or volume["id"] in seen:
                continue
            seen.add(volume["id"])
            out.append(SeriesResult(
                provider="comicvine", provider_id=str(volume["id"]), kind="comic", title=volume.get("name") or "",
                cover_url=(issue.get("image") or {}).get("medium_url"),
            ))
        return {"New comics this fortnight": out[:24]}

    def fetch(self, provider_id: str) -> SeriesData:
        volume = self._get(f"volume/4050-{provider_id}")["results"]
        issues, offset = [], 0
        while True:
            body = self._get(
                "issues", filter=f"volume:{provider_id}", limit=100, offset=offset,
                field_list="issue_number,name,cover_date,store_date",
            )
            for i in body["results"]:
                if i.get("issue_number"):
                    issues.append(IssueData(str(i["issue_number"]), i.get("name"), i.get("store_date") or i.get("cover_date")))
            offset += 100
            if offset >= body.get("number_of_total_results", 0):
                break
        return SeriesData(**self._result(volume), issues=issues)
