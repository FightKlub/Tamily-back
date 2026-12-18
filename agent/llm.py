"""Gemini over plain HTTP (free tier, AI Studio key), JSON-schema output.

The key comes from GEMINI_API_KEY (Actions) or ~/.tamily/gemini-key (owner's PC; TAMILY_KEY_DIR
overrides the folder, e.g. WSL reading the Windows one). It goes only in the `x-goog-api-key`
header and never appears in an error or repr. Tests use `FakeLLM`.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

API = "https://generativelanguage.googleapis.com/v1beta"
KEY_FILE = Path.home() / ".tamily" / "gemini-key"
KEY_CHARS = re.compile(r"[A-Za-z0-9_.\-]+")
TIMEOUT_S = 60
WAIT_429_S = 20  # one wait on a rate limit before trying the next model


class LLMError(Exception):
    def __init__(self, detail: str, status: int | None = None):
        self.stage = "llm"
        self.detail = detail
        self.status = status
        super().__init__(f"[llm] {detail}")


class LLM(Protocol):
    def json(self, prompt: str, schema: dict, purpose: str) -> dict: ...


def load_gemini_key(env: dict | None = None, key_file: Path = KEY_FILE) -> str:
    env = os.environ if env is None else env
    key = (env.get("GEMINI_API_KEY") or "").strip()
    if env.get("TAMILY_KEY_DIR") and key_file == KEY_FILE:
        key_file = Path(env["TAMILY_KEY_DIR"]) / KEY_FILE.name
    if not key and key_file.is_file():
        key = key_file.read_text(encoding="utf-8").strip()
    if not key:
        raise LLMError("no Gemini key: save it to C:\\Users\\jerom\\.tamily\\gemini-key with the "
                       "PowerShell command in docs/secrets.md")  # fmt: skip
    if not KEY_CHARS.fullmatch(key):
        raise LLMError("the Gemini key has unexpected characters: copy it again")
    return key


def _default_opener(req: urllib.request.Request, timeout: float):
    return urllib.request.urlopen(req, timeout=timeout)  # noqa: S310 (fixed https API)


class GeminiLLM:
    def __init__(self, key: str, models: list[str], opener=_default_opener,
                 timeout: float = TIMEOUT_S, temperature: float = 0.7,
                 wait_429_s: float = WAIT_429_S, sleep=time.sleep):  # fmt: skip
        if not models:
            raise LLMError("no Gemini model configured (config/agent.yaml)")
        self._key = key
        self.models = list(models)
        self._open = opener
        self.timeout = timeout
        self.temperature = temperature
        self.used_model: str | None = None
        self.wait_429_s = wait_429_s
        self._sleep = sleep

    def __repr__(self) -> str:
        return f"GeminiLLM(models={self.models!r})"

    def _hide(self, text: str) -> str:
        return text.replace(self._key, "***")

    def _post(self, model: str, body: dict) -> dict:
        req = urllib.request.Request(
            f"{API}/models/{model}:generateContent",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            method="POST",
            headers={"x-goog-api-key": self._key, "Content-Type": "application/json"},
        )
        try:
            with self._open(req, self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                msg = json.loads(raw).get("error", {}).get("message", "")
            except (ValueError, AttributeError):
                msg = raw[:300]
            raise LLMError(self._hide(f"Gemini {model}: HTTP {e.code} {msg}"), e.code) from None
        except ValueError:
            raise LLMError("Gemini request could not be built (check the key)") from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            reason = getattr(e, "reason", e)
            raise LLMError(self._hide(f"Gemini {model}: cannot reach the API ({reason})")) from None

    def json(self, prompt: str, schema: dict, purpose: str = "") -> dict:
        body = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseJsonSchema": schema,
                "temperature": self.temperature,
            },
        }
        last: LLMError | None = None
        for model in self.models:
            try:
                try:
                    data = self._post(model, body)
                except LLMError as e:
                    if e.status != 429:
                        raise
                    self._sleep(self.wait_429_s)  # free-tier per-minute limit: wait once
                    data = self._post(model, body)
            except LLMError as e:
                unknown = e.status in (400, 404) and "model" in e.detail.lower()
                if unknown or e.status in (403, 429) or (e.status or 0) >= 500:
                    last = e  # gone / not free / rate-limited / overloaded: try the next one
                    continue
                raise
            self.used_model = model
            return _parse(data, model)
        raise last or LLMError("no Gemini model answered")


def _parse(data: dict, model: str) -> dict:
    try:
        cand = data["candidates"][0]
        text = "".join(p.get("text", "") for p in cand["content"]["parts"])
    except (KeyError, IndexError, TypeError):
        reason = (data.get("promptFeedback") or {}).get("blockReason") or "no candidates"
        raise LLMError(f"Gemini {model}: empty answer ({reason})") from None
    try:
        out = json.loads(text)
    except ValueError:
        raise LLMError(f"Gemini {model}: answer is not JSON: {text[:200]}") from None
    if not isinstance(out, dict):
        raise LLMError(f"Gemini {model}: answer is not a JSON object")
    return out


class FakeLLM:
    """Test stand-in. `answers[purpose]` is a dict, a list (one per call), an exception, or a
    callable(prompt) -> dict."""

    def __init__(self, answers: dict | None = None):
        self.answers = answers or {}
        self.calls: list[tuple[str, str]] = []

    def json(self, prompt: str, schema: dict, purpose: str = "") -> dict:
        self.calls.append((purpose, prompt))
        a = self.answers.get(purpose)
        if isinstance(a, list):
            a = a.pop(0) if a else LLMError("no more fake answers")
        if isinstance(a, Exception):
            raise a
        if callable(a):
            return a(prompt)
        if a is None:
            raise LLMError(f"fake: no answer for {purpose!r}")
        return dict(a)


Check = Callable[[dict], list[str]]


def ask(llm: LLM, prompt: str, schema: dict, purpose: str, attempts: int,
        check: Check | None = None) -> tuple[dict | None, list[str]]:  # fmt: skip
    """Try up to `attempts` times. Returns (answer, problems): answer is None if every attempt
    failed (problems say why), so the caller uses its fallback."""
    problems: list[str] = []
    for _ in range(attempts):
        try:
            out = llm.json(prompt, schema, purpose)
        except LLMError as e:
            problems.append(e.detail)
            continue
        bad = check(out) if check else []
        if not bad:
            return out, problems
        problems += bad
    return None, problems
