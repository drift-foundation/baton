#!/bin/sh
# Focused provider failure diagnostics regressions; deterministic provider/engine.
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

ids = [
    'tests.tools.test_job_observation.SharedObservation.test_provider_failure_relabels_only_its_own_attribution_deferral',
    'tests.tools.test_job_observation.SharedObservation.test_attribution_holds_name_typed_cause_and_owner_action_on_all_views',
    'tests.tools.test_provider_selection.SelectedCase.test_02p_provider_authentication_failure_is_shown_and_not_acceptable',
    'tests.tools.test_provider_selection.SelectedCase.test_R3_held_cause_and_owner_action_survive_passes_and_restart',
    'tests.tools.test_provider_selection.ProviderFailureRetry.test_authentication_failure_retries_with_start_phase',
    'tests.tools.test_provider_selection.ProviderFailureRetry.test_limit_failure_retries_with_start_phase',
    'tests.tools.test_provider_selection.CodexCredentialFaultRetry.test_revoked_refresh_is_a_credential_fault_with_its_cause_and_recovery',
    'tests.manager.test_boundary_inventory.EveryReceivingEntryHasOneOwner.test_every_receiving_entry_has_an_owning_validator',
    'tests.manager.test_boundary_inventory.EveryReceivingEntryHasOneOwner.test_no_entry_is_owned_twice',
    'tests.manager.test_boundary_inventory.EveryReceivingEntryHasOneOwner.test_every_boundary_call_belongs_to_an_entry_or_is_declared',
    'tests.manager.test_boundary_inventory.EveryReceivingEntryHasOneOwner.test_no_declared_owner_is_stale',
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
print('[042] Python', sys.version.split()[0], 'jsonschema', importlib.metadata.version('jsonschema'),
      'workers', jobs, 'focused IDs only', flush=True)
started = time.monotonic()
try:
    run.open_result_root()
    done = run.drive(parallel_test.shard_work(run, shards, '042'), jobs, '042')
    reports = sorted((parallel_test.harvest(item) for item in done), key=lambda one: one['label'])
finally:
    run.shutdown()
ledger = parallel_test.account(ids, reports)
for report in reports:
    for failure in report['failures'] + report['errors']:
        print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
after = source_identity.identity(repo, ['v12'], parallel_test.consumed_inputs())
ok = ledger['ok'] and before == after
result = dict(ok=ok, ledger=ledger, reports=reports,
    seconds=time.monotonic() - started, worker_count=jobs, interpreter=sys.executable,
    command='sh v12/python/verify-042.sh', groups=['tools-pure (focused IDs)', 'scans (boundary inventory IDs only)'],
    environment=dict(python=sys.version, jsonschema=importlib.metadata.version('jsonschema'),
                     TMPDIR=os.environ.get('TMPDIR'), LD_PRELOAD=os.environ.get('LD_PRELOAD'),
                     provider='deterministic fixture', engine='simulated'), source_unchanged=before == after)
if os.environ.get('BATON_042_SUMMARY'):
    destination = Path(os.environ['BATON_042_SUMMARY'])
    destination.write_text(json.dumps(result, indent=2) + '\n')
    destination.with_suffix('.source.json').write_text(json.dumps(before, indent=2) + '\n')
    destination.with_suffix('.source-after.json').write_text(json.dumps(after, indent=2) + '\n')
print('[042] provider failure projection:', 'OK' if ok else 'FAILED',
      'in', round(result['seconds'], 3), 'seconds', flush=True)
raise SystemExit(0 if ok else 1)
CHECK
