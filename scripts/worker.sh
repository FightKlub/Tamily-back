#!/usr/bin/env bash
# Start the job worker on the owner's PC (Phase 7). From PowerShell, in this folder:
#   wsl -d Ubuntu -- bash scripts/worker.sh
# Keys stay where they are (Windows: ~/.tamily, ~/.kaggle); only their paths are passed on.
set -euo pipefail
cd "$(dirname "$0")/.."
exec 9>"${TMPDIR:-/tmp}/tamily-worker.lock"
flock -n 9 || { echo "The worker is already running."; exit 1; }
win="$(wslpath "$(cd /mnt/c && cmd.exe /c 'echo %USERPROFILE%' 2>/dev/null | tr -d '\r')")"
export PATH="$HOME/.local/bin:$PATH" PYTHONIOENCODING=utf-8 UV_LINK_MODE=copy
export TAMILY_KEY_DIR="$win/.tamily"
export KAGGLE_API_TOKEN="$win/.kaggle/access_token"   # a path: the Kaggle CLI opens it itself
export TAMILY_GIT_HELPER="/mnt/c/Program\\ Files/Git/mingw64/bin/git-credential-manager.exe"
command -v kaggle >/dev/null || uv tool install --quiet kaggle --with six
UV_PROJECT_ENVIRONMENT="$HOME/.venvs/tamily-back" uv run --quiet python -m agent.worker
