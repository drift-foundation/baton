#!/bin/sh
# Deterministic admission and launch; no live engine or provider.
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

repo = str(Path.cwd().parents[1])
before = source_identity.identity(repo, ["v12"], parallel_test.consumed_inputs())

names = ["tests.manager.test_claude_agent.AgentGitHistory",
         "tests.manager.test_claude_agent.TheCommittedChangeIsTheMeasuredChange",
         "tests.manager.test_claude_agent.TheSamePrivateHistorySurvivesACorrectionRound",
         "tests.manager.test_claude_agent.TheDeclaredObjectsResolveForAStrangerHoldingOnlyTheBase",
         "tests.manager.test_claude_agent.ThePreparedLineRefusesWhatItCannotAccountFor",
         "tests.tools.test_native_handoffs.PreManifestFaultSettlement",
         "tests.manager.test_attempt_failure_cause.TheDeclaredVOCABULARIESAreTheirOwnersOwn",
         "tests.tools.test_provider_selection.SelectedHandoffCase",
         "tests.job_manager.test_job_integration.NativeIntegrationProof"]
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
print("[agent-git-history] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="agent-git-history-check-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "agent-git-history-commit"
ledger = parallel_test.account(ids, [result])
ledger["seconds"] = time.monotonic() - started
ledger["interpreter"] = sys.executable
after = source_identity.identity(repo, ["v12"], parallel_test.consumed_inputs())
if before != after:
    print("SOURCE DRIFT", file=sys.stderr)
    ledger["ok"] = False
ledger["groups"] = ["manager-pure", "tools-pure", "job_manager"]
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[agent-git-history] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_AGENT_HISTORY_SUMMARY"):
    destination = Path(os.environ["BATON_AGENT_HISTORY_SUMMARY"])
    destination.write_text(json.dumps(ledger, indent=2) + "\n")
    destination.with_suffix(".source.json").write_text(json.dumps(before, indent=2) + "\n")
    destination.with_suffix(".source-after.json").write_text(json.dumps(after, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
