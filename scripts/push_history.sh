#!/usr/bin/env bash
# Phase 5: add this run's history rows to the LATEST main and push (never force).
# The Short was made from the commit pinned at dispatch; a config edit the owner saved meanwhile
# is kept because the rows are applied on a fresh origin/main. Conflict -> fetch, re-apply, retry.
# Usage: scripts/push_history.sh ROWS.json DATE [--test]
set -euo pipefail
rows="$1"; date="$2"; extra="${3:-}"
[[ -f "$rows" ]] || { echo "no history rows (nothing published)"; exit 0; }
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
wt="$(mktemp -d)/main"
trap 'git worktree remove --force "$wt" 2>/dev/null || true' EXIT
git fetch --quiet origin main
git worktree add --quiet --detach "$wt" origin/main
for attempt in 1 2 3 4; do
  uv run --no-sync python -m agent.history apply "$rows" --config "$wt/config" $extra
  if git -C "$wt" diff --quiet -- config/history.json; then
    echo "history.json already up to date"; exit 0
  fi
  git -C "$wt" add config/history.json
  git -C "$wt" commit --quiet -m "history: $date (${RUN_LABEL:-Actions run ${GITHUB_RUN_ID:-local}})"
  if git -C "$wt" push --quiet origin HEAD:main; then
    echo "history.json pushed: $(git -C "$wt" rev-parse --short HEAD)"; exit 0
  fi
  echo "push rejected (main moved), retry $attempt"
  sleep $((attempt * 5))
  git -C "$wt" fetch --quiet origin main
  git -C "$wt" reset --quiet --hard origin/main
done
echo "could not push history.json after 4 tries" >&2
exit 1
