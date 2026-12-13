# Phase 3 — Asset store + background generator

Status: **done — gate PASS 2026-12-14**

## Goal
Save each entry's assets (music + colour) in the private Supabase bucket `shorts` so a retry of
the same, unchanged entry reuses them and skips Kaggle. Move the mood pool from `runs/pool` into the
bucket. Add Delete and the 7-day cleanup. Make the background generator a tool of its own with a
checker: one colour, slow breathing, 1080×1920, 15 s.

**Out of scope:** the Actions workflow that runs refill and cleanup nightly (Phase 5), status
events (Phase 6), the website's Delete button and signed download links (Phase 7; they use the
same paths and functions), and the Director's colour choice (Phase 4; this phase only gives it a
helper).

## Design
**Bucket layout** (`shorts`, private):
```
pool/music_pool.json          pool stock: id, mood, prompt, seed, path, created_at
pool/<track_id>.wav           ready tracks (2 per mood)
entries/YYYY-MM-DD/assets.json  text_key, mood, colour_hex, track {id, prompt, seed}, created_at
entries/YYYY-MM-DD/music.wav  the track this entry uses (moved out of the pool)
entries/YYYY-MM-DD/short.mp4, upload.txt   (written by Publish, Phase 4/5)
```
- **`tools/storage.py`**: one small `Storage` interface (`put`, `get`, `list`, `delete`, `move`,
  `sign`) with two backends.
  - `LocalStorage` is a folder. It is used by tests and works offline.
  - `SupabaseStorage` uses plain HTTP to `/storage/v1`, with no new library. The key goes only in
    the `apikey` header, as the Supabase docs ask for `sb_secret_` keys.
  - The key is read from the `SUPABASE_SECRET_KEY` env var (Actions), else from
    `~/.tamily/supabase-secret`. It is never printed: error messages carry the HTTP status and
    path only.
- **Pool on Storage**: `kaggle/pool.py` reads and writes through a `Storage` instead of a folder.
  - `take(mood, date)` *moves* the WAV to `entries/<date>/music.wav` and removes it from
    `music_pool.json`, so a taken track is gone from the pool.
  - `remove(track_id)` deletes a bad track.
  - A one-off `upload-local` command copies today's 12 tracks from `runs/pool` to the bucket.
- **`tools/assets.py`** (asset store):
  - `text_key` is the SHA-256 of the exact bytes of quote + `author_ta` + translation + meaning.
    Nothing is normalised.
  - `reusable(date, text_key)` returns the saved assets only if the date folder exists **and** the
    key matches. Otherwise it returns nothing, and the old track is marked "used" for history.
  - `save(date, ...)` writes `assets.json`.
  - A different date never reads another date's folder, because every path is built from the
    entry's own date.
- **`tools/background.py`**:
  - `resolve_colour(value, styles)`: a list name gives its hex; `#RRGGBB` is kept as given; empty
    → `None` (the Director picks in Phase 4); anything else → error "use a colour name from the
    list or #RRGGBB".
  - `breathing_filter()`: the FFmpeg filter, now shared with `render.py` so it isn't written twice.
  - `make_background(hex, out)`: a 15 s, 1080×1920, 30 fps clip.
  - `check_background(mp4, hex)`: samples 30 frames. Each frame must be one flat colour, small
    spread, with a hue that matches the hex. The brightness must swing across frames, so the
    breathing is visible.
- **Delete + cleanup** (`python -m tools.storage`):
  - `delete --date D` removes `entries/D/`.
  - `cleanup --days 7` removes entry folders older than 7 days. The pool is never touched.
  - Both run through the Storage API. Deleting rows in SQL leaves orphan files (decisions.md).
- **Migration**: add `application/json` to the bucket's allowed types, so it accepts
  `music_pool.json` and `assets.json`.

## Slices (build order; test first)
1. **Storage client.** Files: `tools/storage.py`, `tests/test_storage.py`.
   - Proving test: the same contract tests pass on `LocalStorage` and on `SupabaseStorage` with a
     fake HTTP layer (endpoints, `apikey` header, upsert, key never in errors).
   - A `live` test marker runs the contract against the real bucket under `test/<random>/` and
     cleans up afterwards. It is skipped when no key is present.
2. **Migration: JSON allowed in the bucket.** Files: `supabase/migrations/2026121x_bucket_json.sql`,
   applied with the Supabase MCP.
   - Proving test: `list_storage_buckets` shows `application/json`, and the live test uploads a
     `.json` file.
3. **Pool in the bucket.** Files: `kaggle/pool.py`, `tests/test_pool.py`.
   - What it does: storage backend, `take` (move), `remove`, `upload-local`.
   - Proving tests: add, take and remove on `LocalStorage`; a taken track is gone and never
     offered again, even after a refill (prompt + seed stays used).
   - Then: upload the 12 tracks for real and check `status` against the bucket.
4. **Asset store + retry reuse.** Files: `tools/assets.py`, `tests/test_assets.py`.
   - Proving tests:
     - Same entry retried → same track and colour, and the fake Kaggle runner is never called.
     - Different date → nothing reused.
     - Edited text, same date → fresh assets, old track marked used.
     - A Tamil quote with joiners and odd spacing keeps its exact key, byte for byte.
5. **Background generator + check.** Files: `tools/background.py`, `tools/render.py` (uses the
   shared filter), `tests/test_background.py`, run in WSL.
   - Proving tests:
     - Every list colour → `check_background` passes.
     - A clip with a second colour or a gradient → fails.
     - Amplitude 0 (no breathing) → fails.
     - A bad colour name → clear error.
     - The Phase 1 render tests still pass.
6. **Delete + 7-day cleanup.** Files: `tools/storage.py` CLI, tests.
   - Proving tests: on `LocalStorage` with fake dates, 8-day-old entries are removed, 6-day-old
     ones are kept, and the pool is untouched; `delete --date` removes only that date.
7. **Live check on the real bucket** (needs the key file):
   - The live contract test.
   - Retry reuse with a test date `2099-01-01`, then delete it.
   - Cleanup in dry-run mode, listing what it *would* delete.

## Acceptance tests (brief Phase 3, verbatim → how checked)
| Brief test | How it is checked |
|---|---|
| "retry of same entry reuses assets and skips Kaggle" | `tests/test_assets.py::test_retry_reuses_and_skips_kaggle` (fake runner asserts 0 calls) + live run on `2099-01-01` |
| "a different entry never gets another entry's assets" | `test_assets.py::test_other_date_never_reused`, `::test_edited_text_gets_fresh_assets` |
| "every background is a single owner-list colour (frame sampling) with visible breathing" | `tests/test_background.py` (WSL) over all 8 list colours + negative clips; `check_background` on a fresh real render |
| "Mood pool in the bucket (`music_pool.json` + WAVs): add/take/remove; a taken track is gone from the pool and never offered again" | `tests/test_pool.py` (LocalStorage) + `python -m kaggle.pool status` against the real bucket after `upload-local` and one `take` |
| Delete + automatic cleanup after N days (N = 7, decisions.md) | `tests/test_storage.py::test_cleanup_*`, `::test_delete_date` + live dry-run |
| Phase 2 tests still pass | `uv run pytest -q` (Windows) + `scripts/wsl-test.sh`, `uvx ruff check .` |

## Risks and fallbacks
- **Download with a secret key** (`/object/authenticated/...`) is not confirmed in the docs. The
  live test in slice 1 proves it. Fallback: download through a short-lived signed URL.
- **Free plan limits**: 1 GB in total and 50 MB per file. The pool takes about 42 MB, and one
  entry about 4 MB of music plus a few MB of MP4. The 7-day cleanup keeps usage low.
- **Project paused** after 7 idle days: the API calls fail. The client turns that into a clear
  error, "Supabase project is paused: restore it in the dashboard". Nightly runs (Phase 5) keep
  the project active.
- **Two writers on `music_pool.json`**: there is only ever one run at a time, because of the
  Actions concurrency lock (Phase 5). Until then refills are started by hand.
- **Windows vs Linux**: the storage, pool and asset tests run on Windows. The background tests
  need FFmpeg and run in WSL or CI.

## Secrets needed
| Secret | Where |
|---|---|
| Supabase secret key (local, for slices 1, 3 and 7) | File `~/.tamily/supabase-secret`. Copy the key from Supabase → Project Settings → API Keys → Secret keys, then run in PowerShell: `New-Item -ItemType Directory -Force "$HOME\.tamily" \| Out-Null; (Get-Clipboard -Raw).Trim() \| Set-Content -NoNewline -Encoding ascii "$HOME\.tamily\supabase-secret"`. Never paste it into chat. |
| `SUPABASE_SECRET_KEY`, `SUPABASE_URL` (Actions) | Already listed in `docs/secrets.md` (Phase 0); first used in Phase 5. |

`docs/secrets.md` gets a row for the local key file.

## Progress log
- 2026-12-13 — **Slice 1 (storage client)**: `tools/storage.py`. Contract tests run on a folder, a
  fake Storage API and the **real bucket** (`TAMILY_LIVE=1`; 7/7 pass). Found: the real API answers
  a missing object with **HTTP 400 + body statusCode 404**, now mapped to 404. Download with the
  secret key on `/object/authenticated/` works (plan risk closed, no signed-URL fallback needed).
- **Slice 2**: migration `20261213181147_bucket_json` applied; the bucket lists `application/json`.
- **Slice 3**: `kaggle/pool.py` now works through a `Storage`. It has `take_for_entry` (move to
  `entries/<date>/music.wav`), `remove`, `upload-local`, and `pending.json` kept in the bucket.
  The 12 Phase 2 tracks were uploaded: `status` shows 2/2 for every mood.
- **Slice 4**: `tools/assets.py`. `text_key` is the SHA-256 of the exact bytes of the four locked
  texts. `resolve()` gives a saved retry, else a pool track, else a live job; `fresh=True` is for
  Regenerate fresh. An older track comes back as `retired` so Publish records it as used.
- **Slice 5**: `tools/background.py`, with `resolve_colour`, a shared `breathing_chain` (render.py
  uses it) and `check_background`.
  - Measured on all 8 colours: every frame is flat (stdev 0). R, G and B shift together by
    ≤ 4 units. The clip average reads 5–7.5 units darker than the hex, because of YUV
    rounding: a still clip alone reads 3–4 darker. Breathing swing is about 32 units.
  - Tolerance set to 10. The closest list pair (terracotta and clay) differs by 13–33 per
    channel, so the check still tells them apart.
  - `validate_config` now rejects any entry background that is not a list name or `#RRGGBB`.
    The 2026-12-15 entry `"plain terracotta brown, one colour, no mixing"` became `"terracotta"`.
- **Slice 6**: `delete --date` and `cleanup --days 7 [--dry-run]` in `tools/storage.py`.
  `cleanup` judges an entry by its newest file and never touches `pool/`.
- **Slice 7 (live)** on the real bucket, with test date 2099-01-01 and a test mood, so no pool
  track was used up:
  - First resolve: 1 live job. Retry: reused, 0 extra Kaggle calls, identical assets.
  - The pool was untouched, and another date got nothing.
  - Cleanup dry-run: nothing to delete. Delete removed both files.
  - Afterwards `entries/` and `test/` were empty.
- Tests: Windows 153 passed (live included), WSL full suite exit 0; ruff clean; config OK.

## Gate result
**2026-12-14 — `/phase-gate 3`: PASS**

Verifier (before review fixes): 7 of 8 checks passed. The one fail was a typed Tamil music-prompt
string in `tests/test_run_job.py` (Phase 2); it now reads its Tamil from the content file. After
the fixes:
- ruff clean; `validate_config` OK.
- Windows: 165 passed (the live bucket tests ran).
- WSL: 209 passed, 7 skipped (the live tests; there is no key in WSL).
- No Tamil literals in code. No secrets in git.

| Brief test | Result |
|---|---|
| Retry of same entry reuses assets and skips Kaggle | pass (`test_retry_reuses_and_skips_kaggle`, `test_empty_mood_runs_live_kaggle`, live run on 2099-01-01) |
| A different entry never gets another entry's assets | pass (`test_other_date_never_reused`, `test_copied_assets_json_of_another_date_is_not_reused`, `test_edited_text_gets_fresh_assets`) |
| Every background a single owner-list colour (frame sampling) with visible breathing | pass (all 8 colours + gradient / second colour / other colour / no breathing negatives; `test_render_background_passes_the_checker`) |
| Mood pool in the bucket: add/take/remove; taken track gone, never offered again | pass (pool tests; real bucket 2/2 per mood, 12 WAVs) |
| Delete + 7-day cleanup | pass (cleanup and delete tests; live dry-run: 0 to delete) |

Reviewer: nothing blocking and no hard-rule issues. Its should-fix items are all fixed, with tests:
1. Cleanup now uses the newer of Supabase `created_at` / `updated_at`. Upsert keeps
   `created_at`, so a re-made Short would otherwise have been deleted early.
2. An owner-set colour now wins on a retry (`owner_colour`).
3. and 4. `assets.json` now records old tracks (`retired`) before anything is deleted, and the
   track being taken (`taking`) before its move. So a failed live job, or a crash right after the
   move, never loses a used track. The new test for 4 caught a real bug in the first version,
   which judged by the pool listing; it now judges by where the WAV is.
5. A blank or `" "` background now falls back to the default. A missing colour gives a
   RenderError, not a TypeError.
6. Key characters are checked in `load_key`, and header errors never print the key.

Nits fixed:
- 7: editing the text also removes the old `short.mp4` and `upload.txt`.
- 8: `:` is rejected in paths.
- 10: sampling is finer (10 px cells).

Nit 9 is left for Phase 4: a taken-but-unpublished track is outside `used_pairs` until Publish
writes history. A random seed up to 2^31 makes a repeat negligible, and Phase 4 Publish records
the `retired` tracks too.

