import os
import platform
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import text

from romarr import __version__
from romarr.config import get_config
from romarr.db import SessionDep
from romarr.logging_setup import LOG_FILE_NAME
from romarr.tools import detect_tools

router = APIRouter(prefix="/api/system", tags=["system"])


class SystemStatus(BaseModel):
    version: str
    python: str
    database_ok: bool
    database_version: str | None
    config_dir: str
    config_dir_writable: bool
    tools: list[dict[str, Any]]


@router.get("/status")
async def status(session: SessionDep) -> SystemStatus:
    config = get_config()
    try:
        db_version = (await session.execute(text("SHOW server_version"))).scalar_one()
        db_ok = True
    except Exception:
        db_version, db_ok = None, False
    return SystemStatus(
        version=__version__,
        python=platform.python_version(),
        database_ok=db_ok,
        database_version=db_version,
        config_dir=str(config.config_dir),
        config_dir_writable=config.config_dir.is_dir() and os.access(config.config_dir, os.W_OK),
        tools=await detect_tools(),
    )


@router.get("/logs")
async def download_log() -> FileResponse:
    path = get_config().log_dir / LOG_FILE_NAME
    if not path.is_file():
        raise HTTPException(404, "No log file yet")
    return FileResponse(path, media_type="text/plain", filename=LOG_FILE_NAME)
