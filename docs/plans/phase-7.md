# Phase 7 — Website

## Goal
An owner-only website (Tamily-Front) where the owner edits the month's entries and styles, drafts
translation + Tamil meaning with Gemini, approves, presses Create, watches live progress, previews
and downloads the MP4 + upload text, and deletes the files afterwards.

**Out of scope:** making Shorts on GitHub Actions (blocked until GitHub lifts the billing lock;
Create uses the job queue + PC worker meanwhile), YouTube upload (manual, brief), any change to
render/critic/agent behaviour, the Phase 8 end-to-end run.

Owner decisions used (decisions.md 2026-12-11, -14, -15): **site runs on the owner's PC
(localhost) now, GitHub Pages after the unlock; no Cloudflare, no CAPTCHA for now**; Create =
Supabase job queue (PC worker now, Actions later); English UI, cream + earthy accents, Tiro Tamil;
email + password login with a first-time sign-up page
(name, email, password, confirm); only the user id in `app_owner` gets anything; that row is set
by a migration after the owner confirms which account is theirs.

## Slices (build order)

**1. Job queue (Tamily-back + Supabase)** — migration `jobs`, `agent/worker.py`, tests
- Table `jobs` (entry_date, mode create|rerender|fresh, retry_from, state queued → claimed →
  done|failed, run_id → `runs`, created_at, claimed_at, claimed_by). Owner reads (RLS); only the
  Edge Function (service key) inserts. `job_claim(worker)` takes the oldest queued job **only if no
  job is claimed** (one Short at a time, like the Actions concurrency lock), atomically.
- `python -m agent.worker` (WSL): every 10 s claims a job → `git pull` (newest config, the commit
  is logged and fixed for that job) → runs the agent with status → pushes history.json
  (`scripts/push_history.sh`) → closes the job. A crash leaves the job `claimed` with a stalled
  run; the next start of the worker marks such jobs failed.
- Retry stage → job mode: plan stages / asset_resolver → `create` (saved music + colour are
  reused when the text is unchanged, Phase 3); render / critic / upload_text / publish →
  `rerender`.
- Test: pytest with a fake queue (claim order, one at a time, crash recovery, retry mapping).

**2. Edge Function `tamily-api` (Supabase)** — `supabase/functions/tamily-api/`
- Every call: signed-in user must be the `app_owner` (exists since Phase 0). Actions:
  - `load` — month file, `styles.yaml`, `authors.yaml`, `history.json` from Tamily-back (GitHub
    contents API, `GH_PIPELINE_TOKEN`), with each file's sha.
  - `save` — writes one config file as a commit (sha check: refuses if the file changed since
    load). Tamil text copied byte-for-byte; the YAML is rebuilt by code, never by a model.
  - `draft` — Gemini drafts English translation + Tamil meaning for one entry (owner edits, then
    approves). The quote is sent, never changed.
  - `create` — inserts a job (create / rerender / fresh / retry); refuses if the entry is not
    approved.
  - `delete` — removes the entry's Storage files (`entries/<date>/`).
  - (MP4 preview / download + upload.txt: the browser asks Storage for a **signed URL** directly;
    the owner-only read policy from Phase 0 allows it, no key needed.)
- Test: Deno-free unit tests of the pure parts (YAML round-trip keeps Tamil bytes, sha conflict,
  owner check) with vitest; deployed with MCP `deploy_edge_function`; live calls as owner and as a
  non-owner account.

**3. Website skeleton (Tamily-Front)** — Next.js static export, TypeScript, supabase-js
- Sign-up (name, email, password, confirm) + login; signed-out pages show
  only the login. A signed-in non-owner sees "This account has no access".
- Paused-project check: any Supabase call that cannot connect → banner "The Supabase project is
  paused (free plan, 7 days idle): open supabase.com → project → Restore".
- Look: cream background, terracotta / deep-brown accents, Tiro Tamil for Tamil text, phone + PC.
- Test: `npm run build` (static `out/`), `npm run lint`, `npx tsc --noEmit`, vitest.

**4. Month editor + styles editor**
- Month view: one row per day (quote, author, source, meaning, translation, optional background /
  music / layout, approved). Warnings: a day without an entry; a quote already in history.
- Draft with Gemini → fills translation + Tamil meaning (marked "draft"); owner edits → Approve.
- `styles.yaml` editor (colours, layouts, moods, defaults) with the same save-as-commit.
- Test: vitest on the warnings + YAML building; live: save → a commit appears in Tamily-back with
  the edited bytes.

**5. Create + live progress panel**
- Create for a chosen day; Re-render; Regenerate fresh. The panel (brief §9 layout,
  `docs/diagrams/progress-ui.md`) polls `run_status` / `stage_status` every 5 s: Plan / Assets /
  Build groups, icons, durations, "stage X of Y", stalled; problem cards (where, error, cause, fix,
  log tail) with **View log**, **Edit styles**, **Retry stage**.
- Test: vitest on the panel's grouping/state logic; live with the worker.

**6. Result: preview, download, upload text, Delete**
- MP4 player + download (signed URL), upload text shown with a **Copy** button per part (title,
  description, hashtags), **Delete** (Edge Function) after download.

**7. Hosting + owner account**
- One command on the PC builds and serves the static site at `http://localhost:3000` (already an
  allowed origin of the Edge Function) and starts the worker. GitHub Pages later: same `out/`.
- Owner signs up on the local site; after they confirm which account is theirs, a migration sets
  `app_owner`. Before any public hosting: CAPTCHA or sign-ups off.

## Acceptance tests (brief Phase 7, verbatim)

| Test | How it is checked |
|---|---|
| "non-owner can't reach editor/Create" | A second test account (made by the owner) signs in: the site shows "no access"; direct Edge Function calls with its token → 403; `jobs` / `run_status` reads return nothing (SQL as that user). Signed out: only the login page. |
| "save creates a commit" | Edit one entry field on the site → Save → GitHub MCP shows a new commit in Tamily-back changing only that file; Tamil bytes of untouched fields identical (pytest/`git diff`). |
| "Create starts a run and panel updates every 5 s" | Create on the 2099-01-01 trial entry → job queued → worker runs it → panel shows stages moving; network log shows polls every 5 s. |
| "Retry stage resumes from that stage" | Force a failure (`--simulate` via a test-only job field) → problem card → Retry stage → the new run starts at that stage (rerender for build stages) and reuses music + colour. |
| "video previews/downloads" | The MP4 plays in the page and downloads; ffprobe of the download = the Storage file. |
| "Re-render keeps music + colour" | Re-render → same track id + colour hex in the new run (status rows + assets.json). |
| "Regenerate fresh gives new music + colour and records old as used" | Regenerate fresh → new track + colour; history.json on main lists the old track as discarded. |
| "MP4 downloads via a signed URL" | The download link is a Storage signed URL with an expiry; it stops working after expiry. |
| "Delete removes the entry's Storage files" | Delete → `python -m tools.storage list` shows nothing under `entries/<date>/`. |
| "a paused Supabase project shows the [message]" | Simulated: point the site at an unreachable Supabase URL (test build) → banner shown; plus the real check if the project ever pauses. |

## Risks and fallbacks
- **Worker on the owner's PC**: Shorts are made only while the PC is on and the worker runs
  (decided). The worker pushes history.json with the owner's own git login: from WSL it calls
  Windows `git.exe` (Windows Credential Manager), so no token is stored in WSL.
- **Edge Function free limits** (500 k calls/month) and **Supabase pause** after 7 idle days: the
  site shows the restore message.
- **Gemini drafts in Tamil**: the meaning draft is Gemini's Tamil; it is shown as a draft and only
  the owner's approved text is used (brief). The quote is never sent back from Gemini.
- **YAML written by the Edge Function**: tests assert byte-equal Tamil after a round trip; the
  worker / Actions run `tools.validate_config` before every job and refuse a broken config.
- **Site only on the PC**: not reachable away from home until GitHub Pages works (accepted).
- **No Deno / Supabase CLI locally**: Edge Function deployed through the Supabase MCP; its pure
  logic tested with vitest.

## Secrets and keys
- `GH_PIPELINE_TOKEN` (Edge Function secret, added in Phase 0) — check it still has Contents
  read/write on Tamily-back. Actions permission no longer needed while the queue is used.
- `GEMINI_API_KEY` (Edge Function secret, added in Phase 0).
- **Supabase publishable key**: public by design, in Tamily-Front's build config.
- Worker on the PC: uses the existing local keys (`~/.tamily/supabase-secret`, `gemini-key`) and
  the Kaggle CLI token. No new secret.

## Progress log
- 2026-12-15 **Slice 1 done.** Live: job 3 (2099-01-01) queued by SQL → worker claimed it → run 11,
  8 stages recorded, Short published in 44 s → job `done`; refill and cleanups ran. A dry-run push
  from the worker's clone is accepted (Windows credential helper works from WSL). A real history
  push has not happened yet (a trial run adds no row to main).
- 2026-12-15 **Slice 2 deployed** (Edge Function version 5). 10 Node tests (bytes, comments, locks,
  PyYAML reads back exactly), Deno type check clean. Live: preflight OK, no login → 401, key as
  login → 401. Owner actions not yet tried live: they need the owner account.
  Tests use Node's own runner (`npm test` in `supabase/functions`), not vitest.
- 2026-12-15 **Slices 3–6 built** in Tamily-Front: build, types, lint clean, 10 vitest tests. The built site
  was driven in Edge against a stand-in backend (login only when signed out, no access, paused
  banner, approve lock, Create, problem card, Retry, Copy, 5 s polling, phone width). Not yet
  tried against the real backend.
- 2026-12-15 **Slice 7**: `Start Tamily.cmd` in Tamily-Front (build + worker + site). Open: the owner
  signs up → `app_owner` migration → live acceptance tests.

## Gate result
