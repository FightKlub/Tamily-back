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

### Added 2026-12-12 — option A (music made ahead of time), owner decided; see decisions.md
6. **Batch notebook:** one Kaggle run makes several tracks (one job holds a list of tracks), so the
   ~1–1.5 min start-up and any queue wait are paid once per refill, not per track. Output: one
   `music_<track_id>.wav` + one manifest entry per track; one bad track doesn't fail the others.
   Tests with the fake generator.
7. **Pool planner `kaggle/pool.py`:** given the current stock per mood (a local JSON file in this
   phase; the Supabase bucket in Phase 3), build the refill job for whatever is missing to reach
   2 per mood; prompt from `styles.yaml` `music_moods` + a fresh seed; never a prompt+seed pair
   already in `history.json`. Tests.
8. **Real batch run on Kaggle** when the GPU queue is free (e.g. early morning UTC): fill the pool
   once (12 tracks), re-test the read-only-weights fix, and one `simulate: music_error` track.
   Measure: queue wait, start-up, seconds per track, GPU minutes. Owner listens to a few.
- Later phases: Phase 3 stores the pool in the Supabase bucket; Phase 4's asset resolver takes an
  unused track of the quote's mood, else a live Kaggle run; Phase 5 adds the nightly schedule and
  the refill-after-Create run.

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
- 2026-12-12 slice 5 attempt 1: Kaggle CLI 2.2.5 installed (`uv tool install kaggle --with six`),
  token in `~/.kaggle/access_token` (local only), user `jeomerichard` confirmed. Weights notebook v1
  pushed → ERROR after ~280 s: no internet in the kernel (DNS fails for pypi.org and huggingface.co)
  although metadata sets `enable_internet: true` → account likely not phone-verified (Kaggle needs
  it for internet + GPU). Waiting on the owner to verify the phone, then re-push.
- Attempt 2 (after phone verification): weights v2 COMPLETE in ~130 s, 10.1 GB. Real job 01 failed
  at job_upload: Kaggle API v1 answers **403** (not 404) for a not-yet-existing dataset → fixed
  `run_job.upload_job` to fall back to `datasets create` on 403 + test. Real job 02: dataset ready,
  kernel pushed 06:06 UTC, **QUEUED for the whole 30 min** → timeout event worked. Bug: the timeout
  text says "the run was stopped" but the Kaggle kernel is not cancelled (still queued) → fix before
  the gate (cancel the kernel, or change the text). Open: why no T4 starts (owner checking GPU quota).
- Attempt 3: job 03 queued 30 min again → timeout. Isolated with a tiny `tamily-gputest` kernel
  (nvidia-smi, T4): plain GPU → COMPLETE in ~25 s; + internet → ~45 s; + `tamily-weights` kernel
  source → runs, weights at `/kaggle/input/tamily-weights/checkpoints`; **+ private dataset
  `tamily-job` → QUEUED indefinitely.** Cause = the job dataset as a GPU kernel input. Also learned:
  max 2 concurrent batch GPU sessions per account; `kaggle kernels` CLI has no cancel command.
  Brief §7.1 says job.json goes via a dataset version → change needs the owner's OK (asked).
- Attempt 4 (job embedded in code, owner OK): `tamily-music` still queued even without the dataset;
  the identical code under a fresh slug started at once → `music_kernel` renamed to **`tamily-gen`**
  (the old slug seems stuck after the dataset runs). Then fixed in turn: ACE-Step imported before
  install; Kaggle is **Python 3.13** but ace-step says `<3.13` and pins its own torch → no
  `pip install -e`, repo on sys.path + only the libraries generation imports (`ACESTEP_DEPS`), Kaggle's
  torch kept; failed install no longer hidden by the retry. **Job 06: real ACE-Step music on the T4**
  (fp16), gen 139 s, total 221 s, 20.13 s, −14.1 LUFS; flagged `not_silent` only because the piece
  ends naturally at 16.35 s → silence now counted only inside the first 15 s (`silence_in_short_s`);
  job 06 passes under the new rule. Weights cache not found (ACE-Step downloaded 10 GB itself) →
  `find_weights()` searches several mount depths and logs the path. Also: `kaggle kernels logs -f`
  streams live logs. WSL tests must use `scripts/wsl-test.sh` (own venv), never plain `uv run`.
- Job 07: cached weights found at `/kaggle/input/notebooks/<user>/tamily-weights/checkpoints`, but
  ACE-Step rewrites model code files on load and inputs are read-only → `writable_mirror()` (small
  files copied, large weights symlinked into /kaggle/tmp/checkpoints); `initialize_service` errors
  now raised instead of swallowed. Push retried on dropped connections. WSL 88 passed.
- 15:50 UTC: job 08 AND the input-free `tamily-gputest` (ran in 25 s at 07:00) both QUEUED → the
  queueing is probably Kaggle's free T4 queue being busy (or cancelled sessions holding the 2 GPU
  slots), **not** proven to be the job dataset / slug. The embedded-job change stays (simpler, no
  upload wait). Open: how often/long the T4 queue blocks — matters for the 30-min timeout and for
  whether Kaggle is reliable enough for one Short a day.
- Note: our folder is called `kaggle/`, the same as the PyPI `kaggle` package. We only call the
  `kaggle` CLI as a separate program, so there's no clash locally; to recheck in the Phase 5
  workflow.

### Progress — option A slices (2026-12-12, evening)
- Slice 6 done: `run_batch()` in the notebook (one GPU check, a folder + manifest per track,
  `batch.json` summary, a bad track never stops the others, unsafe track ids refused);
  `make_batch()`, `check_batch()`, `MusicJob.run_batch()` (good tracks + failures; error only if
  none came out). Single live track (`run`) unchanged.
- Slice 7 done: `kaggle/pool.py` — `plan_refill` (missing per mood, emptiest first, round-robin,
  `--limit`), unique track ids, never a prompt+seed pair from the pool or `history.json`; `take`,
  `add_tracks`, `refill` (one batch), CLI `status` / `refill`. `pool_per_mood: 2` in kaggle.yaml;
  history schema gains optional `music_seed`, `music_track`.
- Tests: WSL **106 passed**; Windows 69 passed + 37 skipped by design; ruff clean; config OK.
- Docs: brief (⟨owner update 2026-12-12⟩), CLAUDE.md, decisions.md, diagrams .md updated. SVGs
  not re-rendered (npx was blocked in this session) → marked outdated.
- Next: slice 8 real batch on Kaggle when the queue is free:
  `uv run python -m kaggle.pool refill --dir runs/pool --limit 3 --simulate music_error`, then a
  full refill. Open question for the owner: history uniqueness of the music prompt (below).

### Progress — 2026-12-13
- Last night's batch never ran (queued; laptop lost connection) → status checks now tolerate
  ~5 min of errors (`STATUS_RETRIES = 10`).
- **Slice 8, first real batch (09:28 UTC, started at once):** calm + proud made and added to the
  pool (20.13 s, −14.2 / −14.6 LUFS, 0 s silence in the first 15 s); the forced `music_error`
  track (sad) failed alone and was reported → forced-failure acceptance covered on real Kaggle.
  20 min total: **18 min loading the model from the attached weights input**, generation only
  ~3–6 s per track → weights source dropped (decisions.md 2026-12-13); ACE-Step downloads itself.
- Full refill (10 tracks) pushed 09:49 → **queued 30 min → timeout** (the wait option A hides).
  Added: a timed-out batch is saved as `pending.json`; the next refill collects it if Kaggle ran
  it later, and never pushes a second batch while one is still queued (2 GPU slots).
  Tests: WSL 109 passed; Windows 72 passed + 37 skipped.
- Pool now: calm 1/2, proud 1/2, others 0/2; the 10-track batch is pending on Kaggle.

- 13:42 UTC: the 09:49 batch was still QUEUED after ~4 h; a **fresh push started at once** and
  finished in 208 s: **9/10 tracks** (first track 144 s incl. model download+load, then ~2.8 s
  each). → A pending batch still queued at the next refill is treated as stuck and replaced
  (only a RUNNING one is waited for); cancelled/errored ones are dropped.
- 1 track failed loudness (−15.1 LUFS): linear loudnorm cannot add gain past the true-peak cap on
  plucked/peaky tracks → `_correct_loudness()` adds the missing gain with a soft limiter (≤3
  rounds). New test with a spiky tone (was −18.1, now within ±0.5); the real failed track now
  −14.4. WSL 112 passed. Pool: 11/12 (reflective 1/2) → final refill running.

- Final refill: reflective made (−14.3 LUFS, loudness fix live on Kaggle), started at once,
  222 s end to end. **Pool full: 12/12 (2 per mood).** Waiting on: owner listens; owner answers on
  prompt+seed uniqueness; then `/phase-gate 2`.

- Owner listened: "good". Owner: uniqueness = prompt + seed (brief + decisions updated).

## Gate result
**2026-12-13 — `/phase-gate 2`: PASS** (all acceptance tests passed; one post-review change not yet run on Kaggle, see last line)

| Acceptance test | Result |
|---|---|
| Manual run → 15 s processed music at −14 LUFS | **pass** — 12 real Kaggle pool tracks: 20.13 s each, −13.9 … −15.0 LUFS (two at −15.0, made before the loudness fix, rounded edge), no silence before 15 s; verifier measured all 12 with ffprobe / ebur128 / silencedetect |
| Owner listens | **pass** — owner: "good" (2026-12-13) |
| Forced failures (no GPU, music error) → correct manifest flags | **pass** — local tests (no GPU, music error, batch) + real Kaggle batch: `sad-b2273317` ok=false, failed_stage music_gen, audio_fx/validate skipped; other tracks ok |
| Timeout stops the run with a problem report | **pass** — `test_timeout_stops_with_problem_report`; also seen live several times with the right message |
| Lint / config / suites | **pass** — ruff clean; config OK; verifier: WSL 113, Windows 75 + 38 skipped |

Reviewer: **no blocking findings**; hard rules intact. Should-fix items fixed after review (tests
added): actual seed (seed+1 retry) recorded in the pool; first status poll waits one interval
(stale "complete"); `pending.json` written before the push (any later failure keeps the batch),
removed on success or on a finished-but-empty batch (`BatchEmptyError`); a track is never added
twice; any exception in audio FX/validate or inside one batch track is contained (batch.json still
written); CLI timeout → result, not crash; ACE-Step pinned to commit `ca1e85f` (fetched by SHA);
HTTP 50x matched precisely; build assert → error; FFmpeg e-notation parsed; loudness boost capped at
12 dB. Docs: unused weights notebook marked, diagram/brief/kaggle.yaml corrected. Not done (noted):
pinning the pip versions of `ACESTEP_DEPS` (needs one run to record the versions Kaggle resolves);
push-retry could in rare cases push twice after a dropped-but-delivered push.
After fixes: WSL **121 passed**, Windows 83 passed + 38 skipped, ruff clean.
Confirmation run with the pinned ACE-Step commit: pushed twice (14:00, 14:34 UTC), **both stayed
QUEUED** (Kaggle queue) → the SHA-fetch install is unit-tested only; it gets its first real run at
the next pool refill. If that fails at `music_gen` with a git error, revert to `--depth 1` clone.
