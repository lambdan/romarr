"""Made-up ROM files with real checksums, and DATs that list them."""

import hashlib
import zlib
from xml.sax.saxutils import escape, quoteattr


def blob(seed: str, size: int = 4096) -> bytes:
    """Deterministic made-up bytes."""
    return hashlib.shake_256(seed.encode()).digest(size)


def rom_xml(name: str, data: bytes, *, crc_only: bool = False) -> str:
    crc = f"{zlib.crc32(data) & 0xFFFFFFFF:08x}"
    attrs = f'name={quoteattr(name)} size="{len(data)}" crc="{crc}"'
    if not crc_only:
        attrs += f' md5="{hashlib.md5(data).hexdigest()}" sha1="{hashlib.sha1(data).hexdigest()}"'
    return f"<rom {attrs}/>"


def make_dat(name: str, games: dict[str, list[tuple[str, bytes]]], version: str = "1") -> bytes:
    body = "".join(
        f"<game name={quoteattr(g)}><description>{escape(g)}</description>"
        + "".join(rom_xml(n, d) for n, d in roms)
        + "</game>"
        for g, roms in games.items()
    )
    return (
        f'<?xml version="1.0"?><datafile><header><name>{name}</name><version>{version}</version>'
        f"<homepage>No-Intro</homepage></header>{body}</datafile>"
    ).encode()


def cd_image(seed: str, sectors: int = 300) -> bytes:
    return blob(seed, 2352 * sectors)


def cue_for(bin_name: str) -> bytes:
    return (
        f'FILE "{bin_name}" BINARY\r\n  TRACK 01 MODE1/2352\r\n    INDEX 01 00:00:00\r\n'.encode()
    )
