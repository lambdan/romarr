"""Where a romset's files should be, compared with where they are.

After a DAT update a game may have a new name: its files are renamed (a preview is shown
first, like Sonarr's rename preview). After the romset's storage format changes, games are
repacked. Both are planned here and carried out by the jobs in romarr.jobs.library.
"""

import asyncio
import os
import re
import shutil
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from romarr.files.ops import _remove_empty_parents, place
from romarr.files.torrentzip import MAX_SIZE
from romarr.importing.formats import is_sheet, resolve_format
from romarr.importing.matching import pair_entries_with_roms, required_roms
from romarr.importing.pipeline import After, Importer, work_root
from romarr.models import Game, Rom, Romset, StoredFile, StoredFormat
from romarr.naming import rom_basename, rom_path, sanitize_filename, unique_name


@dataclass
class Change:
    game_id: int
    game: str
    moves: list[tuple[str, str]] = field(default_factory=list)  # (from, to), library-relative
    # Contents must be rebuilt (zip member names changed, or a new storage format).
    rebuild: bool = False
    stored_ids: list[int] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "game_id": self.game_id,
            "game": self.game,
            "moves": [{"from": a, "to": b} for a, b in self.moves],
            "rebuild": self.rebuild,
        }


_flat = rom_basename


def current_base(folder: str, path: str) -> str:
    rest = path[len(folder) + 1 :]
    return rest.split("/")[0] if "/" in rest else PurePosixPath(rest).stem


async def _load(
    session: AsyncSession, romset: Romset
) -> tuple[list[Game], dict[int, list[StoredFile]]]:
    stored: dict[int, list[StoredFile]] = defaultdict(list)
    rows = await session.scalars(
        select(StoredFile)
        .join(Game, Game.id == StoredFile.game_id)
        .where(Game.romset_id == romset.id)
        .order_by(StoredFile.path)
    )
    for s in rows:
        stored[s.game_id].append(s)
    games = list(
        await session.scalars(
            select(Game)
            .where(Game.id.in_(list(stored)))
            .options(selectinload(Game.roms))
            .order_by(Game.name)
        )
    )
    return games, stored


def _assign_bases(
    romset: Romset, games: list[Game], stored: dict[int, list[StoredFile]]
) -> dict[int, str]:
    """The base name each game should have: its DAT name, made unique case-insensitively.
    Games keep a disambiguated name they already have (`Name (2)`), so nothing flip-flops."""
    desired = {g.id: sanitize_filename(g.name) for g in games}
    counts = Counter(d.casefold() for d in desired.values())
    assigned: dict[int, str] = {}
    taken: set[str] = set()
    for g in games:
        cur = current_base(romset.folder_name, stored[g.id][0].path)
        d = desired[g.id]
        keep = cur == d or (
            counts[d.casefold()] > 1 and re.fullmatch(re.escape(d) + r" \(\d+\)", cur)
        )
        if keep and cur.casefold() not in {t.casefold() for t in taken}:
            assigned[g.id] = cur
            taken.add(cur)
    for g in games:
        if g.id not in assigned:
            assigned[g.id] = unique_name(desired[g.id], taken)
            taken.add(assigned[g.id])
    return assigned


def _roms_by_entry(files: list[StoredFile], roms: list[Rom]) -> dict[int, Rom | None]:
    """The ROM each content entry of a game's files stands for, keyed by id(entry)."""
    entries = [e for s in files for e in s.contents]
    return {id(e): r for e, r in zip(entries, pair_entries_with_roms(entries, roms), strict=True)}


async def plan_renames(session: AsyncSession, romset: Romset) -> list[Change]:
    games, stored = await _load(session, romset)
    bases = _assign_bases(romset, games, stored)
    folder = romset.folder_name
    changes = []
    for g in games:
        files = stored[g.id]
        roms = required_roms(g.roms)
        base = bases[g.id]
        change = Change(g.id, g.name, stored_ids=[s.id for s in files])
        rom_of = _roms_by_entry(files, g.roms)
        for s in files:
            if s.format == StoredFormat.RAW:
                rom = rom_of[id(s.contents[0])] if s.contents else None
                in_folder = len(roms) > 1 or not g.owned
                if rom is not None:
                    name = rom_path(rom.name) if in_folder else _flat(rom.name)
                elif in_folder:  # keep where it is inside the game's folder
                    name = "/".join(PurePosixPath(s.path).parts[2:]) or PurePosixPath(s.path).name
                else:
                    name = PurePosixPath(s.path).name
                if in_folder:
                    target = f"{folder}/{base}/{name}"
                else:
                    target = f"{folder}/{base}{PurePosixPath(name).suffix}"
            else:
                target = f"{folder}/{base}{PurePosixPath(s.path).suffix.lower()}"
                if s.format == StoredFormat.TORRENTZIP:
                    for e in s.contents:
                        rom = rom_of[id(e)]
                        if rom is not None and e.get("name") != rom.name:
                            change.rebuild = True  # member names inside the zip changed
            if target != s.path:
                change.moves.append((s.path, target))
        if change.moves or change.rebuild:
            changes.append(change)
    return changes


def target_format(romset: Romset, game: Game) -> StoredFormat:
    return resolve_format(romset.storage_format, romset.system.name, game.roms)


async def plan_repacks(session: AsyncSession, romset: Romset) -> list[Change]:
    """Owned games not stored in the romset's format."""
    games, stored = await _load(session, romset)
    changes = []
    for g in games:
        if not g.owned:
            continue  # partly owned games stay raw until complete
        files = stored[g.id]
        fmt = target_format(romset, g)
        formats = {s.format for s in files}
        if formats == {fmt}:
            continue
        size = sum(int(e.get("size") or 0) for s in files for e in s.contents)
        if fmt == StoredFormat.TORRENTZIP and formats == {StoredFormat.RAW} and size >= MAX_SIZE:
            continue  # too big for a zip without ZIP64: raw is the fallback
        if (
            fmt == StoredFormat.CHD
            and not any(is_sheet(r.name) for r in g.roms)
            and len(required_roms(g.roms)) > 1
        ):
            continue
        changes.append(Change(g.id, g.name, rebuild=True, stored_ids=[s.id for s in files]))
    return changes


# -- carrying out ----------------------------------------------------------------------


@dataclass
class ApplyResult:
    renamed: int = 0
    rebuilt: int = 0
    failed: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"renamed": self.renamed, "rebuilt": self.rebuilt, "failed": self.failed}


async def apply_moves(session: AsyncSession, romset: Romset, change: Change) -> None:
    """Rename a game's files in place (same library, so a hardlink or rename)."""
    library = romset.library
    root = Path(library.path)
    game = await session.get(Game, change.game_id, options=[selectinload(Game.roms)])
    assert game is not None
    files = list(await session.scalars(select(StoredFile).where(StoredFile.game_id == game.id)))
    by_path = {s.path: s for s in files}
    rom_of = _roms_by_entry(files, game.roms)
    # Contents follow the DAT's current ROM names.
    renamed_contents = {
        s.path: [{**e, "name": r.name} if (r := rom_of[id(e)]) else e for e in s.contents]
        for s in files
    }
    for old_rel, new_rel in change.moves:
        s = by_path.get(old_rel)
        if s is None:
            continue
        other = await session.scalar(
            select(StoredFile.id).where(
                StoredFile.library_id == library.id,
                StoredFile.path == new_rel,
                StoredFile.id != s.id,
            )
        )
        if other is not None:
            raise OSError(f"{new_rel} is in use by another game; rename that one first")
        contents = renamed_contents[old_rel]
        # Cue sheets follow the DAT's current ROM names.
        sheets = s.sheets
        if sheets:
            sheet_rom = next((r for r in game.roms if is_sheet(r.name)), None)
            if sheet_rom is not None and len(sheets) == 1:
                sheets = {sheet_rom.name: next(iter(sheets.values()))}
        old_path, new_path = root / old_rel, root / new_rel
        if old_rel.casefold() == new_rel.casefold():
            # Only the case changes: a plain rename (a link would be the same file).
            await asyncio.to_thread(_rename, root, old_path, new_path)
            s.path, s.contents, s.sheets = new_rel, contents, sheets
            await session.commit()
            continue
        data = {
            "game_id": game.id,
            "format": s.format,
            "sha1": s.sha1,
            "contents": contents,
            "sheets": sheets,
        }
        await session.delete(s)
        await session.flush()
        await place(session, library, new_rel, data, link_from=old_path)

        await asyncio.to_thread(_unlink, root, old_path)


def _rename(root: Path, old: Path, new: Path) -> None:
    new.parent.mkdir(parents=True, exist_ok=True)
    os.rename(old, new)
    _remove_empty_parents(old.parent, root)


def _unlink(root: Path, path: Path) -> None:
    path.unlink(missing_ok=True)
    _remove_empty_parents(path.parent, root)


async def rebuild_games(
    sessionmaker: async_sessionmaker[AsyncSession],
    romset_id: int,
    game_ids: list[int],
    progress: Any = None,
) -> int:
    """Store games again from their own files: new names, member names or format."""
    if not game_ids:
        return 0
    extra = work_root() / f"repack-sheets-{os.getpid()}-{romset_id}"
    files: list[Path] = []
    async with sessionmaker() as session:
        romset = await session.get(Romset, romset_id)
        assert romset is not None
        root = Path(romset.library.path)
        games = {
            g.id: g
            for g in await session.scalars(
                select(Game).where(Game.id.in_(game_ids)).options(selectinload(Game.roms))
            )
        }
        for s in await session.scalars(select(StoredFile).where(StoredFile.game_id.in_(game_ids))):
            files.append(root / s.path)
            game = games[s.game_id]
            if (
                s.format == StoredFormat.CHD
                and s.sheets
                and target_format(romset, game) != (StoredFormat.CHD)
            ):
                # The original cue (chdman writes its own, which Redump doesn't match).
                # It was decoded as UTF-8, else Latin-1: write both, the checksum picks one.
                for name, text in s.sheets.items():
                    variants = {text.encode("utf-8")}
                    try:
                        variants.add(text.encode("latin-1"))
                    except UnicodeEncodeError:
                        pass
                    for i, data in enumerate(variants):
                        path = extra / f"{s.id}-{i}" / _flat(name)
                        await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
                        await asyncio.to_thread(path.write_bytes, data)
                        files.append(path)
    importer = Importer(
        sessionmaker,
        source_kind="repack",
        after=After.LEAVE,
        progress=progress,
        queue_unmatched="none",
        adopt=True,
        replace=set(game_ids),
        history=False,
    )
    try:
        summary = await importer.run(files)
    finally:
        await asyncio.to_thread(shutil.rmtree, extra, True)
    return len(summary.games)
