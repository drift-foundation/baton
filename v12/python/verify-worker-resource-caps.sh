#!/bin/sh
# Deterministic admission and launch; no live engine or provider.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
exec python3 -B - <<'CHECK'
import importlib.metadata
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from tools import parallel_test, source_identity

repo = str(Path.cwd().parents[1])
before = source_identity.identity(repo, ["v12"], parallel_test.consumed_inputs())

names = ["tests.tools.test_worker_resource_caps",
         "tests.job_manager.test_templates",
         "tests.job_manager.test_execution_limits",
         "tests.manager.test_oci",
         "tests.manager.test_execution_limits",
         "tests.tools.test_execution_limits.AdmittedDefaultsReachTheProvider",
         "tests.tools.test_execution_limits.TheContainerEntryReadsTheThirdVersion",
         "tests.tools.test_pool.ComposingAWorkerForThisInstance",
         "tests.tools.test_pool.ExplicitProviderPolicy",
         "tests.tools.test_pool.ComposingTheDeterministicPublicationWorker"]
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
print("[worker-resource-caps] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="worker-resource-caps-check-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "worker-resource-caps-commit"
ledger = parallel_test.account(ids, [result])
ledger["seconds"] = time.monotonic() - started
ledger["interpreter"] = sys.executable
after = source_identity.identity(repo, ["v12"], parallel_test.consumed_inputs())
if before != after:
    print("SOURCE DRIFT", file=sys.stderr)
    ledger["ok"] = False
ledger["groups"] = ["job_manager", "manager-pure", "tools-pure"]
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[worker-resource-caps] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_RESOURCE_CAPS_SUMMARY"):
    destination = Path(os.environ["BATON_RESOURCE_CAPS_SUMMARY"])
    destination.write_text(json.dumps(ledger, indent=2) + "\n")
    destination.with_suffix(".source.json").write_text(json.dumps(before, indent=2) + "\n")
    destination.with_suffix(".source-after.json").write_text(json.dumps(after, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
