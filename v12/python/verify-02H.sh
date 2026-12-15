#!/bin/sh
# Installed source dispatcher help; no instance, provider, engine or frozen build.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
if [ -z "${TMPDIR:-}" ] && [ -d /scratch ]; then export TMPDIR=/scratch; fi
exec python3 -B - <<'CHECK'
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from tools import parallel_test, source_identity

# Expand only the two touched modules to exact IDs; one worker, no group run.
modules = ['tests.authority.test_job_archive', 'tests.tools.test_terminal_job_archive']
names = [test.id() for test in parallel_test.iterate(unittest.TestLoader().loadTestsFromNames(modules))]

ids = [test.id() for test in parallel_test.iterate(unittest.TestLoader().loadTestsFromNames(names))]
repo = Path.cwd().parents[1]
before = source_identity.identity(str(repo), ['v12'])
print('[02H] command: sh v12/python/verify-02H.sh', flush=True)
print('[02H] Python', sys.version, 'workers: 1; groups: authority, tools-pure; source:', before['content_digest'], flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix='02H-') as directory:
    plan, report = Path(directory, 'plan.json'), Path(directory, 'report.json')
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result['label'] = '02H'
ledger = parallel_test.account(ids, [result])
ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable,
              python=sys.version, workers=1, groups=['authority', 'tools-pure'], command='sh v12/python/verify-02H.sh')
after = source_identity.identity(str(repo), ['v12'])
ledger['source_unchanged'] = before == after
for failure in result['failures'] + result['errors']:
    print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print('[02H] elapsed', round(ledger['seconds'], 3), 'seconds; source unchanged:', before == after)
if os.environ.get('BATON_02H_SUMMARY'):
    path = Path(os.environ['BATON_02H_SUMMARY'])
    path.write_text(json.dumps(ledger, indent=2) + '\n')
    path.with_suffix('.source.json').write_text(json.dumps(before, indent=2) + '\n')
    path.with_suffix('.source-after.json').write_text(json.dumps(after, indent=2) + '\n')
raise SystemExit(0 if status == 0 and ledger['ok'] and before == after else 1)
CHECK
