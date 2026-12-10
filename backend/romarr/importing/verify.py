"""Checking a written container before it replaces anything."""

import hashlib
import zipfile
from pathlib import Path

CHUNK = 1024 * 1024


class VerifyError(Exception):
    pass


def verify_zip(path: Path, expected_sha1: dict[str, str]) -> None:
    """Decompress every member and compare with the SHA-1 of the file that went in."""
    with zipfile.ZipFile(path) as zf:
        names = {i.filename: i for i in zf.infolist()}
        if set(names) != set(expected_sha1):
            raise VerifyError(f"{path.name} does not hold the expected files")
        for name, sha1 in expected_sha1.items():
            h = hashlib.sha1(usedforsecurity=False)
            with zf.open(names[name]) as fh:  # also checks the CRC32
                while chunk := fh.read(CHUNK):
                    h.update(chunk)
            if h.hexdigest() != sha1:
                raise VerifyError(f"{name} in {path.name} does not match after compressing")
