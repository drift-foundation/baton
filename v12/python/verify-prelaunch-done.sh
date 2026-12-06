#!/bin/sh
# Real owner CLI and stores with deterministic engine/provider fixtures.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
exec python3 -B -m unittest -v tests.tools.test_owner_phase_start.PrelaunchDone
