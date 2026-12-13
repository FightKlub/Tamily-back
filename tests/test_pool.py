"""Phase 2 (option A): mood pool planner, take, add, refill with a fake Kaggle runner."""

from __future__ import annotations

import json
from pathlib import Path

from kaggle.manifest import MusicJobError
from kaggle.pool import add_tracks, load_moods, load_pool, plan_refill, refill, save_pool, take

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


def test_add_tracks_copies_good_ones_and_saves(tmp_path):
    src = tmp_path / "out" / "calm-aa" / "music.wav"
    src.parent.mkdir(parents=True)
    src.write_bytes(b"RIFF")
    plan = [{"track_id": "calm-aa", "mood": "calm", "music_prompt": "p", "seed": 3},
            {"track_id": "sad-bb", "mood": "sad", "music_prompt": "q", "seed": 4}]  # fmt: skip
    pool = {"tracks": []}
    added = add_tracks(pool, plan, {"calm-aa": src}, tmp_path / "pool")
    assert [a["id"] for a in added] == ["calm-aa"]
    assert (tmp_path / "pool" / "calm" / "calm-aa.wav").read_bytes() == b"RIFF"
    save_pool(pool, tmp_path / "pool")
    assert load_pool(tmp_path / "pool")["tracks"][0]["path"] == "calm/calm-aa.wav"


class FakeRunner:
    def __init__(self, fail_ids=(), timeout=False, late=None):
        self.fail_ids, self.batches = set(fail_ids), []
        self.timeout, self.late = timeout, late  # late: None=still running, else "done"

    def collect_batch(self, batch, work: Path):
        if self.late != "done":
            return None
        self.timeout = False
        return self.run_batch(batch, work, record=False)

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


def test_refill_fills_every_mood_in_one_batch(tmp_path):
    runner = FakeRunner()
    report = refill(tmp_path, job_runner=runner)
    moods = load_moods()
    assert len(runner.batches) == 1 and len(runner.batches[0]["tracks"]) == 2 * len(moods)
    assert report["stock"] == {m: 2 for m in moods} and not report["failed"]
    assert refill(tmp_path, job_runner=runner)["made"] == []  # full: nothing to do


def test_refill_keeps_good_tracks_when_one_is_forced_to_fail(tmp_path):
    report = refill(tmp_path, limit=3, simulate="music_error", job_runner=FakeRunner())
    assert len(report["made"]) == 2 and len(report["failed"]) == 1
    assert sum(report["stock"].values()) == 2


def test_track_ids_are_unique_across_refills(tmp_path):
    runner = FakeRunner()
    refill(tmp_path, limit=3, job_runner=runner)
    refill(tmp_path, job_runner=runner)
    ids = [t["id"] for t in load_pool(tmp_path)["tracks"]]
    assert len(ids) == len(set(ids)) == 2 * len(load_moods())


def test_timed_out_batch_is_collected_later_and_not_stacked(tmp_path):
    import pytest

    runner = FakeRunner(timeout=True)
    with pytest.raises(MusicJobError):
        refill(tmp_path, limit=2, job_runner=runner)
    assert (tmp_path / "pending.json").is_file()
    # still running on Kaggle: nothing new is pushed
    report = refill(tmp_path, job_runner=runner)
    assert "waiting" in report and len(runner.batches) == 1
    # it ran later: its tracks are collected, then the rest is planned in a new batch
    runner.late = "done"
    report = refill(tmp_path, job_runner=runner)
    assert len(report["collected"]) == 2 and not (tmp_path / "pending.json").exists()
    assert sum(report["stock"].values()) == 2 * len(load_moods())
    assert len(runner.batches) == 2


def test_seed_really_used_is_recorded(tmp_path):
    # the notebook retries with seed+1; the pool must store that seed, not the planned one
    src = tmp_path / "out" / "calm-aa" / "music.wav"
    src.parent.mkdir(parents=True)
    src.write_bytes(b"RIFF")
    (src.parent / "manifest.json").write_text(json.dumps({"seed": 4}), encoding="utf-8")
    pool = {"tracks": []}
    plan = [{"track_id": "calm-aa", "mood": "calm", "music_prompt": "p", "seed": 3}]
    add_tracks(pool, plan, {"calm-aa": src}, tmp_path / "pool")
    assert pool["tracks"][0]["seed"] == 4


def test_same_track_is_never_added_twice(tmp_path):
    src = tmp_path / "w" / "music.wav"
    src.parent.mkdir(parents=True)
    src.write_bytes(b"RIFF")
    plan = [{"track_id": "calm-aa", "mood": "calm", "music_prompt": "p", "seed": 3}]
    pool = {"tracks": []}
    add_tracks(pool, plan, {"calm-aa": src}, tmp_path / "pool")
    assert add_tracks(pool, plan, {"calm-aa": src}, tmp_path / "pool") == []
    assert len(pool["tracks"]) == 1


class NetworkDownRunner(FakeRunner):
    def run_batch(self, batch, work, record=True):
        self.batches.append(batch)
        raise MusicJobError("download", "Connection aborted")


def test_any_failure_after_push_keeps_the_batch_pending(tmp_path):
    import pytest

    with pytest.raises(MusicJobError):
        refill(tmp_path, limit=1, job_runner=NetworkDownRunner())
    assert (tmp_path / "pending.json").is_file()


def test_finished_batch_with_no_good_track_is_not_left_pending(tmp_path):
    import pytest

    from kaggle.run_job import BatchEmptyError

    class EmptyRunner(FakeRunner):
        def run_batch(self, batch, work, record=True):
            raise BatchEmptyError("validate", "no track of 1 came out")

    with pytest.raises(BatchEmptyError):
        refill(tmp_path, limit=1, job_runner=EmptyRunner())
    assert not (tmp_path / "pending.json").exists()


def test_successful_refill_leaves_nothing_pending(tmp_path):
    refill(tmp_path, limit=2, job_runner=FakeRunner())
    assert not (tmp_path / "pending.json").exists()
