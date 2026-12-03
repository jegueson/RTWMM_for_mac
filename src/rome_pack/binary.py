"""Little-endian binary helpers for Total War packed formats."""

from __future__ import annotations

import struct
from typing import BinaryIO


class BinaryReader:
    """Sequential reader over a bytes buffer or file-like object."""

    def __init__(self, data: bytes | BinaryIO) -> None:
        if isinstance(data, (bytes, bytearray, memoryview)):
            self._buf = memoryview(bytes(data))
            self._file = None
            self._pos = 0
            self._len = len(self._buf)
        else:
            self._buf = None
            self._file = data
            self._pos = data.tell()
            self._len = None

    @property
    def position(self) -> int:
        if self._file is not None:
            return self._file.tell()
        return self._pos

    def remaining(self) -> int:
        if self._file is not None:
            raise RuntimeError("remaining() is only available for in-memory buffers")
        return self._len - self._pos

    def seek(self, offset: int) -> None:
        if self._file is not None:
            self._file.seek(offset)
            self._pos = offset
        else:
            if offset < 0 or offset > self._len:
                raise ValueError(f"seek out of range: {offset}")
            self._pos = offset

    def read(self, n: int) -> bytes:
        if n < 0:
            raise ValueError("negative read")
        if self._file is not None:
            blob = self._file.read(n)
            if len(blob) != n:
                raise EOFError(f"expected {n} bytes, got {len(blob)}")
            self._pos = self._file.tell()
            return blob
        end = self._pos + n
        if end > self._len:
            raise EOFError(f"expected {n} bytes at {self._pos}, buffer ends at {self._len}")
        blob = self._buf[self._pos:end].tobytes()
        self._pos = end
        return blob

    def peek(self, n: int) -> bytes:
        pos = self.position
        blob = self.read(n)
        self.seek(pos)
        return blob

    def read_u8(self) -> int:
        return self.read(1)[0]

    def read_bool(self) -> bool:
        value = self.read_u8()
        if value not in (0, 1):
            raise ValueError(f"invalid bool byte: {value}")
        return value == 1

    def read_u16(self) -> int:
        return struct.unpack("<H", self.read(2))[0]

    def read_i16(self) -> int:
        return struct.unpack("<h", self.read(2))[0]

    def read_u32(self) -> int:
        return struct.unpack("<I", self.read(4))[0]

    def read_i32(self) -> int:
        return struct.unpack("<i", self.read(4))[0]

    def read_i64(self) -> int:
        return struct.unpack("<q", self.read(8))[0]

    def read_f32(self) -> float:
        return struct.unpack("<f", self.read(4))[0]

    def read_f64(self) -> float:
        return struct.unpack("<d", self.read(8))[0]

    def read_string_u8_0terminated(self) -> str:
        chunks: list[bytes] = []
        while True:
            b = self.read(1)
            if b == b"\x00":
                break
            chunks.append(b)
        return b"".join(chunks).decode("utf-8", errors="replace")

    def read_sized_string_u8(self) -> str:
        length = self.read_u16()
        return self.read(length).decode("utf-8", errors="surrogateescape")

    def read_sized_string_u16(self) -> str:
        length = self.read_u16()
        raw = self.read(length * 2)
        return raw.decode("utf-16-le", errors="surrogateescape")

    def read_optional_string_u8(self) -> str:
        if not self.read_bool():
            return ""
        return self.read_sized_string_u8()

    def read_optional_string_u16(self) -> str:
        if not self.read_bool():
            return ""
        return self.read_sized_string_u16()


class BinaryWriter:
    """Growing little-endian byte buffer."""

    def __init__(self) -> None:
        self._parts: list[bytes] = []

    def write(self, data: bytes) -> None:
        if data:
            self._parts.append(data)

    def write_u8(self, value: int) -> None:
        self.write(bytes((value & 0xFF,)))

    def write_bool(self, value: bool) -> None:
        self.write_u8(1 if value else 0)

    def write_u16(self, value: int) -> None:
        self.write(struct.pack("<H", value))

    def write_i16(self, value: int) -> None:
        self.write(struct.pack("<h", value))

    def write_u32(self, value: int) -> None:
        self.write(struct.pack("<I", value))

    def write_i32(self, value: int) -> None:
        self.write(struct.pack("<i", value))

    def write_i64(self, value: int) -> None:
        self.write(struct.pack("<q", value))

    def write_f32(self, value: float) -> None:
        self.write(struct.pack("<f", value))

    def write_f64(self, value: float) -> None:
        self.write(struct.pack("<d", value))

    def write_string_u8_0terminated(self, value: str) -> None:
        self.write(value.encode("utf-8"))
        self.write(b"\x00")

    def write_sized_string_u8(self, value: str) -> None:
        encoded = value.encode("utf-8", errors="surrogateescape")
        if len(encoded) > 0xFFFF:
            raise ValueError(f"string too long for u16 size: {len(encoded)}")
        self.write_u16(len(encoded))
        self.write(encoded)

    def write_sized_string_u16(self, value: str) -> None:
        encoded = value.encode("utf-16-le", errors="surrogateescape")
        char_count = len(encoded) // 2
        if char_count > 0xFFFF:
            raise ValueError(f"string too long for u16 size: {char_count}")
        self.write_u16(char_count)
        self.write(encoded)

    def write_optional_string_u8(self, value: str) -> None:
        if value == "":
            self.write_bool(False)
            return
        self.write_bool(True)
        self.write_sized_string_u8(value)

    def write_optional_string_u16(self, value: str) -> None:
        if value == "":
            self.write_bool(False)
            return
        self.write_bool(True)
        self.write_sized_string_u16(value)

    def tobytes(self) -> bytes:
        return b"".join(self._parts)
