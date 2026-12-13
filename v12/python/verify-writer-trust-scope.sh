#!/bin/sh
# Deterministic writer-trust projections; no live instance, engine or provider.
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

names = [
    'tests.manager.test_stopped_settlement.TrustScopedWriterProof.test_conventional_context_alias_requires_physical_match_to_primary_pin',
    'tests.manager.test_stopped_settlement.TrustScopedWriterProof.test_bind_aliases_both_directions_missing_tails_and_readonly',
    'tests.manager.test_stopped_settlement.TrustScopedWriterProof.test_socket_exposure_readonly_parent_and_alias_hold',
    'tests.manager.test_stopped_settlement.TrustScopedWriterProof.test_unlabelled_denied_ancestry_classifies_but_baton_never_exempts',
    'tests.manager.test_stopped_settlement.TrustScopedWriterProof.test_volume_devices_not_names_and_inconsistent_options_hold',
    'tests.manager.test_stopped_settlement.TrustScopedWriterProof.test_unrelated_running_and_stopped_named_and_anonymous_volumes_are_skipped',
    'tests.manager.test_stopped_settlement.TrustScopedWriterProof.test_unrelated_bind_skips_filesystem_qualification_but_owned_mounts_do_not',
    'tests.manager.test_stopped_settlement.TrustScopedWriterProof.test_baton_volume_labels_prevent_skip_even_on_unlabelled_container',
    'tests.manager.test_stopped_settlement.TrustScopedWriterProof.test_unlabelled_mounts_of_other_managed_roots_still_refuse',
    'tests.manager.test_stopped_settlement.TrustScopedWriterProof.test_unlabelled_volume_unknown_or_unreadable_inspect_still_refuses',
    'tests.manager.test_stopped_settlement.TrustScopedWriterProof.test_changed_metadata_partial_inventory_and_unknown_access_hold',
    'tests.manager.test_stopped_settlement.TrustScopedWriterProof.test_changed_manifest_and_unconfigured_instance_roots_hold',
    'tests.manager.test_stopped_settlement.TrustScopedWriterProof.test_access_acl_mask_and_unknown_account_are_not_group_names',
    'tests.manager.test_stopped_settlement.TrustScopedWriterProof.test_ancestry_checks_root_every_component_acl_and_first_denied_stat',
    'tests.manager.test_stopped_settlement.LinuxSocketTrust.test_glibc_initgroups_omits_primary_gid_and_still_observes',
    'tests.manager.test_stopped_settlement.LinuxSocketTrust.test_docker_netns_nsfs_mount_still_observes',
    'tests.manager.test_stopped_settlement.LinuxSocketTrust.test_nsfs_root_is_only_accepted_for_nsfs_and_valid_identity',
    'tests.manager.test_stopped_settlement.LinuxSocketTrust.test_unpinned_process_disappearing_during_scan_is_harmless',
    'tests.manager.test_stopped_settlement.LinuxSocketTrust.test_pinned_process_missing_or_scan_permission_failure_holds',
    'tests.manager.test_stopped_settlement.LinuxSocketTrust.test_complete_local_accounts_effective_memberships_and_unix_listener',
    'tests.manager.test_stopped_settlement.LinuxSocketTrust.test_untrusted_primary_supplementary_and_retained_process_memberships_hold',
    'tests.manager.test_stopped_settlement.LinuxSocketTrust.test_tcp_extra_endpoint_nss_partial_and_context_override_hold',
    'tests.manager.test_stopped_settlement.LinuxSocketTrust.test_unresolved_numeric_acl_wrong_mode_and_rootless_daemon_hold',
    'tests.manager.test_stopped_settlement.LinuxSocketTrust.test_service_projection_must_corroborate_pins',
    'tests.manager.test_stopped_settlement.LinuxSocketTrust.test_two_pinned_endpoints_both_require_live_listeners',
    'tests.manager.test_stopped_settlement.LinuxSocketTrust.test_unrelated_tcp_is_not_falsely_attributed_to_daemon',
    'tests.manager.test_stopped_settlement.LinuxSocketTrust.test_observed_engine_tcp_and_incomplete_process_status_hold',
    'tests.manager.test_stopped_settlement.LinuxSocketTrust.test_unavailable_projection_and_duplicate_fields_hold',
    'tests.manager.test_stopped_settlement.LinuxSocketTrust.test_repeated_socket_unit_listen_fields_are_all_accounted',
    'tests.manager.test_stopped_settlement.LinuxSocketTrust.test_stock_systemd_layout_and_local_dynamic_accounts_pass',
    'tests.manager.test_stopped_settlement.LinuxSocketTrust.test_runtime_prefix_never_exempts_configured_api',
    'tests.manager.test_stopped_settlement.LinuxSocketTrust.test_context_missing_different_translated_or_changed_holds',
    'tests.manager.test_stopped_settlement.LinuxSocketTrust.test_systemd_effective_lookup_incomplete_or_untrusted_holds',
    'tests.manager.test_stopped_settlement.LinuxSocketTrust.test_endpoint_alias_requires_physical_correspondence',
]
identity = source_identity.identity(str(Path.cwd().parents[1]), ['v12'], parallel_test.consumed_inputs())
if os.environ.get('BATON_WRITER_TRUST_SCOPE_SUMMARY'):
    Path(os.environ['BATON_WRITER_TRUST_SCOPE_SUMMARY'] + '.source.json').write_text(json.dumps(identity, indent=2) + '\n')
print('[writer-trust-scope] source', identity['head'], identity['content_digest'], 'workers=1 uid=' + str(os.getuid()), flush=True)
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
print("[writer-trust-scope] Python", sys.version.split()[0], "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="writer-trust-scope-check-", dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "writer-trust-scope-commit"
ledger = parallel_test.account(ids, [result])
ledger["seconds"] = time.monotonic() - started
ledger["interpreter"] = sys.executable
ledger["groups"] = ["manager-pure"]
ledger["workers"] = 1
ledger["command"] = "sh v12/python/verify-writer-trust-scope.sh"
after = source_identity.identity(str(Path.cwd().parents[1]), ['v12'], parallel_test.consumed_inputs())
if os.environ.get('BATON_WRITER_TRUST_SCOPE_SUMMARY'):
    Path(os.environ['BATON_WRITER_TRUST_SCOPE_SUMMARY'] + '.source-after.json').write_text(json.dumps(after, indent=2) + '\n')
if identity != after:
    print('SOURCE DRIFT', file=sys.stderr)
    status = 1
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[writer-trust-scope] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_WRITER_TRUST_SCOPE_SUMMARY"):
    Path(os.environ["BATON_WRITER_TRUST_SCOPE_SUMMARY"]).write_text(json.dumps(ledger, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
