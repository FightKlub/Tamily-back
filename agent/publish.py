"""Upload text + Publish (brief §6.1).

upload.txt: Gemini writes ONLY the title halves, one Tamil + one English line and extra
hashtags. CODE inserts the quote, author_ta, translation and meaning byte-for-byte (hard rule 2).
A part Gemini gets wrong twice is replaced (owner 2026-12-19); no answer at all -> the fixed
template (owner 2026-12-14). Both show as status "fallback".
Publish: short.mp4 + upload.txt to the store's entries/<date>/ and to the owner's output folder
(<output_dir>/<date>/, owner 2026-12-18), and history.json rows.
"""

from __future__ import annotations

import re
import shutil
import unicodedata
from pathlib import Path

from agent.llm import LLM, LLMError
from agent.state import AgentSettings, Plan
from tools import history_file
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
    named = plan.author_ta is not None
    return "\n".join(line for line in [
        "Write YouTube Shorts upload text for a 15-second video that shows this "
        + ("classic Tamil" if named else "Tamil"),
        ("quote" if named else "thought") + " with its English translation and Tamil meaning.",
        "Be respectful and simple.",
        f"Quote (Tamil): {plan.quote}",
        f"Author: {author_en} ({plan.author_ta})" if named else "",
        f"Source: {plan.source}" if plan.source else "",
        f"English translation: {plan.translation}",
        f"Tamil meaning: {plan.meaning}",
        "Return: title_ta (a short Tamil title) and title_en (a short English title) - together",
        f"under {TITLE_MAX - 3} characters; line_ta and line_en (one sentence each about the",
        "idea); hashtags (3 to 5, each starting with #, no spaces). JSON only.",
        "The quote, author, translation and meaning are ALREADY printed next to your text, so:",
        "- Never write the author's name, in Tamil or English, in any field; not who said it."
        if named else "- It has no named author: never name a person, and never call it old, "
        "classic or a quote by anyone.",
        "- Never reuse two words in a row from the quote or the Tamil meaning, and no phrase from",
        "  the translation. Say the idea in different, everyday words.",
        "- Do not mention any channel name.",
        "Good title_ta: two to four new words naming the feeling or idea. Check each field against",
        "these rules before you answer.",
    ] if line)  # fmt: skip


def title_of(answer: dict) -> str:
    return f"{answer['title_ta'].strip()} | {answer['title_en'].strip()}"


def _words(text: str) -> list[str]:
    # \w leaves out the Tamil vowel signs and pulli, so it would cut words into single letters
    seen = "".join(c for c in quote_key(text) if unicodedata.category(c) != "Cf")  # invisible
    return re.findall(r"[\w\u0b80-\u0bff]+", seen.lower())


def _grams(words: list[str], n: int) -> set[str]:
    n = min(n, len(words))
    return {" ".join(words[i : i + n]) for i in range(len(words) - n + 1)} if n else set()


def _glued(words: list[str], n: int) -> set[str]:
    """The same runs written as one word, like in a hashtag (very short ones prove nothing)."""
    return {g for g in (s.replace(" ", "") for s in _grams(words, n)) if len(g) >= 6}


def _name_stems(words: list[str]) -> list[str]:
    """Tamil endings replace the last vowel sign or pulli of a name: compare without it."""
    stems = [re.sub(r"[\u0bbe-\u0bcd\u0bd7]+$", "", w) for w in words]
    return [s for s in stems if len(s) >= 3]


def repeats_locked_text(answer: dict, plan: Plan) -> list[str]:
    """Hard rule 2: no model retypes the quote, author_ta, translation or meaning, not even in
    part. Gemini text that holds a run of their words (Tamil: 2 words in a row, English: 4) or a
    near copy is rejected; the code inserts the real texts itself."""
    out = []
    locked = {"quote": (plan.quote, 2), "author_ta": (plan.author_ta or "", 1),
              "meaning": (plan.meaning, 2), "translation": (plan.translation, 4)}  # fmt: skip
    tags = answer.get("hashtags")
    tags = " ".join(map(str, tags)) if isinstance(tags, list) else ""
    for field in ("title_ta", "title_en", "line_ta", "line_en", "hashtags"):
        got = tags.replace("#", " ").replace("_", " ") if field == "hashtags" else \
            str(answer.get(field, ""))  # fmt: skip
        tokens = _words(got)
        gw = " " + " ".join(tokens) + " "
        for name, (text, n) in locked.items():
            words = _words(text)
            if not words or not gw.strip():
                continue
            hit = any(f" {g} " in gw for g in _grams(words, n)) \
                or any(g in t for g in _glued(words, n) for t in tokens)  # fmt: skip
            if name == "author_ta":
                hit = hit or any(t.startswith(s) for s in _name_stems(words) for t in tokens)
            if hit or similarity(text, got) >= NEAR_COPY:
                out.append(f"upload text: {field} repeats the {name} (only code may copy it)")
    return out


PARTS = ("title", "line_ta", "line_en", "hashtags")


def part_problems(answer: dict, plan: Plan | None = None) -> dict[str, list[str]]:
    """The problems of each part (title = title_ta + title_en together); empty list = usable."""
    out: dict[str, list[str]] = {k: [] for k in PARTS}
    for p in repeats_locked_text(answer, plan) if plan else []:
        field = p.removeprefix("upload text: ").split(" ")[0]
        out["title" if field.startswith("title") else field].append(p)
    texts = {k: str(answer.get(k) or "").strip() for k in ("title_ta", "title_en", "line_ta",
                                                           "line_en")}  # fmt: skip
    if not texts["title_ta"] or not texts["title_en"]:
        out["title"].append("upload text: empty title")
    elif len(title_of(answer)) > TITLE_MAX:
        out["title"].append(f"upload text: title longer than {TITLE_MAX} characters")
    tags = answer.get("hashtags") or []
    if not isinstance(tags, list) or not all(isinstance(t, str) and HASHTAG.fullmatch(t.strip())
                                             for t in tags):  # fmt: skip
        out["hashtags"].append("upload text: hashtags must look like #word")
    elif "tamily" in " ".join(tags).lower():
        out["hashtags"].append("upload text: hashtags mention the channel name")
    for field, text in texts.items():
        part = "title" if field.startswith("title") else field
        if "tamily" in text.lower():
            out[part].append(f"upload text: {field} mentions the channel name")
        if len(text.splitlines()) > 1:
            out[part].append(f"upload text: {field} has a line break")
    return out


def check_upload(answer: dict, plan: Plan | None = None) -> list[str]:
    return [p for ps in part_problems(answer, plan).values() for p in ps]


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
    author = [] if plan.author_ta is None else ["— " + plan.author_ta]
    parts = ["TITLE", title, "", "DESCRIPTION", plan.quote, *author, "",
             plan.translation, "", plan.meaning, ""]  # fmt: skip
    parts += [*[ln for ln in lines if ln], f"Source: {plan.source}" if plan.source else ""]
    parts += ["", "HASHTAGS", hashtags, ""]
    return "\n".join(parts)


def fallback_title(plan: Plan, author_en: str) -> str:
    if plan.author_ta is None:
        return "A thought in Tamil"
    title = f"{plan.author_ta} | {author_en} — Tamil wisdom" if author_en else \
        f"{plan.author_ta} — Tamil wisdom"  # fmt: skip
    return title if len(title) <= TITLE_MAX else plan.author_ta[:TITLE_MAX]


def upload_text(plan: Plan, author_en: str, llm: LLM, settings: AgentSettings,
                simulate: str | None = None) -> tuple[str, bool, list[str]]:  # fmt: skip
    """Returns (upload.txt text, used_fallback, problems). Each part that passes the checks is
    kept, from whichever try (owner 2026-12-19); a part that never passes is replaced: the title
    by the template title, a line or the extra hashtags by nothing."""
    good: dict[str, object] = {}
    problems: list[str] = []
    if simulate == "llm_down":
        problems = ["simulated Gemini outage"]
    elif simulate == "llm_429":  # a KNOWN error (errors.yaml "429"): Phase 6 cause + fix test
        problems = ["Gemini HTTP 429 RESOURCE_EXHAUSTED (simulated)"]
    else:
        for _ in range(settings.llm_attempts):
            try:
                answer = llm.json(upload_prompt(plan, author_en), UPLOAD_SCHEMA, "upload_text")
            except LLMError as e:
                problems.append(e.detail)
                continue
            for part, bad in part_problems(answer, plan).items():
                problems += bad
                if part not in good and not bad:
                    good[part] = title_of(answer) if part == "title" else \
                        answer.get(part) or ("" if part != "hashtags" else [])  # fmt: skip
            if len(good) == len(PARTS):
                break
    missing = [p for p in PARTS if p not in good]
    if good and missing:
        why = {
            "title": "title from the template",
            "line_ta": "no Tamil line",
            "line_en": "no English line",
            "hashtags": "only the standard hashtags",
        }
        problems.insert(0, "Gemini's text used in part: " + ", ".join(why[p] for p in missing))
    lines = [str(good.get(k, "")).strip() for k in ("line_ta", "line_en")]
    text = compose(plan, str(good.get("title") or fallback_title(plan, author_en)), lines,
                   _hashtags(settings, good.get("hashtags", [])))  # fmt: skip
    return text, bool(missing), problems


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
    return history_file.update(config_dir, lambda history: _merged(history, rows))


def _merged(history: list[dict], rows: list[dict]) -> list[dict]:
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
    return kept


CHECK_NOTE = "CHECK-BEFORE-UPLOAD.txt"  # owner 2026-12-19: marks a flagged Short in its folder


def check_note(faults: list[dict]) -> str:
    lines = ["This Short still failed the automatic check after 2 retries.",
             "Watch it before uploading. What the check found:", ""]  # fmt: skip
    lines += [f"- {f.get('check')}: {f.get('detail')}" for f in faults] or ["- (no details)"]
    return "\n".join(lines) + "\n"


def publish(
    store: Storage,
    plan: Plan,
    video: Path,
    upload: str,
    workdir: Path,
    output_dir: Path | None = None,
    flagged_faults: list[dict] | None = None,
) -> list[str]:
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
