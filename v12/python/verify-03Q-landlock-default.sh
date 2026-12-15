#!/bin/sh
# 03Q: verification isolation default-on, documented opt-out, mediated process
# accounting and credential-unreadability proofs. Plain python3 -B with
# deterministic fixtures; no frozen build, live provider, whole group or scans
# run (owner ruling 2026-12-13: the owner runs full groups at integration).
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
from tools import parallel_test, source_identity

# Individual IDs only; no whole group or slow end-to-end class.
names = ['tests.tools.test_failure_cause.FailureCause.test_isolation_is_the_default_and_only_off_disables_it',
         'tests.tools.test_failure_cause.FailureCause.test_explicit_isolation_opt_out_withholds_output_but_names_the_cause',
         'tests.tools.test_failure_cause.FailureCause.test_denied_process_accounting_is_mediated_not_granted',
         'tests.tools.test_failure_cause.FailureCause.test_nested_verification_adopts_the_delivered_reader',
         'tests.tools.test_failure_cause.FailureCause.test_without_a_reader_denied_accounting_stays_unknown',
         'tests.tools.test_failure_cause.FailureCause.test_reader_binds_despite_an_overlong_tmpdir',
         'tests.tools.test_failure_cause.FailureCause.test_verifier_cannot_read_credentials_or_parent_process',
         'tests.tools.test_failure_cause.FailureCause.test_everything_but_credentials_is_readable',
         'tests.manager.test_maintenance.TheDoubleRunsTheProgramAsTheDeclaredIdentity.test_the_sg_proof_is_skipped_only_inside_the_verification_boundary',
         'tests.tools.test_failure_cause.FailureCause.test_ancestor_pinning_needs_no_directory_listing',
         'tests.tools.test_failure_cause.FailureCause.test_pty_and_disk_probe_in_verifier_and_descendant',
         'tests.tools.test_failure_cause.FailureCause.test_given_disk_root_is_usable_and_credentials_stay_denied',
         'tests.tools.test_failure_cause.FailureCause.test_adapter_declares_the_given_disk_root_names',
         'tests.tools.test_failure_cause.FailureCause.test_selected_provider_home_never_becomes_verifier_home',
         'tests.tools.test_failure_cause.FailureCause.test_denied_read_names_enforced_boundary_everywhere',
         'tests.tools.test_failure_cause.FailureCause.test_codex_verification_shares_the_default_on_boundary',
         'tests.tools.test_failure_cause.FailureCause.test_confined_command_supervisor_sees_only_its_own_descendants',
         'tests.tools.test_failure_cause.FailureCause.test_the_granted_mount_table_stays_pinned_for_the_boundary',
         'tests.job_manager.test_publication_recovery_execution.TheReviewersRequiredVerificationIsSupervisedAndBounded.test_a_background_command_left_by_a_finished_one_is_ended',
         'tests.tools.test_parallel_runner.AnInterruptLeavesNothingBehind.test_it_reaps_its_shards_descendants_and_removes_its_result_root',
         'tests.tools.test_broker_root.TwoInstancesOneRoot.test_two_instances_rotate_once_and_neither_presents_a_spent_token',
         'tests.tools.test_broker_root.TwoInstancesOneRootCodex.test_two_instances_rotate_once_and_neither_presents_a_spent_token',
         'tests.tools.test_stack.UnknownOwnership.test_the_proc_read_itself_tells_denial_from_absence']
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
repo = Path.cwd().parents[1]
before = source_identity.identity(str(repo), ['v12'], parallel_test.consumed_inputs())
print('[03q-landlock-default] Python', sys.version.split()[0], 'jsonschema', importlib.metadata.version('jsonschema'), flush=True)
print('[03q-landlock-default] workers=1; deterministic engine/provider fixtures; no live services', flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix='03q-landlock-', dir=os.environ.get('TMPDIR') or ('/scratch' if Path('/scratch').is_dir() else None)) as directory:
    plan, report = Path(directory, 'plan.json'), Path(directory, 'report.json')
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result['label'] = '03q-landlock-default'
ledger = parallel_test.account(ids, [result])
ledger['seconds'] = time.monotonic() - started
ledger['interpreter'] = sys.executable
ledger['groups'] = ['tools-pure']
ledger['workers'] = 1
ledger['command'] = 'sh v12/python/verify-03Q-landlock-default.sh'
ledger['source_before'] = before
ledger['source_after'] = source_identity.identity(str(repo), ['v12'], parallel_test.consumed_inputs())
if ledger['source_after'] != before:
    ledger['ok'] = False
    print('SOURCE DRIFT', file=sys.stderr)
for failure in result['failures'] + result['errors']:
    print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print('[03q-landlock-default] elapsed', round(ledger['seconds'], 3), 'seconds')
if os.environ.get('BATON_03Q_SUMMARY'):
    Path(os.environ['BATON_03Q_SUMMARY']).write_text(json.dumps(ledger, indent=2) + '\n')
raise SystemExit(0 if status == 0 and ledger['ok'] else 1)
CHECK
