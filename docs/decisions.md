# Decisions log

Rule: anything not in `docs/brief.md` is **not decided**. Ask the owner, then record the answer
here with a date. Never decide silently.

## 1. Diagrams
- 2026-12-11: The original PNGs (older than the brief) showed an AI-video background design, music
  fallbacks, Groq, Google Drive and "auth gate / API route" boxes. They were **redrawn** to match
  the brief + owner updates as Mermaid in `docs/diagrams/*.md` with SVG exports. Old PNGs are in
  `docs/archive/` for history only; don't use them.

## 2. Open — must ask the owner
- [x] Exact earthy colour values → see §5 (2026-12-11).
- [x] Fonts → see §5 (2026-12-11).
- [x] Layouts → see §5 (2026-12-11).
- [x] **Storage auto-cleanup** (→ §5: 7 days): after how many days are a Short's files deleted automatically?
      (A manual Delete after download exists either way.)
- [x] **GitHub Release** (→ §5: dropped): the original brief also attached the MP4 to a GitHub Release. With
      outputs now in Supabase Storage, drop the Release, or keep it as a backup copy? (Current
      docs assume dropped.)

## 3. Gaps found during analysis (ask, don't assume)
- [x] **Author name in Tamil script** (→ §5: `config/authors.yaml`). The video needs it; the content example has Latin
      `author: "Kaniyan Poongundranar"` and the source PDF has no Tamil names. Proposal: an
      owner-written `author_ta` field, locked like the quote (no AI transliteration).
- [x] **Kaggle outputs** (→ §5: WAV only). The notebook makes music only; what is the MP4? (audio-only?)
- [x] **OCR check strictness** (→ §5: ≥ 85 % Tamil, ≥ 95 % English). Tesseract Tamil OCR is never byte-exact → Critic needs a
      similarity threshold (byte-exact lock is enforced on the plan, not on OCR).
- [x] **Music length** (→ §5: confirmed). 18 s → 0.9× slow-down → ~20 s → trim to 15 s. Confirm.
- [x] **ACE-Step 1.5 on a T4** (→ §5; timing measured in the first real run): fits? how long? (research in Phase 2)
- [x] Which Gemini model + current free-tier limits (→ §5 2026-12-14: model in config/agent.yaml, picked by live test).
- [x] **Kaggle token format** (→ §5: new single API token): new single API token (`KAGGLE_API_TOKEN`) vs legacy
      username + key. Check in Phase 0 against the owner's token type.
- [x] **Kaggle → status events** (→ §5 2026-12-14: the runner relays them; no key in Kaggle).

## 4. Environment facts
- Owner's Windows PC: Python 3.13.1, Node 22.14, npm 10.9, uv 0.11.6, Pillow 13.0.
- **Missing:** ffmpeg/ffprobe, Tesseract (+ `tam`), `gh`, kaggle CLI, supabase CLI.
- `claude` CLI: native install at `%USERPROFILE%\.local\bin\claude.exe` (v2.1.345, on user PATH;
  VS Code terminals restored from an old session may not see it). WSL Ubuntu present.
- **Pillow has no libraqm on Windows** → render code and tests run in WSL Ubuntu or CI.
- Project lives at `C:\Users\jerom\Projects\Tamily-back` and `...\Tamily-Front` (own git repos;
  clones of FightKlub/Tamily-back and FightKlub/Tamily-Front). The original
  `Desktop\New folder\YT` folder sits inside a Desktop-wide git repo; it is kept until the owner
  confirms Tamily-back is pushed, then may be deleted.

## 5. Decisions made
- 2026-12-11 — Brief markdown + owner updates is the source of truth (PDF superseded where different).
- 2026-12-11 — Channel name **Tamily**. Repos: `FightKlub/Tamily-Front` (public website),
  `FightKlub/Tamily-back` (private pipeline). Supabase project `mznilrbfkcvarvxmewst` (org "Tamily").
- 2026-12-11 — **Google Drive removed.** Assets and outputs in a **Supabase Storage private
  bucket** (music, MP4, upload.txt). Website downloads via Edge-Function signed URL. Delete action
  after download + auto-cleanup (days: open). Website shows a message when the project is paused.
  `history.json` stays in Tamily-back. *Closes the earlier "Google Drive auth" question.*
- 2026-12-11 — MCP servers per phase (table in CLAUDE.md); Gmail, Calendar, Claude Docs stay off.
- 2026-12-11 — Secrets are never pasted into chat; `docs/secrets.md` says where each goes. The
  GitHub token pasted in chat earlier is revoked and must never be used.
- 2026-12-11 — **Background colour (changes hard rule 5):** the owner types the background per
  Short in the website's entry field (any earthy colour, free text). Empty field → the Director
  picks from a **default list** in `styles.yaml`, avoiding recent colours. Still exactly **one plain
  colour with slow breathing**, made by FFmpeg; no gradient, no second colour. Starter list
  (editable on the website): terracotta #B5653B, burnt umber #6E4B3A, ochre #C8963E, olive
  #6B6B3A, clay #A86F5C, sandstone #C9AE8A, sage #8A9A7B, deep teak #4E3B2C. Free text → one hex is
  resolved by the Director and checked by Validate plan (earthy range check: Phase 4).
- 2026-12-11 — **Fonts:** Tiro Tamil (Tamil quote, author line, Tamil meaning) + EB Garamond
  (English translation). Both SIL OFL, from Google Fonts; font files + licence kept in the repo.
- 2026-12-11 — **Layouts:** 3, plain text only (no boxes/borders): `centered_serif` (all centred),
  `left_aligned` (all blocks left, ragged right), `tamil_large` (larger Tamil quote, smaller
  translation + meaning, centred). All slightly above centre.
- 2026-12-11 — **Storage auto-cleanup after 7 days** (plus manual Delete after download).
- 2026-12-11 — **GitHub Release dropped**; outputs only in Supabase Storage.
- 2026-12-11 — **Author Tamil name:** `config/authors.yaml`, one row per author with `name_en` and
  `name_ta`. `name_ta` is typed by the owner once, locked like the quote (no AI writes it). Daily
  entries reference the author; the render uses `name_ta` byte-for-byte.
- 2026-12-11 — **Login:** one account only. Supabase Auth needs an email, so: email + password,
  display name "Jerome Richard". Public sign-ups disabled; owner creates the user himself in the
  Supabase dashboard (password never in chat/files). RLS + Edge Function allow only that user id.
  Login form hardening: Supabase rate limits, Cloudflare Turnstile CAPTCHA (free), input length
  limits, no raw HTML rendering, strict CSP (details Phase 7).
- 2026-12-11 — **Kaggle token:** owner has the new single API token → secret `KAGGLE_API_TOKEN`
  (Phase 2).
- 2026-12-11 — The two source PDFs are committed to the private repo.
- 2026-12-11 — `name_ta` in `config/authors.yaml` is filled by the owner, only for authors about
  to be used; an approved entry needs its author's `name_ta`.
- 2026-12-11 — **Phase 0 plan approved** by the owner.
- 2026-12-11 — **Sign-ups stay ON** (owner's choice; replaces "public sign-ups disabled" above).
  The website (Phase 7) gets a first-time **sign-up page: name, password, confirm password**
  (Supabase also needs an email field); afterwards the owner only logs in with that account.
  Safety does not depend on sign-ups: only the user id in `public.app_owner` can read data or
  call the Edge Function; any other account gets nothing. The owner row is set **manually** (a
  migration, after the owner confirms which account is his), never "first sign-up wins".
  Note for the owner: strangers can still create empty accounts; turning sign-ups off later is
  one switch (Authentication → Sign In / Providers → Email).
- 2026-12-11 — Phase 0 secrets (`GEMINI_API_KEY` ×2, `SUPABASE_SECRET_KEY`, `SUPABASE_URL`,
  `GH_PIPELINE_TOKEN`): owner reports them added. Values never seen by Claude.
- 2026-12-11 — **Text colours:** light = cream #F5EFE6, dark = deep brown #2A211B; per Short the one
  with the higher WCAG contrast against the background colour is used.
- 2026-12-11 — **Test text:** the owner types `name_ta` for Kaniyan Poongundranar and the meaning +
  translation of the 2026-12-15 sample entry. Until then tests use placeholders built only from
  copies of the existing quote (Claude never writes Tamil) plus a marked English test sentence.
- 2026-12-11 — **OCR thresholds (Critic + Phase 1 tests):** character similarity ≥ 0.85 for Tamil
  blocks, ≥ 0.95 for English; the owner's visual check of sample frames is the real Tamil check.
- 2026-12-11 — **Long text:** wrap at spaces first (never inside a word; owner's own line breaks
  kept), then shrink all blocks together in 5 % steps down to 70 % of the layout sizes; if it
  still doesn't fit, stop with a clear "shorten the text" error.

- 2026-12-12 — **left_aligned layout:** the author line sits at the right end of the quote, close
  under it, like a signature (`author_align: quote_right` in `styles.yaml`). Other layouts unchanged.
- 2026-12-12 — **Music model:** ACE-Step 1.5 **turbo DiT only** (MIT), planner language model OFF
  (its Qwen-based licence for commercial use is unresolved). 8 inference steps, instrumental
  (`[Instrumental]` lyrics), prompt describes sound only.
- 2026-12-12 — **Kaggle output:** one processed **WAV** + `manifest.json` (no MP4). Generate 18 s →
  slow to 0.9× (pitch + tempo, "slowed" style) → light reverb → low-pass → normalise to −14 LUFS
  (≈ 20 s); the render tool trims to 15 s with fades.
- 2026-12-12 — **Model weights** cached once on Kaggle (a one-time "weights" notebook whose output
  is attached to the music notebook as a source), not downloaded every run.
- 2026-12-12 — Owner's Kaggle account is phone-verified (needed for GPU). Username: pending.
~~- 2026-12-12 — Per-run data reaches the notebook through a private Kaggle dataset (`job.json`),
  not Kaggle Secrets (secrets may not bind to CLI-pushed notebooks).~~ Replaced:
- 2026-12-12 — **Owner approved:** the job (prompt, seed, durations — nothing secret) is written into
  the music notebook's code at push time (`EMBEDDED_JOB`, exact JSON text), not uploaded as a private
  dataset. Reason: tested on Kaggle — any GPU run with the private `tamily-job` dataset attached
  stayed QUEUED indefinitely, while the same run without it started in ~20 s. Changes brief §7.1
  ("upload job.json as new dataset version"). Also removes the dataset upload + wait per run.
  **Update 15:50 UTC:** later an input-free GPU test queued too, so the dataset was probably not
  the (only) cause; Kaggle's T4 queue itself can be busy. The change is kept (simpler, faster).

- 2026-12-12 — **Owner decided: option A — music is generated ahead of time on Kaggle**, in the
  background, so Create never waits for Kaggle's GPU queue. Reason: real tests showed ~4 min per
  track when a T4 is free, but 30–60+ min queue waits at other times (report:
  `docs/reports/2026-12-12-kaggle-music-wait.html`). Each pre-made track is still used once only
  (hard rule 8). **Rejected:** Hugging Face public Space (not ours, daily limit, own copy needs paid
  plan); CPU generation in GitHub Actions; Google Colab (no official headless automation, free GPU
  not guaranteed, free tier discourages unattended use). Open details: see phase-2 plan.
- 2026-12-12 — **Owner decided (option A details):** (1) **mood pool** — keep ready tracks per mood
  in `styles.yaml` (calm, proud, sad, hopeful, devotional, reflective); Create takes an unused track
  of the quote's mood (the Director still picks the mood from the quote). (2) **2 tracks per mood**
  (12 WAVs ≈ 42 MB in the private Supabase bucket). (3) Refill by a **nightly** scheduled Actions run
  **plus a refill right after Create** uses a track; if Kaggle is busy it just retries next time.
  (4) **Empty mood at Create → live Kaggle run** (≈4 min, up to the 30-min limit) with a clear
  "waiting for Kaggle" status on the website. A used track is deleted from the pool and recorded
  in `history.json` (prompt + seed), never reused.
- 2026-12-13 — **Weights cache dropped** (replaces the 2026-12-12 "Model weights cached once" entry).
  Measured: with the `tamily-weights` output attached, loading the model took **18 min** (slow
  read-only input storage); without it ACE-Step downloads the model from Hugging Face (public,
  free, no token) to local disk and loads it in **~2 min** (job 06). Generating one 18 s track
  takes only **~3–6 s** on the T4, so a batch costs ≈ start-up + a few seconds per track.
- 2026-12-13 — **Owner decided:** "no repeats" for music = the **prompt + seed pair** (each mood
  has one prompt; a new seed gives different music). Brief §6.1, §10.2 and the Phase 9 test updated.
- 2026-12-13 — **Owner listened** to the pool tracks (e.g. `sad-97bd5982`): "good" → Phase 2's
  "owner listens" acceptance item met.
- 2026-12-13 — **Owner decided (Phase 3):** (1) an entry's `background` field accepts **a colour
  name from `styles.yaml` or an exact `#RRGGBB`**; anything else is rejected with a clear message
  (no AI guesses colours; replaces "any earthy colour, free text" of 2026-12-11). Empty → Director
  picks from the list. (2) **Retry reuses** an entry's saved music + colour **only if its text is
  unchanged** (quote, `author_ta`, translation, meaning); edited text = new entry: fresh music +
  colour, the old track is recorded as used. (3) For real-bucket tests on the owner's PC the
  Supabase secret key lives in **`~/.tamily/supabase-secret`** (saved by the owner with a clipboard
  command; never read by Claude, never in the repo). Actions keeps using its own secret.
- 2026-12-13 — **Storage cleanup runs in GitHub Actions** (nightly, with the pool refill), through
  the Storage API: deleting `storage.objects` rows in SQL leaves orphan files (Supabase docs), and
  a paused free project would stop an in-database schedule anyway.
- 2026-12-14 — **Owner decided (Phase 4):** (1) an entry's `music` text is a **hint for the
  Director's mood pick**; the Short still uses a ready pool track of that mood (Create stays
  instant). (2) When the Director picks the colour (entry `background` empty) it **never picks a
  colour used by any of the previous 4 Shorts**. (3) If Gemini fails twice in Upload text,
  `upload.txt` is built from a **fixed template** (quote, author, translation, meaning, set
  hashtags) and the stage shows **fallback**. (4) The Gemini key for real tests on the owner's PC
  lives in **`~/.tamily/gemini-key`** (never read by Claude, never in the repo).
- 2026-12-14 — **Gemini model** (closes §3 open item): free-tier Flash models exist (docs list
  e.g. `gemini-3.5-flash-lite`, `gemini-3.6-flash`); exact free limits were not on the docs page,
  so the model name lives in `config/agent.yaml` and is chosen by a live test in Phase 4. Free-tier
  prompts may be used by Google to improve products (only public quotes + our texts are sent).
- 2026-12-14 — **Owner decided (Phase 5):** (1) the nightly run (pool refill + 7-day Storage
  cleanup) starts at **02:30 IST** (cron `0 21 * * *` UTC; GitHub may start it a little late).
  (2) A refill **pushes the Kaggle batch and stops** (~2 Actions minutes); the next refill (next
  Create or next night) collects the finished tracks — saves the private repo's free Actions
  minutes (GitHub Free: $12 compute ≈ 2,000 Linux minutes a month). (3) A second Create while one
  runs **waits its turn** (concurrency queue; GitHub keeps only the newest waiting run).
  (4) The owner has added the Actions secrets `GEMINI_API_KEY`, `KAGGLE_API_TOKEN`,
  `SUPABASE_SECRET_KEY` and the variable `SUPABASE_URL`.
- 2026-12-14 — **GitHub account billing locked** (Actions: "recent account payments have failed";
  official unlock needs a working payment method → ruled out, hard rule 1). **Owner decided:**
  first test whether Actions run on a *public* repo while the account is locked (throwaway
  test, nothing of Tamily exposed); only if it does, the owner decides on making Tamily-back
  public. Other free routes kept open: a free organization, or Kaggle CPU as the runner.
- 2026-12-14 — **Owner decided: Tamily-back becomes PUBLIC** (standard GitHub-hosted runners are
  free for public repos; the private repo's Actions are blocked by the billing lock). Checked
  before: the whole git history holds no key or token (only `docs/secrets.md` naming where keys
  live, and a fake test key). Keys stay only in Actions / Supabase / Kaggle secrets (rule 7).
  Public means code, quotes, `history.json` and the source PDFs are readable by anyone.
- 2026-12-14 — **Public did not help:** Pool refill #2 (run 49224933164) on the now-public repo
  was queued, then the job stopped in 2 s: "The job was not started because your account is
  locked due to a billing issue." The lock blocks Actions on every repo of the account.
- 2026-12-14 — **Owner decided:** ask GitHub Support to lift the billing lock without a payment
  (Free plan, free minutes only). **Tamily-back stays public** (no secrets in it; public repos
  get free standard runners once the lock is gone). Phase 5 live tests wait for the unlock.
- 2026-12-14 — **Owner decided (Phase 6):** (1) Kaggle steps print one event line each to the
  notebook log; the runner waiting on Kaggle reads the log while polling and **relays** the events
  to Supabase — no key of any kind in Kaggle. (2) **Stalled is computed when read**: a view shows
  a `running` stage as `stalled` when its heartbeat is over 3 min old (no schedule needed).
  (3) Pool refills show as their own runs (`kind = 'refill'`). (4) Runs + events are kept
  **30 days**; the nightly cleanup deletes older ones.
- 2026-12-14 — **Owner decided (Phase 7):** (1) the website is hosted on **Cloudflare Pages**
  (free, no card; GitHub Pages publishes through Actions, blocked by the billing lock). The owner
  makes a free Cloudflare account and connects Tamily-Front; the same account gives Turnstile.
  (2) **Create = a job queue in Supabase.** The website's Create/Re-render/Regenerate/Retry put a
  job in the queue; a worker on the owner's PC (WSL, one command) runs it now; once GitHub is
  unlocked, Actions takes the same jobs. The website does not change. (3) **Look:** English
  interface, plain, cream background with the channel's earthy colours as accents, Tiro Tamil for
  Tamil text, works on phone and PC. (4) **Turnstile CAPTCHA** on login + sign-up in Phase 7.
- 2026-12-15 — **No Cloudflare account** (owner; replaces Cloudflare Pages + Turnstile of
  2026-12-14). The website runs on the owner's PC (`http://localhost:3000`) for now and moves to
  GitHub Pages once the billing lock is lifted. No CAPTCHA for now; before the site goes public:
  add one or switch sign-ups off. **Phase 7 plan approved** with this change.
- 2026-12-17 — **Everything runs on the owner's laptop** (owner; replaces the Kaggle pool,
  Supabase and the website-on-Supabase plan). Laptop: RTX 3050 Ti 4 GB, 16 GB RAM, i7-11800H,
  ~34 GB free on C:. (1) Music: **ACE-Step 1.5 turbo DiT, planner LM off, run on the laptop GPU**
  (4 GB setting: model parts kept in system memory, INT8; makers' 4 GB tier). Benchmark one 18 s
  track before the plan is rewritten; Stable Audio 3 Small (Community Licence, <$1M revenue) is
  the backup. Rejected on licence: MusicGen, MAGNeT, YuE, AudioLDM2, Riffusion; too big: DiffRhythm,
  HeartMuLa, InspireMusic, SongGeneration. (2) **Supabase dropped**: no login, local video folder,
  local progress; config edits are committed on the laptop and pushed to GitHub. (3) WSL memory
  raised to 12 GB (`C:\Users\jerom\.wslconfig`). Gemini stays (free, online).
- 2026-12-18 — **Phase 5 plan approved** (owner, after listening to the two test tracks: music is
  fine). Benchmark: ~2.5 min per track on the laptop (offload + INT8); tracks end in silence, so
  ask for 22 s and keep 15 s. Planner LM is never downloaded. **Output folder:**
  `C:\Users\jerom\Videos\Tamily\<date>\` (short.mp4 + upload.txt). No ready-made stock needed.
- 2026-12-19 — **Phase 6 (local server) decisions** (owner): (1) a second Generate while a Short
  is being made is **refused with a message** (one run at a time, no queue). (2) Work files in
  `~/.tamily-store` are **cleaned after 7 days** (checked when the app starts); tracks of cleaned
  entries stay recorded so they never repeat. (3) A **flagged** Short gets an extra
  `CHECK-BEFORE-UPLOAD.txt` in `Videos\Tamily\<date>\` saying what the check found; `short.mp4`
  keeps its name. (4) **Delete** removes the day's work files **and** its `Videos\Tamily\<date>`
  folder; the entry text and history stay.
- 2026-12-19 — **Phase 7 (app screens) decisions** (owner): (1) **Upload text:** clearer prompt, and
  **keep the good parts**: a Gemini part that breaks a check is dropped or comes from the template,
  the rest stays (changes 2026-12-14, where one bad part meant the whole template). The check itself
  stays as strict. (2) **Test runs** stay in the app, in a closed "Test tools" section at the bottom
  of Progress; they use a copy of the config, so quotes and `history.json` are not touched.
  (3) **Start:** a Desktop shortcut; the server runs in a minimised window, the browser opens by
  itself, closing the window stops the app.
- 2026-12-19 — **Why the upload text always fell back** (found in Phase 7): mostly our own check, not
  Gemini. It cut Tamil words at vowel signs, so single letters counted as "repeats". Words are now
  compared whole; the rules (2 Tamil words in a row, any word of the author's name) are unchanged.
  Real Gemini, 5 answers each: 0 of 5 fully accepted before, 3 of 5 after; the good parts of the
  others are kept. Test runs also used the quote's first word as the author's name; fixed.
- 2026-12-20 — **Owner's 50 new background colours** (forest, soil, clay, stone, autumn), each with
  its own font colour, added to `styles.yaml` (`text`). The 8 starter colours stay and still use the
  cream/brown text by contrast (2026-12-11), as does any `#RRGGBB` that is not on the list. The
  Director may pick any of the 58; the last-4 rule is unchanged.
- 2026-12-20 — **Owner: music in the style of a 1980s South Indian film orchestra** for all six moods
  (never naming an artist or song). Why: 164 test tracks, judged by Meta's audiobox-aesthetics and an
  AudioSet tagger. Quality / enjoyment, mean of 18 tracks each: old prompts 7.72 / 6.79, Western
  classical 7.79 / 7.10, 1980s film orchestra 8.16 / 7.50. Played well: harp, cello, piano, flute,
  nylon guitar, clarinet. Not recognised: veena, sitar, tabla, mridangam, tanpura, nadaswaram,
  santoor, bansuri, French horn, oboe, harpsichord. The prompts use only the first group + strings.
  `shift` 1 -> 3 (ACE-Step's value for turbo); "NN BPM" goes to its tempo setting; the main model
  leaves the GPU before the audio decode (`offload_dit_to_cpu`): 154 s per track instead of 230 s.
  The final prompts (18 new tracks): 8.07 / 7.35, better than the old ones in every mood except
  "proud" (quality 7.81 against 7.83, enjoyment 7.38 against 7.01).
- 2026-12-21 — **Owner: a "No author" choice** for lines no writer said (for example "inspired by"
  lines). Saved as `author_id: none`; the texts carry `author_ta = None`, so the line is left out, the
  gap closes, and Gemini is told to name nobody. An empty Tamil name is still an error.
