"""Phase 1: Tesseract reads each block back from a rendered frame (owner thresholds:
Tamil >= 0.85, English >= 0.95 character similarity). The owner's visual check is the real
Tamil-shaping check; this catches broken joining, missing or swapped blocks."""

from __future__ import annotations

import subprocess
from difflib import SequenceMatcher

import pytest
from PIL import Image, ImageOps

from tests.conftest import LAYOUTS, extract_frame, needs_ffmpeg, needs_raqm, needs_tesseract
from tools.text_image import TAMIL_BLOCKS

pytestmark = [needs_raqm, needs_ffmpeg, needs_tesseract]

THRESHOLD = {"tam": 0.85, "eng": 0.95}


_JOINERS = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff"))


def similarity(expected: str, got: str) -> float:
    """Character similarity ignoring whitespace and the invisible joiners Tesseract emits.
    (Comparison only: the drawn text itself is checked byte-for-byte in test_text_image.)"""
    a = "".join(expected.translate(_JOINERS).split())
    b = "".join(got.translate(_JOINERS).split())
    return SequenceMatcher(None, a, b).ratio()


def binarize(img: Image.Image) -> Image.Image:
    """Black text on white: threshold halfway between darkest and lightest pixel; the
    majority side (background) becomes white. Upscale 2x and pad for Tesseract."""
    g = ImageOps.grayscale(img)
    lo, hi = g.getextrema()
    thr = (lo + hi) / 2
    bw = g.point(lambda v: 255 if v > thr else 0)
    hist = bw.histogram()
    if hist[0] > hist[255]:  # background came out black: flip
        bw = ImageOps.invert(bw)
    bw = bw.resize((bw.width * 2, bw.height * 2), Image.Resampling.LANCZOS)
    return ImageOps.expand(bw, border=60, fill=255)


def ocr(img: Image.Image, lang: str) -> str:
    proc = subprocess.run(
        ["tesseract", "stdin", "stdout", "-l", lang, "--psm", "6"],
        input=_png_bytes(binarize(img)), capture_output=True, check=True,
    )  # fmt: skip
    return proc.stdout.decode("utf-8")


def _png_bytes(img: Image.Image) -> bytes:
    import io

    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


@pytest.mark.parametrize("layout_name", LAYOUTS)
def test_ocr_reads_every_block(layout_name, renders, tmp_path):
    res = renders[layout_name]
    frame = Image.open(extract_frame(res.out, 7.5, tmp_path / "mid.png"))
    report = []
    for b in res.text_image.blocks:
        left, top, right, bottom = b.box
        crop = frame.crop((max(0, left - 12), max(0, top - 8), right + 12, bottom + 8))
        lang = "tam" if b.name in TAMIL_BLOCKS else "eng"
        expected = b.text.removeprefix("— ") if b.name == "author" else b.text
        got = ocr(crop, lang)
        score = similarity(expected, got.replace("—", ""))
        report.append((b.name, lang, round(score, 3), got.strip()))
    failing = [r for r in report if r[2] < THRESHOLD[r[1]]]
    assert not failing, report
