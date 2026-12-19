# Tamily-back

Pipeline for the **Tamily** YouTube channel: one 15 s vertical Short per day with a line by a
deceased Tamil writer or leader, an English translation, a Tamil meaning, one plain breathing
earthy background colour, and AI-generated music. Everything runs on the owner's laptop; the app
screens live in `FightKlub/Tamily-Front`.

Start with `docs/brief.md` (requirements and phases) and `docs/decisions.md`.

## Setup
```
uv sync                                   # install Python deps
uv run pytest -q                          # tests
uv run python -m tools.validate_config    # check every file in config/
uvx ruff check .                          # lint
```
Use the app: double-click the Tamily shortcut on the Desktop (`Tamily-Front/Start Tamily.cmd`).
By hand, in WSL: `bash scripts/app.sh`, then open http://localhost:3000 in Windows.
Render code and its tests need ffmpeg, Tesseract (+ Tamil) and Pillow with libraqm: run them in
WSL Ubuntu, not native Windows. Music: `bash scripts/music_setup.sh` in WSL (ACE-Step 1.5).

## Layout
| Folder | What |
|---|---|
| `agent/` | LangGraph agent |
| `tools/` | render, background, audio fx, checks, local asset store, config validator |
| `music/` | ACE-Step 1.5 on the laptop GPU: `generate.py` (in the ACE-Step venv) + `runner.py` |
| `app/` | local server for the app (Phase 6) |
| `config/` | monthly content, styles, authors, errors, history, JSON schemas |
| `assets/fonts/` | Tiro Tamil + EB Garamond (SIL OFL) |

Keys never live in this repo: see `docs/secrets.md`.
