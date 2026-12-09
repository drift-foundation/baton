#!/bin/sh
# Portable exact-ID gate. Docker prerequisite cases are recorded explicitly in
# the frozen base manifest; test-group manager-engine remains the required gate
# for those cases in an engine-enabled environment. Nothing is silently skipped.
set -eu
cd "$(dirname "$0")"
export PYTHONPATH="src:.${PYTHONPATH:+:$PYTHONPATH}"
exec python3 - <<'PY'
import json
import os
from pathlib import Path
import sys
import time
import unittest

manifest = json.loads(Path('tests/fixtures/clean-scans-engine.json').read_text())
expected = manifest['required']
assert expected and len(expected) == len(set(expected)), 'invalid exact-ID selection'
print(f"Base {manifest['base']}: {len(expected)} required IDs; "
      f"{len(manifest['environment'])} engine prerequisite IDs explicitly reported in tests/fixtures/clean-scans-engine.json", flush=True)

class Accounted(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.started = []
    def startTest(self, test):
        self.started.append(test.id())
        super().startTest(test)

suite = unittest.defaultTestLoader.loadTestsFromNames(expected)
started = time.monotonic()
result = unittest.TextTestRunner(verbosity=2, resultclass=Accounted).run(suite)
def ids(rows):
    return sorted({test.id().split(' (', 1)[0] for test, _ in rows})
failed, errors, skipped = ids(result.failures), ids(result.errors), ids(result.skipped)
executed = sorted(set(result.started))
unaccounted = sorted(set(expected) - set(executed))
uncollected = sorted(set(executed) - set(expected))
passed = sorted(set(executed) - set(failed + errors + skipped))
ok = (result.wasSuccessful() and not skipped and not unaccounted and not uncollected
      and len(executed) == len(result.started) and set(passed) == set(expected))
ledger = dict(base=manifest['base'], collected=expected, executed=executed, passed=passed,
              failed=failed, errors=errors, skipped=skipped, unaccounted=unaccounted,
              uncollected=uncollected, environment_prerequisites=manifest['environment'],
              elapsed_seconds=time.monotonic()-started, workers=1, interpreter=sys.executable, ok=ok)
if destination := os.environ.get('BATON_CLEAN_SCANS_ENGINE_SUMMARY'):
    Path(destination).write_text(json.dumps(ledger, indent=2)+'\n')
print(f"collected {len(expected)}, executed {len(executed)}, passed {len(passed)}, failures {len(failed)}, errors {len(errors)}, skipped {len(skipped)}, unaccounted {len(unaccounted)}", flush=True)
sys.exit(0 if ok else 1)
PY
