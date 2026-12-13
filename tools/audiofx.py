"""Audio FX + validation for our own generated track (brief §3.3, §7.2).

Slow-down (~0.9x, pitch and tempo together), gentle reverb, low-pass, loudness-normalise to
-14 LUFS; then validate length, silence and loudness. FFmpeg + the standard library only, so the
same file runs inside the Kaggle notebook (it is inlined by kaggle/build_kernel.py).
Applied only to music we generated ourselves (never to existing songs: hard rule 3).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

OUT_RATE = 48000
REVERB = "aecho=0.8:0.6:60|130:0.22|0.12"  # short, soft room
LOWPASS_HZ = 7000


class AudioFxError(Exception):
    def __init__(self, stage: str, detail: str):
        self.stage = stage
        self.detail = detail
        super().__init__(f"[{stage}] {detail}")


def _ffmpeg() -> str:
    path = shutil.which("ffmpeg")
    if path is None:
        raise AudioFxError("audio_fx", "ffmpeg not found")
    return path


def _run(cmd: list[str], stage: str = "audio_fx", timeout: int = 300) -> str:
    try:
        p = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout,
        )  # fmt: skip
    except subprocess.TimeoutExpired as e:
        raise AudioFxError(stage, f"timed out after {timeout} s") from e
    if p.returncode != 0:
        tail = "\n".join((p.stderr or "").strip().splitlines()[-30:])
        raise AudioFxError(stage, tail or "ffmpeg failed")
    return p.stderr


def _sample_rate(path: Path) -> int:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
         "stream=sample_rate", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    try:
        return int(out.stdout.strip().splitlines()[0])
    except (ValueError, IndexError) as e:
        raise AudioFxError("audio_fx", f"cannot read sample rate of {path}") from e


def _loudnorm_json(stderr: str) -> dict:
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", stderr, re.S)
    if not m:
        raise AudioFxError("audio_fx", "loudnorm measurement missing")
    return json.loads(m.group(0))


def process(src: Path, dst: Path, speed: float = 0.9, target_lufs: float = -14.0) -> Path:
    """src (our generated WAV) -> dst: slowed, reverb, low-pass, -14 LUFS, 48 kHz stereo."""
    if not src.is_file():
        raise AudioFxError("audio_fx", f"input not found: {src}")
    sr = _sample_rate(src)
    pre = (
        f"asetrate={round(sr * speed)},aresample={OUT_RATE},{REVERB},"
        f"lowpass=f={LOWPASS_HZ},aformat=channel_layouts=stereo"
    )
    norm = f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11"
    # pass 1: measure
    err = _run([_ffmpeg(), "-hide_banner", "-nostats", "-i", str(src),
                "-af", f"{pre},{norm}:print_format=json", "-f", "null", "-"])  # fmt: skip
    m = _loudnorm_json(err)
    # pass 2: apply with the measured values (linear = no pumping)
    second = (
        f"{norm}:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
        f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:"
        f"offset={m['target_offset']}:linear=true"
    )
    dst.parent.mkdir(parents=True, exist_ok=True)
    chain = f"{pre},{second},aresample={OUT_RATE}"
    _run([_ffmpeg(), "-hide_banner", "-nostats", "-y", "-i", str(src),
          "-af", chain, "-c:a", "pcm_s16le", str(dst)])  # fmt: skip
    _correct_loudness(dst, target_lufs)
    return dst


LIMIT = 0.84  # ~ -1.5 dBFS peak ceiling for the final gain step
MAX_BOOST_DB = 12.0  # beyond this the track is really too quiet: let validate flag it


def _integrated_lufs(path: Path) -> float:
    err = _run([_ffmpeg(), "-hide_banner", "-nostats", "-i", str(path),
                "-af", "ebur128", "-f", "null", "-"], stage="audio_fx")  # fmt: skip
    found = re.findall(r"I:\s+(-?[\d.]+|-inf) LUFS", err)
    return float(found[-1]) if found and found[-1] != "-inf" else float("-inf")


def _correct_loudness(path: Path, target_lufs: float, tol: float = 0.5) -> None:
    """Linear loudnorm cannot add gain past the true-peak ceiling, so peaky (plucked) tracks
    land too quiet. Add the missing gain with a soft limiter keeping peaks under the ceiling;
    at most 3 rounds (the limiter eats a little of each boost)."""
    for _ in range(3):
        lufs = _integrated_lufs(path)
        if lufs == float("-inf") or abs(lufs - target_lufs) <= tol:
            return
        gain = min(target_lufs - lufs, MAX_BOOST_DB)  # never pump a near-silent track's noise
        tmp = path.with_suffix(".tmp.wav")
        _run([_ffmpeg(), "-hide_banner", "-nostats", "-y", "-i", str(path), "-af",
              f"volume={gain:.2f}dB,alimiter=limit={LIMIT}:level=false,aresample={OUT_RATE}",
              "-c:a", "pcm_s16le", str(tmp)])  # fmt: skip
        tmp.replace(path)


SHORT_SECONDS = 15.0  # the render tool keeps only the first 15 s


def _silence_within(err: str, until: float, duration: float) -> float:
    """Seconds of detected silence inside [0, until] (a trailing silence may have no end line)."""
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+(?:e[-+]?\d+)?)", err)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+(?:e[-+]?\d+)?)", err)]
    total = 0.0
    for i, a in enumerate(starts):
        b = ends[i] if i < len(ends) else duration
        total += max(0.0, min(b, until) - max(a, 0.0))
    return round(total, 3)


def measure(path: Path, used_seconds: float = SHORT_SECONDS) -> dict:
    """Duration (s), integrated loudness (LUFS), total silence (s, below -50 dB for >= 1 s) and
    the silence inside the part the Short uses (first `used_seconds`)."""
    err = _run([_ffmpeg(), "-hide_banner", "-nostats", "-i", str(path),
                "-af", "silencedetect=noise=-50dB:d=1,ebur128", "-f", "null", "-"],
               stage="validate")  # fmt: skip
    dur = [float(x) for x in re.findall(r"silence_duration: ([\d.]+(?:e[-+]?\d+)?)", err)]
    lufs_m = re.findall(r"I:\s+(-?[\d.]+|-inf) LUFS", err)
    lufs = float(lufs_m[-1]) if lufs_m and lufs_m[-1] != "-inf" else float("-inf")
    t = re.findall(r"time=(\d+):(\d+):([\d.]+)", err)
    p = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
         str(path)],
        capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    try:
        duration = float(p.stdout.strip())
    except ValueError:
        duration = 0.0 if not t else int(t[-1][0]) * 3600 + int(t[-1][1]) * 60 + float(t[-1][2])
    return {"duration_s": round(duration, 3), "loudness_lufs": lufs, "silence_s": sum(dur),
            "silence_in_short_s": _silence_within(err, used_seconds, duration)}  # fmt: skip


def validate(path: Path, min_seconds: float = 15.0, target_lufs: float = -14.0,
             tolerance: float = 1.0, max_silence_s: float = 1.0) -> dict:  # fmt: skip
    """Flags for the manifest: length_ok, not_silent, loudness_ok (+ the measured numbers).
    Silence after the first 15 s (a natural ending the render trims off) does not count."""
    m = measure(path, min_seconds)
    lufs = m["loudness_lufs"]
    return {
        **m,
        "length_ok": m["duration_s"] >= min_seconds,
        "not_silent": lufs != float("-inf") and m["silence_in_short_s"] <= max_silence_s,
        "loudness_ok": lufs != float("-inf") and abs(lufs - target_lufs) <= tolerance,
    }
