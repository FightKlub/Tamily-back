"""Phase 5 slice 3: trial entry for workflow test runs (byte copies, valid config)."""

from __future__ import annotations

import json
import shutil

from tests.frozen import DEFAULT_CONFIG
from tools import trial_entry as te
from tools.validate_config import load_yaml_text, validate


def _entry(cfg, date):
    for f in (cfg / "content").glob("*.yaml"):
        for e in load_yaml_text(f.read_text("utf-8")) or []:
            if e["date"] == date:
                return e
    raise AssertionError(date)


def test_trial_entry_copies_tamil_bytes_and_validates(tmp_path):
    out = tmp_path / "cfg"
    entry = te.build(out, DEFAULT_CONFIG)
    src = _entry(DEFAULT_CONFIG, "2026-12-15")
    trial = _entry(out, te.TRIAL_DATE)
    assert trial["quote"].encode() == src["quote"].encode()
    assert trial["approved"] is True and trial == entry
    if src.get("meaning"):
        assert trial["meaning"].encode() == src["meaning"].encode()
    else:
        assert trial["meaning"].encode() == src["quote"].encode()
    assert validate(out) == []
    # the real config is untouched
    assert not (DEFAULT_CONFIG / "content" / "2099-01.yaml").exists()


def test_published_trial_quote_does_not_block_the_trial(tmp_path):
    cfg = tmp_path / "src"
    shutil.copytree(DEFAULT_CONFIG, cfg)
    src = _entry(cfg, "2026-12-15")
    row = {
        "date": "2026-12-15",
        "quote": src["quote"],
        "background": "#B5653B",
        "music": "p",
        "music_seed": 1,
        "music_track": "calm-x",
        "layout": "",
        "status": "published",
    }
    (cfg / "history.json").write_bytes(json.dumps([row], ensure_ascii=False).encode("utf-8"))
    out = tmp_path / "cfg"
    te.build(out, cfg)
    hist = json.loads((out / "history.json").read_text("utf-8"))
    assert hist[0]["status"] == "discarded" and hist[0]["music_track"] == "calm-x"
    assert json.loads((cfg / "history.json").read_text("utf-8"))[0]["status"] == "published"


def test_cli(tmp_path):
    assert te.main(["--out", str(tmp_path / "cfg")]) == 0
