"""Phase 2: the notebook's steps and forced failures (no GPU, music error), run locally."""

from __future__ import annotations

import json
import py_compile
import subprocess

import pytest

from kaggle.build_kernel import CODE_FILE, build, build_source, build_weights, kernel_metadata
from kaggle.manifest import MusicJobError, check_manifest
from kaggle.music.main import run
from kaggle.settings import KaggleSettings
from tests.conftest import needs_ffmpeg

S = KaggleSettings(username="tamilyowner")
JOB = {"run_id": "r1", "music_prompt": "slow veena and flute, no vocals", "seed": 7,
       "gen_seconds": 18, "speed": 0.9, "target_lufs": -14.0}  # fmt: skip


def fake_gpu():
    return {"name": "Tesla T4", "vram_gb": 15.8}


def tone_generator(prompt, seed, seconds, out_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / f"gen-{seed}.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i",
         f"sine=frequency=262:sample_rate=44100:duration={seconds}", "-af", "volume=0.2", str(p)],
        check=True, capture_output=True,
    )  # fmt: skip
    return p


def test_built_kernel_is_one_valid_script(tmp_path):
    out = build(tmp_path / "k", S)
    py_compile.compile(str(out / CODE_FILE), doraise=True)
    src = build_source()
    assert src.count("from __future__ import annotations") == 1
    assert "def process(" in src and "def run(" in src
    meta = json.loads((out / "kernel-metadata.json").read_text("utf-8"))
    assert meta == kernel_metadata(S)
    assert meta["enable_gpu"] == "true" and meta["is_private"] == "true"
    assert meta["dataset_sources"] == ["tamilyowner/tamily-job"]


def test_no_gpu_gives_failed_manifest(tmp_path):
    m = run({**JOB, "simulate": "no_gpu"}, tmp_path, gpu_check=fake_gpu)
    assert m["ok"] is False and m["failed_stage"] == "gpu"
    assert m["steps"] == {"job": "ok", "gpu": "failed", "music_gen": "skipped",
                          "audio_fx": "skipped", "validate": "skipped"}  # fmt: skip
    with pytest.raises(MusicJobError) as e:
        check_manifest(tmp_path, "r1")
    assert e.value.stage == "gpu"


def test_real_gpu_check_without_cuda_fails_cleanly(tmp_path):
    m = run(JOB, tmp_path)  # this machine has no CUDA (or no torch)
    assert m["failed_stage"] == "gpu"
    assert (tmp_path / "manifest.json").is_file()


def test_music_error_retries_once_then_fails(tmp_path):
    m = run({**JOB, "simulate": "music_error"}, tmp_path, gpu_check=fake_gpu)
    assert m["failed_stage"] == "music_gen" and m["attempts"] == 2
    assert "simulated" in m["error"]


def test_generator_crash_retries_with_next_seed(tmp_path):
    calls = []

    def flaky(prompt, seed, seconds, out_dir):
        calls.append(seed)
        if len(calls) == 1:
            raise RuntimeError("CUDA out of memory")
        return tone_generator(prompt, seed, seconds, out_dir)

    if not __import__("shutil").which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    m = run(JOB, tmp_path, gpu_check=fake_gpu, generate=flaky)
    assert calls == [7, 8] and m["ok"] and m["seed"] == 8


@needs_ffmpeg
def test_success_writes_music_and_ok_manifest(tmp_path):
    m = run(JOB, tmp_path, gpu_check=fake_gpu, generate=tone_generator)
    assert m["ok"] is True, m
    assert all(v == "ok" for v in m["steps"].values())
    assert m["flags"]["loudness_lufs"] == pytest.approx(-14.0, abs=1.0)
    assert m["flags"]["duration_s"] >= 15
    assert check_manifest(tmp_path, "r1") == tmp_path / "music.wav"


def test_bad_job_json(tmp_path):
    m = run({"run_id": "r1"}, tmp_path, gpu_check=fake_gpu)
    assert m["failed_stage"] == "job"


def test_manifest_for_another_run_is_rejected(tmp_path):
    run({**JOB, "simulate": "no_gpu"}, tmp_path)
    with pytest.raises(MusicJobError) as e:
        check_manifest(tmp_path, "some-other-run")
    assert e.value.stage == "manifest"


def test_weights_notebook_builds(tmp_path):
    out = build_weights(tmp_path / "w", S)
    py_compile.compile(str(out / "tamily_weights.py"), doraise=True)
    meta = json.loads((out / "kernel-metadata.json").read_text("utf-8"))
    assert meta["id"] == "tamilyowner/tamily-weights" and meta["enable_gpu"] == "false"
