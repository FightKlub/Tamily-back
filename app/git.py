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
# WSL's git has no sign-in of its own (2026-12-20: every push from the app failed)
WINDOWS_LOGIN = Path("/mnt/c/Program Files/Git/mingw64/bin/git-credential-manager.exe")


def login_args() -> list[str]:
    if not WINDOWS_LOGIN.is_file():
        return []
    return ["-c", "credential.helper=" + str(WINDOWS_LOGIN).replace(" ", "\\ ")]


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


def unpushed_config(repo: Path) -> bool:
    """Is a commit that touches config/ still waiting (an earlier push failed)?"""
    r = _git(repo, "rev-list", "--count", "@{u}..HEAD", "--", "config")
    return r.returncode == 0 and r.stdout.strip() not in ("", "0")


NOT_PUSHED = "Saved on the laptop; not sent to GitHub yet ({}). It goes with the next save."


def push_pending(repo: Path, commit: str | None) -> tuple[bool, str | None]:
    """Push a new commit, or one an earlier failed push left behind."""
    return push(repo) if commit or unpushed_config(repo) else (False, None)


def push(repo: Path) -> tuple[bool, str | None]:
    """(pushed, note for the owner if not)."""
    with LOCK:
        try:
            p = _git(repo, *login_args(), "push", "-q", timeout=PUSH_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return False, NOT_PUSHED.format("no answer")
        if p.returncode == 0:
            return True, None
        tail = (p.stderr or p.stdout).strip().splitlines()[-1:] or [""]
        return False, NOT_PUSHED.format(tail[0][:200])
