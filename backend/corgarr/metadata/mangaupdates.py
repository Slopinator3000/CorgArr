"""MangaUpdates: used for the latest chapter number of ongoing manga."""
import httpx

from ..parsing.filename import normalize
from .base import USER_AGENT

BASE = "https://api.mangaupdates.com/v1"


def latest_chapter(title: str) -> int | None:
    try:
        with httpx.Client(timeout=30, headers={"User-Agent": USER_AGENT}) as http:
            r = http.post(f"{BASE}/series/search", json={"search": title, "perpage": 10})
            r.raise_for_status()
            records = [x["record"] for x in r.json().get("results", [])]
            want = normalize(title)
            hit = next((x for x in records if normalize(x.get("title", "")) == want), records[0] if records else None)
            if not hit:
                return None
            detail = http.get(f"{BASE}/series/{hit['series_id']}")
            detail.raise_for_status()
            value = detail.json().get("latest_chapter")
            return int(value) if value else None
    except (httpx.HTTPError, KeyError, ValueError):
        return None
