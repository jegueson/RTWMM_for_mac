"""Load RPFM Rome 2 table schemas from RON files."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


DEFAULT_SCHEMA_PATH = (
    Path(__file__).resolve().parents[2] / "vendor" / "schemas" / "schema_rom2.ron"
)


@dataclass(frozen=True, slots=True)
class FieldDef:
    name: str
    field_type: str
    is_key: bool = False
    default_value: str | None = None
    nested: "TableDefinition | None" = None


@dataclass(frozen=True, slots=True)
class TableDefinition:
    version: int
    fields: tuple[FieldDef, ...]


@dataclass
class Schema:
    version: int
    definitions: dict[str, list[TableDefinition]] = field(default_factory=dict)

    def definitions_for(self, table_name: str) -> list[TableDefinition]:
        """Return definitions for a DB folder name such as `_kv_experience_bonuses_tables`."""
        return list(self.definitions.get(table_name, []))

    def definition_for_version(self, table_name: str, version: int) -> TableDefinition | None:
        for d in self.definitions_for(table_name):
            if d.version == version:
                return d
        return None

    def definitions_for_version_zero(self, table_name: str) -> list[TableDefinition]:
        """Candidates when the DB header has no version marker (treat as version 0)."""
        return [d for d in self.definitions_for(table_name) if d.version < 1]


def load_schema(path: str | Path | None = None) -> Schema:
    schema_path = Path(path) if path else DEFAULT_SCHEMA_PATH
    text = schema_path.read_text(encoding="utf-8")
    raw = _RonParser(text).parse_value()
    if not isinstance(raw, dict):
        raise ValueError("schema root must be a struct")
    version = int(raw.get("version", 0))
    definitions_raw = raw.get("definitions", {})
    if not isinstance(definitions_raw, dict):
        raise ValueError("schema.definitions must be a map")

    definitions: dict[str, list[TableDefinition]] = {}
    for table_name, versions in definitions_raw.items():
        if not isinstance(versions, list):
            raise ValueError(f"definitions for {table_name} must be a list")
        parsed_versions: list[TableDefinition] = []
        for item in versions:
            parsed_versions.append(_parse_table_definition(item))
        definitions[str(table_name)] = parsed_versions
    return Schema(version=version, definitions=definitions)


def _parse_table_definition(raw: Any) -> TableDefinition:
    if not isinstance(raw, dict):
        raise ValueError("table definition must be a struct")
    version = int(raw["version"])
    fields_raw = raw.get("fields", [])
    if not isinstance(fields_raw, list):
        raise ValueError("fields must be a list")
    fields = tuple(_parse_field(f) for f in fields_raw)
    return TableDefinition(version=version, fields=fields)


def _parse_field(raw: Any) -> FieldDef:
    if not isinstance(raw, dict):
        raise ValueError("field must be a struct")
    name = str(raw["name"])
    field_type_raw = raw["field_type"]
    nested: TableDefinition | None = None
    if isinstance(field_type_raw, dict) and len(field_type_raw) == 1:
        # SequenceU32(( ... )) becomes {"SequenceU32": {version, fields, ...}}
        type_name, nested_raw = next(iter(field_type_raw.items()))
        nested = _parse_table_definition(nested_raw)
        field_type = str(type_name)
    else:
        field_type = str(field_type_raw)

    default = raw.get("default_value")
    if default is None or default == "None":
        default_value = None
    elif isinstance(default, dict) and "Some" in default:
        default_value = str(default["Some"])
    else:
        # RON Option::Some("0") may already be flattened by parser as ("Some", "0") style
        default_value = str(default) if default not in (None, "None") else None

    return FieldDef(
        name=name,
        field_type=field_type,
        is_key=bool(raw.get("is_key", False)),
        default_value=default_value,
        nested=nested,
    )


class _RonParser:
    """Minimal RON subset parser for RPFM schema files."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.i = 0
        self.n = len(text)

    def parse_value(self) -> Any:
        self._skip_ws()
        ch = self._peek()
        if ch == "(":
            return self._parse_struct_or_tuple()
        if ch == "{":
            return self._parse_map()
        if ch == "[":
            return self._parse_list()
        if ch == '"':
            return self._parse_string()
        if ch.isdigit() or ch == "-":
            return self._parse_number()
        return self._parse_ident_or_constructor()

    def _peek(self) -> str:
        if self.i >= self.n:
            return ""
        return self.text[self.i]

    def _next(self) -> str:
        ch = self.text[self.i]
        self.i += 1
        return ch

    def _skip_ws(self) -> None:
        while self.i < self.n:
            ch = self.text[self.i]
            if ch.isspace():
                self.i += 1
                continue
            if ch == "/" and self.i + 1 < self.n and self.text[self.i + 1] == "/":
                while self.i < self.n and self.text[self.i] != "\n":
                    self.i += 1
                continue
            break

    def _expect(self, expected: str) -> None:
        self._skip_ws()
        if not self.text.startswith(expected, self.i):
            raise ValueError(f"expected {expected!r} at {self.i}")
        self.i += len(expected)

    def _parse_string(self) -> str:
        self._expect('"')
        out: list[str] = []
        while True:
            if self.i >= self.n:
                raise ValueError("unterminated string")
            ch = self._next()
            if ch == '"':
                break
            if ch == "\\":
                esc = self._next()
                mapping = {'"': '"', "\\": "\\", "n": "\n", "r": "\r", "t": "\t"}
                out.append(mapping.get(esc, esc))
            else:
                out.append(ch)
        return "".join(out)

    def _parse_number(self) -> int | float:
        start = self.i
        if self._peek() == "-":
            self.i += 1
        while self._peek().isdigit():
            self.i += 1
        if self._peek() == ".":
            self.i += 1
            while self._peek().isdigit():
                self.i += 1
            return float(self.text[start : self.i])
        return int(self.text[start : self.i])

    def _parse_ident(self) -> str:
        start = self.i
        while True:
            ch = self._peek()
            if ch.isalnum() or ch in "_":
                self.i += 1
            else:
                break
        if start == self.i:
            raise ValueError(f"expected identifier at {self.i}")
        return self.text[start : self.i]

    def _parse_ident_or_constructor(self) -> Any:
        ident = self._parse_ident()
        if ident == "true":
            return True
        if ident == "false":
            return False
        if ident == "None":
            return None
        self._skip_ws()
        if self._peek() == "(":
            # Constructor: Some("x") or SequenceU32(( ... ))
            inner = self._parse_struct_or_tuple()
            if ident == "Some":
                # Some("0") -> {"Some": "0"} or just unwrap for default_value handling
                if isinstance(inner, dict) and not inner:
                    return {"Some": None}
                if isinstance(inner, dict) and len(inner) == 1 and 0 in inner:
                    # tuple-like single unnamed value shouldn't happen
                    return {"Some": inner[0]}
                if isinstance(inner, dict) and all(isinstance(k, int) for k in inner):
                    # positional tuple stored as {0: val}
                    return {"Some": inner[0]}
                if isinstance(inner, (str, int, float, bool)) or inner is None:
                    return {"Some": inner}
                # Some with one positional: parser may return {"_tuple": [val]}
                if isinstance(inner, dict) and "_tuple" in inner:
                    tup = inner["_tuple"]
                    return {"Some": tup[0] if tup else None}
                return {"Some": inner}
            return {ident: inner}
        return ident

    def _parse_list(self) -> list[Any]:
        self._expect("[")
        items: list[Any] = []
        while True:
            self._skip_ws()
            if self._peek() == "]":
                self.i += 1
                break
            items.append(self.parse_value())
            self._skip_ws()
            if self._peek() == ",":
                self.i += 1
                continue
            if self._peek() == "]":
                self.i += 1
                break
            raise ValueError(f"expected ',' or ']' in list at {self.i}")
        return items

    def _parse_map(self) -> dict[Any, Any]:
        self._expect("{")
        out: dict[Any, Any] = {}
        while True:
            self._skip_ws()
            if self._peek() == "}":
                self.i += 1
                break
            key = self.parse_value()
            self._skip_ws()
            self._expect(":")
            value = self.parse_value()
            out[key] = value
            self._skip_ws()
            if self._peek() == ",":
                self.i += 1
                continue
            if self._peek() == "}":
                self.i += 1
                break
            raise ValueError(f"expected ',' or '}}' in map at {self.i}")
        return out

    def _parse_struct_or_tuple(self) -> Any:
        self._expect("(")
        self._skip_ws()
        if self._peek() == ")":
            self.i += 1
            return {}

        # Peek whether this is a named struct (ident :) or a tuple/value list.
        save = self.i
        try:
            maybe_ident = self._parse_ident()
            self._skip_ws()
            is_named = self._peek() == ":"
        except ValueError:
            is_named = False
            maybe_ident = None
        self.i = save

        if is_named:
            out: dict[str, Any] = {}
            while True:
                self._skip_ws()
                if self._peek() == ")":
                    self.i += 1
                    break
                key = self._parse_ident()
                self._skip_ws()
                self._expect(":")
                value = self.parse_value()
                out[key] = value
                self._skip_ws()
                if self._peek() == ",":
                    self.i += 1
                    continue
                if self._peek() == ")":
                    self.i += 1
                    break
                raise ValueError(f"expected ',' or ')' in struct at {self.i}")
            return out

        # Tuple / positional: ( value, value, ... ) or single wrapped value Some("x")
        values: list[Any] = []
        while True:
            self._skip_ws()
            if self._peek() == ")":
                self.i += 1
                break
            values.append(self.parse_value())
            self._skip_ws()
            if self._peek() == ",":
                self.i += 1
                continue
            if self._peek() == ")":
                self.i += 1
                break
            raise ValueError(f"expected ',' or ')' in tuple at {self.i}")
        if len(values) == 1:
            return values[0]
        return {"_tuple": values}
