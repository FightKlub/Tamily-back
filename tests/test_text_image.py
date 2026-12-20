"""Phase 1: the still text image (layout, order, wrap/shrink, colour, text lock)."""

from __future__ import annotations

import pytest

from tests.conftest import needs_raqm
from tools.errors import RenderError
from tools.text_image import (
    AUTHOR_PREFIX,
    BLOCKS,
    SAFE_BOTTOM,
    SAFE_TOP,
    Texts,
    W,
    build_text_image,
    contrast_ratio,
    pick_text_colour,
    text_colour_for,
)

LIGHT, DARK = "#F5EFE6", "#2A211B"


def test_text_colour_picks_higher_contrast():
    assert pick_text_colour("#4E3B2C", LIGHT, DARK) == LIGHT  # deep teak -> cream
    assert pick_text_colour("#C9AE8A", LIGHT, DARK) == DARK  # sandstone -> brown
    assert contrast_ratio("#000000", "#FFFFFF") == pytest.approx(21.0)


def test_text_colour_comes_from_the_owners_list():
    styles = {"colours": [{"name": "a", "hex": "#17251C", "text": "#F2EBDD"},
                          {"name": "b", "hex": "#C9AE8A"}],
              "text_colours": {"light": LIGHT, "dark": DARK}}  # fmt: skip
    assert text_colour_for("#17251c", styles) == "#F2EBDD"  # the owner's font colour
    assert text_colour_for("#C9AE8A", styles) == DARK  # none given -> higher contrast
    assert text_colour_for("#4E3B2C", styles) == LIGHT  # not on the list -> higher contrast


def _check_inside(ti, layout):
    for b in ti.blocks:
        left, top, right, bottom = b.box
        assert SAFE_TOP <= top < bottom <= SAFE_BOTTOM, b.name
        assert right - left <= layout["max_width_px"] + 2, b.name
        assert 0 <= left and right <= W, b.name


@needs_raqm
@pytest.mark.parametrize("layout_name", ["centered_serif", "left_aligned", "tamil_large"])
def test_block_order_and_safe_area(layout_name, styles, fonts, sample_texts):
    layout = styles["layouts"][layout_name]
    ti = build_text_image(sample_texts, layout, fonts, LIGHT)
    assert [b.name for b in ti.blocks] == list(BLOCKS)
    tops = [b.box[1] for b in ti.blocks]
    assert tops == sorted(tops), "blocks must go quote, author, translation, meaning"
    _check_inside(ti, layout)
    # block centre slightly above the frame centre
    centre = (ti.blocks[0].box[1] + ti.blocks[-1].box[3]) / 2
    assert centre < 1920 / 2


@needs_raqm
def test_left_aligned_author_sits_at_right_end_of_quote(styles, fonts, sample_texts):
    layout = styles["layouts"]["left_aligned"]
    ti = build_text_image(sample_texts, layout, fonts, LIGHT)
    by = {b.name: b for b in ti.blocks}
    quote, author = by["quote"].box, by["author"].box
    assert abs(author[2] - quote[2]) <= 2, (quote, author)  # right edges line up
    assert author[0] > quote[0], "author must not start at the left margin"
    gap = author[1] - quote[3]
    other_gap = by["meaning"].box[1] - by["translation"].box[3]
    assert 0 <= gap < other_gap, "author sits closer under the quote than the other blocks"


@needs_raqm
def test_locked_text_is_drawn_byte_identical(styles, fonts, sample_texts):
    ti = build_text_image(sample_texts, styles["layouts"]["centered_serif"], fonts, LIGHT)
    by = {b.name: b for b in ti.blocks}
    assert by["quote"].text.encode() == sample_texts.quote.encode()
    assert by["meaning"].text.encode() == sample_texts.meaning.encode()
    assert by["author"].text.encode() == (AUTHOR_PREFIX + sample_texts.author_ta).encode()
    # wrapping only replaces spaces with line breaks: joining lines gives back the text
    for b in ti.blocks:
        assert " ".join(b.lines) == b.text.replace("\n", " ") or "\n".join(b.lines) == b.text


@needs_raqm
def test_long_text_wraps_and_shrinks_without_overflow(styles, fonts, sample_texts):
    layout = styles["layouts"]["centered_serif"]
    long = Texts(
        sample_texts.quote,
        sample_texts.author_ta,
        sample_texts.translation,
        " ".join([sample_texts.quote] * 6),  # copies of owner text, never new Tamil
    )
    ti = build_text_image(long, layout, fonts, LIGHT)
    meaning = next(b for b in ti.blocks if b.name == "meaning")
    assert len(meaning.lines) > 1, "long meaning must wrap"
    assert ti.scale >= 0.70
    _check_inside(ti, layout)


@needs_raqm
def test_way_too_long_text_stops_with_fit_error(styles, fonts, sample_texts):
    huge = Texts(
        " ".join([sample_texts.quote] * 12),
        sample_texts.author_ta,
        sample_texts.translation * 8,
        " ".join([sample_texts.quote] * 30),
    )
    with pytest.raises(RenderError) as e:
        build_text_image(huge, styles["layouts"]["centered_serif"], fonts, LIGHT)
    assert e.value.stage == "fit"
    assert "shorten" in e.value.detail


@needs_raqm
def test_empty_author_name_is_an_error(styles, fonts, sample_texts):
    t = Texts(sample_texts.quote, "", sample_texts.translation, sample_texts.meaning)
    with pytest.raises(RenderError) as e:
        build_text_image(t, styles["layouts"]["centered_serif"], fonts, LIGHT)
    assert "name_ta" in e.value.detail
