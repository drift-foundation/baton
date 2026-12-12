#!/bin/sh
# Inert replacement acceptance gate: no frozen build, prepared venv or live services.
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
    'tests.job_manager.test_run_replacement.Replacement.test_accept_stopped_and_draining_keeps_original_schedule_and_lineage',
    'tests.job_manager.test_run_replacement.Replacement.test_changed_replay_and_changed_acceptance_refuse_without_new_effects',
    'tests.job_manager.test_run_replacement.Replacement.test_closed_foreign_and_unauthorized_refuse_before_reservation',
    'tests.job_manager.test_run_replacement.Replacement.test_restart_at_reservation_election_binding_and_lost_reply',
    'tests.job_manager.test_run_replacement.Replacement.test_two_real_callers_elect_one_successor_and_loser_stays_inert',
    'tests.job_manager.test_run_replacement.Replacement.test_identity_collision_cannot_elect_and_original_receipts_stay_exact',
    'tests.job_manager.test_run_replacement.Replacement.test_binding_tamper_refuses_lineage_but_legacy_rows_are_unchanged',
    'tests.job_manager.test_run_replacement.Replacement.test_exact_replay_after_close_and_source_loss_uses_original_receipt',
    'tests.job_manager.test_run_replacement.Replacement.test_invalid_source_and_changed_scope_leave_no_reservation',
    'tests.job_manager.test_run_replacement.Replacement.test_reservation_refusal_rolls_back_and_never_elects',
    'tests.job_manager.test_run_replacement.Replacement.test_same_operation_concurrent_callers_replay_one_complete_receipt',
    'tests.job_manager.test_run_replacement.Replacement.test_proposed_run_bound_to_foreign_job_without_history_is_refused',
    'tests.job_manager.test_run_replacement.Replacement.test_elected_replacement_identity_refuses_later_direct_creation',
    'tests.job_manager.test_run_replacement.Replacement.test_foreign_instance_refuses_before_reservation',
]

repo = str(Path.cwd().parents[1])
before = source_identity.identity(repo, ["v12"], parallel_test.consumed_inputs())
print("[01l-s2] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="01l-s2-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "01l-s2"
ledger = parallel_test.account(ids, [result])
ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable, worker_count=1,
              groups=["authority", "job_manager", "tools-pure"], command="sh v12/python/verify-01l-s2.sh",
              environment={"python": sys.version, "jsonschema": importlib.metadata.version("jsonschema"),
                           "TMPDIR": os.environ.get("TMPDIR"), "provider": "none", "engine": "none"})
after = source_identity.identity(repo, ["v12"], parallel_test.consumed_inputs())
if before != after:
    print("SOURCE DRIFT", file=sys.stderr)
    ledger["ok"] = False
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[01l-s2] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_01L_S2_SUMMARY"):
    destination = Path(os.environ["BATON_01L_S2_SUMMARY"])
    destination.write_text(json.dumps(ledger, indent=2) + "\n")
    destination.with_suffix(".source.json").write_text(json.dumps(before, indent=2) + "\n")
    destination.with_suffix(".source-after.json").write_text(json.dumps(after, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
