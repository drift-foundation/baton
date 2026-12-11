#!/bin/sh
# Deterministic selected Job thread inbox; no live instance, engine or provider.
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
    'tests.tools.test_job_tui.BackgroundRefresh.test_blocked_read_keeps_navigation_single_flight_and_identity_on_completion',
    'tests.tools.test_job_tui.BackgroundRefresh.test_model_preparation_is_background_and_atomic_even_on_failure',
    'tests.tools.test_job_tui.BackgroundRefresh.test_successful_read_rebuilds_a_reused_source_mapping',
    'tests.tools.test_job_tui.BackgroundRefresh.test_first_blocked_read_shows_loading_until_complete',
    'tests.tools.test_job_tui.BackgroundRefresh.test_loading_is_replaced_by_success_or_initial_failure',
    'tests.tools.test_job_tui.BackgroundRefresh.test_blocked_failure_keeps_last_good_view_and_current_selection',
    'tests.tools.test_job_tui.BackgroundRefresh.test_curses_loop_navigates_and_quits_before_reader_is_released',
    'tests.tools.test_job_tui.TheDetail.test_case_06_the_selected_phase_is_kept_and_a_vanished_one_is_one_line',
    'tests.tools.test_job_tui.TheDetailOfALongPhase.test_case_06_the_last_fact_of_a_tall_phase_is_reachable_and_the_phase_stays_selected',
    'tests.tools.test_job_tui.TheDetailOfALongPhase.test_case_10_page_home_and_end_within_and_between_tall_phases',
    'tests.tools.test_job_tui.Freshness.test_case_07_stale_at_fifteen_seconds_on_both_screens_and_fresh_again',
    'tests.tools.test_job_tui.Freshness.test_case_08_a_failed_read_says_why_and_keeps_the_last_good_content',
    'tests.tools.test_job_tui.Freshness.test_case_09_no_status_file_at_start_says_not_read_yet_and_stays_up',
    'tests.tools.test_job_tui.Keys.test_case_10_every_key_at_the_top_middle_and_bottom_and_unknown_keys',
    'tests.tools.test_job_tui.Keys.test_case_11_narrow_wide_long_and_resized_terminals_keep_the_selection',
    'tests.tools.test_job_tui.TheRealProgram.test_case_12_q_ctrl_c_and_sigterm_restore_the_terminal_and_leave_nothing',
    'tests.tools.test_job_tui.TheRealProgram.test_case_11_the_real_program_accepts_exactly_60_by_8_and_refuses_one_less',
    'tests.tools.test_job_tui.TheRealProgram.test_case_14_without_a_terminal_it_refuses_with_exit_2_and_draws_nothing',
    'tests.tools.test_job_tui.ItOnlyReads.test_case_13_a_whole_session_opens_only_the_status_file_read_only',
    'tests.tools.test_job_tui.WhatItIsBuiltOn.test_case_15_manual_jobs_show_the_read_models_labelled_headline_and_counts',
    'tests.tools.test_job_tui.WhatItIsBuiltOn.test_case_16_it_edits_nothing_it_is_built_on_and_is_reachable_beside_monitor',
    'tests.tools.test_job_tui.WhatItIsBuiltOn.test_case_17_a_review_held_for_its_report_shows_the_read_models_sentence',
    'tests.tools.test_job_tui.CompactWorkerHeader.test_one_worker_line_for_one_four_and_thirteen_workers',
    'tests.tools.test_job_tui.CompactWorkerHeader.test_busy_requires_current_runtime_bound_counts_workers_and_closure_overlaps',
    'tests.tools.test_job_tui.CompactWorkerHeader.test_recovery_missing_and_uncertain_observations_are_unavailable',
    'tests.tools.test_job_tui.CompactWorkerHeader.test_safety_answers_are_preserved_and_not_inferred_from_idle_counts',
    'tests.tools.test_job_tui.CompactWorkerHeader.test_narrow_terminal_truncates_without_consuming_job_rows',
    'tests.tools.test_job_tui.CompactWorkerHeader.test_project_filter_keeps_combined_workers_and_decision_count',
    'tests.tools.test_job_tui.CompactWorkerHeader.test_cli_worker_and_request_details_are_preserved',
    'tests.tools.test_job_tui.CompactWorkerHeader.test_absent_and_unavailable_admission_do_not_invent_counts',
    'tests.tools.test_job_tui.MainThreadInbox.test_empty_thread_navigation_and_file_source_unavailable',
    'tests.tools.test_job_tui.MainThreadInbox.test_full_structured_body_and_long_text_reachable_at_narrow_width',
    'tests.tools.test_job_tui.MainThreadInbox.test_owner_decision_answered_question_links_and_ruling_history',
    'tests.tools.test_job_tui.MainThreadInbox.test_blocked_refresh_selection_race_failure_and_recovery',
    'tests.tools.test_job_tui.MainThreadInbox.test_open_during_status_refresh_requests_thread_after_completion',
    'tests.tools.test_job_main_thread.MainConversation.test_tui_reads_canonical_thread_without_writes_and_refreshes_owner_answer',
    'tests.tools.test_job_main_thread.MainConversation.test_case_1_legacy_main_and_stable_identity',
    'tests.tools.test_job_main_thread.MainConversation.test_case_2_notes_order_authors_and_no_scheduling_effect',
    'tests.tools.test_job_main_thread.MainConversation.test_case_3_reconstruct_scope_escalation',
    'tests.tools.test_job_main_thread.MainConversation.test_case_4_stopped_fresh_clients_default_cli_and_library',
    'tests.tools.test_job_main_thread.MainConversation.test_stopped_owner_can_replace_multiple_rulings_with_a_standing_answer',
    'tests.tools.test_job_main_thread.MainConversation.test_replacement_refuses_foreign_nonruling_and_missing_message_ids',
    'tests.tools.test_job_main_thread.MainConversation.test_ruling_retries_bind_body_and_replacement_ids_and_respect_exchange_size',
    'tests.tools.test_job_main_thread.MainConversation.test_case_5_status_json_and_tui_share_question_and_phase',
    'tests.tools.test_job_main_thread.MainConversation.test_cases_6_7_restart_same_job_exactly_once_and_conflict',
    'tests.tools.test_job_main_thread.MainConversation.test_case_8_target_one_request_and_refuse_wrong_job',
    'tests.tools.test_job_main_thread.MainConversation.test_empty_manual_job_also_has_one_implicit_main',
    'tests.tools.test_job_main_thread.MainConversation.test_legacy_hold_reentry_preserves_original_record',
    'tests.tools.test_job_main_thread.MainConversation.test_cancelled_job_keeps_answer_without_releasing_custody',
    'tests.tools.test_job_main_thread.MainConversation.test_status_uses_one_snapshot_when_answer_arrives_during_observation',
]
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
print("[tui-thread] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
root = Path.cwd().parents[1]
before = source_identity.identity(str(root), ["v12"], parallel_test.consumed_inputs())
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="tui-thread-check-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "tui-thread-commit"
ledger = parallel_test.account(ids, [result])
ledger["seconds"] = time.monotonic() - started
ledger["interpreter"] = sys.executable
ledger["groups"] = ["tools-pure"]
ledger["workers"] = 1
ledger["command"] = "sh v12/python/verify-tui-thread.sh"
ledger["source_before"] = before
ledger["source_after"] = source_identity.identity(str(root), ["v12"], parallel_test.consumed_inputs())
if ledger["source_before"] != ledger["source_after"]:
    ledger["ok"] = False
    print("SOURCE DRIFT", file=sys.stderr)
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[tui-thread] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_TUI_THREAD_SUMMARY"):
    Path(os.environ["BATON_TUI_THREAD_SUMMARY"]).write_text(json.dumps(ledger, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
