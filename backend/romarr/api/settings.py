from fastapi import APIRouter

from romarr.db import SessionDep
from romarr.settings import AppSettings, load_settings, save_settings

router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("")
async def get_settings(session: SessionDep) -> AppSettings:
    return await load_settings(session)


@router.put("")
async def put_settings(body: AppSettings, session: SessionDep) -> AppSettings:
    return await save_settings(session, body)
