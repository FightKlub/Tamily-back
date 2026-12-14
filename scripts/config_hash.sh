#!/usr/bin/env bash
# Hash of config/ as it is on disk (history.json left out: it is run data, refreshed from main).
# Phase 5 test: the hash a run logs equals this script's output at the dispatch commit.
set -euo pipefail
cd "$(dirname "$0")/.."
find config -type f ! -name history.json -print0 | LC_ALL=C sort -z | xargs -0 sha256sum \
  | sha256sum | cut -c1-16
