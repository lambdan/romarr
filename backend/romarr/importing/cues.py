"""Cue sheets whose only difference from the DAT's is the names of the files they list.

Redump checksums the cue too, and a cue names its bins: when a game is renamed in Redump
(`Pinball (USA, Europe)` became `Pinball (World)`), the bins still match but an older dump's
cue doesn't. Writing the DAT's bin names into it gives the DAT's cue byte for byte, which
the checksum then proves.
"""

import re
from pathlib import PurePosixPath

MAX_CUE_SIZE = 64 * 1024

_FILE = re.compile(rb'^([ \t]*FILE[ \t]+)"([^"\r\n]+)"', re.MULTILINE | re.IGNORECASE)


def referenced_files(text: bytes) -> list[str]:
    """The file names a cue lists, as written (in order, without duplicates)."""
    names = [m.group(2).decode("utf-8", "surrogateescape") for m in _FILE.finditer(text)]
    return list(dict.fromkeys(names))


def basename(ref: str) -> str:
    return PurePosixPath(ref.replace("\\", "/")).name


def rename_files(text: bytes, names: dict[str, str]) -> bytes:
    def sub(m: re.Match[bytes]) -> bytes:
        old = m.group(2).decode("utf-8", "surrogateescape")
        new = names.get(old, old)
        return m.group(1) + b'"' + new.encode("utf-8", "surrogateescape") + b'"'

    return _FILE.sub(sub, text)


def variants(text: bytes) -> list[bytes]:
    """The text as it is, and with CRLF line endings (Redump's), in case only that changed."""
    crlf = re.sub(rb"\r?\n", b"\r\n", text)
    return [text] if crlf == text else [text, crlf]
