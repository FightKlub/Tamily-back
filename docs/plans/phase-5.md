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
- Listening: owner checks `C:\Users\jerom\Music\Tamily-test\ace-step-test-1.wav` (18 s) and
  `ace-step-test-22s.wav`. Verdict: _pending_.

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

**4. Output folder** — Publish writes `<output>/<date>/short.mp4` + `upload.txt` (folder: question
below); `history.json` rows committed locally (push comes with the Phase 6 server).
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

## Questions for the owner
1. **Output folder** — proposed `C:\Users\jerom\Videos\Tamily\<date>\` (open it from Windows
   Explorer). Another place?
2. ~~Ready-made stock if slow~~ — not needed: one track takes about 2.5 min.
3. **Does the test music sound right?** (two WAVs above.)

## Risks and fallbacks
- **4 GB GPU**: OOM → offload + INT8 already on; fallback: shorter steps, or Stable Audio 3 Small
  (decisions.md 2026-12-17).
- **Disk** (~34 GB free): ACE-Step env + models ~15 GB; outputs are small (~5 MB per Short).
- **Slow, flaky internet**: setup retries; model download resumes safely (plain HTTP, no xet) and
  checks SHA-256.

## Progress log

## Gate result
