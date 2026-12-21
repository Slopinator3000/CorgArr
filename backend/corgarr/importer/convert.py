"""Convert comic archives (CBR/RAR, CB7/7z, CBT/tar, ZIP) to CBZ, with checks.

The original is never touched: the new file is built beside its destination, verified,
and only then put in place. A failed conversion raises ConvertError and leaves no file.
"""
import os
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

ARCHIVES = {".cbz", ".zip", ".cbr", ".rar", ".cb7", ".7z", ".cbt"}
IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".avif", ".jxl", ".tif", ".tiff"}
JUNK = {"thumbs.db", ".ds_store", "desktop.ini"}


class ConvertError(RuntimeError):
    pass


def is_archive(path: Path) -> bool:
    return path.suffix.lower() in ARCHIVES


def is_zip(path: Path) -> bool:
    """True when the file's content is ZIP, whatever its name says. Many '.cbr' files are."""
    try:
        return zipfile.is_zipfile(path)
    except OSError:
        return False


def _tools() -> list[list[str]]:
    """Extraction commands to try in order; '{src}' and '{out}' are filled in."""
    found = []
    bsdtar = shutil.which("bsdtar")
    if bsdtar:  # libarchive: zip, 7z, tar, rar, rar5
        found.append([bsdtar, "-xf", "{src}", "-C", "{out}"])
    unar = shutil.which("unar")
    if unar:  # The Unarchiver: wider RAR support
        found.append([unar, "-quiet", "-force-overwrite", "-no-directory", "-output-directory", "{out}", "{src}"])
    if not found and os.name == "nt":  # development on Windows: its own tar.exe is bsdtar
        system_tar = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32" / "tar.exe"
        if system_tar.is_file():
            found.append([str(system_tar), "-xf", "{src}", "-C", "{out}"])
    return found


def _extract(src: Path, out: Path) -> None:
    tools = _tools()
    if not tools:
        raise ConvertError("No extraction tool is installed (bsdtar or unar)")
    errors = []
    for command in tools:
        for leftover in out.iterdir():
            shutil.rmtree(leftover) if leftover.is_dir() else leftover.unlink()
        args = [a.format(src=str(src), out=str(out)) for a in command]
        try:
            done = subprocess.run(args, capture_output=True, timeout=1800)
        except subprocess.TimeoutExpired:
            errors.append(f"{Path(command[0]).name}: timed out")
            continue
        if done.returncode == 0:
            return
        message = done.stderr.decode("utf-8", "replace").strip().splitlines()
        errors.append(f"{Path(command[0]).name}: {message[-1] if message else 'failed'}")
    raise ConvertError("Could not extract: " + "; ".join(errors)[:300])


def _pages(root: Path) -> list[Path]:
    """Every file worth keeping, in reading order. Raises when the content is not a comic."""
    keep, images = [], 0
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.name.lower() in JUNK or "__MACOSX" in path.parts:
            continue
        if path.suffix.lower() in IMAGES:
            if path.stat().st_size == 0:
                raise ConvertError(f"Page {path.name} is empty: the archive is damaged")
            images += 1
        keep.append(path)
    if images == 0:
        raise ConvertError("The archive holds no page images")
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
            root = Path(tmp)
            _extract(src, root)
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
                raise ConvertError(f"Damaged archive: bad data at {bad}")
            if not any(Path(n).suffix.lower() in IMAGES for n in z.namelist()):
                raise ConvertError("The archive holds no page images")
    except (OSError, zipfile.BadZipFile) as exc:
        raise ConvertError(f"Damaged archive: {exc}")
