#!/bin/sh
# Deterministic wait-state status and TUI fixtures; no live instance, engine or provider.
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

names = ['tests.tools.test_wait_states.ImpossibleAdmission', 'tests.tools.test_wait_states.AnsweredManualJob.test_real_finding_answer_waits_for_owner_start_in_all_surfaces', 'tests.tools.test_wait_states.WaitStates.test_capacity_wait_in_status_publisher_and_tui_then_release', 'tests.tools.test_wait_states.WaitStates.test_capacity_eligibility_and_recovery_are_not_guessed_from_prose', 'tests.tools.test_wait_states.WaitStates.test_live_deferral_in_all_surfaces_and_settled_history_not_on_index', 'tests.tools.test_wait_states.WaitStates.test_answered_manual_request_names_owner_start_and_command', 'tests.tools.test_job_tui.DecisionStatus.test_00z_after_reviewer_answer_requires_next_owner_start', 'tests.tools.test_job_tui.DecisionStatus.test_reviewer_addressed_request_is_not_an_external_decision', 'tests.tools.test_job_tui.DecisionStatus.test_escalation_names_exact_checkpoint_and_recorded_answer_is_not_decision', 'tests.tools.test_job_tui.DecisionStatus.test_00w_running_keeps_progress_while_manual_review_waits', 'tests.tools.test_job_tui.DecisionStatus.test_pending_action_inventory_and_terminal_precedence', 'tests.tools.test_job_tui.DecisionStatus.test_ordinary_holds_do_not_invent_external_decisions', 'tests.tools.test_job_tui.DecisionStatus.test_stopped_settlement_is_current_and_clears_after_receipt', 'tests.tools.test_job_tui.DecisionStatus.test_target_block_never_masks_a_recorded_start_failure', 'tests.tools.test_job_tui.DecisionStatus.test_indicator_and_status_columns_align_for_automatic_and_manual', 'tests.job_manager.test_scheduling.Capacity.test_a_second_admission_to_one_live_worker_is_refused', 'tests.job_manager.test_scheduling.Capacity.test_participant_aliases_contribute_one_effective_capacity', 'tests.job_manager.test_scheduling.SelectionAndSettlement.test_review_excludes_the_producers_canonical_principal', 'tests.job_manager.test_scheduling.SelectionAndSettlement.test_external_opinion_exclusions_compare_all_three_identities', 'tests.job_manager.test_scheduling.PoolDocuments.test_shared_image_upgrade_reserves_only_an_original_worker_and_replays_its_profile', 'tests.job_manager.test_scheduling.SelectionAndSettlement.test_status_exposes_all_three_scheduler_identities', 'tests.job_manager.test_status.Shape.test_the_document_names_its_schema_and_what_it_observed', 'tests.tools.test_job_tui.UppercaseJobStatus.test_both_screens_preserve_facts_and_format_compound_headlines', 'tests.tools.test_job_tui.LayoutNomination.test_mixed_rows_share_attribution_columns_across_widths']
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
print("[wait-states] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
root = Path.cwd().parents[1]
before = source_identity.identity(str(root), ["v12"], parallel_test.consumed_inputs())
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="wait-states-check-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "wait-states-commit"
ledger = parallel_test.account(ids, [result])
ledger["seconds"] = time.monotonic() - started
ledger["interpreter"] = sys.executable
ledger["groups"] = ["tools-pure", "job_manager"]
ledger["workers"] = 1
ledger["command"] = "sh v12/python/verify-wait-states.sh"
ledger["source_before"] = before
ledger["source_after"] = source_identity.identity(str(root), ["v12"], parallel_test.consumed_inputs())
if ledger["source_before"] != ledger["source_after"]:
    ledger["ok"] = False
    print("SOURCE DRIFT", file=sys.stderr)
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[wait-states] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_WAIT_STATES_SUMMARY"):
    Path(os.environ["BATON_WAIT_STATES_SUMMARY"]).write_text(json.dumps(ledger, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
