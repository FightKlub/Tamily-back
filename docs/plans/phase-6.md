# Phase 6 — Local server

## Goal
A small Python server in WSL (`app/`) that serves the built Tamily-Front app and an API on
`http://localhost:3000`: edit and save config (git commit + push), Draft with Gemini, Generate /
Re-render / Regenerate fresh / Retry stage (one run at a time), live progress, output files, Delete.

**Out of scope:** the app screens themselves and the start file (Phase 7: Tamily-Front is rewired
to this API); the 7-Short week test (Phase 8).

Owner decisions used: decisions.md 2026-12-17 (laptop only, no login), 2026-12-18 (output folder)
and 2026-12-19 (second Generate refused; 7-day cleanup; `CHECK-BEFORE-UPLOAD.txt` for flagged
Shorts; Delete removes work files + the `Videos\Tamily\<date>` folder).

## Design in short
- **Standard library HTTP server** (`ThreadingHTTPServer`), no web framework. Listens on
  `127.0.0.1:3000` in WSL; WSL forwards `localhost` to Windows, so the browser opens
  `http://localhost:3000`.
- **No login, but locked to this laptop:** only `127.0.0.1`; requests whose `Host` is not
  `localhost:3000` / `127.0.0.1:3000` are refused (stops DNS-rebinding pages); every POST must
  carry the header `X-Tamily: 1` and JSON, which a web page on another site cannot send without
  permission (stops other sites from triggering saves, runs or pushes). No CORS headers.
- **API** (same actions the app's screens already use, so Phase 7 is a small rewire):
  `GET /api/month?m=YYYY-MM`, `POST /api/save_entry | save_author | save_styles | draft | create |
  retry | delete | open_folder`, `GET /api/runs`, `GET /api/runs/<run>`, `GET /api/files/<date>/<name>`.
- **Runs:** the server starts `python -m agent.run` as a child process (the same command as now),
  one at a time; progress comes from that run's `runs/<run>/events.jsonl`.

## Slices (build order)

**1. Server skeleton** — `app/server.py`, `app/__main__.py` (`python -m app [--port 3000] [--site
DIR]`): serves Tamily-Front's `out/` (path traversal refused, `Range` requests so the video
preview can seek), `GET /api/health`, the localhost/`X-Tamily` guards, JSON errors.
- Test: pytest starts the server on a free port: static file, 404, traversal refused, bad `Host`
  refused, POST without `X-Tamily` refused, `Range` gives 206 with the right bytes.
- Manual: from Windows, `http://localhost:3000/api/health` answers while the server runs in WSL.

**2. Config: load + save** — `app/config_edit.py` (Python port of the old cloud function's
logic): `ruamel.yaml` round-trip so comments and every other entry stay as they are; one entry
written; approved texts locked (unlock first); the owner's text copied exactly (no trimming, no
normalising); the file is re-read after editing to prove nothing else changed; the whole config
is validated like `python -m tools.validate_config` on a copy **before** it is written. Then one
`git commit` (only that file) and `git push`; if the push fails (offline) the commit stays and
the answer says "saved, not pushed yet" (the next save pushes both). A save sent from an older
copy of the file (it changed since the app loaded it) is refused ("reload").
`save_author` (Tamil name), `save_styles` (whole styles.yaml text, validated) work the same way.
- Tests (temporary git repo): save writes only that entry (other entries + comments byte-equal);
  Tamil bytes unchanged after a save → load round trip (incl. joiners); approved entry's text
  locked; invalid entry → no file change, no commit; exactly one commit per save; stale copy refused.

**3. Draft with Gemini** — `POST /api/draft` (quote, author, source → English translation + Tamil
meaning drafts) via `agent/llm.py`; same prompt and checks as before (meaning must not repeat
the quote). The drafts are suggestions the owner edits; the quote is never sent back changed.
- Test: FakeLLM answers; incomplete / repeating draft refused; Gemini down → clear message.

**4. Runs** — `app/runs.py`: `create` (mode create / rerender / fresh) and `retry` (run, stage)
start `agent.run` in the background; a second start while one is running is **refused** ("a
Short is being made"). Retry stage = a retry from a build stage (render … publish) re-renders with
the saved music + colour; from an earlier stage reruns the entry's own mode (saved assets reused).
The agent writes a **heartbeat** event every 30 s. After a run that published, `history.json` is
committed and pushed (not for the 2099-01-01 test entry). A **flagged** Short also gets
`CHECK-BEFORE-UPLOAD.txt` (what the Critic found); a later good Short removes it.
- Tests: second Generate refused while the first runs; retry mode mapping; history commit after
  a run; flagged note written / removed (fake agent process).

**5. Progress** — `GET /api/runs` (recent runs: date, mode, state, flagged, duration) and
`GET /api/runs/<run>` (stage rows: group, stage, status, duration, error, cause + fix from
errors.yaml, log tail), read from `events.jsonl`. States: done, running, fallback, failed,
**stalled** (no event or heartbeat for 3 min, or the process is gone without finishing),
waiting. The server keeps a small `runs/<run>/run.json` (pid, date, mode, started) so it can
tell after its own restart.
- Tests: fixture events → every stage with status + duration; known error → cause + fix;
  unknown error → log tail; killed run → stalled (fake clock: 3 min).

**6. Files, Delete, cleanup** — `GET /api/files/<date>/short.mp4 | upload.txt` (from
`Videos\Tamily\<date>`); `POST /api/open_folder` (opens that folder in Windows Explorer);
`POST /api/delete` removes the day's work files and its `Videos\Tamily\<date>` folder (entry
text + history stay); its tracks are first written to `history.json` as `discarded` if not
there yet, so they never repeat. On start, the server cleans work files older than 7 days the
same way (tracks recorded first).
- Tests: delete removes exactly that day; tracks recorded before; cleanup keeps recent days;
  bad date refused.

## Acceptance tests (brief Phase 6)
| Test | How it is checked |
|---|---|
| save writes only that entry and makes one commit | pytest (temp git repo): file diff = that entry only, `git log` +1 |
| Tamil bytes unchanged | pytest: byte equality of quote / author_ta / meaning after save + load, read from config files (never typed) |
| two Generates → one run at a time | pytest (fake agent) + real: second `create` during a real run → refused |
| progress shows every stage with status + duration | pytest on fixture events + real run's `/api/runs/<run>` |
| a killed run shows stalled within 3 min | pytest (fake clock) + real: kill the agent process, `/api/runs/<run>` says stalled within 3 min |
| known error shows cause + fix | pytest + real `--simulate music_no_gpu` run |
| unknown error shows the log tail | pytest + real `--simulate unknown_error` run |

## Risks and fallbacks
- **WSL localhost forwarding** off or broken → the server can listen on WSL's address instead
  (shown at start); checked in slice 1.
- **git push from WSL** uses Windows' credential manager (proven 2026-12-17). Offline → commit
  stays local, pushed with the next save or run.
- **New dependency `ruamel.yaml`** (MIT, free) for comment-keeping YAML edits; PyYAML still reads
  config everywhere else. Tests check PyYAML reads back exactly what was saved.
- **Windows file locks** (video open in a player) → Delete / re-publish give a clear "close the
  player" message (errors.yaml).
- **Server restarted during a run** → the run keeps going; `run.json` + heartbeat let the new
  server show it (running or stalled).

## Secrets
None new. Gemini key stays in `C:\Users\jerom\.tamily\gemini-key` (docs/secrets.md); the server
reads it only to call Gemini and never sends it to the browser or a log.

## Progress log
- 2026-12-19 slices 1-6 built and pushed (5b8fcbd, 620fe12, 9e5fd65, 773a808, a6275aa).
- 2026-12-19 real checks through the real server (`app.api` on :3010 in WSL, trial copy of
  config with the 2099-01-01 entry, own store + Videos folder; nothing committed):
  - **Generate:** `fresh` run done in 168 s (director 6 s, ACE-Step 130 s, render 8 s), every
    stage listed with status + duration; `/api/files/2099-01-01/short.mp4` 200 (571 kB), upload.txt 200.
    upload_text fell back to the template (Gemini repeated author_ta: the safety check, as designed).
  - **Second Generate during it:** 409 "A Short is being made (...): wait until it finishes."
  - **Killed run:** agent process group killed at render -> `stalled` at once (process gone), with
    cause + "Retry stage" fix; the app accepts a new run after.
  - **Killed during music:** the ACE-Step process used to outlive the agent (own session) and would
    keep the GPU busy. Fixed: it gets PR_SET_PDEATHSIG (music/runner.py); real check: killed during
    music_gen -> no music process left, run shows `stalled`. Test: test_music_process_dies_with_the_agent.
  - **Known error** (`--simulate music_no_gpu`): failed at music:gpu_check with errors.yaml cause
    ("GPU is not visible to WSL") + fix.
  - **Unknown error** (`--simulate unknown_error`, after a create): render failed, row shows the
    agent.log tail ending in the RuntimeError.
  - **Delete:** removed the day's work files and its Videos folder (`videos left: False`); no
    agent or music process left after any check.
- Full WSL suite after the fixes: 301 passed, 1 skipped (live Gemini test).

## Gate result
**2026-12-19: PASS.**

Verifier (on 98a2536; WSL suite 301 passed, 1 skipped = live Gemini test; ruff + config OK):

| Test | Result | Evidence |
|---|---|---|
| save writes only that entry, one commit | pass | pytest |
| Tamil bytes unchanged | pass | pytest, byte equality |
| two Generates -> one run at a time | pass | pytest + real run: 409 |
| every stage has status + duration | pass | pytest + real run (194 s, 13 rows) |
| killed run shows stalled within 3 min | pass | pytest (fake clock, real kill) + real kill: at once |
| known error shows cause + fix | pass | pytest + real `music_no_gpu` |
| unknown error shows the log tail | pass | pytest + real `unknown_error` |

Not run for real: the silent-but-alive 3 min case (fake clock only).

Reviewer (4871e11..98a2536): no blockers, 7 should-fix items, all fixed in 36067c8 with tests:
history.json written by two processes without a lock; a discarded row without a quote made the
config invalid; startup cleanup during a run and before the port was ours; author name not locked
after approval (decisions.md 2026-12-11); reused pid; a commit left by a failed push; history of
a run that outlived its server. The fixes themselves were not reviewed by a second agent.

After the fixes: WSL suite 312 passed, 1 skipped. Real `python -m app` in a throwaway clone with
its own remote: second app on the port refused; app restarted mid-run -> run continued (237 s),
old work files kept during it, its history committed and pushed; next start cleaned the old day
and recorded its track; Delete removed the day; config still valid; no processes left.

Known, left as is: a month file that holds only comments loses them on the first save, and a
comment above an entry can end up above a newly inserted day; `git push` sends every commit
waiting on the branch, not only the app's. upload_text fell back to the template in the real runs
checked (Gemini repeats author_ta); worth a look before daily use.
