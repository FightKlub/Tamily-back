"""The API's routes: one place that wires the server to config editing, drafts, runs and files."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from agent.llm import LLM
from app import config_edit as ce
from app.draft import draft
from app.server import Routes
from tools.validate_config import DEFAULT_CONFIG, ROOT


@dataclass
class AppSettings:
    repo: Path = ROOT  # Tamily-back: git commits + pushes happen here
    config_dir: Path = DEFAULT_CONFIG
    store: Path = Path("~/.tamily-store").expanduser()
    output: Path | None = None  # Videos\Tamily (WSL path); None = agent.yaml output_dir
    runs: Path = field(default_factory=lambda: ROOT / "runs")
    push: bool = True  # tests: commit only
    llm: Callable[[], LLM] | None = None  # tests: a fake Gemini; None = the real one


def _gemini(s: AppSettings) -> Callable[[], LLM]:
    def make() -> LLM:
        from agent.llm import GeminiLLM, load_gemini_key
        from agent.state import load_agent_settings

        return GeminiLLM(load_gemini_key(), load_agent_settings(s.config_dir).models)

    return make


def build_routes(s: AppSettings) -> Routes:
    r = Routes()
    r.add_get("/api/health", lambda q, b: {"ok": True})

    # config
    r.add_get("/api/month", lambda q, b: ce.month_data(s.config_dir, q.get("m", "")))
    r.add_post("/api/save_entry", lambda q, b: ce.save_entry(
        s.config_dir, b.get("entry"), b.get("sha"), s.repo, s.push))  # fmt: skip
    r.add_post("/api/save_author", lambda q, b: ce.save_author(
        s.config_dir, b.get("id"), b.get("name_ta"), b.get("sha"), s.repo, s.push))  # fmt: skip
    r.add_post("/api/save_styles", lambda q, b: ce.save_styles(
        s.config_dir, b.get("text"), b.get("sha"), s.repo, s.push))  # fmt: skip

    # Draft with Gemini
    r.add_post("/api/draft", lambda q, b: draft(b.get("quote"), b.get("author"), b.get("source"),
                                                s.llm or _gemini(s)))  # fmt: skip
    return r
