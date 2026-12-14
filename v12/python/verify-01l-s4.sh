#!/bin/sh
# S4 focused shared Job projection; deterministic fixtures, no live provider or build.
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

# Expand the touched module into exact IDs, plus focused mount regressions.
# No whole logical group, slow end-to-end class or registry edit is selected.
selected = ['tests.job_manager.test_status_snapshot', 'tests.tools.test_offline_job_status',
    'tests.job_manager.test_status',
    'tests.job_manager.test_run_replacement', 'tests.job_manager.test_run_replacement_dispatch',
    'tests.manager.test_provider_home', 'tests.tools.test_job_observation',
    'tests.tools.test_owner_phase_start.OwnerPhaseStart.test_standalone_settlement_missing_report_before_expiry_and_replay',
    'tests.tools.test_owner_phase_start.OwnerPhaseStart.test_standalone_recovery_hold_is_not_released',
    'tests.tools.test_owner_phase_start.OwnerPhaseStart.test_settled_verification_failure_admits_implementation_start',
    'tests.tools.test_stage_execution.OrdinaryReviewUncertainty.test_uncertain_delivery_replays_after_restart_without_acceptance']
loader = unittest.TestLoader()
ids = [test.id() for test in parallel_test.iterate(loader.loadTestsFromNames(selected))]
if loader.errors:
    raise SystemExit('\n'.join(loader.errors))
repo = str(Path.cwd().parents[1])
before = source_identity.identity(repo, ['v12'], parallel_test.consumed_inputs())
suite = parallel_test.Suite(Path.cwd(), parallel_test.PARALLEL_MODULES,
    parallel_test.SERIAL_MODULES, supervised=parallel_test.SUPERVISED_MODULES)
suite.check_registry()
suite.check_groups()
suite.check_collected_ids(ids)
shards = parallel_test.partition(ids)
run = parallel_test.Run(suite)
jobs = parallel_test.resolve_jobs(str(min(4, run.detected)), run.detected, len(shards))
print('[01l-s4] selected IDs only; Python', sys.version.split()[0], 'workers', jobs, flush=True)
started = time.monotonic()
try:
    run.open_result_root()
    work = parallel_test.shard_work(run, shards, '01l-s4')
    done = run.drive(work, jobs, '01l-s4')
    reports = sorted((parallel_test.harvest(item) for item in done), key=lambda one: one['label'])
finally:
    run.shutdown()
ledger = parallel_test.account(ids, reports)
ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable, worker_count=jobs,
    groups=['job_manager', 'manager-pure', 'tools-pure'], selection='focused IDs, not whole groups',
    command='sh v12/python/verify-01l-s4.sh',
    environment={'python': sys.version, 'jsonschema': importlib.metadata.version('jsonschema'),
        'TMPDIR': os.environ.get('TMPDIR'), 'provider': 'simulated', 'engine': 'simulated mount facts'})
after = source_identity.identity(repo, ['v12'], parallel_test.consumed_inputs())
if before != after:
    print('SOURCE DRIFT', file=sys.stderr)
    ledger['ok'] = False
for report in reports:
    for failure in report['failures'] + report['errors']:
        print(failure['id'], failure['trace'], file=sys.stderr)
for group in ledger['groups']:
    group_ids = [one for one in ids if suite.group_of(parallel_test.module_of(one)) == group]
    group_reports = [one for one in reports if one['ids'] and one['ids'][0] in group_ids]
    print('[01l-s4] focused group', group)
    parallel_test.present_accounting(parallel_test.account(group_ids, group_reports), sys.stdout)
parallel_test.present_accounting(ledger, sys.stdout)
print('[01l-s4] elapsed', round(ledger['seconds'], 3), 'seconds')
if os.environ.get('BATON_01L_S4_SUMMARY'):
    destination = Path(os.environ['BATON_01L_S4_SUMMARY'])
    destination.write_text(json.dumps(ledger, indent=2) + '\n')
    destination.with_suffix('.source.json').write_text(json.dumps(before, indent=2) + '\n')
    destination.with_suffix('.source-after.json').write_text(json.dumps(after, indent=2) + '\n')
raise SystemExit(0 if ledger['ok'] else 1)
CHECK
