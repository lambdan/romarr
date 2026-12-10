import httpx

from romarr.config import get_config
from romarr.main import create_app


async def test_serves_spa_and_blocks_traversal(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("<html>app</html>")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app.js").write_text("console.log(1)")
    monkeypatch.setattr(get_config(), "static_dir", tmp_path)

    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/")).text == "<html>app</html>"
        assert (await client.get("/settings")).text == "<html>app</html>"
        assert (await client.get("/assets/app.js")).text == "console.log(1)"
        assert (await client.get("/api/unknown")).status_code == 404
        traversal = await client.get("/..%2F..%2Fetc%2Fpasswd")
        assert traversal.text == "<html>app</html>"
