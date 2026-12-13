"""Tesseract OCR helpers shared by the Phase 1 tests and the Critic (owner thresholds:
Tamil >= 0.85, English >= 0.95 character similarity, decisions.md 2026-12-11). OCR is never
byte-exact for Tamil: the byte-exact text lock is checked on the plan and on upload.txt."""

from __future__ import annotations

import io
import shutil
import subprocess
from difflib import SequenceMatcher

from PIL import Image, ImageOps

from tools.errors import RenderError

THRESHOLD = {"tam": 0.85, "eng": 0.95}
_JOINERS = dict.fromkeys(map(ord, "​‌‍⁠﻿"))


def similarity(expected: str, got: str) -> float:
    """Character similarity ignoring whitespace and the invisible joiners Tesseract emits."""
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


def _png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def ocr(img: Image.Image, lang: str, psm: int = 6) -> str:
    exe = shutil.which("tesseract")
    if not exe:
        raise RenderError("ocr", "tesseract not installed (with the 'tam' language)")
    proc = subprocess.run(
        [exe, "stdin", "stdout", "-l", lang, "--psm", str(psm)],
        input=_png_bytes(binarize(img)), capture_output=True, timeout=120,
    )  # fmt: skip
    if proc.returncode != 0:
        raise RenderError("ocr", proc.stderr.decode("utf-8", "replace")[-400:])
    return proc.stdout.decode("utf-8")
