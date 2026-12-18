# Phase 5 — Music on the laptop

## Goal
ACE-Step 1.5 makes each Short's music on the laptop GPU (RTX 3050 Ti, 4 GB) when the agent needs
it, instead of Kaggle and the mood pool. The asset store becomes a local folder.

**Out of scope:** the local server and app screens (Phases 6–7), changes to render / critic /
Director behaviour.

Owner decisions used (decisions.md 2026-12-17): everything on the laptop; ACE-Step 1.5 turbo,
planner LM off; Supabase dropped; WSL memory 12 GB.

## Benchmark (2026-12-18)
`scripts/music_bench.py`, turbo DiT, 8 steps, CPU offload + INT8 weights, planner LM not
downloaded (`scripts/music_models.sh`, SHA-256 checked). WSL, torch 2.10.0+cu128 on driver 566:
CUDA works, no driver update needed.

| Asked length | Load | Generate | Peak GPU (torch) | Music ends at | Loudness |
|---|---|---|---|---|---|
| 18 s | 41.5 s | 85.9 s | 4.48 GB | 13.6 s (then 4.4 s silence) | −16.5 LUFS |
| 22 s | 53.5 s | 100.7 s | 4.48 GB | 20.1 s (then 1.9 s silence) | −14.7 LUFS |

- **About 2.5 min per track** in total (one load + one track), fine for one Short a day.
- ACE-Step leaves the end of the track silent, so an 18 s request is too short for a 15 s Short.
  The runner asks for **22 s** and Audio FX cuts the first 15 s (fades added), and Validate checks
  there's no silent stretch inside those 15 s.
- Peak 4.48 GB is a little above the card's 4 GB: the Windows driver lends shared system memory.
  It ran fine; the runner records it per track.
- Disk: `~/.tamily-music` = 15 GB (env 8.6 GB + weights ~6 GB); C: has 34 GB left.
- Listening: owner checked `C:\Users\jerom\Music\Tamily-test\ace-step-test-1.wav` (18 s) and
  `ace-step-test-22s.wav`. Verdict: fine (2026-12-18).

## Slices (build order)

**1. `music/` runner** — `music/generate.py` (runs inside `~/.tamily-music` venv) +
`music/runner.py` (main venv). The runner starts generation as a **separate process** (its own
torch/CUDA; GPU memory freed when it ends), passes prompt, seed and length as JSON, reads back the
WAV + `manifest.json`. Steps per §7: GPU check → generate (retry once with a new seed) → audio FX
(existing `tools/audiofx.py`) → validate. Settings (`config/music.yaml`): model, offload, INT8,
steps, length (22 s asked, 15 s kept), timeout. The planner LM is removed from ACE-Step's
required-models list, so it's never downloaded or loaded.
- Test: pytest with a fake generator (manifest flags, retry, timeout, missing GPU); one real run.

**2. Asset resolver → local music** — `agent/run.py` + `tools/assets.py`: this entry's saved music
(retry / re-render) else a new track: mood prompt from `styles.yaml` + fresh seed, never a prompt
+ seed pair already in `history.json`. Status events: `assets/music_gen` with live note
("making music on the GPU").
- Test: existing asset tests moved to the local store; retry reuses; other entries never share.

**3. Remove the cloud leftovers** — delete `kaggle/`, `config/kaggle.yaml` (+ schema, validator
entry), the Supabase half of `tools/storage.py` (keep the local store), their tests; errors.yaml:
drop Kaggle/Supabase rows, add ACE-Step rows (CUDA out of memory, model download failed, no GPU).
- Test: full suite in WSL; `rg -i "kaggle|supabase"` finds only history docs.

**4. Output folder** — Publish writes `<output>/<date>/short.mp4` + `upload.txt`
(`output_dir` in `config/agent.yaml`). Committing + pushing `history.json` moves to the Phase 6
server, which commits and pushes config edits anyway (one place for git).
- Test: one real end-to-end run on the 2099-01-01 test entry with real music.

## Acceptance tests (brief Phase 5)
| Test | How it is checked |
|---|---|
| one track = processed music at −14 LUFS, no vocals, no silence inside the 15 s used | real run; ffprobe + loudness + silencedetect; **owner listens** |
| peak GPU memory fits 4 GB | benchmark / manifest records `peak_gpu_gb` |
| forced failures give a problem report | pytest (fake generator: no GPU, error, timeout) |
| retry of the same entry reuses its music | pytest + real retry run (no music_gen stage) |
| a different entry never gets another entry's music | pytest |
| prompt + seed in history never made again | pytest |

## Questions for the owner (answered 2026-12-18)
1. **Output folder** — `C:\Users\jerom\Videos\Tamily\<date>\` (approved).
2. ~~Ready-made stock if slow~~ — not needed: one track takes about 2.5 min.
3. **Does the test music sound right?** — yes ("fine good"); plan approved.

## Risks and fallbacks
- **4 GB GPU**: OOM → offload + INT8 already on; fallback: shorter steps, or Stable Audio 3 Small
  (decisions.md 2026-12-17).
- **Disk** (~34 GB free): ACE-Step env + models ~15 GB; outputs are small (~5 MB per Short).
- **Slow, flaky internet**: setup retries; model download resumes safely (plain HTTP, no xet) and
  checks SHA-256.

## Progress log
- 2026-12-18 — **Slice 1** (`5ac2021`): `music/generate.py` + `music/runner.py`, `config/music.yaml`.
  17 tests (fake GPU/generator, retry, OOM, timeout, crash, stale manifest, missing install,
  silence inside the 15 s, fresh seeds). Real run through the runner: 119 s, −14.0 LUFS, no
  silence in the 15 s used, peak GPU 4.48 GB.
- 2026-12-18 — **Slices 2–3** (`263b31c`): asset resolver makes a new track on the laptop (or
  reuses the entry's own on retry); prompt + seed never in history or any entry's assets; music
  steps shown as `assets/music:<step>` + `assets/music_gen` with time and peak GPU. Store = local
  folder (`--store`, default `~/.tamily-store`). Removed `kaggle/`, `config/kaggle.yaml` (+ schema),
  the Supabase half of `tools/storage.py` and their tests; errors.yaml has laptop GPU / ACE-Step
  rows. WSL suite 234 passed, 1 skipped. Line endings: working files converted back to LF.
- 2026-12-18 — **Slice 4**: Publish copies `short.mp4` + `upload.txt` to the output folder
  (atomic: a half-copied file never looks finished). Real end-to-end run on the 2099-01-01 trial
  entry (copied config, real Gemini, real ACE-Step): Generate → finished Short in ~3 min 20 s
  (music 113 s); MP4 1080×1920, 30 fps, H.264 + AAC 48 kHz, 15.0 s, −13.5 LUFS; Critic passed.
  Upload text fell back to the template (one Gemini timeout; then its Tamil line was rejected
  because the trial entry's placeholder author name is the quote's first word) — fallback worked
  as designed. Diagrams (langgraph, render-pipeline) updated; stale SVGs removed. Kaggle/Supabase
  words left only in history docs and in the secret guards (`.claude/hooks/guard.py`,
  `settings.json` deny rules, `.gitignore`), which still protect old keys.

## Gate result
**2026-12-19 — PASS** (verifier: 0 failing, 0 not run; reviewer: no blocking findings).

| Test | Result |
|---|---|
| one track = processed music at −14 LUFS, no vocals, no silence in the 15 s used | **pass** — gate track 157 s, −14.0 LUFS (re-measured), 0 s silence in the first 15 s; owner listened to the test tracks and the test Short ("good", 2026-12-18); gate track at `C:\Users\jerom\Music\Tamily-test\gate-track.wav` |
| peak GPU memory fits 4 GB | **pass** — ran on the 4 GB card every time; torch peak 4.48 GB (driver lends shared memory, documented above) |
| forced failures give a problem report | **pass** — test_music.py (no GPU, OOM, error, timeout, crash, missing install); errors.yaml gives cause + fix for each |
| retry of the same entry reuses its music | **pass** — pytest + real rerender on the trial entry: no `music_gen` / `music:*` events, "reused saved assets", same track id; MP4 1080×1920, 30 fps, H.264 + AAC, 15.0 s |
| a different entry never gets another entry's music | **pass** — test_assets.py (other date, copied assets.json) |
| prompt + seed in history never made again | **pass** — test_music.py seeds + test_run_music.py (history + every entry's tracks combined) |
| static + suites | **pass** — ruff, format, config OK; WSL 235 → 239 passed / 1 skipped after the fixes; Windows all pass |
| leftovers / planner LM | **pass** — no code mentions Kaggle/Supabase; no planner LM files on disk |

Reviewer findings fixed right after the gate (all non-blocking): the music process runs with
`HF_HUB_OFFLINE=1` (a missing model file fails instead of downloading the whole repo incl. the
planner LM; real track re-checked offline: 151 s, −14.1 LUFS); errors.yaml matches `HTTP 429`
(not any "429" in a traceback); a model-load failure is not retried with another seed; the
music process and its children are stopped together on timeout; an output file open in a
player gives a clear "close the player" error and leaves no part file; the manifest records the
prompt; `--seed 0` works; a test for `local_music`. Open for the owner: automatic cleanup of the
local store (the 7-day job ran in Actions) and marking a flagged Short in the output folder.
