"""Phase 1: Tesseract reads each block back from a rendered frame (owner thresholds:
Tamil >= 0.85, English >= 0.95 character similarity). The owner's visual check is the real
Tamil-shaping check; this catches broken joining, missing or swapped blocks."""

from __future__ import annotations

import pytest
from PIL import Image

from tests.conftest import LAYOUTS, extract_frame, needs_ffmpeg, needs_raqm, needs_tesseract
from tools.ocr import THRESHOLD, ocr, similarity
from tools.text_image import TAMIL_BLOCKS

pytestmark = [needs_raqm, needs_ffmpeg, needs_tesseract]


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
