#!/bin/sh
# Failure diagnostics with deterministic providers; no engine or frozen build.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
if [ -z "${TMPDIR:-}" ] && [ -d /scratch ]; then export TMPDIR=/scratch; fi
exec python3 -B - <<'CHECK'
import importlib.metadata
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from tools import parallel_test, source_identity

# Individual IDs only; no whole group or slow end-to-end class.
names = ['tests.tools.test_failure_cause.FailureCause.test_selected_provider_home_never_becomes_verifier_home', 'tests.tools.test_failure_cause.FailureCause.test_missing_working_directory_is_a_launch_failure', 'tests.tools.test_failure_cause.FailureCause.test_gate_preserves_tmpdir_under_real_boundary', 'tests.tools.test_failure_cause.FailureCause.test_denied_read_names_enforced_boundary_everywhere', 'tests.tools.test_failure_cause.FailureCause.test_verifier_cannot_read_credentials_or_parent_process', 'tests.tools.test_failure_cause.FailureCause.test_unavailable_isolation_refuses_without_running_task', 'tests.tools.test_failure_cause.FailureCause.test_failed_enforcement_and_overlapping_root_never_run_task', 'tests.tools.test_failure_cause.FailureCause.test_verifier_refuses_inherited_secret_environment', 'tests.tools.test_failure_cause.ResponseContract.test_log_availability_never_copies_sidecar_prose', 'tests.tools.test_failure_cause.FailureCause.test_missing_executable_has_specific_cause_everywhere', 'tests.tools.test_failure_cause.FailureCause.test_failed_test_retains_id_and_redacted_tails_everywhere', 'tests.tools.test_failure_cause.FailureCause.test_timeout_is_distinct_from_a_test_failure', 'tests.tools.test_failure_cause.FailureCause.test_provider_unable_keeps_its_structured_reason', 'tests.tools.test_failure_cause.FailureCause.test_tail_bound_and_next_invocation_do_not_reuse_old_bytes', 'tests.tools.test_failure_cause.FailureCause.test_unreadable_registered_credential_suppresses_output', 'tests.tools.test_failure_cause.ResponseContract.test_new_unable_requires_category_reason_step_and_ids', 'tests.tools.test_failure_cause.ResponseContract.test_historical_response_and_result_remain_readable', 'tests.tools.test_failure_cause.ResponseContract.test_summary_is_bounded_single_line_and_shape_redacted', 'tests.manager.test_claude_agent.ResearchFindings.test_submission_tool_can_declare_inability', 'tests.manager.test_claude_agent.FailureIsHonest.test_a_candidate_whose_verification_failed_is_not_completed', 'tests.manager.test_attempt_failure_cause.TheWorkerDeclaredAxisIsComposedFromSEALEDEVIDENCE.test_the_DECLARATION_MEMBER_SET_is_CLOSED_and_every_leaf_is_a_WRAPPER', 'tests.manager.test_attempt_failure_cause.TheWorkerDeclaredAxisIsComposedFromSEALEDEVIDENCE.test_a_FOREIGN_ATTEMPTS_artifact_is_NOT_attributed_here', 'tests.tools.test_attempt_diagnostics.TheWorkerDeclaredEndingIsItsOwnAxis.test_the_OWNED_DECLARATION_VOCABULARY_does_not_drift', 'tests.tools.test_worker_inbox.TerminalInboxCatchup.test_unable_is_also_checked_before_acceptance', 'tests.tools.test_native_handoffs.ResponsePreflight.test_cli_diagnostics_and_clean_phases', 'tests.tools.test_native_handoffs.ResponsePreflight.test_all_phase_contracts_repair_once_and_replay_never_dispatches', 'tests.tools.test_review_response.RetainedResponseBounds.test_adopted_nonproposal_missing_claim_and_empty_attachments_explain_absence', 'tests.tools.test_review_response.RetainedResponseBounds.test_sealed_binary_bytes_and_manifest', 'tests.tools.test_job_tui.AttemptCauses.test_verification_exit_1_with_no_recorded_test_id', 'tests.manager.test_attempt_logs.AChildThatNeverRanIsNOTACapture.test_a_TIMEOUT_leaves_both_streams_PARTIAL_rather_than_whole', 'tests.manager.test_attempt_logs.PartialEvidenceSURVIVES.test_adopt_keeps_every_byte_a_previous_incarnation_wrote']
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
repo = Path.cwd().parents[1]
before = source_identity.identity(str(repo), ['v12'], parallel_test.consumed_inputs())
print('[failure-cause] Python', sys.version.split()[0], 'jsonschema', importlib.metadata.version('jsonschema'), flush=True)
print('[failure-cause] workers=1; deterministic engine/provider fixtures; no live services', flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix='failure-cause-', dir=os.environ.get('TMPDIR') or ('/scratch' if Path('/scratch').is_dir() else None)) as directory:
    plan, report = Path(directory, 'plan.json'), Path(directory, 'report.json')
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result['label'] = 'failure-cause'
ledger = parallel_test.account(ids, [result])
ledger['seconds'] = time.monotonic() - started
ledger['interpreter'] = sys.executable
ledger['groups'] = ['tools-pure', 'manager-pure', 'job_manager']
ledger['workers'] = 1
ledger['command'] = 'sh v12/python/verify-failure-cause.sh'
ledger['source_before'] = before
ledger['source_after'] = source_identity.identity(str(repo), ['v12'], parallel_test.consumed_inputs())
if ledger['source_after'] != before:
    ledger['ok'] = False
    print('SOURCE DRIFT', file=sys.stderr)
for failure in result['failures'] + result['errors']:
    print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print('[failure-cause] elapsed', round(ledger['seconds'], 3), 'seconds')
if os.environ.get('BATON_FAILURE_CAUSE_SUMMARY'):
    Path(os.environ['BATON_FAILURE_CAUSE_SUMMARY']).write_text(json.dumps(ledger, indent=2) + '\n')
raise SystemExit(0 if status == 0 and ledger['ok'] else 1)
CHECK
