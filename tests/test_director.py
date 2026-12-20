"""Plan stage (Phase 4 slice 2): Load job, Director, Validate plan, Style default.
Brief test: "Director fills blanks"; text lock."""

from __future__ import annotations

import pytest

from agent import plan as pl
from agent.llm import FakeLLM, LLMError
from agent.state import load_agent_settings
from tests.conftest import AGENT_DATE, set_entry, set_history
from tools.validate_config import load_yaml_text


@pytest.fixture
def ctx(agent_cfg):
    def load():
        styles = load_yaml_text((agent_cfg / "styles.yaml").read_text("utf-8"))
        entry = pl.load_entry(AGENT_DATE, agent_cfg)
        return entry, styles, pl.load_history(agent_cfg), load_agent_settings(agent_cfg)

    return agent_cfg, load


def _hist(date, hexc, layout="centered_serif", quote="other quote"):
    return {"date": date, "quote": quote, "background": hexc, "music": "m", "layout": layout,
            "status": "published"}  # fmt: skip


def test_load_job_copies_texts_byte_exact(ctx):
    cfg, load = ctx
    entry, *_ = load()
    raw = load_yaml_text((cfg / "content" / "2026-12.yaml").read_text("utf-8"))[0]
    assert entry.quote.encode() == raw["quote"].encode()
    assert entry.translation.encode() == raw["translation_en"].encode()
    pl.check_entry(entry, [])


def test_not_approved_stops(ctx):
    cfg, load = ctx
    set_entry(cfg, approved=False)
    with pytest.raises(pl.AgentStop, match="not approved"):
        pl.check_entry(load()[0], [])


def test_quote_used_on_another_date_stops_same_date_allowed(ctx):
    _, load = ctx
    entry = load()[0]
    with pytest.raises(pl.AgentStop, match="already made on 2026-11-02"):
        pl.check_entry(entry, [_hist("2026-11-02", "#B5653B", quote=entry.quote)])
    pl.check_entry(entry, [_hist(AGENT_DATE, "#B5653B", quote=entry.quote)])  # retry / redo


def test_fills_only_blanks(ctx):
    cfg, load = ctx
    set_entry(cfg, background="", layout="")
    entry, styles, history, s = load()
    llm = FakeLLM({"director": {"mood": "hopeful", "colour": "ochre", "layout": "tamil_large"}})
    plan, _ = pl.director(entry, styles, history, s, llm)
    assert (plan["mood"], plan["colour"], plan["layout"]) == ("hopeful", "ochre", "tamil_large")
    assert plan["colour_hex"] == "#C8963E" and not plan["owner_colour"]
    assert pl.validate_plan(plan, entry, styles, history, s) == []
    schema_props = set(pl.director_schema(pl._choices(entry, styles, history, s), entry)
                       ["properties"])  # fmt: skip
    assert schema_props == {"mood", "colour", "layout"}


def test_owner_fields_win(ctx):
    cfg, load = ctx
    set_entry(cfg, background="#4e3b2c", layout="left_aligned")
    entry, styles, history, s = load()
    llm = FakeLLM({"director": {"mood": "calm", "colour": "ochre", "layout": "tamil_large"}})
    plan, _ = pl.director(entry, styles, history, s, llm)
    assert plan["colour_hex"] == "#4E3B2C" and plan["layout"] == "left_aligned"
    assert plan["owner_colour"] and plan["owner_layout"]
    assert set(pl.director_schema(pl._choices(entry, styles, history, s), entry)
               ["properties"]) == {"mood"}  # fmt: skip
    assert pl.validate_plan(plan, entry, styles, history, s) == []


def test_music_hint_reaches_the_director(ctx):
    cfg, load = ctx
    set_entry(cfg, music="slow sorrowful flute")
    entry, styles, history, s = load()
    llm = FakeLLM({"director": {"mood": "sad"}})
    pl.director(entry, styles, history, s, llm)
    assert "slow sorrowful flute" in llm.calls[0][1]


def test_avoids_last_4_colours(ctx):
    cfg, load = ctx
    set_entry(cfg, background="", layout="")
    used = ["#B5653B", "#6E4B3A", "#C8963E", "#6B6B3A"]  # terracotta, umber, ochre, olive
    set_history(cfg, [_hist("2026-11-0" + str(i + 1), h) for i, h in enumerate(used)])
    entry, styles, history, s = load()
    choices = pl._choices(entry, styles, history, s)
    names = [c["name"] for c in styles["colours"]]
    assert choices["colours"] == names[4:]  # everything but the four just used
    bad = pl.build_plan(entry, styles, "calm", "ochre", "tamil_large")
    assert any("last 4" in p for p in pl.validate_plan(bad, entry, styles, history, s))
    # an older (5th) Short's colour is allowed again
    set_history(cfg, [_hist("2026-10-31", "#A86F5C")] + pl.load_history(cfg))
    assert "clay" in pl._choices(*load()[:2], pl.load_history(cfg), s)["colours"]


def test_layout_rotates_when_director_picks(ctx):
    cfg, load = ctx
    set_entry(cfg, layout="")
    set_history(cfg, [_hist("2026-12-14", "#B5653B", layout="tamil_large")])
    entry, styles, history, s = load()
    assert "tamil_large" not in pl._choices(entry, styles, history, s)["layouts"]
    bad = pl.build_plan(entry, styles, "calm", "", "tamil_large")
    assert any("repeats" in p for p in pl.validate_plan(bad, entry, styles, history, s))


@pytest.mark.parametrize("field", ["quote", "author_ta", "translation", "meaning"])
@pytest.mark.parametrize("change", [lambda t: t + "‌", lambda t: " " + t,
                                    lambda t: t + " "])  # fmt: skip
def test_text_lock_rejects_any_change(ctx, field, change):
    _, load = ctx
    entry, styles, history, s = load()
    plan = pl.build_plan(entry, styles, "calm", "", "")
    plan[field] = change(plan[field])
    assert any(f"text lock: plan {field}" in p
               for p in pl.validate_plan(plan, entry, styles, history, s))  # fmt: skip


def test_forced_invalid_plan_is_caught(ctx):
    _, load = ctx
    entry, styles, history, s = load()
    plan, _ = pl.director(entry, styles, history, s, FakeLLM({"director": {"mood": "calm"}}),
                          simulate="director_invalid")  # fmt: skip
    assert "text lock: plan quote differs from the approved entry" in \
        pl.validate_plan(plan, entry, styles, history, s)  # fmt: skip


def test_gemini_down_gives_no_plan(ctx):
    _, load = ctx
    entry, styles, history, s = load()
    plan, problems = pl.director(entry, styles, history, s,
                                 FakeLLM({"director": LLMError("HTTP 429", 429)}))  # fmt: skip
    assert plan is None and problems


def test_style_default_obeys_rotation(ctx):
    cfg, load = ctx
    set_entry(cfg, background="", layout="")
    set_history(cfg, [_hist("2026-12-14", "#B5653B", layout="centered_serif")])
    entry, styles, history, s = load()
    plan = pl.style_default(entry, styles, history, s)
    assert plan["picked_by"] == "default" and plan["mood"] == styles["defaults"]["mood"]
    assert plan["colour"] == "burnt umber"  # default terracotta was just used
    assert plan["layout"] == "left_aligned"  # default centered_serif was just used
    assert pl.validate_plan(plan, entry, styles, history, s) == []


def test_regenerate_fresh_never_gets_the_discarded_colour(ctx):
    cfg, load = ctx
    set_entry(cfg, background="")
    set_history(cfg, [{**_hist(AGENT_DATE, "#C8963E"), "status": "discarded"}])
    entry, styles, history, s = load()
    choices = pl._choices(entry, styles, history, s, avoid=["#8A9A7B"])
    assert "ochre" not in choices["colours"] and "sage" not in choices["colours"]
    bad = pl.build_plan(entry, styles, "calm", "sage", "centered_serif")
    assert any("discarded" in x for x in pl.validate_plan(bad, entry, styles, history, s,
                                                          ["#8A9A7B"]))  # fmt: skip


def test_rotation_goes_by_date_not_row_order(ctx):
    cfg, load = ctx
    set_entry(cfg, background="", layout="")
    rows = [_hist("2026-12-10", "#B5653B", "tamil_large"), _hist("2026-12-01", "#6E4B3A"),
            _hist("2026-12-20", "#C8963E", "left_aligned")]  # 12-20 is after 12-15  # fmt: skip
    set_history(cfg, rows)
    entry, styles, history, s = load()
    assert pl.recent_colours(history, 4, AGENT_DATE) == ["#B5653B", "#6E4B3A"]
    assert pl.previous_layout(history, AGENT_DATE) == "tamil_large"


def test_all_colours_blocked_gives_the_oldest_not_nothing(ctx):
    cfg, load = ctx
    set_entry(cfg, background="")
    entry, styles, history, s = load()
    few = {**styles, "colours": styles["colours"][:3]}  # 3 colours, last-4 rule blocks all
    set_history(cfg, [_hist(f"2026-12-0{i + 1}", c["hex"]) for i, c in enumerate(few["colours"])])
    history = pl.load_history(cfg)
    assert pl.allowed_colours(few, history, s, AGENT_DATE) == [few["colours"][0]["name"]]
    plan = pl.style_default(entry, few, history, s)
    assert pl.validate_plan(plan, entry, few, history, s) == []
