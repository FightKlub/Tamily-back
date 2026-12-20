"""agent/run.py local_music: the one place where history.json and every entry's tracks are
combined, so a new track's prompt + seed is never one already used (hard rule 8)."""

from __future__ import annotations

import json

import music.runner as mr
from agent.events import ListSink, Reporter
from agent.run import local_music
from tests.frozen import DEFAULT_CONFIG
from tools import assets as a
from tools.storage import LocalStorage, put_json
from tools.validate_config import load_yaml_text

STYLES = load_yaml_text((DEFAULT_CONFIG / "styles.yaml").read_text("utf-8"))


def test_new_track_avoids_history_and_every_entrys_tracks(tmp_path, monkeypatch, agent_cfg):
    prompt = STYLES["music_moods"]["calm"]
    (agent_cfg / "history.json").write_text(json.dumps([{"date": "2026-11-01", "music": prompt,
                                                         "music_seed": 11}]), "utf-8")  # fmt: skip
    store = LocalStorage(tmp_path / "store")
    put_json(store, "entries/2026-12-01/assets.json",
             {"track": {"id": "t1", "prompt": prompt, "seed": 22},
              "retired": [{"id": "t0", "prompt": prompt, "seed": 33}]})  # fmt: skip
    seen = {}

    def fake_pick(p, used, rng=None):
        seen["used"] = used
        return 44

    def fake_make(p, seed, out_dir, settings, run_id, on_event, simulate=None):
        out_dir.mkdir(parents=True, exist_ok=True)
        on_event({"stage": "music_gen", "status": "done", "t": 1.0})
        (out_dir / "music.wav").write_bytes(b"RIFF")
        return out_dir / "music.wav", {"seed": seed + 1, "timings_s": {"total": 1}}

    monkeypatch.setattr(mr, "pick_seed", fake_pick)
    monkeypatch.setattr(mr, "make_track", fake_make)
    sink = ListSink()
    make = local_music(store, Reporter(sink, "t"), tmp_path / "work", STYLES, agent_cfg)
    track = make("calm", "2026-12-20")
    assert {(prompt, 11), (prompt, 22), (prompt, 33)} <= seen["used"]
    assert track["prompt"] == prompt and track["seed"] == 45  # the seed that really made it
    assert store.get(a.music_path("2026-12-20")) == b"RIFF"
    stages = [(e["stage"], e["status"]) for e in sink.events]
    assert stages == [("music_gen", "running"), ("music:music_gen", "done"), ("music_gen", "done")]
