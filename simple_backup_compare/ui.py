"""Browser UI: one local page, served by Python's own http.server.

Security:
- listens on 127.0.0.1 only, on a free port picked by the system
- every request needs the random session token (page: ?t=, API: X-Token header)
- the Host header must be 127.0.0.1:<port> or localhost:<port> (blocks DNS rebinding),
  and an Origin header, when sent, must match it
- the page loads nothing from the internet; a Content-Security-Policy with a per-load
  nonce allows only its own inline script and style, and fetches to itself
- file names reach the page as JSON and are shown with textContent, never as HTML
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
import subprocess
import sys
import threading
import traceback
import webbrowser
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from . import phone
from .clones import Clone, Kind, detect_clones
from .review import default_selection, describe, selectable
from .scan import DEFAULT_EXCLUDES, IS_WINDOWS, ScanResult, Status, compare, error_text, key
from .stage import (
    FILES_DIR,
    UsageError,
    check_paths,
    check_space,
    default_out,
    stage,
    write_report,
)

PAGE = (Path(__file__).with_name("ui.html")).read_text(encoding="utf-8")
MAX_BODY = 64 * 1024 * 1024  # the list of ticked ids for a very large scan

# Runs in a separate Python: tkinter wants its own main thread.
_BROWSE = r"""
import sys, tkinter, tkinter.filedialog
root = tkinter.Tk()
root.withdraw()
root.attributes("-topmost", True)
path = tkinter.filedialog.askdirectory(
    parent=root, title=sys.argv[1], initialdir=sys.argv[2] or None, mustexist=True
)
sys.stdout.buffer.write((path or "").encode("utf-8"))
"""


class Busy(Exception):
    pass


def clean_path(value: Any) -> str | None:
    """A path typed or pasted into the page. Explorer's "Copy as path" adds quotes."""
    if not isinstance(value, str):
        return None
    value = value.strip().strip('"').strip()
    if phone.is_phone(value):
        return phone.clean(value)
    return os.path.abspath(os.path.expanduser(value)) if value else None


def _clone_payload(result: ScanResult, clones: list[Clone] | None) -> list[dict] | None:
    """Clones with the page's item ids (an item's id is its position in result.items)."""
    if clones is None:
        return None
    ids = {key(i.rel): n for n, i in enumerate(result.items)}
    news = {key(i.rel) for i in result.items if i.status is Status.NEW}
    return [
        {
            "backup_id": ids[key(c.backup_rel)],
            "kind": c.kind.value,
            "source_path": c.source_rel,
            "source_id": ids.get(key(c.source_rel)) if c.source_rel and key(c.source_rel) in news else None,
            "note": c.note,
        }
        for c in clones
    ]


class Session:
    """Everything one browser page works on. One job (compare or stage) at a time."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.job: dict[str, Any] = {"kind": None, "running": False, "progress": "", "error": None}
        self.result: ScanResult | None = None
        self.source = self.backup = ""
        self.use_hash = False
        self.suggested_out = ""
        self.clones: list[Clone] | None = None
        self.staged: dict[str, Any] | None = None

    # ------------------------------------------------------------ jobs

    def _progress(self, text: str) -> None:
        with self.lock:
            self.job["progress"] = text

    def _start(self, kind: str, work: Callable[[], None]) -> None:
        with self.lock:
            if self.job["running"]:
                raise Busy
            self.job = {"kind": kind, "running": True, "progress": "", "error": None}

        def run() -> None:
            try:
                work()
            except Exception as exc:  # shown on the page; details in the terminal
                if isinstance(exc, OSError):
                    where = f"{exc.filename}: " if exc.filename else ""
                    message = f"{where}{error_text(exc)}"
                else:
                    message = str(exc) or type(exc).__name__
                    traceback.print_exc()
                with self.lock:
                    self.job["error"] = message
            finally:
                with self.lock:
                    self.job["running"] = False

        threading.Thread(target=run, daemon=True).start()

    # ------------------------------------------------------------ API

    def init(self, _: dict) -> dict:
        return {"default_excludes": list(DEFAULT_EXCLUDES), "windows": IS_WINDOWS}

    def job_state(self, _: dict) -> dict:
        with self.lock:
            return dict(self.job)

    def browse(self, body: dict) -> dict:
        title = {"source": "Source folder", "backup": "Backup folder"}.get(body.get("which"), "Folder")
        current = clean_path(body.get("current")) or ""
        try:
            done = subprocess.run(
                [sys.executable, "-I", "-c", _BROWSE, title, current if os.path.isdir(current) else ""],
                capture_output=True,
                timeout=3600,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise UsageError(f"Couldn't open the folder dialog ({exc}). Type or paste the path.") from None
        if done.returncode != 0:
            raise UsageError("No folder dialog available here (tkinter missing?). Type or paste the path.")
        path = done.stdout.decode("utf-8", "replace")
        return {"path": os.path.normpath(path) if path else None}

    def browse_phone(self, body: dict) -> dict:
        title = {"source": "Source folder", "backup": "Backup folder"}.get(body.get("which"), "Folder")
        return {"path": phone.pick(f"{title}: pick a folder on the phone")}

    def compare(self, body: dict) -> dict:
        source, backup = clean_path(body.get("source")), clean_path(body.get("backup"))
        if not source or not backup:
            raise UsageError("Pick both the source and the backup folder.")
        out = clean_path(body.get("out")) or default_out(source)
        check_paths(source, backup, out)
        extra = [p for p in body.get("excludes", []) if isinstance(p, str) and p.strip()]
        local = not (phone.is_phone(source) or phone.is_phone(backup))
        use_hash = local and bool(body.get("hash"))  # both would read whole files from the phone
        detect = local and bool(body.get("detect"))

        def work() -> None:
            result = compare(
                source,
                backup,
                excludes=[*DEFAULT_EXCLUDES, *extra],
                use_hash=use_hash,
                progress=lambda side, n: self._progress(f"Scanning {side}: {n:,} items"),
            )
            clones = self._detect(result, source, backup) if detect else None
            with self.lock:
                self.result, self.source, self.backup, self.use_hash = result, source, backup, use_hash
                self.suggested_out, self.clones, self.staged = out, clones, None

        self._start("compare", work)
        return {}

    def _detect(self, result: ScanResult, source: str, backup: str) -> list[Clone]:
        clones, errors = detect_clones(
            result, source, backup,
            progress=lambda n, total: self._progress(f"Looking for renamed and moved files: {n:,} of {total:,}"),
        )
        result.errors.extend(errors)
        return clones

    def detect(self, _: dict) -> dict:
        """Clone detection on the current comparison, when it wasn't ticked at the start."""
        with self.lock:
            result, source, backup = self.result, self.source, self.backup
        if result is None:
            raise UsageError("Nothing compared yet.")
        if result.size_only:
            raise UsageError("Renamed files can't be detected with a phone.")

        def work() -> None:
            clones = self._detect(result, source, backup)
            with self.lock:
                self.clones = clones

        self._start("detect", work)
        return {}

    def clones_state(self, _: dict) -> dict:
        with self.lock:
            result, clones = self.result, self.clones
        if result is None:
            raise UsageError("Nothing compared yet.")
        return {"clones": _clone_payload(result, clones), "errors": result.errors}

    def items(self, _: dict) -> dict:
        with self.lock:  # one consistent snapshot, even if a comparison finishes meanwhile
            result, source, backup = self.result, self.source, self.backup
            out, use_hash, clones = self.suggested_out, self.use_hash, self.clones
        if result is None:
            raise UsageError("Nothing compared yet.")
        pickable = {key(i.rel) for i in selectable(result.items)}
        default = {key(i.rel) for i in default_selection(result.items)}
        return {
            "source": source,
            "backup": backup,
            "out": out,
            "hash": use_hash,
            "size_only": result.size_only,
            "sep": os.sep,
            "unchanged": result.unchanged,
            "excluded": result.excluded,
            "skipped": result.skipped,
            "errors": result.errors,
            "clones": _clone_payload(result, clones),
            "items": [
                {
                    "id": n,
                    "status": i.status.value,
                    "parts": i.rel.split(os.sep),
                    "dir": i.is_dir,
                    "size": i.size,
                    "src": i.src_mtime,
                    "dst": i.dst_mtime,
                    "reason": i.reason,
                    "pick": key(i.rel) in pickable,
                    "on": key(i.rel) in default,
                }
                for n, i in enumerate(result.items)
            ],
        }

    def stage(self, body: dict) -> dict:
        with self.lock:
            result, source, backup, use_hash = self.result, self.source, self.backup, self.use_hash
            clones = self.clones
        if result is None:
            raise UsageError("Nothing compared yet.")
        ids = body.get("ids")
        if not isinstance(ids, list) or not all(isinstance(n, int) for n in ids):
            raise UsageError("Bad selection.")
        pickable = {key(i.rel) for i in selectable(result.items)}
        wanted = set(ids)
        selection = [
            i for n, i in enumerate(result.items) if n in wanted and key(i.rel) in pickable
        ]
        if not selection:
            raise UsageError("Nothing is ticked.")
        out = clean_path(body.get("out")) or default_out(source)
        check_paths(source, backup, out)  # again, right before writing
        check_space(selection, out)

        def work() -> None:
            outcome = stage(
                selection,
                source,
                out,
                use_hash=use_hash,
                progress=lambda n, total: self._progress(f"Copying {n:,} of {total:,}"),
            )
            report = write_report(
                out, source=source, backup=backup, result=result,
                selection=selection, outcome=outcome, use_hash=use_hash, clones=clones,
            )
            with self.lock:
                self.staged = {
                    "out": out,
                    "files": os.path.join(out, FILES_DIR),
                    "report": report,
                    "backup": backup,
                    "phone_backup": phone.is_phone(backup),
                    "text": describe(outcome.staged),
                    "replaces": sum(1 for i in outcome.staged if i.status is not Status.NEW),
                    "renames": sum(1 for c in clones or [] if c.kind is Kind.RENAMED),
                    "errors": outcome.errors,
                    "warnings": outcome.warnings,
                }

        self._start("stage", work)
        return {}

    def staged_state(self, _: dict) -> dict:
        with self.lock:
            if self.staged is None:
                raise UsageError("Nothing staged yet.")
            return dict(self.staged)

    def open(self, body: dict) -> dict:
        """Open the staging folder or its report. Only paths this session created."""
        with self.lock:
            staged = self.staged
        if staged is None:
            raise UsageError("Nothing staged yet.")
        path = {"folder": staged["files"], "report": staged["report"]}.get(body.get("what"))
        if path is None:
            raise UsageError("Unknown item.")
        if not IS_WINDOWS:
            raise UsageError(f"Opening only works on Windows. It is here: {path}")
        os.startfile(path)  # type: ignore[attr-defined]
        return {}


def make_server(session: Session, token: str, port: int = 0) -> ThreadingHTTPServer:
    routes: dict[str, Callable[[dict], dict]] = {
        "/api/init": session.init,
        "/api/job": session.job_state,
        "/api/browse": session.browse,
        "/api/browse-phone": session.browse_phone,
        "/api/compare": session.compare,
        "/api/items": session.items,
        "/api/detect": session.detect,
        "/api/clones": session.clones_state,
        "/api/stage": session.stage,
        "/api/staged": session.staged_state,
        "/api/open": session.open,
    }
    token_bytes = token.encode()

    class Handler(BaseHTTPRequestHandler):
        server_version = "simple-backup-compare"
        sys_version = ""

        def log_message(self, format: str, *args: Any) -> None:  # keep the terminal quiet
            pass

        def _allowed_hosts(self) -> set[str]:
            port = self.server.server_address[1]
            return {f"127.0.0.1:{port}", f"localhost:{port}"}

        def _send(self, status: int, body: bytes, content_type: str, extra: dict | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            for name, value in (extra or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data: Any) -> None:
            self._send(status, json.dumps(data).encode(), "application/json; charset=utf-8")

        def _token_ok(self, given: str | None) -> bool:
            return given is not None and hmac.compare_digest(given.encode(), token_bytes)

        def _host_ok(self) -> bool:
            hosts = self._allowed_hosts()
            if self.headers.get("Host", "") not in hosts:
                return False
            origin = self.headers.get("Origin")
            return origin is None or origin in {f"http://{h}" for h in hosts}

        def do_GET(self) -> None:
            url = urlsplit(self.path)
            if not self._host_ok():
                return self._send(HTTPStatus.FORBIDDEN, b"Forbidden", "text/plain")
            if url.path != "/":
                return self._send(HTTPStatus.NOT_FOUND, b"Not found", "text/plain")
            if not self._token_ok(parse_qs(url.query).get("t", [None])[0]):
                return self._send(
                    HTTPStatus.FORBIDDEN,
                    b"Forbidden: open the address printed in the terminal.",
                    "text/plain",
                )
            nonce = secrets.token_urlsafe(16)
            csp = (
                "default-src 'none'; "
                f"script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
                "connect-src 'self'; "
                "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
            )
            page = PAGE.replace("__NONCE__", nonce).encode()
            self._send(HTTPStatus.OK, page, "text/html; charset=utf-8", {"Content-Security-Policy": csp})

        def do_POST(self) -> None:
            if not self._host_ok() or not self._token_ok(self.headers.get("X-Token")):
                return self._json(HTTPStatus.FORBIDDEN, {"error": "Forbidden"})
            if not self.headers.get("Content-Type", "").startswith("application/json"):
                return self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "JSON only"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = -1
            if not 0 <= length <= MAX_BODY:
                return self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Request too large"})
            path = urlsplit(self.path).path
            if path == "/api/quit":
                self._json(HTTPStatus.OK, {})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            route = routes.get(path)
            if route is None:
                return self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self._json(HTTPStatus.BAD_REQUEST, {"error": "Bad request"})
            try:
                self._json(HTTPStatus.OK, route(body))
            except UsageError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Busy:
                self._json(HTTPStatus.CONFLICT, {"error": "Still working on the previous step."})
            except OSError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": error_text(exc)})
            except Exception:
                traceback.print_exc()
                self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Unexpected error, see the terminal."})

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server


def serve(open_browser: bool = True, port: int = 0) -> int:
    token = secrets.token_urlsafe(32)
    server = make_server(Session(), token, port)
    url = f"http://127.0.0.1:{server.server_address[1]}/?t={token}"
    print(f"Simple Backup Compare is running at:\n  {url}", flush=True)
    print("Keep this window open. Stop with Ctrl+C or the Quit button on the page.", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    print("Stopped.")
    return 0
