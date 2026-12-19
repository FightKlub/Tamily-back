"""The real agent for the browser tests, with only Gemini (--fake-llm) and the 2.5-minute music
step replaced: a test tone with the same step events. Everything else is real."""

import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, os.getcwd())

from agent import run  # noqa: E402
from music import runner  # noqa: E402

real = runner.make_track


def tone(prompt, seed, out_dir, settings, run_id, on_event=lambda ev: None, simulate=None, **kw):
    if simulate:
        return real(prompt, seed, out_dir, settings, run_id, on_event=on_event,
                    simulate=simulate, **kw)  # fmt: skip
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for stage, secs in [("gpu_check", 1), ("music_gen", 8), ("audio_fx", 1), ("validate", 0.5)]:
        for status in ("running", "done"):
            now = datetime.now(UTC).isoformat(timespec="seconds")
            on_event({"stage": stage, "status": status, "at": now,
                      "started" if status == "running" else "ended": now})  # fmt: skip
            time.sleep(secs if status == "running" else 0)
    wav = out_dir / "music.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                    "sine=frequency=220:sample_rate=48000:duration=20", "-af", "volume=2.55",
                    str(wav)], check=True)  # fmt: skip
    return wav, {"seed": seed, "timings_s": {"total": 10}, "peak_gpu_gb": 0}


runner.make_track = tone
sys.exit(run.main([*sys.argv[1:], "--fake-llm"]))
