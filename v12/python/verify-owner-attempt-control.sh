#!/bin/sh
# 00K owner attempt control: design roles settle through their actual
# allocation and worker on the supported owner settlement path.
# Real owner CLI, installed selectors, Authority, stores, Git checkpoints and
# dispatch; engine and provider responses are deterministic simulations at
# their normal boundaries. No daemon, network, live provider or field instance.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
if [ -w /scratch ]; then
    export TMPDIR="${TMPDIR:-/scratch}"
    export BATON_V12_DISK_ROOT="${BATON_V12_DISK_ROOT:-${TMPDIR:-/scratch}}"
fi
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

# All supported settlement phases through the owner entry points: design and
# design-review from the 00K regression class, implementation and review from
# the accepted standalone-settlement cases (the latter also proves a second
# eligible Job claiming the settled worker's review capacity). The owner
# interruption class adds the 2026-12-07 ruling's retry shapes: stale running
# records reconciled through the exact container (exited, removed, ambiguous),
# implementation retry on a dirty private line, design-review retry after
# launch, ordinary review retry, and the settled design-phase retry.
names = ["tests.tools.test_owner_attempt_control.DesignSettlement",
         "tests.tools.test_owner_attempt_control.OwnerInterruption",
         "tests.tools.test_owner_phase_start.OwnerPhaseStart"
         ".test_standalone_implementation_settlement",
         "tests.tools.test_owner_phase_start.OwnerPhaseStart"
         ".test_settlement_admits_second_job_on_same_reviewer",
         "tests.tools.test_owner_phase_start.OwnerPhaseStart"
         ".test_implementation_retry_on_a_dirty_private_line",
         "tests.tools.test_owner_phase_start.OwnerPhaseStart"
         ".test_missing_report_ended_review_can_start_again"]
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
# The 00K field-shape and owner-interruption cases must stay collected; a
# silent drop here would un-account the settlement and retry regressions.
required = ["tests.tools.test_owner_attempt_control.DesignSettlement." + case for case in (
    "test_00k_design_settlement_frees_design_claude_for_the_next_job",
    "test_live_exited_and_removed_design_runtimes",
    "test_removed_design_runtime_proceeds_to_settlement",
    "test_design_review_settlement_never_touches_the_producer")] + [
    "tests.tools.test_owner_attempt_control.OwnerInterruption." + case for case in (
    "test_stale_running_record_holds_on_ambiguity_and_settles_the_exact_container",
    "test_stale_running_record_of_a_removed_container_settles",
    "test_settled_design_start_preserves_history_and_opens_one_replacement",
    "test_design_review_retry_after_launch_completes_with_a_fresh_reviewer")] + names[2:]
missing = sorted(set(required) - set(ids))
if missing:
    print("[owner-attempt-control] missing required cases:",
          ", ".join(missing), file=sys.stderr)
    raise SystemExit(1)
print("[owner-attempt-control] Python", sys.version.split()[0],
      "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="owner-attempt-control-",
                                 dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "owner-attempt-control"
ledger = parallel_test.account(ids, [result])
ledger["seconds"] = time.monotonic() - started
ledger["interpreter"] = sys.executable
ledger["groups"] = ["tools-pure"]
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[owner-attempt-control] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_OWNER_ATTEMPT_CONTROL_SUMMARY"):
    Path(os.environ["BATON_OWNER_ATTEMPT_CONTROL_SUMMARY"]).write_text(
        json.dumps(ledger, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
