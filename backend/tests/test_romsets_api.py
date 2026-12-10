import io
import zipfile

from conftest import run_queued_jobs
from samples import GBA_V1, PSX_CMP, h


async def _library(client, tmp_path) -> int:
    response = await client.post("/api/libraries", json={"name": "Retro", "path": str(tmp_path)})
    return response.json()["id"]


async def _upload(client, data: bytes, filename: str, library_id: int | None):
    form = {"library_id": str(library_id)} if library_id is not None else {}
    response = await client.post("/api/dats", files={"file": (filename, data)}, data=form)
    assert response.status_code == 202, response.text
    await run_queued_jobs()
    return (await client.get(f"/api/jobs/{response.json()['id']}")).json()


async def test_upload_creates_romset_with_counts(client, tmp_path):
    lib = await _library(client, tmp_path)
    job = await _upload(client, GBA_V1, "gba.dat", lib)
    assert job["status"] == "succeeded", job
    assert job["result"]["imported"][0]["added"] == 7

    romsets = (await client.get("/api/romsets")).json()
    assert len(romsets) == 1
    rs = romsets[0]
    assert rs["source"] == "No-Intro" and rs["dat_version"] == "20260101-000000"
    assert rs["path"] == f"{tmp_path.resolve()}/Nintendo - Game Boy Advance"
    # 5 real games; the BIOS and the undumped prototype don't count
    assert rs["counts"] == {
        "total": 5, "wanted": 5, "owned": 0, "missing": 5, "unwanted": 0, "removed": 0, "bios": 1,
    }  # fmt: skip


async def test_games_filters_search_and_wanted(client, tmp_path):
    lib = await _library(client, tmp_path)
    await _upload(client, GBA_V1, "gba.dat", lib)
    rs = (await client.get("/api/romsets")).json()[0]["id"]

    page = (await client.get(f"/api/romsets/{rs}/games?limit=2")).json()
    assert page["total"] == 7 and len(page["items"]) == 2
    assert page["items"][0]["name"] == "Alpha Quest (Europe)"
    assert page["items"][0]["size"] == 1024 and page["items"][0]["rom_count"] == 1

    soccer = (await client.get(f"/api/romsets/{rs}/games?q=gamma soccer")).json()
    assert [g["name"] for g in soccer["items"]] == [
        "Gamma Soccer 2026 (World)",
        "Gamma Soccer 2027 (World)",
    ]

    # Un-want every "soccer" game in one go, like un-checking all FIFA games.
    changed = await client.post(f"/api/romsets/{rs}/wanted", json={"wanted": False, "q": "soccer"})
    assert changed.json() == {"changed": 2}
    counts = (await client.get(f"/api/romsets/{rs}")).json()["counts"]
    assert counts["wanted"] == 3 and counts["unwanted"] == 2
    unwanted = (await client.get(f"/api/romsets/{rs}/games?filter=unwanted")).json()
    assert unwanted["total"] == 2
    missing = (await client.get(f"/api/romsets/{rs}/games?filter=missing")).json()
    assert missing["total"] == 3

    first = soccer["items"][0]["id"]
    again = await client.post(
        f"/api/romsets/{rs}/wanted", json={"wanted": True, "game_ids": [first]}
    )
    assert again.json() == {"changed": 1}

    bios = (await client.get(f"/api/romsets/{rs}/games?filter=bios")).json()
    assert [g["name"] for g in bios["items"]] == ["[BIOS] Game Boy Advance (World)"]


async def test_game_detail(client, tmp_path):
    lib = await _library(client, tmp_path)
    await _upload(client, GBA_V1, "gba.dat", lib)
    rs = (await client.get("/api/romsets")).json()[0]["id"]
    items = (await client.get(f"/api/romsets/{rs}/games")).json()["items"]
    europe = next(g for g in items if g["name"] == "Alpha Quest (Europe)")
    usa = next(g for g in items if g["name"] == "Alpha Quest (USA)")

    detail = (await client.get(f"/api/games/{europe['id']}")).json()
    assert detail["clone_of"] == "Alpha Quest (USA)" and detail["clone_of_id"] == usa["id"]
    assert detail["roms"][0]["sha1"] == h(2, 40)
    assert detail["system"]["name"] == "Nintendo - Game Boy Advance"

    patched = (await client.patch(f"/api/games/{europe['id']}", json={"wanted": False})).json()
    assert patched["wanted"] is False
    assert (await client.get("/api/games/999999")).status_code == 404


async def test_search_by_name_and_checksum(client, tmp_path):
    lib = await _library(client, tmp_path)
    await _upload(client, GBA_V1, "gba.dat", lib)
    await _upload(client, PSX_CMP, "psx.dat", lib)

    by_name = (await client.get("/api/search?q=racer")).json()
    assert by_name["matched_by"] == "name"
    assert [g["name"] for g in by_name["items"]] == ["Beta Racer (Japan)"]

    racing = (await client.get("/api/search?q=epsilon")).json()["items"][0]
    assert racing["romset_name"] == "Sony - PlayStation"

    by_crc = (await client.get(f"/api/search?q={h(12, 8).upper()}")).json()
    assert by_crc["matched_by"] == "checksum"
    assert [g["name"] for g in by_crc["items"]] == ["Epsilon Racing (USA)"]
    by_sha1 = (await client.get(f"/api/search?q={h(3, 40)}")).json()
    assert [g["name"] for g in by_sha1["items"]] == ["Beta Racer (Japan)"]


async def test_zip_pack_imports_each_dat_and_reports_errors(client, tmp_path):
    lib = await _library(client, tmp_path)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("No-Intro/Nintendo - Game Boy Advance (20260101).dat", GBA_V1)
        zf.writestr("Redump/Sony - PlayStation.dat", PSX_CMP)
        zf.writestr("broken.dat", b"not a dat")
        zf.writestr("readme.txt", b"ignored")
    job = await _upload(client, buf.getvalue(), "daily.zip", lib)
    assert job["status"] == "succeeded"
    assert len(job["result"]["imported"]) == 2
    assert [e["file"] for e in job["result"]["errors"]] == ["broken.dat"]
    assert len((await client.get("/api/romsets")).json()) == 2


async def test_failed_import_marks_job_failed(client, tmp_path):
    job = await _upload(client, GBA_V1, "gba.dat", None)  # new romset but no library
    assert job["status"] == "failed"
    assert "choose a library" in job["error"]


async def test_custom_romset_and_delete(client, tmp_path):
    lib = await _library(client, tmp_path)
    created = await client.post(
        "/api/romsets",
        json={
            "name": "GBA Hacks: Translations",
            "library_id": lib,
            "system_name": "Nintendo - Game Boy Advance",
        },
    )
    assert created.status_code == 201, created.text
    rs = created.json()
    assert rs["kind"] == "custom" and rs["source"] == "Custom"
    assert rs["folder_name"] == "GBA Hacks - Translations"

    systems = (await client.get("/api/systems")).json()
    assert [s["name"] for s in systems] == ["Nintendo - Game Boy Advance"]

    both = await client.post(
        "/api/romsets", json={"name": "x", "library_id": lib, "system_id": 1, "system_name": "y"}
    )
    assert both.status_code == 422

    assert (await client.delete(f"/api/romsets/{rs['id']}")).status_code == 204
    assert (await client.get("/api/romsets")).json() == []
