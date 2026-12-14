#!/bin/sh
# Focused four-Job schedule and deterministic namespace regression; no live provider/engine.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD:$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
if [ -d /scratch ]; then export TMPDIR=/scratch; fi
exec python3 -B - <<'CHECK'
import importlib.metadata
import json
import os
from pathlib import Path
import sys
import time
import unittest
from tools import parallel_test, source_identity

target = 'tests.tools.test_scheduler_trace.TheComposedOwnersSupplyAuthorizedTransitions.test_the_opened_edge_and_one_integrator_serialize_four_jobs'
regression = 'tests.tools.test_stage_execution.TheTurnFixtureKeepsAttemptNamespacesSeparate.test_shared_display_prefix_cannot_reuse_another_turns_private_roots'
loader = unittest.TestLoader()
ids = [test.id() for test in parallel_test.iterate(loader.loadTestsFromNames([target, regression]))]
if loader.errors or ids != [target, regression]:
    raise SystemExit(f'gate collection failed: {loader.errors}; {ids}')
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
print('[03N] Python', sys.version.split()[0], 'jsonschema', importlib.metadata.version('jsonschema'),
      'workers', jobs, 'focused IDs only', flush=True)
started = time.monotonic()
try:
    run.open_result_root()
    done = run.drive(parallel_test.shard_work(run, shards, '03N'), jobs, '03N')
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
    command='sh v12/python/verify-03N-flake.sh', groups=['tools-pure (two focused IDs)'],
    environment=dict(python=sys.version, jsonschema=importlib.metadata.version('jsonschema'),
                     TMPDIR=os.environ.get('TMPDIR'), LD_PRELOAD=os.environ.get('LD_PRELOAD'),
                     provider='deterministic fixture', engine='simulated'), source_unchanged=before == after)
if os.environ.get('BATON_03N_SUMMARY'):
    destination = Path(os.environ['BATON_03N_SUMMARY'])
    destination.write_text(json.dumps(result, indent=2) + '\n')
    destination.with_suffix('.source.json').write_text(json.dumps(before, indent=2) + '\n')
    destination.with_suffix('.source-after.json').write_text(json.dumps(after, indent=2) + '\n')
print('[03N] focused schedule + namespace regression:', 'OK' if ok else 'FAILED',
      'in', round(result['seconds'], 3), 'seconds', flush=True)
raise SystemExit(0 if ok else 1)
CHECK
