#!/bin/sh
# D-g: real authority/status owners; deterministic disposable fixtures.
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

names = ["satisfied-elsewhere", "existing-dispositions-and-settlement"]
plans = [
    [
        'tests.tools.test_satisfied_elsewhere.SatisfiedElsewhere.test_commit_citation_closes_without_candidate_job_or_dossier_and_is_visible',
        'tests.tools.test_satisfied_elsewhere.SatisfiedElsewhere.test_all_evidence_kinds_are_typed_and_durable',
        'tests.tools.test_satisfied_elsewhere.SatisfiedElsewhere.test_exact_replay_after_restart_and_conflicting_replays',
        'tests.tools.test_satisfied_elsewhere.SatisfiedElsewhere.test_malformed_missing_self_and_blank_evidence_refuse_before_binding',
        'tests.tools.test_satisfied_elsewhere.SatisfiedElsewhere.test_authorization_and_exact_assignment_are_required_and_ending_settles',
        'tests.tools.test_satisfied_elsewhere.SatisfiedElsewhere.test_interruption_after_binding_resumes_one_close',
        'tests.tools.test_satisfied_elsewhere.SatisfiedElsewhere.test_cancelled_and_rejected_remain_distinct_and_preserve_their_plain_rationale',
        'tests.tools.test_satisfied_elsewhere.SatisfiedElsewhere.test_help_documents_verb_and_required_evidence_without_store',
        'tests.tools.test_satisfied_elsewhere.CapturedWork.test_captured_objective_without_job_closes_and_work_show_preserves_history',
    ],
    [
        'tests.tools.test_disposition_command.TheClosure.test_a_passing_verification_alone_cannot_close_satisfyingly',
        'tests.tools.test_disposition_command.TheClosure.test_an_accepted_review_alone_cannot_close_satisfyingly',
        'tests.tools.test_disposition_command.TheClosure.test_the_whole_selected_path_closes_and_binds_its_acceptance',
        'tests.tools.test_disposition_command.TheClosure.test_a_non_satisfying_ending_needs_no_acceptance_and_keeps_evidence',
        'tests.tools.test_disposition_command.TheClosure.test_an_ending_that_is_not_satisfying_takes_no_candidate_operands',
        'tests.tools.test_disposition_command.TheClosure.test_a_denied_candidate_cannot_be_closed_satisfyingly',
        'tests.tools.test_disposition_command.TheClosure.test_an_actor_without_the_close_capability_closes_nothing',
        'tests.tools.test_disposition_command.TheClosure.test_an_unknown_outcome_refuses_before_anything_is_opened',
        'tests.tools.test_disposition_command.TheClosure.test_an_exact_retry_replays_the_close',
        'tests.tools.test_disposition_command.TheClosure.test_closing_a_live_assignment_needs_its_exact_identity',
        'tests.tools.test_disposition_command.TheClosure.test_a_stale_assignment_identity_refuses',
        'tests.tools.test_disposition_command.WhatOneIdentityMEANS.test_a_changed_close_retry_refuses_rather_than_replaying',
        'tests.tools.test_disposition_command.WhatOneIdentityMEANS.test_an_exact_close_retry_after_drift_replays_the_outcome',
        'tests.tools.test_disposition_command.WhatOneIdentityMEANS.test_a_second_close_under_a_NEW_identity_is_refused_by_the_authority',
        'tests.tools.test_disposition_command.WhatOneIdentityMEANS.test_a_non_satisfying_closure_records_prose_and_no_acceptance',
        'tests.job_manager.test_final_allocation_release.AttributableSettlementEnding.test_missing_or_nonending_evidence_never_clears_hold',
        'tests.job_manager.test_final_allocation_release.AttributableSettlementEnding.test_all_legitimate_ending_owners_are_accepted',
    ],
]
ids = sum(plans, [])
if len(ids) != len(set(ids)) or not ids:
    raise SystemExit('satisfied-elsewhere requires unique collected cases')
root = Path.cwd().parents[1]
before = source_identity.identity(str(root), ['v12'], parallel_test.consumed_inputs())
started = time.monotonic()
print('[satisfied-elsewhere] Python', sys.version.split()[0], 'jsonschema',
      importlib.metadata.version('jsonschema'), 'workers 2', flush=True)
with tempfile.TemporaryDirectory(prefix='satisfied-elsewhere-') as directory:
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
        if done.returncode != 0 and not (result['failures'] or result['errors']):
            raise RuntimeError(f'shard {number} exited {done.returncode}: {done.stderr}')
        return result
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, enumerate(plans)))
ledger = parallel_test.account(ids, results)
ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable,
              groups=['tools-pure', 'authority', 'job_manager'], workers=2,
              source_before=before,
              source_after=source_identity.identity(str(root), ['v12'], parallel_test.consumed_inputs()))
if ledger['source_before'] != ledger['source_after']:
    ledger['ok'] = False
    print('SOURCE DRIFT', file=sys.stderr)
for result in results:
    for failure in result['failures'] + result['errors']:
        print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print('[satisfied-elsewhere] elapsed', round(ledger['seconds'], 3), 'seconds')
if os.environ.get('BATON_SATISFIED_ELSEWHERE_SUMMARY'):
    Path(os.environ['BATON_SATISFIED_ELSEWHERE_SUMMARY']).write_text(json.dumps(ledger, indent=2) + '\n')
raise SystemExit(0 if ledger['ok'] else 1)
CHECK
