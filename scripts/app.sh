#!/usr/bin/env bash
# Starts the app server (WSL). Used by Tamily-Front's "Start Tamily.cmd". Own venv, as wsl-test.sh.
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$PATH"
export UV_PROJECT_ENVIRONMENT="$HOME/.venvs/tamily-back"
export UV_LINK_MODE=copy
py="$UV_PROJECT_ENVIRONMENT/bin/python"
# install only after an update of the dependencies; offline starts then still work
stamp="$UV_PROJECT_ENVIRONMENT/.tamily-lock"
if [ ! -x "$py" ] || ! cmp -s uv.lock "$stamp"; then
  echo "Getting the server's parts (only after an update)..."
  uv sync -q
  cp uv.lock "$stamp"
fi
[ "${1:-}" = --prepare ] && exit 0  # the start window waits for this part before the server
exec "$py" -m app "$@"
