import asyncio
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select

from romarr.api.jobs import JobOut, job_out
from romarr.backup import (
    PREFIX,
    BackupError,
    backup_dir,
    list_backups,
    read_info,
    restore_backup,
)
from romarr.db import SessionDep
from romarr.importing.pipeline import import_lock
from romarr.jobs import PRIORITY_USER, enqueue
from romarr.models import Library

router = APIRouter(prefix="/api/backups", tags=["backups"])

UPLOADED = "uploaded-"


class BackupOut(BaseModel):
    name: str
    size: int
    created_at: datetime


class LibraryInBackup(BaseModel):
    id: int
    name: str
    path: str


class BackupDetails(BaseModel):
    name: str
    created_at: str
    app_version: str
    counts: dict[str, int]
    libraries: list[LibraryInBackup]


class RestoreRequest(BaseModel):
    name: str
    library_paths: dict[int, str] = {}


class RestoreResult(BaseModel):
    restored: dict[str, int]
    scan_jobs: list[int]


def _path(name: str) -> Path:
    if "/" in name or "\\" in name or not name.endswith(".zip"):
        raise HTTPException(404, "No such backup")
    if not (name.startswith(PREFIX) or name.startswith(UPLOADED)):
        raise HTTPException(404, "No such backup")
    path = backup_dir() / name
    if not path.is_file():
        raise HTTPException(404, "No such backup")
    return path


def _out(p: Path) -> BackupOut:
    st = p.stat()
    return BackupOut(
        name=p.name, size=st.st_size, created_at=datetime.fromtimestamp(st.st_mtime, UTC)
    )


@router.get("")
async def backups() -> list[BackupOut]:
    paths = await asyncio.to_thread(list_backups)
    return [await asyncio.to_thread(_out, p) for p in reversed(paths)]


@router.post("", status_code=202)
async def backup_now(session: SessionDep) -> JobOut:
    return job_out(await enqueue(session, "backup.create", {}, PRIORITY_USER))


@router.get("/{name}")
async def download(name: str) -> FileResponse:
    path = await asyncio.to_thread(_path, name)
    return FileResponse(path, media_type="application/zip", filename=name)


@router.delete("/{name}", status_code=204)
async def delete_backup(name: str) -> None:
    path = await asyncio.to_thread(_path, name)
    await asyncio.to_thread(path.unlink)


async def _details(path: Path) -> BackupDetails:
    try:
        info = await asyncio.to_thread(read_info, path)
    except BackupError as exc:
        raise HTTPException(400, str(exc)) from exc
    return BackupDetails(
        name=path.name,
        created_at=info.created_at,
        app_version=info.app_version,
        counts=info.counts,
        libraries=[LibraryInBackup(**lib) for lib in info.libraries],
    )


@router.get("/{name}/details")
async def details(name: str) -> BackupDetails:
    return await _details(await asyncio.to_thread(_path, name))


@router.post("/upload")
async def upload(file: UploadFile) -> BackupDetails:
    """Upload a backup (eg from another host) to restore it."""
    folder = backup_dir()
    await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
    path = folder / f"{UPLOADED}{uuid.uuid4().hex[:8]}.zip"

    def save() -> None:
        with path.open("wb") as out:
            shutil.copyfileobj(file.file, out, 1024 * 1024)

    await asyncio.to_thread(save)
    try:
        return await _details(path)
    except HTTPException:
        await asyncio.to_thread(path.unlink, True)
        raise


@router.post("/restore")
async def restore(body: RestoreRequest, session: SessionDep) -> RestoreResult:
    """Replace the database with a backup, then scan every library to check the files."""
    path = await asyncio.to_thread(_path, body.name)
    async with import_lock():  # no import is placing files meanwhile
        try:
            restored = await restore_backup(session, path, body.library_paths)
        except BackupError as exc:
            raise HTTPException(400, str(exc)) from exc
    jobs = []
    for lib_id in await session.scalars(select(Library.id).order_by(Library.id)):
        jobs.append(
            (await enqueue(session, "library.scan", {"library_id": lib_id}, PRIORITY_USER)).id
        )
    return RestoreResult(restored=restored, scan_jobs=jobs)
