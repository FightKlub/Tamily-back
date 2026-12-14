"""Apply a run's history rows to config/history.json (Phase 5, GitHub Actions).

The runner makes the Short from the commit pinned at dispatch, then adds its rows to the
*latest* `main` (so a config edit saved during the run is kept) and pushes:

    uv run python -m agent.history apply rows.json [--config DIR] [--test]

`--test` (workflow test runs on the 2099-01-01 test entry) records every row as `discarded`: the
track is never offered again, but the quote is not marked as used. Applying the same rows twice
changes nothing.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from agent.publish import append_history
from tools.validate_config import DEFAULT_CONFIG


def read_rows(path: Path) -> list[dict]:
    rows = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise ValueError(f"{path}: expected a JSON list of history rows")
    return rows


def write_rows(rows: list[dict], path: Path) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes(json.dumps(rows, ensure_ascii=False, indent=2).encode("utf-8"))


def apply(rows: list[dict], config_dir: Path = DEFAULT_CONFIG, test: bool = False) -> list[dict]:
    if not rows:
        return []
    p = config_dir / "history.json"
    history = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else []
    if all(r in history for r in rows):
        return history  # already applied (a retried push): leave the file as it is
    if not test:
        return append_history(rows, config_dir)
    listed = {h.get("music_track") for h in history if h.get("music_track")}
    for r in rows:
        if r.get("music_track") in listed:
            continue
        history.append({**r, "status": "discarded", "layout": r.get("layout", "")})
        listed.add(r.get("music_track"))
    p.write_bytes((json.dumps(history, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return history


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m agent.history")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ap_apply = sub.add_parser("apply")
    ap_apply.add_argument("rows", type=Path)
    ap_apply.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    ap_apply.add_argument("--test", action="store_true", help="record all rows as discarded")
    a = ap.parse_args(argv)
    rows = read_rows(a.rows)
    apply(rows, a.config, a.test)
    print(f"history: {len(rows)} row(s) applied to {a.config / 'history.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
