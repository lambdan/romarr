"""CHD (MAME's compressed disc format) through chdman."""

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from pathlib import Path

from romarr.tools import (
    failure_reason,
    find_executable,
    gentle,
    tool_finished,
    tool_started,
    tool_threads,
)

log = logging.getLogger(__name__)

SHEET_SUFFIXES = (".cue", ".gdi")


class ChdError(Exception):
    pass


# Set by a job that wants to follow chdman's own progress (0..1), eg unpacking a disc for a
# download. Called at most once a second.
progress_hook: ContextVar[Callable[[float], Awaitable[None]] | None] = ContextVar(
    "chd_progress_hook", default=None
)
PROGRESS = re.compile(rb"(\d+(?:\.\d+)?)% complete")


def sheet_has_tracks(name: str, data: bytes) -> bool:
    """Does a .cue/.gdi list at least one track? chdman spins forever on one that doesn't."""
    text = data.decode("latin-1")
    if name.lower().endswith(".gdi"):
        first = next((line.strip() for line in text.splitlines() if line.strip()), "")
        return first.isdigit() and int(first) > 0
    return re.search(r"^\s*TRACK\s+\d+", text, re.IGNORECASE | re.MULTILINE) is not None


def available() -> bool:
    return find_executable("chdman") is not None


async def _chdman(*args: str) -> str:
    exe = find_executable("chdman")
    if exe is None:
        raise ChdError("chdman is not installed")
    cmd = gentle(exe, *args)
    started = tool_started(cmd)
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
    )
    hook = progress_hook.get()
    try:
        if hook is None:
            output, _ = await proc.communicate()
        else:
            output = await _follow(proc, hook)
    except BaseException:  # cancelled, or the hook raised (eg the job was cancelled)
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        raise
    tool_finished(cmd, proc.returncode, started)
    text = output.decode(errors="replace")
    if proc.returncode != 0:
        raise ChdError(f"chdman {args[0]} failed: {failure_reason(text, proc.returncode)}")
    return text


async def _follow(proc: asyncio.subprocess.Process, hook) -> bytes:
    """Read chdman's output to the end, passing its "12.3% complete" updates to hook."""
    assert proc.stdout is not None
    output = bytearray()
    last = 0.0
    while chunk := await proc.stdout.read(4096):
        output += chunk
        if time.monotonic() - last >= 1 and (found := PROGRESS.findall(chunk)):
            last = time.monotonic()
            await hook(float(found[-1]) / 100)
    await proc.wait()
    return bytes(output)


async def create_cd(sheet: Path, out: Path) -> None:
    """From a .cue or .gdi (with its tracks next to it)."""
    await _chdman("createcd", "-i", str(sheet), "-o", str(out), "-f", "-np", str(tool_threads()))


# chdman's default for DVDs adds flac, whose memory grows with the input in chdman 0.276
# (about 2.5x the image: a 4.5 GB PS2 disc needs over 10 GB). FLAC is for audio and gains
# nothing on DVD data: the CHD comes out the same size without it.
DVD_CODECS = "lzma,zlib,huff"


async def create_dvd(iso: Path, out: Path) -> None:
    await _chdman(
        "createdvd", "-i", str(iso), "-o", str(out), "-f", "-c", DVD_CODECS,
        "-np", str(tool_threads()),
    )  # fmt: skip


async def verify(chd: Path) -> None:
    """Decompresses everything and checks it against the CHD's internal SHA-1."""
    await _chdman("verify", "-i", str(chd))


async def info(chd: Path) -> str:
    return await _chdman("info", "-i", str(chd))


async def extract(chd: Path, dest: Path) -> list[Path]:
    """Extract a CD as cue + one bin per track (Redump layout), or a DVD as an .iso."""
    await asyncio.to_thread(dest.mkdir, parents=True, exist_ok=True)
    details = await info(chd)
    stem = chd.stem
    if "Metadata:" in details and ("CHT2" in details or "CHTR" in details or "CHGD" in details):
        cue = dest / f"{stem}.cue"
        try:
            # One bin per track, like Redump.
            await _chdman(
                "extractcd", "-i", str(chd), "-o", str(cue),
                "-ob", str(dest / f"{stem} (Track %t).bin"), "-sb", "-f",
            )  # fmt: skip
        except ChdError:
            # chdman before 0.265 has no --splitbin: one bin for all tracks.
            await _chdman("extractcd", "-i", str(chd), "-o", str(cue), "-f")
    else:
        await _chdman("extractdvd", "-i", str(chd), "-o", str(dest / f"{stem}.iso"), "-f")
    return await asyncio.to_thread(lambda: sorted(p for p in dest.iterdir() if p.is_file()))
