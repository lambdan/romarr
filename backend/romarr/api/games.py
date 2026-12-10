from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from romarr.api.romsets import Ref
from romarr.db import SessionDep
from romarr.models import Game, Romset, System

router = APIRouter(prefix="/api/games", tags=["games"])


class RomOut(BaseModel):
    id: int
    name: str
    size: int | None
    crc32: str | None
    md5: str | None
    sha1: str | None
    sha256: str | None
    status: str


class GameDetail(BaseModel):
    id: int
    name: str
    description: str | None
    clone_of: str | None
    clone_of_id: int | None
    category: str | None
    is_bios: bool
    countable: bool
    wanted: bool
    owned: bool
    dat_status: str
    romset: Ref
    system: Ref
    roms: list[RomOut]


class GamePatch(BaseModel):
    wanted: bool


async def _detail(session, game: Game) -> GameDetail:
    romset = await session.get(Romset, game.romset_id)
    system = await session.get(System, game.system_id)
    parent_id = None
    if game.clone_of:
        parent_id = await session.scalar(
            select(Game.id).where(Game.romset_id == game.romset_id, Game.name == game.clone_of)
        )
    return GameDetail(
        id=game.id,
        name=game.name,
        description=game.description,
        clone_of=game.clone_of,
        clone_of_id=parent_id,
        category=game.category,
        is_bios=game.is_bios,
        countable=game.countable,
        wanted=game.wanted,
        owned=game.owned,
        dat_status=game.dat_status,
        romset=Ref(id=romset.id, name=romset.name),
        system=Ref(id=system.id, name=system.name),
        roms=[RomOut.model_validate(r, from_attributes=True) for r in game.roms],
    )


async def _get(session, game_id: int) -> Game:
    game = await session.get(Game, game_id, options=[selectinload(Game.roms)])
    if game is None:
        raise HTTPException(404, "Game not found")
    return game


@router.get("/{game_id}")
async def get_game(game_id: int, session: SessionDep) -> GameDetail:
    return await _detail(session, await _get(session, game_id))


@router.patch("/{game_id}")
async def patch_game(game_id: int, body: GamePatch, session: SessionDep) -> GameDetail:
    game = await _get(session, game_id)
    game.wanted = body.wanted
    await session.commit()
    return await _detail(session, game)
