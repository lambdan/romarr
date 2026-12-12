"""CHD (MAME's compressed disc format) through chdman."""

import asyncio
import logging
import re
from pathlib import Path

from romarr.tools import find_executable, gentle, tool_threads

log = logging.getLogger(__name__)

SHEET_SUFFIXES = (".cue", ".gdi")


class ChdError(Exception):
    pass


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
    proc = await asyncio.create_subprocess_exec(
        *gentle(exe, *args), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
    )
    try:
        output, _ = await proc.communicate()
    except asyncio.CancelledError:
        proc.kill()
        await proc.wait()
        raise
    text = output.decode(errors="replace")
    if proc.returncode != 0:
        lines = [line for line in text.strip().splitlines() if line.strip()]
        raise ChdError(f"chdman {args[0]} failed: {lines[-1] if lines else proc.returncode}")
    return text


async def create_cd(sheet: Path, out: Path) -> None:
    """From a .cue or .gdi (with its tracks next to it)."""
    await _chdman("createcd", "-i", str(sheet), "-o", str(out), "-f", "-np", str(tool_threads()))


async def create_dvd(iso: Path, out: Path) -> None:
    await _chdman("createdvd", "-i", str(iso), "-o", str(out), "-f", "-np", str(tool_threads()))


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
