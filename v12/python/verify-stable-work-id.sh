#!/bin/sh
# Focused check for the stable compact Work ID: assignment at capture,
# collision extension without renames, compact references across the CLI,
# Work threads/discussion/tags surviving nomination, and the TUI/viewer
# putting the ID first. Real Authority/Job/Control stores under a temporary
# root; no prepared venv, engine, provider, network or model is used.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD:$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
if [ -z "${BATON_V12_DISK_ROOT:-}" ] && [ -w /scratch ]; then
    export BATON_V12_DISK_ROOT="${TMPDIR:-/scratch}"
fi
exec python3 -B -m unittest -v \
    tests.authority.test_work_display \
    tests.tools.test_stable_work_id
