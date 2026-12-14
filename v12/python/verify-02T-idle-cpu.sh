#!/bin/sh
# 02T: the projection is regenerated only on new events.
#
# Deterministic fake provider/engine fixtures over real Job stores: idle
# sweeps reuse the retained snapshot and observations, every event kind
# invalidates within one tick, the retained entry holds no clock-derived
# value (owner ruling 2026-12-14), and the acceptance-shape fixture (~100
# Works/50 Jobs, no activity) bounds the idle tick (< 2% of a 5 s tick) and
# the DETACHED STATUS CLI READ (< 0.5 s) over a really installed instance.
# Runs on plain `python3 -B` with the worker's installed dependencies; no
# prepared venv, frozen distro, live engine or provider.
#
# FOCUSED ONLY (owner ruling 2026-12-13): the worker gate runs the new and
# touched tests; the owner runs the scans group and full logical groups once
# on the integration branch.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
if [ -z "${TMPDIR:-}" ] && [ -d /scratch ]; then export TMPDIR=/scratch; fi
python3 -B - <<'CHECK'
import importlib.metadata
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from tools import parallel_test

names = ["tests.job_manager.test_projection_cache",
         "tests.job_manager.test_sweep",
         "tests.job_manager.test_status",
         "tests.job_manager.test_status_snapshot",
         "tests.tools.test_offline_job_status.AcceptanceShapeStatusRead"]
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
print("[02T-idle-cpu] Python", sys.version.split()[0], "jsonschema",
      importlib.metadata.version("jsonschema"), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="02t-idle-cpu-",
                                 dir=os.environ.get("TMPDIR")
                                 or ("/scratch" if Path("/scratch").is_dir()
                                     else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "02T-idle-cpu"
ledger = parallel_test.account(ids, [result])
ledger["seconds"] = time.monotonic() - started
ledger["interpreter"] = sys.executable
ledger["groups"] = ["job_manager", "tools"]
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[02T-idle-cpu] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_02T_IDLE_CPU_SUMMARY"):
    Path(os.environ["BATON_02T_IDLE_CPU_SUMMARY"]).write_text(
        json.dumps(ledger, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
