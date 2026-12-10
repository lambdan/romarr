"""Job: apply a patch to a game's ROM and add the result to a custom romset."""

import asyncio
import shutil
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from romarr.files.hashing import hash_file
from romarr.files.headers import HEAD_BYTES, detect_header
from romarr.importing.matching import entry_matches_rom, required_roms
from romarr.importing.pipeline import After, Importer, work_root
from romarr.jobs.registry import JobContext, job_kind
from romarr.models import Game, Patch, Rom, Romset, RomsetKind, StoredFile, StoredFormat
from romarr.naming import sanitize_filename
from romarr.patching import PatchError, apply, apply_xdelta


async def read_base(session: Any, game: Game) -> tuple[bytes, str]:
    """The bytes of a single-file game, and the ROM's name."""
    roms = required_roms(game.roms)
    if len(roms) != 1:
        raise PatchError(f"{game.name} has {len(roms)} files: patches apply to single-file games")
    rom = roms[0]
    stored = list(await session.scalars(select(StoredFile).where(StoredFile.game_id == game.id)))
    romset = await session.get(Romset, game.romset_id)
    root = Path(romset.library.path)
    for s in stored:
        entry = next((e for e in s.contents if entry_matches_rom(e, rom)), None)
        if entry is None:
            continue
        path = root / s.path
        if s.format == StoredFormat.RAW:
            return await asyncio.to_thread(path.read_bytes), rom.name
        if s.format == StoredFormat.TORRENTZIP:

            def read_member(path: Path = path, name: str = entry["name"]) -> bytes:
                with zipfile.ZipFile(path) as zf:
                    member = next(
                        i for i in zf.infolist() if i.filename.split("/")[-1] == name.split("/")[-1]
                    )
                    return zf.read(member)

            return await asyncio.to_thread(read_member), rom.name
        raise PatchError(f"{game.name} is stored as {s.format}: patching discs isn't supported")
    raise PatchError(f"{game.name} isn't in the library")


def _patch_bytes(fmt: str, base: bytes, name: str, patch: bytes, src_crc: str | None) -> bytes:
    """Apply, trying the file without its header if the patch was made for that (eg a BPS
    for a headerless NES ROM); the header is put back so the result works the same way."""
    try:
        return apply(fmt, base, patch)
    except PatchError:
        header = detect_header(base[:HEAD_BYTES], len(base), name)
        if not header or src_crc is None:
            raise
        return base[:header] + apply(fmt, base[header:], patch)


@job_kind("patch.apply", "Apply patch")
async def apply_patch(ctx: JobContext) -> dict[str, Any]:
    """payload: patch_id, base_game_id, romset_id (a custom romset), name (of the result)."""
    p = ctx.payload
    work = work_root() / f"patch-{uuid.uuid4().hex}"
    async with ctx.session() as session:
        patch = await session.get(Patch, p["patch_id"])
        base = await session.get(Game, p["base_game_id"], options=[selectinload(Game.roms)])
        romset = await session.get(Romset, p["romset_id"])
        if patch is None or base is None or romset is None:
            raise PatchError("The patch, game or romset no longer exists")
        if romset.kind != RomsetKind.CUSTOM:
            raise PatchError("Choose a custom romset for patched games")
        name = (p.get("name") or "").strip() or f"{base.name} [{PurePosixPath(patch.name).stem}]"
        clash = await session.scalar(
            select(Game.id).where(
                Game.romset_id == romset.id, func.lower(Game.name) == name.lower()
            )
        )
        if clash:
            raise PatchError(f'"{romset.name}" already has a game called "{name}"')
        await ctx.progress(0.1, f"Reading {base.name}")
        data, rom_name = await read_base(session, base)
        patch_path, fmt, src_crc = Path(patch.path), patch.format, patch.source_crc32
        base_id = base.id

    await asyncio.to_thread(work.mkdir, parents=True)
    try:
        out = work / sanitize_filename(f"{name}{PurePosixPath(rom_name).suffix}")
        await ctx.progress(0.3, f"Applying {patch_path.name}")
        if fmt == "xdelta":
            src = work / "base"
            await asyncio.to_thread(src.write_bytes, data)
            await apply_xdelta(src, patch_path, out)
            await asyncio.to_thread(src.unlink)
        else:
            patch_data = await asyncio.to_thread(patch_path.read_bytes)
            result = await asyncio.to_thread(_patch_bytes, fmt, data, rom_name, patch_data, src_crc)
            await asyncio.to_thread(out.write_bytes, result)
        hashes = (await asyncio.to_thread(hash_file, out)).full

        async with ctx.session() as session:
            romset = await session.get(Romset, p["romset_id"])
            assert romset is not None
            game = Game(
                romset_id=romset.id, system_id=romset.system_id, name=name, description=name
            )
            game.roms = [
                Rom(
                    name=out.name,
                    size=hashes.size,
                    crc32=hashes.crc32,
                    md5=hashes.md5,
                    sha1=hashes.sha1,
                    sha256=hashes.sha256,
                )
            ]
            session.add(game)
            await session.flush()
            patch = await session.get(Patch, p["patch_id"])
            assert patch is not None
            patch.base_game_id, patch.result_game_id = base_id, game.id
            game_id = game.id
            await session.commit()

        await ctx.progress(0.7, f"Importing {name}")
        importer = Importer(
            ctx.sessionmaker, source_kind="patch", after=After.LEAVE, job_id=ctx.job_id
        )
        summary = await importer.run([out])
        if game_id not in summary.games:
            raise PatchError(f"The patched file could not be imported: {summary.message()}")
    finally:
        await asyncio.to_thread(shutil.rmtree, work, True)
    await ctx.progress(1.0, f"Added {name} to {romset.name}")
    return {"game_id": game_id, "name": name, "sha1": hashes.sha1}
