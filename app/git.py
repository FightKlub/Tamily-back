"""git for the app: one commit per save (only that file), then a push.

Pushing from WSL uses Windows' Git Credential Manager (no token is stored or read here). A push
that fails (offline, rejected) never undoes the commit: the next save or run pushes it.
"""

from __future__ import annotations

import subprocess
import threading
from pathlib import Path

LOCK = threading.RLock()  # saves and the after-run history commit never interleave
PUSH_TIMEOUT_S = 90


def _git(repo: Path, *args: str, timeout: float = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)  # fmt: skip


def commit_file(repo: Path, path: Path, message: str) -> str | None:
    """Commit exactly this file (other changes, staged or not, stay out). None = no change."""
    rel = Path(path).resolve().relative_to(Path(repo).resolve()).as_posix()
    with LOCK:
        add = _git(repo, "add", "--", rel)
        if add.returncode:
            raise RuntimeError(f"git add failed: {add.stderr.strip()[-500:]}")
        if not _git(repo, "diff", "--cached", "--quiet", "--", rel).returncode:
            return None  # nothing new in this file
        c = _git(repo, "commit", "-q", "--only", "-m", message, "--", rel)
        if c.returncode:
            raise RuntimeError(f"git commit failed: {(c.stderr or c.stdout).strip()[-500:]}")
        return _git(repo, "rev-parse", "--short", "HEAD").stdout.strip()


def push(repo: Path) -> tuple[bool, str | None]:
    """(pushed, note for the owner if not)."""
    with LOCK:
        try:
            p = _git(repo, "push", "-q", timeout=PUSH_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return (
                False,
                "Saved on the laptop; not sent to GitHub yet (no answer). It goes with the next save.",
            )  # noqa: E501
        if p.returncode == 0:
            return True, None
        tail = (p.stderr or p.stdout).strip().splitlines()[-1:] or [""]
        return (
            False,
            f"Saved on the laptop; not sent to GitHub yet ({tail[0][:200]}). It goes with the next save.",
        )  # noqa: E501
