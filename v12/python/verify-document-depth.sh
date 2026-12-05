#!/bin/sh
# Production validators and stores; no daemon, network or temporary executable.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
exec python3 -B -m unittest -v tests.manager.test_store.DocumentDepth tests.manager.test_canonical.TheFrozenHostIsTheOracle tests.tools.test_owner_phase_start.FailedCodeRecovery.test_document_depth_retained_review_start_with_design_scope_lists
