import asyncio
import hashlib
import shutil
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy import select

from romarr.api.jobs import JobOut, job_out
from romarr.config import get_config
from romarr.db import SessionDep
from romarr.jobs import PRIORITY_USER, enqueue
from romarr.models import Game, Patch, Rom, Romset, RomsetKind
from romarr.naming import sanitize_filename
from romarr.patching import PatchError, inspect

router = APIRouter(prefix="/api/patches", tags=["patches"])

MAX_PATCH_BYTES = 512 * 1024**2


class GameRef(BaseModel):
    id: int
    name: str
    romset_name: str
    owned: bool


class PatchOut(BaseModel):
    id: int
    name: str
    format: str
    size: int
    source_crc32: str | None
    target_crc32: str | None
    created_at: datetime
    # BPS/UPS: games whose ROM has the patch's source checksum.
    suggested: list[GameRef]
    base_game: GameRef | None
    result_game: GameRef | None


class ApplyBody(BaseModel):
    base_game_id: int
    romset_id: int
    name: str | None = None


def patches_dir() -> Path:
    return get_config().config_dir / "patches"


async def _ref(session: SessionDep, game_id: int | None) -> GameRef | None:
    if game_id is None:
        return None
    game = await session.get(Game, game_id)
    if game is None:
        return None
    romset = await session.get(Romset, game.romset_id)
    return GameRef(
        id=game.id, name=game.name, romset_name=romset.name if romset else "", owned=game.owned
    )


async def _out(session: SessionDep, p: Patch) -> PatchOut:
    suggested: list[GameRef] = []
    if p.source_crc32:
        stmt = select(Rom.game_id).where(Rom.crc32 == p.source_crc32).distinct().limit(10)
        if p.source_size is not None:
            stmt = stmt.where(Rom.size == p.source_size)
        for gid in await session.scalars(stmt):
            if ref := await _ref(session, gid):
                suggested.append(ref)
        suggested.sort(key=lambda g: not g.owned)
    return PatchOut(
        id=p.id,
        name=p.name,
        format=p.format,
        size=p.size,
        source_crc32=p.source_crc32,
        target_crc32=p.target_crc32,
        created_at=p.created_at,
        suggested=suggested,
        base_game=await _ref(session, p.base_game_id),
        result_game=await _ref(session, p.result_game_id),
    )


@router.get("")
async def list_patches(session: SessionDep) -> list[PatchOut]:
    rows = await session.scalars(select(Patch).order_by(Patch.id.desc()))
    return [await _out(session, p) for p in rows]


@router.post("", status_code=201)
async def upload_patch(file: UploadFile, session: SessionDep) -> PatchOut:
    data = await file.read(MAX_PATCH_BYTES + 1)
    if len(data) > MAX_PATCH_BYTES:
        raise HTTPException(400, "That's too big for a patch")
    name = sanitize_filename(Path(file.filename or "patch").name)
    try:
        info = inspect(data, name)
    except PatchError as exc:
        raise HTTPException(400, str(exc)) from exc
    sha1 = hashlib.sha1(data).hexdigest()  # noqa: S324 - a file identity, not security
    existing = await session.scalar(select(Patch).where(Patch.sha1 == sha1))
    if existing is not None:
        return await _out(session, existing)
    path = patches_dir() / sha1 / name

    def save() -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    await asyncio.to_thread(save)
    patch = Patch(
        name=name,
        format=info.format,
        path=str(path),
        size=len(data),
        sha1=sha1,
        source_crc32=info.source_crc32,
        source_size=info.source_size,
        target_crc32=info.target_crc32,
    )
    session.add(patch)
    await session.commit()
    await session.refresh(patch)
    return await _out(session, patch)


@router.post("/{patch_id}/apply", status_code=202)
async def apply_patch(patch_id: int, body: ApplyBody, session: SessionDep) -> JobOut:
    patch = await session.get(Patch, patch_id)
    if patch is None:
        raise HTTPException(404, "Patch not found")
    romset = await session.get(Romset, body.romset_id)
    if romset is None or romset.kind != RomsetKind.CUSTOM:
        raise HTTPException(400, "Choose a custom romset for patched games")
    base = await session.get(Game, body.base_game_id)
    if base is None:
        raise HTTPException(400, "Choose the game to patch")
    if not base.owned:
        raise HTTPException(400, f"You don't have {base.name} yet: import it first")
    job = await enqueue(
        session,
        "patch.apply",
        {"patch_id": patch.id, **body.model_dump()},
        PRIORITY_USER,
    )
    return job_out(job)


@router.delete("/{patch_id}", status_code=204)
async def delete_patch(patch_id: int, session: SessionDep) -> Response:
    """Forget the patch file. A game made with it stays."""
    patch = await session.get(Patch, patch_id)
    if patch is None:
        raise HTTPException(404, "Patch not found")
    await asyncio.to_thread(shutil.rmtree, Path(patch.path).parent, True)
    await session.delete(patch)
    await session.commit()
    return Response(status_code=204)
