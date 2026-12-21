"""Job: get a romset's cue sheets from redump.info into the cue store."""

import asyncio
import hashlib
import shutil
import uuid
from typing import Any

from sqlalchemy import select

from romarr import redump
from romarr.importing import sheets
from romarr.importing.pipeline import After, Importer, work_root
from romarr.jobs.registry import JobContext, job_kind
from romarr.models import Game, Rom, Romset


@job_kind("romset.fetch_cues", "Get cue sheets from Redump")
async def fetch_cues(ctx: JobContext) -> dict[str, Any]:
    """payload: romset_id. Stores the sheets of the romset's DAT, then completes the games
    that only missed their sheet."""
    async with ctx.session() as session:
        romset = await session.get(Romset, ctx.payload["romset_id"])
        if romset is None:
            raise ValueError("The romset no longer exists")
        name, romset_id = romset.name, romset.id
    work = work_root() / f"cues-{uuid.uuid4().hex}"
    await asyncio.to_thread(work.mkdir, parents=True)
    try:
        await ctx.progress(None, "Looking up the system on redump.info")
        code = await asyncio.to_thread(redump.find_code, name)
        if code is None:
            raise ValueError(f"redump.info has no cue sheets for {name}")
        await ctx.progress(None, f"Downloading the cue sheets of {name}")
        pack = work / "pack.zip"
        await asyncio.to_thread(redump.download_pack, code, name, pack)
        found = await asyncio.to_thread(redump.read_sheets, pack)
        async with ctx.session() as session:
            ours = set(
                await session.scalars(
                    select(Rom.sha1).join(Game).where(Game.romset_id == romset_id)
                )
            )
            matched = added = 0
            for file_name, data in found:
                sha1 = hashlib.sha1(data).hexdigest()
                if sha1 in ours:
                    matched += 1
                    added += await sheets.keep(session, sha1, file_name, data)
            await session.commit()
            files = await sheets.write_waiting(session, romset_id, work / "complete")
        completed = 0
        if files:
            await ctx.progress(None, f"Completing {len(files)} games")
            importer = Importer(
                ctx.sessionmaker,
                source_kind="cue_store",
                after=After.DELETE,
                job_id=ctx.job_id,
                progress=ctx.progress,
                root=work,
            )
            completed = len((await importer.run(files)).games)
        await ctx.progress(1.0, f"{matched} cue sheets ({added} new), {completed} games completed")
        return {"sheets": matched, "new": added, "completed": completed}
    finally:
        await asyncio.to_thread(shutil.rmtree, work, True)
