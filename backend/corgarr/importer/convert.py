"""Convert comic archives (CBR/RAR, CB7/7z, CBT/tar, ZIP) to CBZ, with checks.

The original is never touched: the new file is built beside its destination, verified,
and only then put in place. A failed conversion raises ConvertError and leaves no file.
"""
import os
import shutil
import subprocess
import tempfile
import zipfile
import zlib
from pathlib import Path

ARCHIVES = {".cbz", ".zip", ".cbr", ".rar", ".cb7", ".7z", ".cbt"}
IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".avif", ".jxl", ".tif", ".tiff"}
JUNK = {"thumbs.db", ".ds_store", "desktop.ini"}


class ConvertError(RuntimeError):
    """The file could not be brought in. The cause may be here: no tool, a full disk."""


class Damaged(ConvertError):
    """The file itself is bad: another release is needed."""


def is_archive(path: Path) -> bool:
    return path.suffix.lower() in ARCHIVES


def is_zip(path: Path) -> bool:
    """True when the file's content is ZIP, whatever its name says. Many '.cbr' files are."""
    try:
        return zipfile.is_zipfile(path)
    except OSError:
        return False


def _tools() -> list[tuple[str, list[str]]]:
    """(name, command) pairs to try in order; '{src}' and '{out}' are filled in."""
    found = []
    bsdtar = shutil.which("bsdtar")
    if bsdtar:  # libarchive: zip, 7z, tar, rar, rar5
        found.append(("bsdtar", [bsdtar, "-xf", "{src}", "-C", "{out}"]))
    unrar = shutil.which("unrar")
    if unrar:  # the reference RAR extractor; it refuses anything that is not RAR
        found.append(("unrar", [unrar, "x", "-o+", "-y", "-p-", "{src}", "{out}/"]))
    unar = shutil.which("unar")
    if unar:  # The Unarchiver
        found.append(("unar", [unar, "-force-overwrite", "-no-directory", "-output-directory", "{out}", "{src}"]))
    if not found and os.name == "nt":  # development on Windows: its own tar.exe is bsdtar
        system_tar = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32" / "tar.exe"
        if system_tar.is_file():
            found.append(("tar", [str(system_tar), "-xf", "{src}", "-C", "{out}"]))
    return found


def _reason(output: bytes) -> str:
    """The most telling line of a tool's output: the first that names a problem."""
    lines = [line.strip() for line in output.decode("utf-8", "replace").splitlines() if line.strip()]
    for line in lines:
        low = line.lower()
        if any(word in low for word in ("error", "fail", "corrupt", "cannot", "can't", "unsupported", "damaged")) \
                and "delayed from previous" not in low:
            return line[:160]
    return lines[-1][:160] if lines else "failed"


def _extract(src: Path, work: Path) -> tuple[Path, list[str]]:
    """Extract src with the first tool that manages it.

    Returns (folder, errors). An empty error list means a clean extraction. Otherwise the
    folder is the fullest attempt and the caller must check every page before trusting it.
    """
    tools = _tools()
    if not tools:
        raise ConvertError("No extraction tool is installed (bsdtar, unrar or unar)")
    errors, best, most = [], None, -1
    for name, command in tools:
        out = work / name
        out.mkdir()
        args = [a.format(src=str(src), out=str(out)) for a in command]
        try:
            done = subprocess.run(args, capture_output=True, timeout=1800)
        except subprocess.TimeoutExpired:
            errors.append(f"{name}: timed out")
            continue
        if done.returncode == 0:
            return out, []
        said = _reason(done.stderr + b"\n" + done.stdout)
        errors.append(f"{name}: {said}")
        count = sum(1 for p in out.rglob("*") if p.is_file())
        if count > most:
            best, most = out, count
    if shutil.disk_usage(work).free < max(src.stat().st_size, 50_000_000):
        raise ConvertError("Not enough free space to unpack the file")
    if best is None or most <= 0:
        raise Damaged("Could not extract: " + "; ".join(errors)[:400])
    return best, errors


def _listing(src: Path) -> list[str] | None:
    """Names of the files inside the archive, or None when it cannot be listed."""
    for name, command in _tools():
        if name not in ("bsdtar", "tar"):
            continue
        done = subprocess.run([command[0], "-tf", str(src)], capture_output=True, timeout=600)
        names = [n.strip().replace("\\", "/").removeprefix("./") for n in done.stdout.decode("utf-8", "replace").splitlines()]
        names = [n for n in names if n and not n.endswith("/")]
        if names:
            return names
    return None


def _decodes(path: Path) -> bool:
    """True when the image reads to its last pixel. Formats Pillow does not know count as fine."""
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(path) as image:
            image.load()
        return True
    except UnidentifiedImageError:
        return path.suffix.lower() in {".avif", ".jxl"}
    except Exception:
        return False


def _confirm_pages(src: Path, root: Path, errors: list[str]) -> None:
    """After an extraction that reported errors: accept it only if every page is sound.

    A failure on a stray text file or advert does not matter; a damaged page does.
    """
    why = "; ".join(errors)[:300]
    listed = _listing(src)
    if listed is None:
        raise Damaged(f"Could not extract: {why}")
    for name in listed:
        if Path(name).suffix.lower() not in IMAGES or "__MACOSX" in name:
            continue
        page = root / name
        if not page.is_file():
            raise Damaged(f"Page {Path(name).name} could not be extracted: the archive is damaged ({why})")


def _pages(root: Path) -> list[Path]:
    """Every file worth keeping, in reading order. Raises when the content is not a comic."""
    keep, images = [], 0
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.name.lower() in JUNK or "__MACOSX" in path.parts:
            continue
        if path.suffix.lower() in IMAGES:
            # Extraction tools do not always notice bad data, so every page is read in full.
            if path.stat().st_size == 0 or not _decodes(path):
                raise Damaged(f"Page {path.name} is damaged in the archive")
            images += 1
        keep.append(path)
    if images == 0:
        raise Damaged("The archive holds no page images")
    return keep


def to_cbz(src: Path, dest: Path) -> int:
    """Write src's contents to dest as a verified CBZ. Returns the number of files inside.

    src is left as it is. dest must not exist. Pages are stored without recompression:
    images are compressed already.
    """
    if dest.exists():
        raise ConvertError(f"{dest.name} already exists")
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    try:
        with tempfile.TemporaryDirectory(prefix="corgarr-convert-") as tmp:
            root, errors = _extract(src, Path(tmp))
            if errors:
                _confirm_pages(src, root, errors)
            files = _pages(root)
            with zipfile.ZipFile(part, "w", zipfile.ZIP_STORED, strict_timestamps=False) as z:  # pages dated before 1980 are fine
                for path in files:
                    z.write(path, path.relative_to(root).as_posix())
        # Read the new file back: every entry present and every checksum good.
        with zipfile.ZipFile(part) as z:
            if len(z.namelist()) != len(files):
                raise ConvertError("The new CBZ is missing files")
            bad = z.testzip()
            if bad:
                raise ConvertError(f"The new CBZ failed its check at {bad}")
        part.replace(dest)
        return len(files)
    except ConvertError:
        part.unlink(missing_ok=True)
        raise
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        part.unlink(missing_ok=True)
        raise ConvertError(f"{type(exc).__name__}: {exc}")


def check_zip(path: Path) -> None:
    """Verify a ZIP/CBZ: readable, checksums good, at least one page image."""
    try:
        with zipfile.ZipFile(path) as z:
            bad = z.testzip()
            if bad:
                raise Damaged(f"Damaged archive: bad data at {bad}")
            if not any(Path(n).suffix.lower() in IMAGES for n in z.namelist()):
                raise Damaged("The archive holds no page images")
    except ConvertError:
        raise
    except (RuntimeError, NotImplementedError, EOFError, zipfile.BadZipFile, zlib.error) as exc:
        raise Damaged(f"Damaged archive: {exc}")
    except OSError as exc:
        raise ConvertError(f"Could not read the file: {exc.strerror or exc}")
