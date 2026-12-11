#!/bin/sh
# Real owner CLI and stores with deterministic engine/provider fixtures.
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
from tools import parallel_test

names = ["tests.tools.test_owner_phase_start.PrelaunchDone"]
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
# The settlement-expiry regression (owner DONE after an accepted offer whose
# claim the Authority retired at the settlement deadline) must stay collected;
# a silent drop here would un-account the repaired 1dc case.
required = [names[0] + ".test_settlement_expiry_" + case for case in (
    "episodes_two_and_three_done_replay_and_archive",
    "missing_or_inconsistent_proof_refuses",
    "unreleased_wrong_allocation_or_runtime_refuses")]
missing = sorted(set(required) - set(ids))
if missing:
    print("[prelaunch-done] missing required settlement-expiry cases:",
          ", ".join(missing), file=sys.stderr)
    raise SystemExit(1)
print("[prelaunch-done] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="prelaunch-done-check-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "prelaunch-done-commit"
ledger = parallel_test.account(ids, [result])
ledger["seconds"] = time.monotonic() - started
ledger["interpreter"] = sys.executable
ledger["groups"] = ["tools-pure"]
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[prelaunch-done] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_PRELAUNCH_DONE_SUMMARY"):
    Path(os.environ["BATON_PRELAUNCH_DONE_SUMMARY"]).write_text(json.dumps(ledger, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
