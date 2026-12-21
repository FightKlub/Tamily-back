"""Asset store: each entry's music + colour, saved under its date for retry reuse.

    entries/YYYY-MM-DD/assets.json   {date, text_key, mood, colour_hex, track, created_at}
    entries/YYYY-MM-DD/music.wav     the track this entry uses

Owner (2026-12-13): a retry reuses the saved music + colour **only if the entry's text is
unchanged** (quote, author_ta, translation, meaning). Edited text = a new entry: fresh music +
colour, and the old track is returned as `retired` so Publish records it as used (never again).
Paths are always built from the entry's own date, so one entry never reads another's folder.
A new track is made on the laptop GPU (music/runner.py, Phase 5) by the `make` callable.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from tools.storage import ENTRIES, Storage, entry_prefix, exists, get_json, put_json
from tools.text_image import Texts

SEP = b"\x1f"  # unit separator: cannot occur in typed text, so fields never run together

# Makes a new track: (mood, date) -> track dict {id, prompt, seed}, with its WAV already saved at
# entries/<date>/music.wav (agent/run.py: ACE-Step on the laptop).
MakeMusic = Callable[[str, str], dict]


def text_key(texts: Texts) -> str:
    """SHA-256 of the exact UTF-8 bytes of the four locked texts. Nothing is normalised: a
    changed joiner or space is a changed entry."""
    parts = (texts.quote, texts.author_ta, texts.translation, texts.meaning)
    return hashlib.sha256(SEP.join((p or "").encode("utf-8") for p in parts)).hexdigest()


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
    reused: bool  # True: retry of the same entry, no new music was made
    retired: list[dict]  # older tracks of this date: Publish records them as used (by id, once)


TRACK_KEYS = ("id", "prompt", "seed")
LATER_OUTPUTS = ("short.mp4", "upload.txt")  # made from the old text: gone with its music


def _track(t: dict) -> dict:
    return {k: t[k] for k in TRACK_KEYS}


def _retired(old: dict) -> list[dict]:
    """Every track this date ever held (its current one included)."""
    out = list(old.get("retired", []))
    t = old.get("track")
    if t and t["id"] not in {r["id"] for r in out}:
        out.append({**_track(t), "colour_hex": old.get("colour_hex") or ""})
    return out


def known_tracks(store: Storage) -> list[dict]:
    """Every track any entry holds or held (not yet in history.json if never published): a new
    track must not repeat any of their prompt + seed pairs (hard rule 8)."""
    out = []
    for o in store.list(ENTRIES):
        if o.path.endswith("/assets.json"):
            saved = get_json(store, o.path, default={}) or {}
            out += [t for t in [saved.get("track"), *saved.get("retired", [])] if t]
    return out


def resolve(store: Storage, date: str, texts: Texts, mood: str, colour_hex: str,
            make: MakeMusic, fresh: bool = False,
            owner_colour: str | None = None) -> Resolved:  # fmt: skip
    """Music + colour for one entry: its own saved assets (retry, text unchanged), else a new
    track made now. `fresh` (Regenerate fresh) never reuses. `owner_colour` (the entry's own
    background) always wins over a saved colour.

    Failure safety: assets.json records the old tracks (`retired`) BEFORE anything is deleted,
    so no failed step loses a used track."""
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
        "retired": _retired(old),
    }
    put_json(store, assets_path(date), base)
    stale = [f"{entry_prefix(date)}/{n}" for n in ("music.wav", *LATER_OUTPUTS)]
    stale = [p for p in stale if exists(store, p)]
    if stale:
        store.delete(stale)

    track = make(mood, date)
    if not exists(store, music_path(date)):
        raise RuntimeError(f"music step left no {music_path(date)}")
    assets = {**base, "text_key": key, "track": _track(track),
              "created_at": datetime.now(UTC).isoformat(timespec="seconds")}  # fmt: skip
    put_json(store, assets_path(date), assets)
    return Resolved(assets, False, assets["retired"])
