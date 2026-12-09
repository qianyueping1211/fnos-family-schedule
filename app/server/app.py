#!/usr/bin/env python3
"""
家庭排班排课 (Family Schedule) - Native fnOS Web Application
Zero-dependency Python 3 backend (http.server + sqlite3) serving API and static UI.
No login required.
"""

import argparse
import json
import mimetypes
import os
import posixpath
import signal
import socketserver
import sys
import threading
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

from db import ScheduleDB
from updater import UpdateManager, get_installed_version


STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
GATEWAY_PREFIX = "/app/family-schedule"
BOOT_VERSION = get_installed_version()


class ScheduleHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address: Tuple[str, int], handler_cls, db: ScheduleDB, updater: Optional[UpdateManager] = None):
        super().__init__(server_address, handler_cls)
        self.db = db
        self.updater = updater or UpdateManager(boot_version=BOOT_VERSION)


if hasattr(socketserver, "UnixStreamServer"):
    class ScheduleUnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
        daemon_threads = True

        def __init__(self, socket_path: str, handler_cls, db: ScheduleDB, updater: Optional[UpdateManager] = None):
            super().__init__(socket_path, handler_cls)
            self.db = db
            self.updater = updater or UpdateManager(boot_version=BOOT_VERSION)
else:
    ScheduleUnixHTTPServer = None  # type: ignore[assignment]


class ScheduleRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def address_string(self) -> str:
        # UnixStreamServer passes client_address = "" instead of (host, port)
        if isinstance(self.client_address, tuple) and self.client_address:
            return str(self.client_address[0])
        return "unix-gateway"

    def log_message(self, format: str, *args: Any) -> None:
        sys.stderr.write(f"[{self.log_date_time_string()}] {self.address_string()} - {format % args}\n")

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        if length > 5 * 1024 * 1024:
            raise ValueError("请求体过大")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _serve_static(self, rel_path: str) -> None:
        clean = posixpath.normpath(unquote(rel_path)).lstrip("/")
        if clean in ("", "."):
            clean = "index.html"
        # Prevent path traversal
        full_path = os.path.abspath(os.path.join(STATIC_DIR, *clean.split("/")))
        static_root = os.path.abspath(STATIC_DIR)
        if not (full_path == static_root or full_path.startswith(static_root + os.sep)):
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "Forbidden"})
            return
        if not os.path.isfile(full_path):
            # SPA fallback for unknown non-api paths
            if not clean.startswith("api/"):
                full_path = os.path.join(static_root, "index.html")
            else:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not Found"})
                return

        mime, _ = mimetypes.guess_type(full_path)
        if not mime:
            mime = "application/octet-stream"
        if mime.startswith("text/") or mime in ("application/javascript", "application/json"):
            mime = f"{mime}; charset=utf-8"

        with open(full_path, "rb") as f:
            data = f.read()
        if clean == "index.html":
            html = data.decode("utf-8")
            html = (
                html.replace('href="style.css"', f'href="style.css?v={BOOT_VERSION}"')
                .replace('src="lunar.js"', f'src="lunar.js?v={BOOT_VERSION}"')
                .replace('src="app.js"', f'src="app.js?v={BOOT_VERSION}"')
            )
            data = html.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _dispatch(self, method: str) -> None:
        parsed = urlparse(self.path)
        raw_path = parsed.path
        qs = parse_qs(parsed.query)
        db: ScheduleDB = self.server.db  # type: ignore[attr-defined]

        # Support both root (/) and fnOS App Gateway prefix (/app/family-schedule/)
        if raw_path == GATEWAY_PREFIX and method == "GET":
            self.send_response(HTTPStatus.MOVED_PERMANENTLY)
            self.send_header("Location", GATEWAY_PREFIX + "/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if raw_path.startswith(GATEWAY_PREFIX + "/"):
            path = raw_path[len(GATEWAY_PREFIX):]
        else:
            path = raw_path

        try:
            if not path.startswith("/api/"):
                if method == "GET":
                    self._serve_static(path)
                else:
                    self._send_json(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "Method not allowed"})
                return

            # Health check
            if path == "/api/health" and method == "GET":
                self._send_json(HTTPStatus.OK, {"ok": True, "version": BOOT_VERSION})
                return

            # In-app one-click update
            updater: UpdateManager = self.server.updater  # type: ignore[attr-defined]
            if path == "/api/update/check" and method == "GET":
                inc_pre = qs.get("prerelease", ["1"])[0] not in ("0", "false", "False")
                proxy = qs.get("proxy", [None])[0]
                if proxy is None:
                    proxy = str(db.get_settings().get("update_proxy") or "")
                self._send_json(HTTPStatus.OK, updater.check_update(include_prerelease=inc_pre, proxy=proxy))
                return
            if path == "/api/update/status" and method == "GET":
                self._send_json(HTTPStatus.OK, updater.get_status())
                return
            if path == "/api/update/apply" and method == "POST":
                data = self._read_json_body()
                inc_pre = bool(data.get("include_prerelease", True))
                proxy = data.get("proxy")
                if proxy is None:
                    proxy = str(db.get_settings().get("update_proxy") or "")
                self._send_json(HTTPStatus.OK, updater.start_update(include_prerelease=inc_pre, proxy=str(proxy)))
                return

            # Settings
            if path == "/api/settings":
                if method == "GET":
                    self._send_json(HTTPStatus.OK, db.get_settings())
                    return
                if method == "PUT":
                    data = self._read_json_body()
                    self._send_json(HTTPStatus.OK, db.update_settings(data))
                    return

            # Subjects
            if path == "/api/subjects":
                if method == "GET":
                    self._send_json(HTTPStatus.OK, {"subjects": db.get_subjects()})
                    return
                if method == "POST":
                    data = self._read_json_body()
                    self._send_json(HTTPStatus.OK, db.upsert_subject(data))
                    return
            if path.startswith("/api/subjects/") and method == "DELETE":
                sid = unquote(path[len("/api/subjects/"):]).strip("/")
                db.delete_subject(sid)
                self._send_json(HTTPStatus.OK, {"ok": True})
                return

            # Calendar range (shifts + merged courses)
            if path == "/api/calendar" and method == "GET":
                start = qs.get("start", [""])[0]
                end = qs.get("end", [""])[0]
                if not start or not end:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "缺少 start 或 end 参数"})
                    return
                self._send_json(HTTPStatus.OK, db.get_calendar_range(start, end))
                return

            # Recommend available slots for a date
            if path == "/api/recommend-slots" and method == "GET":
                d = qs.get("date", [""])[0]
                if not d:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "缺少 date 参数"})
                    return
                dur = qs.get("duration", [None])[0]
                ex_inst = qs.get("exclude_instance_id", [None])[0]
                ex_rule = qs.get("exclude_rule_id", [None])[0]
                res = db.recommend_slots(
                    d,
                    duration_min=int(dur) if dur else None,
                    exclude_instance_id=int(ex_inst) if ex_inst else None,
                    exclude_rule_id=int(ex_rule) if ex_rule else None,
                )
                self._send_json(HTTPStatus.OK, res)
                return

            # Shift overrides
            if path.startswith("/api/shifts/"):
                d = unquote(path[len("/api/shifts/"):]).strip("/")
                if method == "PUT":
                    data = self._read_json_body()
                    shift_code = str(data.get("shift_code", "")).strip()
                    if not shift_code:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": "缺少 shift_code"})
                        return
                    res = db.set_shift_override(d, shift_code, str(data.get("note", "")))
                    self._send_json(HTTPStatus.OK, res)
                    return
                if method == "DELETE":
                    res = db.clear_shift_override(d)
                    self._send_json(HTTPStatus.OK, res)
                    return

            # Single-day courses
            if path == "/api/courses" and method == "POST":
                data = self._read_json_body()
                created, conflict = db.create_course_instance(data)
                if conflict:
                    self._send_json(HTTPStatus.CONFLICT, conflict)
                    return
                self._send_json(HTTPStatus.CREATED, created)
                return

            if path.startswith("/api/courses/"):
                rest = path[len("/api/courses/"):].strip("/")
                if rest.isdigit():
                    inst_id = int(rest)
                    if method == "PUT":
                        data = self._read_json_body()
                        updated, conflict = db.update_course_instance(inst_id, data)
                        if conflict:
                            self._send_json(HTTPStatus.CONFLICT, conflict)
                            return
                        self._send_json(HTTPStatus.OK, updated)
                        return
                    if method == "DELETE":
                        db.delete_course_instance(inst_id)
                        self._send_json(HTTPStatus.OK, {"ok": True})
                        return

            # Weekly rules
            if path == "/api/weekly-rules":
                if method == "GET":
                    self._send_json(HTTPStatus.OK, {"rules": db.get_weekly_rules()})
                    return
                if method == "POST":
                    data = self._read_json_body()
                    created, conflict = db.create_weekly_rule(data)
                    if conflict:
                        self._send_json(HTTPStatus.CONFLICT, conflict)
                        return
                    self._send_json(HTTPStatus.CREATED, created)
                    return

            if path.startswith("/api/weekly-rules/"):
                parts = [p for p in path[len("/api/weekly-rules/"):].split("/") if p]
                if len(parts) == 1 and parts[0].isdigit():
                    rule_id = int(parts[0])
                    if method == "PUT":
                        data = self._read_json_body()
                        updated, conflict = db.update_weekly_rule(rule_id, data)
                        if conflict:
                            self._send_json(HTTPStatus.CONFLICT, conflict)
                            return
                        self._send_json(HTTPStatus.OK, updated)
                        return
                    if method == "DELETE":
                        db.delete_weekly_rule(rule_id)
                        self._send_json(HTTPStatus.OK, {"ok": True})
                        return
                elif len(parts) == 2 and parts[0].isdigit() and method == "POST":
                    rule_id = int(parts[0])
                    action = parts[1]
                    data = self._read_json_body()
                    if action == "cancel":
                        res = db.cancel_weekly_occurrence(rule_id, str(data["date"]))
                        self._send_json(HTTPStatus.OK, res)
                        return
                    if action == "reschedule":
                        res, conflict = db.reschedule_weekly_occurrence(
                            rule_id=rule_id,
                            source_date=str(data["source_date"]),
                            target_date=str(data["target_date"]),
                            start_time=str(data["start_time"]),
                            duration_min=data.get("duration_min"),
                            note=str(data.get("note", "")),
                        )
                        if conflict:
                            self._send_json(HTTPStatus.CONFLICT, conflict)
                            return
                        self._send_json(HTTPStatus.OK, res)
                        return

            # Backup export / import
            if path == "/api/export" and method == "GET":
                self._send_json(HTTPStatus.OK, db.export_all())
                return
            if path == "/api/import" and method == "POST":
                data = self._read_json_body()
                db.import_all(data)
                self._send_json(HTTPStatus.OK, {"ok": True})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown endpoint: {method} {path}"})
        except KeyError as e:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": str(e).strip("'")})
        except ValueError as e:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
        except Exception as e:
            traceback.print_exc()
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"服务器内部错误: {e}"})

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_PUT(self) -> None:
        self._dispatch("PUT")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")


def create_server(host: str, port: int, db_path: str) -> ScheduleHTTPServer:
    db = ScheduleDB(db_path)
    return ScheduleHTTPServer((host, port), ScheduleRequestHandler, db)


def main() -> None:
    parser = argparse.ArgumentParser(description="排课 fnOS Web 服务")
    parser.add_argument("--host", default=os.environ.get("HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "18320")))
    parser.add_argument("--unix-socket", default=os.environ.get("GATEWAY_SOCKET", ""))
    parser.add_argument(
        "--db",
        default=os.environ.get(
            "SCHEDULE_DB_PATH",
            os.path.join(os.environ.get("TRIM_PKGVAR", os.path.dirname(os.path.abspath(__file__))), "schedule.db"),
        ),
    )
    args = parser.parse_args()

    db = ScheduleDB(args.db)
    updater = UpdateManager(var_dir=os.path.dirname(os.path.abspath(args.db)), boot_version=BOOT_VERSION)
    server = ScheduleHTTPServer((args.host, args.port), ScheduleRequestHandler, db, updater)
    unix_server = None
    unix_thread = None

    if args.unix_socket and ScheduleUnixHTTPServer is not None:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(args.unix_socket)), exist_ok=True)
            if os.path.exists(args.unix_socket):
                os.unlink(args.unix_socket)
            unix_server = ScheduleUnixHTTPServer(args.unix_socket, ScheduleRequestHandler, db, updater)
            os.chmod(args.unix_socket, 0o666)
            unix_thread = threading.Thread(target=unix_server.serve_forever, daemon=True)
            unix_thread.start()
            sys.stderr.write(f"Gateway Unix socket listening on {args.unix_socket}\n")
        except Exception as exc:
            sys.stderr.write(f"Warning: failed to bind Unix socket {args.unix_socket}: {exc}\n")

    def handle_signal(signum, frame):
        sys.stderr.write(f"Received signal {signum}, shutting down...\n")
        threading.Thread(target=server.shutdown, daemon=True).start()
        if unix_server is not None:
            threading.Thread(target=unix_server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    sys.stderr.write(f"Family Schedule server v{get_installed_version()} listening on http://{args.host}:{args.port} (db: {args.db})\n")
    try:
        server.serve_forever()
    finally:
        server.server_close()
        if unix_server is not None:
            unix_server.server_close()
            try:
                if os.path.exists(args.unix_socket):
                    os.unlink(args.unix_socket)
            except OSError:
                pass


if __name__ == "__main__":
    main()
