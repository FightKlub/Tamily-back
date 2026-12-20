"""Runs from the app (brief §5, §9; Phase 6 slice 4): Generate / Re-render / Regenerate fresh /
Retry stage, one run at a time (owner 2026-12-19: a second Generate is refused).

Each run is `python -m agent.run` in its own process (and session, so it keeps going if the
server restarts). Files in runs/<run>/:
    run.json      written by the server at start: date, mode, pid, started, retry_from
    events.jsonl  the agent's status events            heartbeat  touched every 30 s
    agent.log     the agent's output                   result.json written by the agent at the end
After a run, config/history.json is committed and pushed if it changed.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from app import git, progress
from app.config_edit import is_date
from app.server import ApiError
from tools import trial_entry
from tools.trial_entry import TRIAL_DATE

MODES = ("create", "rerender", "fresh")
BUILD_STAGES = {"render", "critic", "retry_router", "human_review", "upload_text", "publish"}
SIMULATIONS = {"director_invalid", "critic_render", "critic_render_once", "critic_asset",
               "critic_asset_once", "llm_down", "llm_429", "unknown_error", "music_no_gpu",
               "music_oom"}  # fmt: skip
BUSY = "A Short is being made ({}): wait until it finishes."


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def pid_alive(pid: int, run: str) -> bool:
    """Is this pid still the agent of this run? (A reused pid, also of a later run, is not.)"""
    try:
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return False
    return b"agent.run" in cmd and run.encode() in cmd.split(b"\0")


def retry_mode(original_mode: str, stage: str) -> str:
    """Retry from a build stage = re-render with the saved music + colour; from an earlier
    stage = the run's own mode again (its saved assets are reused when the text is the same)."""
    return "rerender" if stage in BUILD_STAGES else original_mode


class Runs:
    def __init__(self, repo: Path, runs_dir: Path, store: Path, output: Path | None,
                 config_dir: Path, push: bool = True, python: str = sys.executable,
                 alive: Callable[[int, str], bool] = pid_alive,
                 command: Callable[[list[str]], list[str]] | None = None):  # fmt: skip
        self.repo, self.dir, self.store, self.output = repo, runs_dir, store, output
        self.config_dir, self.push, self.python, self.alive = config_dir, push, python, alive
        self.command = command  # tests: replace the agent command
        self.lock = threading.Lock()  # starting a run, Delete and the cleanup never overlap

    # ------------------------------------------------------------ state
    def active(self) -> str | None:
        """The run still going, if any (also one started before a server restart)."""
        if not self.dir.is_dir():
            return None
        for d in sorted(self.dir.iterdir(), reverse=True):
            info = read_json(d / "run.json")
            if info and "exit_code" not in info and not (d / "result.json").exists() \
                    and self.alive(int(info["pid"]), d.name):  # fmt: skip
                return d.name
        return None

    # ------------------------------------------------------------ start
    def create(self, date: object, mode: object = "create", simulate: object = None) -> dict:
        if not is_date(date):
            raise ApiError("the date must be a real day, YYYY-MM-DD")
        if mode not in MODES:
            raise ApiError(f"mode must be one of {', '.join(MODES)}")
        if simulate is not None and simulate not in SIMULATIONS:
            raise ApiError("unknown simulation")
        return self._start(str(date), str(mode), simulate, None)

    def retry(self, run_key: object, stage: object) -> dict:
        info = read_json(self.dir / str(run_key) / "run.json") if isinstance(run_key, str) \
            and "/" not in run_key and ".." not in run_key else None  # fmt: skip
        if info is None:
            raise ApiError("run not found", 404)
        if not isinstance(stage, str) or not stage:
            raise ApiError("which stage to retry?")
        mode = retry_mode(info["mode"], stage)
        if mode == "fresh" and self._music_settled(run_key, info["date"]):
            mode = "create"  # keeps that music: a retry must not throw it away again
        return self._start(info["date"], mode, None, {"run": run_key, "stage": stage})

    def _music_settled(self, key: str, date: str) -> bool:
        """Did this run already save its new music, or was the day made again after it?"""
        events = progress.read_events(self.dir / key / "events.jsonl")
        if any(e.get("stage") == "asset_resolver" and e.get("status") == "done" for e in events):
            return True
        mine = read_json(self.dir / key / "run.json") or {}
        others = (read_json(d / "run.json") for d in self.dir.iterdir() if d.name != key)
        return any(o and o.get("date") == date and o["started"] > mine["started"]
                   for o in others)  # fmt: skip

    def _start(self, date: str, mode: str, simulate, retry_from: dict | None) -> dict:
        with self.lock:
            busy = self.active()
            if busy:
                raise ApiError(BUSY.format(busy), 409)
            key = time.strftime(f"{date}-%H%M%S")
            work = self.dir / key
            n = 1
            while work.exists():  # two starts in the same second
                n += 1
                work = self.dir / f"{key}-{n}"
            key = work.name
            work.mkdir(parents=True)
            config = self.config_dir
            if date == TRIAL_DATE:  # Test tools: a copy, so quotes and history stay untouched
                config = work / "config"
                try:
                    trial_entry.build(config, self.config_dir)
                except SystemExit as e:
                    shutil.rmtree(work)
                    raise ApiError("A test run copies one of your entries: save an entry with "
                                   "a quote first.") from e  # fmt: skip
            cmd = [self.python, "-m", "agent.run", "--date", date, "--mode", mode, "--run-key",
                   key, "--run-dir", str(work), "--store", str(self.store),
                   "--config", str(config)]  # fmt: skip
            if self.output:
                cmd += ["--output", str(self.output)]
            if simulate:
                cmd += ["--simulate", str(simulate)]
            if self.command:
                cmd = self.command(cmd)
            log = (work / "agent.log").open("wb")
            proc = subprocess.Popen(cmd, cwd=self.repo, stdout=log, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL,
                                    start_new_session=os.name == "posix")  # fmt: skip
            log.close()
            info = {"run": key, "date": date, "mode": mode, "pid": proc.pid, "started": now_iso(),
                    "retry_from": retry_from, "simulate": simulate}  # fmt: skip
            (work / "run.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
        threading.Thread(target=self._wait, args=(proc, work), daemon=True).start()
        return {"run": key, "mode": mode}

    def _wait(self, proc: subprocess.Popen, work: Path) -> None:
        code = proc.wait()
        if not (work / "result.json").exists():  # killed, or crashed before it could write
            info = read_json(work / "run.json") or {}
            info["exit_code"] = code
            (work / "run.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
        self.commit_history()

    def adopt(self, every: float = 5.0) -> threading.Thread | None:
        """A run started by an earlier server: commit its history when it ends."""
        key = self.active()
        if key is None:
            return None

        def watch() -> None:
            while self.active() == key:
                time.sleep(every)
            self.commit_history()

        t = threading.Thread(target=watch, daemon=True)
        t.start()
        return t

    # ------------------------------------------------------------ history
    def commit_history(self) -> dict:
        """Commit + push config/history.json if a run changed it (idempotent: also at start)."""
        path = self.config_dir / "history.json"
        try:
            commit = git.commit_file(self.repo, path, "History: Shorts made in the app")
        except (RuntimeError, ValueError, OSError) as e:
            return {"commit": None, "pushed": False, "push_note": f"history not committed: {e}"}
        pushed, note = git.push_pending(self.repo, commit) if self.push else (False, None)
        return {"commit": commit, "pushed": pushed, "push_note": note}
