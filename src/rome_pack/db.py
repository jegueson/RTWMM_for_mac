"""Decode and encode Rome II DB tables using RPFM schemas."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .binary import BinaryReader, BinaryWriter
from .schema import FieldDef, Schema, TableDefinition

GUID_MARKER = bytes([253, 254, 252, 255])
VERSION_MARKER = bytes([252, 253, 254, 255])


@dataclass
class DbTable:
    table_name: str
    version: int
    mysterious_byte: bool
    guid: str
    definition: TableDefinition
    rows: list[list[Any]]
    round_trip_ok: bool = True
    error: str | None = None

    @property
    def columns(self) -> list[str]:
        return [f.name for f in self.definition.fields]

    def to_records(self) -> list[dict[str, Any]]:
        cols = self.columns
        return [dict(zip(cols, row, strict=True)) for row in self.rows]


@dataclass
class DbDecodeResult:
    table: DbTable | None = None
    raw_fallback: bool = False
    error: str | None = None


def table_name_from_path(path: str) -> str:
    """`db\\land_units_tables\\foo` -> `land_units_tables`."""
    parts = path.replace("\\", "/").split("/")
    if len(parts) < 2 or parts[0] != "db":
        raise ValueError(f"not a db path: {path}")
    return parts[1]


def decode_db(data: bytes, table_name: str, schema: Schema) -> DbDecodeResult:
    try:
        version, mysterious_byte, guid, entry_count, body_offset = read_header(data)
    except Exception as exc:  # noqa: BLE001 - surface as raw fallback
        return DbDecodeResult(raw_fallback=True, error=f"header decode failed: {exc}")

    candidates: list[TableDefinition]
    if version > 0:
        definition = schema.definition_for_version(table_name, version)
        candidates = [definition] if definition else []
    else:
        candidates = schema.definitions_for_version_zero(table_name)
        if not candidates:
            # Fall back to exact version 0 if listed with version == 0 only.
            exact = schema.definition_for_version(table_name, 0)
            candidates = [exact] if exact else []

    if not candidates:
        return DbDecodeResult(
            raw_fallback=True,
            error=f"no schema definition for {table_name} version {version}",
        )

    last_error = "no candidate definition matched"
    for definition in candidates:
        try:
            reader = BinaryReader(data)
            reader.seek(body_offset)
            rows = decode_rows(reader, definition, entry_count)
            if reader.remaining() != 0:
                raise ValueError(f"{reader.remaining()} trailing bytes after rows")
            encoded = encode_db(
                DbTable(
                    table_name=table_name,
                    version=version,
                    mysterious_byte=mysterious_byte,
                    guid=guid,
                    definition=definition,
                    rows=rows,
                )
            )
            round_trip_ok = encoded == data
            table = DbTable(
                table_name=table_name,
                version=definition.version if version == 0 else version,
                mysterious_byte=mysterious_byte,
                guid=guid,
                definition=definition,
                rows=rows,
                round_trip_ok=round_trip_ok,
                error=None if round_trip_ok else "re-encode did not match original bytes",
            )
            if round_trip_ok:
                return DbDecodeResult(table=table)
            last_error = table.error or last_error
        except Exception as exc:  # noqa: BLE001
            last_error = str(exc)
            continue

    return DbDecodeResult(raw_fallback=True, error=last_error)


def read_header(data: bytes) -> tuple[int, bool, str, int, int]:
    if len(data) < 5:
        raise ValueError("DB table too small")
    reader = BinaryReader(data)
    guid = ""
    if reader.peek(4) == GUID_MARKER:
        reader.read(4)
        guid = reader.read_sized_string_u16()
    version = 0
    if reader.remaining() >= 4 and reader.peek(4) == VERSION_MARKER:
        reader.read(4)
        version = reader.read_i32()
    mysterious_byte = reader.read_bool()
    entry_count = reader.read_u32()
    return version, mysterious_byte, guid, entry_count, reader.position


def decode_rows(reader: BinaryReader, definition: TableDefinition, entry_count: int) -> list[list[Any]]:
    rows: list[list[Any]] = []
    for _ in range(entry_count):
        rows.append(decode_row(reader, definition.fields))
    return rows


def decode_row(reader: BinaryReader, fields: tuple[FieldDef, ...] | list[FieldDef]) -> list[Any]:
    return [decode_field(reader, field) for field in fields]


def decode_field(reader: BinaryReader, field: FieldDef) -> Any:
    t = field.field_type
    if t == "Boolean":
        return reader.read_bool()
    if t == "F32":
        return reader.read_f32()
    if t == "F64":
        return reader.read_f64()
    if t == "I16":
        return reader.read_i16()
    if t == "I32":
        return reader.read_i32()
    if t == "I64":
        return reader.read_i64()
    if t == "StringU8":
        return reader.read_sized_string_u8()
    if t == "StringU16":
        return reader.read_sized_string_u16()
    if t == "OptionalStringU8":
        return reader.read_optional_string_u8()
    if t == "OptionalStringU16":
        return reader.read_optional_string_u16()
    if t == "SequenceU32":
        if field.nested is None:
            raise ValueError(f"SequenceU32 field {field.name} missing nested definition")
        count = reader.read_u32()
        return decode_rows(reader, field.nested, count)
    raise ValueError(f"unsupported field type: {t}")


def encode_db(table: DbTable) -> bytes:
    w = BinaryWriter()
    if table.guid:
        w.write(GUID_MARKER)
        w.write_sized_string_u16(table.guid)
    # Only emit a version marker for definitions with version > 0.
    if table.definition.version > 0:
        w.write(VERSION_MARKER)
        w.write_i32(table.definition.version)
    w.write_bool(table.mysterious_byte)
    w.write_u32(len(table.rows))
    for row in table.rows:
        if len(row) != len(table.definition.fields):
            raise ValueError(
                f"row has {len(row)} values, definition has {len(table.definition.fields)} fields"
            )
        for value, field_def in zip(row, table.definition.fields, strict=True):
            encode_field(w, field_def, value)
    return w.tobytes()


def encode_field(writer: BinaryWriter, field: FieldDef, value: Any) -> None:
    t = field.field_type
    if t == "Boolean":
        writer.write_bool(bool(value))
    elif t == "F32":
        writer.write_f32(float(value))
    elif t == "F64":
        writer.write_f64(float(value))
    elif t == "I16":
        writer.write_i16(int(value))
    elif t == "I32":
        writer.write_i32(int(value))
    elif t == "I64":
        writer.write_i64(int(value))
    elif t == "StringU8":
        writer.write_sized_string_u8(str(value))
    elif t == "StringU16":
        writer.write_sized_string_u16(str(value))
    elif t == "OptionalStringU8":
        writer.write_optional_string_u8(str(value) if value is not None else "")
    elif t == "OptionalStringU16":
        writer.write_optional_string_u16(str(value) if value is not None else "")
    elif t == "SequenceU32":
        if field.nested is None:
            raise ValueError(f"SequenceU32 field {field.name} missing nested definition")
        rows = value or []
        writer.write_u32(len(rows))
        for nested_row in rows:
            for nested_value, nested_field in zip(nested_row, field.nested.fields, strict=True):
                encode_field(writer, nested_field, nested_value)
    else:
        raise ValueError(f"unsupported field type: {t}")


def apply_cell_edit(table: DbTable, row_index: int, column_name: str, new_value: Any) -> None:
    if not table.round_trip_ok:
        raise ValueError("table is not safely editable (round-trip failed)")
    if row_index < 0 or row_index >= len(table.rows):
        raise IndexError("row out of range")
    try:
        col_index = table.columns.index(column_name)
    except ValueError as exc:
        raise KeyError(f"unknown column: {column_name}") from exc
    field_def = table.definition.fields[col_index]
    table.rows[row_index][col_index] = coerce_value(field_def, new_value)


def coerce_value(field: FieldDef, value: Any) -> Any:
    t = field.field_type
    if t == "Boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.strip().lower() in {"1", "true", "yes", "y"}
        return bool(value)
    if t in {"F32", "F64"}:
        return float(value)
    if t in {"I16", "I32", "I64"}:
        return int(value)
    if t in {"StringU8", "StringU16", "OptionalStringU8", "OptionalStringU16"}:
        return "" if value is None else str(value)
    if t == "SequenceU32":
        return value
    raise ValueError(f"unsupported field type: {t}")
