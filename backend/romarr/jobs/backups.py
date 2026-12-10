"""Job: back up the database to /config/backups, keeping the last N."""

import asyncio
from typing import Any

from romarr.backup import create_backup, prune_backups
from romarr.jobs.registry import JobContext, job_kind
from romarr.settings import load_settings


@job_kind(
    "backup.create",
    "Back up the database",
    user_startable=True,
    every=lambda s: 24 * 3600 if s.backup_keep else None,
)
async def backup_job(ctx: JobContext) -> dict[str, Any]:
    await ctx.progress(None, "Writing backup")
    async with ctx.session() as session:
        settings = await load_settings(session)
        path = await create_backup(session)
    pruned = await asyncio.to_thread(prune_backups, max(settings.backup_keep, 1))
    size = (await asyncio.to_thread(path.stat)).st_size
    await ctx.progress(1.0, f"Saved {path.name}")
    return {"file": path.name, "size": size, "pruned": pruned}
