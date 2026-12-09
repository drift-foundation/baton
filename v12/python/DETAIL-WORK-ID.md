# Work ID in detail headers

Work 009 reuses the existing Job 734 header behavior: the stable three-character
operator reference precedes the title in both parked Work and nominated Job
detail. Right-side truncation preserves that reference on narrow terminals.
Archive filtering uses the same identity as the index. Canonical Work IDs and
Job UUIDs remain separate identities; the viewer does not allocate references
for old snapshots that lack one.

No renderer or shared observation change is needed. The existing
`tests.tools.test_stable_work_id` module (registered in `tools-pure`) now checks
long-title detail headers at 60 (the supported minimum), 80 and 200 columns while parked, after
real nomination, and under both archived/all filters. Archive filtering uses a
snapshot fixture; the module also retains real-store archive, legacy upgrade,
restart, alias and publisher coverage. No live provider or field instance runs.

From the repository root, run:

```sh
sh v12/python/verify-detail-work-id.sh
```

The portable gate uses ambient `python3`, installed dependencies and two workers;
it needs no prepared venv. It runs the complete touched module, accounts every
collected test and rejects skips, errors, missing tests and source drift. Set
`BATON_DETAIL_WORK_ID_SUMMARY` to save its JSON ledger, including interpreter,
worker count, duration and before/after source identity. Retain the console log
with it. Prepared-interpreter module verification can use the same module list;
no whole-group run is needed for this test-only change.
