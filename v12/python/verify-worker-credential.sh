#!/bin/sh
# Dedicated Claude source: deterministic credentials, no live provider or build.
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
selected = ['tests.tools.test_user_credentials',
    'tests.manager.test_provider_home.ClaudeConsumerMount.test_legacy_link_and_regular_file_reconcile_without_reading_secrets',
    'tests.manager.test_provider_home.ClaudeConsumerMount.test_unexpected_leaf_and_parent_links_and_special_files_refuse',
    'tests.manager.test_provider_home.ClaudeConsumerMount.test_two_rotated_deliveries_preserve_session_and_writable_adjacent_state',
    'tests.manager.test_provider_home.ClaudeConsumerMount.test_missing_writable_and_replaced_mounts_refuse_before_managed_writes',
    'tests.manager.test_provider_home.ClaudeConsumerMount.test_old_adapter_contract_refuses_explicitly']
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
jobs = parallel_test.resolve_jobs(str(min(16, run.detected)), run.detected, len(shards))
print('[worker-credential] selected IDs only; Python', sys.version.split()[0], 'workers', jobs, flush=True)
started = time.monotonic()
try:
    run.open_result_root()
    work = parallel_test.shard_work(run, shards, 'worker-credential')
    done = run.drive(work, jobs, 'worker-credential')
    reports = sorted((parallel_test.harvest(item) for item in done), key=lambda one: one['label'])
finally:
    run.shutdown()
ledger = parallel_test.account(ids, reports)
ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable, worker_count=jobs,
    groups=['tools-pure', 'manager-pure'], selection='focused IDs, not whole groups',
    command='sh v12/python/verify-worker-credential.sh',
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
    print('[worker-credential] focused group', group)
    parallel_test.present_accounting(parallel_test.account(group_ids, group_reports), sys.stdout)
parallel_test.present_accounting(ledger, sys.stdout)
print('[worker-credential] elapsed', round(ledger['seconds'], 3), 'seconds')
if os.environ.get('BATON_WORKER_CREDENTIAL_SUMMARY'):
    destination = Path(os.environ['BATON_WORKER_CREDENTIAL_SUMMARY'])
    destination.write_text(json.dumps(ledger, indent=2) + '\n')
    destination.with_suffix('.source.json').write_text(json.dumps(before, indent=2) + '\n')
    destination.with_suffix('.source-after.json').write_text(json.dumps(after, indent=2) + '\n')
raise SystemExit(0 if ledger['ok'] else 1)
CHECK
