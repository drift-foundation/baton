#!/bin/sh
# Deterministic real-store legacy upgrade, publisher and TUI; no live services.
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
import tempfile
import time
import unittest
from tools import parallel_test

names = ['tests.authority.test_work_display', 'tests.tools.test_stable_work_id',
         'tests.tools.test_job_tui']
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
print('[three-char-work-index] Python', sys.version.split()[0], 'jsonschema', importlib.metadata.version('jsonschema'), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix='three-char-index-') as directory:
    plan, report = Path(directory, 'plan.json'), Path(directory, 'report.json')
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result['label'] = 'three-char-work-index'
ledger = parallel_test.account(ids, [result])
ledger['seconds'] = time.monotonic() - started
ledger['interpreter'] = sys.executable
ledger['groups'] = ['authority', 'tools-pure']
for failure in result['failures'] + result['errors']:
    print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print('[three-char-work-index] elapsed', round(ledger['seconds'], 3), 'seconds')
if os.environ.get('BATON_THREE_CHAR_SUMMARY'):
    Path(os.environ['BATON_THREE_CHAR_SUMMARY']).write_text(json.dumps(ledger, indent=2) + '\n')
raise SystemExit(0 if status == 0 and ledger['ok'] else 1)
CHECK
