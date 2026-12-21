"""The cue store: cue/gdi sheets kept until their game's bins arrive (see StoredSheet)."""

import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from romarr.importing.formats import is_sheet
from romarr.importing.matching import missing_roms
from romarr.models import Game, Rom, StoredFile, StoredSheet
from romarr.naming import rom_basename


async def keep(session: AsyncSession, sha1: str, name: str, data: bytes) -> bool:
    """Store a sheet; False if it was there already."""
    result = await session.execute(
        insert(StoredSheet)
        .values(sha1=sha1, name=name, data=data.decode("latin-1"))
        .on_conflict_do_nothing()
    )
    return bool(result.rowcount)


async def get(session: AsyncSession, sha1: str | None) -> bytes | None:
    if not sha1:
        return None
    sheet = await session.get(StoredSheet, sha1)
    return sheet.data.encode("latin-1") if sheet else None


async def write_waiting(session: AsyncSession, romset_id: int, dest: Path) -> list[Path]:
    """The stored sheets of this romset's partly owned games that miss nothing else, written
    to `dest` under their DAT names: importing them completes those games."""
    rows = await session.execute(
        select(Rom, StoredSheet.data)
        .join(StoredSheet, StoredSheet.sha1 == Rom.sha1)
        .join(Game, Game.id == Rom.game_id)
        .where(
            Game.romset_id == romset_id,
            ~Game.owned,
            select(StoredFile.id).where(StoredFile.game_id == Game.id).exists(),
        )
    )
    files = []
    for rom, data in rows:
        if not is_sheet(rom.name):
            continue
        game = await session.get(Game, rom.game_id)
        assert game is not None
        await session.refresh(game, ["roms"])
        stored = list(
            await session.scalars(select(StoredFile).where(StoredFile.game_id == game.id))
        )
        if [r.id for r in missing_roms(game.roms, stored)] != [rom.id]:
            continue
        path = dest / uuid.uuid4().hex / rom_basename(rom.name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode("latin-1"))
        files.append(path)
    return files
