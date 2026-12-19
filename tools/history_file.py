"""The one safe way to change config/history.json.

The agent process (publish) and the app server (Delete, cleanup) both write it. `update` reads,
changes and replaces the file under one lock, so no row is ever lost (hard rule 8: no repeats)
and a reader never sees half a file.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

_THREADS = threading.Lock()


@contextlib.contextmanager
def _locked(path: Path) -> Iterator[None]:
    """Between threads, and (Linux) between processes. The lock file lives in the temp folder:
    never in config/ (git) and never on a Windows drive."""
    with _THREADS:
        if os.name != "posix":
            yield
            return
        import fcntl

        name = hashlib.sha256(str(path.resolve()).encode()).hexdigest()[:16]
        with (Path(tempfile.gettempdir()) / f"tamily-history-{name}.lock").open("w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            yield  # closing the file releases the lock


def read(config_dir: Path) -> list[dict]:
    p = config_dir / "history.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else []


def update(config_dir: Path, change: Callable[[list[dict]], list[dict]]) -> list[dict]:
    """history.json = change(history.json). `change` must not edit its argument in place."""
    p = config_dir / "history.json"
    with _locked(p):
        old = read(config_dir)
        new = change(old)
        if new != old:
            tmp = p.with_name("history.json.tmp")
            tmp.write_bytes((json.dumps(new, ensure_ascii=False, indent=2) + "\n").encode())
            tmp.replace(p)
        return new
