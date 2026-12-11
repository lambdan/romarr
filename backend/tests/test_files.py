import shutil
import struct
import zipfile
from datetime import UTC, datetime, timedelta

import pytest
from romfactory import blob

from romarr.files import archives
from romarr.files.hashing import Hashes, hash_file
from romarr.files.headers import detect_header
from romarr.files.ops import RECYCLE_DIR_NAME, RECYCLE_STAMP, purge_recycle_bin, recycle
from romarr.files.torrentzip import ZipMember, write_torrentzip


def test_hashes_known_values(tmp_path):
    p = tmp_path / "a.bin"
    p.write_bytes(b"hello world")
    h = hash_file(p)
    assert h.full.crc32 == "0d4a1185"
    assert h.full.md5 == "5eb63bbbe01eeed093cb22bb8f5acdc3"
    assert h.full.sha1 == "2aae6c35c94fcfb415dbe95f408b9ce91ee846ed"
    assert h.headerless is None
    assert Hashes.from_json(h.to_json()) == h


def test_headered_nes_has_headerless_hashes(tmp_path):
    body = blob("nes", 16384)
    p = tmp_path / "game.nes"
    p.write_bytes(b"NES\x1a" + b"\0" * 12 + body)
    h = hash_file(p)
    assert h.header_skip == 16
    plain = tmp_path / "plain.bin"
    plain.write_bytes(body)
    assert h.headerless == hash_file(plain).full


def test_header_rules():
    assert detect_header(b"\x01ATARI7800" + b"\0" * 200, 4096) == 128
    assert detect_header(b"LYNX" + b"\0" * 100, 4096) == 64
    assert detect_header(b"\0" * 512, 1024 * 512 + 512, "game.smc") == 512
    assert detect_header(b"\0" * 512, 1024 * 512 + 512, "game.bin") == 0
    assert detect_header(b"NES\x1a", 10) == 0  # too small to have a header


def test_torrentzip_is_deterministic_and_valid(tmp_path):
    (tmp_path / "b.bin").write_bytes(blob("b"))
    (tmp_path / "A.bin").write_bytes(blob("a"))
    members = [ZipMember("b.bin", tmp_path / "b.bin"), ZipMember("A.bin", tmp_path / "A.bin")]
    write_torrentzip(tmp_path / "one.zip", members)
    write_torrentzip(tmp_path / "two.zip", list(reversed(members)))
    one = (tmp_path / "one.zip").read_bytes()
    assert one == (tmp_path / "two.zip").read_bytes()
    with zipfile.ZipFile(tmp_path / "one.zip") as zf:
        assert zf.testzip() is None
        assert [i.filename for i in zf.infolist()] == ["A.bin", "b.bin"]
        assert zf.read("b.bin") == blob("b")
        info = zf.infolist()[0]
        assert info.date_time == (1996, 12, 24, 23, 32, 0)
        assert zf.comment.startswith(b"TORRENTZIPPED-") and len(zf.comment) == 22
    # Local header: version 20, flags 2, deflate
    assert struct.unpack("<IHHH", one[:10]) == (0x04034B50, 20, 2, 8)


def test_zip_extraction_skips_unsafe_paths(tmp_path):
    archive = tmp_path / "in.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("ok/game.gba", b"good")
        zf.writestr("../evil.gba", b"bad")
        zf.writestr("/abs.gba", b"bad")
    out = archives.extract(archive, tmp_path / "out")
    assert [p.relative_to(tmp_path / "out").as_posix() for p in out] == ["ok/game.gba"]
    assert not (tmp_path / "evil.gba").exists()


@pytest.mark.skipif(not shutil.which("7z") and not shutil.which("7zz"), reason="needs 7-Zip")
def test_7z_extraction(tmp_path):
    import subprocess

    src = tmp_path / "src"
    src.mkdir()
    (src / "game.gba").write_bytes(blob("7z"))
    exe = shutil.which("7zz") or shutil.which("7z")
    subprocess.run([exe, "a", str(tmp_path / "in.7z"), str(src / "game.gba")], check=True,
                   capture_output=True)  # fmt: skip
    out = archives.extract(tmp_path / "in.7z", tmp_path / "out")
    assert [p.read_bytes() for p in out] == [blob("7z")]


def test_recycle_and_purge(tmp_path):
    (tmp_path / "Set" / "Game").mkdir(parents=True)
    f = tmp_path / "Set" / "Game" / "a.bin"
    f.write_bytes(b"x")
    moved = recycle(tmp_path, f)
    assert moved.read_bytes() == b"x"
    assert moved.is_relative_to(tmp_path / RECYCLE_DIR_NAME)
    assert not (tmp_path / "Set" / "Game").exists()  # empty game folder removed
    assert (tmp_path / "Set").exists()  # never the romset folder

    old = (datetime.now(UTC) - timedelta(days=10)).strftime(RECYCLE_STAMP)
    (tmp_path / RECYCLE_DIR_NAME / old).mkdir()
    assert purge_recycle_bin(tmp_path, 7) == 1
    assert purge_recycle_bin(tmp_path, 0 + 7) == 0
    assert moved.exists()


def test_int64_wraps_unsigned_inode_numbers():
    from romarr.files.ops import int64

    assert int64(5) == 5
    assert int64(2**63 - 1) == 2**63 - 1
    assert int64(2**63) == -(2**63)
    assert int64(10909034426237682772) == 10909034426237682772 - 2**64  # seen on mergerfs
    assert int64(2**64 - 1) == -1
