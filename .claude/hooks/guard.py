"""Claude Code hooks for Tamil Visionaries.

  python guard.py secrets   (PreToolUse  Write|Edit|MultiEdit) - block secrets in written files
  python guard.py lint      (PostToolUse Write|Edit|MultiEdit) - ruff check edited .py files

Exit 2 = block / feed stderr back to Claude. Exit 0 = fine. Never crash the session: any internal
error exits 0.
"""

from __future__ import annotations

import base64
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

SECRET_PATTERNS = {
    "GitHub token": re.compile(
        r"\b(ghp|gho|ghs|ghu|ghr)_[A-Za-z0-9]{36}\b|\bgithub_pat_[A-Za-z0-9_]{40,}"
    ),
    "Google API key (Gemini)": re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b"),
    "Google OAuth client secret": re.compile(r"\bGOCSPX-[0-9A-Za-z\-_]{20,}"),
    "Google OAuth refresh token": re.compile(r"\b1//0[0-9A-Za-z\-_]{30,}"),
    "Private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |)PRIVATE KEY-----"),
    "Supabase secret key": re.compile(r"\bsb_secret_[A-Za-z0-9_\-]{20,}"),
    "Kaggle API key": re.compile(r"\"key\"\s*:\s*\"[0-9a-f]{32}\""),
}
JWT = re.compile(r"\beyJ[A-Za-z0-9_\-]+\.(eyJ[A-Za-z0-9_\-]+)\.[A-Za-z0-9_\-]+")
# Local-only files that are gitignored and may legitimately hold secrets.
ALLOWED_NAMES = re.compile(r"^\.env(\..+)?$|^\.dev\.vars$")


def _texts(tool_input: dict) -> list[str]:
    out = [tool_input.get("content") or "", tool_input.get("new_string") or ""]
    for e in tool_input.get("edits") or []:
        out.append(e.get("new_string") or "")
    return [t for t in out if t]


def _is_service_role(payload_b64: str) -> bool:
    try:
        pad = "=" * (-len(payload_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64 + pad))
        return payload.get("role") == "service_role"
    except Exception:  # noqa: BLE001 - hooks must never crash the session
        return False


def check_secrets(data: dict) -> int:
    ti = data.get("tool_input") or {}
    path = ti.get("file_path") or ""
    if ALLOWED_NAMES.match(Path(path).name):
        return 0
    hits = []
    for text in _texts(ti):
        for name, rx in SECRET_PATTERNS.items():
            if rx.search(text):
                hits.append(name)
        for m in JWT.finditer(text):
            if _is_service_role(m.group(1)):
                hits.append("Supabase service_role key")
    if hits:
        print(
            f"BLOCKED: {', '.join(sorted(set(hits)))} found in {path}. Hard rule 7: secrets live only "
            "in GitHub Actions secrets / Kaggle Secrets / Supabase Edge Function secrets. Read them from "
            "env vars instead (local dev: a gitignored .env file).",
            file=sys.stderr,
        )
        return 2
    return 0


def lint(data: dict) -> int:
    path = (data.get("tool_input") or {}).get("file_path") or ""
    if not path.endswith(".py") or not Path(path).exists():
        return 0
    uvx = shutil.which("uvx")
    if not uvx:
        return 0
    try:
        r = subprocess.run(
            [uvx, "ruff", "check", "--output-format", "concise", "--quiet", path],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            check=False,
        )
    except Exception:  # noqa: BLE001 - hooks must never crash the session
        return 0
    if r.returncode != 0 and r.stdout.strip():
        lines = r.stdout.strip().splitlines()
        print("ruff found issues (fix them):\n" + "\n".join(lines[:20]), file=sys.stderr)
        return 2
    return 0


def main() -> int:
    try:
        sys.stderr.reconfigure(encoding="utf-8")  # Windows defaults to cp1252
        data = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
        mode = sys.argv[1] if len(sys.argv) > 1 else ""
        if mode == "secrets":
            return check_secrets(data)
        if mode == "lint":
            return lint(data)
    except Exception:  # noqa: BLE001 - hooks must never crash the session
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
