#!/bin/sh
# S3 deterministic Run replacement barriers; no live instance, engine or provider.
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
    "tests.job_manager.test_run_replacement_dispatch.Finality.test_done_first_refuses_replacement_without_reservation",
    "tests.job_manager.test_run_replacement_dispatch.Finality.test_replacement_first_refuses_late_done_and_retains_binding",
    "tests.job_manager.test_run_replacement_dispatch.Finality.test_replacement_wins_between_completion_observation_and_commit",
    "tests.job_manager.test_run_replacement_dispatch.Finality.test_completion_wins_between_replacement_validation_and_reservation",
    "tests.job_manager.test_run_replacement_dispatch.DispatchIntents.test_replacement_refuses_new_intent_without_journalling_refusal",
    "tests.job_manager.test_run_replacement_dispatch.DispatchIntents.test_replacement_wins_immediately_before_intent_commit",
    "tests.job_manager.test_run_replacement_dispatch.DispatchIntents.test_unresolved_intent_is_retained_but_replay_cannot_call_again",
    "tests.job_manager.test_run_replacement_dispatch.DispatchIntents.test_nested_admitted_call_and_settlement_survive_racing_replacement",
    "tests.job_manager.test_run_replacement_dispatch.DispatchIntents.test_failed_admitted_call_stays_pending_and_other_run_progresses",
    "tests.job_manager.test_run_replacement_dispatch.Successor.test_admission_transfer_and_restart_keep_exact_frozen_inputs",
    "tests.job_manager.test_run_replacement_dispatch.Successor.test_uncertain_old_dispatch_holds_then_exact_end_allows_transfer",
    "tests.job_manager.test_run_replacement_dispatch.RunLines.test_successors_have_distinct_lines_and_original_replay_is_unchanged",
    "tests.job_manager.test_run_replacement_dispatch.JoinedDispatch.test_live_predecessor_settles_before_one_successor_and_fresh_review",
    "tests.job_manager.test_run_replacement_dispatch.JoinedDispatch.test_retained_candidate_keeps_original_base_and_producer_in_separate_line",
    "tests.job_manager.test_run_replacement_dispatch.JoinedDispatch.test_prior_review_round_survives_replacement",
    "tests.job_manager.test_run_replacement_dispatch.JoinedDispatch.test_drain_accepts_replacement_but_resume_is_required_for_first_launch",
    "tests.job_manager.test_run_replacement_dispatch.SnapshotBoundary.test_scoped_snapshot_preserves_predecessor_producer_exclusions",
    "tests.job_manager.test_run_replacement_dispatch.HistoryAndDependencies.test_original_and_pending_selection_match_detached_authority",
    "tests.tools.test_parked_work_dependencies.Dependencies.test_shared_status_reads_are_inert_and_show_parked_and_nominated_reasons",
    "tests.job_manager.test_run_replacement_dispatch.HistoryAndDependencies.test_inherited_rulings_keep_identity_and_late_entries_remain_visible",
    "tests.job_manager.test_run_replacement_dispatch.HistoryAndDependencies.test_successor_done_satisfies_item_edge_once_and_stale_run_never_does",
    "tests.job_manager.test_run_replacement_dispatch.PublicationBarrier.test_old_publication_holds_successor_and_settles_without_operator_cancellation",
    "tests.job_manager.test_run_replacement_dispatch.PublicationBarrier.test_adopted_output_before_replacement_is_retained_and_can_settle",
    "tests.job_manager.test_run_replacement_dispatch.PublicationBarrier.test_replacement_wins_immediately_before_publication_launch_commit",
    "tests.job_manager.test_run_replacement_dispatch.RecoveryCuts.test_scoped_load_follows_only_bound_ancestors_and_keeps_requested_set",
    "tests.job_manager.test_run_replacement_dispatch.RecoveryCuts.test_lost_acting_transfer_reply_replays_exactly_once",
    "tests.job_manager.test_run_replacement_dispatch.RecoveryCuts.test_two_dispatchers_converge_on_one_acting_transfer"
]
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
print("[01l-s3] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
repo = str(Path.cwd().parents[1])
identity = source_identity.identity(repo, ['v12'], inputs=parallel_test.consumed_inputs())
if os.environ.get('BATON_01L_S3_SUMMARY'):
    Path(os.environ['BATON_01L_S3_SUMMARY'] + '.source.json').write_text(json.dumps(identity, indent=2) + '\n')
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="01l-s3-check-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "01l-s3-commit"
ledger = parallel_test.account(ids, [result])
ledger["seconds"] = time.monotonic() - started
ledger["interpreter"] = sys.executable
ledger["groups"] = ["job_manager", "authority", "manager-pure", "tools-pure"]
ledger["command"] = "sh v12/python/verify-01l-s3.sh"
ledger["workers"] = 1
identity_after = source_identity.identity(repo, ['v12'], inputs=parallel_test.consumed_inputs())
if identity_after != identity:
    print('SOURCE DRIFT', file=sys.stderr)
    ledger['ok'] = False
if os.environ.get('BATON_01L_S3_SUMMARY'):
    Path(os.environ['BATON_01L_S3_SUMMARY'] + '.source-after.json').write_text(json.dumps(identity_after, indent=2) + '\n')
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[01l-s3] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_01L_S3_SUMMARY"):
    Path(os.environ["BATON_01L_S3_SUMMARY"]).write_text(json.dumps(ledger, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
