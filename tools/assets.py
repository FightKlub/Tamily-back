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
    retired: list[dict]  # older tracks of this date: Publish records them as used (by id, once)


TRACK_KEYS = ("id", "prompt", "seed")
LATER_OUTPUTS = ("short.mp4", "upload.txt")  # made from the old text: gone with its music


def _track(t: dict) -> dict:
    return {k: t[k] for k in TRACK_KEYS}


def _retired(store: Storage, old: dict) -> list[dict]:
    """Every track this date ever held. A track being taken when a run died counts only if its
    WAV left the pool folder (else it is still on offer and was never used)."""
    out = list(old.get("retired", []))
    taking = old.get("taking")
    if taking and exists(store, taking["pool_path"]):
        taking = None  # the move never happened
    for t in (old.get("track"), taking):
        if t and t["id"] not in {r["id"] for r in out}:
            out.append({**_track(t), "colour_hex": old.get("colour_hex") or ""})
    return out


def resolve(store: Storage, date: str, texts: Texts, mood: str, colour_hex: str,
            live: LiveJob, fresh: bool = False,
            owner_colour: str | None = None) -> Resolved:  # fmt: skip
    """Music + colour for one entry: its own saved assets (retry, text unchanged), else an
    unused pool track of `mood`, else a live Kaggle job. `fresh` (Regenerate fresh) never
    reuses. `owner_colour` (the entry's own background) always wins over a saved colour.

    Failure safety: assets.json records the old tracks (`retired`) BEFORE anything is deleted,
    and a pool track (`taking`) BEFORE it is moved, so no failed step loses a used track."""
    key = text_key(texts)
    if not fresh and (saved := reusable(store, date, key)):
        if owner_colour and saved.get("colour_hex") != owner_colour:
            saved = {**saved, "colour_hex": owner_colour}
            put_json(store, assets_path(date), saved)
        return Resolved(saved, True, list(saved.get("retired", [])))

    old = load(store, date) or {}
    base = {
        "date": date,
        "text_key": None,  # not reusable until a new track is in place
        "mood": mood,
        "colour_hex": owner_colour or colour_hex,
        "retired": _retired(store, old),
    }
    put_json(store, assets_path(date), base)
    stale = [f"{entry_prefix(date)}/{n}" for n in ("music.wav", *LATER_OUTPUTS)]
    stale = [p for p in stale if exists(store, p)]
    if stale:
        store.delete(stale)

    def record_taking(t: dict) -> None:
        put_json(
            store, assets_path(date), {**base, "taking": {**_track(t), "pool_path": t["path"]}}
        )

    track = take_for_entry(store, mood, date, before_move=record_taking)
    if track is None:
        track = live(mood, date)
        if not exists(store, music_path(date)):
            raise RuntimeError(f"live music job left no {music_path(date)}")
    assets = {**base, "text_key": key, "track": _track(track),
              "created_at": datetime.now(UTC).isoformat(timespec="seconds")}  # fmt: skip
    put_json(store, assets_path(date), assets)
    return Resolved(assets, False, assets["retired"])
