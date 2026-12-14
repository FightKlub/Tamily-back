# Phase 5 — GitHub Actions workflow

## Goal
Pressing Create (for now: "Run workflow" on GitHub) runs the Phase 4 agent on a GitHub runner:
the Short + `upload.txt` land in the Storage bucket and `config/history.json` is updated on `main`.
A second workflow keeps the mood pool full (nightly at 02:30 IST + after each Create) and cleans
old Storage entries.

**Out of scope:** website button and status table (Phases 6–7), Supabase status events (Phase 6;
this phase keeps `events.jsonl` as a run artifact), GitHub Releases (replaced by Storage on
2026-12-12), any change to render/critic/agent behaviour beyond what the workflow needs.

Owner decisions used (decisions.md 2026-12-14): 02:30 IST schedule; refill pushes and collects
next time; a second Create waits its turn; secrets `GEMINI_API_KEY`, `KAGGLE_API_TOKEN`,
`SUPABASE_SECRET_KEY` + variable `SUPABASE_URL` are already added.

## Slices (build order)

**1. Refill without waiting** — `kaggle/pool.py`, `kaggle/run_job.py`, `tests/test_pool*.py`
- `refill(..., wait=False)`: collect a finished pending batch first, then push a new batch and
  stop (no polling). `pending.json` gains `pushed_at`. If a pending batch is still queued/running
  and younger than ~6 h it is left alone ("waiting"); older = dropped and replaced (Kaggle never
  ran it). CLI: `python -m kaggle.pool refill --no-wait`.
- Busy Kaggle / push error → exit 0 with a "retry next time" line (brief: "fails quietly").
- Test: fake runner — push-only leaves `pending.json`; next call collects the tracks; stale batch
  replaced; push error → quiet exit, pool unchanged.

**2. History from the runner to `main`** — `agent/publish.py`, `agent/run.py`,
`tests/test_publish.py`
- `agent.run --history-out FILE` writes the rows this run adds (instead of only the local
  `history.json`); `python -m agent.history apply FILE` merges them into `config/history.json`
  with the same rules as `append_history` (same date replaced, old track → discarded).
- The workflow applies the rows on a fresh `origin/main` (so a config edit made during the run is
  kept), commits "history: <date>", pushes; on a push conflict: fetch, re-apply, retry (3×).
- Test: apply is idempotent; applying on a newer history keeps the other rows; Tamil bytes equal.

**3. Test entry for workflow runs** — `scripts/make_test_config.py`, `tests/test_test_config.py`
- Builds a `2099-01-01` entry in a temp config by **copying** the bytes of a real approved quote
  (code copies, nothing typed). Workflow input `test: true` uses it; its history rows are written
  as `discarded`, so test runs never block a real quote.
- Test: copied fields byte-equal to the source; output passes `tools.validate_config`.

**4. `create.yml`** — `.github/workflows/create.yml`
- `workflow_dispatch` inputs: `date`, `mode` (create/rerender/fresh), `simulate` (optional),
  `test` (bool).
- `concurrency: {group: tamily-create, cancel-in-progress: false}` → one run at a time, the next
  one waits.
- `permissions: contents: write, actions: write` only.
- Checkout `ref: ${{ github.sha }}` (the commit at dispatch time); log the SHA and a hash of
  `config/` as the first lines.
- Install: apt `ffmpeg tesseract-ocr tesseract-ocr-tam libfribidi0 libraqm0` (+ the Tamil font
  already in the repo), `astral-sh/setup-uv` (pinned SHA), `uv sync --frozen`, raqm check,
  `uv tool install kaggle --with six` (only used if the pool is empty).
- Run `python -m agent.run --date ... --mode ... --history-out rows.json`; secrets only through
  `env:` (`GEMINI_API_KEY`, `KAGGLE_API_TOKEN`, `SUPABASE_SECRET_KEY`), `SUPABASE_URL` from vars.
- Always upload `runs/<run>/events.jsonl` (+ the critic frames) as a run artifact (7-day retention).
- Then slice 2's history push, then `gh workflow run refill.yml` with `GITHUB_TOKEN`.
- All third-party actions pinned by full commit SHA.

**5. `refill.yml`** — `.github/workflows/refill.yml`
- `schedule: cron "0 21 * * *"` (02:30 IST) + `workflow_dispatch`.
- `concurrency: {group: tamily-refill, cancel-in-progress: false}`; `permissions: contents: read`.
- Steps: uv sync, kaggle CLI, `python -m kaggle.pool refill --no-wait`, then
  `python -m tools.storage cleanup` (7 days). Light install (no ffmpeg/tesseract) → ~2 min.

**6. Static workflow checks** — `tests/test_workflows.py`
- Parses both YAML files: concurrency group + `cancel-in-progress: false`; checkout pinned to
  `github.sha`; every `uses:` pinned to a 40-char SHA; minimal permissions; secrets appear only
  inside `env:` (never in `run:` text); cron is `0 21 * * *`; no `pull_request` triggers.

**7. Live runs on GitHub** (GitHub MCP) — the acceptance tests below, on the test entry.

## Acceptance tests (brief Phase 5, verbatim)

| Test | How it is checked |
|---|---|
| "two quick triggers → one run at a time" | Trigger `create.yml` (test entry) twice within seconds via GitHub MCP `actions_run_trigger`; `actions_list` shows run 2 starting only after run 1 completed (start/end times do not overlap). |
| "config edit during run doesn't change it" | While run 1 is running, push a harmless commit that changes `config/agent.yaml` (e.g. a comment). The run's logged SHA and config hash equal the dispatch commit's, not the new one; the edit is still on `main` after the history push. Then revert the edit. |
| "Storage has the entry's MP4 + upload.txt" | After the run: `python -m tools.storage list` shows `entries/2099-01-01/short.mp4` and `upload.txt`; download and ffprobe the MP4 (1080×1920, 30 fps, ≤15 s, H.264+AAC). |
| "history.json updated" | `git pull`: `config/history.json` on `main` has the 2099-01-01 row (status `discarded`, test run) with the run's track + colour; Tamil bytes equal the config. |

Plus: `refill.yml` dispatched by hand pushes a batch and exits in a few minutes; the next run
collects it (pool status). `uv run pytest -q` (Windows) and `scripts/wsl-test.sh` green; ruff clean.

Afterwards: delete `entries/2099-01-01` from the bucket.

## Risks and fallbacks
- **Actions minutes** (private repo, GitHub Free ≈ 2,000 Linux min/month): Create ≈ 6–8 min
  (apt install is most of it), refill ≈ 2 min → ~30 Creates + 60 refills ≈ 360 min/month. If apt
  is slow, cache the `.deb`s with `actions/cache` (still free).
- **`gh workflow run` with `GITHUB_TOKEN`**: documented exception for `workflow_dispatch`, but not
  verified here. Fallback: the refill runs nightly only, or Create calls the REST dispatch API.
- **History push conflict** with an owner config save → fetch + re-apply + retry; it never
  force-pushes.
- **Scheduled runs can start late** or be skipped under GitHub load; the next Create refills too.
- **Kaggle CLI token from env:** confirm Kaggle CLI 2.x reads `KAGGLE_API_TOKEN`; fallback: the
  step writes `~/.kaggle/access_token` with `umask 077` on the runner (never echoed).
- **Runner fonts / Tesseract `tam` version** differ from WSL → the Critic may read differently;
  the first live run shows it, thresholds stay as measured unless the owner agrees.
- A cancelled run between "upload MP4" and "history push" → the entry is in Storage but history
  isn't; a rerender of that date fixes it (rows are replaced per date).

## Secrets needed (all already added by the owner — docs/secrets.md)
- `GEMINI_API_KEY`, `KAGGLE_API_TOKEN`, `SUPABASE_SECRET_KEY` — GitHub → FightKlub/Tamily-back →
  Settings → Secrets and variables → Actions → **Secrets**.
- `SUPABASE_URL` — same page → **Variables**.
- `GITHUB_TOKEN` is automatic (permissions set per workflow). Nothing is ever pasted into chat.

## Progress log
- 2026-12-14 — Slices 1–6 built. Windows 258 passed; WSL 319 passed, 8 skipped (live); ruff
  clean. `push_history.sh` tested in WSL against a local bare clone: an owner commit pushed during
  the run is kept, the row lands on top, a second apply is a no-op.
- Added beyond the plan: the run reads `config/history.json` from the **latest main** before
  making the Short (history is run data, not config), so a Short waiting in the queue sees the
  previous run's colour/track. Everything else in `config/` stays at the dispatch commit.
- 2026-12-14 — **Blocked:** first live run (Pool refill #1, run 49220715411) = startup_failure:
  "recent account payments have failed or your spending limit needs to be increased"; the
  Actions page says the account's billing is locked. The owner will not pay (hard rule 1).
  Workflow files pass actionlint. Waiting for the owner's choice of a free route.
- 2026-12-14 — Repo made public by the owner; Pool refill #2 still blocked ("account is locked
  due to a billing issue"). Owner asks GitHub Support to lift the lock; repo stays public.
  Phase 5 live tests (slice 7) wait for that.

## Gate result
