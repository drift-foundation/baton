#!/bin/sh
# Host-only gate: run against a fresh separately built distro; never in workers.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD:$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
if [ -z "${TMPDIR:-}" ] && [ -d /scratch ]; then export TMPDIR=/scratch; fi
: "${BATON_V12_STACK_DISTRO:?select a fresh host build with BATON_V12_STACK_DISTRO}"
export BATON_V12_STACK_PACKAGING_REQUIRED=1
PYTHON=$(python3 -m tools.environment interpreter)
exec "$PYTHON" -B - <<'CHECK'
import importlib.metadata
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from tools import parallel_test, source_identity

# Exact ids: no whole logical group or slow end-to-end class selection.
ids = ['tests.tools.test_packaged_conversion.FrozenConversion.test_frozen_convert_refuses_at_the_format_check_and_changes_nothing', 'tests.tools.test_packaged_conversion.FrozenConversion.test_frozen_missing_identity_refuses_before_copying']
repo = str(Path.cwd().parents[1])
before = source_identity.identity(repo, ["v12"], parallel_test.consumed_inputs())
print("[convert-frozen] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="convert-frozen-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "convert-frozen"
ledger = parallel_test.account(ids, [result])
ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable, worker_count=1,
              groups=["tools-packaged"], command="sh v12/python/verify-convert-frozen.sh",
              environment={"python": sys.version, "jsonschema": importlib.metadata.version("jsonschema"),
                           "TMPDIR": os.environ.get("TMPDIR"), "provider": "none", "engine": "none"})
after = source_identity.identity(repo, ["v12"], parallel_test.consumed_inputs())
if before != after:
    print("SOURCE DRIFT", file=sys.stderr)
    ledger["ok"] = False
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[convert-frozen] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_CONVERT_FROZEN_SUMMARY"):
    destination = Path(os.environ["BATON_CONVERT_FROZEN_SUMMARY"])
    destination.write_text(json.dumps(ledger, indent=2) + "\n")
    destination.with_suffix(".source.json").write_text(json.dumps(before, indent=2) + "\n")
    destination.with_suffix(".source-after.json").write_text(json.dumps(after, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
