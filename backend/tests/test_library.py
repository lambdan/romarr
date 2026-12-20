import shutil
import zipfile
from pathlib import Path

import pytest
from conftest import run_queued_jobs
from romfactory import blob, cd_image, cue_for, make_dat
from test_import import GBA, add_dat, games, upload

from romarr.files import chd

ALPHA = blob("lib-alpha")
BETA = blob("lib-beta", 8192)


async def run(client, method: str, url: str, **kw) -> dict:
    r = await client.request(method, url, **kw)
    assert r.status_code in (201, 202), r.text
    await run_queued_jobs()
    job = (await client.get(f"/api/jobs/{r.json()['id']}")).json()
    assert job["status"] == "succeeded", job
    return job


def recycled(root: Path) -> list[str]:
    return sorted(p.name for p in (root / ".romarr-recycle").rglob("*") if p.is_file())


async def test_rename_after_dat_update(client, lib):
    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    await client.patch("/api/romsets/1", json={"storage_format": "raw"})
    await add_dat(
        client, make_dat("Other - Zipped", {"Beta (Japan)": [("Beta (Japan).gba", BETA)]})
    )
    await upload(client, ("a.gba", ALPHA), ("b.gba", BETA))
    old = lib / GBA / "Alpha (USA).gba"
    inode = old.stat().st_ino
    assert (await client.get("/api/romsets/1/renames")).json()["total"] == 0

    # Both DATs rename their game (and its file).
    await add_dat(
        client, make_dat(GBA, {"Alpha (USA) (En)": [("Alpha (USA) (En).gba", ALPHA)]}, "2")
    )
    await add_dat(
        client,
        make_dat(
            "Other - Zipped", {"Beta (Japan) (Rev 1)": [("Beta (Japan) (Rev 1).gba", BETA)]}, "2"
        ),
    )
    plan = (await client.get("/api/romsets/1/renames")).json()
    assert plan["items"] == [
        {
            "game_id": 1,
            "game": "Alpha (USA) (En)",
            "moves": [{"from": f"{GBA}/Alpha (USA).gba", "to": f"{GBA}/Alpha (USA) (En).gba"}],
            "rebuild": False,
        }
    ]
    await run(client, "POST", "/api/romsets/1/renames", json={})
    new = lib / GBA / "Alpha (USA) (En).gba"
    assert not old.exists() and new.stat().st_ino == inode  # renamed, not copied
    assert (await games(client))["Alpha (USA) (En)"]["owned"]
    assert (await client.get("/api/romsets/1/renames")).json()["total"] == 0

    # A zip's member name changed too: it is rebuilt.
    plan = (await client.get("/api/romsets/2/renames")).json()
    assert plan["items"][0]["rebuild"]
    await run(client, "POST", "/api/romsets/2/renames", json={})
    zipped = lib / "Other - Zipped" / "Beta (Japan) (Rev 1).zip"
    with zipfile.ZipFile(zipped) as zf:
        assert zf.namelist() == ["Beta (Japan) (Rev 1).gba"]
    assert not (lib / "Other - Zipped" / "Beta (Japan).zip").exists()
    assert (await games(client, 2))["Beta (Japan) (Rev 1)"]["owned"]
    assert (await client.get("/api/romsets/2/renames")).json()["total"] == 0


async def test_rename_tracks_sharing_a_checksum(client, lib):
    """Silent audio tracks of a CD share a checksum: each keeps its own track number."""
    data, silence = blob("tracks-data"), bytes(4096)

    def tracks(game: str) -> dict:
        return {
            game: [
                (f"{game} (Track {n}).bin", b) for n, b in ((1, data), (2, silence), (3, silence))
            ]
        }

    await add_dat(client, make_dat("Tracks", tracks("Disc (USA)")))
    await client.patch("/api/romsets/1", json={"storage_format": "raw"})
    await upload(client, *((f"t{n}.bin", b) for n, b in ((1, data), (2, silence), (3, silence))))
    folder = lib / "Tracks" / "Disc (USA)"
    assert sorted(p.name for p in folder.iterdir()) == [
        f"Disc (USA) (Track {n}).bin" for n in (1, 2, 3)
    ]
    assert (await client.get("/api/romsets/1/renames")).json()["total"] == 0

    await add_dat(client, make_dat("Tracks", tracks("Disc (Europe)"), "2"))
    plan = (await client.get("/api/romsets/1/renames")).json()
    moves = {m["from"]: m["to"] for m in plan["items"][0]["moves"]}
    assert moves == {
        f"Tracks/Disc (USA)/Disc (USA) (Track {n}).bin": f"Tracks/Disc (Europe)/Disc (Europe) (Track {n}).bin"
        for n in (1, 2, 3)
    }
    await run(client, "POST", "/api/romsets/1/renames", json={})
    assert sorted(p.name for p in (lib / "Tracks" / "Disc (Europe)").iterdir()) == [
        f"Disc (Europe) (Track {n}).bin" for n in (1, 2, 3)
    ]
    assert (await games(client))["Disc (Europe)"]["owned"]
    assert (await client.get("/api/romsets/1/renames")).json()["total"] == 0


async def test_repack_to_raw_and_back(client, lib):
    await add_dat(
        client,
        make_dat(
            GBA,
            {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)], "Beta (USA)": [("Beta (USA).gba", BETA)]},
        ),
    )
    await upload(client, ("a.gba", ALPHA), ("b.gba", BETA))
    assert (lib / GBA / "Alpha (USA).zip").exists()
    assert (await client.get("/api/romsets/1/repack")).json()["total"] == 0

    await client.patch("/api/romsets/1", json={"storage_format": "raw"})
    assert (await client.get("/api/romsets/1/repack")).json()["total"] == 2
    job = await run(client, "POST", "/api/romsets/1/repack")
    assert job["result"] == {"repacked": 2, "failed": 0}
    assert (lib / GBA / "Alpha (USA).gba").read_bytes() == ALPHA
    assert not (lib / GBA / "Alpha (USA).zip").exists()
    assert recycled(lib) == ["Alpha (USA).zip", "Beta (USA).zip"]
    assert all(g["owned"] for g in (await games(client)).values())

    await client.patch("/api/romsets/1", json={"storage_format": "torrentzip"})
    await run(client, "POST", "/api/romsets/1/repack")
    assert sorted(p.name for p in (lib / GBA).iterdir()) == ["Alpha (USA).zip", "Beta (USA).zip"]
    assert (await client.get("/api/romsets/1/repack")).json()["total"] == 0
    history = (await client.get("/api/import/history")).json()
    assert history["total"] == 2  # repacks don't show up as imports


@pytest.mark.skipif(not chd.available(), reason="needs chdman")
async def test_repack_chd_to_raw_keeps_original_cue(client, lib):
    cue, image = cue_for("Disc (USA).bin").replace(b"\n", b"\r\n"), cd_image("repack")
    await add_dat(
        client,
        make_dat(
            "Sony - PlayStation",
            {"Disc (USA)": [("Disc (USA).cue", cue), ("Disc (USA).bin", image)]},
        ),
    )
    await upload(client, ("Disc (USA).cue", cue), ("Disc (USA).bin", image))
    assert (lib / "Sony - PlayStation" / "Disc (USA).chd").exists()
    await client.patch("/api/romsets/1", json={"storage_format": "raw"})
    await run(client, "POST", "/api/romsets/1/repack")
    folder = lib / "Sony - PlayStation" / "Disc (USA)"
    assert (folder / "Disc (USA).cue").read_bytes() == cue
    assert (folder / "Disc (USA).bin").read_bytes() == image
    assert (await games(client))["Disc (USA)"]["owned"]


async def test_verify_keeps_unreadable_files(client, lib, monkeypatch):
    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    await client.patch("/api/romsets/1", json={"storage_format": "raw"})
    await upload(client, ("a.gba", ALPHA))

    def io_error(_path):
        raise OSError(5, "Input/output error")

    monkeypatch.setattr("romarr.jobs.library.sha1_file", io_error)
    job = await run(client, "POST", "/api/romsets/1/verify")
    assert job["result"]["unreadable"] == 1 and job["result"]["damaged"] == 0
    assert "Alpha (USA).gba" in job["result"]["problems"][0]
    assert (await games(client))["Alpha (USA)"]["owned"]
    assert recycled(lib) == []


async def test_verify_finds_bitrot(client, lib):
    await add_dat(
        client,
        make_dat(
            GBA,
            {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)], "Beta (USA)": [("Beta (USA).gba", BETA)]},
        ),
    )
    await client.patch("/api/romsets/1", json={"storage_format": "raw"})
    await upload(client, ("a.gba", ALPHA), ("b.gba", BETA))
    path = lib / GBA / "Alpha (USA).gba"
    data = bytearray(path.read_bytes())
    data[100] ^= 0xFF
    path.write_bytes(bytes(data))

    # Freshly imported files were verified on placement: the daily check has nothing to do.
    await client.post("/api/jobs", json={"kind": "library.verify"})
    await run_queued_jobs()
    assert (await games(client))["Alpha (USA)"]["owned"]
    job = await run(client, "POST", "/api/romsets/1/verify")
    assert job["result"]["checked"] == 2 and job["result"]["damaged"] == 1
    owned = {n: g["owned"] for n, g in (await games(client)).items()}
    assert owned == {"Alpha (USA)": False, "Beta (USA)": True}
    assert recycled(lib) == ["Alpha (USA).gba"]
    history = (await client.get("/api/import/history")).json()["items"]
    assert history[0]["source"] == "verify" and "checksum mismatch" in history[0]["message"]
    stats = {s["key"]: s["value"] for s in (await client.get("/api/stats")).json()["counters"]}
    assert stats["bitrot_found"] == 1

    # A good copy can be imported again.
    await upload(client, ("again.gba", ALPHA))
    assert (await games(client))["Alpha (USA)"]["owned"]


async def test_library_scan_keeps_files_when_folder_is_missing(client, lib, tmp_path):
    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    await upload(client, ("a.gba", ALPHA))
    (lib / GBA).rename(tmp_path / "elsewhere")
    r = await client.post("/api/romsets/1/scan")
    await run_queued_jobs()
    job = (await client.get(f"/api/jobs/{r.json()['id']}")).json()
    assert job["status"] == "failed" and "mounted" in job["error"]
    assert (await games(client))["Alpha (USA)"]["owned"]


async def test_backup_and_restore_with_new_library_path(client, lib, tmp_path):
    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    await upload(client, ("a.gba", ALPHA))
    await client.post("/api/collections", json={"name": "Faves"})
    job = await run(client, "POST", "/api/backups")
    name = job["result"]["file"]
    listed = (await client.get("/api/backups")).json()
    assert [b["name"] for b in listed] == [name]
    details = (await client.get(f"/api/backups/{name}/details")).json()
    assert details["libraries"] == [{"id": 1, "name": "Retro", "path": str(lib)}]
    assert details["counts"]["games"] == 1

    # Things change after the backup...
    await client.delete("/api/romsets/1")
    await client.post("/api/collections", json={"name": "Later"})
    # ...and the library moves to a new disk.
    moved = tmp_path / "newdisk"
    shutil.copytree(lib, moved)
    shutil.rmtree(lib)

    r = await client.post(
        "/api/backups/restore", json={"name": name, "library_paths": {"1": str(moved)}}
    )
    assert r.status_code == 200, r.text
    assert r.json()["restored"]["games"] == 1
    await run_queued_jobs()
    assert [c["name"] for c in (await client.get("/api/collections")).json()] == ["Faves"]
    assert (await client.get("/api/libraries")).json()[0]["path"] == str(moved)
    assert (await games(client))["Alpha (USA)"]["owned"]
    # New rows get fresh ids after a restore.
    created = (await client.post("/api/collections", json={"name": "New"})).json()
    assert created["id"] == 2


async def test_uploaded_backup_must_be_a_backup(client, lib):
    r = await client.post("/api/backups/upload", files={"file": ("x.zip", b"nope")})
    assert r.status_code == 400
    assert (await client.get("/api/backups")).json() == []


async def test_scheduled_check_verifies_a_batch_of_due_files(client, lib, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import select, update

    from romarr.db import get_sessionmaker
    from romarr.models import StoredFile

    await add_dat(
        client,
        make_dat(
            GBA,
            {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)], "Beta (USA)": [("Beta (USA).gba", BETA)]},
        ),
    )
    await upload(client, ("a.gba", ALPHA), ("b.gba", BETA))
    long_ago = datetime.now(UTC) - timedelta(days=100)
    async with get_sessionmaker()() as session:
        await session.execute(update(StoredFile).values(verified_at=long_ago))
        await session.commit()

    async def scheduled_run() -> None:
        await client.post("/api/jobs", json={"kind": "library.verify"})
        await run_queued_jobs()

    async def due() -> int:
        async with get_sessionmaker()() as session:
            rows = await session.scalars(select(StoredFile.verified_at))
            return sum(1 for v in rows if v < datetime.now(UTC) - timedelta(days=90))

    from romarr.jobs import library

    monkeypatch.setattr(library, "TICK_BYTES", len(ALPHA) + len(BETA) - 1)
    await scheduled_run()
    assert await due() == 1  # the byte limit stops the batch (but one file always goes)
    monkeypatch.setattr(library, "TICK_BYTES", 1024**3)
    await scheduled_run()
    assert await due() == 0
    await scheduled_run()  # nothing due: nothing read
    jobs = (await client.get("/api/jobs")).json()
    assert not [j for j in jobs if j["kind"] == "library.verify"]  # healthy checks stay quiet


async def test_library_scan_recycles_placeholder_partial_games(client, lib, monkeypatch):
    # Imports before the placeholder rule started partial games from `.keep` files.
    from romarr.importing import pipeline

    big = blob("big", 4096)
    files = [("Eta\\ca-bundle.pem", b"\n"), ("Eta\\code.bin", big)]
    await add_dat(
        client, make_dat(GBA, {"Eta (Europe)": files, "Alpha (USA)": [("Alpha.gba", ALPHA)]})
    )
    monkeypatch.setattr(pipeline, "_not_enough_to_start", lambda game, new: False)
    await upload(client, ("keep.txt", b"\n"), ("a.gba", ALPHA))
    assert (await games(client))["Eta (Europe)"]["partial"]
    monkeypatch.undo()

    r = await client.post("/api/romsets/1/scan")
    await run_queued_jobs()
    job = (await client.get(f"/api/jobs/{r.json()['id']}")).json()
    assert job["status"] == "succeeded" and job["result"]["cleared"] == 1, job
    found = await games(client)
    assert not found["Eta (Europe)"]["partial"] and found["Alpha (USA)"]["owned"]
    assert not (lib / GBA / "Eta (Europe)").exists()


async def test_move_romset_to_another_library(client, lib, tmp_path):
    isos = tmp_path / "isos"
    isos.mkdir()
    r = await client.post("/api/libraries", json={"name": "Discs", "path": str(isos)})
    assert r.status_code == 201, r.text
    beta = blob("lib-beta")
    await add_dat(client, make_dat(GBA, {
        "Alpha (USA)": [("Alpha (USA).gba", ALPHA)], "Beta (USA)": [("Beta (USA).gba", beta)],
    }))  # fmt: skip
    await add_dat(client, make_dat("Favourites", {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}), 2)
    await upload(client, ("a.gba", ALPHA), ("b.gba", beta))

    plan = (await client.get("/api/romsets/1/library?library_id=2")).json()
    assert plan["files"] == 2 and plan["problem"] is None
    assert plan["target"] == str(isos / GBA)
    r = await client.post("/api/romsets/1/library", json={"library_id": 2})
    await run_queued_jobs()
    job = (await client.get(f"/api/jobs/{r.json()['id']}")).json()
    assert job["status"] == "succeeded" and job["result"]["moved"] == 2, job

    assert not (lib / GBA).exists()
    moved = isos / GBA / "Alpha (USA).zip"
    # Already in the new library for another romset: hardlinked, not copied again.
    assert moved.stat().st_ino == (isos / "Favourites" / "Alpha (USA).zip").stat().st_ino
    assert (isos / GBA / "Beta (USA).zip").exists()
    assert (await client.get("/api/romsets/1")).json()["library"]["id"] == 2
    assert all(g["owned"] for g in (await games(client)).values())
    assert (await client.get("/api/romsets/1/library?library_id=2")).json()["problem"]

    # Moved back by hand: just point the romset there, a library scan checks the files.
    shutil.move(isos / GBA, lib / GBA)
    r = await client.post("/api/romsets/1/library", json={"library_id": 1, "move_files": False})
    await run_queued_jobs()
    assert (await client.get(f"/api/jobs/{r.json()['id']}")).json()["status"] == "succeeded"
    assert (await client.get("/api/romsets/1")).json()["library"]["id"] == 1
    assert all(g["owned"] for g in (await games(client)).values())
    assert not list(lib.glob(".romarr-recycle/*/*/*"))  # nothing was forgotten or recycled


async def test_move_romset_refuses_a_folder_name_in_use(client, lib, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    await client.post("/api/libraries", json={"name": "Other", "path": str(other)})
    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    r = await client.post(
        "/api/romsets", json={"name": GBA, "library_id": 2, "system_name": "Game Boy Advance"}
    )
    assert r.status_code == 201, r.text
    r = await client.post("/api/romsets/1/library", json={"library_id": 2})
    assert r.status_code == 400 and "already uses the folder" in r.json()["detail"]
    r = await client.post("/api/romsets/1/library", json={"library_id": 1})
    assert r.status_code == 400 and "already in" in r.json()["detail"]
