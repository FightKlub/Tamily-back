#!/usr/bin/env bash
# Run any command in the project's Linux environment (WSL / CI), e.g.
#   wsl -d Ubuntu -- bash scripts/wsl-run.sh uv run python -m tools.render --help
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$PATH"
export UV_PROJECT_ENVIRONMENT="$HOME/.venvs/tamily-back"
export UV_LINK_MODE=copy
"$@"
