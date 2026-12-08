#!/bin/sh
# The design-settlement field shape is covered by the existing owner control
# gate: exact allocation/worker, foreign attempt refusal, replay, retained
# draft, superseded closure and subsequent worker reuse. Keep one accounted
# selection, including its mandatory field-shape collection checks.
# Uses deterministic fixtures only; no field instance or live provider.
set -eu
if [ -n "${BATON_DESIGN_SETTLEMENT_SUMMARY:-}" ]; then
    export BATON_OWNER_ATTEMPT_CONTROL_SUMMARY="$BATON_DESIGN_SETTLEMENT_SUMMARY"
fi
exec sh "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)/verify-owner-attempt-control.sh"
