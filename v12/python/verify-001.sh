#!/bin/sh
# Workflow phase naming (001): deterministic template, projection and
# observation-surface checks; no live instance, engine or provider.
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
from tools import parallel_test

names = ["tests.job_manager.test_templates",
         "tests.job_manager.test_status.TemplatePhaseNames",
         "tests.tools.test_job_observation.WorkflowPhaseNamesOnEverySurface",
         "tests.tools.test_job_observation.AFrozenReviewWithoutAReportIsBlocked",
         "tests.tools.test_job_tui.PhaseNames",
         "tests.tools.test_job_tui.ColumnHeader",
         "tests.tools.test_job_tui.ConciseIndexStatus.test_closed_owner_job_retains_failed_history_and_archive_filter",
         "tests.tools.test_job_tui.TheList.test_case_02_the_retained_a1_case_carries_exactly_the_read_models_strings",
         "tests.tools.test_job_tui.TheDetail.test_case_06_the_selected_phase_is_kept_and_a_vanished_one_is_one_line",
         "tests.tools.test_job_tui.WhatItIsBuiltOn.test_case_17_a_review_held_for_its_report_shows_the_read_models_sentence",
         "tests.tools.test_design_approval.DesignApproval.test_ordinary_template_unchanged",
         "tests.job_manager.test_proposal_output_limit.ProposalRevision"]
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
print("[phase-names] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="phase-names-check-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "phase-names-commit"
ledger = parallel_test.account(ids, [result])
ledger["seconds"] = time.monotonic() - started
ledger["interpreter"] = sys.executable
ledger["groups"] = ["tools-pure", "job_manager"]
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[phase-names] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_PHASE_NAMES_SUMMARY"):
    Path(os.environ["BATON_PHASE_NAMES_SUMMARY"]).write_text(json.dumps(ledger, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
