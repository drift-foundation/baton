#!/bin/sh
# Status snapshots: real stores, deterministic engine/provider boundaries.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD:$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
if [ -w /scratch ]; then
    export TMPDIR="${TMPDIR:-/scratch}"
    export BATON_V12_DISK_ROOT="${BATON_V12_DISK_ROOT:-${TMPDIR:-/scratch}}"
fi
exec python3 -B - <<'CHECK'
from concurrent.futures import ThreadPoolExecutor
import importlib.metadata
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from tools import parallel_test, source_identity

names = ['tests.job_manager.test_status_snapshot',
         'tests.job_manager.test_status',
         'tests.job_manager.test_sweep.AFailureToRecordTheREASONIsNotASuccess',
         'tests.job_manager.test_admission_drain.JobBetweenPhases.test_ordinary_review_correction_and_internal_integration_during_drain',
         'tests.integration.test_managed_storage.NeitherReaderAnswersADoubleRepresentation',
         'tests.job_manager.test_native_stop_restart.NativeStopRestart.test_cancellation_stops_exact_runtime_before_expiry_without_releasing_hold',
         'tests.job_manager.test_admission_drain.RequestAcceptance.test_nominated_same_job_recovery_uses_no_new_permit',
         'tests.job_manager.test_retained_recovery_execution.OneApprovedRecoveryVerifiesTheRetainedBytesAndReachesReview.test_the_gate_opens_only_on_the_handoff_and_the_tick_then_admits',
         'tests.integration.test_managed_storage.ThePreparationIsAdoptedFromWhatItCollected.test_the_collected_preparation_is_adopted_end_to_end',
         'tests.tools.test_job_task_delivery.ARestartAdoptsTheDeliveredAttempt.test_a_crash_at_the_boundary_resumes_delivered',
         'tests.tools.test_job_viewer.TheRealObservationReaderReachesTheView.test_the_view_renders_the_real_model_free_completion',
         'tests.tools.test_owner_commented_closure.OwnerCommentedClosure.test_field_failure_replay_restart_archive_restore_and_detail',
         'tests.tools.test_stage_execution.OrdinaryTerminalLifecycle.test_fresh_process_observes_owned_completion_after_serving_closes',
         'tests.tools.test_job_observation',
         'tests.tools.test_job_tui',
         'tests.tools.test_offline_job_status.OfflineJobStatus.test_stopped_instance_reads_durable_jobs_without_execution']
plans = [[test.id() for test in parallel_test.iterate(unittest.TestLoader().loadTestsFromName(name))]
         for name in names]
ids = sum(plans, [])
if len(ids) != len(set(ids)) or not ids:
    raise SystemExit('status-snapshot requires unique collected cases')
root = Path.cwd().parents[1]
before = source_identity.identity(str(root), ['v12'], parallel_test.consumed_inputs())
started = time.monotonic()
print('[status-snapshot] Python', sys.version.split()[0], 'jsonschema',
      importlib.metadata.version('jsonschema'), 'workers 2', flush=True)
with tempfile.TemporaryDirectory(prefix='status-snapshot-') as directory:
    def run(item):
        number, selected = item
        plan, report = Path(directory, f'{number}.plan.json'), Path(directory, f'{number}.report.json')
        plan.write_text(json.dumps(dict(ids=selected, report=str(report))))
        done = subprocess.run([sys.executable, '-B', 'tools/parallel_test.py', 'run-shard', str(plan)],
                              capture_output=True, text=True, timeout=600)
        if not report.exists():
            raise RuntimeError(f'shard {number} exited {done.returncode}: {done.stderr}')
        result = json.loads(report.read_text())
        result['label'] = names[number]
        return result
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, enumerate(plans)))
ledger = parallel_test.account(ids, results)
ledger.update(seconds=time.monotonic() - started, interpreter=sys.executable,
              groups=['job_manager', 'tools-pure', 'authority', 'manager-pure', 'integration'], workers=2,
              source_before=before,
              source_after=source_identity.identity(str(root), ['v12'], parallel_test.consumed_inputs()))
if ledger['source_before'] != ledger['source_after']:
    ledger['ok'] = False
    print('SOURCE DRIFT', file=sys.stderr)
for result in results:
    for failure in result['failures'] + result['errors']:
        print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print('[status-snapshot] elapsed', round(ledger['seconds'], 3), 'seconds')
if os.environ.get('BATON_STATUS_SNAPSHOT_SUMMARY'):
    Path(os.environ['BATON_STATUS_SNAPSHOT_SUMMARY']).write_text(json.dumps(ledger, indent=2) + '\n')
raise SystemExit(0 if ledger['ok'] else 1)
CHECK
