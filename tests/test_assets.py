"""Asset store + retry reuse (Phase 3 slice 4). Brief tests: "retry of same entry reuses assets
and skips Kaggle"; "a different entry never gets another entry's assets"."""

from __future__ import annotations

import pytest

from kaggle import pool as pl
from tools import assets as a
from tools.storage import LocalStorage, exists
from tools.text_image import Texts
from tools.validate_config import DEFAULT_CONFIG, load_yaml_text

# The Tamil quote is read byte-for-byte from the owner's content file (never typed by a model).
_ENTRIES = load_yaml_text((DEFAULT_CONFIG / "content" / "2026-12.yaml").read_text("utf-8"))
QUOTE = next(e for e in _ENTRIES if e["date"] == "2026-12-15")["quote"]
TEXTS = Texts(QUOTE, QUOTE.split(" ")[0], "Every town is our town (test)", QUOTE)


def _ids(tracks):
    return [t["id"] for t in tracks]


class LiveKaggle:
    """Fake live Kaggle job: counts calls, saves a WAV where the real one would."""

    def __init__(self, store):
        self.store, self.calls = store, []

    def __call__(self, mood, date):
        self.calls.append((mood, date))
        self.store.put(a.music_path(date), b"RIFF-live")
        return {"id": f"{mood}-live{len(self.calls)}", "prompt": "live prompt",
                "seed": 100 + len(self.calls)}  # fmt: skip


@pytest.fixture
def store(tmp_path):
    s = LocalStorage(tmp_path / "bucket")
    pool = {"tracks": []}
    for i, mood in enumerate(["calm", "calm", "sad", "sad"]):
        tid = f"{mood}-{i}"
        s.put(f"pool/{mood}/{tid}.wav", f"RIFF-{tid}".encode())
        pool["tracks"].append({"id": tid, "mood": mood, "prompt": f"{mood} prompt", "seed": i + 1,
                               "path": f"pool/{mood}/{tid}.wav", "made": "2026-12-13"})  # fmt: skip
    pl.save_pool(pool, s)
    return s


def test_first_create_takes_from_pool_not_kaggle(store):
    live = LiveKaggle(store)
    r = a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", live)
    assert not r.reused and r.retired == [] and live.calls == []
    assert r.assets["track"] == {"id": "calm-0", "prompt": "calm prompt", "seed": 1}
    assert store.get("entries/2026-12-20/music.wav") == b"RIFF-calm-0"
    assert pl.stock(pl.load_pool(store))["calm"] == 1


def test_retry_reuses_and_skips_kaggle(store):
    live = LiveKaggle(store)
    first = a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", live)
    stock_after_first = pl.stock(pl.load_pool(store))
    # retry: even if the Director now says another mood/colour, the saved ones are reused
    again = a.resolve(store, "2026-12-20", TEXTS, "sad", "#6B6B3A", live)
    assert again.reused and again.assets == first.assets
    assert again.assets["colour_hex"] == "#B5653B"
    assert live.calls == []  # Kaggle never called
    assert pl.stock(pl.load_pool(store)) == stock_after_first  # pool untouched
    assert store.get("entries/2026-12-20/music.wav") == b"RIFF-calm-0"


def test_other_date_never_reused(store):
    live = LiveKaggle(store)
    one = a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", live)
    two = a.resolve(store, "2026-12-21", TEXTS, "calm", "#C8963E", live)  # same text, other day
    assert not two.reused and two.assets["track"]["id"] != one.assets["track"]["id"]
    assert store.get("entries/2026-12-21/music.wav") == b"RIFF-calm-1"
    assert store.get("entries/2026-12-20/music.wav") == b"RIFF-calm-0"
    assert a.reusable(store, "2026-12-21", a.text_key(TEXTS))["date"] == "2026-12-21"


def test_copied_assets_json_of_another_date_is_not_reused(store):
    live = LiveKaggle(store)
    a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", live)
    store.put("entries/2026-12-22/assets.json", store.get("entries/2026-12-20/assets.json"))
    store.put("entries/2026-12-22/music.wav", store.get("entries/2026-12-20/music.wav"))
    assert a.reusable(store, "2026-12-22", a.text_key(TEXTS)) is None


def test_edited_text_gets_fresh_assets(store):
    live = LiveKaggle(store)
    first = a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", live)
    edited = Texts(TEXTS.quote, TEXTS.author_ta, TEXTS.translation + " ", TEXTS.meaning)
    r = a.resolve(store, "2026-12-20", edited, "sad", "#6B6B3A", live)
    assert not r.reused
    assert [_ids(r.retired)] == [[first.assets["track"]["id"]]]  # Publish records it as used
    assert r.assets["track"]["id"] == "sad-2" and r.assets["colour_hex"] == "#6B6B3A"
    assert store.get("entries/2026-12-20/music.wav") == b"RIFF-sad-2"


def test_regenerate_fresh_never_reuses(store):
    live = LiveKaggle(store)
    first = a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", live)
    r = a.resolve(store, "2026-12-20", TEXTS, "calm", "#C8963E", live, fresh=True)
    assert not r.reused and [_ids(r.retired)] == [[first.assets["track"]["id"]]]
    assert r.assets["track"]["id"] == "calm-1"


def test_empty_mood_runs_live_kaggle(store):
    live = LiveKaggle(store)
    r = a.resolve(store, "2026-12-20", TEXTS, "proud", "#B5653B", live)
    assert live.calls == [("proud", "2026-12-20")]
    assert r.assets["track"]["id"] == "proud-live1"
    again = a.resolve(store, "2026-12-20", TEXTS, "proud", "#B5653B", live)
    assert again.reused and len(live.calls) == 1


def test_missing_music_means_no_reuse(store):
    live = LiveKaggle(store)
    a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", live)
    store.delete(["entries/2026-12-20/music.wav"])
    r = a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", live)
    assert not r.reused and r.assets["track"]["id"] == "calm-1"
    assert exists(store, "entries/2026-12-20/music.wav")


def test_text_key_is_byte_exact():
    base = a.text_key(TEXTS)
    zwnj = Texts(TEXTS.quote.replace(" ", "‌ ", 1), TEXTS.author_ta, TEXTS.translation,
                 TEXTS.meaning)  # fmt: skip
    double_space = Texts(TEXTS.quote.replace(" ", "  ", 1), TEXTS.author_ta, TEXTS.translation,
                         TEXTS.meaning)  # fmt: skip
    moved = Texts(TEXTS.quote + TEXTS.author_ta, "", TEXTS.translation, TEXTS.meaning)
    assert len({base, a.text_key(zwnj), a.text_key(double_space), a.text_key(moved)}) == 4
    assert a.text_key(Texts(*[str(x) for x in vars(TEXTS).values()])) == base


def test_bad_date_rejected(store):
    with pytest.raises(Exception, match="bad entry date"):
        a.resolve(store, "../pool", TEXTS, "calm", "#B5653B", LiveKaggle(store))


# ---------------------------------------------------------------- gate review fixes


def test_owner_colour_change_on_retry_is_used(store):
    live = LiveKaggle(store)
    first = a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", live)
    r = a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", live, owner_colour="#A86F5C")
    assert r.reused and r.assets["colour_hex"] == "#A86F5C"
    assert r.assets["track"] == first.assets["track"] and live.calls == []
    assert a.load(store, "2026-12-20")["colour_hex"] == "#A86F5C"


def test_failed_live_job_after_edit_keeps_the_retired_track(store):
    live = LiveKaggle(store)
    first = a.resolve(store, "2026-12-20", TEXTS, "proud", "#B5653B", live)  # live track

    def broken(mood, date):
        raise RuntimeError("Kaggle timed out")

    edited = Texts(TEXTS.quote, TEXTS.author_ta, "edited", TEXTS.meaning)
    with pytest.raises(RuntimeError):
        a.resolve(store, "2026-12-20", edited, "proud", "#B5653B", broken)
    r = a.resolve(store, "2026-12-20", edited, "proud", "#B5653B", live)
    assert [_ids(r.retired)] == [[first.assets["track"]["id"]]]


def _boom(*args):
    raise OSError("network down")


def test_crash_right_after_the_move_never_loses_the_track(store, monkeypatch):
    live = LiveKaggle(store)
    monkeypatch.setattr(pl, "save_pool", _boom)
    with pytest.raises(OSError):
        a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", live)
    monkeypatch.undo()
    assert exists(store, "entries/2026-12-20/music.wav")  # moved; pool listing not saved
    r = a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", live)
    assert "calm-0" in _ids(r.retired)  # recorded as used
    assert r.assets["track"]["id"] == "calm-1"


def test_crash_before_the_move_does_not_retire_a_pool_track(store, monkeypatch):
    live = LiveKaggle(store)
    monkeypatch.setattr(store, "move", _boom)
    with pytest.raises(OSError):
        a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", live)
    monkeypatch.undo()
    r = a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", live)
    assert r.retired == [] and r.assets["track"]["id"] == "calm-0"


def test_edit_removes_the_old_short_and_upload_text(store):
    live = LiveKaggle(store)
    a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", live)
    store.put("entries/2026-12-20/short.mp4", b"old")
    store.put("entries/2026-12-20/upload.txt", b"old")
    edited = Texts(TEXTS.quote, TEXTS.author_ta, "edited", TEXTS.meaning)
    a.resolve(store, "2026-12-20", edited, "calm", "#B5653B", live)
    assert not exists(store, "entries/2026-12-20/short.mp4")
    assert not exists(store, "entries/2026-12-20/upload.txt")


def test_retired_track_carries_its_colour(store):
    """Regenerate fresh: the discarded colour is recorded with the discarded music (brief §9)."""
    live = LiveKaggle(store)
    a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", live)
    r = a.resolve(store, "2026-12-20", TEXTS, "calm", "#C8963E", live, fresh=True)
    assert r.retired == [{"id": "calm-0", "prompt": "calm prompt", "seed": 1,
                          "colour_hex": "#B5653B"}]  # fmt: skip
