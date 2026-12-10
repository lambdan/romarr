"""Background job worker.

Runs in the same process as the web server. Jobs are rows in the jobs table; the worker
claims them with FOR UPDATE SKIP LOCKED, so it is safe if more workers are added later.
Jobs left "running" by a crash or restart are put back in the queue on start, so job
handlers must be safe to run again.
"""

import asyncio
import logging
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from romarr.db import get_sessionmaker
from romarr.jobs import JobCancelled, JobContext, get_kind
from romarr.models import Job, JobStatus
from romarr.settings import load_settings

log = logging.getLogger(__name__)


class Worker:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession] | None = None,
        poll_seconds: float = 1.0,
    ) -> None:
        self._sessionmaker = sessionmaker or get_sessionmaker()
        self._poll_seconds = poll_seconds
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def running(self) -> int:
        return len(self._tasks)

    async def recover(self) -> int:
        """Requeue jobs that were running when the process stopped."""
        async with self._sessionmaker() as session:
            result = await session.execute(
                update(Job)
                .where(Job.status == JobStatus.RUNNING)
                .values(
                    status=JobStatus.QUEUED,
                    started_at=None,
                    progress=None,
                    message="Requeued after restart",
                )
            )
            await session.commit()
        count = result.rowcount or 0
        if count:
            log.info("Requeued %d job(s) that were interrupted", count)
        return count

    async def claim(self) -> tuple[int, str, dict[str, Any]] | None:
        next_id = (
            select(Job.id)
            .where(Job.status == JobStatus.QUEUED)
            .order_by(Job.priority.desc(), Job.id)
            .limit(1)
            .with_for_update(skip_locked=True)
            .scalar_subquery()
        )
        stmt = (
            update(Job)
            .where(Job.id == next_id)
            .values(status=JobStatus.RUNNING, started_at=func.now())
            .returning(Job.id, Job.kind, Job.payload)
        )
        async with self._sessionmaker() as session:
            row = (await session.execute(stmt)).first()
            await session.commit()
        return (row.id, row.kind, row.payload) if row else None

    async def fill(self, concurrency: int) -> int:
        """Start queued jobs until `concurrency` are running. Returns how many were started."""
        started = 0
        while self.running < concurrency:
            claimed = await self.claim()
            if claimed is None:
                break
            task = asyncio.create_task(self.execute(*claimed))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
            started += 1
        return started

    async def execute(self, job_id: int, kind: str, payload: dict[str, Any]) -> None:
        job_kind = get_kind(kind)
        ctx = JobContext(job_id, payload, self._sessionmaker)
        status, result, error = JobStatus.SUCCEEDED, None, None
        log.info("Job %d (%s) started", job_id, kind)
        try:
            if job_kind is None:
                raise ValueError(f"Unknown job kind: {kind}")
            result = await job_kind.handler(ctx)
        except JobCancelled:
            status = JobStatus.CANCELLED
        except asyncio.CancelledError:
            # Shutting down: leave the job "running" so recover() requeues it on next start.
            raise
        except Exception as exc:
            status, error = JobStatus.FAILED, f"{type(exc).__name__}: {exc}"
            log.exception("Job %d (%s) failed", job_id, kind)

        values: dict[str, Any] = {
            "status": status,
            "result": result,
            "error": error,
            "finished_at": func.now(),
        }
        if status == JobStatus.SUCCEEDED:
            values["progress"] = 1.0
        async with self._sessionmaker() as session:
            await session.execute(update(Job).where(Job.id == job_id).values(**values))
            await session.commit()
        log.info("Job %d (%s) %s", job_id, kind, status)

    async def run(self, stop: asyncio.Event) -> None:
        await self.recover()
        log.info("Worker started")
        while not stop.is_set():
            try:
                async with self._sessionmaker() as session:
                    concurrency = (await load_settings(session)).worker_concurrency
                await self.fill(concurrency)
            except Exception:
                log.exception("Worker loop error")
            try:
                await asyncio.wait_for(stop.wait(), self._poll_seconds)
            except TimeoutError:
                pass
        await self.shutdown()

    async def shutdown(self) -> None:
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        log.info("Worker stopped")
