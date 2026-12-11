#!/bin/sh
# Base-ledger failure IDs for the job_manager/authority/tools-packaged slice.
# Real local stores/Git; deterministic engine/provider boundaries only.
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

# Reproduced on admitted base 3d00c2ef (descendant of host baseline 6587cc1d).
# The job_manager ledger has 40 failed IDs; its error is also a failed ID.
BASE_IDS = ['tests.authority.test_boundary.Isolation.test_nothing_reaches_for_v11_the_node_host_or_a_dossier',
 'tests.job_manager.test_admission_drain.RequestAcceptance.test_nominated_same_job_recovery_uses_no_new_permit',
 'tests.job_manager.test_admission_drain.RequestAcceptance.test_retired_successor_is_not_revived_by_pending_scan',
 'tests.job_manager.test_creation.TheGenerationAgreement.test_an_override_reaches_the_store_through_the_creation',
 'tests.job_manager.test_creation.TheRetryContractIsPreserved.test_a_created_job_can_be_retried_by_the_existing_operation',
 'tests.job_manager.test_job_control.ProfileAdmissionRegression.test_normal_creation_omitted_and_matching_settings',
 'tests.job_manager.test_job_control.TheTemplatePath.test_a_request_may_select_a_profile_and_the_resolution_records_it',
 'tests.job_manager.test_publication_recovery_execution.TheApprovalNowReachesARealAdmission.test_every_prerequisite_is_available_and_the_job_is_admitted',
 'tests.job_manager.test_publication_recovery_execution.TheConnectedRecoveryFromARealPooledProducer.test_a_cancellation_during_review_stops_it_and_tells_the_owner',
 'tests.job_manager.test_publication_recovery_execution.TheConnectedRecoveryFromARealPooledProducer.test_a_rejection_is_the_reviewers_own_outcome',
 'tests.job_manager.test_publication_recovery_execution.TheConnectedRecoveryFromARealPooledProducer.test_a_restart_after_the_review_turn_collects_one_verdict',
 'tests.job_manager.test_publication_recovery_execution.TheConnectedRecoveryFromARealPooledProducer.test_a_restart_between_handoff_and_review_starts_one_reviewer',
 'tests.job_manager.test_publication_recovery_execution.TheConnectedRecoveryFromARealPooledProducer.test_a_stopped_original_is_held_then_removed_recovered_and_reviewed',
 'tests.job_manager.test_publication_recovery_execution.TheConnectedRecoveryFromARealPooledProducer.test_a_verdict_not_bound_to_this_handoff_is_not_collected',
 'tests.job_manager.test_publication_recovery_execution.TheConnectedRecoveryFromARealPooledProducer.test_an_acceptance_over_a_command_nobody_saw_end_is_not_collected',
 'tests.job_manager.test_publication_recovery_execution.TheConnectedRecoveryFromARealPooledProducer.test_an_acceptance_over_a_timed_out_required_check_is_not_collected',
 'tests.job_manager.test_publication_recovery_execution.TheConnectedRecoveryFromARealPooledProducer.test_an_acceptance_without_the_workers_own_passed_check_is_held',
 'tests.job_manager.test_publication_recovery_execution.TheConnectedRecoveryFromARealPooledProducer.test_an_expiry_during_review_stops_it_and_tells_the_owner',
 'tests.job_manager.test_publication_recovery_execution.TheConnectedRecoveryFromARealPooledProducer.test_read_only_status_binds_publication_to_its_own_input',
 'tests.job_manager.test_publication_recovery_execution.TheConnectedRecoveryFromARealPooledProducer.test_the_commands_carry_a_real_failed_producer_to_the_handoff',
 'tests.job_manager.test_publication_recovery_execution.TheConnectedRecoveryFromARealPooledProducer.test_the_ordinary_reviewer_runs_and_its_verdict_is_collected',
 'tests.job_manager.test_publication_recovery_execution.TheConnectedRecoveryFromARealPooledProducer.test_the_reviewers_own_commands_are_supervised_and_counted',
 'tests.job_manager.test_retained_recovery_admission.TheOwnerReadsTheItemAndTheApprovalAdmitsOneSuccessor.test_one_approval_admits_one_durable_review_only_successor',
 'tests.job_manager.test_retained_recovery_execution.RetainedRecoveryReachesTheIndependentReviewer.test_acceptance_for_other_verifier_evidence_is_held',
 'tests.job_manager.test_retained_recovery_execution.RetainedRecoveryReachesTheIndependentReviewer.test_acceptance_without_verifier_evidence_binding_is_held',
 'tests.job_manager.test_retained_recovery_execution.RetainedRecoveryReachesTheIndependentReviewer.test_nominated_admission_interruption_replays_original_intent',
 'tests.job_manager.test_retained_recovery_execution.RetainedRecoveryReachesTheIndependentReviewer.test_nominated_changed_nomination_is_readable_but_refuses_handoff',
 'tests.job_manager.test_retained_recovery_execution.RetainedRecoveryReachesTheIndependentReviewer.test_nominated_conflicting_old_execution_holds',
 'tests.job_manager.test_retained_recovery_execution.RetainedRecoveryReachesTheIndependentReviewer.test_nominated_git_candidate_unchanged_command_reaches_review_in_original_job',
 'tests.job_manager.test_retained_recovery_execution.RetainedRecoveryReachesTheIndependentReviewer.test_nominated_job_control_expiry_preserves_pass_and_continues_review_only',
 'tests.job_manager.test_retained_recovery_execution.RetainedRecoveryReachesTheIndependentReviewer.test_nominated_old_reservation_is_retired_and_approval_replayed',
 'tests.job_manager.test_retained_recovery_execution.RetainedRecoveryReachesTheIndependentReviewer.test_nominated_recovery_clock_expiry_preserves_pass_and_continues_review_only',
 'tests.job_manager.test_retained_recovery_execution.RetainedRecoveryReachesTheIndependentReviewer.test_nominated_result_interruption_reconciles_one_verifier_and_review',
 'tests.job_manager.test_retained_recovery_execution.RetainedRecoveryReachesTheIndependentReviewer.test_nominated_unknown_old_execution_holds',
 'tests.job_manager.test_retained_recovery_execution.RetainedRecoveryReachesTheIndependentReviewer.test_nominated_unrelated_note_and_policy_change_do_not_block_pass',
 'tests.job_manager.test_retained_recovery_execution.RetainedRecoveryReachesTheIndependentReviewer.test_old_git_producer_admission_prepares_source_and_reaches_independent_review',
 'tests.job_manager.test_retained_recovery_execution.RetainedRecoveryReachesTheIndependentReviewer.test_restart_after_handoff_reaches_review_without_repeating_verification',
 'tests.job_manager.test_retained_recovery_execution.RetainedRecoveryReachesTheIndependentReviewer.test_retained_candidate_reaches_actual_independent_acceptance',
 'tests.job_manager.test_retained_recovery_execution.RetainedRecoveryReachesTheIndependentReviewer.test_review_only_reaches_acceptance_without_another_verifier',
 'tests.job_manager.test_retained_recovery_execution.RetainedRecoveryReachesTheIndependentReviewer.test_substantive_rejection_remains_rejected',
 'tests.job_manager.test_serving_renewal.ProductionLaunch.test_job_serving_reaches_envelope_acquisition_and_dispatch',
 'tests.tools.test_packaged_creation.TheFrozenCommandRefusesTruthfully.test_the_permitted_override_reaches_the_resolved_limits']
REGRESSIONS = ['tests.authority.test_boundary.Isolation.test_declared_values_do_not_exempt_filesystem_calls_or_other_modules',
 'tests.job_manager.test_retained_recovery_execution.RecoveredResponseEvidence.test_failed_recovered_checkpoint_delivers_exact_original_sealed_evidence',
 'tests.job_manager.test_retained_recovery_execution.RecoveredResponseEvidence.test_failed_attempt_without_frozen_fenced_recovery_still_refuses',
 'tests.job_manager.test_retained_recovery_execution.RecoveredResponseEvidence.test_unpublished_recovery_has_no_sealed_response_and_no_fallback',
 'tests.job_manager.test_retained_recovery_execution.RecoveredResponseEvidence.test_recovered_checkpoint_does_not_waive_missing_claimed_evidence']

packaged = [name for name in BASE_IDS if name.startswith('tests.tools.test_packaged_creation.')]
prerequisites = {}
if not os.environ.get('BATON_V12_STACK_DISTRO'):
    prerequisites = {name: 'Required packaged gate: set BATON_V12_STACK_DISTRO to a built distro and rerun this command; see TESTING.md.' for name in packaged}
    for name, reason in prerequisites.items():
        print('[ENVIRONMENT PREREQUISITE]', name, reason, flush=True)
    if os.environ.get('BATON_CLEAN_JOB_MANAGER_PACKAGED_REQUIRED') == '1':
        raise SystemExit('BATON_V12_STACK_DISTRO is required for the packaged gate')
else:
    os.environ['BATON_V12_STACK_PACKAGING_REQUIRED'] = '1'
ids = sorted(set(BASE_IDS + REGRESSIONS) - prerequisites.keys())
collected = [test.id() for test in parallel_test.iterate(unittest.TestLoader().loadTestsFromNames(ids))]
if sorted(collected) != ids:
    raise SystemExit('clean-job-manager collection differs from the exact required IDs')
plans = {}
for name in ids:
    plans.setdefault(name.rsplit('.', 1)[0], []).append(name)
root = Path.cwd().parents[1]
before = source_identity.identity(str(root), ['v12'], parallel_test.consumed_inputs())
started = time.monotonic()
print('[clean-job-manager] Python', sys.version.split()[0], 'jsonschema', importlib.metadata.version('jsonschema'),
      'workers 2', 'distro', os.environ.get('BATON_V12_STACK_DISTRO'), flush=True)
with tempfile.TemporaryDirectory(prefix='clean-job-manager-') as directory:
    def run(item):
        number, (label, selected) = item
        plan, report = Path(directory, f'{number}.plan.json'), Path(directory, f'{number}.report.json')
        plan.write_text(json.dumps(dict(ids=selected, report=str(report))))
        done = subprocess.run([sys.executable, '-B', 'tools/parallel_test.py', 'run-shard', str(plan)],
                              capture_output=True, text=True, timeout=600)
        result = json.loads(report.read_text()) if report.exists() else {}
        result['label'] = label
        result['process_status'] = done.returncode
        if done.returncode or not report.exists():
            print(label, 'exit', done.returncode, done.stderr, flush=True)
        return result
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, enumerate(plans.items())))
ledger = parallel_test.account(ids, results, optional={})
ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable,
              groups=['job_manager', 'authority', 'tools-packaged'], workers=2,
              base_failure_ids=BASE_IDS, environment_prerequisites=prerequisites,
              source_before=before,
              source_after=source_identity.identity(str(root), ['v12'], parallel_test.consumed_inputs()))
if ledger['source_before'] != ledger['source_after'] or any(result['process_status'] for result in results):
    ledger['ok'] = False
for result in results:
    for failure in result.get('failures', []) + result.get('errors', []):
        print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print('[clean-job-manager] elapsed', round(ledger['seconds'], 3), 'seconds')
if os.environ.get('BATON_CLEAN_JOB_MANAGER_SUMMARY'):
    Path(os.environ['BATON_CLEAN_JOB_MANAGER_SUMMARY']).write_text(json.dumps(ledger, indent=2) + '\n')
raise SystemExit(0 if ledger['ok'] else 1)
CHECK
