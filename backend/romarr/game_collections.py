"""Working out which games are in a collection (and 1G1R for any selection)."""

from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from romarr.catalog import name_matches
from romarr.models import Collection, CollectionGame, CollectionKind, DatStatus, Game
from romarr.oneg1r import GameRow, Prefs, select_1g1r
from romarr.settings import load_settings


class CollectionRules(BaseModel):
    """Rules of a rule-based collection. Empty lists mean "all"."""

    romset_ids: list[int] = Field(default_factory=list)
    system_ids: list[int] = Field(default_factory=list)
    query: str | None = None  # every word must be in the name
    one_g1r: bool = False
    include_unreleased: bool = False  # betas, protos, demos (1G1R)
    include_bios: bool = False
    wanted_only: bool = True
    owned: Literal["any", "owned", "missing"] = "any"


async def prefs_from_settings(session: AsyncSession, **overrides: Any) -> Prefs:
    settings = await load_settings(session)
    return Prefs(
        regions=settings.region_priority,
        languages=settings.language_priority,
        **overrides,
    )


async def apply_1g1r(
    session: AsyncSession, game_ids: list[int], include_unreleased: bool = False
) -> list[int]:
    rows = await session.execute(
        select(Game.id, Game.name, Game.romset_id, Game.clone_of, Game.owned, Game.is_bios).where(
            Game.id.in_(game_ids)
        )
    )
    games = [GameRow(*r) for r in rows]
    prefs = await prefs_from_settings(session, include_unreleased=include_unreleased)
    return select_1g1r(games, prefs)


async def rule_game_ids(session: AsyncSession, rules: CollectionRules) -> list[int]:
    stmt = select(Game.id).where(Game.dat_status == DatStatus.PRESENT)
    if rules.romset_ids:
        stmt = stmt.where(Game.romset_id.in_(rules.romset_ids))
    if rules.system_ids:
        stmt = stmt.where(Game.system_id.in_(rules.system_ids))
    if rules.query and (cond := name_matches(rules.query)) is not None:
        stmt = stmt.where(cond)
    if not rules.include_bios:
        stmt = stmt.where(~Game.is_bios)
    if rules.wanted_only:
        stmt = stmt.where(Game.wanted)
    ids = list(await session.scalars(stmt))
    if rules.one_g1r:
        ids = await apply_1g1r(session, ids, rules.include_unreleased)
    if rules.owned != "any":
        owned = set(
            await session.scalars(
                select(Game.id).where(Game.id.in_(ids), Game.owned == (rules.owned == "owned"))
            )
        )
        ids = [i for i in ids if i in owned]
    return sorted(ids)


async def collection_game_ids(session: AsyncSession, collection: Collection) -> list[int]:
    if collection.kind == CollectionKind.RULES:
        return await rule_game_ids(session, CollectionRules.model_validate(collection.rules))
    return sorted(
        await session.scalars(
            select(CollectionGame.game_id).where(CollectionGame.collection_id == collection.id)
        )
    )
