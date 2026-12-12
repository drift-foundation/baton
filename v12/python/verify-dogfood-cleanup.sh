#!/bin/sh
# Dogfood cleanup ownership: deterministic Docker boundary, no image build.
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
    'tests.manager.test_dogfood_image.DogfoodCleanupOwnership.test_full_cache_hit_preserves_all_existing_images_and_tags',
    'tests.manager.test_dogfood_image.DogfoodCleanupOwnership.test_full_cache_hit_preserves_a_dangling_image',
    'tests.manager.test_dogfood_image.DogfoodCleanupOwnership.test_new_image_is_removed_without_touching_existing_tags',
    'tests.manager.test_dogfood_image.DogfoodCleanupOwnership.test_failed_build_with_cached_id_preserves_existing_image',
    'tests.manager.test_dogfood_image.DogfoodCleanupOwnership.test_failed_build_with_new_id_cleans_only_that_image',
    'tests.manager.test_dogfood_image.DogfoodCleanupOwnership.test_failed_build_without_id_removes_nothing',
    'tests.manager.test_dogfood_image.DogfoodCleanupOwnership.test_inventory_failure_prevents_build_and_cleanup',
    'tests.manager.test_dogfood_image.DogfoodCleanupOwnership.test_invalid_build_id_refuses_removal',
    'tests.manager.test_dogfood_image.DogfoodCleanupOwnership.test_removal_failure_is_reported_without_forcing',
]

repo = str(Path.cwd().parents[1])
before = source_identity.identity(repo, ["v12"], parallel_test.consumed_inputs())
print("[dogfood-cleanup] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="dogfood-cleanup-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "dogfood-cleanup"
ledger = parallel_test.account(ids, [result])
ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable, worker_count=1,
              groups=["manager-engine"], command="sh v12/python/verify-dogfood-cleanup.sh",
              environment={"python": sys.version, "jsonschema": importlib.metadata.version("jsonschema"),
                           "TMPDIR": os.environ.get("TMPDIR"), "provider": "none", "engine": "deterministic Docker subprocess simulation"})
after = source_identity.identity(repo, ["v12"], parallel_test.consumed_inputs())
if before != after:
    print("SOURCE DRIFT", file=sys.stderr)
    ledger["ok"] = False
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[dogfood-cleanup] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_DOGFOOD_CLEANUP_SUMMARY"):
    destination = Path(os.environ["BATON_DOGFOOD_CLEANUP_SUMMARY"])
    destination.write_text(json.dumps(ledger, indent=2) + "\n")
    destination.with_suffix(".source.json").write_text(json.dumps(before, indent=2) + "\n")
    destination.with_suffix(".source-after.json").write_text(json.dumps(after, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
