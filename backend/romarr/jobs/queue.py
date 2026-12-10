from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from romarr.models import Job

PRIORITY_SCHEDULED = 0
PRIORITY_USER = 10


async def enqueue(
    session: AsyncSession,
    kind: str,
    payload: dict[str, Any] | None = None,
    priority: int = PRIORITY_SCHEDULED,
) -> Job:
    job = Job(kind=kind, payload=payload or {}, priority=priority)
    session.add(job)
    await session.commit()
    await session.refresh(job)
    return job
