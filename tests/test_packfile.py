"""Tests for PFH4 streaming pack I/O."""

from __future__ import annotations

from pathlib import Path

import pytest

from rome_pack.packfile import PackFile, write_pack

REAL_PACK = Path.home() / (
    "Library/Application Support/Steam/steamapps/common/"
    "Total War Rome II/TotalWarRome2Data/data/_wotgpatch20.pack"
)


def test_write_and_read_roundtrip(tmp_path: Path) -> None:
    pack_path = tmp_path / "demo.pack"
    files = {
        "db\\demo_tables\\demo": b"hello-db",
        "text/db/hello.loc": b"\xff\xfeLOC",
        "scripts\\a.lua": b"-- lua\n",
    }
    write_pack(pack_path, files, pack_type=3, timestamp=12345)
    pack = PackFile(pack_path)
    assert pack.header.pack_type == 3
    assert pack.header.timestamp == 12345
    assert len(pack) == 3
    assert pack.read_bytes("db/demo_tables/demo") == b"hello-db"
    assert pack.read_bytes("text\\db\\hello.loc") == b"\xff\xfeLOC"
    assert pack.read_bytes("scripts/a.lua") == b"-- lua\n"
    hits = pack.search("demo")
    assert any(h.path.endswith("demo") for h in hits)


def test_rejects_bad_magic(tmp_path: Path) -> None:
    bad = tmp_path / "bad.pack"
    bad.write_bytes(b"XXXX" + b"\x00" * 24)
    with pytest.raises(ValueError, match="unsupported pack magic"):
        PackFile(bad)


@pytest.mark.skipif(not REAL_PACK.is_file(), reason="Rome II WOTG pack not installed")
def test_real_pack_index_only() -> None:
    pack = PackFile(REAL_PACK)
    assert pack.header.magic == b"PFH4"
    assert pack.header.pack_type == 3
    assert len(pack) == 63854
    # Opening must not require reading the whole payload; just check a few known files.
    sample = pack.read_bytes(
        "db\\_kv_experience_bonuses_tables\\bran_kv_experience_bonuses"
    )
    assert len(sample) == 307
    assert sample[:4] == bytes([0xFD, 0xFE, 0xFC, 0xFF])
    assert pack.read_bytes(
        "animations\\animation_fragments\\fauna_wolf_matched_combat_fragment.txt"
    ).startswith(b"version 1")
