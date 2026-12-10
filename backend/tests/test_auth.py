from romarr.auth import _cache


async def test_open_without_password_and_api_key_always_works(client):
    assert (await client.get("/api/auth/status")).json() == {
        "password_required": False,
        "logged_in": True,
    }
    assert (await client.get("/api/libraries")).status_code == 200
    key = (await client.get("/api/auth/key")).json()["api_key"]
    assert len(key) == 32
    assert (await client.get("/api/libraries", headers={"X-Api-Key": key})).status_code == 200


async def test_password_protects_the_api(client):
    key = (await client.get("/api/auth/key")).json()["api_key"]
    r = await client.post("/api/auth/password", json={"new": "hunter22"})
    assert r.json() == {"password_required": True, "logged_in": True}
    # The browser that set it stays logged in (cookie); others are not.
    assert (await client.get("/api/libraries")).status_code == 200
    client.cookies.clear()
    _cache.clear()
    assert (await client.get("/api/libraries")).status_code == 401
    assert (await client.get("/api/system/status")).status_code == 200  # health check stays open
    assert (await client.get("/api/auth/status")).json() == {
        "password_required": True,
        "logged_in": False,
    }

    # Scripts use the API key, in a header or the query string.
    assert (await client.get("/api/libraries", headers={"X-Api-Key": key})).status_code == 200
    assert (await client.get(f"/api/libraries?apikey={key}")).status_code == 200
    assert (await client.get("/api/libraries?apikey=wrong")).status_code == 401

    assert (await client.post("/api/auth/login", json={"password": "nope"})).status_code == 401
    assert (await client.post("/api/auth/login", json={"password": "hunter22"})).status_code == 200
    assert (await client.get("/api/libraries")).status_code == 200

    # Changing the password needs the current one; removing it opens things up again.
    assert (
        await client.post("/api/auth/password", json={"current": "x", "new": ""})
    ).status_code == 400
    r = await client.post("/api/auth/password", json={"current": "hunter22", "new": ""})
    assert r.json()["password_required"] is False
    client.cookies.clear()
    assert (await client.get("/api/libraries")).status_code == 200


async def test_regenerated_key_replaces_the_old_one(client):
    old = (await client.get("/api/auth/key")).json()["api_key"]
    new = (await client.post("/api/auth/key")).json()["api_key"]
    await client.post("/api/auth/password", json={"new": "secret!"})
    client.cookies.clear()
    assert (await client.get("/api/libraries", headers={"X-Api-Key": old})).status_code == 401
    assert (await client.get("/api/libraries", headers={"X-Api-Key": new})).status_code == 200


async def test_reset_password_command(client):
    from romarr.__main__ import _reset_password

    await client.post("/api/auth/password", json={"new": "forgotten"})
    client.cookies.clear()
    await _reset_password()
    _cache.clear()
    assert (await client.get("/api/libraries")).status_code == 200
