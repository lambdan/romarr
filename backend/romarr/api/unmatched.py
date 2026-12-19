import asyncio
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, Select, delete, func, select, update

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


class Filter(BaseModel):
    status: UnmatchedStatus = UnmatchedStatus.PENDING
    q: str | None = None  # in the name or where it was found
    source: str | None = None
    folder: str | None = None  # where it was found, subfolders included
    ext: str | None = None  # eg ".bin"; "" for files without one


class Count(BaseModel):
    key: str
    count: int
    size: int


class UnmatchedSummary(BaseModel):
    total: int
    sources: list[Count]
    extensions: list[Count]
    folders: list[Count]  # the folders (or archives) with the most files first


class BulkBody(BaseModel):
    action: Literal["ignore", "restore", "forget", "delete"]
    ids: list[int] | None = None  # these files; else every file the filter matches
    filter: Filter | None = None


# Where a file was found, without its own name: the folder, or the archive it was in.
FOLDER = func.regexp_replace(func.coalesce(UnmatchedFile.found_in, ""), "/[^/]*$", "")
EXT = func.lower(func.coalesce(func.substring(UnmatchedFile.name, r"(\.[^.]+)$"), ""))


def _where(f: Filter) -> list[ColumnElement[bool]]:
    where = [UnmatchedFile.status == f.status]
    if f.q:
        like = f"%{f.q}%"
        where.append(UnmatchedFile.name.ilike(like) | UnmatchedFile.found_in.ilike(like))
    if f.source:
        where.append(UnmatchedFile.source == f.source)
    if f.folder is not None:
        where.append(
            (FOLDER == f.folder)
            | UnmatchedFile.found_in.startswith(f.folder.rstrip("/") + "/", autoescape=True)
        )
    if f.ext is not None:
        where.append(EXT == f.ext.lower())
    return where


async def _counts(session: SessionDep, key, where, limit: int) -> list[Count]:
    stmt: Select = (
        select(key, func.count(), func.coalesce(func.sum(UnmatchedFile.size), 0))
        .where(*where)
        .group_by(key)
        .order_by(func.count().desc(), key)
        .limit(limit)
    )
    return [Count(key=k or "", count=n, size=s) for k, n, s in await session.execute(stmt)]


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
    f: Annotated[Filter, Query()],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    suggest: bool = True,
) -> UnmatchedPage:
    base = select(UnmatchedFile).where(*_where(f))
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


@router.get("/summary")
async def summary(session: SessionDep, f: Annotated[Filter, Query()]) -> UnmatchedSummary:
    """Counts by source, extension and folder, for the files the filter matches."""
    where = _where(f)
    total = await session.scalar(select(func.count()).select_from(UnmatchedFile).where(*where))
    return UnmatchedSummary(
        total=total or 0,
        sources=await _counts(session, UnmatchedFile.source, where, 20),
        extensions=await _counts(session, EXT, where, 30),
        folders=await _counts(session, FOLDER, where, 200),
    )


@router.post("/bulk")
async def bulk(body: BulkBody, session: SessionDep) -> dict[str, int]:
    """Ignore, un-ignore, forget (drop from the list, file left alone) or delete many files."""
    if body.ids is not None:
        where = [UnmatchedFile.id.in_(body.ids)]
    elif body.filter is not None:
        where = _where(body.filter)
    else:
        raise HTTPException(400, "Give ids or a filter")
    if body.action in ("ignore", "restore"):
        status = UnmatchedStatus.IGNORED if body.action == "ignore" else UnmatchedStatus.PENDING
        result = await session.execute(
            update(UnmatchedFile).where(*where).values(status=status).returning(UnmatchedFile.id)
        )
        count = len(result.all())
    else:
        rows = list(
            await session.execute(select(UnmatchedFile.id, UnmatchedFile.path).where(*where))
        )
        if body.action == "delete":
            await asyncio.to_thread(lambda: [_remove(Path(p)) for _id, p in rows])
        ids = [i for i, _p in rows]
        for i in range(0, len(ids), 5000):
            await session.execute(
                delete(UnmatchedFile).where(UnmatchedFile.id.in_(ids[i : i + 5000]))
            )
        count = len(ids)
    await session.commit()
    return {"count": count}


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
    await asyncio.to_thread(_remove, Path(row.path))
    await session.delete(row)
    await session.commit()
    return Response(status_code=204)


def _remove(path: Path) -> None:
    path.unlink(missing_ok=True)
    if path.parent.parent == unmatched_dir():
        try:
            path.parent.rmdir()
        except OSError:
            pass
