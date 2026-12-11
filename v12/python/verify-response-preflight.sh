#!/bin/sh
# Offline production-validator smoke; no executable temporary files or engine.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD/src:$PWD/src/baton_v12:$PWD/../worker${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
# Native workers have small tmpfs roots; use delivered private disk scratch.
if [ -z "${TMPDIR:-}" ] && [ -d /scratch ]; then export TMPDIR=/scratch; fi
python3 -B - <<'CHECK'
import importlib.metadata
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from tools import parallel_test

names = ['tests.tools.test_native_handoffs.ResponsePreflight',
         'tests.tools.test_native_handoffs.ResponsePreflightDuringTurn',
         'tests.tools.test_provider_selection.SelectedCase.test_response_repair_preserves_selected_claude_attribution',
         'tests.tools.test_provider_selection.SelectedCase.test_both_claude_turns_need_selected_model_participation',
         'tests.tools.test_provider_selection.NativeCodexReview.test_00w_codex_missing_review_response_is_repaired',
         'tests.tools.test_provider_selection.NativeCodexReview.test_00w_codex_repeat_failure_is_blocked_with_final_error']
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
print('[response-preflight] Python', sys.version.split()[0], 'jsonschema', importlib.metadata.version('jsonschema'), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix='response-preflight-') as directory:
    plan, report = Path(directory, 'plan.json'), Path(directory, 'report.json')
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result['label'] = 'response-preflight'
ledger = parallel_test.account(ids, [result])
ledger['seconds'] = time.monotonic() - started
ledger['interpreter'] = sys.executable
ledger['groups'] = ['tools-pure']
for failure in result['failures'] + result['errors']:
    print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print('[response-preflight] elapsed', round(ledger['seconds'], 3), 'seconds')
if os.environ.get('BATON_RESPONSE_PREFLIGHT_SUMMARY'):
    Path(os.environ['BATON_RESPONSE_PREFLIGHT_SUMMARY']).write_text(json.dumps(ledger, indent=2) + '\n')
raise SystemExit(0 if status == 0 and ledger['ok'] else 1)
CHECK
