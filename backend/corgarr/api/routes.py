from dataclasses import asdict
from datetime import timedelta
from urllib.parse import quote
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import auth
from ..config import MASK, SECRET_KEYS, flag, get_settings, set_settings
from ..db import get_db
from ..decision import engine
from ..jobs import tasks
from ..metadata import base as metadata
from ..metadata import combined
from ..importer import library_import
from ..models import (FORMATS, Blocked, Collection, CollectionEntry, Edition, FormatProfile, Grab, History, Indexer, Issue,
                      LibraryFile, Request, Series, SeriesSearch, SeriesSearch, Torrent, TorrentFile, User, log)
from ..models import naive_now, sort_key
from ..parsing.filename import normalize
from ..sources import blocklist, indexers, qbittorrent, source_settings, suwayomi, torrent_packs
from ..util import safe_error
from . import notices as notice_board

router = APIRouter(prefix="/api")
user_dep = Depends(auth.current_user)
admin_dep = Depends(auth.admin_user)


def _or_404(obj, what: str):
    if obj is None:
        raise HTTPException(404, f"{what} not found")
    return obj


def _exclusive():
    """The job lock, as a readable 503 when a long import holds it."""
    from contextlib import contextmanager

    @contextmanager
    def held():
        if not tasks._lock.acquire(timeout=25):
            raise HTTPException(503, "CorgArr is busy importing or searching. Try again in a moment.")
        try:
            yield
        finally:
            tasks._lock.release()

    return held()


def _locked():
    with _exclusive():
        yield


lock_dep = Depends(_locked)  # for a route that deletes what a running import may be using


def _library_online(db: Session) -> None:
    from ..importer import pipeline

    try:
        pipeline.require_library(db)
    except pipeline.LibraryOffline as exc:
        raise HTTPException(409, str(exc))


def _upstream(fn, *args, **kwargs):
    """Call an external service; turn its failures into a readable 502."""
    try:
        return fn(*args, **kwargs)
    except HTTPException:
        raise
    except tasks.Busy as exc:
        raise HTTPException(503, str(exc))
    except Exception as exc:
        raise HTTPException(502, safe_error(exc))


# Auth ------------------------------------------------------------------------
class Credentials(BaseModel):
    username: str
    password: str


class NewUser(Credentials):
    role: str = "user"


def _user(u: User) -> dict:
    return {"id": u.id, "username": u.username, "role": u.role}


def _sign_in(response: Response, user: User) -> dict:
    response.set_cookie(auth.COOKIE, auth.make_token(user), max_age=auth.TTL, httponly=True, samesite="lax")
    return _user(user)


@router.get("/auth/status")
def auth_status(db: Session = Depends(get_db)):
    return {"needs_setup": db.query(User).count() == 0}


@router.post("/auth/setup")
def setup(body: Credentials, response: Response, db: Session = Depends(get_db)):
    """Create the first account. It becomes the admin."""
    if db.query(User).count():
        raise HTTPException(409, "Setup is already done")
    if len(body.password) < 8:
        raise HTTPException(422, "Password needs at least 8 characters")
    user = User(username=body.username, pw_hash=auth.hash_password(body.password), role="admin")
    db.add(user)
    db.commit()
    return _sign_in(response, user)


@router.post("/auth/login")
def login(body: Credentials, response: Response, db: Session = Depends(get_db)):
    user = db.query(User).filter_by(username=body.username).first()
    if not user or not auth.verify_password(body.password, user.pw_hash):
        raise HTTPException(401, "Wrong username or password")
    return _sign_in(response, user)


@router.post("/auth/logout")
def logout(response: Response):
    response.delete_cookie(auth.COOKIE)
    return {"ok": True}


@router.get("/auth/me")
def me(user: User = user_dep):
    return _user(user)


@router.get("/users")
def list_users(db: Session = Depends(get_db), _: User = admin_dep):
    return [_user(u) for u in db.query(User)]


@router.post("/users")
def create_user(body: NewUser, db: Session = Depends(get_db), _: User = admin_dep):
    if body.role not in ("admin", "user"):
        raise HTTPException(422, "Role must be admin or user")
    if len(body.password) < 8:
        raise HTTPException(422, "Password needs at least 8 characters")
    if db.query(User).filter_by(username=body.username).first():
        raise HTTPException(409, "Username is taken")
    user = User(username=body.username, pw_hash=auth.hash_password(body.password), role=body.role)
    db.add(user)
    db.commit()
    return _user(user)


@router.delete("/users/{user_id}")
def delete_user(user_id: int, db: Session = Depends(get_db), admin: User = admin_dep):
    if user_id == admin.id:
        raise HTTPException(409, "You cannot delete your own account")
    user = _or_404(db.get(User, user_id), "User")
    db.query(Request).filter_by(user_id=user.id).delete()
    db.delete(user)
    db.commit()
    return {"ok": True}


# Settings and profiles ---------------------------------------------------------
@router.get("/settings")
def read_settings(db: Session = Depends(get_db), _: User = admin_dep):
    values = get_settings(db)
    return {k: (MASK if k in SECRET_KEYS and v else v) for k, v in values.items()}


@router.put("/settings")
def write_settings(values: dict[str, str], db: Session = Depends(get_db), _: User = admin_dep):
    for key, name in (("stall_minutes", "The stalled download limit"), ("flaresolverr_timeout", "The FlareSolverr timeout")):
        if key in values and not values[key].strip().isdecimal():
            raise HTTPException(422, f"{name} must be a whole number, 0 or more")
    set_settings(db, values)
    # FlareSolverr and downloadAsCbz live in Suwayomi's own settings; push the current values over.
    if any(k.startswith("flaresolverr") for k in values):
        try:
            suwayomi.from_settings(get_settings(db)).apply_flaresolverr(get_settings(db))
        except Exception as exc:
            raise HTTPException(502, f"Saved, but Suwayomi did not accept the FlareSolverr settings: {safe_error(exc)}")
    return read_settings(db)


@router.post("/settings/test")
def test_connections(values: dict[str, str] | None = None, db: Session = Depends(get_db), _: User = admin_dep):
    """Try the connections with the values given, saved or not. A masked secret means the saved one."""
    settings = get_settings(db)
    settings |= {k: v for k, v in (values or {}).items() if k in settings and not (k in SECRET_KEYS and v == MASK)}
    out = {}
    qb = qbittorrent.from_settings(settings)
    try:
        out["qbittorrent"] = f"OK, version {qb.version()}" if qb else "Not configured"
    except Exception as exc:
        out["qbittorrent"] = f"Failed: {safe_error(exc)}"
    try:
        sw = suwayomi.from_settings(settings)
        out["suwayomi"] = f"OK, {len(sw.sources())} source(s)"
        if flag(settings, "flaresolverr_enabled"):
            state = sw.flaresolverr_status()
            same = state.get("flareSolverrEnabled") and state.get("flareSolverrUrl") == settings["flaresolverr_url"].strip()
            out["flaresolverr (in Suwayomi)"] = "OK, in use" if same else "Not in use yet: save these settings"
    except Exception as exc:
        out["suwayomi"] = f"Failed: {safe_error(exc)}"
    if flag(settings, "flaresolverr_enabled"):
        out["flaresolverr (reachable)"] = _flaresolverr_ping(settings.get("flaresolverr_url", ""))
    return out


def _flaresolverr_ping(url: str) -> str:
    """Ask FlareSolverr itself whether it is up. It answers its root with a ready message."""
    import httpx

    url = url.strip().rstrip("/")
    if not url:
        return "No address set"
    try:
        r = httpx.get(url, timeout=15)
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if body.get("msg"):
            return f"OK, {body['msg']}" + (f" (v{body['version']})" if body.get("version") else "")
        return f"Reached, but it did not answer as FlareSolverr (HTTP {r.status_code})"
    except Exception as exc:
        return f"Cannot reach {url}: {safe_error(exc)}. Is FlareSolverr on the same Docker network as CorgArr?"


class ProfileBody(BaseModel):
    name: str
    ranking: list[str]
    cutoff: str
    upgrade: bool = True


def _profile(p: FormatProfile) -> dict:
    return {"id": p.id, "name": p.name, "ranking": p.ranking, "cutoff": p.cutoff, "upgrade": p.upgrade}


def _check_profile(db: Session, body: ProfileBody, own: int | None = None):
    body.name = body.name.strip()
    if not body.name:
        raise HTTPException(422, "Give the profile a name")
    if db.query(FormatProfile).filter(FormatProfile.name == body.name, FormatProfile.id != (own or 0)).count():
        raise HTTPException(409, f"There is a profile named '{body.name}' already")
    if sorted(body.ranking) != sorted(FORMATS):
        raise HTTPException(422, f"Ranking must list each of these once: {', '.join(FORMATS)}")
    if body.cutoff not in body.ranking:
        raise HTTPException(422, "Cutoff must be one of the ranked formats")


@router.get("/profiles")
def list_profiles(db: Session = Depends(get_db), _: User = user_dep):
    default = engine.default_profile(db)
    used = [s.profile_id or default.id for s in db.query(Series)]
    return [_profile(p) | {"series": used.count(p.id), "default": p.id == default.id}
            for p in db.query(FormatProfile).order_by(FormatProfile.id)]


@router.delete("/profiles/{profile_id}")
def delete_profile(profile_id: int, db: Session = Depends(get_db), _: User = admin_dep):
    profile = _or_404(db.get(FormatProfile, profile_id), "Profile")
    if profile.id == engine.default_profile(db).id:
        raise HTTPException(409, "The first profile is the default and stays")
    if count := db.query(Series).filter_by(profile_id=profile.id).count():
        raise HTTPException(409, f"{count} series use this profile. Give them another one first.")
    db.delete(profile)
    db.commit()
    return {"ok": True}


@router.post("/profiles")
def create_profile(body: ProfileBody, db: Session = Depends(get_db), _: User = admin_dep):
    _check_profile(db, body)
    profile = FormatProfile(**body.model_dump())
    db.add(profile)
    db.commit()
    return _profile(profile)


@router.put("/profiles/{profile_id}")
def update_profile(profile_id: int, body: ProfileBody, db: Session = Depends(get_db), _: User = admin_dep):
    _check_profile(db, body, profile_id)
    profile = _or_404(db.get(FormatProfile, profile_id), "Profile")
    profile.name, profile.ranking, profile.cutoff, profile.upgrade = body.name, body.ranking, body.cutoff, body.upgrade
    db.flush()
    for series in db.query(Series):
        engine.refresh_requests(db, series)
    db.commit()
    tasks.library_changed()
    return _profile(profile)


# Metadata search and series ------------------------------------------------------
def _statuses(db: Session, user: User) -> dict[int, str]:
    """What this person sees for each library series: available, partial, requested, pending,
    or looking: nobody asked, but an admin has CorgArr look for all of it.

    Only requests for the whole series count, and one that waits only for whoever sent it (and for
    admins): somebody else's request for one issue does not keep others from asking.
    """
    asked: dict[int, str] = {}
    for r in db.query(Request).filter(Request.status.in_(("pending", "approved")), Request.issue_id.is_(None), Request.edition_id.is_(None)):
        if r.status == "approved":
            asked[r.series_id] = "requested"
        elif r.user_id == user.id or user.role == "admin":
            asked.setdefault(r.series_id, "pending")
    out = {}
    for s in db.query(Series):
        cov = engine.coverage(db, s)
        have = sum(1 for rank in cov.values() if rank >= 0)
        if cov and have == len(cov):
            out[s.id] = "available"
        elif s.id in asked and (asked[s.id] == "pending" or _looking(s, cov)):
            out[s.id] = asked[s.id]
        elif _looking(s, cov):
            out[s.id] = "looking"
        elif have:
            out[s.id] = "partial"
    return out


def _looking(series: Series, cov: dict[int, int]) -> bool:
    """Whether everything that is missing is being looked for."""
    missing = {i for i, rank in cov.items() if rank < 0}
    return missing <= engine.wanted_ids(series) if missing else series.monitored and not cov


def _card(series: Series) -> dict:
    return {"provider": series.provider, "provider_id": series.provider_id, "kind": series.kind,
            "title": series.title, "year": series.year, "publisher": series.publisher,
            "cover_url": series.cover_url, "description": series.description,
            "issue_count": len(series.issues), "series_id": series.id}


@router.get("/discover")
def discover(db: Session = Depends(get_db), user: User = user_dep):
    """The landing page: trending and new series from the metadata sources, plus the library's latest."""
    sections, errors = metadata.discover(get_settings(db))
    in_library = {(s.provider, s.provider_id): s.id for s in db.query(Series)}
    status = _statuses(db, user)
    out = []
    for heading, results in sections.items():
        items = []
        for r in results:
            series_id = in_library.get((r.provider, r.provider_id))
            items.append(asdict(r) | {"series_id": series_id, "status": status.get(series_id)})
        if items:
            out.append({"title": heading, "items": items})
    recent, seen = [], set()
    for f in db.query(LibraryFile).filter(LibraryFile.recycled.is_(False)).order_by(LibraryFile.added.desc()).limit(400):
        owner = db.get(Issue, f.issue_id) if f.issue_id else db.get(Edition, f.edition_id) if f.edition_id else None
        if owner and owner.series_id not in seen:
            seen.add(owner.series_id)
            recent.append(_card(owner.series) | {"status": status.get(owner.series_id)})
        if len(recent) >= 24:
            break
    if recent:
        out.insert(0, {"title": "Recently added", "items": recent})
    order = ["Recently added", "Trending manga", "New comics this fortnight", "Popular manga", "New manga", "Top rated manga"]
    out.sort(key=lambda s: order.index(s["title"]) if s["title"] in order else len(order))
    return {"sections": out, "genres": metadata.GENRES, "errors": errors if user.role == "admin" else []}


@router.get("/discover/genre/{genre}")
def discover_genre(genre: str, db: Session = Depends(get_db), user: User = user_dep):
    """Popular manga of one genre."""
    if genre not in metadata.GENRES:
        raise HTTPException(404, "There is no such genre")
    try:
        results = metadata.by_genre(genre)
    except Exception as exc:
        raise HTTPException(502, safe_error(exc) if user.role == "admin" else "This list cannot be shown just now. Try again later.")
    in_library = {(s.provider, s.provider_id): s.id for s in db.query(Series)}
    status = _statuses(db, user)
    return {"results": [asdict(r) | {"series_id": (sid := in_library.get((r.provider, r.provider_id))), "status": status.get(sid)}
                        for r in results]}


@router.get("/search")
def search(q: str, kind: str = "all", db: Session = Depends(get_db), user: User = user_dep):
    """Series by name, comics and manga together unless kind says otherwise. Best name match first."""
    found, errors = [], []
    in_library = {(s.provider, s.provider_id): s.id for s in db.query(Series)}
    status = _statuses(db, user)
    sources = [p for p in metadata.providers(get_settings(db)).values() if kind in ("all", p.kind)]
    for provider in sources:
        try:
            for r in provider.search(q):
                series_id = in_library.get((r.provider, r.provider_id))
                found.append(asdict(r) | {"series_id": series_id, "status": status.get(series_id)})
        except Exception as exc:
            errors.append(safe_error(exc) if user.role == "admin" else
                          f"{'Comics' if provider.kind == 'comic' else 'Manga'} could not be searched just now. Try again later.")
    want = normalize(q)
    found.sort(key=lambda r: (normalize(r["title"]) != want, not normalize(r["title"]).startswith(want)))
    return {"results": found, "errors": errors,
            "no_comics": kind != "manga" and not any(p.kind == "comic" for p in sources)}


def _series_summary(db: Session, s: Series) -> dict:
    cov = engine.coverage(db, s)
    return {
        "id": s.id, "kind": s.kind, "title": s.title, "year": s.year, "publisher": s.publisher,
        "cover_url": s.cover_url, "monitored": s.monitored, "profile_id": s.profile_id,
        "provider": s.provider, "suwayomi_manga_id": s.suwayomi_manga_id,
        "issue_count": len(cov), "have_count": sum(1 for r in cov.values() if r >= 0),
    }


def _series_detail(db: Session, s: Series, user: User | None = None) -> dict:
    profile = engine.profile_for(db, s)
    cov = engine.coverage(db, s)
    pending = engine.coverage(db, s, include_pending=True)
    name = {i: f for i, f in enumerate(profile.ranking)}
    files = {}
    for f in db.query(LibraryFile).filter(LibraryFile.recycled.is_(False), LibraryFile.edition_id.in_(
            [e.id for e in s.editions] or [-1])):
        files[f.edition_id] = f.path
    in_packs = {row.edition_id for row in db.query(TorrentFile.edition_id).filter(
        TorrentFile.status == "indexed", TorrentFile.edition_id.in_([e.id for e in s.editions] or [-1]))}
    issues = sorted(s.issues, key=lambda i: (i.sort is None, i.sort or 0, i.number))
    asked = db.query(Request).filter_by(series_id=s.id, user_id=user.id).order_by(Request.id.desc()).all() if user else []
    file_count = db.query(LibraryFile).filter(LibraryFile.recycled.is_(False)).filter(
        LibraryFile.issue_id.in_(list(cov) or [-1]) | LibraryFile.edition_id.in_([e.id for e in s.editions] or [-1])).count()
    return _series_summary(db, s) | {
        "file_count": file_count,
        # For admins: how the link to a Suwayomi source came about, or what there is to choose from.
        "link": None if user and user.role != "admin" else
        {"state": s.link_state, "looking": s.id in tasks.linking, "note": None, "options": []} | (s.link_info or {}),
        "description": s.description, "monitor_new": bool(s.monitor_new),
        "refreshed": s.refreshed.isoformat() if s.refreshed else None,
        "requests": [{"id": q.id, "status": q.status, "issue_id": q.issue_id, "edition_id": q.edition_id} for q in asked],
        "profile": _profile(profile),
        "issues": [{
            "id": i.id, "number": i.number, "title": i.title, "release_date": i.release_date,
            "monitored": i.monitored, "have": name.get(cov[i.id]),
            "downloading": pending[i.id] > cov[i.id],
        } for i in issues],
        "editions": [{
            "id": e.id, "format": e.format, "title": e.title, "number": e.number,
            "issue_ids": e.issue_ids, "have": e.id in files, "version": e.version, "in_pack": e.id in in_packs,
        } for e in sorted(s.editions, key=lambda e: (e.version or "", e.format, float(e.number) if (e.number or "").replace(".", "", 1).isdigit() else 0))],
    }


def _adopt_files(db: Session, series: Series) -> None:
    """Record files already in the series' folder, so they are not downloaded a second time."""
    from ..importer import pipeline

    db.flush()
    folder = pipeline.library_path(series, None, Edition(format="volume", title="x", number="1"), ".cbz").parent
    if folder.is_dir():
        found = pipeline.adopt(db, folder, only=series)
        if found:
            log(db, "scan", f"'{series.title}' already has {found} file(s) in the library")


MONITOR = ("all", "new", "none")


def _create_series(db: Session, provider: str, provider_id: str, monitor: str, commit: bool = True) -> Series:
    """Add a series. monitor: 'all' its issues, only 'new' ones from now on, or 'none'."""
    existing = db.query(Series).filter_by(provider=provider, provider_id=provider_id).first()
    if existing:
        return existing
    source = metadata.providers(get_settings(db)).get(provider)
    if not source:
        raise HTTPException(422, f"Metadata source '{provider}' is not configured")
    data = _upstream(metadata.fetch_recent, source, provider_id)
    series = Series(kind=data.kind, title=data.title, provider=provider, provider_id=provider_id,
                    monitored=monitor != "none", monitor_new=monitor != "none", refreshed=naive_now(),
                    refreshed_full=naive_now(), source_issue_count=data.issue_count, link_state="wanted")
    db.add(series)
    try:
        db.flush()
    except IntegrityError:  # someone else added it in this very moment
        db.rollback()
        return db.query(Series).filter_by(provider=provider, provider_id=provider_id).one()
    metadata.apply(db, series, data, monitor_new=monitor == "all")
    if commit:
        _adopt_files(db, series)
        log(db, "series", f"Added '{series.title}' with {len(series.issues)} issue(s)")
        db.commit()
    return series


class AddSeries(BaseModel):
    provider: str
    provider_id: str
    monitor: str = "all"  # all | new | none


@router.get("/series")
def list_series(db: Session = Depends(get_db), _: User = user_dep):
    return [_series_summary(db, s) for s in db.query(Series).order_by(Series.title)]


@router.post("/series")
def add_series(body: AddSeries, db: Session = Depends(get_db), _: User = admin_dep):
    if body.monitor not in MONITOR:
        raise HTTPException(422, "Monitor must be all, new or none")
    series = _create_series(db, body.provider, body.provider_id, body.monitor)
    tasks.library_changed(series.id)
    return _series_detail(db, series)


@router.get("/series/{series_id}")
def get_series(series_id: int, db: Session = Depends(get_db), user: User = user_dep):
    return _series_detail(db, _or_404(db.get(Series, series_id), "Series"), user)


class SeriesPatch(BaseModel):
    monitored: bool | None = None  # the series switch; issues keep their ticks
    monitor_new: bool | None = None
    set_issues: str | None = None  # once: tick all | missing | none
    profile_id: int | None = None
    suwayomi_manga_id: int | None = None
    unlink_suwayomi: bool = False


@router.patch("/series/{series_id}")
def patch_series(series_id: int, body: SeriesPatch, db: Session = Depends(get_db), user: User = admin_dep):
    series = _or_404(db.get(Series, series_id), "Series")
    if body.set_issues not in (None, "all", "missing", "none"):
        raise HTTPException(422, "set_issues must be all, missing or none")
    if body.monitored is not None:
        series.monitored = body.monitored
    if body.monitor_new is not None:
        series.monitor_new = body.monitor_new
    if body.set_issues:
        cov = engine.coverage(db, series)
        for issue in series.issues:
            issue.monitored = body.set_issues == "all" or (body.set_issues == "missing" and cov[issue.id] == -1)
    if body.profile_id is not None:
        series.profile_id = _or_404(db.get(FormatProfile, body.profile_id), "Profile").id
    if body.suwayomi_manga_id is not None:
        series.suwayomi_manga_id, series.link_state, series.link_info = body.suwayomi_manga_id, "hand", None
    if body.unlink_suwayomi:
        series.suwayomi_manga_id, series.link_state, series.link_info = None, "off", None
    db.flush()
    engine.refresh_requests(db, series)
    db.commit()
    tasks.library_changed(series.id)
    return _series_detail(db, series, user)


@router.post("/series/{series_id}/refresh")
def refresh_series(series_id: int, db: Session = Depends(get_db), _: User = admin_dep):
    series = _or_404(db.get(Series, series_id), "Series")
    source = metadata.providers(get_settings(db)).get(series.provider)
    if not source:
        raise HTTPException(422, f"Metadata source '{series.provider}' is not configured")
    new = tasks.refresh_series(db, series, _upstream(source.fetch, series.provider_id))
    tasks.library_changed(series.id)
    return _series_detail(db, series, _) | {"new_issues": len(new)}


@router.delete("/series/{series_id}")
def delete_series(series_id: int, files: str = "keep", _: User = admin_dep, _l=lock_dep, db: Session = Depends(get_db)):
    """Remove a series from the database.

    files says what happens to its files in the library: 'keep' leaves them, 'recycle'
    moves them to <library>/.recycle, 'delete' removes them for good. Only files CorgArr
    has on record for this series are touched. Running downloads for it stop.
    """
    from pathlib import Path

    from ..importer import library_import, pipeline

    if files not in ("keep", "recycle", "delete"):
        raise HTTPException(422, "files must be keep, recycle or delete")
    series = _or_404(db.get(Series, series_id), "Series")
    issue_ids = [i.id for i in series.issues] or [-1]
    edition_ids = [e.id for e in series.editions] or [-1]
    if files != "keep":
        _library_online(db)
    tasks.halt_all(db, db.query(Grab).filter_by(series_id=series.id, status="pending").all())
    if files != "keep":
        records = db.query(LibraryFile).filter(
            LibraryFile.recycled.is_(False),
            LibraryFile.issue_id.in_(issue_ids) | LibraryFile.edition_id.in_(edition_ids)).all()
        folders = {Path(r.path).parent for r in records}
        if files == "recycle":
            pipeline.recycle(db, records)
            db.flush()  # save the moves before the series' file records are cleared below
        else:
            for n, record in enumerate(records):
                try:
                    Path(record.path).unlink(missing_ok=True)
                except OSError as exc:
                    db.commit()  # the records of the files that are gone
                    raise HTTPException(500, f"Could not delete {Path(record.path).name}: {exc.strerror}. {n} of {len(records)} "
                                             "file(s) were deleted before it; the series is still in the library.")
                db.delete(record)
        for folder in folders:
            library_import._remove_empty_dirs(folder)
        verb = "moved to .recycle" if files == "recycle" else "deleted"
        log(db, "series", f"Removed '{series.title}': {len(records)} file(s) {verb}")
    db.query(LibraryFile).filter(LibraryFile.issue_id.in_(issue_ids) | LibraryFile.edition_id.in_(edition_ids)).delete(
        synchronize_session=False)
    # Ids are used again: nothing of this series may be left for the next one.
    db.query(SeriesSearch).filter_by(series_id=series.id).delete()
    db.query(Torrent).filter_by(for_series=series.id).update({"for_series": None})
    db.query(Torrent).filter(Torrent.for_issue.in_(issue_ids)).update({"for_issue": None}, synchronize_session=False)
    db.query(Blocked).filter_by(series_id=series.id).update({"series_id": None})
    db.flush()
    db.query(TorrentFile).filter(TorrentFile.issue_id.in_(issue_ids) | TorrentFile.edition_id.in_(edition_ids)).update(
        {"issue_id": None, "edition_id": None, "manual": False, "status": "indexed", "progress": 0.0}, synchronize_session=False)
    db.query(Grab).filter_by(series_id=series.id).delete()
    db.query(Request).filter_by(series_id=series.id).delete()
    db.query(CollectionEntry).filter(
        CollectionEntry.issue_id.in_(issue_ids) | CollectionEntry.edition_id.in_(edition_ids)).delete(synchronize_session=False)
    db.delete(series)
    db.commit()
    return {"ok": True}


class MonitorBody(BaseModel):
    issue_ids: list[int]
    monitored: bool


@router.post("/issues/monitor")
def monitor_issues(body: MonitorBody, db: Session = Depends(get_db), _: User = admin_dep):
    db.query(Issue).filter(Issue.id.in_(body.issue_ids or [-1])).update(
        {"monitored": body.monitored}, synchronize_session=False)
    db.commit()
    if body.monitored:
        owners = {row.series_id for row in db.query(Issue.series_id).filter(Issue.id.in_(body.issue_ids or [-1]))}
        if owners:
            tasks.library_changed(*owners)
    return {"ok": True}


# Search: automatic and interactive ----------------------------------------------------
@router.post("/series/{series_id}/search")
def search_series_now(series_id: int, db: Session = Depends(get_db), _: User = admin_dep):
    """Automatic search: find and start downloads for every monitored issue of the series."""
    _or_404(db.get(Series, series_id), "Series")
    return _upstream(tasks.search_now, series_id)


@router.post("/issues/{issue_id}/search")
def search_issue_now(issue_id: int, db: Session = Depends(get_db), _: User = admin_dep):
    """Automatic search for one issue, monitored or not."""
    issue = _or_404(db.get(Issue, issue_id), "Issue")
    return _upstream(tasks.search_now, issue.series_id, issue.id)


@router.get("/series/{series_id}/releases")
def series_releases(series_id: int, issue_id: int | None = None, indexers_too: bool = True,
                    db: Session = Depends(get_db), _: User = admin_dep):
    """Choose a release, torrents only: every release for a series or one issue.

    'local' are ready to grab: files in loaded packs. 'indexer' are torrents found now;
    loading one makes its files appear as local. Suwayomi has its own tab and endpoints.
    """
    series = _or_404(db.get(Series, series_id), "Series")
    issue = _or_404(db.get(Issue, issue_id), "Issue") if issue_id else None
    settings = get_settings(db)
    profile = engine.profile_for(db, series)
    cov = engine.coverage(db, series, include_pending=True)
    numbers = {i.id: i.number for i in series.issues}
    local, errors = [], []

    def covers(ids) -> str:
        found = sorted((n for n in (numbers.get(i) for i in ids) if n), key=lambda n: (sort_key(n) is None, sort_key(n) or 0))
        if not found:
            return "contents not set"
        return f"#{found[0]}" if len(found) == 1 else f"#{found[0]} to #{found[-1]} ({len(found)})"

    for c in torrent_packs.candidates(db, series):
        if issue and issue.id not in c.issue_ids:
            continue
        tf = db.get(TorrentFile, int(c.ref))
        rank = profile.rank(c.format)
        local.append({"source": "pack", "ref": c.ref, "title": c.title.split("/")[-1], "from": tf.torrent.name,
                      "format": c.format, "size": tf.size, "covers": covers(c.issue_ids), "issue_id": c.issue_id,
                      "improves": any(cov.get(i, -1) < rank for i in c.issue_ids)})
    local.sort(key=lambda r: (-profile.rank(r["format"]), r["title"]))

    found = []
    if indexers_too and db.query(Indexer).filter_by(enabled=True).count():
        releases, indexer_errors = indexers.search(db, indexers.queries(series, issue.number if issue else None))
        errors += indexer_errors
        loaded = {t.infohash for t in db.query(Torrent).filter(Torrent.state != "gone")}
        for r in releases:
            info = indexers.read(series, r.title)
            holds = None  # for one issue: yes, no, or None when the title does not settle it
            if info and issue:
                if issue.id in indexers.issues_in(series, info):
                    holds = True
                elif not info.volumes:
                    holds = False
            found.append(indexers.release_dict(r) | {"loaded": r.infohash in loaded, "matches": info is not None,
                                                     "contains": info.label() if info else None, "holds": holds})
        order = {True: 0, None: 1, False: 2}
        found.sort(key=lambda r: (not r["matches"], order[r["holds"]], ", colored" in (r["contains"] or ""), -(r["seeders"] or 0)))
        found = found[:150]
    return {"local": local, "indexer": found, "errors": errors,
            "has_indexers": db.query(Indexer).filter_by(enabled=True).count() > 0,
            "has_client": bool(settings["qbit_url"])}


class GrabBody(BaseModel):
    series_id: int
    source: str  # pack | suwayomi
    ref: str
    issue_id: int | None = None


@router.post("/releases/grab")
def grab_release(body: GrabBody, db: Session = Depends(get_db), _: User = admin_dep):
    """Manual grab: download this release, whatever the automatic search would have chosen."""
    series = _or_404(db.get(Series, body.series_id), "Series")
    settings = get_settings(db)
    if db.query(Grab).filter_by(source=body.source, ref=body.ref, status="pending").count():
        raise HTTPException(409, "This release is downloading already")
    with _exclusive():
        if body.source == "pack":
            match = next((c for c in torrent_packs.candidates(db, series) if c.ref == body.ref), None)
            if not match:
                raise HTTPException(404, "This file is no longer available in a loaded pack")
            _upstream(torrent_packs.grab, db, _qbit(db), series, match)
        elif body.source == "suwayomi":
            issue = _or_404(db.get(Issue, body.issue_id or 0), "Issue")
            cand = engine.Candidate("suwayomi", body.ref, "issue", frozenset([issue.id]),
                                    title=f"chapter {issue.number}", issue_id=issue.id)
            _upstream(suwayomi.grab, db, suwayomi.from_settings(settings), series, [cand])
        else:
            raise HTTPException(422, "Source must be pack or suwayomi")
        db.commit()
    return {"ok": True}


@router.get("/wanted")
def wanted(db: Session = Depends(get_db), _: User = admin_dep):
    """Ticked issues of monitored series that are not on disk, and better formats that could replace files."""
    missing_rows, upgrade_rows = [], []
    qb_set = bool(get_settings(db)["qbit_url"])
    for series in db.query(Series).filter(Series.monitored.is_(True)).order_by(Series.title):
        ticked = [i for i in series.issues if i.monitored]
        if not ticked:
            continue
        cov = engine.coverage(db, series)
        pending = engine.coverage(db, series, include_pending=True)
        head = {"series_id": series.id, "title": series.title, "year": series.year, "kind": series.kind}
        missing = sorted((i for i in ticked if cov[i.id] == -1), key=lambda i: (i.sort is None, i.sort or 0))
        if missing:
            stamp = db.get(SeriesSearch, series.id)
            missing_rows.append(head | {
                "missing_count": len(missing), "monitored_count": len(ticked),
                "downloading_count": sum(1 for i in missing if pending[i.id] > -1),
                "numbers": [i.number for i in missing[:40]],
                "last_search": stamp.at.isoformat() if stamp else None})
        profile = engine.profile_for(db, series)
        below = [i for i in ticked if -1 < cov[i.id] < profile.rank(profile.cutoff)] if profile.upgrade else []
        waiting = tasks.upgrades_for(db, series) if qb_set else []
        if below or waiting:
            number = {i.id: i for i in series.issues}
            found = []
            for u in waiting:
                inside = sorted((number[i] for i in u["issue_ids"] if i in number), key=lambda i: i.sort or 0)
                found.append({"title": u["title"], "format": u["format"], "replaces": u["replaces"],
                              "covers": f"#{inside[0].number}" + (f" to #{inside[-1].number}" if len(inside) > 1 else "")})
            upgrade_rows.append(head | {
                "below_count": len(below), "cutoff": profile.cutoff, "available": found,
                "downloading_count": sum(1 for i in below if pending[i.id] > cov[i.id])})
    upgrade_rows.sort(key=lambda r: not r["available"])
    return {"missing": missing_rows, "upgrades": upgrade_rows, "ask": flag(get_settings(db), "ask_before_upgrade"),
            "recycle": flag(get_settings(db), "recycle_superseded")}


@router.post("/series/{series_id}/upgrade")
def upgrade_series(series_id: int, db: Session = Depends(get_db), _: User = admin_dep):
    """Start the better releases found for a series, also when CorgArr is set to ask first."""
    _or_404(db.get(Series, series_id), "Series")
    return _upstream(tasks.search_now, series_id, None, True)


# Editions ------------------------------------------------------------------------
class EditionBody(BaseModel):
    format: str
    title: str
    number: str | None = None
    first_issue: float | None = None  # contents: every issue numbered first..last
    last_issue: float | None = None
    version: str | None = None  # "2-in-1"; left out on an update, the version stays


def _set_range(db: Session, edition: Edition, series: Series, first: float | None, last: float | None) -> None:
    """Set by hand what an edition contains. A range without any issue changes nothing."""
    if first is None or last is None:
        return
    if not any(i.sort is not None and first <= i.sort <= last for i in series.issues):
        raise HTTPException(422, f"This series has nothing from {first:g} to {last:g}")
    metadata.set_edition_range(db, edition, series, first, last)
    edition.by_hand = True


class VolumeEnds(BaseModel):
    last_chapters: list[float]  # the last chapter of volume 1, 2, 3 ...


@router.post("/series/{series_id}/editions/contents")
def set_volume_contents(series_id: int, body: VolumeEnds, db: Session = Depends(get_db), _: User = admin_dep):
    """Set the contents of all single volumes at once: each runs from the end of the one before it."""
    series = _or_404(db.get(Series, series_id), "Series")
    ends = body.last_chapters
    if not ends or any(b <= a for a, b in zip(ends, ends[1:])):
        raise HTTPException(422, "Give the last chapter of each volume in order, each higher than the one before")
    known = sorted(i.sort for i in series.issues if i.sort is not None)
    if not known or ends[-1] > known[-1]:
        raise HTTPException(422, f"The last known chapter is {known[-1]:g}" if known else "This series has no chapters yet")
    for before, end in zip([-1.0, *ends], ends):
        if not any(before < n <= end for n in known):
            raise HTTPException(422, f"The volume that ends at {end:g} would hold no chapter")
    singles = {e.number: e for e in series.editions if e.format == "volume" and not e.version}
    previous = -1.0
    for n, end in enumerate(ends, 1):
        edition = singles.get(str(n))
        if not edition:
            edition = Edition(format="volume", title=f"Vol. {n}", number=str(n))
            series.editions.append(edition)
            db.flush()
        metadata.set_edition_range(db, edition, series, previous + 0.001, end)
        edition.by_hand = True
        previous = end
    db.flush()
    combined.fill(db, series)
    engine.refresh_requests(db, series)
    db.commit()
    tasks.library_changed(series.id)
    return _series_detail(db, series)


@router.post("/series/{series_id}/editions")
def create_edition(series_id: int, body: EditionBody, db: Session = Depends(get_db), _: User = admin_dep):
    series = _or_404(db.get(Series, series_id), "Series")
    if body.format not in FORMATS or body.format == "issue":
        raise HTTPException(422, "Format must be tpb, volume, hardcover or omnibus")
    edition = Edition(format=body.format, title=body.title, number=body.number, version=(body.version or "").strip() or None)
    series.editions.append(edition)
    db.flush()
    _set_range(db, edition, series, body.first_issue, body.last_issue)
    db.flush()
    combined.fill(db, series)
    engine.refresh_requests(db, series)
    db.commit()
    tasks.library_changed(series.id)
    return _series_detail(db, series)


@router.put("/editions/{edition_id}")
def update_edition(edition_id: int, body: EditionBody, db: Session = Depends(get_db), _: User = admin_dep):
    edition = _or_404(db.get(Edition, edition_id), "Edition")
    if body.format not in FORMATS or body.format == "issue":
        raise HTTPException(422, "Format must be tpb, volume, hardcover or omnibus")
    edition.format, edition.title, edition.number = body.format, body.title, body.number
    _set_range(db, edition, edition.series, body.first_issue, body.last_issue)
    db.flush()
    combined.fill(db, edition.series)
    engine.refresh_requests(db, edition.series)
    db.commit()
    tasks.library_changed(edition.series_id)
    return _series_detail(db, edition.series)


@router.post("/editions/{edition_id}/to-issue")
def edition_to_issue(edition_id: int, _: User = admin_dep, _l=lock_dep, db: Session = Depends(get_db)):
    """Repair a file that was filed as a collected edition but is a single issue.

    The edition's file becomes the issue with the edition's number: it is renamed to the
    issue's name and the edition is removed.
    """
    import shutil
    from pathlib import Path

    from ..importer import pipeline
    from ..models import sort_key

    edition = _or_404(db.get(Edition, edition_id), "Edition")
    _library_online(db)
    series = edition.series
    target = sort_key(edition.number)
    issue = next((i for i in series.issues
                  if i.number == edition.number or (target is not None and i.sort == target)), None)
    if not issue:
        raise HTTPException(422, f"This series has no issue {edition.number or '(no number)'}")
    tasks.halt_all(db, db.query(Grab).filter_by(edition_id=edition.id, status="pending").all())
    files = db.query(LibraryFile).filter_by(edition_id=edition.id, recycled=False).all()
    moves = []
    for f in files:
        src = Path(f.path)
        dest = pipeline.library_path(series, issue, None, src.suffix)
        if dest != src and dest.exists():
            raise HTTPException(409, f"{dest.name} already exists")
        moves.append((f, src, dest))
    for f, src, dest in moves:
        if src.exists() and dest != src:
            shutil.move(str(src), str(dest))
        f.path, f.issue_id, f.edition_id, f.format = str(dest), issue.id, None, "issue"
    db.flush()  # the files belong to the issue before anything of the edition's is cleared
    db.query(CollectionEntry).filter_by(edition_id=edition.id).update({"edition_id": None, "issue_id": issue.id})
    db.query(TorrentFile).filter_by(edition_id=edition.id).update({"edition_id": None, "manual": False})
    db.query(Grab).filter_by(edition_id=edition.id).delete()
    db.query(Request).filter_by(edition_id=edition.id).delete()
    db.query(LibraryFile).filter_by(edition_id=edition.id, recycled=True).delete()
    metadata.drop_edition(series, edition)
    series.editions.remove(edition)
    log(db, "import", f"'{edition.title}' is now issue {issue.number} of '{series.title}'")
    db.flush()
    engine.refresh_requests(db, series)
    db.commit()
    return _series_detail(db, series)


@router.delete("/editions/{edition_id}")
def delete_edition(edition_id: int, _: User = admin_dep, _l=lock_dep, db: Session = Depends(get_db)):
    edition = _or_404(db.get(Edition, edition_id), "Edition")
    series = edition.series
    if db.query(LibraryFile).filter_by(edition_id=edition.id, recycled=False).count():
        raise HTTPException(409, "This edition has a file in the library")
    tasks.halt_all(db, db.query(Grab).filter_by(edition_id=edition.id, status="pending").all())
    db.query(TorrentFile).filter_by(edition_id=edition.id).update({"edition_id": None, "manual": True})
    db.query(CollectionEntry).filter_by(edition_id=edition.id).delete()
    db.query(LibraryFile).filter_by(edition_id=edition.id).delete()
    db.query(Grab).filter_by(edition_id=edition.id).delete()
    db.query(Request).filter_by(edition_id=edition.id).delete()
    metadata.drop_edition(series, edition)
    series.editions.remove(edition)
    db.commit()
    return _series_detail(db, series)


# Requests ------------------------------------------------------------------------
class RequestBody(BaseModel):
    series_id: int | None = None
    provider: str | None = None  # request a series that is not in the library yet
    provider_id: str | None = None
    issue_id: int | None = None
    edition_id: int | None = None


def _request(db: Session, r: Request) -> dict:
    """A request with what it asks for by name and, once approved, how it is going."""
    issue = db.get(Issue, r.issue_id) if r.issue_id else None
    edition = db.get(Edition, r.edition_id) if r.edition_id else None
    detail = None
    ids = {issue.id} if issue else set(edition.issue_ids) if edition else {i.id for i in r.series.issues}
    if r.status == "approved":
        cov = engine.coverage(db, r.series)
        pending = engine.coverage(db, r.series, include_pending=True)
        have = sum(1 for i in ids if cov.get(i, -1) >= 0)
        busy = sum(1 for i in ids if pending.get(i, -1) > cov.get(i, -1))
        missing = {i for i in ids if cov.get(i, -1) < 0}
        detail = {"have": have, "of": len(ids), "downloading": busy,
                  "looking": missing <= engine.wanted_ids(r.series),  # an admin can have switched that off
                  # Single issues are on disk and stay: the collected edition itself never comes.
                  "kept": bool(edition and have == len(ids) and not engine.profile_for(db, r.series).upgrade)}
    return {"id": r.id, "user": r.user.username, "series_id": r.series_id, "series": r.series.title, "kind": r.series.kind,
            "cover_url": r.series.cover_url, "year": r.series.year,
            "issue_id": r.issue_id, "edition_id": r.edition_id, "status": r.status, "created": r.created.isoformat(),
            "target": f"#{issue.number}" if issue else edition.title if edition else None, "issues": len(ids), "detail": detail}


def _same_scope(db: Session, r: Request):
    return db.query(Request).filter(Request.series_id == r.series_id, Request.issue_id == r.issue_id,
                                    Request.edition_id == r.edition_id)


def _approve(db: Session, req: Request) -> None:
    """Approving a request ticks what it asks for; the engine does the rest."""
    series = db.get(Series, req.series_id)
    if not series.monitored:
        # Ticks from before the series was switched off must not start with this request, except
        # those of other approved requests. Nor does it say anything about issues to come.
        keep: set[int] = set()
        for r in db.query(Request).filter_by(series_id=series.id, status="approved"):
            edition = db.get(Edition, r.edition_id) if r.edition_id else None
            keep |= {r.issue_id} if r.issue_id else set(edition.issue_ids) if edition else set()
        for issue in series.issues:
            issue.monitored = issue.monitored and issue.id in keep
        series.monitor_new = False
    if req.issue_id:
        targets = [db.get(Issue, req.issue_id)]
    elif req.edition_id:
        targets = db.query(Issue).filter(Issue.id.in_(db.get(Edition, req.edition_id).issue_ids or [-1])).all()
        if not targets:
            raise HTTPException(409, "Set which issues this edition contains first, on the series page")
    else:
        targets = series.issues
        series.monitor_new = True
    series.monitored = True
    for issue in targets:
        issue.monitored = True
    if not series.suwayomi_manga_id and series.link_state in (None, "none"):
        series.link_state, series.link_checked = "wanted", None
    db.query(SeriesSearch).filter_by(series_id=series.id).delete()  # the indexers are asked again for what is new
    req.status = "approved"
    for other in _same_scope(db, req).filter(Request.status == "pending"):
        other.status = "approved"  # others asked for the same thing
    db.flush()
    engine.refresh_requests(db, series)


@router.get("/requests")
def list_requests(db: Session = Depends(get_db), user: User = user_dep):
    """Own requests, or everybody's for an admin. Those waiting for approval come first."""
    query = db.query(Request).order_by(Request.status != "pending", Request.created.desc())
    if user.role != "admin":
        query = query.filter_by(user_id=user.id)
    return [_request(db, r) for r in query]


@router.post("/requests")
def create_request(body: RequestBody, db: Session = Depends(get_db), user: User = user_dep):
    if body.series_id:
        series = _or_404(db.get(Series, body.series_id), "Series")
    elif body.provider and body.provider_id:
        try:
            series = _create_series(db, body.provider, body.provider_id, monitor="none")
        except HTTPException as exc:
            if user.role == "admin":
                raise
            raise HTTPException(exc.status_code, "This series cannot be requested right now. Try again later, or tell an admin.")
    else:
        raise HTTPException(422, "Give series_id, or provider and provider_id")
    if body.issue_id and body.edition_id:
        raise HTTPException(422, "Ask for an issue or an edition, not both")
    if body.issue_id and _or_404(db.get(Issue, body.issue_id), "Issue").series_id != series.id:
        raise HTTPException(422, "Issue is not part of this series")
    if body.edition_id:
        edition = _or_404(db.get(Edition, body.edition_id), "Edition")
        if edition.series_id != series.id:
            raise HTTPException(422, "Edition is not part of this series")
        if not edition.issue_ids:
            raise HTTPException(409, "This edition cannot be requested yet: nobody has set which issues it contains")
    req = Request(user_id=user.id, series_id=series.id, issue_id=body.issue_id, edition_id=body.edition_id, status="pending")
    mine = _same_scope(db, req).filter(Request.user_id == user.id, Request.status.in_(("pending", "approved"))).first()
    # What CorgArr looks for already needs no approval. What an admin has switched off since an
    # approval is theirs to decide again.
    edition = db.get(Edition, body.edition_id) if body.edition_id else None
    targets = {body.issue_id} if body.issue_id else set(edition.issue_ids) if edition else {i.id for i in series.issues}
    cov = engine.coverage(db, series)
    accepted = bool(targets) and {i for i in targets if cov.get(i, -1) == -1} <= engine.wanted_ids(series)
    if mine and (mine.status == "pending" or accepted):
        return _request(db, mine)
    # Asking again reuses the old request, so there is one per person and thing.
    again = mine or _same_scope(db, req).filter(Request.user_id == user.id, Request.status == "denied").first()
    if again:
        req = again
        req.status, req.created = "pending", naive_now()
    db.add(req)
    db.flush()
    if user.role == "admin" or flag(get_settings(db), "auto_approve"):
        _approve(db, req)
    elif accepted:
        req.status = "approved"
        db.flush()
        engine.refresh_requests(db, series)
    else:
        engine.refresh_requests(db, series)  # it may be on disk already
    log(db, "request", f"{user.username} requested '{series.title}'")
    db.commit()
    if req.status == "approved":
        tasks.library_changed(series.id)
    return _request(db, req)


@router.post("/requests/{request_id}/{action}")
def decide_request(request_id: int, action: str, db: Session = Depends(get_db), _: User = admin_dep):
    req = _or_404(db.get(Request, request_id), "Request")
    if action == "approve":
        if req.status not in ("pending", "denied"):
            raise HTTPException(409, "This request is approved already")
        if req.status == "denied" and _same_scope(db, req).filter(
                Request.user_id == req.user_id, Request.status.in_(("pending", "approved"))).count():
            raise HTTPException(409, f"{req.user.username} has asked for this again since; decide on that request")
        _approve(db, req)
    elif action == "deny":
        if req.status != "pending":
            raise HTTPException(409, "Only a waiting request can be denied. To stop an approved one, change the series' monitoring.")
        req.status = "denied"
    else:
        raise HTTPException(404, "Unknown action")
    db.commit()
    if req.status == "approved":
        tasks.library_changed(req.series_id)
    return _request(db, req)


# Torrent packs ---------------------------------------------------------------------
def _qbit(db: Session) -> qbittorrent.QBit:
    qb = qbittorrent.from_settings(get_settings(db))
    if not qb:
        raise HTTPException(422, "Set the qBittorrent URL in Settings first")
    return qb


def _pack(db: Session, t: Torrent) -> dict:
    files = db.query(TorrentFile).filter_by(torrent_id=t.id)
    return {
        "id": t.id, "infohash": t.infohash, "name": t.name or t.infohash, "state": t.state,
        "added": t.added.isoformat(), "file_count": files.count(),
        "matched": files.filter(TorrentFile.issue_id.isnot(None) | TorrentFile.edition_id.isnot(None)).count(),
        "selected": files.filter(TorrentFile.status != "indexed").count(),
        "running": files.filter(TorrentFile.status == "selected").count(),
    }


@router.get("/packs")
def list_packs(db: Session = Depends(get_db), _: User = admin_dep):
    return [_pack(db, t) for t in db.query(Torrent).order_by(Torrent.added.desc())]


@router.post("/packs")
def add_pack(magnet: str | None = Form(default=None), file: UploadFile | None = File(default=None),
                   db: Session = Depends(get_db), _: User = admin_dep):
    """Load a pack into qBittorrent from a magnet link or an uploaded .torrent. Nothing downloads yet."""
    data = file.file.read() if file else None
    if not data and not (magnet or "").startswith("magnet:"):
        raise HTTPException(422, "Give a magnet link or a .torrent file")
    category = get_settings(db)["qbit_category"]
    try:
        torrent = torrent_packs.add_pack(db, _qbit(db), category, magnet=None if data else magnet, torrent=data)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, f"qBittorrent: {safe_error(exc)}")
    return _pack(db, torrent)


@router.get("/packs/{pack_id}/files")
def pack_files(pack_id: int, db: Session = Depends(get_db), _: User = admin_dep):
    torrent = _or_404(db.get(Torrent, pack_id), "Pack")
    issues = {i.id: i for i in db.query(Issue).filter(Issue.id.in_([f.issue_id for f in torrent.files if f.issue_id] or [-1]))}
    editions = {e.id: e for e in db.query(Edition).filter(
        Edition.id.in_([f.edition_id for f in torrent.files if f.edition_id] or [-1]))}

    def label(f: TorrentFile) -> str | None:
        if f.issue_id in issues:
            return f"{issues[f.issue_id].series.title} #{issues[f.issue_id].number}"
        if f.edition_id in editions:
            return f"{editions[f.edition_id].series.title}: {editions[f.edition_id].title}"
        return None

    return [{
        "id": f.id, "path": f.path, "size": f.size, "status": f.status, "progress": f.progress,
        "parsed": {"series": f.parsed_series, "number": f.parsed_number, "year": f.parsed_year, "format": f.parsed_format},
        "issue_id": f.issue_id, "edition_id": f.edition_id, "match": label(f), "manual": f.manual,
    } for f in sorted(torrent.files, key=lambda f: f.path)]


class MatchBody(BaseModel):
    issue_id: int | None = None
    edition_id: int | None = None


@router.put("/packs/files/{file_id}/match")
def set_match(file_id: int, body: MatchBody, _: User = admin_dep, _l=lock_dep, db: Session = Depends(get_db)):
    """Set or clear a file's match by hand."""
    tf = _or_404(db.get(TorrentFile, file_id), "File")
    if body.issue_id and body.edition_id:
        raise HTTPException(422, "Match a file to an issue or an edition, not both")
    if body.issue_id:
        _or_404(db.get(Issue, body.issue_id), "Issue")
    if body.edition_id:
        _or_404(db.get(Edition, body.edition_id), "Edition")
    if tf.status == "imported":
        raise HTTPException(409, "This file is in the library already. Correct it on the series page, or remove it there first.")
    tf.issue_id, tf.edition_id, tf.manual = body.issue_id, body.edition_id, True
    owner = db.get(Issue, body.issue_id) if body.issue_id else db.get(Edition, body.edition_id) if body.edition_id else None
    for g in db.query(Grab).filter(Grab.source == "pack", Grab.ref == str(tf.id), Grab.status != "done").all():
        if owner:  # a download under way is filed by the new match
            g.series_id, g.issue_id, g.edition_id = owner.series_id, body.issue_id, body.edition_id
            g.format = "issue" if body.issue_id else owner.format
        else:
            tasks._halt(db, g)
            db.delete(g)
    db.commit()
    tasks.library_changed()
    return {"ok": True}


@router.delete("/packs/{pack_id}")
def delete_pack(pack_id: int, _: User = admin_dep, _l=lock_dep, db: Session = Depends(get_db)):
    """Forget a pack. The torrent and its data stay in qBittorrent; running downloads from it stop."""
    torrent = _or_404(db.get(Torrent, pack_id), "Pack")
    ids = [str(f.id) for f in torrent.files]
    tasks.halt_all(db, db.query(Grab).filter(Grab.source == "pack", Grab.status == "pending", Grab.ref.in_(ids or ["-"])).all())
    torrent_packs.forget_grabs(db, torrent)
    db.delete(torrent)
    db.commit()
    return {"ok": True}


# Suwayomi --------------------------------------------------------------------------
def _sw(db: Session) -> suwayomi.Suwayomi:
    return suwayomi.from_settings(get_settings(db))


class StoreBody(BaseModel):
    index_url: str


class ExtensionAction(BaseModel):
    pkg_name: str
    action: str  # install | uninstall | update


@router.get("/suwayomi/extensions")
def sw_extensions(db: Session = Depends(get_db), _: User = admin_dep):
    sw = _sw(db)
    return {"stores": _upstream(sw.stores), "extensions": _upstream(sw.extensions)}


@router.post("/suwayomi/stores")
def sw_add_store(body: StoreBody, db: Session = Depends(get_db), _: User = admin_dep):
    _upstream(_sw(db).add_store, body.index_url)
    return {"ok": True}


@router.delete("/suwayomi/stores")
def sw_remove_store(index_url: str, db: Session = Depends(get_db), _: User = admin_dep):
    _upstream(_sw(db).remove_store, index_url)
    return {"ok": True}


@router.post("/suwayomi/extensions")
def sw_extension_action(body: ExtensionAction, db: Session = Depends(get_db), _: User = admin_dep):
    if body.action not in ("install", "uninstall", "update"):
        raise HTTPException(422, "Action must be install, uninstall or update")
    _upstream(_sw(db).update_extension, body.pkg_name, body.action)
    if body.action == "install":
        _look_again(db)
    return {"ok": True}


def _look_again(db: Session) -> None:
    """A source is new or was set up: what was not found before may be on it."""
    db.query(Series).filter(Series.link_state.in_(tuple(tasks.LINK_AGAIN))).update({"link_checked": None})
    db.commit()


@router.get("/suwayomi/sources")
def sw_sources(kind: str | None = None, db: Session = Depends(get_db), _: User = admin_dep):
    """Installed sources with what each is used for. kind keeps those for comics or for manga."""
    return _upstream(suwayomi.sources_for, _sw(db), get_settings(db), kind)


def _source_kinds(db: Session) -> dict[str, str]:
    import json

    try:
        kinds = json.loads(get_settings(db).get("suwayomi_source_kinds") or "{}")
        return kinds if isinstance(kinds, dict) else {}
    except ValueError:
        return {}


@router.post("/series/{series_id}/suwayomi/find")
def sw_find(series_id: int, db: Session = Depends(get_db), _: User = admin_dep):
    """Look for the series on the installed sources now, in the background."""
    series = _or_404(db.get(Series, series_id), "Series")
    if series.suwayomi_manga_id:
        raise HTTPException(409, "This series is linked already")
    if not _upstream(suwayomi.sources_for, _sw(db), get_settings(db), series.kind):
        raise HTTPException(409, f"No source is installed for {'manga' if series.kind == 'manga' else 'comics'}")
    if not series.issues:
        raise HTTPException(409, "Nothing is known to look for: the series has no chapters or issues yet")
    tasks.find_link(series.id)
    return {"ok": True}


class SourceKind(BaseModel):
    kind: str  # comic | manga | both


@router.put("/suwayomi/sources/{source_id}/kind")
def set_source_kind(source_id: str, body: SourceKind, db: Session = Depends(get_db), _: User = admin_dep):
    import json

    if body.kind not in ("comic", "manga", "both"):
        raise HTTPException(422, "Kind must be comic, manga or both")
    kinds = _source_kinds(db)
    if body.kind == "both":
        kinds.pop(source_id, None)
    else:
        kinds[source_id] = body.kind
    set_settings(db, {"suwayomi_source_kinds": json.dumps(kinds)})
    return {"ok": True}


@router.get("/suwayomi/sources/{source_id}/settings")
def read_source_settings(source_id: str, db: Session = Depends(get_db), _: User = admin_dep):
    """What the source itself lets one set, such as a server address or a login."""
    return _upstream(source_settings.read, _sw(db), source_id)


class SourceValues(BaseModel):
    values: dict[str, bool | str | list[str]]


@router.put("/suwayomi/sources/{source_id}/settings")
def save_source_settings(source_id: str, body: SourceValues, db: Session = Depends(get_db), _: User = admin_dep):
    def save() -> dict:
        try:
            return source_settings.save(_sw(db), source_id, body.values)
        except source_settings.Invalid as exc:
            raise HTTPException(422, str(exc))

    out = _upstream(save)
    if out["changed"]:
        suwayomi.forget_chapters()
        _look_again(db)
    return out


@router.post("/suwayomi/sources/{source_id}/test")
def test_source(source_id: str, db: Session = Depends(get_db), _: User = admin_dep):
    """Ask the source for its popular titles, with the settings that are saved."""
    return {"titles": _upstream(_sw(db).popular, source_id)}


def _chapters(db: Session, series: Series) -> list[dict]:
    """The linked source's chapters, each with the library issue it is and whether it is needed."""
    sw = _sw(db)
    by_sort = {i.sort: i for i in series.issues if i.sort is not None}
    cov = engine.coverage(db, series)
    coming = engine.coverage(db, series, include_pending=True)
    busy = {g.ref for g in db.query(Grab).filter_by(source="suwayomi", status="pending", series_id=series.id)}
    rows, seen = [], set()
    for ch in sorted(_upstream(sw.fetch_chapters, series.suwayomi_manga_id), key=lambda c: (c["chapterNumber"], c["sourceOrder"])):
        issue = by_sort.get(suwayomi.issue_number(series, ch))
        duplicate = bool(issue) and issue.id in seen  # another scanlation of a chapter listed above
        if issue:
            seen.add(issue.id)
        rows.append({
            "chapter_id": ch["id"], "name": ch["name"], "number": ch["chapterNumber"], "scanlator": ch.get("scanlator"),
            "issue_id": issue.id if issue else None, "issue_number": issue.number if issue else None,
            "have": bool(issue) and cov.get(issue.id, -1) >= 0, "downloading": str(ch["id"]) in busy, "duplicate": duplicate,
            "coming": bool(issue) and coming.get(issue.id, -1) > cov.get(issue.id, -1),
        })
    return rows


@router.get("/series/{series_id}/suwayomi/chapters")
def sw_chapters(series_id: int, db: Session = Depends(get_db), _: User = admin_dep):
    series = _or_404(db.get(Series, series_id), "Series")
    if not series.suwayomi_manga_id:
        return {"linked": False, "chapters": []}
    return {"linked": True, "chapters": _chapters(db, series)}


class ChapterDownload(BaseModel):
    chapter_ids: list[int] | None = None  # none: every chapter of an issue that is not on disk


@router.post("/series/{series_id}/suwayomi/download")
def sw_download(series_id: int, body: ChapterDownload, db: Session = Depends(get_db), _: User = admin_dep):
    """Download chapters from the linked source: the ones named, or all that are missing."""
    series = _or_404(db.get(Series, series_id), "Series")
    if not series.suwayomi_manga_id:
        raise HTTPException(422, "Link a Suwayomi source first")
    with _exclusive():
        rows = _chapters(db, series)
        if body.chapter_ids is None:
            chosen = [r for r in rows if r["issue_id"] and not r["have"] and not r["duplicate"] and not r["coming"]]
        else:
            chosen = [r for r in rows if r["chapter_id"] in set(body.chapter_ids)]
            if any(not r["issue_id"] for r in chosen):
                raise HTTPException(422, "A chosen chapter matches no issue of this series. Refresh the metadata first.")
        chosen = [r for r in chosen if not r["downloading"]]
        cands = [engine.Candidate("suwayomi", str(r["chapter_id"]), "issue", frozenset([r["issue_id"]]),
                                  title=r["name"], issue_id=r["issue_id"]) for r in chosen]
        _upstream(suwayomi.grab, db, _sw(db), series, cands)
        db.commit()
    return {"queued": len(cands)}


@router.get("/suwayomi/search")
def sw_search(source: str, q: str, db: Session = Depends(get_db), _: User = admin_dep):
    return _upstream(_sw(db).search, source, q)


# Library import ----------------------------------------------------------------------
@router.get("/import/folders")
def import_folders(db: Session = Depends(get_db), _: User = admin_dep):
    """Files in the library folder that CorgArr does not manage yet, grouped for matching."""
    titles = {s.id: s.title for s in db.query(Series)}
    return {"skipped": library_import.skipped_report(db), "rows": [{
        "folder_id": library_import.folder_id(r.folder), "folder": library_import.display(r.folder),
        "key": r.key, "title": r.title, "kind": r.kind, "year": r.year,
        "file_count": len(r.files), "sample": [library_import.display(f) for f in r.files[:3]],
        "series_id": r.series_id, "series": titles.get(r.series_id),
    } for r in library_import.scan(db)]}


@router.get("/import/suggest")
def import_suggest(title: str, kind: str = "comic", year: int | None = None,
                   db: Session = Depends(get_db), user: User = admin_dep):
    """Metadata matches for a folder, best first: same name, then closest first year."""
    # File names often carry curly quotes ("Li\u2019l"); metadata sites index the straight ones.
    title = title.translate({0x2019: "'", 0x2018: "'", 0x201C: '"', 0x201D: '"'})
    found = search(q=title, kind=kind, db=db, user=user)
    want = set(normalize(title).split())

    def score(r: dict) -> tuple:
        # Share of words in common, whatever their order: "Absolute Batman Annual 2025"
        # is "Absolute Batman 2025 Annual". Ties go to the closest first year.
        have = set(normalize(r["title"]).split())
        overlap = len(want & have) / max(len(want | have), 1)
        gap = abs((r["year"] or 0) - year) if year and r["year"] else 99
        return (-overlap, gap)

    found["results"].sort(key=score)
    found["results"] = found["results"][:20]
    return found


class ImportBody(BaseModel):
    folder_id: str
    key: str
    series_id: int | None = None
    provider: str | None = None
    provider_id: str | None = None
    monitor: bool = False
    dry_run: bool = True
    as_issues: bool = False  # read every numbered file as a single issue


@router.post("/import")
def import_row(body: ImportBody, db: Session = Depends(get_db), _: User = admin_dep):
    """Move one folder's files into a series. dry_run returns the plan and moves nothing."""
    if body.series_id:
        series = _or_404(db.get(Series, body.series_id), "Series")
    elif body.provider and body.provider_id:
        # A preview shows what would happen; it must not add the series.
        series = _create_series(db, body.provider, body.provider_id, monitor="none", commit=not body.dry_run)
    else:
        raise HTTPException(422, "Give series_id, or provider and provider_id")
    try:
        folder = library_import.folder_from_id(body.folder_id)
        to_cbz = flag(get_settings(db), "convert_to_cbz")
        result = library_import.run(db, series, folder, body.key, body.dry_run, to_cbz, body.as_issues)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    if body.dry_run:
        db.rollback()
    else:
        if body.monitor:
            series.monitored = series.monitor_new = True
            for issue in series.issues:
                issue.monitored = True
            db.commit()
        tasks.library_changed()
    return result


class CollectionImport(BaseModel):
    folder_id: str
    name: str
    dry_run: bool = True
    # Per file: the library series it belongs to, or null to keep it as the collection's own file.
    # Files not named here are matched automatically.
    matches: dict[str, int | None] = {}


@router.post("/import/collection")
def import_as_collection(body: CollectionImport, db: Session = Depends(get_db), _: User = admin_dep):
    """Import a whole folder as one collection, in file-name order. dry_run returns the plan."""
    try:
        folder = library_import.folder_from_id(body.folder_id)
        to_cbz = flag(get_settings(db), "convert_to_cbz")
        result = library_import.import_collection(db, folder, body.name, body.dry_run, to_cbz, body.matches)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    if not body.dry_run:
        tasks.library_changed()
    return result


# Collections -------------------------------------------------------------------------
def _entry(db: Session, e: CollectionEntry, cov_cache: dict) -> dict:
    """An entry with what it points at and whether it can be read now."""
    from pathlib import Path

    linked, have, series_id = None, False, None
    if e.issue_id and (issue := db.get(Issue, e.issue_id)):
        series_id = issue.series_id
        linked = f"{issue.series.title} #{issue.number}"
        if series_id not in cov_cache:
            cov_cache[series_id] = engine.coverage(db, issue.series)
        have = cov_cache[series_id].get(issue.id, -1) >= 0
    elif e.edition_id and (edition := db.get(Edition, e.edition_id)):
        series_id = edition.series_id
        linked = f"{edition.series.title}: {edition.title}"
        have = db.query(LibraryFile).filter_by(edition_id=edition.id, recycled=False).count() > 0
    elif e.path:
        have = Path(e.path).is_file()
    return {"id": e.id, "position": e.position, "title": e.title, "linked": linked, "series_id": series_id,
            "file": Path(e.path).name if e.path else None, "have": have}


def _collection(db: Session, c: Collection, detail: bool = False) -> dict:
    cache: dict = {}
    entries = [_entry(db, e, cache) for e in c.entries]
    out = {"id": c.id, "name": c.name, "entry_count": len(entries), "have_count": sum(e["have"] for e in entries)}
    if detail:
        out["entries"] = entries
    return out


def _renumber(c: Collection) -> None:
    for n, entry in enumerate(sorted(c.entries, key=lambda e: e.position), 1):
        entry.position = n


class CollectionBody(BaseModel):
    name: str


class EntryBody(BaseModel):
    issue_id: int | None = None
    edition_id: int | None = None
    title: str | None = None


class EntryPatch(BaseModel):
    title: str | None = None
    move: int | None = None  # the position to move the entry to


@router.get("/collections")
def list_collections(db: Session = Depends(get_db), _: User = user_dep):
    return [_collection(db, c) for c in db.query(Collection).order_by(Collection.name)]


@router.post("/collections")
def create_collection(body: CollectionBody, db: Session = Depends(get_db), _: User = admin_dep):
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "Give the collection a name")
    if db.query(Collection).filter_by(name=name).first():
        raise HTTPException(409, "A collection with this name exists")
    collection = Collection(name=name)
    db.add(collection)
    db.commit()
    return _collection(db, collection, detail=True)


@router.get("/collections/{collection_id}")
def get_collection(collection_id: int, db: Session = Depends(get_db), _: User = user_dep):
    return _collection(db, _or_404(db.get(Collection, collection_id), "Collection"), detail=True)


@router.patch("/collections/{collection_id}")
def rename_collection(collection_id: int, body: CollectionBody, db: Session = Depends(get_db), _: User = admin_dep):
    collection = _or_404(db.get(Collection, collection_id), "Collection")
    name = body.name.strip()
    other = db.query(Collection).filter_by(name=name).first()
    if not name or (other and other.id != collection.id):
        raise HTTPException(409, "Choose a name no other collection has")
    collection.name = name
    db.commit()
    return _collection(db, collection, detail=True)


@router.delete("/collections/{collection_id}")
def delete_collection(collection_id: int, db: Session = Depends(get_db), _: User = admin_dep):
    """Forget a collection. Its files stay on disk and its linked issues stay in the library."""
    db.delete(_or_404(db.get(Collection, collection_id), "Collection"))
    db.commit()
    return {"ok": True}


@router.post("/collections/{collection_id}/entries")
def add_entry(collection_id: int, body: EntryBody, db: Session = Depends(get_db), _: User = admin_dep):
    """Add an issue or edition of the library as the collection's next step."""
    collection = _or_404(db.get(Collection, collection_id), "Collection")
    if bool(body.issue_id) == bool(body.edition_id):
        raise HTTPException(422, "Give one issue or one edition")
    if body.issue_id:
        issue = _or_404(db.get(Issue, body.issue_id), "Issue")
        title = body.title or f"{issue.series.title} #{issue.number}"
    else:
        edition = _or_404(db.get(Edition, body.edition_id), "Edition")
        title = body.title or f"{edition.series.title}: {edition.title}"
    collection.entries.append(CollectionEntry(position=len(collection.entries) + 1, title=title,
                                              issue_id=body.issue_id, edition_id=body.edition_id))
    db.commit()
    return _collection(db, collection, detail=True)


@router.patch("/collections/entries/{entry_id}")
def patch_entry(entry_id: int, body: EntryPatch, db: Session = Depends(get_db), _: User = admin_dep):
    entry = _or_404(db.get(CollectionEntry, entry_id), "Entry")
    collection = entry.collection
    if body.title is not None and body.title.strip():
        entry.title = body.title.strip()
    if body.move is not None:
        order = sorted(collection.entries, key=lambda e: e.position)
        order.remove(entry)
        order.insert(max(0, min(body.move - 1, len(order))), entry)
        for n, item in enumerate(order, 1):
            item.position = n
    db.commit()
    db.refresh(collection)
    return _collection(db, collection, detail=True)


@router.delete("/collections/entries/{entry_id}")
def delete_entry(entry_id: int, db: Session = Depends(get_db), _: User = admin_dep):
    """Take a step out of a collection. A file of its own stays on disk."""
    entry = _or_404(db.get(CollectionEntry, entry_id), "Entry")
    collection = entry.collection
    collection.entries.remove(entry)
    db.flush()
    _renumber(collection)
    db.commit()
    db.refresh(collection)
    return _collection(db, collection, detail=True)


@router.get("/collections/{collection_id}/cbl")
def collection_cbl(collection_id: int, db: Session = Depends(get_db), _: User = user_dep):
    """The collection as a ComicRack reading list (.cbl), which Komga and Kavita import."""
    from xml.sax.saxutils import quoteattr

    collection = _or_404(db.get(Collection, collection_id), "Collection")
    books = []
    for e in collection.entries:
        if e.issue_id and (issue := db.get(Issue, e.issue_id)):
            series, number, year = issue.series.title, issue.number, issue.series.year
        elif e.edition_id and (edition := db.get(Edition, e.edition_id)):
            series, number, year = edition.series.title, edition.number or "1", edition.series.year
        else:  # the entry's own file sits in a folder named after the collection, numbered by position
            series, number, year = collection.name, str(e.position), None
        attrs = f"Series={quoteattr(series)} Number={quoteattr(str(number))}"
        if year:
            attrs += f' Volume="{year}" Year="{year}"'
        books.append(f"    <Book {attrs} />")
    xml = ('<?xml version="1.0" encoding="utf-8"?>\n<ReadingList xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
           'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">\n'
           f"  <Name>{escape(collection.name)}</Name>\n  <Books>\n" + "\n".join(books) + "\n  </Books>\n  <Matchers />\n</ReadingList>\n")
    safe = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in collection.name).strip() or "collection"
    plain = safe if safe.isascii() else "collection"  # headers are Latin-1; browsers read the second form
    return Response(xml, media_type="application/xml",
                    headers={"Content-Disposition": f"attachment; filename=\"{plain}.cbl\"; filename*=UTF-8''{quote(safe)}.cbl"})


# Indexers ----------------------------------------------------------------------------
class IndexerBody(BaseModel):
    name: str
    kind: str  # torznab | nyaa
    url: str
    api_key: str = ""
    categories: str = ""
    enabled: bool = True


def _indexer(i: Indexer) -> dict:
    return {"id": i.id, "name": i.name, "kind": i.kind, "url": i.url, "api_key": MASK if i.api_key else "",
            "categories": i.categories, "enabled": i.enabled}


def _check_indexer(body: IndexerBody):
    from urllib.parse import parse_qs, urlsplit

    body.url = body.url.strip()
    if "://" not in body.url:
        body.url = ("https://" if "nyaa" in body.url else "http://") + body.url
    parts = urlsplit(body.url)
    if (parts.hostname or "").removeprefix("www.") == "nyaa.si":
        # Pasted as Torznab, or as the full RSS link: keep the site and the category it names.
        category = parse_qs(parts.query).get("c", [""])[0]
        if body.kind != "nyaa" or category:
            body.categories = category or "3_1"
        body.kind, body.url, body.api_key = "nyaa", "https://nyaa.si", ""
    if body.kind not in ("torznab", "nyaa"):
        raise HTTPException(422, "Kind must be torznab or nyaa")
    if not body.url.startswith(("http://", "https://")):
        raise HTTPException(422, "The address must start with http:// or https://")


@router.get("/indexers")
def list_indexers(db: Session = Depends(get_db), _: User = admin_dep):
    return [_indexer(i) for i in db.query(Indexer).order_by(Indexer.id)]


@router.post("/indexers")
def create_indexer(body: IndexerBody, db: Session = Depends(get_db), _: User = admin_dep):
    _check_indexer(body)
    indexer = Indexer(**body.model_dump())
    db.add(indexer)
    db.commit()
    return _indexer(indexer)


@router.put("/indexers/{indexer_id}")
def update_indexer(indexer_id: int, body: IndexerBody, db: Session = Depends(get_db), _: User = admin_dep):
    _check_indexer(body)
    indexer = _or_404(db.get(Indexer, indexer_id), "Indexer")
    values = body.model_dump()
    if values["api_key"] == MASK:
        values.pop("api_key")
    for key, value in values.items():
        setattr(indexer, key, value)
    db.commit()
    return _indexer(indexer)


@router.delete("/indexers/{indexer_id}")
def delete_indexer(indexer_id: int, db: Session = Depends(get_db), _: User = admin_dep):
    db.delete(_or_404(db.get(Indexer, indexer_id), "Indexer"))
    db.commit()
    return {"ok": True}


@router.post("/indexers/{indexer_id}/test")
def test_indexer(indexer_id: int, db: Session = Depends(get_db), _: User = admin_dep):
    indexer = _or_404(db.get(Indexer, indexer_id), "Indexer")
    found = _upstream(indexers.search_one, indexer, "batman" if indexer.kind == "torznab" else "manga")
    return {"result": f"OK, {len(found)} result(s) for a test search"}


@router.get("/indexers/search")
def search_indexers(q: str, db: Session = Depends(get_db), _: User = admin_dep):
    found, errors = indexers.search(db, q)
    loaded = {t.infohash for t in db.query(Torrent).filter(Torrent.state != "gone")}
    return {"results": [indexers.release_dict(r) | {"loaded": r.infohash in loaded} for r in found[:150]], "errors": errors}


class LoadBody(BaseModel):
    indexer_id: int
    guid: str


@router.post("/indexers/load")
def load_release(body: LoadBody, db: Session = Depends(get_db), _: User = admin_dep):
    """Load a release from the last search into qBittorrent as a pack."""
    release = indexers.recent(body.indexer_id, body.guid)
    if not release:
        raise HTTPException(404, "Search again: this result is no longer cached")
    torrent = _upstream(indexers.load, db, _qbit(db), get_settings(db)["qbit_category"], release)
    return _pack(db, torrent)


# Queue, history, tasks -----------------------------------------------------------------
@router.get("/queue")
def queue(db: Session = Depends(get_db), _: User = admin_dep):
    """Downloads under way or failed. Finished ones are in History."""
    rows = db.query(Grab).filter(Grab.status.in_(("pending", "failed"))).order_by(Grab.status, Grab.created.desc()).limit(500).all()
    day_ago = naive_now() - timedelta(days=1)
    out = []
    for g in rows:
        issue = db.get(Issue, g.issue_id) if g.issue_id else None
        edition = db.get(Edition, g.edition_id) if g.edition_id else None
        series = db.get(Series, g.series_id)
        out.append({"id": g.id, "source": g.source, "title": g.title, "format": g.format, "status": g.status,
                    "progress": g.progress, "error": g.error, "created": g.created.isoformat(),
                    "series_id": g.series_id, "series": series.title if series else None,
                    "target": f"#{issue.number}" if issue else edition.title if edition else None,
                    "issues": 1 if issue else len(edition.issue_ids) if edition else 0,
                    "stuck": g.status == "pending" and g.moved is not None and g.moved < day_ago})
    return out


def _grab_or_404(db: Session, grab_id: int, *states: str) -> Grab:
    g = _or_404(db.get(Grab, grab_id), "Download")
    if g.status not in states:
        raise HTTPException(409, "This download has changed since the page was loaded")
    return g


@router.post("/queue/retry-failed")
def retry_failed(_: User = admin_dep):
    return _upstream(tasks.retry_all)


@router.post("/queue/{grab_id}/{action}")
def queue_action(grab_id: int, action: str, db: Session = Depends(get_db), _: User = admin_dep):
    """retry: the same release again. block: never this release, look for another. stop: give up on it."""
    if action == "retry":
        _grab_or_404(db, grab_id, "failed")
        _upstream(tasks.retry_grab, grab_id)
        return {"ok": True}
    if action == "block":
        _grab_or_404(db, grab_id, "failed", "pending")
        return _upstream(tasks.block_grab, grab_id)
    if action == "stop":
        _grab_or_404(db, grab_id, "failed", "pending")
        _upstream(tasks.stop_grab, grab_id)
        return {"ok": True}
    raise HTTPException(404, "Unknown action")


@router.get("/blocked")
def list_blocked(db: Session = Depends(get_db), _: User = admin_dep):
    titles = {s.id: s.title for s in db.query(Series)}
    return [{"id": b.id, "title": b.title, "source": b.source, "reason": b.reason, "series_id": b.series_id if b.series_id in titles else None,
             "series": titles.get(b.series_id), "created": b.created.isoformat()} for b in db.query(Blocked).order_by(Blocked.id.desc())]


@router.delete("/blocked/{blocked_id}")
def unblock(blocked_id: int, db: Session = Depends(get_db), _: User = admin_dep):
    b = _or_404(db.get(Blocked, blocked_id), "Entry")
    series_id = b.series_id
    db.delete(b)
    db.commit()
    if series_id:
        tasks.library_changed(series_id)
    return {"ok": True}


@router.get("/notices")
def get_notices(db: Session = Depends(get_db), _: User = admin_dep):
    return notice_board.summary(db)


@router.get("/history")
def history(event: str | None = None, db: Session = Depends(get_db), _: User = admin_dep):
    query = db.query(History).order_by(History.id.desc())
    rows = (query.filter_by(event=event) if event else query).limit(200)
    return [{"id": h.id, "at": h.at.isoformat(), "event": h.event, "message": h.message} for h in rows]


@router.get("/tasks")
def job_states(_: User = admin_dep):
    return tasks.jobs


@router.post("/tasks/{name}")
def run_task(name: str, _: User = admin_dep):
    """Start a job in the background; GET /tasks tells how it is going."""
    if name not in tasks.JOBS:
        raise HTTPException(404, "Unknown task")
    return tasks.start_job(name)
