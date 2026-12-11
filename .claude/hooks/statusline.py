"""Status line: model · context used · session cost · current phase.

Fields are read defensively; anything this Claude Code version doesn't send is just left out.
"""

import json
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")  # Windows defaults to cp1252
try:
    d = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
except Exception:  # noqa: BLE001 - hooks must never crash the session
    d = {}

parts = [((d.get("model") or {}).get("display_name")) or "claude"]

ctx = d.get("context_window") or {}
pct = ctx.get("used_percentage")
if pct is not None:
    try:
        parts.append(f"ctx {float(pct):.0f}%" + ("  /compact soon" if float(pct) >= 70 else ""))
    except (TypeError, ValueError):
        pass

cost = (d.get("cost") or {}).get("total_cost_usd")
if isinstance(cost, (int, float)):
    parts.append(f"${cost:.2f}")

root = Path((d.get("workspace") or {}).get("project_dir") or d.get("cwd") or ".")
plans = sorted(
    (root / "docs" / "plans").glob("phase-*.md"), key=lambda p: int(re.sub(r"\D", "", p.stem) or 0)
)
parts.append(f"phase {re.sub(r'[^0-9]', '', plans[-1].stem)}" if plans else "phase 0 (not started)")

print(" · ".join(parts))
