"""Agent data: the day's entry, the Director's plan, settings and the LangGraph run state.

The four locked texts (quote, author_ta, translation, meaning) are always copied by code from
the owner's files, never produced by a model (hard rule 2). Nothing here normalises them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, TypedDict

from pydantic import BaseModel, ConfigDict

from tools.text_image import Texts
from tools.validate_config import DEFAULT_CONFIG, load_yaml_text

Mode = Literal["create", "rerender", "fresh"]
LOCKED = ("quote", "author_ta", "translation", "meaning")


class Entry(BaseModel):
    """One day of the monthly content file + the author's Tamil name from authors.yaml."""

    model_config = ConfigDict(frozen=True, str_strip_whitespace=False)
    date: str
    quote: str
    author_id: str
    author_ta: str | None  # None = "No author"
    author_en: str = ""
    source: str = ""
    background: str = ""
    music: str = ""
    layout: str = ""
    meaning: str
    translation: str
    approved: bool = False

    def texts(self) -> Texts:
        return Texts(self.quote, self.author_ta, self.translation, self.meaning)


class Plan(BaseModel):
    """What the Short will look and sound like. Texts are copies of the entry's."""

    model_config = ConfigDict(str_strip_whitespace=False)
    date: str
    quote: str
    author_ta: str | None  # None = "No author"
    translation: str
    meaning: str
    source: str = ""
    mood: str
    colour: str  # a styles.yaml colour name or #RRGGBB, as chosen
    colour_hex: str
    layout: str
    picked_by: Literal["director", "default"] = "director"
    owner_colour: bool = False  # the entry's own background (always wins)
    owner_layout: bool = False

    def texts(self) -> Texts:
        return Texts(self.quote, self.author_ta, self.translation, self.meaning)


@dataclass(frozen=True)
class AgentSettings:
    gemini_model: str
    gemini_fallback_models: list[str] = field(default_factory=list)
    recent_colours: int = 4
    max_retries: int = 2
    llm_attempts: int = 2
    template_hashtags: list[str] = field(default_factory=lambda: ["#Tamil", "#Shorts"])
    output_dir: str = ""  # finished Shorts: <output_dir>/<date>/ ("" = store only)
    key_dir: str = ""  # folder of gemini-key (the app sets TAMILY_KEY_DIR from it)

    @property
    def models(self) -> list[str]:
        return [self.gemini_model, *self.gemini_fallback_models]


def load_agent_settings(config_dir: Path = DEFAULT_CONFIG) -> AgentSettings:
    data = load_yaml_text((config_dir / "agent.yaml").read_text(encoding="utf-8")) or {}
    return AgentSettings(**data)


class RunState(TypedDict, total=False):
    """LangGraph state. Plain JSON-able values only."""

    date: str
    mode: Mode
    simulate: str | None
    entry: dict[str, Any]
    plan: dict[str, Any] | None
    plan_problems: list[str]
    director_tries: int
    assets: dict[str, Any]
    retired: list[dict[str, Any]]
    music_file: str
    video: str
    faults: list[dict[str, str]]
    attempts: int
    flagged: bool
    fix_asset: str | None  # "music" or "colour": what the Asset resolver must redo
    upload_text: str
    upload_fallback: bool
    published: list[str]
    history_rows: list[dict]
    stopped: str | None  # Load job refused the entry (reason)
    avoid_colours: list[str]  # Regenerate fresh: the colour being replaced
