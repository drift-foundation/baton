#!/bin/sh
# Deterministic TUI snapshots; no live instance, engine or provider.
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

names = ["tests.tools.test_job_tui.ConciseIndexStatus",
         "tests.tools.test_job_tui.TheList",
         "tests.tools.test_job_tui.WhatItIsBuiltOn",
         "tests.tools.test_job_tui.WorkSearch",
         "tests.tools.test_job_tui.WorkIdentity",
         "tests.tools.test_job_tui.ProjectFilters",
         "tests.tools.test_job_observation.AFrozenReviewWithoutAReportIsBlocked",
         "tests.tools.test_job_observation.AllPhasesCompleteShowsOnlyItsOwnVerdict",
         "tests.tools.test_job_main_thread.MainConversation.test_case_5_status_json_and_tui_share_question_and_phase"]
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
print("[concise-index-status] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="concise-index-status-check-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "concise-index-status-commit"
ledger = parallel_test.account(ids, [result])
ledger["seconds"] = time.monotonic() - started
ledger["interpreter"] = sys.executable
ledger["groups"] = ["tools-pure"]
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[concise-index-status] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_CONCISE_INDEX_SUMMARY"):
    Path(os.environ["BATON_CONCISE_INDEX_SUMMARY"]).write_text(json.dumps(ledger, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
