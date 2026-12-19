"""Jobs: bulk scan of a folder (+ cleanup afterwards) and library scan (adopt files)."""

import asyncio
import logging
import os
import time
from pathlib import Path
from typing import Any

from sqlalchemy import case, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from romarr.files.ops import recycle
from romarr.importing.formats import is_sheet
from romarr.importing.matching import refresh_owned
from romarr.importing.pipeline import After, Importer, is_filler, walk_files
from romarr.jobs.registry import JobContext, job_kind
from romarr.models import (
    Game,
    ImportEvent,
    ImportResult,
    Job,
    JobStatus,
    Library,
    Romset,
    StoredFile,
    StoredFormat,
    UnmatchedFile,
)
from romarr.stats import bump

log = logging.getLogger(__name__)

HANDLED = (ImportResult.IMPORTED, ImportResult.PARTIAL, ImportResult.DUPLICATE)
# Files in romset folders modified more recently than this are left for the next scan
# (they may still be being copied in).
LIBRARY_SETTLE_SECONDS = 60


async def cleanup_estimate(session: AsyncSession, job_id: int) -> dict[str, dict[str, int]]:
    """Source files of a bulk scan that could be deleted: those holding only duplicates, and
    those whose every file is now in the library (imported or already owned)."""
    per_source = (
        select(
            ImportEvent.source_path,
            func.max(ImportEvent.source_size).label("size"),
            func.bool_and(ImportEvent.result == ImportResult.DUPLICATE).label("dup_only"),
            func.bool_and(ImportEvent.result.in_(HANDLED)).label("handled"),
        )
        .where(ImportEvent.job_id == job_id)
        .group_by(ImportEvent.source_path)
        .subquery()
    )
    row = (
        await session.execute(
            select(
                func.count().filter(per_source.c.dup_only),
                func.coalesce(func.sum(case((per_source.c.dup_only, per_source.c.size))), 0),
                func.count().filter(per_source.c.handled),
                func.coalesce(func.sum(case((per_source.c.handled, per_source.c.size))), 0),
            )
        )
    ).one()
    return {
        "duplicates": {"files": row[0], "bytes": int(row[1])},
        "imported": {"files": row[2], "bytes": int(row[3])},
    }


@job_kind("import.bulk_scan", "Bulk scan")
async def bulk_scan(ctx: JobContext) -> dict[str, Any]:
    """payload: path, queue_unmatched (bool). Imports every wanted file found under path,
    leaving the files in place; a summary and cleanup options follow."""
    root = Path(ctx.payload["path"])
    await ctx.progress(0.0, f"Looking for files in {root}")
    files = await asyncio.to_thread(walk_files, root)
    importer = Importer(
        ctx.sessionmaker,
        source_kind="bulk_scan",
        after=After.LEAVE,
        job_id=ctx.job_id,
        progress=ctx.progress,
        prematch=True,
        queue_unmatched="loose" if ctx.payload.get("queue_unmatched") else "none",
        remember_unmatched=True,
    )
    summary = await importer.run(files)
    async with ctx.session() as session:
        estimate = await cleanup_estimate(session, ctx.job_id)
    await ctx.progress(1.0, summary.message())
    return {**summary.as_dict(), "path": str(root), "cleanup": estimate, "cleaned": {}}


def _delete_sources(rows: list[tuple[str, int | None, int | None]], root: Path) -> tuple[int, int]:
    files = size = 0
    for path_str, src_size, src_mtime in rows:
        path = Path(path_str)
        try:
            st = path.stat()
        except FileNotFoundError:
            continue
        if not path.is_relative_to(root) or st.st_size != src_size or st.st_mtime_ns != src_mtime:
            continue  # changed since the scan: leave it
        path.unlink()
        files += 1
        size += st.st_size
        folder = path.parent
        while folder != root and folder.is_relative_to(root):
            try:
                folder.rmdir()
            except OSError:
                break
            folder = folder.parent
    return files, size


@job_kind("import.bulk_cleanup", "Clean up after bulk scan")
async def bulk_cleanup(ctx: JobContext) -> dict[str, Any]:
    """payload: scan_job_id, what (duplicates | imported)."""
    what = ctx.payload["what"]
    async with ctx.session() as session:
        scan = await session.get(Job, ctx.payload["scan_job_id"])
        if scan is None or scan.kind != "import.bulk_scan" or scan.status != JobStatus.SUCCEEDED:
            raise ValueError("That bulk scan didn't finish, so there's nothing to clean up")
        root = Path(scan.payload["path"])
        results = [ImportResult.DUPLICATE] if what == "duplicates" else list(HANDLED)
        bad = func.bool_or(ImportEvent.result.not_in(results))
        rows = list(
            await session.execute(
                select(
                    ImportEvent.source_path,
                    func.max(ImportEvent.source_size),
                    func.max(ImportEvent.source_mtime_ns),
                )
                .where(ImportEvent.job_id == scan.id)
                .group_by(ImportEvent.source_path)
                .having(~bad)
            )
        )
    await ctx.progress(0.1, f"Deleting {len(rows)} files")
    files, size = await asyncio.to_thread(_delete_sources, [tuple(r) for r in rows], root)
    async with ctx.session() as session:
        scan = await session.get(Job, ctx.payload["scan_job_id"])
        assert scan is not None
        result = dict(scan.result or {})
        result["cleaned"] = {**result.get("cleaned", {}), what: {"files": files, "bytes": size}}
        scan.result = result
        await bump(session, files_cleaned=files, bytes_cleaned=size)
        await session.commit()
    await ctx.progress(1.0, f"Deleted {files} files")
    return {"files": files, "bytes": size}


async def _filler_partials(session: AsyncSession, stored: list[StoredFile]) -> list[StoredFile]:
    """Files of partial games that hold nothing but placeholders or blank filler. Imports
    before this rule started games from a `.keep` or an all-zero file; undo that."""
    by_game: dict[int, list[StoredFile]] = {}
    for s in stored:
        by_game.setdefault(s.game_id, []).append(s)
    candidates = [
        gid
        for gid, files in by_game.items()
        if all(
            s.format == StoredFormat.RAW
            and is_filler(s.size, s.sha1)
            and not any(is_sheet(e.get("name", "")) for e in s.contents or [])
            for s in files
        )
    ]
    if not candidates:
        return []
    partial = set(
        await session.scalars(select(Game.id).where(Game.id.in_(candidates), ~Game.owned))
    )
    return [s for gid in partial for s in by_game[gid]]


def _recycle_quietly(root: Path, path: Path) -> None:
    if path.exists():
        recycle(root, path)


def _untracked(folder: Path, tracked: set[Path]) -> list[Path]:
    if not folder.is_dir():
        return []
    now = time.time()
    out = []
    for p in walk_files(folder):
        if p in tracked:
            continue
        try:
            if now - p.stat().st_mtime < LIBRARY_SETTLE_SECONDS:
                continue
        except FileNotFoundError:
            continue
        out.append(p)
    return out


@job_kind(
    "library.scan",
    "Scan library folders",
    user_startable=True,
    every=lambda s: 12 * 3600,
)
async def library_scan(ctx: JobContext) -> dict[str, Any]:
    """payload: romset_id or library_id (optional; default: everything).

    Forgets files that were deleted by hand, and adopts files put in romset folders by hand:
    identified by checksum, renamed and packed like an import. Leftovers (duplicates) go to
    the recycle bin; files that match nothing are listed in Unmatched.
    """
    async with ctx.session() as session:
        stmt = select(Romset).order_by(Romset.id)
        if rid := ctx.payload.get("romset_id"):
            stmt = stmt.where(Romset.id == rid)
        elif lid := ctx.payload.get("library_id"):
            stmt = stmt.where(Romset.library_id == lid)
        romsets = list(await session.scalars(stmt))

    missing = adopted = unmatched = cleared = 0
    unreachable: list[str] = []
    for i, romset in enumerate(romsets):
        await ctx.progress(i / max(len(romsets), 1), f"Scanning {romset.name}")
        library: Library = romset.library
        root = Path(library.path)
        folder = root / romset.folder_name
        if not await asyncio.to_thread(folder.is_dir):
            # An unmounted volume or a wrong library path: don't forget every file.
            async with ctx.session() as session:
                has_files = await session.scalar(
                    select(StoredFile.id)
                    .join(Game, Game.id == StoredFile.game_id)
                    .where(Game.romset_id == romset.id)
                    .limit(1)
                )
            if has_files:
                unreachable.append(romset.name)
                log.warning("%s is missing: skipped (is the volume mounted?)", folder)
            continue
        async with ctx.session() as session:
            stored = list(
                await session.scalars(
                    select(StoredFile)
                    .join(Game, Game.id == StoredFile.game_id)
                    # Only files in this library: a move to another library may be underway.
                    .where(Game.romset_id == romset.id, StoredFile.library_id == library.id)
                )
            )
            gone = [s for s in stored if not await asyncio.to_thread((root / s.path).exists)]
            for s in gone:
                await session.delete(s)
            if gone:
                await session.flush()
                await refresh_owned(session, {s.game_id for s in gone})
            await session.commit()
            missing += len(gone)
            junk = await _filler_partials(session, [s for s in stored if s not in gone])
            for s in junk:
                await asyncio.to_thread(_recycle_quietly, root, root / s.path)
                await session.delete(s)
            if junk:
                await session.flush()
                await refresh_owned(session, {s.game_id for s in junk})
                log.info("%s: forgot %d placeholder files of partial games", romset.name,
                         len(junk))  # fmt: skip
            await session.commit()
            cleared += len(junk)
            # Files of other romsets can live in this folder too (shared folder names are
            # not allowed, but be safe): anything tracked in the library counts.
            tracked = {
                root / p
                for p in await session.scalars(
                    select(StoredFile.path).where(StoredFile.library_id == library.id)
                )
            }
        files = await asyncio.to_thread(_untracked, folder, tracked)
        if not files:
            continue
        importer = Importer(
            ctx.sessionmaker,
            source_kind="library_scan",
            after=After.RECYCLE,
            recycle_root=root,
            root=folder,
            job_id=ctx.job_id,
            progress=None,
            prematch=True,
            # Not queued: the next scan checks them again (cheaply, by the checksum cache), so
            # files a new DAT matches are adopted then.
            queue_unmatched="none",
            adopt=True,
        )
        summary = await importer.run(files)
        adopted += summary.imported + summary.partial
        unmatched += summary.unmatched

    async with ctx.session() as session:
        # Unmatched entries whose file was deleted by hand.
        paths = list(await session.scalars(select(UnmatchedFile.path)))
        stale = [p for p in paths if not await asyncio.to_thread(os.path.exists, p)]
        if stale:
            await session.execute(delete(UnmatchedFile).where(UnmatchedFile.path.in_(stale)))
        await session.commit()

    if unreachable:
        raise FileNotFoundError(
            f"Romset folder missing for {', '.join(unreachable)}: is the volume mounted and "
            "the library path right? Nothing was forgotten."
        )
    if not (missing or adopted or unmatched or stale or cleared) and not ctx.payload:
        return {"quiet": True}  # scheduled scan, nothing changed
    parts = [f"{adopted} files adopted"]
    if missing:
        parts.append(f"{missing} missing files forgotten")
    if unmatched:
        parts.append(f"{unmatched} files match nothing")
    if cleared:
        parts.append(f"{cleared} placeholder files of partial games recycled")
    await ctx.progress(1.0, ", ".join(parts))
    return {"adopted": adopted, "missing": missing, "unmatched": unmatched, "cleared": cleared}
