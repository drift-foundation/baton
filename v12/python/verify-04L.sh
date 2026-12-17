#!/bin/sh
# Focused integration credential retirement regressions; deterministic provider/engine.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD:$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
if [ -z "${TMPDIR:-}" ] && [ -d /scratch ]; then export TMPDIR=/scratch; fi
exec python3 -B - <<'CHECK'
import importlib.metadata
import json
import os
from pathlib import Path
import sys
import time
import unittest
from tools import parallel_test, source_identity

# Exact focused IDs only; no whole classes or groups.
ids = [
    'tests.tools.test_integration_worker.DirectCredentialEndings.test_restart_and_teardown_refusals_name_the_owner_ending',
    'tests.tools.test_integration_worker.DirectCredentialEndings.test_running_and_restart_keep_slot',
    'tests.tools.test_integration_worker.DirectCredentialEndings.test_hold_and_explicit_abandonment_preserve_target_evidence',
    'tests.tools.test_integration_worker.DirectCredentialEndings.test_terminal_refusal_and_restart_retire',
    'tests.tools.test_integration_worker.DirectCredentialEndings.test_refresh_capable_login_refuses_through_port',
    'tests.tools.test_integration_worker.DirectCredentialEndings.test_refusal_fences_before_destroy_and_discharges_once',
    'tests.tools.test_integration_worker.DirectCredentialEndings.test_success_requires_pass_and_never_fences',
    'tests.tools.test_integration_worker.DirectCredentialEndings.test_start_failure_after_delivery_ends_never_started',
    'tests.tools.test_integration_worker.DirectCredentialEndings.test_live_assignment_is_never_destroyed_even_after_bad_fence',
    'tests.tools.test_integration_worker.DirectCredentialEndings.test_missing_discharge_capability_refuses_before_fence',
    'tests.tools.test_integration_worker.DirectCredentialEndings.test_crash_before_destroy_keeps_slot_and_restart_converges',
    'tests.tools.test_integration_worker.DirectCredentialEndings.test_crash_after_never_started_settlement_sweep_removes_slot',
    'tests.tools.test_integration_worker.DirectCredentialEndings.test_committed_cancellation_is_adopted_with_its_own_reason',
    'tests.tools.test_integration_worker.DirectCredentialEndings.test_gate_stays_blocked_until_committed_discharge_then_replays',
    'tests.tools.test_integration_worker.DirectCredentialEndings.test_reconciliation_during_fence_prevents_destroy',
    'tests.tools.test_integration_worker.DirectCredentialEndings.test_cancelled_never_started_attempt_adopts_fence_and_ends',
    'tests.tools.test_integration_worker.DirectCredentialEndings.test_held_abandonment_refuses_a_still_live_authority',
    'tests.tools.test_integration_worker.DirectCredentialEndings.test_retirement_refusals_name_the_installed_owner_ending',
    'tests.tools.test_stage_execution.OrdinaryTerminalLifecycle.test_owner_ends_held_direct_integration_and_frees_slot',
    'tests.tools.test_stage_execution.OrdinaryTerminalLifecycle.test_owner_direct_integration_ending_replays',
    'tests.tools.test_stage_execution.OrdinaryTerminalLifecycle.test_owner_direct_integration_ending_recovers_after_restart',
    'tests.tools.test_stage_execution.OrdinaryTerminalLifecycle.test_one_job_completes_correction_integration_and_terminal_handoff',
    'tests.tools.test_stage_execution.OrdinaryTerminalLifecycle.test_lost_pass_answer_remains_completed_after_a_later_assignment',
    'tests.tools.test_owner_phase_start.OwnerPhaseStart.test_standalone_implementation_settlement',
    'tests.tools.test_owner_phase_start.OwnerPhaseStart.test_standalone_settlement_missing_report_before_expiry_and_replay',
    'tests.tools.test_owner_phase_start.OwnerPhaseStart.test_settlement_interrupted_after_authority_release_resumes',
    'tests.tools.test_parallel_runner.FocusedGateDiagnostics.test_04I_reports_ledger_failure_and_source_drift_independently',
    'tests.tools.test_cli_help.InstalledHelp.test_every_dispatched_verb_has_a_parent_purpose',
    'tests.tools.test_cli_help.InstalledHelp.test_all_parser_operands_are_visible_in_installed_leaf_help',
    'tests.tools.test_cli_help.InstalledHelp.test_renamed_leaves_show_their_owning_parser_operands',
    'tests.tools.test_cli_help.InstalledHelp.test_option_selected_forms_show_both_parsers',
    'tests.tools.test_cli_help.InstalledHelp.test_every_top_level_command_answers_help_without_an_instance',
    'tests.tools.test_cli_help.InstalledHelp.test_document_readers_and_thread_help',
    'tests.tools.test_cli_help.InstalledHelp.test_drift_guard_rejects_an_undocumented_dispatch',
]


loader = unittest.TestLoader()
collected = [test.id() for test in parallel_test.iterate(loader.loadTestsFromNames(ids))]
if loader.errors or collected != ids:
    raise SystemExit(f"gate collection failed: {loader.errors}; {collected}")
repo = str(Path.cwd().parents[1])
before = source_identity.identity(repo, ['v12'], parallel_test.consumed_inputs())
suite = parallel_test.Suite(Path.cwd(), parallel_test.PARALLEL_MODULES,
    parallel_test.SERIAL_MODULES, supervised=parallel_test.SUPERVISED_MODULES)
suite.check_registry()
suite.check_groups()
suite.check_collected_ids(ids)
run = parallel_test.Run(suite)
shards = parallel_test.partition(ids)
jobs = parallel_test.resolve_jobs(str(min(4, run.detected)), run.detected, len(shards))
print('[04L] Python', sys.version.split()[0], 'jsonschema', importlib.metadata.version('jsonschema'),
      'workers', jobs, 'focused IDs only', flush=True)
started = time.monotonic()
try:
    run.open_result_root()
    done = run.drive(parallel_test.shard_work(run, shards, '04L'), jobs, '04L')
    reports = sorted((parallel_test.harvest(item) for item in done), key=lambda one: one['label'])
finally:
    run.shutdown()
ledger = parallel_test.account(ids, reports)
for report in reports:
    for failure in report['failures'] + report['errors']:
        print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
after = source_identity.identity(repo, ['v12'], parallel_test.consumed_inputs())
print('[04L] ledger result:', 'OK' if ledger['ok'] else 'FAILED', flush=True)
print('[04L] source drift:', 'NONE' if before == after else 'FAILED: source changed during verification', flush=True)
ok = ledger['ok'] and before == after
result = dict(ok=ok, ledger=ledger, reports=reports,
    seconds=time.monotonic() - started, worker_count=jobs, interpreter=sys.executable,
    command='sh v12/python/verify-04L.sh', groups=['tools-pure (focused IDs)', 'manager-pure (focused IDs)'],
    environment=dict(python=sys.version, jsonschema=importlib.metadata.version('jsonschema'),
                     TMPDIR=os.environ.get('TMPDIR'), LD_PRELOAD=os.environ.get('LD_PRELOAD'),
                     provider='deterministic fixture', engine='simulated'), source_unchanged=before == after)
if os.environ.get('BATON_04L_SUMMARY'):
    destination = Path(os.environ['BATON_04L_SUMMARY'])
    destination.write_text(json.dumps(result, indent=2) + '\n')
    destination.with_suffix('.source.json').write_text(json.dumps(before, indent=2) + '\n')
    destination.with_suffix('.source-after.json').write_text(json.dumps(after, indent=2) + '\n')
print('[04L] integration credential retirement:', 'OK' if ok else 'FAILED',
      'in', round(result['seconds'], 3), 'seconds', flush=True)
raise SystemExit(0 if ok else 1)
CHECK
