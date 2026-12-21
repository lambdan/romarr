import asyncio
import shutil
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from romarr.api.jobs import JobOut, job_out
from romarr.catalog import GameFilter, apply_filter, counts_query, name_matches
from romarr.dats.importer import get_or_create_system
from romarr.db import SessionDep
from romarr.importing.formats import RomsetFormat
from romarr.importing.layout import plan_renames, plan_repacks
from romarr.jobs import PRIORITY_USER, enqueue
from romarr.models import DatVersion, Game, Library, Rom, Romset, RomsetKind, StoredFile, System
from romarr.naming import sanitize_filename, unique_name

router = APIRouter(prefix="/api/romsets", tags=["romsets"])


class Ref(BaseModel):
    id: int
    name: str


class RomsetCounts(BaseModel):
    total: int = 0
    wanted: int = 0
    owned: int = 0
    missing: int = 0
    unwanted: int = 0
    removed: int = 0
    bios: int = 0


class RomsetOut(BaseModel):
    id: int
    name: str
    kind: str
    source: str
    system: Ref
    library: Ref
    folder_name: str
    path: str
    storage_format: str
    dat_version: str | None
    dat_imported_at: datetime | None
    counts: RomsetCounts
    size_on_disk: int = 0  # bytes of the files in its folder


class GameSummary(BaseModel):
    id: int
    name: str
    wanted: bool
    owned: bool
    partial: bool  # some files present, not all
    dat_status: str
    is_bios: bool
    countable: bool
    clone_of: str | None
    rom_count: int
    size: int | None


class GamePage(BaseModel):
    total: int
    items: list[GameSummary]


class CustomRomsetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    library_id: int
    system_id: int | None = None
    system_name: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def _one_system(self) -> "CustomRomsetCreate":
        if (self.system_id is None) == (not self.system_name):
            raise ValueError("Give either system_id or system_name")
        return self


class WantedUpdate(BaseModel):
    wanted: bool
    # Either explicit games, or every game matching a filter + search (eg all "FIFA" games).
    game_ids: list[int] | None = None
    filter: GameFilter | None = None
    q: str | None = None


async def _romset_out(session: SessionDep, romsets: list[Romset]) -> list[RomsetOut]:
    if not romsets:
        return []
    ids = [r.id for r in romsets]
    counts = {
        row.romset_id: row
        for row in await session.execute(counts_query().where(Game.romset_id.in_(ids)))
    }
    latest = (
        select(DatVersion.romset_id, func.max(DatVersion.id).label("id"))
        .where(DatVersion.romset_id.in_(ids))
        .group_by(DatVersion.romset_id)
        .subquery()
    )
    versions = {
        v.romset_id: v
        for v in await session.scalars(
            select(DatVersion).join(latest, DatVersion.id == latest.c.id)
        )
    }
    sizes = dict(
        (
            await session.execute(
                select(Game.romset_id, func.sum(StoredFile.size))
                .join(StoredFile, StoredFile.game_id == Game.id)
                .where(Game.romset_id.in_(ids))
                .group_by(Game.romset_id)
            )
        ).all()
    )
    out = []
    for r in romsets:
        c = counts.get(r.id)
        v = versions.get(r.id)
        out.append(
            RomsetOut(
                id=r.id,
                name=r.name,
                kind=r.kind,
                source=r.source,
                system=Ref(id=r.system.id, name=r.system.name),
                library=Ref(id=r.library.id, name=r.library.name),
                folder_name=r.folder_name,
                path=str(PurePosixPath(r.library.path) / r.folder_name),
                storage_format=r.storage_format,
                dat_version=v.version if v else None,
                dat_imported_at=v.imported_at if v else None,
                counts=RomsetCounts(
                    **{k: getattr(c, k) for k in RomsetCounts.model_fields} if c else {}
                ),
                size_on_disk=int(sizes.get(r.id) or 0),
            )
        )
    return out


async def _get_romset(session: SessionDep, romset_id: int) -> Romset:
    romset = await session.get(Romset, romset_id)
    if romset is None:
        raise HTTPException(404, "Romset not found")
    return romset


@router.get("")
async def list_romsets(session: SessionDep) -> list[RomsetOut]:
    romsets = list(await session.scalars(select(Romset).order_by(Romset.name)))
    return await _romset_out(session, romsets)


@router.post("", status_code=201)
async def create_custom_romset(body: CustomRomsetCreate, session: SessionDep) -> RomsetOut:
    """A romset you fill yourself: hacks, translations, homebrew."""
    library = await session.get(Library, body.library_id)
    if library is None:
        raise HTTPException(400, "Library not found")
    if body.system_id is not None:
        system = await session.get(System, body.system_id)
        if system is None:
            raise HTTPException(400, "System not found")
    else:
        system = await get_or_create_system(session, body.system_name.strip())
    taken = set(
        await session.scalars(select(Romset.folder_name).where(Romset.library_id == library.id))
    )
    name = body.name.strip()
    romset = Romset(
        name=name,
        kind=RomsetKind.CUSTOM,
        source="Custom",
        system_id=system.id,
        library_id=library.id,
        folder_name=unique_name(sanitize_filename(name), taken),
    )
    session.add(romset)
    await session.commit()
    romset = await session.get(Romset, romset.id, populate_existing=True)
    return (await _romset_out(session, [romset]))[0]


@router.get("/{romset_id}")
async def get_romset(romset_id: int, session: SessionDep) -> RomsetOut:
    return (await _romset_out(session, [await _get_romset(session, romset_id)]))[0]


class RomsetPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=300)
    storage_format: RomsetFormat | None = None


@router.patch("/{romset_id}")
async def patch_romset(romset_id: int, body: RomsetPatch, session: SessionDep) -> RomsetOut:
    """Rename, or change how newly imported games are stored. Games already in the library
    keep their format until a repack (planned)."""
    romset = await _get_romset(session, romset_id)
    if body.name is not None:
        romset.name = body.name.strip()
    if body.storage_format is not None:
        romset.storage_format = body.storage_format
    await session.commit()
    return (await _romset_out(session, [romset]))[0]


@router.delete("/{romset_id}", status_code=204)
async def delete_romset(romset_id: int, session: SessionDep) -> Response:
    """Removes the romset and its games from romArr. Files on disk are not touched."""
    await session.delete(await _get_romset(session, romset_id))
    await session.commit()
    return Response(status_code=204)


def _games_query(romset_id: int, game_filter: GameFilter, q: str | None):
    stmt = apply_filter(select(Game).where(Game.romset_id == romset_id), game_filter)
    if q and (cond := name_matches(q)) is not None:
        stmt = stmt.where(cond)
    return stmt


@router.get("/{romset_id}/games")
async def list_games(
    romset_id: int,
    session: SessionDep,
    filter: GameFilter = GameFilter.ALL,
    q: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> GamePage:
    await _get_romset(session, romset_id)
    base = _games_query(romset_id, filter, q)
    total = await session.scalar(select(func.count()).select_from(base.subquery()))
    page = base.order_by(Game.name).limit(limit).offset(offset).subquery()
    rows = await session.execute(
        select(
            page,
            func.count(Rom.id).label("rom_count"),
            func.sum(Rom.size).label("size"),
            select(func.count(StoredFile.id))
            .where(StoredFile.game_id == page.c.id)
            .scalar_subquery()
            .label("stored_count"),
        )
        .outerjoin(Rom, Rom.game_id == page.c.id)
        .group_by(*page.c)
        .order_by(page.c.name)
    )
    items = [
        GameSummary(
            id=row.id,
            name=row.name,
            wanted=row.wanted,
            owned=row.owned,
            partial=not row.owned and row.stored_count > 0,
            dat_status=row.dat_status,
            is_bios=row.is_bios,
            countable=row.countable,
            clone_of=row.clone_of,
            rom_count=row.rom_count,
            size=row.size,
        )
        for row in rows
    ]
    return GamePage(total=total or 0, items=items)


@router.post("/{romset_id}/wanted")
async def set_wanted(romset_id: int, body: WantedUpdate, session: SessionDep) -> dict[str, int]:
    """Mark games wanted or not wanted. Returns how many games changed."""
    await _get_romset(session, romset_id)
    stmt = update(Game).where(Game.romset_id == romset_id, Game.wanted != body.wanted)
    if body.game_ids is not None:
        stmt = stmt.where(Game.id.in_(body.game_ids))
    else:
        selected = _games_query(romset_id, body.filter or GameFilter.ALL, body.q)
        stmt = stmt.where(Game.id.in_(selected.with_only_columns(Game.id)))
    result = await session.execute(stmt.values(wanted=body.wanted))
    await session.commit()
    return {"changed": result.rowcount or 0}


@router.post("/{romset_id}/scan", status_code=202)
async def scan_romset(romset_id: int, session: SessionDep) -> JobOut:
    """Adopt files put in this romset's folder by hand, and forget files deleted by hand."""
    await _get_romset(session, romset_id)
    job = await enqueue(session, "library.scan", {"romset_id": romset_id}, PRIORITY_USER)
    return job_out(job)


class PlannedChange(BaseModel):
    game_id: int
    game: str
    moves: list[dict[str, str]]
    rebuild: bool


class ChangePlan(BaseModel):
    total: int
    items: list[PlannedChange]  # the first 500


class RenameRequest(BaseModel):
    game_ids: list[int] | None = None


@router.get("/{romset_id}/renames")
async def preview_renames(romset_id: int, session: SessionDep) -> ChangePlan:
    """Files whose names no longer match the DAT (eg after a DAT update)."""
    romset = await _get_romset(session, romset_id)
    changes = await plan_renames(session, romset)
    return ChangePlan(
        total=len(changes), items=[PlannedChange(**c.as_dict()) for c in changes[:500]]
    )


@router.post("/{romset_id}/renames", status_code=202)
async def apply_renames(romset_id: int, body: RenameRequest, session: SessionDep) -> JobOut:
    await _get_romset(session, romset_id)
    payload: dict = {"romset_id": romset_id}
    if body.game_ids:
        payload["game_ids"] = body.game_ids
    return job_out(await enqueue(session, "library.rename", payload, PRIORITY_USER))


@router.get("/{romset_id}/repack")
async def preview_repack(romset_id: int, session: SessionDep) -> ChangePlan:
    """Owned games not stored in the romset's storage format."""
    romset = await _get_romset(session, romset_id)
    changes = await plan_repacks(session, romset)
    return ChangePlan(
        total=len(changes), items=[PlannedChange(**c.as_dict()) for c in changes[:500]]
    )


@router.post("/{romset_id}/repack", status_code=202)
async def repack(romset_id: int, session: SessionDep) -> JobOut:
    await _get_romset(session, romset_id)
    job = await enqueue(session, "library.repack", {"romset_id": romset_id}, PRIORITY_USER)
    return job_out(job)


class LibraryChange(BaseModel):
    library_id: int
    move_files: bool = True


class LibraryChangePlan(BaseModel):
    files: int
    bytes: int
    source: str  # the romset folder now
    target: str  # where it will be
    free: int | None  # free space in the target library
    problem: str | None = None  # why it can't be done


async def _plan_library_change(
    session: AsyncSession, romset: Romset, library_id: int
) -> LibraryChangePlan:
    target = await session.get(Library, library_id)
    if target is None:
        raise HTTPException(400, "Library not found")
    files, size = (
        await session.execute(
            select(func.count(StoredFile.id), func.coalesce(func.sum(StoredFile.size), 0))
            .join(Game, Game.id == StoredFile.game_id)
            .where(Game.romset_id == romset.id, StoredFile.library_id != target.id)
        )
    ).one()
    try:
        free = (await asyncio.to_thread(shutil.disk_usage, target.path)).free
    except OSError:
        free = None
    problem = None
    clash = await session.scalar(
        select(Romset.name).where(
            Romset.library_id == target.id,
            Romset.id != romset.id,
            func.lower(Romset.folder_name) == romset.folder_name.lower(),
        )
    )
    if target.id == romset.library_id:
        problem = f"{romset.name} is already in {target.name}"
    elif clash:
        problem = f"{clash} already uses the folder {romset.folder_name} in {target.name}"
    elif free is None:
        problem = f"{target.path} can't be read: is the volume mounted?"
    return LibraryChangePlan(
        files=files,
        bytes=int(size),
        source=str(Path(romset.library.path) / romset.folder_name),
        target=str(Path(target.path) / romset.folder_name),
        free=free,
        problem=problem,
    )


@router.get("/{romset_id}/library")
async def preview_library_change(
    romset_id: int, library_id: int, session: SessionDep
) -> LibraryChangePlan:
    """What moving the romset to another library involves."""
    return await _plan_library_change(session, await _get_romset(session, romset_id), library_id)


@router.post("/{romset_id}/library", status_code=202)
async def change_library(romset_id: int, body: LibraryChange, session: SessionDep) -> JobOut:
    """Put the romset in another library: move its files there (a job), or, with
    move_files false, just point it there (the files were moved by hand)."""
    romset = await _get_romset(session, romset_id)
    plan = await _plan_library_change(session, romset, body.library_id)
    if plan.problem:
        raise HTTPException(400, plan.problem)
    if body.move_files and plan.free is not None and plan.free < plan.bytes:
        raise HTTPException(400, "Not enough free space in the new library")
    payload = {"romset_id": romset_id, "library_id": body.library_id, "move": body.move_files}
    return job_out(await enqueue(session, "library.move_romset", payload, PRIORITY_USER))


@router.post("/{romset_id}/cues", status_code=202)
async def fetch_cues(romset_id: int, session: SessionDep) -> JobOut:
    """Get the romset's cue sheets from redump.info (needs internet)."""
    await _get_romset(session, romset_id)
    job = await enqueue(session, "romset.fetch_cues", {"romset_id": romset_id}, PRIORITY_USER)
    return job_out(job)


@router.post("/{romset_id}/verify", status_code=202)
async def verify_romset(romset_id: int, session: SessionDep) -> JobOut:
    """Check every file of the romset for bitrot now."""
    await _get_romset(session, romset_id)
    job = await enqueue(session, "library.verify", {"romset_id": romset_id}, PRIORITY_USER)
    return job_out(job)
