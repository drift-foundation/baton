#!/bin/sh
# Focused pending owner question regressions; deterministic provider/engine.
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
import time
import unittest
from tools import parallel_test, source_identity

ids = [
    'tests.tools.test_job_main_thread.MainConversation.test_tui_reads_canonical_thread_without_writes_and_refreshes_owner_answer',
    'tests.tools.test_job_main_thread.MainConversation.test_case_1_legacy_main_and_stable_identity',
    'tests.tools.test_job_main_thread.MainConversation.test_case_2_notes_order_authors_and_no_scheduling_effect',
    'tests.tools.test_job_main_thread.MainConversation.test_case_3_reconstruct_scope_escalation',
    'tests.tools.test_job_main_thread.MainConversation.test_case_4_stopped_fresh_clients_default_cli_and_library',
    'tests.tools.test_job_main_thread.MainConversation.test_stopped_owner_can_replace_multiple_rulings_with_a_standing_answer',
    'tests.tools.test_job_main_thread.MainConversation.test_replacement_refuses_foreign_nonruling_and_missing_message_ids',
    'tests.tools.test_job_main_thread.MainConversation.test_ruling_retries_bind_body_and_replacement_ids_and_respect_exchange_size',
    'tests.tools.test_job_main_thread.MainConversation.test_case_5_status_json_and_tui_share_question_and_phase',
    'tests.tools.test_job_main_thread.MainConversation.test_03R_answered_continuation_remains_history_after_successor_finishes',
    'tests.tools.test_job_main_thread.MainConversation.test_03R_superseded_question_stays_history_after_later_attempt_finishes',
    'tests.tools.test_job_main_thread.MainConversation.test_03R_another_stages_successor_does_not_answer_current_question',
    'tests.tools.test_job_main_thread.MainConversation.test_cases_6_7_restart_same_job_exactly_once_and_conflict',
    'tests.tools.test_job_main_thread.MainConversation.test_case_8_target_one_request_and_refuse_wrong_job',
    'tests.tools.test_job_main_thread.MainConversation.test_empty_manual_job_also_has_one_implicit_main',
    'tests.tools.test_job_main_thread.MainConversation.test_legacy_hold_reentry_preserves_original_record',
    'tests.tools.test_job_main_thread.MainConversation.test_cancelled_job_keeps_answer_without_releasing_custody',
    'tests.tools.test_job_main_thread.MainConversation.test_status_uses_one_snapshot_when_answer_arrives_during_observation',
    'tests.tools.test_owner_phase_start.OwnerPhaseStart.test_03R_owner_start_retires_question_and_completed_attempts_do_not_revive_it',
]
loader = unittest.TestLoader()
collected = [test.id() for test in parallel_test.iterate(loader.loadTestsFromNames(ids))]
if loader.errors or collected != ids:
    raise SystemExit(f"gate collection failed: {loader.errors}; {collected}")
repo = str(Path.cwd().parents[1])
before = source_identity.identity(repo, ['v12'], parallel_test.consumed_inputs())
suite = parallel_test.Suite(Path.cwd(), parallel_test.PARALLEL_MODULES,
    parallel_test.SERIAL_MODULES, supervised=parallel_test.SUPERVISED_MODULES)
suite.check_registry()
suite.check_groups()
suite.check_collected_ids(ids)
run = parallel_test.Run(suite)
shards = parallel_test.partition(ids)
jobs = parallel_test.resolve_jobs(str(min(4, run.detected)), run.detected, len(shards))
print('[03R] Python', sys.version.split()[0], 'jsonschema', importlib.metadata.version('jsonschema'),
      'workers', jobs, 'focused IDs only', flush=True)
started = time.monotonic()
try:
    run.open_result_root()
    done = run.drive(parallel_test.shard_work(run, shards, '03R'), jobs, '03R')
    reports = sorted((parallel_test.harvest(item) for item in done), key=lambda one: one['label'])
finally:
    run.shutdown()
ledger = parallel_test.account(ids, reports)
for report in reports:
    for failure in report['failures'] + report['errors']:
        print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
after = source_identity.identity(repo, ['v12'], parallel_test.consumed_inputs())
ok = ledger['ok'] and before == after
result = dict(ok=ok, ledger=ledger, reports=reports,
    seconds=time.monotonic() - started, worker_count=jobs, interpreter=sys.executable,
    command='sh v12/python/verify-03R-pending-action.sh', groups=['tools-pure (focused IDs)'],
    environment=dict(python=sys.version, jsonschema=importlib.metadata.version('jsonschema'),
                     TMPDIR=os.environ.get('TMPDIR'), LD_PRELOAD=os.environ.get('LD_PRELOAD'),
                     provider='deterministic fixture', engine='simulated'), source_unchanged=before == after)
if os.environ.get('BATON_03R_SUMMARY'):
    destination = Path(os.environ['BATON_03R_SUMMARY'])
    destination.write_text(json.dumps(result, indent=2) + '\n')
    destination.with_suffix('.source.json').write_text(json.dumps(before, indent=2) + '\n')
    destination.with_suffix('.source-after.json').write_text(json.dumps(after, indent=2) + '\n')
print('[03R] pending-action regression:', 'OK' if ok else 'FAILED',
      'in', round(result['seconds'], 3), 'seconds', flush=True)
raise SystemExit(0 if ok else 1)
CHECK
