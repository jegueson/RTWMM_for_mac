"""Lazy reader and in-place numeric patcher for CAAB ESF files (e.g. startpos.esf).

Format reference: RPFM `rpfm_lib/src/files/esf` (MIT). Only one record level is
decoded per request, so multi-megabyte startpos files stay cheap to browse.

Editing never re-encodes the whole tree. A scalar value is rewritten where it
sits; if its encoded width changes, only the size fields of the records and
groups that enclose it are rewritten (keeping their original byte width when
the new value fits), and the header's string-table offset is shifted.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Any

SIGNATURE_CAAB = b"\xCA\xAB\x00\x00"
HEADER_SIZE = 16

IS_RECORD = 0x80
HAS_NESTED_BLOCKS = 0x40
HAS_NON_OPTIMIZED_INFO = 0x20

# Primitive markers.
BOOL, I8, I16, I32, I64 = 0x01, 0x02, 0x03, 0x04, 0x05
U8, U16, U32, U64 = 0x06, 0x07, 0x08, 0x09
F32, F64 = 0x0A, 0x0B
COORD_2D, COORD_3D = 0x0C, 0x0D
UTF16, ASCII, ANGLE = 0x0E, 0x0F, 0x10
BOOL_TRUE, BOOL_FALSE = 0x12, 0x13
U32_ZERO, U32_ONE, U32_BYTE, U32_16BIT, U32_24BIT = 0x14, 0x15, 0x16, 0x17, 0x18
I32_ZERO, I32_BYTE, I32_16BIT, I32_24BIT = 0x19, 0x1A, 0x1B, 0x1C
F32_ZERO = 0x1D
UNKNOWN_21, UNKNOWN_23, UNKNOWN_24, UNKNOWN_25, UNKNOWN_26 = 0x21, 0x23, 0x24, 0x25, 0x26

# Fixed payload sizes for scalar markers (bytes after the marker).
_FIXED_SIZES: dict[int, int] = {
    BOOL: 1, I8: 1, I16: 2, I32: 4, I64: 8, U8: 1, U16: 2, U32: 4, U64: 8,
    F32: 4, F64: 8, COORD_2D: 8, COORD_3D: 12, UTF16: 4, ASCII: 4, ANGLE: 2,
    BOOL_TRUE: 0, BOOL_FALSE: 0, U32_ZERO: 0, U32_ONE: 0, U32_BYTE: 1,
    U32_16BIT: 2, U32_24BIT: 3, I32_ZERO: 0, I32_BYTE: 1, I32_16BIT: 2,
    I32_24BIT: 3, F32_ZERO: 0, UNKNOWN_21: 4, UNKNOWN_23: 1, UNKNOWN_24: 2,
    UNKNOWN_25: 4,
}

_ARRAY_NAMES: dict[int, str] = {
    0x41: "bool[]", 0x42: "i8[]", 0x43: "i16[]", 0x44: "i32[]", 0x45: "i64[]",
    0x46: "u8[]", 0x47: "u16[]", 0x48: "u32[]", 0x49: "u64[]", 0x4A: "f32[]",
    0x4B: "f64[]", 0x4C: "coord2d[]", 0x4D: "coord3d[]", 0x4E: "utf16[]",
    0x4F: "ascii[]", 0x50: "angle[]", 0x56: "u32[]", 0x57: "u32[]", 0x58: "u32[]",
    0x5A: "i32[]", 0x5B: "i32[]", 0x5C: "i32[]",
}

# Logical type of each scalar marker, used for display and edit validation.
_SCALAR_TYPES: dict[int, str] = {
    BOOL: "bool", BOOL_TRUE: "bool", BOOL_FALSE: "bool",
    I8: "i8", I16: "i16", I64: "i64", U8: "u8", U16: "u16", U64: "u64",
    I32: "i32", I32_ZERO: "i32", I32_BYTE: "i32", I32_16BIT: "i32", I32_24BIT: "i32",
    U32: "u32", U32_ZERO: "u32", U32_ONE: "u32", U32_BYTE: "u32", U32_16BIT: "u32",
    U32_24BIT: "u32", F32: "f32", F32_ZERO: "f32", F64: "f64",
    COORD_2D: "coord2d", COORD_3D: "coord3d", UTF16: "utf16", ASCII: "ascii",
    ANGLE: "angle", UNKNOWN_21: "unknown", UNKNOWN_23: "unknown",
    UNKNOWN_24: "unknown", UNKNOWN_25: "unknown",
}

EDITABLE_TYPES = {
    "bool", "i8", "i16", "i32", "i64", "u8", "u16", "u32", "u64",
    "f32", "f64", "angle", "coord2d", "coord3d",
}

# Markers written with RPFM's compact encodings; edits keep that style.
_OPTIMIZED_MARKERS = {
    BOOL_TRUE, BOOL_FALSE, U32_ZERO, U32_ONE, U32_BYTE, U32_16BIT, U32_24BIT,
    I32_ZERO, I32_BYTE, I32_16BIT, I32_24BIT, F32_ZERO,
}


class EsfError(ValueError):
    """Raised for malformed or unsupported ESF data."""


@dataclass(frozen=True)
class SizeField:
    """A CAULEB128 size prefix whose covered range may contain an edited value."""

    offset: int
    width: int
    value: int


@dataclass
class EsfRecord:
    offset: int
    name: str
    version: int
    flags: int
    nested: bool
    content_start: int
    content_end: int
    block_size_field: SizeField
    groups: list[tuple[int, int, SizeField | None]] = field(default_factory=list)


@dataclass
class EsfHeader:
    unknown: int
    creation_date: int
    strings_offset: int


def read_cauleb128(data: bytes, pos: int) -> tuple[int, int]:
    """Return (value, new_pos). Big-endian 7-bit groups; high bit means more bytes."""
    value = 0
    start = pos
    while True:
        if pos >= len(data):
            raise EsfError(f"truncated CAULEB128 at {start}")
        byte = data[pos]
        pos += 1
        value = (value << 7) | (byte & 0x7F)
        if not byte & 0x80:
            return value, pos


def encode_cauleb128(value: int, padding: int = 0) -> bytes:
    """Encode like RPFM `write_cauleb128`, padding with leading 0x80 bytes to `padding` width."""
    if value < 0 or value > 0xFFFFFFFF:
        raise EsfError(f"size out of range for CAULEB128: {value}")
    groups: list[int] = []
    while True:
        byte = value & 0x7F
        groups.append(byte | 0x80)
        if byte != value:
            value >>= 7
        else:
            break
    if len(groups) < padding:
        groups.extend([0x80] * (padding - len(groups)))
    groups.reverse()
    groups[-1] &= 0x7F
    return bytes(groups)


class EsfFile:
    """Read-only view over ESF bytes with lazy, one-level record decoding."""

    def __init__(self, data: bytes) -> None:
        if data[:4] != SIGNATURE_CAAB:
            raise EsfError(
                f"unsupported ESF signature {data[:4].hex()} (only CAAB is supported)"
            )
        if len(data) < HEADER_SIZE:
            raise EsfError("ESF header truncated")
        self.data = data
        unknown, creation_date, strings_offset = struct.unpack_from("<3I", data, 4)
        self.header = EsfHeader(unknown, creation_date, strings_offset)
        if strings_offset > len(data):
            raise EsfError("string table offset is past end of file")
        self.record_names, self.strings_utf16, self.strings_utf8 = self._read_string_tables()

    def _read_string_tables(self) -> tuple[list[str], dict[int, str], dict[int, str]]:
        d = self.data
        pos = self.header.strings_offset
        (count,) = struct.unpack_from("<H", d, pos)
        pos += 2
        names: list[str] = []
        for _ in range(count):
            (ln,) = struct.unpack_from("<H", d, pos)
            pos += 2
            names.append(d[pos:pos + ln].decode("utf-8", errors="replace"))
            pos += ln
        (count16,) = struct.unpack_from("<I", d, pos)
        pos += 4
        utf16: dict[int, str] = {}
        for _ in range(count16):
            (ln,) = struct.unpack_from("<H", d, pos)
            pos += 2
            text = d[pos:pos + ln * 2].decode("utf-16-le", errors="replace")
            pos += ln * 2
            (idx,) = struct.unpack_from("<I", d, pos)
            pos += 4
            utf16[idx] = text
        (count8,) = struct.unpack_from("<I", d, pos)
        pos += 4
        utf8: dict[int, str] = {}
        for _ in range(count8):
            (ln,) = struct.unpack_from("<H", d, pos)
            pos += 2
            text = d[pos:pos + ln].decode("utf-8", errors="replace")
            pos += ln
            (idx,) = struct.unpack_from("<I", d, pos)
            pos += 4
            utf8[idx] = text
        return names, utf16, utf8

    @property
    def root_offset(self) -> int:
        return HEADER_SIZE

    def read_record(self, offset: int) -> EsfRecord:
        """Decode a record header and the byte ranges of its child groups."""
        d = self.data
        marker = d[offset]
        if not marker & IS_RECORD:
            raise EsfError(f"no record at offset {offset}")
        pos = offset + 1
        if marker & HAS_NON_OPTIMIZED_INFO or offset == self.root_offset:
            (name_index,) = struct.unpack_from("<H", d, pos)
            version = d[pos + 2]
            pos += 3
        else:
            version = (marker & 0x1E) >> 1
            name_index = ((marker & 1) << 8) + d[pos]
            pos += 1
        if name_index >= len(self.record_names):
            raise EsfError(f"record name index {name_index} out of range at {offset}")
        name = self.record_names[name_index]

        size_offset = pos
        block_size, pos = read_cauleb128(d, pos)
        block_field = SizeField(size_offset, pos - size_offset, block_size)
        nested = bool(marker & HAS_NESTED_BLOCKS)
        group_count = 1
        if nested:
            group_count, pos = read_cauleb128(d, pos)
        content_start = pos
        content_end = pos + block_size
        if content_end > self.header.strings_offset:
            raise EsfError(f"record {name} at {offset} overruns node data")

        groups: list[tuple[int, int, SizeField | None]] = []
        if nested:
            for _ in range(group_count):
                entry_offset = pos
                entry_size, pos = read_cauleb128(d, pos)
                entry_field = SizeField(entry_offset, pos - entry_offset, entry_size)
                groups.append((pos, pos + entry_size, entry_field))
                pos += entry_size
            if pos != content_end:
                raise EsfError(f"record {name} groups do not fill its block")
        else:
            groups.append((content_start, content_end, None))

        return EsfRecord(
            offset=offset,
            name=name,
            version=version,
            flags=marker,
            nested=nested,
            content_start=content_start,
            content_end=content_end,
            block_size_field=block_field,
            groups=groups,
        )

    def node_end(self, offset: int) -> int:
        """Return the offset just past the node starting at `offset`."""
        d = self.data
        marker = d[offset]
        if marker & IS_RECORD:
            return self.read_record(offset).content_end
        if marker in _FIXED_SIZES:
            return offset + 1 + _FIXED_SIZES[marker]
        if marker in _ARRAY_NAMES:
            size, pos = read_cauleb128(d, offset + 1)
            return pos + size
        if marker == UNKNOWN_26:
            first = d[offset + 1]
            pos = offset + 2
            pos += first if (first % 8 == 0 and first != 0) else 7
            if pos < len(d) and d[pos] == 0x9C:
                pos += 1
            return pos
        raise EsfError(f"unsupported ESF marker 0x{marker:02x} at {offset}")

    def describe_node(self, offset: int) -> dict[str, Any]:
        """Summarise one node for the UI without decoding its descendants."""
        d = self.data
        marker = d[offset]
        if marker & IS_RECORD:
            rec = self.read_record(offset)
            return {
                "offset": offset,
                "kind": "record",
                "name": rec.name,
                "version": rec.version,
                "groups": len(rec.groups),
                "size": rec.content_end - rec.content_start,
                "label": self.record_label(rec),
            }
        if marker in _ARRAY_NAMES:
            size, pos = read_cauleb128(d, offset + 1)
            return {
                "offset": offset,
                "kind": "array",
                "type": _ARRAY_NAMES[marker],
                "bytes": size,
                "editable": False,
            }
        ltype = _SCALAR_TYPES.get(marker, "unknown")
        value: Any = self.scalar_value(offset)
        return {
            "offset": offset,
            "kind": "value",
            "type": ltype,
            "value": value,
            "editable": ltype in EDITABLE_TYPES,
        }

    def record_label(self, rec: EsfRecord, scan_limit: int = 16) -> str | None:
        """First text value among a record's first direct children, e.g. a faction key."""
        if not rec.groups:
            return None
        start, end, _ = rec.groups[0]
        pos = start
        for _ in range(scan_limit):
            if pos >= end:
                break
            if self.data[pos] in (ASCII, UTF16):
                return str(self.scalar_value(pos))
            pos = self.node_end(pos)
        return None

    def scalar_value(self, offset: int) -> Any:
        d = self.data
        m = d[offset]
        p = offset + 1
        if m == BOOL:
            return d[p] != 0
        if m == BOOL_TRUE:
            return True
        if m == BOOL_FALSE:
            return False
        if m in (U32_ZERO, I32_ZERO):
            return 0
        if m == U32_ONE:
            return 1
        if m == F32_ZERO:
            return 0.0
        if m == U32_BYTE:
            return d[p]
        if m == U32_16BIT:
            return struct.unpack_from("<H", d, p)[0]
        if m == U32_24BIT:
            return int.from_bytes(d[p:p + 3], "big")
        if m == I32_BYTE:
            return struct.unpack_from("<b", d, p)[0]
        if m == I32_16BIT:
            return struct.unpack_from("<h", d, p)[0]
        if m == I32_24BIT:
            return int.from_bytes(d[p:p + 3], "big", signed=True)
        fmt = {
            I8: "<b", I16: "<h", I32: "<i", I64: "<q", U8: "<B", U16: "<H",
            U32: "<I", U64: "<Q", F32: "<f", F64: "<d", ANGLE: "<h",
            UNKNOWN_21: "<I", UNKNOWN_23: "<B", UNKNOWN_24: "<H", UNKNOWN_25: "<I",
        }.get(m)
        if fmt:
            return struct.unpack_from(fmt, d, p)[0]
        if m == COORD_2D:
            return list(struct.unpack_from("<2f", d, p))
        if m == COORD_3D:
            return list(struct.unpack_from("<3f", d, p))
        if m == UTF16:
            idx = struct.unpack_from("<I", d, p)[0]
            return self.strings_utf16.get(idx, f"<missing utf16 #{idx}>")
        if m == ASCII:
            idx = struct.unpack_from("<I", d, p)[0]
            return self.strings_utf8.get(idx, f"<missing ascii #{idx}>")
        return None

    def children(self, record_offset: int) -> dict[str, Any]:
        """Return the record header plus one level of children, grouped."""
        rec = self.read_record(record_offset)
        groups_out: list[list[dict[str, Any]]] = []
        for start, end, _ in rec.groups:
            nodes: list[dict[str, Any]] = []
            pos = start
            while pos < end:
                nodes.append(self.describe_node(pos))
                pos = self.node_end(pos)
            if pos != end:
                raise EsfError(f"children of {rec.name} overran their group")
            groups_out.append(nodes)
        return {
            "offset": rec.offset,
            "name": rec.name,
            "version": rec.version,
            "nested": rec.nested,
            "groups": groups_out,
        }

    def ancestor_size_fields(self, target: int) -> list[SizeField]:
        """Size fields of every record/group whose covered bytes include `target`, outermost first."""
        chain: list[SizeField] = []
        offset = self.root_offset
        while True:
            rec = self.read_record(offset)
            if not (rec.content_start <= target < rec.content_end):
                raise EsfError(f"offset {target} is not inside record {rec.name}")
            chain.append(rec.block_size_field)
            group = next(
                ((s, e, f) for s, e, f in rec.groups if s <= target < e), None
            )
            if group is None:
                raise EsfError(f"offset {target} falls on a group size field")
            start, end, entry_field = group
            if entry_field is not None:
                chain.append(entry_field)
            pos = start
            next_offset = None
            while pos < end:
                node_end = self.node_end(pos)
                if pos == target:
                    return chain
                if pos < target < node_end:
                    if not self.data[pos] & IS_RECORD:
                        raise EsfError(f"offset {target} is inside a value, not at its start")
                    next_offset = pos
                    break
                pos = node_end
            if next_offset is None:
                raise EsfError(f"no node starts at offset {target}")
            offset = next_offset

    def find_records(self, name: str, limit: int = 200) -> list[dict[str, Any]]:
        """Depth-first search for records whose name contains `name` (case-insensitive)."""
        needle = name.lower()
        hits: list[dict[str, Any]] = []
        stack: list[tuple[int, str]] = [(self.root_offset, "")]
        while stack and len(hits) < limit:
            offset, path = stack.pop()
            rec = self.read_record(offset)
            here = f"{path}/{rec.name}" if path else rec.name
            if needle in rec.name.lower():
                hits.append({"offset": offset, "name": rec.name, "path": here})
            child_records: list[tuple[int, str]] = []
            for start, end, _ in rec.groups:
                pos = start
                while pos < end:
                    if self.data[pos] & IS_RECORD:
                        child_records.append((pos, here))
                    pos = self.node_end(pos)
            stack.extend(reversed(child_records))
        return hits

    def compressed_data_present(self) -> bool:
        """True when the root holds a COMPRESSED_DATA record (LZMA-packed startpos)."""
        return any(hit["name"] == "COMPRESSED_DATA" for hit in self.find_records("COMPRESSED_DATA", limit=1))


def encode_scalar(marker: int, ltype: str, value: Any) -> bytes:
    """Encode a new value for a scalar, keeping RPFM's compact style when the original was compact."""
    optimized = marker in _OPTIMIZED_MARKERS
    if ltype == "bool":
        flag = _parse_bool(value)
        if optimized:
            return bytes([BOOL_TRUE if flag else BOOL_FALSE])
        return bytes([BOOL, 1 if flag else 0])
    if ltype == "f32":
        num = float(value)
        if optimized and num == 0.0:
            return bytes([F32_ZERO])
        return bytes([F32]) + struct.pack("<f", num)
    if ltype == "f64":
        return bytes([F64]) + struct.pack("<d", float(value))
    if ltype in {"coord2d", "coord3d"}:
        parts = _parse_floats(value, 2 if ltype == "coord2d" else 3)
        marker = COORD_2D if ltype == "coord2d" else COORD_3D
        return bytes([marker]) + struct.pack("<{}f".format(len(parts)), *parts)
    num = _parse_int(value)
    if ltype == "u32":
        if not 0 <= num <= 0xFFFFFFFF:
            raise EsfError(f"{num} is out of range for u32")
        if not optimized:
            return bytes([U32]) + struct.pack("<I", num)
        if num == 0:
            return bytes([U32_ZERO])
        if num == 1:
            return bytes([U32_ONE])
        if num <= 0xFF:
            return bytes([U32_BYTE, num])
        if num <= 0xFFFF:
            return bytes([U32_16BIT]) + struct.pack("<H", num)
        if num <= 0xFFFFFF:
            return bytes([U32_24BIT]) + num.to_bytes(3, "big")
        return bytes([U32]) + struct.pack("<I", num)
    if ltype == "i32":
        if not -0x80000000 <= num <= 0x7FFFFFFF:
            raise EsfError(f"{num} is out of range for i32")
        if not optimized:
            return bytes([I32]) + struct.pack("<i", num)
        if num == 0:
            return bytes([I32_ZERO])
        if -128 <= num <= 127:
            return bytes([I32_BYTE]) + struct.pack("<b", num)
        if -32768 <= num <= 32767:
            return bytes([I32_16BIT]) + struct.pack("<h", num)
        if -8_388_608 <= num <= 8_388_607:
            return bytes([I32_24BIT]) + num.to_bytes(3, "big", signed=True)
        return bytes([I32]) + struct.pack("<i", num)
    fixed = {
        "i8": (I8, "<b"), "i16": (I16, "<h"), "i64": (I64, "<q"), "u8": (U8, "<B"),
        "u16": (U16, "<H"), "u64": (U64, "<Q"), "angle": (ANGLE, "<h"),
    }
    if ltype in fixed:
        new_marker, fmt = fixed[ltype]
        try:
            return bytes([new_marker]) + struct.pack(fmt, num)
        except struct.error as exc:
            raise EsfError(f"{num} is out of range for {ltype}") from exc
    raise EsfError(f"type {ltype} is not editable")


def _parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "y"}:
        return True
    if text in {"0", "false", "no", "n"}:
        return False
    raise EsfError(f"not a boolean: {value!r}")


def _parse_floats(value: Any, count: int) -> list[float]:
    if isinstance(value, (list, tuple)):
        parts = list(value)
    else:
        parts = [p for p in str(value).replace(";", ",").split(",") if p.strip()]
    if len(parts) != count:
        raise EsfError(f"expected {count} comma-separated numbers, got {value!r}")
    try:
        return [float(p) for p in parts]
    except ValueError as exc:
        raise EsfError(f"not a coordinate: {value!r}") from exc


def _parse_int(value: Any) -> int:
    if isinstance(value, bool):
        raise EsfError("expected a whole number, got a boolean")
    if isinstance(value, int):
        return value
    text = str(value).strip()
    try:
        return int(text)
    except ValueError:
        num = float(text)
        if not num.is_integer():
            raise EsfError(f"expected a whole number, got {value!r}") from None
        return int(num)


def patch_scalar(data: bytes, offset: int, value: Any, *, verify: bool = True) -> bytes:
    """Return new ESF bytes with the scalar at `offset` set to `value`."""
    marker = data[offset]
    if marker & IS_RECORD or marker not in _SCALAR_TYPES:
        raise EsfError(f"offset {offset} is not a scalar value")
    ltype = _SCALAR_TYPES[marker]
    if ltype not in EDITABLE_TYPES:
        raise EsfError(f"{ltype} values are not editable")
    return replace_node(data, offset, encode_scalar(marker, ltype, value), verify=verify)


def encode_u8_array(payload: bytes) -> bytes:
    return bytes([0x46]) + encode_cauleb128(len(payload)) + payload


def replace_node(data: bytes, offset: int, new_bytes: bytes, *, verify: bool = True) -> bytes:
    """Swap the node at `offset` for `new_bytes`, fixing every enclosing size field."""
    esf = EsfFile(data)
    chain = esf.ancestor_size_fields(offset)
    old_end = esf.node_end(offset)
    delta = len(new_bytes) - (old_end - offset)

    buf = bytearray(data)
    buf[offset:old_end] = new_bytes
    if delta:
        # Innermost fields sit at higher offsets, so patching them first keeps
        # the offsets of the outer fields valid.
        for size_field in reversed(chain):
            new_value = size_field.value + delta
            encoded = encode_cauleb128(new_value, padding=size_field.width)
            buf[size_field.offset:size_field.offset + size_field.width] = encoded
            delta += len(encoded) - size_field.width
        new_strings_offset = esf.header.strings_offset + delta
        struct.pack_into("<I", buf, 12, new_strings_offset)

    result = bytes(buf)
    if verify:
        _verify_tree(EsfFile(result))
    return result


def faction_economics(esf: EsfFile) -> list[dict[str, Any]]:
    """One row per FACTION: its key and the first value of FACTION_ECONOMICS.

    ESF has no field names; ESF editors conventionally read that first value as
    the faction's treasury.
    """
    arrays = esf.find_records("FACTION_ARRAY", limit=5)
    array = next((hit for hit in arrays if hit["name"] == "FACTION_ARRAY"), None)
    if array is None:
        return []
    rows: list[dict[str, Any]] = []
    for group in esf.children(array["offset"])["groups"]:
        for node in group:
            if node.get("name") != "FACTION":
                continue
            faction = esf.children(node["offset"])
            economics = next(
                (n for n in faction["groups"][0] if n.get("name") == "FACTION_ECONOMICS"),
                None,
            )
            if economics is None:
                continue
            values = [
                n for n in esf.children(economics["offset"])["groups"][0] if n["kind"] == "value"
            ]
            first = values[0] if values else None
            rows.append(
                {
                    "faction": node.get("label") or f"faction@{node['offset']}",
                    "faction_offset": node["offset"],
                    "economics_offset": economics["offset"],
                    "treasury_offset": first["offset"] if first else None,
                    "treasury": first["value"] if first else None,
                    "treasury_type": first["type"] if first else None,
                }
            )
    return rows


LZMA_DICT_SIZE = 0x400000  # vanilla startpos props are 5D 00 00 40 00
EDITABLE_ROOT_RECORD = "CAMPAIGN_ENV"


class EsfDocument:
    """An ESF file plus, for packed startpos files, its decompressed inner ESF.

    Edits go to the working copy (`view`). For compressed files the outer bytes
    are only rebuilt on `to_bytes()`, because recompressing 16 MB is slow.
    """

    def __init__(self, data: bytes) -> None:
        self.original = data
        self.outer = EsfFile(data)
        self._compressed = self._locate_compressed(self.outer)
        if self._compressed is None:
            self.view = self.outer
        else:
            self.view = EsfFile(self._decompress())
        self.dirty = False

    @property
    def compressed(self) -> bool:
        return self._compressed is not None

    def _locate_compressed(self, esf: EsfFile) -> dict[str, int] | None:
        root = esf.read_record(esf.root_offset)
        for start, end, _ in root.groups:
            pos = start
            while pos < end:
                if esf.data[pos] & IS_RECORD and esf.read_record(pos).name == "COMPRESSED_DATA":
                    rec = esf.children(pos)
                    nodes = rec["groups"][0]
                    if len(nodes) != 2 or nodes[0]["type"] != "u8[]" or nodes[1].get("name") != "COMPRESSED_DATA_INFO":
                        raise EsfError("COMPRESSED_DATA has an unexpected layout")
                    info = esf.children(nodes[1]["offset"])["groups"][0]
                    if len(info) != 2 or info[0].get("type") != "u32" or info[1].get("type") != "u8[]":
                        raise EsfError("COMPRESSED_DATA_INFO has an unexpected layout")
                    return {
                        "record": pos,
                        "blob": nodes[0]["offset"],
                        "length": info[0]["offset"],
                        "props": info[1]["offset"],
                    }
                pos = esf.node_end(pos)
        return None

    def _array_payload(self, esf: EsfFile, offset: int) -> bytes:
        size, pos = read_cauleb128(esf.data, offset + 1)
        return esf.data[pos:pos + size]

    def _decompress(self) -> bytes:
        import lzma

        loc = self._compressed
        assert loc is not None
        blob = self._array_payload(self.outer, loc["blob"])
        props = self._array_payload(self.outer, loc["props"])
        ulen = self.outer.scalar_value(loc["length"])
        if len(props) != 5:
            raise EsfError(f"expected 5 LZMA property bytes, got {len(props)}")
        try:
            inner = lzma.decompress(props + struct.pack("<Q", ulen) + blob, format=lzma.FORMAT_ALONE)
        except lzma.LZMAError:
            # Same fallback as RPFM: some streams only decode with an unknown size.
            inner = lzma.decompress(props + b"\xFF" * 8 + blob, format=lzma.FORMAT_ALONE)
        if len(inner) != ulen:
            raise EsfError(f"decompressed {len(inner)} bytes, header says {ulen}")
        return inner

    def editable_range(self) -> tuple[int, int] | None:
        """Byte range of the working copy that may be edited (None means anywhere)."""
        if not self.compressed:
            return None
        root = self.view.read_record(self.view.root_offset)
        for start, end, _ in root.groups:
            pos = start
            while pos < end:
                if self.view.data[pos] & IS_RECORD:
                    rec = self.view.read_record(pos)
                    if rec.name == EDITABLE_ROOT_RECORD:
                        return rec.content_start, rec.content_end
                pos = self.view.node_end(pos)
        raise EsfError(f"compressed startpos has no {EDITABLE_ROOT_RECORD} record")

    def set_value(self, offset: int, value: Any) -> None:
        allowed = self.editable_range()
        if allowed and not allowed[0] <= offset < allowed[1]:
            raise EsfError(
                f"only values inside {EDITABLE_ROOT_RECORD} can be edited in a compressed startpos"
            )
        self.view = EsfFile(patch_scalar(self.view.data, offset, value, verify=False))
        self.dirty = True

    def to_bytes(self) -> bytes:
        """Encode the current working copy back into a full ESF file."""
        if not self.dirty:
            return self.original
        _verify_tree(self.view)
        if not self.compressed:
            return self.view.data
        import lzma

        inner = self.view.data
        packed = lzma.compress(
            inner,
            format=lzma.FORMAT_ALONE,
            filters=[{"id": lzma.FILTER_LZMA1, "preset": 3, "dict_size": LZMA_DICT_SIZE}],
        )
        # FORMAT_ALONE is props(5) + u64 size + stream; the ESF stores props and stream apart.
        props, stream = packed[:5], packed[13:]

        data = self.original
        loc = self._compressed
        assert loc is not None
        # Patch from the highest offset down so lower offsets stay valid.
        data = replace_node(data, loc["props"], encode_u8_array(props))
        length_marker = data[loc["length"]]
        data = replace_node(
            data, loc["length"], encode_scalar(length_marker, "u32", len(inner))
        )
        data = replace_node(data, loc["blob"], encode_u8_array(stream))

        check = EsfDocument(data)
        if check.view.data != inner:
            raise EsfError("recompressed startpos does not decode to the edited data")
        return data


def _verify_tree(esf: EsfFile) -> None:
    """Walk every record to prove all size fields still line up."""
    stack = [esf.root_offset]
    while stack:
        rec = esf.read_record(stack.pop())
        for start, end, _ in rec.groups:
            pos = start
            while pos < end:
                if esf.data[pos] & IS_RECORD:
                    stack.append(pos)
                pos = esf.node_end(pos)
            if pos != end:
                raise EsfError(f"record {rec.name} children overrun after patch")
    root = esf.read_record(esf.root_offset)
    if root.content_end != esf.header.strings_offset:
        raise EsfError("root record no longer ends at the string table")
