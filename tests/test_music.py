"""Phase 5 slice 1: music/generate.py (steps + manifest) and music/runner.py (own process)."""

from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path

import pytest

from music.generate import run, split_bpm
from music.runner import (
    MusicError,
    check_manifest,
    load_settings,
    make_track,
    pick_seed,
    used_pairs,
)
from tests.conftest import needs_ffmpeg
from tools.validate_config import DEFAULT_CONFIG, ROOT, load_yaml_text

SETTINGS = load_settings()
JOB = {"run_id": "r1", "prompt": "slow veena and flute, no vocals", "seed": 7,
       **{k: SETTINGS[k] for k in ("gen_seconds", "steps", "shift", "model", "offload_to_cpu",
                                   "offload_dit_to_cpu", "quantization", "speed",
                                   "target_lufs")}}  # fmt: skip


def fake_gpu():
    return {"name": "RTX 3050 Ti Laptop GPU", "vram_gb": 4.0}


def tone_generator(prompt, seed, seconds, out_dir):
    """Like ACE-Step: music, then a silent tail (the real model ends tracks in silence)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / f"gen-{seed}.wav"
    music = seconds - 2
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i",
         f"sine=frequency=262:sample_rate=48000:duration={music}", "-af",
         "volume=0.2,apad=pad_dur=2", str(p)],
        check=True, capture_output=True,
    )  # fmt: skip
    return p


# ---------------------------------------------------------------- generate.py steps


def test_settings_are_valid_and_planner_free():
    assert SETTINGS["model"] == "acestep-v15-turbo" and "lm" not in SETTINGS["model"]
    assert SETTINGS["gen_seconds"] >= 20  # ACE-Step's silent ending must fall after 15 s


def test_tempo_goes_to_its_own_setting():
    assert split_bpm("slow flute, 62 BPM, no vocals") == ("slow flute, no vocals", 62)
    assert split_bpm("slow flute, no vocals") == ("slow flute, no vocals", None)
    assert split_bpm("60 bpm, flute") == ("flute", 60)
    assert split_bpm("flute, 999 BPM") == ("flute, 999 BPM", None)  # outside ACE-Step's range


def test_mood_prompts_use_instruments_the_model_can_play():
    """Measured 2026-12-20: these came out as piano, guitar or bells."""
    styles = load_yaml_text((DEFAULT_CONFIG / "styles.yaml").read_text(encoding="utf-8"))
    weak = ("veena", "sitar", "tabla", "mridangam", "tanpura", "nadaswaram", "santoor", "bansuri")
    for mood, prompt in styles["music_moods"].items():
        assert not [w for w in weak if w in prompt.lower()], mood
        assert split_bpm(prompt)[1], mood
        assert "no vocals" in prompt, mood


def test_no_gpu_gives_failed_manifest(tmp_path):
    m = run({**JOB, "simulate": "no_gpu"}, tmp_path, gpu_check=fake_gpu)
    assert m["ok"] is False and m["failed_stage"] == "gpu"
    assert m["steps"] == {"job": "ok", "gpu": "failed", "music_gen": "skipped",
                          "audio_fx": "skipped", "validate": "skipped"}  # fmt: skip
    with pytest.raises(MusicError) as e:
        check_manifest(tmp_path, "r1")
    assert e.value.stage == "gpu" and "no GPU" in e.value.report


def test_real_gpu_check_without_torch_fails_cleanly(tmp_path):
    m = run(JOB, tmp_path, generate=lambda *a: None)  # main venv: no torch / no CUDA here
    assert m["failed_stage"] == "gpu" and (tmp_path / "manifest.json").is_file()


def test_music_error_retries_once_then_fails(tmp_path):
    m = run({**JOB, "simulate": "music_error"}, tmp_path, gpu_check=fake_gpu)
    assert m["failed_stage"] == "music_gen" and m["attempts"] == 2
    assert "simulated" in m["error"]


def test_out_of_memory_is_reported(tmp_path):
    m = run({**JOB, "simulate": "oom"}, tmp_path, gpu_check=fake_gpu)
    assert m["failed_stage"] == "music_gen" and "out of memory" in m["error"]


@needs_ffmpeg
def test_generator_crash_retries_with_next_seed(tmp_path):
    calls = []

    def flaky(prompt, seed, seconds, out_dir):
        calls.append(seed)
        if len(calls) == 1:
            raise RuntimeError("CUDA out of memory")
        return tone_generator(prompt, seed, seconds, out_dir)

    m = run(JOB, tmp_path, gpu_check=fake_gpu, generate=flaky)
    assert calls == [7, 8] and m["ok"] and m["seed"] == 8


@needs_ffmpeg
def test_success_writes_music_and_ok_manifest(tmp_path):
    m = run(JOB, tmp_path, gpu_check=fake_gpu, generate=tone_generator)
    assert m["ok"] is True, m
    assert all(v == "ok" for v in m["steps"].values())
    assert m["flags"]["loudness_lufs"] == pytest.approx(-14.0, abs=1.0)
    assert m["flags"]["duration_s"] >= 15 and m["flags"]["silence_in_short_s"] <= 1.0
    assert check_manifest(tmp_path, "r1")["output"] == "music.wav"


@needs_ffmpeg
def test_silence_inside_the_short_fails_validate(tmp_path):
    def early_end(prompt, seed, seconds, out_dir):  # music stops at 8 s, then silence
        out_dir.mkdir(parents=True, exist_ok=True)
        p = out_dir / "early.wav"
        subprocess.run(
            ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=262:sample_rate=48000:duration=8",
             "-af", f"volume=0.2,apad=whole_dur={seconds}", str(p)],
            check=True, capture_output=True,
        )  # fmt: skip
        return p

    m = run(JOB, tmp_path, gpu_check=fake_gpu, generate=early_end)
    assert m["failed_stage"] == "validate" and "not_silent" in m["error"]


def test_bad_job_json(tmp_path):
    m = run({"run_id": "r1", "prompt": "x"}, tmp_path, gpu_check=fake_gpu)
    assert m["failed_stage"] == "job" and "seed" in m["error"]


def test_manifest_for_another_run_is_rejected(tmp_path):
    run({**JOB, "simulate": "no_gpu"}, tmp_path, gpu_check=fake_gpu)
    with pytest.raises(MusicError) as e:
        check_manifest(tmp_path, "some-other-run")
    assert e.value.stage == "manifest"


# ---------------------------------------------------------------- runner (own process)

GEN = [sys.executable, str(Path(__file__).resolve().parents[1] / "music" / "generate.py")]


def test_runner_relays_events_and_reports_failure(tmp_path):
    events = []
    with pytest.raises(MusicError) as e:
        make_track("slow flute", 5, tmp_path, SETTINGS, "r2", on_event=events.append,
                   simulate="no_gpu", cmd=GEN)  # fmt: skip
    assert e.value.stage == "gpu"
    assert [(ev["stage"], ev["status"]) for ev in events] == [
        ("gpu_check", "running"),
        ("gpu_check", "failed"),
    ]
    job = json.loads((tmp_path / "job.json").read_text("utf-8"))
    assert job["prompt"] == "slow flute" and job["seed"] == 5 and job["model"] == SETTINGS["model"]


def test_runner_timeout_stops_the_process(tmp_path):
    slow = [sys.executable, "-c", "import time; print('loading', flush=True); time.sleep(30)"]
    with pytest.raises(MusicError) as e:
        make_track("x", 1, tmp_path, {**SETTINGS, "timeout_s": 1}, "r3", cmd=slow)
    assert e.value.stage == "timeout" and "loading" in e.value.report


def test_runner_crash_without_manifest_shows_last_lines(tmp_path):
    crash = [sys.executable, "-c", "import sys; print('Traceback: boom'); sys.exit(1)"]
    with pytest.raises(MusicError) as e:
        make_track("x", 1, tmp_path, SETTINGS, "r4", cmd=crash)
    assert e.value.stage == "manifest" and "boom" in e.value.report


def test_runner_never_reads_an_old_manifest(tmp_path):
    run({**JOB, "run_id": "r5", "simulate": "no_gpu"}, tmp_path, gpu_check=fake_gpu)
    quiet = [sys.executable, "-c", "pass"]
    with pytest.raises(MusicError) as e:
        make_track("x", 1, tmp_path, SETTINGS, "r5", cmd=quiet)
    assert e.value.stage == "manifest" and "no manifest" in e.value.detail


def test_missing_acestep_install_is_a_setup_error(tmp_path):
    with pytest.raises(MusicError) as e:
        make_track("x", 1, tmp_path, {**SETTINGS, "acestep_dir": str(tmp_path / "none")}, "r6")
    assert e.value.stage == "setup" and "music_setup.sh" in e.value.report


# ---------------------------------------------------------------- seeds (hard rule 8)


def test_used_pairs_cover_history_and_extra():
    history = [{"music": "p", "music_seed": 3, "status": "discarded"}, {"date": "x"}]
    assert used_pairs(history, [{"prompt": "q", "seed": 9}]) == {("p", 3), ("q", 9)}


def test_pick_seed_never_reuses_a_pair_or_its_retry():
    class Fixed(random.Random):
        def __init__(self, seq):
            super().__init__()
            self.seq = list(seq)

        def randint(self, a, b):
            return self.seq.pop(0)

    used = {("p", 10), ("p", 21)}
    assert pick_seed("p", used, Fixed([10, 20, 30])) == 30  # 10 used; 20's retry (21) used
    assert pick_seed("other", used, Fixed([10])) == 10  # another prompt may use seed 10


# ---------------------------------------------------------------- gate review fixes


def test_model_load_failure_is_not_retried(tmp_path):
    from music.generate import ModelLoadError

    calls = []

    def broken(prompt, seed, seconds, out_dir):
        calls.append(seed)
        raise ModelLoadError("ACE-Step could not load the model:\nmissing vae")

    m = run(JOB, tmp_path, gpu_check=fake_gpu, generate=broken)
    assert calls == [7] and m["attempts"] == 1 and m["failed_stage"] == "music_gen"
    assert m["error"].startswith("ACE-Step could not load the model")
    assert m["prompt"] == JOB["prompt"]


def test_runner_runs_the_child_offline(tmp_path):
    probe = [
        sys.executable,
        "-c",
        "import os; print('OFFLINE=' + os.environ.get('HF_HUB_OFFLINE', ''))",
    ]
    with pytest.raises(MusicError) as e:
        make_track("x", 1, tmp_path, SETTINGS, "r7", cmd=probe)
    assert "OFFLINE=1" in e.value.report  # a missing model file can never start a big download


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="PR_SET_PDEATHSIG is Linux")
def test_music_process_dies_with_the_agent(tmp_path):
    """A killed run must not leave ACE-Step holding the GPU."""
    parent = tmp_path / "parent.py"
    parent.write_text(
        "import os, subprocess, sys, time\n"
        "from music.runner import _die_with_parent\n"
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],\n"
        "                     start_new_session=True, preexec_fn=_die_with_parent(os.getpid()))\n"
        "print(p.pid, flush=True)\n"
        "time.sleep(60)\n",
        "utf-8",
    )
    proc = subprocess.Popen([sys.executable, str(parent)], stdout=subprocess.PIPE, text=True,
                            cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT)})  # fmt: skip
    child = int(proc.stdout.readline())
    proc.kill()
    proc.wait()

    def gone() -> bool:
        try:
            return Path(f"/proc/{child}/stat").read_text().split()[2] == "Z"
        except OSError:  # gone, or going (ESRCH)
            return True

    for _ in range(50):
        if gone():
            break
        time.sleep(0.1)
    assert gone()
