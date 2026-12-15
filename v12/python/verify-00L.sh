#!/bin/sh
# Job 00L: request-local failures stay the request's own. Deterministic
# provider/engine fixtures only; no live instance, daemon or network.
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
    # A refusal while recording the acknowledgment after the committed
    # admission is answered, the exact retry replays the receipt, and the
    # serving manager survives.
    'tests.tools.test_owner_phase_start.OwnerPhaseStart.test_00L_a_refused_acknowledgment_after_a_committed_start_cannot_stop_the_manager',
    # A committed settlement receipt at the configured document bounds is
    # acknowledged by a bounded reference and stays readable on exact retry.
    'tests.tools.test_owner_phase_start.OwnerPhaseStart.test_00L_settlement_receipt_at_the_document_bounds_is_acknowledged_by_reference',
    # A result beyond the configured limit is refused and exposed; the manager
    # serves an independent request and a restart preserves committed effects.
    'tests.tools.test_owner_phase_start.OwnerPhaseStart.test_00L_a_result_beyond_the_configured_limit_keeps_the_manager_serving_and_restarting',
    # The two pinned lost-reply behaviors, under the 00L containment.
    'tests.tools.test_owner_phase_start.StartWithdrawal.test_frozen_assignment_and_lost_queue_answer_replay_without_routing',
    'tests.tools.test_manual_takeover.ManualTakeover.test_queue_survives_lost_reply_and_restart',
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
print('[00L] Python', sys.version.split()[0], 'jsonschema', importlib.metadata.version('jsonschema'),
      'workers', jobs, 'focused IDs only', flush=True)
started = time.monotonic()
try:
    run.open_result_root()
    done = run.drive(parallel_test.shard_work(run, shards, '00L'), jobs, '00L')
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
    command='sh v12/python/verify-00L.sh', groups=['tools-pure (focused IDs)'],
    environment=dict(python=sys.version, jsonschema=importlib.metadata.version('jsonschema'),
                     TMPDIR=os.environ.get('TMPDIR'), LD_PRELOAD=os.environ.get('LD_PRELOAD'),
                     provider='deterministic fixture', engine='simulated'), source_unchanged=before == after)
if os.environ.get('BATON_00L_SUMMARY'):
    destination = Path(os.environ['BATON_00L_SUMMARY'])
    destination.write_text(json.dumps(result, indent=2) + '\n')
    destination.with_suffix('.source.json').write_text(json.dumps(before, indent=2) + '\n')
    destination.with_suffix('.source-after.json').write_text(json.dumps(after, indent=2) + '\n')
print('[00L] request-local failure isolation:', 'OK' if ok else 'FAILED',
      'in', round(result['seconds'], 3), 'seconds', flush=True)
raise SystemExit(0 if ok else 1)
CHECK
