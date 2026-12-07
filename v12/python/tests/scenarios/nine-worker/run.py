"""Reconcile focused unittest evidence; raw artifacts belong outside the checkout."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

VERSION = Path(__file__).resolve().parents[4]
PYTHON = VERSION / 'python'
SELECTIONS = {
    'approved': ['tests.tools.test_design_approval', 'tests.tools.test_sticky_worker_assignment'],
    'workflow': ['tests.tools.test_design_approval', 'tests.tools.test_sticky_worker_assignment', 'tests.tools.test_native_handoffs'],
    'in-flight': ['tests.tools.test_nine_worker.InFlight'],
    'matrix': ['tests.tools.test_nine_worker'],
    'matrix-ordinary': ['tests.tools.test_nine_worker.Comparison.test_comparable_ordinary_workload'],
    'matrix-design': ['tests.tools.test_nine_worker.Comparison.test_dedicated_design_pipeline'],
    'matrix-legacy': ['tests.tools.test_nine_worker.Comparison.test_legacy_design_baseline', 'tests.tools.test_nine_worker.Comparison.test_three_worker_pool_refuses_new_design_template'],
    'focused': ['tests.job_manager.test_templates', 'tests.job_manager.test_role_contract', 'tests.job_manager.test_creation', 'tests.job_manager.test_scheduling', 'tests.manager.test_provider_home', 'tests.tools.test_creation_ports', 'tests.tools.test_pool', 'tests.tools.test_project_source_scaling', 'tests.tools.test_parallel_runner'],
    'providers': ['tests.tools.test_provider_selection', 'tests.manager.test_provider_context', 'tests.manager.test_provider_context_delivery'],
}


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument('selection', choices=SELECTIONS)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    root = args.output.resolve()
    if root.is_relative_to(VERSION.parent) or root.is_relative_to('/tmp'):
        parser.error('evidence must be on disk outside the checkout and /tmp')
    root.mkdir(parents=True, exist_ok=False)
    env = dict(os.environ, TMPDIR=str(root), PYTHONPATH='src', PYTHONDONTWRITEBYTECODE='1')
    prepared = subprocess.check_output(['python3', '-m', 'tools.environment', 'interpreter'], cwd=PYTHON, env=env, text=True).strip()
    def python(*argv):
        return subprocess.check_output([prepared, *argv], cwd=PYTHON, env=env, text=True)
    def save(name, value):
        (root / name).write_text(json.dumps(value, indent=2, sort_keys=True) + '\n')
    def source():
        return json.loads(python('-m', 'tools.source_identity', '--declared', 'v12'))
    ids = SELECTIONS[args.selection]
    collection = json.loads(python('-c', "import unittest,json,sys; s=unittest.defaultTestLoader.loadTestsFromNames(sys.argv[1:]); flatten=lambda s: [i for t in s for i in (flatten(t) if isinstance(t,unittest.TestSuite) else [t.id()])]; print(json.dumps(flatten(s)))", *ids))
    before = source()
    save('source.json', before)
    command = ['sh', '-ec', 'cd v12 && just test-one tests.tools.test_design_approval tests.tools.test_sticky_worker_assignment'] if args.selection == 'approved' else ['just', 'test-one', *ids]
    working = VERSION.parent if args.selection == 'approved' else VERSION
    header = dict(selection=ids, command=command, groups=['tools-pure', 'job_manager', 'manager-pure'],
                  interpreter=prepared, versions=json.loads(python('-c', "import sys,json,importlib.metadata as m; print(json.dumps(dict(python=sys.version,jsonschema=m.version('jsonschema'))))")),
                  uid=os.getuid(), cpus=os.cpu_count(), engine='simulated; no Docker selected', live_providers=False,
                  storage=str(root), collected=len(collection), collected_ids=collection)
    save('header.json', header)
    started = time.monotonic()
    with (root / 'stdout.log').open('w') as out, (root / 'tests.log').open('w') as err:
        result = subprocess.run(['timeout', '--kill-after=10s', '1200s', *command], cwd=working, env=env, stdout=out, stderr=err)
    duration = time.monotonic() - started
    after = source()
    save('source-after.json', after)
    log = (root / 'tests.log').read_text()
    # unittest -v announces each started id before execution, including when a
    # docstring moves its outcome to the next line. Require a successful outcome
    # before the next announcement, and reconcile the runner's executed count.
    announcements = list(re.finditer(r'^test\w* \((tests\.[\w.]+)\)', log, re.M))
    executed = [m.group(1) for m in announcements]
    passed = []
    for n, match in enumerate(announcements):
        end = announcements[n + 1].start() if n + 1 < len(announcements) else len(log)
        if re.search(r'(?:\.\.\. |^)ok\s*$', log[match.start():end], re.M):
            passed.append(match.group(1))
    count = re.search(r'^Ran (\d+) tests? in ', log, re.M)
    okay = (result.returncode == 0 and before == after and len(set(collection)) == len(collection)
            and len(set(executed)) == len(executed) and sorted(collection) == sorted(executed) == sorted(passed)
            and count is not None and int(count.group(1)) == len(collection))
    ledger = dict(ok=okay, returncode=result.returncode, seconds=duration, collected=collection, executed=executed, passed=passed,
                  unaccounted=sorted(set(collection) - set(executed)), not_passed=sorted(set(collection) - set(passed)), source_drift=before != after)
    save('ledger.json', ledger)
    workloads = [json.loads(line.removeprefix('NINE_WORKER_WORKLOAD ')) for line in (root / 'stdout.log').read_text().splitlines() if line.startswith('NINE_WORKER_WORKLOAD ')]
    save('workloads.json', workloads)
    save('in-flight.json', [json.loads(line.removeprefix('NINE_WORKER_IN_FLIGHT ')) for line in (root / 'stdout.log').read_text().splitlines() if line.startswith('NINE_WORKER_IN_FLIGHT ')])
    save('digests.json', {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in root.iterdir() if p.is_file()})
    print(json.dumps(dict(ok=okay, collected=len(collection), executed=len(executed), passed=len(passed), seconds=duration, output=str(root))))
    return 0 if okay else 1


if __name__ == '__main__':
    sys.exit(main())
