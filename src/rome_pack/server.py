"""Localhost HTTP UI for the Rome II pack editor."""

from __future__ import annotations

import argparse
import json
import mimetypes
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from .esf import EsfError
from .session import Session

STATIC_DIR = Path(__file__).with_name("static")
HOST = "127.0.0.1"
DEFAULT_PORT = 8765


class AppState:
    def __init__(self) -> None:
        self.session: Session | None = None

    def require(self) -> Session:
        if self.session is None:
            raise RuntimeError("no pack open")
        return self.session


STATE = AppState()


def _json_default(obj: Any) -> Any:
    if isinstance(obj, Path):
        return str(obj)
    raise TypeError(f"not JSON serializable: {type(obj)}")


def opened_to_dict(opened: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "path": opened.path,
        "kind": opened.kind,
        "editable": opened.editable,
        "error": opened.error,
    }
    if opened.table is not None:
        payload["table"] = {
            "table_name": opened.table.table_name,
            "version": opened.table.version,
            "guid": opened.table.guid,
            "columns": opened.table.columns,
            "rows": opened.table.rows,
            "round_trip_ok": opened.table.round_trip_ok,
        }
    if opened.loc is not None:
        payload["loc"] = {
            "version": opened.loc.version,
            "entries": [
                {"key": e.key, "text": e.text, "tooltip": e.tooltip} for e in opened.loc.entries
            ],
            "round_trip_ok": opened.loc.round_trip_ok,
        }
    if opened.text is not None:
        payload["text"] = opened.text
    if opened.esf is not None:
        payload["esf"] = opened.esf
    if opened.kind == "binary" and opened.raw is not None:
        payload["size"] = len(opened.raw)
        payload["preview_hex"] = opened.raw[:64].hex()
    return payload


class Handler(BaseHTTPRequestHandler):
    server_version = "RomePackEditor/0.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[http] {self.address_string()} {fmt % args}")

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, code: int, payload: Any) -> None:
        body = json.dumps(payload, default=_json_default).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8")

    def _read_json(self) -> Any:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length else b"{}"
        if not raw:
            return {}
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:  # noqa: N802
        try:
            self._handle_get()
        except Exception as exc:  # noqa: BLE001
            self._send_json(500, {"error": str(exc), "trace": traceback.format_exc()})

    def do_POST(self) -> None:  # noqa: N802
        try:
            self._handle_post()
        except Exception as exc:  # noqa: BLE001
            self._send_json(500, {"error": str(exc), "trace": traceback.format_exc()})

    def _handle_get(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path in {"/", "/index.html"}:
            return self._serve_static("index.html")
        if path.startswith("/static/"):
            return self._serve_static(path[len("/static/") :])

        if path == "/api/health":
            return self._send_json(200, {"ok": True})

        if path == "/api/stats":
            if STATE.session is None:
                return self._send_json(200, {"open": False})
            stats = STATE.session.stats()
            stats["open"] = True
            return self._send_json(200, stats)

        session = STATE.require()

        if path == "/api/search":
            q = qs.get("q", [""])[0]
            limit = int(qs.get("limit", ["500"])[0])
            return self._send_json(200, {"results": session.search(q, limit=limit)})

        if path == "/api/tree":
            prefix = qs.get("prefix", [""])[0]
            return self._send_json(200, session.tree_children(prefix))

        if path == "/api/file":
            file_path = qs.get("path", [""])[0]
            if not file_path:
                return self._send_json(400, {"error": "path required"})
            return self._send_json(200, opened_to_dict(session.open_file(file_path)))

        if path == "/api/extract":
            file_path = qs.get("path", [""])[0]
            dest = qs.get("dest", [""])[0]
            if not file_path or not dest:
                return self._send_json(400, {"error": "path and dest required"})
            out = session.extract(file_path, Path(dest).expanduser())
            return self._send_json(200, {"saved": str(out)})

        if path.startswith("/api/esf/"):
            file_path = qs.get("path", [""])[0]
            if not file_path:
                return self._send_json(400, {"error": "path required"})
            try:
                if path == "/api/esf/children":
                    raw_offset = qs.get("offset", [""])[0]
                    offset = int(raw_offset) if raw_offset else None
                    return self._send_json(200, session.esf_children(file_path, offset))
                if path == "/api/esf/find":
                    name = qs.get("name", [""])[0]
                    if not name:
                        return self._send_json(400, {"error": "name required"})
                    return self._send_json(200, {"results": session.esf_find(file_path, name)})
                if path == "/api/esf/factions":
                    return self._send_json(200, {"factions": session.esf_factions(file_path)})
            except EsfError as exc:
                return self._send_json(400, {"error": str(exc)})

        return self._send_json(404, {"error": "not found"})

    def _handle_post(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        body = self._read_json()

        if path == "/api/open":
            pack = body.get("pack")
            STATE.session = Session.open(pack)
            return self._send_json(200, STATE.session.stats() | {"open": True})

        session = STATE.require()

        if path == "/api/edit/db":
            opened = session.edit_db_cell(
                body["path"], int(body["row"]), str(body["column"]), body["value"]
            )
            return self._send_json(200, opened_to_dict(opened))

        if path == "/api/edit/loc":
            opened = session.replace_loc_entries(body["path"], body["entries"])
            return self._send_json(200, opened_to_dict(opened))

        if path == "/api/edit/text":
            opened = session.replace_text(body["path"], body["text"])
            return self._send_json(200, opened_to_dict(opened))

        if path == "/api/esf/set":
            try:
                node = session.esf_set_value(body["path"], int(body["offset"]), body["value"])
            except EsfError as exc:
                return self._send_json(400, {"error": str(exc)})
            return self._send_json(200, node)

        if path == "/api/save":
            result = session.save()
            return self._send_json(200, result)

        return self._send_json(404, {"error": "not found"})

    def _serve_static(self, relative: str) -> None:
        relative = unquote(relative)
        if ".." in relative.split("/"):
            return self._send_json(400, {"error": "invalid path"})
        target = (STATIC_DIR / relative).resolve()
        if not str(target).startswith(str(STATIC_DIR.resolve())):
            return self._send_json(400, {"error": "invalid path"})
        if not target.is_file():
            return self._send_json(404, {"error": "missing static file"})
        data = target.read_bytes()
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        self._send(200, data, ctype)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Rome II pack editor (localhost)")
    parser.add_argument("--pack", help="Path to base .pack file")
    parser.add_argument(
        "--override-name",
        default=None,
        help="Override pack filename written next to the base pack (default: wotg_mac_edit.pack)",
    )
    parser.add_argument(
        "--user-script",
        default=None,
        help="Path to Rome II user.script.txt (Feral Mac default is used when omitted)",
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-open", action="store_true", help="Do not auto-open the default pack")
    args = parser.parse_args(argv)

    if not args.no_open:
        try:
            STATE.session = Session.open(
                args.pack,
                user_script=args.user_script,
                override_name=args.override_name,
            )
            print(f"Opened {STATE.session.base_path} ({len(STATE.session.base)} files)")
        except Exception as exc:  # noqa: BLE001
            print(f"Warning: could not auto-open pack: {exc}")
            if args.pack:
                raise

    server = ThreadingHTTPServer((HOST, args.port), Handler)
    print(f"Rome II pack editor at http://{HOST}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down")
        server.server_close()


if __name__ == "__main__":
    main()
