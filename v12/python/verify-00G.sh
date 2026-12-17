#!/bin/sh
# 00G: retained evidence and source bounds; simulated engine/provider only.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD:$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
if [ -w /scratch ]; then
    export TMPDIR=/scratch
    export BATON_V12_DISK_ROOT=/scratch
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

names = [
    'tests.tools.test_review_response.RetainedResponseBounds.test_adopted_failed_proposal_delivers_exact_evidence',
    'tests.tools.test_review_response.RetainedResponseBounds.test_adoption_cannot_authorize_another_checkpoint_or_producer',
    'tests.tools.test_review_response.RetainedResponseBounds.test_adopted_nonproposal_missing_claim_and_empty_attachments_explain_absence',
    'tests.tools.test_review_response.RetainedResponseBounds.test_yielded_request_and_handoff_deliver_nothing',
    'tests.tools.test_review_response.RetainedResponseBounds.test_adoption_does_not_waive_proposal_integrity',
    'tests.tools.test_review_response.RetainedResponseBounds.test_sealed_binary_bytes_and_manifest',
    'tests.tools.test_review_response.RetainedResponseBounds.test_per_file_and_total_bounds_refuse_before_delivery',
    'tests.tools.test_review_response.RetainedResponseBounds.test_unlisted_manifest_file_refuses_visibly',
    'tests.tools.test_review_response.RetainedResponseBounds.test_failed_attempt_is_not_evidence',
    'tests.tools.test_review_response.RetainedResponseBounds.test_missing_corrupt_and_symlink_custody_refuse',
    'tests.tools.test_review_response.RetainedResponseBounds.test_no_attachments_keeps_delivery_unchanged',
    'tests.tools.test_review_response.ReviewResponseDelivery.test_real_review_receives_sealed_bytes_and_preparation_replays',
    'tests.tools.test_review_response.ReviewResponseDelivery.test_owner_continuation_selects_latest_accepted_response',
    'tests.tools.test_review_response.ReviewResponseDelivery.test_same_job_implementation_retry_selects_latest_response',
    'tests.tools.test_review_response.ReviewResponseDelivery.test_review_retry_keeps_the_accepted_producer_evidence',
    'tests.tools.test_review_response.AdoptedAndYieldedReviews.test_owner_adopted_failed_proposal_with_evidence_is_independently_rejected',
    'tests.tools.test_review_response.AdoptedAndYieldedReviews.test_owner_adopted_failed_proposal_without_evidence_is_independently_rejected',
    'tests.tools.test_review_response.AdoptedAndYieldedReviews.test_finding_question_review_concludes_and_delivers_answer',
    'tests.tools.test_review_response.SourceEvidenceBoundary.test_archive_only_field_patch_is_refused_and_fixture_is_accepted',
    'tests.tools.test_review_response.SourceEvidenceBoundary.test_cumulative_git_proposal_checks_archive_paths_before_publication',
    'tests.tools.test_review_response.SourceEvidenceBoundary.test_response_custody_retains_full_log_ledger_and_provenance_by_digest',
    'tests.tools.test_review_response.SourceEvidenceBoundary.test_only_batons_evidence_root_is_reserved',
    'tests.tools.test_review_response.SourceEvidenceBoundary.test_landlock_sweep_default_goes_to_worker_attachments_and_host_output_is_explicit',
    'tests.job_manager.test_proposal_output_limit.WorkerAndManagerMeasurement.test_old_ceiling_and_new_overflow_are_enforced_by_both',
    'tests.job_manager.test_proposal_output_limit.WorkerAndManagerMeasurement.test_old_proposal_exact_ceiling_remains_valid',
]
plans = [[test.id() for test in parallel_test.iterate(unittest.TestLoader().loadTestsFromName(name))]
         for name in names]
ids = sum(plans, [])
if len(ids) != len(set(ids)) or not ids:
    raise SystemExit('00G requires unique collected cases')
root = Path.cwd().parents[1]
before = source_identity.identity(str(root), ['v12'], parallel_test.consumed_inputs())
started = time.monotonic()
print('[00G] Python', sys.version.split()[0], 'jsonschema',
      importlib.metadata.version('jsonschema'), 'workers 2', flush=True)
with tempfile.TemporaryDirectory(prefix='00G-') as directory:
    def run(item):
        number, selected = item
        plan, report = Path(directory, f'{number}.plan.json'), Path(directory, f'{number}.report.json')
        plan.write_text(json.dumps(dict(ids=selected, report=str(report))))
        done = subprocess.run([sys.executable, '-B', 'tools/parallel_test.py', 'run-shard', str(plan)],
                              capture_output=True, text=True, timeout=900)
        if not report.exists():
            raise RuntimeError(f'shard {number} exited {done.returncode}: {done.stderr}')
        result = json.loads(report.read_text())
        result['label'] = names[number]
        result['stdout'], result['stderr'] = done.stdout, done.stderr
        return result
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, enumerate(plans)))
ledger = parallel_test.account(ids, results)
ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable,
              groups=['tools-pure', 'job_manager'], workers=2,
              source_before=before,
              source_after=source_identity.identity(str(root), ['v12'], parallel_test.consumed_inputs()))
if ledger['source_before'] != ledger['source_after']:
    ledger['ok'] = False
    print('SOURCE DRIFT', file=sys.stderr)
for result in results:
    print(result['label'], flush=True)
    print(result['stdout'], end='')
    print(result['stderr'], end='', file=sys.stderr)
    for failure in result['failures'] + result['errors']:
        print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print('[00G] elapsed', round(ledger['seconds'], 3), 'seconds')
if os.environ.get('BATON_00G_SUMMARY'):
    Path(os.environ['BATON_00G_SUMMARY']).write_text(json.dumps(ledger, indent=2) + '\n')
raise SystemExit(0 if ledger['ok'] else 1)
CHECK
