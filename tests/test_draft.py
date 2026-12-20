"""Phase 6 slice 3: Draft with Gemini (fake Gemini; the quote is read from config, never typed)."""

from __future__ import annotations

import pytest

from agent.llm import FakeLLM, LLMError
from app.draft import draft
from app.server import ApiError
from tests.frozen import DEFAULT_CONFIG
from tools.validate_config import load_yaml_text

QUOTE = next(e for e in load_yaml_text((DEFAULT_CONFIG / "content" / "2026-12.yaml")
             .read_text("utf-8")) if e["date"] == "2026-12-15")["quote"]  # fmt: skip
WORDS = QUOTE.split(" ")


def test_draft_returns_both_texts_and_sends_the_quote_unchanged():
    llm = FakeLLM({"draft": {"translation_en": " Every town is ours. ", "meaning_ta": WORDS[0]}})
    out = draft(QUOTE, "Kaniyan Poongundranar", "Purananuru 192", lambda: llm)
    assert out == {"translation_en": "Every town is ours.", "meaning": WORDS[0]}
    assert f"Line: {QUOTE}\n" in llm.calls[0][1]  # byte-exact in the prompt


BAD = [{"translation_en": "", "meaning_ta": "x"}, {"translation_en": "x", "meaning_ta": ""},
       {"translation_en": "x", "meaning_ta": QUOTE + " "}]  # fmt: skip


@pytest.mark.parametrize("answer", BAD)
def test_incomplete_or_repeating_draft_refused(answer):
    with pytest.raises(ApiError, match="incomplete"):
        draft(QUOTE, "A", "", lambda: FakeLLM({"draft": answer}))


def test_gemini_down_or_no_key_gives_a_clear_message():
    with pytest.raises(ApiError, match="Gemini did not answer") as e:
        draft(QUOTE, "A", "", lambda: FakeLLM({"draft": LLMError("HTTP 429 quota", 429)}))
    assert e.value.status == 502

    def no_key():
        raise LLMError("no Gemini key: save it first")

    with pytest.raises(ApiError, match="no Gemini key"):
        draft(QUOTE, "A", "", no_key)


def test_empty_quote_refused():
    with pytest.raises(ApiError, match="quote"):
        draft("  ", "A", "", lambda: FakeLLM())
