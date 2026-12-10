from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from romarr import __version__
from romarr.api import (
    backups,
    collections,
    dats,
    exports,
    games,
    imports,
    jobs,
    libraries,
    romsets,
    search,
    settings,
    stats,
    system,
    systems,
    unmatched,
)
from romarr.config import get_config


def create_app() -> FastAPI:
    app = FastAPI(title="romArr", version=__version__)
    modules = (system, settings, libraries, jobs, dats, systems, romsets, games, search)
    for module in (*modules, imports, unmatched, stats, collections, exports, backups):
        app.include_router(module.router)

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
