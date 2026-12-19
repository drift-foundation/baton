#!/bin/sh
# Absolute owner selectors: no frozen build, prepared venv or live services.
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
ids = ['tests.tools.test_absolute_instance.AbsoluteInstance.test_settle_attempt_relative_and_absolute_replay',
    'tests.tools.test_absolute_instance.AbsoluteInstance.test_start_phase_relative_and_absolute_replay',
    'tests.tools.test_absolute_instance.AbsoluteInstance.test_take_manual_control_relative_and_absolute_replay',
    'tests.tools.test_absolute_instance.AbsoluteInstance.test_withdraw_start_relative_and_absolute_replay',
    # Job 078: the installed dispatcher reads --instance once and hands the verb its real path.
    'tests.tools.test_absolute_instance.AbsoluteInstance.test_repeated_abbreviated_and_missing_instance_are_refused_before_dispatch',
    'tests.tools.test_absolute_instance.AbsoluteInstance.test_every_installed_verb_parses_its_refusal_exit_whole',
    'tests.tools.test_absolute_instance.AbsoluteInstance.test_a_template_and_a_dash_value_exit_parse_whole',
    'tests.tools.test_absolute_instance.AbsoluteInstance.test_a_link_and_kernel_dotdot_reach_the_verb_as_the_real_path',
    'tests.tools.test_absolute_instance.AbsoluteInstance.test_old_spelling_lookups_read_the_real_path',
    'tests.tools.test_absolute_instance.AbsoluteInstance.test_a_job_command_runs_through_the_project_link',
    'tests.tools.test_absolute_instance.AbsoluteInstance.test_owner_gate_accepts_the_real_path_and_still_refuses_another_instance',
    'tests.tools.test_absolute_instance.AbsoluteInstance.test_mark_done_relative_selector',
    'tests.tools.test_absolute_instance.AbsoluteInstance.test_archive_and_restore_relative_selector',
    'tests.tools.test_absolute_instance.AbsoluteInstance.test_cancel_job_relative_selector_and_replay',
    'tests.tools.test_absolute_instance.AbsoluteInstance.test_invalid_selector_refuses_before_enqueue',
    'tests.tools.test_absolute_instance.AbsoluteInstance.test_changed_runtime_refuses_before_enqueue',
    'tests.tools.test_command_refusals.InstalledErrors.test_start_phase_and_settle_attempt_dispatch_after_parsing',
    'tests.tools.test_command_refusals.InstalledErrors.test_start_phase_and_settle_attempt_missing_instance_refused_before_dispatch',
    'tests.tools.test_instance.EveryPathIsDerived.test_a_prepared_instance_reads_back',
    'tests.tools.test_instance.EveryPathIsDerived.test_a_selector_read_from_another_place_is_refused',
    'tests.tools.test_instance.TheRuntimeIsBoundWhole.test_a_changed_runtime_is_refused_by_verify',
    'tests.tools.test_manual_takeover.ManualTakeover.test_queue_survives_lost_reply_and_restart',
    'tests.tools.test_manual_takeover.ManualTakeover.test_authentication_refuses_without_effect',
    'tests.tools.test_owner_phase_start.OwnerPhaseStart.test_no_message_uses_normal_dispatch_and_replay',
    'tests.tools.test_owner_phase_start.OwnerPhaseStart.test_standalone_settlement_missing_report_before_expiry_and_replay',
    'tests.tools.test_owner_phase_start.StartWithdrawal.test_queue_retirement_preserves_old_refusals_and_never_retries',
    # The former OwnerMarkedDoneArchive case is now split across these IDs.
    'tests.tools.test_terminal_job_archive.ArchiveWork.test_archivable_job_and_its_runs_leave_the_default_view_by_display_id',
    'tests.tools.test_terminal_job_archive.ArchiveWork.test_restore_brings_the_job_and_its_runs_back',
    'tests.tools.test_terminal_job_archive.ArchiveWork.test_refused_without_terminal_outcome_naming_how_to_close',
    'tests.tools.test_job_cancellation_command.TheCommandBoundary.test_exact_replay_changed_reason_and_unknown_job']

repo = str(Path.cwd().parents[1])
before = source_identity.identity(repo, ["v12"], parallel_test.consumed_inputs())
print("[absolute-instance] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="absolute-instance-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "absolute-instance"
ledger = parallel_test.account(ids, [result])
ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable, worker_count=1,
              groups=["tools-pure"], command="sh v12/python/verify-absolute-instance.sh",
              environment={"python": sys.version, "jsonschema": importlib.metadata.version("jsonschema"),
                           "TMPDIR": os.environ.get("TMPDIR"), "provider": "none", "engine": "none"})
after = source_identity.identity(repo, ["v12"], parallel_test.consumed_inputs())
if before != after:
    print("SOURCE DRIFT", file=sys.stderr)
    ledger["ok"] = False
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[absolute-instance] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_ABSOLUTE_INSTANCE_SUMMARY"):
    destination = Path(os.environ["BATON_ABSOLUTE_INSTANCE_SUMMARY"])
    destination.write_text(json.dumps(ledger, indent=2) + "\n")
    destination.with_suffix(".source.json").write_text(json.dumps(before, indent=2) + "\n")
    destination.with_suffix(".source-after.json").write_text(json.dumps(after, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
