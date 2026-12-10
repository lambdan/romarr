"""Minimal patch encoders for tests (made-up data only)."""

import struct
import zlib


def _crc(b: bytes) -> int:
    return zlib.crc32(b) & 0xFFFFFFFF


def _num(n: int) -> bytes:
    out = bytearray()
    while True:
        x = n & 0x7F
        n >>= 7
        if n == 0:
            out.append(0x80 | x)
            return bytes(out)
        out.append(x)
        n -= 1


def _footer(body: bytes, source: bytes, target: bytes) -> bytes:
    body += struct.pack("<II", _crc(source), _crc(target))
    return body + struct.pack("<I", _crc(body))


def make_bps(source: bytes, target: bytes) -> bytes:
    """SourceRead for the common prefix, a SourceCopy back to the start, TargetRead for
    the rest: exercises three of the four actions."""
    body = b"BPS1" + _num(len(source)) + _num(len(target)) + _num(0)
    prefix = 0
    while prefix < min(len(source), len(target)) and source[prefix] == target[prefix]:
        prefix += 1
    pos = 0
    if prefix:
        body += _num(((prefix - 1) << 2) | 0)
        pos = prefix
    rest = target[pos:]
    if rest:
        body += _num(((len(rest) - 1) << 2) | 1) + rest
    return _footer(body, source, target)


def make_ups(source: bytes, target: bytes) -> bytes:
    body = b"UPS1" + _num(len(source)) + _num(len(target))
    a = source.ljust(len(target), b"\0")
    b = target.ljust(len(source), b"\0")
    i, last = 0, 0
    while i < len(b):
        if a[i] == b[i]:
            i += 1
            continue
        body += _num(i - last)
        while i < len(b) and a[i] != b[i]:
            body += bytes([a[i] ^ b[i]])
            i += 1
        body += b"\0"
        i += 1
        last = i
    return _footer(body, source, target)


def make_ips(changes: dict[int, bytes], rle: tuple[int, int, int] | None = None) -> bytes:
    out = b"PATCH"
    for offset, data in changes.items():
        out += offset.to_bytes(3, "big") + len(data).to_bytes(2, "big") + data
    if rle:
        offset, count, value = rle
        out += offset.to_bytes(3, "big") + b"\0\0" + count.to_bytes(2, "big") + bytes([value])
    return out + b"EOF"
