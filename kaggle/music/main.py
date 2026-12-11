"""Tamily music notebook (Kaggle, free T4). Brief §7.2.

job.json -> GPU check -> ACE-Step 1.5 turbo (planner OFF, instrumental, 18 s; retry once) ->
audio FX (0.9x, reverb, low-pass, -14 LUFS) -> validate -> music.wav + manifest.json.

Every outcome writes manifest.json; a failed step marks `failed_stage` and stops. Prompts describe
sound only (hard rule 3). No secrets are used here: per-run data comes in through job.json.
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

STEPS = ("job", "gpu", "music_gen", "audio_fx", "validate")
ACESTEP_REPO = "https://github.com/ace-step/ACE-Step-1.5.git"
DIT_MODEL = "acestep-v15-turbo"  # MIT; planner LM deliberately not loaded (licence)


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


def _acestep_handler():
    """Install ACE-Step 1.5 once per session and load the turbo DiT (no planner)."""
    global _HANDLER
    if _HANDLER is not None:
        return _HANDLER
    weights = sorted(glob.glob("/kaggle/input/*/checkpoints"))
    if weights:
        os.environ.setdefault("ACESTEP_CHECKPOINTS_DIR", weights[0])
    repo = Path("/kaggle/tmp/ACE-Step-1.5")
    if not repo.exists():
        subprocess.run(["git", "clone", "--depth", "1", ACESTEP_REPO, str(repo)], check=True)
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-e", str(repo)], check=True)
    sys.path.insert(0, str(repo))
    from acestep.handler import AceStepHandler

    h = AceStepHandler()
    h.initialize_service(project_root=str(repo), config_path=DIT_MODEL, device="cuda")
    _HANDLER = h
    return h


def acestep_generate(prompt: str, seed: int, seconds: float, out_dir: Path) -> Path:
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
    result = generate_music(_acestep_handler(), None, params, config, save_dir=str(out_dir))
    return Path(result.audios[0]["path"])


# ---------------------------------------------------------------- the job


def run(job: dict, out_dir: Path, gpu_check=real_gpu_check, generate=acestep_generate) -> dict:
    """Run every step; always returns (and writes) a manifest."""
    m = new_manifest(str(job.get("run_id", "unknown")))
    t0 = time.time()
    try:
        prompt, seconds = job["music_prompt"], float(job["gen_seconds"])
        seed = int(job.get("seed", random.randint(1, 2**31 - 1)))
        speed, lufs = float(job.get("speed", 0.9)), float(job.get("target_lufs", -14.0))
        simulate = job.get("simulate")
        m["seed"], m["steps"]["job"] = seed, "ok"
    except (KeyError, TypeError, ValueError) as e:
        return _finish(_fail(m, "job", f"bad job.json: {e!r}"), out_dir, t0)

    try:
        if simulate == "no_gpu":
            raise RuntimeError("simulated: no GPU")
        m["gpu"], m["steps"]["gpu"] = gpu_check(), "ok"
    except Exception as e:  # noqa: BLE001
        return _finish(_fail(m, "gpu", f"{e}"), out_dir, t0)

    raw, last_err = None, ""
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
        return _finish(_fail(m, "music_gen", last_err), out_dir, t0)
    m["steps"]["music_gen"] = "ok"

    try:
        music = process(Path(raw), out_dir / "music.wav", speed=speed, target_lufs=lufs)
        m["steps"]["audio_fx"], m["output"] = "ok", music.name
    except AudioFxError as e:
        return _finish(_fail(m, "audio_fx", str(e)), out_dir, t0)

    try:
        flags = validate(music, target_lufs=lufs)
    except AudioFxError as e:
        return _finish(_fail(m, "validate", str(e)), out_dir, t0)
    m["flags"] = flags
    bad = [k for k in ("length_ok", "not_silent", "loudness_ok") if not flags[k]]
    if bad:
        return _finish(_fail(m, "validate", f"checks failed: {', '.join(bad)}"), out_dir, t0)
    m["steps"]["validate"], m["ok"] = "ok", True
    return _finish(m, out_dir, t0)


def _finish(m: dict, out_dir: Path, t0: float) -> dict:
    m["timings_s"]["total"] = round(time.time() - t0, 1)
    if m["flags"] and m["flags"].get("loudness_lufs") == float("-inf"):
        m["flags"]["loudness_lufs"] = None  # JSON has no -inf
    write_manifest(m, out_dir)
    return m


def find_job() -> Path:
    env = os.environ.get("TAMILY_JOB")
    if env:
        return Path(env)
    hits = sorted(glob.glob("/kaggle/input/*/job.json"))
    if not hits:
        raise FileNotFoundError("job.json not found in /kaggle/input/*/")
    return Path(hits[0])


def main() -> int:
    out_dir = Path(os.environ.get("TAMILY_OUT", "/kaggle/working"))
    try:
        job = json.loads(find_job().read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        m = _fail(new_manifest("unknown"), "job", f"cannot read job.json: {e!r}")
        write_manifest(m, out_dir)
        print(json.dumps(m, indent=2))
        return 1
    m = run(job, out_dir)
    print(json.dumps(m, indent=2, ensure_ascii=False))
    return 0 if m["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
