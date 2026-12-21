"""LangGraph agent routing (Phase 4 slice 4-5) with fakes for Gemini, render and Critic, so it
runs anywhere. Brief tests: invalid plan retries once then style defaults; Critic failures route
to Render / Asset resolver and stop after 2 retries with the human-review flag; quote identical
in every output."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent.events import ListSink, Reporter, load_errors
from agent.graph import Deps, run
from agent.llm import FakeLLM, LLMError
from tests.conftest import AGENT_DATE, assert_text_lock, set_entry
from tools.critic import fault
from tools.storage import LocalStorage, exists

UPLOAD = {"title_ta": "T", "title_en": "A quote of kinship", "line_ta": "L",
          "line_en": "About kinship.", "hashtags": ["#Wisdom", "#Kinship"]}  # fmt: skip


class Calls:
    def __init__(self):
        self.render = 0
        self.critic = 0
        self.music = 0  # tracks made (fake ACE-Step)


def _deps(cfg, tmp_path, calls, director=None, critic_faults=None, upload=UPLOAD):
    store = LocalStorage(tmp_path / "store")

    def fake_render(job, styles):
        calls.render += 1
        Path(job.out).write_bytes(
            b"mp4 " + job.background_hex.encode() + Path(job.music).read_bytes()
        )

    def fake_critic(video, texts, layout, hexc, styles, simulate=None, attempt=0):
        calls.critic += 1
        out = list(critic_faults(calls.critic) if critic_faults else [])
        if simulate == "critic_render" or (simulate == "critic_render_once" and attempt == 0):
            out.append(fault("simulated", "render", "forced"))
        if simulate == "critic_asset" or (simulate == "critic_asset_once" and attempt == 0):
            out.append(fault("simulated", "music", "forced"))
        return out

    def make_music(mood, date):
        tid = f"{mood}-{calls.music}"
        calls.music += 1
        deps.store.put(f"entries/{date}/music.wav", b"RIFF" + tid.encode())  # the store in use
        return {"id": tid, "prompt": f"{mood} prompt", "seed": calls.music}

    llm = FakeLLM({"director": director or {"mood": "calm"}, "upload_text": upload})
    deps = Deps(store=store, llm=llm, make_music=make_music, workdir=tmp_path / "work",
                config_dir=cfg, render=fake_render, critic=fake_critic)  # fmt: skip
    return deps, store, llm


def _run(cfg, tmp_path, calls=None, mode="create", simulate=None, **kw):
    calls = calls or Calls()
    deps, store, llm = _deps(cfg, tmp_path, calls, **kw)
    sink = ListSink()
    state = run(AGENT_DATE, deps, Reporter(sink, "t1", load_errors(cfg)), mode, simulate)
    assert_text_lock(state, cfg)
    return state, sink.events, store, calls, llm


def _stages(events, status=None):
    return [e["stage"] for e in events if status is None or e["status"] == status]


def test_normal_entry_publishes(agent_cfg, tmp_path):
    state, events, store, calls, _ = _run(agent_cfg, tmp_path)
    assert not state["flagged"] and state["published"]
    assert calls.render == 1 and calls.critic == 1 and calls.music == 1
    assert exists(store, f"entries/{AGENT_DATE}/short.mp4")
    assert exists(store, f"entries/{AGENT_DATE}/upload.txt")
    hist = json.loads((agent_cfg / "history.json").read_text("utf-8"))
    assert hist[-1]["music_track"] == "calm-0" and hist[-1]["status"] == "published"
    assert hist[-1]["background"] == "#B5653B"  # the entry's own "terracotta"


def test_invalid_plan_retries_once_then_defaults(agent_cfg, tmp_path):
    state, events, *_, llm = _run(agent_cfg, tmp_path, simulate="director_invalid")
    assert [c[0] for c in llm.calls].count("director") == 2
    assert state["plan"]["picked_by"] == "default"
    assert [e["status"] for e in events if e["stage"] == "validate_plan"] == \
        ["running", "failed", "running", "failed"]  # fmt: skip
    assert ("style_default", "fallback") in [(e["stage"], e["status"]) for e in events]
    assert state["published"]


def test_gemini_down_director_falls_back_to_defaults(agent_cfg, tmp_path):
    state, events, *_ = _run(agent_cfg, tmp_path, director=LLMError("HTTP 429", 429))
    assert state["plan"]["picked_by"] == "default" and state["published"]


def test_critic_render_fault_goes_to_render(agent_cfg, tmp_path):
    state, events, store, calls, _ = _run(agent_cfg, tmp_path, simulate="critic_render_once")
    assert calls.render == 2 and calls.critic == 2
    order = [e["stage"] for e in events if e["status"] == "running"]
    i = order.index("retry_router")
    assert order[i + 1] == "render"  # not back through the Asset resolver
    assert order.count("asset_resolver") == 1
    assert not state["flagged"]


def test_critic_asset_fault_goes_to_asset_resolver(agent_cfg, tmp_path):
    state, events, store, calls, _ = _run(agent_cfg, tmp_path, simulate="critic_asset_once")
    order = [e["stage"] for e in events if e["status"] == "running"]
    i = order.index("retry_router")
    assert order[i + 1] == "asset_resolver" and order.count("asset_resolver") == 2
    assert state["assets"]["track"]["id"] == "calm-1"  # a fresh track replaced the bad one
    hist = json.loads((agent_cfg / "history.json").read_text("utf-8"))
    assert {"calm-0": "discarded", "calm-1": "published"} == \
        {h["music_track"]: h["status"] for h in hist}  # fmt: skip


def test_colour_fault_rerenders_with_same_music(agent_cfg, tmp_path):
    faults = lambda n: [fault("background", "colour", "wrong")] if n == 1 else []  # noqa: E731
    state, events, store, calls, _ = _run(agent_cfg, tmp_path, critic_faults=faults)
    assert state["assets"]["track"]["id"] == "calm-0" and calls.render == 2
    assert not state["retired"]


def test_stops_after_2_and_flags(agent_cfg, tmp_path):
    state, events, store, calls, _ = _run(agent_cfg, tmp_path, simulate="critic_render")
    assert calls.critic == 3 and calls.render == 3  # first try + 2 retries
    assert state["flagged"] and state["published"]  # still published, but flagged
    assert ("human_review", "fallback") in [(e["stage"], e["status"]) for e in events]
    hist = json.loads((agent_cfg / "history.json").read_text("utf-8"))
    assert hist[-1]["flagged"] is True


def test_retry_of_same_entry_makes_no_new_music(agent_cfg, tmp_path):
    calls = Calls()
    _run(agent_cfg, tmp_path, calls)
    store = LocalStorage(tmp_path / "store")
    deps, *_ = _deps(agent_cfg, tmp_path / "again", calls)
    deps.store = store
    state = run(AGENT_DATE, deps, Reporter(ListSink(), "t2"))
    assert state["assets"]["track"]["id"] == "calm-0" and calls.music == 1
    hist = json.loads((agent_cfg / "history.json").read_text("utf-8"))
    assert [h["status"] for h in hist] == ["published"]  # replaced, not doubled


def test_directors_mood_picks_the_music(agent_cfg, tmp_path):
    state, events, store, calls, _ = _run(agent_cfg, tmp_path, director={"mood": "proud"})
    assert calls.music == 1 and state["assets"]["track"]["id"] == "proud-0"


def test_regenerate_fresh_records_old_track(agent_cfg, tmp_path):
    calls = Calls()
    _run(agent_cfg, tmp_path, calls)
    store = LocalStorage(tmp_path / "store")
    deps, *_ = _deps(agent_cfg, tmp_path / "again", calls)
    deps.store = store
    state = run(AGENT_DATE, deps, Reporter(ListSink(), "t2"), mode="fresh")
    assert state["assets"]["track"]["id"] == "calm-1"
    hist = json.loads((agent_cfg / "history.json").read_text("utf-8"))
    assert {h["music_track"]: h["status"] for h in hist} == {"calm-0": "discarded",
                                                             "calm-1": "published"}  # fmt: skip


def test_not_approved_stops_before_director(agent_cfg, tmp_path):
    set_entry(agent_cfg, approved=False)
    state, events, store, calls, llm = _run(agent_cfg, tmp_path)
    assert "not approved" in state["stopped"] and not llm.calls and calls.render == 0
    assert ("load_job", "failed") in [(e["stage"], e["status"]) for e in events]


def test_upload_text_fallback_when_gemini_down(agent_cfg, tmp_path):
    state, events, *_ = _run(agent_cfg, tmp_path, upload=LLMError("HTTP 503", 503))
    assert state["upload_fallback"] and "TITLE" in state["upload_text"]
    assert ("upload_text", "fallback") in [(e["stage"], e["status"]) for e in events]
    assert state["published"]


def test_every_node_emits_running_then_end(agent_cfg, tmp_path):
    _, events, *_ = _run(agent_cfg, tmp_path)
    stages = _stages(events, "running")
    assert stages == ["load_job", "director", "validate_plan", "asset_resolver", "render",
                      "critic", "upload_text", "publish"]  # fmt: skip
    ends = [e for e in events if e["status"] != "running"]
    assert [e["stage"] for e in ends] == stages
    assert all(e["group"] in ("plan", "assets", "build") and e["run"] == "t1" for e in events)


def test_failure_event_matches_errors_yaml(agent_cfg, tmp_path):
    calls = Calls()
    deps, *_ = _deps(agent_cfg, tmp_path, calls)

    def broken_render(job, styles):
        raise RuntimeError("font file not found: TiroTamil")

    deps.render = broken_render
    sink = ListSink()
    with pytest.raises(RuntimeError):
        run(AGENT_DATE, deps, Reporter(sink, "t3", load_errors(agent_cfg)))
    failed = [e for e in sink.events if e["status"] == "failed"]
    assert failed[-1]["stage"] == "render" and "font" in failed[-1]["error"]
    assert "Tamil or English font" in failed[-1]["cause"] and failed[-1]["log_tail"]


def test_reused_track_keeps_its_mood(agent_cfg, tmp_path):
    """Seen in the real run: on a retry the Director may pick another mood; the plan and
    history must follow the reused music's mood."""
    calls = Calls()
    _run(agent_cfg, tmp_path, calls)  # calm
    store = LocalStorage(tmp_path / "store")
    deps, *_ = _deps(agent_cfg, tmp_path / "again", calls, director={"mood": "hopeful"})
    deps.store = store
    state = run(AGENT_DATE, deps, Reporter(ListSink(), "t2"))
    assert state["plan"]["mood"] == "calm" and state["assets"]["track"]["id"] == "calm-0"
    hist = json.loads((agent_cfg / "history.json").read_text("utf-8"))
    assert hist[-1]["mood"] == "calm"


def test_missing_entry_stops_cleanly(agent_cfg, tmp_path):
    calls = Calls()
    deps, *_ = _deps(agent_cfg, tmp_path, calls)
    sink = ListSink()
    state = run("2026-12-31", deps, Reporter(sink, "t4"))
    assert "no entry for 2026-12-31" in state["stopped"] and calls.render == 0
    assert ("load_job", "failed") in [(e["stage"], e["status"]) for e in sink.events]


def test_rerender_without_saved_assets_stops(agent_cfg, tmp_path):
    calls = Calls()
    deps, *_ = _deps(agent_cfg, tmp_path, calls)
    with pytest.raises(Exception, match="nothing saved"):
        run(AGENT_DATE, deps, Reporter(ListSink(), "t5"), mode="rerender")
    assert calls.render == 0


def test_rerender_keeps_music_and_colour(agent_cfg, tmp_path):
    calls = Calls()
    first, *_ = _run(agent_cfg, tmp_path, calls)
    store = LocalStorage(tmp_path / "store")
    deps, *_ = _deps(agent_cfg, tmp_path / "again", calls,
                     director={"mood": "sad", "colour": "sage"})  # fmt: skip
    deps.store = store
    state = run(AGENT_DATE, deps, Reporter(ListSink(), "t6"), mode="rerender")
    assert state["assets"]["track"] == first["assets"]["track"]
    assert state["plan"]["colour_hex"] == first["plan"]["colour_hex"]


def test_regenerate_fresh_changes_colour(agent_cfg, tmp_path):
    calls = Calls()
    set_entry(agent_cfg, background="")
    first, *_ = _run(agent_cfg, tmp_path, calls, director={"mood": "calm", "colour": "ochre"})
    store = LocalStorage(tmp_path / "store")
    deps, *_ = _deps(agent_cfg, tmp_path / "again", calls,
                     director=[{"mood": "calm", "colour": "ochre"},
                               {"mood": "calm", "colour": "ochre"},
                               {"mood": "calm", "colour": "sage"}])  # fmt: skip
    deps.store = store
    state = run(AGENT_DATE, deps, Reporter(ListSink(), "t7"), mode="fresh")
    assert first["plan"]["colour_hex"] == "#C8963E"
    assert state["plan"]["colour_hex"] != "#C8963E"
    hist = json.loads((agent_cfg / "history.json").read_text("utf-8"))
    assert {h["music_track"]: (h["status"], h["background"]) for h in hist}["calm-0"] == \
        ("discarded", "#C8963E")  # fmt: skip


# ---------------------------------------------------------------- Phase 6: error simulations


def test_simulated_429_is_a_known_cause(agent_cfg, tmp_path):
    state, events, *_ = _run(agent_cfg, tmp_path, simulate="llm_429")
    ev = next(e for e in events if e["stage"] == "upload_text" and e["status"] == "fallback")
    assert "rate limit" in ev["cause"] and ev["fix"] and state["published"]


def test_simulated_unknown_error_has_log_tail_only(agent_cfg, tmp_path):
    with pytest.raises(RuntimeError):
        _run(agent_cfg, tmp_path, simulate="unknown_error")


def test_no_author_goes_through_the_whole_pipeline(agent_cfg, tmp_path):
    set_entry(agent_cfg, author_id="none", source="")
    calls = Calls()
    deps, store, _ = _deps(agent_cfg, tmp_path, calls)
    state = run(AGENT_DATE, deps, Reporter(ListSink(), "t1", load_errors(agent_cfg)))
    assert state["published"] and not state["flagged"] and state["plan"]["author_ta"] is None
    assert "—" not in state["upload_text"] and state["entry"]["quote"] in state["upload_text"]
    again = run(AGENT_DATE, deps, Reporter(ListSink(), "t2", load_errors(agent_cfg)), "rerender")
    assert again["published"] and calls.music == 1  # the saved music still fits this entry
