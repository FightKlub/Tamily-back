"""Status store (Phase 6, brief §9): runs + stage events in Supabase, for the website.

Writes go through the database functions of migration `status_events` (callable with the secret
key only); the database clock stamps heartbeats. Owner decisions 2026-12-14: 'stalled' is computed
when read (view `stage_status`: no heartbeat for 3 min); refills are runs of kind 'refill';
rows are kept 30 days.

A Supabase problem never stops a Short: the sink notes it once, keeps going, and tries again on
the next event (events.jsonl always has everything).
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from tools.storage import DEFAULT_URL, StorageError, load_key

Opener = Callable[[urllib.request.Request, float], Any]
HEARTBEAT_S = 30
TAIL_LINES = 40
BACKOFF_S = 60  # after a failed write, skip status writes this long
KEEP_DAYS = 30  # owner 2026-12-14
TIMEOUT_S = 20  # a status write must never hold up the Short for long


class StatusError(Exception):
    """A status write failed. The message never contains the key."""


def _default_opener(req: urllib.request.Request, timeout: float):
    return urllib.request.urlopen(req, timeout=timeout)  # noqa: S310 (https only, see __init__)


def actions_url(env: dict | None = None) -> str | None:
    """Link to the GitHub Actions run, when running there."""
    env = os.environ if env is None else env
    if env.get("GITHUB_RUN_ID") and env.get("GITHUB_REPOSITORY"):
        server = env.get("GITHUB_SERVER_URL", "https://github.com")
        return f"{server}/{env['GITHUB_REPOSITORY']}/actions/runs/{env['GITHUB_RUN_ID']}"
    return None


class StatusDB:
    def __init__(self, key: str, url: str = DEFAULT_URL, opener: Opener = _default_opener,
                 timeout: float = TIMEOUT_S):  # fmt: skip
        if not url.startswith("https://"):
            raise StatusError("Supabase URL must start with https://")
        self._key = key
        self.base = url.rstrip("/") + "/rest/v1/rpc/"
        self._open = opener
        self.timeout = timeout

    def __repr__(self) -> str:  # never show the key
        return f"StatusDB(base={self.base!r})"

    def rpc(self, name: str, args: dict) -> Any:
        body = json.dumps(args, ensure_ascii=False).encode("utf-8")
        headers = {"apikey": self._key, "Content-Type": "application/json"}
        req = urllib.request.Request(self.base + name, data=body, method="POST", headers=headers)
        try:
            with self._open(req, self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            raise StatusError(f"status {name}: HTTP {e.code} {detail}") from None
        except ValueError:  # a bad header value: its message would contain the key
            raise StatusError(f"status {name}: request could not be built") from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            reason = getattr(e, "reason", e)
            raise StatusError(
                f"status {name}: cannot reach Supabase ({reason}); a project idle for 7 days is "
                "paused: restore it in the dashboard"
            ) from None
        except Exception as e:  # noqa: BLE001  (e.g. IncompleteRead): never fail the Short
            raise StatusError(f"status {name}: {type(e).__name__}") from None
        try:
            return json.loads(raw) if raw.strip() else None
        except ValueError:  # a proxy / pause page instead of JSON
            raise StatusError(f"status {name}: unexpected reply (not JSON)") from None

    def _int(self, name: str, args: dict) -> int:
        value = self.rpc(name, args)
        if not isinstance(value, int):
            raise StatusError(f"status {name}: unexpected reply {str(value)[:80]!r}")
        return value

    def start_run(self, run_key: str, kind: str, entry_date: str | None = None,
                  mode: str | None = None, config_sha: str | None = None,
                  url: str | None = None) -> int:  # fmt: skip
        return self._int("status_start_run", {
            "p_run_key": run_key, "p_kind": kind, "p_entry_date": entry_date, "p_mode": mode,
            "p_config_sha": config_sha, "p_actions_url": url})  # fmt: skip

    def event(self, run_id: int, ev: dict, log_url: str | None = None) -> int:
        tail = ev.get("log_tail")
        if tail:
            tail = "\n".join(str(tail).splitlines()[-TAIL_LINES:])
        return self._int("status_event", {
            "p_run_id": run_id, "p_group": ev["group"], "p_stage": ev["stage"],
            "p_status": ev["status"], "p_started": ev.get("started"), "p_ended": ev.get("ended"),
            "p_error": _short(ev.get("error")), "p_log_tail": tail, "p_log_url": log_url,
            "p_note": _short(ev.get("note")), "p_cause": ev.get("cause"),
            "p_fix": ev.get("fix")})  # fmt: skip

    def beat(self, run_id: int) -> None:
        self.rpc("status_beat", {"p_run_id": run_id})

    def finish_run(self, run_id: int, state: str, flagged: bool = False,
                   note: str | None = None) -> None:  # fmt: skip
        self.rpc("status_finish_run", {"p_run_id": run_id, "p_state": state,
                                       "p_flagged": flagged, "p_note": _short(note)})  # fmt: skip

    def cleanup(self, days: int = 30) -> int:
        return int(self.rpc("status_cleanup", {"p_days": days}) or 0)


def _short(text: Any, n: int = 2000) -> str | None:
    return None if text is None else str(text)[:n]


def connect_status(env: dict | None = None) -> StatusDB:
    env = os.environ if env is None else env
    return StatusDB(load_key(env), env.get("SUPABASE_URL") or DEFAULT_URL)


class SupabaseSink:
    """Sends every event to the status table. Failures are reported once and never raised;
    after one, writes pause for BACKOFF_S (events.jsonl keeps everything)."""

    def __init__(self, db: StatusDB, run_id: int, log_url: str | None = None,
                 warn: Callable[[str], None] | None = None,
                 clock: Callable[[], float] = time.monotonic):  # fmt: skip
        self.db, self.run_id, self.log_url = db, run_id, log_url
        self.warn = warn or (lambda m: print(m, file=sys.stderr))
        self.failed = False
        self.clock = clock
        self._quiet_until = 0.0

    def emit(self, event: dict) -> None:
        if self.clock() < self._quiet_until:
            return  # store failed recently: skip instead of waiting on every event
        try:
            self.db.event(self.run_id, event, self.log_url)
            if self.failed:
                self.warn("status store reachable again")
            self.failed = False
        except StatusError as e:
            if not self.failed:
                self.warn(f"status store write failed (the run goes on): {e}")
            self.failed = True
            self._quiet_until = self.clock() + BACKOFF_S


class TeeSink:
    def __init__(self, *sinks):
        self.sinks = sinks

    def emit(self, event: dict) -> None:
        for s in self.sinks:
            s.emit(event)


class Heartbeat:
    """Beats every HEARTBEAT_S seconds in a daemon thread until stopped (or the process dies,
    which is exactly what makes the website show 'stalled')."""

    def __init__(self, db: StatusDB, run_id: int, every: float = HEARTBEAT_S,
                 warn: Callable[[str], None] | None = None):  # fmt: skip
        self.db, self.run_id, self.every = db, run_id, every
        self.warn = warn or (lambda m: print(m, file=sys.stderr))
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="tamily-heartbeat", daemon=True)
        self.beats = 0

    def _loop(self) -> None:
        while not self._stop.wait(self.every):
            try:
                self.db.beat(self.run_id)
                self.beats += 1
            except StatusError as e:
                self.warn(f"heartbeat failed (the run goes on): {e}")

    def __enter__(self) -> Heartbeat:
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=5)


# ---------------------------------------------------------------- run open / close


def open_status(mode: str, run_key: str, kind: str, date: str | None = None,
                run_mode: str | None = None):  # fmt: skip
    """(StatusDB, run id) or (None, None). `auto` quietly falls back to events.jsonl only."""
    if mode == "file":
        return None, None
    try:
        db = connect_status()
        return db, db.start_run(run_key, kind, date, run_mode, os.environ.get("GITHUB_SHA"),
                                actions_url())  # fmt: skip
    except (StatusError, StorageError) as e:
        if mode == "db":
            raise
        print(f"status store not used ({e}); events go to events.jsonl only", file=sys.stderr)
        return None, None


def close_status(db, run_id, state: str, flagged: bool = False, note: str | None = None) -> None:
    if not db:
        return
    try:
        db.finish_run(run_id, state, flagged, note)
    except StatusError as e:
        print(f"status store: could not close the run ({e})", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    """python -m agent.status_db cleanup [--days 30]  (nightly, with the Storage cleanup)"""
    import argparse

    ap = argparse.ArgumentParser(prog="python -m agent.status_db")
    sub = ap.add_subparsers(dest="cmd", required=True)
    cl = sub.add_parser("cleanup", help="delete runs + events older than N days")
    cl.add_argument("--days", type=int, default=KEEP_DAYS)
    a = ap.parse_args(argv)
    try:
        n = connect_status().cleanup(a.days)
    except (StatusError, StorageError) as e:
        print(f"status cleanup failed: {e}", file=sys.stderr)
        return 1
    print(f"status cleanup: {n} run(s) older than {a.days} days deleted")
    return 0


if __name__ == "__main__":
    sys.exit(main())
