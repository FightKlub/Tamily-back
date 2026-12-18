"""Start the local server (run in WSL):  python -m app [--port 3000] [--site DIR]

Then open http://localhost:3000 in the Windows browser. Ctrl+C stops it.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.api import AppSettings, build_routes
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
    site = a.site if (a.site / "index.html").is_file() else None
    if site is None:
        print(f"No built app at {a.site} (npm run build in Tamily-Front): API only.",
              file=sys.stderr)  # fmt: skip
    srv = serve(build_routes(settings), site, a.port)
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
