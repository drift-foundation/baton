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

names = ['tests.tools.test_correction_status.CorrectionSnapshots.test_recorded_refusal_or_exhaustion_at_the_cut_still_fails', 'tests.tools.test_correction_status.CorrectionSnapshots.test_changes_requested_ending_before_successor', 'tests.tools.test_correction_status.CorrectionSnapshots.test_finding_request_ending_before_successor', 'tests.tools.test_correction_status.CorrectionSnapshots.test_provider_retry_ending_before_successor', 'tests.tools.test_correction_status.CorrectionSnapshots.test_owner_start_phase_ending_before_successor', 'tests.tools.test_correction_status.CorrectionSnapshots.test_successor_and_later_failure_supersede_old_correction', 'tests.tools.test_correction_status.CorrectionSnapshots.test_another_phase_failure_is_not_hidden', 'tests.tools.test_correction_status.CorrectionSnapshots.test_partial_endings_are_unknown', 'tests.tools.test_correction_status.CorrectionSnapshots.test_an_ended_phase_that_never_ran_an_episode_still_fails', 'tests.tools.test_correction_status.RecordedStoreCut.test_persisted_ending_projects_correction_without_changing_scheduler_fence', 'tests.tools.test_correction_status.BlinkTransition.test_correction_gap_and_successor_never_paint_failure', 'tests.tools.test_job_observation.SharedObservation.test_shared_outcomes_gates_and_typed_failure', 'tests.tools.test_job_observation.ASettledRemovalReadsWhatTheProductRecorded.test_a_retained_fault_shows_the_fault_and_the_settlement_reason_and_keeps_FAILED', 'tests.tools.test_job_observation.ASettledRemovalReadsWhatTheProductRecorded.test_R1_a_retained_fault_keeps_FAILED_for_BOTH_cancellation_target_histories', 'tests.tools.test_row_blink.TrueTransitions.test_the_first_sighting_is_a_cold_baseline_and_arms_nothing', 'tests.tools.test_row_blink.TrueTransitions.test_a_true_transition_blinks_the_whole_visible_row_and_rearms', 'tests.tools.test_row_blink.TrueTransitions.test_the_cue_expires_by_elapsed_time_without_input_or_another_read', 'tests.tools.test_row_blink.NothingElseTriggers.test_unchanged_statuses_repaints_keys_and_timers_never_arm_or_extend', 'tests.tools.test_row_blink.NothingElseTriggers.test_filter_changes_never_trigger_and_only_visible_rows_carry_the_cue', 'tests.tools.test_row_blink.NothingElseTriggers.test_the_detail_screen_shows_no_index_cue', 'tests.tools.test_row_blink.Reconnect.test_a_reconnect_establishes_a_cold_baseline_and_later_changes_still_arm', 'tests.tools.test_row_blink.Reconnect.test_a_reconnect_within_the_deadline_carries_no_stale_cue', 'tests.tools.test_row_blink.Composition.test_selection_and_cue_compose_instead_of_replacing_each_other', 'tests.tools.test_row_blink.Composition.test_a_selected_changed_row_blinks_and_stays_selected_end_to_end']
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
print("[04Q-correction-status] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="04Q-correction-status-check-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "04Q-correction-status-commit"
ledger = parallel_test.account(ids, [result])
ledger["seconds"] = time.monotonic() - started
ledger["interpreter"] = sys.executable
ledger["groups"] = ["tools-pure"]
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[04Q-correction-status] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_04Q_SUMMARY"):
    Path(os.environ["BATON_04Q_SUMMARY"]).write_text(json.dumps(ledger, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
