"""Phase 5 slice 6: static checks of the GitHub Actions workflows (hard rules + brief Phase 5:
concurrency lock, pinned SHA, secrets only from Actions secrets)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
import yaml

from agent.run import SIMULATIONS

WF = Path(__file__).resolve().parents[1] / ".github" / "workflows"
FILES = ["create.yml", "refill.yml"]
SECRETS = {"GEMINI_API_KEY", "KAGGLE_API_TOKEN", "SUPABASE_SECRET_KEY"}


def load(name):
    data = yaml.safe_load((WF / name).read_text(encoding="utf-8"))
    data["on"] = data.pop(True, data.get("on"))  # YAML 1.1 reads `on:` as True
    return data


def steps(wf):
    return [s for job in wf["jobs"].values() for s in job["steps"]]


@pytest.mark.parametrize("name", FILES)
def test_one_run_at_a_time_and_never_cancelled(name):
    c = load(name)["concurrency"]
    assert c["cancel-in-progress"] is False and c["group"].startswith("tamily-")


@pytest.mark.parametrize("name", FILES)
def test_checkout_is_pinned_to_the_dispatch_commit(name):
    co = [s for s in steps(load(name)) if s.get("uses", "").startswith("actions/checkout@")]
    assert co and all(s["with"]["ref"] == "${{ github.sha }}" for s in co)


@pytest.mark.parametrize("name", FILES)
def test_every_action_is_pinned_by_full_sha(name):
    for s in steps(load(name)):
        if "uses" in s:
            assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", s["uses"]), s["uses"]


@pytest.mark.parametrize("name", FILES)
def test_no_untrusted_triggers(name):
    assert set(load(name)["on"]) <= {"workflow_dispatch", "schedule"}


def test_minimal_permissions():
    assert load("create.yml")["permissions"] == {"contents": "write", "actions": "write"}
    assert load("refill.yml")["permissions"] == {"contents": "read"}


@pytest.mark.parametrize("name", FILES)
def test_secrets_only_through_env(name):
    text = (WF / name).read_text(encoding="utf-8")
    wf = load(name)
    for s in steps(wf):
        assert "secrets." not in s.get("run", ""), s.get("name")
        assert "inputs." not in s.get("run", ""), "inputs go through env (no script injection)"
    for m in re.finditer(r"\$\{\{\s*secrets\.(\w+)\s*\}\}", text):
        assert m[1] in SECRETS
        line = text[: m.start()].rsplit("\n", 1)[1]
        assert re.fullmatch(rf"\s+{m[1]}: ", line), f"{m[1]} must be an env value"
    assert "SUPABASE_URL: ${{ vars.SUPABASE_URL }}" in text


def test_nightly_refill_at_0230_ist():
    assert load("refill.yml")["on"]["schedule"] == [{"cron": "0 21 * * *"}]


def test_refill_never_waits_and_never_fails_on_kaggle():
    runs = " ".join(s.get("run", "") for s in steps(load("refill.yml")))
    assert "refill --no-wait --quiet" in runs and "tools.storage cleanup" in runs
    assert "agent.status_db cleanup" in runs  # Phase 6: status rows kept 30 days


def test_create_inputs_match_the_agent():
    inputs = load("create.yml")["on"]["workflow_dispatch"]["inputs"]
    assert inputs["mode"]["options"] == ["create", "rerender", "fresh"]
    assert inputs["simulate"]["options"] == ["none", *SIMULATIONS]
    runs = " ".join(s.get("run", "") for s in steps(load("create.yml")))
    assert "push_history.sh" in runs and "gh workflow run refill.yml" in runs
    assert "--force" not in runs and "push -f" not in runs


def test_helper_scripts_are_executable_in_git():
    out = subprocess.run(["git", "ls-files", "-s", "scripts/push_history.sh",
                          "scripts/config_hash.sh"], capture_output=True, text=True,
                         cwd=WF.parents[1]).stdout  # fmt: skip
    modes = [line.split()[0] for line in out.splitlines()]
    assert modes == ["100755", "100755"], out
