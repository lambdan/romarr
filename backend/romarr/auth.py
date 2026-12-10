"""Optional password and the API key.

No password (the default): the UI and API are open, as fits a local, single-user app; the
API key is still accepted. With a password: the browser logs in once and gets a signed
cookie, and scripts send the API key (`X-Api-Key` header or `apikey` query parameter), like
the Arr apps. Forgot the password? `docker compose exec romarr romarr reset-password`.
"""

import hashlib
import hmac
import secrets
import time
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from romarr.models import Setting

AUTH_KEY = "auth"
COOKIE = "romarr_session"
SESSION_DAYS = 30
# Reachable without logging in.
OPEN_PATHS = ("/api/auth/", "/api/system/status")


def _new_state() -> dict[str, Any]:
    return {"api_key": secrets.token_hex(16), "secret": secrets.token_hex(32), "password": None}


_cache: dict[str, Any] = {}
CACHE_SECONDS = 5


async def load_auth(session: AsyncSession, cached: bool = False) -> dict[str, Any]:
    """The auth state, created on first use. `cached`: reuse a copy up to 5 s old (the
    middleware checks every request)."""
    if cached and _cache and time.monotonic() - _cache["at"] < CACHE_SECONDS:
        return dict(_cache["state"])
    row = await session.get(Setting, AUTH_KEY)
    if row is None:
        row = Setting(key=AUTH_KEY, value=_new_state())
        session.add(row)
        await session.commit()
    _cache.update(state=dict(row.value), at=time.monotonic())
    return dict(row.value)


async def save_auth(session: AsyncSession, state: dict[str, Any]) -> None:
    await session.merge(Setting(key=AUTH_KEY, value=state))
    await session.commit()
    _cache.clear()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def check_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        _algo, salt, digest = stored.split("$")
    except ValueError:
        return False
    test = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
    return hmac.compare_digest(test.hex(), digest)


def make_session_token(secret: str) -> str:
    issued = str(int(time.time()))
    sig = hmac.new(secret.encode(), issued.encode(), hashlib.sha256).hexdigest()
    return f"{issued}.{sig}"


def check_session_token(token: str | None, secret: str) -> bool:
    if not token or "." not in token:
        return False
    issued, sig = token.split(".", 1)
    expected = hmac.new(secret.encode(), issued.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return False
    try:
        return time.time() - int(issued) < SESSION_DAYS * 86400
    except ValueError:
        return False


def is_authorized(state: dict[str, Any], cookie: str | None, api_key: str | None) -> bool:
    if api_key and hmac.compare_digest(api_key, state["api_key"]):
        return True
    if not state.get("password"):
        return True
    return check_session_token(cookie, state["secret"])
