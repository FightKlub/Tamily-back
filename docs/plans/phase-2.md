# Phase 2 — Kaggle music generator

Status: **in progress** (2026-12-12; the owner said "do it")

## Goal
A Kaggle notebook (free T4) turns `job.json` into one processed ~20 s WAV (ACE-Step 1.5 turbo,
no planner) plus a `manifest.json` with pass/fail flags. Actions-side scripts upload `job.json`,
push the notebook, poll it with a 30-minute timeout, download the output and check the manifest.

**Out of scope:** saving music to Supabase Storage (Phase 3), the Actions workflow itself (Phase 5),
status events from inside Kaggle (Phase 6).

## Design
- `kaggle/music/` is the notebook source: `main.py` (steps below) and `kernel-metadata.json`
  (GPU on, internet on, private, sources = the job dataset + the weights notebook output).
  `kaggle/build_kernel.py` combines `tools/audiofx.py` and `kaggle/music/main.py` into one file,
  because a Kaggle script kernel is a single file.
- `kaggle/weights/`: a one-time notebook that downloads the ACE-Step turbo weights into its
  output. Its output is then attached as a source, so no run downloads 10 GB again.
- `kaggle/jobs.py`: builds `job.json` (`run_id`, prompt, seed, `gen_seconds` 18, speed 0.9,
  target −14 LUFS, optional `simulate` for forced-failure tests).
- `kaggle/run_job.py`: writes `job.json`, then `kaggle datasets version`, waits until the
  dataset is ready, then `kaggle kernels push`, then `kaggle kernels status` every 30 s up to
  30 min, then `kaggle kernels output`, then the manifest check. Every failure (manifest failed or
  missing, timeout, CLI error) gives a `MusicJobError(stage, report)`. **An old track is never
  reused.** The Kaggle CLI is behind one small runner, so tests use a fake.
- `tools/audiofx.py`: FFmpeg slow-down (`asetrate` 0.9 → resample), reverb (`aecho`), low-pass,
  two-pass `loudnorm` to −14 LUFS; `validate()` checks length, silence and loudness and returns
  the flags. It is shared by the notebook and the tests.

### Notebook steps (brief §7.2)
| Step | Detail | On failure |
|---|---|---|
| Read job.json | prompt, seed, durations | failed manifest |
| GPU check | `torch.cuda.is_available()`, VRAM | failed manifest (`gpu`), exit |
| Music gen | ACE-Step 1.5 turbo, 18 s, planner off | retry once (new seed + 1), then failed manifest (`music_gen`) |
| Audio FX | 0.9×, reverb, low-pass, −14 LUFS | failed manifest (`audio_fx`) |
| Validate | length ≥ 15 s, no long silence, loudness −14 ± 1 | flags in the manifest |
| Write outputs | `music.wav`, `manifest.json` | — |

## Slices
1. `tools/audiofx.py` + tests (WSL): a sine tone becomes a ~20 s file at −14 ± 1 LUFS; a silent
   input gets the silence flag; a short input gets the length flag.
2. Manifest schema `config/schemas/manifest.schema.json` + `kaggle/manifest.py` check + tests.
3. Notebook `kaggle/music/main.py` with a replaceable generator, plus `build_kernel.py`. Tests: the
   built file compiles; run locally without a GPU → `gpu` failed manifest; `simulate: music_error`
   → retried once, then a `music_gen` failed manifest; a fake generator → success manifest + WAV.
4. `kaggle/jobs.py` + `kaggle/run_job.py` with a fake CLI. Tests: success path; failed manifest;
   missing manifest; timeout → problem report; prompts never name an artist (deny-list).
5. **Real run on Kaggle** (needs the Kaggle MCP in a new session, or the owner's token): push the
   weights notebook once, then one real 18 s job. Measure time and GPU minutes; the owner listens.

## Acceptance tests (brief Phase 2, verbatim)
| Brief test | How checked |
|---|---|
| "manual run → 15 s processed music at −14 LUFS" | Slice 5 real run: manifest `loudness_lufs` −14 ± 1, length ≥ 15 s; `ffmpeg ebur128` on the downloaded WAV; **owner listens** |
| "forced failures (no GPU, music error) give correct manifest flags" | `tests/test_kaggle_notebook.py` (local) + one real Kaggle run with `simulate: music_error` |
| "timeout stops the run with a problem report" | `tests/test_run_job.py::test_timeout_*` (fake CLI, short timeout) |

## Risks and fallbacks
- ACE-Step on a T4 is unconfirmed (fp16, offload, install with Kaggle's torch) → the first real
  run is the test. Fallbacks: CPU offload on, `pt` backend, shorter steps; worst case ACE-Step v1
  (Apache-2.0); ask the owner first.
- Kaggle T4 shows up as "T4 ×2"; we use one GPU. The P100 is reportedly retired.
- GPU queue time is unknown, which is why the 30-min timeout includes queueing.
- About 30 GPU h/week free; one Short should take a few minutes, measured in slice 5.

## Secrets needed
- `KAGGLE_API_TOKEN` → GitHub → Tamily-back → Settings → Secrets and variables → Actions → New
  repository secret (used from Phase 5). Never in the repo or chat.
- Kaggle username (not a secret) → `config/kaggle.yaml`.

## Progress (2026-12-12)
- Slices 1–4 done: `tools/audiofx.py`, manifest schema + `kaggle/manifest.py`, the notebook
  `kaggle/music/main.py` + `kaggle/build_kernel.py` (music + weights notebooks), `kaggle/jobs.py`,
  `kaggle/run_job.py`, `config/kaggle.yaml` (+ schema). WSL: **78 passed, 0 skipped**; Windows 46
  passed + 32 skipped (ffmpeg/raqm tests skip on Windows by design); ruff clean.
- Slice 5 (real Kaggle run) waiting on: the owner's Kaggle username in `config/kaggle.yaml`,
  and a session where the Kaggle MCP (or the owner's token) can push notebooks.
- Note: our folder is called `kaggle/`, the same as the PyPI `kaggle` package. We only call the
  `kaggle` CLI as a separate program, so there's no clash locally; to recheck in the Phase 5
  workflow.

## Gate result
_(empty — filled by `/phase-gate 2`)_
