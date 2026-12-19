"""Jobs that maintain files already in the library: renames after DAT updates, repacks after a
storage format change, and the incremental bitrot check."""

import asyncio
import logging
import os
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, or_, select

from romarr.files import chd
from romarr.files.hashing import sha1_file
from romarr.files.ops import _remove_empty_parents, file_id, place, recycle
from romarr.importing.layout import (
    ApplyResult,
    apply_moves,
    plan_renames,
    plan_repacks,
    rebuild_games,
)
from romarr.importing.matching import refresh_owned
from romarr.importing.pipeline import FREE_SPACE_MARGIN, import_lock
from romarr.jobs.queue import PRIORITY_USER, enqueue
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


@job_kind("library.move_romset", "Move a romset to another library")
async def move_romset(ctx: JobContext) -> dict[str, Any]:
    """payload: romset_id, library_id, move (bool, default true).

    With move, every file is copied to the same place under the new library (hardlinked to
    an identical file already there, or renamed if both are on one filesystem), checked
    against its SHA-1, then the original is deleted. The romset switches over once all its
    files are there, so a failed or interrupted move is finished by running it again.
    Without move, the files are expected to be there already (moved by hand): the romset is
    pointed at the new library and a library scan checks it.
    """
    move = ctx.payload.get("move", True)
    async with import_lock():  # no import places files in this romset meanwhile
        async with ctx.session() as session:
            romset = await session.get(Romset, ctx.payload["romset_id"])
            target = await session.get(Library, ctx.payload["library_id"])
            if romset is None or target is None:
                raise ValueError("The romset or library no longer exists")
            name, folder, target_id = romset.name, romset.folder_name, target.id
            old_folder = Path(romset.library.path) / folder
            target_root = Path(target.path)
            stored = list(
                await session.scalars(
                    select(StoredFile)
                    .join(Game, Game.id == StoredFile.game_id)
                    .where(Game.romset_id == romset.id, StoredFile.library_id != target.id)
                    .order_by(StoredFile.path)
                )
            )
            if not move:
                for st in stored:
                    st.library_id = target.id
                    try:
                        info = await asyncio.to_thread((target_root / st.path).stat)
                        st.device, st.inode = file_id(info)
                    except OSError:
                        pass  # the library scan forgets it, unless the whole folder is missing
                romset.library_id = target.id
                await session.commit()
                await enqueue(session, "library.scan", {"romset_id": romset.id}, PRIORITY_USER)
                await ctx.progress(1.0, f"{name} now uses {target.name}")
                return {"moved": 0, "repointed": len(stored)}
            need = sum(st.size for st in stored)
            free = (await asyncio.to_thread(shutil.disk_usage, target_root)).free
            if free < need + FREE_SPACE_MARGIN:
                raise OSError(f"Not enough free space in {target.name} for {name}")
            ids = [st.id for st in stored]

        moved = missing = 0
        failed: list[str] = []
        for i, sid in enumerate(ids):
            async with ctx.session() as session:
                st = await session.get(StoredFile, sid)
                target = await session.get(Library, target_id)
                if st is None or target is None:
                    continue
                await ctx.progress(i / max(len(ids), 1), f"Moving {st.path}")
                old_lib = await session.get(Library, st.library_id)
                assert old_lib is not None
                old_root = Path(old_lib.path)
                src = old_root / st.path
                try:
                    there = await session.scalar(
                        select(StoredFile).where(
                            StoredFile.library_id == target_id, StoredFile.path == st.path
                        )
                    )
                    if there is None or there.game_id != st.game_id:
                        if not await asyncio.to_thread(src.is_file):
                            missing += 1  # deleted by hand: nothing to move
                            await session.delete(st)
                            await session.commit()
                            continue
                        # An identical file already in the new library: link to it.
                        twin = await session.scalar(
                            select(StoredFile).where(
                                StoredFile.library_id == target_id,
                                StoredFile.sha1 == st.sha1,
                                StoredFile.size == st.size,
                                StoredFile.format == st.format,
                            )
                        )
                        link_from = src
                        if twin is not None and (target_root / twin.path).is_file():
                            link_from = target_root / twin.path
                        data = {
                            "game_id": st.game_id,
                            "format": st.format,
                            "sha1": st.sha1,
                            "contents": st.contents,
                            "sheets": st.sheets,
                        }
                        await place(session, target, st.path, data, link_from=link_from,
                                    stats=False)  # fmt: skip
                    # (else: copied before an interruption, only the original is left to remove)
                    await session.delete(st)
                    await session.commit()
                except OSError as exc:
                    await session.rollback()
                    log.warning("Could not move %s: %s", src, exc)
                    failed.append(f"{st.path}: {exc}")
                    continue
                await asyncio.to_thread(_unlink_moved, old_root, src)
                moved += 1

        async with ctx.session() as session:
            romset = await session.get(Romset, ctx.payload["romset_id"])
            assert romset is not None
            if failed:
                await refresh_owned(session, set(
                    await session.scalars(select(Game.id).where(Game.romset_id == romset.id))
                ))  # fmt: skip
                await session.commit()
                raise OSError(
                    f"{len(failed)} file(s) could not be moved (run the move again to finish): "
                    + "; ".join(failed[:3])
                )
            romset.library_id = target_id
            if missing:
                await refresh_owned(session, set(
                    await session.scalars(select(Game.id).where(Game.romset_id == romset.id))
                ))  # fmt: skip
            await session.commit()
        await asyncio.to_thread(_remove_empty_tree, old_folder)
    await ctx.progress(1.0, f"{name}: {moved} files moved")
    return {"moved": moved, "missing": missing}


def _unlink_moved(root: Path, path: Path) -> None:
    path.unlink(missing_ok=True)
    _remove_empty_parents(path.parent, root)


def _remove_empty_tree(folder: Path) -> None:
    """Remove the old romset folder if nothing (of the user's) is left in it."""
    if not folder.is_dir():
        return
    for dirpath, _dirs, _files in os.walk(folder, topdown=False):
        try:
            os.rmdir(dirpath)
        except OSError:
            pass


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

    checked = damaged = unreadable = read = 0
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
            try:
                problem = await asyncio.to_thread(_check, path, s)
            except OSError as exc:
                # A read error says more about the disk than the file: report it, keep the
                # file, and check it again next time.
                log.warning("Could not read %s: %s", path, exc)
                problems.append(f"{s.path}: could not read ({exc.strerror or exc})")
                read += s.size
                unreadable += 1
                continue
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
    if scheduled and not damaged and not unreadable:
        return {"quiet": True}
    message = f"{checked} files checked"
    if damaged:
        message += f", {damaged} damaged or missing"
    if unreadable:
        message += f", {unreadable} could not be read (kept)"
    await ctx.progress(1.0, message)
    return {
        "checked": checked,
        "bytes": read,
        "damaged": damaged,
        "unreadable": unreadable,
        "problems": problems[:50],
    }
