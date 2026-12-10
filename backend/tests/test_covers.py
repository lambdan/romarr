from romfactory import blob, make_dat
from test_import import GBA, add_dat

from romarr import covers

PNG = b"\x89PNG\r\n\x1a\nfake"


async def setup(client, lib):
    await add_dat(client, make_dat(GBA, {"Mario & Luigi (USA)": [("m.gba", blob("ml"))]}))
    return (await client.get("/api/romsets/1/games")).json()["items"][0]["id"]


async def test_cover_art_is_off_by_default(client, lib, monkeypatch):
    gid = await setup(client, lib)
    monkeypatch.setattr(
        covers, "_download", lambda url, dest: (_ for _ in ()).throw(AssertionError(url))
    )
    assert (await client.get(f"/api/games/{gid}/cover")).status_code == 404


async def test_local_thumbnails_folder(client, lib, tmp_path):
    gid = await setup(client, lib)
    folder = tmp_path / "thumbs"
    img = folder / GBA / "Named_Boxarts" / "Mario _ Luigi (USA).png"
    img.parent.mkdir(parents=True)
    img.write_bytes(PNG)
    settings = (await client.get("/api/settings")).json()
    await client.put("/api/settings", json={**settings, "cover_art_folder": str(folder)})
    r = await client.get(f"/api/games/{gid}/cover")
    assert r.status_code == 200 and r.content == PNG


async def test_online_fetch_is_cached_and_misses_remembered(client, lib, monkeypatch):
    gid = await setup(client, lib)
    settings = (await client.get("/api/settings")).json()
    await client.put("/api/settings", json={**settings, "cover_art_online": True})
    urls = []

    def fake_download(url, dest):
        urls.append(url)
        if "Named_Boxarts" not in url:
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(PNG)
        return True

    monkeypatch.setattr(covers, "_download", fake_download)
    assert (await client.get(f"/api/games/{gid}/cover")).content == PNG
    assert urls == [
        "https://raw.githubusercontent.com/libretro-thumbnails/Nintendo_-_Game_Boy_Advance/master/Named_Boxarts/Mario%20_%20Luigi%20%28USA%29.png"
    ]
    assert (await client.get(f"/api/games/{gid}/cover")).status_code == 200
    assert len(urls) == 1  # cached

    assert (await client.get(f"/api/games/{gid}/cover?kind=snap")).status_code == 404
    assert (await client.get(f"/api/games/{gid}/cover?kind=snap")).status_code == 404
    assert len(urls) == 2  # the miss is remembered


def test_git_symlinks_are_followed(tmp_path, monkeypatch):
    pages = {
        "https://x/Named_Boxarts/Disc%201.png": b"Game.png",
        "https://x/Named_Boxarts/Game.png": PNG,
    }
    monkeypatch.setattr(covers, "_get", lambda url: pages.get(url))
    dest = tmp_path / "out.png"
    assert covers._download("https://x/Named_Boxarts/Disc%201.png", dest)
    assert dest.read_bytes() == PNG
    monkeypatch.setattr(covers, "_get", lambda url: b"loop.png")
    assert not covers._download("https://x/Named_Boxarts/loop.png", dest)
