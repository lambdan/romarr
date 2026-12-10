import asyncio
import secrets

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from romarr.auth import (
    COOKIE,
    SESSION_DAYS,
    check_password,
    hash_password,
    is_authorized,
    load_auth,
    make_session_token,
    save_auth,
)
from romarr.db import SessionDep

router = APIRouter(prefix="/api/auth", tags=["auth"])


class AuthStatus(BaseModel):
    password_required: bool
    logged_in: bool


class Login(BaseModel):
    password: str


class PasswordChange(BaseModel):
    current: str | None = None
    new: str | None = None  # empty or None: no password


class ApiKey(BaseModel):
    api_key: str


def _set_cookie(response: Response, secret: str) -> None:
    response.set_cookie(
        COOKIE,
        make_session_token(secret),
        max_age=SESSION_DAYS * 86400,
        httponly=True,
        samesite="lax",
    )


async def _require(request: Request, session: SessionDep) -> dict:
    state = await load_auth(session)
    if not is_authorized(state, request.cookies.get(COOKIE), request.headers.get("x-api-key")):
        raise HTTPException(401, "Log in first")
    return state


@router.get("/status")
async def status(request: Request, session: SessionDep) -> AuthStatus:
    state = await load_auth(session)
    return AuthStatus(
        password_required=bool(state.get("password")),
        logged_in=is_authorized(
            state, request.cookies.get(COOKIE), request.headers.get("x-api-key")
        ),
    )


@router.post("/login")
async def login(body: Login, response: Response, session: SessionDep) -> AuthStatus:
    state = await load_auth(session)
    if not state.get("password"):
        return AuthStatus(password_required=False, logged_in=True)
    ok = await asyncio.to_thread(check_password, body.password, state["password"])
    if not ok:
        await asyncio.sleep(1)  # slow down guessing
        raise HTTPException(401, "Wrong password")
    _set_cookie(response, state["secret"])
    return AuthStatus(password_required=True, logged_in=True)


@router.post("/logout")
async def logout(response: Response) -> None:
    response.delete_cookie(COOKIE)


@router.post("/password")
async def change_password(
    body: PasswordChange, request: Request, response: Response, session: SessionDep
) -> AuthStatus:
    """Set, change or remove the password. Changing it logs out every other browser."""
    state = await _require(request, session)
    if state.get("password"):
        ok = await asyncio.to_thread(check_password, body.current or "", state["password"])
        if not ok:
            raise HTTPException(400, "The current password is wrong")
    new = (body.new or "").strip()
    if new and len(new) < 4:
        raise HTTPException(400, "Use at least 4 characters")
    state["password"] = await asyncio.to_thread(hash_password, new) if new else None
    state["secret"] = secrets.token_hex(32)
    await save_auth(session, state)
    if new:
        _set_cookie(response, state["secret"])
    return AuthStatus(password_required=bool(new), logged_in=True)


@router.get("/key")
async def api_key(request: Request, session: SessionDep) -> ApiKey:
    state = await _require(request, session)
    return ApiKey(api_key=state["api_key"])


@router.post("/key")
async def regenerate_key(request: Request, session: SessionDep) -> ApiKey:
    state = await _require(request, session)
    state["api_key"] = secrets.token_hex(16)
    await save_auth(session, state)
    return ApiKey(api_key=state["api_key"])
