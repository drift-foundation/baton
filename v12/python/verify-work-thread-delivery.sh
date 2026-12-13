#!/bin/sh
# Deterministic real stores/exchange, simulated provider; no live engine/model.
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
    "tests.tools.test_work_thread_delivery.WorkThreadDelivery.test_combined_cursor_paging_replay_and_restart",
    "tests.tools.test_work_thread_delivery.WorkThreadDelivery.test_phase_start_every_attempt_and_job_of_only_this_work",
    "tests.tools.test_work_thread_delivery.WorkThreadDelivery.test_worker_messages_are_not_owner_rulings_and_posts_require_owner",
    "tests.tools.test_work_thread_delivery.WorkThreadDelivery.test_bounded_pages_and_oversize_post_refuses_instead_of_empty_success",
    "tests.tools.test_work_thread_delivery.RunningWorkPost.test_work_post_reaches_running_provider_without_new_attempt",
    "tests.tools.test_worker_inbox.MainThreadCursorPrerequisite.test_inflight_note_is_published_after_the_fetched_request",
    "tests.tools.test_worker_inbox.InboxAcceptance.test_library_bounds_isolation_replay_and_delivery_evidence",
    "tests.tools.test_worker_inbox.InboxAcceptance.test_pages_are_bounded_and_the_retained_module_has_one_registration",
    "tests.tools.test_worker_inbox.InboxAcceptance.test_phase_start_journal_is_frozen_for_both_roles_and_empty_bytes_unchanged",
    "tests.tools.test_worker_inbox.SameTurnInbox.test_standing_replacement_preserves_hold_and_is_visible_to_later_roles",
    "tests.tools.test_worker_inbox.InboxHandlingClaims.test_claim_validation_separates_main_rulings_and_handling",
    "tests.tools.test_worker_inbox.InboxHandlingClaims.test_research_inbox_tool_pages_both_streams_without_a_shell",
]
repo = str(Path.cwd().parents[1])
before = source_identity.identity(repo, ["v12"], parallel_test.consumed_inputs())
print("[work-thread-delivery] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="work-thread-delivery-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "work-thread-delivery"
ledger = parallel_test.account(ids, [result])
ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable, worker_count=1,
              groups=["job_manager", "tools-pure"], command="sh v12/python/verify-work-thread-delivery.sh",
              environment={"python": sys.version, "jsonschema": importlib.metadata.version("jsonschema"),
                           "TMPDIR": os.environ.get("TMPDIR"), "provider": "deterministic simulation", "engine": "none"})
after = source_identity.identity(repo, ["v12"], parallel_test.consumed_inputs())
if before != after:
    print("SOURCE DRIFT", file=sys.stderr)
    ledger["ok"] = False
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[work-thread-delivery] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_WORK_THREAD_DELIVERY_SUMMARY"):
    destination = Path(os.environ["BATON_WORK_THREAD_DELIVERY_SUMMARY"])
    destination.write_text(json.dumps(ledger, indent=2) + "\n")
    destination.with_suffix(".source.json").write_text(json.dumps(before, indent=2) + "\n")
    destination.with_suffix(".source-after.json").write_text(json.dumps(after, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
