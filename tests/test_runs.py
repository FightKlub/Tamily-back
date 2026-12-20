"""Phase 6 slices 4-5: runs from the app + progress. Brief tests: "two Generates -> one run at a
time"; "progress shows every stage with status + duration"; "a killed run shows stalled within
3 min"; "known error shows cause + fix"; "unknown error shows the log tail"."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app import progress
from app.runs import Runs, retry_mode
from app.server import ApiError
from tools.validate_config import DEFAULT_CONFIG

linux = pytest.mark.skipif(sys.platform != "linux", reason="process checks use /proc (WSL)")

T0 = datetime(2026, 12, 19, 10, 0, 0, tzinfo=UTC)


def iso(t: datetime) -> str:
    return t.isoformat(timespec="seconds")


def ev(stage, status, at, group="plan", **kw):
    e = {"run": "r", "group": group, "stage": stage, "status": status, "at": iso(at), **kw}
    if status == "running":
        e["started"] = iso(at)
    else:
        e["ended"] = iso(at)
    return e


def write_run(d: Path, events: list[dict], pid=1, result=None, info=None) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    (d / "run.json").write_text(json.dumps({"run": d.name, "date": "2026-12-15",
                                            "mode": "create", "pid": pid, "started": iso(T0),
                                            **(info or {})}), "utf-8")  # fmt: skip
    (d / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events), "utf-8")
    if result is not None:
        (d / "result.json").write_text(json.dumps(result), "utf-8")
    return d


# ---------------------------------------------------------------- progress (any OS)


FULL = [ev("load_job", "running", T0), ev("load_job", "done", T0 + timedelta(seconds=1)),
        ev("director", "running", T0 + timedelta(seconds=1)),
        ev("director", "done", T0 + timedelta(seconds=4)),
        ev("asset_resolver", "running", T0 + timedelta(seconds=5), "assets"),
        ev("music_gen", "running", T0 + timedelta(seconds=6), "assets"),
        ev("music_gen", "done", T0 + timedelta(seconds=120), "assets", note="113 s"),
        ev("asset_resolver", "done", T0 + timedelta(seconds=121), "assets"),
        ev("render", "running", T0 + timedelta(seconds=121), "build"),
        ev("render", "done", T0 + timedelta(seconds=130), "build"),
        ev("upload_text", "running", T0 + timedelta(seconds=131), "build"),
        ev("upload_text", "fallback", T0 + timedelta(seconds=140), "build",
           note="Gemini HTTP 429", cause="Gemini free-tier rate limit reached.",
           fix="Wait a minute"),
        ev("publish", "running", T0 + timedelta(seconds=140), "build"),
        ev("publish", "done", T0 + timedelta(seconds=141), "build")]  # fmt: skip


def test_every_stage_has_status_and_duration(tmp_path):
    d = write_run(
        tmp_path / "r",
        FULL,
        result={"state": "done", "flagged": False, "ended": iso(T0 + timedelta(seconds=142))},
    )
    r = progress.read_run(d, alive=lambda p, run: False, now=T0 + timedelta(hours=1))
    assert r["state"] == "done" and r["duration_s"] == 142
    got = {s["stage"]: (s["group"], s["status"], s["duration_s"]) for s in r["stages"]}
    assert got == {"load_job": ("plan", "done", 1), "director": ("plan", "done", 3),
                   "asset_resolver": ("assets", "done", 116), "music_gen": ("assets", "done", 114),
                   "render": ("build", "done", 9), "upload_text": ("build", "fallback", 9),
                   "publish": ("build", "done", 1)}  # fmt: skip
    up = next(s for s in r["stages"] if s["stage"] == "upload_text")
    assert up["cause"].startswith("Gemini free-tier") and up["fix"]


def test_known_error_shows_cause_and_fix_unknown_shows_log_tail(tmp_path):
    known = FULL[:5] + [ev("asset_resolver", "failed", T0 + timedelta(seconds=9), "assets",
                           error="music gpu failed: no GPU", cause="GPU not visible",
                           fix="restart", log_tail="...")]  # fmt: skip
    r = progress.read_run(write_run(tmp_path / "a", known, result={"state": "failed"}),
                          alive=lambda p, run: False, now=T0)  # fmt: skip
    bad = [s for s in r["stages"] if s["status"] == "failed"]
    assert r["state"] == "failed" and bad[0]["cause"] == "GPU not visible" and bad[0]["fix"]
    unknown = FULL[:9] + [
        ev(
            "render",
            "failed",
            T0 + timedelta(seconds=125),
            "build",
            error="boom",
            log_tail="Traceback\n  line 1\nRuntimeError: boom",
        )
    ]
    r = progress.read_run(write_run(tmp_path / "b", unknown, result={"state": "failed"}),
                          alive=lambda p, run: False, now=T0)  # fmt: skip
    bad = next(s for s in r["stages"] if s["status"] == "failed")
    assert bad["cause"] is None and "RuntimeError: boom" in bad["log_tail"]


def test_running_then_stalled_after_3_minutes_without_a_sign_of_life(tmp_path):
    d = write_run(tmp_path / "r", FULL[:6])  # music_gen running, no result yet
    at = T0 + timedelta(seconds=6)
    r = progress.read_run(d, alive=lambda p, run: True, now=at + timedelta(seconds=170))
    assert r["state"] == "running"
    assert next(s for s in r["stages"] if s["stage"] == "music_gen")["status"] == "running"
    r = progress.read_run(d, alive=lambda p, run: True, now=at + timedelta(seconds=181))
    assert r["state"] == "stalled"
    st = next(s for s in r["stages"] if s["stage"] == "music_gen")
    assert st["status"] == "stalled" and st["fix"].startswith("Press Retry stage")


def test_heartbeat_keeps_a_long_stage_running(tmp_path):
    d = write_run(tmp_path / "r", FULL[:6])
    (d / "heartbeat").write_text("x", "utf-8")
    beat = (T0 + timedelta(seconds=290)).timestamp()
    os.utime(d / "heartbeat", (beat, beat))
    r = progress.read_run(d, alive=lambda p, run: True, now=T0 + timedelta(seconds=300))
    assert r["state"] == "running"


def test_killed_process_is_stalled_at_once(tmp_path):
    d = write_run(tmp_path / "r", FULL[:6])
    r = progress.read_run(d, alive=lambda p, run: False, now=T0 + timedelta(seconds=10))
    assert r["state"] == "stalled"


def test_crash_before_any_event_still_shows_a_problem(tmp_path):
    d = write_run(tmp_path / "r", [], result={"state": "failed", "error": "no Gemini key"})
    (d / "agent.log").write_text("Traceback\nLLMError: no Gemini key\n", "utf-8")
    r = progress.read_run(d, alive=lambda p, run: False, now=T0)
    assert r["state"] == "failed" and r["stages"][0]["error"] == "no Gemini key"
    assert "LLMError" in r["stages"][0]["log_tail"]


def test_retry_counts_attempts(tmp_path):
    evs = FULL[:9] + [ev("render", "done", T0 + timedelta(seconds=125), "build"),
                      ev("render", "running", T0 + timedelta(seconds=130), "build"),
                      ev("render", "done", T0 + timedelta(seconds=133), "build")]  # fmt: skip
    r = progress.read_run(write_run(tmp_path / "r", evs, result={"state": "done"}),
                          alive=lambda p, run: False, now=T0)  # fmt: skip
    render = next(s for s in r["stages"] if s["stage"] == "render")
    assert render["attempt"] == 2 and render["duration_s"] == 3


def test_retry_mode_mapping():
    for stage in ("render", "critic", "upload_text", "publish"):
        assert retry_mode("fresh", stage) == "rerender"
    assert retry_mode("fresh", "asset_resolver") == "fresh"
    assert retry_mode("create", "director") == "create"


def test_clock_of_a_stalled_run_stops(tmp_path):
    d = write_run(tmp_path / "r", [ev("render", "running", T0 + timedelta(seconds=10), "build")],
                  info={"exit_code": -9})  # fmt: skip
    for later in (60, 6000):
        r = progress.read_run(d, alive=lambda p, run: False, now=T0 + timedelta(seconds=later))
        assert r["duration_s"] == 10 and r["stages"][0]["duration_s"] == 0


def test_old_run_with_an_exit_code_is_never_active(tmp_path):
    write_run(tmp_path / "old", [], info={"exit_code": -9})
    r = Runs(tmp_path, tmp_path, tmp_path, None, tmp_path, alive=lambda p, run: True)
    assert r.active() is None
    write_run(tmp_path / "now", [])
    assert r.active() == "now"


def test_failure_before_the_first_stage_shows_cause_and_fix(tmp_path):
    d = write_run(tmp_path / "r", [],
                  result={"state": "failed", "error": "LLMError: no Gemini key: x"})  # fmt: skip
    r = progress.read_run(d, alive=lambda p, run: False, now=T0)
    assert "Gemini key" in r["stages"][-1]["cause"] and "secrets.md" in r["stages"][-1]["fix"]


# ---------------------------------------------------------------- real processes (WSL)

FAKE_AGENT = """
import json, os, sys, time
args = sys.argv[1:]
work = args[args.index("--run-dir") + 1]
def emit(stage, status):
    with open(os.path.join(work, "events.jsonl"), "a", encoding="utf-8") as f:
        t = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())
        f.write(json.dumps({"run": "r", "group": "plan", "stage": stage, "status": status,
                            "at": t, "started": t, "ended": t}) + "\\n")
json.dump(args, open(os.path.join(work, "args.json"), "w"))
emit("load_job", "running")
time.sleep(float(os.environ.get("FAKE_SLEEP", "0")))
if os.environ.get("FAKE_HISTORY"):
    with open(os.environ["FAKE_HISTORY"], "a", encoding="utf-8") as f:
        f.write("\\n")
emit("load_job", "done")
json.dump({"state": "done", "flagged": False, "mode": args[args.index("--mode") + 1]},
          open(os.path.join(work, "result.json"), "w"))
"""


def git(repo: Path, *a: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True,
                          text=True).stdout  # fmt: skip


@pytest.fixture
def runs(tmp_path) -> Runs:
    repo = tmp_path / "repo"
    shutil.copytree(DEFAULT_CONFIG, repo / "config")
    git(tmp_path, "init", "-q", str(repo))
    for k, v in [("user.name", "T"), ("user.email", "t@e"), ("commit.gpgsign", "false")]:
        git(repo, "config", k, v)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "start")
    fake = tmp_path / "fake_agent.run.py"  # "agent.run" in its command line, like the real one
    fake.write_text(FAKE_AGENT, "utf-8")

    def command(cmd):
        return [sys.executable, str(fake), *cmd[3:]]

    return Runs(repo, tmp_path / "runs", tmp_path / "store", None, repo / "config", push=False,
                command=command)  # fmt: skip


def wait_done(runs: Runs, key: str, s: float = 20) -> dict:
    end = time.time() + s
    while time.time() < end:
        r = progress.read_run(runs.dir / key, runs.alive)
        if r and r["state"] != "running":
            return r
        time.sleep(0.2)
    raise AssertionError("run did not finish")


@linux
def test_second_generate_is_refused_while_one_runs(runs, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP", "3")
    first = runs.create("2026-12-15")
    assert runs.active() == first["run"]
    with pytest.raises(ApiError) as e:
        runs.create("2026-12-16")
    assert e.value.status == 409 and "being made" in e.value.message
    assert wait_done(runs, first["run"])["state"] == "done"
    monkeypatch.setenv("FAKE_SLEEP", "0")
    second = runs.create("2026-12-16")  # free again
    assert wait_done(runs, second["run"])["state"] == "done"


@linux
def test_killed_run_shows_stalled(runs, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP", "30")
    key = runs.create("2026-12-15")["run"]
    time.sleep(0.5)
    pid = json.loads((runs.dir / key / "run.json").read_text("utf-8"))["pid"]
    os.kill(pid, 9)
    r = wait_done(runs, key, 10)
    assert r["state"] == "stalled" and runs.active() is None
    assert any(s["status"] == "stalled" for s in r["stages"])


@linux
def test_retry_from_a_build_stage_rerenders(runs):
    key = runs.create("2026-12-15", "fresh")["run"]
    wait_done(runs, key)
    again = runs.retry(key, "render")
    assert again["mode"] == "rerender"
    info = json.loads((runs.dir / again["run"] / "run.json").read_text("utf-8"))
    assert info["retry_from"] == {"run": key, "stage": "render"}
    wait_done(runs, again["run"])
    with pytest.raises(ApiError):
        runs.retry("../etc", "render")


@linux
def test_retry_never_throws_new_music_away(runs):
    """A fresh run that saved its new track, or an older one, is retried with that music."""
    key = runs.create("2026-12-15", "fresh")["run"]
    wait_done(runs, key)
    first = runs.retry(key, "director")
    assert first["mode"] == "fresh"  # it never got to its music
    wait_done(runs, first["run"])
    with (runs.dir / first["run"] / "events.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"stage": "asset_resolver", "status": "done"}) + "\n")
    second = runs.retry(first["run"], "director")
    assert second["mode"] == "create"
    wait_done(runs, second["run"])


@linux
def test_history_is_committed_after_a_run(runs, monkeypatch):
    monkeypatch.setenv("FAKE_HISTORY", str(runs.config_dir / "history.json"))
    n = int(git(runs.repo, "rev-list", "--count", "HEAD"))
    key = runs.create("2026-12-15")["run"]
    wait_done(runs, key)
    end = time.time() + 10
    while time.time() < end and int(git(runs.repo, "rev-list", "--count", "HEAD")) == n:
        time.sleep(0.2)
    assert int(git(runs.repo, "rev-list", "--count", "HEAD")) == n + 1
    assert git(runs.repo, "show", "--name-only", "--format=", "HEAD").split() == [
        "config/history.json"]  # fmt: skip


def test_bad_requests_refused(tmp_path):
    r = Runs(tmp_path, tmp_path / "runs", tmp_path / "s", None, tmp_path, push=False)
    for args in (("2026-13-01",), ("2026-12-15", "remix"), ("2026-12-15", "create", "evil")):
        with pytest.raises(ApiError):
            r.create(*args)
    with pytest.raises(ApiError) as e:
        r.retry("nope", "render")
    assert e.value.status == 404


@linux
def test_reused_pid_of_another_run_is_not_this_run(runs, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP", "2")
    key = runs.create("2026-12-15")["run"]
    pid = json.loads((runs.dir / key / "run.json").read_text("utf-8"))["pid"]
    assert runs.alive(pid, key) and not runs.alive(pid, "2026-12-01-090000")
    wait_done(runs, key)


@linux
def test_restarted_server_commits_the_history_of_a_running_run(runs, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP", "2")
    monkeypatch.setenv("FAKE_HISTORY", str(runs.config_dir / "history.json"))
    monkeypatch.setattr(runs, "_wait", lambda proc, work: proc.wait())  # the old server is gone
    runs.create("2026-12-15")
    new = Runs(runs.repo, runs.dir, runs.store, None, runs.config_dir, push=False)
    t = new.adopt(every=0.1)
    t.join(20)
    assert "History" in git(runs.repo, "log", "-1", "--format=%s")


@linux
def test_test_run_uses_a_copy_and_leaves_config_and_history_alone(runs):
    before = {f: f.read_bytes() for f in runs.config_dir.rglob("*") if f.is_file()}
    key = runs.create("2099-01-01")["run"]
    assert wait_done(runs, key)["state"] == "done"
    copy = runs.dir / key / "config"
    assert (copy / "content" / "2099-01.yaml").is_file()
    cmd = (runs.dir / key / "args.json").read_text("utf-8")
    assert str(copy) in cmd
    assert {f: f.read_bytes() for f in runs.config_dir.rglob("*") if f.is_file()} == before
    assert git(runs.repo, "rev-list", "--count", "HEAD").strip() == "1"
