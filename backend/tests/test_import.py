import io
import os
import shutil
import time
import zipfile
from pathlib import Path

import pytest
from conftest import run_queued_jobs
from romfactory import blob, cd_image, cue_for, make_dat
from sqlalchemy import select

from romarr.db import get_sessionmaker
from romarr.files import chd
from romarr.files.ops import RECYCLE_DIR_NAME
from romarr.importing.pipeline import unmatched_dir
from romarr.models import FileOp, StoredFile

GBA = "Nintendo - Game Boy Advance"
ALPHA = blob("alpha")
BETA = blob("beta", 8192)


async def add_dat(client, data: bytes, library_id: int = 1) -> dict:
    r = await client.post(
        "/api/dats", files={"file": ("x.dat", data)}, data={"library_id": str(library_id)}
    )
    assert r.status_code == 202, r.text
    await run_queued_jobs()
    job = (await client.get(f"/api/jobs/{r.json()['id']}")).json()
    assert job["status"] == "succeeded", job
    return job


async def upload(client, *files: tuple[str, bytes]) -> dict:
    r = await client.post("/api/import/upload", files=[("files", f) for f in files])
    assert r.status_code == 202, r.text
    await run_queued_jobs()
    job = (await client.get(f"/api/jobs/{r.json()['id']}")).json()
    assert job["status"] == "succeeded", job
    return job


async def games(client, romset_id: int = 1) -> dict[str, dict]:
    page = (await client.get(f"/api/romsets/{romset_id}/games")).json()
    return {g["name"]: g for g in page["items"]}


async def test_cart_import_torrentzip_and_duplicate(client, lib):
    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    job = await upload(client, ("whatever.gba", ALPHA))
    assert job["result"]["imported"] == 1 and job["result"]["games"] == 1

    zpath = lib / GBA / "Alpha (USA).zip"
    with zipfile.ZipFile(zpath) as zf:
        assert zf.namelist() == ["Alpha (USA).gba"]
        assert zf.read("Alpha (USA).gba") == ALPHA
        assert zf.comment.startswith(b"TORRENTZIPPED-")
    g = (await games(client))["Alpha (USA)"]
    assert g["owned"] and not g["partial"]
    counts = (await client.get("/api/romsets/1")).json()["counts"]
    assert counts["owned"] == 1

    detail = (await client.get(f"/api/games/{g['id']}")).json()
    assert detail["stored"][0]["format"] == "torrentzip"
    assert detail["stored"][0]["files"] == ["Alpha (USA).gba"]
    assert detail["missing_rom_ids"] == []

    again = await upload(client, ("copy.gba", ALPHA))
    assert again["result"]["duplicates"] == 1 and again["result"]["imported"] == 0
    history = (await client.get("/api/import/history")).json()
    assert [e["result"] for e in history["items"]] == ["duplicate", "imported"]
    assert history["items"][1]["game"]["name"] == "Alpha (USA)"
    # upload folders are cleaned up
    assert not any(
        p.name.startswith("import-") for p in (unmatched_dir().parent / "uploads").iterdir()
    )


async def test_same_rom_in_two_romsets_is_hardlinked(client, lib):
    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    await add_dat(client, make_dat("Favourites", {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    await upload(client, ("a.gba", ALPHA))
    a = lib / GBA / "Alpha (USA).zip"
    b = lib / "Favourites" / "Alpha (USA).zip"
    assert a.stat().st_ino == b.stat().st_ino
    detail = (
        await client.get(f"/api/games/{(await games(client, 2))['Alpha (USA)']['id']}")
    ).json()
    assert detail["stored"][0]["hardlinked"] is True


async def test_headered_rom_matches_headerless_dat(client, lib):
    body = blob("nes-game", 16384)
    await add_dat(client, make_dat("Nintendo - NES", {"Gamma (USA)": [("Gamma (USA).nes", body)]}))
    headered = b"NES\x1a" + b"\1" * 12 + body
    job = await upload(client, ("Gamma.nes", headered))
    assert job["result"]["imported"] == 1
    with zipfile.ZipFile(lib / "Nintendo - NES" / "Gamma (USA).zip") as zf:
        assert zf.read("Gamma (USA).nes") == headered  # stored as dumped, header included


async def test_multi_file_game_partial_then_complete(client, lib):
    files = [("Delta (USA) (Track 1).bin", ALPHA), ("Delta (USA) (Track 2).bin", BETA)]
    await add_dat(client, make_dat(GBA, {"Delta (USA)": files}))

    first = await upload(client, ("t1.bin", ALPHA))
    assert first["result"]["partial"] == 1
    assert (lib / GBA / "Delta (USA)" / "Delta (USA) (Track 1).bin").read_bytes() == ALPHA
    g = (await games(client))["Delta (USA)"]
    assert g["partial"] and not g["owned"]

    second = await upload(client, ("t2.bin", BETA))
    assert second["result"]["imported"] == 1
    with zipfile.ZipFile(lib / GBA / "Delta (USA).zip") as zf:
        assert sorted(zf.namelist()) == [n for n, _ in files]
    assert not (lib / GBA / "Delta (USA)").exists()
    assert list((lib / RECYCLE_DIR_NAME).rglob("*.bin"))  # partial files went to the recycle bin
    assert (await games(client))["Delta (USA)"]["owned"]


async def test_multi_file_game_in_one_folder_waits_for_its_files(client, lib):
    files = [("Delta (USA) (Track 1).bin", ALPHA), ("Delta (USA) (Track 2).bin", BETA)]
    await add_dat(client, make_dat(GBA, {"Delta (USA)": files}))
    job = await upload(client, ("t1.bin", ALPHA), ("t2.bin", BETA))
    assert job["result"]["imported"] == 2 and job["result"]["partial"] == 0
    assert (lib / GBA / "Delta (USA).zip").exists()
    assert not (lib / RECYCLE_DIR_NAME).exists() or not list((lib / RECYCLE_DIR_NAME).rglob("*"))


async def test_raw_format_keeps_multi_file_games_in_a_folder(client, lib):
    files = [("Delta (USA) (Track 1).bin", ALPHA), ("Delta (USA) (Track 2).bin", BETA)]
    await add_dat(
        client,
        make_dat(GBA, {"Delta (USA)": files, "Alpha (USA)": [("Alpha (USA).gba", blob("x"))]}),
    )
    r = await client.patch("/api/romsets/1", json={"storage_format": "raw"})
    assert r.json()["storage_format"] == "raw"
    await upload(client, ("t1.bin", ALPHA), ("t2.bin", BETA), ("a.gba", blob("x")))
    assert (lib / GBA / "Delta (USA)" / "Delta (USA) (Track 2).bin").read_bytes() == BETA
    assert (lib / GBA / "Alpha (USA).gba").read_bytes() == blob("x")
    assert all(g["owned"] for g in (await games(client)).values())


async def test_raw_multi_file_game_keeps_subfolders(client, lib, tmp_path):
    # Digital sets (eg Wii U) list files in folders, with the same name in several of them.
    gamma = blob("gamma", 3000)
    files = [
        ("Zeta [ABC]\\code\\cert.pem", ALPHA),
        ("Zeta [ABC]\\content\\cert.pem", BETA),
        ("Zeta [ABC]\\meta\\..\\meta.xml", gamma),
    ]
    await add_dat(client, make_dat(GBA, {"Zeta (Europe)": files}))
    await client.patch("/api/romsets/1", json={"storage_format": "raw"})

    first = await upload(client, ("a.pem", ALPHA), ("b.pem", BETA))
    assert first["result"]["partial"] == 2
    folder = lib / GBA / "Zeta (Europe)" / "Zeta [ABC]"
    assert (folder / "code" / "cert.pem").read_bytes() == ALPHA
    assert (folder / "content" / "cert.pem").read_bytes() == BETA

    second = await upload(client, ("m.xml", gamma))
    assert second["result"]["imported"] == 1
    assert (folder / "meta" / "meta.xml").read_bytes() == gamma
    assert (await games(client))["Zeta (Europe)"]["owned"]
    # already where they belong: nothing to rename
    assert (await client.get("/api/romsets/1/renames")).json()["total"] == 0

    for fmt in ("as_stored", "raw"):
        dest = tmp_path / fmt
        r = await client.post(
            "/api/exports/folder",
            json={"source": {"romset_id": 1}, "options": {"format": fmt}, "destination": str(dest)},
        )
        assert r.status_code == 202, r.text
        await run_queued_jobs()
        out = dest / "Zeta (Europe)" / "Zeta [ABC]"
        assert (out / "code" / "cert.pem").read_bytes() == ALPHA, fmt
        assert (out / "content" / "cert.pem").read_bytes() == BETA, fmt


async def test_tiny_file_does_not_start_a_partial_game(client, lib):
    # A `.keep` placeholder (a lone newline) matching a 1-byte file of a multi-file game.
    big = blob("big", 4096)
    zeros = bytes(2048)  # blank filler, eg an all-zero DMI.bin of a disc dump
    files = [("Eta\\ca-bundle.pem", b"\n"), ("Eta\\DMI.bin", zeros), ("Eta\\code.bin", big)]
    await add_dat(client, make_dat(GBA, {"Eta (Europe)": files}))

    job = await upload(client, ("keep.txt", b"\n"), ("pad.bin", zeros))
    assert job["result"]["partial"] == 0
    assert not (lib / GBA).exists()
    assert not (await games(client))["Eta (Europe)"]["partial"]

    # Together with a real file of the game it counts.
    job = await upload(client, ("keep.txt", b"\n"), ("pad.bin", zeros), ("code.bin", big))
    assert job["result"]["games"] == 1, job["result"]
    assert (await games(client))["Eta (Europe)"]["owned"]


async def test_archive_input_and_unmatched(client, lib):
    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("roms/alpha.gba", ALPHA)
        zf.writestr("roms/my hack.gba", blob("hack"))
    job = await upload(client, ("pack.zip", buf.getvalue()))
    assert job["result"]["imported"] == 1 and job["result"]["unmatched"] == 1

    queue = (await client.get("/api/unmatched")).json()
    assert queue["total"] == 1
    item = queue["items"][0]
    assert (
        item["name"] == "my hack.gba" and item["found_in"] == "Uploaded: pack.zip/roms/my hack.gba"
    )
    assert Path(item["path"]).is_relative_to(unmatched_dir())

    # Assign it to a custom romset: it becomes a game there and is imported.
    rs = await client.post(
        "/api/romsets", json={"name": "Hacks", "library_id": 1, "system_name": GBA}
    )
    r = await client.post(f"/api/unmatched/{item['id']}/assign", json={"romset_id": 1})
    assert r.status_code == 400  # not a custom romset
    r = await client.post(
        f"/api/unmatched/{item['id']}/assign",
        json={"romset_id": rs.json()["id"], "name": "Alpha Hack"},
    )
    assert r.status_code == 202, r.text
    await run_queued_jobs()
    with zipfile.ZipFile(lib / "Hacks" / "Alpha Hack.zip") as zf:
        assert zf.read("Alpha Hack.gba") == blob("hack")
    assert (await client.get("/api/unmatched")).json()["total"] == 0
    assert not Path(item["path"]).exists()


async def test_unmatched_files_match_after_a_new_dat(client, lib):
    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    await upload(client, ("beta.gba", BETA))
    assert (await client.get("/api/unmatched")).json()["total"] == 1
    # A new DAT that has it: the queue is checked again automatically.
    await add_dat(
        client, make_dat("Nintendo - Game Boy", {"Beta (Japan)": [("Beta (Japan).gb", BETA)]})
    )
    assert (await client.get("/api/unmatched")).json()["total"] == 0
    assert (lib / "Nintendo - Game Boy" / "Beta (Japan).zip").exists()


async def test_unmatched_ignore_and_delete(client, lib):
    await upload(client, ("junk.bin", blob("junk")))
    item = (await client.get("/api/unmatched")).json()["items"][0]
    await client.post(f"/api/unmatched/{item['id']}/ignore")
    assert (await client.get("/api/unmatched")).json()["total"] == 0
    assert (await client.get("/api/unmatched?status=ignored")).json()["total"] == 1
    assert (await client.delete(f"/api/unmatched/{item['id']}")).status_code == 204
    assert not Path(item["path"]).exists()


async def test_import_folder_scan_moves_imported_files(client, lib, tmp_path):
    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    inbox = tmp_path / "import"
    (inbox / "sub").mkdir(parents=True)
    settings = (await client.get("/api/settings")).json()
    settings["import_folders"] = [{"path": str(inbox), "after": "move"}]
    assert (await client.put("/api/settings", json=settings)).status_code == 200

    rom = inbox / "sub" / "alpha.gba"
    rom.write_bytes(ALPHA)
    junk = inbox / "junk.bin"
    junk.write_bytes(blob("junk"))
    fresh = inbox / "copying.gba"
    fresh.write_bytes(BETA)
    old = time.time() - 120
    for p in (rom, junk):
        os.utime(p, (old, old))

    r = await client.post("/api/import/scan")
    await run_queued_jobs()
    job = (await client.get(f"/api/jobs/{r.json()['id']}")).json()
    assert job["status"] == "succeeded", job
    assert (lib / GBA / "Alpha (USA).zip").exists()
    assert (inbox / "imported" / "alpha.gba").exists() and not rom.exists()
    assert junk.exists()  # unmatched: left where it is, and listed in the queue
    assert fresh.exists()  # still being written (recently modified): not touched yet
    unmatched = (await client.get("/api/unmatched")).json()["items"]
    assert [u["path"] for u in unmatched] == [str(junk)]

    # Nothing new next time: the job removes itself instead of cluttering Activity.
    r = await client.post("/api/import/scan")
    await run_queued_jobs()
    assert (await client.get(f"/api/jobs/{r.json()['id']}")).status_code == 404


async def test_delete_game_files_goes_to_recycle_bin(client, lib):
    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    await upload(client, ("a.gba", ALPHA))
    g = (await games(client))["Alpha (USA)"]
    detail = (await client.delete(f"/api/games/{g['id']}/files")).json()
    assert detail["owned"] is False and detail["stored"] == []
    assert not (lib / GBA / "Alpha (USA).zip").exists()
    assert list((lib / RECYCLE_DIR_NAME).rglob("Alpha (USA).zip"))


async def test_dat_update_with_new_checksum_unowns_game(client, lib):
    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    await upload(client, ("a.gba", ALPHA))
    assert (await games(client))["Alpha (USA)"]["owned"]
    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", BETA)]}, version="2"))
    assert not (await games(client))["Alpha (USA)"]["owned"]


async def test_interrupted_placement_is_recovered(client, lib):
    from romarr.files.hashing import sha1_file
    from romarr.importing.recovery import recover_files

    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    final = lib / GBA / "Alpha (USA).gba"
    final.parent.mkdir()
    final.write_bytes(ALPHA)  # renamed into place, but romArr stopped before recording it
    temp = lib / ".romarr-tmp" / "leftover.zip"
    temp.parent.mkdir()
    temp.write_bytes(b"half written")
    data = {"game_id": 1, "format": "raw", "sha1": sha1_file(final), "contents": [
        {"name": "Alpha (USA).gba", "size": len(ALPHA), "sha1": sha1_file(final)}
    ], "sheets": None}  # fmt: skip
    async with get_sessionmaker()() as session:
        session.add(
            FileOp(
                payload={
                    "library_id": 1,
                    "rel": f"{GBA}/Alpha (USA).gba",
                    "temp": None,
                    "data": data,
                }
            )
        )
        session.add(
            FileOp(
                payload={
                    "library_id": 1,
                    "rel": f"{GBA}/Other.zip",
                    "temp": str(temp),
                    "data": data,
                }
            )
        )
        await session.commit()
    await recover_files(get_sessionmaker())
    assert not temp.exists()
    async with get_sessionmaker()() as session:
        assert [s.path for s in await session.scalars(select(StoredFile))] == [
            f"{GBA}/Alpha (USA).gba"
        ]
        assert {op.state for op in await session.scalars(select(FileOp))} == {"done", "rolled_back"}
    assert (await games(client))["Alpha (USA)"]["owned"]


async def test_scheduler_queues_due_jobs_once(client, lib):
    from romarr.worker import Worker

    worker = Worker()
    first = await worker.schedule()
    assert "import.scan_folders" in first and "library.empty_recycle_bin" in first
    assert await worker.schedule() == []  # not due again yet


@pytest.mark.skipif(not chd.available(), reason="needs chdman")
async def test_cd_game_to_chd_and_back(client, lib):
    image = cd_image("cd")
    cue = cue_for("Epsilon (USA).bin")
    dat = make_dat(
        "Sony - PlayStation",
        {"Epsilon (USA)": [("Epsilon (USA).cue", cue), ("Epsilon (USA).bin", image)]},
    )
    await add_dat(client, dat)
    job = await upload(client, ("Epsilon (USA).cue", cue), ("Epsilon (USA).bin", image))
    assert job["result"]["imported"] == 2
    chd_path = lib / "Sony - PlayStation" / "Epsilon (USA).chd"
    assert chd_path.exists()
    g = (await games(client))["Epsilon (USA)"]
    assert g["owned"]
    async with get_sessionmaker()() as session:
        stored = await session.scalar(select(StoredFile))
        assert stored.format == "chd" and stored.sheets == {"Epsilon (USA).cue": cue.decode()}

    # Importing the CHD itself (eg from another collection) is recognised by its tracks.
    copy = lib.parent / "copy.chd"
    shutil.copy(chd_path, copy)
    await client.delete(f"/api/games/{g['id']}/files")
    job = await upload(client, ("Epsilon.chd", copy.read_bytes()))
    assert job["result"]["imported"] >= 1, job
    assert (await games(client))["Epsilon (USA)"]["owned"]


async def test_romset_list_reports_size_on_disk(client, lib):
    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    assert (await client.get("/api/romsets")).json()[0]["size_on_disk"] == 0
    await upload(client, ("a.gba", ALPHA))
    stored = lib / GBA / "Alpha (USA).zip"
    assert (await client.get("/api/romsets")).json()[0]["size_on_disk"] == stored.stat().st_size


async def test_good_dump_replaces_file_left_by_a_dat_update(client, lib):
    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    await upload(client, ("a.gba", ALPHA))
    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", BETA)]}, version="2"))
    job = await upload(client, ("b.gba", BETA))
    assert job["result"]["imported"] == 1, job
    assert (await games(client))["Alpha (USA)"]["owned"]
    with zipfile.ZipFile(lib / GBA / "Alpha (USA).zip") as z:
        assert z.read("Alpha (USA).gba") == BETA
    recycled = [p for p in (lib / RECYCLE_DIR_NAME).rglob("*") if p.is_file()]
    assert len(recycled) == 1  # the old dump, in the recycle bin


def test_sheet_has_tracks():
    from romarr.files.chd import sheet_has_tracks

    assert sheet_has_tracks("a.cue", b'FILE "a.bin" BINARY\r\n  TRACK 01 MODE2/2352\r\n')
    assert not sheet_has_tracks("a.cue", b"cue")
    assert sheet_has_tracks("a.gdi", b"3\n1 0 4 2352 track01.bin 0\n")
    assert not sheet_has_tracks("a.gdi", b"0\n")


async def test_inode_numbers_above_bigint_range(client, lib, monkeypatch):
    # Some filesystems (mergerfs, ZFS, network shares) report inode numbers above 2^63.
    import os as _os

    from romarr.files import ops

    real = ops.file_id

    def huge(st):
        fake = _os.stat_result((st.st_mode, st.st_ino + 2**63 + 5, *tuple(st)[2:]))
        return real(fake)

    monkeypatch.setattr(ops, "file_id", huge)
    await add_dat(client, make_dat(GBA, {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)]}))
    job = await upload(client, ("a.gba", ALPHA))
    assert job["result"]["games"] == 1 and job["result"]["failed"] == 0, job["result"]
    assert (await games(client))["Alpha (USA)"]["owned"]


async def test_damaged_archive_fails_alone(client, lib):
    await add_dat(
        client,
        make_dat(
            GBA,
            {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)], "Beta (USA)": [("Beta (USA).gba", BETA)]},
        ),
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Beta (USA).gba", BETA)
    data = bytearray(buf.getvalue())
    start = 30 + len("Beta (USA).gba")  # compressed data follows the local header
    data[start : start + 16] = b"\xff" * 16

    job = await upload(client, ("broken.zip", bytes(data)), ("alpha.gba", ALPHA))
    assert job["result"]["imported"] == 1 and job["result"]["failed"] == 1
    history = (await client.get("/api/import/history")).json()["items"]
    failed = [e for e in history if e["result"] == "failed"]
    assert [e["name"] for e in failed] == ["broken.zip"]
    assert failed[0]["message"]


async def test_unmatched_filters_summary_and_bulk(client, lib, tmp_path):
    old = tmp_path / "old"
    (old / "hacks").mkdir(parents=True)
    (old / "other").mkdir()
    for i in range(3):
        (old / "hacks" / f"hack {i}.gba").write_bytes(blob(f"hack{i}"))
    (old / "other" / "thing.bin").write_bytes(blob("thing"))
    (old / "other" / "readme.txt").write_bytes(b"not a rom")
    (old / "other" / "cover.jpg").write_bytes(blob("cover"))
    for p in old.rglob("*"):
        os.utime(p, (time.time() - 120,) * 2)
    settings = (await client.get("/api/settings")).json()
    settings["import_folders"] = [{"path": str(old), "after": "leave"}]
    assert (await client.put("/api/settings", json=settings)).status_code == 200
    assert (await client.post("/api/import/scan")).status_code == 202
    await run_queued_jobs()

    s = (await client.get("/api/unmatched/summary")).json()
    assert s["total"] == 4  # junk (readme, cover) is never queued
    assert {f["key"]: f["count"] for f in s["folders"]} == {
        str(old / "hacks"): 3,
        str(old / "other"): 1,
    }
    assert {e["key"]: e["count"] for e in s["extensions"]} == {".gba": 3, ".bin": 1}
    assert [c["key"] for c in s["sources"]] == ["import_folder"]

    page = (await client.get("/api/unmatched", params={"folder": str(old / "hacks")})).json()
    assert page["total"] == 3
    page = (await client.get("/api/unmatched", params={"folder": str(old)})).json()
    assert page["total"] == 4  # subfolders included
    assert (await client.get("/api/unmatched", params={"q": "thing"})).json()["total"] == 1
    assert (await client.get("/api/unmatched", params={"ext": ".bin"})).json()["total"] == 1

    body = {"action": "ignore", "filter": {"folder": str(old / "hacks")}}
    assert (await client.post("/api/unmatched/bulk", json=body)).json() == {"count": 3}
    assert (await client.get("/api/unmatched")).json()["total"] == 1
    body = {"action": "forget", "filter": {"status": "ignored"}}
    assert (await client.post("/api/unmatched/bulk", json=body)).json() == {"count": 3}
    assert (old / "hacks" / "hack 0.gba").exists()  # forgetting leaves the file alone

    thing = (await client.get("/api/unmatched")).json()["items"][0]
    body = {"action": "delete", "ids": [thing["id"]]}
    assert (await client.post("/api/unmatched/bulk", json=body)).json() == {"count": 1}
    assert not (old / "other" / "thing.bin").exists()
    assert (await client.get("/api/unmatched/summary")).json()["total"] == 0


async def test_files_are_imported_one_at_a_time(client, lib, monkeypatch):
    from romarr.importing.pipeline import Importer
    from romarr.models import ImportEvent

    await add_dat(
        client,
        make_dat(
            GBA,
            {"Alpha (USA)": [("Alpha (USA).gba", ALPHA)], "Beta (USA)": [("Beta (USA).gba", BETA)]},
        ),
    )
    steps: list[str] = []
    original_hash, original_import = Importer._hash, Importer._import_game

    async def hash_spy(self, session, c):
        steps.append(f"read {c.name}")
        return await original_hash(self, session, c)

    async def import_spy(self, session, game_id, matches):
        async with get_sessionmaker()() as s:
            recorded = sorted(await s.scalars(select(ImportEvent.name)))
        steps.append(f"place {matches[0][1].name} after {recorded}")
        await original_import(self, session, game_id, matches)

    monkeypatch.setattr(Importer, "_hash", hash_spy)
    monkeypatch.setattr(Importer, "_import_game", import_spy)
    job = await upload(client, ("alpha.gba", ALPHA), ("beta.gba", BETA), ("junk.bin", blob("x")))
    assert job["result"]["imported"] == 2
    assert steps == [
        "read alpha.gba",
        "place alpha.gba after []",
        "read beta.gba",
        "place beta.gba after ['alpha.gba']",
        "read junk.bin",
    ]
