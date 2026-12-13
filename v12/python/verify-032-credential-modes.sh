#!/bin/sh
# Local deterministic credential custody and lifecycle checks; no frozen build.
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
from tools import parallel_test as p
from tools import source_identity

# Focused module selection, avoiding unrelated slow tools-pure end-to-end classes.
modules = ("tests.tools.test_user_credentials", "tests.tools.test_bootstrap",
           "tests.tools.test_pool", "tests.tools.test_stack")
suite = p.Suite(p.ROOT, p.PARALLEL_MODULES, p.SERIAL_MODULES, supervised=p.SUPERVISED_MODULES)
suite.check_registry()
suite.check_groups()
repo = str(Path.cwd().parents[1])
before = source_identity.identity(repo, ["v12"], p.consumed_inputs())
run = p.Run(suite, "16")
started = time.monotonic()
try:
    run.open_result_root()
    ids = p.collect(run, p.resolve_jobs("16", run.detected, len(modules)), modules=modules)
    suite.check_collected_ids(ids)
    shards = p.partition(ids, suite.method_split)
    jobs = p.resolve_jobs("16", run.detected, len(shards))
    print("[032] tools-pure focused modules; Python", sys.version, "workers", jobs, flush=True)
    results = [p.harvest(item) for item in run.drive(p.shard_work(run, shards, "032"), jobs, "032")]
    p.present(results, "032 credential modes", sys.stdout)
    ledger = p.account(ids, results)
    ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable,
                  workers=jobs, modules=modules, groups=["tools-pure"],
                  command="sh v12/python/verify-032-credential-modes.sh",
                  selection="focused modules, not whole groups",
                  environment={"python": sys.version, "TMPDIR": os.environ.get("TMPDIR"),
                               "provider": "simulated", "engine": "simulated"})
    after = source_identity.identity(repo, ["v12"], p.consumed_inputs())
    if before != after:
        print("SOURCE DRIFT", file=sys.stderr)
        ledger["ok"] = False
    p.present_accounting(ledger, sys.stdout)
    if os.environ.get("BATON_032_SUMMARY"):
        destination = Path(os.environ["BATON_032_SUMMARY"])
        destination.write_text(json.dumps(ledger, indent=2) + "\n")
        destination.with_suffix(".source.json").write_text(json.dumps(before, indent=2) + "\n")
        destination.with_suffix(".source-after.json").write_text(json.dumps(after, indent=2) + "\n")
    if not ledger["ok"]:
        raise SystemExit(1)
finally:
    run.shutdown()
CHECK
