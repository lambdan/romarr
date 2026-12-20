"""Reading archives (zip, 7z, rar) safely: no paths outside the target, no symlinks."""

import os
import shutil
import subprocess
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from romarr.tools import find_executable, gentle, tool_finished, tool_started, tool_threads

ARCHIVE_SUFFIXES = (".zip", ".7z", ".rar")
CHUNK = 1024 * 1024


class ArchiveError(Exception):
    pass


@dataclass(frozen=True)
class Member:
    name: str
    size: int
    crc32: str | None  # lowercase hex; None when the listing has none (eg solid 7z dirs)


def list_members(archive: Path) -> list[Member] | None:
    """What's in an archive, from its listing (no extraction). None if it can't be listed."""
    if archive.suffix.lower() == ".zip":
        try:
            with zipfile.ZipFile(archive) as zf:
                return [
                    Member(i.filename, i.file_size, f"{i.CRC:08x}")
                    for i in zf.infolist()
                    if not i.is_dir()
                ]
        except (zipfile.BadZipFile, OSError):
            pass
    exe = find_executable("7-Zip")
    if exe is None:
        return None
    proc = subprocess.run(
        [exe, "l", "-slt", "-ba", "-p-", "--", str(archive)],
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        return None
    members = []
    for block in proc.stdout.split("\n\n"):
        fields = dict(line.split(" = ", 1) for line in block.splitlines() if " = " in line)
        if (
            "Path" not in fields
            or fields.get("Folder") == "+"
            or "D" in fields.get("Attributes", "")
        ):
            continue
        try:
            size = int(fields.get("Size") or 0)
        except ValueError:
            continue
        crc = fields.get("CRC") or None
        members.append(Member(fields["Path"], size, crc.lower() if crc else None))
    return members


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


def _extract_zip(archive: Path, dest: Path, only: set[str] | None = None) -> list[Path]:
    out = []
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            rel = _safe_member(info.filename)
            if rel is None or (only is not None and info.filename not in only):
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
    cmd = gentle(exe, "x", "-y", "-p-", f"-mmt{tool_threads()}", f"-o{dest}", "--", str(archive))
    started = tool_started(cmd)
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    tool_finished(cmd, proc.returncode, started)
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


def extract(archive: Path, dest: Path, only: set[str] | None = None) -> list[Path]:
    """Extract the files in the archive into dest (for zips, only the members named in `only`,
    if given; other formats are extracted whole). Returns the extracted files."""
    dest.mkdir(parents=True, exist_ok=True)
    if archive.suffix.lower() == ".zip":
        try:
            return sorted(_extract_zip(archive, dest, only))
        except (zipfile.BadZipFile, NotImplementedError, zlib.error, EOFError):
            # Unsupported compression (eg Deflate64) or damaged: let 7-Zip try.
            shutil.rmtree(dest, ignore_errors=True)
            dest.mkdir(parents=True)
    return sorted(_extract_7z(archive, dest))
