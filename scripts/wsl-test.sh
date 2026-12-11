#!/usr/bin/env bash
# Run the test suite inside WSL Ubuntu / Linux (Tamil shaping needs libraqm; not on Windows).
# Usage from Windows:  wsl -d Ubuntu -- bash scripts/wsl-test.sh [pytest args]
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$PATH"
export UV_PROJECT_ENVIRONMENT="$HOME/.venvs/tamily-back"   # never touch the Windows .venv
export UV_LINK_MODE=copy
missing=()
for c in ffmpeg ffprobe tesseract; do command -v "$c" >/dev/null || missing+=("$c"); done
if ((${#missing[@]})); then
  echo "Missing: ${missing[*]}. Run once:" >&2
  echo "  sudo apt update && sudo apt install -y ffmpeg tesseract-ocr tesseract-ocr-tam libraqm0" >&2
  exit 2
fi
uv sync -q
uv run python -c "from PIL import features; assert features.check('raqm'), 'Pillow has no raqm: sudo apt install -y libraqm0'"
uv run pytest -q "$@"
