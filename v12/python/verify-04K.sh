#!/bin/sh
# Focused log diagnostics and child-report regressions; deterministic provider/engine.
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

names = ['tests.tools.test_failure_cause', 'tests.tools.test_parallel_runner']
loader = unittest.TestLoader()
ids = [test.id() for test in parallel_test.iterate(loader.loadTestsFromNames(names))]
if loader.errors:
    raise SystemExit(str(loader.errors))
ids += [
    'tests.manager.test_boundary_inventory.EveryReceivingEntryHasOneOwner.test_every_receiving_entry_has_an_owning_validator',
    'tests.manager.test_boundary_inventory.EveryReceivingEntryHasOneOwner.test_no_entry_is_owned_twice',
    'tests.manager.test_boundary_inventory.EveryReceivingEntryHasOneOwner.test_no_declared_owner_is_stale',
    'tests.manager.test_boundary_inventory.EveryReceivingEntryHasOneOwner.test_every_boundary_call_belongs_to_an_entry_or_is_declared',
    'tests.manager.test_attempt_logs.TheLAUNCHMakesTheRoomBeforeAnythingStarts.test_DISCARD_removes_the_launch_and_LEAVES_the_evidence',
    'tests.manager.test_attempt_logs.TheLAUNCHMakesTheRoomBeforeAnythingStarts.test_a_RESTART_adopts_the_room_a_previous_incarnation_made',
    'tests.manager.test_attempt_logs.AChildThatNeverRanIsNOTACapture.test_a_CREDENTIAL_SYMLINK_is_never_followed_or_copied',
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
print('[04K] Python', sys.version.split()[0], 'jsonschema', importlib.metadata.version('jsonschema'),
      'workers', jobs, 'focused IDs only', flush=True)
started = time.monotonic()
try:
    run.open_result_root()
    done = run.drive(parallel_test.shard_work(run, shards, '04K'), jobs, '04K')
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
    command='sh v12/python/verify-04K.sh', groups=['tools-pure', 'manager-pure (focused IDs)', 'scans (boundary inventory IDs only)'],
    environment=dict(python=sys.version, jsonschema=importlib.metadata.version('jsonschema'),
                     TMPDIR=os.environ.get('TMPDIR'), LD_PRELOAD=os.environ.get('LD_PRELOAD'),
                     provider='deterministic fixture', engine='simulated'), source_unchanged=before == after)
if os.environ.get('BATON_04K_SUMMARY'):
    destination = Path(os.environ['BATON_04K_SUMMARY'])
    destination.write_text(json.dumps(result, indent=2) + '\n')
    destination.with_suffix('.source.json').write_text(json.dumps(before, indent=2) + '\n')
    destination.with_suffix('.source-after.json').write_text(json.dumps(after, indent=2) + '\n')
print('[04K] log diagnostics and child reports:', 'OK' if ok else 'FAILED',
      'in', round(result['seconds'], 3), 'seconds', flush=True)
raise SystemExit(0 if ok else 1)
CHECK
