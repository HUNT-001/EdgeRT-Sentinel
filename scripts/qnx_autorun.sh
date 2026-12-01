#!/usr/bin/env bash
# Wrapper: activates the repo venv if present, then runs qnx_autorun.py with the given jobs.
cd "$(dirname "$0")/.." || exit 2
[ -f .venv/bin/activate ] && source .venv/bin/activate
exec python3 scripts/qnx_autorun.py "$@"
