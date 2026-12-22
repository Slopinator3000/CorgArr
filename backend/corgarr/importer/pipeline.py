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
from ..models import Edition, Issue, LibraryFile, Series, TorrentFile, log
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
        tag = f" ({edition.version})" if edition.version else "" if edition.format == "volume" else f" ({FORMAT_LABEL.get(edition.format, edition.format)})"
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


MARKER = ".corgarr-library"  # sits in the library's root; an unmounted share does not have it


class LibraryOffline(ValueError):
    pass


def require_library(db: Session) -> None:
    """Raise LibraryOffline unless the library folder is the real one.

    When a network share drops, its mount point is left behind as an ordinary empty folder.
    Writing there hides files once the share returns, and every file seems to be gone. The
    marker file tells the two apart. A library from before the marker gets one as soon as
    any file on record is seen in place.
    """
    root = env.library_dir
    try:
        if (root / MARKER).is_file():
            return
        records = [r.path for r in db.query(LibraryFile.path).filter(LibraryFile.recycled.is_(False))]
        if records and not any(Path(path).is_file() for path in records):
            raise LibraryOffline(
                f"The library folder has none of its {len(records)} files, so its share looks offline. Nothing was changed. "
                f"If the files really are gone, put an empty file named {MARKER} in the library folder.")
        root.mkdir(parents=True, exist_ok=True)
        (root / MARKER).write_text("CorgArr uses this file to tell that the library share is mounted. Keep it.\n")
    except OSError as exc:
        raise LibraryOffline(f"The library folder cannot be used: {exc.strerror or exc}")


def staging_path(dest: Path) -> Path:
    """Where a new file is put together, in the folder it will end up in."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    path = dest.with_name(f".{dest.name}.part")
    path.unlink(missing_ok=True)
    return path


def _to_bin(path: Path) -> Path:
    """Move a file to <library>/.recycle under a free name. Returns where it went."""
    bin_dir = env.library_dir / ".recycle"
    bin_dir.mkdir(parents=True, exist_ok=True)
    target, n = bin_dir / path.name, 1
    while target.exists():
        target = bin_dir / f"{path.stem} ({n}){path.suffix}"
        n += 1
    shutil.move(str(path), target)
    return target


def install(db: Session, settings: dict[str, str], series: Series, issue: Issue | None, edition: Edition | None,
            staged: Path, dest: Path, fmt: str, source: str, own_copy: bool, checked: bool) -> LibraryFile:
    """Put a finished, staged file at its library path and record it.

    A file already there goes to .recycle; it is never overwritten. own_copy: the file is not
    shared with a seeding download, so ComicInfo.xml may be added. checked: its pages were
    verified. Only a checked edition may take the place of single issues.
    """
    if own_copy and dest.suffix.lower() == ".cbz":
        _add_comicinfo(staged, comicinfo_xml(series, issue, edition))
    if dest.exists():
        kept = _to_bin(dest)
        log(db, "upgrade", f"Replaced {dest.name}; the earlier file is in .recycle as {kept.name}")
    os.replace(staged, dest)
    row = db.query(LibraryFile).filter_by(path=str(dest)).first() or LibraryFile(path=str(dest))
    row.issue_id, row.edition_id = (issue.id if issue else None), (edition.id if edition else None)
    row.format, row.source, row.size, row.recycled = fmt, source, dest.stat().st_size, False
    db.add(row)
    db.flush()
    log(db, "import", f"Imported {dest.name}")
    if edition and checked and flag(settings, "recycle_superseded"):
        recycle(db, engine.superseded_files(db, edition, engine.profile_for(db, series)))
    engine.refresh_requests(db, series)
    return row


def import_file(db: Session, settings: dict[str, str], src: Path, series: Series, issue: Issue | None,
                edition: Edition | None, fmt: str, source: str) -> LibraryFile:
    """Bring a finished download into the library.

    The new file is staged and checked before anything in the library is touched. A damaged
    one raises ConvertError and changes nothing. Torrent files are hardlinked so they keep
    seeding; a hardlink shares its data with the seeding copy, so it is never modified.
    """
    require_library(db)
    if not src.is_file():
        raise FileNotFoundError(f"{src} not found. Check the qBittorrent path mapping in Settings.")
    archive = convert.is_archive(src)
    zipped = archive and convert.is_zip(src)
    converting = archive and not zipped and flag(settings, "convert_to_cbz")
    # A ZIP under any name is already CBZ content.
    dest = library_path(series, issue, edition, ".cbz" if zipped or converting else src.suffix)
    staged = staging_path(dest)
    try:
        if converting:
            convert.to_cbz(src, staged)  # reads every page
            own_copy = True
        else:
            if zipped or src.suffix.lower() in (".cbz", ".zip"):
                convert.check_zip(src)
            try:
                os.link(src, staged)
                own_copy = False
            except OSError:
                shutil.copy2(src, staged)
                own_copy = True
        return install(db, settings, series, issue, edition, staged, dest, fmt, source, own_copy,
                       checked=zipped or converting)
    finally:
        staged.unlink(missing_ok=True)


def recycle(db: Session, files: list[LibraryFile]) -> None:
    """Move superseded files to <library>/.recycle. Nothing is deleted."""
    for f in files:
        src = Path(f.path)
        if not src.exists():
            continue  # not where it should be: the library scan sorts that out, not this
        f.path = str(_to_bin(src))
        f.recycled = True
        log(db, "upgrade", f"Recycled {src.name}: a better format now covers it")


def forget_missing(db: Session) -> int:
    """Drop records of library files that are no longer on disk (moved or deleted by hand)."""
    records = db.query(LibraryFile).filter(LibraryFile.recycled.is_(False)).all()
    gone = []
    for record in records:
        try:
            if not Path(record.path).exists():
                gone.append(record)
        except OSError:
            pass
    if len(gone) > 1 and len(gone) > len(records) / 2:
        log(db, "error", f"Library scan: {len(gone)} of {len(records)} files look missing. "
                         "Nothing was removed; check that the library share is mounted.")
        return 0
    for record in gone:
        # The pack file it came from can be used again.
        db.query(TorrentFile).filter(TorrentFile.status == "imported", TorrentFile.issue_id == record.issue_id,
                                     TorrentFile.edition_id == record.edition_id).update(
            {"status": "indexed", "progress": 0.0}, synchronize_session=False)
        log(db, "scan", f"File is gone, record removed: {Path(record.path).name}")
        db.delete(record)
    db.flush()
    return len(gone)


def scan_library(db: Session, settings: dict[str, str]) -> dict:
    """Pick up files already in the library folder that the database does not know."""
    require_library(db)
    removed = forget_missing(db)
    added = adopt(db, env.library_dir)
    for series in db.query(Series):
        engine.refresh_requests(db, series, reopen=removed > 0)
    if added:
        log(db, "scan", f"Library scan found {added} file(s)")
    db.commit()
    return {"added": added, "removed": removed}


def adopt(db: Session, folder: Path, only: Series | None = None) -> int:
    """Record comic files in a folder that match the library and are not on record yet."""
    from ..metadata import combined
    from ..parsing import filename, matcher

    known = {f.path for f in db.query(LibraryFile.path)}
    by_title = matcher.index(db)
    added = 0
    for path in folder.rglob("*"):
        if ".recycle" in path.parts or not path.is_file() or str(path) in known:
            continue
        try:
            str(path).encode("utf-8")
        except UnicodeEncodeError:
            continue  # a name that is not UTF-8 cannot be stored; an import renames such files
        parsed = filename.parse(path.relative_to(env.library_dir).as_posix())
        if not parsed:
            continue
        issue, edition = matcher.match(db, parsed, by_title)
        if not (issue or edition) and (owner := matcher.find_series(db, parsed)) and (not only or owner.id == only.id):
            # A 2-in-1 or deluxe book, which no metadata source lists.
            edition = matcher.add_edition(db, parsed)
            if edition:
                combined.fill(db, edition.series)
        if not (issue or edition):
            continue
        if only and (issue or edition).series_id != only.id:
            continue
        fmt = edition.format if edition else "issue"
        db.add(LibraryFile(path=str(path), issue_id=issue.id if issue else None,
                           edition_id=edition.id if edition else None, format=fmt,
                           source="scan", size=path.stat().st_size))
        added += 1
    db.flush()
    return added
