#!/usr/bin/env bash
# Downloads only the ACE-Step 1.5 weights Tamily uses (turbo DiT, VAE, text encoder; ~6 GB).
# The planner LM (acestep-5Hz-lm-1.7B) is never downloaded: it stays off (hard rule 3).
# Plain HTTP (no xet): it writes in order, so partial files resume safely on a flaky connection.
# Every weights file is then checked against the SHA-256 that Hugging Face publishes.
# Run in WSL after scripts/music_setup.sh:  bash scripts/music_models.sh
set -uo pipefail
DIR="$HOME/.tamily-music/ACE-Step-1.5"
cd "$DIR"
export HF_HUB_DISABLE_XET=1 HF_HUB_DOWNLOAD_TIMEOUT=120 HF_HUB_ENABLE_HF_TRANSFER=0
INCLUDE=("acestep-v15-turbo/*" "vae/*" "Qwen3-Embedding-0.6B/*" "config.json" "README.md")
ok=0
for try in $(seq 1 30); do
  if .venv/bin/hf download ACE-Step/Ace-Step1.5 --local-dir checkpoints --max-workers 2 \
      --include "${INCLUDE[@]}"; then ok=1; break; fi
  echo "download attempt $try failed, retrying in 15 s"
  sleep 15
done
[ "$ok" = 1 ] || { echo "MODELS_FAILED"; exit 1; }
rm -rf checkpoints/acestep-5Hz-lm-1.7B
.venv/bin/python - <<'PY'
import hashlib
from pathlib import Path

from huggingface_hub import HfApi

repo, root = "ACE-Step/Ace-Step1.5", Path("checkpoints")
bad = 0
for f in HfApi().list_repo_tree(repo, recursive=True, expand=True):
    lfs = getattr(f, "lfs", None)
    if not lfs or f.path.split("/")[0] not in {"acestep-v15-turbo", "vae", "Qwen3-Embedding-0.6B"}:
        continue
    h = hashlib.sha256()
    with open(root / f.path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 24), b""):
            h.update(block)
    good = h.hexdigest() == lfs.sha256
    bad += not good
    print(("ok  " if good else "BAD ") + f.path)
print("MODELS_OK" if bad == 0 else f"MODELS_BAD {bad}")
raise SystemExit(1 if bad else 0)
PY
