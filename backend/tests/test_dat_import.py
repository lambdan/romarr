import pytest
from samples import GBA_V1, GBA_V2, h
from sqlalchemy import func, select

from romarr.dats.importer import DatImportError, import_dat
from romarr.dats.parser import parse_dat
from romarr.db import get_sessionmaker
from romarr.models import DatStatus, DatVersion, Game, Library, Rom, Romset


@pytest.fixture
async def library(tmp_path) -> int:
    async with get_sessionmaker()() as session:
        lib = Library(name="Retro", path=str(tmp_path))
        session.add(lib)
        await session.commit()
        return lib.id


async def _import(data: bytes, library_id: int | None, stored: str | None = None):
    async with get_sessionmaker()() as session:
        return await import_dat(session, parse_dat(data), library_id=library_id, stored_path=stored)


async def _games() -> dict[str, Game]:
    async with get_sessionmaker()() as session:
        return {g.name: g for g in await session.scalars(select(Game))}


async def test_create(library):
    result = await _import(GBA_V1, library, "v1")
    assert result.created and result.added == 7
    async with get_sessionmaker()() as session:
        romset = await session.get(Romset, result.romset_id)
        assert romset.source == "No-Intro"
        assert romset.folder_name == "Nintendo - Game Boy Advance"
        assert romset.system.name == "Nintendo - Game Boy Advance"
        assert await session.scalar(select(func.count()).select_from(Rom)) == 7
    games = await _games()
    assert games["[BIOS] Game Boy Advance (World)"].countable is False
    assert games["Lost Prototype (USA) (Proto)"].countable is False
    assert games["Alpha Quest (USA)"].countable is True
    assert all(g.wanted and not g.owned for g in games.values())


async def test_new_romset_needs_library():
    with pytest.raises(DatImportError):
        await _import(GBA_V1, None)


async def test_update_renames_removes_adds(library):
    first = await _import(GBA_V1, library, "v1")
    async with get_sessionmaker()() as session:
        soccer = await session.scalar(select(Game).where(Game.name == "Gamma Soccer 2026 (World)"))
        soccer.wanted = False  # user choices survive updates
        await session.commit()
    before = await _games()

    result = await _import(GBA_V2, None, "v2")  # updating needs no library
    assert not result.created and result.romset_id == first.romset_id
    assert result.renamed == [("Beta Racer (Japan)", "Beta Racer (Japan) (En)")]
    assert result.added == 1  # Delta Puzzle
    assert result.removed == 1  # Gamma Soccer 2026
    assert result.updated == 1  # Alpha Quest (Europe) got a new checksum
    assert result.unchanged == 4

    after = await _games()
    assert after["Beta Racer (Japan) (En)"].id == before["Beta Racer (Japan)"].id
    removed = after["Gamma Soccer 2026 (World)"]
    assert removed.dat_status == DatStatus.REMOVED and removed.wanted is False
    async with get_sessionmaker()() as session:
        europe_rom = await session.scalar(
            select(Rom).where(Rom.game_id == after["Alpha Quest (Europe)"].id)
        )
        assert europe_rom.sha1 == h(22, 40)
        assert await session.scalar(select(func.count()).select_from(DatVersion)) == 2

    # Going back to v1 restores the removed game.
    back = await _import(GBA_V1, None, "v1-again")
    assert back.restored == 1
    assert (await _games())["Gamma Soccer 2026 (World)"].dat_status == DatStatus.PRESENT


async def test_same_file_again_adds_no_history(library):
    await _import(GBA_V1, library, "same")
    again = await _import(GBA_V1, library, "same")
    assert again.unchanged == 7 and again.added == 0
    async with get_sessionmaker()() as session:
        assert await session.scalar(select(func.count()).select_from(DatVersion)) == 1
