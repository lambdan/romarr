"""Job: import an uploaded DAT file, or a zip of DATs (eg the No-Intro daily pack)."""

import asyncio
import io
import logging
import zipfile
from pathlib import Path
from typing import Any

from sqlalchemy import exists, select

from romarr.dats.importer import DatImportError, import_dat
from romarr.dats.parser import DatParseError, parse_dat
from romarr.dats.storage import store_dat
from romarr.jobs.queue import PRIORITY_USER, enqueue
from romarr.jobs.registry import JobContext, job_kind
from romarr.models import Job, JobStatus, SeenFile, UnmatchedFile, UnmatchedStatus

log = logging.getLogger(__name__)

DAT_SUFFIXES = (".dat", ".xml")


def _entries(path: Path) -> list[tuple[str, bytes]]:
    data = path.read_bytes()
    if not zipfile.is_zipfile(io.BytesIO(data)):
        return [(path.name, data)]
    entries = []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for info in zf.infolist():
            if not info.is_dir() and info.filename.lower().endswith(DAT_SUFFIXES):
                entries.append((info.filename, zf.read(info)))
    return entries


@job_kind("dat.import", "Import DAT")
async def import_dat_job(ctx: JobContext) -> dict[str, Any]:
    upload = Path(ctx.payload["upload_path"])
    library_id = ctx.payload.get("library_id")
    display = ctx.payload.get("filename", upload.name)
    if not await asyncio.to_thread(upload.is_file):
        raise FileNotFoundError(f"The uploaded file {display} is gone; upload it again")

    entries = await asyncio.to_thread(_entries, upload)
    if not entries:
        raise DatParseError(f"No .dat or .xml files in {display}")

    imported: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for i, (name, data) in enumerate(entries):
        await ctx.progress(i / len(entries), f"Importing {name}")
        try:
            parsed = await asyncio.to_thread(parse_dat, data)
            stored = await asyncio.to_thread(store_dat, data)
            async with ctx.session() as session:
                result = await import_dat(
                    session, parsed, library_id=library_id, stored_path=stored
                )
            imported.append({"file": name, **result.as_dict()})
        except (DatParseError, DatImportError) as exc:
            errors.append({"file": name, "error": str(exc)})
            log.warning("Could not import %s: %s", name, exc)

    await asyncio.to_thread(upload.unlink, missing_ok=True)
    if imported:
        await _rematch_unmatched(ctx)
    if not imported:
        raise DatImportError("; ".join(f"{e['file']}: {e['error']}" for e in errors))
    summary = ", ".join(
        f"{r['romset_name']} ({'new' if r['created'] else 'updated'})" for r in imported[:3]
    )
    if len(imported) > 3:
        summary += f" and {len(imported) - 3} more"
    if errors:
        summary += f"; {len(errors)} failed"
    await ctx.progress(1.0, summary)
    return {"imported": imported, "errors": errors}


async def _rematch_unmatched(ctx: JobContext) -> None:
    """New or changed games may match files waiting in the Unmatched queue."""
    async with ctx.session() as session:
        waiting = await session.scalar(
            select(exists().where(UnmatchedFile.status == UnmatchedStatus.PENDING))
        )
        if waiting:
            await enqueue(session, "unmatched.rematch", {}, PRIORITY_USER)
        # Files in import folders that matched nothing (one check queued at a time is enough).
        seen = await session.scalar(select(exists().where(SeenFile.id.is_not(None))))
        queued = await session.scalar(
            select(
                exists().where(Job.kind == "import.rematch_seen", Job.status == JobStatus.QUEUED)
            )
        )
        if seen and not queued:
            await enqueue(session, "import.rematch_seen", {}, PRIORITY_USER)
