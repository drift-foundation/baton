#!/bin/sh
# Real verifier custody and Job detail; deterministic engine boundary, no live services.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
# Worker tmpfs may be too small for Git fixtures. Allocate owned disk scratch.
scratch_parent=${TMPDIR:-${BATON_DIAGNOSTICS_SCRATCH:-/scratch}}
if [ ! -d "$scratch_parent" ]; then scratch_parent=${TMPDIR:-/var/tmp}; fi
scratch_root=$(mktemp -d "$scratch_parent/diagnostics-smoke.XXXXXX")
trap 'rm -rf -- "$scratch_root"' EXIT HUP INT TERM
export TMPDIR="$scratch_root" BATON_V12_DISK_ROOT="$scratch_root" BATON_V12_STACK_TEST_ROOT="$scratch_root"
python3 -B - <<'CHECK'
import importlib.metadata
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from tools import parallel_test

names = ["tests.tools.test_private_verifier_host.HostComposition." + name for name in (
    "test_diagnostics_failed_test_retained_after_cleanup",
    "test_diagnostics_setup_refusal_is_not_a_failing_test",
    "test_diagnostics_timeout_comes_from_engine_record_not_output",
    "test_diagnostics_missing_changed_truncated_and_private_evidence",
    "test_diagnostics_request_and_result_binding_and_history")]
names += ["tests.tools.test_job_viewer.RecordedPhaseFailureReason"]
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
print("[diagnostics] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="diagnostics-check-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "diagnostics-nomination"
ledger = parallel_test.account(ids, [result])
ledger["seconds"] = time.monotonic() - started
ledger["interpreter"] = sys.executable
ledger["groups"] = ["tools-pure"]
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[diagnostics] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_DIAGNOSTICS_SUMMARY"):
    Path(os.environ["BATON_DIAGNOSTICS_SUMMARY"]).write_text(json.dumps(ledger, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
