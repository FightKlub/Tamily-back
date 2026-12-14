"""Phase 6 slices 4-5: notebook step events relayed by the runner; refill runs report stages."""

from __future__ import annotations

import json

from agent.events import ListSink, Reporter, load_errors
from kaggle.music.main import run
from kaggle.run_job import Result, parse_events, relay_stage
from tests.test_kaggle_notebook import JOB, fake_gpu
from tests.test_pool import FakeRunner, _refill, bucket  # noqa: F401  (fixture)
from tests.test_run_job import FakeKaggle, _job, _runner, ok_manifest


def _ev(n, stage, status, **kw):
    ev = {"n": n, "stage": stage, "status": status, "t": 1765700000.0 + n, **kw}
    return "TAMILY_EVENT " + json.dumps(ev)


def test_parse_plain_and_kaggle_json_logs():
    plain = "\n".join(["noise", _ev(1, "gpu_check", "running"), "TAMILY_EVENT {broken",
                       _ev(2, "gpu_check", "done"), _ev(3, "x", "weird")])  # fmt: skip
    assert [(e["n"], e["status"]) for e in parse_events(plain)] == [(1, "running"), (2, "done")]
    kaggle_log = json.dumps([{"stream_name": "stdout", "time": 1.0, "data": line + "\n"}
                             for line in plain.splitlines()])  # fmt: skip
    assert parse_events(kaggle_log) == parse_events(plain)


def test_notebook_prints_one_event_per_step(tmp_path, capsys):
    run({**JOB, "simulate": "no_gpu"}, tmp_path, gpu_check=fake_gpu)
    evs = parse_events(capsys.readouterr().out)
    assert [(e["stage"], e["status"]) for e in evs] == [("gpu_check", "running"),
                                                         ("gpu_check", "failed")]  # fmt: skip
    assert "no GPU" in evs[1]["error"]


def test_batch_events_name_the_track():
    ev = {"n": 4, "stage": "music_gen", "status": "done", "track": "calm-aa"}
    assert relay_stage(ev) == "kaggle:music_gen:calm-aa"
    assert relay_stage({**ev, "track": None}) == "kaggle:music_gen"


class LoggingKaggle(FakeKaggle):
    """`kernels logs` shows the events so far; `kernels output` also writes the full log."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.log = [_ev(1, "gpu_check", "running"), _ev(2, "gpu_check", "done")]

    def __call__(self, args):
        if args[:2] == ["kernels", "logs"]:
            return Result(0, "\n".join(self.log), "")
        r = super().__call__(args)
        if args[:2] == ["kernels", "output"]:
            self.log += [
                _ev(3, "music_gen", "running"),
                _ev(4, "music_gen", "failed", error="CUDA out of memory"),
            ]
            from pathlib import Path

            out = Path(args[args.index("-p") + 1])
            (out / "tamily-gen.log").write_text(json.dumps(
                [{"stream_name": "stdout", "time": 0, "data": x + "\n"} for x in self.log]),
                encoding="utf-8")  # fmt: skip
        return r


def test_runner_relays_live_then_from_the_log_file_without_duplicates(tmp_path):
    fake = LoggingKaggle(["running", "running", "complete"], manifest=ok_manifest("run-1"))
    sink = ListSink()
    rep = Reporter(sink, "r", load_errors())
    job = _runner(fake)
    job.on_event = rep.relay
    job.run(_job(), tmp_path)
    got = [(e["stage"], e["status"]) for e in sink.events]
    assert got == [("kaggle:gpu_check", "running"), ("kaggle:gpu_check", "done"),
                   ("kaggle:music_gen", "running"), ("kaggle:music_gen", "failed")]  # fmt: skip
    assert all(e["group"] == "assets" for e in sink.events)
    assert [("started" in e, "ended" in e) for e in sink.events] == [
        (True, False),
        (False, True),
    ] * 2
    assert "GPU memory" in sink.events[-1]["cause"]  # errors.yaml "out of memory"


def test_refill_reports_collect_and_push(tmp_path, bucket):  # noqa: F811
    sink = ListSink()
    rep = Reporter(sink, "refill-x", load_errors())
    _refill(bucket, tmp_path, limit=2, job_runner=FakeRunner(late="queued"), wait=False,
            reporter=rep)  # fmt: skip
    _refill(bucket, tmp_path, job_runner=FakeRunner(late="queued"), wait=False, reporter=rep)
    got = [(e["stage"], e["status"]) for e in sink.events]
    assert got == [("collect", "running"), ("collect", "done"), ("push", "running"),
                   ("push", "done"), ("collect", "running"), ("collect", "done")]  # fmt: skip
    assert "pushed 2" in sink.events[3]["note"] and "still running" in sink.events[5]["note"]


def test_refill_failure_is_a_failed_stage(tmp_path, bucket):  # noqa: F811
    import pytest

    from kaggle.manifest import MusicJobError

    sink = ListSink()
    rep = Reporter(sink, "refill-x", load_errors())
    with pytest.raises(MusicJobError):
        _refill(bucket, tmp_path, limit=1, job_runner=FakeRunner(timeout=True), wait=False,
                reporter=rep)  # fmt: skip
    assert (sink.events[-1]["stage"], sink.events[-1]["status"]) == ("push", "failed")
