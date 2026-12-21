"""Jobs: import files, scan import folders, retry unmatched files, empty recycle bins."""

import asyncio
import logging
import shutil
import time
from pathlib import Path
from typing import Any

from sqlalchemy import and_, delete, exists, func, or_, select

from romarr.files.ops import purge_recycle_bin
from romarr.importing.pipeline import After, Importer, unmatched_dir, walk_files
from romarr.jobs.registry import JobContext, job_kind
from romarr.models import (
    Game,
    ImportEvent,
    ImportResult,
    Library,
    Rom,
    RomStatus,
    SeenFile,
    UnmatchedFile,
    UnmatchedStatus,
)
from romarr.settings import ImportFolder, load_settings

log = logging.getLogger(__name__)

# A file in an import folder is left alone until it hasn't changed for this long, so files
# still being copied in aren't picked up half-written.
STABLE_SECONDS = 30


@job_kind("import.files", "Import files")
async def import_files(ctx: JobContext) -> dict[str, Any]:
    """payload: paths, source (upload/import_folder/unmatched), after, cleanup (a folder to
    remove at the end, eg the upload folder)."""
    paths = [Path(p) for p in ctx.payload["paths"]]
    files: list[Path] = []
    for p in paths:
        files += await asyncio.to_thread(walk_files, p)
    importer = Importer(
        ctx.sessionmaker,
        source_kind=ctx.payload.get("source", "upload"),
        after=After(ctx.payload.get("after", "leave")),
        job_id=ctx.job_id,
        progress=ctx.progress,
        use_cache=ctx.payload.get("source") != "upload",
    )
    summary = await importer.run(files)
    if cleanup := ctx.payload.get("cleanup"):
        await asyncio.to_thread(shutil.rmtree, cleanup, True)
    await ctx.progress(1.0, summary.message())
    return summary.as_dict()


def _moved_to(folder: ImportFolder) -> Path:
    return Path(folder.move_to) if folder.move_to else Path(folder.path) / "imported"


def _unmatched_to(folder: ImportFolder) -> Path:
    return Path(folder.unmatched_to) if folder.unmatched_to else Path(folder.path) / "unmatched"


def _folder_files(folder: ImportFolder, stable_seconds: float) -> list[Path]:
    root = Path(folder.path)
    if not root.is_dir():
        return []
    skip = {_moved_to(folder), _unmatched_to(folder)}
    now = time.time()
    out = []
    for path in walk_files(root, skip):
        try:
            if now - path.stat().st_mtime >= stable_seconds:
                out.append(path)
        except FileNotFoundError:
            continue
    return out


def _settle_seconds(ctx: JobContext) -> float:
    return float(ctx.payload.get("stable_seconds", STABLE_SECONDS))


@job_kind(
    "import.scan_folders",
    "Check import folders",
    user_startable=True,
    every=lambda s: s.import_scan_minutes * 60 if s.import_folders else None,
)
async def scan_import_folders(ctx: JobContext) -> dict[str, Any]:
    async with ctx.session() as session:
        settings = await load_settings(session)
    totals: dict[str, int] = {}
    found = 0
    for folder in settings.import_folders:
        await ctx.progress(None, f"Looking for new files in {folder.path}")
        candidates = await asyncio.to_thread(_folder_files, folder, _settle_seconds(ctx))
        new = []
        async with ctx.session() as session:
            for path in candidates:
                st = await asyncio.to_thread(path.stat)
                seen = await session.scalar(
                    select(
                        exists().where(
                            ImportEvent.source_path == str(path),
                            ImportEvent.source_size == st.st_size,
                            ImportEvent.source_mtime_ns == st.st_mtime_ns,
                        )
                    )
                )
                if not seen:
                    new.append(path)
        if not new:
            continue
        found += len(new)
        await ctx.progress(None, f"Importing {len(new)} files from {folder.path}")
        root = Path(folder.path)
        importer = Importer(
            ctx.sessionmaker,
            source_kind="import_folder",
            after=After(folder.after.value),
            move_to=_moved_to(folder),
            unmatched_after=After(folder.unmatched.value),
            unmatched_to=_unmatched_to(folder),
            job_id=ctx.job_id,
            progress=ctx.progress,
            root=root,
            # A whole collection may be dropped in: only extract archive members that match,
            # and don't copy what matches nothing into /config. It's remembered instead, so
            # a DAT added later still finds it (import.rematch_seen).
            prematch=True,
            queue_unmatched="loose",
            remember_unmatched=True,
        )
        summary = await importer.run(new)
        for k, v in summary.as_dict().items():
            totals[k] = totals.get(k, 0) + v
    if not found:
        # Nothing new: the worker drops this job instead of filling the Activity list.
        return {"quiet": True}
    await ctx.progress(1.0, f"Imported {totals.get('games', 0)} games from import folders")
    return totals


@job_kind("unmatched.rematch", "Check unmatched files again", user_startable=True)
async def rematch_unmatched(ctx: JobContext) -> dict[str, Any]:
    """Run after a DAT import: unmatched files may match a new romset now."""
    async with ctx.session() as session:
        paths = list(
            await session.scalars(
                select(UnmatchedFile.path).where(UnmatchedFile.status == UnmatchedStatus.PENDING)
            )
        )
    inbox = unmatched_dir()
    ours = [Path(p) for p in paths if Path(p).is_relative_to(inbox)]
    theirs = [Path(p) for p in paths if not Path(p).is_relative_to(inbox)]
    totals: dict[str, int] = {}
    for files, after in ((ours, After.DELETE), (theirs, After.LEAVE)):
        files = [f for f in files if await asyncio.to_thread(f.is_file)]
        if not files:
            continue
        importer = Importer(
            ctx.sessionmaker,
            source_kind="unmatched",
            after=after,
            job_id=ctx.job_id,
            progress=ctx.progress,
            root=inbox if after == After.DELETE else None,
        )
        summary = await importer.run(files)
        for k, v in summary.as_dict().items():
            totals[k] = totals.get(k, 0) + v
    await ctx.progress(1.0, f"{totals.get('games', 0)} unmatched files now match a game")
    return totals


@job_kind("import.rematch_seen", "Check import folders' unmatched files again", user_startable=True)
async def rematch_seen(ctx: JobContext) -> dict[str, Any]:
    """Run after a DAT import: files in import folders that matched nothing (archive members
    included) may match a new romset now. Only those files are read again, and only if
    unchanged since; each import folder's "after" setting applies to what gets imported."""
    async with ctx.session() as session:
        await ctx.progress(0.0, "Looking for files that matched nothing before")
        # Three plain joins rather than one with OR: each can use the indexes.
        conditions = (
            Rom.sha1 == SeenFile.sha1,
            Rom.md5 == SeenFile.md5,
            and_(Rom.crc32 == SeenFile.crc32, or_(Rom.size == SeenFile.size, Rom.size.is_(None))),
        )
        found: dict[str, tuple[int | None, int | None]] = {}
        for on in conditions:
            rows = await session.execute(
                select(SeenFile.path, SeenFile.source_size, SeenFile.source_mtime_ns)
                .distinct()
                .join(Rom, on)
                .where(Rom.status != RomStatus.NODUMP)
            )
            for path, size, mtime in rows:
                found[path] = (size, mtime)
        # Cues that matched nothing may name the bins of a game since renamed in the DAT
        # (see romarr.importing.cues): read again where they sit next to a partial game.
        name = func.lower(func.coalesce(SeenFile.member, SeenFile.path))
        partial = (
            select(ImportEvent.source_path)
            .join(Game, Game.id == ImportEvent.game_id)
            .where(ImportEvent.result == ImportResult.PARTIAL, ~Game.owned)
        )
        rows = await session.execute(
            select(SeenFile.path, SeenFile.source_size, SeenFile.source_mtime_ns)
            .distinct()
            .where(
                name.like("%.cue"),
                or_(SeenFile.member.is_(None), SeenFile.path.in_(partial)),
            )
        )
        for path, size, mtime in rows:
            found[path] = (size, mtime)

        files: list[Path] = []
        stale: list[str] = []
        for path, (size, mtime) in sorted(found.items()):
            try:
                st = await asyncio.to_thread(Path(path).stat)
            except OSError:
                stale.append(path)
                continue
            if (st.st_size, st.st_mtime_ns) != (size, mtime):
                stale.append(path)  # changed since: the folder check looks at it again
            else:
                files.append(Path(path))
        if stale:
            await session.execute(delete(SeenFile).where(SeenFile.path.in_(stale)))
            await session.commit()
        settings = await load_settings(session)

    if not files:
        return {"quiet": True}
    folders = settings.import_folders
    by_folder: dict[int | None, list[Path]] = {}
    for f in files:
        index = next((i for i, d in enumerate(folders) if f.is_relative_to(d.path)), None)
        by_folder.setdefault(index, []).append(f)
    totals: dict[str, int] = {}
    for index, group in by_folder.items():
        folder = folders[index] if index is not None else None
        root = Path(folder.path) if folder else None
        importer = Importer(
            ctx.sessionmaker,
            source_kind="rematch",
            after=After(folder.after.value) if folder else After.LEAVE,
            move_to=_moved_to(folder) if folder else None,
            job_id=ctx.job_id,
            progress=ctx.progress,
            root=root,
            prematch=True,
            queue_unmatched="none",
            remember_unmatched=True,
        )
        summary = await importer.run(group)
        for k, v in summary.as_dict().items():
            totals[k] = totals.get(k, 0) + v
    await ctx.progress(1.0, f"{totals.get('games', 0)} games from {len(files)} files")
    return {**totals, "checked": len(files), "forgotten": len(stale)}


@job_kind(
    "library.empty_recycle_bin",
    "Empty old files from recycle bins",
    user_startable=True,
    every=lambda s: 6 * 3600 if s.recycle_bin_days else None,
)
async def empty_recycle_bins(ctx: JobContext) -> dict[str, Any]:
    async with ctx.session() as session:
        days = (await load_settings(session)).recycle_bin_days
        libraries = list(await session.scalars(select(Library)))
    if not days:
        return {"quiet": True}
    removed = 0
    for lib in libraries:
        removed += await asyncio.to_thread(purge_recycle_bin, Path(lib.path), days)
    if not removed:
        return {"quiet": True}
    return {"removed": removed}
