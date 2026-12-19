import asyncio
import shutil
import uuid
from dataclasses import replace
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from starlette.background import BackgroundTask

from romarr.api.jobs import JobOut, job_out
from romarr.api.romsets import Ref
from romarr.covers import KINDS, find_cover
from romarr.db import SessionDep
from romarr.exports.plan import (
    ChdTrackSource,
    Entry,
    ExportOptions,
    ExportSource,
    FileSource,
    Plan,
    RvzSource,
    build_plan,
)
from romarr.exports.writer import FolderWriter
from romarr.exports.zipstream import ZipStream, _chunks
from romarr.files.ops import remove_stored
from romarr.importing.matching import missing_roms, refresh_owned
from romarr.importing.pipeline import work_root
from romarr.jobs import PRIORITY_USER, enqueue
from romarr.jobs.downloads import prepared_dir
from romarr.models import Game, Job, JobStatus, Romset, StoredFile, System
from romarr.nointro import without_disc
from romarr.settings import load_settings

router = APIRouter(prefix="/api/games", tags=["games"])


class RomOut(BaseModel):
    id: int
    name: str
    size: int | None
    crc32: str | None
    md5: str | None
    sha1: str | None
    sha256: str | None
    status: str


class StoredFileOut(BaseModel):
    id: int
    path: str  # absolute
    format: str
    size: int
    sha1: str
    hardlinked: bool  # shares its data with another file (another romset)
    files: list[str]  # what's inside


class GameDetail(BaseModel):
    id: int
    name: str
    description: str | None
    clone_of: str | None
    clone_of_id: int | None
    category: str | None
    is_bios: bool
    countable: bool
    wanted: bool
    owned: bool
    dat_status: str
    romset: Ref
    system: Ref
    roms: list[RomOut]
    stored: list[StoredFileOut]
    missing_rom_ids: list[int]


class GamePatch(BaseModel):
    wanted: bool


async def _detail(session, game: Game) -> GameDetail:
    romset = await session.get(Romset, game.romset_id)
    system = await session.get(System, game.system_id)
    stored = list(
        await session.scalars(
            select(StoredFile).where(StoredFile.game_id == game.id).order_by(StoredFile.path)
        )
    )
    root = Path(romset.library.path)

    def nlink(path: Path) -> int:
        try:
            return path.stat().st_nlink
        except OSError:
            return 1

    stored_out = [
        StoredFileOut(
            id=s.id,
            path=str(root / s.path),
            format=s.format,
            size=s.size,
            sha1=s.sha1,
            hardlinked=await asyncio.to_thread(nlink, root / s.path) > 1,
            files=[e["name"] for e in s.contents],
        )
        for s in stored
    ]
    parent_id = None
    if game.clone_of:
        parent_id = await session.scalar(
            select(Game.id).where(Game.romset_id == game.romset_id, Game.name == game.clone_of)
        )
    return GameDetail(
        id=game.id,
        name=game.name,
        description=game.description,
        clone_of=game.clone_of,
        clone_of_id=parent_id,
        category=game.category,
        is_bios=game.is_bios,
        countable=game.countable,
        wanted=game.wanted,
        owned=game.owned,
        dat_status=game.dat_status,
        romset=Ref(id=romset.id, name=romset.name),
        system=Ref(id=system.id, name=system.name),
        roms=[RomOut.model_validate(r, from_attributes=True) for r in game.roms],
        stored=stored_out,
        missing_rom_ids=[r.id for r in missing_roms(game.roms, stored)]
        if stored
        else [r.id for r in game.roms if r.status != "nodump"],
    )


async def _get(session, game_id: int) -> Game:
    game = await session.get(Game, game_id, options=[selectinload(Game.roms)])
    if game is None:
        raise HTTPException(404, "Game not found")
    return game


def _attachment(name: str) -> str:
    ascii_name = name.encode("ascii", "replace").decode().replace('"', "'")
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"


@router.get("/{game_id}/download")
async def download_game(
    game_id: int, session: SessionDep, uncompressed: bool = False
) -> StreamingResponse:
    """The game's ROM, ready to use: one file as it is (a zip is unpacked), or a zip when
    the game has several files. Disc images stay as stored (CHD/RVZ), unless `uncompressed`:
    then they are unpacked first (a DVD or GameCube/Wii disc to .iso, a CD to .bin/.cue),
    which takes temp space in /config/tmp and a while for a big disc."""
    game = await _get(session, game_id)
    options = ExportOptions(format="raw", m3u=False, include_bios=True)
    plan = await build_plan(
        session, ExportSource(game_ids=[game.id]), options, download=not uncompressed
    )
    if not plan.entries:
        raise HTTPException(404, f"{game.name} isn't in the library")
    cleanup = None
    if any(isinstance(e.source, (ChdTrackSource, RvzSource)) for e in plan.entries):
        work = work_root() / f"download-{uuid.uuid4().hex}"
        cleanup = BackgroundTask(shutil.rmtree, work, True)
        try:
            plan.entries = await _unpack(plan, work, options)
        except Exception:
            await asyncio.to_thread(shutil.rmtree, work, True)
            raise
    if len(plan.entries) == 1:
        entry = plan.entries[0]
        chunks = _chunks(entry)

        async def stream():  # noqa: ANN202
            while (chunk := await asyncio.to_thread(next, chunks, None)) is not None:
                yield chunk

        return StreamingResponse(
            stream(),
            background=cleanup,
            media_type="application/octet-stream",
            headers={
                "Content-Length": str(entry.size),
                "Content-Disposition": _attachment(PurePosixPath(entry.path).name),
            },
        )
    paths = [e.path for e in plan.entries]
    entries = [replace(e, path=_without_game_folder(e.path, paths)) for e in plan.entries]
    zs = ZipStream(entries)
    return StreamingResponse(
        zs.__aiter__(),
        background=cleanup,
        media_type="application/zip",
        headers={
            "Content-Length": str(zs.size),
            "Content-Disposition": _attachment(f"{game.name}.zip"),
        },
    )


@router.post("/{game_id}/prepare-download", status_code=202)
async def prepare_download(game_id: int, session: SessionDep) -> JobOut:
    """Unpack the game (CHD/RVZ to .iso or .bin/.cue) in a job that reports progress; then
    GET /api/games/{game_id}/prepared/{job_id} downloads it (for an hour)."""
    game = await _get(session, game_id)
    if not game.owned:
        raise HTTPException(404, f"{game.name} isn't in the library")
    job = await enqueue(session, "download.prepare", {"game_id": game.id}, PRIORITY_USER)
    return job_out(job)


@router.get("/{game_id}/prepared/{job_id}", response_model=None)
async def download_prepared(
    game_id: int, job_id: int, session: SessionDep
) -> FileResponse | StreamingResponse:
    job = await session.get(Job, job_id)
    result = job.result if job else None
    if (
        job is None
        or job.kind != "download.prepare"
        or job.status != JobStatus.SUCCEEDED
        or not result
        or result.get("game_id") != game_id
    ):
        raise HTTPException(404, "No prepared download")
    folder = prepared_dir(job_id)
    if not await asyncio.to_thread(folder.is_dir):
        raise HTTPException(410, "This download has expired: prepare it again")
    files: list[str] = result["files"]
    if len(files) == 1:
        # FileResponse handles Range requests, so the browser can resume a big ISO.
        return FileResponse(
            folder / files[0],
            media_type="application/octet-stream",
            headers={"Content-Disposition": _attachment(PurePosixPath(files[0]).name)},
        )
    entries = []
    for f in files:
        path = folder / f
        size = (await asyncio.to_thread(path.stat)).st_size
        entries.append(Entry(_without_game_folder(f, files), size, FileSource(path), game_id))
    zs = ZipStream(entries)
    return StreamingResponse(
        zs.__aiter__(),
        media_type="application/zip",
        headers={
            "Content-Length": str(zs.size),
            "Content-Disposition": _attachment(f"{result['name']}.zip"),
        },
    )


def _without_game_folder(path: str, paths: list[str]) -> str:
    """The zip is named after the game: no need for a folder of the same name inside it."""
    tops = {p.split("/", 1)[0] for p in paths}
    if len(tops) == 1 and all("/" in p for p in paths):
        return path.split("/", 1)[1]
    return path


async def _unpack(plan: Plan, work: Path, options: ExportOptions) -> list[Entry]:
    """Write the plan to a temp folder (unpacking CHDs and RVZs), and return entries that
    read the written files. Left over if the download is cut short: emptied on restart."""
    result = await FolderWriter(work, options).write(plan)
    if result.failed:
        raise HTTPException(500, "Could not unpack: " + "; ".join(result.failed[:3]))
    out = []
    for e in plan.entries:
        path = work / e.path
        size = (await asyncio.to_thread(path.stat)).st_size
        out.append(Entry(e.path, size, FileSource(path), e.game_id))
    return out


@router.get("/{game_id}")
async def get_game(game_id: int, session: SessionDep) -> GameDetail:
    return await _detail(session, await _get(session, game_id))


@router.delete("/{game_id}/files")
async def delete_files(game_id: int, session: SessionDep) -> GameDetail:
    """Move the game's files to the library's recycle bin. The game stays in the romset."""
    game = await _get(session, game_id)
    romset = await session.get(Romset, game.romset_id)
    for s in await session.scalars(select(StoredFile).where(StoredFile.game_id == game.id)):
        await remove_stored(session, s, romset.library)
    await session.flush()
    await refresh_owned(session, [game.id])
    await session.commit()
    await session.refresh(game)
    return await _detail(session, game)


@router.patch("/{game_id}")
async def patch_game(game_id: int, body: GamePatch, session: SessionDep) -> GameDetail:
    game = await _get(session, game_id)
    game.wanted = body.wanted
    await session.commit()
    return await _detail(session, game)


@router.get("/{game_id}/cover")
async def cover(game_id: int, session: SessionDep, kind: str = "boxart") -> FileResponse:
    """Box art (or kind=title/snap) from libretro-thumbnails, if enabled in Settings."""
    if kind not in KINDS:
        raise HTTPException(400, f"kind must be one of {', '.join(KINDS)}")
    game = await session.get(Game, game_id)
    if game is None:
        raise HTTPException(404, "Game not found")
    system = await session.get(System, game.system_id)
    settings = await load_settings(session)
    folder = Path(settings.cover_art_folder) if settings.cover_art_folder else None
    names = list(dict.fromkeys(n for n in (game.name, game.clone_of, without_disc(game.name)) if n))
    path = await find_cover(
        system.name if system else "", kind, names, folder, settings.cover_art_online
    )
    if path is None:
        raise HTTPException(404, "No cover art")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "max-age=86400"})
