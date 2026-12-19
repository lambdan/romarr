import asyncio
import io
import os
import shutil
import time
import zipfile
from pathlib import Path

import pytest
from conftest import run_queued_jobs
from romfactory import blob, cd_image, cue_for, make_dat
from test_import import ALPHA, GBA, add_dat, games, upload

from romarr.api.exports import ExportRequest, encode_spec
from romarr.exports.plan import ExportOptions, ExportSource
from romarr.files import chd
from romarr.importing.pipeline import work_root
from romarr.jobs.downloads import prepared_dir

ROMS = {
    "Alpha (USA)": blob("a-usa"),
    "Alpha (Europe)": blob("a-eur"),
    "Alpha (USA) (Rev 1)": blob("a-usa-r1"),
    "Beta Quest (Japan)": blob("b-jp"),
    "Zeta (USA) (Beta)": blob("z-beta"),
}


@pytest.fixture
async def lib(client, tmp_path) -> Path:
    root = tmp_path / "roms"
    root.mkdir()
    await client.post("/api/libraries", json={"name": "Retro", "path": str(root)})
    await add_dat(client, make_dat(GBA, {n: [(f"{n}.gba", d)] for n, d in ROMS.items()}))
    await upload(client, *[(f"{n}.gba", d) for n, d in ROMS.items()])
    return root


async def preview(client, source, **options):
    r = await client.post("/api/exports/preview", json={"source": source, "options": options})
    assert r.status_code == 200, r.text
    return r.json()


async def export_folder(client, dest, source, **options) -> dict:
    r = await client.post(
        "/api/exports/folder", json={"source": source, "options": options, "destination": str(dest)}
    )
    assert r.status_code == 202, r.text
    await run_queued_jobs()
    job = (await client.get(f"/api/jobs/{r.json()['id']}")).json()
    assert job["status"] == "succeeded", job
    return job["result"]


async def test_collections_manual_and_rules(client, lib):
    ids = {g["name"]: g["id"] for g in (await games(client)).values()}
    manual = (await client.post("/api/collections", json={"name": "Favourites"})).json()
    r = await client.post(
        f"/api/collections/{manual['id']}/games", json={"game_ids": [ids["Beta Quest (Japan)"]]}
    )
    assert r.json()["games"] == 1 and r.json()["owned"] == 1
    assert (await client.post("/api/collections", json={"name": "favourites"})).status_code == 409

    rules = await client.post(
        "/api/collections",
        json={"name": "Best of", "kind": "rules", "rules": {"romset_ids": [1], "one_g1r": True}},
    )
    best = rules.json()
    page = (await client.get(f"/api/collections/{best['id']}/games")).json()
    assert [g["name"] for g in page["items"]] == ["Alpha (USA) (Rev 1)", "Beta Quest (Japan)"]

    await client.patch(f"/api/collections/{best['id']}", json={"rules": {"query": "alpha"}})
    page = (await client.get(f"/api/collections/{best['id']}/games")).json()
    assert page["total"] == 3
    assert (
        await client.post(f"/api/collections/{best['id']}/games", json={"game_ids": [1]})
    ).status_code == 400


async def test_preview_naming_and_layouts(client, lib):
    p = await preview(client, {"romset_id": 1})
    assert p["games"] == 5 and p["sizes_known"]
    assert [e["path"] for e in p["entries"]][:2] == [
        "Alpha (Europe).zip",
        "Alpha (USA).zip",
    ]

    p = await preview(client, {"romset_id": 1}, one_g1r=True, naming="goodset", format="raw")
    assert [e["path"] for e in p["entries"]] == [
        "Alpha (U) (V1.1) [!].gba",
        "Beta Quest (J) [!].gba",
    ]

    p = await preview(client, {"romset_id": 1}, layout="alpha")
    assert {e["path"].split("/")[0] for e in p["entries"]} == {"A", "B", "Z"}

    p = await preview(client, {"romset_id": 1}, layout="chunks", max_per_folder=10)
    assert all(e["path"].startswith("1 Alp-Zet/") for e in p["entries"])

    p = await preview(client, {"romset_id": 1}, preset="pocket")
    assert p["entries"][0]["path"] == "Assets/gba/common/Alpha (Europe).gba"


async def test_browser_download_is_a_valid_zip(client, lib):
    spec = encode_spec(
        ExportRequest(
            source=ExportSource(romset_id=1), options=ExportOptions(format="raw", one_g1r=True)
        )
    )
    r = await client.get(f"/api/exports/download?spec={spec}")
    assert r.status_code == 200
    assert int(r.headers["content-length"]) == len(r.content)
    assert "Nintendo - Game Boy Advance.zip" in r.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        assert zf.testzip() is None
        assert zf.namelist() == ["Alpha (USA) (Rev 1).gba", "Beta Quest (Japan).gba"]
        assert zf.read("Beta Quest (Japan).gba") == ROMS["Beta Quest (Japan)"]


async def test_folder_export_hardlinks_and_skips_unchanged(client, lib, tmp_path):
    dest = tmp_path / "export" / "gba"
    result = await export_folder(client, dest, {"romset_id": 1})
    assert result["linked"] == 5
    stored = lib / GBA / "Beta Quest (Japan).zip"
    assert (dest / "Beta Quest (Japan).zip").stat().st_ino == stored.stat().st_ino

    again = await export_folder(client, dest, {"romset_id": 1})
    assert again["skipped"] == 5 and again["written"] == 0

    raw = await export_folder(client, tmp_path / "raw", {"romset_id": 1}, format="raw")
    assert raw["written"] == 5
    assert (tmp_path / "raw" / "Alpha (USA).gba").read_bytes() == ROMS["Alpha (USA)"]


async def test_folder_export_skips_a_damaged_file(client, lib, tmp_path):
    stored = lib / GBA / "Beta Quest (Japan).zip"
    data = bytearray(stored.read_bytes())
    start = 30 + len("Beta Quest (Japan).gba")  # compressed data follows the local header
    data[start : start + 16] = b"\xff" * 16
    stored.write_bytes(bytes(data))

    result = await export_folder(client, tmp_path / "raw", {"romset_id": 1}, format="raw")
    assert result["written"] == 4
    assert [f.split(":")[0] for f in result["failed"]] == ["Beta Quest (Japan).gba"]


async def test_folder_export_rejects_romset_folders(client, lib):
    r = await client.post(
        "/api/exports/folder",
        json={"source": {"romset_id": 1}, "destination": str(lib / GBA / "x")},
    )
    assert r.status_code == 400


@pytest.mark.skipif(not shutil.which("7z") and not shutil.which("7zz"), reason="needs 7-Zip")
async def test_7z_export(client, lib, tmp_path):
    await export_folder(client, tmp_path / "7z", {"romset_id": 1}, format="7z", one_g1r=True)
    from romarr.files.archives import extract

    out = extract(tmp_path / "7z" / "Beta Quest (Japan).7z", tmp_path / "x")
    assert [p.read_bytes() for p in out] == [ROMS["Beta Quest (Japan)"]]


async def test_multi_disc_playlist(client, tmp_path):
    root = tmp_path / "roms"
    root.mkdir()
    await client.post("/api/libraries", json={"name": "Retro", "path": str(root)})
    discs = {}
    for n in (1, 2):
        name = f"Epic (USA) (Disc {n})"
        discs[name] = [
            (f"{name}.cue", cue_for(f"{name}.bin")),
            (f"{name}.bin", cd_image(f"d{n}", 10)),
        ]
    await add_dat(client, make_dat("Sony - PlayStation", discs))
    await client.patch("/api/romsets/1", json={"storage_format": "raw"})
    await upload(client, *[(n, d) for files in discs.values() for n, d in files])
    p = await preview(client, {"romset_id": 1}, format="raw")
    paths = [e["path"] for e in p["entries"]]
    assert "Epic (USA) (Disc 1)/Epic (USA) (Disc 1).cue" in paths
    assert "Epic (USA).m3u" in paths
    await export_folder(client, tmp_path / "out", {"romset_id": 1}, format="raw")
    assert (tmp_path / "out" / "Epic (USA).m3u").read_text().splitlines() == [
        "Epic (USA) (Disc 1)/Epic (USA) (Disc 1).cue",
        "Epic (USA) (Disc 2)/Epic (USA) (Disc 2).cue",
    ]


async def test_retroarch_preset_with_libretro_system_dat(client, lib, tmp_path):
    bios = blob("gba-bios", 16384)
    await add_dat(client, make_dat("System", {GBA: [("gba_bios.bin", bios)]}))
    await upload(client, ("bios.bin", bios))
    p = await preview(client, {"romset_id": 1}, preset="retroarch", include_bios=True, one_g1r=True)
    paths = [e["path"] for e in p["entries"]]
    assert f"roms/{GBA}/Beta Quest (Japan).zip" in paths
    assert "system/gba_bios.bin" in paths
    await export_folder(
        client, tmp_path / "ra", {"romset_id": 1}, preset="retroarch", include_bios=True
    )
    assert (tmp_path / "ra" / "system" / "gba_bios.bin").read_bytes() == bios


@pytest.mark.skipif(not chd.available(), reason="needs chdman")
async def test_chd_exports_back_to_original_bin_cue(client, tmp_path):
    root = tmp_path / "roms"
    root.mkdir()
    await client.post("/api/libraries", json={"name": "Retro", "path": str(root)})
    cue, image = cue_for("Disc (USA).bin"), cd_image("chd-export")
    await add_dat(
        client,
        make_dat(
            "Sony - PlayStation",
            {"Disc (USA)": [("Disc (USA).cue", cue), ("Disc (USA).bin", image)]},
        ),
    )
    await upload(client, ("Disc (USA).cue", cue), ("Disc (USA).bin", image))
    assert (root / "Sony - PlayStation" / "Disc (USA).chd").exists()
    await export_folder(client, tmp_path / "out", {"romset_id": 1}, format="raw")
    out = tmp_path / "out" / "Disc (USA)"
    assert (out / "Disc (USA).cue").read_bytes() == cue
    assert (out / "Disc (USA).bin").read_bytes() == image


async def test_single_game_download(client, lib):
    await add_dat(client, make_dat(GBA, {
        "Alpha (USA)": [("Alpha (USA).gba", ALPHA)],
        "Twin (USA)": [("Twin (USA).bin", b"one" * 100), ("Twin (USA).cue", b"cue")],
    }))  # fmt: skip
    await upload(client, ("a.gba", ALPHA), ("t.bin", b"one" * 100), ("t.cue", b"cue"))
    ids = {g["name"]: g["id"] for g in (await client.get("/api/romsets/1/games")).json()["items"]}

    r = await client.get(f"/api/games/{ids['Alpha (USA)']}/download")
    assert r.status_code == 200
    assert r.content == ALPHA  # unpacked from the stored TorrentZip
    assert 'filename="Alpha (USA).gba"' in r.headers["content-disposition"]

    r = await client.get(f"/api/games/{ids['Twin (USA)']}/download")
    assert r.headers["content-type"] == "application/zip"
    names = sorted(zipfile.ZipFile(io.BytesIO(r.content)).namelist())
    assert names == ["Twin (USA).bin", "Twin (USA).cue"]


@pytest.mark.skipif(not chd.available(), reason="needs chdman")
async def test_single_game_download_unpacks_discs(client, tmp_path):
    root = tmp_path / "roms"
    root.mkdir()
    await client.post("/api/libraries", json={"name": "Retro", "path": str(root)})
    iso = blob("dvd", 2048 * 64)
    cue, image = cue_for("Disc (USA).bin"), cd_image("cd-download")
    await add_dat(client, make_dat("Sony - PlayStation 2", {"Dvd (USA)": [("Dvd (USA).iso", iso)]}))
    await add_dat(
        client,
        make_dat(
            "Sony - PlayStation",
            {"Disc (USA)": [("Disc (USA).cue", cue), ("Disc (USA).bin", image)]},
        ),
    )
    await upload(client, ("d.iso", iso), ("Disc (USA).cue", cue), ("Disc (USA).bin", image))
    assert (root / "Sony - PlayStation 2" / "Dvd (USA).chd").exists()
    dvd = (await client.get("/api/romsets/1/games")).json()["items"][0]["id"]
    disc = (await client.get("/api/romsets/2/games")).json()["items"][0]["id"]

    r = await client.get(f"/api/games/{dvd}/download")
    assert 'filename="Dvd (USA).chd"' in r.headers["content-disposition"]  # as stored

    r = await client.get(f"/api/games/{dvd}/download?uncompressed=1")
    assert r.status_code == 200
    assert 'filename="Dvd (USA).iso"' in r.headers["content-disposition"]
    assert r.content == iso

    r = await client.get(f"/api/games/{disc}/download?uncompressed=1")
    files = zipfile.ZipFile(io.BytesIO(r.content))
    assert sorted(files.namelist()) == ["Disc (USA).bin", "Disc (USA).cue"]
    assert files.read("Disc (USA).cue") == cue and files.read("Disc (USA).bin") == image
    tmp = work_root()
    assert not tmp.exists() or not any(p.name.startswith("download-") for p in tmp.iterdir())


@pytest.mark.skipif(not chd.available(), reason="needs chdman")
async def test_prepared_download_of_a_disc(client, tmp_path):
    root = tmp_path / "roms"
    root.mkdir()
    await client.post("/api/libraries", json={"name": "Retro", "path": str(root)})
    iso = blob("dvd-prepared", 2048 * 64)
    await add_dat(client, make_dat("Sony - PlayStation 2", {"Dvd (USA)": [("Dvd (USA).iso", iso)]}))
    await upload(client, ("d.iso", iso))
    game = (await client.get("/api/romsets/1/games")).json()["items"][0]["id"]

    r = await client.post(f"/api/games/{game}/prepare-download")
    assert r.status_code == 202, r.text
    job_id = r.json()["id"]
    await run_queued_jobs()
    job = (await client.get(f"/api/jobs/{job_id}")).json()
    assert job["status"] == "succeeded", job
    assert job["result"]["files"] == ["Dvd (USA).iso"] and job["result"]["size"] == len(iso)

    r = await client.get(f"/api/games/{game}/prepared/{job_id}")
    assert r.status_code == 200 and r.content == iso
    assert 'filename="Dvd (USA).iso"' in r.headers["content-disposition"]
    assert (await client.get(f"/api/games/{game + 1}/prepared/{job_id}")).status_code == 404

    # Removed an hour after it was ready; then the link says so.
    folder = prepared_dir(job_id)
    old = time.time() - 2 * 3600
    os.utime(folder, (old, old))
    r = await client.post("/api/jobs", json={"kind": "download.cleanup"})
    await run_queued_jobs()
    assert not folder.exists()
    assert (await client.get(f"/api/games/{game}/prepared/{job_id}")).status_code == 410


async def test_chdman_progress_is_followed():
    seen = []

    async def hook(fraction):
        seen.append(fraction)

    proc = await asyncio.create_subprocess_exec(
        "printf", "Extracting, 12.5%% complete...\\rExtracting, 50.0%% complete...\\rdone\\n",
        stdout=asyncio.subprocess.PIPE,
    )  # fmt: skip
    output = await chd._follow(proc, hook)
    assert seen == [0.5] and output.endswith(b"done\n")
