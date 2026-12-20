async def test_defaults(client):
    response = await client.get("/api/settings")
    assert response.status_code == 200
    assert response.json() == {
        "worker_concurrency": 2,
        "import_folders": [
            {
                "path": "/import",
                "after": "leave",
                "move_to": None,
                "unmatched": "leave",
                "unmatched_to": None,
            }
        ],
        "import_scan_minutes": 1,
        "region_priority": ["USA", "World", "Europe", "Japan"],
        "language_priority": ["En"],
        "recycle_bin_days": 7,
        "verify_interval_days": 90,
        "verify_every_minutes": 5,
        "cover_art_online": False,
        "cover_art_folder": None,
        "backup_keep": 7,
    }


async def test_save_and_load(client):
    response = await client.put("/api/settings", json={"worker_concurrency": 4})
    assert response.status_code == 200
    assert (await client.get("/api/settings")).json()["worker_concurrency"] == 4


async def test_rejects_invalid_value(client):
    response = await client.put("/api/settings", json={"worker_concurrency": 0})
    assert response.status_code == 422
    assert (await client.get("/api/settings")).json()["worker_concurrency"] == 2


async def test_first_start_adds_roms_folder_as_library(client, tmp_path):
    from romarr.db import get_sessionmaker
    from romarr.libraries import create_default_library

    async with get_sessionmaker()() as session:
        assert await create_default_library(session, tmp_path)
    libs = (await client.get("/api/libraries")).json()
    assert [(lib["name"], lib["path"]) for lib in libs] == [("ROMs", str(tmp_path))]
    await client.delete(f"/api/libraries/{libs[0]['id']}")
    async with get_sessionmaker()() as session:
        assert not await create_default_library(session, tmp_path)  # only ever once
    assert (await client.get("/api/libraries")).json() == []
