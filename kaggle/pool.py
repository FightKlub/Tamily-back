"""Mood pool (owner 2026-12-12): music made ahead of time so Create never waits for Kaggle.

Keep `pool_per_mood` ready tracks for every mood in styles.yaml `music_moods`. A refill makes
whatever is missing in ONE batch Kaggle run. A track is used by one Short only: `take()` removes
it; the caller (Phase 4 Publish) records its prompt + seed in history.json, so the planner never
makes that pair again.

Phase 3: the pool lives in the private Supabase bucket (tools/storage.py):
`pool/music_pool.json` + `pool/<mood>/<track_id>.wav` (+ `pool/pending.json`). `--local DIR`
uses a folder with the same layout instead (tests, offline). Kaggle downloads go to `--work`.

    uv run python -m kaggle.pool status [--local DIR]
    uv run python -m kaggle.pool refill [--local DIR] [--limit 3] [--simulate music_error]
    uv run python -m kaggle.pool take --mood calm --date 2026-12-20 [--local DIR]
    uv run python -m kaggle.pool remove --id calm-67f11bd9 [--local DIR]
    uv run python -m kaggle.pool upload-local --from runs/pool      (one-off, Phase 2 tracks)

A refill that did not finish cleanly leaves `pool/pending.json`; the next refill first collects
that batch if Kaggle finished it later (a late run is not wasted). A batch still QUEUED by then
is treated as stuck (seen 13 Dec: hours in the queue while a fresh push started at once) and is
replaced.

Phase 5 (owner 2026-12-14): in GitHub Actions the refill runs with `--no-wait`: it collects a
finished pending batch, pushes the next one and stops (saves Actions minutes). A no-wait batch
still queued is left alone for QUEUE_KEEP_H hours, then replaced. A busy/failing Kaggle never
fails the workflow (`--quiet`): the next refill tries again.

    uv run python -m kaggle.pool refill --no-wait --quiet
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
import time
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from kaggle.jobs import make_batch
from kaggle.manifest import MusicJobError
from kaggle.run_job import BatchEmptyError
from kaggle.settings import load_settings
from tools.storage import (
    POOL,
    Storage,
    StorageError,
    connect,
    entry_prefix,
    get_json,
    put_file,
    put_json,
)
from tools.validate_config import DEFAULT_CONFIG, ROOT, load_yaml_text

POOL_FILE = f"{POOL}/music_pool.json"
PENDING_FILE = f"{POOL}/pending.json"  # a pushed batch not finished when we stopped waiting
DEFAULT_WORK = ROOT / "runs" / "pool-work"  # Kaggle downloads (local scratch, gitignored)
QUEUE_KEEP_H = 6  # a no-wait batch still queued is waited for this long, then replaced


def _now() -> datetime:
    return datetime.now(UTC)


def _age_h(stamp: str | None) -> float | None:
    if not stamp:
        return None
    try:
        return (_now() - datetime.fromisoformat(stamp)).total_seconds() / 3600
    except ValueError:
        return None


def load_moods(config_dir: Path = DEFAULT_CONFIG) -> dict[str, str]:
    styles = load_yaml_text((config_dir / "styles.yaml").read_text(encoding="utf-8"))
    return dict(styles["music_moods"])


def load_history(config_dir: Path = DEFAULT_CONFIG) -> list[dict]:
    p = config_dir / "history.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else []


def load_pool(store: Storage) -> dict:
    return get_json(store, POOL_FILE, default={"tracks": []})


def save_pool(pool: dict, store: Storage) -> None:
    put_json(store, POOL_FILE, pool)


def stock(pool: dict) -> Counter:
    return Counter(t["mood"] for t in pool["tracks"])


def used_pairs(pool: dict, history: list[dict]) -> set[tuple[str, int]]:
    """(prompt, seed) pairs already made: in the pool now or used by a past Short."""
    pairs = {(t["prompt"], int(t["seed"])) for t in pool["tracks"]}
    pairs |= {(h["music"], int(h["music_seed"])) for h in history if "music_seed" in h}
    return pairs


def plan_refill(pool: dict, moods: dict[str, str], history: list[dict], per_mood: int,
                limit: int | None = None, rand=secrets.randbelow) -> list[dict]:  # fmt: skip
    """Tracks to make so every mood has `per_mood` ready (emptiest moods first)."""
    have, used = stock(pool), used_pairs(pool, history)
    need = sorted(((per_mood - have[m], m) for m in moods if have[m] < per_mood),
                  key=lambda x: (-x[0], list(moods).index(x[1])))  # fmt: skip
    order = []  # round-robin so a limited refill still spreads over the emptiest moods
    while any(n > 0 for n, _ in need):
        for i, (n, m) in enumerate(need):
            if n > 0:
                order.append(m)
                need[i] = (n - 1, m)
    plan = []
    for mood in order[:limit] if limit else order:
        prompt = moods[mood]
        seed = rand(2**31 - 2) + 1
        while (prompt, seed) in used:
            seed = rand(2**31 - 2) + 1
        used.add((prompt, seed))
        plan.append({"track_id": f"{mood}-{secrets.token_hex(4)}", "mood": mood,
                     "music_prompt": prompt, "seed": seed})  # fmt: skip
    return plan


def add_tracks(pool: dict, plan: list[dict], good: dict[str, Path], store: Storage) -> list[dict]:
    """Upload each good track to `pool/<mood>/<track_id>.wav` and list it in the pool."""
    added, have = [], {t["id"] for t in pool["tracks"]}
    for t in plan:
        src = good.get(t["track_id"])
        if src is None or t["track_id"] in have:  # never list one track twice
            continue
        seed = t["seed"]  # the notebook retries with seed+1: record the seed really used
        mf = src.parent / "manifest.json"
        if mf.is_file():
            seed = int(json.loads(mf.read_text(encoding="utf-8")).get("seed") or seed)
        dst = f"{POOL}/{t['mood']}/{t['track_id']}.wav"
        put_file(store, dst, src)
        made = t.get("made") or time.strftime("%Y-%m-%d")
        entry = {"id": t["track_id"], "mood": t["mood"], "prompt": t["music_prompt"],
                 "seed": seed, "path": dst, "made": made}  # fmt: skip
        pool["tracks"].append(entry)
        added.append(entry)
    return added


def take(pool: dict, mood: str) -> dict | None:
    """Remove and return the oldest ready track of `mood` (None if the mood is empty)."""
    for i, t in enumerate(pool["tracks"]):
        if t["mood"] == mood:
            return pool["tracks"].pop(i)
    return None


def take_for_entry(store: Storage, mood: str, date: str,
                   before_move: Callable[[dict], None] | None = None) -> dict | None:  # fmt: skip
    """Take the oldest ready track of `mood` for one entry: its WAV is MOVED to
    `entries/<date>/music.wav` and it leaves music_pool.json, so it is never offered again.
    None if the mood is empty (caller starts a live Kaggle job). A listed track whose WAV is
    missing is dropped and the next one is tried. `before_move(track)` runs just before the move,
    so the caller can record the track first (a crash after the move never loses it)."""
    pool = load_pool(store)
    dst = f"{entry_prefix(date)}/music.wav"
    while (t := take(pool, mood)) is not None:
        if before_move:
            before_move(t)
        try:
            store.move(t["path"], dst)
        except StorageError as e:
            if e.status != 404:
                raise
            save_pool(pool, store)  # WAV gone: drop the stale listing
            continue
        save_pool(pool, store)
        return {**t, "path": dst}
    return None


def remove(store: Storage, track_id: str) -> dict | None:
    """Delete one pool track (e.g. the owner found it bad). Its prompt + seed stay unused."""
    pool = load_pool(store)
    for i, t in enumerate(pool["tracks"]):
        if t["id"] == track_id:
            pool["tracks"].pop(i)
            store.delete([t["path"]])
            save_pool(pool, store)
            return t
    return None


def collect_pending(pool: dict, store: Storage, runner, work: Path) -> list[str] | None:
    """Add the tracks of a batch that finished after we stopped waiting (saves the pool).
    Returns the added ids, or None while that batch is still running on Kaggle."""
    pending = get_json(store, PENDING_FILE, default={})
    if not pending:
        return []
    age = _age_h(pending.get("pushed_at"))
    keep_queued = pending.get("no_wait", False) and age is not None and age < QUEUE_KEEP_H
    res = runner.collect_batch(pending["batch"], work / pending["batch"]["run_id"],
                               keep_queued=keep_queued)  # fmt: skip
    if res is None:
        return None  # still running: pending.json stays, nothing new is pushed
    good, _bad = res
    added = add_tracks(pool, pending["plan"], good, store)
    save_pool(pool, store)
    store.delete([PENDING_FILE])
    return [a["id"] for a in added]


def refill(store: Storage, limit: int | None = None, simulate: str | None = None,
           job_runner=None, config_dir: Path = DEFAULT_CONFIG,
           work: Path = DEFAULT_WORK, wait: bool = True, reporter=None) -> dict:  # fmt: skip
    """Plan, run one batch on Kaggle, add the good tracks. Returns a short report.
    wait=False: push the batch and return; a later refill collects it.
    reporter (Phase 6): stages collect / push or music_batch + the notebook's own steps."""
    from agent.events import ListSink, Reporter
    from kaggle.run_job import MusicJob

    rep = reporter or Reporter(ListSink(), "refill")
    s = load_settings(config_dir)
    pool = load_pool(store)
    runner = job_runner or MusicJob(s, on_event=rep.relay)
    with rep.step("assets", "collect") as st:
        collected = collect_pending(pool, store, runner, work)
        if collected is None:
            st["note"] = "an earlier batch is still running on Kaggle: nothing new pushed"
        elif collected:
            st["note"] = f"collected {len(collected)} finished track(s)"
    if collected is None:  # never stack a second batch on a running one (2 GPU slots only)
        return {"waiting": "an earlier batch is still running on Kaggle", "made": [],
                "failed": {}, "stock": dict(stock(pool))}  # fmt: skip
    plan = plan_refill(pool, load_moods(config_dir), load_history(config_dir),
                       s.pool_per_mood, limit)  # fmt: skip
    if not plan:
        return {"collected": collected, "made": [], "failed": {}, "stock": dict(stock(pool))}
    if simulate:
        plan[-1]["simulate"] = simulate  # forced failure on one track only
    run_id = time.strftime("refill-%Y%m%d-%H%M%S")
    batch = make_batch(run_id, plan)
    # Written BEFORE the push: any failure after it (timeout, network, crash) leaves a batch that
    # Kaggle may still finish; the next refill collects it, or drops it if it never ran.
    put_json(store, PENDING_FILE, {"batch": batch, "plan": plan, "no_wait": not wait,
                                   "pushed_at": _now().isoformat(timespec="seconds")})  # fmt: skip
    if not wait:
        with rep.step("assets", "push") as st:
            runner.push_kernel(batch, work / run_id)  # a failure keeps pending: checked later
            st["note"] = f"pushed {len(plan)} track(s); the next refill collects them"
        return {"run_id": run_id, "collected": collected, "pushed": [t["track_id"] for t in plan],
                "made": [], "failed": {}, "stock": dict(stock(pool))}  # fmt: skip
    with rep.step("assets", "music_batch") as st:
        try:
            good, bad = runner.run_batch(batch, work / run_id)
        except BatchEmptyError:
            store.delete([PENDING_FILE])  # finished, nothing came out: nothing to collect
            raise
        st["note"] = f"{len(good)} of {len(plan)} track(s) made"
    added = add_tracks(pool, plan, good, store)
    save_pool(pool, store)
    store.delete([PENDING_FILE])
    return {"run_id": run_id, "collected": collected, "made": [a["id"] for a in added],
            "failed": {k: f"[{e.stage}] {e.report[-300:]}" for k, e in bad.items()},
            "stock": dict(stock(pool))}  # fmt: skip


def upload_local(store: Storage, folder: Path) -> list[str]:
    """One-off: copy the Phase 2 pool (`<folder>/music_pool.json` + WAVs) into the store.
    Tracks already listed in the store are skipped; prompt, seed and date are kept."""
    local = json.loads((folder / "music_pool.json").read_text(encoding="utf-8"))
    pool = load_pool(store)
    plan = [{"track_id": t["id"], "mood": t["mood"], "music_prompt": t["prompt"],
             "seed": t["seed"], "made": t.get("made")} for t in local["tracks"]]  # fmt: skip
    good = {t["id"]: folder / t["path"] for t in local["tracks"]}
    added = add_tracks(pool, plan, good, store)
    save_pool(pool, store)
    return [a["id"] for a in added]


def refill_with_status(store: Storage, a) -> dict:
    """The refill as a run of kind 'refill' in the status table (Phase 6)."""
    import contextlib

    from agent.events import JsonlSink, Reporter, load_errors
    from agent.status_db import Heartbeat, SupabaseSink, TeeSink, close_status, open_status

    run_key = time.strftime("refill-%Y%m%d-%H%M%S")
    jsonl = JsonlSink(Path(a.work) / "status" / f"{run_key}.jsonl")
    db, db_run = open_status("file" if a.local else "auto", run_key, "refill")
    sink = TeeSink(jsonl, SupabaseSink(db, db_run)) if db else jsonl
    reporter = Reporter(sink, run_key, load_errors())
    try:
        with Heartbeat(db, db_run) if db else contextlib.nullcontext():
            out = refill(store, a.limit, a.simulate, work=a.work, wait=not a.no_wait,
                         reporter=reporter)  # fmt: skip
    except BaseException as e:
        close_status(db, db_run, "failed", note=f"{type(e).__name__}: {e}"[:500])
        raise
    note = out.get("waiting") or (f"pushed {len(out['pushed'])}" if out.get("pushed") else
                                  f"made {len(out.get('made', []))}")  # fmt: skip
    close_status(db, db_run, "done", note=note)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Music mood pool")
    ap.add_argument("--local", type=Path, help="use this folder instead of the Supabase bucket")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    rf = sub.add_parser("refill")
    rf.add_argument("--limit", type=int)
    rf.add_argument("--simulate", choices=["no_gpu", "music_error"])
    rf.add_argument("--work", type=Path, default=DEFAULT_WORK)
    rf.add_argument("--no-wait", action="store_true", help="push the batch and stop (Actions)")
    rf.add_argument("--quiet", action="store_true",
                    help="a Kaggle failure exits 0 (retried next time)")  # fmt: skip
    tk = sub.add_parser("take")
    tk.add_argument("--mood", required=True)
    tk.add_argument("--date", required=True)
    rm = sub.add_parser("remove")
    rm.add_argument("--id", required=True)
    up = sub.add_parser("upload-local")
    up.add_argument("--from", dest="src", type=Path, required=True)
    a = ap.parse_args(argv)
    try:
        store = connect(a.local)
        if a.cmd == "status":
            moods, pool = load_moods(), load_pool(store)
            per = load_settings().pool_per_mood
            have = stock(pool)
            print(json.dumps({m: f"{have[m]}/{per}" for m in moods}, indent=2))
            return 0
        if a.cmd == "take":
            out = take_for_entry(store, a.mood, a.date)
        elif a.cmd == "remove":
            out = remove(store, a.id)
        elif a.cmd == "upload-local":
            out = {"uploaded": upload_local(store, a.src), "stock": dict(stock(load_pool(store)))}
        else:
            out = refill_with_status(store, a)
    except (MusicJobError, StorageError) as e:
        print(json.dumps(e.as_event(), ensure_ascii=False))
        quiet = a.cmd == "refill" and a.quiet and isinstance(e, MusicJobError)
        if quiet:
            print("Kaggle refill failed; the next refill (next Create or tonight) tries again.")
        return 0 if quiet else 1
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0 if out is not None else 1


if __name__ == "__main__":
    sys.exit(main())
