from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import func, select

from romarr.catalog import checksum_matches, name_matches
from romarr.db import SessionDep
from romarr.models import Game, Rom, Romset, System

router = APIRouter(prefix="/api/search", tags=["search"])


class SearchHit(BaseModel):
    id: int
    name: str
    romset_id: int
    romset_name: str
    system_name: str
    owned: bool
    wanted: bool
    dat_status: str


class SearchResult(BaseModel):
    matched_by: str  # "name" or "checksum"
    items: list[SearchHit]


@router.get("")
async def search(
    session: SessionDep,
    q: Annotated[str, Query(min_length=1, max_length=200)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> SearchResult:
    """Search game names across all romsets, or look up a CRC32/MD5/SHA-1/SHA-256."""
    stmt = (
        select(Game, Romset.name.label("romset_name"), System.name.label("system_name"))
        .join(Romset, Romset.id == Game.romset_id)
        .join(System, System.id == Game.system_id)
    )
    if (cond := checksum_matches(q)) is not None:
        matched_by = "checksum"
        stmt = stmt.where(Game.id.in_(select(Rom.game_id).where(cond))).order_by(Game.name)
    else:
        matched_by = "name"
        stmt = stmt.where(name_matches(q)).order_by(func.similarity(Game.name, q).desc(), Game.name)
    rows = await session.execute(stmt.limit(limit))
    return SearchResult(
        matched_by=matched_by,
        items=[
            SearchHit(
                id=g.id,
                name=g.name,
                romset_id=g.romset_id,
                romset_name=romset_name,
                system_name=system_name,
                owned=g.owned,
                wanted=g.wanted,
                dat_status=g.dat_status,
            )
            for g, romset_name, system_name in rows
        ],
    )
