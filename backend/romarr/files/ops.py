"""Safe file operations in a library.

Everything is written to `<library>/.romarr-tmp` first (same volume, so the final rename is
atomic), verified by the caller, then renamed into place. Each placement is journaled in the
file_ops table: if romArr stops halfway, `recover_file_ops` finishes it (the file was renamed
but not recorded) or rolls it back (the temp file is deleted). Deleted and replaced files go to
`<library>/.romarr-recycle/<time>/` instead of being removed.
"""

import asyncio
import logging
import os
import shutil
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from romarr.files.hashing import CHUNK, sha1_file
from romarr.libraries import TMP_DIR_NAME
from romarr.models import FileOp, Library, StoredFile
from romarr.stats import bump

log = logging.getLogger(__name__)

RECYCLE_DIR_NAME = ".romarr-recycle"
RECYCLE_STAMP = "%Y%m%d-%H%M%S"


def temp_dir(root: Path) -> Path:
    path = root / TMP_DIR_NAME
    path.mkdir(exist_ok=True)
    return path


def new_temp_path(root: Path, suffix: str = "") -> Path:
    return temp_dir(root) / f"{uuid.uuid4().hex}{suffix}"


def copy_file(src: Path, dst: Path) -> None:
    with src.open("rb") as fin, dst.open("wb") as fout:
        shutil.copyfileobj(fin, fout, CHUNK)


def recycle(root: Path, path: Path) -> Path:
    """Move a file in the library to the recycle bin. Returns where it went."""
    stamp = datetime.now(UTC).strftime(RECYCLE_STAMP)
    rel = path.relative_to(root)
    target = root / RECYCLE_DIR_NAME / stamp / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target = target.with_name(f"{target.stem}.{uuid.uuid4().hex[:8]}{target.suffix}")
    os.replace(path, target)
    _remove_empty_parents(path.parent, root)
    return target


def _remove_empty_parents(folder: Path, root: Path) -> None:
    """Remove now-empty game folders, but never the romset folder itself or above."""
    while folder != root and folder.parent != root and folder.is_relative_to(root):
        try:
            folder.rmdir()
        except OSError:
            return
        folder = folder.parent


def purge_recycle_bin(root: Path, days: int) -> int:
    """Delete recycle bin folders older than `days`. Returns how many were removed."""
    bin_dir = root / RECYCLE_DIR_NAME
    if not bin_dir.is_dir():
        return 0
    cutoff = datetime.now(UTC) - timedelta(days=days)
    removed = 0
    for entry in bin_dir.iterdir():
        try:
            stamp = datetime.strptime(entry.name, RECYCLE_STAMP).replace(tzinfo=UTC)
        except ValueError:
            continue
        if stamp < cutoff:
            shutil.rmtree(entry, ignore_errors=True)
            removed += 1
    return removed


def int64(value: int) -> int:
    """An unsigned 64-bit number (a device or inode number) as the signed BIGINT Postgres
    stores. mergerfs, ZFS and some network filesystems hand out inode numbers above 2^63;
    wrapping keeps them distinct, which is all they're used for (spotting hardlinks)."""
    return value - 2**64 if value >= 2**63 else value


def file_id(st: os.stat_result) -> tuple[int, int]:
    """(device, inode) as stored in StoredFile."""
    return int64(st.st_dev), int64(st.st_ino)


def _record(library: Library, rel: str, final: Path, data: dict[str, Any]) -> StoredFile:
    st = final.stat()
    device, inode = file_id(st)
    return StoredFile(
        library_id=library.id,
        path=rel,
        size=st.st_size,
        device=device,
        inode=inode,
        verified_at=datetime.now(UTC),  # callers verify before placing
        **data,
    )


async def place(
    session: AsyncSession,
    library: Library,
    rel: str,
    data: dict[str, Any],
    *,
    temp: Path | None = None,
    link_from: Path | None = None,
    stats: bool = True,
) -> StoredFile:
    """Put a verified file at `<library>/<rel>` and record it as a StoredFile.

    Give either `temp` (a verified file in the library's temp folder, renamed into place) or
    `link_from` (an identical file already in the library: hardlinked, or copied and checked
    if the filesystem refuses links). `data` holds the StoredFile fields game_id, format,
    sha1, contents and sheets.
    """
    root = Path(library.path)
    final = root / rel
    op = FileOp(
        payload={
            "library_id": library.id,
            "rel": rel,
            "temp": str(temp) if temp else None,
            "data": data,
        }
    )
    session.add(op)
    await session.commit()

    def move_into_place() -> bool:
        """Returns True if the file was hardlinked."""
        final.parent.mkdir(parents=True, exist_ok=True)
        if temp is not None and final.exists() and os.path.samefile(final, temp):
            # Adopting a file that is already exactly where it belongs.
            temp.unlink()
            return False
        if final.exists() or final.is_symlink():
            moved = recycle(root, final)
            log.info("Moved %s out of the way to %s", final, moved)
            final.parent.mkdir(parents=True, exist_ok=True)
        if temp is not None:
            os.replace(temp, final)
            return False
        assert link_from is not None
        try:
            os.link(link_from, final)
            return True
        except OSError:
            # Different volume or a filesystem without hardlinks: copy and check instead.
            tmp = new_temp_path(root, final.suffix)
            copy_file(link_from, tmp)
            if sha1_file(tmp) != data["sha1"]:
                tmp.unlink(missing_ok=True)
                raise OSError(f"Copy of {link_from} does not match") from None
            os.replace(tmp, final)
            return False

    linked = await asyncio.to_thread(move_into_place)
    stored = await asyncio.to_thread(_record, library, rel, final, data)
    session.add(stored)
    inside = sum(int(e.get("size") or 0) for e in data.get("contents", []))
    if stats:
        await bump(
            session,
            hardlinks_made=int(linked),
            bytes_saved_hardlinks=stored.size if linked else 0,
            bytes_saved_compression=max(0, inside - stored.size) if not linked else 0,
        )
    op.state = "done"
    await session.commit()
    return stored


async def remove_stored(session: AsyncSession, stored: StoredFile, library: Library) -> None:
    """Move a stored file to the recycle bin and forget it. Commit is left to the caller."""
    root = Path(library.path)
    path = root / stored.path
    if await asyncio.to_thread(path.exists):
        await asyncio.to_thread(recycle, root, path)
    await session.delete(stored)


async def recover_file_ops(session: AsyncSession) -> set[int]:
    """Finish or roll back placements that were interrupted. Returns the affected game ids."""
    ops = list(await session.scalars(select(FileOp).where(FileOp.state == "pending")))
    games: set[int] = set()
    for op in ops:
        p = op.payload
        library = await session.get(Library, p["library_id"])
        temp = Path(p["temp"]) if p.get("temp") else None
        if library is None:
            op.state = "rolled_back"
            continue
        final = Path(library.path) / p["rel"]
        known = await session.scalar(
            select(StoredFile.id).where(
                StoredFile.library_id == library.id, StoredFile.path == p["rel"]
            )
        )
        if temp is not None and await asyncio.to_thread(temp.exists):
            await asyncio.to_thread(temp.unlink)
            op.state = "rolled_back"
        elif known is None and await asyncio.to_thread(final.is_file):
            if await asyncio.to_thread(sha1_file, final) == p["data"]["sha1"]:
                session.add(await asyncio.to_thread(_record, library, p["rel"], final, p["data"]))
                op.state = "done"
                games.add(p["data"]["game_id"])
                log.info("Finished interrupted placement of %s", final)
            else:
                op.state = "rolled_back"
        else:
            op.state = "done" if known else "rolled_back"
    await session.commit()
    return games
