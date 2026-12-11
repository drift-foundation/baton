#!/bin/sh
# Offline: uses the prepared interpreter; no provider, engine or installation.
set -eu
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1
# Native workers provide disk-backed scratch; other checkouts may set the root.
if [ -z "${BATON_V12_DISK_ROOT:-}" ] && [ -w /scratch ]; then
    export BATON_V12_DISK_ROOT="${TMPDIR:-/scratch}"
fi
if [ -n "${BATON_V12_DISK_ROOT:-}" ]; then
    TMPDIR=$(mktemp -d "$BATON_V12_DISK_ROOT/reply-size.XXXXXX")
    export TMPDIR
    trap 'rmdir "$TMPDIR"' EXIT HUP INT TERM
fi
PREPARED="$(python3 -m tools.environment interpreter)"
export PYTHONPATH=src
"$PREPARED" -m unittest -v tests.manager.test_claude_agent.TheHandoffResponseRemainsValidated tests.job_manager.test_native_handoffs.TheDeliveredContextIsReadFromOwners
