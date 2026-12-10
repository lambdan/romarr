"""Copier/emulator headers that some DATs leave out of their checksums.

Follows the rules of clrmamepro's header skippers (the XML files No-Intro ships for NES, FDS,
Atari 7800 and Lynx), plus the 512-byte SNES copier header. Files are stored as dumped,
header included; we hash them both with and without the header and match on either.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class HeaderRule:
    name: str
    offset: int  # where the magic bytes are
    magic: bytes
    skip: int  # header length

    def matches(self, head: bytes, size: int) -> bool:
        return size > self.skip and head[self.offset : self.offset + len(self.magic)] == self.magic


RULES = [
    HeaderRule("iNES", 0, b"NES\x1a", 16),
    HeaderRule("fwNES (FDS)", 0, b"FDS\x1a", 16),
    HeaderRule("Atari 7800", 1, b"ATARI7800", 128),
    HeaderRule("Atari Lynx", 0, b"LYNX", 64),
]

SNES_SUFFIXES = (".smc", ".sfc", ".swc", ".fig")
HEAD_BYTES = 512


def detect_header(head: bytes, size: int, name: str = "") -> int:
    """Number of header bytes to skip for the headerless checksum (0: no header)."""
    for rule in RULES:
        if rule.matches(head, size):
            return rule.skip
    # SNES copier header: 512 extra bytes on top of a multiple of 1 KiB.
    if name.lower().endswith(SNES_SUFFIXES) and size % 1024 == 512 and size > 512:
        return 512
    return 0
