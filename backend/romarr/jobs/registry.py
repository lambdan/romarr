"""Registry of job kinds and the context handed to a running job."""

import logging
import re
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from romarr.models import Job

log = logging.getLogger(__name__)


class JobCancelled(Exception):
    """Raised inside a job when the user asked to cancel it."""


class Slot:
    """A running job's place in the worker's concurrency limit."""

    waiting = False


current_slot: ContextVar[Slot | None] = ContextVar("current_slot", default=None)


@contextmanager
def waiting() -> Iterator[None]:
    """The current job is waiting (eg for the import lock): it doesn't count toward the
    worker's concurrency meanwhile, so other jobs aren't held up behind it."""
    slot = current_slot.get()
    if slot is None:
        yield
        return
    slot.waiting = True
    try:
        yield
    finally:
        slot.waiting = False


class JobContext:
    def __init__(
        self, job_id: int, payload: dict[str, Any], sessionmaker: async_sessionmaker[AsyncSession]
    ) -> None:
        self.job_id = job_id
        self.payload = payload
        self.sessionmaker = sessionmaker
        self._logged_step = ""

    async def progress(self, fraction: float | None = None, message: str | None = None) -> None:
        """Report progress (0..1) and/or a status message. Raises JobCancelled if cancelled.

        Jobs should call this regularly: it is also where cancellation is noticed.
        """
        values: dict[str, Any] = {}
        if fraction is not None:
            values["progress"] = max(0.0, min(1.0, fraction))
        if message is not None:
            values["message"] = message
            self._log_step(message)
        async with self.sessionmaker() as session:
            if values:
                stmt = (
                    update(Job)
                    .where(Job.id == self.job_id)
                    .values(**values)
                    .returning(Job.cancel_requested)
                )
            else:
                stmt = select(Job.cancel_requested).where(Job.id == self.job_id)
            cancel_requested = (await session.execute(stmt)).scalar_one()
            await session.commit()
        if cancel_requested:
            raise JobCancelled()

    def _log_step(self, message: str) -> None:
        """Each new step goes to the log, so a job that seems stuck shows where it is.
        Updates that only change a number ("Unpacking, 42%") are logged once."""
        step = re.sub(r"[\d.,%]+", "#", message)
        if step != self._logged_step:
            self._logged_step = step
            log.info("Job %d: %s", self.job_id, message)

    def session(self) -> AsyncSession:
        """A new database session for the job's own queries."""
        return self.sessionmaker()

    async def check_cancelled(self) -> None:
        await self.progress()


Handler = Callable[[JobContext], Awaitable[dict[str, Any] | None]]


@dataclass(frozen=True)
class JobKind:
    kind: str
    title: str
    handler: Handler
    # Whether the UI/API may start this job directly (vs. only internal code).
    user_startable: bool
    # For scheduled jobs: seconds between runs, from the settings (None or 0: don't run).
    every: Callable[[Any], float | None] | None = None


_registry: dict[str, JobKind] = {}


def job_kind(
    kind: str,
    title: str,
    *,
    user_startable: bool = False,
    every: Callable[[Any], float | None] | None = None,
) -> Callable[[Handler], Handler]:
    def decorator(fn: Handler) -> Handler:
        _registry[kind] = JobKind(kind, title, fn, user_startable, every)
        return fn

    return decorator


def get_kind(kind: str) -> JobKind | None:
    return _registry.get(kind)


def all_kinds() -> list[JobKind]:
    return list(_registry.values())
