"""Planning an export: which files go where, from which source.

Sources are files in the library, members of stored TorrentZips, CHD tracks, generated text
(m3u playlists, original .cue sheets) or archives built at export time. Browser downloads
only use sources whose size is known up front; folder exports can use all of them.
"""

import hashlib
import os
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from romarr.exports.presets import LIBRETRO_SYSTEM_DAT, pocket_platform
from romarr.game_collections import apply_1g1r, collection_game_ids
from romarr.importing.formats import is_sheet
from romarr.importing.matching import entry_matches_rom, required_roms
from romarr.models import Collection, Game, Rom, Romset, StoredFile, StoredFormat, System
from romarr.naming import sanitize_filename, unique_name
from romarr.nointro import goodset_name, parse_name, without_disc


class ExportSource(BaseModel):
    romset_id: int | None = None
    collection_id: int | None = None
    game_ids: list[int] | None = None

    @model_validator(mode="after")
    def _one(self) -> "ExportSource":
        given = [self.romset_id is not None, self.collection_id is not None, bool(self.game_ids)]
        if sum(given) != 1:
            raise ValueError("Choose one: a romset, a collection or games")
        return self


class ExportOptions(BaseModel):
    one_g1r: bool = False
    # as_stored: files as they are in the library (TorrentZip, CHD, raw); raw: uncompressed
    # (zips unpacked, CHDs back to bin/cue); zip/7z: one archive per game (CHDs stay CHD).
    format: Literal["as_stored", "raw", "zip", "7z"] = "as_stored"
    naming: Literal["no-intro", "goodset"] = "no-intro"
    layout: Literal["flat", "alpha", "chunks"] = "flat"
    max_per_folder: int = Field(default=250, ge=10, le=100000)
    preset: Literal["default", "pocket", "retroarch"] = "default"
    system_folders: Literal["auto", "always", "never"] = "auto"
    include_bios: bool = False
    m3u: bool = True  # playlists for multi-disc games
    hardlinks: bool = True  # folder exports: hardlink unchanged files when possible


# -- sources ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FileSource:
    path: Path
    sha1: str | None = None  # of the whole file, when known (sync needs it)


@dataclass(frozen=True)
class ZipMemberSource:
    zip: Path
    member: str
    sha1: str | None = None


@dataclass(frozen=True)
class TextSource:
    data: bytes


@dataclass(frozen=True)
class ChdTrackSource:
    """A track (or the cue) of a CD in a CHD; written by extracting the CHD once."""

    chd: Path
    sha1: str | None  # None for the cue
    sheet_text: str | None = None  # original cue, if romArr kept it


@dataclass(frozen=True)
class RvzSource:
    """The .iso inside an RVZ; written by converting it with dolphin-tool."""

    rvz: Path
    sha1: str | None


@dataclass(frozen=True)
class ArchiveSource:
    fmt: Literal["zip", "7z"]
    members: tuple[tuple[str, "Source"], ...]


Source = FileSource | ZipMemberSource | TextSource | ChdTrackSource | RvzSource | ArchiveSource


@dataclass
class Entry:
    path: str  # relative path in the export, "/" separated
    size: int | None  # None when only known after building it
    source: Source
    game_id: int | None = None

    @property
    def sha1(self) -> str | None:
        src = self.source
        if isinstance(src, TextSource):
            return hashlib.sha1(src.data).hexdigest()  # noqa: S324 - file identity
        if isinstance(src, FileSource | ZipMemberSource):
            return src.sha1
        return None


@dataclass
class Plan:
    entries: list[Entry] = field(default_factory=list)
    games: int = 0
    missing: int = 0  # selected but not owned
    warnings: list[str] = field(default_factory=list)

    @property
    def total_bytes(self) -> int:
        return sum(e.size or 0 for e in self.entries)

    @property
    def sizes_known(self) -> bool:
        return all(e.size is not None for e in self.entries)


# -- planning --------------------------------------------------------------------------


@dataclass
class _Unit:
    """One game in the export: a file, or a folder of files."""

    game: Game
    name: str  # file name, or folder name if `files` has more than one
    files: list[tuple[str, int | None, Source]]  # (name inside the unit, size, source)
    folder: bool
    sort_key: str
    playlist_target: str | None = None  # file (inside the unit) an m3u should point at


async def selected_game_ids(
    session: AsyncSession, source: ExportSource, options: ExportOptions
) -> list[int]:
    if source.romset_id is not None:
        ids = list(await session.scalars(select(Game.id).where(Game.romset_id == source.romset_id)))
    elif source.collection_id is not None:
        collection = await session.get(Collection, source.collection_id)
        if collection is None:
            raise ValueError("Collection not found")
        ids = await collection_game_ids(session, collection)
    else:
        ids = list(source.game_ids or [])
    if options.one_g1r:
        bios = set(await session.scalars(select(Game.id).where(Game.id.in_(ids), Game.is_bios)))
        ids = await apply_1g1r(session, ids) + ([] if not options.include_bios else sorted(bios))
    elif not options.include_bios:
        ids = list(await session.scalars(select(Game.id).where(Game.id.in_(ids), ~Game.is_bios)))
    return sorted(set(ids))


def _rom_sources(
    roms: list[Rom], stored: list[StoredFile], root: Path
) -> dict[int, tuple[int | None, Source]]:
    """Where each ROM of a game can be read from."""
    out: dict[int, tuple[int | None, Source]] = {}
    for rom in roms:
        for s in stored:
            path = root / s.path
            if s.format == StoredFormat.CHD and is_sheet(rom.name):
                # The cue comes from the text kept at import (or chdman's, if none was kept).
                text = (s.sheets or {}).get(rom.name)
                out[rom.id] = (
                    (len(text.encode()) if text else None),
                    ChdTrackSource(path, None, text),
                )
                break
            entry = next((e for e in s.contents if entry_matches_rom(e, rom)), None)
            if entry is not None:
                size = int(entry.get("size") or rom.size or 0)
                if s.format == StoredFormat.RAW:
                    out[rom.id] = (size, FileSource(path, entry.get("sha1")))
                elif s.format == StoredFormat.TORRENTZIP:
                    member = _zip_member(rom.name)
                    out[rom.id] = (size, ZipMemberSource(path, member, entry.get("sha1")))
                elif s.format == StoredFormat.RVZ:
                    out[rom.id] = (size, RvzSource(path, entry.get("sha1")))
                else:
                    out[rom.id] = (size, ChdTrackSource(path, entry.get("sha1")))
                break
    return out


def _zip_member(rom_name: str) -> str:
    parts = PurePosixPath(rom_name.replace("\\", "/")).parts
    return "/".join(sanitize_filename(p) for p in parts if p not in ("", ".", ".."))


def _flat(rom_name: str) -> str:
    return sanitize_filename(rom_name.replace("\\", "/").split("/")[-1])


def _base(game: Game, naming: str) -> str:
    name = goodset_name(game.name) if naming == "goodset" else game.name
    return sanitize_filename(name)


def _unit_for(game: Game, stored: list[StoredFile], root: Path, options: ExportOptions,
              warnings: list[str]) -> _Unit | None:  # fmt: skip
    base = _base(game, options.naming)
    fmt = options.format
    if options.preset == "pocket":
        fmt = "raw"  # Pocket cores read uncompressed ROMs only
    roms = required_roms(game.roms)
    # Compressed disc images stay as they are inside zip/7z: archiving them gains nothing.
    has_chd = any(s.format in (StoredFormat.CHD, StoredFormat.RVZ) for s in stored)

    if fmt == "as_stored" or (fmt in ("zip", "7z") and has_chd):
        files = []
        for s in stored:
            path = root / s.path
            rest = PurePosixPath(s.path).name
            ext = PurePosixPath(rest).suffix
            name = rest if len(stored) > 1 else base + ext
            files.append((name, s.size, FileSource(path, s.sha1)))
        folder = len(stored) > 1
        target = next((n for n, _s, _src in files if n.lower().endswith((".chd", ".cue"))), None)
        return _Unit(game, base, files, folder, base.lower(), target)

    if (
        fmt == "zip"
        and options.naming == "no-intro"
        and len(stored) == 1
        and (stored[0].format == StoredFormat.TORRENTZIP)
    ):
        s = stored[0]
        src = FileSource(root / s.path, s.sha1)
        return _Unit(game, base, [(base + ".zip", s.size, src)], False, base.lower())

    sources = _rom_sources(roms, stored, root)
    files: list[tuple[str, int | None, Source]] = []
    for rom in roms:
        if rom.id not in sources:
            warnings.append(f"{game.name}: {rom.name} is not in the library")
            return None
        size, src = sources[rom.id]
        files.append((_flat(rom.name), size, src))
    if fmt in ("zip", "7z"):
        members = tuple((_zip_member(r.name), sources[r.id][1]) for r in roms)
        name = f"{base}.{fmt}"
        return _Unit(game, base, [(name, None, ArchiveSource(fmt, members))], False, base.lower())
    # raw
    if len(files) == 1:
        name, size, src = files[0]
        return _Unit(game, base, [(base + PurePosixPath(name).suffix, size, src)], False,
                     base.lower())  # fmt: skip
    target = next((n for n, _s, _src in files if is_sheet(n)), None)
    return _Unit(game, base, files, True, base.lower(), target)


def _letter(name: str) -> str:
    first = name[:1].upper()
    return first if "A" <= first <= "Z" else "#"


async def build_plan(
    session: AsyncSession, source: ExportSource, options: ExportOptions, *, download: bool = False
) -> Plan:
    plan = Plan()
    ids = await selected_game_ids(session, source, options)
    games = list(
        await session.scalars(
            select(Game)
            .where(Game.id.in_(ids))
            .options(selectinload(Game.roms))
            .order_by(Game.name)
        )
    )
    romsets = {r.id: r for r in await session.scalars(select(Romset))}
    systems = {s.id: s.name for s in await session.scalars(select(System))}
    stored: dict[int, list[StoredFile]] = defaultdict(list)
    for s in await session.scalars(
        select(StoredFile).where(StoredFile.game_id.in_(ids)).order_by(StoredFile.path)
    ):
        stored[s.game_id].append(s)

    units: list[tuple[str, _Unit]] = []  # (system name, unit)
    for game in games:
        if not game.owned or not stored[game.id]:
            plan.missing += 1
            continue
        root = Path(romsets[game.romset_id].library.path)
        unit = _unit_for(game, stored[game.id], root, options, plan.warnings)
        if unit is None:
            plan.missing += 1
            continue
        if download:
            # A download can't build archives or extract CHDs on the fly: keep those as stored.
            on_the_fly = (ArchiveSource, ChdTrackSource, RvzSource)
            if any(isinstance(src, on_the_fly) for _n, _s, src in unit.files):
                fallback = options.model_copy(update={"format": "as_stored"})
                unit = _unit_for(game, stored[game.id], root, fallback, plan.warnings)
                if unit is None:
                    continue
                if "Some games are kept as stored" not in " ".join(plan.warnings):
                    plan.warnings.append(
                        "Some games are kept as stored (CHD/RVZ/zip): use Export to folder to "
                        "convert them"
                    )
        units.append((systems.get(game.system_id, "Unknown"), unit))
        plan.games += 1

    multi_system = len({s for s, _u in units}) > 1
    by_folder: dict[str, list[_Unit]] = defaultdict(list)
    for system_name, unit in units:
        if options.preset == "pocket":
            pid = pocket_platform(system_name)
            if pid is None:
                msg = f"{system_name} has no Analogue Pocket core: skipped"
                if msg not in plan.warnings:
                    plan.warnings.append(msg)
                plan.games -= 1
                continue
            prefix = f"Assets/{pid}/common"
        elif (
            options.preset == "retroarch"
            or options.system_folders == "always"
            or (options.system_folders == "auto" and multi_system)
        ):
            prefix = sanitize_filename(system_name)
            if options.preset == "retroarch":
                prefix = f"roms/{prefix}"
        else:
            prefix = ""
        by_folder[prefix].append(unit)

    for prefix, folder_units in by_folder.items():
        folder_units.sort(key=lambda u: u.sort_key)
        placed = _layout(folder_units, options)
        taken: dict[str, set[str]] = defaultdict(set)
        unit_paths: dict[int, tuple[str, _Unit]] = {}
        for sub, unit in placed:
            folder = "/".join(p for p in (prefix, sub) if p)
            if unit.folder:
                name = unique_name(unit.name, taken[folder])
                taken[folder].add(name)
                unit_dir = f"{folder}/{name}" if folder else name
                for fname, size, src in unit.files:
                    plan.entries.append(Entry(f"{unit_dir}/{fname}", size, src, unit.game.id))
                target = f"{unit_dir}/{unit.playlist_target}" if unit.playlist_target else None
            else:
                fname, size, src = unit.files[0]
                fname = unique_name(fname, taken[folder])
                taken[folder].add(fname)
                path = f"{folder}/{fname}" if folder else fname
                plan.entries.append(Entry(path, size, src, unit.game.id))
                target = path if fname.lower().endswith((".chd", ".cue", ".gdi")) else None
            if target:
                unit_paths[unit.game.id] = (target, unit)
        if options.m3u:
            _playlists(plan, unit_paths, options, taken)

    if options.include_bios and options.preset == "retroarch":
        await _retroarch_system_files(session, plan, {s for s, _u in units})
    return plan


def _layout(units: list[_Unit], options: ExportOptions) -> list[tuple[str, _Unit]]:
    if options.layout == "alpha":
        return [(_letter(u.name), u) for u in units]
    if options.layout == "chunks":
        # Keep discs of one game in the same chunk.
        groups: list[list[_Unit]] = []
        for u in units:
            key = without_disc(u.game.name)
            if groups and without_disc(groups[-1][0].game.name) == key:
                groups[-1].append(u)
            else:
                groups.append([u])
        out: list[tuple[str, _Unit]] = []
        chunk: list[_Unit] = []
        chunks: list[list[_Unit]] = []
        for g in groups:
            if chunk and len(chunk) + len(g) > options.max_per_folder:
                chunks.append(chunk)
                chunk = []
            chunk += g
        if chunk:
            chunks.append(chunk)
        width = len(str(len(chunks)))
        for i, c in enumerate(chunks, start=1):
            label = f"{i:0{width}d} {_short(c[0].name)}-{_short(c[-1].name)}"
            out += [(sanitize_filename(label), u) for u in c]
        return out
    return [("", u) for u in units]


def _short(name: str) -> str:
    return name[:3].strip() or "_"


def _playlists(
    plan: Plan,
    unit_paths: dict[int, tuple[str, _Unit]],
    options: ExportOptions,
    taken: dict[str, set[str]],
) -> None:
    groups: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for target, unit in unit_paths.values():
        disc = parse_name(unit.game.name).disc
        if disc:
            groups[without_disc(unit.game.name)].append((disc, target))
    for title, discs in groups.items():
        if len(discs) < 2:
            continue
        discs.sort()
        first = discs[0][1]
        folder = first.rsplit("/", 1)[0] if "/" in first else ""
        # With per-game folders the playlist goes next to them, not inside one.
        if any(u.folder for t, u in unit_paths.values() if t == first):
            folder = folder.rsplit("/", 1)[0] if "/" in folder else ""
        shown = goodset_name(title) if options.naming == "goodset" else title
        name = f"{sanitize_filename(shown)}.m3u"
        name = unique_name(name, taken[folder])
        taken[folder].add(name)
        lines = [os.path.relpath(t, folder or ".").replace(os.sep, "/") for _d, t in discs]
        data = ("\n".join(lines) + "\n").encode()
        path = f"{folder}/{name}" if folder else name
        plan.entries.append(Entry(path, len(data), TextSource(data)))


async def _retroarch_system_files(session: AsyncSession, plan: Plan, systems: set[str]) -> None:
    """BIOS files from libretro's System.dat, named as RetroArch expects, in system/."""
    romset = await session.scalar(select(Romset).where(Romset.dat_name == LIBRETRO_SYSTEM_DAT))
    if romset is None:
        plan.warnings.append(
            "To include BIOS files for RetroArch, import libretro's System.dat (from "
            "libretro-database) and add your BIOS files"
        )
        return
    games = list(
        await session.scalars(
            select(Game)
            .where(Game.romset_id == romset.id, Game.name.in_(systems))
            .options(selectinload(Game.roms))
        )
    )
    root = Path(romset.library.path)
    for game in games:
        stored = list(
            await session.scalars(select(StoredFile).where(StoredFile.game_id == game.id))
        )
        sources = _rom_sources(required_roms(game.roms), stored, root)
        for rom in required_roms(game.roms):
            if rom.id in sources:
                size, src = sources[rom.id]
                plan.entries.append(Entry(f"system/{_zip_member(rom.name)}", size, src, game.id))
