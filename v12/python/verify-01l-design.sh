#!/bin/sh
# Design-only structural checks and exact existing documentation/consistency IDs.
# No live provider/engine, prepared environment resolution or frozen build.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD/src:$PWD"
export PYTHONDONTWRITEBYTECODE=1
if [ -z "${TMPDIR:-}" ] && [ -d /scratch ]; then export TMPDIR=/scratch; fi
exec python3 -B - <<'CHECK'
import importlib.metadata
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
import unittest
from tools import parallel_test, source_identity

# There is no existing test that directly reads docs/DESIGN.md at base 58c2f95c.
# These are the applicable existing docs/consistency checks, not runtime proof.
names = [
    'tests.manager.test_dependencies.TheHashesAreTheArtifactsOwn.test_no_live_statement_describes_a_removed_mechanism',
    'tests.manager.test_dependencies.TheHashesAreTheArtifactsOwn.test_the_build_still_enforces_the_hashes_it_pins',
    'tests.tools.test_environment.TheBootstrapRecipeReachesTheHelper.test_the_guide_shows_that_form_and_not_the_broken_one',
    'tests.tools.test_environment.TheBootstrapRecipeReachesTheHelper.test_the_guides_DIRECT_helper_example_resolves_from_where_it_stands',
    'tests.tools.test_parallel_runner.TheRealRegistryDescribesTheRealTree.test_every_v12_test_module_is_registered_exactly_once',
    'tests.tools.test_parallel_runner.TheGroupsAreAnExactPartitionOfTheRealTree.test_every_registered_module_has_exactly_one_known_group',
]
repo = Path.cwd().parents[1]
before = source_identity.identity(str(repo), ['v12'], parallel_test.consumed_inputs())
started = time.monotonic()
print('[01l-design] command=sh v12/python/verify-01l-design.sh', flush=True)
print('[01l-design] Python', sys.version.split()[0], 'jsonschema', importlib.metadata.version('jsonschema'), 'workers=1', flush=True)
print('[01l-design] groups=scans,tools-pure; exact IDs only; no runtime or live coverage', flush=True)
print('[01l-design] existing docs tests do not read DESIGN.md directly; separate structural checks follow', flush=True)
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
if ids != names:
    raise SystemExit('selected IDs did not collect exactly as named')
with tempfile.TemporaryDirectory(prefix='01l-design-', dir=os.environ.get('TMPDIR')) as directory:
    plan, report = Path(directory, 'plan.json'), Path(directory, 'report.json')
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result['label'] = '01l-design-existing-docs-consistency'
ledger = parallel_test.account(ids, [result])
checks = []
def check(name, operation):
    try:
        operation()
    except Exception as failure:
        checks.append(dict(name=name, ok=False, reason=str(failure)))
        print('[structural FAIL]', name, str(failure), file=sys.stderr)
    else:
        checks.append(dict(name=name, ok=True))
        print('[structural OK]', name, flush=True)

design = (repo / 'v12/docs/DESIGN.md').read_text()
def inventory():
    section = design.split('### CLI realignment — complete installed command inventory at 58c2f95c', 1)[1].split('## 16.', 1)[0]
    # The first column is historical. Only installed spellings in the third
    # column count, including unchanged commands explicitly listed there.
    current = '\n'.join(line.split('|')[3] for line in section.splitlines() if line.startswith('|'))
    documented = re.findall(r'`([^`]+)`', current)
    commands = []
    for entry in json.loads(Path('tests/fixtures/command-entry-points.json').read_text()):
        argv = entry['argv']
        if argv[:2] == ['manager', '--store']:
            words = ['manager', argv[7]]
        else:
            # Fixture options select forms of a leaf, not additional verbs.
            words = argv[:next((i for i, word in enumerate(argv) if word.startswith('--')), len(argv))]
        commands.append(' '.join(words))
    def documented_leaf(command):
        for example in documented:
            # Log leaves follow their required options in the usage example.
            example = re.sub(r' --(?:logs|attempt) [A-Z]', '', example)
            if example == command or example.startswith(command + ' '):
                return True
        return False
    missing = sorted(set(command for command in commands if not documented_leaf(command)))
    if missing:
        raise AssertionError('missing installed command leaves: ' + ', '.join(missing))
    if any('`' + word + '`' not in current for word in ('identity', '--version', '--help')):
        raise AssertionError('missing metadata command inventory')
    if '`--request-id O`' not in section or '`run thread answer --request`' not in section:
        raise AssertionError('missing retry identity spelling or phase-request exception')

def links():
    decision = repo / 'v12/docs/JOB-RUN-DECISIONS.md'
    if '[01L decisions](JOB-RUN-DECISIONS.md)' not in design or not decision.is_file():
        raise AssertionError('missing local decision record/link')
    for target in re.findall(r'\]\(DESIGN\.md#([^)]*)\)', decision.read_text()):
        headings = [re.sub(r'[^\w\- ]', '', line.lstrip('# ').lower()).replace(' ', '-')
                    for line in design.splitlines() if line.startswith('#')]
        if target not in headings:
            raise AssertionError('unresolved new decision anchor: ' + target)

def markdown():
    for path in (repo / 'v12/docs/DESIGN.md', repo / 'v12/docs/JOB-RUN-DECISIONS.md'):
        text = path.read_text()
        if sum(line.startswith('```') for line in text.splitlines()) % 2:
            raise AssertionError('unclosed code fence in ' + path.name)
        if re.search(r'^(<<<<<<<|=======|>>>>>>>)', text, re.M):
            raise AssertionError('merge marker in ' + path.name)

check('complete installed CLI inventory', inventory)
check('new local decision links and anchors', links)
check('Markdown fences and conflict markers', markdown)
ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable,
              python=sys.version, jsonschema=importlib.metadata.version('jsonschema'),
              groups=['scans', 'tools-pure'], workers=1,
              command='sh v12/python/verify-01l-design.sh', structural_checks=checks,
              source_before=before,
              source_after=source_identity.identity(str(repo), ['v12'], parallel_test.consumed_inputs()))
ledger['ok'] = ledger['ok'] and status == 0 and all(c['ok'] for c in checks) and ledger['source_after'] == before
if ledger['source_after'] != before:
    print('SOURCE DRIFT', file=sys.stderr)
for failure in result['failures'] + result['errors']:
    print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print('[01l-design] structural checks', len(checks), 'elapsed', round(ledger['seconds'], 3), 'seconds; overall', 'OK' if ledger['ok'] else 'FAILED')
if os.environ.get('BATON_01L_DESIGN_SUMMARY'):
    output = Path(os.environ['BATON_01L_DESIGN_SUMMARY'])
    output.write_text(json.dumps(ledger, indent=2) + '\n')
    output.with_suffix('.source.json').write_text(json.dumps(before, indent=2) + '\n')
    output.with_suffix('.source-after.json').write_text(json.dumps(ledger['source_after'], indent=2) + '\n')
raise SystemExit(0 if ledger['ok'] else 1)
CHECK
