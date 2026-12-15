#!/bin/sh
# 04D: record-integration accepts an owner batch commit — per-path proof of the
# reviewed delta, other content listed, lost/altered reviewed hunks refused.
# Deterministic local Git fixtures only; no live instance, engine or provider.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
if [ -z "${TMPDIR:-}" ] && [ -d /scratch ]; then export TMPDIR=/scratch; fi
exec python3 -B - <<'CHECK'
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from tools import parallel_test

names = ["tests.job_manager.test_job_integration"]
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
required = ["tests.job_manager.test_job_integration.NativeIntegrationProof.test_a_batch_commit_with_disjoint_other_content_is_accepted_and_listed",
            "tests.job_manager.test_job_integration.NativeIntegrationProof.test_adjacent_appended_sections_on_a_shared_file_merge_and_are_listed",
            "tests.job_manager.test_job_integration.NativeIntegrationProof.test_an_altered_reviewed_hunk_in_the_batch_commit_is_refused",
            "tests.job_manager.test_job_integration.NativeIntegrationProof.test_a_dropped_reviewed_file_in_the_batch_commit_is_refused",
            "tests.job_manager.test_job_integration.NativeIntegrationProof.test_d97dca02c_another_section_before_the_reviewed_append_is_recorded",
            "tests.job_manager.test_job_integration.NativeIntegrationProof.test_a_reviewed_insertion_inside_base_text_keeps_its_place_among_other_insertions",
            "tests.job_manager.test_job_integration.NativeIntegrationProof.test_a_reviewed_insertion_that_is_split_reordered_duplicated_or_loses_a_base_line_is_refused"]
missing = [name for name in required if name not in ids]
if missing:
    print("[04D] required acceptance cases are missing:", *missing, sep="\n  ", file=sys.stderr)
    raise SystemExit(1)
print("[04D] Python", sys.version.split()[0], "-", len(ids), "cases", flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="verify-04D-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "verify-04D"
ledger = parallel_test.account(ids, [result])
ledger["seconds"] = time.monotonic() - started
ledger["interpreter"] = sys.executable
ledger["groups"] = ["job_manager"]
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[04D] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_04D_SUMMARY"):
    Path(os.environ["BATON_04D_SUMMARY"]).write_text(json.dumps(ledger, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
