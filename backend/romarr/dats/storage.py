"""Where uploaded DATs wait to be imported, and where imported DATs are kept."""

import gzip
import hashlib
import uuid
from pathlib import Path

from romarr.config import get_config
from romarr.naming import sanitize_filename


def uploads_dir() -> Path:
    path = get_config().config_dir / "uploads"
    path.mkdir(parents=True, exist_ok=True)
    return path


def new_upload_path(filename: str) -> Path:
    return uploads_dir() / f"{uuid.uuid4().hex}-{sanitize_filename(filename)[:100]}"


def store_dat(data: bytes) -> str:
    """Keep a gzip copy of an imported DAT under /config/dats, named by its checksum."""
    digest = hashlib.sha256(data).hexdigest()
    folder = get_config().config_dir / "dats"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{digest}.dat.gz"
    if not path.exists():
        tmp = path.with_suffix(".tmp")
        with gzip.open(tmp, "wb") as fh:
            fh.write(data)
        tmp.replace(path)
    return str(path)
