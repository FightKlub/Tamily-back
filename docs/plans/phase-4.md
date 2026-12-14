# Phase 4 — LangGraph agent

Status: **done — gate PASS 2026-12-14**

## Goal
One command turns a day's approved entry into a finished Short plus `upload.txt`. The steps are
Load job → Director → Validate plan → Asset resolver → Render → Critic → Upload text → Publish,
with the brief's retry limits and the text lock. Every node sends status events.

**Out of scope:** the GitHub Actions workflow and the commit of `history.json` (Phase 5); writing
status events to Supabase (Phase 6: here they go to a local JSON-lines file through the same
interface); the website buttons (Phase 7). The pool refill after Create is started by Phase 5's
workflow.

## Design
- **Run command:** `python -m agent.run --date 2026-12-15 [--mode create|rerender|fresh]
  [--local DIR] [--fake-llm] [--simulate director_invalid|critic_render|critic_asset]`.
  - Storage is the real bucket unless `--local` is given (tests use a folder).
  - Runs where the render runs: WSL or CI.
- **`agent/`** (LangGraph 1.x, MIT, free):
  - `state.py`: pydantic `Entry` and `Plan`; a `RunState` with attempt counters.
  - `llm.py`: Gemini over plain HTTP.
    - The key comes from `GEMINI_API_KEY`, else `~/.tamily/gemini-key` (a folder given by
      `TAMILY_KEY_DIR` is also checked, so WSL can reach the Windows file). It is never printed.
    - It asks for JSON-schema output and retries once on 429.
    - `FakeLLM` stands in for tests.
  - `nodes.py`: one function per node.
  - `graph.py`: edges and routers.
  - `events.py`: the wrapper.
- **Load job**:
  - Reads the entry for the date, `authors.yaml` (`name_ta`), `history.json` and `styles.yaml`.
  - Stops with a clear message if the entry is not `approved`, or if its quote is already in
    history **under another date**. The same date is allowed, so Retry, Re-render and
    Regenerate fresh still work before posting.
- **Director** (Gemini, JSON schema):
  - Input: the approved translation + meaning, the entry's `music` text as a **mood hint**, the
    6 moods, the colour list minus the **previous 4 Shorts' colours**, and the layouts.
  - Output: `{mood, colour, layout}`. It fills only blank fields: the owner's `background` and
    `layout` always win.
  - It never receives a writable copy of the texts. The plan's texts are copied by code from the
    entry.
- **Validate plan**:
  - Schema check, then the text lock: quote, `author_ta`, translation and meaning must be
    byte-identical to the entry.
  - Mood must be in `music_moods`; colour must be a list name or `#RRGGBB`, and (if picked by
    the Director) not among the last 4; layout must exist.
  - **Proposal for your review:** a layout picked by the Director must differ from the previous
    Short's layout, so layouts rotate (Phase 8 test).
  - Invalid → Director once more → still invalid → **Style default** (`styles.yaml` defaults,
    with the colour stepping past the last 4), with status **fallback**.
- **Asset resolver**: `tools/assets.resolve` (Phase 3).
  - Music: the saved track on a retry with unchanged text, else a pool track of the mood, else a
    **live Kaggle job** with status **waiting** ("waiting for Kaggle"). The live job uses the
    Phase 2 runner for one track, then puts the WAV at `entries/<date>/music.wav`.
  - Background: the plan's colour.
  - `--mode fresh` = Regenerate fresh: new music + colour, old ones recorded as discarded.
- **Render**: `tools/render.render` (Phase 1), using the downloaded music.
- **Critic** (`tools/critic.py`), returning a list of failed checks, each marked **render** or
  **asset**:
  - **render faults**: length 15 s ± 0.05, 1080×1920, 30 fps, H.264 + AAC; OCR of a mid frame
    (Tamil ≥ 0.85, English ≥ 0.95 similarity, the Phase 1 helpers moved into `tools/ocr.py`);
    the four blocks in order (from OCR line positions); author line in Tamil script; no
    "Tamily" or handle in the OCR text; block centre above the frame centre.
  - **asset faults**: loudness −14 ± 2 LUFS and no silence (FFmpeg `ebur128` / `silencedetect`);
    background = the plan's colour, flat, breathing (`check_background`, edges region).
- **Retry router**: at most 2 retries.
  - A render fault → Render.
  - An asset fault → Asset resolver: silent or quiet music gets a fresh track (the bad one is
    recorded as used); a wrong colour gets re-rendered with the plan colour.
  - After 2 retries → **Human review**: it still goes on to Upload text and Publish, but the run
    is **flagged**.
- **Upload text**:
  - Gemini writes only the title (≤ 100 characters, enforced) and the description lines
    (Tamil + English) plus hashtags.
  - **Code** inserts the quote, `author_ta`, translation and meaning **byte-for-byte**.
  - Gemini fails twice → the fixed template, with status **fallback**. Its draft layout is
    below for your review.
- **Publish**:
  - Uploads `short.mp4` + `upload.txt` to `entries/<date>/`.
  - Appends to `config/history.json`: date, quote, background colour, music prompt + `music_seed`
    + `music_track`, layout, status `published`, `flagged`.
  - Adds every retired track as `discarded`.
  - The commit of `history.json` happens in Phase 5.
- **Status events** (`events.py`):
  - One decorator wraps every node and emits start, end and failure, with group
    (plan/assets/build), stage, status (done/running/fallback/failed/waiting), times, error, and
    a log tail matched against `errors.yaml`.
  - The sink is the JSON-lines file `runs/<run>/events.jsonl`. Phase 6 swaps in Supabase.
- **Config**: `config/agent.yaml` (+ schema) holds `gemini_model`, `recent_colours: 4`,
  `max_retries: 2` and the template hashtags.
- **Dependency**: `langgraph` (and what it pulls in) added via `uv add`.

`upload.txt` layout (draft for your review; the bracketed parts are filled by Gemini, the rest is
copied by code):
```
TITLE
<Tamil title> | <English title>            (≤ 100 characters)

DESCRIPTION
<quote>
— <author_ta>

<translation>

<meaning>

<one Tamil + one English line about the quote>
Source: <source>

HASHTAGS
#Tamil #TamilQuotes #Shorts <3–5 more>
```

## Slices (build order; test first)
1. **State + config + LLM client.**
   - Files: `agent/state.py`, `agent/llm.py`, `config/agent.yaml`, `config/schemas/agent.schema.json`.
   - Tests: models validate; FakeLLM; the Gemini client with a fake HTTP layer (endpoint, key
     header, JSON schema, 429 retry, key never in errors). A `live` test hits real Gemini when the
     key file exists. **That live call picks the model**, and I'll tell you which.
2. **Load job + Director + Validate + Style default.**
   - Tests:
     - Director fills only the blanks.
     - The owner's colour and layout win.
     - The last 4 colours are avoided.
     - `director_invalid` → one retry → style defaults with status fallback.
     - Text lock: a plan whose texts were changed in any way (even one invisible joiner) is
       rejected.
     - Not approved / quote used on another date → stop.
3. **Critic** (`tools/critic.py`, `tools/ocr.py`, WSL).
   - Tests: a good render passes; each fault is detected and classed (wrong length,
     no-text frame, silent audio, wrong colour, text below centre).
4. **Graph + retry router + human review + events.**
   - Tests (fakes for the LLM, Kaggle and the render where the speed needs it):
     - `critic_render` → back to Render.
     - `critic_asset` → back to the Asset resolver.
     - It stops after 2 retries with `flagged`.
     - Every node emits start and end.
     - A known error matches `errors.yaml`.
5. **Upload text + Publish.**
   - Tests:
     - The quote, author, translation and meaning in `upload.txt` are byte-identical.
     - The title is ≤ 100 characters.
     - Gemini failing gives the template, with status fallback.
     - Publish puts both files in the store and appends history (published + discarded entries).
6. **End to end** (WSL, local store, fake LLM), then one **real** run:
   - The real run uses Gemini and the real bucket, with a pool track, on a test date.
   - Afterwards I delete it and record its track as used.
   - You look at the MP4 + `upload.txt`.

## Acceptance tests (brief Phase 4, verbatim → how checked)
| Brief test | How it is checked |
|---|---|
| "normal entry end-to-end → valid MP4" | `tests/test_agent_e2e.py::test_normal_entry_makes_valid_short` (WSL: real render + Critic, local store, fake LLM) + one real run (owner looks at it) |
| "Director fills blanks" | `tests/test_director.py::test_fills_only_blanks`, `::test_owner_fields_win`, `::test_avoids_last_4_colours` |
| "forced invalid plan retries once then style defaults" | `tests/test_graph.py::test_invalid_plan_retries_once_then_defaults` (`director_invalid`) |
| "forced Critic failure routes to Render / Asset resolver correctly, stops after 2 attempts with human-review flag" | `test_graph.py::test_critic_render_fault_goes_to_render`, `::test_critic_asset_fault_goes_to_asset_resolver`, `::test_stops_after_2_and_flags` |
| "quote in output identical to input in every test" | a shared fixture checks after **every** agent test that plan, `upload.txt` and history hold the quote, author, translation and meaning byte-for-byte |
| Status-event wrapper (brief §6.2) | `tests/test_events.py` |
| Earlier phases still pass | Windows `uv run pytest -q`, `scripts/wsl-test.sh`, `uvx ruff check .` |

## Risks and fallbacks
- **Gemini free-tier limits** were not on the docs page.
  - About 2–4 calls per Short is far below any free limit.
  - 429 → one retry, then the Director falls back to style defaults, and Upload text to the
    template. The run never fails because of Gemini.
- **Tamil from Gemini** (titles): it is only used in titles and description lines, never in the
  locked texts. A poor title can be edited by you before upload.
- **OCR is never byte-exact for Tamil**: the similarity thresholds (decisions.md) are used, and
  the byte-exact lock is checked on the plan and on `upload.txt`.
- **WSL only** for render + Critic: the agent tests that render run in WSL. The Gemini key is
  read there through `TAMILY_KEY_DIR=/mnt/c/Users/jerom/.tamily`.
- **LangGraph pulls in `langchain-core`**: acceptable, since it is MIT and free. If it is too
  heavy, the fallback is a plain-Python state machine with the same nodes.

## Secrets needed
| Secret | Where |
|---|---|
| Gemini API key (local, slices 1 and 6) | File `~/.tamily/gemini-key`. Get a key at aistudio.google.com → **Get API key** (free, no card), copy it, then run in PowerShell: `(Get-Clipboard -Raw).Trim() \| Set-Content -NoNewline -Encoding ascii "$HOME\.tamily\gemini-key"`. Never paste it into chat. |
| `GEMINI_API_KEY` (Actions) | Already in `docs/secrets.md`; first used in Phase 5. |
| Supabase secret key (local) | Already saved (Phase 3). |

## Progress log
- 2026-12-14 — **Slice 1**: `langgraph` 1.3.3 (MIT) added. Added `agent/state.py`,
  `agent/llm.py` (Gemini over plain HTTP, `generateContent` + `responseJsonSchema`, key in the
  `x-goog-api-key` header only) and `config/agent.yaml` + schema.
  - **Live model test:** `gemini-3.5-flash-lite` answered in 1.2 s, `gemini-3.6-flash` in 7.8 s,
    `gemini-3.1-flash-lite` 2.4 s. `gemini-3.8-flash` answered 503 (busy); the 2.5 models are
    retired (404). Chosen: **3.5-flash-lite**, then 3.6-flash and 3.1-flash-lite as backups. A
    404 or 5xx moves on to the next model; a 429 does not.
- **Slice 2**: `agent/plan.py` (Load job, Director, Validate, Style default). 23 tests: blanks
  filled, owner fields win, last-4 colours, layout rotation, text lock (joiner / space / leading
  space on all 4 texts), forced invalid plan, Gemini down.
- **Slice 3**: `tools/ocr.py` holds the Phase 1 helpers, moved. `tools/critic.py` routes each
  fault (render / music / colour). WSL tests pass for:
  - a good Short;
  - wrong length, silent music, wrong colour, no text, a channel handle, text below centre,
    and an author name not in Tamil.
- **Slices 4–5**: `agent/graph.py` (LangGraph StateGraph), `agent/events.py` (one wrapper,
  errors.yaml matching), `agent/publish.py`, `agent/run.py`.
  - 15 routing tests with fakes.
  - Bug found: `upload.txt` written as text on Windows turned `\n` into `\r\n` → now
    written as exact bytes.
- **Slice 6**: WSL end-to-end with the real render + Critic passes.
  - **Real run** on test date 2099-01-01: real Gemini + the real bucket, in a temporary config
    copy (placeholders = copies of the quote; the real content file was untouched).
    - Director chose calm / clay / tamil_large; pool track `calm-67f11bd9`; Critic passed, no
      retry, nothing flagged.
    - **Found:** Gemini's Tamil title *was the quote itself* (a model retyping the quote,
      rule 2). Any Gemini line containing the quote or meaning, or a ≥ 0.6-similar copy, is
      now rejected; then a retry, then the template. The rerun title was Gemini's own words.
    - **Found:** on the rerun the Director picked "hopeful" while the reused track is calm.
      The plan and history now follow the reused track's mood.
  - **Found:** `validate_config` counted discarded rows and the entry's own published row as
    "already made" → now only published rows of other dates count.
  - Tests: Windows 225 passed (live incl.), WSL 278 passed (8 skipped: live only); ruff clean; config OK.
- Cleanup: `entries/2099-01-01/` deleted; `calm-67f11bd9` recorded in `history.json` as
    `discarded`; pool calm 1/2 (the Phase 5 refill tops it up).
  - The owner's look: `runs/2099-01-01-192436/short.mp4` + `upload.txt` (local copies).

## Gate result
**2026-12-14 — `/phase-gate 4`: PASS**

Verifier (before review fixes): 8 of 9 checks passed. The fail: `tools/critic.py` had the Tamil
Unicode-range regex with literal Tamil characters; it now uses `\u0b80-\u0bff` escapes.

After the fixes:
- ruff clean; config OK.
- Windows: 239 passed (live Gemini + live bucket ran).
- WSL: 292 passed, 8 skipped (live-only).
- No Tamil literals in code; no secrets in git.
- The bucket holds only `pool/` (calm 1/2); history.json has 1 row (`calm-67f11bd9`, discarded).

| Brief test | Result |
|---|---|
| Normal entry end-to-end → valid MP4 | pass (`test_agent_e2e.py` with the real render + Critic; `test_normal_entry_publishes`; real run on 2099-01-01) |
| Director fills blanks | pass (`test_fills_only_blanks`, `test_owner_fields_win`, `test_avoids_last_4_colours`, `test_music_hint_reaches_the_director`, `test_layout_rotates_when_director_picks`) |
| Forced invalid plan retries once then style defaults | pass (`test_invalid_plan_retries_once_then_defaults`, `test_gemini_down_director_falls_back_to_defaults`) |
| Forced Critic failure routes to Render / Asset resolver, stops after 2 with human-review flag | pass (`test_critic_render_fault_goes_to_render`, `test_critic_asset_fault_goes_to_asset_resolver`, `test_colour_fault_rerenders_with_same_music`, `test_stops_after_2_and_flags`, `test_critic.py`) |
| Quote in output identical to input in every test | pass (`assert_text_lock` after every graph and e2e run; text-lock and upload tests) |
| Status-event wrapper | pass (`test_every_node_emits_running_then_end`, `test_failure_event_matches_errors_yaml`) |
| Owner looks at the real run's MP4 + upload.txt | **owner check (optional, not blocking)**: `runs/2099-01-01-192436/` |

Reviewer: nothing blocking. Every should-fix and nit is fixed, with tests:
1. Gemini text may no longer contain **part** of the quote or meaning (2 Tamil words in a row),
   the **translation** (4 words in a row) or `author_ta`. Near copies at ≥ 0.6 similarity are
   rejected too.
2. Regenerate fresh: a discarded track's history row keeps its colour. The Director never gets
   the colour being replaced, nor any colour this date discarded before (brief §9).
3. On a Gemini 429 the client waits 20 s once, then tries the next model. A 403 (not on the
   free tier) also moves to the next model.
4. A missing month file, date or author, or an incomplete entry, stops cleanly (stop event,
   exit 1) instead of crashing.
5. `--mode rerender` stops with a clear message if this date has no saved music and colour
   (cleaned up, or the text was edited); otherwise it keeps both.
6. The Critic's position check now measures the text box in the **video frame**, not the layout.
7. The channel check looks for "tamily" only; a bare "@" is a common misread of Tamil letters.
8. If every colour is blocked, the colour used longest ago comes back; the choice is never empty.
9. Colour and layout rotation go by **date**, not by the order rows were added to history.

