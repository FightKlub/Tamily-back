"""Make one Short (brief §5-6):

    python -m agent.run --date 2026-12-15 [--mode create|rerender|fresh]
        [--store DIR] [--fake-llm] [--simulate director_invalid|critic_render|...|music_no_gpu]

Events go to runs/<run>/events.jsonl (the local app reads them for the progress panel).
Render + Critic need ffmpeg, tesseract and Pillow with raqm, music needs the ACE-Step venv
(scripts/music_setup.sh): run in WSL.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

from agent.events import JsonlSink, Reporter, explain, load_errors
from agent.events import _now as now_iso
from agent.graph import Deps, run
from agent.llm import FakeLLM, GeminiLLM, load_gemini_key
from agent.state import load_agent_settings
from tools import assets as asset_store
from tools.storage import LocalStorage, Storage, put_file
from tools.validate_config import DEFAULT_CONFIG, ROOT

SIMULATIONS = ("director_invalid", "critic_render", "critic_render_once", "critic_asset",
               "critic_asset_once", "llm_down", "llm_429", "unknown_error", "music_no_gpu",
               "music_oom")  # fmt: skip
DEFAULT_STORE = Path("~/.tamily-store")  # entries/<date>/: assets.json, music.wav, short.mp4, ...


def local_music(store: Storage, reporter: Reporter, work: Path, styles: dict,
                config_dir: Path, simulate: str | None = None):  # fmt: skip
    """(mood, date) -> one new ACE-Step track on the laptop GPU, saved into the entry's folder.
    Its prompt + seed pair is new: never in history.json, never held by any entry."""
    from agent.plan import load_history
    from music.runner import load_settings, make_track, pick_seed, used_pairs

    def make(mood: str, date: str) -> dict:
        prompt = styles["music_moods"][mood]
        used = used_pairs(load_history(config_dir), asset_store.known_tracks(store))
        seed = pick_seed(prompt, used)
        run_id = time.strftime(f"music-{date}-%H%M%S")
        reporter.emit("assets", "music_gen", "running", started=now_iso(),
                      note=f"making '{mood}' music on the GPU (about 2-3 min)")  # fmt: skip
        try:
            wav, m = make_track(prompt, seed, work / run_id, load_settings(config_dir), run_id,
                                on_event=reporter.relay, simulate=simulate)  # fmt: skip
            put_file(store, asset_store.music_path(date), wav)
        except Exception as e:
            detail = getattr(e, "report", None) or str(e)
            reporter.emit("assets", "music_gen", "failed", ended=now_iso(), error=detail,
                          **explain(detail, reporter.errors))  # fmt: skip
            raise
        reporter.emit(
            "assets",
            "music_gen",
            "done",
            ended=now_iso(),
            note=f"{m['timings_s'].get('total')} s, peak GPU {m.get('peak_gpu_gb')} GB",
        )
        return {"id": f"{mood}-{run_id}", "prompt": prompt, "seed": int(m["seed"])}

    return make


FAKE_ANSWERS = {"director": {"mood": "calm", "colour": "sage", "layout": "centered_serif"},
                "upload_text": {"title_ta": "-", "title_en": "Test Short", "line_ta": "-",
                                "line_en": "Test line.", "hashtags": ["#Test"]}}  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m agent.run")
    ap.add_argument("--date", required=True)
    ap.add_argument("--mode", choices=["create", "rerender", "fresh"], default="create")
    ap.add_argument("--store", type=Path, default=DEFAULT_STORE, help="asset store folder")
    ap.add_argument(
        "--output",
        type=Path,
        help="finished Shorts folder (default: output_dir in config/agent.yaml)",
    )
    ap.add_argument("--fake-llm", action="store_true", help="no Gemini (offline tests)")
    ap.add_argument("--simulate", choices=SIMULATIONS)
    ap.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    ap.add_argument(
        "--history-out",
        type=Path,
        help="also write this run's history rows here",
    )
    ap.add_argument("--run-dir", type=Path, help="work folder (default runs/<date>-<time>)")
    ap.add_argument("--run-key", help="name of this run's folder under runs/")
    a = ap.parse_args(argv)

    run_id = a.run_key or time.strftime(f"{a.date}-%H%M%S")
    work = a.run_dir or ROOT / "runs" / run_id
    work.mkdir(parents=True, exist_ok=True)
    with Heartbeat(work / "heartbeat"):
        try:
            summary = _make(a, run_id, work)
        except Exception as e:  # the app shows the failed stage from events.jsonl
            write_result(work, {"state": "failed", "error": str(e)[-1500:]})
            raise
    write_result(work, {"state": "stopped" if summary["stopped"] else "done", **summary})
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 1 if summary["stopped"] else 0


HEARTBEAT_S = 30  # brief §9: no sign of life for 3 min -> the app shows "stalled"


class Heartbeat:
    """Touches `path` every 30 s while the run lives: the app tells running from stalled."""

    def __init__(self, path: Path, every: float = HEARTBEAT_S):
        self.path, self.every, self._stop = Path(path), every, threading.Event()
        self._thread = threading.Thread(target=self._loop, name="heartbeat", daemon=True)

    def _loop(self) -> None:
        while True:
            try:
                self.path.write_text(now_iso(), encoding="utf-8")
            except OSError:
                pass  # status only: never stops the run
            if self._stop.wait(self.every):
                return

    def __enter__(self) -> Heartbeat:
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join(timeout=5)


def write_result(work: Path, result: dict) -> None:
    """runs/<run>/result.json: written once, when the run ends (the app's 'finished' signal)."""
    tmp = work / "result.json.part"
    tmp.write_text(json.dumps({**result, "ended": now_iso()}, ensure_ascii=False, indent=2),
                   encoding="utf-8")  # fmt: skip
    tmp.replace(work / "result.json")


def _make(a, run_id: str, work: Path) -> dict:
    reporter = Reporter(JsonlSink(work / "events.jsonl"), run_id, load_errors(a.config))
    settings = load_agent_settings(a.config)
    llm = FakeLLM(FAKE_ANSWERS) if a.fake_llm else GeminiLLM(load_gemini_key(), settings.models)
    store = LocalStorage(a.store.expanduser())
    output = a.output or (Path(settings.output_dir) if settings.output_dir else None)
    output = output.expanduser() if output else None
    deps = Deps(store=store, llm=llm, make_music=lambda m, d: {}, workdir=work,
                config_dir=a.config, settings=settings, output_dir=output)  # fmt: skip
    music_sim = a.simulate.removeprefix("music_") if (a.simulate or "").startswith("music_") \
        else None  # fmt: skip
    deps.make_music = local_music(store, reporter, work / "music", deps.styles, a.config,
                                  music_sim)  # fmt: skip
    state = run(a.date, deps, reporter, a.mode, a.simulate)
    summary = {k: state.get(k) for k in ("stopped", "flagged", "upload_fallback", "published")}
    summary["plan"] = {k: (state.get("plan") or {}).get(k) for k in ("mood", "colour", "layout",
                                                                     "picked_by")}  # fmt: skip
    summary["track"] = (state.get("assets") or {}).get("track")
    summary["events"] = str(work / "events.jsonl")
    if a.history_out and state.get("history_rows"):
        from agent.history import write_rows

        write_rows(state["history_rows"], a.history_out)
        summary["history_out"] = str(a.history_out)
    return summary


if __name__ == "__main__":
    sys.exit(main())
