"""MangaDex: which chapters each manga volume holds. AniList only gives the number of volumes."""
import httpx

from .base import USER_AGENT

BASE = "https://api.mangadex.org"


def _run(chapters: list[int]) -> tuple[int, int] | None:
    """The longest run of chapters. One missing chapter does not break a run; a stray number is dropped."""
    best: list[int] = []
    current: list[int] = []
    for n in sorted(set(chapters)):
        if current and n - current[-1] > 2:
            current = []
        current.append(n)
        if len(current) > len(best):
            best = list(current)
    return (best[0], best[-1]) if best else None


def consistent(volumes: dict[int, list[int]]) -> dict[int, tuple[int, int]]:
    """Keep the volumes that can be trusted.

    Uploads are tagged by hand: volumes can be half there, hold strays, or mix two numberings.
    A volume counts when it overlaps no other and joins up with the volume before or after it.
    """
    runs = {v: r for v, r in ((v, _run(c)) for v, c in volumes.items()) if r}

    def overlaps(v: int) -> bool:
        a, b = runs[v]
        return any(w != v and (a <= d and c <= b or (w < v) != (c < a)) for w, (c, d) in runs.items())

    clean = {v: r for v, r in runs.items() if not overlaps(v)}

    def joined(v: int) -> bool:
        a, b = clean[v]
        before, after = clean.get(v - 1), clean.get(v + 1)
        return (v == 1 and a <= 1) or bool(before and a == before[1] + 1) or bool(after and after[0] == b + 1)

    return {v: r for v, r in clean.items() if joined(v)}


def volume_ranges(title: str, anilist_id: str) -> dict[int, tuple[int, int]]:
    """{volume: (first chapter, last chapter)} for an AniList manga; empty when MangaDex cannot say."""
    try:
        with httpx.Client(base_url=BASE, timeout=20, headers={"User-Agent": USER_AGENT}) as http:
            found = http.get("/manga", params={"title": title, "limit": 20})
            found.raise_for_status()
            hit = next((m for m in found.json()["data"]
                        if str((m["attributes"].get("links") or {}).get("al")) == str(anilist_id)), None)
            if not hit:
                return {}
            answer = http.get(f"/manga/{hit['id']}/aggregate")
            answer.raise_for_status()
            listed = answer.json().get("volumes") or {}
    except (httpx.HTTPError, KeyError, ValueError):
        return {}
    volumes: dict[int, list[int]] = {}
    for name, volume in (listed.items() if isinstance(listed, dict) else []):
        chapters = volume.get("chapters") or {}
        rows = chapters.values() if isinstance(chapters, dict) else chapters
        if name.isdigit():
            volumes[int(name)] = [int(c["chapter"]) for c in rows if str(c.get("chapter")).isdigit()]
    return consistent(volumes)
