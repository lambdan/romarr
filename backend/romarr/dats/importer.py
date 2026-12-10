"""Turns a parsed DAT into romset/game/rom rows, creating or updating the romset."""

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import delete, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from romarr.dats.parser import ParsedDat, ParsedGame, detect_source, system_name
from romarr.importing.matching import refresh_owned
from romarr.models import (
    DatStatus,
    DatVersion,
    Game,
    Library,
    Rom,
    Romset,
    RomsetKind,
    RomStatus,
    StoredFile,
    System,
)
from romarr.naming import sanitize_filename, unique_name

BATCH = 1000


class DatImportError(Exception):
    pass


@dataclass
class ImportResult:
    romset_id: int
    romset_name: str
    created: bool
    version: str | None
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    removed: int = 0
    restored: int = 0
    duplicates: int = 0
    renamed: list[tuple[str, str]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "romset_id": self.romset_id,
            "romset_name": self.romset_name,
            "created": self.created,
            "version": self.version,
            "added": self.added,
            "updated": self.updated,
            "unchanged": self.unchanged,
            "removed": self.removed,
            "restored": self.restored,
            "duplicates": self.duplicates,
            "renamed": [{"from": a, "to": b} for a, b in self.renamed],
        }


def _countable(game: ParsedGame) -> bool:
    return not game.is_bios and any(r.status != RomStatus.NODUMP for r in game.roms)


def _rom_key(r: Any) -> tuple[Any, ...]:
    return (r.name, r.size, r.crc32, r.md5, r.sha1, r.sha256, r.status)


def _signature(roms: list[Any]) -> frozenset[str]:
    """What a game's files are, independent of names. Used to spot renamed games."""
    parts = set()
    for r in roms:
        if r.status == RomStatus.NODUMP:
            continue
        if r.sha1:
            parts.add(f"sha1:{r.sha1}")
        elif r.md5:
            parts.add(f"md5:{r.md5}")
        elif r.crc32:
            parts.add(f"crc:{r.crc32}:{r.size}")
    return frozenset(parts)


async def get_or_create_system(session: AsyncSession, name: str) -> System:
    system = await session.scalar(select(System).where(System.name == name))
    if system is None:
        system = System(name=name)
        session.add(system)
        await session.flush()
    return system


async def import_dat(
    session: AsyncSession,
    parsed: ParsedDat,
    *,
    library_id: int | None,
    stored_path: str | None = None,
) -> ImportResult:
    """Create a romset from the DAT, or update the romset with the same DAT name.

    Runs in the caller's transaction; commits at the end.
    """
    header = parsed.header
    romset = await session.scalar(select(Romset).where(Romset.dat_name == header.name))
    created = romset is None
    if romset is None:
        if library_id is None:
            raise DatImportError(f"{header.name} is a new romset: choose a library for it")
        library = await session.get(Library, library_id)
        if library is None:
            raise DatImportError("The chosen library no longer exists")
        system = await get_or_create_system(session, system_name(header.name))
        taken = set(
            await session.scalars(select(Romset.folder_name).where(Romset.library_id == library_id))
        )
        romset = Romset(
            name=header.name,
            kind=RomsetKind.DAT,
            dat_name=header.name,
            source=detect_source(header),
            system_id=system.id,
            library_id=library_id,
            folder_name=unique_name(sanitize_filename(header.name), taken),
        )
        session.add(romset)
        await session.flush()

    result = ImportResult(romset.id, romset.name, created, header.version)

    # Deduplicate names (a few DATs list the same game twice).
    games: dict[str, ParsedGame] = {}
    for game in parsed.games:
        if game.name in games:
            result.duplicates += 1
        else:
            games[game.name] = game

    existing_rows = (
        await session.execute(
            select(Game.id, Game.name, Game.dat_status, Game.description, Game.clone_of)
            .add_columns(Game.category, Game.is_bios)
            .where(Game.romset_id == romset.id)
        )
    ).all()
    existing_roms: dict[int, list[Any]] = {}
    if existing_rows:
        rows = await session.execute(
            select(
                Rom.game_id,
                Rom.name,
                Rom.size,
                Rom.crc32,
                Rom.md5,
                Rom.sha1,
                Rom.sha256,
                Rom.status,
            )
            .join(Game)
            .where(Game.romset_id == romset.id)
            .order_by(Rom.id)
        )
        for rom in rows:
            existing_roms.setdefault(rom.game_id, []).append(rom)
    by_name = {row.name: row for row in existing_rows}

    # Games that disappear from the DAT, by file signature, so renames can be detected.
    vanished_by_sig: dict[frozenset[str], Any] = {}
    for row in existing_rows:
        if row.name not in games:
            sig = _signature(existing_roms.get(row.id, []))
            if sig:
                vanished_by_sig.setdefault(sig, row)

    new_games: list[ParsedGame] = []
    replace_roms: dict[int, ParsedGame] = {}
    matched_ids: set[int] = set()
    game_updates: list[dict[str, Any]] = []

    for name, game in games.items():
        row = by_name.get(name)
        if row is None:
            row = vanished_by_sig.pop(_signature(game.roms), None) if game.roms else None
            if row is not None:
                result.renamed.append((row.name, name))
        if row is None:
            new_games.append(game)
            continue
        matched_ids.add(row.id)
        if row.dat_status == DatStatus.REMOVED:
            result.restored += 1
        old_roms = sorted(_rom_key(r) for r in existing_roms.get(row.id, []))
        new_roms = sorted(_rom_key(r) for r in game.roms)
        changed_fields = (
            row.name != name
            or row.description != game.description
            or row.clone_of != game.clone_of
            or row.category != game.category
            or row.is_bios != game.is_bios
        )
        if changed_fields or old_roms != new_roms or row.dat_status != DatStatus.PRESENT:
            game_updates.append(
                {
                    "id": row.id,
                    "name": name,
                    "description": game.description,
                    "clone_of": game.clone_of,
                    "category": game.category,
                    "is_bios": game.is_bios,
                    "countable": _countable(game),
                    "dat_status": DatStatus.PRESENT,
                }
            )
            if old_roms != new_roms:
                replace_roms[row.id] = game
            if row.name == name and row.dat_status == DatStatus.PRESENT:
                result.updated += 1
        else:
            result.unchanged += 1

    for i in range(0, len(game_updates), BATCH):
        # ORM bulk UPDATE by primary key (one executemany per batch)
        await session.execute(update(Game), game_updates[i : i + BATCH])

    removed_ids = [
        row.id
        for row in existing_rows
        if row.id not in matched_ids and row.dat_status == DatStatus.PRESENT
    ]
    result.removed = len(removed_ids)
    for i in range(0, len(removed_ids), BATCH):
        await session.execute(
            update(Game)
            .where(Game.id.in_(removed_ids[i : i + BATCH]))
            .values(dat_status=DatStatus.REMOVED)
            .execution_options(synchronize_session=False)
        )

    if replace_roms:
        ids = list(replace_roms)
        for i in range(0, len(ids), BATCH):
            await session.execute(
                delete(Rom)
                .where(Rom.game_id.in_(ids[i : i + BATCH]))
                .execution_options(synchronize_session=False)
            )
        await _insert_roms(session, replace_roms)

    result.added = len(new_games)
    for i in range(0, len(new_games), BATCH):
        chunk = new_games[i : i + BATCH]
        inserted = await session.execute(
            insert(Game).returning(Game.id, Game.name),
            [
                {
                    "romset_id": romset.id,
                    "system_id": romset.system_id,
                    "name": g.name,
                    "description": g.description,
                    "clone_of": g.clone_of,
                    "category": g.category,
                    "is_bios": g.is_bios,
                    "countable": _countable(g),
                }
                for g in chunk
            ],
        )
        ids_by_name = {row.name: row.id for row in inserted}
        await _insert_roms(session, {ids_by_name[g.name]: g for g in chunk})

    latest_stored = await session.scalar(
        select(DatVersion.stored_path)
        .where(DatVersion.romset_id == romset.id)
        .order_by(DatVersion.id.desc())
        .limit(1)
    )
    if stored_path is None or latest_stored != stored_path:  # same file again: no new history
        session.add(
            DatVersion(
                romset_id=romset.id,
                version=header.version,
                description=header.description,
                author=header.author,
                homepage=header.homepage or header.url,
                stored_path=stored_path,
                game_count=len(games),
                stats=result.as_dict(),
            )
        )
    if not result.created:
        # Changed checksums can make an owned game incomplete (or a partial one complete).
        owned_ids = await session.scalars(
            select(StoredFile.game_id)
            .join(Game, Game.id == StoredFile.game_id)
            .where(Game.romset_id == romset.id)
            .distinct()
        )
        await refresh_owned(session, list(owned_ids))
    await session.commit()
    return result


async def _insert_roms(session: AsyncSession, games: dict[int, ParsedGame]) -> None:
    rows = [
        {
            "game_id": game_id,
            "name": r.name,
            "size": r.size,
            "crc32": r.crc32,
            "md5": r.md5,
            "sha1": r.sha1,
            "sha256": r.sha256,
            "status": r.status,
        }
        for game_id, game in games.items()
        for r in game.roms
    ]
    for i in range(0, len(rows), BATCH * 5):
        await session.execute(insert(Rom), rows[i : i + BATCH * 5])
