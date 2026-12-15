#!/bin/sh
# 04E standalone delivery; injected runners only, no Docker or frozen build.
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
from tools import parallel_test, source_identity

names = ['tests.tools.test_worker_image_delivery.WorkerDelivery.test_every_worker_dockerfile_has_resolvable_copy_sources', 'tests.tools.test_worker_image_delivery.WorkerDelivery.test_real_release_dockerfiles_resolve_all_copy_sources', 'tests.tools.test_worker_image_delivery.WorkerDelivery.test_identical_tree_produces_identical_bytes', 'tests.tools.test_worker_image_delivery.WorkerDelivery.test_changed_missing_and_extra_files_are_named', 'tests.tools.test_worker_image_delivery.WorkerDelivery.test_ignore_exclusion_and_missing_copy_refuse_by_name', 'tests.tools.test_worker_image_delivery.WorkerDelivery.test_wheels_must_match_lock', 'tests.tools.test_worker_image_delivery.WorkerDelivery.test_copy_parser_handles_json_flags_and_continuations', 'tests.tools.test_worker_image_delivery.WorkerDelivery.test_symlinks_refuse_without_reading_target', 'tests.tools.test_worker_image_delivery.WorkerDelivery.test_install_records_both_images_and_replays_without_build', 'tests.tools.test_worker_image_delivery.WorkerDelivery.test_failed_provider_names_log_and_rerun_then_preserves_success', 'tests.tools.test_worker_image_delivery.WorkerDelivery.test_stale_iid_and_missing_new_iid_cannot_succeed', 'tests.tools.test_worker_image_delivery.WorkerDelivery.test_changed_context_refuses_replay_before_runner', 'tests.tools.test_worker_image_delivery.WorkerDelivery.test_record_bound_to_context_and_state_kept_outside', 'tests.tools.test_clean_install_gate.CleanInstallPlan.test_exact_isolated_plan_and_success', 'tests.tools.test_clean_install_gate.CleanInstallPlan.test_every_step_failure_is_named_and_cleanup_runs', 'tests.tools.test_clean_install_gate.CleanInstallPlan.test_exception_and_malformed_runner_result_fail_closed']
ids = [test.id() for test in parallel_test.iterate(unittest.TestLoader().loadTestsFromNames(names))]
repo = Path.cwd().parents[1]
before = source_identity.identity(str(repo), ['v12'])
print('[04E] command: sh v12/python/verify-04E.sh', flush=True)
print('[04E] Python', sys.version, 'workers: 1; groups: tools-pure; source:', before['content_digest'], flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix='04E-') as directory:
    plan, report = Path(directory, 'plan.json'), Path(directory, 'report.json')
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result['label'] = '04E'
ledger = parallel_test.account(ids, [result])
ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable,
              python=sys.version, workers=1, groups=['tools-pure'], command='sh v12/python/verify-04E.sh')
after = source_identity.identity(str(repo), ['v12'])
ledger['source_unchanged'] = before == after
for failure in result['failures'] + result['errors']:
    print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print('[04E] elapsed', round(ledger['seconds'], 3), 'seconds; source unchanged:', before == after)
if os.environ.get('BATON_04E_SUMMARY'):
    path = Path(os.environ['BATON_04E_SUMMARY'])
    path.write_text(json.dumps(ledger, indent=2) + '\n')
    path.with_suffix('.source.json').write_text(json.dumps(before, indent=2) + '\n')
    path.with_suffix('.source-after.json').write_text(json.dumps(after, indent=2) + '\n')
raise SystemExit(0 if status == 0 and ledger['ok'] and before == after else 1)
CHECK
