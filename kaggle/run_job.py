"""Actions side of the music job (brief §7.1).

job.json -> new version of the private job dataset -> wait until ready -> push the music kernel
-> poll its status (30 min timeout, queueing included) -> download output -> check manifest.
Any failure raises MusicJobError(stage, report). No old track is ever reused.

    KAGGLE_API_TOKEN=... uv run python -m kaggle.run_job --prompt "slow veena ..." --out runs/x

The token is read by the `kaggle` CLI from the environment (GitHub Actions secret); this code
never reads, prints or stores it.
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
from kaggle.manifest import MusicJobError, check_manifest
from kaggle.settings import KaggleSettings, load_settings


@dataclass
class Result:
    returncode: int
    stdout: str
    stderr: str


Runner = Callable[[list[str]], Result]


def cli_runner(args: list[str]) -> Result:
    exe = shutil.which("kaggle")
    if exe is None:
        raise MusicJobError("setup", "kaggle CLI not installed (pip install 'kaggle>=2.2.5')")
    p = subprocess.run([exe, *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=600)  # fmt: skip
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

    # 1-2: job dataset ---------------------------------------------------------------
    def upload_job(self, job: dict, work: Path) -> None:
        d = work / "job_dataset"
        write_job(job, d)
        meta = {"title": self.s.job_dataset, "id": f"{self.s.username}/{self.s.job_dataset}",
                "licenses": [{"name": "CC0-1.0"}]}  # fmt: skip
        (d / "dataset-metadata.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        r = self.run_cli(["datasets", "version", "-p", str(d), "-m", job["run_id"], "-r", "skip"])
        if r.returncode != 0 and "not found" in _tail(r).lower():
            r = self.run_cli(["datasets", "create", "-p", str(d), "-r", "skip"])
        if r.returncode != 0:
            raise MusicJobError("job_upload", f"cannot upload job.json:\n{_tail(r)}")
        ref = f"{self.s.username}/{self.s.job_dataset}"
        deadline = self.clock() + 300
        while self.clock() < deadline:
            st = self._cli("job_upload", ["datasets", "status", ref]).stdout.lower()
            if "ready" in st:
                return
            if "error" in st:
                raise MusicJobError("job_upload", f"Kaggle could not process job.json: {st}")
            self.sleep(10)
        raise MusicJobError("job_upload", "job dataset not ready after 5 minutes")

    # 3: push kernel -----------------------------------------------------------------
    def push_kernel(self, work: Path) -> None:
        kdir = build(work / "kernel", self.s)
        self._cli("kernel_push", ["kernels", "push", "-p", str(kdir)])

    # 4: poll ------------------------------------------------------------------------
    def wait(self) -> None:
        ref = f"{self.s.username}/{self.s.music_kernel}"
        start = self.clock()
        limit = self.s.timeout_min * 60
        last = "unknown"
        while self.clock() - start < limit:
            last = kernel_state(self._cli("music_gen", ["kernels", "status", ref]).stdout)
            if last in ("complete", "error", "cancelled"):
                return
            self.sleep(self.s.poll_s)
        raise MusicJobError(
            "timeout",
            f"Kaggle music job not finished after {self.s.timeout_min} min (last status: "
            f"{last}). The run was stopped; no old track was reused. Likely cause: GPU queue "
            "or slow start-up. Fix: press Retry stage; if it repeats, check Kaggle's status page.",
        )

    # 5: output + manifest -------------------------------------------------------------
    def fetch(self, work: Path, run_id: str) -> Path:
        out = work / "output"
        out.mkdir(parents=True, exist_ok=True)
        ref = f"{self.s.username}/{self.s.music_kernel}"
        self._cli("download", ["kernels", "output", ref, "-p", str(out), "-o"])
        return check_manifest(out, run_id)

    def run(self, job: dict, work: Path) -> Path:
        self.upload_job(job, work)
        self.push_kernel(work)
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
