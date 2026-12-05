#!/bin/sh
# Portable offline smoke: repository code only, no venv, daemon, network or temporary executables.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
exec python3 -B -m unittest -v tests.job_manager.test_manual_direction.ManualEvidence
