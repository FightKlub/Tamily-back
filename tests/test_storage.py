"""Storage client (Phase 3 slice 1) + Delete / 7-day cleanup (slice 6).

The same contract runs on LocalStorage, on SupabaseStorage against an in-memory fake of the
Storage REST API, and (with `-m live` or TAMILY_LIVE=1 and a key) on the real bucket under
`test/<random>/`.
"""

from __future__ import annotations

import io
import json
import os
import secrets
import urllib.error
import urllib.parse
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tools import storage as st
from tools.storage import LocalStorage, StorageError, SupabaseStorage
from tools.validate_config import DEFAULT_CONFIG, load_yaml_text

FAKE_KEY = "sb_secret_FAKEFAKEFAKE"
# The Tamil quote is read byte-for-byte from the owner's content file (never typed by a model).
_ENTRIES = load_yaml_text((DEFAULT_CONFIG / "content" / "2026-12.yaml").read_text("utf-8"))
QUOTE = next(e for e in _ENTRIES if e["date"] == "2026-12-15")["quote"]


# ---------------------------------------------------------------- fake Storage REST API


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class FakeSupabase:
    """Just enough of /storage/v1 to check routes, headers and bodies."""

    def __init__(self, bucket: str = "shorts"):
        self.bucket = bucket
        self.files: dict[str, tuple[bytes, str, datetime]] = {}
        self.calls: list[urllib.request.Request] = []
        self.fail: tuple[int, dict] | None = None
        self.updated: dict[str, datetime] = {}

    def _err(self, code: int, msg: str):
        """Like the real API: a missing object is HTTP 400 with statusCode "404" in the body."""
        body = json.dumps({"statusCode": str(code), "error": "x", "message": msg}).encode()
        http = 400 if code == 404 else code
        return urllib.error.HTTPError("u", http, msg, {}, io.BytesIO(body))

    def __call__(self, req, timeout):
        self.calls.append(req)
        assert req.get_header("Apikey") == FAKE_KEY
        assert req.get_header("Authorization") is None
        if self.fail:
            code, info = self.fail
            raise urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(json.dumps(info).encode()))
        route = urllib.parse.unquote(req.full_url.split("/storage/v1", 1)[1])
        m, b = req.get_method(), self.bucket
        body = req.data
        if m == "POST" and route.startswith(f"/object/list/{b}"):
            q = json.loads(body)
            prefix = q["prefix"]
            names: dict[str, dict] = {}
            for path, (data, _, t) in sorted(self.files.items()):
                if prefix and not path.startswith(prefix + "/"):
                    continue
                rest = path[len(prefix) + 1 :] if prefix else path
                head, _, tail = rest.partition("/")
                if tail:
                    names.setdefault(head, {"name": head, "id": None, "metadata": None})
                else:
                    names[head] = {"name": head, "id": "i", "created_at": t.isoformat(),
                                   "updated_at": self.updated.get(path, t).isoformat(),
                                   "metadata": {"size": len(data)}}  # fmt: skip
            items = list(names.values())[q["offset"] : q["offset"] + q["limit"]]
            return _Resp(json.dumps(items).encode())
        if m == "POST" and route == "/object/move":
            q = json.loads(body)
            assert q["bucketId"] == b
            if q["sourceKey"] not in self.files:
                raise self._err(404, "Object not found")
            if q["destinationKey"] in self.files:
                raise self._err(409, "The resource already exists")
            self.files[q["destinationKey"]] = self.files.pop(q["sourceKey"])
            return _Resp(b'{"message":"Successfully moved"}')
        if m == "POST" and route.startswith(f"/object/sign/{b}/"):
            path = route[len(f"/object/sign/{b}/") :]
            if path not in self.files:
                raise self._err(404, "Object not found")
            return _Resp(json.dumps({"signedURL": f"/object/sign/{b}/{path}?token=t"}).encode())
        if m == "POST" and route.startswith(f"/object/{b}/"):
            assert req.get_header("X-upsert") == "true"
            path = route[len(f"/object/{b}/") :]
            self.files[path] = (body, req.get_header("Content-type"), datetime.now(UTC))
            return _Resp(b'{"Key":"k"}')
        if m == "GET" and route.startswith(f"/object/authenticated/{b}/"):
            path = route[len(f"/object/authenticated/{b}/") :]
            if path not in self.files:
                raise self._err(404, "Object not found")
            return _Resp(self.files[path][0])
        if m == "DELETE" and route == f"/object/{b}":
            for p in json.loads(body)["prefixes"]:
                self.files.pop(p, None)
            return _Resp(b"[]")
        raise AssertionError(f"unexpected {m} {route}")


def _live_store() -> SupabaseStorage | None:
    if os.environ.get("TAMILY_LIVE") != "1":
        return None
    try:
        return SupabaseStorage(st.load_key(), os.environ.get("SUPABASE_URL") or st.DEFAULT_URL)
    except StorageError:
        return None


@pytest.fixture(params=["local", "fake", "live"])
def store(request, tmp_path):
    """(store, prefix) - every contract test runs on all three backends."""
    if request.param == "local":
        yield LocalStorage(tmp_path / "bucket"), "t"
    elif request.param == "fake":
        yield SupabaseStorage(FAKE_KEY, opener=FakeSupabase()), "t"
    else:
        live = _live_store()
        if live is None:
            pytest.skip("live bucket: set TAMILY_LIVE=1 and have the key file")
        prefix = f"test/{secrets.token_hex(4)}"
        yield live, prefix
        leftovers = [o.path for o in live.list(prefix)]
        if leftovers:
            live.delete(leftovers)


# ---------------------------------------------------------------- contract


def test_put_get_roundtrip_bytes_exact(store):
    s, pre = store
    data = (QUOTE + "\u200c\n").encode()  # Tamil bytes + a joiner must survive exactly
    s.put(f"{pre}/a/quote.txt", data)
    assert s.get(f"{pre}/a/quote.txt") == data
    s.put(f"{pre}/a/quote.txt", b"v2")  # upsert
    assert s.get(f"{pre}/a/quote.txt") == b"v2"


def test_json_roundtrip(store):
    s, pre = store
    st.put_json(s, f"{pre}/x.json", {"mood": "calm", "seed": 7})
    assert st.get_json(s, f"{pre}/x.json") == {"mood": "calm", "seed": 7}
    assert st.get_json(s, f"{pre}/missing.json", default={}) == {}


def test_missing_is_404(store):
    s, pre = store
    with pytest.raises(StorageError) as e:
        s.get(f"{pre}/nope.wav")
    assert e.value.status == 404


def test_list_recursive_with_sizes_and_times(store):
    s, pre = store
    s.put(f"{pre}/e/2026-12-01/music.wav", b"RIFF" + b"0" * 96)
    s.put(f"{pre}/e/2026-12-01/assets.json", b"{}")
    s.put(f"{pre}/e/2026-12-02/assets.json", b"{}")
    got = {o.path: o for o in s.list(f"{pre}/e")}
    assert set(got) == {f"{pre}/e/2026-12-01/music.wav", f"{pre}/e/2026-12-01/assets.json",
                        f"{pre}/e/2026-12-02/assets.json"}  # fmt: skip
    assert got[f"{pre}/e/2026-12-01/music.wav"].size == 100
    assert all(abs(datetime.now(UTC) - o.created_at) < timedelta(hours=1) for o in got.values())
    assert s.list(f"{pre}/empty") == []


def test_move_then_gone(store):
    s, pre = store
    s.put(f"{pre}/pool/calm-1.wav", b"RIFFx")
    s.move(f"{pre}/pool/calm-1.wav", f"{pre}/entries/2026-12-01/music.wav")
    assert s.get(f"{pre}/entries/2026-12-01/music.wav") == b"RIFFx"
    assert not st.exists(s, f"{pre}/pool/calm-1.wav")
    with pytest.raises(StorageError):
        s.move(f"{pre}/pool/calm-1.wav", f"{pre}/entries/2026-12-02/music.wav")


def test_delete_many(store):
    s, pre = store
    for i in range(3):
        s.put(f"{pre}/d/{i}.txt", b"x")
    s.delete([f"{pre}/d/0.txt", f"{pre}/d/1.txt"])
    assert [o.path for o in s.list(f"{pre}/d")] == [f"{pre}/d/2.txt"]


def test_sign_gives_url(store):
    s, pre = store
    s.put(f"{pre}/short.mp4", b"\x00\x00\x00\x18ftypmp42")
    url = s.sign(f"{pre}/short.mp4", 60)
    assert url.startswith(("https://", "file:"))


# ---------------------------------------------------------------- safety


@pytest.mark.parametrize("bad", ["", "/abs", "a/../b", "a//b", "a\\b", "./a", "a/", "C:x"])
def test_bad_paths_rejected(tmp_path, bad):
    with pytest.raises(StorageError):
        LocalStorage(tmp_path).put(bad, b"x")
    with pytest.raises(StorageError):
        SupabaseStorage(FAKE_KEY, opener=FakeSupabase()).put(bad, b"x")


def test_key_never_in_errors_or_repr():
    fake = FakeSupabase()
    fake.fail = (401, {"message": f"Invalid key {FAKE_KEY}"})
    s = SupabaseStorage(FAKE_KEY, opener=fake)
    with pytest.raises(StorageError) as e:
        s.get("pool/music_pool.json")
    assert FAKE_KEY not in str(e.value)
    assert "check the Supabase secret key" in str(e.value)
    assert FAKE_KEY not in repr(s)


def test_paused_project_message():
    def down(req, timeout):
        raise urllib.error.URLError("Name or service not known")

    with pytest.raises(StorageError, match="paused"):
        SupabaseStorage(FAKE_KEY, opener=down).get("pool/music_pool.json")


def test_https_only():
    with pytest.raises(StorageError):
        SupabaseStorage(FAKE_KEY, url="http://example.com")


def test_content_types():
    fake = FakeSupabase()
    s = SupabaseStorage(FAKE_KEY, opener=fake)
    for name, ctype in [("a.wav", "audio/wav"), ("a.mp4", "video/mp4"),
                        ("a.txt", "text/plain"), ("a.json", "application/json")]:  # fmt: skip
        s.put(f"t/{name}", b"x")
        assert fake.files[f"t/{name}"][1] == ctype


def test_load_key_env_then_file(tmp_path):
    f = tmp_path / "k"
    f.write_text("  from-file \n", encoding="utf-8")
    assert st.load_key({"SUPABASE_SECRET_KEY": "from-env"}, f) == "from-env"
    assert st.load_key({}, f) == "from-file"
    with pytest.raises(StorageError, match="docs/secrets.md"):
        st.load_key({}, tmp_path / "missing")


# ---------------------------------------------------------------- delete + cleanup (slice 6)


def _aged(root: Path, path: str, days: float, now: datetime) -> None:
    p = root / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x")
    t = (now - timedelta(days=days)).timestamp()
    os.utime(p, (t, t))


def test_cleanup_removes_old_entries_only(tmp_path):
    now = datetime(2026, 12, 20, 12, tzinfo=UTC)
    root = tmp_path / "b"
    _aged(root, "entries/2026-12-10/music.wav", 8, now)
    _aged(root, "entries/2026-12-10/short.mp4", 8, now)
    _aged(root, "entries/2026-12-14/music.wav", 6, now)
    _aged(root, "pool/calm-1.wav", 30, now)
    _aged(root, "pool/music_pool.json", 30, now)
    s = LocalStorage(root)
    dry = st.cleanup(s, 7, now, dry_run=True)
    assert dry == ["entries/2026-12-10/music.wav", "entries/2026-12-10/short.mp4"]
    assert (root / "entries/2026-12-10/music.wav").exists()
    assert st.cleanup(s, 7, now) == dry
    left = sorted(o.path for o in s.list(""))
    assert left == ["entries/2026-12-14/music.wav", "pool/calm-1.wav", "pool/music_pool.json"]


def test_cleanup_keeps_entry_with_a_recent_file(tmp_path):
    """A retried entry (old music, new MP4) is judged by its newest file."""
    now = datetime(2026, 12, 20, tzinfo=UTC)
    root = tmp_path / "b"
    _aged(root, "entries/2026-12-01/music.wav", 10, now)
    _aged(root, "entries/2026-12-01/short.mp4", 1, now)
    assert st.cleanup(LocalStorage(root), 7, now) == []


def test_delete_date_only_that_date(tmp_path):
    s = LocalStorage(tmp_path / "b")
    s.put("entries/2026-12-01/music.wav", b"x")
    s.put("entries/2026-12-01/upload.txt", b"x")
    s.put("entries/2026-12-02/music.wav", b"x")
    s.put("pool/calm-1.wav", b"x")
    assert sorted(st.delete_entry(s, "2026-12-01")) == [
        "entries/2026-12-01/music.wav", "entries/2026-12-01/upload.txt"]  # fmt: skip
    assert sorted(o.path for o in s.list("")) == ["entries/2026-12-02/music.wav", "pool/calm-1.wav"]
    with pytest.raises(StorageError):
        st.delete_entry(s, "../pool")


def test_cli_cleanup_dry_run(tmp_path, capsys):
    root = tmp_path / "b"
    _aged(root, "entries/2020-01-01/music.wav", 100, datetime.now(UTC))
    assert st.main(["--local", str(root), "cleanup", "--dry-run"]) == 0
    assert "would delete 1 file(s)" in capsys.readouterr().out
    assert (root / "entries/2020-01-01/music.wav").exists()


def test_list_uses_updated_at_when_newer():
    """Supabase keeps created_at on upsert: a re-made short.mp4 must count as new for cleanup."""
    fake = FakeSupabase()
    s = SupabaseStorage(FAKE_KEY, opener=fake)
    s.put("entries/2026-12-01/short.mp4", b"x")
    data, ctype, _ = fake.files["entries/2026-12-01/short.mp4"]
    fake.files["entries/2026-12-01/short.mp4"] = (data, ctype, datetime(2026, 12, 1, tzinfo=UTC))
    fake.updated["entries/2026-12-01/short.mp4"] = datetime(2026, 12, 9, tzinfo=UTC)
    [o] = s.list("entries")
    assert o.created_at == datetime(2026, 12, 9, tzinfo=UTC)
    assert st.cleanup(s, 7, now=datetime(2026, 12, 10, tzinfo=UTC)) == []


@pytest.mark.parametrize("bad", ["sb_secret_abc\x00def", "sb_secret_abc def", "sb_secret_é"])
def test_key_with_bad_characters_is_refused_without_echo(tmp_path, bad):
    with pytest.raises(StorageError) as e:
        st.load_key({"SUPABASE_SECRET_KEY": bad}, tmp_path / "none")
    assert bad not in str(e.value) and "unexpected characters" in str(e.value)
