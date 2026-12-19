"""Workflow test runs (Phase 5): a copy of config/ with a 2099-01-01 trial entry.

The trial entry's Tamil fields are byte COPIES of a real entry (no model and no person types
Tamil here); the copy holds only that entry. Still-empty owner fields get copies too
(meaning <- the quote) and a marked English placeholder. The copy's history is the real one,
except that rows of the trial quote are not counted as "published", so the trial is never
stopped because the owner published that quote. The workflow records the trial's rows as
`discarded` (agent.history apply --test).

    uv run python -m tools.trial_entry --out runs/trial-config [--from 2026-12-15]
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

import yaml

from tools.validate_config import DEFAULT_CONFIG, load_yaml_text, validate

TRIAL_DATE = "2099-01-01"
PLACEHOLDER_EN = "Every town is our town; everyone is our kin. (test placeholder)"


def _dump(path: Path, data) -> None:
    text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
    path.write_bytes(text.encode("utf-8"))


def _source(config_dir: Path, source_date: str | None) -> dict:
    entries = []
    for f in sorted((config_dir / "content").glob("*.yaml")):
        entries += load_yaml_text(f.read_text(encoding="utf-8")) or []
    entries = [e for e in entries if e.get("quote") and e.get("date") != TRIAL_DATE]
    if source_date:
        entries = [e for e in entries if e["date"] == source_date]
    if not entries:
        raise SystemExit(f"no entry with a quote{' for ' + source_date if source_date else ''}")
    return next((e for e in entries if e.get("approved")), entries[0])


def build(out: Path, config_dir: Path = DEFAULT_CONFIG, source_date: str | None = None) -> dict:
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(config_dir, out)
    src = _source(out, source_date)
    entry = {**src, "date": TRIAL_DATE, "approved": True}
    entry["meaning"] = src.get("meaning") or src["quote"]
    entry["translation_en"] = src.get("translation_en") or PLACEHOLDER_EN
    for f in (out / "content").glob("*.yaml"):
        f.unlink()  # only the trial entry: a copied quote would be a duplicate to the validator
    _dump(out / "content" / "2099-01.yaml", [entry])

    authors_p = out / "authors.yaml"
    authors = load_yaml_text(authors_p.read_text(encoding="utf-8"))
    a = next(x for x in authors if x["id"] == entry["author_id"])
    if not a.get("name_ta"):
        # bytes of the quote's first word, twice: not a real word, so Gemini never "repeats" it
        a["name_ta"] = src["quote"].split(" ")[0] * 2
        _dump(authors_p, authors)

    hist_p = out / "history.json"
    history = json.loads(hist_p.read_text(encoding="utf-8")) if hist_p.is_file() else []
    for h in history:
        if h.get("quote") == entry["quote"] and h.get("status", "published") == "published":
            h["status"] = "discarded"  # this copy only: the real history is untouched
    hist_p.write_bytes((json.dumps(history, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return entry


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m tools.trial_entry")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    ap.add_argument("--from", dest="source", help="copy this entry's date (default: first)")
    a = ap.parse_args(argv)
    entry = build(a.out, a.config, a.source)
    problems = validate(a.out)
    for p in problems:
        print(p)
    print(f"trial entry {entry['date']} (copied from the entry of {a.source or 'config'}) "
          f"-> {a.out}")  # fmt: skip
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
