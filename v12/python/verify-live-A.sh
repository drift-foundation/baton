#!/bin/sh
# rc.11 batch D review (CORNER-LATER): the held-restore refusal stays within
# MESSAGE_LIMIT for a long path and selector. Fake provider; no live instance, engine or model.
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

names = ["tests.tools.test_provider_resume.ClaudeLongSelectorAndCauseHoldWithinTheRefusalBound.test_a_long_cause_is_shortened_and_the_exits_still_work",
         "tests.tools.test_provider_resume.ClaudeDeeplyNestedLeftoverHoldsWithABoundedCause.test_a_long_cause_is_shortened_and_the_exits_still_work",
         "tests.tools.test_provider_resume.ClaudeUnreadableLeftoverIsRestoredOnceRemovable.test_a_held_restore_holds_with_working_exits_and_opens_no_successor",
         "tests.tools.test_provider_resume.ClaudeUnreadableLeftoverIsRestoredOnceRemovable.test_a_held_restore_is_retried_until_it_completes_and_then_opens_one_successor",
         "tests.tools.test_provider_resume.ClaudeUnreadableLeftoverIsRestoredOnceRemovable.test_a_retried_capture_archives_the_workers_git_once"]
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
print("[live-A] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="live-A-check-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "live-A-held-restore-bound"
ledger = parallel_test.account(ids, [result])
ledger["seconds"] = time.monotonic() - started
ledger["interpreter"] = sys.executable
ledger["groups"] = ["tools-pure"]
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[live-A] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_LIVE_A_SUMMARY"):
    Path(os.environ["BATON_LIVE_A_SUMMARY"]).write_text(json.dumps(ledger, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
