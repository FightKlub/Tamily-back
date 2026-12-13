# Secrets — where each one goes

**Rule:** never paste a token or key into the Claude chat, a file in either repo, or a command
line. Paste it only into the page/field below, or into a `Read-Host` prompt. Claude never asks for
the value; it only tells you where it goes. (Final names may be adjusted in the phase that first
uses each secret; this table is updated then.)

| Secret (name) | Used by | Where the owner pastes it | Phase |
|---|---|---|---|
| `GEMINI_API_KEY` | Director + upload text (Actions) | GitHub → FightKlub/Tamily-back → Settings → Secrets and variables → Actions → **New repository secret** → Name `GEMINI_API_KEY`, Secret = key | 0 |
| `GEMINI_API_KEY` | "Draft with Gemini" (Edge Function) | Supabase dashboard → project mznilrbfkcvarvxmewst → **Edge Functions → Secrets** → Name `GEMINI_API_KEY`, Value = key → Save | 0 / 7 |
| `KAGGLE_API_TOKEN` (or `KAGGLE_USERNAME` + `KAGGLE_KEY` for a legacy token) | push/poll the notebook (Actions) | Tamily-back → Actions secrets (as above) | 2 |
| `SUPABASE_SECRET_KEY` | Actions: write status rows, upload to Storage | Copy from Supabase → **Project Settings → API Keys → Secret keys**; paste into Tamily-back Actions secrets | 0 |
| `SUPABASE_URL` | Actions | Tamily-back → Settings → Secrets and variables → Actions → **Variables** tab → `SUPABASE_URL` = `https://mznilrbfkcvarvxmewst.supabase.co` (not secret) | 0 |
| `GH_PIPELINE_TOKEN` | Edge Function: commit config, start workflow | New fine-grained token: only **Tamily-back**; Contents RW, Actions RW. Paste into Supabase **Edge Functions → Secrets** | 0 / 7 |
| `STATUS_INGEST_TOKEN` | Kaggle notebook → status events | Kaggle notebook editor → **Add-ons → Secrets → Add secret** (label `STATUS_INGEST_TOKEN`, tick it for this notebook) + same value in Supabase Edge Function secrets | 6 |
| Supabase publishable/anon key | website (browser) | **Public by design**, not a secret. Goes in Tamily-Front build config | 7 |
| Supabase secret key (local copy) | Owner's PC only: Phase 3+ real-bucket tests (`TAMILY_LIVE=1`), `python -m kaggle.pool`, `python -m tools.storage` | Copy the key from Supabase → **Project Settings → API Keys → Secret keys**, then in PowerShell: `New-Item -ItemType Directory -Force "$HOME\.tamily" \| Out-Null; (Get-Clipboard -Raw).Trim() \| Set-Content -NoNewline -Encoding ascii "$HOME\.tamily\supabase-secret"`. Claude never opens this file. | 3 |
| Gemini API key (local copy) | Owner's PC only: Phase 4+ real runs (`python -m agent.run`) and `TAMILY_LIVE=1` tests | aistudio.google.com → **Get API key** (free, no card), copy it, then in PowerShell: `(Get-Clipboard -Raw).Trim() \| Set-Content -NoNewline -Encoding ascii "$HOME\.tamily\gemini-key"`. Claude never opens this file. | 4 |
| GitHub token for Claude's MCP | Claude Code only | Typed into a `Read-Host` prompt in the `claude mcp add` command; stored in your `~/.claude.json` | setup |

Edge Functions get `SUPABASE_URL` and the service key automatically; don't add those there.
GitHub Actions secret names cannot start with `GITHUB_`.

Local development: a gitignored `.env` file. Claude is blocked from reading `.env*`,
`kaggle.json` and credential files (`.claude/settings.json`), and a hook blocks any secret pattern
from being written into a file.
