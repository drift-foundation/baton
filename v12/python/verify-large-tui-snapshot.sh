#!/bin/sh
# Portable offline smoke of the installed command's production TUI dispatcher.
# Optionally BATON_LARGE_TUI_COMMAND=/absolute/distro/baton-v12-stack checks a bundle.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD:$PWD/src:$PWD/src/baton_v12:$PWD/../worker${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
if [ -z "${TMPDIR:-}" ] && [ -d /scratch ]; then export TMPDIR=/scratch; fi
exec python3 -B -m unittest -v tests.tools.test_job_tui.LargeSnapshots
