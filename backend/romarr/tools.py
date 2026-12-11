"""Detection of the external tools romArr shells out to."""

import asyncio
import shutil
from typing import Any

# Tool name -> executable names to look for, in order. Running them without arguments
# prints a version banner. Debian's 7zip package installs 7-Zip as `7z`; upstream uses `7zz`.
TOOLS: dict[str, list[str]] = {
    "chdman": ["chdman"],
    "7-Zip": ["7zz", "7z"],
    "xdelta3": ["xdelta3"],
    # Optional (image built with WITH_DOLPHIN=1); Debian installs it in /usr/games.
    "dolphin-tool": ["dolphin-tool", "/usr/games/dolphin-tool"],
}

# Not in the default image: missing them is normal, not a problem to warn about.
OPTIONAL = {"dolphin-tool"}


def find_executable(name: str) -> str | None:
    """Path of the first executable found for a tool in TOOLS."""
    return next((p for exe in TOOLS[name] if (p := shutil.which(exe))), None)


async def detect_tool(name: str, args: list[str] | None = None) -> dict[str, Any]:
    info = await _detect(name, args or [])
    return {**info, "optional": name in OPTIONAL}


async def _detect(name: str, args: list[str]) -> dict[str, Any]:
    path = find_executable(name)
    if path is None:
        return {"name": name, "available": False, "path": None, "version": None}
    try:
        proc = await asyncio.create_subprocess_exec(
            path, *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
        )
    except OSError:
        return {"name": name, "available": False, "path": path, "version": None}
    try:
        output, _ = await asyncio.wait_for(proc.communicate(), timeout=10)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return {"name": name, "available": False, "path": path, "version": None}
    lines = [line.strip() for line in output.decode(errors="replace").splitlines() if line.strip()]
    return {"name": name, "available": True, "path": path, "version": lines[0] if lines else None}


async def detect_tools() -> list[dict[str, Any]]:
    return list(await asyncio.gather(*(detect_tool(name) for name in TOOLS)))
