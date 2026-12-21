"""Owner 2026-12-21: a Short may be made with "No author" (author_id: none). Then no author line
is shown at all, on the video or in upload.txt. A forgotten author or name still stops."""

from __future__ import annotations

from dataclasses import replace

import pytest

from agent import publish as pub
from agent.llm import FakeLLM, LLMError
from agent.plan import AgentStop, build_plan, check_entry, load_entry, validate_plan
from agent.state import Plan, load_agent_settings
from app import config_edit as ce
from app.draft import draft
from tests.conftest import AGENT_DATE, needs_ffmpeg, needs_raqm, needs_tesseract, set_entry
from tools.assets import text_key
from tools.critic import critic
from tools.render import RenderJob, job_from_config, render
from tools.text_image import build_text_image
from tools.validate_config import NO_AUTHOR, load_yaml_text, validate

GOOD = {"title_ta": "T", "title_en": "Kinship", "line_ta": "L", "line_en": "About kinship.",
        "hashtags": ["#Wisdom"]}  # fmt: skip
SHOWN = ["quote", "translation", "meaning"]


@pytest.fixture
def cfg(agent_cfg):
    set_entry(agent_cfg, author_id=NO_AUTHOR, source="")
    return agent_cfg


@pytest.fixture
def plan(cfg):
    styles = load_yaml_text((cfg / "styles.yaml").read_text("utf-8"))
    entry = load_entry(AGENT_DATE, cfg)
    p = build_plan(entry, styles, "calm", "sage", "centered_serif")
    assert validate_plan(p, entry, styles, [], load_agent_settings()) == []
    return Plan(**p)


def test_entry_is_accepted_everywhere(cfg, tmp_path):
    entry = load_entry(AGENT_DATE, cfg)
    assert entry.author_ta is None and entry.author_en == ""
    check_entry(entry, [])
    assert not [p for p in validate(cfg) if AGENT_DATE in p]
    raw = next(e for e in load_yaml_text((cfg / "content" / "2026-12.yaml").read_text("utf-8"))
               if e["date"] == AGENT_DATE)  # fmt: skip
    assert ce.entry_problems(raw, cfg) == []
    job, _ = job_from_config(AGENT_DATE, tmp_path / "m.wav", tmp_path / "o.mp4", None, None, cfg)
    assert job.texts.author_ta is None


def test_forgotten_author_or_name_still_stops(cfg):
    entry = load_entry(AGENT_DATE, cfg)
    with pytest.raises(AgentStop, match="author_ta"):
        check_entry(entry.model_copy(update={"author_id": "kapilar", "author_ta": ""}), [])
    raw = {"date": AGENT_DATE, "quote": entry.quote, "author_id": "", "layout": "",
           "background": "", "approved": False}  # fmt: skip
    assert any("Choose an author" in p for p in ce.entry_problems(raw, cfg))


def test_plan_may_not_drop_or_add_an_author(cfg, plan, agent_cfg):
    styles = load_yaml_text((cfg / "styles.yaml").read_text("utf-8"))
    entry, s = load_entry(AGENT_DATE, cfg), load_agent_settings()
    added = {**plan.model_dump(), "author_ta": "x"}
    assert any("author_ta" in p for p in validate_plan(added, entry, styles, [], s))
    named = entry.model_copy(update={"author_id": "x", "author_ta": "x"})
    assert any("author_ta" in p for p in validate_plan(plan.model_dump(), named, styles, [], s))


@pytest.mark.parametrize("answer", [GOOD, LLMError("HTTP 429", 429)])
def test_upload_text_has_no_author(plan, answer):
    llm = FakeLLM({"upload_text": answer})
    text, _, _ = pub.upload_text(plan, "", llm, load_agent_settings())
    lines = text.split("\n")
    assert "—" not in text and "None" not in text and "Source" not in text
    at = lines.index("DESCRIPTION") + 1
    body = [plan.quote, "", plan.translation, "", plan.meaning]
    assert "\n".join(lines[at:]).startswith("\n".join(body))
    assert lines[1].strip()
    prompt = llm.calls[0][1]
    assert "Author:" not in prompt and "None" not in prompt and "never name a person" in prompt


def test_draft_does_not_invent_a_writer(plan):
    llm = FakeLLM({"draft": {"translation_en": "A.", "meaning_ta": "B"}})
    draft(plan.quote, "", "", lambda: llm)
    assert "Author:" not in llm.calls[0][1] and "writer" not in llm.calls[0][1]


def test_adding_or_removing_the_author_is_a_new_entry(sample_texts):
    assert text_key(sample_texts) != text_key(replace(sample_texts, author_ta=None))


@needs_raqm
@pytest.mark.parametrize("name", ["centered_serif", "left_aligned", "tamil_large"])
def test_layouts_close_the_gap(name, styles, fonts, sample_texts):
    layout = styles["layouts"][name]
    with_author = build_text_image(sample_texts, layout, fonts, "#F5EFE6")
    ti = build_text_image(replace(sample_texts, author_ta=None), layout, fonts, "#F5EFE6")
    assert [b.name for b in ti.blocks] == SHOWN
    gaps = [b.box[1] - a.box[3] for a, b in zip(ti.blocks, ti.blocks[1:], strict=False)]
    assert gaps == [layout["gap_px"]] * 2  # no hole where the author was
    height = [t.blocks[-1].box[3] - t.blocks[0].box[1] for t in (ti, with_author)]
    assert height[0] < height[1]
    assert (ti.blocks[0].box[1] + ti.blocks[-1].box[3]) / 2 < 960


@needs_raqm
@needs_ffmpeg
@needs_tesseract
def test_rendered_short_passes_the_critic(styles, sample_texts, tmp_path):
    import subprocess

    music, out = tmp_path / "tone.wav", tmp_path / "short.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                    "sine=frequency=220:sample_rate=48000:duration=20", "-af",
                    "loudnorm=I=-14:TP=-1.5:LRA=11", "-ar", "48000", str(music)],
                   check=True)  # fmt: skip
    texts = replace(sample_texts, author_ta=None)
    render(RenderJob(texts, "left_aligned", "#382936", music, out), styles)
    assert critic(out, texts, "left_aligned", "#382936", styles) == []
