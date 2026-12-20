"""Matching files to DAT entries, and working out which games are owned."""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from romarr.files.hashing import Digest, Hashes
from romarr.importing.formats import is_sheet
from romarr.models import Game, Rom, RomStatus, StoredFile, StoredFormat

BATCH = 2000


def digest_matches_rom(d: Digest | dict[str, Any], rom: Rom) -> bool:
    """SHA-1 if the DAT has it, else MD5, else CRC32 + size."""
    get = d.get if isinstance(d, dict) else lambda k: getattr(d, k)
    if rom.sha1:
        return get("sha1") == rom.sha1
    if rom.md5:
        return get("md5") == rom.md5
    if rom.crc32:
        return get("crc32") == rom.crc32 and (rom.size is None or get("size") == rom.size)
    return False


def hashes_match_rom(h: Hashes, rom: Rom) -> bool:
    return any(digest_matches_rom(d, rom) for d in h.variants())


async def find_roms(session: AsyncSession, hashes: Sequence[Hashes]) -> list[list[Rom]]:
    """For each file's hashes, the ROMs (in any romset) it matches."""
    sha1s, md5s, crcs = set(), set(), set()
    for h in hashes:
        for d in h.variants():
            sha1s.add(d.sha1)
            md5s.add(d.md5)
            crcs.add(d.crc32)
    found: dict[int, Rom] = {}
    for column, values in ((Rom.sha1, sha1s), (Rom.md5, md5s), (Rom.crc32, crcs)):
        values = list(values)
        for i in range(0, len(values), BATCH):
            rows = await session.scalars(select(Rom).where(column.in_(values[i : i + BATCH])))
            for rom in rows:
                found[rom.id] = rom
    by_key: dict[str, list[Rom]] = defaultdict(list)
    for rom in found.values():
        if rom.status == RomStatus.NODUMP:
            continue
        by_key[rom.sha1 or rom.md5 or rom.crc32 or ""].append(rom)
    result = []
    for h in hashes:
        keys = {k for d in h.variants() for k in (d.sha1, d.md5, d.crc32)}
        matches = [r for k in keys for r in by_key.get(k, ()) if hashes_match_rom(h, r)]
        result.append(sorted({r.id: r for r in matches}.values(), key=lambda r: r.id))
    return result


def content_entry(name: str, h: Hashes) -> dict[str, Any]:
    entry: dict[str, Any] = {"name": name, **h.full.__dict__}
    if h.headerless:
        entry["headerless"] = dict(h.headerless.__dict__)
    return entry


def entry_matches_rom(entry: dict[str, Any], rom: Rom) -> bool:
    return digest_matches_rom(entry, rom) or (
        "headerless" in entry and digest_matches_rom(entry["headerless"], rom)
    )


def pair_entries_with_roms(
    entries: Sequence[dict[str, Any]], roms: Sequence[Rom]
) -> list[Rom | None]:
    """The ROM each stored entry stands for, one-to-one where possible. Several ROMs of a game
    can share a checksum (silent audio tracks of a CD), so the checksum alone doesn't say which
    one an entry is: the ROM it was stored as (its name) wins, then an unused ROM whose name
    ends most like the entry's (`(Track 12).bin` after the game was renamed)."""
    result: list[Rom | None] = [None] * len(entries)
    used: set[int] = set()
    candidates = [[r for r in roms if entry_matches_rom(e, r)] for e in entries]
    for i, e in enumerate(entries):
        rom = next((r for r in candidates[i] if r.name == e.get("name") and r.id not in used), None)
        if rom is not None:
            result[i] = rom
            used.add(rom.id)
    for i, e in enumerate(entries):
        if result[i] is not None or not candidates[i]:
            continue
        free = [r for r in candidates[i] if r.id not in used] or candidates[i]
        name = str(e.get("name") or "")
        rom = max(free, key=lambda r: _common_suffix(r.name, name))
        result[i] = rom
        used.add(rom.id)
    return result


def _common_suffix(a: str, b: str) -> int:
    n = 0
    while n < min(len(a), len(b)) and a[-1 - n] == b[-1 - n]:
        n += 1
    return n


def required_roms(roms: Iterable[Rom]) -> list[Rom]:
    return [r for r in roms if r.status != RomStatus.NODUMP]


def missing_roms(roms: Sequence[Rom], stored: Sequence[StoredFile]) -> list[Rom]:
    """ROMs of a game not covered by its stored files. A CHD stands in for the .cue/.gdi,
    which can't be recovered from it byte for byte."""
    has_chd = any(s.format == StoredFormat.CHD for s in stored)
    entries = [e for s in stored for e in s.contents]
    return [
        r
        for r in required_roms(roms)
        if not (has_chd and is_sheet(r.name)) and not any(entry_matches_rom(e, r) for e in entries)
    ]


async def refresh_owned(session: AsyncSession, game_ids: Iterable[int]) -> None:
    """Recompute Game.owned for these games from their stored files."""
    ids = sorted(set(game_ids))
    for i in range(0, len(ids), BATCH):
        chunk = ids[i : i + BATCH]
        roms: dict[int, list[Rom]] = defaultdict(list)
        for rom in await session.scalars(select(Rom).where(Rom.game_id.in_(chunk))):
            roms[rom.game_id].append(rom)
        stored: dict[int, list[StoredFile]] = defaultdict(list)
        for s in await session.scalars(select(StoredFile).where(StoredFile.game_id.in_(chunk))):
            stored[s.game_id].append(s)
        owned, not_owned = [], []
        for gid in chunk:
            complete = bool(stored[gid]) and bool(required_roms(roms[gid]))
            complete = complete and not missing_roms(roms[gid], stored[gid])
            (owned if complete else not_owned).append(gid)
        for value, group in ((True, owned), (False, not_owned)):
            if group:
                await session.execute(
                    update(Game)
                    .where(Game.id.in_(group), or_(Game.owned != value))
                    .values(owned=value)
                    .execution_options(synchronize_session=False)
                )
