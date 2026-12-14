"""Phase 2: Actions-side job runner with a fake Kaggle CLI (success, failures, timeout)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kaggle.jobs import make_batch, make_job
from kaggle.manifest import MusicJobError
from kaggle.music.main import new_manifest
from kaggle.run_job import MusicJob, Result, kernel_state
from kaggle.settings import KaggleSettings
from tools.validate_config import DEFAULT_CONFIG, load_yaml_text

S = KaggleSettings(username="tamilyowner", timeout_min=30, poll_s=30)


class FakeKaggle:
    """Pretends to be the kaggle CLI. `statuses` = successive `kernels status` answers."""

    def __init__(self, statuses, manifest=None, write_music=True, fail=None):
        self.statuses = list(statuses)
        self.manifest = manifest
        self.write_music = write_music
        self.fail = fail or {}
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str]) -> Result:
        self.calls.append(args)
        key = " ".join(args[:2])
        if key in self.fail:
            return Result(1, "", self.fail[key])
        if key == "kernels status":
            st = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
            return Result(0, f'tamilyowner/tamily-music has status "{st}"', "")
        if key == "kernels output" and self.manifest is not None:
            out = Path(args[args.index("-p") + 1])
            (out / "manifest.json").write_text(json.dumps(self.manifest), encoding="utf-8")
            if self.write_music:
                (out / "music.wav").write_bytes(b"RIFF")
        return Result(0, "ok", "")


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


def ok_manifest(run_id: str) -> dict:
    m = new_manifest(run_id)
    m.update(ok=True, output="music.wav", attempts=1, seed=7,
             steps={k: "ok" for k in m["steps"]},
             flags={"length_ok": True, "not_silent": True, "loudness_ok": True,
                    "duration_s": 20.0, "loudness_lufs": -14.1, "silence_s": 0.0})  # fmt: skip
    return m


def _job(**kw):
    return make_job("run-1", "slow veena and flute, soft strings, no vocals", seed=7, **kw)


def _runner(fake, clock=None):
    clock = clock or FakeClock()
    return MusicJob(S, runner=fake, sleep=clock.sleep, clock=clock)


def test_success_path(tmp_path):
    fake = FakeKaggle(["queued", "running", "complete"], manifest=ok_manifest("run-1"))
    music = _runner(fake).run(_job(), tmp_path)
    assert music.name == "music.wav"
    order = [" ".join(c[:2]) for c in fake.calls]
    assert order[0] == "kernels push"
    assert (
        order.index("kernels push") < order.index("kernels status") < order.index("kernels output")
    )
    job = json.loads((tmp_path / "job.json").read_text("utf-8"))
    assert job["gen_seconds"] == 18 and job["speed"] == 0.9 and job["target_lufs"] == -14.0


def test_job_is_embedded_in_the_pushed_kernel(tmp_path):
    fake = FakeKaggle(["complete"], manifest=ok_manifest("run-1"))
    # non-ASCII must survive embedding: Tamil copied from the owner's content file, not typed
    entries = load_yaml_text((DEFAULT_CONFIG / "content" / "2026-12.yaml").read_text("utf-8"))
    tamil = next(e for e in entries if e["date"] == "2026-12-15")["quote"].split(" ")[0]
    job = make_job("run-1", f"{tamil}, slow veena, no vocals", seed=7)
    _runner(fake).run(job, tmp_path)
    assert not any(c[0] == "datasets" for c in fake.calls)  # no job dataset any more
    src = (tmp_path / "kernel" / "tamily_music.py").read_text("utf-8")
    ns: dict = {}
    line = next(x for x in src.splitlines() if x.startswith("EMBEDDED_JOB:"))
    exec(line, ns)
    assert json.loads(ns["EMBEDDED_JOB"]) == job  # exact text, Tamil included
    meta = json.loads((tmp_path / "kernel" / "kernel-metadata.json").read_text("utf-8"))
    assert meta["dataset_sources"] == []


def test_one_flaky_status_check_does_not_end_the_run(tmp_path):
    fake = FakeKaggle(["running", "complete"], manifest=ok_manifest("run-1"))
    real, n = fake.__call__, {"bad": 1}

    def flaky(args):
        if args[:2] == ["kernels", "status"] and n["bad"]:
            n["bad"] -= 1
            return Result(1, "", "ConnectionError: timeout=None")
        return real(args)

    assert _runner(flaky).run(_job(), tmp_path).name == "music.wav"


def test_status_failing_ten_times_is_a_problem(tmp_path):
    fake = FakeKaggle(["running"], fail={"kernels status": "401 Unauthenticated"})
    with pytest.raises(MusicJobError) as e:
        _runner(fake).run(_job(), tmp_path)
    assert e.value.stage == "music_gen" and "10 times" in e.value.report


def test_dropped_connection_on_push_is_retried(tmp_path):
    fake = FakeKaggle(["complete"], manifest=ok_manifest("run-1"))
    real, n = fake.__call__, {"bad": 2}

    def flaky(args):
        if args[:2] == ["kernels", "push"] and n["bad"]:
            n["bad"] -= 1
            return Result(1, "", "('Connection aborted.', RemoteDisconnected('Remote end closed'))")
        return real(args)

    assert _runner(flaky).run(_job(), tmp_path).name == "music.wav"


def test_push_rejected_for_a_real_reason_is_not_retried(tmp_path):
    fake = FakeKaggle(["complete"], fail={"kernels push": "Maximum batch GPU session count of 2"})
    with pytest.raises(MusicJobError) as e:
        _runner(fake).run(_job(), tmp_path)
    assert e.value.stage == "kernel_push"
    assert [c[:2] for c in fake.calls].count(["kernels", "push"]) == 1


def test_failed_manifest_reports_stage(tmp_path):
    m = new_manifest("run-1")
    m.update(failed_stage="music_gen", error="CUDA out of memory", attempts=2)
    m["steps"].update(job="ok", gpu="ok", music_gen="failed", audio_fx="skipped",
                      validate="skipped")  # fmt: skip
    fake = FakeKaggle(["error"], manifest=m)
    with pytest.raises(MusicJobError) as e:
        _runner(fake).run(_job(), tmp_path)
    assert e.value.stage == "music_gen" and "out of memory" in e.value.report


def test_missing_manifest_is_a_problem(tmp_path):
    fake = FakeKaggle(["complete"], manifest=None)
    with pytest.raises(MusicJobError) as e:
        _runner(fake).run(_job(), tmp_path)
    assert e.value.stage == "manifest"


def test_ok_manifest_without_music_is_a_problem(tmp_path):
    fake = FakeKaggle(["complete"], manifest=ok_manifest("run-1"), write_music=False)
    with pytest.raises(MusicJobError) as e:
        _runner(fake).run(_job(), tmp_path)
    assert "missing" in e.value.report


def test_timeout_stops_with_problem_report(tmp_path):
    clock = FakeClock()
    fake = FakeKaggle(["running"])  # never finishes
    with pytest.raises(MusicJobError) as e:
        _runner(fake, clock).run(_job(), tmp_path)
    assert e.value.stage == "timeout"
    assert "30 min" in e.value.report and "no old track was reused" in e.value.report
    assert 30 * 60 <= clock.t <= 30 * 60 + S.poll_s + 300  # stopped at the limit
    assert ["kernels", "output"] not in [c[:2] for c in fake.calls]
    assert e.value.as_event()["status"] == "failed"


def test_quota_error_gets_a_hint(tmp_path):
    fake = FakeKaggle(["complete"], fail={"kernels push": "You have exceeded your GPU quota"})
    with pytest.raises(MusicJobError) as e:
        _runner(fake).run(_job(), tmp_path)
    assert e.value.stage == "kernel_push" and "weekly reset" in e.value.report


def test_prompt_naming_an_artist_is_refused():
    with pytest.raises(ValueError):
        make_job("r", "slow flute in the style of Ilaiyaraaja")


@pytest.mark.parametrize(
    "text,state",
    [('has status "KernelWorkerStatus.COMPLETE"', "complete"), ("status running", "running"),
     ('"queued"', "queued"), ("ERROR", "error"), ("cancelAcknowledged", "cancelled")],
)  # fmt: skip
def test_kernel_state_parsing(text, state):
    assert kernel_state(text) == state


class FakeBatchKaggle(FakeKaggle):
    """`kernels output` writes batch.json + one folder per track; `ok` = track ids that worked."""

    def __init__(self, run_id, ok, **kw):
        super().__init__(["complete"], **kw)
        self.run_id, self.ok = run_id, ok

    def __call__(self, args):
        r = super().__call__(args)
        if args[:2] == ["kernels", "output"]:
            out = Path(args[args.index("-p") + 1])
            ids = self.batch_ids
            (out / "batch.json").write_text(json.dumps({"run_id": self.run_id, "tracks": [
                {"track_id": i, "ok": i in self.ok} for i in ids]}), encoding="utf-8")  # fmt: skip
            for i in ids:
                d = out / i
                d.mkdir(parents=True, exist_ok=True)
                if i in self.ok:
                    m = ok_manifest(i)
                    (d / "music.wav").write_bytes(b"RIFF")
                else:
                    m = new_manifest(i)
                    m.update(failed_stage="music_gen", error="CUDA out of memory")
                (d / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
        return r


def _batch():
    return make_batch("refill-1", [
        {"track_id": "calm-aa", "mood": "calm", "music_prompt": "slow veena, no vocals", "seed": 1},
        {"track_id": "sad-bb", "mood": "sad", "music_prompt": "slow flute, no vocals", "seed": 2},
    ])  # fmt: skip


def test_batch_returns_good_tracks_and_failures(tmp_path):
    fake = FakeBatchKaggle("refill-1", ok={"calm-aa"})
    fake.batch_ids = ["calm-aa", "sad-bb"]
    good, bad = _runner(fake).run_batch(_batch(), tmp_path)
    assert list(good) == ["calm-aa"] and bad["sad-bb"].stage == "music_gen"
    src = (tmp_path / "kernel" / "tamily_music.py").read_text("utf-8")
    assert '"tracks"' in src  # the whole batch is embedded


def test_batch_with_no_good_track_is_a_problem(tmp_path):
    fake = FakeBatchKaggle("refill-1", ok=set())
    fake.batch_ids = ["calm-aa", "sad-bb"]
    with pytest.raises(MusicJobError) as e:
        _runner(fake).run_batch(_batch(), tmp_path)
    assert "no track of 2" in e.value.report


def test_batch_refuses_artist_names_and_duplicates():
    with pytest.raises(ValueError):
        make_batch("r", [{"track_id": "a", "mood": "calm", "music_prompt": "like Ilaiyaraaja"}])
    with pytest.raises(ValueError):
        make_batch("r", [{"track_id": "a", "mood": "calm", "music_prompt": "slow veena"}] * 2)


def test_collect_batch_only_when_kaggle_has_finished(tmp_path):
    fake = FakeBatchKaggle("refill-1", ok={"calm-aa"})
    fake.batch_ids = ["calm-aa", "sad-bb"]
    fake.statuses = ["running"]
    assert _runner(fake).collect_batch(_batch(), tmp_path) is None
    fake.statuses = ["queued"]  # stuck long after our timeout: drop it
    assert _runner(fake).collect_batch(_batch(), tmp_path) == ({}, {})
    fake.statuses = ["complete"]
    good, bad = _runner(fake).collect_batch(_batch(), tmp_path)
    assert list(good) == ["calm-aa"] and list(bad) == ["sad-bb"]


def test_young_no_wait_batch_still_queued_is_waited_for(tmp_path):
    fake = FakeBatchKaggle("refill-1", ok={"calm-aa"})
    fake.batch_ids, fake.statuses = ["calm-aa"], ["queued"]
    assert _runner(fake).collect_batch(_batch(), tmp_path, keep_queued=True) is None


def test_collect_batch_ignores_output_of_another_push(tmp_path):
    fake = FakeBatchKaggle("refill-OTHER", ok={"calm-aa"})
    fake.batch_ids = ["calm-aa"]
    assert _runner(fake).collect_batch(_batch(), tmp_path) == ({}, {})


@pytest.mark.parametrize("state", ["cancelAcknowledged", "error", "queued"])
def test_cancelled_or_errored_pending_batch_is_dropped(tmp_path, state):
    fake = FakeBatchKaggle("refill-1", ok={"calm-aa"})
    fake.batch_ids, fake.statuses = ["calm-aa"], [state]
    assert _runner(fake).collect_batch(_batch(), tmp_path) == ({}, {})


def test_first_status_check_waits_one_poll_after_push(tmp_path):
    # right after a push Kaggle can still report the previous version as complete
    clock = FakeClock()
    seen = []
    fake = FakeKaggle(["complete"], manifest=ok_manifest("run-1"))
    real = fake.__call__

    def spy(args):
        if args[:2] == ["kernels", "status"]:
            seen.append(clock.t)
        return real(args)

    _runner(spy, clock).run(_job(), tmp_path)
    assert seen and seen[0] >= S.poll_s


def test_cli_timeout_becomes_a_result_not_a_crash(monkeypatch):
    import subprocess

    from kaggle import run_job

    monkeypatch.setattr(run_job.shutil, "which", lambda _: "kaggle")

    def boom(*a, **k):
        raise subprocess.TimeoutExpired(cmd="kaggle", timeout=600)

    monkeypatch.setattr(run_job.subprocess, "run", boom)
    r = run_job.cli_runner(["kernels", "output", "x"])
    assert r.returncode == 124 and "timed out" in r.stderr
