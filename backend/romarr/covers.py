"""Cover art from libretro-thumbnails.

Its images are named after No-Intro/Redump game names, one GitHub repository per system (the
system names match the DAT names), so a lookup is exact and needs no API key:
  https://raw.githubusercontent.com/libretro-thumbnails/<System_with_underscores>/master/
  Named_Boxarts/<Game>.png
Some files are git symlinks (a clone or disc pointing at another image): those are followed.
Off by default (romArr is offline). Images are fetched on demand and cached in
/config/covers; misses are remembered for a while. A local copy of the libretro-thumbnails
repositories (eg a mounted folder) is used first, with no internet needed.
"""

import asyncio
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from romarr.config import get_config

log = logging.getLogger(__name__)

BASE_URL = "https://raw.githubusercontent.com/libretro-thumbnails"
MAX_LINKS = 3
KINDS = {"boxart": "Named_Boxarts", "title": "Named_Titles", "snap": "Named_Snaps"}
MISS_RETRY_SECONDS = 30 * 86400
TIMEOUT = 15
_UNSAFE = re.compile(r'[&*/:`<>?\\|"]')  # libretro replaces these with "_"


def thumbnail_name(game_name: str) -> str:
    return _UNSAFE.sub("_", game_name)


def cache_dir() -> Path:
    return get_config().config_dir / "covers"


def _cache_path(system: str, kind: str, game_name: str) -> Path:
    return cache_dir() / thumbnail_name(system) / KINDS[kind] / f"{thumbnail_name(game_name)}.png"


def _miss_path(path: Path) -> Path:
    return path.with_suffix(".missing")


def _local(folder: Path, system: str, kind: str, game_name: str) -> Path | None:
    """A file in a local libretro-thumbnails copy: <folder>/<System>/Named_Boxarts/<Game>.png"""
    path = folder / system / KINDS[kind] / f"{thumbnail_name(game_name)}.png"
    return path if path.is_file() else None


def _get(url: str) -> bytes | None:
    req = urllib.request.Request(url, headers={"User-Agent": "romArr"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as res:  # noqa: S310 - fixed host
            return res.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise


def _download(url: str, dest: Path) -> bool:
    for _ in range(MAX_LINKS + 1):
        data = _get(url)
        if data is None:
            return False
        if data.startswith(b"\x89PNG"):
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_suffix(".tmp")
            tmp.write_bytes(data)
            tmp.replace(dest)
            return True
        target = data.decode("utf-8", "replace").strip()
        if len(data) > 512 or not target.endswith(".png") or "/" in target:
            return False
        url = url.rsplit("/", 1)[0] + "/" + urllib.parse.quote(target)  # a git symlink
    return False


def image_url(system: str, kind: str, game_name: str) -> str:
    repo = system.replace(" ", "_")
    name = urllib.parse.quote(f"{thumbnail_name(game_name)}.png")
    return f"{BASE_URL}/{urllib.parse.quote(repo)}/master/{KINDS[kind]}/{name}"


def _find(
    system: str, kind: str, names: list[str], local_folder: Path | None, online: bool
) -> Path | None:
    for name in names:
        if local_folder is not None and (hit := _local(local_folder, system, kind, name)):
            return hit
        cached = _cache_path(system, kind, name)
        if cached.is_file():
            return cached
    if not online:
        return None
    for name in names:
        cached = _cache_path(system, kind, name)
        miss = _miss_path(cached)
        if miss.exists() and time.time() - miss.stat().st_mtime < MISS_RETRY_SECONDS:
            continue
        url = image_url(system, kind, name)
        try:
            if _download(url, cached):
                miss.unlink(missing_ok=True)
                return cached
        except (OSError, urllib.error.URLError) as exc:
            log.info("Could not fetch %s: %s", url, exc)
            return None  # offline or failing: don't remember as a miss
        miss.parent.mkdir(parents=True, exist_ok=True)
        miss.touch()
    return None


async def find_cover(
    system: str,
    kind: str,
    names: list[str],
    local_folder: Path | None = None,
    online: bool = False,
) -> Path | None:
    """The image for the first of `names` that has one (eg the game, then its parent)."""
    return await asyncio.to_thread(_find, system, kind, names, local_folder, online)
