#!/bin/sh
# Deterministic TUI snapshots; no live instance, engine or provider.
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
from tools import parallel_test

names = ["tests.tools.test_job_tui",
         "tests.tools.test_design_approval.DesignApproval.test_approval_restart_before_dispatch",
         "tests.tools.test_job_main_thread.MainConversation",
         "tests.job_manager.test_status",
         "tests.job_manager.test_retained_recovery_admission.ADecisionIsRefusedBeforeItRecordsAnything.test_a_denial_and_a_hold_launch_nothing",
         "tests.job_manager.test_publication_recovery_admission.TheApprovalReachesAClosedAdmissionBoundary.test_a_hold_and_a_denial_are_recorded_and_launch_nothing"]
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
print("[decision-status] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="decision-status-check-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "decision-status-commit"
ledger = parallel_test.account(ids, [result])
ledger["seconds"] = time.monotonic() - started
ledger["interpreter"] = sys.executable
ledger["groups"] = ["tools-pure", "job_manager"]
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[decision-status] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_DECISION_STATUS_SUMMARY"):
    Path(os.environ["BATON_DECISION_STATUS_SUMMARY"]).write_text(json.dumps(ledger, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
