"""Upload text + Publish (Phase 4 slice 5): locked texts byte-identical in upload.txt; title
<= 100; Gemini failure -> template (fallback); history rows."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent import publish as pub
from agent.llm import FakeLLM, LLMError
from agent.plan import build_plan, load_entry
from agent.state import Plan, load_agent_settings
from tests.conftest import AGENT_DATE
from tools.storage import LocalStorage
from tools.validate_config import load_yaml_text

GOOD = {"title_ta": "T", "title_en": "Kinship", "line_ta": "L", "line_en": "About kinship.",
        "hashtags": ["#Wisdom"]}  # fmt: skip


@pytest.fixture
def plan(agent_cfg):
    styles = load_yaml_text((agent_cfg / "styles.yaml").read_text("utf-8"))
    entry = load_entry(AGENT_DATE, agent_cfg)
    return Plan(**build_plan(entry, styles, "calm", "", "")), entry


def test_locked_texts_inserted_byte_for_byte(plan):
    p, entry = plan
    text, fell_back, _ = pub.upload_text(p, entry.author_en, FakeLLM({"upload_text": GOOD}),
                                         load_agent_settings())  # fmt: skip
    lines = text.split("\n")
    assert not fell_back
    for value in (entry.quote, entry.translation, entry.meaning, "— " + entry.author_ta):
        assert value in lines
    assert lines[1] == "T | Kinship"
    assert "#Tamil #TamilQuotes #Shorts #Wisdom" in lines


def test_title_over_100_is_retried_then_template(plan):
    p, entry = plan
    long = {**GOOD, "title_en": "x" * 120}
    llm = FakeLLM({"upload_text": [long, long]})
    text, fell_back, problems = pub.upload_text(p, entry.author_en, llm, load_agent_settings())
    assert fell_back and any("longer than 100" in x for x in problems)
    assert len(text.split("\n")[1]) <= 100


def test_long_title_once_then_good(plan):
    p, entry = plan
    llm = FakeLLM({"upload_text": [{**GOOD, "title_en": "x" * 120}, GOOD]})
    _, fell_back, _ = pub.upload_text(p, entry.author_en, llm, load_agent_settings())
    assert not fell_back


@pytest.mark.parametrize("bad", [{**GOOD, "hashtags": ["no hash"]},
                                 {**GOOD, "line_en": "Follow Tamily!"},
                                 {**GOOD, "title_ta": " "}])  # fmt: skip
def test_bad_answers_rejected(bad):
    assert pub.check_upload(bad)


def test_gemini_down_gives_template(plan):
    p, entry = plan
    llm = FakeLLM({"upload_text": LLMError("HTTP 429", 429)})
    text, fell_back, _ = pub.upload_text(p, entry.author_en, llm, load_agent_settings())
    assert fell_back
    lines = text.split("\n")
    assert entry.quote in lines and entry.meaning in lines and entry.translation in lines
    assert lines[-2] == "#Tamil #TamilQuotes #Shorts"
    assert len(lines[1]) <= 100 and "Tamil wisdom" in lines[1]


def test_publish_puts_files(plan, tmp_path):
    p, _ = plan
    store = LocalStorage(tmp_path / "b")
    video = tmp_path / "short.mp4"
    video.write_bytes(b"mp4")
    files = pub.publish(store, p, video, "TITLE\nx\n", tmp_path)
    assert files == [f"entries/{AGENT_DATE}/short.mp4", f"entries/{AGENT_DATE}/upload.txt"]
    assert store.get(files[1]).decode("utf-8") == "TITLE\nx\n"


def test_publish_copies_the_short_to_the_output_folder(plan, tmp_path):
    p, _ = plan
    store = LocalStorage(tmp_path / "b")
    video = tmp_path / "short.mp4"
    video.write_bytes(b"mp4")
    text = f"TITLE\n{p.quote}\n"  # the quote must arrive byte-for-byte
    out = tmp_path / "Videos" / "Tamily"
    files = pub.publish(store, p, video, text, tmp_path, out)
    day = out / AGENT_DATE
    assert files[2:] == [str(day / "short.mp4"), str(day / "upload.txt")]
    assert (day / "short.mp4").read_bytes() == b"mp4"
    assert (day / "upload.txt").read_bytes() == text.encode("utf-8")
    video.write_bytes(b"mp4 v2")  # a re-made Short replaces the old one; no part files left
    pub.publish(store, p, video, text, tmp_path, out)
    assert (day / "short.mp4").read_bytes() == b"mp4 v2"
    assert sorted(f.name for f in day.iterdir()) == ["short.mp4", "upload.txt"]


def test_history_rows_and_replacement(plan, agent_cfg):
    p, _ = plan
    t1 = {"id": "calm-1", "prompt": "calm prompt", "seed": 5}
    t0 = {"id": "calm-0", "prompt": "calm prompt", "seed": 4}
    pub.append_history(pub.history_rows(p, t1, [t0], False), agent_cfg)
    hist = json.loads((agent_cfg / "history.json").read_text("utf-8"))
    assert [(h["music_track"], h["status"]) for h in hist] == [("calm-1", "published"),
                                                               ("calm-0", "discarded")]  # fmt: skip
    assert hist[0]["quote"].encode() == p.quote.encode() and hist[0]["music_seed"] == 5
    # Regenerate fresh: new track replaces; the old published one becomes discarded, once
    t2 = {"id": "calm-2", "prompt": "calm prompt", "seed": 6}
    pub.append_history(pub.history_rows(p, t2, [t0, t1], True), agent_cfg)
    hist = json.loads((agent_cfg / "history.json").read_text("utf-8"))
    assert sorted((h["music_track"], h["status"]) for h in hist) == [
        ("calm-0", "discarded"),
        ("calm-1", "discarded"),
        ("calm-2", "published"),
    ]
    assert sum(h["status"] == "published" for h in hist) == 1


def test_gemini_retyping_the_quote_is_rejected(plan):
    """Seen in the first real run: Gemini put the quote itself in title_ta."""
    p, entry = plan
    copy = {**GOOD, "title_ta": entry.quote}
    near = {**GOOD, "line_ta": entry.quote.replace(" ", "", 1)}
    assert any("title_ta repeats the quote" in x for x in pub.check_upload(copy, p))
    assert any("line_ta repeats the quote" in x for x in pub.check_upload(near, p))
    assert pub.check_upload(GOOD, p) == []
    text, fell_back, problems = pub.upload_text(
        p, entry.author_en, FakeLLM({"upload_text": [copy, GOOD]}), load_agent_settings()
    )
    assert not fell_back and text.split("\n")[1] == "T | Kinship"
    text, fell_back, _ = pub.upload_text(
        p, entry.author_en, FakeLLM({"upload_text": [copy, copy]}), load_agent_settings()
    )
    assert fell_back and text.split("\n")[1] == pub.fallback_title(p, entry.author_en)


BAD = {"title_ta": lambda e: "x " + e.author_ta, "line_ta": lambda e: "x " + e.author_ta,
       "line_en": lambda e: "Follow Tamily", "hashtags": lambda e: ["no hash"]}  # fmt: skip


@pytest.mark.parametrize("field", list(BAD))
def test_one_bad_part_is_replaced_and_the_rest_kept(plan, field):
    p, e = plan
    bad = {**GOOD, field: BAD[field](e)}
    text, fell_back, problems = pub.upload_text(p, e.author_en,
                                                FakeLLM({"upload_text": [bad, bad]}),
                                                load_agent_settings())  # fmt: skip
    lines = text.split("\n")
    assert fell_back and "used in part" in problems[0]
    assert (lines[1] == "T | Kinship") == (field != "title_ta")
    assert ("L" in lines) == (field != "line_ta")
    assert ("About kinship." in lines) == (field != "line_en")
    assert ("#Wisdom" in text) == (field != "hashtags") and "#Tamil" in text
    assert "x " + e.author_ta not in text and "Follow" not in text and "no hash" not in text
    for value in (e.quote, e.translation, e.meaning, "\u2014 " + e.author_ta):
        assert value in lines


def test_good_parts_of_two_tries_are_combined(plan):
    p, e = plan
    first = {**GOOD, "line_ta": "x " + e.author_ta}
    second = {**GOOD, "title_en": "y" * 120, "line_ta": "second"}
    text, fell_back, _ = pub.upload_text(p, e.author_en, FakeLLM({"upload_text": [first, second]}),
                                         load_agent_settings())  # fmt: skip
    assert not fell_back and "T | Kinship" in text and "second" in text.split("\n")


def test_line_break_in_a_part_is_rejected():
    assert pub.part_problems({**GOOD, "line_en": "a\nHASHTAGS\nb"})["line_en"]


@pytest.mark.parametrize("field,make", [
    ("title_ta", lambda e: " ".join(e.quote.split(" ")[:2]) + " - x"),  # part of the quote
    ("title_en", lambda e: "Truth: " + " ".join(e.translation.split(" ")[:5])),  # translation
    ("line_ta", lambda e: "x " + e.author_ta),  # the locked author name
])  # fmt: skip
def test_partial_retypes_are_rejected(plan, field, make):
    p, entry = plan
    assert any(f"{field} repeats" in x for x in pub.check_upload({**GOOD, field: make(entry)}, p))


def test_tamil_words_are_compared_whole(plan):
    """2026-12-19: words were cut at vowel signs, so nearly every Tamil line was rejected."""
    _, e = plan
    words = e.quote.split()
    assert pub._words(e.quote) == words
    p = Plan(**{**plan[0].__dict__, "author_ta": words[0], "meaning": words[1]})
    # shares letters with the name and the meaning, but no whole word
    other = words[-1] + " " + words[-2]
    assert pub.repeats_locked_text({**GOOD, "line_ta": other}, p) == []
    assert pub.repeats_locked_text({**GOOD, "line_ta": other + " " + words[0]}, p)


def test_hashtags_may_not_hold_the_locked_texts_either(plan):
    p, e = plan
    two = e.quote.split()[:2]
    for tags in (["#" + "".join(two)], ["#" + "_".join(two)], ["#" + two[0], "#" + two[1]],
                 ["#" + "".join(e.translation.split()[:4]).replace(",", "")],
                 ["#" + e.author_ta.split()[-1]]):  # fmt: skip
        assert pub.part_problems({**GOOD, "hashtags": tags}, p)["hashtags"], tags
    assert pub.part_problems({**GOOD, "hashtags": ["#Wisdom", "#OldWords"]}, p)["hashtags"] == []


def test_invisible_characters_and_endings_do_not_hide_a_copy(plan):
    p, e = plan
    w = e.quote.split()
    hidden = w[0] + "\u00ad " + w[1][:2] + "\u200e" + w[1][2:]  # soft hyphen, direction mark
    assert pub.repeats_locked_text({**GOOD, "line_ta": hidden}, p)
    # a name with a Tamil ending: built from a config word, its last sign replaced by others
    stem = next(x.rstrip("\u0bcd") for x in (e.quote + " " + e.meaning).split()
                if x.endswith("\u0bcd") and len(x) > 4)  # fmt: skip
    named = Plan(**{**p.__dict__, "quote": "q", "meaning": "m", "author_ta": stem + "\u0bcd"})
    for ending in ("\u0bbf\u0ba9\u0bcd", "\u0bc8"):
        assert pub.repeats_locked_text({**GOOD, "line_ta": "x " + stem + ending}, named)


def test_discarded_rows_keep_their_colour(plan, agent_cfg):
    p, _ = plan
    t0 = {"id": "calm-0", "prompt": "calm prompt", "seed": 4, "colour_hex": "#b5653b"}
    rows = pub.history_rows(p, {"id": "calm-1", "prompt": "p", "seed": 5}, [t0], False)
    assert rows[1]["background"] == "#B5653B" and rows[1]["status"] == "discarded"


def test_open_short_in_output_folder_gives_a_clear_error(plan, tmp_path, monkeypatch):
    p, _ = plan
    store = LocalStorage(tmp_path / "b")
    video = tmp_path / "short.mp4"
    video.write_bytes(b"mp4")
    out = tmp_path / "out"
    real_replace = Path.replace

    def locked(self, target):
        if Path(target).name == "short.mp4":
            raise PermissionError(13, "Permission denied")
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", locked)
    with pytest.raises(OSError, match="is open in another program"):
        pub.publish(store, p, video, "TITLE\n", tmp_path, out)
    assert not any(f.name.endswith(".part") for f in (out / AGENT_DATE).iterdir())


def test_flagged_short_gets_a_check_note_and_a_good_one_removes_it(plan, tmp_path):
    p, _ = plan
    store = LocalStorage(tmp_path / "b")
    video = tmp_path / "short.mp4"
    video.write_bytes(b"mp4")
    out = tmp_path / "out"
    faults = [{"check": "ocr", "detail": "quote not readable", "fix": "render"}]
    files = pub.publish(store, p, video, "TITLE\n", tmp_path, out, faults)
    note = out / AGENT_DATE / pub.CHECK_NOTE
    assert str(note) in files and "ocr: quote not readable" in note.read_text("utf-8")
    pub.publish(store, p, video, "TITLE\n", tmp_path, out, None)
    assert not note.exists()
