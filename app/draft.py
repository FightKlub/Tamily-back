"""Draft with Gemini (brief §3): suggestions for the English translation and the Tamil meaning,
which the owner edits and approves. The quote itself is only read, never sent back changed."""

from __future__ import annotations

from collections.abc import Callable

from agent.llm import LLM, LLMError
from app.server import ApiError
from tools.validate_config import quote_key

SCHEMA = {
    "type": "object",
    "properties": {"translation_en": {"type": "string"}, "meaning_ta": {"type": "string"}},
    "required": ["translation_en", "meaning_ta"],
}


def prompt(quote: str, author_en: str, source: str) -> str:
    return "\n".join(line for line in [
        "You help the owner of a channel of Tamil wisdom. Read this line"
        + (" by a Tamil writer or leader." if author_en else "."),
        f"Line: {quote}",
        f"Author: {author_en}" if author_en else "",
        f"Source: {source}" if source else "",
        "Write two drafts for the owner to edit:",
        "1. translation_en: a faithful, natural English translation, one sentence, at most 25 "
        "words.",
        "2. meaning_ta: what the line means, in simple modern Tamil, one or two short sentences, "
        "at most 25 words. Explain it in your own words; do not repeat the line itself.",
        "No quotation marks, no headings, no notes.",
    ] if line)  # fmt: skip


def draft(quote: object, author_en: object, source: object, llm: Callable[[], LLM]) -> dict:
    if not isinstance(quote, str) or not quote.strip() or len(quote) > 2000:
        raise ApiError("Type the quote first.")
    author_en = author_en if isinstance(author_en, str) else ""
    source = source if isinstance(source, str) else ""
    try:
        d = llm().json(prompt(quote, author_en, source), SCHEMA, "draft")
    except LLMError as e:
        raise ApiError(f"Gemini did not answer: {e.detail} Try again in a minute.", 502) from e
    t = str(d.get("translation_en") or "").strip()
    m = str(d.get("meaning_ta") or "").strip()
    if not t or not m or quote_key(m) == quote_key(quote):
        raise ApiError("Gemini sent an incomplete draft. Try again.", 502)
    return {"translation_en": t, "meaning": m}
