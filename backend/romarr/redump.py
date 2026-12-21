"""Cue sheets from redump.info: one zip per system at a fixed URL (`/cues/<code>`), listed
on the downloads page. Only fetched when the user asks (a romset's "Get cue sheets")."""

import re
import urllib.request
import zipfile
from email.message import Message
from html import unescape
from pathlib import Path

BASE = "https://redump.info"
TIMEOUT = 60
MAX_SHEET = 64 * 1024


def _open(url: str) -> object:
    req = urllib.request.Request(url, headers={"User-Agent": "romArr"})
    return urllib.request.urlopen(req, timeout=TIMEOUT)  # noqa: S310 - fixed host


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", unescape(name).lower())


def cue_codes(html: str) -> dict[str, str]:
    """System name (normalized) -> code, from the downloads page."""
    codes = {}
    for row in re.findall(r"<tr>(.*?)</tr>", html, re.S):
        name = re.search(r"<td>([^<]+)</td>", row)
        code = re.search(r'href="/cues/([^"/]+)"', row)
        if name and code:
            codes[_key(name.group(1))] = code.group(1)
    return codes


def find_code(romset_name: str) -> str | None:
    with _open(f"{BASE}/downloads") as res:  # type: ignore[attr-defined]
        html = res.read().decode("utf-8", "replace")
    return cue_codes(html).get(_key(romset_name))


def download_pack(code: str, romset_name: str, dest: Path) -> None:
    """Download a system's cue pack to `dest`. The zip is named after the DAT
    (`Sony - PlayStation - Cuesheets (…).zip`), which proves it's the right system."""
    with _open(f"{BASE}/cues/{code}") as res:  # type: ignore[attr-defined]
        msg = Message()
        msg["content-disposition"] = res.headers.get("Content-Disposition", "")
        filename = msg.get_filename() or ""
        if not filename.lower().startswith(f"{romset_name} - Cuesheets".lower()):
            raise ValueError(f"redump.info sent {filename or 'a file'} for {romset_name}")
        with dest.open("wb") as fh:
            while chunk := res.read(1024 * 1024):
                fh.write(chunk)


def read_sheets(pack: Path) -> list[tuple[str, bytes]]:
    """The cue/gdi files in a pack: (file name, contents)."""
    out = []
    with zipfile.ZipFile(pack) as zf:
        for info in zf.infolist():
            name = info.filename.replace("\\", "/").rsplit("/", 1)[-1]
            if name.lower().endswith((".cue", ".gdi")) and info.file_size <= MAX_SHEET:
                out.append((name, zf.read(info)))
    return out
