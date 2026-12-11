#!/bin/sh
# Portable deterministic D-l gate; no live provider or engine.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD:$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
if [ -w /scratch ]; then
    export TMPDIR="${TMPDIR:-/scratch}"
    export BATON_V12_DISK_ROOT="${BATON_V12_DISK_ROOT:-${TMPDIR:-/scratch}}"
fi
exec python3 -B - <<'CHECK'
from concurrent.futures import ThreadPoolExecutor
import importlib.metadata
import json
import os
from pathlib import Path
import subprocess
import signal
import sys
import tempfile
import time
import unittest
from tools import parallel_test, source_identity

repo = str(Path.cwd().parents[1])
before = source_identity.identity(repo, ['v12'], parallel_test.consumed_inputs())
names = ['tests.tools.test_held_unable_retirement',
         'tests.tools.test_cancel_retained_proposal',
         'tests.tools.test_job_observation.JobHeadlines',
         'tests.tools.test_job_observation.AFrozenReviewWithoutAReportIsBlocked.test_failure_and_owner_decisions_keep_their_priority',
         'tests.tools.test_job_observation.ReviewReportVisibility.test_23_attribution_with_usable_report',
         'tests.tools.test_job_observation.ReviewReportVisibility.test_24_attribution_and_missing_report']
ids = [test.id() for test in parallel_test.iterate(unittest.TestLoader().loadTestsFromNames(names))]
print('[held-unable-retirement] simulated provider/engine; Python', sys.version.split()[0],
      'jsonschema', importlib.metadata.version('jsonschema'), 'workers=2', flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix='held-unable-retirement-') as directory:
    def execute(item):
        index, shard = item
        plan, report = Path(directory, str(index) + '.plan.json'), Path(directory, str(index) + '.report.json')
        plan.write_text(json.dumps(dict(ids=shard['ids'], report=str(report))))
        child = subprocess.Popen([sys.executable, '-B', '-m', 'tools.parallel_test', 'run-shard', str(plan)],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        try:
            stdout, stderr = child.communicate(timeout=300)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid, signal.SIGTERM)
            try:
                child.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.communicate()
            raise
        if not report.exists():
            raise RuntimeError('shard produced no report: ' + stderr)
        result = json.loads(report.read_text())
        result['label'] = shard['label']
        return result
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(execute, enumerate(parallel_test.partition(ids))))
ledger = parallel_test.account(ids, results)
ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable,
              workers=2, groups=['tools-pure', 'manager-pure', 'job_manager'])
after = source_identity.identity(repo, ['v12'], parallel_test.consumed_inputs())
if before != after:
    print('SOURCE DRIFT', file=sys.stderr)
    ledger['ok'] = False
for result in results:
    for failure in result['failures'] + result['errors']:
        print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print('[held-unable-retirement] elapsed', round(ledger['seconds'], 3), 'seconds')
if os.environ.get('BATON_HELD_UNABLE_SUMMARY'):
    path = Path(os.environ['BATON_HELD_UNABLE_SUMMARY'])
    path.write_text(json.dumps(ledger, indent=2) + '\n')
    path.with_suffix('.source.json').write_text(json.dumps(before, indent=2) + '\n')
    path.with_suffix('.source-after.json').write_text(json.dumps(after, indent=2) + '\n')
raise SystemExit(0 if ledger['ok'] else 1)
CHECK
