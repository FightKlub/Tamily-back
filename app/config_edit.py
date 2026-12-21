"""Load and save the owner's config from the app (brief §5 step 2, Phase 6 slice 2).

Hard rule 2: the owner's Tamil is copied byte-for-byte. Files are edited in place with
ruamel.yaml (comments and untouched entries stay as they are), re-read with the pipeline's own
reader afterwards to prove nothing else changed, and the whole config is validated on a copy
BEFORE the real file is written. Every save is one git commit of that one file, then a push.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import re
import shutil
import tempfile
from pathlib import Path

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.scalarstring import DoubleQuotedScalarString

from app import git
from app.server import ApiError
from tools.validate_config import NO_AUTHOR, load_yaml_text, quote_key, validate

TRIAL_DATE = "2099-01-01"
TEXT_FIELDS = ("quote", "author_id", "source", "background", "music", "layout", "meaning",
               "translation_en")  # fmt: skip
LOCKED = ("quote", "author_id", "meaning", "translation_en")
MAX_LEN = 2000
MONTH = re.compile(r"\d{4}-\d{2}$")
HEX = re.compile(r"#[0-9a-fA-F]{6}$")


def version(path: Path) -> str | None:
    """The file's version the app saw: a save from an older copy is refused."""
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16] if path.is_file() else None


def _read(path: Path, default):
    return load_yaml_text(path.read_text(encoding="utf-8")) if path.is_file() else default


def _yaml() -> YAML:
    y = YAML(typ="rt")
    y.preserve_quotes = True
    y.allow_unicode = True
    y.width = 1 << 20  # never fold a long line
    y.indent(mapping=2, sequence=2, offset=0)
    y.representer.add_representer(type(None), _null)  # keep `null` as the owner's files write it
    return y


def _null(representer, _data):
    return representer.represent_scalar("tag:yaml.org,2002:null", "null")


def _dump(y: YAML, data) -> str:
    buf = io.StringIO()
    y.dump(data, buf)
    return buf.getvalue()


def is_date(d: object) -> bool:
    if not isinstance(d, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
        return False
    try:
        return dt.date.fromisoformat(d).isoformat() == d
    except ValueError:
        return False


# ---------------------------------------------------------------- load


def content_file(config_dir: Path, month: str) -> Path:
    if not MONTH.fullmatch(month or ""):
        raise ApiError("the month must look like 2026-12")
    return config_dir / "content" / f"{month}.yaml"


def all_entries(config_dir: Path) -> list[dict]:
    out = []
    for p in sorted((config_dir / "content").glob("*.yaml")):
        out += _read(p, []) or []
    return out


def month_data(config_dir: Path, month: str) -> dict:
    p = content_file(config_dir, month)
    styles_p = config_dir / "styles.yaml"
    history = json.loads((config_dir / "history.json").read_text("utf-8")) \
        if (config_dir / "history.json").is_file() else []  # fmt: skip
    return {
        "entries": _read(p, []) or [],
        "contentSha": version(p),
        "authors": [
            {"id": a["id"], "name_en": a.get("name_en", ""), "name_ta": a.get("name_ta") or ""}
            for a in _read(config_dir / "authors.yaml", [])
        ],  # fmt: skip
        "authorsSha": version(config_dir / "authors.yaml"),
        "styles": _read(styles_p, {}),
        "stylesText": styles_p.read_text("utf-8"),
        "stylesSha": version(styles_p),
        "history": [
            {"date": h.get("date"), "quote": h.get("quote"), "status": h.get("status", "published")}
            for h in history
        ],  # fmt: skip
    }


# ---------------------------------------------------------------- entries


def read_entry(raw: object) -> dict:
    """The entry exactly as sent (no trimming, no normalising), or an ApiError."""
    if not isinstance(raw, dict):
        raise ApiError("no entry sent")
    if not is_date(raw.get("date")):
        raise ApiError("the date must be a real day, YYYY-MM-DD")
    if raw["date"] == TRIAL_DATE:
        raise ApiError("2099-01-01 is reserved for test runs")
    out = {"date": raw["date"]}
    for f in TEXT_FIELDS:
        v = raw.get(f) if raw.get(f) is not None else ""
        if not isinstance(v, str) or len(v) > MAX_LEN:
            raise ApiError(f"{f}: not a valid text")
        out[f] = v
    out["approved"] = raw.get("approved") is True
    return out


def entry_problems(e: dict, config_dir: Path) -> list[str]:
    """What the owner must fix before this entry can be saved (same rules as the old website)."""
    p = []
    authors = _read(config_dir / "authors.yaml", [])
    styles = _read(config_dir / "styles.yaml", {})
    history = json.loads((config_dir / "history.json").read_text("utf-8")) \
        if (config_dir / "history.json").is_file() else []  # fmt: skip
    if not e["quote"].strip():
        p.append("The quote is empty.")
    author = next((a for a in authors if a["id"] == e["author_id"]), None)
    if author is None and e["author_id"] != NO_AUTHOR:
        p.append('Choose an author from the list, or "No author".')
    if e["layout"] and e["layout"] not in (styles.get("layouts") or {}):
        p.append(f'Layout "{e["layout"]}" does not exist.')
    bg = e["background"].strip().lower()
    names = {str(c["name"]).lower() for c in styles.get("colours", [])}
    if bg and not HEX.fullmatch(bg) and bg not in names:
        p.append("The background must be a colour from the list or an exact #RRGGBB.")
    key = quote_key(e["quote"])
    twin = next((o for o in all_entries(config_dir)
                 if str(o.get("date")) != e["date"] and quote_key(o.get("quote") or "") == key),
                None)  # fmt: skip
    if key and twin:
        p.append(f"This quote is already used on {twin['date']}.")
    made = next((h for h in history if h.get("status", "published") == "published"
                 and h.get("date") != e["date"] and quote_key(h.get("quote") or "") == key),
                None)  # fmt: skip
    if key and made:
        p.append(f"A Short with this quote was already made ({made['date']}).")
    if e["approved"]:
        if not e["translation_en"].strip():
            p.append("Approve needs the English translation.")
        if not e["meaning"].strip():
            p.append("Approve needs the Tamil meaning.")
        if author is not None and not author.get("name_ta"):
            p.append("Approve needs the author's name in Tamil.")
    return p


def _norm(entries: list[dict]) -> list[list]:
    return sorted([[str(x.get("date")), *[x.get(f) or "" for f in TEXT_FIELDS],
                    bool(x.get("approved"))] for x in entries])  # fmt: skip


def put_entry(text: str, entry: dict) -> str:
    """The month file's text with one entry put in; everything else stays as it was."""
    y = _yaml()
    try:
        doc = y.load(text or "[]\n")
    except Exception as e:  # noqa: BLE001
        raise ApiError(f"The saved file is not valid YAML; fix it first ({e}).", 409) from e
    if doc is None:
        doc = CommentedSeq()
    if not isinstance(doc, CommentedSeq):
        raise ApiError("The saved month file is not a list of entries; fix it first.", 409)
    before = load_yaml_text(text) or []
    old = next((x for x in before if str(x.get("date")) == entry["date"]), None)
    if old and old.get("approved") and entry["approved"] and any(
            (old.get(f) or "") != entry[f] for f in LOCKED):  # fmt: skip
        raise ApiError("This entry is approved, so its texts are locked. Unlock it first.", 409)
    node = next((n for n in doc if isinstance(n, CommentedMap)
                 and str(n.get("date")) == entry["date"]), None)  # fmt: skip
    if node is None:
        node = CommentedMap()
        node["date"] = dt.date.fromisoformat(entry["date"])  # unquoted, like the owner's file
        at = next((i for i, x in enumerate(doc) if str(x.get("date")) > entry["date"]), len(doc))
        doc.insert(at, node)
    for f in TEXT_FIELDS:
        if node.get(f, None) is None or str(node.get(f)) != entry[f]:
            node[f] = DoubleQuotedScalarString(entry[f])  # never read back as a number or date
    if node.get("approved") is not entry["approved"]:
        node["approved"] = entry["approved"]
    out = _dump(y, doc)
    want = [x for x in before if str(x.get("date")) != entry["date"]] + [entry]
    if _norm(load_yaml_text(out) or []) != _norm(want):
        raise ApiError("saving would change other text; stopped", 500)
    return out


def put_author_name(text: str, author_id: str, name_ta: str) -> str:
    """authors.yaml with one author's Tamil name (typed by the owner) set exactly."""
    if not isinstance(name_ta, str) or not name_ta.strip() or len(name_ta) > 200:
        raise ApiError("the author's Tamil name is empty or too long")
    y = _yaml()
    doc = y.load(text)
    want = load_yaml_text(text)
    row = next((a for a in want if a["id"] == author_id), None)
    if row is None:
        raise ApiError("author not found")
    node = next(n for n in doc if n.get("id") == author_id)
    node["name_ta"] = DoubleQuotedScalarString(name_ta)
    row["name_ta"] = name_ta
    out = _dump(y, doc)
    if load_yaml_text(out) != want:
        raise ApiError("saving would change other text; stopped", 500)
    return out


# ---------------------------------------------------------------- write + commit


def _check_whole_config(config_dir: Path, rel: str, text: str) -> None:
    """Validate the config as it WOULD be, on a copy; the real file is untouched on failure."""
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "config"
        shutil.copytree(config_dir, copy, ignore=shutil.ignore_patterns("*.tmp"))
        (copy / rel).parent.mkdir(parents=True, exist_ok=True)
        (copy / rel).write_bytes(text.encode("utf-8"))
        problems = validate(copy)
    if problems:
        raise ApiError("Not saved: " + "; ".join(problems[:5]))


def _write_commit(config_dir: Path, rel: str, text: str, message: str, repo: Path,
                  push: bool) -> dict:  # fmt: skip
    _check_whole_config(config_dir, rel, text)
    path = config_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))  # exact bytes, LF, no newline translation
    commit = git.commit_file(repo, path, message)
    pushed, push_note = git.push_pending(repo, commit) if push else (False, None)
    return {"sha": version(path), "commit": commit, "pushed": pushed, "push_note": push_note}


def save_entry(config_dir: Path, raw: object, sha: str | None, repo: Path, push: bool) -> dict:
    entry = read_entry(raw)
    month = entry["date"][:7]
    p = content_file(config_dir, month)
    with git.LOCK:
        if version(p) != sha:
            raise ApiError("Not saved: this month was changed somewhere else meanwhile.", 409)
        problems = entry_problems(entry, config_dir)
        if problems:
            raise ApiError(" ".join(problems))
        text = put_entry(p.read_text("utf-8") if p.is_file() else "", entry)
        out = _write_commit(config_dir, f"content/{month}.yaml", text,
                            f"Content: {entry['date']} saved from the app", repo, push)  # fmt: skip
    out["entries"] = _read(p, [])
    return out


def _author_unlocked(config_dir: Path, author_id: str, name_ta: object) -> None:
    """The Tamil name is locked like the quote (decisions.md 2026-12-11) once an approved entry
    shows it."""
    row = next((a for a in _read(config_dir / "authors.yaml", []) if a["id"] == author_id), {})
    if not row.get("name_ta") or row["name_ta"] == name_ta:
        return
    used = sorted(str(e["date"]) for e in all_entries(config_dir)
                  if e.get("author_id") == author_id and e.get("approved"))  # fmt: skip
    if used:
        raise ApiError("This author's Tamil name is used by approved entries, so it is locked. "
                       f"Unlock them first: {', '.join(used)}.", 409)  # fmt: skip


def save_author(config_dir: Path, author_id: object, name_ta: object, sha: str | None,
                repo: Path, push: bool) -> dict:  # fmt: skip
    if not isinstance(author_id, str):
        raise ApiError("author not found")
    p = config_dir / "authors.yaml"
    with git.LOCK:
        if version(p) != sha:
            raise ApiError("The author list was changed meanwhile. Press Save name again.", 409)
        _author_unlocked(config_dir, author_id, name_ta)
        text = put_author_name(p.read_text("utf-8"), author_id, name_ta)  # type: ignore[arg-type]
        return _write_commit(config_dir, "authors.yaml", text,
                             f"Authors: Tamil name of {author_id} saved from the app", repo,
                             push)  # fmt: skip


def save_styles(config_dir: Path, text: object, sha: str | None, repo: Path, push: bool) -> dict:
    if not isinstance(text, str) or not text.strip() or len(text) > 200_000:
        raise ApiError("styles.yaml is empty or too long")
    try:
        load_yaml_text(text)
    except Exception as e:  # noqa: BLE001
        raise ApiError(f"styles.yaml is not valid YAML: {e}") from e
    p = config_dir / "styles.yaml"
    with git.LOCK:
        if version(p) != sha:
            raise ApiError("styles.yaml was changed since you opened it: reload.", 409)
        return _write_commit(config_dir, "styles.yaml", text, "Styles saved from the app", repo,
                             push)  # fmt: skip
