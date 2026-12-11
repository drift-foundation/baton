#!/bin/sh
# D-m: retained unable proposals on shallow and full-history private lines.
# Real Git and owner Start over disposable stores; engine/provider simulated.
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

names = ['tests.manager.test_checkpoint_profiles.RetainedProposalShallowLine',
         'tests.tools.test_same_job_retry.ShallowUnableRetry',
         'tests.tools.test_cancel_retained_proposal.RetainedProposalCancellation']
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
required = {
    'tests.manager.test_checkpoint_profiles.RetainedProposalShallowLine.' + name
    for name in ('test_shallow_line_verifies_without_pre_base_history',
                 'test_full_history_line_verifies',
                 'test_silent_fetch_rejection_names_missing_base_before_unpack',
                 'test_fetch_of_wrong_base_is_refused_before_unpack',
                 'test_shallow_line_still_refuses_incomplete_bundle',
                 'test_shallow_line_still_requires_exact_bundle_head',
                 'test_shallow_line_still_requires_entry_ancestry',
                 'test_shallow_bundle_cannot_borrow_post_base_prerequisites_from_line')}
required.update('tests.tools.test_same_job_retry.ShallowUnableRetry.' + name
                for name in ('test_owner_start_resumes_shallow_unable_proposal',
                             'test_owner_start_resumes_full_history_unable_proposal'))
if not required.issubset(ids):
    raise SystemExit('shallow-retry missing required cases: ' + ', '.join(sorted(required - set(ids))))
print('[shallow-retry] Python', sys.version.split()[0], 'jsonschema',
      importlib.metadata.version('jsonschema'), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix='shallow-retry-') as directory:
    plan, report = Path(directory, 'plan.json'), Path(directory, 'report.json')
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result['label'] = 'shallow-retry'
ledger = parallel_test.account(ids, [result])
ledger['seconds'] = time.monotonic() - started
ledger['interpreter'] = sys.executable
ledger['groups'] = ['tools-pure', 'manager-pure']
for failure in result['failures'] + result['errors']:
    print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print('[shallow-retry] elapsed', round(ledger['seconds'], 3), 'seconds')
if os.environ.get('BATON_SHALLOW_RETRY_SUMMARY'):
    Path(os.environ['BATON_SHALLOW_RETRY_SUMMARY']).write_text(
        json.dumps(ledger, indent=2) + '\n')
raise SystemExit(0 if status == 0 and ledger['ok'] else 1)
CHECK
