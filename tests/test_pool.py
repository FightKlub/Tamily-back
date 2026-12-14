"""Mood pool: planner, take, add, refill with a fake Kaggle runner (Phase 2), and the pool in
the bucket (Phase 3): add / take-for-entry (move) / remove, on LocalStorage."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest

from kaggle import pool as pl
from kaggle.manifest import MusicJobError
from kaggle.pool import add_tracks, load_moods, load_pool, plan_refill, refill, save_pool, take
from tools.storage import LocalStorage, exists


@pytest.fixture
def bucket(tmp_path) -> LocalStorage:
    return LocalStorage(tmp_path / "bucket")


def _refill(bucket, tmp_path, **kw):
    return refill(bucket, work=tmp_path / "work", **kw)


MOODS = {"calm": "slow veena, no vocals", "sad": "slow flute, no vocals", "proud": "slow reed"}


def _seq(*vals):
    it = iter(vals)
    return lambda n: next(it)


def test_empty_pool_plans_per_mood_tracks_round_robin():
    plan = plan_refill({"tracks": []}, MOODS, [], per_mood=2)
    assert [t["mood"] for t in plan] == ["calm", "sad", "proud", "calm", "sad", "proud"]
    assert len({t["track_id"] for t in plan}) == 6
    assert all(t["music_prompt"] == MOODS[t["mood"]] for t in plan)


def test_only_missing_tracks_are_planned_emptiest_first():
    pool = {"tracks": [{"mood": "calm", "prompt": "x", "seed": 1}] * 2
            + [{"mood": "sad", "prompt": "y", "seed": 2}]}  # fmt: skip
    plan = plan_refill(pool, MOODS, [], per_mood=2)
    assert [t["mood"] for t in plan] == ["proud", "sad", "proud"]


def test_limit_caps_the_batch():
    assert len(plan_refill({"tracks": []}, MOODS, [], per_mood=2, limit=2)) == 2


def test_full_pool_plans_nothing():
    pool = {"tracks": [{"mood": m, "prompt": p, "seed": 1} for m, p in MOODS.items()] * 2}
    assert plan_refill(pool, MOODS, [], per_mood=2) == []


def test_prompt_seed_pair_already_used_is_never_made_again():
    history = [{"music": MOODS["calm"], "music_seed": 6}]  # rand 5 -> seed 6
    pool = {"tracks": [{"mood": "sad", "prompt": MOODS["calm"], "seed": 8}]}  # rand 7 -> 8
    plan = plan_refill(pool, {"calm": MOODS["calm"]}, history, per_mood=1, rand=_seq(5, 7, 41))
    assert plan[0]["seed"] == 42


def test_take_removes_the_oldest_of_that_mood_only():
    pool = {"tracks": [{"id": "c1", "mood": "calm"}, {"id": "s1", "mood": "sad"},
                       {"id": "c2", "mood": "calm"}]}  # fmt: skip
    assert take(pool, "calm")["id"] == "c1"
    assert [t["id"] for t in pool["tracks"]] == ["s1", "c2"]
    assert take(pool, "proud") is None


def test_add_tracks_uploads_good_ones_and_saves(tmp_path, bucket):
    src = tmp_path / "out" / "calm-aa" / "music.wav"
    src.parent.mkdir(parents=True)
    src.write_bytes(b"RIFF")
    plan = [{"track_id": "calm-aa", "mood": "calm", "music_prompt": "p", "seed": 3},
            {"track_id": "sad-bb", "mood": "sad", "music_prompt": "q", "seed": 4}]  # fmt: skip
    pool = {"tracks": []}
    added = add_tracks(pool, plan, {"calm-aa": src}, bucket)
    assert [a["id"] for a in added] == ["calm-aa"]
    assert bucket.get("pool/calm/calm-aa.wav") == b"RIFF"
    save_pool(pool, bucket)
    assert load_pool(bucket)["tracks"][0]["path"] == "pool/calm/calm-aa.wav"


class FakeRunner:
    def __init__(self, fail_ids=(), timeout=False, late=None):
        self.fail_ids, self.batches = set(fail_ids), []
        self.timeout, self.late = timeout, late  # late: None=still running, else "done"

    def collect_batch(self, batch, work: Path, keep_queued=False):
        if self.late == "queued":  # pushed without waiting, no GPU yet
            return None if keep_queued else ({}, {})
        if self.late != "done":
            return None
        self.timeout = False
        return self.run_batch(batch, work, record=False)

    def push_kernel(self, batch, work: Path):
        self.batches.append(batch)
        if self.timeout:
            raise MusicJobError("kernel_push", "kaggle kernels push failed")

    def run_batch(self, batch, work: Path, record=True):
        if record:
            self.batches.append(batch)
        if self.timeout:
            raise MusicJobError("timeout", "queued for 30 min")
        good, bad = {}, {}
        for t in batch["tracks"]:
            if t["track_id"] in self.fail_ids or t.get("simulate"):
                bad[t["track_id"]] = MusicJobError("music_gen", "simulated")
                continue
            p = work / t["track_id"] / "music.wav"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"RIFF")
            good[t["track_id"]] = p
        return good, bad


def test_refill_fills_every_mood_in_one_batch(tmp_path, bucket):
    runner = FakeRunner()
    report = _refill(bucket, tmp_path, job_runner=runner)
    moods = load_moods()
    assert len(runner.batches) == 1 and len(runner.batches[0]["tracks"]) == 2 * len(moods)
    assert report["stock"] == {m: 2 for m in moods} and not report["failed"]
    assert _refill(bucket, tmp_path, job_runner=runner)["made"] == []  # full: nothing to do


def test_refill_keeps_good_tracks_when_one_is_forced_to_fail(tmp_path, bucket):
    report = _refill(bucket, tmp_path, limit=3, simulate="music_error", job_runner=FakeRunner())
    assert len(report["made"]) == 2 and len(report["failed"]) == 1
    assert sum(report["stock"].values()) == 2


def test_track_ids_are_unique_across_refills(tmp_path, bucket):
    runner = FakeRunner()
    _refill(bucket, tmp_path, limit=3, job_runner=runner)
    _refill(bucket, tmp_path, job_runner=runner)
    ids = [t["id"] for t in load_pool(bucket)["tracks"]]
    assert len(ids) == len(set(ids)) == 2 * len(load_moods())


def test_timed_out_batch_is_collected_later_and_not_stacked(tmp_path, bucket):
    runner = FakeRunner(timeout=True)
    with pytest.raises(MusicJobError):
        _refill(bucket, tmp_path, limit=2, job_runner=runner)
    assert exists(bucket, pl.PENDING_FILE)
    # still running on Kaggle: nothing new is pushed
    report = _refill(bucket, tmp_path, job_runner=runner)
    assert "waiting" in report and len(runner.batches) == 1
    # it ran later: its tracks are collected, then the rest is planned in a new batch
    runner.late = "done"
    report = _refill(bucket, tmp_path, job_runner=runner)
    assert len(report["collected"]) == 2 and not exists(bucket, pl.PENDING_FILE)
    assert sum(report["stock"].values()) == 2 * len(load_moods())
    assert len(runner.batches) == 2


def test_seed_really_used_is_recorded(tmp_path, bucket):
    # the notebook retries with seed+1; the pool must store that seed, not the planned one
    src = tmp_path / "out" / "calm-aa" / "music.wav"
    src.parent.mkdir(parents=True)
    src.write_bytes(b"RIFF")
    (src.parent / "manifest.json").write_text(json.dumps({"seed": 4}), encoding="utf-8")
    pool = {"tracks": []}
    plan = [{"track_id": "calm-aa", "mood": "calm", "music_prompt": "p", "seed": 3}]
    add_tracks(pool, plan, {"calm-aa": src}, bucket)
    assert pool["tracks"][0]["seed"] == 4


def test_same_track_is_never_added_twice(tmp_path, bucket):
    src = tmp_path / "w" / "music.wav"
    src.parent.mkdir(parents=True)
    src.write_bytes(b"RIFF")
    plan = [{"track_id": "calm-aa", "mood": "calm", "music_prompt": "p", "seed": 3}]
    pool = {"tracks": []}
    add_tracks(pool, plan, {"calm-aa": src}, bucket)
    assert add_tracks(pool, plan, {"calm-aa": src}, bucket) == []
    assert len(pool["tracks"]) == 1


class NetworkDownRunner(FakeRunner):
    def run_batch(self, batch, work, record=True):
        self.batches.append(batch)
        raise MusicJobError("download", "Connection aborted")


def test_any_failure_after_push_keeps_the_batch_pending(tmp_path, bucket):
    with pytest.raises(MusicJobError):
        _refill(bucket, tmp_path, limit=1, job_runner=NetworkDownRunner())
    assert exists(bucket, pl.PENDING_FILE)


def test_finished_batch_with_no_good_track_is_not_left_pending(tmp_path, bucket):
    from kaggle.run_job import BatchEmptyError

    class EmptyRunner(FakeRunner):
        def run_batch(self, batch, work, record=True):
            raise BatchEmptyError("validate", "no track of 1 came out")

    with pytest.raises(BatchEmptyError):
        _refill(bucket, tmp_path, limit=1, job_runner=EmptyRunner())
    assert not exists(bucket, pl.PENDING_FILE)


def test_successful_refill_leaves_nothing_pending(tmp_path, bucket):
    _refill(bucket, tmp_path, limit=2, job_runner=FakeRunner())
    assert not exists(bucket, pl.PENDING_FILE)


# ---------------------------------------------------------------- Phase 3: pool in the bucket


def _full_pool(bucket, tmp_path):
    _refill(bucket, tmp_path, job_runner=FakeRunner())
    return load_pool(bucket)


def test_take_for_entry_moves_the_wav_and_unlists_it(tmp_path, bucket):
    before = _full_pool(bucket, tmp_path)
    first_calm = next(t for t in before["tracks"] if t["mood"] == "calm")
    got = pl.take_for_entry(bucket, "calm", "2026-12-20")
    assert got["id"] == first_calm["id"] and got["path"] == "entries/2026-12-20/music.wav"
    assert got["prompt"] == first_calm["prompt"] and got["seed"] == first_calm["seed"]
    assert bucket.get("entries/2026-12-20/music.wav") == b"RIFF"
    assert not exists(bucket, first_calm["path"])
    after = load_pool(bucket)
    assert first_calm["id"] not in {t["id"] for t in after["tracks"]}
    assert pl.stock(after)["calm"] == 1


def test_taken_track_is_never_offered_again(tmp_path, bucket):
    _full_pool(bucket, tmp_path)
    a = pl.take_for_entry(bucket, "calm", "2026-12-20")
    b = pl.take_for_entry(bucket, "calm", "2026-12-21")
    assert a["id"] != b["id"]
    assert pl.take_for_entry(bucket, "calm", "2026-12-22") is None  # empty -> live Kaggle job
    # Publish records the used pair in history; a refill never makes that pair again
    history = [{"music": a["prompt"], "music_seed": a["seed"]},
               {"music": b["prompt"], "music_seed": b["seed"]}]  # fmt: skip
    plan = plan_refill(load_pool(bucket), load_moods(), history, per_mood=2)
    assert {(t["music_prompt"], t["seed"]) for t in plan}.isdisjoint(
        {(a["prompt"], a["seed"]), (b["prompt"], b["seed"])})  # fmt: skip
    assert all(t["track_id"] not in (a["id"], b["id"]) for t in plan)


def test_take_skips_a_listed_track_whose_wav_is_gone(tmp_path, bucket):
    pool = _full_pool(bucket, tmp_path)
    calm = [t for t in pool["tracks"] if t["mood"] == "calm"]
    bucket.delete([calm[0]["path"]])
    got = pl.take_for_entry(bucket, "calm", "2026-12-20")
    assert got["id"] == calm[1]["id"]
    assert pl.stock(load_pool(bucket))["calm"] == 0


def test_remove_deletes_wav_and_listing(tmp_path, bucket):
    pool = _full_pool(bucket, tmp_path)
    t = pool["tracks"][0]
    assert pl.remove(bucket, t["id"])["id"] == t["id"]
    assert not exists(bucket, t["path"])
    assert t["id"] not in {x["id"] for x in load_pool(bucket)["tracks"]}
    assert pl.remove(bucket, "nope") is None


def test_upload_local_copies_phase2_pool_once(tmp_path, bucket):
    src = tmp_path / "runs_pool"
    (src / "calm").mkdir(parents=True)
    (src / "calm" / "calm-11.wav").write_bytes(b"RIFF11")
    (src / "music_pool.json").write_text(json.dumps({"tracks": [
        {"id": "calm-11", "mood": "calm", "prompt": "p", "seed": 9, "path": "calm/calm-11.wav",
         "made": "2026-12-13"}]}), encoding="utf-8")  # fmt: skip
    assert pl.upload_local(bucket, src) == ["calm-11"]
    assert pl.upload_local(bucket, src) == []  # second time: nothing doubled
    t = load_pool(bucket)["tracks"]
    assert t == [{"id": "calm-11", "mood": "calm", "prompt": "p", "seed": 9,
                  "path": "pool/calm/calm-11.wav", "made": "2026-12-13"}]  # fmt: skip
    assert bucket.get("pool/calm/calm-11.wav") == b"RIFF11"


# ---------------------------------------------------------------- Phase 5: refill without waiting


def test_no_wait_refill_pushes_then_next_refill_collects(tmp_path, bucket):
    runner = FakeRunner(late="queued")
    report = _refill(bucket, tmp_path, limit=2, job_runner=runner, wait=False)
    assert len(report["pushed"]) == 2 and report["made"] == []
    pending = pl.get_json(bucket, pl.PENDING_FILE)
    assert pending["no_wait"] is True and pending["pushed_at"]
    assert sum(report["stock"].values()) == 0
    # a young batch still queued is left alone: nothing new is pushed
    report = _refill(bucket, tmp_path, job_runner=runner, wait=False)
    assert "waiting" in report and len(runner.batches) == 1
    # Kaggle finished it: collected, the rest is pushed as the next batch
    runner.late = "done"
    report = _refill(bucket, tmp_path, job_runner=runner, wait=False)
    assert len(report["collected"]) == 2 and len(runner.batches) == 2
    assert sum(report["stock"].values()) == 2


def test_old_queued_no_wait_batch_is_replaced(tmp_path, bucket, monkeypatch):
    runner = FakeRunner(late="queued")
    _refill(bucket, tmp_path, limit=2, job_runner=runner, wait=False)
    later = pl._now() + timedelta(hours=pl.QUEUE_KEEP_H + 1)
    monkeypatch.setattr(pl, "_now", lambda: later)
    report = _refill(bucket, tmp_path, limit=2, job_runner=runner, wait=False)
    assert report["collected"] == [] and len(runner.batches) == 2
    assert pl.get_json(bucket, pl.PENDING_FILE)["batch"]["run_id"] == report["run_id"]


def test_push_failure_keeps_pending_and_quiet_cli_exits_0(tmp_path, monkeypatch, capsys):
    import kaggle.run_job as rj

    runner = FakeRunner(timeout=True)
    monkeypatch.setattr(rj, "MusicJob", lambda s, **kw: runner)
    local = tmp_path / "bucket"
    args = ["--local", str(local), "refill", "--limit", "1", "--no-wait",
            "--work", str(tmp_path / "work")]  # fmt: skip
    assert pl.main(args) == 1  # not quiet: a failure is a failure
    assert exists(LocalStorage(local), pl.PENDING_FILE)
    fresh = ["--local", str(tmp_path / "bucket2"), *args[2:], "--quiet"]
    assert pl.main(fresh) == 0
    assert "tries again" in capsys.readouterr().out
