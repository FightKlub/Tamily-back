"""Actions side of the music job (brief §7.1).

job -> embedded into the music kernel's code -> push the kernel -> poll its status (30 min timeout,
queueing included) -> download output -> check manifest. (A private job dataset as kernel input
made GPU runs stay queued forever, so the job travels inside the code; decisions.md 2026-12-12.)
Any failure raises MusicJobError(stage, report). No old track is ever reused.

    uv run python -m kaggle.run_job --prompt "slow veena ..." --out runs/x

The token is read by the `kaggle` CLI (KAGGLE_API_TOKEN env in Actions, ~/.kaggle/access_token
locally); this code never reads, prints or stores it.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from kaggle.build_kernel import build
from kaggle.jobs import make_job, write_job
from kaggle.manifest import MusicJobError, check_batch, check_manifest
from kaggle.settings import KaggleSettings, load_settings


@dataclass
class Result:
    returncode: int
    stdout: str
    stderr: str


Runner = Callable[[list[str]], Result]
STATUS_RETRIES = (
    10  # consecutive failed `kernels status` calls (~5 min at poll_s 30) before giving up
)
PUSH_RETRIES = 3  # attempts for `kernels push` when the connection drops
NETWORK_ERRORS = ("connection aborted", "remotedisconnected", "connectionerror", "timed out",
                  "temporary failure in name resolution", "502 server error",
                  "503 server error", "504 server error", "bad gateway",
                  "service unavailable", "gateway time")  # fmt: skip


class BatchEmptyError(MusicJobError):
    """The batch finished on Kaggle but no track passed: final, nothing left to collect."""


def cli_runner(args: list[str]) -> Result:
    exe = shutil.which("kaggle")
    if exe is None:
        raise MusicJobError("setup", "kaggle CLI not installed (pip install 'kaggle>=2.2.5')")
    try:
        p = subprocess.run([exe, *args], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=600)  # fmt: skip
    except subprocess.TimeoutExpired:
        return Result(124, "", f"kaggle {' '.join(args[:2])} timed out after 600 s")
    return Result(p.returncode, p.stdout, p.stderr)


def _tail(r: Result, n: int = 20) -> str:
    return "\n".join((r.stderr or r.stdout).strip().splitlines()[-n:])


def kernel_state(text: str) -> str:
    """Map `kaggle kernels status` output to queued/running/complete/error/cancelled/unknown."""
    t = text.lower()
    states = (("cancel", "cancelled"), ("error", "error"), ("fail", "error"),
              ("complete", "complete"), ("running", "running"), ("queued", "queued"))  # fmt: skip
    for key, state in states:
        if key in t:
            return state
    return "unknown"


class MusicJob:
    def __init__(self, settings: KaggleSettings, runner: Runner = cli_runner,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic):  # fmt: skip
        self.s, self.run_cli, self.sleep, self.clock = settings, runner, sleep, clock

    def _cli(self, stage: str, args: list[str]) -> Result:
        r = self.run_cli(args)
        if r.returncode != 0:
            text = _tail(r)
            quota = "quota" in text.lower()
            hint = " (Kaggle GPU quota used up? wait for the weekly reset)" if quota else ""
            raise MusicJobError(stage, f"kaggle {args[0]} {args[1]} failed{hint}:\n{text}")
        return r

    # 1: push kernel with the job embedded ------------------------------------------
    def push_kernel(self, job: dict, work: Path) -> None:
        write_job(job, work)  # local record of what was sent
        kdir = build(work / "kernel", self.s, job)
        args = ["kernels", "push", "-p", str(kdir)]
        for attempt in range(1, PUSH_RETRIES + 1):  # a dropped connection must not fail the Short
            dropped = attempt < PUSH_RETRIES
            try:
                self._cli("kernel_push", args)
                return
            except MusicJobError as e:
                if not (dropped and any(k in e.report.lower() for k in NETWORK_ERRORS)):
                    raise
            self.sleep(15)

    # 2: poll ------------------------------------------------------------------------
    def wait(self) -> None:
        ref = f"{self.s.username}/{self.s.music_kernel}"
        start = self.clock()
        limit = self.s.timeout_min * 60
        last, misses = "unknown", 0
        while self.clock() - start < limit:
            # pause first: right after a push Kaggle may still report the previous version
            self.sleep(self.s.poll_s)
            r = self.run_cli(["kernels", "status", ref])
            if r.returncode != 0:  # one flaky check must not end the run
                misses += 1
                if misses >= STATUS_RETRIES:
                    raise MusicJobError(
                        "music_gen",
                        f"kaggle kernels status failed {misses} times in a row:\n{_tail(r)}",
                    )
            else:
                misses = 0
                last = kernel_state(r.stdout)
                if last in ("complete", "error", "cancelled"):
                    return
        raise MusicJobError(
            "timeout",
            f"Kaggle music job not finished after {self.s.timeout_min} min (last status: "
            f"{last}). Stopped waiting; no old track was reused. The Kaggle run may still be "
            "queued: stop it in Kaggle -> View Active Events (only 2 GPU runs may exist at "
            "once). Fix: press Retry stage; if it repeats, check Kaggle's status page.",
        )

    # 3: output + manifest -------------------------------------------------------------
    def _download(self, work: Path) -> Path:
        out = work / "output"
        out.mkdir(parents=True, exist_ok=True)
        ref = f"{self.s.username}/{self.s.music_kernel}"
        self._cli("download", ["kernels", "output", ref, "-p", str(out), "-o"])
        return out

    def fetch(self, work: Path, run_id: str) -> Path:
        return check_manifest(self._download(work), run_id)

    def run_batch(self, batch: dict, work: Path
                  ) -> tuple[dict[str, Path], dict[str, MusicJobError]]:  # fmt: skip
        """Pool refill: (good track paths, failed tracks). Raises if no track came out."""
        self.push_kernel(batch, work)
        self.wait()
        out = self._download(work)
        ids = [t["track_id"] for t in batch["tracks"]]
        good, bad = check_batch(out, batch["run_id"], ids)
        if not good:
            first = next(iter(bad.values()))
            raise MusicJobError(
                first.stage, f"no track of {len(ids)} came out; first: {first.report}"
            )
        return good, bad

    def collect_batch(self, batch: dict, work: Path, keep_queued: bool = False
                      ) -> tuple[dict[str, Path], dict[str, MusicJobError]] | None:  # fmt: skip
        """A batch pushed earlier (timed out, or pushed without waiting): if Kaggle has finished
        it since, return its tracks like run_batch; None while it is running (or queued, when
        `keep_queued`: a young no-wait push); otherwise ({}, {}) (cancelled, errored, stuck in
        the queue, or the output is another run's)."""
        ref = f"{self.s.username}/{self.s.music_kernel}"
        state = kernel_state(self._cli("music_gen", ["kernels", "status", ref]).stdout)
        if state == "running" or (keep_queued and state in ("queued", "unknown")):
            return None  # really working (or a recent push still waiting for a GPU): wait for it
        if state != "complete":
            # cancelled / error, or still QUEUED long after our timeout: on 13 Dec such a run sat
            # queued for hours while a fresh push started at once -> drop it, plan tracks again
            return {}, {}
        out = self._download(work)
        try:
            return check_batch(out, batch["run_id"], [t["track_id"] for t in batch["tracks"]])
        except MusicJobError:
            return {}, {}  # Kaggle's latest output belongs to a different push

    def run(self, job: dict, work: Path) -> Path:
        self.push_kernel(job, work)
        self.wait()
        return self.fetch(work, job["run_id"])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run one Kaggle music job")
    ap.add_argument("--prompt", required=True)
    ap.add_argument("--run-id", default=time.strftime("run-%Y%m%d-%H%M%S"))
    ap.add_argument("--seed", type=int)
    ap.add_argument("--simulate", choices=["no_gpu", "music_error"])
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    try:
        job = make_job(a.run_id, a.prompt, a.seed, a.simulate)
        music = MusicJob(load_settings()).run(job, a.out)
    except MusicJobError as e:
        print(json.dumps(e.as_event(), ensure_ascii=False))
        return 1
    print(f"music: {music}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
