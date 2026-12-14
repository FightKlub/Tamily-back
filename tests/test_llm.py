"""Gemini client + agent settings (Phase 4 slice 1). Live test: TAMILY_LIVE=1 + key file."""

from __future__ import annotations

import io
import json
import os
import urllib.error

import pytest

from agent.llm import FakeLLM, GeminiLLM, LLMError, ask, load_gemini_key
from agent.state import Entry, Plan, load_agent_settings

KEY = "AIzaFAKEFAKEFAKE_test-key"
SCHEMA = {"type": "object", "properties": {"mood": {"type": "string"}}, "required": ["mood"]}


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def _answer(obj) -> bytes:
    text = obj if isinstance(obj, str) else json.dumps(obj)
    return json.dumps({"candidates": [{"content": {"parts": [{"text": text}]}}]}).encode()


class FakeHTTP:
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def __call__(self, req, timeout):
        self.calls.append(req)
        assert req.get_header("X-goog-api-key") == KEY
        assert "key=" not in req.full_url
        r = self.replies.pop(0)
        if isinstance(r, tuple):
            code, msg = r
            body = json.dumps({"error": {"code": code, "message": msg}}).encode()
            raise urllib.error.HTTPError(req.full_url, code, msg, {}, io.BytesIO(body))
        return _Resp(r)


def test_request_shape_and_answer():
    http = FakeHTTP([_answer({"mood": "calm"})])
    llm = GeminiLLM(KEY, ["gemini-x"], opener=http)
    assert llm.json("pick", SCHEMA) == {"mood": "calm"}
    req = http.calls[0]
    assert req.full_url.endswith("/v1beta/models/gemini-x:generateContent")
    body = json.loads(req.data)
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    assert body["generationConfig"]["responseJsonSchema"] == SCHEMA
    assert llm.used_model == "gemini-x"


def test_unknown_or_busy_model_falls_through_to_next():
    http = FakeHTTP([(404, "models/a is not found"), (503, "high demand"),
                     _answer({"mood": "sad"})])  # fmt: skip
    llm = GeminiLLM(KEY, ["a", "b", "c"], opener=http)
    assert llm.json("p", SCHEMA) == {"mood": "sad"} and llm.used_model == "c"


def test_429_waits_once_then_tries_next_model():
    waits = []
    http = FakeHTTP([(429, f"Resource exhausted for {KEY}"), (429, "again"),
                     _answer({"mood": "sad"})])  # fmt: skip
    llm = GeminiLLM(KEY, ["a", "b"], opener=http, sleep=waits.append, wait_429_s=20)
    assert llm.json("p", SCHEMA) == {"mood": "sad"} and llm.used_model == "b"
    assert waits == [20]


def test_429_on_every_model_is_raised_with_status_and_no_key():
    http = FakeHTTP([(429, f"Resource exhausted for {KEY}")] * 4)
    with pytest.raises(LLMError) as e:
        GeminiLLM(KEY, ["a", "b"], opener=http, sleep=lambda s: None).json("p", SCHEMA)
    assert e.value.status == 429 and KEY not in str(e.value)


def test_403_moves_to_next_model():
    http = FakeHTTP([(403, "not available on the free tier"), _answer({"mood": "calm"})])
    assert GeminiLLM(KEY, ["a", "b"], opener=http).json("p", SCHEMA) == {"mood": "calm"}


def test_non_json_answer_is_an_error():
    with pytest.raises(LLMError, match="not JSON"):
        GeminiLLM(KEY, ["a"], opener=FakeHTTP([_answer("sure! calm")])).json("p", SCHEMA)


def test_key_never_in_repr():
    assert KEY not in repr(GeminiLLM(KEY, ["a"]))


def test_load_key_env_file_and_bad_chars(tmp_path):
    f = tmp_path / "gemini-key"
    f.write_text(" from-file\n", encoding="utf-8")
    assert load_gemini_key({"GEMINI_API_KEY": "env-key"}, f) == "env-key"
    assert load_gemini_key({}, f) == "from-file"
    with pytest.raises(LLMError, match="docs/secrets.md"):
        load_gemini_key({}, tmp_path / "none")
    with pytest.raises(LLMError, match="unexpected characters") as e:
        load_gemini_key({"GEMINI_API_KEY": "abc def"}, f)
    assert "abc def" not in str(e.value)


def test_key_dir_override(tmp_path):
    (tmp_path / "gemini-key").write_text("dir-key", encoding="utf-8")
    assert load_gemini_key({"TAMILY_KEY_DIR": str(tmp_path)}) == "dir-key"


def test_ask_retries_then_gives_up_for_fallback():
    llm = FakeLLM({"d": [LLMError("429", 429), {"mood": "nope"}]})
    out, problems = ask(llm, "p", SCHEMA, "d", attempts=2,
                        check=lambda a: [] if a["mood"] == "calm" else ["bad mood"])  # fmt: skip
    assert out is None and problems == ["429", "bad mood"]
    out, _ = ask(FakeLLM({"d": {"mood": "calm"}}), "p", SCHEMA, "d", attempts=2)
    assert out == {"mood": "calm"}


def test_agent_settings_load():
    s = load_agent_settings()
    assert s.models[0] == s.gemini_model and s.recent_colours == 4 and s.max_retries == 2


def test_models_keep_text_bytes():
    raw = "a‌ b  c "
    e = Entry(date="2026-12-15", quote=raw, author_id="x", author_ta=raw, meaning=raw,
              translation=raw)  # fmt: skip
    assert e.texts().quote == raw and e.texts().meaning == raw
    p = Plan(date="d", quote=raw, author_ta=raw, translation=raw, meaning=raw, mood="calm",
             colour="terracotta", colour_hex="#B5653B", layout="centered_serif")  # fmt: skip
    assert p.texts() == e.texts()


@pytest.mark.skipif(os.environ.get("TAMILY_LIVE") != "1", reason="live: TAMILY_LIVE=1 + key")
def test_live_gemini_json():
    s = load_agent_settings()
    llm = GeminiLLM(load_gemini_key(), s.models)
    schema = {"type": "object", "properties": {"mood": {"type": "string",
              "enum": ["calm", "sad"]}}, "required": ["mood"]}  # fmt: skip
    out = llm.json("Mood of: 'a quiet evening by the river'. JSON only.", schema)
    assert out["mood"] in ("calm", "sad")
