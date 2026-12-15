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

names = [
    "tests.tools.test_run_progress.RecordedRounds.test_first_attempt_and_two_reviews_then_acceptance",
    "tests.tools.test_run_progress.RecordedRounds.test_recorded_correction_does_not_count_its_verdict_twice",
    "tests.tools.test_run_progress.RecordedRounds.test_missing_control_or_refused_history_is_unknown",
    "tests.tools.test_run_progress.RecordedRounds.test_finding_request_counts_once_across_continuation",
    "tests.tools.test_run_progress.AStoreThatCannotAnswer.test_an_operational_error_is_unknown_for_that_job_only",
    "tests.tools.test_run_progress.AStoreThatCannotAnswer.test_corrections_that_cannot_be_read_are_unknown_never_zero",
    "tests.tools.test_run_progress.AStoreThatCannotAnswer.test_corrections_are_gathered_once_per_status_build",
    "tests.tools.test_run_progress.CounterViews.test_first_and_retried_phase_share_all_summary_surfaces",
    "tests.tools.test_run_progress.CounterViews.test_missing_facts_never_become_zero_or_a_guessed_attempt",
    "tests.tools.test_run_progress.CounterViews.test_replacement_has_own_counts_and_detail_retains_earlier_run",
    "tests.tools.test_run_progress.CounterViews.test_narrow_terminal_keeps_long_state_and_counter",
    "tests.tools.test_run_progress.CounterViews.test_the_counts_are_a_column_before_the_status_which_stays_last",
    "tests.tools.test_job_tui.LayoutNomination.test_wide_rows_spell_project_and_team_in_full_before_the_status",
    "tests.tools.test_job_tui.IntegratedIndexRows.test_integrated_rows_and_full_detail_across_filters",
    "tests.tools.test_job_observation.A1Contract.test_33_partial_and_damaged_fields_degrade",
    "tests.tools.test_job_runs_workflow.TheWorkedJobRunFlow.test_the_00H_flow_on_the_installed_nouns",
    "tests.tools.test_run_progress.CounterViews.test_queued_phase_and_review_response_select_recorded_phase",
    "tests.tools.test_job_tui.Keys.test_case_11_narrow_wide_long_and_resized_terminals_keep_the_selection",
    "tests.tools.test_job_tui.LayoutNomination.test_mixed_rows_share_attribution_columns_across_widths",
    "tests.tools.test_job_tui.DecisionStatus.test_indicator_and_status_columns_align_for_automatic_and_manual",
    "tests.job_manager.test_status_snapshot.Snapshot.test_derivation_cannot_execute_sql_and_snapshot_is_operation_local",
    "tests.job_manager.test_status.Shape.test_reading_a_status_writes_nothing",
    "tests.job_manager.test_status.Shape.test_a_projection_with_no_control_store_says_nobody_looked",
    "tests.tools.test_job_tui.JobRunWording.test_each_job_is_listed_once_and_runs_only_in_detail",
    "tests.tools.test_job_tui.JobRunWording.test_selection_and_search_follow_the_job_across_run_replacement",
]
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
print("[04N] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="04N-check-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "04N-commit"
ledger = parallel_test.account(ids, [result])
ledger["seconds"] = time.monotonic() - started
ledger["interpreter"] = sys.executable
ledger["groups"] = ["tools-pure", "job_manager"]
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[04N] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_04N_SUMMARY"):
    Path(os.environ["BATON_04N_SUMMARY"]).write_text(json.dumps(ledger, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
