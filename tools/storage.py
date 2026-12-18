"""Asset store: a folder on the laptop (default ~/.tamily-store; agent/run.py --store).

    entries/YYYY-MM-DD/assets.json, music.wav, short.mp4, upload.txt

A small interface (Storage) so the agent never builds file paths itself: every path is a plain
relative POSIX path, checked (no '..', no absolute path), so one entry never reaches outside its
folder. The finished Short is also copied to the owner's output folder by Publish.

CLI:
    python -m tools.storage list [--prefix P]
    python -m tools.storage delete --date YYYY-MM-DD
    python -m tools.storage cleanup [--days 7] [--dry-run]
    python -m tools.storage --store DIR ...   (another folder)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol

DEFAULT_STORE = Path("~/.tamily-store")
ENTRIES = "entries"
CLEANUP_DAYS = 7  # decisions.md 2026-12-11
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


class StorageError(Exception):
    """A Storage call failed."""

    def __init__(self, detail: str, status: int | None = None):
        self.stage = "storage"
        self.detail = detail
        self.status = status
        super().__init__(f"[storage] {detail}")

    def as_event(self) -> dict[str, str]:
        return {"stage": "storage", "status": "failed", "error": self.detail}


@dataclass(frozen=True)
class ObjectInfo:
    path: str
    size: int
    created_at: datetime  # the file's modification time


def check_path(path: str) -> str:
    """Store paths are plain relative POSIX paths: no '..', no leading '/', no backslash."""
    parts = path.split("/")
    bad_char = "\\" in path or ":" in path
    if not path or path.startswith("/") or bad_char or any(p in ("", ".", "..") for p in parts):
        raise StorageError(f"bad storage path {path!r}")
    return path


class Storage(Protocol):
    def put(self, path: str, data: bytes) -> None: ...
    def get(self, path: str) -> bytes: ...
    def list(self, prefix: str) -> list[ObjectInfo]: ...
    def delete(self, paths: list[str]) -> None: ...


def exists(store: Storage, path: str) -> bool:
    folder, _, name = path.rpartition("/")
    return any(o.path == path for o in store.list(folder)) if name else False


def put_file(store: Storage, path: str, src: Path) -> None:
    store.put(path, Path(src).read_bytes())


def get_file(store: Storage, path: str, dest: Path) -> Path:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(store.get(path))
    return dest


def get_json(store: Storage, path: str, default=None):
    try:
        return json.loads(store.get(path).decode("utf-8"))
    except StorageError as e:
        if e.status == 404 and default is not None:
            return default
        raise


def put_json(store: Storage, path: str, value) -> None:
    store.put(path, json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8"))


# ---------------------------------------------------------------- local folder


class LocalStorage:
    """The store as a folder. `created_at` is the file's modification time."""

    def __init__(self, root: Path):
        self.root = Path(root)

    def _p(self, path: str) -> Path:
        return self.root / check_path(path)

    def put(self, path: str, data: bytes) -> None:
        p = self._p(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def get(self, path: str) -> bytes:
        p = self._p(path)
        if not p.is_file():
            raise StorageError(f"not found: {path}", 404)
        return p.read_bytes()

    def list(self, prefix: str) -> list[ObjectInfo]:
        base = self.root / check_path(prefix) if prefix else self.root
        if not base.is_dir():
            return []
        out = []
        for f in sorted(base.rglob("*")):
            if f.is_file():
                st = f.stat()
                rel = f.relative_to(self.root).as_posix()
                out.append(ObjectInfo(rel, st.st_size, datetime.fromtimestamp(st.st_mtime, UTC)))
        return out

    def delete(self, paths: list[str]) -> None:
        for path in paths:
            p = self._p(path)
            if p.is_file():
                p.unlink()
            parent = p.parent
            while parent != self.root and parent.is_dir() and not any(parent.iterdir()):
                parent.rmdir()
                parent = parent.parent


# ---------------------------------------------------------------- delete + cleanup


def entry_prefix(date: str) -> str:
    if not DATE.fullmatch(date):
        raise StorageError(f"bad entry date {date!r} (want YYYY-MM-DD)")
    return f"{ENTRIES}/{date}"


def delete_entry(store: Storage, date: str) -> list[str]:
    """Delete every file of one entry (the owner's Delete action). Returns what was deleted."""
    paths = [o.path for o in store.list(entry_prefix(date))]
    if paths:
        store.delete(paths)
    return paths


def cleanup(store: Storage, days: int = CLEANUP_DAYS, now: datetime | None = None,
            dry_run: bool = False) -> list[str]:  # fmt: skip
    """Delete entry folders whose newest file is older than `days`."""
    now = now or datetime.now(UTC)
    cutoff = now - timedelta(days=days)
    newest: dict[str, datetime] = {}
    for o in store.list(ENTRIES):
        parts = o.path.split("/")
        if len(parts) < 3:
            continue
        key = f"{ENTRIES}/{parts[1]}"
        newest[key] = max(newest.get(key, o.created_at), o.created_at)
    old = sorted(k for k, t in newest.items() if t < cutoff)
    doomed = [o.path for o in store.list(ENTRIES) if "/".join(o.path.split("/")[:2]) in old]
    if doomed and not dry_run:
        store.delete(doomed)
    return doomed


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m tools.storage")
    ap.add_argument("--store", type=Path, default=DEFAULT_STORE, help="the store folder")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list")
    ls.add_argument("--prefix", default="")
    de = sub.add_parser("delete")
    de.add_argument("--date", required=True)
    cl = sub.add_parser("cleanup")
    cl.add_argument("--days", type=int, default=CLEANUP_DAYS)
    cl.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    try:
        store = LocalStorage(args.store.expanduser())
        if args.cmd == "list":
            for o in store.list(args.prefix):
                print(f"{o.created_at:%Y-%m-%d %H:%M}  {o.size:>10}  {o.path}")
        elif args.cmd == "delete":
            gone = delete_entry(store, args.date)
            print(f"deleted {len(gone)} file(s) of {args.date}")
        else:
            gone = cleanup(store, args.days, dry_run=args.dry_run)
            verb = "would delete" if args.dry_run else "deleted"
            print(f"{verb} {len(gone)} file(s)")
            for p in gone:
                print("  " + p)
    except StorageError as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
