"""Database backups: a zip with one JSON-lines file per table.

Plain data instead of pg_dump, so it doesn't depend on the Postgres version, and a backup
from an older romArr restores into a newer one (columns are matched by name; new columns get
their defaults). Not backed up: jobs, the checksum cache and the file-operation journal.
Files on disk are not part of a backup: restoring points the libraries at their folders.
"""

import asyncio
import json
import os
import zipfile
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from alembic.script import ScriptDirectory
from sqlalchemy import DateTime, Table, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from romarr import __version__
from romarr.config import get_config
from romarr.migrate import alembic_config
from romarr.models import Base, Library

FORMAT = 1
SKIP_TABLES = {"jobs", "hash_cache", "file_ops", "seen_files"}
PREFIX = "romarr-backup-"
CHUNK = 5000


class BackupError(Exception):
    pass


def backup_dir() -> Path:
    return get_config().config_dir / "backups"


def tables() -> list[Table]:
    return [t for t in Base.metadata.sorted_tables if t.name not in SKIP_TABLES]


def _json_default(value: Any) -> Any:
    if isinstance(value, datetime | date):
        return value.isoformat()
    raise TypeError(f"Can't back up {type(value).__name__}")


async def current_revision(session: AsyncSession) -> str | None:
    return await session.scalar(text("SELECT version_num FROM alembic_version"))


async def create_backup(session: AsyncSession, dest_dir: Path | None = None) -> Path:
    dest_dir = dest_dir or backup_dir()
    await asyncio.to_thread(dest_dir.mkdir, parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    final = dest_dir / f"{PREFIX}{stamp}.zip"
    tmp = dest_dir / f".{final.name}.tmp"
    counts: dict[str, int] = {}
    zf = await asyncio.to_thread(zipfile.ZipFile, tmp, "w", zipfile.ZIP_DEFLATED)
    try:
        for table in tables():
            n = 0
            with zf.open(f"tables/{table.name}.jsonl", "w", force_zip64=True) as out:
                result = await session.stream(select(table))
                async for chunk in result.mappings().partitions(CHUNK):
                    lines = "".join(
                        json.dumps(dict(row), default=_json_default) + "\n" for row in chunk
                    )
                    await asyncio.to_thread(out.write, lines.encode())
                    n += len(chunk)
            counts[table.name] = n
        meta = {
            "format": FORMAT,
            "app_version": __version__,
            "revision": await current_revision(session),
            "created_at": datetime.now(UTC).isoformat(),
            "counts": counts,
        }
        await asyncio.to_thread(zf.writestr, "meta.json", json.dumps(meta, indent=2))
    finally:
        await asyncio.to_thread(zf.close)
    await asyncio.to_thread(os.replace, tmp, final)
    return final


def list_backups(folder: Path | None = None) -> list[Path]:
    folder = folder or backup_dir()
    if not folder.is_dir():
        return []
    return sorted((p for p in folder.glob(f"{PREFIX}*.zip") if p.is_file()), key=lambda p: p.name)


def prune_backups(keep: int, folder: Path | None = None) -> int:
    backups = list_backups(folder)
    old = backups[: max(len(backups) - keep, 0)]
    for p in old:
        p.unlink(missing_ok=True)
    return len(old)


@dataclass
class BackupInfo:
    created_at: str
    app_version: str
    revision: str | None
    counts: dict[str, int]
    libraries: list[dict[str, Any]]


def read_info(path: Path) -> BackupInfo:
    try:
        with zipfile.ZipFile(path) as zf:
            meta = json.loads(zf.read("meta.json"))
            if meta.get("format") != FORMAT:
                raise BackupError("This backup was made by an unknown version of romArr")
            libraries = []
            with zf.open("tables/libraries.jsonl") as fh:
                for line in fh:
                    row = json.loads(line)
                    libraries.append({"id": row["id"], "name": row["name"], "path": row["path"]})
    except (zipfile.BadZipFile, KeyError, json.JSONDecodeError) as exc:
        raise BackupError("Not a romArr backup") from exc
    return BackupInfo(
        meta["created_at"], meta["app_version"], meta.get("revision"), meta["counts"], libraries
    )


def _check_revision(revision: str | None) -> None:
    script = ScriptDirectory.from_config(alembic_config())
    known = {rev.revision for rev in script.walk_revisions()}
    if revision not in known:
        raise BackupError(
            "This backup is from a newer romArr: update romArr first, then restore it"
        )


def _converters(table: Table) -> dict[str, Any]:
    return {c.name: datetime.fromisoformat for c in table.columns if isinstance(c.type, DateTime)}


async def restore_backup(
    session: AsyncSession, path: Path, library_paths: dict[int, str] | None = None
) -> dict[str, int]:
    """Replace everything in the database with the backup. `library_paths` remaps library
    folders (library id -> new path), eg when moving to a new host."""
    info = await asyncio.to_thread(read_info, path)
    await asyncio.to_thread(_check_revision, info.revision)
    restored: dict[str, int] = {}
    names = ", ".join(t.name for t in tables())
    caches = "hash_cache, file_ops, seen_files"
    await session.execute(text(f"TRUNCATE {names}, {caches} RESTART IDENTITY CASCADE"))
    zf = await asyncio.to_thread(zipfile.ZipFile, path)
    try:
        for table in tables():
            member = f"tables/{table.name}.jsonl"
            if member not in zf.namelist():
                continue  # a table newer than the backup
            columns = {c.name for c in table.columns}
            convert = _converters(table)
            n = 0
            with zf.open(member) as fh:
                while True:
                    lines = await asyncio.to_thread(_read_lines, fh, CHUNK)
                    if not lines:
                        break
                    rows = []
                    for line in lines:
                        row = {k: v for k, v in json.loads(line).items() if k in columns}
                        for k, fn in convert.items():
                            if row.get(k) is not None:
                                row[k] = fn(row[k])
                        rows.append(row)
                    await session.execute(table.insert(), rows)
                    n += len(rows)
            restored[table.name] = n
    finally:
        await asyncio.to_thread(zf.close)
    for table in tables():
        pk = list(table.primary_key.columns)
        if len(pk) == 1 and pk[0].autoincrement and pk[0].name == "id":
            await session.execute(
                text(
                    f"SELECT setval(pg_get_serial_sequence('{table.name}', 'id'), "
                    f"COALESCE((SELECT MAX(id) FROM {table.name}), 1), "
                    f"(SELECT MAX(id) FROM {table.name}) IS NOT NULL)"
                )
            )
    for lib_id, new_path in (library_paths or {}).items():
        await session.execute(
            update(Library).where(Library.id == lib_id).values(path=new_path.rstrip("/") or "/")
        )
    await session.commit()
    return restored


def _read_lines(fh: Any, n: int) -> list[bytes]:
    out = []
    for _ in range(n):
        line = fh.readline()
        if not line:
            break
        out.append(line)
    return out
