#!/bin/sh
# D-n: real Git/stores/owner Start; deterministic engine/provider boundaries.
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
import sys
import tempfile
import time
import unittest
from tools import parallel_test, source_identity

names = ['tests.manager.test_checkpoint_profiles.RecoveryIgnoredOutput',
         'tests.manager.test_checkpoint_profiles.RetainedProposalShallowLine',
         'tests.tools.test_same_job_retry.ShallowUnableRetry',
         'tests.tools.test_cancel_retained_proposal.RetainedProposalCancellation']
plans = [[test.id() for test in parallel_test.iterate(unittest.TestLoader().loadTestsFromName(name))]
         for name in names]
ids = sum(plans, [])
required = {
    'tests.manager.test_checkpoint_profiles.RecoveryIgnoredOutput.test_accounted_exchange_preserved_bytecode_discarded_and_replay_safe',
    'tests.tools.test_same_job_retry.ShallowUnableRetry.test_failed_verification_with_154_ignored_paths_resumes_retained_head',
    'tests.tools.test_same_job_retry.ShallowUnableRetry.test_pending_ignored_output_start_replays_same_operation_after_restart',
    'tests.tools.test_same_job_retry.ShallowUnableRetry.test_unknown_ignored_output_refuses_by_name_then_exact_start_replays'}
if not required.issubset(ids):
    raise SystemExit('recovery-ignored-output missing required cases: ' + ', '.join(sorted(required - set(ids))))
root = Path.cwd().parents[1]
before = source_identity.identity(str(root), ['v12'], parallel_test.consumed_inputs())
started = time.monotonic()
print('[recovery-ignored-output] Python', sys.version.split()[0], 'jsonschema',
      importlib.metadata.version('jsonschema'), 'workers 2', flush=True)
with tempfile.TemporaryDirectory(prefix='recovery-ignored-output-') as directory:
    def run(item):
        number, selected = item
        plan, report = Path(directory, f'{number}.plan.json'), Path(directory, f'{number}.report.json')
        plan.write_text(json.dumps(dict(ids=selected, report=str(report))))
        done = subprocess.run([sys.executable, '-B', 'tools/parallel_test.py', 'run-shard', str(plan)],
                              capture_output=True, text=True, timeout=600)
        if not report.exists():
            raise RuntimeError(f'shard {number} exited {done.returncode}: {done.stderr}')
        result = json.loads(report.read_text())
        result['label'] = names[number]
        return result
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, enumerate(plans)))
ledger = parallel_test.account(ids, results)
ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable,
              groups=['manager-pure', 'tools-pure'], workers=2,
              source_before=before,
              source_after=source_identity.identity(str(root), ['v12'], parallel_test.consumed_inputs()))
if ledger['source_before'] != ledger['source_after']:
    ledger['ok'] = False
    print('SOURCE DRIFT', file=sys.stderr)
for result in results:
    for failure in result['failures'] + result['errors']:
        print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print('[recovery-ignored-output] elapsed', round(ledger['seconds'], 3), 'seconds')
if os.environ.get('BATON_RECOVERY_IGNORED_SUMMARY'):
    Path(os.environ['BATON_RECOVERY_IGNORED_SUMMARY']).write_text(json.dumps(ledger, indent=2) + '\n')
raise SystemExit(0 if ledger['ok'] else 1)
CHECK
