"""Shared fixtures for render tests (Linux / WSL / CI only).

Sample text: the owner's 2026-12-15 entry. Until the owner has typed name_ta, meaning and
translation, placeholders are built ONLY from copies of the existing quote (Claude never writes
Tamil text) plus a clearly marked English test sentence.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from tools.render import RenderJob, render
from tools.text_image import Texts
from tools.validate_config import DEFAULT_CONFIG, ROOT, load_yaml_text

SAMPLES_DIR = ROOT / "renders" / "samples"  # gitignored; frames for the owner's visual check
PLACEHOLDER_EN = "Every town is our town; everyone is our kin. (test placeholder)"


def _has_raqm() -> bool:
    try:
        from PIL import features

        return features.check("raqm") is True
    except Exception:  # noqa: BLE001
        return False


needs_raqm = pytest.mark.skipif(
    not _has_raqm(), reason="Pillow without libraqm: run in WSL/CI (scripts/wsl-test.sh)"
)
needs_ffmpeg = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg not installed"
)
needs_tesseract = pytest.mark.skipif(
    not shutil.which("tesseract"), reason="tesseract not installed"
)


@pytest.fixture(scope="session")
def styles() -> dict:
    return load_yaml_text((DEFAULT_CONFIG / "styles.yaml").read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def fonts(styles) -> dict[str, Path]:
    return {k: ROOT / v for k, v in styles["fonts"].items()}


@pytest.fixture(scope="session")
def sample_texts() -> Texts:
    entries = load_yaml_text((DEFAULT_CONFIG / "content" / "2026-12.yaml").read_text("utf-8"))
    e = next(x for x in entries if x["date"] == "2026-12-15")
    authors = load_yaml_text((DEFAULT_CONFIG / "authors.yaml").read_text("utf-8"))
    a = next(x for x in authors if x["id"] == e["author_id"])
    quote = e["quote"]
    return Texts(
        quote=quote,
        author_ta=a["name_ta"] or quote.split(" ")[0],  # placeholder = copy of a quote word
        translation=e["translation_en"] or PLACEHOLDER_EN,
        meaning=e["meaning"] or quote,  # placeholder = copy of the quote
    )


@pytest.fixture(scope="session")
def test_tone(tmp_path_factory) -> Path:
    """20 s synthetic tone (FFmpeg sine wave, not music) standing in for the generated track."""
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    out = tmp_path_factory.mktemp("audio") / "tone.wav"
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-y", "-f", "lavfi", "-i",
         "sine=frequency=220:sample_rate=48000:duration=20", "-af", "volume=0.3", str(out)],
        check=True, capture_output=True,
    )  # fmt: skip
    return out


def extract_frame(video: Path, t: float, out: Path) -> Path:
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-y", "-ss", f"{t}", "-i", str(video), "-frames:v", "1",
         str(out)],
        check=True, capture_output=True,
    )  # fmt: skip
    return out


LAYOUTS = ["centered_serif", "left_aligned", "tamil_large"]
COLOURS = {"centered_serif": "#B5653B", "left_aligned": "#C9AE8A", "tamil_large": "#4E3B2C"}


@pytest.fixture(scope="session")
def renders(tmp_path_factory, styles, sample_texts, test_tone) -> dict[str, object]:
    """Render every layout once (shared by format, frame and OCR tests)."""
    if not (_has_raqm() and shutil.which("ffmpeg")):
        pytest.skip("needs libraqm + ffmpeg (WSL/CI)")
    out_dir = tmp_path_factory.mktemp("renders")
    results = {}
    for name in LAYOUTS:
        job = RenderJob(sample_texts, name, COLOURS[name], test_tone, out_dir / f"{name}.mp4")
        results[name] = render(job, styles, workdir=out_dir)
    return results
