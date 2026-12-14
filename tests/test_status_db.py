"""Phase 6 slices 2-3: status store client, sink, heartbeat (fake HTTP; no real Supabase)."""

from __future__ import annotations

import io
import json
import time
import urllib.error

import pytest

from agent import status_db as sd
from agent.events import ListSink, Reporter, load_errors

KEY = "sb_secret_FAKEFAKEFAKE"


class FakeHTTP:
    def __init__(self, fail: int = 0):
        self.calls, self.fail = [], fail

    def __call__(self, req, timeout):
        self.calls.append((req.full_url, dict(req.header_items()), json.loads(req.data)))
        if self.fail:
            self.fail -= 1
            raise urllib.error.URLError("network down")
        name = req.full_url.rsplit("/", 1)[1]
        return io.BytesIO({"status_start_run": b"7", "status_event": b"1"}.get(name, b""))


def db(http):
    return sd.StatusDB(KEY, "https://x.supabase.co", opener=http)


def test_rpc_requests_are_exact():
    http = FakeHTTP()
    d = db(http)
    assert d.start_run("2099-01-01-1", "short", "2099-01-01", "create", "abc", None) == 7
    d.event(
        7,
        {
            "group": "build",
            "stage": "render",
            "status": "failed",
            "error": "x",
            "log_tail": "\n".join(str(i) for i in range(100)),
            "cause": "c",
            "fix": "f",
        },
    )
    d.beat(7)
    d.finish_run(7, "done", True)
    urls = [c[0] for c in http.calls]
    assert urls == [
        f"https://x.supabase.co/rest/v1/rpc/{n}"
        for n in ("status_start_run", "status_event", "status_beat", "status_finish_run")
    ]
    ev = http.calls[1][2]
    assert ev["p_stage"] == "render" and ev["p_cause"] == "c" and ev["p_fix"] == "f"
    assert ev["p_log_tail"].splitlines() == [str(i) for i in range(60, 100)]  # last 40 lines
    assert http.calls[0][1]["Apikey"] == KEY  # the key travels only in the header
    assert KEY not in repr(d)


def test_errors_never_show_the_key():
    def refuse(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 401, "no", {}, io.BytesIO(b"bad key"))

    with pytest.raises(sd.StatusError) as e:
        db(refuse).beat(1)
    assert KEY not in str(e.value) and "401" in str(e.value)


def test_sink_survives_an_outage_and_warns_once():
    http, warnings = FakeHTTP(fail=2), []
    sink = sd.SupabaseSink(db(http), 7, warn=warnings.append)
    for status in ("running", "done", "running"):
        sink.emit({"group": "plan", "stage": "director", "status": status})
    assert len(http.calls) == 3
    assert len(warnings) == 2 and "reachable again" in warnings[1]


def test_tee_keeps_the_file_copy():
    a, b = ListSink(), ListSink()
    sd.TeeSink(a, b).emit({"x": 1})
    assert a.events == b.events == [{"x": 1}]


def test_heartbeat_beats_until_stopped():
    http = FakeHTTP()
    with sd.Heartbeat(db(http), 7, every=0.05) as hb:
        time.sleep(0.3)
    n = hb.beats
    time.sleep(0.15)
    assert n >= 3 and hb.beats == n  # no beat after the stop
    assert all(c[2] == {"p_run_id": 7} for c in http.calls)


def test_actions_url():
    env = {"GITHUB_RUN_ID": "5", "GITHUB_REPOSITORY": "o/r"}
    assert sd.actions_url(env) == "https://github.com/o/r/actions/runs/5"
    assert sd.actions_url({}) is None


@pytest.mark.parametrize("entry", load_errors())
def test_every_known_error_gets_its_cause_and_fix(entry):
    sink = ListSink()
    rep = Reporter(sink, "r", load_errors())

    def boom(state):
        raise RuntimeError(f"something: {entry['match'].upper()} happened")

    with pytest.raises(RuntimeError):
        rep.wrap("build", "render", boom)({})
    failed = sink.events[-1]
    assert failed["status"] == "failed"
    assert (failed["cause"], failed["fix"]) == (entry["cause"], entry["fix"])


def test_fallback_note_is_explained_too():
    sink = ListSink()
    rep = Reporter(sink, "r", load_errors())
    rep.wrap(
        "build",
        "upload_text",
        lambda s: {"_status": "fallback", "_note": "Gemini HTTP 429 (simulated)"},
    )({})
    assert "rate limit" in sink.events[-1]["cause"]


def test_unknown_error_has_no_cause_but_a_log_tail():
    sink = ListSink()
    rep = Reporter(sink, "r", load_errors())

    def boom(state):
        raise RuntimeError("zzz unexpected")

    with pytest.raises(RuntimeError):
        rep.wrap("build", "render", boom)({})
    ev = sink.events[-1]
    assert "cause" not in ev and "zzz unexpected" in ev["log_tail"]
