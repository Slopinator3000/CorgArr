"""Move finished downloads into the library, rename them, and handle format upgrades."""
import os
import re
import shutil
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from sqlalchemy.orm import Session

from ..config import env, flag
from ..decision import engine
from ..models import Edition, Issue, LibraryFile, Series, log
from ..parsing import filename
from . import convert

FORMAT_LABEL = {"tpb": "TPB", "volume": "Vol", "hardcover": "HC", "omnibus": "Omnibus"}


def _safe(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip(" .") or "Unknown"


def _pad(number: str | None, width: int) -> str:
    if number is None:
        return ""
    whole, _, frac = number.partition(".")
    return (whole.zfill(width) if whole.isdigit() else whole) + (f".{frac}" if frac else "")


def library_path(series: Series, issue: Issue | None, edition: Edition | None, ext: str) -> Path:
    """Komga/Kavita-friendly layout: one folder per series."""
    title = _safe(series.title)
    folder = f"{title} ({series.year})" if series.year else title
    root = env.library_dir / ("manga" if series.kind == "manga" else "comics") / folder
    if edition:
        number = f" v{_pad(edition.number, 2)}" if edition.number else f" - {_safe(edition.title)}"
        tag = "" if edition.format == "volume" else f" ({FORMAT_LABEL.get(edition.format, edition.format)})"
        name = f"{title}{number}{tag}"
    elif series.kind == "manga":
        name = f"{title} c{_pad(issue.number, 3)}"
    else:
        name = f"{title} #{_pad(issue.number, 3)}"
    ext = ext.lower()
    return root / f"{name}{filename.COMIC_EXTENSION.get(ext, ext)}"


def comicinfo_xml(series: Series, issue: Issue | None, edition: Edition | None) -> str:
    fields = {"Series": series.title, "Publisher": series.publisher}
    if issue:
        fields["Number"], fields["Title"] = issue.number, issue.title
        if issue.release_date:
            fields["Year"] = issue.release_date[:4]
    if edition:
        fields["Volume"], fields["Title"] = edition.number, edition.title
    if series.kind == "manga":
        fields["Manga"] = "Yes"
    body = "".join(f"  <{k}>{escape(str(v))}</{k}>\n" for k, v in fields.items() if v)
    return f'<?xml version="1.0" encoding="utf-8"?>\n<ComicInfo>\n{body}</ComicInfo>\n'


def _add_comicinfo(path: Path, xml: str) -> None:
    if path.suffix.lower() != ".cbz":
        return
    try:
        with zipfile.ZipFile(path, "a") as z:
            if not any(n.lower() == "comicinfo.xml" for n in z.namelist()):
                z.writestr("ComicInfo.xml", xml)
    except zipfile.BadZipFile:
        pass


def _place(src: Path, dest: Path) -> bool:
    """Hardlink src to dest, copying when that is not possible. Returns True for a hardlink."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    try:
        os.link(src, dest)
        return True
    except OSError:
        shutil.copy2(src, dest)
        return False


def register(db: Session, settings: dict[str, str], series: Series, issue: Issue | None, edition: Edition | None,
             path: Path, fmt: str, source: str, write_comicinfo: bool) -> LibraryFile:
    """Record a file that is already at its library path, then apply upgrade rules."""
    if write_comicinfo:
        _add_comicinfo(path, comicinfo_xml(series, issue, edition))
    row = db.query(LibraryFile).filter_by(path=str(path)).first() or LibraryFile(path=str(path))
    row.issue_id, row.edition_id = (issue.id if issue else None), (edition.id if edition else None)
    row.format, row.source, row.size, row.recycled = fmt, source, path.stat().st_size, False
    db.add(row)
    db.flush()
    log(db, "import", f"Imported {path.name}")
    if edition and flag(settings, "recycle_superseded"):
        recycle(db, engine.superseded_files(db, edition, engine.profile_for(db, series)))
    engine.refresh_requests(db, series)
    return row


def import_file(db: Session, settings: dict[str, str], src: Path, series: Series, issue: Issue | None,
                edition: Edition | None, fmt: str, source: str) -> LibraryFile:
    """Bring a finished download into the library.

    Torrent files are hardlinked so they keep seeding. A hardlinked file shares its data
    with the seeding copy, so ComicInfo.xml is only written into real copies.
    """
    if not src.is_file():
        raise FileNotFoundError(f"{src} not found. Check the qBittorrent path mapping in Settings.")
    zipped = convert.is_archive(src) and convert.is_zip(src)
    if flag(settings, "convert_to_cbz") and convert.is_archive(src) and not zipped:
        # Build a CBZ in the library; the download stays as it is and keeps seeding.
        dest = library_path(series, issue, edition, ".cbz")
        if dest.exists():
            dest.unlink()
        try:
            convert.to_cbz(src, dest)
            return register(db, settings, series, issue, edition, dest, fmt, source, write_comicinfo=True)
        except convert.ConvertError as exc:
            log(db, "error", f"Kept {src.name} in its own format: {exc}")
    # A ZIP under any name is already CBZ content.
    dest = library_path(series, issue, edition, ".cbz" if zipped else src.suffix)
    linked = _place(src, dest)
    return register(db, settings, series, issue, edition, dest, fmt, source, write_comicinfo=not linked)


def recycle(db: Session, files: list[LibraryFile]) -> None:
    """Move superseded files to <library>/.recycle. Nothing is deleted."""
    bin_dir = env.library_dir / ".recycle"
    for f in files:
        src = Path(f.path)
        if src.exists():
            bin_dir.mkdir(parents=True, exist_ok=True)
            target = bin_dir / src.name
            n = 1
            while target.exists():
                target = bin_dir / f"{src.stem} ({n}){src.suffix}"
                n += 1
            shutil.move(str(src), target)
            f.path = str(target)
        f.recycled = True
        log(db, "upgrade", f"Recycled {src.name}: a better format now covers it")


def forget_missing(db: Session) -> int:
    """Drop records of library files that are no longer on disk (moved or deleted by hand)."""
    try:
        if not any(env.library_dir.iterdir()):
            return 0  # an empty library folder means the share is not mounted, not that all is gone
    except OSError:
        return 0
    records = db.query(LibraryFile).filter(LibraryFile.recycled.is_(False)).all()
    gone = []
    for record in records:
        try:
            if not Path(record.path).exists():
                gone.append(record)
        except OSError:
            pass
    if len(records) > 10 and len(gone) > len(records) / 2:
        log(db, "error", f"Library scan: {len(gone)} of {len(records)} files look missing. "
                         "Nothing was removed; check that the library share is mounted.")
        return 0
    for record in gone:
        log(db, "scan", f"File is gone, record removed: {Path(record.path).name}")
        db.delete(record)
    db.flush()
    return len(gone)


def scan_library(db: Session, settings: dict[str, str]) -> int:
    """Pick up files already in the library folder that the database does not know."""
    from ..parsing import filename, matcher

    removed = forget_missing(db)
    known = {f.path for f in db.query(LibraryFile.path)}
    added = 0
    for path in env.library_dir.rglob("*"):
        if ".recycle" in path.parts or not path.is_file() or str(path) in known:
            continue
        try:
            str(path).encode("utf-8")
        except UnicodeEncodeError:
            continue  # a name that is not UTF-8 cannot be stored; the Import page renames such files
        parsed = filename.parse(path.relative_to(env.library_dir).as_posix())
        if not parsed:
            continue
        issue, edition = matcher.match(db, parsed)
        if not (issue or edition):
            continue
        fmt = edition.format if edition else "issue"
        db.add(LibraryFile(path=str(path), issue_id=issue.id if issue else None,
                           edition_id=edition.id if edition else None, format=fmt,
                           source="scan", size=path.stat().st_size))
        added += 1
    db.flush()
    for series in db.query(Series):
        engine.refresh_requests(db, series)
    if added:
        log(db, "scan", f"Library scan found {added} file(s)")
    db.commit()
    return added
