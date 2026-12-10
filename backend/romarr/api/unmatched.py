import asyncio
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from romarr.api.jobs import JobOut, job_out
from romarr.db import SessionDep
from romarr.files.hashing import Hashes
from romarr.importing.pipeline import unmatched_dir
from romarr.jobs import PRIORITY_USER, enqueue
from romarr.models import Game, Rom, Romset, RomsetKind, UnmatchedFile, UnmatchedStatus

router = APIRouter(prefix="/api/unmatched", tags=["unmatched"])


class Suggestion(BaseModel):
    game_id: int
    game_name: str
    romset_name: str
    similarity: float


class UnmatchedOut(BaseModel):
    id: int
    name: str
    path: str
    found_in: str | None
    source: str
    size: int
    crc32: str
    sha1: str
    status: str
    created_at: datetime
    suggestions: list[Suggestion]


class UnmatchedPage(BaseModel):
    total: int
    items: list[UnmatchedOut]


class AssignBody(BaseModel):
    romset_id: int
    # Game name; defaults to the file name without its extension.
    name: str | None = Field(default=None, max_length=500)


def _stem(name: str) -> str:
    return PurePosixPath(name).stem


async def _suggest(session: SessionDep, name: str) -> list[Suggestion]:
    """Games with a similar name, eg a patched ROM named after the original."""
    stem = _stem(name)
    similarity = func.similarity(Game.name, stem)
    rows = await session.execute(
        select(Game.id, Game.name, Romset.name, similarity)
        .join(Romset, Romset.id == Game.romset_id)
        .where(Game.name.op("%")(stem))
        .order_by(similarity.desc())
        .limit(3)
    )
    return [
        Suggestion(game_id=gid, game_name=gname, romset_name=rname, similarity=round(sim, 2))
        for gid, gname, rname, sim in rows
    ]


async def _get(session: SessionDep, file_id: int) -> UnmatchedFile:
    row = await session.get(UnmatchedFile, file_id)
    if row is None:
        raise HTTPException(404, "Not found")
    return row


@router.get("")
async def list_unmatched(
    session: SessionDep,
    status: UnmatchedStatus = UnmatchedStatus.PENDING,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    suggest: bool = True,
) -> UnmatchedPage:
    base = select(UnmatchedFile).where(UnmatchedFile.status == status)
    total = await session.scalar(select(func.count()).select_from(base.subquery()))
    rows = list(
        await session.scalars(base.order_by(UnmatchedFile.id.desc()).limit(limit).offset(offset))
    )
    items = []
    for row in rows:
        full = Hashes.from_json(row.hashes).full
        items.append(
            UnmatchedOut(
                id=row.id,
                name=row.name,
                path=row.path,
                found_in=row.found_in,
                source=row.source,
                size=row.size,
                crc32=full.crc32,
                sha1=full.sha1,
                status=row.status,
                created_at=row.created_at,
                suggestions=await _suggest(session, row.name) if suggest else [],
            )
        )
    return UnmatchedPage(total=total or 0, items=items)


@router.post("/{file_id}/assign", status_code=202)
async def assign(file_id: int, body: AssignBody, session: SessionDep) -> JobOut:
    """Add the file as a new game in a custom romset, then import it."""
    row = await _get(session, file_id)
    romset = await session.get(Romset, body.romset_id)
    if romset is None or romset.kind != RomsetKind.CUSTOM:
        raise HTTPException(400, "Choose a custom romset: DAT romsets only hold DAT games")
    name = (body.name or _stem(row.name)).strip()
    if not name:
        raise HTTPException(400, "The game needs a name")
    clash = await session.scalar(
        select(Game.id).where(Game.romset_id == romset.id, func.lower(Game.name) == name.lower())
    )
    if clash:
        raise HTTPException(409, f'"{romset.name}" already has a game called "{name}"')
    full = Hashes.from_json(row.hashes).full
    game = Game(romset_id=romset.id, system_id=romset.system_id, name=name, description=name)
    game.roms = [
        Rom(
            name=f"{name}{PurePosixPath(row.name).suffix}",
            size=full.size,
            crc32=full.crc32,
            md5=full.md5,
            sha1=full.sha1,
            sha256=full.sha256,
        )
    ]
    session.add(game)
    await session.commit()
    path = Path(row.path)
    ours = path.is_relative_to(unmatched_dir())
    job = await enqueue(
        session,
        "import.files",
        {"paths": [row.path], "source": "unmatched", "after": "delete" if ours else "leave"},
        PRIORITY_USER,
    )
    return job_out(job)


@router.post("/{file_id}/ignore")
async def ignore(file_id: int, session: SessionDep) -> dict[str, bool]:
    row = await _get(session, file_id)
    row.status = UnmatchedStatus.IGNORED
    await session.commit()
    return {"ok": True}


@router.post("/{file_id}/restore")
async def restore(file_id: int, session: SessionDep) -> dict[str, bool]:
    row = await _get(session, file_id)
    row.status = UnmatchedStatus.PENDING
    await session.commit()
    return {"ok": True}


@router.delete("/{file_id}", status_code=204)
async def delete_file(file_id: int, session: SessionDep) -> Response:
    """Delete the file from disk and from the queue."""
    row = await _get(session, file_id)
    path = Path(row.path)

    def remove() -> None:
        path.unlink(missing_ok=True)
        if path.parent.parent == unmatched_dir():
            try:
                path.parent.rmdir()
            except OSError:
                pass

    await asyncio.to_thread(remove)
    await session.delete(row)
    await session.commit()
    return Response(status_code=204)
