#!/bin/sh
# Deterministic admission and launch; no live engine or provider.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
if [ -z "${TMPDIR:-}" ] && [ -d /scratch ]; then export TMPDIR=/scratch; fi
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

names = ["tests.manager.test_exchange.PreManifestFaultDetail",
         "tests.manager.test_exchange.TheWorkerIsTheOtherEnd",
         "tests.manager.test_exchange.TheReaderHoldsTheAddedMemberToTheWholeEnding",
         "tests.manager.test_exchange.TheObservationIsTheDurableFilesAndNothingElse",
         "tests.manager.test_exchange.TheOptionalActivityDocument",
         "tests.manager.test_intake.ARemovalKeepsTheTerminalItCouldStillRead",
         "tests.manager.test_worker_packaging.TheRecipeLayersAreEnoughToImportThePrograms.test_every_worker_recipe_imports_the_fault_diagnostic_without_checkout",
         "tests.tools.test_native_handoffs.PreManifestFaultSettlement",
         "tests.tools.test_attempt_diagnostics.TheReportIsAPureProjection",
         "tests.tools.test_attempt_diagnostics.PreManifestFaultReadModel",
         "tests.tools.test_job_tui",
         "tests.tools.test_job_observation"]
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
print("[pre-manifest-fault] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="pre-manifest-fault-check-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "pre-manifest-fault-commit"
ledger = parallel_test.account(ids, [result])
ledger["seconds"] = time.monotonic() - started
ledger["interpreter"] = sys.executable
after = source_identity.identity(repo, ["v12"], parallel_test.consumed_inputs())
if before != after:
    print("SOURCE DRIFT", file=sys.stderr)
    ledger["ok"] = False
ledger["groups"] = ["manager-pure", "tools-pure"]
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[pre-manifest-fault] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_PRE_MANIFEST_FAULT_SUMMARY"):
    destination = Path(os.environ["BATON_PRE_MANIFEST_FAULT_SUMMARY"])
    destination.write_text(json.dumps(ledger, indent=2) + "\n")
    destination.with_suffix(".source.json").write_text(json.dumps(before, indent=2) + "\n")
    destination.with_suffix(".source-after.json").write_text(json.dumps(after, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
