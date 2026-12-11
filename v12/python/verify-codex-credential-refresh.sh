#!/bin/sh
# Work 00H: each new Codex attempt receives the CURRENT credential of its
# assigned subscription, including when it reuses a retained private provider
# home; conversation and workspace state and subscription isolation are
# preserved. Exercises the `seeded-refreshed` realization end to end: the
# leaf-only replacement and recovery refusals in the shared provider policy,
# the manager-side refresh gate on completed initialization evidence, the
# production Codex adapter contract, and a two-attempt rotation demonstration
# on one retained home over disposable stores, deterministic engine and
# FIXTURE credentials only — the second attempt receives the rotated value and
# neither fixture value reaches any file outside the credential deliveries.
# No daemon, network, live provider or real credential is used or read.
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

names = ['tests.manager.test_provider_home',
         'tests.manager.test_codex_draft',
         'tests.tools.test_codex_selection',
         'tests.tools.test_provider_selection.CodexToClaude',
         'tests.tools.test_provider_selection.NativeCodexReview']
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
print('[codex-credential-refresh] Python', sys.version.split()[0], 'jsonschema',
      importlib.metadata.version('jsonschema'), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix='codex-credential-refresh-') as directory:
    plan, report = Path(directory, 'plan.json'), Path(directory, 'report.json')
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result['label'] = 'codex-credential-refresh'
ledger = parallel_test.account(ids, [result])
ledger['seconds'] = time.monotonic() - started
ledger['interpreter'] = sys.executable
ledger['groups'] = ['manager-pure', 'tools-pure']
for failure in result['failures'] + result['errors']:
    print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print('[codex-credential-refresh] elapsed', round(ledger['seconds'], 3), 'seconds')
if os.environ.get('BATON_CODEX_CREDENTIAL_REFRESH_SUMMARY'):
    Path(os.environ['BATON_CODEX_CREDENTIAL_REFRESH_SUMMARY']).write_text(
        json.dumps(ledger, indent=2) + '\n')
raise SystemExit(0 if status == 0 and ledger['ok'] else 1)
CHECK
