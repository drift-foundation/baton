#!/bin/sh
# D-s, with D-n/D-m guards: real Git/stores; simulated engine/provider boundaries.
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

names = ['tests.manager.test_claude_agent.AgentGitHistory',
         'tests.manager.test_claude_agent.ThePreparedLineRefusesWhatItCannotAccountFor',
         'tests.tools.test_same_job_retry.ContinuationDelivery',
         'tests.tools.test_job_observation.TheWorkerDeclaredEndingReachesBothSurfaces',
         'tests.manager.test_checkpoint_profiles.RecoveryIgnoredOutput',
         'tests.manager.test_checkpoint_profiles.RetainedProposalShallowLine',
         'tests.tools.test_same_job_retry.ShallowUnableRetry',
         'tests.tools.test_cancel_retained_proposal.RetainedProposalCancellation']
plans = [[test.id() for test in parallel_test.iterate(unittest.TestLoader().loadTestsFromName(name))]
         for name in names]
ids = sum(plans, [])
required = {
    'tests.tools.test_same_job_retry.ContinuationDelivery.test_owner_continuation_at_base_without_commit_stays_no_candidate',
    'tests.tools.test_same_job_retry.ContinuationDelivery.test_owner_continuation_delivers_two_retained_commits_without_new_commit',
    'tests.manager.test_claude_agent.AgentGitHistory.test_retained_two_commits_without_a_new_commit_are_delivered',
    'tests.manager.test_claude_agent.AgentGitHistory.test_no_edits_no_commit',
    'tests.manager.test_claude_agent.AgentGitHistory.test_retained_history_with_base_tree_is_no_candidate',
    'tests.manager.test_checkpoint_profiles.RecoveryIgnoredOutput.test_accounted_exchange_preserved_bytecode_discarded_and_replay_safe',
    'tests.tools.test_same_job_retry.ShallowUnableRetry.test_failed_verification_with_154_ignored_paths_resumes_retained_head',
    'tests.tools.test_same_job_retry.ShallowUnableRetry.test_pending_ignored_output_start_replays_same_operation_after_restart',
    'tests.tools.test_same_job_retry.ShallowUnableRetry.test_unknown_ignored_output_refuses_by_name_then_exact_start_replays'}
if not required.issubset(ids):
    raise SystemExit('continuation-delivery missing required cases: ' + ', '.join(sorted(required - set(ids))))
root = Path.cwd().parents[1]
before = source_identity.identity(str(root), ['v12'], parallel_test.consumed_inputs())
started = time.monotonic()
print('[continuation-delivery] Python', sys.version.split()[0], 'jsonschema',
      importlib.metadata.version('jsonschema'), 'workers 2', flush=True)
with tempfile.TemporaryDirectory(prefix='continuation-delivery-') as directory:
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
print('[continuation-delivery] elapsed', round(ledger['seconds'], 3), 'seconds')
if os.environ.get('BATON_CONTINUATION_DELIVERY_SUMMARY'):
    Path(os.environ['BATON_CONTINUATION_DELIVERY_SUMMARY']).write_text(json.dumps(ledger, indent=2) + '\n')
raise SystemExit(0 if ledger['ok'] else 1)
CHECK
