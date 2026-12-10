from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert

from romarr.api.romsets import GameSummary
from romarr.db import SessionDep
from romarr.game_collections import CollectionRules, collection_game_ids
from romarr.models import Collection, CollectionGame, CollectionKind, Game, Rom, Romset

router = APIRouter(prefix="/api/collections", tags=["collections"])


class CollectionOut(BaseModel):
    id: int
    name: str
    kind: str
    rules: CollectionRules | None
    created_at: datetime
    games: int
    owned: int


class CollectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    kind: Literal["manual", "rules"] = "manual"
    rules: CollectionRules | None = None


class CollectionPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    rules: CollectionRules | None = None


class GameIds(BaseModel):
    game_ids: list[int]


class CollectionGameOut(GameSummary):
    romset_id: int
    romset_name: str


class CollectionGamePage(BaseModel):
    total: int
    items: list[CollectionGameOut]


async def _out(session: SessionDep, c: Collection) -> CollectionOut:
    ids = await collection_game_ids(session, c)
    owned = (
        await session.scalar(select(func.count()).where(Game.id.in_(ids), Game.owned)) if ids else 0
    )
    return CollectionOut(
        id=c.id,
        name=c.name,
        kind=c.kind,
        rules=CollectionRules.model_validate(c.rules) if c.kind == CollectionKind.RULES else None,
        created_at=c.created_at,
        games=len(ids),
        owned=owned or 0,
    )


async def _get(session: SessionDep, collection_id: int) -> Collection:
    c = await session.get(Collection, collection_id)
    if c is None:
        raise HTTPException(404, "Collection not found")
    return c


@router.get("")
async def list_collections(session: SessionDep) -> list[CollectionOut]:
    return [
        await _out(session, c)
        for c in await session.scalars(select(Collection).order_by(Collection.name))
    ]


@router.post("", status_code=201)
async def create_collection(body: CollectionCreate, session: SessionDep) -> CollectionOut:
    name = body.name.strip()
    if await session.scalar(
        select(Collection.id).where(func.lower(Collection.name) == name.lower())
    ):
        raise HTTPException(409, f'There is already a collection called "{name}"')
    rules = (body.rules or CollectionRules()).model_dump() if body.kind == "rules" else {}
    c = Collection(name=name, kind=body.kind, rules=rules)
    session.add(c)
    await session.commit()
    await session.refresh(c)
    return await _out(session, c)


@router.get("/{collection_id}")
async def get_collection(collection_id: int, session: SessionDep) -> CollectionOut:
    return await _out(session, await _get(session, collection_id))


@router.patch("/{collection_id}")
async def patch_collection(
    collection_id: int, body: CollectionPatch, session: SessionDep
) -> CollectionOut:
    c = await _get(session, collection_id)
    if body.name is not None:
        c.name = body.name.strip()
    if body.rules is not None:
        if c.kind != CollectionKind.RULES:
            raise HTTPException(400, "Only rule-based collections have rules")
        c.rules = body.rules.model_dump()
    await session.commit()
    return await _out(session, c)


@router.delete("/{collection_id}", status_code=204)
async def delete_collection(collection_id: int, session: SessionDep) -> Response:
    await session.delete(await _get(session, collection_id))
    await session.commit()
    return Response(status_code=204)


@router.post("/{collection_id}/games")
async def add_games(collection_id: int, body: GameIds, session: SessionDep) -> CollectionOut:
    c = await _get(session, collection_id)
    if c.kind != CollectionKind.MANUAL:
        raise HTTPException(400, "Games are added to rule-based collections by their rules")
    existing = set(await session.scalars(select(Game.id).where(Game.id.in_(body.game_ids))))
    if existing:
        await session.execute(
            insert(CollectionGame)
            .values([{"collection_id": c.id, "game_id": g} for g in sorted(existing)])
            .on_conflict_do_nothing()
        )
    await session.commit()
    return await _out(session, c)


@router.post("/{collection_id}/games/remove")
async def remove_games(collection_id: int, body: GameIds, session: SessionDep) -> CollectionOut:
    c = await _get(session, collection_id)
    await session.execute(
        delete(CollectionGame).where(
            CollectionGame.collection_id == c.id, CollectionGame.game_id.in_(body.game_ids)
        )
    )
    await session.commit()
    return await _out(session, c)


@router.get("/{collection_id}/games")
async def list_collection_games(
    collection_id: int,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CollectionGamePage:
    ids = await collection_game_ids(session, await _get(session, collection_id))
    if not ids:
        return CollectionGamePage(total=0, items=[])
    rom_stats = (
        select(Rom.game_id, func.count(Rom.id).label("n"), func.sum(Rom.size).label("size"))
        .where(Rom.game_id.in_(ids))
        .group_by(Rom.game_id)
        .subquery()
    )
    rows = await session.execute(
        select(Game, Romset.name, rom_stats.c.n, rom_stats.c.size)
        .join(Romset, Romset.id == Game.romset_id)
        .outerjoin(rom_stats, rom_stats.c.game_id == Game.id)
        .where(Game.id.in_(ids))
        .order_by(Game.name, Romset.name)
        .limit(limit)
        .offset(offset)
    )
    items = [
        CollectionGameOut(
            id=g.id,
            name=g.name,
            wanted=g.wanted,
            owned=g.owned,
            partial=False,
            dat_status=g.dat_status,
            is_bios=g.is_bios,
            countable=g.countable,
            clone_of=g.clone_of,
            rom_count=n or 0,
            size=size,
            romset_id=g.romset_id,
            romset_name=romset_name,
        )
        for g, romset_name, n, size in rows
    ]
    return CollectionGamePage(total=len(ids), items=items)
