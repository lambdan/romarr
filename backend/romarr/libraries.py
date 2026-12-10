"""Checks for library folders: does it exist, can we write to it, do hardlinks work."""

import os
import shutil
import uuid
from pathlib import Path
from typing import Any

TMP_DIR_NAME = ".romarr-tmp"


def check_library_path(path: Path) -> dict[str, Any]:
    exists = path.is_dir()
    writable = exists and os.access(path, os.W_OK)
    result: dict[str, Any] = {
        "exists": exists,
        "writable": writable,
        "hardlinks": None,
        "free_bytes": None,
        "total_bytes": None,
    }
    if not exists:
        return result
    usage = shutil.disk_usage(path)
    result["free_bytes"] = usage.free
    result["total_bytes"] = usage.total
    if writable:
        result["hardlinks"] = _hardlinks_work(path)
    return result


def _hardlinks_work(path: Path) -> bool:
    """Try to make a hardlink inside the library. Some filesystems (SMB, mergerfs) refuse."""
    tmp = path / TMP_DIR_NAME
    created_tmp = not tmp.exists()
    source = tmp / f"hardlink-test-{uuid.uuid4().hex}"
    link = source.with_name(source.name + "-link")
    try:
        tmp.mkdir(exist_ok=True)
        source.write_bytes(b"romarr")
        os.link(source, link)
        a, b = source.stat(), link.stat()
        return a.st_ino == b.st_ino and a.st_nlink == 2
    except OSError:
        return False
    finally:
        for p in (link, source):
            try:
                p.unlink()
            except FileNotFoundError:
                pass
        if created_tmp:
            try:
                tmp.rmdir()
            except OSError:
                pass
