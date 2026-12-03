"""Editing session: base pack + override pack + unsaved changes."""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .db import (
    DbTable,
    apply_cell_edit,
    decode_db,
    encode_db,
    table_name_from_path,
)
from .esf import EsfDocument, EsfError, faction_economics
from .loc import LocEntry, LocFile, decode_loc, decode_text_file, encode_loc, encode_text_file
from .packfile import PackEntry, PackFile, write_pack
from .schema import Schema, load_schema

DEFAULT_OVERRIDE_PACK_NAME = "wotg_mac_edit.pack"
DEFAULT_BASE_PACK = Path.home() / (
    "Library/Application Support/Steam/steamapps/common/"
    "Total War Rome II/TotalWarRome2Data/data/_wotgpatch20.pack"
)
DEFAULT_USER_SCRIPT = Path.home() / (
    "Library/Application Support/Feral Interactive/Total War ROME II/"
    "VFS/User/AppData/Roaming/The Creative Assembly/Rome2/scripts/user.script.txt"
)


@dataclass
class OpenedFile:
    path: str
    kind: str  # db | loc | text | esf | binary
    editable: bool
    error: str | None = None
    table: DbTable | None = None
    loc: LocFile | None = None
    text: str | None = None
    raw: bytes | None = None
    esf: dict[str, Any] | None = None


@dataclass
class Session:
    base_path: Path
    override_path: Path
    user_script_path: Path
    schema: Schema
    base: PackFile
    override: PackFile | None = None
    edits: dict[str, bytes] = field(default_factory=dict)
    dirty: bool = False
    esf_docs: dict[str, EsfDocument] = field(default_factory=dict)

    @classmethod
    def open(
        cls,
        base_pack: str | Path | None = None,
        *,
        schema_path: str | Path | None = None,
        user_script: str | Path | None = None,
        override_name: str | None = None,
    ) -> "Session":
        base_path = Path(base_pack).expanduser() if base_pack else DEFAULT_BASE_PACK
        name = override_name or DEFAULT_OVERRIDE_PACK_NAME
        if not name.endswith(".pack"):
            raise ValueError("override_name must end with .pack")
        override_path = base_path.with_name(name)
        user_script_path = (
            Path(user_script).expanduser() if user_script else DEFAULT_USER_SCRIPT
        )
        schema = load_schema(schema_path)
        base = PackFile(base_path)
        override = PackFile(override_path) if override_path.is_file() else None
        return cls(
            base_path=base_path,
            override_path=override_path,
            user_script_path=user_script_path,
            schema=schema,
            base=base,
            override=override,
        )

    def all_paths(self) -> list[str]:
        paths = {e.path for e in self.base.entries}
        if self.override:
            paths.update(e.path for e in self.override.entries)
        paths.update(self.edits)
        return sorted(paths, key=str.lower)

    def search(self, query: str, limit: int = 500) -> list[dict[str, Any]]:
        q = query.lower().replace("/", "\\")
        hits: list[dict[str, Any]] = []
        for path in self.all_paths():
            if q in path.lower():
                entry = self._resolve_entry(path)
                hits.append(
                    {
                        "path": path,
                        "size": len(self.edits[path]) if path in self.edits else (entry.size if entry else 0),
                        "source": self._source_of(path),
                    }
                )
                if len(hits) >= limit:
                    break
        return hits

    def tree_children(self, prefix: str = "") -> dict[str, Any]:
        """Return immediate child folders and files under prefix."""
        prefix_bs = prefix.replace("/", "\\")
        if prefix_bs and not prefix_bs.endswith("\\"):
            prefix_bs += "\\"
        folders: set[str] = set()
        files: list[dict[str, Any]] = []
        for path in self.all_paths():
            if prefix_bs and not path.startswith(prefix_bs):
                continue
            rest = path[len(prefix_bs) :] if prefix_bs else path
            if "\\" in rest:
                folders.add(rest.split("\\", 1)[0])
            elif rest:
                entry = self._resolve_entry(path)
                files.append(
                    {
                        "path": path,
                        "name": rest,
                        "size": len(self.edits[path]) if path in self.edits else (entry.size if entry else 0),
                        "source": self._source_of(path),
                        "kind": self._guess_kind(path),
                    }
                )
        return {
            "prefix": prefix_bs.rstrip("\\"),
            "folders": sorted(folders, key=str.lower),
            "files": sorted(files, key=lambda f: f["name"].lower()),
        }

    def read_bytes(self, path: str) -> bytes:
        path_bs = path.replace("/", "\\")
        doc = self.esf_docs.get(path_bs)
        if doc is not None and doc.dirty:
            return doc.to_bytes()
        return self._stored_bytes(path_bs)

    def _stored_bytes(self, path_bs: str) -> bytes:
        if path_bs in self.edits:
            return self.edits[path_bs]
        if self.override and path_bs in self.override:
            return self.override.read_bytes(path_bs)
        return self.base.read_bytes(path_bs)

    def esf_document(self, path: str) -> EsfDocument:
        path_bs = path.replace("/", "\\")
        doc = self.esf_docs.get(path_bs)
        if doc is None:
            doc = EsfDocument(self._stored_bytes(path_bs))
            self.esf_docs[path_bs] = doc
        return doc

    def esf_children(self, path: str, offset: int | None = None) -> dict[str, Any]:
        doc = self.esf_document(path)
        view = doc.view
        return view.children(view.root_offset if offset is None else offset)

    def esf_find(self, path: str, name: str, limit: int = 200) -> list[dict[str, Any]]:
        return self.esf_document(path).view.find_records(name, limit=limit)

    def esf_factions(self, path: str) -> list[dict[str, Any]]:
        return faction_economics(self.esf_document(path).view)

    def esf_set_value(self, path: str, offset: int, value: Any) -> dict[str, Any]:
        doc = self.esf_document(path)
        doc.set_value(offset, value)
        self.dirty = True
        return doc.view.describe_node(offset)

    def open_file(self, path: str) -> OpenedFile:
        path_bs = path.replace("/", "\\")
        kind = self._guess_kind(path_bs)

        if kind == "esf":
            try:
                doc = self.esf_document(path_bs)
                allowed = doc.editable_range()
            except EsfError as exc:
                return OpenedFile(
                    path=path_bs,
                    kind="binary",
                    editable=False,
                    error=f"ESF not supported: {exc}",
                    raw=self._stored_bytes(path_bs),
                )
            return OpenedFile(
                path=path_bs,
                kind="esf",
                editable=True,
                esf={
                    "compressed": doc.compressed,
                    "root_offset": doc.view.root_offset,
                    "editable_range": list(allowed) if allowed else None,
                    "dirty": doc.dirty,
                    "size": len(doc.view.data),
                },
            )

        data = self.read_bytes(path_bs)

        if kind == "db":
            table_name = table_name_from_path(path_bs)
            result = decode_db(data, table_name, self.schema)
            if result.table and result.table.round_trip_ok:
                return OpenedFile(
                    path=path_bs,
                    kind="db",
                    editable=True,
                    table=result.table,
                )
            return OpenedFile(
                path=path_bs,
                kind="binary",
                editable=False,
                error=result.error or "DB table is not safely editable",
                raw=data,
            )

        if kind == "loc":
            try:
                loc = decode_loc(data)
            except Exception as exc:  # noqa: BLE001
                return OpenedFile(
                    path=path_bs, kind="binary", editable=False, error=str(exc), raw=data
                )
            return OpenedFile(
                path=path_bs,
                kind="loc",
                editable=bool(loc.round_trip_ok),
                loc=loc,
                error=loc.error,
            )

        if kind == "text":
            text, err = decode_text_file(data)
            if text is None:
                return OpenedFile(
                    path=path_bs, kind="binary", editable=False, error=err, raw=data
                )
            return OpenedFile(path=path_bs, kind="text", editable=True, text=text, raw=data)

        return OpenedFile(path=path_bs, kind="binary", editable=False, raw=data)

    def edit_db_cell(self, path: str, row: int, column: str, value: Any) -> OpenedFile:
        opened = self.open_file(path)
        if opened.kind != "db" or opened.table is None or not opened.editable:
            raise ValueError(opened.error or "file is not an editable DB table")
        apply_cell_edit(opened.table, row, column, value)
        self.edits[opened.path] = encode_db(opened.table)
        self.dirty = True
        return self.open_file(opened.path)

    def replace_loc_entries(self, path: str, entries: list[dict[str, Any]]) -> OpenedFile:
        opened = self.open_file(path)
        if opened.kind != "loc" or opened.loc is None or not opened.editable:
            raise ValueError(opened.error or "file is not an editable loc")
        loc = LocFile(
            version=opened.loc.version,
            entries=[
                LocEntry(
                    key=str(e["key"]),
                    text=str(e["text"]),
                    tooltip=bool(e.get("tooltip", False)),
                )
                for e in entries
            ],
        )
        encoded = encode_loc(loc)
        # Verify round-trip of the edited structure.
        check = decode_loc(encoded)
        if not check.round_trip_ok:
            raise ValueError("edited loc failed round-trip")
        self.edits[opened.path] = encoded
        self.dirty = True
        return self.open_file(opened.path)

    def replace_text(self, path: str, text: str) -> OpenedFile:
        opened = self.open_file(path)
        if opened.kind != "text" or not opened.editable:
            raise ValueError(opened.error or "file is not editable text")
        self.edits[opened.path] = encode_text_file(text, opened.raw)
        self.dirty = True
        return self.open_file(opened.path)

    def extract(self, path: str, destination: str | Path) -> Path:
        dest = Path(destination)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(self.read_bytes(path))
        return dest

    def save(self) -> dict[str, Any]:
        """Write override pack from previous override + current edits; update user.script."""
        for path_bs, doc in self.esf_docs.items():
            if doc.dirty:
                self.edits[path_bs] = doc.to_bytes()

        files: dict[str, bytes] = {}
        if self.override:
            for entry in self.override.entries:
                files[entry.path] = self.override.read_bytes(entry.path)
        files.update(self.edits)
        if not files:
            raise ValueError("nothing to save")

        write_pack(self.override_path, files, pack_type=3)
        script_result = self._ensure_user_script()
        self.override = PackFile(self.override_path)
        self.edits.clear()
        self.esf_docs.clear()
        self.dirty = False
        return {
            "override_pack": str(self.override_path),
            "file_count": len(files),
            "user_script": script_result,
        }

    def stats(self) -> dict[str, Any]:
        return {
            "base_pack": str(self.base_path),
            "base_files": len(self.base),
            "override_pack": str(self.override_path),
            "override_exists": self.override_path.is_file(),
            "override_files": len(self.override) if self.override else 0,
            "unsaved_edits": len(
                set(self.edits) | {p for p, d in self.esf_docs.items() if d.dirty}
            ),
            "dirty": self.dirty,
            "schema_tables": len(self.schema.definitions),
        }

    def _ensure_user_script(self) -> dict[str, Any]:
        self.user_script_path.parent.mkdir(parents=True, exist_ok=True)
        line = f'mod "{self.override_path.name}";'
        existing = ""
        if self.user_script_path.is_file():
            existing = self.user_script_path.read_text(encoding="utf-8", errors="replace")
            backup = self.user_script_path.with_suffix(self.user_script_path.suffix + ".bak")
            shutil.copy2(self.user_script_path, backup)
        else:
            backup = None

        # Rome II gives the first `mod` line the highest priority, so the
        # override must sit above the base mod or its files are shadowed.
        lines = [ln.strip() for ln in existing.splitlines() if ln.strip() and ln.strip() != line]
        lines.insert(0, line)
        content = "\n".join(lines) + "\n"
        self.user_script_path.write_text(content, encoding="utf-8")
        return {
            "path": str(self.user_script_path),
            "backup": str(backup) if backup else None,
            "content": content,
        }

    def _source_of(self, path: str) -> str:
        path_bs = path.replace("/", "\\")
        doc = self.esf_docs.get(path_bs)
        if path_bs in self.edits or (doc is not None and doc.dirty):
            return "edit"
        if self.override and path_bs in self.override:
            return "override"
        return "base"

    def _resolve_entry(self, path: str) -> PackEntry | None:
        path_bs = path.replace("/", "\\")
        if self.override:
            hit = self.override.resolve(path_bs)
            if hit:
                return hit
        return self.base.resolve(path_bs)

    @staticmethod
    def _guess_kind(path: str) -> str:
        p = path.replace("\\", "/").lower()
        if p.startswith("db/"):
            return "db"
        if p.endswith(".loc"):
            return "loc"
        if p.endswith(".esf"):
            return "esf"
        if p.endswith((".txt", ".lua", ".xml", ".csv", ".json")):
            return "text"
        return "binary"
