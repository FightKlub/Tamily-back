"""Start the local server (run in WSL):  python -m app [--port 3000] [--site DIR]

Then open http://localhost:3000 in the Windows browser. Ctrl+C stops it.
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
from pathlib import Path

from app.api import AppSettings, build_routes, make_runs, startup
from app.server import serve
from tools.validate_config import ROOT

DEFAULT_SITE = ROOT.parent / "Tamily-Front" / "out"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app")
    ap.add_argument("--port", type=int, default=3000)
    ap.add_argument("--site", type=Path, default=DEFAULT_SITE, help="Tamily-Front's built out/")
    ap.add_argument("--store", type=Path, default=Path("~/.tamily-store"))
    a = ap.parse_args(argv)
    settings = AppSettings(store=a.store.expanduser())
    from agent.state import load_agent_settings

    key_dir = load_agent_settings(settings.config_dir).key_dir
    if key_dir and not os.environ.get("TAMILY_KEY_DIR"):
        os.environ["TAMILY_KEY_DIR"] = key_dir  # Gemini key folder (docs/secrets.md); runs inherit
    site = a.site if (a.site / "index.html").is_file() else None
    if site is None:
        print(f"No built app at {a.site} (npm run build in Tamily-Front): API only.",
              file=sys.stderr)  # fmt: skip
    runs = make_runs(settings)
    try:
        srv = serve(build_routes(settings, runs), site, a.port)
    except OSError as e:
        print(f"Cannot start on port {a.port} ({e.strerror}): is Tamily already running? "
              f"Open http://localhost:{a.port}", file=sys.stderr)  # fmt: skip
        return 1

    def tidy() -> None:  # beside the server: a slow push never delays the first page
        done = startup(settings, runs)
        if done["cleaned"]:
            print(f"Cleaned {len(done['cleaned'])} work file(s) older than 7 days.", flush=True)
        if done["history"].get("push_note"):
            print(done["history"]["push_note"], flush=True)

    threading.Thread(target=tidy, daemon=True).start()  # only after the port is ours
    print(f"Tamily is running: open http://localhost:{a.port}  (Ctrl+C stops it)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
