#!/bin/sh
# Source-only converter gate: no frozen build, prepared venv or live services.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD:$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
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
from tools import parallel_test, source_identity

# Exact ids: no whole logical group or slow end-to-end class selection.
ids = [
    'tests.authority.test_boundary.ExportedSurface.test_the_bootstrap_face_configures_and_reads_and_never_acts',
    'tests.authority.test_boundary.Isolation.test_the_authority_schema_carries_no_manager_or_control_facts',
    'tests.authority.test_catalog.TheMigrationChecklistIsRead.test_the_suite_is_one_gate_and_not_a_pile_of_files',
    'tests.authority.test_claim_result.SchemaFourIsACleanInitializationBoundary.test_the_older_store_is_refused_and_the_operator_is_told_what_to_do',
    'tests.authority.test_principal_scope.SchemaTwoIsACleanInitializationBoundary.test_the_older_store_is_refused_and_the_operator_is_told_what_to_do',
    'tests.authority.test_session.Minting.test_the_surface_is_enumerated_rather_than_derived',
    'tests.authority.test_session.Minting.test_the_two_faces_are_disjoint_by_construction',
    'tests.authority.test_session.TheWholeSurfaceWorksThroughTheSession.test_every_read_answers_through_the_session',
    'tests.job_manager.test_admission_drain.RestartRetention.test_authority_conversion_preserves_historical_work_and_receipts',
    'tests.job_manager.test_store_readonly.ItMIGRATESNothing.test_the_ORDINARY_opener_refuses_it_unchanged_too',
    'tests.tools.test_stable_work_id.ThreeCharacterLegacyIndex.test_upgrade_replay_restart_nomination_archive_and_subsequent_capture',
    'tests.tools.test_authority_conversion.HistoryConversion.test_admission_conversion_chain_preserves_bound_history_and_receipts',
    'tests.authority.test_dossier.TheSchemaBoundaryIsClosedAndExplicit.test_this_build_speaks_the_version_that_carries_the_binding',
    'tests.authority.test_work_messages.TheSchemaBoundaryIsExplicit.test_this_build_speaks_the_version_that_carries_the_message',
    'tests.authority.test_run_selection.RunSelection.test_original_start_replays_after_later_selection_without_reinterpretation',
    'tests.authority.test_run_selection.RunSelection.test_parked_has_no_run_and_session_read_is_read_only',
    'tests.authority.test_run_selection.RunSelection.test_reserved_selected_is_separate_from_acting_and_first_replays',
    'tests.tools.test_authority_conversion.HistoryConversion.test_ambiguous_order_refuses_without_touching_sources',
    'tests.tools.test_authority_conversion.HistoryConversion.test_completed_predecessor_cannot_be_reinterpreted_as_successor_done',
    'tests.tools.test_authority_conversion.HistoryConversion.test_linked_recovery_order_and_original_first_are_preserved',
    'tests.tools.test_authority_conversion.HistoryConversion.test_old_store_open_refuses_without_migration',
    'tests.tools.test_authority_conversion.HistoryConversion.test_parked_one_run_identity_receipt_signature_and_replay_survive',
    'tests.tools.test_authority_conversion.HistoryConversion.test_pending_recovery_holds_conversion',
    'tests.tools.test_authority_conversion.HistoryConversion.test_satisfying_run_is_separate_and_receipt_is_exact',
    'tests.tools.test_authority_conversion.HistoryConversion.test_unknown_acting_evidence_refuses',
    'tests.tools.test_job_store_conversion.AuthorityCutover.test_installed_steps_replay_restart_and_original_receipt',
    'tests.tools.test_job_store_conversion.RunLineageConversion.test_ambiguous_acting_evidence_holds_conversion',
    'tests.tools.test_job_store_conversion.RunLineageConversion.test_lineage_is_durable_and_original_receipts_replay_after_cutover',
    'tests.tools.test_job_store_conversion.TheConverterIsBoundToTheFormatsItWasWrittenFor.test_a_drifted_build_refuses_to_convert',
    'tests.tools.test_job_store_conversion.TheConverterIsBoundToTheFormatsItWasWrittenFor.test_the_pinned_shapes_are_this_builds_and_differ_only_by_the_step',
    'tests.authority.test_operations.EffectivelyOnce.test_an_exact_repeat_replays_and_performs_nothing_twice',
    'tests.authority.test_operations.EffectivelyOnce.test_a_reused_id_with_different_operands_collides',
    'tests.job_manager.test_store.Ownership.test_an_empty_database_becomes_this_manager_s_store',
    'tests.job_manager.test_store.Ownership.test_reopening_our_own_store_adds_nothing',
    'tests.job_manager.test_store.Ownership.test_an_older_format_is_refused_by_both_openers_unchanged',
]
repo = str(Path.cwd().parents[1])
before = source_identity.identity(repo, ["v12"], parallel_test.consumed_inputs())
print("[01l-s1] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="01l-s1-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "01l-s1"
ledger = parallel_test.account(ids, [result])
ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable, worker_count=1,
              groups=["authority", "job_manager", "tools-pure"], command="sh v12/python/verify-01l-s1.sh",
              environment={"python": sys.version, "jsonschema": importlib.metadata.version("jsonschema"),
                           "TMPDIR": os.environ.get("TMPDIR"), "provider": "none", "engine": "none"})
after = source_identity.identity(repo, ["v12"], parallel_test.consumed_inputs())
if before != after:
    print("SOURCE DRIFT", file=sys.stderr)
    ledger["ok"] = False
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[01l-s1] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_01L_S1_SUMMARY"):
    destination = Path(os.environ["BATON_01L_S1_SUMMARY"])
    destination.write_text(json.dumps(ledger, indent=2) + "\n")
    destination.with_suffix(".source.json").write_text(json.dumps(before, indent=2) + "\n")
    destination.with_suffix(".source-after.json").write_text(json.dumps(after, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
