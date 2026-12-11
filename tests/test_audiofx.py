"""Phase 2: audio FX (slow, reverb, low-pass, -14 LUFS) and validation flags."""

from __future__ import annotations

import subprocess

import pytest

from tests.conftest import needs_ffmpeg
from tools.audiofx import AudioFxError, process, validate

pytestmark = needs_ffmpeg


def _tone(path, seconds: float, volume: float = 0.2, src: str = "sine=frequency=330"):
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", f"{src}:sample_rate=44100:duration={seconds}",
         "-af", f"volume={volume}", str(path)],
        check=True, capture_output=True,
    )  # fmt: skip
    return path


def test_process_slows_and_normalises(tmp_path):
    src = _tone(tmp_path / "gen.wav", 18)
    out = process(src, tmp_path / "music.wav")
    flags = validate(out)
    assert flags["duration_s"] == pytest.approx(18 / 0.9, abs=0.2)  # ~20 s
    assert flags["loudness_lufs"] == pytest.approx(-14.0, abs=1.0)
    assert flags["length_ok"] and flags["not_silent"] and flags["loudness_ok"]


def test_silent_track_is_flagged(tmp_path):
    src = _tone(tmp_path / "silent.wav", 18, volume=0)
    flags = validate(src)
    assert flags["not_silent"] is False
    assert flags["loudness_ok"] is False


def test_short_track_is_flagged(tmp_path):
    out = process(_tone(tmp_path / "short.wav", 8), tmp_path / "music.wav")
    flags = validate(out)
    assert flags["length_ok"] is False


def test_missing_input_is_an_error(tmp_path):
    with pytest.raises(AudioFxError) as e:
        process(tmp_path / "nope.wav", tmp_path / "out.wav")
    assert e.value.stage == "audio_fx"
