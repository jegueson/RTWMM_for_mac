"""Decode and encode Rome II localisation (.loc) files."""

from __future__ import annotations

from dataclasses import dataclass

from .binary import BinaryReader, BinaryWriter

BYTEORDER_MARK = 0xFEFF  # bytes FF FE on disk; LE u16 value is 0xFEFF (RPFM 65279)
FILE_TYPE = "LOC"
VERSION = 1


@dataclass
class LocEntry:
    key: str
    text: str
    tooltip: bool = False


@dataclass
class LocFile:
    version: int
    entries: list[LocEntry]
    round_trip_ok: bool = True
    error: str | None = None


def decode_loc(data: bytes) -> LocFile:
    reader = BinaryReader(data)
    bom = reader.read_u16()
    if bom != BYTEORDER_MARK:
        raise ValueError(f"invalid loc BOM: {bom:#06x}")
    file_type = reader.read(3).decode("ascii", errors="replace")
    if file_type != FILE_TYPE:
        raise ValueError(f"invalid loc type: {file_type!r}")
    _pad = reader.read_u8()
    version = reader.read_i32()
    count = reader.read_u32()
    entries: list[LocEntry] = []
    for _ in range(count):
        key = reader.read_sized_string_u16()
        text = reader.read_sized_string_u16()
        tooltip = reader.read_bool()
        entries.append(LocEntry(key=key, text=text, tooltip=tooltip))
    if reader.remaining() != 0:
        raise ValueError(f"{reader.remaining()} trailing bytes in loc file")
    encoded = encode_loc(LocFile(version=version, entries=entries))
    ok = encoded == data
    return LocFile(
        version=version,
        entries=entries,
        round_trip_ok=ok,
        error=None if ok else "re-encode did not match original bytes",
    )


def encode_loc(loc: LocFile) -> bytes:
    w = BinaryWriter()
    w.write_u16(BYTEORDER_MARK)
    w.write(FILE_TYPE.encode("ascii"))
    w.write_u8(0)
    w.write_i32(loc.version if loc.version else VERSION)
    w.write_u32(len(loc.entries))
    for entry in loc.entries:
        w.write_sized_string_u16(entry.key)
        w.write_sized_string_u16(entry.text)
        w.write_bool(bool(entry.tooltip))
    return w.tobytes()


def decode_text_file(data: bytes) -> tuple[str | None, str | None]:
    """Return (text, error). text is None when bytes are not valid UTF text."""
    for encoding in ("utf-8-sig", "utf-8", "utf-16", "cp1252"):
        try:
            return data.decode(encoding), None
        except UnicodeDecodeError:
            continue
    return None, "not valid text; treating as binary"


def encode_text_file(text: str, original: bytes | None = None) -> bytes:
    """Prefer UTF-8. If original had CRLF, keep CRLF."""
    newline = "\r\n" if original and b"\r\n" in original else "\n"
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if newline != "\n":
        normalized = normalized.replace("\n", newline)
    return normalized.encode("utf-8")
