"""TorrentZip-style zips: the same files always give a byte-identical zip.

What makes them deterministic: entries sorted case-insensitively, a fixed DOS timestamp
(1996-12-24 23:32:00), maximum deflate compression, no extra fields or attributes, and an
archive comment "TORRENTZIPPED-<CRC32 of the central directory>". That lets two romsets that
hold the same game share one file through a hardlink.

Files of 4 GiB or more would need ZIP64; callers store those raw instead.
"""

import struct
import zlib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

DOS_TIME = 0xBC00
DOS_DATE = 0x2198
FLAG_MAX_COMPRESSION = 0x0002
FLAG_UTF8 = 0x0800
MAX_SIZE = 0xFFFFFFFF - 1  # anything bigger needs ZIP64
CHUNK = 1024 * 1024


class TooLargeForZip(ValueError):
    pass


@dataclass(frozen=True)
class ZipMember:
    name: str  # name inside the zip ("/" separated)
    path: Path  # where to read the data from


def _encode(name: str) -> tuple[bytes, int]:
    try:
        return name.encode("ascii"), 0
    except UnicodeEncodeError:
        return name.encode("utf-8"), FLAG_UTF8


def sort_key(name: str) -> str:
    return name.lower()


def write_torrentzip(out: Path, members: Iterable[ZipMember]) -> None:
    entries = sorted(members, key=lambda m: sort_key(m.name))
    if len({sort_key(m.name) for m in entries}) != len(entries):
        raise ValueError("Two files in the zip have the same name")
    central = bytearray()
    with out.open("wb") as fh:
        for member in entries:
            size = member.path.stat().st_size
            if size > MAX_SIZE:
                raise TooLargeForZip(f"{member.name} is too large for a zip without ZIP64")
            name, flags = _encode(member.name)
            flags |= FLAG_MAX_COMPRESSION
            offset = fh.tell()
            if offset > MAX_SIZE:
                raise TooLargeForZip("The zip would be larger than 4 GiB")
            # Local header with CRC/sizes filled in after compressing.
            fh.write(b"\0" * (30 + len(name)))
            compressor = zlib.compressobj(9, zlib.DEFLATED, -15, 8, zlib.Z_DEFAULT_STRATEGY)
            crc = 0
            compressed = 0
            with member.path.open("rb") as src:
                while chunk := src.read(CHUNK):
                    crc = zlib.crc32(chunk, crc)
                    data = compressor.compress(chunk)
                    compressed += len(data)
                    fh.write(data)
            data = compressor.flush()
            compressed += len(data)
            fh.write(data)
            if compressed > MAX_SIZE:
                raise TooLargeForZip(f"{member.name} compresses to more than 4 GiB")
            end = fh.tell()
            common = struct.pack(
                "<HHHHHIII",
                20,  # version needed: 2.0
                flags,
                8,  # deflate
                DOS_TIME,
                DOS_DATE,
                crc & 0xFFFFFFFF,
                compressed,
                size,
            )
            fh.seek(offset)
            fh.write(struct.pack("<I", 0x04034B50) + common + struct.pack("<HH", len(name), 0))
            fh.write(name)
            fh.seek(end)
            central += (
                struct.pack("<IH", 0x02014B50, 0)  # made by: MS-DOS, version 0
                + common
                + struct.pack("<HHHHHII", len(name), 0, 0, 0, 0, 0, offset)
                + name
            )
        cd_offset = fh.tell()
        if cd_offset > MAX_SIZE:
            raise TooLargeForZip("The zip would be larger than 4 GiB")
        comment = f"TORRENTZIPPED-{zlib.crc32(central) & 0xFFFFFFFF:08X}".encode()
        fh.write(central)
        fh.write(
            struct.pack(
                "<IHHHHIIH",
                0x06054B50,
                0,
                0,
                len(entries),
                len(entries),
                len(central),
                cd_offset,
                len(comment),
            )
        )
        fh.write(comment)
