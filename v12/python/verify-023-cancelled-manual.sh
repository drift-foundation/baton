#!/bin/sh
# Cancelled MANUAL status: deterministic stores/provider/engine; no frozen build.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
if [ -z "${TMPDIR:-}" ] && [ -d /scratch ]; then export TMPDIR=/scratch; fi
if [ -z "${BATON_V12_STACK_TEST_ROOT:-}" ] && [ -d /scratch ]; then
    export BATON_V12_STACK_TEST_ROOT=/scratch
fi
exec python3 -B - <<'CHECK'
import json
import os
from pathlib import Path
import sys
import time
import unittest
import importlib.metadata
from tools import parallel_test as p
from tools import source_identity

# Focused module selection, avoiding unrelated slow tools-pure end-to-end classes.
modules = ("tests.tools.test_manual_takeover", "tests.tools.test_job_observation",
           "tests.tools.test_runtime_upgrade", "tests.job_manager.test_status",
           "tests.job_manager.test_status_snapshot", "tests.job_manager.test_job_cancellation")
suite = p.Suite(p.ROOT, p.PARALLEL_MODULES, p.SERIAL_MODULES, supervised=p.SUPERVISED_MODULES)
suite.check_registry()
suite.check_groups()
repo = str(Path.cwd().parents[1])
before = source_identity.identity(repo, ["v12"], p.consumed_inputs())
run = p.Run(suite, "4")
started = time.monotonic()
try:
    run.open_result_root()
    ids = p.collect(run, p.resolve_jobs("4", run.detected, len(modules)), modules=modules)
    # Only rollout's unresolved-attempt guards are relevant from this untouched
    # module. Adapter/image cutover and installed-runtime replacement are separate.
    upgrade_classes = ("EndedExecutionCanKeepItsWorkflowHold", "ProvenInertPhasesAreSettled",
                       "NothingIsReplacedUnderSomethingRunning")
    ids = [one for one in ids if not one.startswith("tests.tools.test_runtime_upgrade.")
           or one.split(".")[-2] in upgrade_classes]
    ids += [test.id() for test in p.iterate(unittest.defaultTestLoader.loadTestsFromName(
        "tests.tools.test_owner_phase_start.RefusalExits.test_status_offers_cancel_then_replace_for_a_failed_review"))]
    suite.check_collected_ids(ids)
    shards = p.partition(ids, suite.method_split)
    jobs = p.resolve_jobs("4", run.detected, len(shards))
    print("[023] job_manager/tools-pure focused modules; Python", sys.version, "workers", jobs, flush=True)
    results = [p.harvest(item) for item in run.drive(p.shard_work(run, shards, "023"), jobs, "023")]
    p.present(results, "023 cancelled manual", sys.stdout)
    ledger = p.account(ids, results)
    ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable,
                  workers=jobs, modules=modules, groups=["tools-pure", "job_manager"],
                  command="sh v12/python/verify-023-cancelled-manual.sh",
                  selection="touched modules plus focused status and rollout IDs, not whole groups",
                  environment={"python": sys.version, "jsonschema": importlib.metadata.version("jsonschema"), "TMPDIR": os.environ.get("TMPDIR"),
                               "provider": "simulated", "engine": "simulated"})
    after = source_identity.identity(repo, ["v12"], p.consumed_inputs())
    if before != after:
        print("SOURCE DRIFT", file=sys.stderr)
        ledger["ok"] = False
    ledger["group_accounting"] = {}
    for group in ("job_manager", "tools-pure"):
        selected = [one for one in ids if p.group_of(p.module_of(one)) == group]
        reports = [one for one in results if set(one.get("ids", one.get("executed", []))) & set(selected)]
        counted = p.account(selected, reports)
        ledger["group_accounting"][group] = counted
        print("[023]", group, "focused selection", flush=True)
        p.present_accounting(counted, sys.stdout)
    p.present_accounting(ledger, sys.stdout)
    if os.environ.get("BATON_023_SUMMARY"):
        destination = Path(os.environ["BATON_023_SUMMARY"])
        destination.write_text(json.dumps(ledger, indent=2) + "\n")
        destination.with_suffix(".source.json").write_text(json.dumps(before, indent=2) + "\n")
        destination.with_suffix(".source-after.json").write_text(json.dumps(after, indent=2) + "\n")
    if not ledger["ok"]:
        raise SystemExit(1)
finally:
    run.shutdown()

CHECK
