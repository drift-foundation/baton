#!/bin/sh
# 041: the SupersededPredecessor TUI search test is deterministic.
# 200 repetitions of the exact test id (4 parallel interpreters), then the
# touched fixture module and the subject module once through the parallel
# runner. Deterministic fixtures only; no live instance, engine or provider.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
if [ -z "${TMPDIR:-}" ] && [ -d /scratch ]; then export TMPDIR=/scratch; fi
exec python3 -B - <<'CHECK'
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from tools import parallel_test as p, source_identity

test_id = ("tests.job_manager.test_run_replacement_dispatch.SupersededPredecessor"
           ".test_two_runs_of_one_job_list_as_one_row_with_the_current_run")
modules = ["tests.tools.test_parked_work_nomination",
           "tests.job_manager.test_run_replacement_dispatch"]
repo = str(Path.cwd().parents[1])
before = source_identity.identity(repo, ["v12"], p.consumed_inputs())
started = time.monotonic()
evidence = {"command": "sh v12/python/verify-041.sh", "interpreter": sys.executable,
            "python": sys.version, "groups": ["job_manager", "tools-pure"],
            "environment": {"TMPDIR": os.environ.get("TMPDIR"), "provider": "simulated", "engine": "not invoked"}}
ok = True
try:
    # Each repetition is a separate interpreter with its own exact-ID ledger,
    # at most 4 at a time (owner ruling 2026-12-13 on parallel verification).
    print("[041] 200 repetitions of", test_id, "(4 parallel interpreters)", flush=True)
    with tempfile.TemporaryDirectory(prefix="041-repetitions-") as directory:
        root = Path(directory)

        def repeat(number):
            plan, report = root / f"{number}.plan.json", root / f"{number}.report.json"
            plan.write_text(json.dumps({"ids": [test_id], "report": str(report)}))
            code = "import sys; from tools.parallel_test import run_shard; sys.exit(run_shard(sys.argv[1]))"
            beginning = time.monotonic()
            child = subprocess.run([sys.executable, "-B", "-c", code, str(plan)], capture_output=True, text=True, timeout=120)
            result = json.loads(report.read_text()) if report.exists() else {"executed": [], "failures": [], "errors": []}
            result["label"] = f"041-repetition-{number:03}"
            ledger = p.account([test_id], [result])
            ledger.update(repetition=number, seconds=time.monotonic() - beginning, returncode=child.returncode,
                          report=result, stdout=child.stdout, stderr=child.stderr)
            ledger["ok"] = ledger["ok"] and child.returncode == 0
            return ledger

        with ThreadPoolExecutor(max_workers=4) as pool:
            repetitions = list(pool.map(repeat, range(1, 201)))
        evidence["repetitions"] = repetitions
        failed = [one for one in repetitions if not one["ok"]]
        for ledger in failed:
            print(f"[041 repetition {ledger['repetition']:03}] FAILED", file=sys.stderr)
            for failure in ledger["report"]["failures"] + ledger["report"]["errors"]:
                print(failure["trace"], file=sys.stderr)
        print(f"[041] repetitions: {len(repetitions)} run, {len(failed)} failed", flush=True)
        ok = len(repetitions) == 200 and not failed

    # The touched fixture module and the subject module, once, with the
    # parallel runner; no whole-group run.
    suite = p.Suite(p.ROOT, p.PARALLEL_MODULES, p.SERIAL_MODULES, supervised=p.SUPERVISED_MODULES)
    suite.check_registry()
    suite.check_groups()
    run = p.Run(suite, "4")
    beginning = time.monotonic()
    try:
        run.open_result_root()
        ids = p.collect(run, 1, modules=modules)
        suite.check_collected_ids(ids)
        shards = p.partition(ids, suite.method_split)
        jobs = p.resolve_jobs("4", run.detected, len(shards))
        results = [p.harvest(item) for item in run.drive(p.shard_work(run, shards, "041-modules"), jobs, "041-modules")]
        p.present(results, "041 touched modules", sys.stdout)
        ledger = p.account(ids, results)
        ledger.update(seconds=time.monotonic() - beginning, workers=jobs, modules=modules)
        evidence["modules"] = ledger
        p.present_accounting(ledger, sys.stdout)
        for failure in [one for result in results for one in result.get("failures", []) + result.get("errors", [])]:
            print(failure["id"], failure["trace"], file=sys.stderr)
        ok = ok and ledger["ok"]
    finally:
        run.shutdown()

finally:
    after = source_identity.identity(repo, ["v12"], p.consumed_inputs())
    evidence.update(seconds=time.monotonic() - started, source_before=before, source_after=after)
    if before != after:
        print("SOURCE DRIFT", file=sys.stderr)
        ok = False
    evidence["ok"] = ok
    if os.environ.get("BATON_041_SUMMARY"):
        Path(os.environ["BATON_041_SUMMARY"]).write_text(json.dumps(evidence, indent=2) + "\n")
print("[041]", "PASS" if ok else "FAIL", "elapsed", round(evidence["seconds"], 3), "seconds")
raise SystemExit(0 if ok else 1)
CHECK
