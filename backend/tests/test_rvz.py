import hashlib
import os
import struct
import zipfile

import pytest
from romfactory import make_dat
from test_exports import export_folder
from test_import import add_dat, games, upload

from romarr.files import rvz
from romarr.importing.formats import resolve_format
from romarr.models import Rom

GC = "Nintendo - GameCube"
needs_dolphin = pytest.mark.skipif(not rvz.available(), reason="needs dolphin-tool")


def gc_disc(seed: str, size: int = 2 * 1024 * 1024) -> bytes:
    """A made-up GameCube disc: random data with a GameCube header."""
    data = bytearray(os.urandom(size))
    data[0:6] = seed.encode()[:6].ljust(6, b"0")
    data[0x1C:0x20] = struct.pack(">I", 0xC2339F3D)  # GameCube magic
    data[0x20:0x40] = b"Made Up".ljust(32, b"\0")
    return bytes(data)


def test_auto_format_for_gamecube_and_wii(monkeypatch):
    iso = [Rom(name="Game (USA).iso", size=1)]
    monkeypatch.setattr(rvz, "available", lambda: True)
    assert resolve_format("auto", GC, iso) == "rvz"
    assert resolve_format("auto", "Nintendo - Wii", iso) == "rvz"
    assert resolve_format("auto", "Nintendo - Wii U", iso) == "raw"
    assert (
        resolve_format("rvz", GC, [Rom(name="a.bin", size=1), Rom(name="b.bin", size=1)]) == "raw"
    )
    monkeypatch.setattr(rvz, "available", lambda: False)
    assert resolve_format("auto", GC, iso) == "raw"


@needs_dolphin
async def test_gamecube_disc_to_rvz_and_back(client, tmp_path):
    root = tmp_path / "roms"
    root.mkdir()
    await client.post("/api/libraries", json={"name": "Discs", "path": str(root)})
    disc = gc_disc("GTST01")
    await add_dat(client, make_dat(GC, {"Test Disc (USA)": [("Test Disc (USA).iso", disc)]}))
    job = await upload(client, ("Test Disc (USA).iso", disc))
    assert job["result"]["imported"] == 1, job
    stored = root / GC / "Test Disc (USA).rvz"
    assert stored.exists()
    assert await rvz.sha1(stored) == hashlib.sha1(disc).hexdigest()

    # Uncompressed export converts it back to the original .iso.
    await export_folder(client, tmp_path / "out", {"romset_id": 1}, format="raw")
    assert (tmp_path / "out" / "Test Disc (USA).iso").read_bytes() == disc

    # An RVZ is recognised by the disc inside it, also from inside an archive.
    rvz_bytes = stored.read_bytes()
    g = (await games(client))["Test Disc (USA)"]
    await client.delete(f"/api/games/{g['id']}/files")
    packed = tmp_path / "packed.zip"
    with zipfile.ZipFile(packed, "w") as z:
        z.writestr("whatever.rvz", rvz_bytes)
    job = await upload(client, ("packed.zip", packed.read_bytes()))
    assert job["result"]["imported"] == 1, job
    assert stored.read_bytes() == rvz_bytes  # kept as it was, not converted again
