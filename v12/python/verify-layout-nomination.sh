#!/bin/sh
# Portable deterministic smoke of the parked Work and Job row layout: the name
# keeps the left and `project | team` share right-hand columns immediately
# before the status. An exported snapshot drives the production frame code and
# the installed dispatcher's terminal entry; no live instance, provider or
# prepared virtual environment is assumed.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD:$PWD/src:$PWD/src/baton_v12:$PWD/../worker${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
if [ -z "${TMPDIR:-}" ] && [ -d /scratch ]; then export TMPDIR=/scratch; fi
exec python3 -B -m unittest -v tests.tools.test_job_tui.LayoutNomination
