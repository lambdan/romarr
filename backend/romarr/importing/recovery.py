"""Run on start: finish or roll back interrupted file operations and clear work folders."""

import asyncio
import logging
import shutil

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from romarr.files.ops import recover_file_ops
from romarr.importing.matching import refresh_owned
from romarr.importing.pipeline import work_root

log = logging.getLogger(__name__)


async def recover_files(sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    # Extracted archives from imports that were interrupted; the job runs again from scratch.
    await asyncio.to_thread(shutil.rmtree, work_root(), True)
    async with sessionmaker() as session:
        games = await recover_file_ops(session)
        if games:
            await refresh_owned(session, games)
            await session.commit()
