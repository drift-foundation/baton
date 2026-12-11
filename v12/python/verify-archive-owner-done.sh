#!/bin/sh
# Portable offline check: a committed successful owner.mark-done receipt makes
# the exact Job archivable, through the real archive/restore commands, filters
# and refusals. Repository code and the worker's installed Python only; no
# prepared venv, engine, provider or network.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
# Native workers provide disk-backed scratch; other checkouts may set the root.
if [ -z "${BATON_V12_DISK_ROOT:-}" ] && [ -w /scratch ]; then
    export BATON_V12_DISK_ROOT="${TMPDIR:-/scratch}"
fi
exec python3 -B -m unittest -v tests.tools.test_terminal_job_archive
