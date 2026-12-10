from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update

from romarr.db import SessionDep
from romarr.jobs import PRIORITY_USER, all_kinds, enqueue, get_kind
from romarr.models import Job, JobStatus

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


class JobOut(BaseModel):
    id: int
    kind: str
    title: str
    status: str
    priority: int
    payload: dict[str, Any]
    result: dict[str, Any] | None
    progress: float | None
    message: str | None
    error: str | None
    cancel_requested: bool
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class JobKindOut(BaseModel):
    kind: str
    title: str


class JobCreate(BaseModel):
    kind: str
    payload: dict[str, Any] = Field(default_factory=dict)


def job_out(job: Job) -> JobOut:
    kind = get_kind(job.kind)
    return JobOut(
        id=job.id,
        kind=job.kind,
        title=kind.title if kind else job.kind,
        status=job.status,
        priority=job.priority,
        payload=job.payload,
        result=job.result,
        progress=job.progress,
        message=job.message,
        error=job.error,
        cancel_requested=job.cancel_requested,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
    )


@router.get("")
async def list_jobs(
    session: SessionDep,
    status: JobStatus | None = None,
    kind: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
) -> list[JobOut]:
    stmt = select(Job).order_by(Job.id.desc()).limit(limit)
    if status is not None:
        stmt = stmt.where(Job.status == status)
    if kind is not None:
        stmt = stmt.where(Job.kind == kind)
    return [job_out(job) for job in (await session.scalars(stmt)).all()]


@router.get("/kinds")
async def list_kinds() -> list[JobKindOut]:
    return [JobKindOut(kind=k.kind, title=k.title) for k in all_kinds() if k.user_startable]


@router.post("", status_code=201)
async def create_job(body: JobCreate, session: SessionDep) -> JobOut:
    kind = get_kind(body.kind)
    if kind is None or not kind.user_startable:
        raise HTTPException(400, f"Unknown job kind: {body.kind}")
    return job_out(await enqueue(session, body.kind, body.payload, PRIORITY_USER))


@router.get("/{job_id}")
async def get_job(job_id: int, session: SessionDep) -> JobOut:
    job = await session.get(Job, job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    return job_out(job)


@router.post("/{job_id}/cancel")
async def cancel_job(job_id: int, session: SessionDep) -> JobOut:
    """A queued job is cancelled at once; a running job stops at its next progress report."""
    cancelled_queued = await session.execute(
        update(Job)
        .where(Job.id == job_id, Job.status == JobStatus.QUEUED)
        .values(status=JobStatus.CANCELLED, finished_at=func.now())
    )
    changed = cancelled_queued.rowcount
    if not changed:
        flagged_running = await session.execute(
            update(Job)
            .where(Job.id == job_id, Job.status == JobStatus.RUNNING)
            .values(cancel_requested=True)
        )
        changed = flagged_running.rowcount
    await session.commit()
    job = await session.get(Job, job_id, populate_existing=True)
    if job is None:
        raise HTTPException(404, "Job not found")
    if not changed:
        raise HTTPException(409, f"Job already {job.status}")
    return job_out(job)
