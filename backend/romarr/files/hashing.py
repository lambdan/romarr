"""Checksums: CRC32, MD5, SHA-1 and SHA-256 in one read pass, plus headerless variants."""

import hashlib
import zlib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, BinaryIO

from romarr.files.headers import HEAD_BYTES, detect_header

CHUNK = 1024 * 1024


@dataclass(frozen=True)
class Digest:
    size: int
    crc32: str
    md5: str
    sha1: str
    sha256: str


@dataclass(frozen=True)
class Hashes:
    """Checksums of a file, and of the file without its header when it has one."""

    full: Digest
    header_skip: int = 0
    headerless: Digest | None = None

    @property
    def size(self) -> int:
        return self.full.size

    @property
    def sha1(self) -> str:
        return self.full.sha1

    def variants(self) -> list[Digest]:
        return [self.full] + ([self.headerless] if self.headerless else [])

    def to_json(self) -> dict[str, Any]:
        return {
            "full": asdict(self.full),
            "header_skip": self.header_skip,
            "headerless": asdict(self.headerless) if self.headerless else None,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "Hashes":
        hl = data.get("headerless")
        return cls(Digest(**data["full"]), data.get("header_skip", 0), Digest(**hl) if hl else None)


class _Hasher:
    def __init__(self) -> None:
        self.size = 0
        self.crc = 0
        self.md5 = hashlib.md5(usedforsecurity=False)
        self.sha1 = hashlib.sha1(usedforsecurity=False)
        self.sha256 = hashlib.sha256()

    def update(self, data: bytes | memoryview) -> None:
        self.size += len(data)
        self.crc = zlib.crc32(data, self.crc)
        self.md5.update(data)
        self.sha1.update(data)
        self.sha256.update(data)

    def digest(self) -> Digest:
        return Digest(
            size=self.size,
            crc32=f"{self.crc & 0xFFFFFFFF:08x}",
            md5=self.md5.hexdigest(),
            sha1=self.sha1.hexdigest(),
            sha256=self.sha256.hexdigest(),
        )


def hash_stream(fh: BinaryIO, size: int, name: str = "") -> Hashes:
    head = fh.read(HEAD_BYTES)
    skip = detect_header(head, size, name)
    full = _Hasher()
    headerless = _Hasher() if skip else None
    full.update(head)
    if headerless:
        headerless.update(head[skip:])
    while chunk := fh.read(CHUNK):
        full.update(chunk)
        if headerless:
            headerless.update(chunk)
    return Hashes(full.digest(), skip, headerless.digest() if headerless else None)


def hash_file(path: Path) -> Hashes:
    with path.open("rb") as fh:
        return hash_stream(fh, path.stat().st_size, path.name)


def sha1_file(path: Path) -> str:
    h = hashlib.sha1(usedforsecurity=False)
    with path.open("rb") as fh:
        while chunk := fh.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()
