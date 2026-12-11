from romarr import __version__


async def test_status(client):
    response = await client.get("/api/system/status")
    assert response.status_code == 200
    body = response.json()
    assert body["version"] == __version__
    assert body["database_ok"] is True
    assert {t["name"] for t in body["tools"]} == {"chdman", "7-Zip", "xdelta3", "dolphin-tool"}
    assert {t["name"] for t in body["tools"] if t["optional"]} == {"dolphin-tool"}


async def test_unknown_api_path_is_404(client):
    assert (await client.get("/api/nope")).status_code == 404


async def test_detect_tool_finds_fallback_executable(monkeypatch):
    from romarr import tools

    monkeypatch.setitem(tools.TOOLS, "fake", ["definitely-missing-binary", "sh"])
    found = await tools.detect_tool("fake", ["-c", "echo 'fake 1.0'"])
    assert found["available"] is True
    assert found["path"].endswith("/sh")
    assert found["version"] == "fake 1.0"

    monkeypatch.setitem(tools.TOOLS, "gone", ["definitely-missing-binary"])
    assert (await tools.detect_tool("gone"))["available"] is False
