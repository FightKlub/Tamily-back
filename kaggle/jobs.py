"""Build job.json for one Kaggle music run (brief §10.2: prompts, seed, durations)."""

from __future__ import annotations

import json
import secrets
from pathlib import Path

from tools.validate_config import named_artists

GEN_SECONDS = 18.0
SPEED = 0.9
TARGET_LUFS = -14.0
SIMULATIONS = (None, "no_gpu", "music_error")


def make_job(run_id: str, music_prompt: str, seed: int | None = None,
             simulate: str | None = None) -> dict:  # fmt: skip
    if not music_prompt.strip():
        raise ValueError("music prompt is empty")
    names = named_artists(music_prompt)
    if names:  # hard rule 3: describe the sound, never an artist or song
        raise ValueError(f"music prompt names {', '.join(names)}")
    if simulate not in SIMULATIONS:
        raise ValueError(f"simulate must be one of {SIMULATIONS}")
    job = {
        "run_id": run_id,
        "music_prompt": music_prompt,
        "seed": seed if seed is not None else secrets.randbelow(2**31 - 2) + 1,
        "gen_seconds": GEN_SECONDS,
        "speed": SPEED,
        "target_lufs": TARGET_LUFS,
    }
    if simulate:
        job["simulate"] = simulate
    return job


def make_batch(run_id: str, tracks: list[dict]) -> dict:
    """Pool refill job: several tracks, each like make_job's output plus `track_id` and `mood`."""
    if not tracks:
        raise ValueError("batch has no tracks")
    out, seen = [], set()
    for t in tracks:
        tid = t["track_id"]
        if tid in seen:
            raise ValueError(f"duplicate track_id {tid}")
        seen.add(tid)
        job = make_job(tid, t["music_prompt"], t.get("seed"), t.get("simulate"))
        job.pop("run_id")
        out.append({"track_id": tid, "mood": t["mood"], **job})
    return {"run_id": run_id, "tracks": out}


def write_job(job: dict, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / "job.json"
    p.write_text(json.dumps(job, indent=2, ensure_ascii=False), encoding="utf-8")
    return p
