"""Jobs: unpack a game for a browser download (CHD/RVZ to .iso or .bin/.cue), and remove
prepared downloads after a while."""

import asyncio
import shutil
import time
from pathlib import Path
from typing import Any

from romarr.config import get_config
from romarr.exports.plan import ExportOptions, ExportSource, build_plan
from romarr.exports.writer import STAGING, FolderWriter
from romarr.files import chd
from romarr.jobs.registry import JobContext, job_kind
from romarr.models import Game

KEEP_SECONDS = 3600  # long enough to come back for it, short enough not to fill /config


def downloads_dir() -> Path:
    return get_config().config_dir / "downloads"


def prepared_dir(job_id: int) -> Path:
    return downloads_dir() / str(job_id)


@job_kind("download.prepare", "Prepare download")
async def prepare_download(ctx: JobContext) -> dict[str, Any]:
    """payload: game_id. Unpacks the game into /config/downloads/<job id>/ (kept for an hour),
    following chdman's progress."""
    async with ctx.session() as session:
        game = await session.get(Game, ctx.payload["game_id"])
        if game is None:
            raise ValueError("Game not found")
        name = game.name
        options = ExportOptions(format="raw", m3u=False, include_bios=True)
        plan = await build_plan(session, ExportSource(game_ids=[game.id]), options)
    if not plan.entries:
        raise ValueError(f"{name} isn't in the library")

    dest = prepared_dir(ctx.job_id)
    await asyncio.to_thread(shutil.rmtree, dest, True)  # a requeued job starts over

    async def chdman_progress(fraction: float) -> None:
        await ctx.progress(fraction, f"Unpacking {name}: {fraction:.0%}")

    await ctx.progress(0.0, f"Unpacking {name}")
    token = chd.progress_hook.set(chdman_progress)
    try:
        result = await FolderWriter(dest, options).write(plan)
    except BaseException:
        await asyncio.to_thread(shutil.rmtree, dest, True)
        raise
    finally:
        chd.progress_hook.reset(token)
    if result.failed:
        await asyncio.to_thread(shutil.rmtree, dest, True)
        raise OSError("; ".join(result.failed[:3]))

    files = [e.path for e in plan.entries]
    size = sum((dest / f).stat().st_size for f in files)
    await ctx.progress(1.0, f"{name} is ready to download")
    return {"game_id": ctx.payload["game_id"], "name": name, "files": files, "size": size}


@job_kind(
    "download.cleanup", "Remove old prepared downloads", user_startable=True, every=lambda _s: 600
)
async def cleanup_downloads(ctx: JobContext) -> dict[str, Any]:
    root = downloads_dir()

    def remove_old() -> int:
        if not root.is_dir():
            return 0
        removed = 0
        cutoff = time.time() - KEEP_SECONDS
        for folder in root.iterdir():
            # The staging folder is there while the job still writes.
            if folder.stat().st_mtime < cutoff and not (folder / STAGING).exists():
                shutil.rmtree(folder, ignore_errors=True)
                removed += 1
        return removed

    removed = await asyncio.to_thread(remove_old)
    if not removed:
        return {"quiet": True}
    return {"removed": removed}
