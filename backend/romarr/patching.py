"""Applying ROM patches (hacks, translations): IPS, BPS and UPS in Python, xdelta with the
xdelta3 tool. Written from the public format descriptions.

BPS and UPS record the CRC32 of the file they apply to (and of the result), so romArr can
say which game a patch is for, and refuse to make a broken file. IPS and xdelta don't: the
user picks the base game.
"""

import asyncio
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path

from romarr.tools import find_executable, gentle, tool_finished, tool_started

FORMATS = ("ips", "bps", "ups", "xdelta")


class PatchError(Exception):
    pass


@dataclass
class PatchInfo:
    format: str
    source_crc32: str | None = None
    source_size: int | None = None
    target_crc32: str | None = None
    target_size: int | None = None


def _crc(data: bytes) -> str:
    return f"{zlib.crc32(data) & 0xFFFFFFFF:08x}"


def detect_format(data: bytes, name: str = "") -> str:
    if data.startswith(b"PATCH"):
        return "ips"
    if data.startswith(b"BPS1"):
        return "bps"
    if data.startswith(b"UPS1"):
        return "ups"
    if data.startswith(b"\xd6\xc3\xc4") or name.lower().endswith((".xdelta", ".vcdiff")):
        return "xdelta"
    raise PatchError("Not a patch romArr knows (IPS, BPS, UPS or xdelta)")


def _varint(data: bytes, pos: int) -> tuple[int, int]:
    """BPS/UPS number encoding."""
    value, shift = 0, 1
    while True:
        if pos >= len(data):
            raise PatchError("The patch is cut short")
        x = data[pos]
        pos += 1
        value += (x & 0x7F) * shift
        if x & 0x80:
            return value, pos
        shift <<= 7
        value += shift


def _check_footer(data: bytes) -> tuple[str, str]:
    if len(data) < 12:
        raise PatchError("The patch is cut short")
    source_crc, target_crc, patch_crc = struct.unpack("<III", data[-12:])
    if zlib.crc32(data[:-4]) & 0xFFFFFFFF != patch_crc:
        raise PatchError("The patch file is damaged (checksum mismatch)")
    return f"{source_crc:08x}", f"{target_crc:08x}"


def inspect(data: bytes, name: str = "") -> PatchInfo:
    fmt = detect_format(data, name)
    if fmt == "bps":
        src, tgt = _check_footer(data)
        source_size, pos = _varint(data, 4)
        target_size, pos = _varint(data, pos)
        return PatchInfo(fmt, src, source_size, tgt, target_size)
    if fmt == "ups":
        src, tgt = _check_footer(data)
        source_size, pos = _varint(data, 4)
        target_size, pos = _varint(data, pos)
        return PatchInfo(fmt, src, source_size, tgt, target_size)
    return PatchInfo(fmt)


def apply_ips(source: bytes, patch: bytes) -> bytes:
    out = bytearray(source)
    pos = 5
    while True:
        if pos + 3 > len(patch):
            raise PatchError("The patch is cut short")
        if patch[pos : pos + 3] == b"EOF" and pos + 3 in (len(patch), len(patch) - 3):
            if pos + 6 == len(patch):  # optional truncation size
                del out[int.from_bytes(patch[pos + 3 : pos + 6], "big") :]
            return bytes(out)
        offset = int.from_bytes(patch[pos : pos + 3], "big")
        size = int.from_bytes(patch[pos + 3 : pos + 5], "big")
        pos += 5
        if size:
            chunk = patch[pos : pos + size]
            pos += size
        else:  # run-length encoded
            run = int.from_bytes(patch[pos : pos + 2], "big")
            chunk = patch[pos + 2 : pos + 3] * run
            pos += 3
        if offset + len(chunk) > len(out):
            out.extend(b"\0" * (offset + len(chunk) - len(out)))
        out[offset : offset + len(chunk)] = chunk


def apply_bps(source: bytes, patch: bytes) -> bytes:
    src_crc, tgt_crc = _check_footer(patch)
    if _crc(source) != src_crc:
        raise PatchError("This patch is for a different file (source checksum mismatch)")
    source_size, pos = _varint(patch, 4)
    target_size, pos = _varint(patch, pos)
    meta_size, pos = _varint(patch, pos)
    pos += meta_size
    out = bytearray()
    src_rel = tgt_rel = 0
    end = len(patch) - 12
    while pos < end:
        data, pos = _varint(patch, pos)
        action, length = data & 3, (data >> 2) + 1
        if action == 0:  # SourceRead
            out += source[len(out) : len(out) + length]
        elif action == 1:  # TargetRead
            out += patch[pos : pos + length]
            pos += length
        else:
            value, pos = _varint(patch, pos)
            delta = (-1 if value & 1 else 1) * (value >> 1)
            if action == 2:  # SourceCopy
                src_rel += delta
                out += source[src_rel : src_rel + length]
                src_rel += length
            else:  # TargetCopy: may overlap what it writes, so byte by byte
                tgt_rel += delta
                for _ in range(length):
                    out.append(out[tgt_rel])
                    tgt_rel += 1
    if len(out) != target_size or _crc(bytes(out)) != tgt_crc:
        raise PatchError("The patched file doesn't match what the patch expects")
    return bytes(out)


def apply_ups(source: bytes, patch: bytes) -> bytes:
    src_crc, tgt_crc = _check_footer(patch)
    if _crc(source) != src_crc:
        raise PatchError("This patch is for a different file (source checksum mismatch)")
    source_size, pos = _varint(patch, 4)
    target_size, pos = _varint(patch, pos)
    out = bytearray(source[:target_size].ljust(target_size, b"\0"))
    offset = 0
    end = len(patch) - 12
    while pos < end:
        skip, pos = _varint(patch, pos)
        offset += skip
        while pos < end:
            x = patch[pos]
            pos += 1
            if x == 0:
                offset += 1
                break
            if offset < target_size:
                out[offset] ^= x
            offset += 1
    if _crc(bytes(out)) != tgt_crc:
        raise PatchError("The patched file doesn't match what the patch expects")
    return bytes(out)


async def apply_xdelta(source: Path, patch: Path, out: Path) -> None:
    exe = find_executable("xdelta3")
    if exe is None:
        raise PatchError("xdelta3 isn't installed")
    cmd = gentle(exe, "-d", "-f", "-s", str(source), str(patch), str(out))
    started = tool_started(cmd)
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    _, err = await proc.communicate()
    tool_finished(cmd, proc.returncode, started)
    if proc.returncode != 0:
        raise PatchError(f"xdelta3 failed: {err.decode(errors='replace').strip()[-200:]}")


def apply(fmt: str, source: bytes, patch: bytes) -> bytes:
    if fmt == "ips":
        return apply_ips(source, patch)
    if fmt == "bps":
        return apply_bps(source, patch)
    if fmt == "ups":
        return apply_ups(source, patch)
    raise PatchError(f"{fmt} patches are applied with apply_xdelta")
