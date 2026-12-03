"""ESF (CAAB) reader/patcher tests, including LZMA-compressed startpos files."""

from __future__ import annotations

import lzma
import struct
from pathlib import Path

import pytest

from rome_pack.esf import (
    EsfDocument,
    EsfError,
    EsfFile,
    encode_cauleb128,
    faction_economics,
    read_cauleb128,
)
from rome_pack.packfile import PackFile, write_pack
from rome_pack.session import Session

REAL_PACK = Path.home() / (
    "Library/Application Support/Steam/steamapps/common/Total War Rome II/"
    "TotalWarRome2Data/data/_wotgpatch20.pack"
)
STARTPOS = "campaigns\\main_rome\\startpos.esf"

NAMES = [
    "ROOT", "CAMPAIGN_ENV", "FACTION_ARRAY", "FACTION", "FACTION_ECONOMICS",
    "COMPRESSED_DATA", "COMPRESSED_DATA_INFO",
]
ASCII = {0: "rom_rome", 1: "rom_carthage"}


def name_index(name: str) -> int:
    return NAMES.index(name)


def record(name: str, body: bytes) -> bytes:
    """Non-optimized, non-nested record: marker, u16 name, u8 version, size, body."""
    return bytes([0xA0]) + struct.pack("<HB", name_index(name), 0) + encode_cauleb128(len(body)) + body


def nested_record(name: str, entries: list[bytes]) -> bytes:
    groups = b"".join(encode_cauleb128(len(e)) + e for e in entries)
    return (
        bytes([0xE0]) + struct.pack("<HB", name_index(name), 0)
        + encode_cauleb128(len(groups)) + encode_cauleb128(len(entries)) + groups
    )


def i32_24(value: int) -> bytes:
    return bytes([0x1C]) + value.to_bytes(3, "big", signed=True)


def ascii_ref(idx: int) -> bytes:
    return bytes([0x0F]) + struct.pack("<I", idx)


def u8_array(payload: bytes) -> bytes:
    return bytes([0x46]) + encode_cauleb128(len(payload)) + payload


def esf_bytes(root_body: bytes) -> bytes:
    root = record("ROOT", root_body)
    tables = struct.pack("<H", len(NAMES))
    for n in NAMES:
        raw = n.encode()
        tables += struct.pack("<H", len(raw)) + raw
    tables += struct.pack("<I", 0)  # no UTF-16 strings
    tables += struct.pack("<I", len(ASCII))
    for idx, text in ASCII.items():
        raw = text.encode()
        tables += struct.pack("<H", len(raw)) + raw + struct.pack("<I", idx)
    header = b"\xCA\xAB\x00\x00" + struct.pack("<3I", 0, 0, 16 + len(root))
    return header + root + tables


def faction(key_idx: int, treasury: int) -> bytes:
    economics = record("FACTION_ECONOMICS", i32_24(treasury) + bytes([0x1A, 5]))
    return record("FACTION", ascii_ref(key_idx) + economics)


def campaign_body() -> bytes:
    factions = nested_record("FACTION_ARRAY", [faction(0, 60000), faction(1, 40000)])
    return bytes([0x19]) + record("CAMPAIGN_ENV", factions)  # i32 zero outside CAMPAIGN_ENV


def compressed_esf(inner: bytes) -> bytes:
    packed = lzma.compress(
        inner,
        format=lzma.FORMAT_ALONE,
        filters=[{"id": lzma.FILTER_LZMA1, "preset": 3, "dict_size": 0x400000}],
    )
    info = record("COMPRESSED_DATA_INFO", bytes([0x08]) + struct.pack("<I", len(inner)) + u8_array(packed[:5]))
    return esf_bytes(record("COMPRESSED_DATA", u8_array(packed[13:]) + info))


def test_cauleb128_round_trip_and_padding() -> None:
    for value in (0, 1, 127, 128, 300, 2**21, 0xFFFFFFFF):
        assert read_cauleb128(encode_cauleb128(value), 0) == (value, len(encode_cauleb128(value)))
    padded = encode_cauleb128(5, padding=3)
    assert padded == b"\x80\x80\x05"
    assert read_cauleb128(padded, 0) == (5, 3)


def test_faction_economics_and_in_place_edit() -> None:
    doc = EsfDocument(esf_bytes(campaign_body()))
    assert not doc.compressed
    rows = faction_economics(doc.view)
    assert [(r["faction"], r["treasury"]) for r in rows] == [("rom_rome", 60000), ("rom_carthage", 40000)]

    doc.set_value(rows[0]["treasury_offset"], "250000")
    reopened = EsfDocument(doc.to_bytes())
    assert [r["treasury"] for r in faction_economics(reopened.view)] == [250000, 40000]


def test_width_growth_rewrites_enclosing_sizes() -> None:
    doc = EsfDocument(esf_bytes(campaign_body()))
    economics = doc.view.find_records("FACTION_ECONOMICS")[1]["offset"]
    small = doc.view.children(economics)["groups"][0][1]
    assert small["value"] == 5

    doc.set_value(small["offset"], 70000)  # i32 byte form grows to the 24-bit form
    data = doc.to_bytes()
    esf = EsfFile(data)
    economics = esf.find_records("FACTION_ECONOMICS")[1]["offset"]
    assert esf.children(economics)["groups"][0][1]["value"] == 70000
    assert esf.record_names == NAMES
    assert [r["treasury"] for r in faction_economics(esf)] == [60000, 40000]


def test_coord_edit_keeps_width() -> None:
    body = bytes([0x0C]) + struct.pack("<2f", 1.5, -2.25)
    doc = EsfDocument(esf_bytes(body))
    offset = doc.view.read_record(doc.view.root_offset).content_start
    doc.set_value(offset, "10.0, 20.5")
    value = EsfFile(doc.to_bytes()).scalar_value(offset)
    assert value == pytest.approx([10.0, 20.5])


def test_rejects_non_numeric_and_out_of_range_values() -> None:
    doc = EsfDocument(esf_bytes(campaign_body()))
    offset = faction_economics(doc.view)[0]["treasury_offset"]
    with pytest.raises((EsfError, ValueError)):
        doc.set_value(offset, "lots")
    with pytest.raises(EsfError):
        doc.set_value(offset, 2**40)
    assert not doc.dirty


def test_compressed_startpos_edit_round_trip() -> None:
    inner = esf_bytes(campaign_body())
    doc = EsfDocument(compressed_esf(inner))
    assert doc.compressed
    assert doc.view.data == inner

    rows = faction_economics(doc.view)
    doc.set_value(rows[1]["treasury_offset"], 999999)
    with pytest.raises(EsfError, match="CAMPAIGN_ENV"):
        doc.set_value(doc.view.read_record(doc.view.root_offset).content_start, 1)

    reopened = EsfDocument(doc.to_bytes())
    assert reopened.compressed
    assert [r["treasury"] for r in faction_economics(reopened.view)] == [60000, 999999]


def test_session_saves_edited_startpos_to_override(tmp_path: Path) -> None:
    original = compressed_esf(esf_bytes(campaign_body()))
    base = tmp_path / "base.pack"
    write_pack(base, {STARTPOS: original}, pack_type=3, timestamp=1)
    script = tmp_path / "user.script.txt"
    script.write_text('mod "base.pack";\n', encoding="utf-8")

    session = Session.open(base, user_script=script)
    assert session.open_file(STARTPOS).kind == "esf"
    rows = session.esf_factions(STARTPOS)
    session.esf_set_value(STARTPOS, rows[0]["treasury_offset"], 123456)
    session.save()

    assert PackFile(base).read_bytes(STARTPOS) == original
    saved = PackFile(tmp_path / "wotg_mac_edit.pack").read_bytes(STARTPOS)
    assert [r["treasury"] for r in faction_economics(EsfDocument(saved).view)] == [123456, 40000]

    reopened = Session.open(base, user_script=script)
    assert reopened.esf_factions(STARTPOS)[0]["treasury"] == 123456


@pytest.mark.skipif(not REAL_PACK.is_file(), reason="Rome II WOTG pack not installed")
def test_real_startpos_factions() -> None:
    data = PackFile(REAL_PACK).read_bytes(STARTPOS)
    doc = EsfDocument(data)
    assert doc.compressed
    rows = faction_economics(doc.view)
    assert len(rows) > 100
    assert rows[0]["faction"] == "rom_rome"
    assert isinstance(rows[0]["treasury"], int)
