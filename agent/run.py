"""Make one Short (brief §5-6):

    uv run python -m agent.run --date 2026-12-15 [--mode create|rerender|fresh]
        [--local DIR] [--fake-llm] [--simulate director_invalid|critic_render|critic_asset|...]

Storage = the real bucket unless --local. Events go to runs/<run>/events.jsonl (Phase 6:
Supabase). Render + Critic need ffmpeg, tesseract and Pillow with raqm: run in WSL or CI.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
import time
from pathlib import Path

from agent.events import JsonlSink, Reporter, load_errors
from agent.events import _now as now_iso
from agent.graph import Deps, run
from agent.llm import FakeLLM, GeminiLLM, load_gemini_key
from agent.state import load_agent_settings
from agent.status_db import Heartbeat, SupabaseSink, TeeSink, actions_url, close_status, open_status
from tools import assets as asset_store
from tools.storage import connect, put_file
from tools.validate_config import DEFAULT_CONFIG, ROOT

SIMULATIONS = ("director_invalid", "critic_render", "critic_render_once", "critic_asset",
               "critic_asset_once", "llm_down", "llm_429", "unknown_error")  # fmt: skip


def live_kaggle(store, reporter: Reporter, work: Path, styles: dict):
    """Empty mood -> one live Kaggle track, saved straight into the entry's folder."""

    def job(mood: str, date: str) -> dict:
        from kaggle.jobs import make_job
        from kaggle.run_job import MusicJob
        from kaggle.settings import load_settings

        reporter.emit("assets", "music_gen", "waiting",
                      note=f"no ready '{mood}' track: waiting for Kaggle")  # fmt: skip
        prompt = styles["music_moods"][mood]
        run_id = time.strftime(f"live-{date}-%H%M%S")
        job_runner = MusicJob(load_settings(), on_event=reporter.relay)  # notebook steps
        try:
            wav = job_runner.run(make_job(run_id, prompt), work / run_id)
            seed = json.loads((wav.parent / "manifest.json").read_text(encoding="utf-8"))["seed"]
            put_file(store, asset_store.music_path(date), wav)
        except Exception as e:
            reporter.emit("assets", "music_gen", "failed", ended=now_iso(),
                          error=getattr(e, "report", None) or str(e))  # fmt: skip
            raise
        reporter.emit("assets", "music_gen", "done", ended=now_iso())
        return {"id": f"{mood}-{run_id}", "prompt": prompt, "seed": int(seed)}

    return job


FAKE_ANSWERS = {"director": {"mood": "calm", "colour": "sage", "layout": "centered_serif"},
                "upload_text": {"title_ta": "-", "title_en": "Test Short", "line_ta": "-",
                                "line_en": "Test line.", "hashtags": ["#Test"]}}  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m agent.run")
    ap.add_argument("--date", required=True)
    ap.add_argument("--mode", choices=["create", "rerender", "fresh"], default="create")
    ap.add_argument("--local", type=Path, help="a folder instead of the Supabase bucket")
    ap.add_argument("--fake-llm", action="store_true", help="no Gemini (offline tests)")
    ap.add_argument("--simulate", choices=SIMULATIONS)
    ap.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    ap.add_argument(
        "--history-out",
        type=Path,
        help="also write this run's history rows here (Actions pushes them)",
    )
    ap.add_argument("--run-dir", type=Path, help="work folder (default runs/<date>-<time>)")
    ap.add_argument("--run-key", help="status-table id of this run (the worker: job-<id>)")
    ap.add_argument("--status", choices=["auto", "db", "file"], default="auto",
                    help="db = Supabase status table + events.jsonl; file = events.jsonl only; "
                    "auto = db when a Supabase key is available")  # fmt: skip
    a = ap.parse_args(argv)

    run_id = a.run_key or time.strftime(f"{a.date}-%H%M%S")
    work = a.run_dir or ROOT / "runs" / run_id
    jsonl = JsonlSink(work / "events.jsonl")
    status = "file" if a.status == "auto" and a.local else a.status  # --local: offline run
    db, db_run = open_status(status, run_id, "short", a.date, a.mode)
    sink = TeeSink(jsonl, SupabaseSink(db, db_run, actions_url())) if db else jsonl
    reporter = Reporter(sink, run_id, load_errors(a.config))
    settings = load_agent_settings(a.config)
    llm = FakeLLM(FAKE_ANSWERS) if a.fake_llm else GeminiLLM(load_gemini_key(), settings.models)
    store = connect(a.local)
    deps = Deps(store=store, llm=llm, live_job=lambda m, d: None, workdir=work,
                config_dir=a.config, settings=settings)  # fmt: skip
    deps.live_job = live_kaggle(store, reporter, work / "kaggle", deps.styles)
    beat = Heartbeat(db, db_run) if db else contextlib.nullcontext()
    try:
        with beat:
            state = run(a.date, deps, reporter, a.mode, a.simulate)
    except BaseException as e:
        close_status(db, db_run, "failed", note=f"{type(e).__name__}: {e}")
        raise
    stopped = state.get("stopped")
    close_status(db, db_run, "failed" if stopped else "done", bool(state.get("flagged")),
                 f"stopped: {stopped}" if stopped else None)  # fmt: skip
    summary = {k: state.get(k) for k in ("stopped", "flagged", "upload_fallback", "published")}
    summary["plan"] = {k: (state.get("plan") or {}).get(k) for k in ("mood", "colour", "layout",
                                                                     "picked_by")}  # fmt: skip
    summary["track"] = (state.get("assets") or {}).get("track")
    summary["events"] = str(work / "events.jsonl")
    summary["status_run"] = db_run
    if a.history_out and state.get("history_rows"):
        from agent.history import write_rows

        write_rows(state["history_rows"], a.history_out)
        summary["history_out"] = str(a.history_out)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 1 if state.get("stopped") else 0


if __name__ == "__main__":
    sys.exit(main())
