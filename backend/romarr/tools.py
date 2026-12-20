"""Detection of the external tools romArr shells out to."""

import asyncio
import logging
import os
import shlex
import shutil
import signal
import time
from typing import Any

log = logging.getLogger(__name__)

# Tool name -> executable names to look for, in order. Debian's 7zip package installs 7-Zip
# as `7z`; upstream uses `7zz`.
TOOLS: dict[str, list[str]] = {
    "chdman": ["chdman"],
    "7-Zip": ["7zz", "7z"],
    "xdelta3": ["xdelta3"],
    # In the image; optional for local runs. Debian installs it in /usr/games.
    "dolphin-tool": ["dolphin-tool", "/usr/games/dolphin-tool"],
}

# Missing them is normal outside the image (local runs), not a problem to warn about.
OPTIONAL = {"dolphin-tool"}

# What prints the version. Without one, a tool is run with no arguments (chdman and 7-Zip
# print a banner). xdelta3 needs -V: with no arguments it encodes stdin and prints a binary
# patch header. dolphin-tool has no version option: its Debian package's version is shown.
VERSION_ARGS: dict[str, list[str]] = {"xdelta3": ["-V"]}
PACKAGES = {"dolphin-tool": "dolphin-emu"}


def find_executable(name: str) -> str | None:
    """Path of the first executable found for a tool in TOOLS."""
    return next((p for exe in TOOLS[name] if (p := shutil.which(exe))), None)


def tool_threads() -> int:
    """Threads a tool may use: half the cores, so the server and its other services stay
    responsive while chdman or 7-Zip work through a big disc image."""
    return max(1, (os.cpu_count() or 2) // 2)


def gentle(*cmd: str) -> list[str]:
    """cmd at low CPU and I/O priority, where nice and ionice exist. Both exec the tool, so
    killing the process still kills the tool."""
    prefix: list[str] = []
    if ionice := shutil.which("ionice"):
        prefix += [ionice, "-c", "2", "-n", "7"]  # best effort, lowest; idle could starve
    if nice := shutil.which("nice"):
        prefix += [nice, "-n", "10"]
    return [*prefix, *cmd]


def tool_started(cmd: list[str]) -> float:
    """Log a tool's command line before it runs; returns the start time for tool_finished."""
    log.info("Running %s", shlex.join(_without_gentle(cmd)))
    return time.monotonic()


def tool_finished(cmd: list[str], returncode: int | None, started: float) -> None:
    name = os.path.basename(_without_gentle(cmd)[0])
    elapsed = time.monotonic() - started
    level = logging.INFO if returncode == 0 else logging.WARNING
    log.log(level, "%s finished in %.1f s (%s)", name, elapsed, failure_reason("", returncode))


def _without_gentle(cmd: list[str]) -> list[str]:
    """cmd without the ionice/nice prefix gentle() adds."""
    prefix = gentle()
    return cmd[len(prefix) :] if cmd[: len(prefix)] == prefix else cmd


def failure_reason(output: str, returncode: int | None) -> str:
    """Why a tool failed: its last line of output, and how it exited. A tool killed by a
    signal (eg SIGKILL from the out-of-memory killer) prints nothing, so its last line is
    just progress; the exit status is the only clue."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if returncode is not None and returncode < 0:
        try:
            name = signal.Signals(-returncode).name
        except ValueError:
            name = f"signal {-returncode}"
        status = f"killed by {name}" + (" (out of memory?)" if name == "SIGKILL" else "")
    else:
        status = f"exit code {returncode}"
    return f"{lines[-1]} ({status})" if lines else status


async def detect_tool(name: str, args: list[str] | None = None) -> dict[str, Any]:
    info = await _detect(name, args if args is not None else VERSION_ARGS.get(name, []))
    if info["available"] and name in PACKAGES:
        version = await _package_version(PACKAGES[name])
        info["version"] = f"{PACKAGES[name]} {version}" if version else None
    return {**info, "optional": name in OPTIONAL}


async def _package_version(package: str) -> str | None:
    """The installed version of a Debian package, if dpkg knows it."""
    dpkg = shutil.which("dpkg-query")
    if dpkg is None:
        return None
    proc = await asyncio.create_subprocess_exec(
        dpkg, "-W", "-f=${Version}", package,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )  # fmt: skip
    output, _ = await proc.communicate()
    if proc.returncode != 0:
        return None
    return output.decode(errors="replace").strip() or None


async def _detect(name: str, args: list[str]) -> dict[str, Any]:
    path = find_executable(name)
    if path is None:
        return {"name": name, "available": False, "path": None, "version": None}
    try:
        proc = await asyncio.create_subprocess_exec(
            path,
            *args,
            stdin=asyncio.subprocess.DEVNULL,  # never let a tool read the server's stdin
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
    except OSError:
        return {"name": name, "available": False, "path": path, "version": None}
    try:
        output, _ = await asyncio.wait_for(proc.communicate(), timeout=10)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return {"name": name, "available": False, "path": path, "version": None}
    text = output.decode(errors="replace")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    version = lines[0] if lines and "\ufffd" not in lines[0] else None  # no binary junk
    return {"name": name, "available": True, "path": path, "version": version}


async def detect_tools() -> list[dict[str, Any]]:
    return list(await asyncio.gather(*(detect_tool(name) for name in TOOLS)))
