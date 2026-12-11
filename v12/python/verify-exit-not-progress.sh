#!/bin/sh
# W306793 (00E, owner ruling 2026-12-09) exit is not progress: an observed
# agent exit (status zero, nonzero or a signal) immediately stops that attempt
# counting as running on every status surface; a stale answering/running phase
# cannot override it, PROGRESS needs a confirmed running current attempt, exit
# zero alone never marks DONE, and the Job 5f42cf2e shape reads BLOCKED with
# the recorded conclude refusal in detail, on the index and in detail alike.
# Pure shared read models over published status documents plus the rendered
# CLI, viewer and TUI surfaces. No daemon, engine, network or live provider.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
if [ -w /scratch ]; then
    export TMPDIR="${TMPDIR:-/scratch}"
    export BATON_V12_DISK_ROOT="${BATON_V12_DISK_ROOT:-${TMPDIR:-/scratch}}"
fi
exec python3 -B - <<'CHECK'
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from tools import parallel_test

# The 00E regression class and the neighbouring shared-surface classes whose
# priorities the ruling must not disturb: the W386395 frozen-review hold and
# the headline/position sweep over the ordinary stage states.
names = ["tests.tools.test_job_observation.AnObservedAgentExitIsNotProgress",
         "tests.tools.test_job_observation.AFrozenReviewWithoutAReportIsBlocked",
         "tests.tools.test_job_observation.SharedObservation"
         ".test_shared_outcomes_gates_and_typed_failure"]
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
# The ruling's own shapes must stay collected; a silent drop here would
# un-account the exit-not-progress regression.
required = ["tests.tools.test_job_observation.AnObservedAgentExitIsNotProgress." + case for case in (
    "test_the_5f42cf2e_shape_reads_BLOCKED_with_the_recorded_refusal_on_every_surface",
    "test_an_exit_observed_before_runtime_destruction_already_ends_running",
    "test_without_a_recorded_hold_the_exit_still_ends_running_and_invents_nothing",
    "test_every_stale_progress_state_is_overridden_and_exit_zero_never_reads_DONE",
    "test_a_confirmed_running_attempt_still_reads_IN_PROGRESS",
    "test_an_unconfirmed_runtime_is_not_progress_on_index_and_detail",
    "test_an_unconfirmed_runtime_beside_another_confirmed_running_agent_is_their_progress_not_its",
    "test_overlapping_unconfirmed_attempts_without_a_confirmed_running_agent_are_no_progress",
    "test_a_later_unconfirmed_attempt_is_not_progress_either",
    "test_a_later_attempt_confirmed_running_is_progress_despite_the_first_exit",
    "test_an_overlapping_confirmed_running_agent_leads_while_the_exited_row_stays",
    "test_failures_owner_decisions_and_cancellations_keep_their_priority",
    "test_foreign_retained_or_damaged_refusal_rows_never_speak")]
missing = sorted(set(required) - set(ids))
if missing:
    print("[exit-not-progress] missing required cases:",
          ", ".join(missing), file=sys.stderr)
    raise SystemExit(1)
print("[exit-not-progress] Python", sys.version.split()[0], flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="exit-not-progress-",
                                 dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "exit-not-progress"
ledger = parallel_test.account(ids, [result])
ledger["seconds"] = time.monotonic() - started
ledger["interpreter"] = sys.executable
ledger["groups"] = ["tools-pure"]
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[exit-not-progress] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_EXIT_NOT_PROGRESS_SUMMARY"):
    Path(os.environ["BATON_EXIT_NOT_PROGRESS_SUMMARY"]).write_text(
        json.dumps(ledger, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
