"""Background generator + checker (brief §8 step 2, hard rule 5, Phase 3).

ONE plain colour (a name from styles.yaml `colours` or an exact #RRGGBB, owner 2026-12-13) with
slow breathing brightness only, made by FFmpeg. No gradient, no second colour, no AI.

    uv run python -m tools.background make --colour terracotta --out bg.mp4
    uv run python -m tools.background check --video bg.mp4 --colour terracotta [--region edges]

`check_background` samples frames between the fades and checks:
- flat: every sampled frame is one colour (tiny spread over the area);
- colour: each frame differs from the hex by the SAME amount on R, G and B (brightness only, no
  hue change), and on average over the clip the colour is the hex itself;
- breathing: that brightness offset visibly swings over time.
`region="edges"` samples only the strips above and below the text block (for a final render).
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import statistics
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from tools.errors import RenderError, stderr_tail
from tools.validate_config import DEFAULT_CONFIG, load_yaml_text

W, H, FPS, DURATION = 1080, 1920, 30, 15.0
HEX = re.compile(r"#[0-9A-Fa-f]{6}")
# exact colours on YouTube: convert RGB with the HD (BT.709) matrix and tag the file so
# players don't guess BT.601 and shift the owner's hex
TO_709 = "scale=out_color_matrix=bt709:out_range=tv"
TIMEOUT_S = 300

# check thresholds (8-bit RGB units)
FLAT_MAX_STDEV = 2.5  # spread inside one frame
SAME_SHIFT_MAX = 6.0  # R, G, B must move together (brightness, not hue)
# clip average vs the hex. Measured 13 Dec: YUV encode/decode rounding alone reads 3-4 units
# dark, breathing adds ~2; the closest list pair (terracotta/clay) differs by 13-33 per channel
MEAN_COLOUR_MAX = 10.0
BREATH_MIN_SWING = 8.0  # brightness swing peak-to-peak across the clip
SAMPLE = (108, 192)  # frames averaged to this size (10x10 px cells) before measuring
EDGE_STRIPS = ((0, 140), (1720, 200))  # (y, height): above and below the text block


def resolve_colour(value: str | None, styles: dict) -> str | None:
    """Entry `background` -> '#RRGGBB'. A list name gives its hex; '#RRGGBB' is kept; empty ->
    None (the Director picks from the list). Anything else is rejected."""
    if value is None or not value.strip():
        return None
    names = {c["name"].lower(): c["hex"] for c in styles["colours"]}
    v = value.strip()
    if v.lower() in names:
        return names[v.lower()].upper()
    if HEX.fullmatch(v):
        return v.upper()
    raise RenderError(
        "background",
        f"background '{value}' is not a colour name from the list ({', '.join(names)}) "
        "or an exact #RRGGBB",
    )


def hex_rgb(hexc: str | None) -> tuple[int, int, int]:
    if not isinstance(hexc, str) or not HEX.fullmatch(hexc):
        raise RenderError("background", f"'{hexc}' is not a #RRGGBB colour")
    h = hexc.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def breathing_chain(styles: dict) -> str:
    """Filter for the colour source: BT.709 conversion + slow sine brightness. Shared with
    tools/render.py so the background is defined in one place."""
    amp = float(styles["breathing"]["amplitude"])
    period = float(styles["breathing"]["period_s"])
    return (f"format=rgb24,{TO_709},format=yuv444p,"
            f"eq=brightness='{amp}*sin(2*PI*t/{period})':eval=frame")  # fmt: skip


def colour_source(hexc: str, seconds: float = DURATION) -> str:
    hex_rgb(hexc)
    return f"color=c=0x{hexc.lstrip('#')}:s={W}x{H}:r={FPS}:d={seconds}"


def _need(tool: str) -> str:
    path = shutil.which(tool)
    if not path:
        raise RenderError("background", f"{tool} not found (install ffmpeg)")
    return path


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    try:
        res = subprocess.run(cmd, capture_output=True, timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise RenderError("background", f"ffmpeg timed out after {TIMEOUT_S} s") from None
    if res.returncode != 0:
        raise RenderError("background", stderr_tail(res.stderr.decode("utf-8", "replace")))
    return res


def make_background(hexc: str, out: Path, styles: dict, seconds: float = DURATION) -> Path:
    """The background clip alone: 1080x1920, 30 fps, H.264, BT.709-tagged."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    _run([_need("ffmpeg"), "-hide_banner", "-y", "-f", "lavfi", "-i", colour_source(hexc, seconds),
          "-vf", f"{breathing_chain(styles)},format=yuv420p",
          "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
          "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
          "-color_range", "tv", "-r", str(FPS), "-t", str(seconds), str(out)])  # fmt: skip
    return out


@dataclass
class BackgroundReport:
    ok: bool
    flat: bool
    colour: bool
    breathing: bool
    frames: int
    max_stdev: float
    max_shift_spread: float
    mean_offset: list[float]
    swing: float
    problems: list[str] = field(default_factory=list)


def _frames(video: Path, region: str, start: float, end: float, fps: float) -> list[list[tuple]]:
    sw, sh = SAMPLE
    decode = f"fps={fps},scale={sw}:{sh}:flags=area:in_color_matrix=bt709:in_range=tv,format=rgb24"
    if region == "edges":
        (y1, h1), (y2, h2) = EDGE_STRIPS
        sh = 34
        vf = (f"split=2[a][b];[a]crop={W}:{h1}:0:{y1}[t];[b]crop={W}:{h2}:0:{y2}[u];"
              f"[t][u]vstack,fps={fps},scale={sw}:{sh}:flags=area:in_color_matrix=bt709:"
              "in_range=tv,format=rgb24")  # fmt: skip
    elif region == "full":
        vf = decode
    else:
        raise RenderError("background", f"unknown region {region!r}")
    res = _run([_need("ffmpeg"), "-hide_banner", "-v", "error", "-ss", str(start), "-t",
                str(end - start), "-i", str(video), "-vf", vf, "-f", "rawvideo", "-"])  # fmt: skip
    raw, size = res.stdout, sw * sh * 3
    frames = []
    for off in range(0, len(raw) - size + 1, size):
        chunk = raw[off : off + size]
        frames.append([tuple(chunk[i : i + 3]) for i in range(0, size, 3)])
    return frames


def check_background(video: Path, hexc: str, region: str = "full", start: float = 1.0,
                     end: float = 14.0, fps: float = 2.0) -> BackgroundReport:  # fmt: skip
    """Frame sampling between the fades (see module doc)."""
    target = hex_rgb(hexc)
    frames = _frames(Path(video), region, start, end, fps)
    if not frames:
        raise RenderError("background", f"no frames decoded from {video}")
    stdevs, spreads, offsets = [], [], []
    for px in frames:
        chans = list(zip(*px, strict=True))
        stdevs.append(max(statistics.pstdev(c) for c in chans))
        mean = [statistics.fmean(c) for c in chans]
        shift = [m - t for m, t in zip(mean, target, strict=True)]
        spreads.append(max(shift) - min(shift))
        offsets.append(shift)
    avg = [statistics.fmean(o[i] for o in offsets) for i in range(3)]
    level = [statistics.fmean(o) for o in offsets]  # brightness offset of each frame
    swing = max(level) - min(level)
    rep = BackgroundReport(
        ok=False,
        flat=max(stdevs) <= FLAT_MAX_STDEV,
        colour=max(spreads) <= SAME_SHIFT_MAX and max(abs(a) for a in avg) <= MEAN_COLOUR_MAX,
        breathing=swing >= BREATH_MIN_SWING,
        frames=len(frames),
        max_stdev=round(max(stdevs), 2),
        max_shift_spread=round(max(spreads), 2),
        mean_offset=[round(a, 2) for a in avg],
        swing=round(swing, 2),
    )
    if not rep.flat:
        rep.problems.append(f"not one plain colour: spread {rep.max_stdev} > {FLAT_MAX_STDEV}")
    if not rep.colour:
        rep.problems.append(
            f"colour is not {hexc} (+ brightness only): shift spread "
            f"{rep.max_shift_spread}, average offset {rep.mean_offset}"
        )
    if not rep.breathing:
        rep.problems.append(f"no visible breathing: swing {rep.swing} < {BREATH_MIN_SWING}")
    rep.ok = rep.flat and rep.colour and rep.breathing
    return rep


def load_styles(config_dir: Path = DEFAULT_CONFIG) -> dict:
    return load_yaml_text((config_dir / "styles.yaml").read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m tools.background")
    sub = ap.add_subparsers(dest="cmd", required=True)
    mk = sub.add_parser("make")
    mk.add_argument("--colour", required=True)
    mk.add_argument("--out", type=Path, required=True)
    ck = sub.add_parser("check")
    ck.add_argument("--video", type=Path, required=True)
    ck.add_argument("--colour", required=True)
    ck.add_argument("--region", choices=["full", "edges"], default="full")
    a = ap.parse_args(argv)
    styles = load_styles()
    try:
        hexc = resolve_colour(a.colour, styles)
        if hexc is None:
            raise RenderError("background", "no colour given")
        if a.cmd == "make":
            print(make_background(hexc, a.out, styles))
            return 0
        rep = check_background(a.video, hexc, a.region)
        print(json.dumps(asdict(rep), indent=2))
        return 0 if rep.ok else 1
    except RenderError as e:
        print(e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
