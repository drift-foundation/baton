#!/bin/sh
# Real supervisor/process checks; simulated scheduling/provider, no engine/build.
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

module = "tests.manager.test_authoring_enforcement"
test_id = module + ".ProcessComposition.test_real_supervisor_blocked_sweep_is_terminated_and_partial_output_retained"
repo = str(Path.cwd().parents[1])
before = source_identity.identity(repo, ["v12"], p.consumed_inputs())
started = time.monotonic()
evidence = {"command": "sh v12/python/verify-03M-flake.sh", "interpreter": sys.executable,
            "python": sys.version, "groups": ["manager-pure"],
            "environment": {"TMPDIR": os.environ.get("TMPDIR"), "provider": "simulated", "engine": "not invoked"}}
ok = True
try:
    # Each repetition is a separate interpreter and gets its own exact-ID ledger.
    # Sixteen copies share at most two CPUs, including their supervisor children:
    # this reproduces the startup contention that exposed the original race.
    cpus = sorted(os.sched_getaffinity(0))[:2]
    evidence.update(load_workers=16, load_cpus=cpus)
    print("[03M] 50 repetitions; 16 parallel processes on CPUs", cpus, flush=True)
    with tempfile.TemporaryDirectory(prefix="03M-load-") as directory:
        root = Path(directory)
        def repeat(number):
            plan, report = root / f"{number}.plan.json", root / f"{number}.report.json"
            plan.write_text(json.dumps({"ids": [test_id], "report": str(report)}))
            code = "import os, sys; os.sched_setaffinity(0, " + repr(cpus) + "); from tools.parallel_test import run_shard; sys.exit(run_shard(sys.argv[1]))"
            beginning = time.monotonic()
            child = subprocess.run([sys.executable, "-B", "-c", code, str(plan)], capture_output=True, text=True, timeout=120)
            result = json.loads(report.read_text()) if report.exists() else {"executed": [], "failures": [], "errors": []}
            result["label"] = f"03M-load-{number:02}"
            ledger = p.account([test_id], [result])
            ledger.update(repetition=number, seconds=time.monotonic() - beginning, returncode=child.returncode,
                          report=result, stdout=child.stdout, stderr=child.stderr)
            ledger["ok"] = ledger["ok"] and child.returncode == 0
            return ledger
        with ThreadPoolExecutor(max_workers=16) as pool:
            repetitions = list(pool.map(repeat, range(1, 51)))
        evidence["repetitions"] = repetitions
        for ledger in repetitions:
            print(f"[03M repetition {ledger['repetition']:02}]", flush=True)
            p.present_accounting(ledger, sys.stdout)
            for failure in ledger["report"]["failures"] + ledger["report"]["errors"]:
                print(failure["trace"], file=sys.stderr)
        ok = len(repetitions) == 50 and all(item["ok"] for item in repetitions)

    # Cover the touched module with the parallel runner; no slow unrelated flows.
    suite = p.Suite(p.ROOT, p.PARALLEL_MODULES, p.SERIAL_MODULES, supervised=p.SUPERVISED_MODULES)
    suite.check_registry()
    suite.check_groups()
    run = p.Run(suite, "4")
    beginning = time.monotonic()
    try:
        run.open_result_root()
        ids = p.collect(run, 1, modules=[module])
        suite.check_collected_ids(ids)
        shards = p.partition(ids, suite.method_split)
        jobs = p.resolve_jobs("4", run.detected, len(shards))
        results = [p.harvest(item) for item in run.drive(p.shard_work(run, shards, "03M-module"), jobs, "03M-module")]
        p.present(results, "03M touched module", sys.stdout)
        ledger = p.account(ids, results)
        ledger.update(seconds=time.monotonic() - beginning, workers=jobs, modules=[module])
        evidence["module"] = ledger
        p.present_accounting(ledger, sys.stdout)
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
    if os.environ.get("BATON_03M_SUMMARY"):
        Path(os.environ["BATON_03M_SUMMARY"]).write_text(json.dumps(evidence, indent=2) + "\n")
print("[03M]", "PASS" if ok else "FAIL", "elapsed", round(evidence["seconds"], 3), "seconds")
raise SystemExit(0 if ok else 1)
CHECK
