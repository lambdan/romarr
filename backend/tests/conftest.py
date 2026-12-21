"""Tests run against a real Postgres (see compose.dev.yaml). The test database is recreated
from scratch for each test session and emptied before each test."""

import asyncio
import os
import shutil
import tempfile
from pathlib import Path

os.environ.setdefault(
    "ROMARR_DATABASE_URL", "postgresql+asyncpg://romarr:romarr@localhost:5432/romarr_test"
)
os.environ.setdefault("ROMARR_CONFIG_DIR", tempfile.mkdtemp(prefix="romarr-config-"))

import asyncpg  # noqa: E402
import httpx  # noqa: E402
import pytest  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from romarr.db import get_engine  # noqa: E402
from romarr.main import create_app  # noqa: E402
from romarr.migrate import migrate  # noqa: E402


def _reset_database() -> None:
    url = make_url(os.environ["ROMARR_DATABASE_URL"])
    connect = {"user": url.username, "password": url.password, "host": url.host, "port": url.port}

    async def reset() -> None:
        conn = await asyncpg.connect(database="postgres", **connect)
        try:
            exists = await conn.fetchval(
                "SELECT 1 FROM pg_database WHERE datname = $1", url.database
            )
            if not exists:
                await conn.execute(f'CREATE DATABASE "{url.database}"')
        finally:
            await conn.close()
        conn = await asyncpg.connect(database=url.database, **connect)
        try:
            await conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
        finally:
            await conn.close()

    asyncio.run(reset())


@pytest.fixture(scope="session", autouse=True)
def database() -> None:
    _reset_database()
    migrate(wait_seconds=0)


@pytest.fixture(autouse=True)
async def clean_tables(database: None) -> None:
    shutil.rmtree(Path(os.environ["ROMARR_CONFIG_DIR"]) / "backups", ignore_errors=True)
    from romarr.auth import _cache

    _cache.clear()
    async with get_engine().begin() as conn:
        await conn.execute(
            text(
                "TRUNCATE jobs, libraries, settings, systems, romsets, dat_versions, games, roms, hash_cache, stored_files, file_ops, import_events, unmatched_files, stats, collections, collection_games, patches, sync_profiles, seen_files, sheet_store RESTART IDENTITY CASCADE"
            )
        )


@pytest.fixture
async def client() -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def run_queued_jobs() -> None:
    """Run every queued job to completion in the current task (no background worker)."""
    from romarr.worker import Worker

    worker = Worker()
    while (claimed := await worker.claim()) is not None:
        await worker.execute(*claimed)


@pytest.fixture
async def lib(client, tmp_path) -> Path:
    root = tmp_path / "roms"
    root.mkdir()
    r = await client.post("/api/libraries", json={"name": "Retro", "path": str(root)})
    assert r.status_code == 201, r.text
    return root
