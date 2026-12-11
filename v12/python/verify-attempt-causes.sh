#!/bin/sh
# 00A attempt causes: the Job detail shows every attempt of each phase with its
# recorded cause, composed only from attempt-bound evidence the published
# document already retains (worker fault detail, declared ending with its
# verification exit status, adapter refusal code, settlement-removal terminal,
# private-verifier command and exit status), each labelled with its source and
# with the explicit 'no specific diagnostic recorded' absence. Interpretation
# over production-shaped status documents, plus the REAL producer seam: the
# projection over real stores publishes each ended attempt's retained cause in
# `attempt_cause_history`. Portable: runs on the AMBIENT python3 with no
# prepared venv, engine, network or live provider.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD:$PWD/src:$PWD/src/baton_v12:$PWD/../worker${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
if [ -z "${TMPDIR:-}" ] && [ -d /scratch ]; then export TMPDIR=/scratch; fi
exec python3 -B -m unittest -v \
    tests.tools.test_job_observation.EveryAttemptCarriesItsRecordedCause \
    tests.tools.test_job_observation.TheProducerRetainsEveryAttemptsCauseAcrossEpisodes \
    tests.tools.test_job_tui.AttemptCauses
