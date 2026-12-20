"""The config the tests use: the live settings with a frozen calendar, authors and history
(tests/fixtures/config, byte copies of 2026-12-20). The owner edits the live ones every day, and
that must not change what a test sees. The live files are checked in test_config, test_fonts."""

from __future__ import annotations

import atexit
import shutil
import tempfile
from pathlib import Path

from tools.validate_config import DEFAULT_CONFIG as LIVE_CONFIG

FROZEN = Path(__file__).with_name("fixtures") / "config"


def _build() -> Path:
    home = Path(tempfile.mkdtemp(prefix="tamily-tests-"))
    atexit.register(shutil.rmtree, home, ignore_errors=True)
    shutil.copytree(LIVE_CONFIG, home / "config", ignore=shutil.ignore_patterns("content"))
    shutil.copytree(FROZEN, home / "config", dirs_exist_ok=True)
    return home / "config"


DEFAULT_CONFIG = _build()
