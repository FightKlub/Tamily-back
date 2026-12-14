"""Critic (brief §6.1): checks a finished Short and says which step must redo what.

Each failed check is a fault: {"check", "fix", "detail"} where fix is
  "render": text / layout / encode problems -> back to Render
  "music":  silent or wrongly loud music      -> back to the Asset resolver (fresh track)
  "colour": wrong / not plain / not breathing -> back to the Asset resolver (colour re-applied)
An empty list = pass. The expected text blocks are rebuilt from the plan (same code as Render),
so OCR crops land exactly on each block.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

from tools import audiofx
from tools.background import check_background
from tools.errors import RenderError
from tools.ocr import THRESHOLD, ocr, similarity
from tools.render import DURATION, FPS, H, W
from tools.text_image import BLOCKS, TAMIL_BLOCKS, Texts, build_text_image, pick_text_colour
from tools.validate_config import ROOT

TAMIL = re.compile("[\u0b80-\u0bff]")  # Tamil Unicode block (escapes, not typed)
CHANNEL_MARKS = ("tamily",)  # hard rule 6 (a bare "@" is a common Tamil OCR misread)
LUFS_TARGET, LUFS_TOL = -14.0, 2.0
MAX_SILENCE_S = 1.0
MID_FRAME_S = 7.5


def fault(check: str, fix: str, detail: str) -> dict:
    return {"check": check, "fix": fix, "detail": detail}


def _probe(video: Path) -> dict:
    p = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json",
                        str(video)], capture_output=True, text=True, timeout=60)  # fmt: skip
    if p.returncode != 0:
        raise RenderError("critic", p.stderr[-400:])
    return json.loads(p.stdout)


def check_format(video: Path) -> list[dict]:
    info = _probe(video)
    v = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    dur = float(info["format"].get("duration", 0))
    out = []
    if v is None or a is None:
        return [fault("format", "render", "video or audio stream missing")]
    if abs(dur - DURATION) > 0.05:
        out.append(fault("length", "render", f"length {dur:.2f} s, want {DURATION:.0f} s"))
    if (v["width"], v["height"]) != (W, H):
        out.append(fault("resolution", "render", f"{v['width']}x{v['height']}, want {W}x{H}"))
    if v.get("r_frame_rate") != f"{FPS}/1":
        out.append(fault("fps", "render", f"{v.get('r_frame_rate')} fps, want {FPS}"))
    if (v["codec_name"], a["codec_name"]) != ("h264", "aac"):
        out.append(fault("codec", "render", f"{v['codec_name']}+{a['codec_name']}, want h264+aac"))
    return out


def check_audio(video: Path) -> list[dict]:
    m = audiofx.measure(video, DURATION)
    out = []
    lufs = m["loudness_lufs"]
    # the 0.5 s fades sit inside the measurement; silence is counted between them only
    if lufs == float("-inf") or m["silence_in_short_s"] > MAX_SILENCE_S + 0.6:
        out.append(fault("silence", "music", f"{m['silence_in_short_s']} s of silence"))
    elif abs(lufs - LUFS_TARGET) > LUFS_TOL:
        out.append(fault("loudness", "music", f"{lufs} LUFS, want {LUFS_TARGET} ± {LUFS_TOL}"))
    return out


def _frame(video: Path, t: float, out: Path) -> Image.Image:
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-ss", str(t), "-i",
                    str(video), "-frames:v", "1", str(out)], check=True, timeout=60)  # fmt: skip
    return Image.open(out).convert("RGB")


def text_box(frame: Image.Image, threshold: int = 60) -> tuple[int, int, int, int] | None:
    """Bounding box of everything that differs from the background (measured on the video
    frame itself, not on the plan): the drawn text block."""
    bg = tuple(int(v) for v in ImageStat.Stat(frame.crop((0, 0, W, 100))).median)
    diff = ImageChops.difference(frame, Image.new("RGB", frame.size, bg)).convert("L")
    return diff.point(lambda v: 255 if v > threshold else 0).getbbox()


def check_text(video: Path, texts: Texts, layout: dict, colour_hex: str, styles: dict,
               workdir: Path) -> list[dict]:  # fmt: skip
    fonts = {k: ROOT / v for k, v in styles["fonts"].items()}
    colour = pick_text_colour(colour_hex, styles["text_colours"]["light"],
                              styles["text_colours"]["dark"])  # fmt: skip
    blocks = build_text_image(texts, layout, fonts, colour).blocks
    out = []
    names = [b.name for b in blocks]
    tops = [b.box[1] for b in blocks]
    if names != list(layout.get("order", BLOCKS)) or tops != sorted(tops):
        out.append(fault("order", "render", f"blocks {names} not in order"))
    if not TAMIL.search(texts.author_ta):
        out.append(fault("author", "render", "author name is not in Tamil script"))
    frame = _frame(video, MID_FRAME_S, workdir / "critic-mid.png")
    box = text_box(frame)
    if box is None:
        out.append(fault("position", "render", "no text found in the frame"))
    elif (box[1] + box[3]) / 2 >= H / 2:
        msg = f"text block centre at y={(box[1] + box[3]) / 2:.0f}, not above {H / 2:.0f}"
        out.append(fault("position", "render", msg))
    for b in blocks:
        left, top, right, bottom = b.box
        crop = frame.crop((max(0, left - 12), max(0, top - 8), right + 12, bottom + 8))
        lang = "tam" if b.name in TAMIL_BLOCKS else "eng"
        expected = b.text.removeprefix("— ") if b.name == "author" else b.text
        got = ocr(crop, lang)
        score = similarity(expected, got.replace("—", ""))
        if score < THRESHOLD[lang]:
            out.append(fault(f"ocr_{b.name}", "render",
                             f"{b.name} reads back {score:.2f} (< {THRESHOLD[lang]})"))  # fmt: skip
    whole = ocr(frame, "eng", psm=11).lower()
    if any(mark in whole for mark in CHANNEL_MARKS):
        out.append(fault("channel_name", "render", "a channel name or handle is visible"))
    return out


def check_colour(video: Path, colour_hex: str) -> list[dict]:
    rep = check_background(video, colour_hex, region="edges")
    return [] if rep.ok else [fault("background", "colour", "; ".join(rep.problems))]


def critic(video: Path, texts: Texts, layout_name: str, colour_hex: str, styles: dict,
           simulate: str | None = None, attempt: int = 0) -> list[dict]:  # fmt: skip
    """All checks. `simulate` forces a fault for the routing tests: critic_render /
    critic_asset (every attempt) or ..._once (first attempt only)."""
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            raise RenderError("critic", f"{tool} not installed")
    video = Path(video)
    faults = check_format(video)
    faults += check_audio(video)
    faults += check_colour(video, colour_hex)
    with tempfile.TemporaryDirectory(prefix="tamily-critic-") as tmp:
        faults += check_text(video, texts, styles["layouts"][layout_name], colour_hex, styles,
                             Path(tmp))  # fmt: skip
    if simulate in ("critic_render", "critic_render_once") and \
            (simulate == "critic_render" or attempt == 0):  # fmt: skip
        faults.append(fault("simulated", "render", "forced Critic failure (render)"))
    if simulate in ("critic_asset", "critic_asset_once") and \
            (simulate == "critic_asset" or attempt == 0):  # fmt: skip
        faults.append(fault("simulated", "music", "forced Critic failure (asset)"))
    return faults
