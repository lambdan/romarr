"""How a game is stored on disk, chosen per romset with defaults per system."""

from collections.abc import Sequence
from enum import StrEnum

from romarr.files import chd
from romarr.files.torrentzip import MAX_SIZE
from romarr.models import Rom, StoredFormat


class RomsetFormat(StrEnum):
    AUTO = "auto"
    TORRENTZIP = "torrentzip"
    RAW = "raw"
    CHD = "chd"


# Systems whose discs stay raw by default: too big to compress usefully, or (GameCube/Wii)
# waiting for RVZ support. Matched as substrings of the system name.
RAW_SYSTEMS = ("PlayStation 3", "Xbox 360", "Wii U", "GameCube", "Nintendo - Wii", "Xbox One")
# DVD systems whose .iso images go into CHD (chdman createdvd) by default.
DVD_CHD_SYSTEMS = ("PlayStation 2",)


def is_sheet(name: str) -> bool:
    return name.lower().endswith(chd.SHEET_SUFFIXES)


def resolve_format(romset_format: str, system_name: str, roms: Sequence[Rom]) -> StoredFormat:
    """The format a complete game is stored in."""
    names = [r.name.lower() for r in roms]
    has_sheet = any(is_sheet(n) for n in names)
    single_iso = len(names) == 1 and names[0].endswith(".iso")
    total = sum(r.size or 0 for r in roms)

    fmt = romset_format
    if fmt == RomsetFormat.AUTO:
        if any(s in system_name for s in RAW_SYSTEMS):
            fmt = RomsetFormat.RAW
        elif has_sheet or (single_iso and any(s in system_name for s in DVD_CHD_SYSTEMS)):
            fmt = RomsetFormat.CHD
        else:
            fmt = RomsetFormat.TORRENTZIP
    if fmt == RomsetFormat.CHD and not ((has_sheet or single_iso) and chd.available()):
        # Not a disc image (or no chdman): fall back to what suits a cartridge.
        fmt = RomsetFormat.TORRENTZIP
    if fmt == RomsetFormat.TORRENTZIP and total > MAX_SIZE * 0.9:
        fmt = RomsetFormat.RAW  # ZIP64 isn't supported; big files stay raw
    return StoredFormat(fmt)
