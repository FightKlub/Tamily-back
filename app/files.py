"""Output files, Delete, open folder and the 7-day cleanup (Phase 6 slice 6).

Owner 2026-12-19: Delete removes the day's work files (~/.tamily-store/entries/<date>/) AND its
Videos\\Tamily\\<date> folder; the entry text and history stay. Work files are cleaned after 7
days. Before any track's files go, the track is written to history.json as `discarded` (if not
there yet), so its prompt + seed is never made again (hard rule 8).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from agent.publish import CHECK_NOTE
from app.config_edit import all_entries, is_date
from app.server import ApiError
from tools.storage import (
    CLEANUP_DAYS,
    LocalStorage,
    cleanup,
    delete_entry,
    entry_prefix,
    get_json,
)

NAMES = ("short.mp4", "upload.txt", CHECK_NOTE)


def _date(date: object) -> str:
    if not is_date(date):
        raise ApiError("the date must be a real day, YYYY-MM-DD")
    return str(date)


def output_file(output: Path, date: object, name: str) -> Path:
    if name not in NAMES:
        raise ApiError("no such file", 404)
    p = output / _date(date) / name
    if not p.is_file():
        raise ApiError(f"{name} for {date} is not there (not made yet, or deleted)", 404)
    return p


def record_tracks(store: LocalStorage, config_dir: Path, dates: list[str]) -> int:
    """Write every track these dates hold or held to history.json as `discarded`, unless the
    track is already listed. Returns how many rows were added."""
    path = config_dir / "history.json"
    history = json.loads(path.read_text("utf-8")) if path.is_file() else []
    listed = {h.get("music_track") for h in history if h.get("music_track")}
    quotes = {str(e.get("date")): e.get("quote") or "" for e in all_entries(config_dir)}
    added = 0
    for date in dates:
        saved = get_json(store, f"{entry_prefix(date)}/assets.json", default={}) or {}
        tracks = [*saved.get("retired", []), *([saved["track"]] if saved.get("track") else [])]
        for t in tracks:
            if t["id"] in listed:
                continue
            colour = str(t.get("colour_hex") or saved.get("colour_hex") or "").upper()
            history.append({"date": date, "quote": quotes.get(date, ""), "background": colour,
                            "music": t["prompt"], "music_seed": int(t["seed"]),
                            "music_track": t["id"], "layout": "",
                            "status": "discarded"})  # fmt: skip
            listed.add(t["id"])
            added += 1
    if added:
        path.write_bytes((json.dumps(history, ensure_ascii=False, indent=2) + "\n").encode())
    return added


def delete_day(store: LocalStorage, output: Path | None, config_dir: Path, date: object,
               active_date: str | None) -> dict:  # fmt: skip
    date = _date(date)
    if active_date == date:
        raise ApiError("A Short of this day is being made: wait until it finishes.", 409)
    record_tracks(store, config_dir, [date])
    work = delete_entry(store, date)
    removed = []
    if output and (output / date).is_dir():
        try:
            shutil.rmtree(output / date)
        except OSError as e:
            raise ApiError(f"Could not delete Videos\\Tamily\\{date}: a file is open in another "
                           "program. Close it and press Delete again.", 409) from e  # fmt: skip
        removed.append(str(output / date))
    return {"deleted": [*work, *removed]}


def clean_old(store: LocalStorage, config_dir: Path, days: int = CLEANUP_DAYS,
              now: datetime | None = None) -> list[str]:  # fmt: skip
    """The 7-day cleanup of work files (Videos\\Tamily is never touched)."""
    doomed = cleanup(store, days, now or datetime.now(UTC), dry_run=True)
    dates = sorted({p.split("/")[1] for p in doomed})
    record_tracks(store, config_dir, dates)
    return cleanup(store, days, now or datetime.now(UTC))


def windows_path(p: Path) -> str:
    r = subprocess.run(["wslpath", "-w", str(p)], capture_output=True, text=True, timeout=10)
    if r.returncode:
        raise ApiError("cannot find the Windows path of that folder")
    return r.stdout.strip()


def open_folder(output: Path | None, date: object,
                opener: Callable[[str], None] | None = None) -> dict:  # fmt: skip
    if output is None:
        raise ApiError("no output folder set (output_dir in config/agent.yaml)")
    folder = output / _date(date) if date else output
    if not folder.is_dir():
        raise ApiError("that folder is not there yet", 404)
    (opener or (lambda w: subprocess.Popen(["explorer.exe", w])))(windows_path(folder))
    return {"opened": str(folder)}
