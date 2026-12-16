#!/bin/sh
# 04R: a Job row shows the Job's captured name first (owner ruling 2026-12-15), whichever Run acts. Real stores and the
# installed commands; engine/provider boundaries are deterministic fixtures.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD:$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
if [ -w /scratch ]; then
    export TMPDIR="${TMPDIR:-/scratch}"
    export BATON_V12_DISK_ROOT="${BATON_V12_DISK_ROOT:-${TMPDIR:-/scratch}}"
fi
exec python3 -B - <<'CHECK'
from concurrent.futures import ThreadPoolExecutor
import importlib.metadata
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from tools import parallel_test, source_identity

names = ['tests.job_manager.test_run_replacement_dispatch.SuccessorName',
         'tests.tools.test_job_observation.TheJobRowShowsTheJobsName',
         'tests.tools.test_job_runs_workflow']
plans = [[test.id() for test in parallel_test.iterate(unittest.TestLoader().loadTestsFromName(name))]
         for name in names]
ids = sum(plans, [])
if len(ids) != len(set(ids)) or not ids:
    raise SystemExit('04R requires unique collected cases')
required = ('tests.job_manager.test_run_replacement_dispatch.SuccessorName.'
            'test_a_replaced_jobs_rows_show_the_jobs_captured_name',
            'tests.tools.test_job_observation.TheJobRowShowsTheJobsName.'
            'test_a_replaced_jobs_row_shows_the_jobs_name_not_the_runs',
            'tests.tools.test_job_runs_workflow.TheWorkedJobRunFlow.'
            'test_the_00H_flow_on_the_installed_nouns')
missing = [one for one in required if one not in ids]
if missing:
    raise SystemExit('04R requires the replaced-Run name cases; not collected: ' + ', '.join(missing))
root = Path.cwd().parents[1]
before = source_identity.identity(str(root), ['v12'], parallel_test.consumed_inputs())
started = time.monotonic()
print('[04R] Python', sys.version.split()[0], 'jsonschema',
      importlib.metadata.version('jsonschema'), 'workers 2', flush=True)
with tempfile.TemporaryDirectory(prefix='04R-job-row-name-') as directory:
    def run(item):
        number, selected = item
        plan, report = Path(directory, f'{number}.plan.json'), Path(directory, f'{number}.report.json')
        plan.write_text(json.dumps(dict(ids=selected, report=str(report))))
        done = subprocess.run([sys.executable, '-B', 'tools/parallel_test.py', 'run-shard', str(plan)],
                              capture_output=True, text=True, timeout=600)
        if not report.exists():
            raise RuntimeError(f'shard {number} exited {done.returncode}: {done.stderr}')
        result = json.loads(report.read_text())
        result['label'] = names[number]
        return result
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, enumerate(plans)))
ledger = parallel_test.account(ids, results)
ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable,
              groups=['job_manager', 'tools-pure'], workers=2,
              source_before=before,
              source_after=source_identity.identity(str(root), ['v12'], parallel_test.consumed_inputs()))
if ledger['source_before'] != ledger['source_after']:
    ledger['ok'] = False
    print('SOURCE DRIFT', file=sys.stderr)
for result in results:
    for failure in result['failures'] + result['errors']:
        print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print('[04R] elapsed', round(ledger['seconds'], 3), 'seconds')
if os.environ.get('BATON_04R_SUMMARY'):
    Path(os.environ['BATON_04R_SUMMARY']).write_text(json.dumps(ledger, indent=2) + '\n')
raise SystemExit(0 if ledger['ok'] else 1)
CHECK
