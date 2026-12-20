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


async def scan_folder(client, folder: Path, **options) -> dict:
    """Make folder the import folder (leaving files in place by default) and check it now."""
    age(*folder.rglob("*"))
    settings = (await client.get("/api/settings")).json()
    settings["import_folders"] = [{"path": str(folder), "after": "leave", **options}]
    assert (await client.put("/api/settings", json=settings)).status_code == 200
    return await run_job(client, await client.post("/api/import/scan"))


async def test_import_folder_prematches_archives(client, lib, tmp_path):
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
        zf.writestr("hack.gba", blob("hack"))
    (old / "beta.gba").write_bytes(BETA)
    (old / "junk.bin").write_bytes(blob("junk"))

    r = (await scan_folder(client, old))["result"]
    assert r["games"] == 1  # Alpha
    assert r["duplicates"] == 2  # beta.gba and the copy inside mixed.zip
    assert r["unmatched"] == 2  # junk.bin, and hack.gba (never extracted)
    assert (lib / GBA / "Alpha (USA).zip").exists()
    # Loose files that match nothing are queued where they are; archive members aren't
    # copied out of their archive.
    items = (await client.get("/api/unmatched")).json()["items"]
    assert [i["path"] for i in items] == [str(old / "junk.bin")]
    assert all(p.exists() for p in old.rglob("*"))  # nothing deleted: "after" is leave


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


async def test_dat_added_later_finds_archive_members_in_import_folder(client, lib, tmp_path):
    from sqlalchemy import func, select

    from romarr.db import get_sessionmaker
    from romarr.models import SeenFile

    delta, eps = blob("delta"), blob("eps")
    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    old = tmp_path / "old"
    old.mkdir()
    with zipfile.ZipFile(old / "pack.zip", "w") as zf:
        zf.writestr("delta.gba", delta)
        zf.writestr("blank.bin", bytes(2048))  # filler: not worth remembering
    with zipfile.ZipFile(old / "other.zip", "w") as zf:
        zf.writestr("eps.gba", eps)
    (old / "empty.bin").write_bytes(b"")
    job = await scan_folder(client, old)
    assert job["result"]["games"] == 0

    async def seen() -> int:
        async with get_sessionmaker()() as session:
            return await session.scalar(select(func.count()).select_from(SeenFile))

    assert await seen() == 2  # delta and eps (CRC from the listing)

    (old / "other.zip").unlink()  # gone
    await add_dat(client, make_dat("Forgotten", {
        "Delta (USA)": [("Delta (USA).gba", delta)],
        "Eps (USA)": [("Eps (USA).gba", eps)],
    }), )  # fmt: skip

    found = await games(client, 2)
    assert found["Delta (USA)"]["owned"] and not found["Eps (USA)"]["owned"]
    assert (old / "pack.zip").exists()  # the folder's "after" is leave
    jobs = (await client.get("/api/jobs?kind=import.rematch_seen")).json()
    assert jobs[0]["status"] == "succeeded"
    assert jobs[0]["result"]["checked"] == 1 and jobs[0]["result"]["forgotten"] == 1
    history = (await client.get("/api/import/history")).json()["items"]
    assert {e["source"] for e in history if e["result"] == "imported"} == {"rematch"}
    assert await seen() == 0  # imported or gone: nothing left to remember

    # Nothing to find: the check leaves no job behind.
    await add_dat(client, make_dat("Other", {"Theta (USA)": [("Theta (USA).gba", blob("t"))]}))
    assert len((await client.get("/api/jobs?kind=import.rematch_seen")).json()) == 1


async def test_failed_import_folder_file_is_tried_again(client, lib, tmp_path, monkeypatch):
    from romarr.importing import pipeline

    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    old = tmp_path / "old"
    old.mkdir()
    (old / "alpha.gba").write_bytes(ALPHA)

    async def broken(*args, **kwargs):
        raise OSError("disk on fire")

    monkeypatch.setattr(pipeline, "place", broken)
    job = await scan_folder(client, old)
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


async def test_import_folder_deletes_imported_and_moves_unmatched(client, lib, tmp_path):
    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    inbox = tmp_path / "inbox"
    (inbox / "sub").mkdir(parents=True)
    (inbox / "sub" / "alpha.gba").write_bytes(ALPHA)
    (inbox / "junk.bin").write_bytes(blob("junk"))
    with zipfile.ZipFile(inbox / "hacks.zip", "w") as zf:
        zf.writestr("hack.gba", blob("hack"))
    (inbox / "broken.zip").write_bytes(b"PK\x03\x04 not really a zip")

    await scan_folder(client, inbox, after="delete", unmatched="move")
    assert not (inbox / "sub").exists()  # imported, deleted, emptied folder removed
    assert (inbox / "unmatched" / "junk.bin").exists() and not (inbox / "junk.bin").exists()
    assert (inbox / "unmatched" / "hacks.zip").exists()
    assert (inbox / "broken.zip").exists()  # couldn't be read: stays
    items = (await client.get("/api/unmatched")).json()["items"]
    assert [i["path"] for i in items] == [str(inbox / "unmatched" / "junk.bin")]

    # The unmatched folder isn't scanned again.
    r = await client.post("/api/import/scan")
    await run_queued_jobs()
    assert (await client.get(f"/api/jobs/{r.json()['id']}")).status_code == 404


async def test_import_folder_can_delete_unmatched_but_keeps_failed(
    client, lib, tmp_path, monkeypatch
):
    from romarr.importing import pipeline

    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "alpha.gba").write_bytes(ALPHA)
    (inbox / "junk.bin").write_bytes(blob("junk"))

    async def broken(*args, **kwargs):
        raise OSError("disk on fire")

    monkeypatch.setattr(pipeline, "place", broken)
    job = await scan_folder(client, inbox, after="delete", unmatched="delete")
    assert job["result"]["failed"] == 1
    assert (inbox / "alpha.gba").exists()  # failed: stays for another try
    assert not (inbox / "junk.bin").exists()
    assert (await client.get("/api/unmatched")).json()["total"] == 0
