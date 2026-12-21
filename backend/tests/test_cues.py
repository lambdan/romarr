"""Cue sheets of renamed games, and tracks shared between regions."""

from conftest import run_queued_jobs
from romfactory import cd_image, cue_for, make_dat
from test_import import add_dat, games, upload

CD = "Test - CD"


def disc(game: str, *tracks: bytes) -> list[tuple[str, bytes]]:
    if len(tracks) == 1:
        return [(f"{game}.cue", cue_for(f"{game}.bin")), (f"{game}.bin", tracks[0])]
    names = [f"{game} (Track {n}).bin" for n in range(1, len(tracks) + 1)]
    cue = b"".join(
        cue_for(n).replace(b"TRACK 01", b"TRACK %02d" % i) for i, n in enumerate(names, 1)
    )
    return [(f"{game}.cue", cue), *zip(names, tracks, strict=True)]


async def test_cue_naming_the_bins_of_a_renamed_game(client, lib):
    pinball, golf = cd_image("pinball"), cd_image("golf")
    await add_dat(
        client,
        make_dat(
            CD,
            {
                "Pinball (World)": disc("Pinball (World)", pinball),
                "Golf (World)": disc("Golf (World)", golf),
            },
        ),
    )
    await client.patch("/api/romsets/1", json={"storage_format": "raw"})
    # Dumped when the games had other names: the cues name the old bin names (one with
    # LF line endings too). The bins still match.
    await upload(
        client,
        ("Pinball (USA, Europe).cue", cue_for("Pinball (USA, Europe).bin")),
        ("Pinball (USA, Europe).bin", pinball),
        ("Golf (USA).cue", cue_for("Golf (USA).bin").replace(b"\r\n", b"\n")),
        ("Golf (USA).bin", golf),
    )
    found = await games(client)
    assert found["Pinball (World)"]["owned"] and found["Golf (World)"]["owned"]
    cue = lib / CD / "Pinball (World)" / "Pinball (World).cue"
    assert cue.read_bytes() == cue_for("Pinball (World).bin")


async def test_cue_of_another_game_is_left_alone(client, lib):
    pinball, other = cd_image("pinball"), cd_image("other")
    await add_dat(client, make_dat(CD, {"Pinball (World)": disc("Pinball (World)", pinball)}))
    await client.patch("/api/romsets/1", json={"storage_format": "raw"})
    # The cue names a bin that is no part of the game: nothing to fix.
    await upload(
        client, ("Mix.cue", cue_for("Mix.bin")), ("Mix.bin", other), ("Pinball.bin", pinball)
    )
    assert (await games(client))["Pinball (World)"]["partial"]


async def test_shared_track_starts_no_other_region(client, lib):
    audio = cd_image("audio", 50)
    usa = disc("Castle (USA)", cd_image("castle-usa"), audio)
    eur = disc("Castle (Europe)", cd_image("castle-eur"), audio)
    await add_dat(client, make_dat(CD, {"Castle (USA)": usa, "Castle (Europe)": eur}))
    await client.patch("/api/romsets/1", json={"storage_format": "raw"})
    await upload(client, *usa)
    found = await games(client)
    assert found["Castle (USA)"]["owned"]
    assert not found["Castle (Europe)"]["partial"]
    assert not (lib / CD / "Castle (Europe)").exists()


async def test_library_scan_forgets_partial_games_of_shared_tracks(client, lib):
    audio = cd_image("audio", 50)
    usa = disc("Castle (USA)", cd_image("castle-usa"), audio)
    eur = disc("Castle (Europe)", cd_image("castle-eur"), audio)
    await add_dat(client, make_dat(CD, {"Castle (USA)": usa, "Castle (Europe)": eur}))
    await client.patch("/api/romsets/1", json={"storage_format": "raw"})
    # The shared track alone can't tell the regions apart: both start.
    await upload(client, ("track2.bin", audio))
    found = await games(client)
    assert found["Castle (USA)"]["partial"] and found["Castle (Europe)"]["partial"]
    await upload(client, *usa[:2])
    assert (await games(client))["Castle (USA)"]["owned"]

    r = await client.post("/api/romsets/1/scan")
    await run_queued_jobs()
    job = (await client.get(f"/api/jobs/{r.json()['id']}")).json()
    assert job["status"] == "succeeded" and job["result"]["cleared"] == 1, job
    found = await games(client)
    assert found["Castle (USA)"]["owned"] and not found["Castle (Europe)"]["partial"]
    assert (lib / CD / "Castle (USA)" / "Castle (USA) (Track 2).bin").read_bytes() == audio


async def sheet_count() -> int:
    from sqlalchemy import func, select

    from romarr.db import get_sessionmaker
    from romarr.models import StoredSheet

    async with get_sessionmaker()() as session:
        return await session.scalar(select(func.count()).select_from(StoredSheet))


async def test_lone_cue_waits_in_the_cue_store(client, lib):
    image = cd_image("lone")
    game = disc("Lone (USA)", image)
    await add_dat(client, make_dat(CD, {"Lone (USA)": game}))
    await client.patch("/api/romsets/1", json={"storage_format": "raw"})
    job = await upload(client, game[0])
    assert job["result"]["sheets"] == 1
    assert not (await games(client))["Lone (USA)"]["partial"]
    assert not (lib / CD).exists() or not any((lib / CD).iterdir())
    assert await sheet_count() == 1

    await upload(client, ("lone.bin", image))  # the bin alone: the cue comes from the store
    assert (await games(client))["Lone (USA)"]["owned"]
    assert (lib / CD / "Lone (USA)" / "Lone (USA).cue").read_bytes() == game[0][1]


async def test_fetch_cue_sheets_completes_games(client, lib, monkeypatch):
    import zipfile

    from romarr import redump

    image = cd_image("fetched")
    game = disc("Fetched (USA)", image)
    other = disc("Other (USA)", cd_image("other"))
    await add_dat(client, make_dat(CD, {"Fetched (USA)": game, "Other (USA)": other}))
    await client.patch("/api/romsets/1", json={"storage_format": "raw"})
    await upload(client, ("fetched.bin", image))
    assert (await games(client))["Fetched (USA)"]["partial"]

    def download_pack(code, name, dest):
        assert code == "TCD" and name == CD
        with zipfile.ZipFile(dest, "w") as zf:
            for n, data in (game[0], other[0], ("Elsewhere.cue", cue_for("Elsewhere.bin"))):
                zf.writestr(f"{CD}/{n}", data)

    monkeypatch.setattr(redump, "find_code", lambda name: "TCD")
    monkeypatch.setattr(redump, "download_pack", download_pack)
    r = await client.post("/api/romsets/1/cues")
    assert r.status_code == 202
    await run_queued_jobs()
    job = (await client.get(f"/api/jobs/{r.json()['id']}")).json()
    assert job["status"] == "succeeded", job
    assert job["result"] == {"sheets": 2, "new": 2, "completed": 1}
    found = await games(client)
    assert found["Fetched (USA)"]["owned"] and not found["Other (USA)"]["partial"]


def test_redump_codes_from_the_downloads_page():
    from romarr import redump

    html = """<tr><td>Sony PlayStation</td><td><a href="/datfile/PSX">Datfile</a>
    <a href="/cues/PSX">Cuesheets</a></td></tr><tr><td>BD-Video</td><td>
    <a href="/datfile/BD-VIDEO">Datfile</a></td></tr><tr><td>NEC PC Engine CD &amp; TurboGrafx CD</td>
    <td><a href="/cues/PCE">Cuesheets</a></td></tr>"""
    codes = redump.cue_codes(html)
    assert codes == {"sonyplaystation": "PSX", "necpcenginecdturbografxcd": "PCE"}
    assert codes[redump._key("Sony - PlayStation")] == "PSX"
    assert codes[redump._key("NEC - PC Engine CD & TurboGrafx CD")] == "PCE"


async def test_library_scan_moves_cue_only_partial_games_to_the_store(client, lib):
    game = disc("Pair (USA)", cd_image("pair-1"), cd_image("pair-2"))
    await add_dat(client, make_dat(CD, {"Pair (USA)": game}))
    await client.patch("/api/romsets/1", json={"storage_format": "raw"})
    await upload(client, game[0], game[1])
    folder = lib / CD / "Pair (USA)"
    (folder / game[1][0]).unlink()  # deleted by hand: only the cue is left

    r = await client.post("/api/romsets/1/scan")
    await run_queued_jobs()
    job = (await client.get(f"/api/jobs/{r.json()['id']}")).json()
    assert job["status"] == "succeeded" and job["result"]["cleared"] == 1, job
    assert not (await games(client))["Pair (USA)"]["partial"]
    assert not folder.exists()
    assert await sheet_count() == 1
