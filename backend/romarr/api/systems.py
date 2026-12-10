from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import select

from romarr.db import SessionDep
from romarr.models import System

router = APIRouter(prefix="/api/systems", tags=["systems"])


class SystemOut(BaseModel):
    id: int
    name: str


@router.get("")
async def list_systems(session: SessionDep) -> list[SystemOut]:
    systems = await session.scalars(select(System).order_by(System.name))
    return [SystemOut(id=s.id, name=s.name) for s in systems]
