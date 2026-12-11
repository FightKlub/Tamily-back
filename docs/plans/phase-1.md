# Phase 1 — Render tool

Status: **DONE — gate PASS, owner visual check passed 2026-12-12** (2026-12-11; the owner said "do it", so this plan is treated as approved. The
owner can still edit it.)

## Goal
`tools/render.py`: locked texts + layout + one earthy colour + music → a 15 s 1080×1920 30 fps
H.264/AAC Short (brief §8), with the fit check, fades, trim and clear error reports.

**Out of scope:** music generation (Phase 2), Storage + the full background generator tests
(Phase 3), Critic node / status events (Phases 4, 6). Phase 1 uses a synthetic test tone (an FFmpeg
sine wave, not music) as "sample audio".

## Where it runs
WSL Ubuntu 24.04 (local) and later CI `ubuntu-latest`. Native Windows can't shape Tamil (no
libraqm), so render tests are **skipped on Windows** with a clear reason. WSL uses its own venv
(`UV_PROJECT_ENVIRONMENT=$HOME/.venvs/tamily-back`) so it never touches the Windows `.venv`.

## Slices
### S1 — WSL toolchain
- Owner, once, in Ubuntu (needs his WSL password):
  `sudo apt update && sudo apt install -y ffmpeg tesseract-ocr tesseract-ocr-tam libraqm0`
- Claude: install uv in WSL (no sudo); `uv sync`; `scripts/wsl-test.sh` runs pytest in WSL.
- Test: `python -c "from PIL import features; print(features.check('raqm'))"` → True;
  `tesseract --list-langs` lists `tam` and `eng`; `ffmpeg -version` works.

### S2 — Text image (`tools/text_image.py`)
- Builds the one transparent 1080×1920 PNG: quote, "— name_ta", translation, meaning, stacked in that
  order, aligned by layout, block centre at `block_center_y` (slightly above centre). Fonts from
  `styles.yaml`, RAQM layout engine. Wrap at spaces, then shrink in 5 % steps to 70 %, else
  `RenderError("fit", ...)`. Safe area: nothing above y=160 or below y=1500 (YouTube UI).
  Text colour = the higher-contrast of cream/brown against the background (WCAG ratio).
- Returns the block boxes (for tests and the later Critic).
- Tests: order of boxes top→bottom; all inside the safe area and max width; long text wraps
  and/or shrinks and never overflows; very long text raises the fit error; Tamil text passed in
  is byte-identical to what's drawn (no normalising); colour choice is right for light and dark
  backgrounds.

### S3 — Render (`tools/render.py`)
- FFmpeg: `color` source in the chosen hex, slow breathing (`eq` brightness, amplitude/period
  from `styles.yaml`) → overlay the text PNG all 15 s → 0.5 s fade in/out (picture) → music
  trimmed to 15 s with 0.5 s `afade` in/out → libx264 yuv420p 30 fps + AAC 192 kb/s,
  `+faststart`. Music shorter than 15 s → `RenderError("audio", ...)`.
- Every FFmpeg failure → `RenderError(stage, stderr_tail)`, the shape that Phase 6 status events
  will use.
- CLI: `uv run python -m tools.render --date 2026-12-15 --music x.wav --out short.mp4`.
- Tests: ffprobe → 15.0 s (±0.05), 1080×1920, 30 fps, h264 + aac; the first and last frames are
  near-black (fades); a middle frame's background matches the hex (± breathing); a bad input
  gives a RenderError with stage + stderr.

### S4 — OCR + all layouts
- Test: per block, crop the middle frame to the block box → Tesseract (`tam` / `eng`) →
  similarity ≥ 0.85 Tamil, ≥ 0.95 English. Every layout in `styles.yaml` renders and passes.
- Owner check: `renders/samples/<layout>.png` frames (gitignored) to look at Tamil shaping.

## Acceptance tests (brief Phase 1, verbatim)
| Brief test | How checked |
|---|---|
| "renders with sample still + sample audio" | `test_render.py::test_render_basic` (sine-wave audio, sample entry) |
| "Tamil shaped correctly (visual + Tesseract OCR)" | `test_ocr.py` (≥ 0.85) + **owner check** of `renders/samples/*.png` |
| "blocks in order Tamil, translation, meaning" | `test_text_image.py::test_block_order` (quote < author < translation < meaning) + OCR per box |
| "long text shrinks/wraps, never overflows" | `test_text_image.py::test_long_text_*` |
| "ffprobe: 15 s, 1080×1920, 30 fps, H.264 + AAC" | `test_render.py::test_ffprobe_format` |
| "every layout in styles.yaml renders" | `test_render.py::test_every_layout` (parametrised) |
Run: `wsl -d Ubuntu -- bash scripts/wsl-test.sh` (all must pass; skipped = not passed).

## Risks and fallbacks
- Pillow wheel without raqm → install `libraqm0` (S1); Pillow loads it at runtime.
- Tesseract Tamil OCR is weak on small or long text → OCR is done per block at render size;
  the thresholds were chosen by the owner.
- The repo sits on /mnt/c, so WSL disk access is slower → fine for 15 s clips.
- No sudo for Claude in WSL → the owner runs the one apt command.

## Secrets needed
None.

## Owner tasks
1. Run the apt command above in Ubuntu.
2. Type `name_ta` for `kaniyan-poongundranar` in `config/authors.yaml`, and `meaning` +
   `translation_en` for 2026-12-15 in `config/content/2026-12.yaml` (any time; tests use
   placeholders until then).
3. Look at the sample frames and say whether the Tamil looks right.

## Gate result
**Verdict: PASS** (automatic 2026-12-11; owner visual check 2026-12-12)
Verifier: WSL 48/48 passed, 0 skipped; independent ffprobe on the sample = h264 1080×1920
yuv420p 30/1 + aac, 15.000 s. Reviewer: nothing blocking. After the review fixes: WSL **51
passed, 0 skipped**; Windows 26 passed + 25 render tests skipped by design; ruff clean; config OK.

| Brief test | Result |
|---|---|
| renders with sample still + sample audio | pass (`test_every_layout_renders` ×3) |
| Tamil shaped correctly — OCR | pass (`test_ocr_reads_every_block` ×3, ≥ 0.85 / ≥ 0.95) |
| Tamil shaped correctly — visual | pass — owner checked the samples 2026-12-12 ("others good"; left_aligned author moved right on request) |
| blocks in order Tamil, translation, meaning | pass (`test_block_order_and_safe_area` ×3) |
| long text shrinks/wraps, never overflows | pass (wrap/shrink + fit-error tests) |
| ffprobe: 15 s, 1080×1920, 30 fps, H.264 + AAC | pass (`test_ffprobe_format` ×3 + independent ffprobe) |
| every layout in styles.yaml renders | pass (3/3) |
| fades 0.5 s picture + audio; one colour + breathing | pass (fades, audio fades, breathing, 4-corner single-colour) |

**Review fixes applied:** temp folder always removed; BT.709 colour conversion + tags so the
owner's hex shows unshifted on YouTube (mid-frame colour now within ±8 of the hex); bad hex,
missing month file or missing layout give a `RenderError`, not a crash; ffmpeg/ffprobe timeout
(600 s) gives a `RenderError`; new tests: BT.709 tags, bad hex, encode failure + temp cleanup,
no top-to-bottom gradient.

**Carried forward (non-blocking):** wrap drops a leading space / treats tabs and non-breaking
spaces as non-breaking (only the drawing, the stored text is unchanged; fine for normal text);
OCR "swapped blocks" detection becomes meaningful once the owner types the real meaning +
name_ta; the English placeholder sentence lives only in tests, never in config or upload text;
the CLI ignores `background` text / `approved` (Director + validation in Phase 4).
