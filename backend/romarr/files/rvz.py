"""RVZ (Dolphin's lossless GameCube/Wii disc format) through dolphin-tool.

Converting the same .iso always gives the same .rvz (fixed block size and compression), so
identical games can still share a file through hardlinks."""

import asyncio
import logging
import tempfile
from pathlib import Path

from romarr.tools import failure_reason, find_executable, gentle, tool_finished, tool_started

log = logging.getLogger(__name__)

# Inputs dolphin-tool can turn back into an .iso.
SUFFIXES = (".rvz", ".gcz", ".wia")
# Dolphin's suggested settings for RVZ.
BLOCK_SIZE = "131072"
COMPRESSION = ("zstd", "5")


class RvzError(Exception):
    pass


def available() -> bool:
    return find_executable("dolphin-tool") is not None


async def _run(*args: str) -> str:
    exe = find_executable("dolphin-tool")
    if exe is None:
        raise RvzError("dolphin-tool is not installed")
    # dolphin-tool wants a "user folder" for temporary files; keep it out of $HOME.
    user = str(Path(tempfile.gettempdir()) / "romarr-dolphin")
    cmd = gentle(exe, args[0], "-u", user, *args[1:])
    started = tool_started(cmd)
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )  # fmt: skip
    try:
        output, _ = await proc.communicate()
    except asyncio.CancelledError:
        proc.kill()
        await proc.wait()
        raise
    tool_finished(cmd, proc.returncode, started)
    text = output.decode(errors="replace")
    if proc.returncode != 0:
        raise RvzError(f"dolphin-tool {args[0]} failed: {failure_reason(text, proc.returncode)}")
    return text


async def create(iso: Path, out: Path) -> None:
    await _run(
        "convert", "-i", str(iso), "-o", str(out), "-f", "rvz",
        "-b", BLOCK_SIZE, "-c", COMPRESSION[0], "-l", COMPRESSION[1],
    )  # fmt: skip


async def extract(image: Path, dest: Path) -> Path:
    """The disc as a plain .iso in dest."""
    await asyncio.to_thread(dest.mkdir, parents=True, exist_ok=True)
    out = dest / f"{image.stem}.iso"
    await _run("convert", "-i", str(image), "-o", str(out), "-f", "iso")
    return out


async def sha1(image: Path) -> str:
    """SHA-1 of the uncompressed disc, read straight from the RVZ (no temp space)."""
    text = await _run("verify", "-i", str(image), "-a", "sha1")
    digest = text.strip().splitlines()[-1].strip().lower() if text.strip() else ""
    if len(digest) != 40:
        raise RvzError(f"dolphin-tool verify gave no SHA-1 for {image.name}")
    return digest
