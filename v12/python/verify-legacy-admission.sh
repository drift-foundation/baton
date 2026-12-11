#!/bin/sh
# Ambient-python gate for the legacy installed admission and joined managed flow.
set -eu
cd "$(dirname "$0")"
# The worker's /tmp is a small noexec tmpfs. All fixtures require executable,
# writable disk storage outside a repository; callers may explicitly select it.
if [ -d /scratch ]; then
    TMPDIR="${TMPDIR:-${BATON_LEGACY_ADMISSION_TMPDIR:-/scratch/legacy-admission-tmp}}"
else
    TMPDIR="${TMPDIR:-${BATON_LEGACY_ADMISSION_TMPDIR:-/var/tmp}}"
fi
mkdir -p "$TMPDIR"
export TMPDIR
export BATON_V12_STACK_TEST_ROOT="${BATON_V12_STACK_TEST_ROOT:-${TMPDIR:-/var/tmp}}"
export PYTHONPATH=src
exec python3 - <<'PY'
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from tools import parallel_test as runner

started = time.monotonic()
if sys.version_info < (3, 13):
    raise SystemExit('environment prerequisite: Python >= 3.13')
for command in ('git', 'just'):
    if shutil.which(command) is None:
        raise SystemExit('environment prerequisite: ' + command + ' on PATH')
from tests.git_isolation import preflight
preflight()
with tempfile.TemporaryDirectory(prefix='tools-pure-preflight-') as directory:
    script = Path(directory, 'probe')
    script.write_text('#!/bin/sh\nprintf scratch-ready\n')
    script.chmod(0o700)
    try:
        answer = subprocess.run([str(script)], capture_output=True, timeout=5, check=True)
        assert answer.stdout == b'scratch-ready'
        with open(Path(directory, 'child-output'), 'w+b') as output:
            answer = subprocess.run([sys.executable, '-c', 'print("scratch-ready")'], stdout=output, stderr=subprocess.STDOUT, timeout=5)
            output.seek(0)
            assert answer.returncode == 0 and output.read() == b'scratch-ready\n'
    except (OSError, AssertionError, subprocess.SubprocessError) as error:
        raise SystemExit('environment prerequisite: executable writable disk-backed TMPDIR with child output support: ' + type(error).__name__)
modules = ['tests.tools.test_next_run', 'tests.tools.test_next_run_managed', 'tests.tools.test_next_run_flow']
suite = runner.Suite(runner.ROOT, runner.PARALLEL_MODULES, runner.SERIAL_MODULES, supervised=runner.SUPERVISED_MODULES)
suite.check_registry()
suite.check_groups()
assert all(runner.group_of(name) == 'tools-pure' for name in modules)
run = runner.Run(suite, min(2, os.process_cpu_count() or 1))
previous = {number: signal.signal(number, run.record_signal) for number in (signal.SIGINT, signal.SIGTERM)}
summary = Path(os.environ.get('BATON_LEGACY_ADMISSION_SUMMARY', str(Path(tempfile.gettempdir(), 'legacy-admission.summary.json'))))
source = summary.with_suffix('.source.json')
def identity(path):
    subprocess.run([sys.executable, '-m', 'tools.source_identity', '--repo', str(Path.cwd().parents[1]), '--declared', 'v12'], stdout=path.open('w'), check=True)
identity(source)
print('[gate] interpreter', sys.executable, sys.version.split()[0], 'workers', run.jobs_override, 'TMPDIR', tempfile.gettempdir(), flush=True)
try:
    run.open_result_root()
    ids = runner.collect(run, run.jobs_override, modules=modules)
    ids = [name for name in ids if not name.startswith('tests.tools.test_next_run_managed.') or name.rsplit('.', 1)[-1] in {
        'test_missing_project_selection_refuses_before_installation',
        'test_partial_allocation_retains_identity_and_uses_another_for_next_input',
        'test_recovery_after_prepared_receipt_interruption_replays_one_allocation'}]
    shards = runner.partition(ids, suite.method_split)
    done = run.drive(runner.shard_work(run, shards, 'legacy-admission'), run.jobs_override, 'legacy-admission')
    reports = sorted((runner.harvest(item) for item in done), key=lambda item: item['label'])
    result = runner.present(reports, 'legacy-admission', sys.stdout)
    ledger = runner.account(ids, reports, optional={})
    ledger.update(group='tools-pure', modules=modules,
                  duration_seconds=time.monotonic() - started, workers=run.jobs_override, interpreter=sys.executable)
    ledger['ok'] = ledger['ok'] and result['ok']
    after = summary.with_suffix('.source-after.json')
    identity(after)
    ledger['source_unchanged'] = json.loads(source.read_text()) == json.loads(after.read_text())
    ledger['ok'] = ledger['ok'] and ledger['source_unchanged']
    summary.write_text(json.dumps(ledger, indent=2) + '\n')
    runner.present_accounting(ledger, sys.stdout)
    print('[gate] ledger', summary, flush=True)
    code = 0 if ledger['ok'] else 1
finally:
    run.shutdown()
    for number, handler in previous.items():
        signal.signal(number, handler)
raise SystemExit(code if not run.pending_signal else 128 + run.pending_signal)
PY
