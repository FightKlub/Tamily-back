"""Phase 6 slice 1: the local server's static files, guards, Range and JSON errors."""

from __future__ import annotations

import http.client
import json
import threading
from pathlib import Path

import pytest

from app.server import ApiError, Routes, serve


@pytest.fixture
def site(tmp_path) -> Path:
    s = tmp_path / "out"
    (s / "styles").mkdir(parents=True)
    (s / "index.html").write_text("<h1>Tamily</h1>", "utf-8")
    (s / "styles.html").write_text("styles page", "utf-8")
    (s / "clip.mp4").write_bytes(bytes(range(256)) * 4)  # 1024 bytes
    (tmp_path / "secret.txt").write_text("outside", "utf-8")
    return s


@pytest.fixture
def server(site):
    r = Routes()
    r.add_get("/api/health", lambda q, b: {"ok": True, "q": q})
    r.add_post("/api/echo", lambda q, b: {"got": b})

    def boom(q, b):
        raise ApiError("A Short is being made: wait until it finishes.", 409)

    r.add_post("/api/busy", boom)
    r.add_post("/api/crash", lambda q, b: 1 / 0)
    r.add_get_prefix("/api/files/", lambda rest, q: site / "clip.mp4" if rest == "a" else
                     (_ for _ in ()).throw(ApiError("no such file", 404)))  # fmt: skip
    srv = serve(r, site, port=0, log=lambda s: None)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def req(port, method, path, body=None, headers=None, host=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Host": host or f"localhost:{port}", **(headers or {})}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h.setdefault("Content-Type", "application/json")
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    out = (r.status, dict(r.getheaders()), r.read())
    c.close()
    return out


POST = {"X-Tamily": "1"}


def test_static_index_and_page(server):
    st, h, b = req(server, "GET", "/")
    assert st == 200 and b == b"<h1>Tamily</h1>" and h["Content-Type"].startswith("text/html")
    assert req(server, "GET", "/styles")[2] == b"styles page"
    assert req(server, "GET", "/nope")[0] == 404


@pytest.mark.parametrize("path", ["/../secret.txt", "/%2e%2e/secret.txt", "/..%2fsecret.txt",
                                  "/%5c..%5csecret.txt"])  # fmt: skip
def test_traversal_refused(server, path):
    st, _, b = req(server, "GET", path)
    assert st == 404 and b"outside" not in b


def test_api_get_and_query(server):
    st, _, b = req(server, "GET", "/api/health?m=2026-12")
    assert st == 200 and json.loads(b) == {"ok": True, "q": {"m": "2026-12"}}
    assert req(server, "GET", "/api/none")[0] == 404


@pytest.mark.parametrize("host", ["evil.example:3000", "localhost:9999", "192.168.1.5:3000"])
def test_other_host_refused(server, host):
    assert req(server, "GET", "/api/health", host=host)[0] == 403


def test_post_needs_the_tamily_header_and_json(server):
    assert req(server, "POST", "/api/echo", {"a": 1})[0] == 403
    st, _, b = req(server, "POST", "/api/echo", {"a": "அ"}, POST)
    assert st == 200 and json.loads(b) == {"got": {"a": "அ"}}
    st, _, _ = req(server, "POST", "/api/echo", None,
                   {**POST, "Content-Type": "text/plain", "Content-Length": "2"})  # fmt: skip
    assert st == 415
    assert req(server, "OPTIONS", "/api/echo")[0] == 405  # no CORS preflight answer


def test_api_errors_are_json(server):
    st, _, b = req(server, "POST", "/api/busy", {}, POST)
    assert st == 409 and json.loads(b)["error"].startswith("A Short is being made")
    st, _, b = req(server, "POST", "/api/crash", {}, POST)
    assert st == 500 and "Traceback" not in json.loads(b)["error"]


def test_file_with_range(server):
    st, h, b = req(server, "GET", "/api/files/a")
    assert st == 200 and len(b) == 1024 and h["Accept-Ranges"] == "bytes"
    st, h, b = req(server, "GET", "/api/files/a", headers={"Range": "bytes=10-19"})
    assert st == 206 and b == bytes(range(10, 20)) and h["Content-Range"] == "bytes 10-19/1024"
    st, _, b = req(server, "GET", "/api/files/a", headers={"Range": "bytes=-4"})
    assert st == 206 and b == bytes(range(252, 256))
    assert req(server, "GET", "/api/files/a", headers={"Range": "bytes=5000-"})[0] == 416
    assert req(server, "GET", "/api/files/b")[0] == 404


def test_cache_and_safety_headers(server, site):
    (site / "_next" / "static").mkdir(parents=True)
    (site / "_next" / "static" / "a.js").write_text("1", "utf-8")
    h = req(server, "GET", "/_next/static/a.js")[1]
    assert "immutable" in h["Cache-Control"] and h["X-Content-Type-Options"] == "nosniff"
    for path in ("/", "/clip.mp4", "/api/health"):
        assert req(server, "GET", path)[1]["Cache-Control"] == "no-store"
