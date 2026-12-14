# Phase 6 — Status store + events

## Goal
Every run (a Short or a pool refill) writes its stages to the Supabase `runs` + `status_events`
tables as it goes: running → done / fallback / failed / waiting, with durations, a heartbeat every
30 s, `stalled` after 3 min of silence, and errors.yaml cause + fix (unknown → last log lines).

**Out of scope:** the website that shows them (Phase 7), the Create button / Edge Function
(Phase 7), Retry-stage buttons (Phase 7), getting GitHub Actions unblocked (Phase 5, waiting for
GitHub Support). Phase 6 is runner-agnostic: tested on the owner's PC (WSL) against the real
Supabase project; Actions uses the same code once unlocked.

Owner decisions (decisions.md 2026-12-14): Kaggle events relayed by the runner (no key in
Kaggle); stalled computed when read; refills are runs of kind `refill`; keep 30 days.

## Slices (build order)

**1. Database: run kind, heartbeat, stalled view, cleanup** — `supabase/migrations/<ts>_status.sql`
- `runs`: add `kind` ('short' | 'refill'), `run_key` (the agent's `<date>-<time>` id, unique),
  `mode`, `started_at`, `ended_at`, `heartbeat_at`, `note`. `entry_date` nullable for refills.
- `status_events`: one row **per stage attempt**, updated in place (running → done), plus
  `note`, `cause`, `fix`. Unique (run_id, stage, attempt).
- View `run_status` / `stage_status` (`security_invoker = true`, owner-only through RLS):
  `running` + `heartbeat_at` older than 3 min → `stalled`; duration = ended − started (or now −
  started while running).
- Function `private.cleanup_status(days int default 30)` (secret key only).
- Test: SQL checks through MCP `execute_sql` (insert a fake run, backdate the heartbeat, view
  shows stalled; anon/authenticated non-owner sees nothing); advisors show no new warning.

**2. Supabase sink** — `agent/status_db.py`, `tests/test_status_db.py`
- `StatusDB` over PostgREST (`/rest/v1/...`, `apikey` = secret key, urllib, like storage.py;
  key never printed): `start_run(kind, date, mode, sha, url) → id`, `upsert_stage(...)`,
  `heartbeat(run_id)`, `finish_run(state, flagged)`, `cleanup(days)`.
- `SupabaseSink` implements the existing `Sink` (same event shape as `events.jsonl`); a
  `TeeSink` writes both JSONL and Supabase. **A Supabase failure never fails the Short**: it is
  logged once to the JSONL and retried on the next event.
- Test: fake HTTP opener → exact requests (paths, JSON, headers without the key in any log);
  outage → run still finishes.

**3. Heartbeat + durations in the reporter** — `agent/events.py`, `agent/run.py`
- A background thread beats every 30 s while a stage is running (`heartbeat_at` on the run and
  the stage); stops at run end. Events carry `started` / `ended`; failed events carry `error`,
  `log_tail` (last 40 lines), `cause`/`fix` from errors.yaml. `log_url` = the Actions run URL
  when on Actions, else empty.
- `agent.run --status db|file` (default `db` when a key is available, else file only).
- Test: fake clock → beats every 30 s, none after the stage ends; a killed process (thread gone)
  → the view shows stalled.

**4. Kaggle steps relayed** — `kaggle/music/main.py`, `kaggle/run_job.py`, tests
- The notebook prints one line per step: `TAMILY_EVENT {"stage": "gpu_check", "status": ...}`
  (GPU check, music gen per track, audio FX, validate, write outputs). Nothing else changes.
- While `MusicJob.wait()` polls, it also reads `kaggle kernels logs` (new lines only) and relays
  each event to the reporter (group `assets`). After completion the full log is read once, so no
  step is missed even if live logs were not available.
- Test: fake CLI log output → events relayed in order, duplicates dropped; garbage lines ignored.

**5. Refill runs + cleanup** — `kaggle/pool.py`, `tools/storage.py` (cleanup CLI)
- `kaggle.pool refill` opens a `refill` run with stages collect → push (→ wait/collect when
  waiting) and closes it done / failed / waiting.
- Nightly cleanup also calls `cleanup_status(30)`.
- Test: fake DB → a refill writes one run with its stages; cleanup called with 30.

**6. Live checks on the real project** (WSL, owner's PC, real Supabase; GitHub not needed)
- See acceptance tests.

## Acceptance tests (brief Phase 6, verbatim)

| Test | How it is checked |
|---|---|
| "every stage shows correct status + duration" | Run `agent.run --date 2099-01-01 --config <trial config>` in WSL with real Gemini + bucket. Then `execute_sql` on `stage_status`: every stage of the graph has one row, final status done (or fallback where JSONL says fallback), duration > 0 and equal to the JSONL timings (±1 s). Also `--simulate critic_render_once` → critic failed then render/critic done (attempt 2). |
| "killed runner shows stalled within 3 min" | Start a run in WSL, kill the process (`kill -9`) during render. Within 3 min (+30 s heartbeat) `stage_status` shows that stage `stalled`, and the run `stalled`. Measured with timestamps. |
| "known error shows matching cause + fix" | `--simulate llm_down` (or a forced 429) → failed/fallback event row has errors.yaml's cause + fix for that error. Plus pytest over every errors.yaml entry. |
| "unknown error shows log tail" | Simulated unknown exception → row has no cause, and `log_tail` holds the last lines (≤ 40). |

Plus Kaggle relay: a real refill (`--limit 1`) in WSL → its run shows the notebook's steps.
`uv run pytest -q`, `scripts/wsl-test.sh`, ruff clean, `get_advisors security` no new warnings.

## Risks and fallbacks
- **`kaggle kernels logs` while running** may return nothing until the end → events then arrive
  in one batch after completion (still correct, just late); "waiting for Kaggle" still shows live
  from the runner's own polling.
- **Supabase free project pauses after 7 days idle** → a paused project makes writes fail; the
  run continues (JSONL keeps everything) and the website (Phase 7) shows the pause message.
- **Clock skew** between runner and database → `heartbeat_at` uses the database's `now()`
  (set server-side), durations use the runner's own start/end.
- **Free DB size (500 MB)**: events are tiny; 30-day cleanup keeps it well under.
- GitHub Actions still blocked → all Phase 6 tests run in WSL; nothing here needs Actions.

## Secrets needed
- None new. The runner uses the existing Supabase secret key (`SUPABASE_SECRET_KEY` in Actions,
  `~/.tamily/supabase-secret` on the owner's PC). **No key goes to Kaggle.** The website (Phase 7)
  reads with the publishable key + owner login only.

## Progress log
- 2026-12-14 — Slice 1: migration `status_events` applied (version 20261214082938). Writes only
  via `status_*` functions (service_role only; anon/authenticated cannot execute, checked);
  views `run_status` / `stage_status` (security_invoker) compute stalled + duration. SQL test in a
  rolled-back transaction: attempts, cause/fix, stalled after 3 min all correct. Security
  advisor: only the existing intended `app_owner` INFO.
- Slices 2–5 built: `agent/status_db.py` (StatusDB over PostgREST RPC, SupabaseSink that never
  fails the run, TeeSink, Heartbeat thread, `python -m agent.status_db cleanup`), reporter
  `relay` + `step`, fallback notes explained by errors.yaml, notebook `TAMILY_EVENT` lines,
  MusicJob relays live logs + the downloaded log (deduped), refill runs of kind `refill`
  (collect / push / music_batch), nightly status cleanup in `refill.yml`. New simulations
  `llm_429` (known error) and `unknown_error`. Windows 278 passed; WSL 339 passed, 8 skipped.
- Live (WSL, real Gemini + bucket + Supabase, trial entry 2099-01-01):
  run 3 create: 8 stages, all done except upload_text fallback (Gemini's Tamil line repeated
  locked words twice; Phase 4 guard), durations match. Run 4 rerender + critic_render_once:
  critic attempt 1 failed, render/critic attempt 2 done. Run 5 llm_429: fallback row with the
  errors.yaml 429 cause + fix. Run 6 unknown_error: failed, no cause, error + 7-line log tail,
  run failed. Run 7 killed with `kill -9` at 08:43:49 (last heartbeat 08:43:47): at 08:47:09
  the run and its open stage show **stalled** (3 min 20 s after the kill; worst case is 3 min
  30 s = 3 min threshold + 30 s heartbeat).
  The consumed track reflective-3cbb1dd8 recorded in history.json as discarded.
- Kaggle relay live: refill run 8 was cut off by a PC internet outage (DNS failed for Kaggle +
  Supabase): status writes failed quietly, the run went on and failed cleanly; its stage shows
  stalled (true: the runner lost contact). Its batch then sat QUEUED 40+ min; refill run 9
  dropped it, pushed again (started at once), made calm-0a99e19e + reflective-4660c3c2 (pool
  2/2 for every mood). All 7 notebook steps arrived as `kaggle:*` rows — **from the downloaded
  log at the end**; `kaggle kernels logs` returned nothing while running (plan risk 1).
  Bug found + fixed: relayed rows had no start/end time (duration kept growing) → the relay now
  uses the notebook's own timestamps (`t`). Run 9's existing rows keep the old wrong durations.

## Gate result
- 2026-12-14 — **Gate.** Verifier: 10/10 checks PASS (Windows 278, WSL 339, ruff, config, no
  Tamil literals, no secrets, grants, live evidence). Reviewer: no hard-rule breach; RLS/grants
  correct. 1 blocking + 7 non-blocking findings. Fixed: (1) any odd failure (IncompleteRead,
  non-JSON reply, missing id) becomes a StatusError → never fails a Short or kills the heartbeat;
  (2) live-Kaggle music_gen row closed with an end time, also on failure; (3) after a failed
  write the sink skips writes for 60 s (hanging connections can't slow a run); (5) `kernels logs`
  errors never fail the music; (7) migration `status_finish_closes_stages` (applied
  20261214095339): finishing a run closes stages left open; (8) a failing event print never
  stops a track. Not changed: (4) a refill that finds a batch still running closes `done` with
  the note "an earlier batch is still running" (a `waiting` run would turn stalled without a
  runner); (6) relay dedupe by `n` only — live logs return nothing today, so no stale log can be
  relayed. After fixes: Windows 281 passed; WSL 342 passed, 8 skipped; ruff clean.
2026-12-14
- "every stage shows correct status + duration" → **pass** (run 3: 8 stages; run 4: attempts).
- "killed runner shows stalled within 3 min" → **pass** by the brief's rule "none for 3 min →
  stalled": stalled 3 min 22 s after the last heartbeat (3 min 20 s after `kill -9`; worst case
  3 min 30 s). **Owner decision (non-blocking):** keep, or lower the threshold to 2 min 30 s so a
  kill always shows stalled within 3 min.
- "known error shows matching cause + fix" → **pass** (run 5 `llm_429`; pytest over every
  errors.yaml entry).
- "unknown error shows log tail" → **pass** (run 6).
- Kaggle steps send events → **pass** (run 9, via the downloaded log; live log empty).
- Reviewer blocking finding → fixed and retested.

**Verdict: PASS.** (Phase 5 gate still open: live GitHub tests wait for the billing unlock.)
