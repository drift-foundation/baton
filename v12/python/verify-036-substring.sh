#!/bin/sh
# Regression checks for numeric/identifier JSON substring collisions.
# Uses deterministic providers and a real fixed Git hash.
# Whole-group scans are an owner integration checkpoint, not this focused gate.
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
from tools import parallel_test

names = [
    "tests.tools.test_connected_creation.ThePackagedResourcesResolve.test_the_install_verified_the_runtime_it_recorded",
    "tests.tools.test_codex_selection.CodexMissingAttribution.test_host_holds_evidenced_terminal_success_and_refuses_ending",
    'tests.job_manager.test_retained_recovery_execution.OneApprovedRecoveryVerifiesTheRetainedBytesAndReachesReview.test_the_gate_opens_only_on_the_handoff_and_the_tick_then_admits',
    'tests.job_manager.test_retained_recovery_execution.ARenewedFailureEarnsOneAnalysisAndOneOwnerItemAndNoSuccessor.test_no_review_is_ever_released_by_a_failed_verification',
    'tests.manager.test_attempt_failure_cause.TheWorkerDeclaredAxisIsComposedFromSEALEDEVIDENCE.test_an_UNSUPPORTED_RESULT_GENERATION_is_refused_rather_than_decoded',
    'tests.manager.test_claude_agent.FailureIsHonest.test_a_timed_out_turn_names_one_bound_in_its_sentence_and_record',
    'tests.manager.test_claude_agent.ThePreparedLineTurnCommitsAndDeclaresItsObjects.test_a_timed_out_line_turn_reports_one_bound_in_both_places',
    'tests.manager.test_claude_agent.NoUsableReportIsNoVerdictAtAll.test_a_timed_out_review_names_its_effective_bound_and_no_verdict',
    'tests.tools.test_attempt_diagnostics.JobFactsAndObservationTimeReachTheReport.test_an_UNOWNED_closed_value_is_UNKNOWN_and_is_never_echoed',
    'tests.tools.test_job_task_delivery.TheConnectedPreparationPath.test_two_jobs_prepare_independently_on_one_worker',
    'tests.tools.test_single_worker.CredentialRestartProvesTheLiveRuntimeFirst.test_a_mismatched_credential_mount_is_refused_and_stopped',
    'tests.tools.test_worker_visibility.NoObservationIsAttachedToAnAttemptThatDidNotEarnIt.test_the_old_episodes_allocation_is_refused_on_the_new_one',
    'tests.tools.test_worker_visibility.NoObservationIsAttachedToAnAttemptThatDidNotEarnIt.test_the_old_episodes_activity_is_refused_on_the_new_one',
    'tests.job_manager.test_retained_recovery_admission.RecoveryAdmissionIsNotRunnable.test_unknown_verification_and_restart_never_offer_review',
    'tests.job_manager.test_retained_recovery_admission.RecoveryAdmissionIsNotRunnable.test_failed_verification_never_offers_review',
    'tests.job_manager.test_retained_recovery_admission.RecoveryAdmissionIsNotRunnable.test_passed_account_without_candidate_handoff_stays_blocked',
    'tests.job_manager.test_retained_recovery_admission.RecoveryAdmissionIsNotRunnable.test_review_only_keeps_exact_lineage_but_cannot_bypass_missing_handoff',
    'tests.job_manager.test_retained_recovery_admission.RecoveryAdmissionIsNotRunnable.test_cancelled_successor_never_offers_review',
    'tests.job_manager.test_retained_recovery_admission.RecoveryAdmissionIsNotRunnable.test_expired_successor_never_offers_review',
]
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
print("[036-substring] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="036-substring-check-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "036-substring-commit"
ledger = parallel_test.account(ids, [result])
ledger["seconds"] = time.monotonic() - started
ledger["interpreter"] = sys.executable
ledger["groups"] = ["manager-pure", "tools-pure", "job_manager"]
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[036-substring] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_036_SUMMARY"):
    Path(os.environ["BATON_036_SUMMARY"]).write_text(json.dumps(ledger, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
