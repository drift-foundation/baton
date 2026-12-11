#!/bin/sh
# Deterministic inbox and provider-boundary checks on ambient python3; no prepared
# venv, live engine or provider required.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD:$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
if [ -z "${TMPDIR:-}" ] && [ -d /scratch ]; then export TMPDIR=/scratch; fi
exec python3 -B - <<'CHECK'
import importlib.metadata
import concurrent.futures
import subprocess
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from tools import parallel_test, source_identity

repo = str(Path.cwd().parents[1])
before = source_identity.identity(repo, ["v12"], parallel_test.consumed_inputs())

names = ["tests.tools.test_native_handoffs.ResponsePreflight.test_all_phase_contracts_repair_once_and_replay_never_dispatches", "tests.tools.test_owner_phase_start.OwnerPhaseStart.test_cancel_ended_review_releases_only_after_custody_is_proved", "tests.manager.test_claude_agent.TheStructuredRecordIsMappedAndNeverPublished.test_every_unusable_record_is_unclassified_and_says_nothing_more", "tests.tools.test_worker_inbox", "tests.manager.test_claude_agent.ResearchFindings", "tests.tools.test_provider_selection.SelectedInboxCatchup", "tests.tools.test_provider_selection.SelectedCase.test_both_claude_turns_need_selected_model_participation", "tests.tools.test_provider_selection.SelectedCase.test_response_repair_preserves_selected_claude_attribution"]
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
print("[inbox-catchup] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="inbox-catchup-check-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    def shard(number):
        plan, report = Path(directory, f"plan-{number}.json"), Path(directory, f"report-{number}.json")
        plan.write_text(json.dumps(dict(ids=ids[number::2], report=str(report))))
        ended = subprocess.run([sys.executable, "-B", "tools/parallel_test.py", "run-shard", str(plan)], check=False)
        result = json.loads(report.read_text())
        result["label"] = f"inbox-catchup-{number}"
        return ended.returncode, result
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(shard, range(2)))
ledger = parallel_test.account(ids, [result for _, result in results])
ledger["worker_count"] = 2
status = max(code for code, _ in results)
ledger["seconds"] = time.monotonic() - started
ledger["interpreter"] = sys.executable
after = source_identity.identity(repo, ["v12"], parallel_test.consumed_inputs())
if before != after:
    print("SOURCE DRIFT", file=sys.stderr)
    ledger["ok"] = False
ledger["groups"] = ["manager-pure", "tools-pure"]
for _, result in results:
    for failure in result["failures"] + result["errors"]:
        print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[inbox-catchup] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_INBOX_CATCHUP_SUMMARY"):
    destination = Path(os.environ["BATON_INBOX_CATCHUP_SUMMARY"])
    destination.write_text(json.dumps(ledger, indent=2) + "\n")
    destination.with_suffix(".source.json").write_text(json.dumps(before, indent=2) + "\n")
    destination.with_suffix(".source-after.json").write_text(json.dumps(after, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
