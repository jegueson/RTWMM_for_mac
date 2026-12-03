"""Session layering and save tests."""

from __future__ import annotations

from pathlib import Path

from rome_pack.db import decode_db, encode_db, table_name_from_path
from rome_pack.loc import LocEntry, LocFile, encode_loc
from rome_pack.packfile import PackFile, write_pack
from rome_pack.schema import load_schema
from rome_pack.session import Session


def _make_base_pack(tmp_path: Path) -> Path:
    schema = load_schema()
    # Build a tiny synthetic DB using schema definition.
    definition = schema.definitions_for("_kv_experience_bonuses_tables")[0]
    from rome_pack.db import DbTable

    table = DbTable(
        table_name="_kv_experience_bonuses_tables",
        version=0,
        mysterious_byte=True,
        guid="11111111-1111-1111-1111-111111111111",
        definition=definition,
        rows=[["alpha", 1.5], ["beta", 2.5]],
    )
    db_bytes = encode_db(table)
    loc_bytes = encode_loc(
        LocFile(version=1, entries=[LocEntry(key="k1", text="Hello", tooltip=False)])
    )
    pack_path = tmp_path / "base.pack"
    write_pack(
        pack_path,
        {
            "db\\_kv_experience_bonuses_tables\\demo": db_bytes,
            "text\\db\\demo.loc": loc_bytes,
            "scripts\\note.txt": b"line1\n",
        },
        pack_type=3,
        timestamp=1,
    )
    return pack_path


def test_session_edit_and_save(tmp_path: Path) -> None:
    base = _make_base_pack(tmp_path)
    script = tmp_path / "user.script.txt"
    script.write_text('mod "base.pack";\n', encoding="utf-8")

    session = Session.open(base, user_script=script)
    opened = session.open_file("db\\_kv_experience_bonuses_tables\\demo")
    assert opened.editable and opened.table is not None

    session.edit_db_cell(
        "db\\_kv_experience_bonuses_tables\\demo", 0, "value", 99.0
    )
    session.replace_loc_entries(
        "text\\db\\demo.loc",
        [{"key": "k1", "text": "Edited", "tooltip": False}],
    )
    result = session.save()
    assert Path(result["override_pack"]).is_file()
    assert script.read_text(encoding="utf-8").splitlines() == [
        'mod "wotg_mac_edit.pack";',
        'mod "base.pack";',
    ]
    assert script.with_suffix(".txt.bak").is_file() or (tmp_path / "user.script.txt.bak").exists()

    # Base pack unchanged.
    original = PackFile(base).read_bytes("db\\_kv_experience_bonuses_tables\\demo")
    schema = load_schema()
    original_table = decode_db(
        original, "_kv_experience_bonuses_tables", schema
    ).table
    assert original_table is not None
    assert original_table.rows[0][1] == 1.5

    # Override has the edit.
    override = PackFile(base.with_name("wotg_mac_edit.pack"))
    edited = decode_db(
        override.read_bytes("db\\_kv_experience_bonuses_tables\\demo"),
        "_kv_experience_bonuses_tables",
        schema,
    ).table
    assert edited is not None
    assert edited.rows[0][1] == 99.0

    # Re-open layers override.
    session2 = Session.open(base, user_script=script)
    layered = session2.open_file("db\\_kv_experience_bonuses_tables\\demo")
    assert layered.table is not None
    assert layered.table.rows[0][1] == 99.0
