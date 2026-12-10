from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from romarr import __version__
from romarr.api import (
    auth,
    backups,
    collections,
    dats,
    exports,
    games,
    imports,
    jobs,
    libraries,
    patches,
    romsets,
    search,
    settings,
    stats,
    sync,
    system,
    systems,
    unmatched,
)
from romarr.auth import COOKIE, OPEN_PATHS, is_authorized, load_auth
from romarr.config import get_config
from romarr.db import get_sessionmaker


def create_app() -> FastAPI:
    app = FastAPI(title="romArr", version=__version__)
    modules = (system, settings, libraries, jobs, dats, systems, romsets, games, search)
    for module in (
        *modules,
        imports,
        unmatched,
        stats,
        collections,
        exports,
        backups,
        auth,
        patches,
        sync,
    ):
        app.include_router(module.router)

    @app.middleware("http")
    async def require_login(request: Request, call_next):  # noqa: ANN001, ANN202
        path = request.url.path
        if path.startswith("/api/") and not path.startswith(OPEN_PATHS):
            async with get_sessionmaker()() as session:
                state = await load_auth(session, cached=True)
            key = request.headers.get("x-api-key") or request.query_params.get("apikey")
            if not is_authorized(state, request.cookies.get(COOKIE), key):
                return JSONResponse({"detail": "Log in first"}, status_code=401)
        return await call_next(request)

    static_dir = get_config().static_dir
    if static_dir is not None and (static_dir / "index.html").is_file():
        _mount_frontend(app, static_dir.resolve())
    return app


def _mount_frontend(app: FastAPI, root: Path) -> None:
    """Serve the built Vue app. Unknown paths get index.html so client-side routes work."""

    @app.get("/{full_path:path}", include_in_schema=False)
    async def frontend(full_path: str) -> FileResponse:
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(404, "Not found")
        candidate = (root / full_path).resolve()
        if full_path and candidate.is_relative_to(root) and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(root / "index.html")
