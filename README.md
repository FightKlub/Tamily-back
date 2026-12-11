# Tamily-back (private)

Pipeline for the **Tamily** YouTube channel: one 15 s vertical Short per day with a line by a
deceased Tamil writer or leader, an English translation, a Tamil meaning, one plain breathing
earthy background colour, and AI-generated music. The website lives in `FightKlub/Tamily-Front`.

Start with `docs/brief.md` (requirements and phases) and `docs/decisions.md`.

## Setup
```
uv sync                                   # install Python deps
uv run pytest -q                          # tests
uv run python -m tools.validate_config    # check every file in config/
uvx ruff check .                          # lint
```
Render code and its tests need ffmpeg, Tesseract (+ Tamil) and Pillow with libraqm: run them in
WSL Ubuntu or CI, not native Windows.

## Layout
| Folder | What |
|---|---|
| `agent/` | LangGraph agent (Phase 4) |
| `tools/` | render, background, checks, config validator |
| `kaggle/` | music notebook + push/poll scripts (Phase 2) |
| `config/` | monthly content, styles, authors, errors, history, JSON schemas |
| `assets/fonts/` | Tiro Tamil + EB Garamond (SIL OFL) |
| `supabase/` | database migrations, Edge Functions |
| `.github/workflows/` | Actions workflow (Phase 5) |

Secrets never live in this repo: see `docs/secrets.md`.
