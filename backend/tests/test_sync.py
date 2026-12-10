import asyncio
import json
import urllib.parse

import pytest
from romfactory import blob, make_dat
from test_import import GBA, add_dat, upload

from romarr import sync_client
from romarr.sync_client import SyncError

ROMS = {
    "Alpha (USA)": blob("s-alpha"),
    "Alpha (Europe)": blob("s-alpha-eu"),
    "Beta (Japan)": blob("s-beta"),
}


class InProcessApi:
    """The client's Api, but talking to the test app on the main event loop."""

    def __init__(self, client, loop):
        self.client, self.loop, self.server = client, loop, "http://test"

    def _call(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result()

    def json(self, path, method="GET"):
        r = self._call(self.client.request(method, path, json={} if method == "POST" else None))
        assert r.status_code < 400, r.text
        return r.json()

    def download(self, profile_id, rel, dest, sha1):
        q = urllib.parse.urlencode({"path": rel})
        r = self._call(self.client.get(f"/api/sync/{profile_id}/file?{q}"))
        assert r.status_code == 200, r.text
        with open(dest, "wb") as fh:
            fh.write(r.content)


@pytest.fixture
async def profile(client, lib):
    await add_dat(client, make_dat(GBA, {n: [(f"{n}.gba", d)] for n, d in ROMS.items()}))
    await upload(client, *[(f"{n}.gba", d) for n, d in ROMS.items()])
    r = await client.post(
        "/api/sync",
        json={"name": "Pocket", "source": {"romset_id": 1}, "options": {"preset": "pocket"}},
    )
    assert r.status_code == 201, r.text
    return r.json()


async def run_sync(client, profile_id, target, dry_run=False):
    api = InProcessApi(client, asyncio.get_running_loop())
    lines = []
    result = await asyncio.to_thread(
        sync_client.sync, api, profile_id, str(target), dry_run, lines.append
    )
    return result, lines


async def test_sync_writes_then_leaves_other_files_alone(client, profile, tmp_path):
    card = tmp_path / "sdcard"
    folder = card / "Assets" / "gba" / "common"

    result, lines = await run_sync(client, profile["id"], card, dry_run=True)
    assert result["written"] == 0 and not card.exists()
    assert "would copy  Assets/gba/common/Alpha (USA).gba" in lines

    result, _ = await run_sync(client, profile["id"], card)
    assert result["written"] == 3
    assert (folder / "Beta (Japan).gba").read_bytes() == ROMS["Beta (Japan)"]
    manifest = json.loads((card / ".romarr" / "manifest.json").read_text())
    assert manifest["profile_name"] == "Pocket" and len(manifest["files"]) == 3
    assert (await client.get("/api/sync")).json()[0]["last_synced_at"]

    # Saves and the user's own files are never touched; nothing to do the second time.
    (folder / "Alpha (USA).sav").write_bytes(b"save")
    result, _ = await run_sync(client, profile["id"], card)
    assert result == {"written": 0, "deleted": 0, "conflicts": 0}

    # 1G1R drops two games: the untouched one is deleted, the one the user changed stays.
    (folder / "Alpha (Europe).gba").write_bytes(b"my edited copy")
    await client.put(
        f"/api/sync/{profile['id']}",
        json={
            "name": "Pocket",
            "source": {"romset_id": 1},
            "options": {"preset": "pocket", "one_g1r": True},
        },
    )
    (folder / "Beta (Japan).gba").unlink()
    result, _ = await run_sync(client, profile["id"], card)
    assert sorted(p.name for p in folder.iterdir()) == [
        "Alpha (Europe).gba",  # changed by the user: kept
        "Alpha (USA).gba",
        "Alpha (USA).sav",
        "Beta (Japan).gba",  # deleted by hand, still wanted: copied again
    ]
    manifest = json.loads((card / ".romarr" / "manifest.json").read_text())
    assert sorted(manifest["files"]) == [
        "Assets/gba/common/Alpha (USA).gba",
        "Assets/gba/common/Beta (Japan).gba",
    ]


async def test_conflicting_file_is_skipped_and_identical_one_adopted(client, profile, tmp_path):
    card = tmp_path / "card"
    folder = card / "Assets" / "gba" / "common"
    folder.mkdir(parents=True)
    (folder / "Alpha (USA).gba").write_bytes(b"not the game")
    (folder / "Beta (Japan).gba").write_bytes(ROMS["Beta (Japan)"])
    result, lines = await run_sync(client, profile["id"], card)
    assert result == {"written": 1, "deleted": 0, "conflicts": 1}
    assert (folder / "Alpha (USA).gba").read_bytes() == b"not the game"
    assert any("Skipped" in line and "Alpha (USA)" in line for line in lines)
    manifest = json.loads((card / ".romarr" / "manifest.json").read_text())
    assert "Assets/gba/common/Beta (Japan).gba" in manifest["files"]  # adopted


async def test_folder_of_another_profile_is_refused(client, profile, tmp_path):
    other = (
        await client.post("/api/sync", json={"name": "Other", "source": {"romset_id": 1}})
    ).json()
    await run_sync(client, profile["id"], tmp_path / "c")
    with pytest.raises(SyncError, match="another profile"):
        await run_sync(client, other["id"], tmp_path / "c")


async def test_profile_validation_and_client_download(client, profile):
    r = await client.post(
        "/api/sync", json={"name": "Zips", "source": {"romset_id": 1}, "options": {"format": "zip"}}
    )
    assert r.status_code == 400
    assert (
        await client.post("/api/sync", json={"name": "pocket", "source": {"romset_id": 1}})
    ).status_code == 409
    r = await client.get("/api/sync/client/romarr-sync.py")
    assert r.status_code == 200 and b"def sync(" in r.content


def test_unsafe_paths_are_refused(tmp_path):
    for bad in ("../x", "/etc/passwd", "a/../../b", ".romarr/manifest.json"):
        with pytest.raises(SyncError):
            sync_client.safe_path(str(tmp_path), bad)
