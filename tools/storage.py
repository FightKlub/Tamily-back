"""Asset storage: the private Supabase bucket `shorts` (brief §7, Phase 3).

One small interface, two backends:
- `LocalStorage`: a folder. Tests and offline runs.
- `SupabaseStorage`: plain HTTP to `<project>/storage/v1`, no extra library. The secret key goes in
  the `apikey` header only (Supabase docs for `sb_secret_` keys) and never appears in an error.

Bucket layout (docs/plans/phase-3.md):
    pool/music_pool.json, pool/<track_id>.wav
    entries/YYYY-MM-DD/assets.json, music.wav, short.mp4, upload.txt

CLI (cleanup runs nightly in Actions, Phase 5):
    python -m tools.storage list [--prefix P]
    python -m tools.storage delete --date YYYY-MM-DD
    python -m tools.storage cleanup [--days 7] [--dry-run]
    python -m tools.storage --local DIR ...   (same, on a folder)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol

DEFAULT_URL = "https://mznilrbfkcvarvxmewst.supabase.co"  # not secret (docs/secrets.md)
BUCKET = "shorts"
KEY_FILE = Path.home() / ".tamily" / "supabase-secret"
ENTRIES = "entries"
POOL = "pool"
CLEANUP_DAYS = 7  # decisions.md 2026-12-11
TIMEOUT_S = 120
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
KEY_CHARS = re.compile(r"[A-Za-z0-9_.\-]+")

CONTENT_TYPES = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".mp4": "video/mp4",
    ".txt": "text/plain",
    ".json": "application/json",
}


class StorageError(Exception):
    """A Storage call failed. `detail` never contains the key."""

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
    created_at: datetime  # newest of created / updated (Supabase keeps created_at on upsert)


def check_path(path: str) -> str:
    """Bucket paths are plain relative POSIX paths: no '..', no leading '/', no backslash."""
    parts = path.split("/")
    bad_char = "\\" in path or ":" in path
    if not path or path.startswith("/") or bad_char or any(p in ("", ".", "..") for p in parts):
        raise StorageError(f"bad storage path {path!r}")
    return path


def content_type(path: str) -> str:
    return CONTENT_TYPES.get(Path(path).suffix.lower(), "application/octet-stream")


class Storage(Protocol):
    def put(self, path: str, data: bytes) -> None: ...
    def get(self, path: str) -> bytes: ...
    def list(self, prefix: str) -> list[ObjectInfo]: ...
    def delete(self, paths: list[str]) -> None: ...
    def move(self, src: str, dst: str) -> None: ...
    def sign(self, path: str, expires_s: int = 3600) -> str: ...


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
    """The bucket as a folder. `created_at` is the file's modification time."""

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

    def move(self, src: str, dst: str) -> None:
        s, d = self._p(src), self._p(dst)
        if not s.is_file():
            raise StorageError(f"not found: {src}", 404)
        if d.exists():
            raise StorageError(f"already exists: {dst}", 409)
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(s, d)
        parent = s.parent
        while parent != self.root and parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent

    def sign(self, path: str, expires_s: int = 3600) -> str:
        p = self._p(path)
        if not p.is_file():
            raise StorageError(f"not found: {path}", 404)
        return p.resolve().as_uri()


# ---------------------------------------------------------------- Supabase


Opener = Callable[[urllib.request.Request, float], "object"]


def _default_opener(req: urllib.request.Request, timeout: float):
    return urllib.request.urlopen(req, timeout=timeout)  # noqa: S310 (https only, see __init__)


def load_key(env: dict | None = None, key_file: Path = KEY_FILE) -> str:
    """SUPABASE_SECRET_KEY (Actions) else ~/.tamily/supabase-secret (owner's PC)."""
    env = os.environ if env is None else env
    key = (env.get("SUPABASE_SECRET_KEY") or "").strip()
    if env.get("TAMILY_KEY_DIR") and key_file == KEY_FILE:  # WSL reading the Windows key folder
        key_file = Path(env["TAMILY_KEY_DIR"]) / KEY_FILE.name
    if not key and key_file.is_file():
        key = key_file.read_text(encoding="utf-8").strip()
    if not key:
        raise StorageError(
            "no Supabase secret key: set the SUPABASE_SECRET_KEY secret (Actions) or save it to "
            "~/.tamily/supabase-secret (docs/secrets.md)"
        )
    if not KEY_CHARS.fullmatch(key):  # a stray character would leak the key in an http error
        raise StorageError("the Supabase secret key has unexpected characters: copy it again "
                           "(docs/secrets.md)")  # fmt: skip
    return key


class SupabaseStorage:
    def __init__(self, key: str, url: str = DEFAULT_URL, bucket: str = BUCKET,
                 opener: Opener = _default_opener, timeout: float = TIMEOUT_S):  # fmt: skip
        if not url.startswith("https://"):
            raise StorageError("Supabase URL must start with https://")
        self._key = key
        self.base = url.rstrip("/") + "/storage/v1"
        self.bucket = bucket
        self._open = opener
        self.timeout = timeout

    def __repr__(self) -> str:  # never show the key
        return f"SupabaseStorage(base={self.base!r}, bucket={self.bucket!r})"

    @staticmethod
    def _q(path: str) -> str:
        return urllib.parse.quote(check_path(path), safe="/")

    def _call(self, method: str, route: str, body: bytes | None = None,
              ctype: str | None = None, extra: dict | None = None) -> bytes:  # fmt: skip
        headers = {"apikey": self._key}
        if ctype:
            headers["Content-Type"] = ctype
        headers.update(extra or {})
        req = urllib.request.Request(self.base + route, data=body, method=method, headers=headers)
        try:
            with self._open(req, self.timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            raw = e.read()
            raise StorageError(self._explain(method, route, e.code, raw),
                               _real_status(e.code, raw)) from None  # fmt: skip
        except ValueError:  # e.g. a bad header value: its message would contain the key
            raise StorageError(f"{method} {route}: request could not be built (check the key "
                               "characters)") from None  # fmt: skip
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            reason = getattr(e, "reason", e)
            raise StorageError(
                f"{method} {route}: cannot reach Supabase ({reason}). If the project was idle for "
                "7 days it is paused: restore it in the Supabase dashboard."
            ) from None

    def _explain(self, method: str, route: str, code: int, raw: bytes) -> str:
        try:
            info = json.loads(raw.decode("utf-8", "replace"))
            msg = info.get("message") or info.get("error") or ""
        except (ValueError, AttributeError):
            msg = raw.decode("utf-8", "replace")[:200]
        msg = str(msg).replace(self._key, "***")
        hint = ""
        if code in (401, 403):
            hint = " (check the Supabase secret key)"
        elif code in (502, 503, 540, 544):
            hint = " (project paused or restarting? restore it in the Supabase dashboard)"
        return f"{method} {route}: HTTP {code} {msg}{hint}".strip()

    def put(self, path: str, data: bytes) -> None:
        self._call("POST", f"/object/{self.bucket}/{self._q(path)}", data, content_type(path),
                   {"x-upsert": "true", "cache-control": "no-cache"})  # fmt: skip

    def get(self, path: str) -> bytes:
        return self._call("GET", f"/object/authenticated/{self.bucket}/{self._q(path)}")

    def _list_folder(self, folder: str) -> list[dict]:
        items, offset = [], 0
        while True:
            body = {"prefix": folder, "limit": 1000, "offset": offset,
                    "sortBy": {"column": "name", "order": "asc"}}  # fmt: skip
            raw = self._call("POST", f"/object/list/{self.bucket}",
                             json.dumps(body).encode(), "application/json")  # fmt: skip
            page = json.loads(raw.decode("utf-8"))
            items += page
            if len(page) < 1000:
                return items
            offset += 1000

    def list(self, prefix: str) -> list[ObjectInfo]:
        folder = check_path(prefix) if prefix else ""
        out = []
        for item in self._list_folder(folder):
            path = f"{folder}/{item['name']}" if folder else item["name"]
            if item.get("id") is None:  # a folder
                out += self.list(path)
            else:
                size = int((item.get("metadata") or {}).get("size") or 0)
                times = [_parse_time(item[k]) for k in ("created_at", "updated_at") if item.get(k)]
                out.append(ObjectInfo(path, size, max(times)))
        return out

    def delete(self, paths: list[str]) -> None:
        for i in range(0, len(paths), 100):
            chunk = [check_path(p) for p in paths[i : i + 100]]
            self._call("DELETE", f"/object/{self.bucket}",
                       json.dumps({"prefixes": chunk}).encode(), "application/json")  # fmt: skip

    def move(self, src: str, dst: str) -> None:
        body = {"bucketId": self.bucket, "sourceKey": check_path(src),
                "destinationKey": check_path(dst)}  # fmt: skip
        self._call("POST", "/object/move", json.dumps(body).encode(), "application/json")

    def sign(self, path: str, expires_s: int = 3600) -> str:
        body = json.dumps({"expiresIn": expires_s}).encode()
        route = f"/object/sign/{self.bucket}/{self._q(path)}"
        raw = self._call("POST", route, body, "application/json")
        signed = json.loads(raw.decode("utf-8"))["signedURL"]
        return self.base + signed if signed.startswith("/") else signed


def _real_status(code: int, raw: bytes) -> int:
    """Supabase Storage answers HTTP 400 with body statusCode "404" for a missing object."""
    try:
        inner = int(json.loads(raw.decode("utf-8", "replace")).get("statusCode", code))
    except (ValueError, AttributeError, TypeError):
        return code
    return inner if code == 400 and inner == 404 else code


def _parse_time(text: str) -> datetime:
    t = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def connect(local: Path | None = None) -> Storage:
    """Folder if `local` is given, else the real bucket (URL from SUPABASE_URL if set)."""
    if local is not None:
        return LocalStorage(local)
    return SupabaseStorage(load_key(), os.environ.get("SUPABASE_URL") or DEFAULT_URL)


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
    """Delete entry folders whose newest file is older than `days`. The pool is never touched."""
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
    ap.add_argument("--local", type=Path, help="use this folder instead of the Supabase bucket")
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
        store = connect(args.local)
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
