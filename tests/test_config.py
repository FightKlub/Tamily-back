"""Phase 0: config files validate against their schemas; validator catches broken config."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest
import yaml

from tests.frozen import DEFAULT_CONFIG
from tools.text_image import contrast_ratio
from tools.validate_config import ROOT, load_yaml_text, main, validate


def _brief_quote() -> str:
    brief = (ROOT / "docs" / "brief.md").read_text(encoding="utf-8")
    return re.search(r"Example quote: (.+?)\. Blank", brief).group(1)


def test_repo_config_is_valid():
    assert validate() == []


def test_cli_exit_code_ok(capsys):
    assert main([]) == 0
    assert "config OK" in capsys.readouterr().out


def test_sample_quote_is_byte_identical_to_brief():
    entries = load_yaml_text((DEFAULT_CONFIG / "content" / "2026-12.yaml").read_text("utf-8"))
    assert entries[0]["quote"].encode("utf-8") == _brief_quote().encode("utf-8")


def test_layouts_and_colours():
    styles = load_yaml_text((DEFAULT_CONFIG / "styles.yaml").read_text("utf-8"))
    assert set(styles["layouts"]) == {"centered_serif", "left_aligned", "tamil_large"}
    for name, layout in styles["layouts"].items():
        assert layout["order"] == ["quote", "author", "translation", "meaning"], name
        assert layout["block_center_y"] < 0.5, f"{name} must sit slightly above centre"
    assert len(styles["colours"]) == 58  # 8 starter colours + the owner's 50 (2026-12-20)
    for c in styles["colours"]:
        if "text" in c:
            assert contrast_ratio(c["hex"], c["text"]) >= 4.5, c["name"]


def test_colour_listed_twice_is_reported(cfg):
    _edit_yaml(cfg / "styles.yaml", lambda d: d["colours"][1].update(name="Terracotta"))
    _assert_problem(cfg, "name 'terracotta' is listed twice")


def test_authors_complete_and_name_ta_not_invented():
    authors = load_yaml_text((DEFAULT_CONFIG / "authors.yaml").read_text("utf-8"))
    assert [a["number"] for a in authors] == list(range(1, 94))
    # name_ta is owner-typed only; the generated file must leave every one empty.
    assert all(a["name_ta"] == "" for a in authors)


def test_history_is_list():
    assert isinstance(json.loads((DEFAULT_CONFIG / "history.json").read_text("utf-8")), list)


# ---------- broken-config fixtures (built in tmp_path from the real config) ----------


@pytest.fixture
def cfg(tmp_path: Path) -> Path:
    dst = tmp_path / "config"
    shutil.copytree(DEFAULT_CONFIG, dst)
    return dst


def _edit_yaml(path: Path, fn) -> None:
    data = load_yaml_text(path.read_text("utf-8"))
    fn(data)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


def _assert_problem(cfg: Path, needle: str) -> None:
    problems = validate(cfg)
    assert any(needle in p for p in problems), problems
    assert main([str(cfg)]) == 1


def test_bad_hex_colour(cfg):
    _edit_yaml(cfg / "styles.yaml", lambda d: d["colours"][0].update(hex="terracotta"))
    _assert_problem(cfg, "colours/0/hex")


def test_layout_below_centre(cfg):
    _edit_yaml(
        cfg / "styles.yaml", lambda d: d["layouts"]["centered_serif"].update(block_center_y=0.6)
    )
    _assert_problem(cfg, "block_center_y")


def test_music_prompt_names_artist(cfg):
    bad = "slow flute like Ilaiyaraaja"
    _edit_yaml(cfg / "styles.yaml", lambda d: d["music_moods"].update(calm=bad))
    _assert_problem(cfg, "names 'ilaiyaraaja'")


def test_unknown_author(cfg):
    _edit_yaml(cfg / "content" / "2026-12.yaml", lambda d: d[0].update(author_id="nobody"))
    _assert_problem(cfg, "not in authors.yaml")


def test_approved_needs_translation_meaning_and_name_ta(cfg):
    _edit_yaml(cfg / "content" / "2026-12.yaml", lambda d: d[0].update(approved=True))
    problems = validate(cfg)
    assert any("translation_en is empty" in p for p in problems)
    assert any("meaning is empty" in p for p in problems)
    assert any("has no name_ta" in p for p in problems)


def test_duplicate_quote_across_months(cfg):
    src = cfg / "content" / "2026-12.yaml"
    data = load_yaml_text(src.read_text("utf-8"))
    data[0]["date"] = "2027-01-01"
    (cfg / "content" / "2027-01.yaml").write_text(
        yaml.safe_dump(data, allow_unicode=True), encoding="utf-8"
    )
    _assert_problem(cfg, "quote already used")


def test_quote_already_in_history(cfg):
    q = _brief_quote()
    item = {"date": "2026-11-01", "quote": q, "background": "x", "music": "y", "layout": "z"}
    (cfg / "history.json").write_text(json.dumps([item], ensure_ascii=False), encoding="utf-8")
    _assert_problem(cfg, "history.json")


def test_missing_field(cfg):
    _edit_yaml(cfg / "content" / "2026-12.yaml", lambda d: d[0].pop("approved"))
    _assert_problem(cfg, "'approved' is a required property")


def test_unparseable_yaml(cfg):
    (cfg / "errors.yaml").write_text("- match: [unclosed\n", encoding="utf-8")
    _assert_problem(cfg, "cannot parse")


def test_near_duplicate_quote_is_caught_but_stored_text_untouched(cfg):
    path = cfg / "content" / "2026-12.yaml"
    entries = load_yaml_text(path.read_text("utf-8"))
    twin = dict(entries[0], date="2026-12-16")
    # same words with a zero-width joiner and doubled space: still the same quote
    twin["quote"] = entries[0]["quote"].replace(" ", "  ", 1) + "\u200d"
    path.write_text(yaml.safe_dump([*entries, twin], allow_unicode=True), encoding="utf-8")
    _assert_problem(cfg, "quote already used")
    reread = load_yaml_text(path.read_text("utf-8"))
    assert reread[0]["quote"].encode("utf-8") == _brief_quote().encode("utf-8")


def test_impossible_date(cfg):
    _edit_yaml(cfg / "content" / "2026-12.yaml", lambda d: d[0].update(date="2026-12-45"))
    _assert_problem(cfg, "not a real date")


def test_date_outside_file_month(cfg):
    _edit_yaml(cfg / "content" / "2026-12.yaml", lambda d: d[0].update(date="2027-01-03"))
    _assert_problem(cfg, "not in this file's month")


def test_yml_files_are_checked_too(cfg):
    src = cfg / "content" / "2026-12.yaml"
    (cfg / "content" / "2027-01.yml").write_text("- date: nope\n", encoding="utf-8")
    assert src.exists()
    _assert_problem(cfg, "content/2027-01.yml")


def test_artist_name_at_end_of_prompt(cfg):
    _edit_yaml(
        cfg / "styles.yaml", lambda d: d["music_moods"].update(calm="soft strings like Deva")
    )
    _assert_problem(cfg, "names 'deva'")


@pytest.mark.parametrize("value", ["terracotta", "Sage", "#4e3b2c", ""])
def test_background_name_or_hex_accepted(cfg, value):
    _edit_yaml(cfg / "content" / "2026-12.yaml", lambda d: d[0].update(background=value))
    assert validate(cfg) == []


@pytest.mark.parametrize("value", ["plain terracotta brown", "#B5653", "blue-ish"])
def test_background_free_text_rejected(cfg, value):
    _edit_yaml(cfg / "content" / "2026-12.yaml", lambda d: d[0].update(background=value))
    _assert_problem(cfg, "must be a colour name from styles.yaml or an exact #RRGGBB")


def test_own_published_short_and_discarded_rows_are_not_repeats(cfg):
    """After the 2026-12-15 Short is published, its own entry is still valid; a discarded
    (never posted) row never blocks a quote."""
    q = _brief_quote()
    rows = [{"date": "2026-12-15", "quote": q, "background": "#B5653B", "music": "m",
             "layout": "centered_serif", "status": "published"},
            {"date": "2099-01-01", "quote": q, "background": "", "music": "m", "layout": "",
             "status": "discarded"}]  # fmt: skip
    (cfg / "history.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    assert not [p for p in validate(cfg) if "already made" in p]
