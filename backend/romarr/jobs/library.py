"""Jobs that maintain files already in the library: renames after DAT updates, repacks after a
storage format change, and the incremental bitrot check."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, or_, select

from romarr.files import chd
from romarr.files.hashing import sha1_file
from romarr.files.ops import recycle
from romarr.importing.layout import (
    ApplyResult,
    apply_moves,
    plan_renames,
    plan_repacks,
    rebuild_games,
)
from romarr.importing.matching import refresh_owned
from romarr.jobs.registry import JobContext, job_kind
from romarr.models import (
    Game,
    ImportEvent,
    ImportResult,
    Library,
    Romset,
    StoredFile,
    StoredFormat,
)
from romarr.settings import load_settings
from romarr.stats import bump

log = logging.getLogger(__name__)

# What one scheduled bitrot check reads at most.
TICK_FILES = 100
TICK_BYTES = 1024**3


async def _romset(ctx: JobContext) -> Romset:
    async with ctx.session() as session:
        romset = await session.get(Romset, ctx.payload["romset_id"])
        if romset is None:
            raise ValueError("The romset no longer exists")
        return romset


@job_kind("library.rename", "Rename files")
async def rename_files(ctx: JobContext) -> dict[str, Any]:
    """payload: romset_id, game_ids (optional: only these). Safe to run again."""
    romset = await _romset(ctx)
    only = set(ctx.payload.get("game_ids") or [])
    async with ctx.session() as session:
        romset = await session.get(Romset, romset.id)
        assert romset is not None
        changes = [c for c in await plan_renames(session, romset) if not only or c.game_id in only]
    result = ApplyResult()
    simple = [c for c in changes if not c.rebuild]
    for i, change in enumerate(simple):
        await ctx.progress(0.5 * i / max(len(simple), 1), f"Renaming {change.game}")
        try:
            async with ctx.session() as session:
                romset = await session.get(Romset, romset.id)
                assert romset is not None
                await apply_moves(session, romset, change)
                await bump(session, files_renamed=len(change.moves))
                await session.commit()
            result.renamed += 1
        except OSError as exc:
            log.warning("Could not rename %s: %s", change.game, exc)
            result.failed.append(f"{change.game}: {exc}")
    rebuild = [c.game_id for c in changes if c.rebuild]
    if rebuild:
        await ctx.progress(0.5, f"Rebuilding {len(rebuild)} zips with new member names")
        result.rebuilt = await rebuild_games(ctx.sessionmaker, romset.id, rebuild)
        failed = len(rebuild) - result.rebuilt
        if failed:
            result.failed.append(f"{failed} game(s) could not be rebuilt: see the log")
        async with ctx.session() as session:
            await bump(session, files_renamed=result.rebuilt)
            await session.commit()
    await ctx.progress(1.0, f"{result.renamed + result.rebuilt} games renamed")
    if result.failed and not (result.renamed or result.rebuilt):
        raise OSError("; ".join(result.failed[:5]))
    return result.as_dict()


@job_kind("library.repack", "Repack games")
async def repack_games(ctx: JobContext) -> dict[str, Any]:
    """payload: romset_id. Stores owned games again in the romset's format."""
    romset = await _romset(ctx)
    async with ctx.session() as session:
        romset = await session.get(Romset, romset.id)
        assert romset is not None
        ids = [c.game_id for c in await plan_repacks(session, romset)]
    done = 0
    batch = 50  # one importer run per batch: bounded temp space
    for i in range(0, len(ids), batch):
        part = ids[i : i + batch]
        await ctx.progress(i / max(len(ids), 1), f"Repacking games {i + 1}-{i + len(part)}")
        done += await rebuild_games(ctx.sessionmaker, romset.id, part)
    async with ctx.session() as session:
        await bump(session, games_repacked=done)
        await session.commit()
    await ctx.progress(1.0, f"{done} of {len(ids)} games repacked")
    if ids and not done:
        raise OSError("No game could be repacked: see the log")
    return {"repacked": done, "failed": len(ids) - done}


def _check(path: Path, stored: StoredFile) -> str | None:
    """None if the file is fine, else what's wrong."""
    if not path.is_file():
        return "missing"
    if path.stat().st_size != stored.size:
        return "size changed"
    if stored.sha1 and sha1_file(path) != stored.sha1:
        return "checksum mismatch"
    return None


@job_kind(
    "library.verify",
    "Check files for bitrot",
    user_startable=True,
    every=lambda s: s.verify_every_minutes * 60 if s.verify_interval_days else None,
)
async def verify_files(ctx: JobContext) -> dict[str, Any]:
    """Re-read stored files and compare checksums. payload: romset_id (check that romset
    now) or all (check everything now). Scheduled (empty payload): check random files that
    haven't been checked in `verify_interval_days`, up to 100 files or 1 GiB (but at least
    one file, however big); it runs every few minutes, so the disks see a steady trickle.

    A damaged file goes to the recycle bin and the game counts as missing again, so a good
    copy can be imported; it is listed in the import history.
    """
    scheduled = not ctx.payload
    async with ctx.session() as session:
        settings = await load_settings(session)
        stmt = select(StoredFile.id, StoredFile.size)
        if rid := ctx.payload.get("romset_id"):
            stmt = stmt.join(Game, Game.id == StoredFile.game_id).where(Game.romset_id == rid)
        if scheduled:
            due = datetime.now(UTC) - timedelta(days=max(settings.verify_interval_days, 1))
            stmt = (
                stmt.where(or_(StoredFile.verified_at.is_(None), StoredFile.verified_at < due))
                .order_by(func.random())
                .limit(TICK_FILES)
            )
        rows = list(await session.execute(stmt))
    if scheduled and not rows:
        return {"quiet": True}
    if scheduled:
        # Up to TICK_FILES random files, stopping once TICK_BYTES are reached: a hundred
        # small ROMs, or one big disc image.
        picked, size_sum = [], 0
        for row in rows:
            if picked and size_sum + row[1] > TICK_BYTES:
                continue
            picked.append(row)
            size_sum += row[1]
        rows = picked
    todo = [sid for sid, _size in rows]
    total = sum(size for _sid, size in rows)

    checked = damaged = read = 0
    problems: list[str] = []
    for sid in todo:
        async with ctx.session() as session:
            s = await session.get(StoredFile, sid)
            if s is None:
                continue
            library = await session.get(Library, s.library_id)
            assert library is not None
            root = Path(library.path)
            path = root / s.path
            await ctx.progress(read / max(total, 1), f"Checking {path.name}")
            if not await asyncio.to_thread(root.is_dir):
                raise FileNotFoundError(f"Library folder {root} is missing: is it mounted?")
            problem = await asyncio.to_thread(_check, path, s)
            if problem is None and s.format == StoredFormat.CHD and chd.available():
                try:
                    await chd.verify(path)
                except chd.ChdError:
                    problem = "CHD verification failed"
            checked += 1
            read += s.size
            if problem is None:
                s.verified_at = datetime.now(UTC)
                await bump(session, files_verified=1, bytes_verified=s.size)
                await session.commit()
                continue
            damaged += 1
            game = await session.get(Game, s.game_id)
            name = game.name if game else s.path
            problems.append(f"{name}: {problem}")
            log.warning("%s: %s", path, problem)
            message = f"{problem}; the file was forgotten"
            if problem != "missing" and await asyncio.to_thread(path.exists):
                moved = await asyncio.to_thread(recycle, root, path)
                message = f"{problem}; moved to {moved.relative_to(root)}"
            session.add(
                ImportEvent(
                    job_id=ctx.job_id,
                    source="verify",
                    source_path=str(path),
                    name=path.name,
                    size=s.size,
                    sha1=s.sha1,
                    result=ImportResult.FAILED,
                    game_id=s.game_id,
                    message=message,
                )
            )
            await session.delete(s)
            await session.flush()
            await refresh_owned(session, [s.game_id])
            await bump(session, files_verified=1, bitrot_found=int(problem != "missing"))
            await session.commit()
    if scheduled and not damaged:
        return {"quiet": True}
    message = f"{checked} files checked"
    if damaged:
        message += f", {damaged} damaged or missing"
    await ctx.progress(1.0, message)
    return {"checked": checked, "bytes": read, "damaged": damaged, "problems": problems[:50]}
