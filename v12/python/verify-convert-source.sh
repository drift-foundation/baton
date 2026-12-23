#!/bin/sh
# Source-only converter gate: no frozen build, prepared venv or live services.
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
    'tests.tools.test_job_store_conversion.ConverterIdentity.test_source_identity_is_exact_and_ignores_stale_stamps',
    'tests.tools.test_job_store_conversion.ConverterIdentity.test_packaging_captures_exact_dirty_bytes_without_git',
    'tests.tools.test_job_store_conversion.ConverterIdentity.test_frozen_identity_uses_captured_bytes_without_a_source_file',
    'tests.tools.test_job_store_conversion.ConverterIdentity.test_missing_or_malformed_frozen_identity_refuses_before_changing_outputs',
    'tests.tools.test_job_store_conversion.ConverterIdentity.test_unreadable_source_refuses_without_falling_back_to_a_stamp',
    # 09E: the in-place 18 -> 19 conversion cases retired with schema 19 (084L, DESIGN SCH-1c/DEP-3a) are gone.
    'tests.tools.test_job_store_conversion.ASourceItCannotCarryIsRefusedUntouched.test_a_non_json_committed_result_is_refused_before_any_copy',
    'tests.tools.test_job_store_conversion.AuthorityCutover.test_wrong_instance_and_live_or_unknown_supervisor_refuse',
    'tests.tools.test_job_store_conversion.AuthorityCutover.test_api_writer_refuses',
    'tests.tools.test_job_store_conversion.AuthorityCutover.test_unsettled_or_stale_status_refuses',
]
repo = str(Path.cwd().parents[1])
before = source_identity.identity(repo, ["v12"], parallel_test.consumed_inputs())
print("[convert-source] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="convert-source-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "convert-source"
ledger = parallel_test.account(ids, [result])
ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable, worker_count=1,
              groups=["tools-pure"], command="sh v12/python/verify-convert-source.sh",
              environment={"python": sys.version, "jsonschema": importlib.metadata.version("jsonschema"),
                           "TMPDIR": os.environ.get("TMPDIR"), "provider": "none", "engine": "none"})
after = source_identity.identity(repo, ["v12"], parallel_test.consumed_inputs())
if before != after:
    print("SOURCE DRIFT", file=sys.stderr)
    ledger["ok"] = False
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[convert-source] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_CONVERT_SOURCE_SUMMARY"):
    destination = Path(os.environ["BATON_CONVERT_SOURCE_SUMMARY"])
    destination.write_text(json.dumps(ledger, indent=2) + "\n")
    destination.with_suffix(".source.json").write_text(json.dumps(before, indent=2) + "\n")
    destination.with_suffix(".source-after.json").write_text(json.dumps(after, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
