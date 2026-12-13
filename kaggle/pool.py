"""Mood pool (owner 2026-12-12): music made ahead of time so Create never waits for Kaggle.

Keep `pool_per_mood` ready tracks for every mood in styles.yaml `music_moods`. A refill makes
whatever is missing in ONE batch Kaggle run. A track is used by one Short only: `take()` removes
it; the caller (Phase 4 Publish) records its prompt + seed in history.json, so the planner never
makes that pair again.

In Phase 2 the pool lives in a local folder (`music_pool.json` + WAVs); Phase 3 moves it to the
private Supabase bucket with the same JSON shape.

    uv run python -m kaggle.pool status --dir runs/pool
    uv run python -m kaggle.pool refill --dir runs/pool [--limit 3] [--simulate music_error]

A refill that did not finish cleanly leaves `<dir>/pending.json`; the next refill first collects
that batch if Kaggle finished it later (a late run is not wasted). A batch still QUEUED by then
is treated as stuck (seen 13 Dec: hours in the queue while a fresh push started at once) and is
replaced.
"""

from __future__ import annotations

import argparse
import json
import secrets
import shutil
import sys
import time
from collections import Counter
from pathlib import Path

from kaggle.jobs import make_batch
from kaggle.manifest import MusicJobError
from kaggle.run_job import BatchEmptyError
from kaggle.settings import load_settings
from tools.validate_config import DEFAULT_CONFIG, load_yaml_text

POOL_FILE = "music_pool.json"
PENDING_FILE = "pending.json"  # a pushed batch that had not finished when we stopped waiting


def load_moods(config_dir: Path = DEFAULT_CONFIG) -> dict[str, str]:
    styles = load_yaml_text((config_dir / "styles.yaml").read_text(encoding="utf-8"))
    return dict(styles["music_moods"])


def load_history(config_dir: Path = DEFAULT_CONFIG) -> list[dict]:
    p = config_dir / "history.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else []


def load_pool(folder: Path) -> dict:
    p = folder / POOL_FILE
    if not p.is_file():
        return {"tracks": []}
    return json.loads(p.read_text(encoding="utf-8"))


def save_pool(pool: dict, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / POOL_FILE
    p.write_text(json.dumps(pool, indent=2, ensure_ascii=False), encoding="utf-8")
    return p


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


def add_tracks(pool: dict, plan: list[dict], good: dict[str, Path], folder: Path) -> list[dict]:
    """Copy each good track into `<folder>/<mood>/<track_id>.wav` and list it in the pool."""
    added, have = [], {t["id"] for t in pool["tracks"]}
    for t in plan:
        src = good.get(t["track_id"])
        if src is None or t["track_id"] in have:  # never list one track twice
            continue
        seed = t["seed"]  # the notebook retries with seed+1: record the seed really used
        mf = src.parent / "manifest.json"
        if mf.is_file():
            seed = int(json.loads(mf.read_text(encoding="utf-8")).get("seed") or seed)
        dst = folder / t["mood"] / f"{t['track_id']}.wav"
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        entry = {"id": t["track_id"], "mood": t["mood"], "prompt": t["music_prompt"],
                 "seed": seed, "path": dst.relative_to(folder).as_posix(),
                 "made": time.strftime("%Y-%m-%d")}  # fmt: skip
        pool["tracks"].append(entry)
        added.append(entry)
    return added


def take(pool: dict, mood: str) -> dict | None:
    """Remove and return the oldest ready track of `mood` (None if the mood is empty)."""
    for i, t in enumerate(pool["tracks"]):
        if t["mood"] == mood:
            return pool["tracks"].pop(i)
    return None


def collect_pending(pool: dict, folder: Path, runner) -> list[str] | None:
    """Add the tracks of a batch that finished after we stopped waiting (saves the pool).
    Returns the added ids, or None while that batch is still running on Kaggle."""
    p = folder / PENDING_FILE
    if not p.is_file():
        return []
    pending = json.loads(p.read_text(encoding="utf-8"))
    res = runner.collect_batch(pending["batch"], folder / pending["work"])
    if res is None:
        return None  # still running: pending.json stays, nothing new is pushed
    good, _bad = res
    added = add_tracks(pool, pending["plan"], good, folder)
    save_pool(pool, folder)
    p.unlink()
    return [a["id"] for a in added]


def refill(folder: Path, limit: int | None = None, simulate: str | None = None,
           job_runner=None, config_dir: Path = DEFAULT_CONFIG) -> dict:  # fmt: skip
    """Plan, run one batch on Kaggle, add the good tracks. Returns a short report."""
    from kaggle.run_job import MusicJob

    s = load_settings(config_dir)
    pool = load_pool(folder)
    runner = job_runner or MusicJob(s)
    collected = collect_pending(pool, folder, runner)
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
    pending_file = folder / PENDING_FILE
    folder.mkdir(parents=True, exist_ok=True)
    pending_file.write_text(json.dumps({"batch": batch, "plan": plan, "work": f"work/{run_id}"},
                                       ensure_ascii=False), encoding="utf-8")  # fmt: skip
    try:
        good, bad = runner.run_batch(batch, folder / "work" / run_id)
    except BatchEmptyError:
        pending_file.unlink(missing_ok=True)  # finished, nothing came out: nothing to collect
        raise
    added = add_tracks(pool, plan, good, folder)
    save_pool(pool, folder)
    pending_file.unlink(missing_ok=True)
    return {"run_id": run_id, "collected": collected, "made": [a["id"] for a in added],
            "failed": {k: f"[{e.stage}] {e.report[-300:]}" for k, e in bad.items()},
            "stock": dict(stock(pool))}  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Music mood pool")
    sub = ap.add_subparsers(dest="cmd", required=True)
    st = sub.add_parser("status")
    st.add_argument("--dir", type=Path, required=True)
    rf = sub.add_parser("refill")
    rf.add_argument("--dir", type=Path, required=True)
    rf.add_argument("--limit", type=int)
    rf.add_argument("--simulate", choices=["no_gpu", "music_error"])
    a = ap.parse_args(argv)
    if a.cmd == "status":
        moods, pool = load_moods(), load_pool(a.dir)
        per = load_settings().pool_per_mood
        have = stock(pool)
        print(json.dumps({m: f"{have[m]}/{per}" for m in moods}, indent=2))
        return 0
    try:
        report = refill(a.dir, a.limit, a.simulate)
    except MusicJobError as e:
        print(json.dumps(e.as_event(), ensure_ascii=False))
        return 1
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
