"""Library Import: bring files that are already on disk under CorgArr's management.

Unknown files are grouped by (folder, series name in the file names). Each group is one
row to match against a metadata series. Importing a row moves its files into the
standard layout and records them. Files that cannot be matched stay where they are.
"""
import base64
import os
import re
import shutil
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.orm import Session

from ..config import env
from ..decision import engine
from ..models import Edition, Issue, LibraryFile, Series, log, sort_key
from ..parsing import filename, matcher
from . import convert, pipeline

_YEAR = re.compile(r"\b(19[3-9]\d|20\d\d)\b")
_BRACKETS = re.compile(r"[\(\[\{][^\)\]\}]*[\)\]\}]")


def display(text: str) -> str:
    """Make a file name safe to show and send.

    A name with bytes that are not UTF-8 (a Windows share serving Windows-1252 names)
    arrives with those bytes as lone surrogates, which cannot be put in JSON or the
    database. Each such byte is read as Windows-1252 here.
    """
    if text.isascii():
        return text
    return "".join(
        bytes([ord(ch) - 0xDC00]).decode("cp1252", "replace") if 0xDC80 <= ord(ch) <= 0xDCFF else ch
        for ch in text
    )


def folder_id(folder: str) -> str:
    """A token for a folder's exact on-disk name, whatever bytes it holds."""
    return base64.urlsafe_b64encode(os.fsencode(folder)).decode("ascii")


def folder_from_id(token: str) -> str:
    try:
        return os.fsdecode(base64.b64decode(token.encode("ascii"), altchars=b"-_", validate=True))
    except (ValueError, UnicodeError):
        raise ValueError("Unknown folder")


@dataclass
class Row:
    folder: str  # relative to the library folder, "." for its root
    key: str  # normalized series name found in the file names
    title: str
    kind: str
    year: int | None = None
    files: list[str] = field(default_factory=list)  # relative paths
    series_id: int | None = None  # a library series with the same name, if any


def _walk(db: Session) -> tuple[list[Path], list[dict], Counter]:
    """Walk the library folder.

    Returns (comic files not managed yet, folders that could not be read, other file types
    by extension). The last two explain why a folder does not show up for import.
    """
    known = {row.path for row in db.query(LibraryFile.path)}
    files, unreadable, others = [], [], Counter()

    def failed(error: OSError) -> None:
        folder = display(os.path.relpath(error.filename or "?", env.library_dir).replace(os.sep, "/"))
        unreadable.append({"folder": folder, "error": error.strerror or type(error).__name__})

    for current, dirs, names in os.walk(env.library_dir, onerror=failed):
        dirs[:] = sorted(d for d in dirs if d != ".recycle")
        for name in sorted(names):
            path = Path(current) / name
            if str(path) in known:
                continue
            suffix = path.suffix.lower()
            if suffix in filename.EXTENSIONS:
                files.append(path)
            else:
                others[display(suffix) or "(no extension)"] += 1
    return files, unreadable, others


def _unknown_files(db: Session) -> list[Path]:
    return _walk(db)[0]


def skipped_report(db: Session) -> dict:
    _, unreadable, others = _walk(db)
    return {"unreadable": unreadable[:50], "other_files": dict(others.most_common(8))}


def _folder_title(folder: str) -> str:
    name = display(Path(folder).name).replace("_", " ")
    return re.sub(r"\s+", " ", _BRACKETS.sub(" ", name)).strip(" -.") or name


def scan(db: Session) -> list[Row]:
    rows: dict[tuple[str, str], Row] = {}
    titles: dict[tuple[str, str], Counter] = {}
    years: dict[tuple[str, str], list[int]] = {}
    for path in _unknown_files(db):
        rel = path.relative_to(env.library_dir)
        folder = rel.parent.as_posix()
        parsed = filename.parse(display(rel.as_posix()))
        title = parsed.series if parsed else _folder_title(folder)
        ident = (folder, filename.normalize(title))
        if ident not in rows:
            kind = "manga" if rel.parts[0] == "manga" else "comic"
            rows[ident] = Row(folder=folder, key=ident[1], title=title, kind=kind)
            titles[ident], years[ident] = Counter(), []
        rows[ident].files.append(rel.as_posix())
        titles[ident][title] += 1
        if parsed and parsed.year:
            years[ident].append(parsed.year)
    for ident, row in rows.items():
        row.title = titles[ident].most_common(1)[0][0]
        # A folder named "Duke (2023-)" states the series' first year; file years are cover dates.
        in_folder = _YEAR.search(Path(row.folder).name)
        row.year = int(in_folder.group(1)) if in_folder else (min(years[ident]) if years[ident] else None)
        guess = matcher.find_series(db, filename.Parsed(row.title, None, None, row.year, "issue"))
        row.series_id = guess.id if guess else None
    return sorted(rows.values(), key=lambda r: (r.folder.lower(), r.title.lower()))


def _row_files(db: Session, folder: str, key: str) -> list[Path]:
    base = (env.library_dir / folder).resolve()
    root = env.library_dir.resolve()
    if base != root and root not in base.parents:
        raise ValueError("Folder is outside the library")
    out = []
    for path in _unknown_files(db):
        rel = path.relative_to(env.library_dir)
        if rel.parent.as_posix() != folder:
            continue
        parsed = filename.parse(display(rel.as_posix()))
        title = parsed.series if parsed else _folder_title(folder)
        if filename.normalize(title) == key:
            out.append(path)
    return out


def _edition_for(db: Session, series: Series, parsed: filename.Parsed, stem: str, create: bool) -> Edition | None:
    if parsed.number is None:
        # Unnumbered editions are told apart by name; two of them are never the same edition.
        key = filename.normalize(parsed.series)
        for edition in series.editions:
            if edition.number is None and edition.format == parsed.format and filename.normalize(edition.title) == key:
                return edition
        same_number = []
    else:
        same_number = [e for e in series.editions if e.number == parsed.number]
    for edition in same_number:
        if edition.format == parsed.format:
            return edition
    if parsed.format == "volume" and len(same_number) == 1:
        return same_number[0]
    if not create:
        return None
    label = pipeline.FORMAT_LABEL.get(parsed.format, parsed.format)
    title = f"{series.title} {label} {parsed.number}" if parsed.number else parsed.series
    edition = Edition(format=parsed.format, title=title, number=parsed.number)
    series.editions.append(edition)
    db.flush()
    return edition


def run(db: Session, series: Series, folder: str, key: str, dry_run: bool, to_cbz: bool = True,
        as_issues: bool = False) -> dict:
    """Move a row's files into the series' folder and record them. Returns what happened.

    With dry_run nothing on disk or in the file table changes; the result is the plan.
    """
    moved, skipped = [], []
    by_number = {i.number: i for i in series.issues}
    by_sort = {i.sort: i for i in series.issues if i.sort is not None}
    claimed: set[Path] = set()
    # Shortest name first: of "#1.cbz" and "#1 Noir Edition.cbz" the plain one becomes issue 1.
    sources = sorted(_row_files(db, folder, key), key=lambda p: (len(p.stem), p.name))
    for src in sources:
        rel = display(src.relative_to(env.library_dir).as_posix())
        parsed = filename.parse(rel)
        issue = edition = None
        if not parsed:
            skipped.append({"file": rel, "reason": "File name could not be read"})
            continue
        if as_issues and parsed.number is not None:
            # The user says these are single issues: "v02 (HC)" is issue 2, whatever the name suggests.
            parsed = filename.Parsed(parsed.series, parsed.number, None, parsed.year, "issue", parsed.extra)
        if parsed.is_collected:
            edition = _edition_for(db, series, parsed, src.stem, create=not dry_run)
            fmt = parsed.format
        else:
            issue = by_number.get(parsed.number or "") or by_sort.get(sort_key(parsed.number))
            fmt = "issue"
            if not issue and len(series.issues) == 1 and (parsed.number is None or len(sources) == 1):
                issue = series.issues[0]  # an annual, special or one-shot: one file for a one-issue series
            if not issue:
                what = f"No issue {parsed.number} in the metadata" if parsed.number else "No issue number in the file name"
                skipped.append({"file": rel, "reason": what})
                continue
        # Archives become CBZ: a ZIP under any name is renamed, anything else is converted.
        zipped = convert.is_archive(src) and convert.is_zip(src)
        converting = to_cbz and convert.is_archive(src) and not zipped
        suffix = ".cbz" if zipped or converting else src.suffix
        if edition or issue:
            dest = pipeline.library_path(series, issue, edition, suffix)
        else:  # dry run for an edition that the import would create
            dest = pipeline.library_path(series, None, Edition(format=parsed.format, title=parsed.series, number=parsed.number), suffix)
        if dest != src and (dest.exists() or dest in claimed) and parsed.extra:
            # A variant of an issue that already has a file: keep it beside the main one.
            dest = dest.with_name(f"{dest.stem} ({pipeline._safe(parsed.extra)}){dest.suffix}")
        if dest != src and (dest.exists() or dest in claimed):
            skipped.append({"file": rel, "reason": f"{dest.name} already exists"})
            continue
        claimed.add(dest)
        entry = {"file": rel, "to": dest.relative_to(env.library_dir).as_posix(), "converted": converting}
        if dry_run:
            moved.append(entry)
            continue
        if converting:
            try:
                convert.to_cbz(src, dest)
            except convert.ConvertError as exc:
                claimed.discard(dest)
                skipped.append({"file": rel, "reason": f"Not converted, left as it is: {exc}"})
                continue
            src.unlink()  # only after the new CBZ passed its check
        elif dest != src:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
        moved.append(entry)
        db.add(LibraryFile(path=str(dest), issue_id=issue.id if issue else None,
                           edition_id=edition.id if edition else None, format=fmt,
                           source="import", size=dest.stat().st_size))
    if not dry_run:
        db.flush()
        _remove_empty_dirs(env.library_dir / folder)
        engine.refresh_requests(db, series)
        log(db, "import", f"Library import: {len(moved)} file(s) into '{series.title}', {len(skipped)} left in place")
        db.commit()
    return {"series_id": series.id, "series": series.title, "moved": moved, "skipped": skipped}


def _remove_empty_dirs(folder: Path) -> None:
    root = env.library_dir.resolve()
    current = folder.resolve()
    while current != root and root in current.parents:
        try:
            current.rmdir()  # fails when not empty
        except OSError:
            return
        current = current.parent


# Collections -----------------------------------------------------------------------
def _natural(text: str) -> list:
    """Sort key that orders "2" before "10": the way a reading-order pack numbers its files."""
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", text)]


def _entry_title(rel: Path) -> str:
    """A readable title from a pack file name: leading order digits and bracketed tags removed."""
    name = display(rel.stem).replace("_", " ")
    name = _BRACKETS.sub(" ", name)
    name = re.sub(r"^\s*\d+\s*[-.)]?\s*", "", name)
    name = re.sub(r"\s+", " ", name).strip(" -.")
    return name or display(rel.stem)


def collection_files(db: Session, folder: str) -> list[Path]:
    """Unmanaged comic files in a folder and everything below it, in reading order."""
    base = (env.library_dir / folder).resolve()
    root = env.library_dir.resolve()
    if base == root or root not in base.parents:
        raise ValueError("Choose a folder inside the library, not the library itself")
    inside = [p for p in _unknown_files(db) if base in p.resolve().parents]
    return sorted(inside, key=lambda p: _natural(p.relative_to(base).as_posix()))


def import_collection(db: Session, folder: str, name: str, dry_run: bool, to_cbz: bool = True) -> dict:
    """Turn a folder into a collection: its files, in file-name order, become the entries.

    Files move to collections/<name>/ and are numbered by position, so any reader shows
    them in story order. Nothing is matched to metadata.
    """
    from ..models import Collection, CollectionEntry

    name = name.strip()
    if not name:
        raise ValueError("Give the collection a name")
    sources = collection_files(db, folder)
    target = env.library_dir / "collections" / pipeline._safe(name)
    collection = db.query(Collection).filter_by(name=name).first()
    start = len(collection.entries) if collection else 0
    width = max(3, len(str(start + len(sources))))
    moved, skipped = [], []
    for src in sources:
        rel = display(src.relative_to(env.library_dir).as_posix())
        title = _entry_title(src.relative_to(env.library_dir / folder))
        zipped = convert.is_archive(src) and convert.is_zip(src)
        converting = to_cbz and convert.is_archive(src) and not zipped
        suffix = ".cbz" if zipped or converting else src.suffix.lower()
        position = start + len(moved) + 1
        dest = target / f"{str(position).zfill(width)} - {pipeline._safe(title)}{suffix}"
        if dest.exists():
            skipped.append({"file": rel, "reason": f"{dest.name} already exists"})
            continue
        entry = {"file": rel, "to": dest.relative_to(env.library_dir).as_posix(), "converted": converting, "title": title}
        if dry_run:
            moved.append(entry)
            continue
        if converting:
            try:
                convert.to_cbz(src, dest)
            except convert.ConvertError as exc:
                skipped.append({"file": rel, "reason": f"Not converted, left as it is: {exc}"})
                continue
            src.unlink()
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
        if collection is None:
            collection = Collection(name=name)
            db.add(collection)
            db.flush()
        db.add(CollectionEntry(collection_id=collection.id, position=position, title=title, path=str(dest)))
        # A file record with no issue: it marks the file as managed, so import does not list it again.
        db.add(LibraryFile(path=str(dest), format="issue", source="collection", size=dest.stat().st_size))
        moved.append(entry)
    if not dry_run:
        db.flush()
        _remove_empty_dirs(env.library_dir / folder)
        for child in sorted((env.library_dir / folder).rglob("*"), reverse=True) if (env.library_dir / folder).is_dir() else []:
            if child.is_dir():
                _remove_empty_dirs(child)
        log(db, "import", f"Collection '{name}': {len(moved)} file(s) imported, {len(skipped)} left in place")
        db.commit()
    return {"collection_id": collection.id if collection else None, "collection": name, "moved": moved, "skipped": skipped}
