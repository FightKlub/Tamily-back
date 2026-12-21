"""Build the one still text image of a Short (brief §8 steps 3-6).

Four blocks, top to bottom: Tamil quote, "— <author in Tamil>", English translation, Tamil
meaning. Drawn once into a transparent 1080x1920 PNG that FFmpeg overlays for the whole Short.

Locked text (hard rule 2) is drawn exactly as given: never normalised, stripped or re-encoded.
Wrapping only inserts line breaks at existing spaces; the owner's own line breaks are kept.
Needs Pillow with libraqm for correct Tamil shaping (Linux / WSL / CI).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, features

from tools.errors import RenderError

W, H = 1080, 1920
SAFE_TOP, SAFE_BOTTOM = 160, 1500  # keep clear of YouTube's top bar and bottom UI
LINE_SPACING = 1.35  # line height = font size x this
MIN_SCALE, SCALE_STEP = 0.70, 0.05  # owner decision 2026-12-11: shrink to 70 % in 5 % steps
BLOCKS = ("quote", "author", "translation", "meaning")
TAMIL_BLOCKS = {"quote", "author", "meaning"}
AUTHOR_PREFIX = "— "


@dataclass(frozen=True)
class Texts:
    quote: str
    author_ta: str | None  # None = the owner chose "No author": no author line at all
    translation: str
    meaning: str

    def shown(self, order: Iterable[str]) -> list[str]:
        """The blocks this Short really has, in the layout's order."""
        return [n for n in order if n != "author" or self.author_ta is not None]

    def block(self, name: str) -> str:
        if name == "author":
            return AUTHOR_PREFIX + self.author_ta
        return {"quote": self.quote, "translation": self.translation, "meaning": self.meaning}[name]


@dataclass
class Block:
    name: str
    text: str  # exactly the source text (author: prefix + name_ta)
    lines: list[str]
    size: int
    box: tuple[int, int, int, int]  # left, top, right, bottom in the 1080x1920 frame


@dataclass
class TextImage:
    image: Image.Image
    blocks: list[Block]
    scale: float
    text_colour: str
    fonts: dict[str, Path] = field(default_factory=dict)

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.image.save(path, "PNG")
        return path


# ---------------------------------------------------------------- colour


def _rgb(hex_colour: str) -> tuple[int, int, int]:
    h = hex_colour.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _luminance(hex_colour: str) -> float:
    def lin(c: int) -> float:
        v = c / 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = (lin(c) for c in _rgb(hex_colour))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(a: str, b: str) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def pick_text_colour(background: str, light: str, dark: str) -> str:
    """Light or dark, whichever has the higher contrast with the background (brief §8.3)."""
    return light if contrast_ratio(background, light) >= contrast_ratio(background, dark) else dark


def text_colour_for(background: str, styles: dict) -> str:
    """The owner's font colour for this background (`text` in styles.yaml, owner 2026-12-20); a
    colour without one gets the light or dark text colour with the higher contrast."""
    for c in styles["colours"]:
        if c["hex"].upper() == background.upper() and c.get("text"):
            return c["text"]
    return pick_text_colour(background, **styles["text_colours"])


# ---------------------------------------------------------------- layout


def _font(path: Path, size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(str(path), size, layout_engine=ImageFont.Layout.RAQM)
    except OSError as e:
        raise RenderError("font", f"cannot load font {path}: {e}") from e


def _wrap(text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str] | None:
    """Greedy wrap at spaces. Keeps the owner's own line breaks. None if one word is too wide."""
    out: list[str] = []
    for para in text.split("\n"):
        words = para.split(" ")
        line = ""
        for word in words:
            trial = word if not line else f"{line} {word}"
            if font.getlength(trial) <= max_width:
                line = trial
                continue
            if not line:  # a single word wider than the box: must shrink
                return None
            out.append(line)
            line = word
            if font.getlength(line) > max_width:
                return None
        out.append(line)
    return out


def _try_layout(texts: Texts, layout: dict, fonts: dict[str, Path], scale: float):
    gap = round(layout["gap_px"] * scale)
    max_w = layout["max_width_px"]
    planned = []
    total_h = 0
    names = texts.shown(layout["order"])
    for name in names:
        size = max(1, round(layout["sizes"][name] * scale))
        font = _font(fonts["tamil" if name in TAMIL_BLOCKS else "english"], size)
        lines = _wrap(texts.block(name), font, max_w)
        if lines is None:
            return None
        line_h = round(size * LINE_SPACING)
        h = line_h * len(lines)
        planned.append((name, font, size, lines, line_h, h))
        total_h += h
    gaps = [gap] * (len(planned) - 1)
    if "author" in names and _author_quote_right(
        layout
    ):  # author sits close under the quote, like a signature
        gaps[names.index("author") - 1] = round(gap / 3)
    total_h += sum(gaps)

    top = round(layout["block_center_y"] * H - total_h / 2)
    if top < SAFE_TOP or top + total_h > SAFE_BOTTOM:
        return None
    return planned, top, gaps, total_h


def _author_quote_right(layout: dict) -> bool:
    return layout.get("author_align") == "quote_right"


def build_text_image(
    texts: Texts,
    layout: dict,
    fonts: dict[str, Path],
    text_colour: str,
) -> TextImage:
    """Lay out and draw the blocks (no author line if author_ta is None); wrap
    first, then shrink (min 70 %), else RenderError."""
    if features.check("raqm") is not True:
        raise RenderError(
            "font",
            "Pillow has no libraqm, so Tamil letters would not join correctly. "
            "Run the render in WSL/CI (see README).",
        )
    for name in BLOCKS:
        if name != "author" and not texts.block(name).strip():
            raise RenderError("text", f"block '{name}' is empty")
    if texts.author_ta is not None and not texts.author_ta.strip():
        raise RenderError("text", "author name in Tamil (name_ta) is empty")

    scale = 1.0
    while True:
        attempt = _try_layout(texts, layout, fonts, scale)
        if attempt is not None:
            break
        scale = round(scale - SCALE_STEP, 2)
        if scale < MIN_SCALE - 1e-9:
            raise RenderError(
                "fit",
                "the text is too long to fit even at 70 % size; please shorten the quote, "
                "translation or meaning",
            )
    planned, top, gaps, _ = attempt

    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    fill = (*_rgb(text_colour), 255)
    max_w = layout["max_width_px"]
    left_edge = (W - max_w) // 2
    blocks: list[Block] = []
    y = top
    quote_right = left_edge + max_w
    for idx, (name, font, size, lines, line_h, h) in enumerate(planned):
        x_min, x_max = W, 0
        for i, line in enumerate(lines):
            lw = font.getlength(line)
            if name == "author" and _author_quote_right(layout):
                x = max(left_edge, quote_right - lw)  # right end lines up with the quote's
            elif layout["align"] == "center":
                x = (W - lw) / 2
            else:
                x = left_edge
            cy = y + i * line_h + line_h / 2
            draw.text((x, cy), line, font=font, fill=fill, anchor="lm")
            x_min, x_max = min(x_min, int(x)), max(x_max, int(x + lw) + 1)
        blocks.append(Block(name, texts.block(name), lines, size, (x_min, y, x_max, y + h)))
        if name == "quote":
            quote_right = x_max
        y += h + (gaps[idx] if idx < len(gaps) else 0)

    return TextImage(img, blocks, scale, text_colour, dict(fonts))
