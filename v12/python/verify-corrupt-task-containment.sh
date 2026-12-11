#!/bin/sh
# D-af: corrupt retained task isolation through creation, projection and sweep.
# Real stores and serving composition; deterministic engine/provider seams.
# Uses ambient worker Python, no prepared venv, network or live services.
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

names = ['tests.tools.test_retry_task_lineage.TheDispatchRefusesProvenanceItCannotTrust',
         'tests.job_manager.test_creation.TheCreation']
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
required = {
    'tests.tools.test_retry_task_lineage.TheDispatchRefusesProvenanceItCannotTrust.' + name
    for name in ('test_provenance_emptied_to_nothing_refuses_at_the_row',
                 'test_corrupt_task_refuses_while_unrelated_healthy_job_is_served')}
required.add('tests.job_manager.test_creation.TheCreation.test_single_job_lookup_contains_a_corrupt_task_row')
if not required.issubset(ids):
    raise SystemExit('corrupt-task-containment missing required cases: ' + ', '.join(sorted(required - set(ids))))
print('[corrupt-task-containment] Python', sys.version.split()[0], 'jsonschema',
      importlib.metadata.version('jsonschema'), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix='corrupt-task-containment-') as directory:
    plan, report = Path(directory, 'plan.json'), Path(directory, 'report.json')
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result['label'] = 'corrupt-task-containment'
ledger = parallel_test.account(ids, [result])
ledger['seconds'] = time.monotonic() - started
ledger['interpreter'] = sys.executable
ledger['groups'] = ['tools-pure', 'job_manager']
ledger['workers'] = 1
ledger['command'] = 'sh v12/python/verify-corrupt-task-containment.sh'
ledger['jsonschema'] = importlib.metadata.version('jsonschema')
for failure in result['failures'] + result['errors']:
    print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print('[corrupt-task-containment] elapsed', round(ledger['seconds'], 3), 'seconds')
if os.environ.get('BATON_CORRUPT_TASK_CONTAINMENT_SUMMARY'):
    Path(os.environ['BATON_CORRUPT_TASK_CONTAINMENT_SUMMARY']).write_text(
        json.dumps(ledger, indent=2) + '\n')
raise SystemExit(0 if status == 0 and ledger['ok'] else 1)
CHECK
