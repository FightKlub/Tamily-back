# Tamily — Project brief

Channel name: **Tamily** (the PDF calls the project "Tamil Visionaries"; same project).

Origin: `Tamil_Visionaries_Project_Brief.pdf` (2026-12-11), transcribed here, **plus owner updates
of 2026-12-11** (marked ⟨owner update⟩): Google Drive removed → Supabase Storage; output delivered
from Supabase Storage; channel renamed. **Owner updates of 2026-12-12** (marked ⟨owner update 2026-12-12⟩): music is
**made ahead of time on Kaggle into a mood pool** (2 ready tracks per mood) so Create never waits for
Kaggle's GPU queue; the job is written into the notebook code (no `job.json` dataset). Reasons and
test results: `docs/reports/2026-12-12-kaggle-music-wait.html`, `docs/decisions.md`.
**Owner update 2026-12-17** (marked ⟨laptop⟩): **everything runs on the owner's laptop**
(RTX 3050 Ti 4 GB). Music is made by ACE-Step 1.5 on the laptop GPU when the owner presses
Generate; Supabase, GitHub Actions, Kaggle and the mood pool are removed; GitHub only stores the
code, config and `history.json`. Where this file still mentions them in Part A, the ⟨laptop⟩
sections below win.
**This file is now the source of truth**; the PDF is the
original and is superseded where they differ. Log further changes in `docs/decisions.md`.

**How to use:** Part A = requirements. Part B = technical design. Part C = phased build plan with
acceptance tests. One phase at a time; never start a phase before the previous phase's tests pass.
Anything not written here is **not decided** — ask the owner. Every tool/service must be **free**
(no payment, no credit card).

---

## Part A — The channel

### 1 Motive and purpose
Faceless YouTube channel for the Tamil-speaking community (Tamil Nadu + worldwide).
- Purpose: bring back the words of Tamil thinkers, poets, writers, political leaders (e.g. Periyar,
  Anna, Kamarajar, and many others of different philosophies).
- Content: short lines from Tamil literature, Sangam age → modern; song lines may be quoted.
  Soothing background music + background animation where needed.
- Only **deceased** Tamil authors/poets/philosophers/leaders. Living people excluded.
- Faceless: no person on camera.

### 2 Format of every video
- YouTube **Shorts only**, vertical, **15 s max**.
- One short literary line (~two lines) per Short, with author and source.
- On-screen text, top → bottom: (1) Tamil words, (2) "— Author" directly below, **author name in
  Tamil script**, (3) English translation, (4) meaning **written in Tamil**. All four appear
  **together, as a single still image, for the whole Short**, **slightly above centre** (clear of
  YouTube's bottom UI). Not sequential, not animated. ⟨owner update 2026-12-21⟩ The owner can choose
  **"No author"** for a day (`author_id: none`): then there is no author line at all, on the video or
  in the upload text. A day with nothing chosen still cannot be approved.
- **Fades:** 0.5 s fade-in and 0.5 s fade-out, picture and music together.
- Owner prepares a **monthly content document**: one entry per day (Tamil text, author, source,
  meaning, English translation).
- Soothing background music, original and AI-generated (§3.3).
- **Background colour rule:** earthy colours only; **plain — one colour, no mixing** (no gradients,
  no multi-colour scenes). Colours only from the **owner's list in `styles.yaml`**. **Slow breathing
  motion**: whole colour gently brightens and dims; never introduces a second colour. Applies to
  every background instruction, owner-written or Director-filled. ⟨owner update 2026-12-13⟩ An entry's
  `background` is a colour **name from that list or an exact `#RRGGBB`**; anything else is rejected.
- **No channel name or handle** on the video.
- Font: classic, traditional (book-like, literary) Tamil font.
- Music mood matches the quote's mood (calm, proud, sad, hopeful…), always slow and soothing.
- Text colour: chosen automatically (light or dark) for best contrast with the background.
  ⟨owner update 2026-12-20⟩ A list colour can have its own font colour (`text` in `styles.yaml`).
- One Short live daily at **5:00 pm IST**. Owner **uploads manually**; system only produces the
  video file and its upload text.

### 3 Decisions already made
**3.1 Source material**
- `Tamil_Visionaries.pdf` (93 numbered people, birth/death years, works) is the source list → see
  `docs/authors.md`.
- The Tamil quote is written by the owner and appears **exactly as written**. No AI model may write,
  translate, correct or retype it.
- English translation and meaning are **drafted by Gemini** in the local app's editor; owner edits and
  marks the entry **approved**. After approval they are locked and shown exactly as approved.
  Unapproved entries cannot be generated.

**3.2 Copyright**
- India: protected 60 years after author's death unless nationalised by the TN government.
  Classical texts free; modern commentaries/translations of them may not be.
- Bharathiyar and Bharathidasan nationalised (safe). Film lyrics (Kannadasan, Vaali,
  Na. Muthukumar…) owned by labels → Content ID risk; owner accepted it, decides case by case.
- Owner handles copyright themselves. **The system does not block any author.**

**3.3 Music**
- No existing songs, nor slowed/reverbed versions of them.
- Generated by an AI music model from text instructions; owner edits instructions, not music.
- Target feel: slow, soothing, nostalgic, Ilaiyaraaja-era spirit. ⟨owner update 2026-12-20⟩ The sound of
  a 1980s South Indian film orchestra: strings, flute, cello, piano, nylon guitar, harp (the model
  cannot play veena, tabla and other Indian instruments: measured, `docs/decisions.md`).
  **Describe the sound; never name the artist or a song in prompts.**
- Slow-down + reverb applied **after** generation to our own track (allowed).
- **Suno free plan must not be used** (non-commercial only).

**3.4 Human involvement** — minimum. Owner only edits instructions (text, background look, music),
reviews each finished video, uploads it themselves.

**3.5 YouTube monetisation (avoid "inauthentic content")**
- Rotate several layouts and earthy colours (one plain colour per Short).
- **No Short ever posted again:** each quote used once; every Short gets newly generated music and
  background (tracked in `history.json`, checked across all months).
- Show owner-approved English translation and meaning with every quote.

**3.6 Cost** — everything free. No paid APIs, hosting, or GPU.

---

## Part B — Technical design

### 4 System overview ⟨laptop⟩
Owner opens a **local web app** on the laptop: view/edit instructions, press **Generate**, watch
progress, get the MP4 + upload text in a folder. Behind it the agent pipeline makes the video on
the same laptop.

**4.1 Stack**

| Part | Technology |
|---|---|
| Owner's app | Tamily-Front (Next.js static export), served **only on the laptop** (localhost) by the local server. No login (nothing is reachable from outside the laptop). |
| Local server | Python (in `Tamily-back/app/`), runs in WSL: config read/save + git commit/push, Draft with Gemini, Generate, progress, output files |
| Agent orchestration | LangGraph (Python), run by the local server, one run at a time |
| Music model | **ACE-Step 1.5 turbo** (MIT; commercial use OK), planner LM off, on the laptop GPU in its 4 GB setting (model parts kept in system memory, INT8) |
| Background | FFmpeg in code: one plain earthy colour from owner's list, slow breathing; **no AI model, CPU only** |
| Audio FX | pedalboard (Python) or FFmpeg filters |
| Text rendering | Pillow + libraqm (correct Tamil shaping); Tamil font for Tamil words + meaning, English font for translation |
| Video assembly | FFmpeg |
| Checks | ffprobe, Tesseract with Tamil data |
| LLM | Gemini API free tier: Director; drafts of English translation + Tamil meaning; Tamil + English upload text |
| Progress | `runs/<run>/events.jsonl` (status events), read by the local server |
| Output | An output folder on the laptop: `<date>/short.mp4` + `upload.txt` |
| Code/config | `FightKlub/Tamily-back` (pipeline, app server, config, `history.json`); `FightKlub/Tamily-Front` (app screens). Edits are committed on the laptop and pushed. |

**4.2 Platform facts**
- Laptop: RTX 3050 Ti Laptop **4 GB VRAM**, 16 GB RAM (WSL limited to 12 GB), i7-11800H, about
  34 GB free on C:. ffmpeg, Tesseract and Pillow with libraqm only work in **WSL Ubuntu**, so the
  pipeline, music and server run there; WSL forwards `localhost` to Windows.
- ACE-Step 1.5's makers list a ≤ 4 GB setting: turbo DiT only, no LM, CPU offload, INT8. Speed
  on this laptop: see `docs/decisions.md` (benchmark 2026-12-18).
- Shorts are made only while the laptop is on and the app runs (accepted by the owner).
- Assets saved per entry so a retry of the same Short doesn't regenerate its music. Assets
  **never shared between different Shorts**.
- Plain FFmpeg `drawtext` breaks Tamil letter joining → use Pillow + libraqm.

### 5 End-to-end flow ⟨laptop⟩
1. Owner opens the local app (one start file on the laptop).
2. **Save** writes the monthly content file / `styles.yaml`, then commits and pushes to GitHub.
3. **Generate** starts one agent run (one at a time); it reads the config as saved at that moment.
4. LangGraph: Director → Validate plan → Asset resolver → Render → Critic → Upload text → Publish.
5. Asset resolver: this entry's saved music (retry), else **ACE-Step 1.5 on the laptop GPU** makes
   a new track (status "making music"); the background is made in code from the chosen colour.
6. Publish writes MP4 + `upload.txt` to the output folder and appends `history.json`, which is
   committed and pushed.
7. Every stage writes status events; the app reads them every 5 s.

### 6 LangGraph agent
**6.1 Nodes**

| Node | Responsibility |
|---|---|
| Load job | Read the day's entry from the monthly file + `history.json`. Stop if quote already in history or entry not `approved`. |
| Director | Via LLM: read approved translation + meaning, decide **mood** (one of `styles.yaml` `music_moods`; ⟨laptop⟩ the music is made from that mood's prompt with a fresh seed), fill blank fields: background colour from owner's list, layout. Uses style bank, avoids any background already in history (⟨owner update 2026-12-13⟩ music uniqueness = **prompt + seed together**; a pair in history is never made again). **Never touches quote, meaning, translation.** |
| Validate plan | Schema check. Tamil words, English translation, meaning **byte-identical** to source entry (text lock). |
| Asset resolver | Music: this entry's saved track (retry only), else ⟨laptop⟩ ACE-Step 1.5 on the laptop GPU. Background: plain earthy colour with breathing, in code. |
| Render | Call render tool (§8). |
| Critic | Length = 15 s, resolution, loudness, silence, OCR of a frame vs Tamil words / translation / meaning, all four blocks present in order, no channel name, author name in Tamil script, block slightly above centre, background a single plain earthy colour. |
| Upload text | Gemini writes ready-to-paste title, description, hashtags in **Tamil and English** → `upload.txt`. Any quote/translation/meaning copied exactly as approved. Title ≤ 100 chars. |
| Publish | ⟨laptop⟩ Write MP4 + `upload.txt` to the output folder (entry's folder); append `history.json` (committed + pushed). |

**6.2 Edges and limits**
- Validate invalid → Director (one retry). Invalid twice → **Style default** (style-bank defaults) → Asset resolver.
- Critic pass → Upload text → Publish → End.
- Critic fail → **Retry router** (max 2 attempts): render fault (text, encode) → Render; asset fault
  (silent music, wrong background colour) → Asset resolver.
- More than 2 attempts → **Human review**: still published, but **flagged** in the app.
- Every node wrapped to emit status events (start, end, failure) without per-node duplication.

### 7 Music on the laptop ⟨laptop⟩
Replaces the Kaggle job and mood pool. Steps per track, same as the old notebook:

| Step | Detail | On failure |
|---|---|---|
| GPU check | CUDA available, VRAM | Stop with a problem report |
| Music gen | ACE-Step 1.5 turbo, 18 s, mood prompt + fresh seed, `[Instrumental]`, planner LM off | Retry once (new seed); then stop with a problem report |
| Audio FX | ~0.9× speed, reverb, low-pass, normalise to −14 LUFS | — |
| Validate | length, silence, loudness | Stop with a problem report |
| Save | WAV + `manifest.json` in the entry's asset folder (reused by Retry / Re-render) | — |

ACE-Step runs in its own Python environment (`~/.tamily-music`), started by the agent as a
separate process so the GPU memory is freed when it ends. Each step writes a status event.

### 8 Render tool
1. Inputs: Tamil text, English translation, meaning (locked), layout (fonts, boxes, palette), earthy
   colour, processed music.
2. Background: FFmpeg 1080×1920, 15 s, single colour, slow breathing (brighten/dim), that colour only.
3. Text colour: the list colour's own `text`, else light or dark, whichever has higher contrast.
4. Pillow + libraqm; classic Tamil font for Tamil words, author line, Tamil meaning; English font
   for translation. All blocks drawn into **one still text image**, stacked: Tamil words,
   "— Author" (Tamil script), English translation, meaning. Block slightly above centre. No channel name.
5. Fit check: any block overflowing its box → shrink font or wrap, render again.
6. Text overlay: transparent PNG.
7. Composite: FFmpeg overlay of the one text image on the background, visible all 15 s.
8. Audio mux: trim to 15 s.
9. Fades: 0.5 s in/out, picture and music.
10. Encode: H.264, 30 fps, AAC, 1080×1920, 15 s.
11. Errors: any FFmpeg error → error report (stage + stderr) as a status event.
12. Output: `short.mp4` → Critic → Upload text.

### 9 Progress and problem reporting (local app)
- Run header: run number, date, quote, overall state, progress bar, "stage X of Y", elapsed.
- Stages grouped **Plan** (LangGraph), **Assets** (music + background), **Build** (LangGraph), each with icon + duration.
- Statuses: **done, running, fallback, failed, stalled, waiting**.
- Problem card for failed/fallback stage: where, error, likely cause, action taken, suggested fix;
  buttons **View log, Edit styles, Retry stage**.
- Status event:
  ```json
  {"run": 42, "group": "assets", "stage": "music_gen", "status": "failed",
   "started": "10:07:12", "ended": "10:13:22", "error": "CUDA out of memory",
   "log_tail": "...last 40 lines..."}
  ```
- Heartbeat every 30 s while running; none for 3 min → **stalled**.
- Likely cause + fix from `errors.yaml` (e.g. "out of memory" → shorter gen/smaller settings;
  "429" → LLM rate limit; "font" → Tamil font missing). Unknown → last log lines.
- **Retry stage** reruns from that stage, reusing outputs already made for this entry.
- Redo a finished Short (before posting): **Re-render** (same music + colour; only text/layout
  re-rendered) and **Regenerate fresh** (same text, new music + new colour; discarded music and
  colour recorded in `history.json`, never used again).

### 10 Configuration files
**10.1 Monthly content file** — `config/content/YYYY-MM.yaml`, one entry per day:
```yaml
- date: 2026-12-15
  quote: "<Tamil text exactly as the owner wrote it>"
  author: "Kaniyan Poongundranar"
  source: "Purananuru 192"
  background: "terracotta"   # ⟨owner update 2026-12-13⟩ list name or #RRGGBB
  music: "slow veena and flute, soft strings, nostalgic, 65 BPM, no vocals"
  layout: "centered_serif"
  meaning: "<meaning in Tamil: Gemini draft, edited by the owner>"
  translation_en: "<English translation: Gemini draft, edited by the owner>"
  approved: true
```
Example quote: யாதும் ஊரே யாவரும் கேளிர். Blank `background` / `music` / `layout` → Director fills from `styles.yaml`.

**10.2 Other files**

| File | Purpose |
|---|---|
| `styles.yaml` | Style bank: layouts, owner's allowed earthy colours, music prompt ideas per mood, defaults |
| `history.json` | Every Short ever made: date, quote, background prompt, music prompt + ⟨owner update 2026-12-13⟩ `music_seed` (+ `music_track`), layout |
| `errors.yaml` | Error text → likely cause → suggested fix |
| `manifest.json` | ⟨laptop⟩ Written by the music step: prompt, seed, outputs and pass/fail flags per step |

### 11 Security ⟨laptop⟩
- The local server listens on the laptop only (`localhost`), so no login is needed.
- The Gemini key stays in `C:\Users\<owner>\.tamily\gemini-key`; git push uses the Windows
  credential manager. Nothing secret is committed or sent to the browser.

### 12 Decided and still open
**Decided:** ⟨laptop⟩ everything on the owner's laptop (local app, ACE-Step on the laptop GPU,
output folder, git push); Gemini free API (Director, drafts); Tamil/translation/meaning as one still image in that order; plain
earthy single colour with breathing; classic Tamil font; mood-matched music; auto text colour; one
Short per Generate; meaning in Tamil; 0.5 s fades; upload text Tamil + English; author in Tamil
script; text slightly above centre; Re-render + Regenerate fresh; two repos.

**Open — ask the owner:** (1) exact earthy colour values for `styles.yaml`; (2) exact classic Tamil
font and English font (free to use); (3) anything else not written here.

---

## Part C — Build plan (each phase: build, then its tests must pass)

**Phase 0 — Repos and setup.** Repos already exist: `FightKlub/Tamily-Front` (public, Next.js only)
and `FightKlub/Tamily-back` (private) with `agent/`, `tools/`, `kaggle/`, `config/`, `supabase/`,
`.github/workflows/`. Config files with Part B fields; a Tamil font. Owner already has Kaggle API
token, Supabase project `mznilrbfkcvarvxmewst`, Gemini key. **Never ask for a secret in chat**:
for each one tell the owner where to paste it (`docs/secrets.md`). Supabase: Auth (owner only),
status table with RLS, **private Storage bucket**, Edge Function placeholder. Gemini key → Actions
secret + Edge Function secret. Resolve §12 open items.
*Done when:* repo exists, config files validate against schemas, decisions recorded in repo.

**Phase 1 — Render tool.** `tools/render.py`: Tamil words, translation, meaning, layout,
background, music → 15 s 1080×1920 MP4 (§8), with fit check, fades, trim, error reporting.
*Tests:* renders with sample still + sample audio; Tamil shaped correctly (visual + Tesseract OCR);
blocks in order Tamil, translation, meaning; long text shrinks/wraps, never overflows; ffprobe:
15 s, 1080×1920, 30 fps, H.264 + AAC; every layout in `styles.yaml` renders.

**Phase 2 — Kaggle asset generator.** Notebook in `kaggle/`: job.json, GPU check, ACE-Step,
audio FX, validate, outputs + manifest; failure handling per §7.2. Actions-side scripts: upload
job.json, push kernel, poll with timeout, download + check manifest. ⟨owner update 2026-12-12⟩ Batch job (several
tracks per run) and the pool planner (what to make to reach 2 per mood).
*Tests:* manual run → 15 s processed music at −14 LUFS; forced failures (no GPU, music error) give
correct manifest flags; timeout stops the run with a problem report.

**Phase 3 — Asset store + background generator.** Save assets to the Supabase Storage bucket
under entry date for retry reuse (⟨owner update 2026-12-13⟩ only while the entry's text is unchanged); Delete action + automatic cleanup after N days. Background generator: one owner colour, slow breathing, 1080×1920, 15 s.
*Tests:* retry of same entry reuses assets and skips Kaggle; a different entry never gets another
entry's assets; every background is a single owner-list colour (frame sampling) with visible breathing.
⟨owner update 2026-12-12⟩ Mood pool in the bucket (`music_pool.json` + WAVs): add/take/remove; a taken track is gone from
the pool and never offered again.

**Phase 4 — LangGraph agent.** All §6 nodes/edges with retry limits; text lock; Critic checks;
status-event wrapper. ⟨owner update 2026-12-12⟩ Asset resolver takes an unused pool track of the plan's mood; empty mood →
live Kaggle job with a "waiting for Kaggle" status.
*Tests:* normal entry end-to-end → valid MP4; Director fills blanks; forced invalid plan retries
once then style defaults; forced Critic failure routes to Render / Asset resolver correctly, stops
after 2 attempts with human-review flag; quote in output identical to input in every test.

⟨laptop⟩ Phases 0–4 are done. The cloud phases (Actions workflow, Supabase status store,
Supabase website) were built and then **removed on 2026-12-17**; Phases 5–9 are now:

**Phase 5 — Music on the laptop.** `music/`: ACE-Step 1.5 turbo in its own environment, started
by the asset resolver as a separate process; GPU check, generation, audio FX, validate, manifest
(§7). Remove `kaggle/` and the Supabase half of `tools/storage.py`; the asset store is a local
folder.
*Tests:* one track = 18 s processed music at −14 LUFS with no vocals (owner listens); peak GPU
memory fits 4 GB; forced failures (no GPU, generation error) give a problem report; retry of the
same entry reuses its music; a different entry never gets another entry's music; prompt + seed
already in history is never made again.

**Phase 6 — Local server.** `app/` in Tamily-back: serves the built app and an API on localhost —
load/save config (validated like `tools.validate_config`, Tamil byte-for-byte, then git commit +
push), Draft with Gemini, Generate / Re-render / Regenerate fresh / Retry stage (one run at a
time), progress from `events.jsonl` (heartbeat + stalled), output files, Delete.
*Tests:* save writes only that entry and makes one commit; Tamil bytes unchanged; two Generates →
one run at a time; progress shows every stage with status + duration; a killed run shows stalled
within 3 min; known error shows cause + fix; unknown error shows the log tail.

**Phase 7 — App screens.** Tamily-Front rewired to the local server: no login, no Supabase. Month
editor (Draft with Gemini → Approve), styles editor, Generate, live progress panel with problem
cards + Retry stage, MP4 preview + open folder, title/description/hashtags with Copy, Re-render,
Regenerate fresh, Delete. One start file on the laptop starts everything.
*Tests:* save creates a commit; Generate starts a run and the panel updates every 5 s; Retry stage
resumes from that stage; video previews; Re-render keeps music + colour; Regenerate fresh gives new
music + colour and records the old as used; Delete removes the entry's output files.

**Phase 8 — End-to-end.** A week (7 Shorts) from the app; ≥1 forced failure per layer (LLM, music,
render, Critic); uniqueness across months (quote, background, music prompt + seed); layouts rotate;
total cost zero; laptop stays within GPU memory and disk.

**Phase 9 — Completion.** Owner edits, Generates and gets a correct 15 s Short without code; every
failure visible with where/why/what-to-do; all Phase 1–8 tests pass; README covers setup, adding
authors/styles, and recovery from each known error.

### 14 Non-negotiable rules
1. Free tools and services only. 2. Never alter the Tamil quote. 3. Never use existing songs or
edits of them; music is generated. 4. Shorts only, ≤ 15 s, 1080×1920. 5. Only deceased authors and
leaders. 6. System produces video + title/description/hashtags; owner uploads. 7. Secrets never
leave the owner's key files (never committed, never in the browser). 8. No Short ever repeated: each quote once, new music + background every
Short. 9. Ask the owner about open decisions instead of assuming.
