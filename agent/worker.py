"""Job worker (Phase 7): makes the Shorts the website asks for, on the owner's PC.

    wsl -d Ubuntu -- bash scripts/worker.sh          (leave it running; Ctrl+C stops it)

Every POLL_S seconds it claims the oldest queued job from Supabase (one at a time, like the
Actions concurrency lock). Each job runs in the worker's OWN clone (~/.tamily-worker/repo), never
in the owner's working folder: newest origin/main, fixed for that job -> agent.run -> history rows
pushed to main -> pool refill started. Progress goes to the status table like any other run.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from agent.status_db import StatusDB, StatusError, connect_status
from tools.trial_entry import TRIAL_DATE

REPO_URL = "https://github.com/FightKlub/Tamily-back.git"
HOME = Path.home() / ".tamily-worker"
POLL_S = 10
BEAT_S = 20
DAY_S = 24 * 3600
BUILD_STAGES = {"render", "critic", "retry_router", "human_review", "upload_text", "publish"}

Run = Callable[..., int]


def job_mode(job: dict) -> str:
    """Retry stage: a build stage re-renders with the saved music + colour; an earlier stage runs
    the job's own mode again (saved assets are reused when they exist and the text is the same)."""
    return "rerender" if job.get("retry_from") in BUILD_STAGES else job["mode"]


def shell(args: list[str], cwd: Path, env: dict | None = None) -> int:
    return subprocess.run(args, cwd=cwd, env=env).returncode  # noqa: S603 (fixed commands)


class JobFailed(Exception):
    """Shown to the owner on the website (jobs.error)."""


class Worker:
    def __init__(self, db: StatusDB, name: str = "owner-pc", home: Path = HOME,
                 run: Run = shell, env: dict | None = None):  # fmt: skip
        self.db, self.name, self.home, self.run = db, name, home, run
        self.repo = home / "repo"
        self.env = dict(os.environ if env is None else env)
        self.env.pop("VIRTUAL_ENV", None)
        self.env["UV_PROJECT_ENVIRONMENT"] = str(home / "venv")

    # ---------------------------------------------------------------- one job
    def must(self, args: list[str], what: str, cwd: Path | None = None,
             env: dict | None = None) -> None:  # fmt: skip
        if self.run(args, cwd or self.repo, env or self.env) != 0:
            raise JobFailed(f"{what} failed (details in the worker window)")

    def checkout(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        if not (self.repo / ".git").exists():
            self.must(["git", "clone", "--quiet", REPO_URL, str(self.repo)], "git clone",
                      self.home)  # fmt: skip
            helper = self.env.get("TAMILY_GIT_HELPER")  # Windows' own git login (no token here)
            if helper:
                self.must(["git", "config", "credential.helper", helper], "git config")
        self.must(["git", "fetch", "--quiet", "origin", "main"], "git fetch")
        self.must(["git", "checkout", "--quiet", "--force", "--detach", "origin/main"],
                  "git checkout")  # fmt: skip
        self.must(["git", "log", "-1", "--format=commit %H"], "git log")
        self.must(["uv", "sync", "--quiet", "--frozen", "--no-dev"], "uv sync")

    def py(self, *args: str) -> list[str]:
        return ["uv", "run", "--no-sync", "python", "-m", *args]

    def do_job(self, job: dict) -> None:
        date, key, mode = job["entry_date"], job["run_key"], job_mode(job)
        trial = date == TRIAL_DATE
        self.checkout()
        out = self.repo / "runs" / key
        rows = out / "history_rows.json"
        args = ["--date", date, "--mode", mode, "--run-key", key, "--run-dir", str(out),
                "--history-out", str(rows), "--status", "db"]  # fmt: skip
        if trial:
            cfg = str(self.repo / "runs" / "trial-config")
            self.must(self.py("tools.trial_entry", "--out", cfg), "test entry")
            args += ["--config", cfg]
            if job.get("simulate"):
                args += ["--simulate", job["simulate"]]
        else:
            self.must(self.py("tools.validate_config"), "config check")
        if self.run(self.py("agent.run", *args), self.repo, self.env) != 0:
            raise JobFailed("the run failed: see its problem card")
        if not rows.is_file():
            raise JobFailed("the run ended without publishing a Short")
        push = ["bash", "scripts/push_history.sh", str(rows), date]
        self.must(push + (["--test"] if trial else []),
                  "The Short is ready, but saving history.json",
                  env={**self.env, "RUN_LABEL": f"worker {key}"})  # fmt: skip

    def refill(self) -> None:
        """Best effort: the next refill tries again."""
        self.run(self.py("kaggle.pool", "refill", "--no-wait", "--quiet"), self.repo, self.env)

    def daily(self) -> None:
        """What refill.yml does at night, while GitHub Actions is blocked."""
        try:
            self.checkout()
        except JobFailed as e:
            print(f"daily tasks skipped: {e}", flush=True)
            return
        self.refill()
        self.run(self.py("tools.storage", "cleanup"), self.repo, self.env)
        self.run(self.py("agent.status_db", "cleanup"), self.repo, self.env)

    # ---------------------------------------------------------------- queue
    def claim(self) -> dict | None:
        jobs = self.db.rpc("job_claim", {"p_worker": self.name})
        return jobs[0] if jobs else None

    def finish(self, job: dict, state: str, error: str | None, sleep=time.sleep) -> None:
        for wait in (5, 15, 60, 120, 0):  # an unclosed job would block the queue
            try:
                self.db.rpc("job_finish", {"p_id": job["id"], "p_state": state, "p_error": error})
                return
            except StatusError as e:
                print(f"could not close job {job['id']}: {e}", flush=True)
                sleep(wait)
        raise StatusError(f"job {job['id']} could not be closed; restart the worker")

    def handle(self, job: dict) -> str:
        print(f"job {job['id']}: {job['entry_date']} {job_mode(job)}", flush=True)
        stop = threading.Event()

        def beat() -> None:
            while not stop.wait(BEAT_S):
                try:
                    self.db.rpc("worker_beat", {"p_worker": self.name})
                except StatusError:
                    pass

        threading.Thread(target=beat, daemon=True).start()
        state, error = "done", None
        try:
            self.do_job(job)
        except JobFailed as e:
            state, error = "failed", str(e)
        except Exception as e:  # noqa: BLE001  (one bad job must not stop the worker)
            state, error = "failed", f"worker error: {type(e).__name__}: {e}"[:500]
        finally:
            stop.set()
        self.finish(job, state, error)
        print(f"job {job['id']}: {state}{' - ' + error if error else ''}", flush=True)
        if job_mode(job) != "rerender" and (self.repo / ".git").exists():
            self.refill()
        return state

    def loop(self) -> None:
        lost = self.db.rpc("job_recover", {"p_worker": self.name})
        if lost:
            print(f"{lost} unfinished job(s) from last time marked failed", flush=True)
        print("worker ready: waiting for Create on the website (Ctrl+C stops it)", flush=True)
        next_daily = 0.0
        while True:
            try:
                job = self.claim()
            except StatusError as e:
                print(f"queue not reachable, trying again: {e}", flush=True)
                time.sleep(60)
                continue
            if job:
                self.handle(job)
            elif time.monotonic() >= next_daily:
                next_daily = time.monotonic() + DAY_S
                self.daily()
            else:
                time.sleep(POLL_S)


def main() -> int:
    try:
        Worker(connect_status()).loop()
    except KeyboardInterrupt:
        print("worker stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
