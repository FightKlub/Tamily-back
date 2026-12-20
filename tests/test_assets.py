"""Asset store + retry reuse. Brief tests: "retry of same entry reuses assets (no new music)";
"a different entry never gets another entry's assets"."""

from __future__ import annotations

import pytest

from tests.frozen import DEFAULT_CONFIG
from tools import assets as a
from tools.storage import LocalStorage, exists
from tools.text_image import Texts
from tools.validate_config import load_yaml_text

# The Tamil quote is read byte-for-byte from the owner's content file (never typed by a model).
_ENTRIES = load_yaml_text((DEFAULT_CONFIG / "content" / "2026-12.yaml").read_text("utf-8"))
QUOTE = next(e for e in _ENTRIES if e["date"] == "2026-12-15")["quote"]
TEXTS = Texts(QUOTE, QUOTE.split(" ")[0], "Every town is our town (test)", QUOTE)


def _ids(tracks):
    return [t["id"] for t in tracks]


class Maker:
    """Fake ACE-Step step: counts calls, saves a WAV where the real one would."""

    def __init__(self, store):
        self.store, self.calls = store, []

    def __call__(self, mood, date):
        self.calls.append((mood, date))
        n = len(self.calls)
        self.store.put(a.music_path(date), f"RIFF-{mood}-{n}".encode())
        return {"id": f"{mood}-{n}", "prompt": f"{mood} prompt", "seed": n}


@pytest.fixture
def store(tmp_path):
    return LocalStorage(tmp_path / "store")


def test_first_create_makes_new_music(store):
    make = Maker(store)
    r = a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", make)
    assert not r.reused and r.retired == [] and make.calls == [("calm", "2026-12-20")]
    assert r.assets["track"] == {"id": "calm-1", "prompt": "calm prompt", "seed": 1}
    assert store.get("entries/2026-12-20/music.wav") == b"RIFF-calm-1"


def test_retry_reuses_and_makes_no_music(store):
    make = Maker(store)
    first = a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", make)
    # retry: even if the Director now says another mood/colour, the saved ones are reused
    again = a.resolve(store, "2026-12-20", TEXTS, "sad", "#6B6B3A", make)
    assert again.reused and again.assets == first.assets
    assert again.assets["colour_hex"] == "#B5653B"
    assert len(make.calls) == 1  # no new music
    assert store.get("entries/2026-12-20/music.wav") == b"RIFF-calm-1"


def test_other_date_never_reused(store):
    make = Maker(store)
    one = a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", make)
    two = a.resolve(store, "2026-12-21", TEXTS, "calm", "#C8963E", make)  # same text, other day
    assert not two.reused and two.assets["track"]["id"] != one.assets["track"]["id"]
    assert store.get("entries/2026-12-21/music.wav") == b"RIFF-calm-2"
    assert store.get("entries/2026-12-20/music.wav") == b"RIFF-calm-1"
    assert a.reusable(store, "2026-12-21", a.text_key(TEXTS))["date"] == "2026-12-21"


def test_copied_assets_json_of_another_date_is_not_reused(store):
    make = Maker(store)
    a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", make)
    store.put("entries/2026-12-22/assets.json", store.get("entries/2026-12-20/assets.json"))
    store.put("entries/2026-12-22/music.wav", store.get("entries/2026-12-20/music.wav"))
    assert a.reusable(store, "2026-12-22", a.text_key(TEXTS)) is None


def test_edited_text_gets_fresh_assets(store):
    make = Maker(store)
    first = a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", make)
    edited = Texts(TEXTS.quote, TEXTS.author_ta, TEXTS.translation + " ", TEXTS.meaning)
    r = a.resolve(store, "2026-12-20", edited, "sad", "#6B6B3A", make)
    assert not r.reused
    assert [_ids(r.retired)] == [[first.assets["track"]["id"]]]  # Publish records it as used
    assert r.assets["track"]["id"] == "sad-2" and r.assets["colour_hex"] == "#6B6B3A"
    assert store.get("entries/2026-12-20/music.wav") == b"RIFF-sad-2"


def test_regenerate_fresh_never_reuses(store):
    make = Maker(store)
    first = a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", make)
    r = a.resolve(store, "2026-12-20", TEXTS, "calm", "#C8963E", make, fresh=True)
    assert not r.reused and [_ids(r.retired)] == [[first.assets["track"]["id"]]]
    assert r.assets["track"]["id"] == "calm-2"


def test_missing_music_means_no_reuse(store):
    make = Maker(store)
    a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", make)
    store.delete(["entries/2026-12-20/music.wav"])
    r = a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", make)
    assert not r.reused and r.assets["track"]["id"] == "calm-2"
    assert exists(store, "entries/2026-12-20/music.wav")


def test_maker_that_saves_no_wav_is_an_error(store):
    with pytest.raises(RuntimeError, match="left no"):
        a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B",
                  lambda m, d: {"id": "x", "prompt": "p", "seed": 1})  # fmt: skip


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
        a.resolve(store, "../x", TEXTS, "calm", "#B5653B", Maker(store))


def test_owner_colour_change_on_retry_is_used(store):
    make = Maker(store)
    first = a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", make)
    r = a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", make, owner_colour="#A86F5C")
    assert r.reused and r.assets["colour_hex"] == "#A86F5C"
    assert r.assets["track"] == first.assets["track"] and len(make.calls) == 1
    assert a.load(store, "2026-12-20")["colour_hex"] == "#A86F5C"


def test_failed_music_after_edit_keeps_the_retired_track(store):
    make = Maker(store)
    first = a.resolve(store, "2026-12-20", TEXTS, "proud", "#B5653B", make)

    def broken(mood, date):
        raise RuntimeError("CUDA out of memory")

    edited = Texts(TEXTS.quote, TEXTS.author_ta, "edited", TEXTS.meaning)
    with pytest.raises(RuntimeError):
        a.resolve(store, "2026-12-20", edited, "proud", "#B5653B", broken)
    r = a.resolve(store, "2026-12-20", edited, "proud", "#B5653B", make)
    assert [_ids(r.retired)] == [[first.assets["track"]["id"]]]


def test_edit_removes_the_old_short_and_upload_text(store):
    make = Maker(store)
    a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", make)
    store.put("entries/2026-12-20/short.mp4", b"old")
    store.put("entries/2026-12-20/upload.txt", b"old")
    edited = Texts(TEXTS.quote, TEXTS.author_ta, "edited", TEXTS.meaning)
    a.resolve(store, "2026-12-20", edited, "calm", "#B5653B", make)
    assert not exists(store, "entries/2026-12-20/short.mp4")
    assert not exists(store, "entries/2026-12-20/upload.txt")


def test_retired_track_carries_its_colour(store):
    """Regenerate fresh: the discarded colour is recorded with the discarded music (brief §9)."""
    make = Maker(store)
    a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", make)
    r = a.resolve(store, "2026-12-20", TEXTS, "calm", "#C8963E", make, fresh=True)
    assert r.retired == [{"id": "calm-1", "prompt": "calm prompt", "seed": 1,
                          "colour_hex": "#B5653B"}]  # fmt: skip


def test_known_tracks_lists_every_entrys_current_and_retired_tracks(store):
    make = Maker(store)
    a.resolve(store, "2026-12-20", TEXTS, "calm", "#B5653B", make)
    a.resolve(store, "2026-12-20", TEXTS, "calm", "#C8963E", make, fresh=True)
    a.resolve(store, "2026-12-21", TEXTS, "sad", "#6B6B3A", make)
    assert sorted(_ids(a.known_tracks(store))) == ["calm-1", "calm-2", "sad-3"]
