"""DB and loc codec tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from rome_pack.db import decode_db, encode_db, table_name_from_path
from rome_pack.loc import LocEntry, LocFile, decode_loc, encode_loc
from rome_pack.packfile import PackFile
from rome_pack.schema import load_schema

REAL_PACK = Path.home() / (
    "Library/Application Support/Steam/steamapps/common/"
    "Total War Rome II/TotalWarRome2Data/data/_wotgpatch20.pack"
)


def test_schema_loads() -> None:
    schema = load_schema()
    assert schema.version == 5
    assert "_kv_experience_bonuses_tables" in schema.definitions
    defs = schema.definitions_for("_kv_experience_bonuses_tables")
    assert defs[0].fields[0].field_type == "StringU8"


def test_loc_roundtrip_synthetic() -> None:
    loc = LocFile(
        version=1,
        entries=[
            LocEntry(key="unit_name", text="Hastati", tooltip=False),
            LocEntry(key="unit_desc", text="Roman infantry", tooltip=True),
        ],
    )
    encoded = encode_loc(loc)
    decoded = decode_loc(encoded)
    assert decoded.round_trip_ok
    assert decoded.entries[0].key == "unit_name"
    assert decoded.entries[1].tooltip is True


@pytest.mark.skipif(not REAL_PACK.is_file(), reason="Rome II WOTG pack not installed")
def test_real_db_and_loc_roundtrip() -> None:
    schema = load_schema()
    pack = PackFile(REAL_PACK)
    db_path = "db\\_kv_experience_bonuses_tables\\bran_kv_experience_bonuses"
    data = pack.read_bytes(db_path)
    result = decode_db(data, table_name_from_path(db_path), schema)
    assert result.table is not None
    assert result.table.round_trip_ok
    assert encode_db(result.table) == data
    assert result.table.rows[0][0] == "captured_key_building"

    for entry in pack.entries:
        if entry.path.endswith(".loc") and entry.size < 8000:
            loc = decode_loc(pack.read_bytes(entry.path))
            assert loc.round_trip_ok
            break
    else:
        pytest.fail("no small loc found")
