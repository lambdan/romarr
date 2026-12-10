async def test_defaults(client):
    response = await client.get("/api/settings")
    assert response.status_code == 200
    assert response.json() == {"worker_concurrency": 2}


async def test_save_and_load(client):
    response = await client.put("/api/settings", json={"worker_concurrency": 4})
    assert response.status_code == 200
    assert (await client.get("/api/settings")).json()["worker_concurrency"] == 4


async def test_rejects_invalid_value(client):
    response = await client.put("/api/settings", json={"worker_concurrency": 0})
    assert response.status_code == 422
    assert (await client.get("/api/settings")).json()["worker_concurrency"] == 2
