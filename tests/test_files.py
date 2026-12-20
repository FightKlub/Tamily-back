"""Phase 6 slice 6: output files, Delete, open folder, the 7-day cleanup (tracks recorded first)."""

from __future__ import annotations

import http.client
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import yaml

from agent.plan import load_entry
from app import files
from app.api import AppSettings, build_routes, startup
from app.config_edit import all_entries
from app.server import ApiError, serve
from tests.frozen import DEFAULT_CONFIG
from tools import history_file
from tools.assets import text_key
from tools.storage import LocalStorage, put_json
from tools.validate_config import ROOT, validate

ENTRY = next(e for e in all_entries(DEFAULT_CONFIG) if str(e["date"]) != "2099-01-01")
DAY = str(ENTRY["date"])
OTHER = "2026-11-02"


def track(i: int, colour: str = "#8A6F4D") -> dict:
    return {"id": f"t{i}", "prompt": f"soft calm piano {i}", "seed": 100 + i, "colour_hex": colour}


def fill_day(store: LocalStorage, date: str, tracks: list[dict]) -> None:
    put_json(store, f"entries/{date}/assets.json",
             {"track": tracks[-1], "retired": tracks[:-1], "colour_hex": "#8A6F4D"})  # fmt: skip
    store.put(f"entries/{date}/music.wav", b"RIFF")
    store.put(f"entries/{date}/short.mp4", b"mp4")


def make_output(out: Path, date: str) -> Path:
    (out / date).mkdir(parents=True)
    (out / date / "short.mp4").write_bytes(b"\x00\x01mp4")
    (out / date / "upload.txt").write_bytes(b"title\n")
    return out / date


@pytest.fixture
def env(tmp_path):
    cfg = tmp_path / "repo" / "config"
    shutil.copytree(DEFAULT_CONFIG, cfg)
    store = LocalStorage(tmp_path / "store")
    return cfg, store, tmp_path / "Videos"


def history(cfg: Path) -> list[dict]:
    return json.loads((cfg / "history.json").read_text("utf-8"))


# ---------------------------------------------------------------- functions


def test_delete_removes_exactly_that_day(env):
    cfg, store, out = env
    fill_day(store, DAY, [track(1), track(2)])
    fill_day(store, OTHER, [track(3)])
    make_output(out, DAY)
    make_output(out, OTHER)
    before = len(history(cfg))
    got = files.delete_day(store, out, cfg, DAY, active_date=None)
    assert len(got["deleted"]) == 4  # 3 work files + the Videos folder
    assert not store.list(f"entries/{DAY}") and not (out / DAY).exists()
    assert len(store.list(f"entries/{OTHER}")) == 3 and (out / OTHER / "short.mp4").is_file()
    # both tracks recorded before the files went, quote copied byte for byte
    rows = history(cfg)[before:]
    assert [r["music_track"] for r in rows] == ["t1", "t2"]
    assert all(r["status"] == "discarded" and r["date"] == DAY for r in rows)
    assert all(r["quote"].encode() == ENTRY["quote"].encode() for r in rows)
    assert rows[0]["music_seed"] == 101 and rows[0]["background"] == "#8A6F4D"


def test_delete_twice_and_tracks_not_listed_twice(env):
    cfg, store, out = env
    fill_day(store, DAY, [track(1)])
    files.record_tracks(store, cfg, [DAY])
    n = len(history(cfg))
    files.delete_day(store, out, cfg, DAY, None)
    assert len(history(cfg)) == n  # already listed
    assert files.delete_day(store, out, cfg, DAY, None) == {"deleted": []}


def test_delete_refused_while_that_day_is_made(env):
    cfg, store, out = env
    fill_day(store, DAY, [track(1)])
    with pytest.raises(ApiError) as e:
        files.delete_day(store, out, cfg, DAY, active_date=DAY)
    assert e.value.status == 409 and store.list(f"entries/{DAY}")
    files.delete_day(store, out, cfg, DAY, active_date=OTHER)  # another day: fine
    assert not store.list(f"entries/{DAY}")


@pytest.mark.parametrize("bad", ["", "2026-13-01", "../x", "2026-12-1", None, 5])
def test_bad_date_refused(env, bad):
    cfg, store, out = env
    with pytest.raises(ApiError):
        files.delete_day(store, out, cfg, bad, None)
    with pytest.raises(ApiError):
        files.output_file(out, bad, "short.mp4")


def test_only_known_files_served(env):
    _, _, out = env
    make_output(out, DAY)
    assert files.output_file(out, DAY, "short.mp4") == out / DAY / "short.mp4"
    for name in ["music.wav", "../short.mp4", "assets.json"]:
        with pytest.raises(ApiError):
            files.output_file(out, DAY, name)
    with pytest.raises(ApiError) as e:
        files.output_file(out, DAY, files.CHECK_NOTE)  # allowed name, not there
    assert e.value.status == 404


def age(store: LocalStorage, date: str, days: float) -> None:
    t = time.time() - days * 86400
    for o in store.list(f"entries/{date}"):
        os.utime(store.root / o.path, (t, t))


def test_cleanup_keeps_recent_days_and_records_tracks(env):
    cfg, store, out = env
    fill_day(store, DAY, [track(1)])
    fill_day(store, OTHER, [track(2)])
    age(store, OTHER, 8)
    age(store, DAY, 6)
    make_output(out, OTHER)
    gone = files.clean_old(store, cfg)
    assert len(gone) == 3 and all(p.startswith(f"entries/{OTHER}/") for p in gone)
    assert len(store.list(f"entries/{DAY}")) == 3
    assert (out / OTHER / "short.mp4").is_file()  # Videos\Tamily is never cleaned
    assert history(cfg)[-1]["music_track"] == "t2"


def test_open_folder(env, monkeypatch):
    _, _, out = env
    monkeypatch.setattr(files, "windows_path", lambda p: f"WIN:{p.name}")
    opened = []
    with pytest.raises(ApiError):
        files.open_folder(out, DAY, opened.append)  # not made yet
    make_output(out, DAY)
    files.open_folder(out, DAY, opened.append)
    files.open_folder(out, None, opened.append)  # the Videos\Tamily folder itself
    assert opened == [f"WIN:{DAY}", "WIN:Videos"]
    with pytest.raises(ApiError):
        files.open_folder(None, DAY, opened.append)


def test_day_without_an_entry_keeps_the_history_valid(env):
    cfg, store, out = env
    fill_day(store, "2098-01-01", [track(1)])
    files.delete_day(store, out, cfg, "2098-01-01", None)
    assert history(cfg)[-1]["music_track"] == "t1" and history(cfg)[-1]["quote"] == ""
    assert validate(cfg) == []


def test_deleting_a_test_run_leaves_the_real_history(env):
    cfg, store, out = env
    before = (cfg / "history.json").read_bytes()
    fill_day(store, "2099-01-01", [track(1), track(2)])
    files.delete_day(store, out, cfg, "2099-01-01", None)
    assert (cfg / "history.json").read_bytes() == before and not store.list("entries/2099-01-01")


def test_unreadable_old_day_is_kept_and_the_rest_cleaned(env):
    cfg, store, _ = env
    fill_day(store, DAY, [track(1)])
    fill_day(store, OTHER, [track(2)])
    store.put(f"entries/{DAY}/assets.json", b"{broken")
    age(store, DAY, 9)
    age(store, OTHER, 9)
    files.clean_old(store, cfg)
    assert len(store.list(f"entries/{DAY}")) == 3 and not store.list(f"entries/{OTHER}")


def add_rows(cfg: str, who: str, n: int) -> None:
    for i in range(n):
        row = {"date": DAY, "quote": "q", "background": "", "music": "m", "layout": "",
               "music_track": f"{who}-{i}", "status": "discarded"}  # fmt: skip
        history_file.update(Path(cfg), lambda h, row=row: [*h, row])


def test_parallel_history_writers_lose_nothing(env):
    """Agent process + server threads: every row survives (hard rule 8)."""
    cfg, _, _ = env
    before = len(history(cfg))
    code = f"from tests.test_files import add_rows; add_rows({str(cfg)!r}, 'agent', 40)"
    agent = []
    if os.name == "posix":  # the lock between processes is flock
        agent = [subprocess.Popen([sys.executable, "-c", code], cwd=ROOT)]
    threads = [threading.Thread(target=add_rows, args=(str(cfg), f"t{k}", 40)) for k in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(p.wait(60) == 0 for p in agent)
    assert len(history(cfg)) == before + 40 * (2 + len(agent))


# ---------------------------------------------------------------- through the server


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def server(env, tmp_path, monkeypatch):
    cfg, store, out = env
    repo = cfg.parent
    git(repo.parent, "init", "-q", str(repo))
    for k, v in [("user.name", "Test"), ("user.email", "t@example.com"),
                 ("core.autocrlf", "false"), ("commit.gpgsign", "false")]:  # fmt: skip
        git(repo, "config", k, v)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "start")
    monkeypatch.setattr(files, "windows_path", lambda p: str(p))
    opened: list[str] = []
    s = AppSettings(repo=repo, config_dir=cfg, store=store.root, output=out,
                    runs=tmp_path / "runs", push=False, alive=lambda p, run: False,
                    opener=opened.append)  # fmt: skip
    srv = serve(build_routes(s), None, port=0, log=lambda m: None)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], s, opened
    srv.shutdown()
    srv.server_close()


def call(port, method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Host": f"localhost:{port}"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h |= {"Content-Type": "application/json", "X-Tamily": "1"}
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    out = (r.status, dict(r.getheaders()), r.read())
    c.close()
    return out


def test_files_delete_and_open_through_the_api(server, env):
    port, s, opened = server
    cfg, store, out = env
    make_output(out, DAY)
    fill_day(store, DAY, [track(7)])
    st, h, body = call(port, "GET", f"/api/files/{DAY}/short.mp4")
    assert st == 200 and body == b"\x00\x01mp4" and h["Content-Type"] == "video/mp4"
    st, h, body = call(port, "GET", f"/api/files/{DAY}/upload.txt")
    assert st == 200 and h["Content-Type"].endswith("utf-8")
    assert call(port, "GET", f"/api/files/{DAY}/music.wav")[0] == 404
    assert call(port, "GET", "/api/files/../../etc/passwd")[0] in (400, 404)

    assert call(port, "POST", "/api/open_folder", {"date": DAY})[0] == 200
    assert opened == [str(out / DAY)]

    st, _, body = call(port, "POST", "/api/delete", {"date": DAY})
    got = json.loads(body)
    assert st == 200 and len(got["deleted"]) == 4 and got["history"]["commit"]
    assert not (out / DAY).exists()
    assert subprocess.run(["git", "-C", str(cfg.parent), "status", "--porcelain"],
                          capture_output=True, text=True).stdout == ""  # fmt: skip
    assert call(port, "POST", "/api/delete", {"date": "nope"})[0] == 400


def test_day_says_what_there_is(server, env):
    port, _, _ = server
    _, store, out = env

    def day() -> dict:
        st, _, body = call(port, "GET", f"/api/day?d={DAY}")
        assert st == 200
        return json.loads(body)

    d = day()
    assert not d["video"] and d["no_rerender"] == "music" and d["upload"] is None
    folder = make_output(out, DAY)
    fill_day(store, DAY, [track(1)])
    (folder / files.CHECK_NOTE).write_bytes(b"look")
    d = day()
    assert d["video"] and d["version"]
    assert d["upload"] == "title\n" and d["check"] == "look"
    assert call(port, "GET", "/api/day?d=x")[0] == 400


def test_rerender_is_offered_only_for_the_same_approved_text(env):
    cfg, store, _ = env
    entry = {**ENTRY, "approved": True, "translation_en": "T", "meaning": ENTRY["quote"]}
    month = cfg / "content" / f"{DAY[:7]}.yaml"

    def write(e: dict) -> None:
        month.write_text(yaml.safe_dump([e], allow_unicode=True), "utf-8")

    write(entry)
    fill_day(store, DAY, [track(1)])
    saved = json.loads(store.get(f"entries/{DAY}/assets.json"))
    key = text_key(load_entry(DAY, cfg).texts())
    put_json(store, f"entries/{DAY}/assets.json", {**saved, "date": DAY, "text_key": key})
    assert files.no_rerender(store, cfg, DAY) is None
    write({**entry, "translation_en": "Another"})
    assert files.no_rerender(store, cfg, DAY) == "text"
    write({**entry, "approved": False})
    assert files.no_rerender(store, cfg, DAY) == "entry"
    fill_day(store, "2099-01-01", [track(2)])
    assert files.no_rerender(store, cfg, "2099-01-01") is None


def test_startup_cleans_and_commits(server, env):
    _, s, _ = server
    cfg, store, _ = env
    fill_day(store, OTHER, [track(9)])
    age(store, OTHER, 10)
    done = startup(s)
    assert len(done["cleaned"]) == 3 and done["history"]["commit"]
    assert startup(s) == {"cleaned": [], "history": {"commit": None, "pushed": False,
                                                     "push_note": None}}  # fmt: skip


def test_cleanup_waits_while_a_run_is_going(server, env):
    _, s, _ = server
    _, store, _ = env
    fill_day(store, OTHER, [track(9)])
    age(store, OTHER, 10)
    run = s.runs / "r1"
    run.mkdir(parents=True)
    (run / "run.json").write_text(json.dumps({"date": OTHER, "pid": 1}), "utf-8")
    s.alive = lambda p, run: True
    assert startup(s)["cleaned"] == [] and len(store.list(f"entries/{OTHER}")) == 3


def test_open_video_still_commits_the_recorded_tracks(server, env, monkeypatch):
    port, _, _ = server
    cfg, store, out = env
    fill_day(store, DAY, [track(5)])
    make_output(out, DAY)

    def locked(p):
        raise PermissionError("in use")

    monkeypatch.setattr(files.shutil, "rmtree", locked)
    st, _, body = call(port, "POST", "/api/delete", {"date": DAY})
    assert st == 409 and b"open in another program" in body
    assert history(cfg)[-1]["music_track"] == "t5"
    assert subprocess.run(["git", "-C", str(cfg.parent), "status", "--porcelain"],
                          capture_output=True, text=True).stdout == ""  # fmt: skip


def test_output_dir_from_agent_yaml(env):
    cfg, _, _ = env
    from app.api import output_dir

    assert output_dir(AppSettings(config_dir=cfg)) == Path("/mnt/c/Users/jerom/Videos/Tamily")
    assert output_dir(AppSettings(config_dir=cfg, output=Path("x"))) == Path("x")
