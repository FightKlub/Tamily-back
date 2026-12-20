#!/usr/bin/env bash
# Throwaway copy of this repo with its own local "GitHub", served on :3010 (WSL).
#   serve.sh new [--real]   fresh copy        serve.sh again [--real]   same copy, new server
set -euo pipefail
here="$(cd "$(dirname "$0")/../.." && pwd)"
home="$HOME/tamily-e2e"
py="$HOME/.venvs/tamily-back/bin/python"
export TAMILY_KEY_DIR="${TAMILY_KEY_DIR:-/mnt/c/Users/jerom/.tamily}"
if [ "$1" = new ]; then
  rm -rf "$home"; mkdir -p "$home"
  git clone -q --bare "$here" "$home/github.git"
  git clone -q "$home/github.git" "$home/repo"
  cd "$home/repo"
  git config user.name Test; git config user.email test@example.com
  # code as it is now, also when not committed yet
  for d in agent app music tools tests; do rm -rf "$d"; cp -r "$here/$d" .; done
  # a frozen calendar, authors and history: the owner's real days may not change the test
  rm -rf config/content; cp -r "$here/tests/fixtures/config/." config/
  sed -i "s#^output_dir:.*#output_dir: $home/Videos#" config/agent.yaml
  git add -A; git commit -q -m "e2e copy"; git push -q
fi
cd "$home/repo"
exec "$py" tests/e2e/server.py "$home" "$here/../Tamily-Front/out" "${@:2}"
