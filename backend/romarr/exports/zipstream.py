"""A ZIP64 archive streamed to the browser without temp files.

Entries are stored (no compression): ROMs are mostly zips or CHDs already, and it makes the
exact size known before the first byte, so the browser shows real progress. Every entry
uses ZIP64 fields and a data descriptor (CRC32 is computed while streaming).
"""

import asyncio
import struct
import time
import zipfile
import zlib
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass

from romarr.exports.plan import Entry, FileSource, TextSource, ZipMemberSource

CHUNK = 1024 * 1024
FLAGS = 0x0808  # data descriptor + UTF-8 names
VERSION = 45  # ZIP64


def _dos_datetime() -> tuple[int, int]:
    t = time.localtime()
    dos_time = (t.tm_hour << 11) | (t.tm_min << 5) | (t.tm_sec // 2)
    dos_date = ((t.tm_year - 1980) << 9) | (t.tm_mon << 5) | t.tm_mday
    return dos_time, dos_date


@dataclass
class _Item:
    name: bytes
    size: int
    entry: Entry
    offset: int = 0
    crc: int = 0


def _chunks(entry: Entry) -> Iterator[bytes]:
    src = entry.source
    if isinstance(src, TextSource):
        yield src.data
    elif isinstance(src, FileSource):
        with src.path.open("rb") as fh:
            while chunk := fh.read(CHUNK):
                yield chunk
    elif isinstance(src, ZipMemberSource):
        with zipfile.ZipFile(src.zip) as zf, zf.open(src.member) as fh:
            while chunk := fh.read(CHUNK):
                yield chunk
    else:
        raise ValueError(f"{entry.path} can't be streamed")


class ZipStream:
    def __init__(self, entries: list[Entry]) -> None:
        if any(e.size is None for e in entries):
            raise ValueError("Every entry needs a known size")
        self.items = [_Item(e.path.encode(), int(e.size or 0), e) for e in entries]
        self.time, self.date = _dos_datetime()

    @property
    def size(self) -> int:
        local = sum(30 + len(i.name) + 20 + i.size + 24 for i in self.items)
        central = sum(46 + len(i.name) + 28 for i in self.items)
        return local + central + 56 + 20 + 22

    def _local_header(self, item: _Item) -> bytes:
        extra = struct.pack("<HHQQ", 0x0001, 16, 0, 0)
        return (
            struct.pack(
                "<IHHHHHIIIHH",
                0x04034B50,
                VERSION,
                FLAGS,
                0,
                self.time,
                self.date,
                0,
                0xFFFFFFFF,
                0xFFFFFFFF,
                len(item.name),
                len(extra),
            )  # fmt: skip
            + item.name
            + extra
        )

    def _central(self, item: _Item) -> bytes:
        extra = struct.pack("<HHQQQ", 0x0001, 24, item.size, item.size, item.offset)
        return (
            struct.pack(
                "<IHHHHHHIIIHHHHHII",
                0x02014B50,
                (3 << 8) | VERSION,
                VERSION,
                FLAGS,
                0,
                self.time,
                self.date,
                item.crc,
                0xFFFFFFFF,
                0xFFFFFFFF,
                len(item.name),
                len(extra),
                0,
                0,
                0,
                0o100644 << 16,
                0xFFFFFFFF,
            )  # fmt: skip
            + item.name
            + extra
        )

    async def __aiter__(self) -> AsyncIterator[bytes]:
        offset = 0
        for item in self.items:
            item.offset = offset
            header = self._local_header(item)
            yield header
            offset += len(header)
            crc = 0
            written = 0
            chunks = _chunks(item.entry)
            while True:
                chunk = await asyncio.to_thread(next, chunks, None)
                if chunk is None:
                    break
                crc = zlib.crc32(chunk, crc)
                written += len(chunk)
                yield chunk
            if written != item.size:
                raise OSError(f"{item.entry.path} changed size while downloading")
            item.crc = crc & 0xFFFFFFFF
            offset += written
            descriptor = struct.pack("<IIQQ", 0x08074B50, item.crc, item.size, item.size)
            yield descriptor
            offset += len(descriptor)
        cd_start = offset
        central = b"".join(self._central(i) for i in self.items)
        yield central
        offset += len(central)
        n = len(self.items)
        yield struct.pack(
            "<IQHHIIQQQQ", 0x06064B50, 44, VERSION, VERSION, 0, 0, n, n, len(central), cd_start
        )
        yield struct.pack("<IIQI", 0x07064B50, 0, offset, 1)
        yield struct.pack(
            "<IHHHHIIH", 0x06054B50, 0, 0, min(n, 0xFFFF), min(n, 0xFFFF), 0xFFFFFFFF,
            0xFFFFFFFF, 0,
        )  # fmt: skip
