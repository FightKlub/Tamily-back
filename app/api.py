"""The API's routes: one place that wires the server to config editing, drafts, runs and files."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from agent.llm import LLM
from app import config_edit as ce
from app import files, progress
from app.draft import draft
from app.runs import Runs, pid_alive
from app.server import ApiError, Routes
from tools.storage import LocalStorage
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
    alive: Callable[[int, str], bool] = pid_alive  # tests: fake process check
    command: Callable[[list[str]], list[str]] | None = None  # tests: a fake agent
    opener: Callable[[str], None] | None = None  # tests: instead of Windows Explorer


def output_dir(s: AppSettings) -> Path | None:
    """Videos\\Tamily (WSL path): the setting, else output_dir in config/agent.yaml."""
    if s.output:
        return s.output
    from agent.state import load_agent_settings

    out = load_agent_settings(s.config_dir).output_dir
    return Path(out).expanduser() if out else None


def make_runs(s: AppSettings) -> Runs:
    return Runs(s.repo, s.runs, s.store, output_dir(s), s.config_dir, s.push, alive=s.alive,
                command=s.command)  # fmt: skip


def run_detail(s: AppSettings, key: str) -> dict:
    if not key or "/" in key or ".." in key or "\\" in key:
        raise ApiError("run not found", 404)
    r = progress.read_run(s.runs / key, s.alive)
    if r is None:
        raise ApiError("run not found", 404)
    own = s.runs / key / "config"  # a test run's copy
    entries = ce.all_entries(own if own.is_dir() else s.config_dir)
    entry = next((e for e in entries if str(e.get("date")) == r["date"]), {})
    r["quote"] = entry.get("quote") or ""
    r["own_colour"] = bool(entry.get("background"))
    return r


def _gemini(s: AppSettings) -> Callable[[], LLM]:
    def make() -> LLM:
        from agent.llm import GeminiLLM, load_gemini_key
        from agent.state import load_agent_settings

        return GeminiLLM(load_gemini_key(), load_agent_settings(s.config_dir).models)

    return make


def build_routes(s: AppSettings, runs: Runs | None = None) -> Routes:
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

    # runs + progress
    runs = runs or make_runs(s)
    r.add_post("/api/create", lambda q, b: runs.create(b.get("date"), b.get("mode", "create"),
                                                       b.get("simulate")))  # fmt: skip
    r.add_post("/api/retry", lambda q, b: runs.retry(b.get("run"), b.get("stage")))
    r.add_get("/api/runs", lambda q, b: {"runs": progress.list_runs(s.runs, s.alive),
                                         "active": runs.active()})  # fmt: skip
    r.add_get_prefix("/api/runs/", lambda key, q: run_detail(s, key))

    # files, delete, open folder
    store = LocalStorage(s.store)

    def get_file(rest: str, q: dict) -> Path:
        out = output_dir(s)
        date, _, name = rest.partition("/")
        if out is None:
            raise ApiError("no output folder set (output_dir in config/agent.yaml)", 404)
        return files.output_file(out, date, name)

    def delete(q: dict, b: dict) -> dict:
        try:
            with runs.lock:  # no run starts between the check and the delete
                busy = runs.active()
                busy_date = progress.read_run(s.runs / busy, s.alive)["date"] if busy else None
                out = files.delete_day(store, output_dir(s), s.config_dir, b.get("date"),
                                       busy_date)  # fmt: skip
        finally:  # also when the video was open: the tracks are already recorded
            history = runs.commit_history()
        return {**out, "history": history}

    r.add_get("/api/day", lambda q, b: files.day_files(store, output_dir(s), q.get("d"),
                                                        s.config_dir))  # fmt: skip
    r.add_get_prefix("/api/files/", get_file)
    r.add_post("/api/delete", delete)
    r.add_post("/api/open_folder", lambda q, b: files.open_folder(output_dir(s), b.get("date"),
                                                                  s.opener))  # fmt: skip
    return r


def startup(s: AppSettings, runs: Runs | None = None) -> dict:
    """Once when the server starts (after it has its port): 7-day cleanup (tracks recorded
    first; skipped while a run is still going), then commit + push history.json if it changed."""
    runs = runs or make_runs(s)
    with runs.lock:
        busy = runs.active()
        gone = [] if busy else files.clean_old(LocalStorage(s.store), s.config_dir)
    if busy:
        runs.adopt()
    return {"cleaned": gone, "history": runs.commit_history()}
