"""Sync profiles: a device folder (SD card, handheld) kept in sync with a romset or
collection. The clients (the browser, or romarr/sync_client.py on the device) ask for the
plan, compare it with the manifest they wrote last time, and fetch what changed. The server
never sees the device: the safety rules live in the clients (see the client's docstring)."""

import asyncio
import time
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from romarr.db import SessionDep
from romarr.exports.plan import ExportOptions, ExportSource, Plan, build_plan
from romarr.exports.zipstream import _chunks
from romarr.models import SyncProfile

router = APIRouter(prefix="/api/sync", tags=["sync"])

PLAN_CACHE_SECONDS = 600
_plans: dict[int, tuple[float, str, Plan]] = {}  # profile id -> (time, options key, plan)
CLIENT = Path(__file__).resolve().parent.parent / "sync_client.py"


class ProfileBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    source: ExportSource
    options: ExportOptions = ExportOptions()


class ProfileOut(ProfileBody):
    id: int
    last_synced_at: datetime | None
    created_at: datetime


class SyncEntry(BaseModel):
    path: str
    size: int
    sha1: str


class SyncPlan(BaseModel):
    profile_id: int
    name: str
    games: int
    total_bytes: int
    entries: list[SyncEntry]
    warnings: list[str]


def _out(p: SyncProfile) -> ProfileOut:
    return ProfileOut(
        id=p.id,
        name=p.name,
        source=ExportSource.model_validate(p.source),
        options=ExportOptions.model_validate(p.options),
        last_synced_at=p.last_synced_at,
        created_at=p.created_at,
    )


def _check_options(options: ExportOptions) -> None:
    if options.format not in ("as_stored", "raw"):
        raise HTTPException(400, "Sync copies files as stored or uncompressed (not zip/7z)")


async def _get(session: SessionDep, profile_id: int) -> SyncProfile:
    profile = await session.get(SyncProfile, profile_id)
    if profile is None:
        raise HTTPException(404, "Sync profile not found")
    return profile


async def _name_taken(session: SessionDep, name: str, exclude: int | None = None) -> bool:
    stmt = select(SyncProfile.id).where(func.lower(SyncProfile.name) == name.lower())
    if exclude is not None:
        stmt = stmt.where(SyncProfile.id != exclude)
    return await session.scalar(stmt) is not None


@router.get("")
async def list_profiles(session: SessionDep) -> list[ProfileOut]:
    return [_out(p) for p in await session.scalars(select(SyncProfile).order_by(SyncProfile.name))]


@router.post("", status_code=201)
async def create_profile(body: ProfileBody, session: SessionDep) -> ProfileOut:
    _check_options(body.options)
    name = body.name.strip()
    if await _name_taken(session, name):
        raise HTTPException(409, f'There is already a sync profile called "{name}"')
    profile = SyncProfile(
        name=name, source=body.source.model_dump(), options=body.options.model_dump()
    )
    session.add(profile)
    await session.commit()
    await session.refresh(profile)
    return _out(profile)


@router.put("/{profile_id}")
async def update_profile(profile_id: int, body: ProfileBody, session: SessionDep) -> ProfileOut:
    _check_options(body.options)
    profile = await _get(session, profile_id)
    name = body.name.strip()
    if await _name_taken(session, name, exclude=profile_id):
        raise HTTPException(409, f'There is already a sync profile called "{name}"')
    profile.name, profile.source = name, body.source.model_dump()
    profile.options = body.options.model_dump()
    await session.commit()
    _plans.pop(profile_id, None)
    return _out(profile)


@router.delete("/{profile_id}", status_code=204)
async def delete_profile(profile_id: int, session: SessionDep) -> Response:
    await session.delete(await _get(session, profile_id))
    await session.commit()
    _plans.pop(profile_id, None)
    return Response(status_code=204)


async def _plan(session: SessionDep, profile: SyncProfile, fresh: bool) -> Plan:
    key = repr((profile.source, profile.options))
    cached = _plans.get(profile.id)
    if (
        not fresh
        and cached
        and cached[1] == key
        and time.monotonic() - cached[0] < (PLAN_CACHE_SECONDS)
    ):
        return cached[2]
    try:
        plan = await build_plan(
            session,
            ExportSource.model_validate(profile.source),
            ExportOptions.model_validate(profile.options),
            download=True,  # only files that can be streamed as they are
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    _plans[profile.id] = (time.monotonic(), key, plan)
    return plan


@router.get("/{profile_id}/plan")
async def plan(profile_id: int, session: SessionDep) -> SyncPlan:
    """What the device folder should hold: every file with its size and SHA-1."""
    profile = await _get(session, profile_id)
    p = await _plan(session, profile, fresh=True)
    entries = [
        SyncEntry(path=e.path, size=e.size, sha1=e.sha1)
        for e in p.entries
        if e.size is not None and e.sha1
    ]
    warnings = list(p.warnings)
    if len(entries) < len(p.entries):
        warnings.append(f"{len(p.entries) - len(entries)} files can't be synced (unknown checksum)")
    return SyncPlan(
        profile_id=profile.id,
        name=profile.name,
        games=p.games,
        total_bytes=sum(e.size for e in entries),
        entries=entries,
        warnings=warnings,
    )


@router.get("/{profile_id}/file")
async def file(profile_id: int, path: str, session: SessionDep) -> StreamingResponse:
    profile = await _get(session, profile_id)
    p = await _plan(session, profile, fresh=False)
    entry = next((e for e in p.entries if e.path == path), None)
    if entry is None:
        raise HTTPException(404, "Not in this profile (sync again for a fresh plan)")
    chunks = _chunks(entry)

    async def stream():  # noqa: ANN202
        while (chunk := await asyncio.to_thread(next, chunks, None)) is not None:
            yield chunk

    headers = {"Content-Length": str(entry.size)} if entry.size is not None else {}
    return StreamingResponse(stream(), media_type="application/octet-stream", headers=headers)


@router.post("/{profile_id}/done")
async def done(profile_id: int, session: SessionDep) -> ProfileOut:
    """Clients call this after a successful sync."""
    profile = await _get(session, profile_id)
    profile.last_synced_at = datetime.now(UTC)
    await session.commit()
    return _out(profile)


@router.get("/client/romarr-sync.py")
async def client_script() -> FileResponse:
    """The command line client, for devices and browsers without folder access."""
    return FileResponse(CLIENT, media_type="text/x-python", filename="romarr-sync.py")
