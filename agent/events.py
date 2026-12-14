"""Status events (brief §9): one wrapper around every node emits start / end / failure, so no
node repeats that code. Phase 4 writes them to a JSON-lines file; Phase 6 swaps the sink for
the Supabase status table (same event shape)."""

from __future__ import annotations

import contextlib
import functools
import json
import traceback
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from tools.validate_config import DEFAULT_CONFIG, load_yaml_text

STATUS = ("done", "running", "fallback", "failed", "stalled", "waiting")
STATUS_KEY = "_status"  # a node may return {"_status": "fallback"} to mark a fallback


class Sink(Protocol):
    def emit(self, event: dict) -> None: ...


class ListSink:
    def __init__(self):
        self.events: list[dict] = []

    def emit(self, event: dict) -> None:
        self.events.append(event)


class JsonlSink:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def emit(self, event: dict) -> None:
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")


def load_errors(config_dir: Path = DEFAULT_CONFIG) -> list[dict]:
    return load_yaml_text((config_dir / "errors.yaml").read_text(encoding="utf-8")) or []


def explain(text: str, errors: list[dict]) -> dict:
    """errors.yaml: first `match` (case-insensitive substring) wins; unknown -> no cause."""
    low = text.lower()
    for e in errors:
        if e["match"].lower() in low:
            return {"cause": e["cause"], "fix": e["fix"]}
    return {}


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Reporter:
    """Builds events for one run and sends them to the sink."""

    def __init__(self, sink: Sink, run: str, errors: list[dict] | None = None):
        self.sink, self.run, self.errors = sink, run, errors or []

    def emit(self, group: str, stage: str, status: str, **extra: Any) -> None:
        assert status in STATUS, status
        self.sink.emit({"run": self.run, "group": group, "stage": stage, "status": status,
                        "at": _now(), **extra})  # fmt: skip

    def relay(self, ev: dict) -> None:
        """A Kaggle notebook step event (kaggle/run_job.py parse_events) -> group 'assets'."""
        from kaggle.run_job import relay_stage

        extra = {}
        if ev.get("error"):
            extra = {"error": ev["error"], "log_tail": ev["error"],
                     **explain(ev["error"], self.errors)}  # fmt: skip
        if isinstance(ev.get("t"), int | float):  # the notebook's own clock: true step times
            at = datetime.fromtimestamp(ev["t"], UTC).isoformat(timespec="seconds")
            extra["started" if ev["status"] == "running" else "ended"] = at
        self.emit("assets", relay_stage(ev), ev["status"], **extra)

    @contextlib.contextmanager
    def step(self, group: str, stage: str) -> Iterator[dict]:
        """`with reporter.step("assets", "push") as out:` - running, then done / failed; set
        out["status"] / out["note"] inside to report e.g. waiting or fallback."""
        started, out = _now(), {}
        self.emit(group, stage, "running", started=started)
        try:
            yield out
        except Exception as e:
            detail = getattr(e, "detail", None) or getattr(e, "report", None) or str(e)
            tail = "\n".join(traceback.format_exc().strip().splitlines()[-40:])
            self.emit(group, stage, "failed", started=started, ended=_now(), error=detail,
                      log_tail=tail, **explain(f"{detail}\n{tail}", self.errors))  # fmt: skip
            raise
        extra = {"note": out["note"]} if out.get("note") else {}
        status = out.get("status", "done")
        if status in ("failed", "fallback") and extra:
            extra.update(explain(extra["note"], self.errors))
        self.emit(group, stage, status, started=started,
                  ended=None if status == "waiting" else _now(), **extra)  # fmt: skip

    def wrap(self, group: str, stage: str, fn: Callable[[dict], dict]) -> Callable[[dict], dict]:
        @functools.wraps(fn)
        def node(state: dict) -> dict:
            started = _now()
            self.emit(group, stage, "running", started=started)
            try:
                out = fn(state) or {}
            except Exception as e:
                detail = getattr(e, "detail", None) or str(e)
                tail = "\n".join(traceback.format_exc().strip().splitlines()[-40:])
                self.emit(group, stage, "failed", started=started, ended=_now(), error=detail,
                          log_tail=tail, **explain(f"{detail}\n{tail}", self.errors))  # fmt: skip
                raise
            out = dict(out)
            status = out.pop(STATUS_KEY, "done")
            extra = {"note": out.pop("_note")} if "_note" in out else {}
            if status in ("failed", "fallback") and extra:
                extra.update(explain(extra["note"], self.errors))  # known cause + fix
            self.emit(group, stage, status, started=started, ended=_now(), **extra)
            return out

        return node
