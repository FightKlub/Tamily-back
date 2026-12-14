"""Critic (Phase 4 slice 3): a good Short passes; each fault is found and routed
(render -> Render; music / colour -> Asset resolver). Needs ffmpeg + tesseract + raqm (WSL/CI)."""

from __future__ import annotations

import copy
import subprocess
from dataclasses import replace

import pytest

from tests.conftest import needs_ffmpeg, needs_raqm, needs_tesseract
from tools.background import make_background
from tools.critic import critic
from tools.render import RenderJob, render

pytestmark = [needs_raqm, needs_ffmpeg, needs_tesseract]
HEX = "#B5653B"


def _ff(*args):
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", *args], check=True)


@pytest.fixture(scope="module")
def music(tmp_path_factory):
    """20 s synthetic tone (not music) at about -14 LUFS, like a processed pool track."""
    out = tmp_path_factory.mktemp("m") / "tone.wav"
    _ff("-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=20",
        "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-ar", "48000", str(out))  # fmt: skip
    return out


@pytest.fixture(scope="module")
def good(tmp_path_factory, styles, sample_texts, music):
    out = tmp_path_factory.mktemp("good") / "short.mp4"
    render(RenderJob(sample_texts, "centered_serif", HEX, music, out), styles)
    return out


def _fixes(faults):
    return {(f["check"], f["fix"]) for f in faults}


def test_good_short_passes(good, styles, sample_texts):
    assert critic(good, sample_texts, "centered_serif", HEX, styles) == []


def test_wrong_length_is_a_render_fault(good, styles, sample_texts, tmp_path):
    short = tmp_path / "short10.mp4"
    _ff("-i", str(good), "-t", "10", "-c", "copy", str(short))
    assert ("length", "render") in _fixes(critic(short, sample_texts, "centered_serif", HEX,
                                                 styles))  # fmt: skip


def test_silent_music_is_a_music_fault(good, styles, sample_texts, tmp_path):
    out = tmp_path / "silent.mp4"
    _ff("-i", str(good), "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-map", "0:v",
        "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-t", "15", str(out))  # fmt: skip
    assert ("silence", "music") in _fixes(critic(out, sample_texts, "centered_serif", HEX, styles))


def test_wrong_colour_is_a_colour_fault(good, styles, sample_texts):
    faults = critic(good, sample_texts, "centered_serif", "#8A9A7B", styles)
    assert ("background", "colour") in _fixes(faults)


def test_missing_text_is_a_render_fault(styles, sample_texts, music, tmp_path):
    bg = make_background(HEX, tmp_path / "bg.mp4", styles)
    out = tmp_path / "notext.mp4"
    _ff("-i", str(bg), "-i", str(music), "-map", "0:v", "-map", "1:a", "-c:v", "copy",
        "-c:a", "aac", "-t", "15", str(out))  # fmt: skip
    faults = critic(out, sample_texts, "centered_serif", HEX, styles)
    assert {"ocr_quote", "ocr_translation"} <= {f["check"] for f in faults}
    assert all(f["fix"] == "render" for f in faults if f["check"].startswith("ocr_"))


def test_channel_handle_is_a_render_fault(styles, sample_texts, music, tmp_path):
    texts = replace(sample_texts, translation="Follow @tamily for more")
    out = tmp_path / "handle.mp4"
    render(RenderJob(texts, "centered_serif", HEX, music, out), styles)
    assert ("channel_name", "render") in _fixes(critic(out, texts, "centered_serif", HEX, styles))


def test_text_below_centre_is_a_render_fault(styles, sample_texts, music, tmp_path):
    """Measured on the video itself: a Short whose text was drawn low fails, even though the
    layout the Critic is told about is the normal one."""
    low = copy.deepcopy(styles)
    low["layouts"]["centered_serif"]["block_center_y"] = 0.56
    out = tmp_path / "low.mp4"
    render(RenderJob(sample_texts, "centered_serif", HEX, music, out), low)
    assert ("position", "render") in _fixes(critic(out, sample_texts, "centered_serif", HEX,
                                                   styles))  # fmt: skip


def test_author_not_in_tamil_script(good, styles, sample_texts):
    texts = replace(sample_texts, author_ta="Kaniyan")
    assert ("author", "render") in _fixes(critic(good, texts, "centered_serif", HEX, styles))


def test_simulated_faults(good, styles, sample_texts):
    f = critic(good, sample_texts, "centered_serif", HEX, styles, simulate="critic_render_once")
    assert ("simulated", "render") in _fixes(f)
    assert critic(good, sample_texts, "centered_serif", HEX, styles,
                  simulate="critic_render_once", attempt=1) == []  # fmt: skip
    f = critic(good, sample_texts, "centered_serif", HEX, styles, simulate="critic_asset",
               attempt=3)  # fmt: skip
    assert ("simulated", "music") in _fixes(f)
