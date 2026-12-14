#!/bin/sh
# 02V: online backups and forward-only upgrades; no live provider or build.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD:$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
# Native workers inherit a noexec /tmp; fake engine executables need scratch.
if [ -d /scratch ]; then export TMPDIR=/scratch; fi
exec python3 -B - <<'CHECK'
import importlib.metadata
import json
import os
from pathlib import Path
import sys
import time
import unittest
# Use the locked runtime closure on this same interpreter. Native workers can
# carry older system packages; the focused checks use the release's closure.
# No venv, build tools, distro build or system installation is involved.
import atexit
import hashlib
import importlib
import re
import shutil
import tempfile
import urllib.request
import zipfile
import io
lock = Path('requirements.lock').read_text().split('# --- build ---')[0]
pins = re.findall(r'(?m)^([a-z][a-z0-9-]*)==([^\s]+)\s*\\\s*--hash=sha256:([0-9a-f]{64})', lock)
assert len(pins) == 5, 'the runtime lock must name exactly five hashed wheels'
resolved = {}
for name, version, digest in pins:
    try:
        resolved[name] = importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        resolved[name] = None
if any(resolved[name] != version for name, version, _digest in pins):
    dependencies_home = tempfile.mkdtemp(prefix='02v-locked-runtime-')
    atexit.register(shutil.rmtree, dependencies_home)
    import sysconfig
    dependencies = sysconfig.get_path('purelib', scheme='posix_user', vars={'userbase': dependencies_home})
    Path(dependencies).mkdir(parents=True)
    os.environ['PYTHONUSERBASE'] = dependencies_home
    os.environ.pop('PYTHONNOUSERSITE', None)
    print('[02V-upgrade] preparing hash-locked runtime wheels on plain Python; no venv or distro build', flush=True)
    for name, version, digest in pins:
        with urllib.request.urlopen(f'https://pypi.org/pypi/{name}/{version}/json', timeout=30) as response:
            release = json.load(response)
        matches = [row for row in release['urls'] if row['filename'].endswith('.whl') and row['digests']['sha256'] == digest]
        if len(matches) != 1:
            raise SystemExit(f'locked wheel unavailable: {name}=={version}; supply the exact runtime closure to python3')
        with urllib.request.urlopen(matches[0]['url'], timeout=60) as response:
            payload = response.read()
        if hashlib.sha256(payload).hexdigest() != digest:
            raise SystemExit(f'wheel checksum differs for {name}; no tests ran')
        with zipfile.ZipFile(io.BytesIO(payload)) as wheel:
            for entry in wheel.namelist():
                if Path(entry).is_absolute() or '..' in Path(entry).parts:
                    raise SystemExit('unsafe wheel path; no tests ran')
            wheel.extractall(dependencies)
        print('[02V-upgrade] locked', name, version, digest, flush=True)
    sys.path.insert(0, dependencies)
    os.environ['PYTHONPATH'] = dependencies + os.pathsep + os.environ.get('PYTHONPATH', '')
    importlib.invalidate_caches()
    for name, version, _digest in pins:
        assert importlib.metadata.version(name) == version, name + ' did not resolve to its locked version'
from tools import parallel_test, source_identity

# Expand the touched module into exact IDs, plus focused mount regressions.
# Owner ruling 2026-12-14: focused IDs only, no logical groups or scans.
selected = ['tests.tools.test_instance_maintenance',
    'tests.tools.test_stack.DelayedKillCleanup',
    'tests.tools.test_stack.ValidIdleComposition.test_a_deployment_that_does_not_compose_fails_the_start',
    'tests.tools.test_command_refusals',
    'tests.tools.test_work_command',
    'tests.tools.test_environment.TheBootstrapRecipeReachesTheHelper.test_the_guides_DIRECT_helper_example_resolves_from_where_it_stands',
    'tests.tools.test_runtime_upgrade.TheRuntimeIsReplacedAndEverythingElseIsKept',
    'tests.tools.test_runtime_upgrade.AnInterruptedUpgradeIsFinishedByTheNextOne',
    'tests.tools.test_runtime_upgrade.AdapterPolicyCutover.test_interrupted_batch_replays_and_only_future_turns_use_new_policy',
    'tests.tools.test_job_store_conversion',
    'tests.tools.test_authority_conversion']
loader = unittest.TestLoader()
ids = [test.id() for test in parallel_test.iterate(loader.loadTestsFromNames(selected))]
if loader.errors:
    raise SystemExit('\n'.join(loader.errors))
repo = str(Path.cwd().parents[1])
before = source_identity.identity(repo, ['v12'], parallel_test.consumed_inputs())
suite = parallel_test.Suite(Path.cwd(), parallel_test.PARALLEL_MODULES,
    parallel_test.SERIAL_MODULES, supervised=parallel_test.SUPERVISED_MODULES)
# The runner deliberately replaces PYTHONPATH; user-site packages must also
# resolve correctly in its actual subprocess environment before any test runs.
import subprocess
child_versions = json.loads(subprocess.check_output(['python3', '-B', '-c',
    'import importlib.metadata,json; print(json.dumps({n:importlib.metadata.version(n) for n in ' + repr([name for name, _version, _digest in pins]) + '}))'],
    env=suite.environment(), text=True))
assert child_versions == {name: version for name, version, _digest in pins}, ('runner child dependencies differ', child_versions)
print('[02V-upgrade] runner child runtime', child_versions, flush=True)
suite.check_registry()
suite.check_groups()
suite.check_collected_ids(ids)
shards = parallel_test.partition(ids)
run = parallel_test.Run(suite)
jobs = parallel_test.resolve_jobs(str(min(4, run.detected)), run.detected, len(shards))
print('[02V-upgrade] selected IDs only; Python', sys.version.split()[0], 'workers', jobs, flush=True)
started = time.monotonic()
try:
    run.open_result_root()
    work = parallel_test.shard_work(run, shards, '02V-upgrade')
    done = run.drive(work, jobs, '02V-upgrade')
    reports = sorted((parallel_test.harvest(item) for item in done), key=lambda one: one['label'])
finally:
    run.shutdown()
ledger = parallel_test.account(ids, reports)
ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable, worker_count=jobs,
    groups=['tools-pure'], selection='focused IDs, not whole groups',
    command='sh v12/python/verify-02V-upgrade.sh',
    environment={'python': sys.version, 'jsonschema': importlib.metadata.version('jsonschema'),
        'TMPDIR': os.environ.get('TMPDIR'), 'provider': 'simulated', 'engine': 'simulated',
        'runtime_versions': {name: importlib.metadata.version(name) for name, _version, _digest in pins},
        'runtime_wheel_hashes': {name: digest for name, _version, digest in pins}})
after = source_identity.identity(repo, ['v12'], parallel_test.consumed_inputs())
if before != after:
    print('SOURCE DRIFT', file=sys.stderr)
    ledger['ok'] = False
for report in reports:
    for failure in report['failures'] + report['errors']:
        print(failure['id'], failure['trace'], file=sys.stderr)
for group in ledger['groups']:
    group_ids = [one for one in ids if suite.group_of(parallel_test.module_of(one)) == group]
    group_reports = [one for one in reports if one['ids'] and one['ids'][0] in group_ids]
    print('[02V-upgrade] focused group', group)
    parallel_test.present_accounting(parallel_test.account(group_ids, group_reports), sys.stdout)
parallel_test.present_accounting(ledger, sys.stdout)
print('[02V-upgrade] elapsed', round(ledger['seconds'], 3), 'seconds')
if os.environ.get('BATON_02V_UPGRADE_SUMMARY'):
    destination = Path(os.environ['BATON_02V_UPGRADE_SUMMARY'])
    destination.write_text(json.dumps(ledger, indent=2) + '\n')
    destination.with_suffix('.source.json').write_text(json.dumps(before, indent=2) + '\n')
    destination.with_suffix('.source-after.json').write_text(json.dumps(after, indent=2) + '\n')
raise SystemExit(0 if ledger['ok'] else 1)
CHECK
