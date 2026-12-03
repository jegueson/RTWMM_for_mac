"""Streaming PFH4 pack reader and writer for Total War: Rome II."""

from __future__ import annotations

import os
import struct
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator, Mapping

PFH4_MAGIC = b"PFH4"
HEADER_SIZE = 28

# Pack type bits live in the low nibble of the type/bitmask word.
PFH_TYPE_BOOT = 0
PFH_TYPE_RELEASE = 1
PFH_TYPE_PATCH = 2
PFH_TYPE_MOD = 3
PFH_TYPE_MOVIE = 4

# Known PFHFlags from RPFM. Rome II mod packs usually have none of these set.
HAS_INDEX_WITH_TIMESTAMPS = 0x00000040
HAS_EXTENDED_HEADER = 0x00000080
HAS_ENCRYPTED_INDEX = 0x00000010
HAS_ENCRYPTED_DATA = 0x00000001


@dataclass(frozen=True, slots=True)
class PackEntry:
    """One packed file referenced by the pack index."""

    path: str  # always stored with backslashes, as on disk
    size: int
    offset: int

    @property
    def path_forward(self) -> str:
        return self.path.replace("\\", "/")


@dataclass(frozen=True, slots=True)
class PackHeader:
    magic: bytes
    type_and_flags: int
    dependency_count: int
    dependency_index_size: int
    file_count: int
    file_index_size: int
    timestamp: int

    @property
    def pack_type(self) -> int:
        return self.type_and_flags & 0xF

    @property
    def flags(self) -> int:
        return self.type_and_flags & ~0xF


class PackFile:
    """Memory-friendly PFH4 reader. Loads the index once; payloads on demand."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if not self.path.is_file():
            raise FileNotFoundError(f"pack not found: {self.path}")
        self._file_size = self.path.stat().st_size
        self.header, self.dependencies, self.entries = self._read_index()
        self._by_path = {e.path: e for e in self.entries}
        self._by_path_forward = {e.path_forward: e for e in self.entries}

    def _read_index(self) -> tuple[PackHeader, list[str], list[PackEntry]]:
        with self.path.open("rb") as f:
            header_raw = f.read(HEADER_SIZE)
            if len(header_raw) != HEADER_SIZE:
                raise ValueError("pack header truncated")
            magic = header_raw[:4]
            if magic != PFH4_MAGIC:
                raise ValueError(f"unsupported pack magic: {magic!r}")
            (
                type_and_flags,
                dependency_count,
                dependency_index_size,
                file_count,
                file_index_size,
                timestamp,
            ) = struct.unpack_from("<6I", header_raw, 4)

            flags = type_and_flags & ~0xF
            if flags & (HAS_ENCRYPTED_INDEX | HAS_ENCRYPTED_DATA | HAS_EXTENDED_HEADER):
                raise ValueError(
                    "encrypted or extended PFH4 packs are not supported by this editor"
                )

            header = PackHeader(
                magic=magic,
                type_and_flags=type_and_flags,
                dependency_count=dependency_count,
                dependency_index_size=dependency_index_size,
                file_count=file_count,
                file_index_size=file_index_size,
                timestamp=timestamp,
            )

            dep_blob = f.read(dependency_index_size)
            if len(dep_blob) != dependency_index_size:
                raise ValueError("dependency index truncated")
            dependencies = _parse_null_strings(dep_blob, dependency_count)

            index_blob = f.read(file_index_size)
            if len(index_blob) != file_index_size:
                raise ValueError("file index truncated")

            data_start = HEADER_SIZE + dependency_index_size + file_index_size
            with_ts = bool(flags & HAS_INDEX_WITH_TIMESTAMPS)
            entries, consumed = _parse_file_index(
                index_blob, file_count, data_start, with_timestamps=with_ts
            )
            if consumed != file_index_size:
                raise ValueError(
                    f"file index size mismatch: consumed {consumed}, expected {file_index_size}"
                )

            total_payload = sum(e.size for e in entries)
            expected_end = data_start + total_payload
            if expected_end != self._file_size:
                raise ValueError(
                    f"pack size mismatch: expected end {expected_end}, file size {self._file_size}"
                )
            return header, dependencies, entries

    def __len__(self) -> int:
        return len(self.entries)

    def __contains__(self, path: str) -> bool:
        return self.resolve(path) is not None

    def resolve(self, path: str) -> PackEntry | None:
        normalized = path.replace("/", "\\")
        return self._by_path.get(normalized) or self._by_path_forward.get(path.replace("\\", "/"))

    def list_paths(self, prefix: str = "") -> list[str]:
        if not prefix:
            return [e.path for e in self.entries]
        prefix_bs = prefix.replace("/", "\\")
        if not prefix_bs.endswith("\\"):
            prefix_bs += "\\"
        return [e.path for e in self.entries if e.path.startswith(prefix_bs)]

    def iter_entries(self, prefix: str = "") -> Iterator[PackEntry]:
        if not prefix:
            yield from self.entries
            return
        prefix_bs = prefix.replace("/", "\\")
        if not prefix_bs.endswith("\\"):
            prefix_bs += "\\"
        for entry in self.entries:
            if entry.path.startswith(prefix_bs):
                yield entry

    def read_bytes(self, path: str) -> bytes:
        entry = self.resolve(path)
        if entry is None:
            raise KeyError(f"path not in pack: {path}")
        with self.path.open("rb") as f:
            f.seek(entry.offset)
            data = f.read(entry.size)
            if len(data) != entry.size:
                raise EOFError(f"truncated payload for {path}")
            return data

    def extract(self, path: str, destination: str | Path) -> Path:
        dest = Path(destination)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(self.read_bytes(path))
        return dest

    def search(self, query: str, limit: int = 500) -> list[PackEntry]:
        q = query.lower().replace("/", "\\")
        hits: list[PackEntry] = []
        for entry in self.entries:
            if q in entry.path.lower():
                hits.append(entry)
                if len(hits) >= limit:
                    break
        return hits


def _parse_null_strings(blob: bytes, count: int) -> list[str]:
    out: list[str] = []
    pos = 0
    for _ in range(count):
        z = blob.find(b"\x00", pos)
        if z < 0:
            raise ValueError("dependency string truncated")
        out.append(blob[pos:z].decode("utf-8", errors="replace"))
        pos = z + 1
    if pos != len(blob):
        raise ValueError("dependency index has trailing bytes")
    return out


def _parse_file_index(
    blob: bytes,
    count: int,
    data_start: int,
    *,
    with_timestamps: bool,
) -> tuple[list[PackEntry], int]:
    """Parse PFH4 index entries: u32 size, optional u32 timestamp, null-terminated path."""
    pos = 0
    offset = data_start
    entries: list[PackEntry] = []
    for _ in range(count):
        if pos + 4 > len(blob):
            raise ValueError("file index truncated while reading size")
        size = struct.unpack_from("<I", blob, pos)[0]
        pos += 4
        if with_timestamps:
            if pos + 4 > len(blob):
                raise ValueError("file index truncated while reading timestamp")
            pos += 4  # timestamp ignored for editing
        z = blob.find(b"\x00", pos)
        if z < 0:
            raise ValueError("file index truncated while reading path")
        path = blob[pos:z].decode("utf-8", errors="replace")
        pos = z + 1
        entries.append(PackEntry(path=path, size=size, offset=offset))
        offset += size
    return entries, pos


def write_pack(
    destination: str | Path,
    files: Mapping[str, bytes] | Iterable[tuple[str, bytes]],
    *,
    pack_type: int = PFH_TYPE_MOD,
    dependencies: Iterable[str] = (),
    timestamp: int | None = None,
) -> Path:
    """Write a new unencrypted PFH4 pack with the given files.

    Paths may use `/` or `\\`; they are stored with backslashes and sorted
    case-insensitively, matching RPFM write order.
    """
    dest = Path(destination)
    if isinstance(files, Mapping):
        items = list(files.items())
    else:
        items = list(files)

    normalized: list[tuple[str, bytes]] = []
    for path, data in items:
        path_bs = path.replace("/", "\\")
        if not path_bs:
            raise ValueError("empty packed path")
        if "\x00" in path_bs:
            raise ValueError(f"path contains null byte: {path_bs!r}")
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError(f"payload for {path_bs} must be bytes")
        if len(data) > 0xFFFFFFFF:
            raise ValueError(f"file too large for PFH4: {path_bs}")
        normalized.append((path_bs, bytes(data)))

    normalized.sort(key=lambda item: item[0].lower())

    dep_list = list(dependencies)
    dep_index = bytearray()
    for dep in dep_list:
        dep_index.extend(dep.encode("utf-8"))
        dep_index.append(0)

    file_index = bytearray()
    for path_bs, data in normalized:
        file_index.extend(struct.pack("<I", len(data)))
        file_index.extend(path_bs.encode("utf-8"))
        file_index.append(0)

    ts = int(time.time()) if timestamp is None else int(timestamp)
    header = struct.pack(
        "<4s6I",
        PFH4_MAGIC,
        pack_type & 0xF,
        len(dep_list),
        len(dep_index),
        len(normalized),
        len(file_index),
        ts,
    )

    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=dest.name + ".", suffix=".tmp", dir=dest.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(header)
            out.write(dep_index)
            out.write(file_index)
            for _, data in normalized:
                out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp_name, dest)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return dest
