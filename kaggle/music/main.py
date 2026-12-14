"""Tamily music notebook (Kaggle, free T4). Brief §7.2.

job.json -> GPU check -> ACE-Step 1.5 turbo (planner OFF, instrumental, 18 s; retry once) ->
audio FX (0.9x, reverb, low-pass, -14 LUFS) -> validate -> music.wav + manifest.json.

Every outcome writes manifest.json; a failed step marks `failed_stage` and stops. Prompts describe
sound only (hard rule 3). No secrets are used here: build_kernel.py writes this run's job into
EMBEDDED_JOB (a private job dataset made GPU runs queue forever, see decisions.md).
This file is combined with tools/audiofx.py into one script by kaggle/build_kernel.py.
"""

from __future__ import annotations

import glob
import json
import os
import random
import subprocess
import sys
import time
import traceback
from pathlib import Path

try:  # in the repo; on Kaggle these names are inlined above by build_kernel.py
    from tools.audiofx import AudioFxError, process, validate
except ImportError:  # pragma: no cover
    pass

EMBEDDED_JOB: str | None = None  # replaced by build_kernel.py with this run's job (JSON text)

STEPS = ("job", "gpu", "music_gen", "audio_fx", "validate")
ACESTEP_REPO = "https://github.com/ace-step/ACE-Step-1.5.git"
# Pinned: the commit every successful real run used (13 Dec 2026). Change only after a test run.
ACESTEP_COMMIT = "ca1e85fe9430179831e6bc6be790c332190a3866"
ACESTEP_DEPS = (  # imports reached by acestep.handler/inference (checked 2026-12-12), minus torch
    "loguru>=0.7.3",
    "einops>=0.8.1",
    "transformers>=4.51.0,<4.58.0",
    "diffusers>=0.37.0",
    "accelerate>=1.12.0",
    "vector-quantize-pytorch>=1.27.15",
    "soundfile>=0.13.1",
    "diskcache",
    "toml",
    "numba>=0.63.1",
    "scipy>=1.10.1",
    "safetensors",
    "huggingface_hub",
)
DIT_MODEL = "acestep-v15-turbo"  # MIT; planner LM deliberately not loaded (licence)


# ---------------------------------------------------------------- status events (Phase 6)
# One line per step on stdout; the runner waiting on Kaggle reads the log and relays them to the
# status table (owner 2026-12-14: no key of any kind in Kaggle).
EVENT_PREFIX = "TAMILY_EVENT "
_event_n = 0


def emit(stage: str, status: str, track: str | None = None, error: str | None = None) -> None:
    global _event_n
    _event_n += 1
    ev = {"n": _event_n, "stage": stage, "status": status, "track": track,
          "t": round(time.time(), 1)}  # fmt: skip
    if error:
        ev["error"] = str(error)[-1500:]
    try:
        print(EVENT_PREFIX + json.dumps(ev, ensure_ascii=False), flush=True)
    except Exception:  # noqa: BLE001  (status only: never stops a track)
        pass


# ---------------------------------------------------------------- manifest


def new_manifest(run_id: str) -> dict:
    return {
        "run_id": run_id,
        "ok": False,
        "failed_stage": None,
        "error": None,
        "steps": {s: "pending" for s in STEPS},
        "attempts": 0,
        "seed": None,
        "gpu": None,
        "flags": None,
        "output": None,
        "timings_s": {},
    }


def write_manifest(m: dict, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / "manifest.json"
    p.write_text(json.dumps(m, indent=2, ensure_ascii=False), encoding="utf-8")
    return p


def _fail(m: dict, stage: str, error: str) -> dict:
    m["steps"][stage] = "failed"
    m["failed_stage"] = stage
    m["error"] = error[-4000:]
    m["ok"] = False
    for s in STEPS:
        if m["steps"][s] == "pending":
            m["steps"][s] = "skipped"
    return m


# ---------------------------------------------------------------- real GPU + model


def real_gpu_check() -> dict:
    import torch  # Kaggle image has torch

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA not available (is the notebook's accelerator set to GPU?)")
    props = torch.cuda.get_device_properties(0)
    return {"name": props.name, "vram_gb": round(props.total_memory / 1e9, 1)}


_HANDLER = None


# Fallback only (no weights input is attached since 2026-12-13): if a weights notebook is ever
# attached again, its read-only files are mirrored so ACE-Step can rewrite its model code.
def writable_mirror(src: Path, dst: Path, copy_below_mb: float = 50) -> Path:
    """Same tree as `src` under `dst`: small files (code, configs) copied so they can be
    rewritten, large weight files symlinked (no time or disk spent)."""
    import shutil

    for f in src.rglob("*"):
        if not f.is_file():
            continue
        t = dst / f.relative_to(src)
        if t.exists() or t.is_symlink():
            continue
        t.parent.mkdir(parents=True, exist_ok=True)
        if f.stat().st_size < copy_below_mb * 1e6:
            shutil.copy2(f, t)
        else:
            t.symlink_to(f)
    return dst


def find_weights(root: str = "/kaggle/input") -> str | None:
    """The attached weights notebook's `checkpoints` folder (its mount depth varies on Kaggle)."""
    for depth in range(1, 5):
        hits = sorted(glob.glob(f"{root}/{'*/' * depth}checkpoints"))
        if hits:
            return hits[0]
    return None


def _acestep_handler():
    """Install ACE-Step 1.5 once per session and load the turbo DiT (no planner)."""
    global _HANDLER
    if _HANDLER is not None:
        return _HANDLER
    weights = find_weights()
    print(f"cached weights: {weights or 'none attached - ACE-Step downloads them to local disk'}")
    if weights:  # inputs are read-only, but ACE-Step rewrites its model code files on load
        writable = writable_mirror(Path(weights), Path("/kaggle/tmp/checkpoints"))
        os.environ.setdefault("ACESTEP_CHECKPOINTS_DIR", str(writable))
    repo = Path("/kaggle/tmp/ACE-Step-1.5")
    done = repo.parent / "acestep-installed"  # only written after a successful install
    if not done.exists():
        if not repo.exists():
            repo.mkdir(parents=True)
            for cmd in (["init", "-q"], ["remote", "add", "origin", ACESTEP_REPO],
                        ["fetch", "-q", "--depth", "1", "origin", ACESTEP_COMMIT],
                        ["checkout", "-q", "FETCH_HEAD"]):  # fmt: skip
                subprocess.run(["git", "-C", str(repo), *cmd], check=True)
        # Not `pip install -e`: the package says Python <3.13 (Kaggle has 3.13) and pins its own
        # torch. Use the repo from sys.path, keep Kaggle's torch, add only what generation needs.
        pip = [sys.executable, "-m", "pip", "install", "-q", *ACESTEP_DEPS]
        r = subprocess.run(pip, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"pip install failed:\n{(r.stderr or r.stdout)[-2000:]}")
        done.write_text("ok", encoding="utf-8")
    sys.path.insert(0, str(repo))
    from acestep.handler import AceStepHandler

    h = AceStepHandler()
    msg, ok = h.initialize_service(project_root=str(repo), config_path=DIT_MODEL, device="cuda")
    if not ok:  # ACE-Step returns its error instead of raising
        raise RuntimeError(f"ACE-Step could not load the model:\n{str(msg)[-2000:]}")
    _HANDLER = h
    return h


def acestep_generate(prompt: str, seed: int, seconds: float, out_dir: Path) -> Path:
    handler = _acestep_handler()  # installs ACE-Step first; only then can it be imported
    from acestep.inference import GenerationConfig, GenerationParams, generate_music

    params = GenerationParams(
        caption=prompt,
        lyrics="[Instrumental]",
        duration=seconds,
        seed=seed,
        inference_steps=8,
        thinking=False,  # planner LM off
    )
    config = GenerationConfig(batch_size=1, audio_format="wav", use_random_seed=False)
    result = generate_music(handler, None, params, config, save_dir=str(out_dir))
    if not getattr(result, "audios", None):
        detail = getattr(result, "error", None) or getattr(result, "status_message", "") or result
        raise RuntimeError(f"ACE-Step returned no audio: {str(detail)[-1500:]}")
    return Path(result.audios[0]["path"])


# ---------------------------------------------------------------- the job


def run(job: dict, out_dir: Path, gpu_check=real_gpu_check, generate=acestep_generate) -> dict:
    """Run every step; always returns (and writes) a manifest."""
    m = new_manifest(str(job.get("run_id", "unknown")))
    track = job.get("track_id")  # set in a batch: events name the track
    in_batch = track is not None
    t0 = time.time()
    try:
        prompt, seconds = job["music_prompt"], float(job["gen_seconds"])
        seed = int(job.get("seed", random.randint(1, 2**31 - 1)))
        speed, lufs = float(job.get("speed", 0.9)), float(job.get("target_lufs", -14.0))
        simulate = job.get("simulate")
        m["seed"], m["steps"]["job"] = seed, "ok"
    except (KeyError, TypeError, ValueError) as e:
        return _finish(_fail(m, "job", f"bad job.json: {e!r}"), out_dir, t0)

    if not in_batch:  # a batch checks the GPU once for all tracks
        emit("gpu_check", "running")
    try:
        if simulate == "no_gpu":
            raise RuntimeError("simulated: no GPU")
        m["gpu"], m["steps"]["gpu"] = gpu_check(), "ok"
    except Exception as e:  # noqa: BLE001
        if not in_batch:
            emit("gpu_check", "failed", error=e)
        return _finish(_fail(m, "gpu", f"{e}"), out_dir, t0)
    if not in_batch:
        emit("gpu_check", "done")

    raw, last_err = None, ""
    emit("music_gen", "running", track)
    for attempt in (1, 2):  # retry once with the next seed
        m["attempts"] = attempt
        try:
            if simulate == "music_error":
                raise RuntimeError("simulated: music generation error")
            tg = time.time()
            raw = generate(prompt, seed + attempt - 1, seconds, out_dir / "raw")
            m["timings_s"]["music_gen"] = round(time.time() - tg, 1)
            m["seed"] = seed + attempt - 1
            break
        except Exception:  # noqa: BLE001
            last_err = traceback.format_exc()
    if raw is None:
        emit("music_gen", "failed", track, last_err)
        return _finish(_fail(m, "music_gen", last_err), out_dir, t0)
    m["steps"]["music_gen"] = "ok"
    emit("music_gen", "done", track)

    emit("audio_fx", "running", track)
    try:
        music = process(Path(raw), out_dir / "music.wav", speed=speed, target_lufs=lufs)
        m["steps"]["audio_fx"], m["output"] = "ok", music.name
    except Exception as e:  # noqa: BLE001  (ffprobe missing/timeout, bad loudnorm JSON, ...)
        detail = str(e) if isinstance(e, AudioFxError) else traceback.format_exc()
        emit("audio_fx", "failed", track, detail)
        return _finish(_fail(m, "audio_fx", detail), out_dir, t0)
    emit("audio_fx", "done", track)

    emit("validate", "running", track)
    try:
        flags = validate(music, target_lufs=lufs)
    except Exception as e:  # noqa: BLE001
        detail = str(e) if isinstance(e, AudioFxError) else traceback.format_exc()
        emit("validate", "failed", track, detail)
        return _finish(_fail(m, "validate", detail), out_dir, t0)
    m["flags"] = flags
    bad = [k for k in ("length_ok", "not_silent", "loudness_ok") if not flags[k]]
    if bad:
        emit("validate", "failed", track, f"checks failed: {', '.join(bad)}")
        return _finish(_fail(m, "validate", f"checks failed: {', '.join(bad)}"), out_dir, t0)
    m["steps"]["validate"], m["ok"] = "ok", True
    emit("validate", "done", track)
    return _finish(m, out_dir, t0)


def run_batch(batch: dict, out_dir: Path, gpu_check=real_gpu_check,
              generate=acestep_generate) -> dict:  # fmt: skip
    """Pool refill: several tracks in one Kaggle session (start-up and queue wait paid once).

    Each track gets its own folder `<out_dir>/<track_id>/` with music.wav + manifest.json (the
    single-track format); one bad track never stops the others. Writes `batch.json` listing them.
    """
    t0 = time.time()
    summary: dict = {"run_id": str(batch.get("run_id", "unknown")), "tracks": [], "gpu": None}
    tracks = batch.get("tracks") or []
    gpu_info, gpu_err = None, None
    emit("gpu_check", "running")
    try:
        gpu_info = gpu_check()
        emit("gpu_check", "done")
    except Exception as e:  # noqa: BLE001
        gpu_err = str(e)
        emit("gpu_check", "failed", error=gpu_err)
    summary["gpu"] = gpu_info

    def cached_gpu() -> dict:
        if gpu_err:
            raise RuntimeError(gpu_err)
        return gpu_info

    for t in tracks:
        tid = str(t.get("track_id") or "")
        if not tid or "/" in tid or tid.startswith("."):
            summary["tracks"].append({"track_id": tid, "ok": False, "failed_stage": "job",
                                      "error": "bad track_id"})  # fmt: skip
            continue
        try:  # one track must never take the whole batch (and batch.json) down
            m = run({**t, "run_id": tid, "track_id": tid}, out_dir / tid, gpu_check=cached_gpu,
                    generate=generate)  # fmt: skip
        except Exception:  # noqa: BLE001
            m = _fail(new_manifest(tid), "music_gen", traceback.format_exc())
            write_manifest(m, out_dir / tid)
        summary["tracks"].append({"track_id": tid, "mood": t.get("mood"), "ok": m["ok"],
                                  "failed_stage": m["failed_stage"]})  # fmt: skip
    summary["timings_s"] = {"total": round(time.time() - t0, 1)}
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "batch.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False),
                                        encoding="utf-8")  # fmt: skip
    return summary


def _finish(m: dict, out_dir: Path, t0: float) -> dict:
    m["timings_s"]["total"] = round(time.time() - t0, 1)
    if m["flags"] and m["flags"].get("loudness_lufs") == float("-inf"):
        m["flags"]["loudness_lufs"] = None  # JSON has no -inf
    write_manifest(m, out_dir)
    return m


def load_job() -> dict:
    env = os.environ.get("TAMILY_JOB")  # local runs: path to a job.json
    if env:
        return json.loads(Path(env).read_text(encoding="utf-8"))
    if EMBEDDED_JOB is None:
        raise ValueError("no job: EMBEDDED_JOB is empty and TAMILY_JOB is not set")
    return json.loads(EMBEDDED_JOB)


def main() -> int:
    out_dir = Path(os.environ.get("TAMILY_OUT", "/kaggle/working"))
    try:
        job = load_job()
    except Exception as e:  # noqa: BLE001
        m = _fail(new_manifest("unknown"), "job", f"cannot read the job: {e!r}")
        write_manifest(m, out_dir)
        print(json.dumps(m, indent=2))
        return 1
    if "tracks" in job:  # pool refill batch
        b = run_batch(job, out_dir)
        print(json.dumps(b, indent=2, ensure_ascii=False))
        return 0 if any(t["ok"] for t in b["tracks"]) else 1
    m = run(job, out_dir)  # one live track
    print(json.dumps(m, indent=2, ensure_ascii=False))
    return 0 if m["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
