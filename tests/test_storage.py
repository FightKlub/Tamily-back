"""Asset store (local folder) + Delete / 7-day cleanup."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tests.frozen import DEFAULT_CONFIG
from tools import storage as st
from tools.storage import LocalStorage, StorageError
from tools.validate_config import load_yaml_text

# The Tamil quote is read byte-for-byte from the owner's content file (never typed by a model).
_ENTRIES = load_yaml_text((DEFAULT_CONFIG / "content" / "2026-12.yaml").read_text("utf-8"))
QUOTE = next(e for e in _ENTRIES if e["date"] == "2026-12-15")["quote"]


@pytest.fixture
def s(tmp_path):
    return LocalStorage(tmp_path / "store")


def test_put_get_roundtrip_bytes_exact(s):
    data = (QUOTE + "‌\n").encode()  # Tamil bytes + a joiner must survive exactly
    s.put("a/quote.txt", data)
    assert s.get("a/quote.txt") == data
    s.put("a/quote.txt", b"v2")  # overwrite
    assert s.get("a/quote.txt") == b"v2"


def test_json_roundtrip(s):
    st.put_json(s, "x.json", {"mood": "calm", "seed": 7})
    assert st.get_json(s, "x.json") == {"mood": "calm", "seed": 7}
    assert st.get_json(s, "missing.json", default={}) == {}


def test_missing_is_404(s):
    with pytest.raises(StorageError) as e:
        s.get("nope.wav")
    assert e.value.status == 404


def test_list_recursive_with_sizes_and_times(s):
    s.put("e/2026-12-01/music.wav", b"RIFF" + b"0" * 96)
    s.put("e/2026-12-01/assets.json", b"{}")
    s.put("e/2026-12-02/assets.json", b"{}")
    got = {o.path: o for o in s.list("e")}
    assert set(got) == {"e/2026-12-01/music.wav", "e/2026-12-01/assets.json",
                        "e/2026-12-02/assets.json"}  # fmt: skip
    assert got["e/2026-12-01/music.wav"].size == 100
    assert all(abs(datetime.now(UTC) - o.created_at) < timedelta(hours=1) for o in got.values())
    assert s.list("empty") == []


def test_delete_many_and_empty_folders_go(s, tmp_path):
    for i in range(3):
        s.put(f"d/{i}.txt", b"x")
    s.delete(["d/0.txt", "d/1.txt"])
    assert [o.path for o in s.list("d")] == ["d/2.txt"]
    s.delete(["d/2.txt"])
    assert not (tmp_path / "store" / "d").exists()


@pytest.mark.parametrize("bad", ["", "/abs", "a/../b", "a//b", "a\\b", "./a", "a/", "C:x"])
def test_bad_paths_rejected(tmp_path, bad):
    with pytest.raises(StorageError):
        LocalStorage(tmp_path).put(bad, b"x")


# ---------------------------------------------------------------- delete + cleanup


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
    _aged(root, "other/keep.json", 30, now)
    s = LocalStorage(root)
    dry = st.cleanup(s, 7, now, dry_run=True)
    assert dry == ["entries/2026-12-10/music.wav", "entries/2026-12-10/short.mp4"]
    assert (root / "entries/2026-12-10/music.wav").exists()
    assert st.cleanup(s, 7, now) == dry
    left = sorted(o.path for o in s.list(""))
    assert left == ["entries/2026-12-14/music.wav", "other/keep.json"]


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
    assert sorted(st.delete_entry(s, "2026-12-01")) == [
        "entries/2026-12-01/music.wav", "entries/2026-12-01/upload.txt"]  # fmt: skip
    assert sorted(o.path for o in s.list("")) == ["entries/2026-12-02/music.wav"]
    with pytest.raises(StorageError):
        st.delete_entry(s, "../x")


def test_cli_cleanup_dry_run(tmp_path, capsys):
    root = tmp_path / "b"
    _aged(root, "entries/2020-01-01/music.wav", 100, datetime.now(UTC))
    assert st.main(["--store", str(root), "cleanup", "--dry-run"]) == 0
    assert "would delete 1 file(s)" in capsys.readouterr().out
    assert (root / "entries/2020-01-01/music.wav").exists()
