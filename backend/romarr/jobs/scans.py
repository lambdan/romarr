"""Job: library scan (adopt files placed in romset folders by hand)."""

import asyncio
import hashlib
import logging
import os
import time
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from romarr.files.ops import recycle
from romarr.importing import sheets
from romarr.importing.formats import is_sheet
from romarr.importing.matching import refresh_owned
from romarr.importing.pipeline import After, Importer, is_filler, walk_files
from romarr.jobs.registry import JobContext, job_kind
from romarr.models import (
    Game,
    ImportResult,
    Library,
    Romset,
    StoredFile,
    StoredFormat,
    UnmatchedFile,
)

log = logging.getLogger(__name__)

HANDLED = (ImportResult.IMPORTED, ImportResult.PARTIAL, ImportResult.DUPLICATE)
# Files in romset folders modified more recently than this are left for the next scan
# (they may still be being copied in).
LIBRARY_SETTLE_SECONDS = 60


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


async def _shared_partials(session: AsyncSession, stored: list[StoredFile]) -> list[StoredFile]:
    """Files of partial games that hold nothing but files an owned game of the romset has too
    (an audio track identical across regions). Imports before this rule started the other
    regions from such a track; undo that. The owned game keeps its copy."""
    by_game: dict[int, list[StoredFile]] = {}
    for s in stored:
        by_game.setdefault(s.game_id, []).append(s)
    owned = set(
        await session.scalars(select(Game.id).where(Game.id.in_(list(by_game)), Game.owned))
    )
    owned_sha1s = {e.get("sha1") for gid in owned for s in by_game[gid] for e in s.contents or []}
    return [
        s
        for gid, files in by_game.items()
        if gid not in owned
        and all(
            s.format == StoredFormat.RAW
            and s.sha1 in owned_sha1s
            and not any(is_sheet(e.get("name", "")) for e in s.contents or [])
            for s in files
        )
        for s in files
    ]


async def _sheet_partials(
    session: AsyncSession, root: Path, stored: list[StoredFile]
) -> list[StoredFile]:
    """Files of partial games that are nothing but their cue/gdi (from a cue pack imported
    before the cue store). The sheets move to the cue store, where the bins find them."""
    by_game: dict[int, list[StoredFile]] = {}
    for s in stored:
        by_game.setdefault(s.game_id, []).append(s)
    candidates = [
        gid
        for gid, files in by_game.items()
        if all(
            s.format == StoredFormat.RAW
            and s.contents
            and all(is_sheet(e.get("name", "")) for e in s.contents)
            for s in files
        )
    ]
    if not candidates:
        return []
    partial = set(
        await session.scalars(select(Game.id).where(Game.id.in_(candidates), ~Game.owned))
    )
    out = []
    for gid in partial:
        for s in by_game[gid]:
            try:
                data = await asyncio.to_thread((root / s.path).read_bytes)
            except OSError:
                continue
            if s.sha1 and hashlib.sha1(data).hexdigest() == s.sha1:
                await sheets.keep(session, s.sha1, PurePosixPath(s.path).name, data)
                out.append(s)
    return out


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
            kept = [s for s in stored if s not in gone]
            junk = await _filler_partials(session, kept)
            junk += [s for s in await _shared_partials(session, kept) if s not in junk]
            junk += [s for s in await _sheet_partials(session, root, kept) if s not in junk]
            for s in junk:
                await asyncio.to_thread(_recycle_quietly, root, root / s.path)
                await session.delete(s)
            if junk:
                await session.flush()
                await refresh_owned(session, {s.game_id for s in junk})
                log.info("%s: forgot %d placeholder or shared files of partial games", romset.name,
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
        parts.append(f"{cleared} placeholder, shared or cue-only files of partial games recycled")
    await ctx.progress(1.0, ", ".join(parts))
    return {"adopted": adopted, "missing": missing, "unmatched": unmatched, "cleared": cleared}
