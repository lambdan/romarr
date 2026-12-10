import asyncio
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from romarr.api.jobs import JobOut, job_out
from romarr.db import SessionDep
from romarr.jobs import PRIORITY_USER, enqueue
from romarr.libraries import check_library_path
from romarr.models import Library

router = APIRouter(prefix="/api/libraries", tags=["libraries"])


class LibraryCheck(BaseModel):
    exists: bool
    writable: bool
    hardlinks: bool | None
    free_bytes: int | None
    total_bytes: int | None


class LibraryOut(BaseModel):
    id: int
    name: str
    path: str
    created_at: datetime
    check: LibraryCheck


class LibraryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    path: str = Field(min_length=1)


async def _to_out(library: Library) -> LibraryOut:
    check = await asyncio.to_thread(check_library_path, Path(library.path))
    return LibraryOut(
        id=library.id,
        name=library.name,
        path=library.path,
        created_at=library.created_at,
        check=LibraryCheck(**check),
    )


@router.get("")
async def list_libraries(session: SessionDep) -> list[LibraryOut]:
    libraries = (await session.scalars(select(Library).order_by(Library.name))).all()
    return list(await asyncio.gather(*(_to_out(lib) for lib in libraries)))


@router.post("", status_code=201)
async def create_library(body: LibraryCreate, session: SessionDep) -> LibraryOut:
    name = body.name.strip()
    raw = Path(body.path.strip())
    if not raw.is_absolute():
        raise HTTPException(400, "The path must be absolute, eg /roms")
    path = Path(await asyncio.to_thread(raw.resolve))
    if not await asyncio.to_thread(path.is_dir):
        raise HTTPException(400, f"{path} does not exist or is not a folder")

    existing = (await session.scalars(select(Library))).all()
    for other in existing:
        if other.name.casefold() == name.casefold():
            raise HTTPException(409, f"A library named {other.name} already exists")
        other_path = Path(other.path)
        if path == other_path or path.is_relative_to(other_path) or other_path.is_relative_to(path):
            raise HTTPException(
                400, f"{path} overlaps library {other.name} ({other.path}); libraries can't nest"
            )

    library = Library(name=name, path=str(path))
    session.add(library)
    await session.commit()
    await session.refresh(library)
    return await _to_out(library)


@router.delete("/{library_id}", status_code=204)
async def delete_library(library_id: int, session: SessionDep) -> Response:
    """Removes the library from romArr. Files on disk are never touched."""
    library = await session.get(Library, library_id)
    if library is None:
        raise HTTPException(404, "Library not found")
    await session.delete(library)
    await session.commit()
    return Response(status_code=204)


@router.post("/{library_id}/scan", status_code=202)
async def scan_library(library_id: int, session: SessionDep) -> JobOut:
    """Adopt files put in romset folders by hand, and forget files deleted by hand."""
    if await session.get(Library, library_id) is None:
        raise HTTPException(404, "Library not found")
    job = await enqueue(session, "library.scan", {"library_id": library_id}, PRIORITY_USER)
    return job_out(job)
