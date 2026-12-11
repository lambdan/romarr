import asyncio
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, File, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy import func, select

from romarr.api.jobs import JobOut, job_out
from romarr.api.romsets import Ref
from romarr.bulk_report import source_rows, summarize, to_csv
from romarr.config import get_config
from romarr.dats.storage import uploads_dir
from romarr.db import SessionDep
from romarr.jobs import PRIORITY_USER, enqueue
from romarr.models import Game, ImportEvent, ImportResult, Job, JobStatus, Library, Romset
from romarr.naming import sanitize_filename, unique_name

router = APIRouter(prefix="/api/import", tags=["import"])


class ImportEventOut(BaseModel):
    id: int
    created_at: datetime
    job_id: int | None
    source: str
    source_path: str
    name: str
    size: int | None
    sha1: str | None
    result: str
    message: str | None
    game: Ref | None
    romset: Ref | None


class ImportHistory(BaseModel):
    total: int
    items: list[ImportEventOut]


def _save(files: list[UploadFile], folder: Path) -> None:
    folder.mkdir(parents=True)
    taken: set[str] = set()
    for f in files:
        # Browsers may send "folder/file" for folder uploads; keep only the name.
        name = unique_name(sanitize_filename((f.filename or "upload").split("/")[-1]), taken)
        taken.add(name)
        with (folder / name).open("wb") as out:
            shutil.copyfileobj(f.file, out, 1024 * 1024)


@router.post("/upload", status_code=202)
async def upload(files: Annotated[list[UploadFile], File()], session: SessionDep) -> JobOut:
    """Upload ROMs (or archives/CHDs) and import them in the background."""
    if not files:
        raise HTTPException(400, "No files")
    folder = uploads_dir() / f"import-{uuid.uuid4().hex}"
    await asyncio.to_thread(_save, files, folder)
    job = await enqueue(
        session,
        "import.files",
        {"paths": [str(folder)], "source": "upload", "after": "delete", "cleanup": str(folder)},
        PRIORITY_USER,
    )
    return job_out(job)


@router.post("/scan", status_code=202)
async def scan_now(session: SessionDep) -> JobOut:
    """Check the import folders now instead of waiting for the next scheduled check."""
    job = await enqueue(session, "import.scan_folders", {"stable_seconds": 5}, PRIORITY_USER)
    return job_out(job)


class BulkScanCreate(BaseModel):
    path: str
    # Put files that match nothing in the Unmatched queue (they stay where they are).
    queue_unmatched: bool = False


class CleanupCreate(BaseModel):
    what: Literal["duplicates", "imported"]


@router.post("/bulk", status_code=202)
async def start_bulk_scan(body: BulkScanCreate, session: SessionDep) -> JobOut:
    """Scan a folder (eg years of old ROM collections mounted into the container) and import
    everything wanted. Files are left in place; clean up afterwards from the summary."""
    path = Path(body.path)
    if not path.is_absolute():
        raise HTTPException(400, "Give an absolute path inside the container")
    path = await asyncio.to_thread(path.resolve)
    if not await asyncio.to_thread(path.is_dir):
        raise HTTPException(400, f"{path} is not a folder")
    for lib in await session.scalars(select(Library)):
        lib_path = Path(lib.path)
        if path.is_relative_to(lib_path) or lib_path.is_relative_to(path):
            raise HTTPException(
                400, f"{path} overlaps the library {lib.name}: use a library scan for that"
            )
    if path.is_relative_to(get_config().config_dir.resolve()):
        raise HTTPException(400, "That's romArr's own config folder")
    job = await enqueue(
        session,
        "import.bulk_scan",
        {"path": str(path), "queue_unmatched": body.queue_unmatched},
        PRIORITY_USER,
    )
    return job_out(job)


@router.post("/bulk/{job_id}/cleanup", status_code=202)
async def start_cleanup(job_id: int, body: CleanupCreate, session: SessionDep) -> JobOut:
    """Delete the scanned files that are now redundant: only duplicates, or everything whose
    contents are in the library. Files changed since the scan are left alone."""
    scan = await session.get(Job, job_id)
    if scan is None or scan.kind != "import.bulk_scan":
        raise HTTPException(404, "Bulk scan not found")
    if scan.status != JobStatus.SUCCEEDED:
        raise HTTPException(409, "That bulk scan hasn't finished")
    job = await enqueue(
        session, "import.bulk_cleanup", {"scan_job_id": job_id, "what": body.what}, PRIORITY_USER
    )
    return job_out(job)


async def _finished_scan(session: SessionDep, job_id: int) -> Job:
    scan = await session.get(Job, job_id)
    if scan is None or scan.kind != "import.bulk_scan":
        raise HTTPException(404, "Bulk scan not found")
    if scan.status != JobStatus.SUCCEEDED:
        raise HTTPException(409, "That bulk scan hasn't finished")
    return scan


@router.get("/bulk/{job_id}/report")
async def bulk_report(job_id: int, session: SessionDep) -> dict:
    """What the scan found: useful, already had, junk, unreadable; by folder and file type."""
    scan = await _finished_scan(session, job_id)
    return summarize(await source_rows(session, job_id), scan.payload["path"])


@router.get("/bulk/{job_id}/report.csv")
async def bulk_report_csv(job_id: int, session: SessionDep) -> Response:
    """Every file in the scanned folder with its verdict."""
    scan = await _finished_scan(session, job_id)
    text = to_csv(await source_rows(session, job_id), scan.payload["path"])
    name = f"bulk-scan-{job_id}.csv"
    return Response(
        text,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.get("/history")
async def history(
    session: SessionDep,
    result: ImportResult | None = None,
    job_id: int | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ImportHistory:
    stmt = select(ImportEvent)
    if result is not None:
        stmt = stmt.where(ImportEvent.result == result)
    if job_id is not None:
        stmt = stmt.where(ImportEvent.job_id == job_id)
    total = await session.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = await session.execute(
        select(ImportEvent, Game.name, Romset.id, Romset.name)
        .outerjoin(Game, Game.id == ImportEvent.game_id)
        .outerjoin(Romset, Romset.id == Game.romset_id)
        .where(ImportEvent.id.in_(stmt.with_only_columns(ImportEvent.id)))
        .order_by(ImportEvent.id.desc())
        .limit(limit)
        .offset(offset)
    )
    items = []
    for event, game_name, romset_id, romset_name in rows:
        items.append(
            ImportEventOut(
                id=event.id,
                created_at=event.created_at,
                job_id=event.job_id,
                source=event.source,
                source_path=event.source_path,
                name=event.name,
                size=event.size,
                sha1=event.sha1,
                result=event.result,
                message=event.message,
                game=Ref(id=event.game_id, name=game_name) if event.game_id else None,
                romset=Ref(id=romset_id, name=romset_name) if romset_id else None,
            )
        )
    return ImportHistory(total=total or 0, items=items)
