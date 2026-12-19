import os
import time
import zipfile
from pathlib import Path

import pytest
from conftest import run_queued_jobs
from romfactory import blob, make_dat
from test_import import ALPHA, BETA, GBA, add_dat, games, upload

from romarr.files.ops import RECYCLE_DIR_NAME


@pytest.fixture
async def lib(client, tmp_path) -> Path:
    root = tmp_path / "roms"
    root.mkdir()
    r = await client.post("/api/libraries", json={"name": "Retro", "path": str(root)})
    assert r.status_code == 201, r.text
    return root


def age(*paths: Path, seconds: int = 300) -> None:
    old = time.time() - seconds
    for p in paths:
        os.utime(p, (old, old))


async def run_job(client, response) -> dict:
    assert response.status_code == 202, response.text
    await run_queued_jobs()
    job = (await client.get(f"/api/jobs/{response.json()['id']}")).json()
    assert job["status"] == "succeeded", job
    return job


async def test_bulk_scan_prematches_archives_and_cleans_up(client, lib, tmp_path):
    await add_dat(client, make_dat(GBA, {
        "Alpha (USA)": [("Alpha (USA).gba", ALPHA)],
        "Beta (USA)": [("Beta (USA).gba", BETA)],
    }))  # fmt: skip
    await upload(client, ("b.gba", BETA))  # Beta is already owned

    old = tmp_path / "old collection"
    (old / "GBA").mkdir(parents=True)
    with zipfile.ZipFile(old / "GBA" / "Alpha.zip", "w") as zf:
        zf.writestr("Alpha.gba", ALPHA)
    with zipfile.ZipFile(old / "mixed.zip", "w") as zf:
        zf.writestr("beta copy.gba", BETA)
        zf.writestr("readme.txt", b"junk " * 100)
    (old / "beta.gba").write_bytes(BETA)
    (old / "junk.bin").write_bytes(blob("junk"))

    job = await run_job(client, await client.post("/api/import/bulk", json={"path": str(old)}))
    r = job["result"]
    assert r["games"] == 1  # Alpha
    assert r["duplicates"] == 2  # beta.gba and the copy inside mixed.zip
    assert r["unmatched"] == 2  # junk.bin, and readme.txt (never extracted)
    assert r["sources"] == 4
    assert (lib / GBA / "Alpha (USA).zip").exists()
    assert (await client.get("/api/unmatched")).json()["total"] == 0  # not queued by default
    # beta.gba holds only a duplicate; Alpha.zip was imported. mixed.zip has junk too.
    assert r["cleanup"]["duplicates"]["files"] == 1
    assert r["cleanup"]["imported"]["files"] == 2
    assert all(p.exists() for p in old.rglob("*"))  # nothing deleted by the scan itself

    await run_job(
        client,
        await client.post(f"/api/import/bulk/{job['id']}/cleanup", json={"what": "duplicates"}),
    )
    assert not (old / "beta.gba").exists() and (old / "GBA" / "Alpha.zip").exists()
    await run_job(
        client,
        await client.post(f"/api/import/bulk/{job['id']}/cleanup", json={"what": "imported"}),
    )
    assert not (old / "GBA").exists()  # emptied folder removed
    assert (old / "mixed.zip").exists() and (old / "junk.bin").exists()

    scan = (await client.get(f"/api/jobs/{job['id']}")).json()
    assert scan["result"]["cleaned"]["duplicates"]["files"] == 1
    stats = (await client.get("/api/stats")).json()
    counters = {c["key"]: c["value"] for c in stats["counters"]}
    assert counters["files_cleaned"] == 2 and counters["games_imported"] == 2


async def test_bulk_scan_rejects_library_and_missing_paths(client, lib, tmp_path):
    assert (await client.post("/api/import/bulk", json={"path": str(lib / "x")})).status_code == 400
    assert (
        await client.post("/api/import/bulk", json={"path": str(tmp_path / "nope")})
    ).status_code == 400
    assert (await client.post("/api/import/bulk", json={"path": "relative"})).status_code == 400


async def test_bulk_scan_can_queue_unmatched(client, lib, tmp_path):
    old = tmp_path / "old"
    old.mkdir()
    (old / "hack.gba").write_bytes(blob("hack"))
    await run_job(
        client,
        await client.post("/api/import/bulk", json={"path": str(old), "queue_unmatched": True}),
    )
    items = (await client.get("/api/unmatched")).json()["items"]
    assert [i["path"] for i in items] == [str(old / "hack.gba")]


async def test_library_scan_adopts_files_put_in_by_hand(client, lib):
    await add_dat(client, make_dat(GBA, {
        "Alpha (USA)": [("Alpha (USA).gba", ALPHA)],
        "Beta (USA)": [("Beta (USA).gba", BETA)],
    }))  # fmt: skip
    folder = lib / GBA
    folder.mkdir()
    (folder / "alpha (whatever name).gba").write_bytes(ALPHA)
    (folder / "beta.gba").write_bytes(BETA)
    (folder / "beta copy.gba").write_bytes(BETA)
    (folder / "notes.txt").write_bytes(b"my notes")
    age(*folder.iterdir())

    job = await run_job(client, await client.post("/api/romsets/1/scan"))
    assert job["result"]["adopted"] == 2
    counters = {c["key"]: c["value"] for c in (await client.get("/api/stats")).json()["counters"]}
    assert counters["files_adopted"] == 2
    assert sorted(p.name for p in folder.iterdir()) == [
        "Alpha (USA).zip",
        "Beta (USA).zip",
        "notes.txt",
    ]
    assert all(g["owned"] for g in (await games(client)).values())
    assert len(list((lib / RECYCLE_DIR_NAME).rglob("*.gba"))) == 3  # originals + the extra copy
    # Not queued: the next library scan checks loose files again anyway.
    assert (await client.get("/api/unmatched")).json()["total"] == 0

    # Delete a file by hand: the next scan forgets it.
    (folder / "Alpha (USA).zip").unlink()
    (folder / "notes.txt").unlink()
    job = await run_job(client, await client.post("/api/libraries/1/scan"))
    assert job["result"]["missing"] == 1
    assert not (await games(client))["Alpha (USA)"]["owned"]
    assert (await client.get("/api/unmatched")).json()["total"] == 0


async def test_library_scan_adopts_raw_files_without_copying(client, lib):
    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    await client.patch("/api/romsets/1", json={"storage_format": "raw"})
    folder = lib / GBA
    folder.mkdir()
    f = folder / "Alpha (USA).gba"  # already the right name
    f.write_bytes(ALPHA)
    age(f)
    inode = f.stat().st_ino
    await run_job(client, await client.post("/api/romsets/1/scan"))
    assert f.stat().st_ino == inode  # same file, not a copy
    assert not (lib / RECYCLE_DIR_NAME).exists()
    assert (await games(client))["Alpha (USA)"]["owned"]


async def test_library_scan_leaves_recent_files(client, lib):
    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    folder = lib / GBA
    folder.mkdir()
    (folder / "alpha.gba").write_bytes(ALPHA)  # just copied in
    await run_job(client, await client.post("/api/romsets/1/scan"))
    assert (folder / "alpha.gba").exists()


async def test_stats_storage(client, lib):
    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    await add_dat(client, make_dat("Favourites", {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    await upload(client, ("a.gba", ALPHA))
    stats = (await client.get("/api/stats")).json()
    library = stats["libraries"][0]
    assert library["files"] == 2
    assert library["disk_bytes"] * 2 == library["bytes"]  # hardlinked: stored once
    assert stats["totals"]["games_owned"] == 2
    counters = {c["key"]: c["value"] for c in stats["counters"]}
    assert counters["hardlinks_made"] == 1 and counters["files_processed"] == 1
    assert [r["files"] for r in stats["romsets"]] == [1, 1]


async def test_zip_prematch_listing(tmp_path):
    import zlib

    from romarr.files.archives import list_members

    buf = tmp_path / "a.zip"
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("x/a.gba", ALPHA)
    members = list_members(buf)
    assert members[0].name == "x/a.gba" and members[0].size == len(ALPHA)
    assert members[0].crc32 == f"{zlib.crc32(ALPHA):08x}"


async def test_bulk_scan_report(client, lib, tmp_path):
    await add_dat(client, make_dat(GBA, {
        "Alpha (USA)": [("Alpha (USA).gba", ALPHA)],
        "Beta (USA)": [("Beta (USA).gba", BETA)],
    }))  # fmt: skip
    await upload(client, ("b.gba", BETA))
    mess = tmp_path / "mess"
    (mess / "good").mkdir(parents=True)
    (mess / "pc backup" / "pics").mkdir(parents=True)
    (mess / "good" / "alpha.gba").write_bytes(ALPHA)
    (mess / "good" / "beta.gba").write_bytes(BETA)
    (mess / "pc backup" / "pics" / "cat.jpg").write_bytes(blob("cat", 5000))
    (mess / "pc backup" / "notes.txt").write_bytes(b"hello")
    (mess / "broken.zip").write_bytes(b"PK\x03\x04 not really a zip")

    job = await run_job(client, await client.post("/api/import/bulk", json={"path": str(mess)}))
    r = await client.get(f"/api/import/bulk/{job['id']}/report")
    assert r.status_code == 200, r.text
    rep = r.json()
    assert {k: v["files"] for k, v in rep["totals"].items()} == {
        "useful": 1, "have": 1, "junk": 2, "unreadable": 1,
    }  # fmt: skip
    assert rep["folders"][0]["folder"] == "pc backup/pics"  # most junk first
    assert rep["junk_types"][0] == {"ext": ".jpg", "files": 1, "bytes": 5000}

    r = await client.get(f"/api/import/bulk/{job['id']}/report.csv")
    lines = r.text.splitlines()
    assert lines[0].startswith("path,size,verdict")
    assert f"good/alpha.gba,{len(ALPHA)},useful,1,0,0,0" in lines
    assert any(line.startswith("broken.zip,") and ",unreadable," in line for line in lines)
    assert (await client.get("/api/import/bulk/999/report")).status_code == 404


async def test_dat_added_after_bulk_scan_finds_earlier_files(client, lib, tmp_path):
    from sqlalchemy import func, select

    from romarr.db import get_sessionmaker
    from romarr.models import SeenFile

    gamma, delta, eps, zeta = blob("gamma"), blob("delta"), blob("eps"), blob("zeta")
    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    old = tmp_path / "old"
    old.mkdir()
    (old / "gamma.gba").write_bytes(gamma)
    with zipfile.ZipFile(old / "pack.zip", "w") as zf:
        zf.writestr("delta.gba", delta)
        zf.writestr("blank.bin", bytes(2048))  # filler: not worth remembering
    (old / "eps.gba").write_bytes(eps)
    (old / "zeta.gba").write_bytes(zeta)
    (old / "empty.bin").write_bytes(b"")
    job = await run_job(client, await client.post("/api/import/bulk", json={"path": str(old)}))
    assert job["result"]["games"] == 0

    async def seen() -> int:
        async with get_sessionmaker()() as session:
            return await session.scalar(select(func.count()).select_from(SeenFile))

    assert await seen() == 4  # gamma, delta (CRC from the listing), eps, zeta

    (old / "zeta.gba").unlink()  # gone
    (old / "eps.gba").write_bytes(eps + b"!")  # changed since the scan
    await add_dat(client, make_dat("Forgotten", {
        "Gamma (USA)": [("Gamma (USA).gba", gamma)],
        "Delta (USA)": [("Delta (USA).gba", delta)],
        "Eps (USA)": [("Eps (USA).gba", eps)],
        "Zeta (USA)": [("Zeta (USA).gba", zeta)],
    }), )  # fmt: skip

    found = await games(client, 2)
    assert found["Gamma (USA)"]["owned"] and found["Delta (USA)"]["owned"]
    assert not found["Eps (USA)"]["owned"] and not found["Zeta (USA)"]["owned"]
    assert (old / "gamma.gba").exists() and (old / "pack.zip").exists()  # left in place
    jobs = (await client.get("/api/jobs?kind=import.rematch_seen")).json()
    assert jobs[0]["status"] == "succeeded"
    assert jobs[0]["result"]["checked"] == 2 and jobs[0]["result"]["forgotten"] == 2
    history = (await client.get("/api/import/history")).json()["items"]
    assert {e["source"] for e in history if e["result"] == "imported"} == {"bulk_rematch"}
    assert await seen() == 0  # imported, gone or changed: nothing left to remember

    # Nothing to find: the check leaves no job behind.
    await add_dat(client, make_dat("Other", {"Theta (USA)": [("Theta (USA).gba", blob("t"))]}))
    assert len((await client.get("/api/jobs?kind=import.rematch_seen")).json()) == 1


async def test_failed_bulk_scan_import_is_tried_again(client, lib, tmp_path, monkeypatch):
    from romarr.importing import pipeline

    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    old = tmp_path / "old"
    old.mkdir()
    (old / "alpha.gba").write_bytes(ALPHA)

    async def broken(*args, **kwargs):
        raise OSError("disk on fire")

    monkeypatch.setattr(pipeline, "place", broken)
    job = await run_job(client, await client.post("/api/import/bulk", json={"path": str(old)}))
    assert job["result"]["failed"] == 1
    history = (await client.get("/api/import/history")).json()["items"]
    assert history[0]["message"] == "Alpha (USA): disk on fire"
    monkeypatch.undo()

    r = await client.post("/api/jobs", json={"kind": "import.rematch_seen"})
    assert r.status_code == 201, r.text
    await run_queued_jobs()
    job = (await client.get(f"/api/jobs/{r.json()['id']}")).json()
    assert job["status"] == "succeeded", job
    assert job["result"]["games"] == 1
    assert (await games(client))["Alpha (USA)"]["owned"]
