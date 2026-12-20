"""Start music/generate.py in the ACE-Step venv as its own process and check what it made.

Own process: ACE-Step's torch/CUDA live only there, the GPU is free again when it exits, and a
stuck GPU is stopped by the timeout (config/music.yaml). Its step events (`TAMILY_EVENT` lines)
are passed to `on_event` as they come; the manifest decides success, never the exit code alone.

    python -m music.runner "slow flute, no vocals" [--seed N] [--out DIR]   (WSL: a test track)
"""

from __future__ import annotations

import argparse
import json
import os
import random
import signal
import subprocess
import sys
import threading
from collections import deque
from collections.abc import Callable, Iterable
from pathlib import Path

from jsonschema import Draft202012Validator

from tools.validate_config import DEFAULT_CONFIG, ROOT, load_yaml_text

EVENT_PREFIX = "TAMILY_EVENT "
GENERATOR = ROOT / "music" / "generate.py"
SEED_MAX = 2**31 - 2
SETUP_HINT = "run in WSL: bash scripts/music_setup.sh, then bash scripts/music_models.sh"


class MusicError(Exception):
    """A failed track: `stage` is the step (setup, job, gpu, music_gen, audio_fx, validate,
    timeout, manifest); `report` is the text shown in the app."""

    def __init__(self, stage: str, detail: str):
        super().__init__(f"music {stage}: {detail}")
        self.stage, self.detail = stage, detail
        self.report = f"music {stage} failed: {detail[-1500:]}"


def load_settings(config_dir: Path = DEFAULT_CONFIG) -> dict:
    data = load_yaml_text((config_dir / "music.yaml").read_text(encoding="utf-8"))
    schema = json.loads((config_dir / "schemas" / "music.schema.json").read_text("utf-8"))
    errors = [e.message for e in Draft202012Validator(schema).iter_errors(data)]
    if errors:
        raise ValueError("music.yaml: " + "; ".join(errors[:3]))
    return data


def acestep_dir(settings: dict) -> Path:
    return Path(settings["acestep_dir"]).expanduser()


def used_pairs(history: Iterable[dict], extra: Iterable[dict] = ()) -> set[tuple[str, int]]:
    """Every (prompt, seed) ever used: history rows (any status) + tracks known elsewhere."""
    out = set()
    for r in history:
        if r.get("music") and r.get("music_seed") is not None:
            out.add((r["music"], int(r["music_seed"])))
    for t in extra:
        out.add((t["prompt"], int(t["seed"])))
    return out


def pick_seed(prompt: str, used: set[tuple[str, int]], rng: random.Random | None = None) -> int:
    """A fresh seed: neither it nor the retry's seed (+1) was ever used with this prompt."""
    rng = rng or random.SystemRandom()
    for _ in range(1000):
        s = rng.randint(1, SEED_MAX)
        if (prompt, s) not in used and (prompt, s + 1) not in used:
            return s
    raise RuntimeError("no fresh music seed found")  # practically impossible


def check_manifest(out_dir: Path, run_id: str, config_dir: Path = DEFAULT_CONFIG) -> dict:
    """The manifest if it says OK and music.wav is there; else MusicError."""
    path = out_dir / "manifest.json"
    if not path.is_file():
        raise MusicError("manifest", "the music process wrote no manifest.json")
    try:
        m = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise MusicError("manifest", f"manifest.json is not valid JSON: {e}") from e
    schema = json.loads((config_dir / "schemas" / "manifest.schema.json").read_text("utf-8"))
    errors = [e.message for e in Draft202012Validator(schema).iter_errors(m)]
    if errors:
        raise MusicError("manifest", "manifest.json is malformed: " + "; ".join(errors[:3]))
    if m["run_id"] != run_id:
        raise MusicError("manifest", f"manifest is for run {m['run_id']}, expected {run_id}")
    if not m["ok"]:
        raise MusicError(m["failed_stage"] or "music_gen", m["error"] or "failed, no message")
    if not m["output"] or not (out_dir / m["output"]).is_file():
        raise MusicError("manifest", "manifest says OK but music.wav is missing")
    return m


def _die_with_parent(parent: int) -> Callable[[], None] | None:
    """Linux: the music process gets SIGKILL when the agent dies (killed run, Stop), so no
    orphan keeps the 4 GB GPU busy for the next Generate."""
    if not sys.platform.startswith("linux"):
        return None

    import ctypes

    prctl = ctypes.CDLL("libc.so.6", use_errno=True).prctl  # loaded before the fork

    def setup() -> None:
        prctl(1, signal.SIGKILL)  # PR_SET_PDEATHSIG
        if os.getppid() != parent:  # the agent died before prctl
            os._exit(1)

    return setup


def make_track(prompt: str, seed: int, out_dir: Path, settings: dict, run_id: str,
               on_event: Callable[[dict], None] = lambda ev: None, simulate: str | None = None,
               cmd: list[str] | None = None,
               config_dir: Path = DEFAULT_CONFIG) -> tuple[Path, dict]:  # fmt: skip
    """One track -> (music.wav, manifest). `cmd` replaces the ACE-Step python (tests)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cwd = acestep_dir(settings)
    if cmd is None:
        python = cwd / ".venv" / "bin" / "python"
        if not python.is_file():
            raise MusicError("setup", f"ACE-Step is not installed at {cwd}: {SETUP_HINT}")
        cmd = [str(python), str(GENERATOR)]
    else:
        cwd = out_dir
    # Offline: a missing model file must fail ("could not load the model"), never trigger a big
    # download in the middle of a Generate (ACE-Step would fetch the whole repo, planner LM too).
    env = {**os.environ, "HF_HUB_OFFLINE": "1", "PYTHONUNBUFFERED": "1"}
    posix = os.name == "posix"
    job = {"run_id": run_id, "prompt": prompt, "seed": int(seed),
           **{k: settings[k] for k in ("gen_seconds", "steps", "shift", "model", "offload_to_cpu",
                                       "offload_dit_to_cpu", "quantization", "speed",
                                       "target_lufs")}}  # fmt: skip
    if simulate:
        job["simulate"] = simulate
    job_file = out_dir / "job.json"
    job_file.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
    old = out_dir / "manifest.json"
    if old.exists():
        old.unlink()  # never read a manifest left by an earlier try

    proc = subprocess.Popen([*cmd, str(job_file), str(out_dir)], cwd=cwd, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                            errors="replace", env=env, start_new_session=posix,
                            preexec_fn=_die_with_parent(os.getpid()))  # fmt: skip
    timed_out = threading.Event()

    def kill() -> None:  # the whole process group: a helper child must not keep the pipe open
        if posix:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        else:
            proc.kill()

    def on_timeout() -> None:
        timed_out.set()
        kill()

    timer = threading.Timer(float(settings["timeout_s"]), on_timeout)
    timer.start()
    tail: deque[str] = deque(maxlen=40)
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            if line.startswith(EVENT_PREFIX):
                try:
                    on_event(json.loads(line[len(EVENT_PREFIX) :]))
                except json.JSONDecodeError:
                    tail.append(line.rstrip())
            else:
                tail.append(line.rstrip())
        proc.wait()
    finally:
        timer.cancel()
        if proc.poll() is None:
            kill()
    (out_dir / "generate.log").write_text("\n".join(tail) + "\n", encoding="utf-8")
    if timed_out.is_set():
        raise MusicError("timeout", f"no track after {settings['timeout_s']} s (GPU stuck?); "
                         "stopped. Last lines:\n" + "\n".join(list(tail)[-10:]))  # fmt: skip
    try:
        m = check_manifest(out_dir, run_id, config_dir)
    except MusicError as e:
        if e.stage == "manifest" and tail:
            e.report += "\nLast lines:\n" + "\n".join(list(tail)[-15:])
        raise
    return out_dir / m["output"], m


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m music.runner")
    ap.add_argument("prompt")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--out", type=Path, default=ROOT / "runs" / "music-test")
    a = ap.parse_args(argv)
    settings = load_settings()
    seed = a.seed if a.seed is not None else pick_seed(a.prompt, set())
    try:
        wav, m = make_track(
            a.prompt,
            seed,
            a.out,
            settings,
            "music-test",
            on_event=lambda ev: print(ev["stage"], ev["status"], flush=True),
        )
    except MusicError as e:
        print(e.report, file=sys.stderr)
        return 1
    print(
        json.dumps(
            {
                "file": str(wav),
                "seed": m["seed"],
                "flags": m["flags"],
                "timings_s": m["timings_s"],
                "peak_gpu_gb": m.get("peak_gpu_gb"),
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
