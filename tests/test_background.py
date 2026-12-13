"""Background generator + checker (Phase 3 slice 5). Brief test: "every background is a single
owner-list colour (frame sampling) with visible breathing". FFmpeg needed (WSL/CI)."""

from __future__ import annotations

import subprocess

import pytest

from tests.conftest import needs_ffmpeg
from tools import background as bg
from tools.errors import RenderError

RESOLVE = [("terracotta", "#B5653B"), ("Deep Teak", "#4E3B2C"), ("#c9ae8a", "#C9AE8A"),
           ("", None), (None, None)]  # fmt: skip


@pytest.mark.parametrize("value,want", RESOLVE)
def test_resolve_colour(styles, value, want):
    assert bg.resolve_colour(value, styles) == want


@pytest.mark.parametrize("value", ["plain terracotta brown", "#B5653", "blue", "#GGGGGG"])
def test_resolve_colour_rejects_free_text(styles, value):
    with pytest.raises(RenderError, match="colour name from the list"):
        bg.resolve_colour(value, styles)


@needs_ffmpeg
@pytest.mark.parametrize("name", ["terracotta", "burnt umber", "ochre", "olive", "clay",
                                  "sandstone", "sage", "deep teak"])  # fmt: skip
def test_every_list_colour_passes(styles, tmp_path, name):
    hexc = bg.resolve_colour(name, styles)
    out = bg.make_background(hexc, tmp_path / "bg.mp4", styles)
    rep = bg.check_background(out, hexc)
    assert rep.ok, rep


def _ffmpeg(tmp_path, src: str, vf: str | None = None):
    out = tmp_path / "neg.mp4"
    cmd = ["ffmpeg", "-hide_banner", "-y", "-f", "lavfi", "-i", src]
    if vf:
        cmd += ["-vf", vf]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-t", "15", str(out)]
    subprocess.run(cmd, check=True, capture_output=True)
    return out


@needs_ffmpeg
def test_no_breathing_fails(styles, tmp_path):
    still = {**styles, "breathing": {"amplitude": 0.0, "period_s": 7.5}}
    out = bg.make_background("#B5653B", tmp_path / "still.mp4", still)
    rep = bg.check_background(out, "#B5653B")
    assert rep.flat and rep.colour and not rep.breathing


@needs_ffmpeg
def test_gradient_fails(tmp_path):
    out = _ffmpeg(tmp_path, "gradients=s=1080x1920:c0=0xB5653B:c1=0x6E4B3A:speed=0.01:d=15")
    assert not bg.check_background(out, "#B5653B").flat


@needs_ffmpeg
def test_second_colour_half_fails(tmp_path):
    src = "color=c=0xB5653B:s=1080x1920:d=15"
    out = _ffmpeg(tmp_path, src, "drawbox=x=0:y=960:w=1080:h=960:color=0x8A9A7B:t=fill")
    assert not bg.check_background(out, "#B5653B").flat


@needs_ffmpeg
def test_other_colour_fails(styles, tmp_path):
    out = bg.make_background("#8A9A7B", tmp_path / "sage.mp4", styles)
    rep = bg.check_background(out, "#B5653B")
    assert rep.flat and not rep.colour


def test_breathing_chain_is_shared_with_render(styles):
    import inspect

    from tools import render

    assert "breathing_chain(styles)" in inspect.getsource(render._encode)
    assert "colour_source(" in inspect.getsource(render._encode)


def test_render_uses_entry_background(styles):
    from tools.render import job_from_config

    job, _ = job_from_config("2026-12-15", music=None, out=None, colour=None, layout=None)
    assert job.background_hex == "#B5653B"


def test_blank_entry_background_uses_default(styles, tmp_path):
    import shutil as sh

    from tools.render import job_from_config
    from tools.validate_config import DEFAULT_CONFIG

    cfg = tmp_path / "config"
    sh.copytree(DEFAULT_CONFIG, cfg)
    month = cfg / "content" / "2026-12.yaml"
    text = month.read_text("utf-8").replace('background: "terracotta"', 'background: " "')
    month.write_text(text, encoding="utf-8")
    job, _ = job_from_config("2026-12-15", None, None, None, None, config_dir=cfg)
    assert job.background_hex == bg.resolve_colour(styles["defaults"]["colour"], styles)


def test_no_colour_is_a_render_error():
    with pytest.raises(RenderError):
        bg.colour_source(None)
    assert bg.main(["make", "--colour", "", "--out", "x.mp4"]) == 1
