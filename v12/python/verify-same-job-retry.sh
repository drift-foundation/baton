#!/bin/sh
# Same-Job same-phase retry ruling: one replacement attempt per phase, admitted
# only after the exact prior writer is settled through the accepted 00V
# settlement owners, with held retries naming the outstanding obligation.
# Exercises the 008 shape (a retained implementation commit one commit past its
# entry checkpoint, a mid-write interruption, a reviewer pinned to its original
# candidate) and the design draft resumption, through the installed
# `manager start-phase` entry point over disposable stores, repositories and
# deterministic engine/provider fixtures. It also re-runs the stopped-settlement
# owners and the full owner-Start module, so settlement and Start compatibility
# are checked rather than assumed. No daemon, network or live provider is used.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD:$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
if [ -w /scratch ]; then
    export TMPDIR="${TMPDIR:-/scratch}"
    export BATON_V12_DISK_ROOT="${BATON_V12_DISK_ROOT:-${TMPDIR:-/scratch}}"
fi
exec python3 -B - <<'CHECK'
import importlib.metadata
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from tools import parallel_test

names = ['tests.tools.test_same_job_retry',
         'tests.manager.test_stopped_settlement',
         'tests.tools.test_stopped_settlement_joined',
         'tests.tools.test_owner_phase_start']
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
print('[same-job-retry] Python', sys.version.split()[0], 'jsonschema',
      importlib.metadata.version('jsonschema'), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix='same-job-retry-') as directory:
    plan, report = Path(directory, 'plan.json'), Path(directory, 'report.json')
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result['label'] = 'same-job-retry'
ledger = parallel_test.account(ids, [result])
ledger['seconds'] = time.monotonic() - started
ledger['interpreter'] = sys.executable
ledger['groups'] = ['tools-pure', 'manager-pure']
for failure in result['failures'] + result['errors']:
    print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print('[same-job-retry] elapsed', round(ledger['seconds'], 3), 'seconds')
if os.environ.get('BATON_SAME_JOB_RETRY_SUMMARY'):
    Path(os.environ['BATON_SAME_JOB_RETRY_SUMMARY']).write_text(
        json.dumps(ledger, indent=2) + '\n')
raise SystemExit(0 if status == 0 and ledger['ok'] else 1)
CHECK
