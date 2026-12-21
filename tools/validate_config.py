"""Validate every file in config/ against its JSON schema, plus cross-file checks.

Run:  uv run python -m tools.validate_config [config_dir]
Prints one line per problem and exits 1 if there is any problem, else prints "config OK".

Tamil text is compared as-is: never normalised, stripped or re-encoded (hard rule 2).
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config"
NO_AUTHOR = "none"  # author_id of an entry shown without any author line (owner 2026-12-21)
HEX_RE = re.compile(r"#[0-9A-Fa-f]{6}")

# Words that must never appear in a music prompt (hard rule 3: describe sound, never name an
# artist, composer or song). Lower-case; matched as whole words. A backstop only: the Director
# prompt and review are the real guard.
MUSIC_DENYLIST = (
    "ilaiyaraaja",
    "ilayaraja",
    "rahman",
    "harris jayaraj",
    "anirudh",
    "yuvan",
    "msv",
    "viswanathan",
    "deva",
    "vidyasagar",
    "in the style of",
    "cover of",
    "remix of",
    "suno",
)


class _TextDatesLoader(yaml.SafeLoader):
    """SafeLoader that keeps dates such as 2026-12-15 as plain strings."""


_TextDatesLoader.yaml_implicit_resolvers = {
    ch: [(tag, rx) for tag, rx in resolvers if tag != "tag:yaml.org,2002:timestamp"]
    for ch, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


_DENY_RX = re.compile(r"\b(" + "|".join(re.escape(w) for w in MUSIC_DENYLIST) + r")\b")
_INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff"))
_MONTH_FILE = re.compile(r"^(\d{4})-(\d{2})\.ya?ml$")


def named_artists(text: str) -> list[str]:
    """Deny-listed names/phrases found in a music prompt."""
    return sorted(set(_DENY_RX.findall(text.lower())))


def quote_key(quote: str) -> str:
    """Comparison key for the no-repeat check ONLY (hard rule 8). The stored quote is never
    changed: this copy drops invisible joiners, unifies Unicode form and collapses spaces so a
    near-identical retype still counts as the same quote."""
    q = unicodedata.normalize("NFC", quote).translate(_INVISIBLE)
    return " ".join(q.split())


def load_yaml_text(text: str) -> Any:
    """Parse YAML like yaml.safe_load, but leave dates as strings."""
    return yaml.load(text, Loader=_TextDatesLoader)  # noqa: S506 - SafeLoader subclass


def _load_yaml(path: Path) -> Any:
    with path.open(encoding="utf-8") as f:
        return load_yaml_text(f.read())


def _load_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def _schema_problems(data: Any, schema_path: Path, label: str) -> list[str]:
    validator = Draft202012Validator(_load_json(schema_path))
    out = []
    for err in sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path)):
        where = "/".join(str(p) for p in err.absolute_path) or "(top)"
        out.append(f"{label}: {where}: {err.message}")
    return out


def validate(config_dir: Path = DEFAULT_CONFIG) -> list[str]:
    """Return a list of human-readable problems (empty list = valid)."""
    problems: list[str] = []
    schemas = config_dir / "schemas"

    def load(name: str, loader) -> Any:
        path = config_dir / name
        if not path.is_file():
            problems.append(f"{name}: file missing")
            return None
        try:
            return loader(path)
        except (yaml.YAMLError, json.JSONDecodeError, UnicodeDecodeError) as e:
            problems.append(f"{name}: cannot parse: {e}")
            return None

    styles = load("styles.yaml", _load_yaml)
    authors = load("authors.yaml", _load_yaml)
    errors = load("errors.yaml", _load_yaml)
    history = load("history.json", _load_json)
    music = load("music.yaml", _load_yaml)
    agent = load("agent.yaml", _load_yaml)

    for data, name, schema in [
        (styles, "styles.yaml", "styles"),
        (authors, "authors.yaml", "authors"),
        (errors, "errors.yaml", "errors"),
        (history, "history.json", "history"),
        (music, "music.yaml", "music"),
        (agent, "agent.yaml", "agent"),
    ]:
        if data is not None:
            problems += _schema_problems(data, schemas / f"{schema}.schema.json", name)

    content: dict[str, list] = {}
    content_dir = config_dir / "content"
    for path in sorted([*content_dir.glob("*.yaml"), *content_dir.glob("*.yml")]):
        label = f"content/{path.name}"
        data = load(f"content/{path.name}", _load_yaml)
        if data is None:
            continue
        data = data or []
        problems += _schema_problems(data, schemas / "content.schema.json", label)
        content[label] = data if isinstance(data, list) else []

    if problems:  # cross-checks assume schema-valid data
        return problems

    # styles: defaults must point at things that exist; prompts must not name artists/songs
    layouts = styles["layouts"]
    colour_names = {c["name"] for c in styles["colours"]}
    for key in ("name", "hex"):  # both look a colour up, so a repeat would hide the second one
        vals = [c[key].lower() for c in styles["colours"]]
        for dup in sorted({v for v in vals if vals.count(v) > 1}):
            problems.append(f"styles.yaml: colours: {key} '{dup}' is listed twice")
    d = styles["defaults"]
    if d["layout"] not in layouts:
        problems.append(f"styles.yaml: defaults/layout '{d['layout']}' is not a layout")
    if d["mood"] not in styles["music_moods"]:
        problems.append(f"styles.yaml: defaults/mood '{d['mood']}' is not in music_moods")
    if d["colour"] not in colour_names:
        problems.append(f"styles.yaml: defaults/colour '{d['colour']}' is not in colours")
    for mood, prompt in styles["music_moods"].items():
        for bad in named_artists(prompt):
            problems.append(f"styles.yaml: music_moods/{mood}: names '{bad}'")

    # authors: unique ids and numbers
    ids = [a["id"] for a in authors]
    by_id = {a["id"]: a for a in authors}
    for dup in sorted({i for i in ids if ids.count(i) > 1}):
        problems.append(f"authors.yaml: duplicate id '{dup}'")
    if NO_AUTHOR in ids:
        problems.append(f"authors.yaml: id '{NO_AUTHOR}' is reserved for 'no author'")
    nums = [a["number"] for a in authors]
    for dup in sorted({n for n in nums if nums.count(n) > 1}):
        problems.append(f"authors.yaml: duplicate number {dup}")

    # content entries
    seen_quotes: dict[str, str] = {}
    seen_dates: dict[str, str] = {}
    history_quotes: dict[str, set[str]] = {}  # published quotes -> their dates
    for h in history:
        if h.get("status", "published") == "published":
            history_quotes.setdefault(quote_key(h["quote"]), set()).add(str(h.get("date")))
    for label, entries in content.items():
        month = _MONTH_FILE.match(label.removeprefix("content/"))
        if month is None:
            problems.append(f"{label}: file name must be YYYY-MM.yaml")
        for i, e in enumerate(entries):
            where = f"{label}: entry {i} ({e['date']})"
            try:
                day = dt.date.fromisoformat(e["date"])
            except ValueError:
                problems.append(f"{where}: not a real date")
            else:
                if month and (day.year, day.month) != (int(month[1]), int(month[2])):
                    problems.append(f"{where}: date is not in this file's month")
            if e["date"] in seen_dates:
                problems.append(f"{where}: date also used in {seen_dates[e['date']]}")
            seen_dates[e["date"]] = label
            key = quote_key(e["quote"])
            if key in seen_quotes:
                problems.append(f"{where}: quote already used in {seen_quotes[key]}")
            seen_quotes[key] = where
            if history_quotes.get(key, set()) - {str(e["date"])}:  # same day = the Short itself
                problems.append(f"{where}: quote already made (history.json)")
            author = by_id.get(e["author_id"])
            if author is None and e["author_id"] != NO_AUTHOR:
                problems.append(f"{where}: author_id '{e['author_id']}' not in authors.yaml")
            if e["layout"] and e["layout"] not in layouts:
                problems.append(f"{where}: layout '{e['layout']}' not in styles.yaml")
            bg = (e["background"] or "").strip()
            named = bg.lower() in {n.lower() for n in colour_names}
            if bg and not named and not HEX_RE.fullmatch(bg):
                problems.append(f"{where}: background '{bg}' must be a colour name from "
                                "styles.yaml or an exact #RRGGBB (owner 2026-12-13)")  # fmt: skip
            for bad in named_artists(e["music"]):
                problems.append(f"{where}: music names '{bad}'")
            if e["approved"]:
                if not e["translation_en"]:
                    problems.append(f"{where}: approved but translation_en is empty")
                if not e["meaning"]:
                    problems.append(f"{where}: approved but meaning is empty")
                if author is not None and not author["name_ta"]:
                    problems.append(f"{where}: approved but author '{author['id']}' has no name_ta")
    return problems


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    sys.stdout.reconfigure(encoding="utf-8")
    config_dir = Path(argv[0]) if argv else DEFAULT_CONFIG
    problems = validate(config_dir)
    for p in problems:
        print(p)
    if problems:
        print(f"{len(problems)} problem(s)")
        return 1
    print("config OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
