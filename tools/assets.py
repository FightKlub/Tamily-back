"""Asset store (Phase 3): each entry's music + colour, saved under its date for retry reuse.

    entries/YYYY-MM-DD/assets.json   {date, text_key, mood, colour_hex, track, created_at}
    entries/YYYY-MM-DD/music.wav     the track this entry uses

Owner (2026-12-13): a retry reuses the saved music + colour **only if the entry's text is
unchanged** (quote, author_ta, translation, meaning). Edited text = a new entry: fresh music +
colour, and the old track is returned as `retired` so Publish records it as used (never again).
Paths are always built from the entry's own date, so one entry never reads another's folder.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from kaggle.pool import take_for_entry
from tools.storage import Storage, entry_prefix, exists, get_json, put_json
from tools.text_image import Texts

SEP = b"\x1f"  # unit separator: cannot occur in typed text, so fields never run together

# A live Kaggle job for an empty mood: (mood, date) -> track dict, with its WAV already saved at
# entries/<date>/music.wav (Phase 4 wires the real one).
LiveJob = Callable[[str, str], dict]


def text_key(texts: Texts) -> str:
    """SHA-256 of the exact UTF-8 bytes of the four locked texts. Nothing is normalised: a
    changed joiner or space is a changed entry."""
    parts = (texts.quote, texts.author_ta, texts.translation, texts.meaning)
    return hashlib.sha256(SEP.join(p.encode("utf-8") for p in parts)).hexdigest()


def assets_path(date: str) -> str:
    return f"{entry_prefix(date)}/assets.json"


def music_path(date: str) -> str:
    return f"{entry_prefix(date)}/music.wav"


def load(store: Storage, date: str) -> dict | None:
    return get_json(store, assets_path(date), default={}) or None


def reusable(store: Storage, date: str, key: str) -> dict | None:
    """The saved assets of this entry, only if its text is unchanged and its music is there."""
    saved = load(store, date)
    if not saved or saved.get("date") != date or saved.get("text_key") != key:
        return None
    return saved if exists(store, music_path(date)) else None


@dataclass(frozen=True)
class Resolved:
    assets: dict
    reused: bool  # True: retry of the same entry, Kaggle and the pool were not touched
    retired: dict | None  # an older track of this date that must be recorded as used


def resolve(store: Storage, date: str, texts: Texts, mood: str, colour_hex: str,
            live: LiveJob, fresh: bool = False) -> Resolved:  # fmt: skip
    """Music + colour for one entry: its own saved assets (retry, text unchanged), else an
    unused pool track of `mood`, else a live Kaggle job. `fresh` (Regenerate fresh) never
    reuses."""
    key = text_key(texts)
    if not fresh and (saved := reusable(store, date, key)):
        return Resolved(saved, True, None)

    old = load(store, date)
    retired = old.get("track") if old else None
    stale = [p for p in (music_path(date), assets_path(date)) if exists(store, p)]
    if stale:
        store.delete(stale)  # old music of this date: recorded as used via `retired`

    track = take_for_entry(store, mood, date)
    if track is None:
        track = live(mood, date)
        if not exists(store, music_path(date)):
            raise RuntimeError(f"live music job left no {music_path(date)}")
    assets = {
        "date": date,
        "text_key": key,
        "mood": mood,
        "colour_hex": colour_hex,
        "track": {k: track[k] for k in ("id", "prompt", "seed")},
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    put_json(store, assets_path(date), assets)
    return Resolved(assets, False, retired)
