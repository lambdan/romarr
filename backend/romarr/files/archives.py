"""Reading archives (zip, 7z, rar) safely: no paths outside the target, no symlinks."""

import os
import shutil
import subprocess
import zipfile
from pathlib import Path, PurePosixPath

from romarr.tools import find_executable

ARCHIVE_SUFFIXES = (".zip", ".7z", ".rar")
CHUNK = 1024 * 1024


class ArchiveError(Exception):
    pass


def is_archive(path: Path) -> bool:
    return path.name.lower().endswith(ARCHIVE_SUFFIXES)


def _safe_member(name: str) -> PurePosixPath | None:
    """The member's relative path, or None if it is unsafe (absolute, `..`) or a folder."""
    name = name.replace("\\", "/")
    if not name or name.endswith("/"):
        return None
    pure = PurePosixPath(name)
    if pure.is_absolute() or any(part in ("..", "") for part in pure.parts):
        return None
    if ":" in pure.parts[0]:  # drive letters
        return None
    return pure


def _extract_zip(archive: Path, dest: Path) -> list[Path]:
    out = []
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            rel = _safe_member(info.filename)
            if rel is None:
                continue
            # Skip symlinks stored in the zip (unix mode in the high bits).
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                continue
            if info.flag_bits & 0x1:
                raise ArchiveError(f"{archive.name} is password protected")
            target = dest.joinpath(*rel.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst, CHUNK)
            out.append(target)
    return out


def _extract_7z(archive: Path, dest: Path) -> list[Path]:
    exe = find_executable("7-Zip")
    if exe is None:
        raise ArchiveError(f"7-Zip is needed to open {archive.name}")
    # -p- : never prompt for a password (fails instead); -snl is not given, so symlinks are
    # extracted as plain files by default on Linux builds, and we drop links below anyway.
    proc = subprocess.run(
        [exe, "x", "-y", "-p-", f"-o{dest}", "--", str(archive)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        lines = (proc.stderr or proc.stdout).strip().splitlines()
        raise ArchiveError(f"Could not extract {archive.name}: {lines[-1] if lines else 'error'}")
    root = dest.resolve()
    out = []
    for dirpath, _dirs, files in os.walk(dest, followlinks=False):
        for name in files:
            path = Path(dirpath) / name
            if path.is_symlink() or not path.resolve().is_relative_to(root):
                path.unlink(missing_ok=True)
                continue
            out.append(path)
    return out


def extract(archive: Path, dest: Path) -> list[Path]:
    """Extract every file in the archive into dest. Returns the extracted files."""
    dest.mkdir(parents=True, exist_ok=True)
    if archive.suffix.lower() == ".zip":
        try:
            return sorted(_extract_zip(archive, dest))
        except (zipfile.BadZipFile, NotImplementedError):
            # Unsupported compression (eg Deflate64) or damaged: let 7-Zip try.
            shutil.rmtree(dest, ignore_errors=True)
            dest.mkdir(parents=True)
    return sorted(_extract_7z(archive, dest))
