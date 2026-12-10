"""Lifetime counters shown on the Stats page."""

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from romarr.models import Stat

# key -> label, in display order
COUNTERS = {
    "files_processed": "Files checked",
    "bytes_read": "Data read",
    "games_imported": "Games imported",
    "duplicates_found": "Duplicates found",
    "bytes_saved_compression": "Space saved by compression",
    "hardlinks_made": "Hardlinks made",
    "bytes_saved_hardlinks": "Space saved by hardlinks",
    "files_adopted": "Files adopted from library folders",
    "files_cleaned": "Files cleaned up after bulk scans",
    "bytes_cleaned": "Space freed by cleanups",
    "files_verified": "Files verified",
    "bytes_verified": "Data verified",
    "bitrot_found": "Damaged files found",
    "files_renamed": "Files renamed",
    "games_repacked": "Games repacked",
}


async def bump(session: AsyncSession, **counters: int) -> None:
    """Add to counters. Part of the caller's transaction."""
    for key, value in counters.items():
        if not value:
            continue
        stmt = insert(Stat).values(key=key, value=value)
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=[Stat.key], set_={"value": Stat.value + stmt.excluded.value}
            )
        )
