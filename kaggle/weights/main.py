"""UNUSED since 2026-12-13 (decisions.md): attaching this output made model loading take 18 min,
while ACE-Step's own download to local disk takes ~2 min. Kept only as a fallback if that download
ever stops working.

One-time Kaggle notebook: download the ACE-Step 1.5 weights into this notebook's output.

The music notebook attaches this output as a source (kernel_sources), so the ~10 GB are not
downloaded again for every Short. Re-run only when the weights should be updated.
Licence: ACE-Step 1.5 (MIT). The planner LM is downloaded with the repo but never loaded.
"""

import subprocess
import sys
from pathlib import Path

REPO_ID = "ACE-Step/Ace-Step1.5"
OUT = Path("/kaggle/working/checkpoints")

subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-U", "huggingface_hub"], check=True)
from huggingface_hub import snapshot_download  # noqa: E402

path = snapshot_download(repo_id=REPO_ID, local_dir=str(OUT))
size = sum(p.stat().st_size for p in OUT.rglob("*") if p.is_file()) / 1e9
print(f"downloaded {REPO_ID} to {path}: {size:.1f} GB")
