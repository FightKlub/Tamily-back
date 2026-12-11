# Phase 0 — Repos and setup

Status: **approved by the owner** (2026-12-11)

## Goal
Tamily-back gets its folder layout, Python project, config files with JSON schemas, a one-command
config validator, and the two fonts. Supabase gets Auth (owner only), the status table with RLS,
a private Storage bucket and a placeholder Edge Function. Secrets are pasted by the owner into the
right dashboards. Every Phase 0 decision is recorded in `docs/decisions.md`.

**Out of scope:** render code (Phase 1), Kaggle notebook (2), Storage upload/cleanup code (3), agent
(4), workflow logic (5), status-event writer (6), website (7). Phase 0 only creates their empty
places and placeholders.

## Slices (build order)

### S1 — Repo skeleton + Python project
- Files: `pyproject.toml` (uv, Python ≥ 3.11, deps: pydantic, pyyaml, jsonschema; dev: pytest,
  ruff), `agent/__init__.py`, `tools/__init__.py`, `kaggle/README.md`, `supabase/`,
  `.github/workflows/.gitkeep`, `tests/`, `README.md` (stub: what this repo is, `uv sync`,
  `uv run pytest -q`).
- Test: `uv sync` succeeds; `uv run pytest -q` runs (0 failures); `uvx ruff check .` is clean.

### S2 — Config files + JSON schemas
- `config/styles.yaml`: the 8 default earthy colours (name + hex), breathing amount/period, the 3
  layouts (`centered_serif`, `left_aligned`, `tamil_large`) with font names, sizes, block order,
  vertical position (slightly above centre), music prompt ideas per mood (sound descriptions only,
  no artist/song names), defaults.
- `config/authors.yaml`: all 93 authors from `docs/authors.md` with `id`, `name_en`, `dates`,
  `pd_from`, `nationalised`, and **`name_ta: ""` empty for the owner to fill**. No model writes
  `name_ta`.
- `config/content/2026-12.yaml`: one sample entry from brief §10.1 using the brief's example quote
  `யாதும் ஊரே யாவரும் கேளிர்` copied byte-for-byte, `author_id` reference, `approved: false`.
- `config/errors.yaml`: starter rows from brief §9 (out of memory, 429, quota, font missing).
- `config/history.json`: `[]`.
- `config/schemas/{styles,authors,content,errors,history}.schema.json`.
- Test (`tests/test_config.py`): each file validates; the sample quote's bytes equal the brief's
  bytes; hex colours valid; every layout has all four blocks in order (Tamil, author, English,
  meaning); no artist/song names in music prompts (deny-list check); `history.json` is a list.

### S3 — One-command validator
- `tools/validate_config.py`, run as `uv run python -m tools.validate_config`: validates every
  file in `config/` against its schema, plus cross-checks (each entry's `author_id` exists in
  `authors.yaml`; an `approved: true` entry has translation, meaning and a non-empty author
  `name_ta`; no quote appears twice across months or in `history.json`). Prints one line per
  problem and exits 1 on any problem.
- Test: pytest feeds it good + broken fixtures (`tests/fixtures/config_bad_*`) and checks the exit
  code and message.

### S4 — Fonts
- `assets/fonts/TiroTamil-Regular.ttf`, `TiroTamil-Italic.ttf`, `EBGaramond[wght].ttf` + their
  `OFL.txt`, downloaded from the official `google/fonts` GitHub repo.
- Test: `tests/test_fonts.py` (fontTools) checks that every character of the sample quote and of
  every filled `name_ta` has a glyph in Tiro Tamil, and that the Latin alphabet is in EB Garamond.
  (Tamil shaping itself is a Phase 1 test, run on Linux with libraqm.)

### S5 — Supabase: database + Storage (migration files)
- `supabase/migrations/0001_init.sql`:
  - `app_owner` (one row: owner user id; only a secret-key/service role can write it).
  - `runs` (id, entry_date, state, flagged, created_at, sha, actions_url) and `status_events`
    (run_id, group, stage, status, started, ended, error, log_tail, log_url, heartbeat_at), as in
    brief §9.
  - **RLS on** for all three tables: `select` only when `auth.uid()` = the owner id; no
    insert/update/delete for any signed-in role (Actions writes with the secret key).
  - Private Storage bucket `shorts` (public = false, 50 MB file limit, mp3/wav/mp4/txt only);
    policy: only the owner may `select`; writes only by the secret key.
- Applied through the Supabase MCP (`apply_migration`). Fallback if MCP is unavailable: the owner
  pastes the file into **Supabase dashboard → SQL Editor → Run**.
- Test: Supabase advisors show no RLS warning; a query with the anon key (no login) returns 0 rows
  and cannot list the bucket; bucket shows `public: false`.

### S6 — Supabase Auth (owner does the clicking; Claude gives exact steps)
- Owner: **Authentication → Sign In / Providers → Email**: enabled, **"Allow new users to sign
  up" OFF**, "Confirm email" ON.
- Owner: **Authentication → Users → Add user → Create new user** → your email + a **new** password
  (not the one typed in chat) → tick "Auto Confirm User". Then **⋯ → Edit** → user metadata
  `{"display_name": "Jerome Richard"}`.
- Claude then stores that user id (not a secret) in `app_owner` through a migration.
- Test: sign-up with a new email is refused; the owner's user exists; the `app_owner` row matches.

### S7 — Edge Function placeholder
- `supabase/functions/tamily-api/index.ts`: checks the caller's JWT and that the user id equals
  `app_owner`; returns `{"ok": true, "user": "owner"}`; anyone else gets 401/403. CORS only for
  the GitHub Pages origin of Tamily-Front.
- Deployed through the Supabase MCP (`deploy_edge_function`).
- Test: `curl` without a token → 401; with the anon key only → 401; with the owner's session
  (owner tests on the dashboard's function "Test" tab, logged in as himself) → 200.

### S8 — Secrets (owner pastes; Claude never sees them)
See "Secrets needed" below. Test: the secret **names** appear in GitHub → Settings → Secrets and
in Supabase → Edge Functions → Secrets (owner confirms with a screenshot or by reading the names).

### S9 — First commit + push (only when the owner says so)
- Commit everything in this folder (the two PDFs included: the repo is private), keep `.env*`,
  Kaggle and credential files out (`.gitignore` already does this).
- `claude.txt` (general Claude Code tips, not project material) → moved to `docs/archive/`.
- Test: `git ls-remote origin` shows `main`; the GitHub page shows the folders.

## Acceptance tests
Brief Phase 0, *done when:* **"repo exists, config files validate against schemas, decisions
recorded in repo."**

| # | Test (verbatim / derived) | How it is checked |
|---|---|---|
| A1 | "repo exists" | `git ls-remote origin main` returns a commit; GitHub MCP `get_file_contents` lists `agent/ tools/ kaggle/ config/ supabase/ .github/workflows/` |
| A2 | "config files validate against schemas" | `uv run python -m tools.validate_config` → exit 0; `uv run pytest -q tests/test_config.py tests/test_fonts.py` → all pass |
| A3 | "decisions recorded in repo" | `docs/decisions.md` §2 has no unticked item that Phase 0 must settle (§12 items: colours, fonts); §5 has the 2026-12-11 entries; file is in the pushed commit |
| A4 | Supabase: Auth (owner only) | S6 test: sign-up refused; one user; `app_owner` set |
| A5 | Supabase: status table with RLS | S5 test: RLS on, anon gets 0 rows, advisors clean |
| A6 | Supabase: private Storage bucket | bucket `shorts` `public=false`; anon cannot list/read |
| A7 | Supabase: Edge Function placeholder | S7 test: 401 without token, 200 for the owner |
| A8 | Gemini key → Actions secret + Edge Function secret | owner confirms both secret names exist |
| A9 | A Tamil font | S4 test passes |
| A10 | Lint | `uvx ruff check .` clean |

## Risks and fallbacks
- **MCP:** GitHub + Supabase confirmed working on 2026-12-11 (Supabase empty: no tables, buckets,
  functions, migrations or users; both GitHub repos empty). If a server drops: the owner runs the
  SQL file in the dashboard SQL Editor; `git push` works without MCP.
- **Windows vs Linux:** Phase 0 has no media code, so all tests run on Windows. Font shaping waits
  for Phase 1 (WSL/CI).
- **Supabase free plan pauses after 7 idle days:** if paused, restore it in the dashboard before
  S5–S7.
- **The free plan's limit on auth emails** doesn't matter: the user is created with Auto Confirm,
  so no email is sent.
- **Password typed in chat:** treated as exposed; the owner sets a different one in the dashboard.

## Secrets needed (owner pastes; never in chat)
Exactly as in `docs/secrets.md`:
- `GEMINI_API_KEY` → GitHub → FightKlub/Tamily-back → Settings → Secrets and variables → Actions →
  New repository secret. **And** Supabase → Edge Functions → Secrets.
- `SUPABASE_SECRET_KEY` → copy from Supabase → Project Settings → API Keys → Secret keys; paste
  into Tamily-back Actions secrets.
- `SUPABASE_URL` (not secret) → Tamily-back → Actions → **Variables** tab →
  `https://mznilrbfkcvarvxmewst.supabase.co`.
- `GH_PIPELINE_TOKEN` → new fine-grained GitHub token (only Tamily-back; Contents RW, Actions RW)
  → Supabase → Edge Functions → Secrets.
- Kaggle token: Phase 2 (not now).

## Open for the owner (answer when reviewing)
1. **Kaggle token type:** do you have the new single **API token** (starts `KGAT_`, from Kaggle →
   Settings → API → "Generate New Token") or the old `kaggle.json` (username + key)? Just say which
   type; never paste it.
2. OK to commit the two PDFs into the private repo? (Plan says yes.)
3. Tamil names of authors: you fill `name_ta` in `config/authors.yaml` (or later on the website);
   only authors you use need it before their Short is made.

## Progress (2026-12-11)
- S1–S4 done: skeleton, config + schemas, `tools.validate_config`, fonts. `uv run pytest -q` → 20
  passed; validator → "config OK"; ruff clean.
- S5 applied to Supabase as migration `20261211172813_init` (tables, RLS, private bucket
  `shorts`). Anonymous probe: tables return nothing / permission denied, writes denied, bucket list
  empty, no public URL. Advisors: INFO `app_owner` has no policy (intended: fully closed); WARN
  `public.is_owner()` callable by signed-in users. Fix migration
  `20261211173500_private_is_owner.sql` written but **declined at the approval prompt: not
  applied** — owner to decide.
- S7 deployed: `tamily-api` v1 (verify_jwt on). No token → 401; anon key → 401.
- `private_is_owner` declined twice by the MCP confirmation step (destructive `drop function`);
  owner runs the file in the dashboard SQL Editor instead.
- S6 changed by owner decision: sign-ups stay on; the owner's account is created from the
  website's first-time sign-up page (Phase 7) and then linked in `app_owner` by migration. So A4
  becomes: "only the `app_owner` user can read data / call the function" (tested in Phase 7 once
  the account exists; anonymous + non-owner already denied).
- S8: owner reports all Phase 0 secrets added.
- S9 (commit + push): waiting for the owner's go.

## Gate result
**2026-12-11 — verdict: PASS** (verifier: 0 failing; reviewer: nothing blocking)

| # | Test | Result |
|---|---|---|
| A1 | repo exists | pass — `origin/main` = HEAD, all folders present |
| A2 | config validates against schemas | pass — "config OK"; pytest 20 passed (25 after review fixes) |
| A3 | decisions recorded in repo | pass — §2 all ticked, §5 entries dated 2026-12-11, committed |
| A4 | Auth (owner only) | pass for anonymous + non-owner (nothing readable/writable; Edge Fn 401). Owner-account half **moved to Phase 7** by owner decision (sign-up page, then `app_owner` set by migration) |
| A5 | status table with RLS | pass — anon gets `[]` / permission denied; writes denied; advisors: only the intended INFO on `app_owner` |
| A6 | private Storage bucket | pass — `shorts` public=false; anon list `[]`; public URL refused |
| A7 | Edge Function placeholder | pass — 401 without token and with anon key (owner 200 tested in Phase 7) |
| A8 | Gemini key → Actions + Edge Fn secret | owner-check — owner reports added (values never seen) |
| A9 | Tamil font | pass — Tiro Tamil + EB Garamond + OFL tracked; glyph tests pass |
| A10 | lint | pass — ruff check + format clean |

Live DB: `private_is_owner` run by the owner in SQL Editor; policies verified to use
`private.is_owner()`; migration history row added so repo and project match.

**Reviewer findings fixed after the gate:** near-duplicate quotes (spaces / zero-width / Unicode
form) now caught via a comparison-only key; impossible dates, dates outside the file's month,
`.yml` files and bad month file names caught; artist deny-list matched as whole words; Edge
Function returns a CORS-safe 500 instead of throwing (redeployed v4, still 401 for anon);
`.gitattributes` binary lines for media.

**Carried forward (non-blocking):**
- Phase 7: the website must write quotes as quoted / `|` YAML so line breaks and edge spaces are
  never folded by YAML (reviewer #1); validator may later reject unsafe styles.
- Phase 4: Director/Publish must check background + music reuse against `history.json` (rule 8).
- Phase 3: confirm `upload.txt` uploads as `text/plain; charset=utf-8` and is accepted by the bucket.
- Phase 6: whoever writes `runs` sets `updated_at` (no trigger).
