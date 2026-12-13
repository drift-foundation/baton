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
    'tests.tools.test_job_store_conversion.ConverterIdentity.test_source_identity_is_exact_and_ignores_stale_stamps',
    'tests.tools.test_job_store_conversion.ConverterIdentity.test_packaging_captures_exact_dirty_bytes_without_git',
    'tests.tools.test_job_store_conversion.ConverterIdentity.test_frozen_identity_uses_captured_bytes_without_a_source_file',
    'tests.tools.test_job_store_conversion.ConverterIdentity.test_missing_or_malformed_frozen_identity_refuses_before_changing_outputs',
    'tests.tools.test_job_store_conversion.ConverterIdentity.test_unreadable_source_refuses_without_falling_back_to_a_stamp',
    'tests.tools.test_job_store_conversion.HistoricalManualLineage.test_original_create_receipt_becomes_legacy_lineage_without_backfill',
    'tests.tools.test_job_store_conversion.TheStoreIsCarriedForwardWhole.test_convert_verify_cutover_carries_every_row_and_receipt',
    'tests.tools.test_job_store_conversion.TheStoreIsCarriedForwardWhole.test_every_step_repeats_as_an_ordinary_answer',
    'tests.tools.test_job_store_conversion.TheStoreIsCarriedForwardWhole.test_the_installed_command_reaches_every_step',
    'tests.tools.test_job_store_conversion.ASourceItCannotCarryIsRefusedUntouched.test_a_non_json_committed_result_is_refused_before_any_copy',
    'tests.tools.test_job_store_conversion.ASourceItCannotCarryIsRefusedUntouched.test_a_shape_that_is_not_schema_17_is_refused',
    'tests.tools.test_job_store_conversion.ASourceItCannotCarryIsRefusedUntouched.test_another_version_or_authority_is_refused',
    'tests.tools.test_job_store_conversion.ASourceItCannotCarryIsRefusedUntouched.test_an_unsettled_or_stale_settled_read_is_refused',
    'tests.tools.test_job_store_conversion.ASourceItCannotCarryIsRefusedUntouched.test_a_filtered_status_view_is_refused',
    'tests.tools.test_job_store_conversion.ASourceItCannotCarryIsRefusedUntouched.test_a_running_stack_is_refused',
    'tests.tools.test_job_store_conversion.ASourceItCannotCarryIsRefusedUntouched.test_wal_bytes_without_a_valid_frame_carry_no_row_and_are_recorded',
    'tests.tools.test_job_store_conversion.AnInterruptionIsContinuedForward.test_a_stop_before_the_copy_is_recorded_leaves_only_an_ineligible_partial',
    'tests.tools.test_job_store_conversion.AnInterruptionIsContinuedForward.test_a_stop_before_verification_is_never_cut_over',
    'tests.tools.test_job_store_conversion.AnInterruptionIsContinuedForward.test_a_tampered_or_differing_conversion_is_not_verified',
    'tests.tools.test_job_store_conversion.AnInterruptionIsContinuedForward.test_a_status_that_differs_is_not_eligible',
    'tests.tools.test_job_store_conversion.AnInterruptionIsContinuedForward.test_the_complete_status_view_is_compared_whole_but_for_the_works_read_instant',
    'tests.tools.test_job_store_conversion.AnInterruptionIsContinuedForward.test_a_source_written_after_conversion_must_be_converted_again',
    'tests.tools.test_job_store_conversion.AnInterruptionIsContinuedForward.test_a_stop_after_verification_before_the_switch_is_finished_by_rerunning',
    'tests.tools.test_job_store_conversion.AnInterruptionIsContinuedForward.test_a_wal_mode_source_is_the_same_source_with_or_without_its_empty_sidecars',
    'tests.tools.test_job_store_conversion.AnInterruptionIsContinuedForward.test_a_stop_after_the_switch_is_finished_by_rerunning',
    'tests.tools.test_job_store_conversion.AnEarlierPassIsWithdrawnBeforeVerifyingAgain.test_a_refused_reverification_withdraws_the_earlier_pass',
    'tests.tools.test_job_store_conversion.AnEarlierPassIsWithdrawnBeforeVerifyingAgain.test_an_interrupted_reverification_withdraws_the_earlier_pass',
    'tests.tools.test_job_store_conversion.AnEarlierPassIsWithdrawnBeforeVerifyingAgain.test_the_withdrawal_is_durable_before_anything_is_checked',
    'tests.tools.test_job_store_conversion.TheSettledStatusIsTheOneConvertAccepted.test_a_replaced_settled_status_is_refused_even_after_a_pass',
    'tests.tools.test_job_store_conversion.TheSettledStatusIsTheOneConvertAccepted.test_a_fresh_complete_status_is_recorded_for_an_unchanged_source',
    'tests.tools.test_job_store_conversion.TheSettledStatusIsTheOneConvertAccepted.test_the_digest_is_of_the_bytes_that_were_parsed',
    'tests.tools.test_job_store_conversion.TheCopyKeepsTheStoresAccess.test_a_0600_source_gives_a_0600_copy_from_the_outset_under_umask_022',
    'tests.tools.test_job_store_conversion.TheCopyKeepsTheStoresAccess.test_a_group_readable_source_keeps_its_group_and_bits',
    'tests.tools.test_job_store_conversion.TheCopyKeepsTheStoresAccess.test_an_access_acl_is_carried_through_cutover',
    'tests.tools.test_job_store_conversion.TheCopyKeepsTheStoresAccess.test_a_source_without_an_acl_gets_none_from_its_directory',
    'tests.tools.test_job_store_conversion.TheCopyKeepsTheStoresAccess.test_access_changed_after_conversion_or_verification_is_refused',
    'tests.tools.test_job_store_conversion.TheCopyKeepsTheStoresAccess.test_source_access_tightened_after_verification_requires_reconversion',
    'tests.tools.test_job_store_conversion.TheCopyKeepsTheStoresAccess.test_a_converter_that_is_not_the_stores_owner_refuses_before_writing',
    'tests.tools.test_job_store_conversion.TheConverterIsBoundToTheFormatsItWasWrittenFor.test_the_pinned_shapes_are_this_builds_and_differ_only_by_the_step',
    'tests.tools.test_job_store_conversion.TheConverterIsBoundToTheFormatsItWasWrittenFor.test_a_drifted_build_refuses_to_convert',
    'tests.tools.test_job_store_conversion.AuthorityCutover.test_installed_steps_replay_restart_and_original_receipt',
    'tests.tools.test_job_store_conversion.AuthorityCutover.test_refuses_unverified_changed_source_and_target',
    'tests.tools.test_job_store_conversion.AuthorityCutover.test_changed_source_refuses_replay',
    'tests.tools.test_job_store_conversion.AuthorityCutover.test_wrong_instance_and_live_or_unknown_supervisor_refuse',
    'tests.tools.test_job_store_conversion.AuthorityCutover.test_api_writer_refuses',
    'tests.tools.test_job_store_conversion.AuthorityCutover.test_interrupted_preparation_replays',
    'tests.tools.test_job_store_conversion.AuthorityCutover.test_interrupted_atomic_cutover_replays',
    'tests.tools.test_job_store_conversion.AuthorityCutover.test_process_entrypoint_restarts_between_steps',
    'tests.tools.test_job_store_conversion.AuthorityCutover.test_changed_settled_status_refuses',
    'tests.tools.test_job_store_conversion.AuthorityCutover.test_unsettled_or_stale_status_refuses',
]
repo = str(Path.cwd().parents[1])
before = source_identity.identity(repo, ["v12"], parallel_test.consumed_inputs())
print("[convert-source] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="convert-source-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "convert-source"
ledger = parallel_test.account(ids, [result])
ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable, worker_count=1,
              groups=["tools-pure"], command="sh v12/python/verify-convert-source.sh",
              environment={"python": sys.version, "jsonschema": importlib.metadata.version("jsonschema"),
                           "TMPDIR": os.environ.get("TMPDIR"), "provider": "none", "engine": "none"})
after = source_identity.identity(repo, ["v12"], parallel_test.consumed_inputs())
if before != after:
    print("SOURCE DRIFT", file=sys.stderr)
    ledger["ok"] = False
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[convert-source] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_CONVERT_SOURCE_SUMMARY"):
    destination = Path(os.environ["BATON_CONVERT_SOURCE_SUMMARY"])
    destination.write_text(json.dumps(ledger, indent=2) + "\n")
    destination.with_suffix(".source.json").write_text(json.dumps(before, indent=2) + "\n")
    destination.with_suffix(".source-after.json").write_text(json.dumps(after, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
