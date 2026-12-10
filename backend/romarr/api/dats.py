import asyncio
import shutil
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

from romarr.api.jobs import JobOut, job_out
from romarr.dats.storage import new_upload_path
from romarr.db import SessionDep
from romarr.jobs import PRIORITY_USER, enqueue
from romarr.models import Library

router = APIRouter(prefix="/api/dats", tags=["dats"])


@router.post("", status_code=202)
async def upload_dat(
    session: SessionDep,
    file: Annotated[UploadFile, File()],
    library_id: Annotated[int | None, Form()] = None,
) -> JobOut:
    """Upload a DAT (.dat/.xml) or a zip of DATs. Importing happens in a background job.

    A DAT whose name matches an existing romset updates it; otherwise a new romset is
    created in `library_id`.
    """
    if library_id is not None and await session.get(Library, library_id) is None:
        raise HTTPException(400, "Library not found")
    filename = file.filename or "upload.dat"
    path = new_upload_path(filename)
    await asyncio.to_thread(_save, file, path)
    job = await enqueue(
        session,
        "dat.import",
        {"upload_path": str(path), "filename": filename, "library_id": library_id},
        PRIORITY_USER,
    )
    return job_out(job)


def _save(file: UploadFile, path: Path) -> None:
    with path.open("wb") as out:
        shutil.copyfileobj(file.file, out, length=1024 * 1024)
