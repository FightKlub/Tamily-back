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


def _tone_then_silence(path, tone_s: float, silence_s: float, gap_at: float | None = None):
    """Tone of tone_s seconds followed by silence; or, with gap_at, a silent gap inside."""
    if gap_at is None:
        af = f"volume=0.2,apad=pad_dur={silence_s}"
    else:
        af = f"volume='if(between(t,{gap_at},{gap_at + silence_s}),0,0.2)':eval=frame"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i",
         f"sine=frequency=330:sample_rate=44100:duration={tone_s}", "-af", af, str(path)],
        check=True, capture_output=True,
    )  # fmt: skip
    return path


def test_silent_ending_after_15s_is_fine(tmp_path):
    # real run 06: ACE-Step ended the piece naturally, silence only after 16.35 s
    flags = validate(_tone_then_silence(tmp_path / "end.wav", 16.4, 3.7))
    assert flags["silence_s"] > 3 and flags["silence_in_short_s"] == 0
    assert flags["not_silent"] is True


def test_silent_gap_inside_the_short_is_flagged(tmp_path):
    flags = validate(_tone_then_silence(tmp_path / "gap.wav", 20, 3.0, gap_at=6))
    assert flags["silence_in_short_s"] == pytest.approx(3.0, abs=0.2)
    assert flags["not_silent"] is False


def test_silence_starting_before_15s_counts_only_up_to_15s(tmp_path):
    flags = validate(_tone_then_silence(tmp_path / "late.wav", 13, 7))
    assert flags["silence_in_short_s"] == pytest.approx(2.0, abs=0.2)
    assert flags["not_silent"] is False


def test_short_track_is_flagged(tmp_path):
    out = process(_tone(tmp_path / "short.wav", 8), tmp_path / "music.wav")
    flags = validate(out)
    assert flags["length_ok"] is False


def test_missing_input_is_an_error(tmp_path):
    with pytest.raises(AudioFxError) as e:
        process(tmp_path / "nope.wav", tmp_path / "out.wav")
    assert e.value.stage == "audio_fx"


def test_peaky_track_still_reaches_target_loudness(tmp_path):
    # real refill 13 Dec: plucked tracks came out at -15.0/-15.1 LUFS (peaks capped the gain)
    src = tmp_path / "peaky.wav"
    expr = "0.02*sin(2*PI*330*t)+0.9*lt(mod(t\\,0.75)\\,0.003)"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", f"aevalsrc={expr}:s=44100:d=18", str(src)],
        check=True, capture_output=True,
    )  # fmt: skip
    flags = validate(process(src, tmp_path / "music.wav"))
    assert flags["loudness_lufs"] == pytest.approx(-14.0, abs=0.5)
    assert flags["loudness_ok"]
