import re
import threading
import time

import httpx

from .base import USER_AGENT, IssueData, Provider, RateLimited, SeriesData, SeriesResult

BASE = "https://comicvine.gamespot.com/api"


def _strip_html(text: str | None) -> str | None:
    return re.sub(r"<[^>]+>", "", text).strip() if text else None


# ComicVine allows about 200 requests an hour per kind of request and blocks keys that
# send them in bursts. Requests are spaced out, searches are remembered, and after a
# refusal nothing more is sent for a while. Shared by every ComicVine object in the process.
MIN_GAP = 1.2  # seconds between requests
BACK_OFF = 15 * 60  # seconds to stay quiet after a refusal
SEARCH_TTL = 6 * 3600
_lock = threading.Lock()
_state = {"last": 0.0, "blocked_until": 0.0}
_searches: dict[str, tuple[float, list]] = {}


class ComicVine(Provider):
    name, kind = "comicvine", "comic"

    def __init__(self, api_key: str):
        self.http = httpx.Client(timeout=30, headers={"User-Agent": USER_AGENT})
        self.key = api_key

    def _get(self, path: str, **params) -> dict:
        with _lock:
            wait = _state["blocked_until"] - time.time()
            if wait > 0:
                raise RateLimited(f"ComicVine is rate limiting this API key. Try again in about {int(wait // 60) + 1} minute(s).")
            gap = MIN_GAP - (time.time() - _state["last"])
            if gap > 0:
                time.sleep(gap)
            try:
                r = self.http.get(f"{BASE}/{path}/", params={"api_key": self.key, "format": "json", **params})
            except httpx.HTTPError as exc:  # never let the request address, which holds the key, into a message
                raise RuntimeError(f"ComicVine could not be reached ({type(exc).__name__})") from None
            finally:
                _state["last"] = time.time()
            if r.status_code in (420, 429):
                _state["blocked_until"] = time.time() + BACK_OFF
                raise RateLimited("ComicVine is rate limiting this API key (about 200 requests an hour are allowed). "
                                  "CorgArr will wait 15 minutes before asking again.")
        if r.status_code == 401:
            raise RuntimeError("ComicVine refused the API key. Check it in Settings, Metadata.")
        if r.status_code >= 400:
            raise RuntimeError(f"ComicVine answered with an error ({r.status_code})")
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
        key = query.strip().lower()
        cached = _searches.get(key)
        if cached and time.time() - cached[0] < SEARCH_TTL:
            return cached[1]
        body = self._get("search", resources="volume", query=query, limit=50)
        results = [SeriesResult(**self._result(v)) for v in body["results"]]
        _searches[key] = (time.time(), results)
        return results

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

    def counts(self, provider_ids: list[str]) -> dict[str, int]:
        """Issue counts, a hundred series to a request."""
        out: dict[str, int] = {}
        for start in range(0, len(provider_ids), 100):
            body = self._get("volumes", filter="id:" + "|".join(provider_ids[start:start + 100]), limit=100,
                             field_list="id,count_of_issues")
            out.update({str(v["id"]): v.get("count_of_issues") for v in body["results"]})
        return out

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
        # Those with the most issues first. A run of decades credits thousands; a source names a few.
        people = sorted(volume.get("people") or volume.get("person_credits") or [], key=lambda p: -int(p.get("count") or 0))
        makers = [p["name"] for p in people[:100] if p.get("name")]
        return SeriesData(**self._result(volume), issues=issues, authors=", ".join(makers) or None)
