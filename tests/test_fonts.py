"""Phase 0: the fonts named in styles.yaml exist and cover every character we will draw.

Glyph coverage only. Correct Tamil shaping (letter joining) needs libraqm and is a Phase 1 test.
"""

from __future__ import annotations

import string

import pytest
from fontTools.ttLib import TTFont

from tools.validate_config import DEFAULT_CONFIG, ROOT, load_yaml_text


def _yaml(rel: str):
    return load_yaml_text((DEFAULT_CONFIG / rel).read_text(encoding="utf-8"))


STYLES = _yaml("styles.yaml")
TAMIL_FONT = ROOT / STYLES["fonts"]["tamil"]
ENGLISH_FONT = ROOT / STYLES["fonts"]["english"]


def _cmap(path) -> set[int]:
    return set(TTFont(path).getBestCmap())


def _missing(text: str, cmap: set[int]) -> list[str]:
    return sorted({f"U+{ord(c):04X} {c!r}" for c in text if not c.isspace() and ord(c) not in cmap})


def _tamil_texts() -> list[str]:
    """Every Tamil text that will be drawn with the Tamil font: quotes, meanings, name_ta."""
    out = [a["name_ta"] for a in _yaml("authors.yaml") if a["name_ta"]]
    for path in sorted((DEFAULT_CONFIG / "content").glob("*.yaml")):
        for e in load_yaml_text(path.read_text(encoding="utf-8")) or []:
            out += [e["quote"], e["meaning"]]
    return [t for t in out if t]


@pytest.mark.parametrize("path", [TAMIL_FONT, ENGLISH_FONT], ids=["tamil", "english"])
def test_font_file_exists_with_licence(path):
    assert path.is_file(), path
    assert any(path.parent.glob("OFL*.txt")), "OFL licence text must ship with the fonts"


def test_tamil_font_covers_tamil_block_and_dash():
    cmap = _cmap(TAMIL_FONT)
    # Tamil letters, vowel signs, virama, digits (Unicode Tamil block, assigned code points)
    tamil = [
        0x0B82, 0x0B83, *range(0x0B85, 0x0B8B), *range(0x0B8E, 0x0B91), *range(0x0B92, 0x0B96),
        0x0B99, 0x0B9A, 0x0B9C, 0x0B9E, 0x0B9F, 0x0BA3, 0x0BA4, *range(0x0BA8, 0x0BAB),
        *range(0x0BAE, 0x0BBA), *range(0x0BBE, 0x0BC3), *range(0x0BC6, 0x0BC9),
        *range(0x0BCA, 0x0BCE), 0x0BD0, 0x0BD7, *range(0x0BE6, 0x0BF0),
    ]  # fmt: skip
    missing = [f"U+{cp:04X}" for cp in tamil if cp not in cmap]
    assert not missing, missing
    assert ord("—") in cmap, "author line '— name' needs an em dash"


def test_tamil_font_covers_all_config_text():
    cmap = _cmap(TAMIL_FONT)
    texts = _tamil_texts()
    assert texts, "expected at least the sample quote"
    for text in texts:
        assert not _missing(text, cmap), (text, _missing(text, cmap))


def test_english_font_covers_latin_and_punctuation():
    cmap = _cmap(ENGLISH_FONT)
    needed = string.ascii_letters + string.digits + string.punctuation + "—–‘’“”…"
    assert not _missing(needed, cmap)
