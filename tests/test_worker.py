"""Phase 7 slice 1: the job worker (fake queue + fake commands)."""

from __future__ import annotations

import pytest

from agent import worker as wk
from agent.status_db import StatusError

JOB = {"id": 4, "entry_date": "2026-12-15", "mode": "create", "retry_from": None,
       "simulate": None, "run_key": "job-4"}  # fmt: skip


class FakeDB:
    def __init__(self, fail_finish=0):
        self.calls, self.fail = [], fail_finish

    def rpc(self, name, args):
        self.calls.append((name, args))
        if name == "job_finish" and self.fail:
            self.fail -= 1
            raise StatusError("offline")
        return []


class FakeShell:
    def __init__(self, fail=None, publish=True):
        self.cmds, self.envs, self.fail, self.publish = [], [], fail, publish

    def __call__(self, args, cwd, env=None):
        line = " ".join(args)
        self.cmds.append(line)
        self.envs.append(env)
        if args[:2] == ["git", "clone"]:
            (wk.Path(args[-1]) / ".git").mkdir(parents=True)
        if self.fail and self.fail in line:
            return 1
        if "agent.run" in args and self.publish:
            rows = wk.Path(args[args.index("--history-out") + 1])
            rows.parent.mkdir(parents=True, exist_ok=True)
            rows.write_text("[]", encoding="utf-8")
        return 0


def _worker(tmp_path, sh, db=None):
    return wk.Worker(db or FakeDB(), home=tmp_path / "w", run=sh, env={"VIRTUAL_ENV": "x"})


def _finished(w):
    return [a for n, a in w.db.calls if n == "job_finish"]


@pytest.mark.parametrize("stage,mode,expected", [
    (None, "create", "create"), (None, "fresh", "fresh"), (None, "rerender", "rerender"),
    ("render", "create", "rerender"), ("critic", "fresh", "rerender"),
    ("publish", "create", "rerender"), ("director", "create", "create"),
    ("asset_resolver", "fresh", "fresh"), ("kaggle:music_gen", "create", "create"),
])  # fmt: skip
def test_retry_stage_to_mode(stage, mode, expected):
    assert wk.job_mode({"mode": mode, "retry_from": stage}) == expected


def test_job_runs_newest_main_then_pushes_history_then_refills(tmp_path):
    sh = FakeShell()
    w = _worker(tmp_path, sh)
    assert w.handle(JOB) == "done"
    order = ["git clone", "git fetch", "git checkout", "uv sync", "tools.validate_config",
             "agent.run", "push_history.sh", "kaggle.pool refill"]  # fmt: skip
    at = [next(i for i, c in enumerate(sh.cmds) if o in c) for o in order]
    assert at == sorted(at)
    run = next(c for c in sh.cmds if "agent.run" in c)
    assert "--run-key job-4" in run and "--date 2026-12-15" in run and "--mode create" in run
    assert "--test" not in " ".join(sh.cmds) and "trial" not in " ".join(sh.cmds)
    assert all("VIRTUAL_ENV" not in e for e in sh.envs)
    assert _finished(w) == [{"p_id": 4, "p_state": "done", "p_error": None}]


def test_trial_entry_never_uses_the_real_config(tmp_path):
    sh = FakeShell()
    _worker(tmp_path, sh).handle({**JOB, "entry_date": wk.TRIAL_DATE, "simulate": "llm_429"})
    run = next(c for c in sh.cmds if "agent.run" in c)
    assert "trial-config" in run and "--simulate llm_429" in run
    assert next(c for c in sh.cmds if "push_history" in c).endswith("--test")


@pytest.mark.parametrize("fail,text", [
    ("agent.run", "problem card"), ("git fetch", "git fetch failed"),
    ("validate_config", "config check failed"), ("push_history", "The Short is ready, but"),
])  # fmt: skip
def test_failures_close_the_job_with_a_reason(tmp_path, fail, text):
    w = _worker(tmp_path, FakeShell(fail=fail))
    assert w.handle(JOB) == "failed"
    assert text in _finished(w)[0]["p_error"]


def test_failed_run_pushes_no_history_and_rerender_needs_no_refill(tmp_path):
    sh = FakeShell(fail="agent.run")
    _worker(tmp_path, sh).handle({**JOB, "mode": "rerender"})
    assert not any("push_history" in c or "refill" in c for c in sh.cmds)


def test_unpublished_run_is_not_done(tmp_path):
    assert _worker(tmp_path, FakeShell(publish=False)).handle(JOB) == "failed"


def test_closing_a_job_is_retried(tmp_path):
    w = _worker(tmp_path, FakeShell(), FakeDB(fail_finish=2))
    w.finish(JOB, "done", None, sleep=lambda s: None)
    assert len(_finished(w)) == 3
