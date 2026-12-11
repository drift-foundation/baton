#!/bin/sh
# Deterministic blocked-reader TUI refresh; no live instance, engine or provider.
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

names = [
    "tests.tools.test_job_tui.BackgroundRefresh.test_blocked_read_keeps_navigation_single_flight_and_identity_on_completion",
    "tests.tools.test_job_tui.BackgroundRefresh.test_model_preparation_is_background_and_atomic_even_on_failure",
    "tests.tools.test_job_tui.BackgroundRefresh.test_successful_read_rebuilds_a_reused_source_mapping",
    "tests.tools.test_job_tui.BackgroundRefresh.test_first_blocked_read_shows_loading_until_complete",
    "tests.tools.test_job_tui.BackgroundRefresh.test_loading_is_replaced_by_success_or_initial_failure",
    "tests.tools.test_job_tui.BackgroundRefresh.test_blocked_failure_keeps_last_good_view_and_current_selection",
    "tests.tools.test_job_tui.BackgroundRefresh.test_curses_loop_navigates_and_quits_before_reader_is_released",
    "tests.tools.test_job_tui.Freshness.test_case_07_stale_at_fifteen_seconds_on_both_screens_and_fresh_again",
    "tests.tools.test_job_tui.Freshness.test_case_08_a_failed_read_says_why_and_keeps_the_last_good_content",
    "tests.tools.test_job_tui.Freshness.test_case_09_no_status_file_at_start_says_not_read_yet_and_stays_up",
]
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
print("[tui-refresh] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
root = Path.cwd().parents[1]
before = source_identity.identity(str(root), ["v12"], parallel_test.consumed_inputs())
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="tui-refresh-check-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "tui-refresh-commit"
ledger = parallel_test.account(ids, [result])
ledger["seconds"] = time.monotonic() - started
ledger["interpreter"] = sys.executable
ledger["groups"] = ["tools-pure"]
ledger["workers"] = 1
ledger["command"] = "sh v12/python/verify-tui-refresh.sh"
ledger["source_before"] = before
ledger["source_after"] = source_identity.identity(str(root), ["v12"], parallel_test.consumed_inputs())
if ledger["source_before"] != ledger["source_after"]:
    ledger["ok"] = False
    print("SOURCE DRIFT", file=sys.stderr)
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[tui-refresh] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_TUI_REFRESH_SUMMARY"):
    Path(os.environ["BATON_TUI_REFRESH_SUMMARY"]).write_text(json.dumps(ledger, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
