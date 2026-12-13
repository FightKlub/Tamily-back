"""End to end (Phase 4 slice 6): a normal entry -> a valid Short with the REAL render and
Critic (WSL/CI), local store, fake Gemini. Brief test: "normal entry end-to-end -> valid MP4"."""

from __future__ import annotations

import json
import subprocess

from agent.events import ListSink, Reporter, load_errors
from agent.graph import Deps, run
from agent.llm import FakeLLM
from kaggle import pool as pool_mod
from tests.conftest import AGENT_DATE, assert_text_lock, needs_ffmpeg, needs_raqm, needs_tesseract
from tools.critic import critic
from tools.storage import LocalStorage, get_file

pytestmark = [needs_raqm, needs_ffmpeg, needs_tesseract]

UPLOAD = {"title_ta": "T", "title_en": "Kinship", "line_ta": "L", "line_en": "About kinship.",
          "hashtags": ["#Wisdom"]}  # fmt: skip


def test_normal_entry_makes_valid_short(agent_cfg, tmp_path):
    store = LocalStorage(tmp_path / "bucket")
    tone = tmp_path / "tone.wav"
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                    "sine=frequency=220:sample_rate=48000:duration=20", "-af",
                    "loudnorm=I=-14:TP=-1.5:LRA=11", "-ar", "48000", str(tone)],
                   check=True)  # fmt: skip
    store.put("pool/calm/calm-1.wav", tone.read_bytes())
    track = {
        "id": "calm-1",
        "mood": "calm",
        "prompt": "calm prompt",
        "seed": 7,
        "path": "pool/calm/calm-1.wav",
    }
    pool_mod.save_pool({"tracks": [track]}, store)
    llm = FakeLLM({"director": {"mood": "calm"}, "upload_text": UPLOAD})
    deps = Deps(store=store, llm=llm, live_job=lambda m, d: None, workdir=tmp_path / "work",
                config_dir=agent_cfg)  # fmt: skip
    sink = ListSink()
    state = run(AGENT_DATE, deps, Reporter(sink, "e2e", load_errors(agent_cfg)))
    assert_text_lock(state, agent_cfg)
    assert state["published"] and not state["flagged"] and state["faults"] == []
    mp4 = get_file(store, f"entries/{AGENT_DATE}/short.mp4", tmp_path / "out.mp4")
    plan = state["plan"]
    from agent.state import Plan

    p = Plan(**plan)
    assert critic(mp4, p.texts(), p.layout, p.colour_hex, deps.styles) == []
    upload = store.get(f"entries/{AGENT_DATE}/upload.txt").decode("utf-8")
    assert upload == state["upload_text"]
    hist = json.loads((agent_cfg / "history.json").read_text("utf-8"))
    assert hist[-1]["music_track"] == "calm-1" and hist[-1]["background"] == p.colour_hex
    assert [e["status"] for e in sink.events if e["status"] != "running"] == ["done"] * 8
