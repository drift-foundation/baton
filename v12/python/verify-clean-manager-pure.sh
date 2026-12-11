#!/bin/sh
# Portable exact-id gate from the reproduced manager-pure base ledger.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD/src:$PWD"
export PYTHONDONTWRITEBYTECODE=1
if [ -z "${TMPDIR:-}" ] && [ -d /scratch ]; then export TMPDIR=/scratch; fi
python3 -B - <<'CHECK'
import importlib.metadata
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from tools import parallel_test

selection = json.loads(Path('tests/fixtures/manager-pure-cleanup.json').read_text())
ids = [row['id'] for row in selection['tests'] if row['gate']]
assert ids and len(ids) == len(set(ids)), 'empty or duplicate gate IDs'
for row in selection['tests']:
    if not row['gate']:
        print('[excluded prerequisite]', row['id'], row['reason'], flush=True)
print('[manager-pure gate] Python', sys.version.split()[0], 'jsonschema',
      importlib.metadata.version('jsonschema'), 'workers 1', flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix='manager-pure-gate-') as directory:
    plan, report = Path(directory, 'plan.json'), Path(directory, 'report.json')
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result['label'] = 'manager-pure-base-failures'
ledger = parallel_test.account(ids, [result])
ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable,
              worker_count=1, group='manager-pure', base=selection['base'])
for failure in result['failures'] + result['errors']:
    print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print('[manager-pure gate] elapsed', round(ledger['seconds'], 3), 'seconds')
if os.environ.get('BATON_MANAGER_PURE_SUMMARY'):
    Path(os.environ['BATON_MANAGER_PURE_SUMMARY']).write_text(json.dumps(ledger, indent=2) + '\n')
raise SystemExit(0 if status == 0 and ledger['ok'] else 1)
CHECK
