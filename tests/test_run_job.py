"""Phase 2: Actions-side job runner with a fake Kaggle CLI (success, failures, timeout)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kaggle.jobs import make_job
from kaggle.manifest import MusicJobError
from kaggle.music.main import new_manifest
from kaggle.run_job import MusicJob, Result, kernel_state
from kaggle.settings import KaggleSettings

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
        if key == "datasets status":
            return Result(0, "ready", "")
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
    assert order[0] == "datasets version" and "kernels push" in order
    assert (
        order.index("kernels push") < order.index("kernels status") < order.index("kernels output")
    )
    job = json.loads((tmp_path / "job_dataset" / "job.json").read_text("utf-8"))
    assert job["gen_seconds"] == 18 and job["speed"] == 0.9 and job["target_lufs"] == -14.0


def test_first_run_creates_the_dataset(tmp_path):
    fake = FakeKaggle(["complete"], manifest=ok_manifest("run-1"),
                      fail={"datasets version": "404 Dataset not found"})  # fmt: skip
    _runner(fake).run(_job(), tmp_path)
    assert ["datasets", "create"] in [c[:2] for c in fake.calls]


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
