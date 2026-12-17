#!/usr/bin/env bash
# Installs ACE-Step 1.5 (pinned commit, same as the Kaggle notebook) for local music on the laptop.
# Run in WSL:  bash scripts/music_setup.sh      (installs into ~/.tamily-music, ~15 GB with models)
set -euo pipefail
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
COMMIT=ca1e85fe9430179831e6bc6be790c332190a3866
DIR="$HOME/.tamily-music/ACE-Step-1.5"
if [ ! -d "$DIR/.git" ]; then
  mkdir -p "$DIR" && cd "$DIR"
  git init -q && git remote add origin https://github.com/ace-step/ACE-Step-1.5.git
fi
cd "$DIR"
git fetch -q --depth 1 origin "$COMMIT" && git checkout -q FETCH_HEAD
uv sync --python 3.11
uv run python -c "import torch; print('torch', torch.__version__, 'cuda', torch.cuda.is_available())"
