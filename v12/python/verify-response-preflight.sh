#!/bin/sh
# Offline production-validator smoke; no executable temporary files or engine.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD/src:$PWD/src/baton_v12:$PWD/../worker${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
exec python3 -B -m unittest -v tests.tools.test_native_handoffs.ResponsePreflight tests.tools.test_native_handoffs.ResponsePreflightDuringTurn
