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

# Collect the touched port module, then execute its individual IDs. No groups.
module_loader = unittest.TestLoader()
ids = [test.id() for test in parallel_test.iterate(module_loader.loadTestsFromName('tests.tools.test_integration_worker'))]
if module_loader.errors:
    raise SystemExit(module_loader.errors)
ids += [
    'tests.manager.test_attempts.ActivationNeedsAllThreeToAgree.test_the_live_assignment_must_agree_too',
    'tests.manager.test_offers.TheClaimAndItsSettlement.test_the_injected_claim_answer_owns_its_assignment_identity',
    'tests.tools.test_credential_sweep.TheSweepRemovesOnlyWhatTheStoreShowsEnded.test_live_kept_ended_removed_and_the_answer_is_paths_only',
    'tests.tools.test_credential_sweep.TheSweepRemovesOnlyWhatTheStoreShowsEnded.test_a_second_sweep_and_a_restarted_manager_remove_nothing_more',
    'tests.tools.test_managed_apply.AnOrdinaryManagedIntegration.test_preparation_judgments_apply_and_target_settle',
    'tests.tools.test_managed_apply.AnOrdinaryManagedIntegration.test_a_failed_apply_is_collected_and_settles_without_a_target_effect',
    'tests.tools.test_managed_apply.AnOrdinaryManagedIntegration.test_reopen_after_authority_receipt_before_final_handoff',
    'tests.tools.test_stage_execution.OrdinaryTerminalLifecycle.test_one_job_completes_correction_integration_and_terminal_handoff',
    'tests.tools.test_stage_execution.OrdinaryTerminalLifecycle.test_lost_pass_answer_remains_completed_after_a_later_assignment',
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
print('[04I] Python', sys.version.split()[0], 'jsonschema', importlib.metadata.version('jsonschema'),
      'workers', jobs, 'focused IDs only', flush=True)
started = time.monotonic()
try:
    run.open_result_root()
    done = run.drive(parallel_test.shard_work(run, shards, '04I'), jobs, '04I')
    reports = sorted((parallel_test.harvest(item) for item in done), key=lambda one: one['label'])
finally:
    run.shutdown()
ledger = parallel_test.account(ids, reports)
for report in reports:
    for failure in report['failures'] + report['errors']:
        print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
after = source_identity.identity(repo, ['v12'], parallel_test.consumed_inputs())
print('[04I] ledger result:', 'OK' if ledger['ok'] else 'FAILED', flush=True)
print('[04I] source drift:', 'NONE' if before == after else 'FAILED: source changed during verification', flush=True)
ok = ledger['ok'] and before == after
result = dict(ok=ok, ledger=ledger, reports=reports,
    seconds=time.monotonic() - started, worker_count=jobs, interpreter=sys.executable,
    command='sh v12/python/verify-04I.sh', groups=['tools-pure (focused IDs)', 'manager-pure (focused IDs)'],
    environment=dict(python=sys.version, jsonschema=importlib.metadata.version('jsonschema'),
                     TMPDIR=os.environ.get('TMPDIR'), LD_PRELOAD=os.environ.get('LD_PRELOAD'),
                     provider='deterministic fixture', engine='simulated'), source_unchanged=before == after)
if os.environ.get('BATON_04I_SUMMARY'):
    destination = Path(os.environ['BATON_04I_SUMMARY'])
    destination.write_text(json.dumps(result, indent=2) + '\n')
    destination.with_suffix('.source.json').write_text(json.dumps(before, indent=2) + '\n')
    destination.with_suffix('.source-after.json').write_text(json.dumps(after, indent=2) + '\n')
print('[04I] integration credential retirement:', 'OK' if ok else 'FAILED',
      'in', round(result['seconds'], 3), 'seconds', flush=True)
raise SystemExit(0 if ok else 1)
CHECK
