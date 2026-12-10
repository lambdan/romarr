import asyncio
import shutil
from pathlib import Path

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import func, select

from romarr.catalog import counts_query
from romarr.db import SessionDep
from romarr.models import Game, Library, Romset, Stat, StoredFile, UnmatchedFile, UnmatchedStatus
from romarr.stats import COUNTERS

router = APIRouter(prefix="/api/stats", tags=["stats"])


class Counter(BaseModel):
    key: str
    label: str
    value: int


class LibraryStorage(BaseModel):
    id: int
    name: str
    path: str
    files: int
    bytes: int  # sum of file sizes
    disk_bytes: int  # hardlinked files counted once
    free_bytes: int | None
    total_bytes: int | None


class RomsetStorage(BaseModel):
    id: int
    name: str
    library: str
    files: int
    bytes: int
    owned: int
    wanted: int


class Totals(BaseModel):
    romsets: int
    games_owned: int
    games_wanted: int
    unmatched: int


class StatsOut(BaseModel):
    totals: Totals
    counters: list[Counter]
    libraries: list[LibraryStorage]
    romsets: list[RomsetStorage]


def _usage(path: str) -> tuple[int | None, int | None]:
    try:
        u = shutil.disk_usage(Path(path))
        return u.free, u.total
    except OSError:
        return None, None


@router.get("")
async def get_stats(session: SessionDep) -> StatsOut:
    stored = {
        lid: (files, size)
        for lid, files, size in await session.execute(
            select(
                StoredFile.library_id, func.count(), func.coalesce(func.sum(StoredFile.size), 0)
            ).group_by(StoredFile.library_id)
        )
    }
    # Hardlinks share data: count each (device, inode) once.
    unique = (
        select(
            StoredFile.library_id,
            StoredFile.device,
            StoredFile.inode,
            func.max(StoredFile.size).label("size"),
        )
        .group_by(StoredFile.library_id, StoredFile.device, StoredFile.inode)
        .subquery()
    )
    disk = {
        lid: size
        for lid, size in await session.execute(
            select(unique.c.library_id, func.sum(unique.c.size)).group_by(unique.c.library_id)
        )
    }
    libraries = []
    for lib in await session.scalars(select(Library).order_by(Library.name)):
        free, total = await asyncio.to_thread(_usage, lib.path)
        files, size = stored.get(lib.id, (0, 0))
        libraries.append(
            LibraryStorage(
                id=lib.id,
                name=lib.name,
                path=lib.path,
                files=files,
                bytes=int(size),
                disk_bytes=int(disk.get(lib.id, 0)),
                free_bytes=free,
                total_bytes=total,
            )  # fmt: skip
        )

    per_romset = {
        rid: (files, size)
        for rid, files, size in await session.execute(
            select(
                Game.romset_id,
                func.count(StoredFile.id),
                func.coalesce(func.sum(StoredFile.size), 0),
            )
            .join(StoredFile, StoredFile.game_id == Game.id)
            .group_by(Game.romset_id)
        )
    }
    counts = {row.romset_id: row for row in await session.execute(counts_query())}
    romsets = []
    for r in await session.scalars(select(Romset).order_by(Romset.name)):
        files, size = per_romset.get(r.id, (0, 0))
        c = counts.get(r.id)
        romsets.append(
            RomsetStorage(
                id=r.id,
                name=r.name,
                library=r.library.name,
                files=files,
                bytes=int(size),
                owned=c.owned if c else 0,
                wanted=c.wanted if c else 0,
            )  # fmt: skip
        )

    values = {k: v for k, v in await session.execute(select(Stat.key, Stat.value))}
    unmatched = await session.scalar(
        select(func.count()).where(UnmatchedFile.status == UnmatchedStatus.PENDING)
    )
    return StatsOut(
        totals=Totals(
            romsets=len(romsets),
            games_owned=sum(r.owned for r in romsets),
            games_wanted=sum(r.wanted for r in romsets),
            unmatched=unmatched or 0,
        ),
        counters=[
            Counter(key=k, label=label, value=values.get(k, 0)) for k, label in COUNTERS.items()
        ],
        libraries=libraries,
        romsets=romsets,
    )
