import asyncio
import base64
import json
import os
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ValidationError
from sqlalchemy import select

from romarr.api.jobs import JobOut, job_out
from romarr.config import get_config
from romarr.db import SessionDep
from romarr.exports.plan import ExportOptions, ExportSource, build_plan
from romarr.exports.zipstream import ZipStream
from romarr.jobs import PRIORITY_USER, enqueue
from romarr.models import Collection, Romset
from romarr.naming import sanitize_filename

router = APIRouter(prefix="/api/exports", tags=["exports"])

PREVIEW_ENTRIES = 200


class ExportRequest(BaseModel):
    source: ExportSource
    options: ExportOptions = ExportOptions()


class PreviewRequest(ExportRequest):
    download: bool = False


class FolderExport(ExportRequest):
    destination: str


class PreviewEntry(BaseModel):
    path: str
    size: int | None


class Preview(BaseModel):
    games: int
    missing: int
    files: int
    total_bytes: int
    sizes_known: bool
    warnings: list[str]
    entries: list[PreviewEntry]  # the first PREVIEW_ENTRIES
    download_name: str


async def _name(session: SessionDep, source: ExportSource) -> str:
    if source.romset_id is not None and (r := await session.get(Romset, source.romset_id)):
        return r.name
    if source.collection_id is not None and (
        c := await session.get(Collection, source.collection_id)
    ):
        return c.name
    return "romArr export"


async def _plan(session: SessionDep, req: ExportRequest, download: bool):
    try:
        return await build_plan(session, req.source, req.options, download=download)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/preview")
async def preview(body: PreviewRequest, session: SessionDep) -> Preview:
    plan = await _plan(session, body, body.download)
    return Preview(
        games=plan.games,
        missing=plan.missing,
        files=len(plan.entries),
        total_bytes=plan.total_bytes,
        sizes_known=plan.sizes_known,
        warnings=plan.warnings,
        entries=[PreviewEntry(path=e.path, size=e.size) for e in plan.entries[:PREVIEW_ENTRIES]],
        download_name=f"{sanitize_filename(await _name(session, body.source))}.zip",
    )


def encode_spec(req: ExportRequest) -> str:
    return base64.urlsafe_b64encode(req.model_dump_json().encode()).decode().rstrip("=")


@router.get("/download")
async def download(spec: str, session: SessionDep) -> StreamingResponse:
    """A zip of the export, streamed. `spec` is the base64url JSON of {source, options}, so
    the browser can download it with a plain link (and its own progress bar)."""
    try:
        padded = spec + "=" * (-len(spec) % 4)
        req = ExportRequest.model_validate(json.loads(base64.urlsafe_b64decode(padded)))
    except (ValueError, ValidationError) as exc:
        raise HTTPException(400, "Bad export spec") from exc
    plan = await _plan(session, req, True)
    if not plan.entries:
        raise HTTPException(404, "Nothing to export: none of the selected games are owned")
    stream = ZipStream(plan.entries)
    name = f"{sanitize_filename(await _name(session, req.source))}.zip"
    quoted = name.encode("ascii", "replace").decode().replace('"', "'")
    return StreamingResponse(
        stream.__aiter__(),
        media_type="application/zip",
        headers={
            "Content-Length": str(stream.size),
            "Content-Disposition": f'attachment; filename="{quoted}"',
        },
    )


@router.post("/folder", status_code=202)
async def export_to_folder(body: FolderExport, session: SessionDep) -> JobOut:
    dest = Path(body.destination)
    if not dest.is_absolute():
        raise HTTPException(400, "Give an absolute path inside the container, eg /export/Pocket")
    dest = Path(await asyncio.to_thread(os.path.realpath, dest))
    config_dir = await asyncio.to_thread(os.path.realpath, get_config().config_dir)
    if dest.is_relative_to(config_dir):
        raise HTTPException(400, "That's romArr's own config folder")
    for romset in await session.scalars(select(Romset)):
        folder = Path(romset.library.path) / romset.folder_name
        if dest.is_relative_to(folder) or folder.is_relative_to(dest):
            raise HTTPException(400, f"That overlaps the romset folder of {romset.name}")
    job = await enqueue(
        session,
        "export.folder",
        {
            "source": body.source.model_dump(),
            "options": body.options.model_dump(),
            "destination": str(dest),
        },
        PRIORITY_USER,
    )
    return job_out(job)
