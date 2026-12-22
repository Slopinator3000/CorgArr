"""Metron (metron.cloud) provider for comics. Needs a free account; the API uses basic auth."""
import httpx

from .base import USER_AGENT, IssueData, Provider, SeriesData, SeriesResult, check_rest, note_refusal

BASE = "https://metron.cloud/api"


class Metron(Provider):
    name, kind = "metron", "comic"

    def __init__(self, username: str, password: str):
        self.http = httpx.Client(timeout=30, auth=(username, password), headers={"User-Agent": USER_AGENT})

    def _get(self, url: str, **params) -> dict:
        check_rest("metron", "Metron")
        r = self.http.get(url, params=params or None)
        note_refusal("metron", "Metron", r)
        r.raise_for_status()
        return r.json()

    def search(self, query: str) -> list[SeriesResult]:
        body = self._get(f"{BASE}/series/", name=query)
        return [
            SeriesResult(
                provider="metron", provider_id=str(s["id"]), kind="comic",
                title=s.get("series") or s.get("name") or "", year=s.get("year_began"),
                issue_count=s.get("issue_count"),
            )
            for s in body.get("results", [])
        ]

    def fetch(self, provider_id: str) -> SeriesData:
        s = self._get(f"{BASE}/series/{provider_id}/")
        issues = []
        url, params = f"{BASE}/issue/", {"series_id": provider_id}
        while url:
            body = self._get(url, **params)
            for i in body.get("results", []):
                issues.append(IssueData(str(i["number"]), None, i.get("store_date") or i.get("cover_date")))
            url, params = body.get("next"), {}
        return SeriesData(
            provider="metron", provider_id=str(s["id"]), kind="comic", title=s.get("name") or "",
            year=s.get("year_began"), publisher=(s.get("publisher") or {}).get("name"),
            description=s.get("desc"), issue_count=len(issues), issues=issues,
        )
