from pathlib import Path

from romarr.libraries import TMP_DIR_NAME, check_library_path


async def test_create_list_delete(client, tmp_path):
    response = await client.post("/api/libraries", json={"name": "Retro", "path": str(tmp_path)})
    assert response.status_code == 201, response.text
    library = response.json()
    assert library["path"] == str(tmp_path.resolve())
    assert library["check"]["exists"] is True
    assert library["check"]["writable"] is True
    assert library["check"]["hardlinks"] is True
    assert library["check"]["free_bytes"] > 0

    listed = (await client.get("/api/libraries")).json()
    assert [lib["name"] for lib in listed] == ["Retro"]

    assert (await client.delete(f"/api/libraries/{library['id']}")).status_code == 204
    assert (await client.get("/api/libraries")).json() == []
    assert tmp_path.is_dir(), "deleting a library must not touch the folder"


async def test_rejects_relative_and_missing_paths(client, tmp_path):
    relative = await client.post("/api/libraries", json={"name": "A", "path": "roms"})
    assert relative.status_code == 400
    missing = await client.post(
        "/api/libraries", json={"name": "A", "path": str(tmp_path / "nope")}
    )
    assert missing.status_code == 400


async def test_rejects_duplicate_name_and_nested_paths(client, tmp_path):
    (tmp_path / "a" / "inner").mkdir(parents=True)
    (tmp_path / "b").mkdir()
    ok = await client.post("/api/libraries", json={"name": "A", "path": str(tmp_path / "a")})
    assert ok.status_code == 201

    same_name = await client.post("/api/libraries", json={"name": "a", "path": str(tmp_path / "b")})
    assert same_name.status_code == 409

    nested = await client.post(
        "/api/libraries", json={"name": "Inner", "path": str(tmp_path / "a" / "inner")}
    )
    assert nested.status_code == 400

    parent = await client.post("/api/libraries", json={"name": "Parent", "path": str(tmp_path)})
    assert parent.status_code == 400


def test_check_leaves_no_temp_files(tmp_path: Path):
    check_library_path(tmp_path)
    assert not (tmp_path / TMP_DIR_NAME).exists()
    assert list(tmp_path.iterdir()) == []


def test_check_missing_folder(tmp_path: Path):
    result = check_library_path(tmp_path / "missing")
    assert result["exists"] is False
    assert result["hardlinks"] is None
