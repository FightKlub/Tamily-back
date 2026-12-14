"""Phase 5 slice 2: a run's history rows applied to the latest main (agent.history)."""

from __future__ import annotations

import json

import pytest

from agent import history as hs
from agent import publish as pub
from agent.plan import build_plan, load_entry
from agent.state import Plan
from tests.conftest import AGENT_DATE, set_history
from tools.validate_config import load_yaml_text


@pytest.fixture
def rows(agent_cfg):
    styles = load_yaml_text((agent_cfg / "styles.yaml").read_text("utf-8"))
    p = Plan(**build_plan(load_entry(AGENT_DATE, agent_cfg), styles, "calm", "", ""))
    t0 = {"id": "calm-0", "prompt": "calm prompt", "seed": 4, "colour_hex": "#b5653b"}
    return pub.history_rows(p, {"id": "calm-1", "prompt": "calm prompt", "seed": 5}, [t0], False)


def _hist(cfg):
    return json.loads((cfg / "history.json").read_text("utf-8"))


def test_rows_file_round_trip_keeps_tamil_bytes(rows, tmp_path):
    f = tmp_path / "rows.json"
    hs.write_rows(rows, f)
    back = hs.read_rows(f)
    assert back == rows and back[0]["quote"].encode() == rows[0]["quote"].encode()


def test_apply_is_idempotent_and_keeps_newer_rows(rows, agent_cfg):
    other = {"date": "2026-12-01", "quote": rows[0]["quote"] + " (other)", "background": "#000000",
             "music": "p", "music_seed": 1, "music_track": "sad-9", "layout": "", "status":
             "published"}  # fmt: skip
    set_history(agent_cfg, [other])  # a row pushed to main while this run was going
    hs.apply(rows, agent_cfg)
    hs.apply(rows, agent_cfg)
    hist = _hist(agent_cfg)
    assert [(h["music_track"], h["status"]) for h in hist] == [
        ("sad-9", "published"),
        ("calm-1", "published"),
        ("calm-0", "discarded"),
    ]
    assert hist[1]["quote"].encode() == rows[0]["quote"].encode()


def test_test_runs_record_everything_as_discarded(rows, agent_cfg):
    hs.apply(rows, agent_cfg, test=True)
    hs.apply(rows, agent_cfg, test=True)
    hist = _hist(agent_cfg)
    assert [(h["music_track"], h["status"]) for h in hist] == [
        ("calm-1", "discarded"),
        ("calm-0", "discarded"),
    ]


def test_cli_apply(rows, agent_cfg, tmp_path):
    f = tmp_path / "rows.json"
    hs.write_rows(rows, f)
    assert hs.main(["apply", str(f), "--config", str(agent_cfg)]) == 0
    assert len(_hist(agent_cfg)) == 2


def test_bad_rows_file_is_refused(tmp_path):
    f = tmp_path / "rows.json"
    f.write_text('{"date": "x"}', encoding="utf-8")
    with pytest.raises(ValueError):
        hs.read_rows(f)
