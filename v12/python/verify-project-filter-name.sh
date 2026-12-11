#!/bin/sh
# Deterministic exported snapshots; no live instance, provider or response files.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD:$PWD/src:$PWD/src/baton_v12:$PWD/../worker${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
if [ -z "${TMPDIR:-}" ] && [ -d /scratch ]; then export TMPDIR=/scratch; fi
exec python3 -B -m unittest -v tests.tools.test_job_tui.ProjectFilters
