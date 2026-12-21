"""Plan stage: Load job -> Director -> Validate plan -> (Style default). Brief §6.

Hard rule 2: the plan's quote, author_ta, translation and meaning are copied by CODE from the
entry; Gemini only picks mood / colour / layout, and Validate checks the texts byte-for-byte.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import ValidationError

from agent.llm import LLM, ask
from agent.state import LOCKED, AgentSettings, Entry, Plan
from tools.background import resolve_colour
from tools.errors import RenderError
from tools.validate_config import DEFAULT_CONFIG, NO_AUTHOR, load_yaml_text, quote_key


class AgentStop(Exception):
    """Load job refuses the entry (not approved, quote already used, missing data)."""

    def __init__(self, reason: str):
        self.stage = "load_job"
        self.detail = reason
        super().__init__(reason)


# ---------------------------------------------------------------- load job


def load_entry(date: str, config_dir: Path = DEFAULT_CONFIG) -> Entry:
    month = config_dir / "content" / f"{date[:7]}.yaml"
    if not month.is_file():
        raise AgentStop(f"no content file {month.name} for {date}")
    entries = load_yaml_text(month.read_text(encoding="utf-8")) or []
    raw = next((e for e in entries if str(e.get("date")) == date), None)
    if raw is None:
        raise AgentStop(f"no entry for {date} in {month.name}")
    authors = load_yaml_text((config_dir / "authors.yaml").read_text(encoding="utf-8"))
    author = next((a for a in authors if a["id"] == raw["author_id"]), None)
    if author is None and raw["author_id"] != NO_AUTHOR:
        raise AgentStop(f"author '{raw['author_id']}' is not in authors.yaml")
    return Entry(
        date=date, quote=raw["quote"], author_id=raw["author_id"],
        author_ta=(author.get("name_ta") or "") if author else None,
        author_en=(author.get("name_en") or "") if author else "",
        source=raw.get("source") or "",
        background=raw.get("background") or "", music=raw.get("music") or "",
        layout=raw.get("layout") or "", meaning=raw.get("meaning") or "",
        translation=raw.get("translation_en") or "", approved=bool(raw.get("approved")),
    )  # fmt: skip


def load_history(config_dir: Path = DEFAULT_CONFIG) -> list[dict]:
    p = config_dir / "history.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else []


def check_entry(entry: Entry, history: list[dict]) -> None:
    """Stop if the entry may not be made. The same date may be made again (Retry, Re-render,
    Regenerate fresh before posting); the same quote on another date may not."""
    if not entry.approved:
        raise AgentStop(f"entry {entry.date} is not approved")
    missing = [n for n in LOCKED if not getattr(entry, n)
               and not (n == "author_ta" and entry.author_id == NO_AUTHOR)]  # fmt: skip
    if missing:
        raise AgentStop(f"entry {entry.date} has empty {', '.join(missing)}")
    key = quote_key(entry.quote)
    for h in history:
        if h.get("status", "published") == "published" and h.get("date") != entry.date \
                and quote_key(h.get("quote", "")) == key:  # fmt: skip
            raise AgentStop(f"quote already made on {h['date']} (history.json)")


def published(history: list[dict]) -> list[dict]:
    return [h for h in history if h.get("status", "published") == "published"]


def _before(history: list[dict], date: str) -> list[dict]:
    """Published Shorts of earlier dates, oldest first (by date, not by row order)."""
    rows = [h for h in published(history) if str(h.get("date", "")) < date]
    return sorted(rows, key=lambda h: str(h["date"]))


def recent_colours(history: list[dict], n: int, date: str) -> list[str]:
    """Hex colours of the previous n Shorts, newest first."""
    out = [h["background"].upper() for h in reversed(_before(history, date))
           if h.get("background")]  # fmt: skip
    return out[:n]


def avoid_colours(history: list[dict], n: int, date: str, extra: list[str] = ()) -> list[str]:
    """Colours the Director may not pick: the previous n Shorts', plus every colour this date
    already had and discarded (Regenerate fresh: brief §9) and `extra` (the colour being
    replaced right now)."""
    same = [h["background"].upper() for h in history
            if h.get("date") == date and h.get("background")]  # fmt: skip
    return [*recent_colours(history, n, date), *same, *(c.upper() for c in extra if c)]


def allowed_colours(styles: dict, history: list[dict], settings: AgentSettings, date: str,
                    extra: list[str] = ()) -> list[str]:  # fmt: skip
    """Colour names the Director may pick. If every colour is blocked, the ones used longest
    ago come back first (never an empty choice)."""
    names = [(c["name"], c["hex"].upper()) for c in styles["colours"]]
    avoid = avoid_colours(history, settings.recent_colours, date, extra)
    free = [n for n, h in names if h not in avoid]
    if free:
        return free
    newest = {h: i for i, h in enumerate(avoid)}  # lower index = used more recently
    oldest = max(newest.get(h, -1) for _, h in names)
    return [n for n, h in names if newest.get(h, -1) == oldest]


def previous_layout(history: list[dict], date: str) -> str | None:
    prev = [h for h in _before(history, date) if h.get("layout")]
    return prev[-1]["layout"] if prev else None


# ---------------------------------------------------------------- director


def _choices(entry: Entry, styles: dict, history: list[dict], settings: AgentSettings,
             avoid: list[str] = ()) -> dict:  # fmt: skip
    colours = allowed_colours(styles, history, settings, entry.date, avoid)
    prev = previous_layout(history, entry.date)
    layouts = [n for n in styles["layouts"] if n != prev] or list(styles["layouts"])
    return {"moods": list(styles["music_moods"]), "colours": colours, "layouts": layouts}


def director_schema(choices: dict, entry: Entry) -> dict:
    props: dict = {"mood": {"type": "string", "enum": choices["moods"]}}
    if not entry.background:
        props["colour"] = {"type": "string", "enum": choices["colours"]}
    if not entry.layout:
        props["layout"] = {"type": "string", "enum": choices["layouts"]}
    return {"type": "object", "properties": props, "required": list(props)}


def director_prompt(entry: Entry, choices: dict) -> str:
    lines = [
        "You direct a 15-second YouTube Short that shows one classic Tamil quote on a plain",
        "earthy background with slow, soothing instrumental music.",
        "Decide the MOOD of the quote from its approved English translation and Tamil meaning.",
        f"Moods: {', '.join(choices['moods'])}.",
        f"English translation: {entry.translation}",
        f"Tamil meaning: {entry.meaning}",
    ]
    if entry.music:
        lines.append(f"The owner's music wish (a hint for the mood): {entry.music}")
    if not entry.background:
        lines.append(f"Also pick ONE background colour from: {', '.join(choices['colours'])}.")
    if not entry.layout:
        lines.append(f"Also pick ONE text layout from: {', '.join(choices['layouts'])}.")
    lines.append("Answer only with the JSON object.")
    return "\n".join(lines)


def build_plan(entry: Entry, styles: dict, mood: str, colour: str, layout: str,
               picked_by: str = "director") -> dict:  # fmt: skip
    """The plan dict. Texts are copied from the entry here, nowhere else."""
    owner_colour, owner_layout = bool(entry.background.strip()), bool(entry.layout.strip())
    colour = entry.background.strip() if owner_colour else colour
    try:
        colour_hex = resolve_colour(colour, styles) or ""
    except RenderError:
        colour_hex = ""
    return {
        "date": entry.date, "quote": entry.quote, "author_ta": entry.author_ta,
        "translation": entry.translation, "meaning": entry.meaning, "source": entry.source,
        "mood": mood, "colour": colour, "colour_hex": colour_hex,
        "layout": entry.layout.strip() if owner_layout else layout,
        "picked_by": picked_by, "owner_colour": owner_colour, "owner_layout": owner_layout,
    }  # fmt: skip


def director(entry: Entry, styles: dict, history: list[dict], settings: AgentSettings,
             llm: LLM, simulate: str | None = None,
             avoid: list[str] = ()) -> tuple[dict | None, list[str]]:  # fmt: skip
    """One Director call (with `llm_attempts` tries). Returns (plan, problems)."""
    choices = _choices(entry, styles, history, settings, avoid)
    answer, problems = ask(llm, director_prompt(entry, choices), director_schema(choices, entry),
                           "director", settings.llm_attempts)  # fmt: skip
    if answer is None:
        return None, problems
    plan = build_plan(entry, styles, str(answer.get("mood", "")),
                      str(answer.get("colour", "")), str(answer.get("layout", "")))  # fmt: skip
    if simulate == "director_invalid":
        plan["quote"] = plan["quote"] + "‌"  # forced invalid plan: text lock must catch it
    return plan, problems


# ---------------------------------------------------------------- validate + style default


def validate_plan(plan: dict | None, entry: Entry, styles: dict, history: list[dict],
                  settings: AgentSettings, avoid: list[str] = ()) -> list[str]:  # fmt: skip
    if plan is None:
        return ["no plan"]
    try:
        p = Plan(**plan)
    except ValidationError as e:
        return [f"plan schema: {err['loc']}: {err['msg']}" for err in e.errors()]
    problems = []
    for name in LOCKED:
        src = entry.translation if name == "translation" else getattr(entry, name)
        if getattr(p, name) != src:  # str equality = same UTF-8 bytes; None = no author
            problems.append(f"text lock: plan {name} differs from the approved entry")
    if p.mood not in styles["music_moods"]:
        problems.append(f"mood '{p.mood}' is not in styles.yaml music_moods")
    try:
        want = resolve_colour(p.colour, styles)
    except RenderError as e:
        want = None
        problems.append(e.detail)
    if not want or p.colour_hex.upper() != want:
        problems.append(f"colour '{p.colour}' does not give {p.colour_hex or 'a #RRGGBB'}")
    if not p.owner_colour:
        names = {c["name"] for c in styles["colours"]}
        if p.colour not in names:
            problems.append(f"Director colour '{p.colour}' is not on the owner's list")
        elif p.colour not in allowed_colours(styles, history, settings, p.date, avoid):
            n = settings.recent_colours
            problems.append(f"colour '{p.colour}' was used by one of the last {n} Shorts "
                            "or discarded for this date")  # fmt: skip
    if p.layout not in styles["layouts"]:
        problems.append(f"layout '{p.layout}' is not in styles.yaml")
    elif not p.owner_layout and len(styles["layouts"]) > 1 \
            and p.layout == previous_layout(history, p.date):  # fmt: skip
        problems.append(f"layout '{p.layout}' repeats the previous Short's layout")
    return problems


def style_default(entry: Entry, styles: dict, history: list[dict],
                  settings: AgentSettings, avoid: list[str] = ()) -> dict:  # fmt: skip
    """Brief §6.2: after two invalid plans, the style-bank defaults (still obeying the
    colour and layout rotation rules)."""
    d = styles["defaults"]
    allowed = allowed_colours(styles, history, settings, entry.date, avoid)
    names = [c["name"] for c in styles["colours"]]
    start = names.index(d["colour"]) if d["colour"] in names else 0
    order = names[start:] + names[:start]
    colour = next(n for n in order if n in allowed)
    layouts = list(styles["layouts"])
    prev = previous_layout(history, entry.date)
    i = layouts.index(d["layout"]) if d["layout"] in layouts else 0
    layout = layouts[i] if layouts[i] != prev or len(layouts) == 1 \
        else layouts[(i + 1) % len(layouts)]  # fmt: skip
    return build_plan(entry, styles, d["mood"], colour, layout, picked_by="default")
