"""Suwayomi-Server source. Talks to the headless server over its GraphQL API."""
import logging
import re
import time
from pathlib import Path

import httpx
from sqlalchemy.orm import Session

from ..decision.engine import Candidate
from ..importer.pipeline import LibraryOffline
from ..models import Grab, Series, log, naive_now
from . import blocklist
from .torrent_packs import after_gap, drop_stalled, fail, stalled

logger = logging.getLogger("corgarr.suwayomi")


# "currentValue" and "default" have another type in each of these, so they need names of their own.
_SOURCE = """id displayName preferences { __typename
 ... on SwitchPreference { key title summary visible enabled on: currentValue }
 ... on CheckBoxPreference { key title summary visible enabled on: currentValue }
 ... on EditTextPreference { key title summary visible enabled text: currentValue dialogMessage }
 ... on ListPreference { key title summary visible enabled text: currentValue entries entryValues }
 ... on MultiSelectListPreference { key title summary visible enabled many: currentValue dialogMessage entries entryValues } }"""


class SuwayomiError(RuntimeError):
    pass


_CAUSES = (
    (r"UnknownHostException: ([\w.-]+)", r"There is no server with the name “\1”. Check the address."),
    (r"ConnectException: Failed to connect to [^/\s]*/?([\w.:\[\]-]+)", r"Nothing answers at \1. Check the address and that the server runs."),
    (r"SocketTimeoutException|HttpTimeoutException", "The server took too long to answer."),
)


def readable(message: str) -> str:
    """A Suwayomi error without its Java stack trace, and in plain words where the cause is known."""
    if "declared as a non null type" in message:
        return "Suwayomi does not have this any more. Load the page again."
    for cause, plain in _CAUSES:  # wherever it stands: the outermost error often says nothing
        found = re.search(cause, message)
        if found:
            return found.expand(plain)
    text = re.split(r"\s+at\s+[\w.$]+\(", message, maxsplit=1)[0]
    text = re.sub(r"^Exception while fetching data \([^)]*\)\s*:\s*", "", text)
    text = re.split(r"\r?\n\r?\n(?=[\w$]+(?:\.[\w$]+)+[:\s])", text)[0]  # Suwayomi puts the error once more below itself
    deeper = re.findall(r"^Caused by: [\w.$]+: (.+)$", message, re.M)
    if text.strip() in ("", "An exception happened") and deeper:
        text = deeper[-1]
    text = re.sub(r"\s*\b[\w.]+(Exception|Error):.*$", "", text).strip() or message[:200]
    if "cloudflare" in message.replace("CloudflareInterceptor", "").lower():  # every request passes through that class
        return ("This source is behind Cloudflare's bot check, which Suwayomi does not pass. "
                "Search another source for this title.")
    return text[:300]


class Suwayomi:
    def __init__(self, url: str, transport=None):
        self.http = httpx.Client(base_url=url.rstrip("/"), timeout=120, transport=transport)

    def gql(self, query: str, variables: dict | None = None) -> dict:
        try:
            r = self.http.post("/api/graphql", json={"query": query, "variables": variables or {}})
        except httpx.ConnectError as exc:
            raise httpx.ConnectError("Suwayomi does not answer. It needs about a minute after CorgArr starts.") from exc
        r.raise_for_status()
        body = r.json()
        if body.get("errors"):
            raise SuwayomiError(readable(body["errors"][0].get("message", "GraphQL error")))
        return body["data"]

    def ensure_cbz(self) -> None:
        self.gql("mutation { setSettings(input: {settings: {downloadAsCbz: true}}) { clientMutationId } }")

    def apply_flaresolverr(self, settings: dict) -> None:
        """Write CorgArr's FlareSolverr settings into the headless Suwayomi server."""
        from ..config import flag

        enabled = flag(settings, "flaresolverr_enabled")
        try:
            timeout = max(1, int(settings.get("flaresolverr_timeout") or 60)) * 1000  # Suwayomi wants milliseconds
        except ValueError:
            timeout = 60000
        url = (settings.get("flaresolverr_url") or "").strip()
        if enabled and not url:
            raise SuwayomiError("Enable FlareSolverr with an address, or turn it off.")
        self.gql(
            "mutation ($on: Boolean!, $url: String!, $t: Int!) { setSettings(input: {settings: {"
            "flareSolverrEnabled: $on, flareSolverrUrl: $url, flareSolverrTimeout: $t, "
            "flareSolverrAsResponseFallback: $on}}) { clientMutationId } }",
            {"on": enabled, "url": url or "http://flaresolverr:8191", "t": timeout},
        )

    def flaresolverr_status(self) -> dict:
        q = "{ settings { flareSolverrEnabled flareSolverrUrl flareSolverrTimeout } }"
        return self.gql(q)["settings"]

    # Extensions and sources -------------------------------------------------
    def stores(self) -> list[dict]:
        return self.gql("{ extensionStores { nodes { indexUrl name } } }")["extensionStores"]["nodes"]

    def add_store(self, index_url: str) -> None:
        self.gql("mutation ($u: String!) { addExtensionStore(input: {indexUrl: $u}) { clientMutationId } }", {"u": index_url})

    def remove_store(self, index_url: str) -> None:
        self.gql("mutation ($u: String!) { removeExtensionStore(input: {indexUrl: $u}) { clientMutationId } }", {"u": index_url})

    def extensions(self) -> list[dict]:
        """Refresh from the configured extension stores and list everything."""
        q = "mutation { fetchExtensions(input: {}) { extensions { pkgName name lang versionName isInstalled hasUpdate isObsolete } } }"
        return self.gql(q)["fetchExtensions"]["extensions"]

    def update_extension(self, pkg_name: str, action: str) -> None:
        if action not in ("install", "uninstall", "update"):
            raise ValueError(action)
        q = "mutation ($id: String!) { updateExtension(input: {id: $id, patch: {%s: true}}) { clientMutationId } }" % action
        self.gql(q, {"id": pkg_name})

    def sources(self) -> list[dict]:
        return self.gql("{ sources { nodes { id name lang displayName isConfigurable } } }")["sources"]["nodes"]

    def preferences(self, source_id: str) -> dict:
        """The settings a source has of its own, in its order."""
        q = "query ($s: LongString!) { source(id: $s) { %s } }" % _SOURCE
        return self.gql(q, {"s": str(source_id)})["source"]

    def set_preference(self, source_id: str, place: int, field: str, gql_type: str, value) -> dict:
        """Change one setting. place counts from the last list that Suwayomi gave of this source."""
        q = ("mutation ($s: LongString!, $p: Int!, $v: %s!) { updateSourcePreference(input: {source: $s, "
             "change: {position: $p, %s: $v}}) { source { %s } } }" % (gql_type, field, _SOURCE))
        return self.gql(q, {"s": str(source_id), "p": place, "v": value})["updateSourcePreference"]["source"]

    def popular(self, source_id: str) -> int:
        """How many titles the source lists on its first page. Fails when it cannot be reached."""
        q = "mutation ($s: LongString!) { fetchSourceManga(input: {source: $s, type: POPULAR, page: 1}) { mangas { id } } }"
        return len(self.gql(q, {"s": str(source_id)})["fetchSourceManga"]["mangas"])

    # Manga and chapters -----------------------------------------------------
    def search(self, source_id: str, query: str, pages: int = 1) -> list[dict]:
        """Titles a source finds. pages: how many pages of results to read at most."""
        q = ("mutation ($s: LongString!, $q: String, $p: Int!) { fetchSourceManga(input: {source: $s, type: SEARCH, query: $q, page: $p})"
             " { hasNextPage mangas { id title thumbnailUrl } } }")
        out: list[dict] = []
        for page in range(1, pages + 1):
            answer = self.gql(q, {"s": str(source_id), "q": query, "p": page})["fetchSourceManga"]
            out += answer["mangas"]
            if not answer.get("hasNextPage"):
                break
        return out

    def details(self, manga_id: int) -> dict:
        """Who made a title, read from the source."""
        q = "mutation ($id: Int!) { fetchManga(input: {id: $id}) { manga { id title author artist } } }"
        return self.gql(q, {"id": manga_id})["fetchManga"]["manga"]

    def fetch_chapters(self, manga_id: int) -> list[dict]:
        """Ask the source for the current chapter list."""
        q = ("mutation ($id: Int!) { fetchChapters(input: {mangaId: $id})"
             " { chapters { id name chapterNumber isDownloaded sourceOrder scanlator } } }")
        return self.gql(q, {"id": manga_id})["fetchChapters"]["chapters"]

    def chapter(self, chapter_id: int) -> dict:
        return self.gql("query ($id: Int!) { chapter(id: $id) { id name isDownloaded } }", {"id": chapter_id})["chapter"]

    def enqueue(self, chapter_ids: list[int]) -> None:
        q = "mutation ($ids: [Int!]!) { enqueueChapterDownloads(input: {ids: $ids}) { downloadStatus { state } } }"
        state = self.gql(q, {"ids": chapter_ids})["enqueueChapterDownloads"]["downloadStatus"]["state"]
        if state == "STOPPED":
            # Enqueueing normally starts the downloader. The call can block, so do not wait on it.
            try:
                self.http.post("/api/graphql", timeout=10,
                               json={"query": "mutation { startDownloader(input: {}) { clientMutationId } }"})
            except httpx.TimeoutException:
                pass

    def dequeue(self, chapter_id: int) -> None:
        """Take a chapter out of the download queue. Suwayomi acts at once but answers only when its
        queue changes: for a chapter that is no longer in it, that is a 30 second wait for nothing."""
        query = "mutation ($id: Int!) { dequeueChapterDownload(input: {id: $id}) { clientMutationId } }"
        try:
            self.http.post("/api/graphql", timeout=5, json={"query": query, "variables": {"id": chapter_id}})
        except httpx.TimeoutException:
            pass

    def queue(self) -> dict[int, dict]:
        """Download queue keyed by chapter id: {'state', 'progress', 'tries'}."""
        q = "{ downloadStatus { queue { state progress tries chapter { id } } } }"
        return {d["chapter"]["id"]: d for d in self.gql(q)["downloadStatus"]["queue"]}

    def save_cbz(self, chapter_id: int, dest: Path) -> None:
        """Write a downloaded chapter to dest as CBZ."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        with self.http.stream("GET", f"/api/v1/chapter/{chapter_id}/download") as r:
            if r.status_code != 200:
                raise SuwayomiError(f"chapter download returned {r.status_code}")
            with tmp.open("wb") as fh:
                for chunk in r.iter_bytes():
                    fh.write(chunk)
        tmp.replace(dest)


def from_settings(settings: dict[str, str]) -> Suwayomi | None:
    return Suwayomi(settings["suwayomi_url"]) if settings.get("suwayomi_url") else None


def sources_for(sw: Suwayomi, settings: dict[str, str], kind: str | None = None) -> list[dict]:
    """Installed sources with what each is used for; kind keeps those for comics or for manga."""
    import json

    try:
        kinds = json.loads(settings.get("suwayomi_source_kinds") or "{}")
    except ValueError:
        kinds = {}
    kinds = kinds if isinstance(kinds, dict) else {}
    # Id 0 is Suwayomi's local folder.
    out = [s | {"kind": kinds.get(str(s["id"]), "both")} for s in sw.sources() if str(s["id"]) != "0"]
    return [s for s in out if not kind or s["kind"] in (kind, "both")]


_EXTRA = re.compile(r"^[\W_]*(?:issue[\W_]+)?(?:annual|special|tpb|trade|omnibus|hardcover|hc|deluxe|compendium|collection|"
                    r"one[\s-]?shot|preview|sampler|sketchbook|director'?s cut|fcbd|free comic book day|full)\b", re.I)


def issue_number(series: Series | None, chapter: dict, kind: str | None = None, title: str | None = None) -> float | None:
    """Which issue a chapter of a source is. "Annual 1" and "TPB 1" of a comic are not its issue 1."""
    kind, title = kind or series.kind, title or series.title
    if kind == "comic":
        rest = re.sub(r"^\W*" + re.escape(title) + r"\s*(?:\(\d{4}[^)]*\))?", "", chapter["name"] or "", flags=re.I)
        extra = _EXTRA.search(rest)
        if extra and not re.search(r"\b" + re.escape(extra.group(0).strip(" #-_:").split()[-1]) + r"\b", title, re.I):
            return None
    return float(chapter["chapterNumber"])


CHAPTERS_FOR = 3 * 3600  # how long the schedule uses a chapter list before asking the source again
_chapters: dict[int, tuple[float, list[dict]]] = {}


def chapters_of(sw: Suwayomi, manga_id: int, now: bool = False) -> list[dict]:
    """The chapter list of a linked title. now: ask the source, however recent the last answer is."""
    known = _chapters.get(manga_id)
    if now or not known or time.time() - known[0] > CHAPTERS_FOR:
        known = _chapters[manga_id] = (time.time(), sw.fetch_chapters(manga_id))
    return known[1]


def forget_chapters() -> None:
    """A source was set up differently, so its lists may be others now."""
    _chapters.clear()


def candidates(db: Session, sw: Suwayomi, series: Series, chapters: list[dict] | None = None) -> list[Candidate]:
    """One candidate per library issue that the linked source has a chapter for."""
    if not series.suwayomi_manga_id:
        return []
    by_sort = {i.sort: i for i in series.issues if i.sort is not None}
    blocked = blocklist.keys(db)
    # A chapter that failed waits for an admin; asking again and again helps nobody.
    out, seen = [], {g.issue_id for g in db.query(Grab).filter_by(source="suwayomi", status="failed", series_id=series.id)}
    for ch in sorted(sw.fetch_chapters(series.suwayomi_manga_id) if chapters is None else chapters, key=lambda c: c["sourceOrder"]):
        issue = by_sort.get(issue_number(series, ch))
        if blocklist.chapter_key(ch["id"]) in blocked:
            continue
        if issue and issue.id not in seen:  # first scanlation wins when a chapter has several
            seen.add(issue.id)
            out.append(Candidate("suwayomi", str(ch["id"]), "issue", frozenset([issue.id]),
                                 title=ch["name"], issue_id=issue.id))
    return out


def grab(db: Session, sw: Suwayomi, series: Series, cands: list[Candidate]) -> None:
    if not cands:
        return
    sw.enqueue([int(c.ref) for c in cands])
    db.query(Grab).filter(Grab.source == "suwayomi", Grab.status == "failed", Grab.ref.in_([c.ref for c in cands])).delete(
        synchronize_session=False)
    for c in cands:
        db.add(Grab(source="suwayomi", ref=c.ref, series_id=series.id, issue_id=c.issue_id,
                    format="issue", title=f"{series.title} - {c.title}"))
    log(db, "grab", f"Queued {len(cands)} chapter(s) of '{series.title}' in Suwayomi")


def poll(db: Session, sw: Suwayomi, settings: dict[str, str], on_complete,
         again: dict[int, set[int]] | None = None) -> dict[int, set[int]]:
    """Update progress of queued chapters; hand finished ones to on_complete(grab, sw).

    Every chapter is dealt with and saved by itself. Fills and returns again: the
    issues, by series, that need another release because one was damaged or stalled.
    """
    again = {} if again is None else again
    ids = [g.id for g in db.query(Grab).filter_by(source="suwayomi", status="pending")]
    queue = sw.queue() if ids else {}
    fresh = after_gap("suwayomi")

    def give_up(g: Grab, reason: str) -> None:
        g.status, g.error = "failed", reason
        log(db, "error", f"'{g.title}': {reason}")
        db.commit()

    for grab_id in ids:
        g = db.get(Grab, grab_id)
        chapter_id = int(g.ref)
        entry = queue.get(chapter_id)
        if entry:
            progress = float(entry.get("progress", 0))
            if entry["state"] != "DOWNLOADING" or fresh or g.moved is None or progress > g.progress:
                g.moved = naive_now()  # waiting its turn is not stalling
            g.progress = progress
            db.commit()
            if entry["state"] == "ERROR" and entry.get("tries", 0) >= 3:
                give_up(g, "Suwayomi could not download the chapter")
            elif stalled(g, settings):
                sw.dequeue(chapter_id)
                again.setdefault(g.series_id, set()).add(g.issue_id)
                drop_stalled(db, g, settings)
            continue
        try:
            chapter = sw.chapter(chapter_id)
        except httpx.TransportError:
            raise  # the server is not answering: nothing is wrong with the chapter
        except httpx.HTTPError as exc:
            logger.warning("Suwayomi could not tell about chapter %s: %s", chapter_id, exc)
            continue
        except Exception:
            chapter = None
        if not chapter:
            give_up(g, "The source no longer has this chapter")
        elif not chapter["isDownloaded"]:
            give_up(g, "The chapter left the Suwayomi queue without finishing")
        else:
            try:
                on_complete(g, sw)
                db.commit()
            except (LibraryOffline, httpx.TransportError):
                db.rollback()
                raise
            except Exception as exc:
                db.rollback()
                g = db.get(Grab, grab_id)
                series_id, issue_id = g.series_id, g.issue_id
                if fail(db, g, exc):
                    again.setdefault(series_id, set()).add(issue_id)
    return again
