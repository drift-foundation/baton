#!/bin/sh
# Deterministic compact TUI header; no live instance, engine or provider.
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
    'tests.tools.test_job_tui.CompactWorkerHeader.test_one_worker_line_for_one_four_and_thirteen_workers',
    'tests.tools.test_job_tui.CompactWorkerHeader.test_busy_requires_current_runtime_bound_counts_workers_and_closure_overlaps',
    'tests.tools.test_job_tui.CompactWorkerHeader.test_recovery_missing_and_uncertain_observations_are_unavailable',
    'tests.tools.test_job_tui.CompactWorkerHeader.test_safety_answers_are_preserved_and_not_inferred_from_idle_counts',
    'tests.tools.test_job_tui.CompactWorkerHeader.test_narrow_terminal_truncates_without_consuming_job_rows',
    'tests.tools.test_job_tui.CompactWorkerHeader.test_project_filter_keeps_combined_workers_and_decision_count',
    'tests.tools.test_job_tui.CompactWorkerHeader.test_cli_worker_and_request_details_are_preserved',
    'tests.tools.test_job_tui.CompactWorkerHeader.test_absent_and_unavailable_admission_do_not_invent_counts',
    'tests.tools.test_job_tui.BackgroundRefresh.test_blocked_read_keeps_navigation_single_flight_and_identity_on_completion',
    'tests.tools.test_job_tui.BackgroundRefresh.test_model_preparation_is_background_and_atomic_even_on_failure',
    'tests.tools.test_job_tui.BackgroundRefresh.test_successful_read_rebuilds_a_reused_source_mapping',
    'tests.tools.test_job_tui.BackgroundRefresh.test_first_blocked_read_shows_loading_until_complete',
    'tests.tools.test_job_tui.BackgroundRefresh.test_loading_is_replaced_by_success_or_initial_failure',
    'tests.tools.test_job_tui.BackgroundRefresh.test_blocked_failure_keeps_last_good_view_and_current_selection',
    'tests.tools.test_job_tui.BackgroundRefresh.test_curses_loop_navigates_and_quits_before_reader_is_released',
    'tests.tools.test_job_tui.Freshness.test_case_07_stale_at_fifteen_seconds_on_both_screens_and_fresh_again',
    'tests.tools.test_job_tui.Freshness.test_case_08_a_failed_read_says_why_and_keeps_the_last_good_content',
    'tests.tools.test_job_tui.Freshness.test_case_09_no_status_file_at_start_says_not_read_yet_and_stays_up',
    'tests.tools.test_job_tui.DecisionStatus.test_00z_after_reviewer_answer_requires_next_owner_start',
    'tests.tools.test_job_tui.DecisionStatus.test_reviewer_addressed_request_is_not_an_external_decision',
    'tests.tools.test_job_tui.DecisionStatus.test_escalation_names_exact_checkpoint_and_recorded_answer_is_not_decision',
    'tests.tools.test_job_tui.DecisionStatus.test_00w_running_keeps_progress_while_manual_review_waits',
    'tests.tools.test_job_tui.DecisionStatus.test_pending_action_inventory_and_terminal_precedence',
    'tests.tools.test_job_tui.DecisionStatus.test_ordinary_holds_do_not_invent_external_decisions',
    'tests.tools.test_job_tui.DecisionStatus.test_stopped_settlement_is_current_and_clears_after_receipt',
    'tests.tools.test_job_tui.DecisionStatus.test_target_block_never_masks_a_recorded_start_failure',
    'tests.tools.test_job_tui.DecisionStatus.test_indicator_and_status_columns_align_for_automatic_and_manual',
    'tests.tools.test_job_observation.SharedObservation.test_shared_model_has_no_io_dependencies',
    'tests.tools.test_job_observation.SharedObservation.test_shared_outcomes_gates_and_typed_failure',
    'tests.tools.test_job_tui.ProjectFilters.test_header_cycles_catalog_names_with_exact_uuid_membership',
    'tests.tools.test_job_tui.UppercaseJobStatus.test_both_screens_preserve_facts_and_format_compound_headlines',
    'tests.tools.test_wait_states.WaitStates.test_capacity_wait_in_status_publisher_and_tui_then_release',
    'tests.tools.test_wait_states.WaitStates.test_live_deferral_in_all_surfaces_and_settled_history_not_on_index',
    'tests.tools.test_wait_states.WaitStates.test_answered_manual_request_names_owner_start_and_command',
]
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
print("[tui-header] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
root = Path.cwd().parents[1]
before = source_identity.identity(str(root), ["v12"], parallel_test.consumed_inputs())
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="tui-header-check-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "tui-header-commit"
ledger = parallel_test.account(ids, [result])
ledger["seconds"] = time.monotonic() - started
ledger["interpreter"] = sys.executable
ledger["groups"] = ["tools-pure"]
ledger["workers"] = 1
ledger["command"] = "sh v12/python/verify-tui-header.sh"
ledger["source_before"] = before
ledger["source_after"] = source_identity.identity(str(root), ["v12"], parallel_test.consumed_inputs())
if ledger["source_before"] != ledger["source_after"]:
    ledger["ok"] = False
    print("SOURCE DRIFT", file=sys.stderr)
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[tui-header] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_TUI_HEADER_SUMMARY"):
    Path(os.environ["BATON_TUI_HEADER_SUMMARY"]).write_text(json.dumps(ledger, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
