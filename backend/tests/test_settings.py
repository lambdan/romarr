async def test_defaults(client):
    response = await client.get("/api/settings")
    assert response.status_code == 200
    assert response.json() == {
        "worker_concurrency": 2,
        "import_folders": [{"path": "/import", "after": "leave", "move_to": None}],
        "import_scan_minutes": 1,
        "region_priority": ["USA", "World", "Europe", "Japan"],
        "language_priority": ["En"],
        "recycle_bin_days": 7,
        "verify_interval_days": 90,
        "verify_every_minutes": 5,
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
