#!/bin/sh
# Installed command parsers and deterministic owner refusals; no live services.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
if [ -z "${TMPDIR:-}" ] && [ -d /scratch ]; then export TMPDIR=/scratch; fi
exec python3 -B - <<'CHECK'
import importlib.metadata
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from tools import parallel_test, source_identity

# Exact ids, including one for every inventoried installed command leaf.
from tests.tools import test_command_refusals
names = [f"tests.tools.test_command_refusals.{cls.__name__}.{name}"
         for cls in (test_command_refusals.InstalledErrors,
                     test_command_refusals.EntryPoints,
                     test_command_refusals.RealOwnerRefusals)
         for name in unittest.TestLoader().getTestCaseNames(cls)]
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
repo = Path.cwd().parents[1]
before = source_identity.identity(str(repo), ['v12'], parallel_test.consumed_inputs())
print('[command-refusals] Python', sys.version.split()[0], 'jsonschema', importlib.metadata.version('jsonschema'), flush=True)
print('[command-refusals] workers=1; deterministic engine/provider fixtures; no live services', flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix='command-refusals-', dir=os.environ.get('TMPDIR') or ('/scratch' if Path('/scratch').is_dir() else None)) as directory:
    plan, report = Path(directory, 'plan.json'), Path(directory, 'report.json')
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result['label'] = 'command-refusals'
ledger = parallel_test.account(ids, [result])
ledger['seconds'] = time.monotonic() - started
ledger['interpreter'] = sys.executable
ledger['groups'] = ['tools-pure']
ledger['workers'] = 1
ledger['command'] = 'sh v12/python/verify-command-refusals.sh'
ledger['source_before'] = before
ledger['source_after'] = source_identity.identity(str(repo), ['v12'], parallel_test.consumed_inputs())
if ledger['source_after'] != before:
    ledger['ok'] = False
    print('SOURCE DRIFT', file=sys.stderr)
for failure in result['failures'] + result['errors']:
    print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print('[command-refusals] elapsed', round(ledger['seconds'], 3), 'seconds')
if os.environ.get('BATON_COMMAND_REFUSALS_SUMMARY'):
    Path(os.environ['BATON_COMMAND_REFUSALS_SUMMARY']).write_text(json.dumps(ledger, indent=2) + '\n')
raise SystemExit(0 if status == 0 and ledger['ok'] else 1)
CHECK
