import asyncio

from sqlalchemy import select, update

from romarr.db import get_sessionmaker
from romarr.importing.pipeline import import_lock
from romarr.jobs import JobContext, enqueue, job_kind
from romarr.models import Job, JobStatus
from romarr.worker import Worker


@job_kind("test.fail", "Always fails")
async def _fail(ctx: JobContext) -> None:
    raise RuntimeError("boom")


@job_kind("test.wait", "Waits until cancelled")
async def _wait(ctx: JobContext) -> None:
    while True:
        await ctx.progress(0.5, "waiting")
        await asyncio.sleep(0.02)


@job_kind("test.import_lock", "Holds the import lock until cancelled")
async def _hold_import_lock(ctx: JobContext) -> None:
    async with import_lock():
        while True:
            await ctx.progress(0.5, "importing")
            await asyncio.sleep(0.02)


async def _job(job_id: int) -> Job:
    async with get_sessionmaker()() as session:
        return (await session.scalars(select(Job).where(Job.id == job_id))).one()


async def _wait_for_status(job_id: int, *statuses: str, within: float = 5) -> Job:
    async with asyncio.timeout(within):
        while True:
            job = await _job(job_id)
            if job.status in statuses:
                return job
            await asyncio.sleep(0.02)


async def _start_worker() -> tuple[asyncio.Event, asyncio.Task]:
    stop = asyncio.Event()
    return stop, asyncio.create_task(Worker(poll_seconds=0.02).run(stop))


async def test_api_creates_only_user_startable_kinds(client):
    kinds = {k["kind"] for k in (await client.get("/api/jobs/kinds")).json()}
    assert "debug.sleep" in kinds and "test.fail" not in kinds

    created = await client.post("/api/jobs", json={"kind": "debug.sleep"})
    assert created.status_code == 201
    assert created.json()["status"] == "queued"
    assert created.json()["title"] == "Test job"

    assert (await client.post("/api/jobs", json={"kind": "test.fail"})).status_code == 400
    assert (await client.post("/api/jobs", json={"kind": "nope"})).status_code == 400


async def test_cancel_queued_job(client):
    job = (await client.post("/api/jobs", json={"kind": "debug.sleep"})).json()
    cancelled = await client.post(f"/api/jobs/{job['id']}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert (await client.post(f"/api/jobs/{job['id']}/cancel")).status_code == 409


async def test_worker_runs_job_to_completion(client):
    job = (
        await client.post(
            "/api/jobs", json={"kind": "debug.sleep", "payload": {"seconds": 0.05, "steps": 2}}
        )
    ).json()
    stop, task = await _start_worker()
    try:
        done = await _wait_for_status(job["id"], JobStatus.SUCCEEDED, JobStatus.FAILED)
    finally:
        stop.set()
        await task
    assert done.status == JobStatus.SUCCEEDED
    assert done.progress == 1.0
    assert done.result == {"seconds": 0.05}
    assert done.started_at is not None and done.finished_at is not None


async def test_failing_job_records_error():
    async with get_sessionmaker()() as session:
        job = await enqueue(session, "test.fail")
    stop, task = await _start_worker()
    try:
        done = await _wait_for_status(job.id, JobStatus.FAILED)
    finally:
        stop.set()
        await task
    assert done.error == "RuntimeError: boom"


async def test_cancel_running_job(client):
    async with get_sessionmaker()() as session:
        job = await enqueue(session, "test.wait")
    stop, task = await _start_worker()
    try:
        await _wait_for_status(job.id, JobStatus.RUNNING)
        response = await client.post(f"/api/jobs/{job.id}/cancel")
        assert response.json()["cancel_requested"] is True
        done = await _wait_for_status(job.id, JobStatus.CANCELLED)
    finally:
        stop.set()
        await task
    assert done.finished_at is not None


async def test_higher_priority_is_claimed_first():
    async with get_sessionmaker()() as session:
        low = await enqueue(session, "debug.sleep", priority=0)
        high = await enqueue(session, "debug.sleep", priority=10)
    worker = Worker()
    first = await worker.claim()
    second = await worker.claim()
    assert first[0] == high.id and second[0] == low.id
    assert await worker.claim() is None


async def test_interrupted_jobs_are_requeued():
    async with get_sessionmaker()() as session:
        job = await enqueue(session, "debug.sleep")
        await session.execute(
            update(Job).where(Job.id == job.id).values(status=JobStatus.RUNNING, progress=0.4)
        )
        await session.commit()
    assert await Worker().recover() == 1
    requeued = await _job(job.id)
    assert requeued.status == JobStatus.QUEUED
    assert requeued.progress is None


async def test_concurrency_limit():
    async with get_sessionmaker()() as session:
        for _ in range(3):
            await enqueue(session, "test.wait")
    worker = Worker()
    try:
        assert await worker.fill(2) == 2
        assert await worker.fill(2) == 0
        assert worker.running == 2
    finally:
        await worker.shutdown()


async def test_job_waiting_for_import_lock_frees_its_slot():
    async with get_sessionmaker()() as session:
        holder = await enqueue(session, "test.import_lock")
        waiter = await enqueue(session, "test.import_lock")
        other = await enqueue(session, "test.wait")
    worker = Worker()
    try:
        assert await worker.fill(2) == 2  # the holder, and the waiter
        await asyncio.sleep(0.1)  # let the waiter block on the lock
        assert worker.running == 1
        assert await worker.fill(2) == 1  # a scheduled job isn't held up behind them
        assert (await _job(other.id)).status == "running"
        assert (await _job(holder.id)).status == (await _job(waiter.id)).status == "running"
    finally:
        await worker.shutdown()
