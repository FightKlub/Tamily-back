"""Render tool (brief §8): locked texts + layout + one earthy colour + music -> 15 s Short.

    uv run python -m tools.render --date 2026-12-15 --music track.wav --out renders/short.mp4

Background: ONE plain colour with slow breathing brightness, made by FFmpeg (hard rule 5).
Output: 1080x1920, 30 fps, H.264 (yuv420p) + AAC, exactly 15 s, 0.5 s fade in/out on picture
and sound (hard rule 4). Any FFmpeg failure -> RenderError(stage, stderr tail).
Runs on Linux / WSL / CI (Tamil shaping needs libraqm).
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from tools.errors import RenderError, stderr_tail
from tools.text_image import TextImage, Texts, build_text_image, pick_text_colour
from tools.validate_config import DEFAULT_CONFIG, ROOT, load_yaml_text

DURATION = 15.0
FPS = 30
FADE = 0.5
# exact colours on YouTube: convert RGB with the HD (BT.709) matrix and tag the file so
# players don't guess BT.601 and shift the owner's hex
TO_709 = "scale=out_color_matrix=bt709:out_range=tv"
W, H = 1080, 1920
HEX = re.compile(r"#[0-9A-Fa-f]{6}")
TIMEOUT_S = 600  # a hung ffmpeg must not block the run silently


@dataclass(frozen=True)
class RenderJob:
    texts: Texts
    layout_name: str
    background_hex: str
    music: Path
    out: Path


@dataclass
class RenderResult:
    out: Path
    text_image: TextImage


def load_styles(config_dir: Path = DEFAULT_CONFIG) -> dict:
    return load_yaml_text((config_dir / "styles.yaml").read_text(encoding="utf-8"))


def _need(tool: str) -> str:
    path = shutil.which(tool)
    if path is None:
        raise RenderError("setup", f"{tool} not found; install it (see scripts/wsl-test.sh)")
    return path


def _run(stage: str, cmd: list[str]) -> subprocess.CompletedProcess:
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=TIMEOUT_S,
        )  # fmt: skip
    except subprocess.TimeoutExpired as e:
        raise RenderError(
            stage, f"timed out after {TIMEOUT_S} s: {stderr_tail(str(e.stderr or ''))}"
        ) from e
    if proc.returncode != 0:
        raise RenderError(stage, stderr_tail(proc.stderr or proc.stdout or "no output"))
    return proc


def media_duration(path: Path) -> float:
    proc = _run(
        "probe",
        [_need("ffprobe"), "-v", "error", "-show_entries", "format=duration", "-of", "json",
         str(path)],
    )  # fmt: skip
    try:
        return float(json.loads(proc.stdout)["format"]["duration"])
    except (KeyError, ValueError) as e:
        raise RenderError("probe", f"cannot read duration of {path}: {e}") from e


def render(job: RenderJob, styles: dict, workdir: Path | None = None) -> RenderResult:
    if not HEX.fullmatch(job.background_hex):
        raise RenderError("background", f"'{job.background_hex}' is not a #RRGGBB colour")
    if job.layout_name not in styles["layouts"]:
        raise RenderError("layout", f"unknown layout '{job.layout_name}'")
    if not job.music.is_file():
        raise RenderError("audio", f"music file not found: {job.music}")
    music_len = media_duration(job.music)
    if music_len < DURATION - 0.01:
        raise RenderError("audio", f"music is {music_len:.2f} s; at least {DURATION:.0f} s needed")

    fonts = {k: ROOT / v for k, v in styles["fonts"].items()}
    colour = pick_text_colour(
        job.background_hex, styles["text_colours"]["light"], styles["text_colours"]["dark"]
    )
    text_img = build_text_image(job.texts, styles["layouts"][job.layout_name], fonts, colour)

    job.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="tamily-render-", dir=workdir) as tmp:
        png = text_img.save(Path(tmp) / "text.png")
        _encode(job, styles, png)
    return RenderResult(job.out, text_img)


def _encode(job: RenderJob, styles: dict, png: Path) -> None:

    amp = styles["breathing"]["amplitude"]
    period = styles["breathing"]["period_s"]
    hexc = job.background_hex.lstrip("#")
    fade_out = DURATION - FADE
    vf = (
        f"[0:v]format=rgb24,{TO_709},format=yuv444p,"
        f"eq=brightness='{amp}*sin(2*PI*t/{period})':eval=frame[bg];"
        f"[1:v]format=rgba,{TO_709},format=yuva444p[txt];"
        f"[bg][txt]overlay=0:0:format=yuv444,"
        f"fade=t=in:st=0:d={FADE},fade=t=out:st={fade_out}:d={FADE},format=yuv420p[v];"
        f"[2:a]atrim=0:{DURATION},asetpts=N/SR/TB,"
        f"afade=t=in:st=0:d={FADE},afade=t=out:st={fade_out}:d={FADE}[a]"
    )
    cmd = [
        _need("ffmpeg"), "-hide_banner", "-y",
        "-f", "lavfi", "-i", f"color=c=0x{hexc}:s={W}x{H}:r={FPS}:d={DURATION}",
        "-loop", "1", "-framerate", str(FPS), "-t", str(DURATION), "-i", str(png),
        "-i", str(job.music),
        "-filter_complex", vf, "-map", "[v]", "-map", "[a]",
        "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-color_range", "tv",
        "-r", str(FPS), "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-t", str(DURATION), "-movflags", "+faststart", str(job.out),
    ]  # fmt: skip
    _run("encode", cmd)


# ---------------------------------------------------------------- CLI (config entry -> MP4)


def job_from_config(date: str, music: Path, out: Path, colour: str | None, layout: str | None,
                    config_dir: Path = DEFAULT_CONFIG) -> tuple[RenderJob, dict]:  # fmt: skip
    styles = load_styles(config_dir)
    month = config_dir / "content" / f"{date[:7]}.yaml"
    if not month.is_file():
        raise RenderError("text", f"no content file {month.name}")
    entries = load_yaml_text(month.read_text(encoding="utf-8")) or []
    entry = next((e for e in entries if e.get("date") == date), None)
    if entry is None:
        raise RenderError("text", f"no entry for {date} in {month.name}")
    authors = load_yaml_text((config_dir / "authors.yaml").read_text(encoding="utf-8"))
    author = next((a for a in authors if a["id"] == entry["author_id"]), None)
    if author is None:
        raise RenderError("text", f"author '{entry['author_id']}' not in authors.yaml")
    names = {c["name"]: c["hex"] for c in styles["colours"]}
    pick = colour or styles["defaults"]["colour"]
    hexc = names.get(pick, pick)
    if not HEX.fullmatch(hexc):
        raise RenderError("background", f"colour '{pick}' is not a list name or #RRGGBB")
    texts = Texts(entry["quote"], author["name_ta"], entry["translation_en"], entry["meaning"])
    lay = layout or entry.get("layout") or styles["defaults"]["layout"]
    return RenderJob(texts, lay, hexc, music, out), styles


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--date", required=True)
    ap.add_argument("--music", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--colour", help="colour name from styles.yaml or #RRGGBB")
    ap.add_argument("--layout")
    a = ap.parse_args(argv)
    try:
        job, styles = job_from_config(a.date, a.music, a.out, a.colour, a.layout)
        res = render(job, styles)
    except RenderError as e:
        print(json.dumps(e.as_event(), ensure_ascii=False))
        return 1
    print(f"wrote {res.out} (text scale {res.text_image.scale:.2f})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
