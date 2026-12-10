import shutil

import pytest
from conftest import run_queued_jobs
from patchfactory import make_bps, make_ips, make_ups
from romfactory import blob, make_dat
from test_import import GBA, add_dat, games, upload

from romarr.patching import PatchError, apply, inspect

BASE = blob("patch-base", 4096)
HACK = BASE[:1000] + b"TRANSLATED" + BASE[1010:] + b"extra data"


@pytest.mark.parametrize("make", [make_bps, make_ups])
def test_bps_and_ups_round_trip_and_check_sources(make):
    patch = make(BASE, HACK)
    info = inspect(patch)
    assert info.source_size == len(BASE) and info.target_crc32
    assert apply(info.format, BASE, patch) == HACK
    with pytest.raises(PatchError, match="different file"):
        apply(info.format, blob("other", 4096), patch)
    damaged = patch[:20] + bytes([patch[20] ^ 1]) + patch[21:]
    with pytest.raises(PatchError, match="damaged"):
        inspect(damaged)


def test_ips_records_rle_and_growth():
    patch = make_ips({0: b"AB", 5000: b"Z"}, rle=(10, 4, 0x55))
    out = apply("ips", BASE, patch)
    assert out[:2] == b"AB" and out[10:14] == b"UUUU" and out[5000:5001] == b"Z"
    assert len(out) == 5001
    with pytest.raises(PatchError):
        inspect(b"not a patch")


async def custom_romset(client, name="GBA Hacks") -> int:
    systems = (await client.get("/api/systems")).json()
    gba = next(s for s in systems if s["name"] == GBA)
    r = await client.post(
        "/api/romsets", json={"name": name, "library_id": 1, "system_id": gba["id"]}
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def apply_patch(client, patch_id, **body) -> dict:
    r = await client.post(f"/api/patches/{patch_id}/apply", json=body)
    assert r.status_code == 202, r.text
    await run_queued_jobs()
    return (await client.get(f"/api/jobs/{r.json()['id']}")).json()


async def test_patch_flow(client, lib):
    await add_dat(client, make_dat(GBA, {"Mother 3 (Japan)": [("Mother 3 (Japan).gba", BASE)]}))
    hacks = await custom_romset(client)
    r = await client.post(
        "/api/patches", files={"file": ("Mother 3 Fan Translation v1.3.bps", make_bps(BASE, HACK))}
    )
    assert r.status_code == 201, r.text
    patch = r.json()
    assert patch["format"] == "bps"
    assert [g["name"] for g in patch["suggested"]] == ["Mother 3 (Japan)"]  # by source CRC
    base_id = patch["suggested"][0]["id"]

    r = await client.post(
        f"/api/patches/{patch['id']}/apply", json={"base_game_id": base_id, "romset_id": hacks}
    )
    assert r.status_code == 400 and "import it first" in r.json()["detail"]
    await upload(client, ("m3.gba", BASE))
    r = await client.post(
        f"/api/patches/{patch['id']}/apply", json={"base_game_id": base_id, "romset_id": 1}
    )
    assert r.status_code == 400  # not a custom romset

    job = await apply_patch(client, patch["id"], base_game_id=base_id, romset_id=hacks)
    assert job["status"] == "succeeded", job
    name = "Mother 3 (Japan) [Mother 3 Fan Translation v1.3]"
    assert (await games(client, hacks))[name]["owned"]
    patch = (await client.get("/api/patches")).json()[0]
    assert patch["base_game"]["id"] == base_id and patch["result_game"]["name"] == name
    stored = (lib / "GBA Hacks").iterdir()
    assert [p.name for p in stored] == [f"{name}.zip"]

    # Uploading the same patch again gives the same entry.
    again = await client.post("/api/patches", files={"file": ("copy.bps", make_bps(BASE, HACK))})
    assert again.json()["id"] == patch["id"]


async def test_bps_for_headerless_nes_rom_keeps_the_header(client, lib):
    body = blob("nes-patch", 16384)
    headered = b"NES\x1a" + b"\1" * 12 + body
    await add_dat(client, make_dat("Nintendo - NES", {"Gamma (USA)": [("Gamma (USA).nes", body)]}))
    await upload(client, ("g.nes", headered))
    systems = (await client.get("/api/systems")).json()
    nes = next(s for s in systems if s["name"] == "Nintendo - NES")
    hacks = (
        await client.post(
            "/api/romsets", json={"name": "NES Hacks", "library_id": 1, "system_id": nes["id"]}
        )
    ).json()["id"]
    hacked = body[:100] + b"HACK" + body[104:]
    patch = (
        await client.post("/api/patches", files={"file": ("hack.bps", make_bps(body, hacked))})
    ).json()
    job = await apply_patch(
        client,
        patch["id"],
        base_game_id=patch["suggested"][0]["id"],
        romset_id=hacks,
        name="Gamma Hack",
    )
    assert job["status"] == "succeeded", job
    import zipfile

    with zipfile.ZipFile(lib / "NES Hacks" / "Gamma Hack.zip") as zf:
        assert zf.read("Gamma Hack.nes") == headered[:16] + hacked


@pytest.mark.skipif(not shutil.which("xdelta3"), reason="needs xdelta3")
async def test_xdelta_patch(client, lib, tmp_path):
    import subprocess

    await add_dat(client, make_dat(GBA, {"Base (USA)": [("Base (USA).gba", BASE)]}))
    await upload(client, ("b.gba", BASE))
    hacks = await custom_romset(client)
    (tmp_path / "src").write_bytes(BASE)
    (tmp_path / "dst").write_bytes(HACK)
    subprocess.run(  # noqa: ASYNC221
        ["xdelta3", "-e", "-s", tmp_path / "src", tmp_path / "dst", tmp_path / "p.xdelta"],
        check=True,
    )
    patch = (
        await client.post(
            "/api/patches", files={"file": ("p.xdelta", (tmp_path / "p.xdelta").read_bytes())}
        )
    ).json()
    assert patch["format"] == "xdelta" and patch["suggested"] == []
    base_id = next(iter((await games(client)).values()))["id"]
    job = await apply_patch(
        client, patch["id"], base_game_id=base_id, romset_id=hacks, name="Base Hack"
    )
    assert job["status"] == "succeeded", job
    assert (await games(client, hacks))["Base Hack"]["owned"]
