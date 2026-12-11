#!/bin/sh
# Work 009: reuse the existing Job 734 header, with real-store nomination
# and deterministic TUI/archive snapshots. No field, engine or provider calls.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD:$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
if [ -w /scratch ]; then
    export TMPDIR="${TMPDIR:-/scratch}"
    export BATON_V12_DISK_ROOT="${BATON_V12_DISK_ROOT:-${TMPDIR:-/scratch}}"
fi
exec python3 -B - <<'CHECK'
import importlib.metadata
import json
import os
from pathlib import Path
import sys
import time
from tools import parallel_test, source_identity

root = Path.cwd()
repo = root.parent.parent
before = source_identity.identity(str(repo), ['v12'])
suite = parallel_test.Suite(root, parallel_test.PARALLEL_MODULES, parallel_test.SERIAL_MODULES,
                            supervised=parallel_test.SUPERVISED_MODULES)
suite.check_registry()
suite.check_groups()
run = parallel_test.Run(suite, jobs_override=2)
started = time.monotonic()
print('[detail-work-id] Python', sys.version.split()[0], 'jsonschema',
      importlib.metadata.version('jsonschema'), 'workers=2', flush=True)
try:
    run.open_result_root()
    ids = parallel_test.collect(run, 2, modules=['tests.tools.test_stable_work_id'])
    suite.check_collected_ids(ids)
    required = 'tests.tools.test_stable_work_id.TheCompactIdLeadsEveryPresentation.test_index_detail_narrow_terminal_nomination_and_archive'
    if required not in ids:
        raise RuntimeError('required detail-header regression was not collected')
    shards = parallel_test.partition(ids)
    done = run.drive(parallel_test.shard_work(run, shards, 'detail-work-id'), 2, 'detail-work-id')
    reports = [parallel_test.harvest(item) for item in done]
    parallel_test.present(reports, 'detail-work-id', sys.stdout)
    ledger = parallel_test.account(ids, reports)
finally:
    run.shutdown()
after = source_identity.identity(str(repo), ['v12'])
ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable,
              python=sys.version, workers=2, groups=['tools-pure'],
              source_before=before, source_after=after)
if before != after:
    ledger['ok'] = False
    print('[detail-work-id] SOURCE DRIFT', file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print('[detail-work-id] elapsed', round(ledger['seconds'], 3), 'seconds')
if os.environ.get('BATON_DETAIL_WORK_ID_SUMMARY'):
    Path(os.environ['BATON_DETAIL_WORK_ID_SUMMARY']).write_text(json.dumps(ledger, indent=2) + '\n')
raise SystemExit(0 if ledger['ok'] else 1)
CHECK
