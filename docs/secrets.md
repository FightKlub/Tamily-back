# Secrets — where each one goes

**Rule:** never paste a key into the Claude chat, a file in either repo, or a command line. Store
it only with the PowerShell command below. Claude never asks for the value and never opens these
files; it only checks that they exist.

Since 2026-12-17 everything runs on the owner's laptop, so only these remain:

| Secret | Used by | How the owner stores it |
|---|---|---|
| Gemini API key | Director, upload text, "Draft with Gemini" (local app) | aistudio.google.com → **Get API key** (free, no card), copy it, then in PowerShell: `New-Item -ItemType Directory -Force "$HOME\.tamily" \| Out-Null; (Get-Clipboard -Raw).Trim() \| Set-Content -NoNewline -Encoding ascii "$HOME\.tamily\gemini-key"` (already done in Phase 4) |
| GitHub login | `git push` of config + history from the laptop | Windows **Git Credential Manager** (signs in through the browser on the first push). No token file. |

No longer used (the cloud version was removed on 2026-12-17). The owner may delete them:
- GitHub → Tamily-back → Settings → Secrets and variables → Actions: `GEMINI_API_KEY`,
  `KAGGLE_API_TOKEN`, `SUPABASE_SECRET_KEY`, variable `SUPABASE_URL`.
- Supabase dashboard → project `mznilrbfkcvarvxmewst` → Edge Functions → Secrets (or delete the
  whole project).
- GitHub → Settings → Developer settings → Fine-grained tokens: the Tamily pipeline token.
- Local files `C:\Users\jerom\.tamily\supabase-secret` and `C:\Users\jerom\.kaggle\access_token`.

A hook blocks any secret pattern from being written into a file. Claude is blocked from reading
`.env*`, `kaggle.json` and credential files.
