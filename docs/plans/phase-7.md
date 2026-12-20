# Phase 7 — App screens (plan, approved by the owner 2026-12-19)

**Goal:** the owner double-clicks one shortcut and does everything in the browser: write and approve
entries, Generate, watch progress, retry, preview, copy the upload text, re-make, delete.
Tamily-Front talks only to the local server from Phase 6. No login, no Supabase.

**Out of scope:** the 7-Short week and one forced failure per layer (Phase 8); the full README
(Phase 9); phone access (the app is reachable on the laptop only); uploading to YouTube.

**What exists:** the month, progress, styles and result screens from the old plan (a1e100a) stay as
they look now (English, warm paper colours, Tamil font). They still read Supabase tables and talk
about a "PC worker", a queue, login and Kaggle: all of that goes.

Owner decisions: `docs/decisions.md`, 2026-12-19 "Phase 7".

## Slices (in build order)

**1. Server: what the screens still need** (Tamily-back)
- `app/runs.py`, `app/api.py`: Generate on 2099-01-01 makes a trial copy of the config
  (`tools.trial_entry`) in the run's folder and runs on that. Delete and cleanup of that day do not
  write to the real `history.json`.
- `app/server.py`: `nosniff` + `Referrer-Policy` headers; long cache for `/_next/static/`, none for
  pages and videos (a re-made Short must not show the old video).
- *Test:* pytest: a trial run leaves config/ and history.json byte-identical and makes no commit;
  Delete of the trial day too; headers.

**2. Upload text keeps the good parts** (Tamily-back)
- `agent/publish.py`: prompt says not to use the author's name or the quote's words in any field;
  checks work per field. After the second try: bad `line_*` or hashtags are dropped, a bad title
  becomes the template title, good parts stay. Whole template only when Gemini gives no usable
  answer. Any part replaced -> status `fallback` with a note naming the parts.
- *Test:* pytest per field (the rejected text never reaches upload.txt; locked texts byte-equal);
  5 real Gemini calls on the trial entry: count of full / partly / template before and after.

**3. Front: local API client, Supabase removed** (Tamily-Front)
- `src/lib/api.ts` -> `fetch("/api/...")` with `X-Tamily: 1`; `types.ts`, `progress.ts`, `useRuns.ts`
  use run names and the server's run/stage shape (poll every 5 s). Remove `Login.tsx`, `config.ts`
  Supabase values, `@supabase/supabase-js`, `scripts/serve.mjs`, `BASE_PATH`, Kaggle/queue/worker
  wording. Labels for the music steps (GPU check, Make music, Audio effects, Check music).
- Server not reachable -> "Tamily is not running. Double-click the Tamily shortcut", and the page
  recovers by itself.
- *Test:* vitest: stages and problem cards from recorded real runs (done, fallback, failed, stalled,
  stopped); client sends the header, shows the server's message. `grep -ri supabase src` is empty.

**4. Front: month, entry, styles**
- Save / Approve / Draft / author name / styles on the new API. "Saved, not sent to GitHub yet" is
  shown when a push fails. Author name in use by approved entries: the server's lock message shows.
  Main button is **Generate**; it is off, with the reason, while another Short is being made.
- *Test:* vitest logic + browser test: typing a quote copied from config, saving and reloading gives
  the same bytes; save makes one commit.

**5. Front: progress, result, test tools**
- Progress: live panel, problem cards (View log, Edit styles, Retry stage), latest runs, closed
  "Test tools" section (normal, no GPU, render fails, checks never pass, Gemini limit).
- Result: preview with seeking, **Open folder**, Copy title / description / hashtags, Re-render,
  Regenerate fresh, Delete (asks first; the player lets go of the file before deleting). A flagged
  Short shows "check before upload". Preview still works after the 7-day cleanup; Re-render then
  says why it cannot and offers Regenerate fresh.
- *Test:* browser test for each button against a fake agent (seconds, no GPU).

**6. One start file**
- `Start Tamily.cmd`: if Tamily already answers, only open the browser. Else `npm ci` when needed,
  build only when the source changed since the last build, start `python -m app` in WSL in a
  minimised window, wait until it answers, open http://localhost:3000. A failure stays on screen
  with what to do (WSL missing, build failed, port taken).
- `scripts/make-shortcut.ps1`: the Desktop shortcut "Tamily" (asks Windows for the Desktop path,
  which may be in OneDrive).
- *Test:* real: cold start, second double-click, after a source change, closing the window; time
  each. Close the window during a run: see whether WSL keeps the run going, and show it truthfully
  (running or stalled, then Retry).

**7. Docs:** Tamily-Front `CLAUDE.md` (still describes Supabase), both READMEs, phase log.

## Acceptance tests (brief Phase 7)
Automatic browser tests use `playwright-core` (free, dev only) with the Edge already on the laptop,
against the real server in WSL on port 3010, in a throwaway clone with its own local remote: the
owner's config, history and GitHub are not touched.

| Test | How it is checked |
|---|---|
| save creates a commit | browser test: Save -> +1 commit with only that file, pushed to the clone's remote |
| Generate starts a run and the panel updates every 5 s | browser test + one real GPU run: stages change on screen without reload; requests about 5 s apart |
| Retry stage resumes from that stage | real: `unknown_error` at render -> Retry stage in the browser -> done, same music track, no music step |
| video previews | browser test: the real MP4 plays and seeks in Edge (1080x1920, about 15 s); owner check by eye |
| Re-render keeps music + colour | real run: same track id, prompt, seed and colour before and after |
| Regenerate fresh gives new music + colour and records the old as used | real run: new track and colour; old track `discarded` in the clone's history.json |
| Delete removes the entry's output files | browser test: Videos folder and work files gone; entry text and history stay |
| one start file starts everything (brief goal line) | real: shortcut -> working page; owner check |

**Owner check (about 5 min, steps given at the gate):** shortcut opens the app; Tamil looks right on
every screen; one real entry saved; a test run watched to the end; Copy and Open folder work.

## Risks and fallbacks
- **Video open in the browser blocks Delete** (Windows file lock): the player is emptied first; if
  still locked, the server's "close the file" message shows and Delete can be pressed again.
- **Closing the window may stop WSL and the run**: the run then shows `stalled` with Retry stage.
- **Port 3000 taken** by another program: the start file says so.
- **Regenerate fresh may pick a colour again** when the entry fixes its own colour: the owner's colour
  always wins (Phase 5), so "new colour" applies to entries without one; the dialog says so.
- **Free Gemini limit** during slice 2: at most 20 calls.
- Old Supabase and Kaggle resources are not touched; the owner can delete them.

## Secrets
None new. The front has no keys at all after slice 3; the old Supabase publishable key in its
history was public by design.

## Progress log
- 2026-12-19/20: slices 1-7 built and pushed (both repos).
- **Upload text:** the constant fallback was mostly our own check, which cut Tamil words at vowel
  signs (`docs/decisions.md`). 5 real answers each: 0 fully accepted before, 3 after; good parts of
  the rest are kept. All real Shorts made since then had Gemini's full text.
- **Browser test** (`npm run e2e`, Edge, fake Gemini + music): 14 of 14. Panel every 5.0 s.
- **Real browser test** (`npm run e2e -- --real`, real Gemini + GPU, throwaway clone): 13 of 13 on
  2026-12-20. New Short 3 min; Re-render 12 s with the same track and colour; Regenerate fresh 3 min
  with a new track and colour, the old one `discarded`; a render failure + Retry stage reused the music.
  Panel: typically every 5 s, longest gap 20.5 s while the music model loads (laptop busy). The real
  test therefore allows one gap up to 30 s; the fast test allows 7.5 s.
- **Start file:** cold 4 s, already running 0.3 s, after a source change 16 s, port taken: says so.
- **Closing the window during a Generate:** reopened at once, the run goes on and finishes; left
  closed, WSL shuts down after about 16 s, the run stops and shows `stalled` with Retry stage. The
  Progress page says to keep the window open.
- Found by these tests and fixed: test runs reused music, so "graphics card not found" could not
  fail; solved problems said "the run stopped here"; a stalled run's clock kept counting.
- **For Phase 8:** a one-word made-up author name read back at 0.80 (limit 0.85) in the video check, so
  short real names may be flagged; check with real names. No author has a Tamil name saved yet.
- **Code review (2026-12-20):** no blockers; the locked texts stay exact. Fixed: hashtags, invisible
  characters and Tamil endings could slip past the repeat check; a late Draft/Save answer could
  replace text typed for another day; a run stopped by its entry said "went on"; Re-render was
  offered after a text change; Retry on a fresh run could throw its new music away; a failed start
  was hidden in a minimised window; an author's name being typed had no unsaved warning; a month
  changed somewhere else now keeps the typed text. Left as is: old wording in
  `.claude/hooks/guard.py`; a run may show `stalled` for up to 30 s after the laptop wakes.

## Gate result
**2026-12-20: automatic tests all PASS; gate OPEN until the owner check.** Run by the `verifier` on
back 9f8ccec, front 25ed2f8.

| Test | Result |
|---|---|
| save creates a commit | pass |
| Generate + panel every 5 s | pass: 5.0 s (fast and real); one 18.6 s gap while the real music was made (known, allowed up to 30 s) |
| Retry stage resumes from that stage | pass: render retry, same track, 0 music events |
| video previews | pass (plays, seeks; 1080x1920, 30 fps, h264 + aac, 15.0 s); owner check by eye |
| Re-render keeps music + colour | pass |
| Regenerate fresh | pass: new id, seed, colour; old track `discarded` |
| Delete removes the output files | pass |
| one start file | pass: start file on a spare port, shortcut target right; owner check with the shortcut |

Suite 328 passed, 1 skipped (live Gemini); front 20 unit tests; browser test 17/17; real browser test
(Gemini + GPU) 15/15. The start-file check failed once because the test script was run from the wrong
folder; from the right one it passed. Reviewer: no blockers, findings fixed (progress log).

Owner check: _open_. First real Short made in the app on 2026-12-20 (Thirukkural 391). Found by it:
- Pushes from the app failed (WSL's git had no GitHub sign-in): fixed, real push from WSL proven.
- Four tests depended on the owner's live calendar, authors and history: they use a frozen copy now.
- A correct one-word author name was flagged (read back at 0.80, limit 0.85): **to fix in Phase 8**.
