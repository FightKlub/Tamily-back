"""The local server (brief §4, Phase 6): Tamily-Front's built site + a JSON API on localhost.

Only this laptop: it listens on 127.0.0.1, refuses any Host header but localhost / 127.0.0.1
(stops DNS-rebinding pages) and every POST must carry `X-Tamily: 1` with a JSON body, which a
page from another site cannot send without a CORS permission this server never gives. So no
login is needed and no other website open in the browser can save, run or push anything.
"""

from __future__ import annotations

import json
import mimetypes
import re
import sys
import traceback
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

MAX_BODY = 1_000_000  # styles.yaml or one entry: far below this
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".json": "application/json",
         ".txt": "text/plain; charset=utf-8", ".ttf": "font/ttf", ".woff2": "font/woff2",
         ".svg": "image/svg+xml", ".ico": "image/x-icon", ".png": "image/png",
         ".mp4": "video/mp4", ".wav": "audio/wav"}  # fmt: skip
RANGE = re.compile(r"bytes=(\d*)-(\d*)$")


class ApiError(Exception):
    """An answer for the app: `message` is shown to the owner as is."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message, self.status = message, status


# A route gets (query: dict[str, str], body: dict) and returns a JSON-able value, or a Path to
# send as a file (with Range support).
Route = Callable[[dict, dict], object]


class Routes:
    def __init__(self):
        self.get: dict[str, Route] = {}
        self.post: dict[str, Route] = {}
        self.get_prefix: list[tuple[str, Callable[[str, dict], object]]] = []

    def add_get(self, path: str, fn: Route) -> None:
        self.get[path] = fn

    def add_post(self, path: str, fn: Route) -> None:
        self.post[path] = fn

    def add_get_prefix(self, prefix: str, fn: Callable[[str, dict], object]) -> None:
        """`fn(rest_of_path, query)` for every GET path starting with `prefix`."""
        self.get_prefix.append((prefix, fn))


def static_file(site: Path, url_path: str) -> Path | None:
    """The file of the built site for a URL path, never outside `site`."""
    rel = unquote(url_path).lstrip("/")
    if "\\" in rel or "\x00" in rel:
        return None
    root = site.resolve()
    p = (root / rel).resolve()
    if p != root and root not in p.parents:
        return None
    if p.is_dir() and (p / "index.html").is_file():
        p = p / "index.html"
    elif not p.is_file() and p.with_name(p.name + ".html").is_file():
        p = p.with_name(p.name + ".html")  # Next.js static export: /styles -> styles.html
    return p if p.is_file() else None


def make_handler(routes: Routes, site: Path | None, port: int,
                 log: Callable[[str], None] = lambda s: None):  # fmt: skip
    hosts = {f"localhost:{port}", f"127.0.0.1:{port}"}

    class Handler(BaseHTTPRequestHandler):
        server_version = "Tamily"
        sys_version = ""

        def log_message(self, fmt, *args):  # quiet: the app shows what matters
            log(fmt % args)

        def end_headers(self) -> None:
            self.send_header("X-Frame-Options", "DENY")  # no other site can frame the app
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            super().end_headers()

        # ------------------------------------------------------------ answers
        def _json(self, status: int, value: object) -> None:
            data = json.dumps(value, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _error(self, status: int, message: str) -> None:
            self._json(status, {"error": message})

        def _file(self, path: Path, head: bool = False) -> None:
            size = path.stat().st_size
            ctype = TYPES.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] \
                or "application/octet-stream"  # fmt: skip
            start, end, status = 0, size - 1, 200
            m = RANGE.match(self.headers.get("Range", "").strip())
            if m and size:
                a, b = m.groups()
                if a:
                    start, end = int(a), min(int(b), size - 1) if b else size - 1
                elif b:  # last N bytes
                    start = max(0, size - int(b))
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
                status = 206
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1 if size else 0))
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            fixed = urlsplit(self.path).path.startswith("/_next/static/")  # names hold a hash
            self.send_header(
                "Cache-Control", "max-age=31536000, immutable" if fixed else "no-store"
            )  # a re-made Short never shows the old video
            self.end_headers()
            if head or not size:
                return
            with path.open("rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)

        def _send(self, value: object) -> None:
            if isinstance(value, Path):
                self._file(value)
            else:
                self._json(200, value)

        # ------------------------------------------------------------ guards
        def _host_ok(self) -> bool:
            if self.headers.get("Host", "") in hosts:
                return True
            self._error(403, f"This server only answers http://localhost:{port}")
            return False

        def _run(self, fn: Callable[[], object]) -> None:
            try:
                self._send(fn())
            except ApiError as e:
                self._error(e.status, e.message)
            except Exception as e:  # noqa: BLE001  (never a stack trace to the page)
                log("".join(traceback.format_exception(e))[-3000:])
                self._error(500, f"Server error: {e}")

        # ------------------------------------------------------------ verbs
        def do_GET(self) -> None:  # noqa: N802
            if not self._host_ok():
                return
            url = urlsplit(self.path)
            query = {k: v[-1] for k, v in parse_qs(url.query).items()}
            if url.path.startswith("/api/"):
                if url.path in routes.get:
                    self._run(lambda: routes.get[url.path](query, {}))
                    return
                for prefix, fn in routes.get_prefix:
                    if url.path.startswith(prefix):
                        rest = url.path[len(prefix):]  # fmt: skip
                        self._run(lambda fn=fn, rest=rest: fn(rest, query))
                        return
                self._error(404, "No such API call.")
                return
            f = static_file(site, url.path) if site else None
            if f is None:
                self._error(404, "Not found.")
                return
            self._file(f)

        def do_POST(self) -> None:  # noqa: N802
            if not self._host_ok():
                return
            if self.headers.get("X-Tamily") != "1":
                self._error(403, "Missing X-Tamily header: only the Tamily app may call this.")
                return
            if not self.headers.get("Content-Type", "").startswith("application/json"):
                self._error(415, "Send JSON.")
                return
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                n = -1
            if n < 0 or n > MAX_BODY:
                self._error(413, "Request too large.")
                return
            try:
                body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._error(400, "The request is not valid JSON.")
                return
            if not isinstance(body, dict):
                self._error(400, "Send a JSON object.")
                return
            path = urlsplit(self.path).path
            if path not in routes.post:
                self._error(404, "No such API call.")
                return
            self._run(lambda: routes.post[path]({}, body))

        def do_OPTIONS(self) -> None:  # noqa: N802  (no CORS: other sites get nothing)
            self._error(HTTPStatus.METHOD_NOT_ALLOWED, "Not allowed.")

    return Handler


def _stderr(s: str) -> None:
    print(s, file=sys.stderr)


class _Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address) -> None:
        if not isinstance(sys.exc_info()[1], ConnectionError):  # a browser stopped loading: fine
            super().handle_error(request, client_address)


def serve(routes: Routes, site: Path | None, port: int = 3000, host: str = "127.0.0.1",
          log: Callable[[str], None] = _stderr) -> ThreadingHTTPServer:  # fmt: skip
    """A ready (not yet serving) server; call `.serve_forever()`. Port 0 = any free port."""
    srv = _Server((host, port), make_handler(routes, site, port, log))
    if port == 0:  # tests: the real port is known only now
        real = srv.server_address[1]
        srv.RequestHandlerClass = make_handler(routes, site, real, log)
    srv.daemon_threads = True
    return srv
