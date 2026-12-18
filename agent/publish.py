"""Upload text + Publish (brief §6.1).

upload.txt: Gemini writes ONLY the title halves, one Tamil + one English line and extra
hashtags. CODE inserts the quote, author_ta, translation and meaning byte-for-byte (hard rule 2).
Gemini failing twice -> the fixed template (owner 2026-12-14), status "fallback".
Publish: short.mp4 + upload.txt to the store's entries/<date>/ and to the owner's output folder
(<output_dir>/<date>/, owner 2026-12-18), and history.json rows.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from agent.llm import LLM, ask
from agent.state import AgentSettings, Plan
from tools.ocr import similarity
from tools.storage import Storage, entry_prefix, put_file
from tools.validate_config import DEFAULT_CONFIG, quote_key

TITLE_MAX = 100  # YouTube title limit (brief §6.1)
NEAR_COPY = 0.6  # similarity at which a Gemini line counts as a retyped quote / meaning
HASHTAG = re.compile(r"#[^\s#]{1,40}")

UPLOAD_SCHEMA = {
    "type": "object",
    "properties": {
        "title_ta": {"type": "string"},
        "title_en": {"type": "string"},
        "line_ta": {"type": "string"},
        "line_en": {"type": "string"},
        "hashtags": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["title_ta", "title_en", "line_ta", "line_en", "hashtags"],
}


def upload_prompt(plan: Plan, author_en: str) -> str:
    return "\n".join([
        "Write YouTube Shorts upload text for a 15-second video that shows this classic Tamil",
        "quote with its English translation and Tamil meaning. Be respectful and simple.",
        f"Quote (Tamil): {plan.quote}",
        f"Author: {author_en} ({plan.author_ta})",
        f"Source: {plan.source}",
        f"English translation: {plan.translation}",
        f"Tamil meaning: {plan.meaning}",
        "Return: title_ta (a short Tamil title) and title_en (a short English title) - together",
        f"under {TITLE_MAX - 3} characters; line_ta and line_en (one sentence each about the",
        "quote's message); hashtags (3 to 5, each starting with #, no spaces). Do not repeat",
        "the quote, translation or meaning; do not mention any channel name. JSON only.",
        "The title must NOT contain the quote's words: describe its message instead.",
    ])  # fmt: skip


def title_of(answer: dict) -> str:
    return f"{answer['title_ta'].strip()} | {answer['title_en'].strip()}"


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", quote_key(text).lower())


def _grams(words: list[str], n: int) -> set[str]:
    n = min(n, len(words))
    return {" ".join(words[i : i + n]) for i in range(len(words) - n + 1)} if n else set()


def repeats_locked_text(answer: dict, plan: Plan) -> list[str]:
    """Hard rule 2: no model retypes the quote, author_ta, translation or meaning, not even in
    part. Gemini text that holds a run of their words (Tamil: 2 words in a row, English: 4) or a
    near copy is rejected; the code inserts the real texts itself."""
    out = []
    locked = {"quote": (plan.quote, 2), "author_ta": (plan.author_ta, 1),
              "meaning": (plan.meaning, 2), "translation": (plan.translation, 4)}  # fmt: skip
    for field in ("title_ta", "title_en", "line_ta", "line_en"):
        got = str(answer.get(field, ""))
        gw = " " + " ".join(_words(got)) + " "
        for name, (text, n) in locked.items():
            words = _words(text)
            if not words or not gw.strip():
                continue
            hit = any(f" {g} " in gw for g in _grams(words, n))
            if hit or similarity(text, got) >= NEAR_COPY:
                out.append(f"upload text: {field} repeats the {name} (only code may copy it)")
    return out


def check_upload(answer: dict, plan: Plan | None = None) -> list[str]:
    problems = repeats_locked_text(answer, plan) if plan else []
    if any(not str(answer.get(k, "")).strip() for k in ("title_ta", "title_en")):
        problems.append("upload text: empty title")
    elif len(title_of(answer)) > TITLE_MAX:
        problems.append(f"upload text: title longer than {TITLE_MAX} characters")
    tags = answer.get("hashtags") or []
    if not isinstance(tags, list) or not all(isinstance(t, str) and HASHTAG.fullmatch(t.strip())
                                             for t in tags):  # fmt: skip
        problems.append("upload text: hashtags must look like #word")
    if "tamily" in json.dumps(answer, ensure_ascii=False).lower():
        problems.append("upload text: mentions the channel name")
    return problems


def _hashtags(settings: AgentSettings, extra: list[str]) -> str:
    seen, out = set(), []
    for t in [*settings.template_hashtags, *extra]:
        t = t.strip()
        if t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return " ".join(out)


def compose(plan: Plan, title: str, lines: list[str], hashtags: str) -> str:
    """The file. The four locked texts are inserted here exactly as approved."""
    parts = ["TITLE", title, "", "DESCRIPTION", plan.quote, "— " + plan.author_ta, "",
             plan.translation, "", plan.meaning, ""]  # fmt: skip
    parts += [*[ln for ln in lines if ln], f"Source: {plan.source}" if plan.source else ""]
    parts += ["", "HASHTAGS", hashtags, ""]
    return "\n".join(parts)


def fallback_title(plan: Plan, author_en: str) -> str:
    title = f"{plan.author_ta} | {author_en} — Tamil wisdom" if author_en else \
        f"{plan.author_ta} — Tamil wisdom"  # fmt: skip
    return title if len(title) <= TITLE_MAX else plan.author_ta[:TITLE_MAX]


def upload_text(plan: Plan, author_en: str, llm: LLM, settings: AgentSettings,
                simulate: str | None = None) -> tuple[str, bool, list[str]]:  # fmt: skip
    """Returns (upload.txt text, used_fallback, problems)."""
    if simulate == "llm_down":
        answer, problems = None, ["simulated Gemini outage"]
    elif simulate == "llm_429":  # a KNOWN error (errors.yaml "429"): Phase 6 cause + fix test
        answer, problems = None, ["Gemini HTTP 429 RESOURCE_EXHAUSTED (simulated)"]
    else:
        answer, problems = ask(llm, upload_prompt(plan, author_en), UPLOAD_SCHEMA, "upload_text",
                               settings.llm_attempts,
                               lambda a: check_upload(a, plan))  # fmt: skip
    if answer is None:
        return compose(plan, fallback_title(plan, author_en), [],
                       _hashtags(settings, [])), True, problems  # fmt: skip
    lines = [answer["line_ta"].strip(), answer["line_en"].strip()]
    text = compose(plan, title_of(answer), lines, _hashtags(settings, answer["hashtags"]))
    return text, False, problems


# ---------------------------------------------------------------- publish


def history_rows(plan: Plan, track: dict, retired: list[dict], flagged: bool) -> list[dict]:
    rows = [{"date": plan.date, "quote": plan.quote, "background": plan.colour_hex.upper(),
             "music": track["prompt"], "music_seed": int(track["seed"]),
             "music_track": track["id"], "layout": plan.layout, "mood": plan.mood,
             "status": "published", "flagged": bool(flagged)}]  # fmt: skip
    for t in retired:
        rows.append({"date": plan.date, "quote": plan.quote,
                     "background": str(t.get("colour_hex") or "").upper(),
                     "music": t["prompt"], "music_seed": int(t["seed"]), "music_track": t["id"],
                     "layout": "", "status": "discarded"})  # fmt: skip
    return rows


def append_history(rows: list[dict], config_dir: Path = DEFAULT_CONFIG) -> list[dict]:
    """Add rows to history.json. A re-made Short of the same date replaces its old published
    row (its track, if different, stays recorded as discarded); a track is listed once."""
    p = config_dir / "history.json"
    history = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else []
    new = rows[0]
    kept = []
    for h in history:
        if h.get("date") == new["date"] and h.get("status", "published") == "published":
            if h.get("music_track") and h.get("music_track") != new["music_track"]:
                kept.append({**h, "status": "discarded"})
            continue
        kept.append(h)
    listed = {h.get("music_track") for h in kept if h.get("music_track")}
    for r in rows:
        if r["status"] == "discarded" and r["music_track"] in listed | {new["music_track"]}:
            continue
        kept.append(r)
        listed.add(r["music_track"])
    p.write_text(json.dumps(kept, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return kept


CHECK_NOTE = "CHECK-BEFORE-UPLOAD.txt"  # owner 2026-12-19: marks a flagged Short in its folder


def check_note(faults: list[dict]) -> str:
    lines = ["This Short still failed the automatic check after 2 retries.",
             "Watch it before uploading. What the check found:", ""]  # fmt: skip
    lines += [f"- {f.get('check')}: {f.get('detail')}" for f in faults] or ["- (no details)"]
    return "\n".join(lines) + "\n"


def publish(store: Storage, plan: Plan, video: Path, upload: str, workdir: Path,
            output_dir: Path | None = None, flagged_faults: list[dict] | None = None) -> list[str]:
    """`flagged_faults` (a flagged Short) adds CHECK-BEFORE-UPLOAD.txt next to it; a later
    Short of that day that passed removes the note."""
    folder = entry_prefix(plan.date)  # also checks the date: no path tricks in the output folder
    txt = Path(workdir) / "upload.txt"
    txt.write_bytes(upload.encode("utf-8"))  # exact bytes: no Windows newline translation
    put_file(store, f"{folder}/short.mp4", Path(video))
    put_file(store, f"{folder}/upload.txt", txt)
    files = [f"{folder}/short.mp4", f"{folder}/upload.txt"]
    if output_dir:
        out = Path(output_dir) / plan.date
        out.mkdir(parents=True, exist_ok=True)
        for src in (Path(video), txt):
            tmp = out / f".{src.name}.part"  # a half-copied file never looks finished
            shutil.copyfile(src, tmp)
            try:
                tmp.replace(out / src.name)
            except OSError as e:  # Windows keeps a file that is open in a player locked
                tmp.unlink(missing_ok=True)
                raise OSError(f"{out / src.name}: {src.name} is open in another program and "
                              f"cannot be replaced ({e.strerror})") from e  # fmt: skip
            files.append(str(out / src.name))
        note = out / CHECK_NOTE
        if flagged_faults is not None:
            note.write_bytes(check_note(flagged_faults).encode("utf-8"))
            files.append(str(note))
        elif note.exists():
            note.unlink()
    return files
