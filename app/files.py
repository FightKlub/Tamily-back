"""Output files, Delete, open folder and the 7-day cleanup (Phase 6 slice 6).

Owner 2026-12-19: Delete removes the day's work files (~/.tamily-store/entries/<date>/) AND its
Videos\\Tamily\\<date> folder; the entry text and history stay. Work files are cleaned after 7
days. Before any track's files go, the track is written to history.json as `discarded` (if not
there yet), so its prompt + seed is never made again (hard rule 8).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from agent import plan as pl
from agent.publish import CHECK_NOTE
from app.config_edit import all_entries, is_date
from app.server import ApiError
from tools import assets as asset_store
from tools import history_file
from tools.storage import (
    CLEANUP_DAYS,
    LocalStorage,
    StorageError,
    cleanup,
    delete_entry,
    entry_prefix,
    exists,
    get_json,
)
from tools.trial_entry import TRIAL_DATE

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


def no_rerender(store: LocalStorage, config_dir: Path, date: str) -> str | None:
    """Why Re-render is not possible for this day, or None: "music" (no saved music, work files
    go after 7 days), "text" (a text was changed since), "entry" (gone or not approved)."""
    saved = asset_store.load(store, date) or {}
    if not saved.get("track") or not exists(store, asset_store.music_path(date)):
        return "music"
    if date == TRIAL_DATE:  # its entry lives in the run's own config copy
        return None
    try:
        entry = pl.load_entry(date, config_dir)
    except (pl.AgentStop, KeyError, ValueError):
        return "entry"
    if not entry.approved:
        return "entry"
    return None if saved.get("text_key") == asset_store.text_key(entry.texts()) else "text"


def day_files(store: LocalStorage, output: Path | None, date: object, config_dir: Path) -> dict:
    """What there is of a day: the finished Short (Videos\\Tamily), and whether it can be
    re-rendered."""
    date = _date(date)
    folder = output / date if output else None

    def text(name: str) -> str | None:
        p = folder / name if folder else None
        return p.read_bytes().decode("utf-8") if p and p.is_file() else None

    video = folder / "short.mp4" if folder else None
    made = video.stat().st_mtime_ns if video and video.is_file() else None
    return {"date": date, "video": made is not None, "version": str(made or ""),
            "upload": text("upload.txt"), "check": text(CHECK_NOTE),
            "no_rerender": no_rerender(store, config_dir, date)}  # fmt: skip


def record_tracks(store: LocalStorage, config_dir: Path, dates: list[str]) -> int:
    """Write every track these dates hold or held to history.json as `discarded`, unless the
    track is already listed. Returns how many rows were added."""
    quotes = {str(e.get("date")): e.get("quote") or "" for e in all_entries(config_dir)}
    held = []
    dates = [d for d in dates if d != TRIAL_DATE]  # test runs never touch the real history
    for date in dates:
        saved = get_json(store, f"{entry_prefix(date)}/assets.json", default={}) or {}
        tracks = [*saved.get("retired", []), *([saved["track"]] if saved.get("track") else [])]
        for t in tracks:
            colour = str(t.get("colour_hex") or saved.get("colour_hex") or "").upper()
            held.append({"date": date, "quote": quotes.get(date, ""), "background": colour,
                         "music": t["prompt"], "music_seed": int(t["seed"]),
                         "music_track": t["id"], "layout": "", "status": "discarded"})  # fmt: skip
    added = 0

    def add(history: list[dict]) -> list[dict]:
        nonlocal added
        listed = {h.get("music_track") for h in history if h.get("music_track")}
        past = {h["date"]: h["quote"] for h in history if h.get("quote")}
        new = []
        for row in held:
            if row["music_track"] not in listed:
                listed.add(row["music_track"])
                # the entry may be gone from content/: use the quote of an older row of that day
                new.append({**row, "quote": row["quote"] or past.get(row["date"], "")})
        added = len(new)
        return history + new

    history_file.update(config_dir, add)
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
    gone = []
    for date in sorted({p.split("/")[1] for p in doomed}):
        try:
            record_tracks(store, config_dir, [date])
        except (ValueError, KeyError, TypeError, AttributeError, StorageError) as e:
            print(f"Kept the old work files of {date}: cannot read its assets.json ({e})",
                  file=sys.stderr, flush=True)  # fmt: skip
            continue  # its track is not recorded, so its files stay
        gone += delete_entry(store, date)
    return gone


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
