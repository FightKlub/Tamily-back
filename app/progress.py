"""Progress for the app (brief §9; Phase 6 slice 5), read from runs/<run>/.

Run state: done / stopped / failed (from result.json), running, or **stalled** — no event and no
heartbeat for 3 minutes, or the agent process is gone without writing its result (closed,
killed, laptop slept). Each stage: its last attempt's status, duration, error, the likely cause
+ fix (errors.yaml, put into the event by the agent) and the log tail for unknown errors.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from agent.events import explain, load_errors

STALLED_AFTER_S = 180  # brief §9: no heartbeat for 3 min -> stalled
END = {"done", "failed", "fallback", "stalled"}
STALL_CAUSE = "The run stopped without finishing: the app or WSL was closed, the laptop slept, " \
    "or the process was killed."  # fmt: skip
STALL_FIX = "Press Retry stage: it starts again from this stage, reusing what was already made."


def _t(stamp: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(stamp) if stamp else None
    except ValueError:
        return None


def _secs(a: datetime | None, b: datetime | None) -> float | None:
    return round((b - a).total_seconds(), 1) if a and b else None


def read_events(path: Path) -> list[dict]:
    out = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue  # a half-written last line while the agent writes
    return out


def stages_of(events: list[dict], now: datetime) -> list[dict]:
    """One row per stage (its latest attempt), in the order the stages first appeared."""
    rows: dict[str, dict] = {}
    for ev in events:
        name = ev.get("stage")
        if not name:
            continue
        row = rows.get(name)
        if ev.get("status") == "running" or row is None:
            attempt = (row["attempt"] + 1) if (row and ev.get("status") == "running") else 1
            row = {"group": ev.get("group"), "stage": name, "attempt": attempt,
                   "status": ev.get("status"), "started": ev.get("started") or ev.get("at"),
                   "ended": None, "error": None, "note": None, "cause": None, "fix": None,
                   "log_tail": None}  # fmt: skip
            rows[name] = row
        if ev.get("status") != "running":
            row["status"] = ev.get("status")
            row["ended"] = ev.get("ended") or (ev.get("at") if ev.get("status") in END else None)
            for k in ("error", "note", "cause", "fix", "log_tail"):
                if ev.get(k):
                    row[k] = ev[k]
    for row in rows.values():
        end = _t(row["ended"]) or (now if row["status"] == "running" else None)
        row["duration_s"] = _secs(_t(row["started"]), end)
    return list(rows.values())


def last_sign_of_life(work: Path, events: list[dict]) -> datetime | None:
    times = [_t(e.get("at")) for e in events[-5:]]
    hb = work / "heartbeat"
    if hb.is_file():
        times.append(datetime.fromtimestamp(hb.stat().st_mtime, UTC))
    times = [t for t in times if t]
    return max(times) if times else None


def read_run(work: Path, alive: Callable[[int, str], bool],
             now: datetime | None = None) -> dict | None:  # fmt: skip
    info = _json(work / "run.json")
    if info is None:
        return None
    now = now or datetime.now(UTC)
    events = read_events(work / "events.jsonl")
    stages = stages_of(events, now)
    result = _json(work / "result.json")
    started = _t(info.get("started"))
    if result is not None:
        state, ended = result.get("state", "done"), _t(result.get("ended"))
    else:
        ended = None
        life = last_sign_of_life(work, events) or started
        gone = "exit_code" in info or not alive(int(info.get("pid", 0)), work.name)
        quiet = life is not None and (now - life).total_seconds() > STALLED_AFTER_S
        state = "stalled" if (gone or quiet) else "running"
        if state == "stalled":
            now = life or now  # its clock stopped at the last sign of life
            stages = stages_of(events, now)
            for row in stages:
                if row["status"] in ("running", "waiting"):
                    row.update(status="stalled", cause=STALL_CAUSE, fix=STALL_FIX)
            if not any(r["status"] == "stalled" for r in stages):
                stages.append({"group": "plan", "stage": "load_job", "attempt": 1,
                               "status": "stalled", "started": info.get("started"),
                               "ended": None, "duration_s": None, "error": None, "note": None,
                               "cause": STALL_CAUSE, "fix": STALL_FIX,
                               "log_tail": _tail(work / "agent.log")})  # fmt: skip
    if state == "failed" and not any(r["status"] == "failed" for r in stages):
        # failed before the first stage (e.g. no Gemini key)
        why = explain((result or {}).get("error") or "", load_errors())
        stages.append({"group": "plan", "stage": "load_job", "attempt": 1, "status": "failed",
                       "started": info.get("started"), "ended": None, "duration_s": None,
                       "error": (result or {}).get("error"), "note": None,
                       "cause": why.get("cause"), "fix": why.get("fix"),
                       "log_tail": _tail(work / "agent.log")})  # fmt: skip
    return {
        "run": info.get("run", work.name),
        "date": info.get("date"),
        "mode": info.get("mode"),
        "state": state,
        "flagged": bool((result or {}).get("flagged")),
        "stopped": (result or {}).get("stopped"),
        "retry_from": info.get("retry_from"),
        "started": info.get("started"),
        "ended": ended.isoformat() if ended else None,
        "duration_s": _secs(started, ended or now),
        "stages": stages,
        "published": (result or {}).get("published") or [],
    }


def list_runs(runs_dir: Path, alive: Callable[[int, str], bool], limit: int = 20) -> list[dict]:
    if not runs_dir.is_dir():
        return []
    dirs = sorted((d for d in runs_dir.iterdir() if (d / "run.json").is_file()),
                  key=lambda d: d.stat().st_mtime, reverse=True)[:limit]  # fmt: skip
    out = []
    for d in dirs:
        r = read_run(d, alive)
        if r:
            r.pop("stages")
            out.append(r)
    return sorted(out, key=lambda r: r["started"] or "", reverse=True)


def _json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _tail(path: Path, n: int = 40) -> str | None:
    if not path.is_file():
        return None
    return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]) or None
