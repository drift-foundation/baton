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

names = [
    'tests.tools.test_cli_help.InstalledHelp.test_every_dispatched_verb_has_a_parent_purpose',
    'tests.tools.test_cli_help.InstalledHelp.test_all_parser_operands_are_visible_in_installed_leaf_help',
    'tests.tools.test_cli_help.InstalledHelp.test_option_selected_forms_show_both_parsers',
    'tests.tools.test_cli_help.InstalledHelp.test_document_readers_and_thread_help',
    'tests.tools.test_cli_help.InstalledHelp.test_every_top_level_command_answers_help_without_an_instance',
    'tests.tools.test_cli_help.InstalledHelp.test_drift_guard_rejects_an_undocumented_dispatch',
]
ids = [test.id() for test in parallel_test.iterate(unittest.TestLoader().loadTestsFromNames(names))]
repo = Path.cwd().parents[1]
before = source_identity.identity(str(repo), ['v12'])
print('[01F-cli-help] command: sh v12/python/verify-01F-cli-help.sh', flush=True)
print('[01F-cli-help] Python', sys.version, 'workers: 1; groups: tools-pure; source:', before['content_digest'], flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix='01F-cli-help-') as directory:
    plan, report = Path(directory, 'plan.json'), Path(directory, 'report.json')
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result['label'] = '01F-cli-help'
ledger = parallel_test.account(ids, [result])
ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable,
              python=sys.version, workers=1, groups=['tools-pure'], command='sh v12/python/verify-01F-cli-help.sh')
after = source_identity.identity(str(repo), ['v12'])
ledger['source_unchanged'] = before == after
for failure in result['failures'] + result['errors']:
    print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print('[01F-cli-help] elapsed', round(ledger['seconds'], 3), 'seconds; source unchanged:', before == after)
if os.environ.get('BATON_01F_SUMMARY'):
    path = Path(os.environ['BATON_01F_SUMMARY'])
    path.write_text(json.dumps(ledger, indent=2) + '\n')
    path.with_suffix('.source.json').write_text(json.dumps(before, indent=2) + '\n')
    path.with_suffix('.source-after.json').write_text(json.dumps(after, indent=2) + '\n')
raise SystemExit(0 if status == 0 and ledger['ok'] and before == after else 1)
CHECK
