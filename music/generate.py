"""One Tamily music track on the laptop GPU (brief §7). Runs INSIDE the ACE-Step venv:

    cd ~/.tamily-music/ACE-Step-1.5
    .venv/bin/python <repo>/music/generate.py job.json OUT_DIR

job.json -> GPU check -> ACE-Step 1.5 turbo (planner LM off, instrumental; retry once with the
next seed) -> audio FX (tools/audiofx.py) -> validate -> OUT_DIR/music.wav + manifest.json.
Every outcome writes manifest.json; a failed step marks `failed_stage` and stops. Step events go
to stdout as `TAMILY_EVENT {json}` lines (music/runner.py relays them). Prompts describe sound
only (hard rule 3). Started by music/runner.py as its own process, so the GPU is freed on exit.
"""

from __future__ import annotations

import json
import re
import sys
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from tools.audiofx import AudioFxError, process, validate  # noqa: E402

STEPS = ("job", "gpu", "music_gen", "audio_fx", "validate")
EVENT_PREFIX = "TAMILY_EVENT "
JOB_KEYS = ("run_id", "prompt", "seed", "gen_seconds", "steps", "shift", "model", "offload_to_cpu",
            "offload_dit_to_cpu", "quantization", "speed", "target_lufs")  # fmt: skip


def split_bpm(prompt: str) -> tuple[str, int | None]:
    """'flute, 62 BPM, no vocals' -> ('flute, no vocals', 62): ACE-Step takes the tempo as its own
    setting, not in the text (its Tutorial.md). History keeps the whole prompt."""
    m = re.search(r",?\s*\b(\d{2,3})\s*BPM\b", prompt, re.IGNORECASE)
    if not m or not 30 <= int(m[1]) <= 300:
        return prompt, None
    return (prompt[: m.start()] + prompt[m.end() :]).strip(" ,"), int(m[1])


class ModelLoadError(RuntimeError):
    """The model itself would not load: retrying with another seed cannot help."""


def emit(stage: str, status: str, error: str | None = None) -> None:
    ev = {"stage": stage, "status": status, "t": round(time.time(), 1)}
    if error:
        ev["error"] = str(error)[-1500:]
    print(EVENT_PREFIX + json.dumps(ev, ensure_ascii=False), flush=True)


def new_manifest(run_id: str) -> dict:
    return {"run_id": run_id, "ok": False, "failed_stage": None, "error": None,
            "steps": {s: "pending" for s in STEPS}, "attempts": 0, "seed": None, "gpu": None,
            "flags": None, "output": None, "timings_s": {}, "peak_gpu_gb": None,
            "prompt": None}  # fmt: skip


def write_manifest(m: dict, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    if m["flags"] and m["flags"].get("loudness_lufs") == float("-inf"):
        m["flags"]["loudness_lufs"] = None  # JSON has no -inf
    p = out_dir / "manifest.json"
    p.write_text(json.dumps(m, indent=2, ensure_ascii=False), encoding="utf-8")
    return p


def _fail(m: dict, stage: str, error: str) -> dict:
    m["steps"][stage], m["failed_stage"] = "failed", stage
    m["error"], m["ok"] = error[-4000:], False
    for s in STEPS:
        if m["steps"][s] == "pending":
            m["steps"][s] = "skipped"
    return m


# ---------------------------------------------------------------- real GPU + model


def real_gpu_check() -> dict:
    import torch

    if not torch.cuda.is_available():
        raise RuntimeError("no GPU: CUDA is not available (NVIDIA driver / WSL GPU support)")
    props = torch.cuda.get_device_properties(0)
    torch.cuda.reset_peak_memory_stats()
    return {"name": props.name, "vram_gb": round(props.total_memory / 2**30, 1)}


def peak_gpu_gb() -> float | None:
    try:
        import torch

        return round(torch.cuda.max_memory_allocated() / 2**30, 2)
    except Exception:  # noqa: BLE001
        return None


class AceStep:
    """Loads ACE-Step once (on the first track) from the current folder (the ACE-Step repo)."""

    def __init__(self, job: dict):
        self.job, self.handler = job, None

    def _load(self):
        repo = Path.cwd()
        sys.path.insert(0, str(repo))
        from acestep import model_downloader

        # Planner LM off (hard rule 3): never required, never downloaded, never loaded.
        model_downloader.MAIN_MODEL_COMPONENTS[:] = [
            c for c in model_downloader.MAIN_MODEL_COMPONENTS if "-lm-" not in c
        ]
        from acestep.handler import AceStepHandler

        h = AceStepHandler()
        msg, ok = h.initialize_service(
            project_root=str(repo), config_path=self.job["model"], device="cuda",
            offload_to_cpu=bool(self.job["offload_to_cpu"]),
            offload_dit_to_cpu=bool(self.job["offload_dit_to_cpu"]),
            quantization=self.job["quantization"],
        )  # fmt: skip
        if not ok:  # ACE-Step returns its error instead of raising
            raise ModelLoadError(f"ACE-Step could not load the model:\n{str(msg)[-1000:]}")
        self.handler = h

    def __call__(self, prompt: str, seed: int, seconds: float, out_dir: Path) -> Path:
        if self.handler is None:
            try:
                self._load()
            except ModelLoadError:
                raise
            except Exception as e:  # import errors, missing files, ...
                raise ModelLoadError(f"ACE-Step could not load the model:\n{str(e)[-1000:]}") from e
        from acestep.inference import GenerationConfig, GenerationParams, generate_music

        caption, bpm = split_bpm(prompt)
        params = GenerationParams(caption=caption, bpm=bpm, shift=float(self.job["shift"]),
                                  lyrics="[Instrumental]", duration=seconds, seed=seed,
                                  inference_steps=int(self.job["steps"]),
                                  thinking=False)  # fmt: skip
        config = GenerationConfig(batch_size=1, audio_format="wav", use_random_seed=False)
        result = generate_music(self.handler, None, params, config, save_dir=str(out_dir))
        if not getattr(result, "audios", None):
            detail = getattr(result, "error", None) or getattr(result, "status_message", "")
            raise RuntimeError(f"ACE-Step returned no audio: {str(detail or result)[-1500:]}")
        return Path(result.audios[0]["path"])


# ---------------------------------------------------------------- the job


def run(job: dict, out_dir: Path, gpu_check=real_gpu_check, generate=None) -> dict:
    """Run every step; always returns (and writes) a manifest."""
    m = new_manifest(str(job.get("run_id", "unknown")))
    t0 = time.time()

    def finish(m: dict) -> dict:
        m["timings_s"]["total"] = round(time.time() - t0, 1)
        if gpu_check is real_gpu_check:
            m["peak_gpu_gb"] = peak_gpu_gb()
        write_manifest(m, out_dir)
        return m

    try:
        missing = [k for k in JOB_KEYS if k not in job]
        if missing:
            raise KeyError(", ".join(missing))
        prompt, seconds, seed = str(job["prompt"]), float(job["gen_seconds"]), int(job["seed"])
        speed, lufs = float(job["speed"]), float(job["target_lufs"])
        simulate = job.get("simulate")
        m["seed"], m["prompt"], m["steps"]["job"] = seed, prompt, "ok"
    except (KeyError, TypeError, ValueError) as e:
        return finish(_fail(m, "job", f"bad job.json: {e!r}"))
    generate = generate or AceStep(job)

    emit("gpu_check", "running")
    try:
        if simulate == "no_gpu":
            raise RuntimeError("no GPU: CUDA is not available (simulated)")
        m["gpu"], m["steps"]["gpu"] = gpu_check(), "ok"
    except Exception as e:  # noqa: BLE001
        emit("gpu_check", "failed", str(e))
        return finish(_fail(m, "gpu", str(e)))
    emit("gpu_check", "done")

    raw, last_err = None, ""
    emit("music_gen", "running")
    for attempt in (1, 2):  # retry once with the next seed
        m["attempts"] = attempt
        try:
            if simulate == "music_error":
                raise RuntimeError("simulated: music generation error")
            if simulate == "oom":
                raise RuntimeError("CUDA out of memory (simulated)")
            tg = time.time()
            raw = generate(prompt, seed + attempt - 1, seconds, out_dir / "raw")
            m["timings_s"]["music_gen"] = round(time.time() - tg, 1)
            m["seed"] = seed + attempt - 1
            break
        except ModelLoadError as e:  # another seed cannot help: report the model's own message
            last_err = str(e)
            break
        except Exception:  # noqa: BLE001
            last_err = traceback.format_exc()
    if raw is None:
        emit("music_gen", "failed", last_err)
        return finish(_fail(m, "music_gen", last_err))
    m["steps"]["music_gen"] = "ok"
    emit("music_gen", "done")

    emit("audio_fx", "running")
    try:
        music = process(Path(raw), out_dir / "music.wav", speed=speed, target_lufs=lufs)
        m["steps"]["audio_fx"], m["output"] = "ok", music.name
    except Exception as e:  # noqa: BLE001
        detail = str(e) if isinstance(e, AudioFxError) else traceback.format_exc()
        emit("audio_fx", "failed", detail)
        return finish(_fail(m, "audio_fx", detail))
    emit("audio_fx", "done")

    emit("validate", "running")
    try:
        flags = validate(music, target_lufs=lufs)
    except Exception as e:  # noqa: BLE001
        detail = str(e) if isinstance(e, AudioFxError) else traceback.format_exc()
        emit("validate", "failed", detail)
        return finish(_fail(m, "validate", detail))
    m["flags"] = flags
    bad = [k for k in ("length_ok", "not_silent", "loudness_ok") if not flags[k]]
    if bad:
        emit("validate", "failed", f"checks failed: {', '.join(bad)}")
        return finish(_fail(m, "validate", f"checks failed: {', '.join(bad)}"))
    m["steps"]["validate"], m["ok"] = "ok", True
    emit("validate", "done")
    return finish(m)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        print("usage: generate.py job.json OUT_DIR", file=sys.stderr)
        return 2
    out_dir = Path(argv[1])
    try:
        job = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        write_manifest(_fail(new_manifest("unknown"), "job", f"cannot read the job: {e!r}"),
                       out_dir)  # fmt: skip
        return 1
    m = run(job, out_dir)
    return 0 if m["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
