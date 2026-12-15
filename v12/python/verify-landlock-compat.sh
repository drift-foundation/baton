#!/bin/sh
# Failure diagnostics with deterministic providers; no engine or frozen build.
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
names = ['tests.tools.test_failure_cause.FailureCause.test_isolation_is_the_default_and_only_off_disables_it', 'tests.tools.test_failure_cause.FailureCause.test_denied_process_accounting_is_mediated_not_granted', 'tests.tools.test_failure_cause.FailureCause.test_nested_verification_adopts_the_delivered_reader', 'tests.tools.test_failure_cause.FailureCause.test_without_a_reader_denied_accounting_stays_unknown', 'tests.tools.test_failure_cause.FailureCause.test_explicit_isolation_opt_out_withholds_output_but_names_the_cause', 'tests.tools.test_failure_cause.FailureCause.test_field_tmpfs_environment_can_use_private_disk_scratch', 'tests.tools.test_failure_cause.FailureCause.test_ancestor_pinning_needs_no_directory_listing', 'tests.tools.test_failure_cause.FailureCause.test_pty_and_disk_probe_in_verifier_and_descendant', 'tests.tools.test_failure_cause.FailureCause.test_verifier_cannot_read_credentials_or_parent_process', 'tests.tools.test_failure_cause.FailureCause.test_selected_provider_home_never_becomes_verifier_home', 'tests.tools.test_failure_cause.FailureCause.test_gate_preserves_tmpdir_under_real_boundary', 'tests.tools.test_failure_cause.FailureCause.test_unavailable_isolation_refuses_without_running_task', 'tests.tools.test_failure_cause.FailureCause.test_failed_enforcement_and_overlapping_root_never_run_task', 'tests.tools.test_failure_cause.FailureCause.test_verifier_refuses_inherited_secret_environment']
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
repo = Path.cwd().parents[1]
before = source_identity.identity(str(repo), ['v12'], parallel_test.consumed_inputs())
print('[landlock-compat] Python', sys.version.split()[0], 'jsonschema', importlib.metadata.version('jsonschema'), flush=True)
print('[landlock-compat] workers=1; deterministic engine/provider fixtures; no live services', flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix='landlock-compat-', dir=os.environ.get('TMPDIR') or ('/scratch' if Path('/scratch').is_dir() else None)) as directory:
    plan, report = Path(directory, 'plan.json'), Path(directory, 'report.json')
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result['label'] = 'landlock-compat'
ledger = parallel_test.account(ids, [result])
ledger['seconds'] = time.monotonic() - started
ledger['interpreter'] = sys.executable
ledger['groups'] = ['tools-pure', 'manager-pure']
ledger['workers'] = 1
ledger['command'] = 'sh v12/python/verify-landlock-compat.sh'
ledger['source_before'] = before
ledger['source_after'] = source_identity.identity(str(repo), ['v12'], parallel_test.consumed_inputs())
if ledger['source_after'] != before:
    ledger['ok'] = False
    print('SOURCE DRIFT', file=sys.stderr)
for failure in result['failures'] + result['errors']:
    print(failure['id'], failure['trace'], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print('[landlock-compat] elapsed', round(ledger['seconds'], 3), 'seconds')
if os.environ.get('BATON_LANDLOCK_COMPAT_SUMMARY'):
    Path(os.environ['BATON_LANDLOCK_COMPAT_SUMMARY']).write_text(json.dumps(ledger, indent=2) + '\n')
raise SystemExit(0 if status == 0 and ledger['ok'] else 1)
CHECK
