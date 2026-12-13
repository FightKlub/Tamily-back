"""Phase 1: full render -> MP4 (format, fades, background, errors, every layout)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image, ImageStat

from tests.conftest import LAYOUTS, SAMPLES_DIR, extract_frame, needs_ffmpeg, needs_raqm
from tools.errors import RenderError
from tools.render import RenderJob, render

pytestmark = [needs_raqm, needs_ffmpeg]


def _probe(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout  # fmt: skip
    return json.loads(out)


@pytest.mark.parametrize("layout_name", LAYOUTS)
def test_every_layout_renders(layout_name, renders):
    assert renders[layout_name].out.stat().st_size > 50_000


@pytest.mark.parametrize("layout_name", LAYOUTS)
def test_ffprobe_format(layout_name, renders):
    info = _probe(renders[layout_name].out)
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    a = next(s for s in info["streams"] if s["codec_type"] == "audio")
    assert (v["codec_name"], a["codec_name"]) == ("h264", "aac")
    assert (v["width"], v["height"]) == (1080, 1920)
    assert v["r_frame_rate"] == "30/1"
    assert v["pix_fmt"] == "yuv420p"
    assert float(info["format"]["duration"]) == pytest.approx(15.0, abs=0.05)
    assert float(info["format"]["duration"]) <= 15.0 + 0.05


def _mean(img: Image.Image, box) -> tuple[float, float, float]:
    return tuple(ImageStat.Stat(img.convert("RGB").crop(box)).mean)


def test_fades_and_background_colour(renders, tmp_path):
    res = renders["centered_serif"]
    first = Image.open(extract_frame(res.out, 0.0, tmp_path / "f0.png"))
    last = Image.open(extract_frame(res.out, 14.95, tmp_path / "f1.png"))
    mid = Image.open(extract_frame(res.out, 7.5, tmp_path / "mid.png"))
    corner = (20, 1700, 300, 1880)  # background only, below the text
    assert max(_mean(first, corner)) < 25, "picture must fade in from black"
    assert max(_mean(last, corner)) < 40, "picture must fade out to black"
    target = (0xB5, 0x65, 0x3B)
    got = _mean(mid, corner)
    # t = 7.5 s is a breathing zero-crossing, so the colour should be the hex itself
    assert all(abs(g - t) < 8 for g, t in zip(got, target, strict=True)), (got, target)
    # ONE plain colour: corners at opposite sides match each other
    for box in [(780, 1700, 1060, 1880), (20, 40, 300, 140), (780, 40, 1060, 140)]:
        other = _mean(mid, box)  # bottom-right, top-left, top-right: no gradient anywhere
        assert all(abs(g - o) < 3 for g, o in zip(got, other, strict=True)), (box, other, got)


def test_background_breathes(renders, tmp_path):
    res = renders["centered_serif"]
    corner = (20, 1700, 300, 1880)
    # sin peak at period/4, trough at 3*period/4 (period 7.5 s)
    hi = _mean(Image.open(extract_frame(res.out, 1.875, tmp_path / "hi.png")), corner)
    lo = _mean(Image.open(extract_frame(res.out, 5.625, tmp_path / "lo.png")), corner)
    assert sum(hi) - sum(lo) > 15, (hi, lo)


def test_audio_fades(renders, tmp_path):
    res = renders["centered_serif"]

    def peak(start: float, dur: float) -> float:
        out = subprocess.run(
            ["ffmpeg", "-hide_banner", "-ss", str(start), "-t", str(dur), "-i", str(res.out),
             "-af", "volumedetect", "-f", "null", "-"],
            capture_output=True, text=True,
        ).stderr  # fmt: skip
        line = next(x for x in out.splitlines() if "max_volume" in x)
        return float(line.split("max_volume:")[1].split("dB")[0])

    assert peak(0.0, 0.05) < peak(5.0, 1.0) - 10, "sound must fade in"
    assert peak(14.95, 0.05) < peak(5.0, 1.0) - 10, "sound must fade out"


def test_save_sample_frames_for_owner(renders):
    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    for name, res in renders.items():
        extract_frame(res.out, 7.5, SAMPLES_DIR / f"{name}.png")
        shutil.copyfile(res.out, SAMPLES_DIR / f"{name}.mp4")  # for the owner to watch
    assert len(list(SAMPLES_DIR.glob("*.png"))) >= len(LAYOUTS)


def test_short_music_is_an_audio_error(styles, sample_texts, tmp_path):
    short = tmp_path / "short.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=duration=5", str(short)],
        check=True, capture_output=True,
    )  # fmt: skip
    job = RenderJob(sample_texts, "centered_serif", "#B5653B", short, tmp_path / "x.mp4")
    with pytest.raises(RenderError) as e:
        render(job, styles)
    assert e.value.stage == "audio"


def test_broken_music_reports_stage_and_stderr(styles, sample_texts, tmp_path):
    bad = tmp_path / "bad.wav"
    bad.write_bytes(b"not audio at all")
    job = RenderJob(sample_texts, "centered_serif", "#B5653B", bad, tmp_path / "x.mp4")
    with pytest.raises(RenderError) as e:
        render(job, styles)
    assert e.value.stage == "probe"
    assert e.value.detail  # stderr tail for the status event
    assert e.value.as_event()["status"] == "failed"


def test_output_is_tagged_bt709(renders):
    v = next(
        s for s in _probe(renders["centered_serif"].out)["streams"] if s["codec_type"] == "video"
    )
    assert (v.get("color_space"), v.get("color_primaries"), v.get("color_transfer")) == (
        "bt709",
        "bt709",
        "bt709",
    )


def test_bad_hex_is_a_background_error(styles, sample_texts, test_tone, tmp_path):
    job = RenderJob(sample_texts, "centered_serif", "#GGGGGG", test_tone, tmp_path / "x.mp4")
    with pytest.raises(RenderError) as e:
        render(job, styles)
    assert e.value.stage == "background"


def test_encode_failure_reports_stage_and_stderr(styles, sample_texts, test_tone, tmp_path):
    job = RenderJob(sample_texts, "centered_serif", "#B5653B", test_tone, tmp_path / "x.notavideo")
    with pytest.raises(RenderError) as e:
        render(job, styles, workdir=tmp_path)
    assert e.value.stage == "encode"
    assert e.value.detail
    assert not list(tmp_path.glob("tamily-render-*")), "temp folder must be cleaned up"


def test_render_background_passes_the_checker(renders):
    """The final Short: strips above and below the text are one breathing list colour."""
    from tests.conftest import COLOURS
    from tools.background import check_background

    for name, res in renders.items():
        rep = check_background(res.out, COLOURS[name], region="edges")
        assert rep.ok, (name, rep)
