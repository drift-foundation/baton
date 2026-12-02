# Project pool selection candidate

New ordinary creation and parked-Work nomination persist `project_pool: true`
only when the request omits an implementation worker and has a frozen project
source. The retained admission snapshot is authoritative; bootstrap preserves the
binding and rejects reinterpretation. Dispatch validates the binding against that
snapshot before reservation. `source_worker_id` remains a configuration anchor,
not an execution pin for these new Jobs. Eligible role profiles are frozen;
conflicting bytes for the same profile name still refuse.

Existing explicit pins and historical bindings without the new record remain
restricted. Existing exact worker assignments survive corrections and restart.
Authenticated, safely settled reassignment may change the executor while retaining
the project source. Per-worker reservations, review independence, provider
diversity and recovery-required capacity remain with the existing scheduler.
The owner clarification at inbox sequence 7082 is reflected in DESIGN: sibling
workers may share a subscription, but exact worker IDs and contexts stay distinct.
No live pool reconfiguration, provider qualification, installation or engine run
was performed. `just setup` prepared only the private test interpreter.

Verification uses fake engines/providers at normal product boundaries and real
isolated Git fixtures. New coverage exercises ordinary unpinned creation,
nomination onto the idle worker, all-busy waiting, restart, recovery holds,
exact-source/private-line isolation, historical ambiguity, eligible profiles,
owner reassignment, concurrent serving admission with a shared subscription,
and simulated provider turns on both assigned unpinned workers. Existing tests
retain correction, provider diversity and independent-review coverage.

Affected logical groups: tools-pure and job_manager. No new test modules or
registry changes. The old omitted-worker refusal test now expects successful pool
creation; the shared-subscription concurrency test now submits unpinned Jobs.
No defect coverage or required skips were removed.

Evidence:
- `focused.log`, `summary.json`, `source-before.json`, `source-after.json`: final
  required sticky-assignment and project-source-scaling modules, including the
  added simulated-provider assertions. Exact counts and measured duration are in
  the summary.
- `broader-check/`: 348 collected/executed/passed, zero skips/errors, 83.734 seconds
  reported by unittest (84.038 seconds wall). Includes creation ports, serving
  creation, job-manager creation, bootstrap and nomination. This preceded the
  final four-line test strengthening; production bytes did not change afterward.
- `initial-environment-failure/`: first broader check; 16 fixture setup errors
  from read-only `/var/tmp`. Corrected by using the fixtures' supported
  `BATON_V12_STACK_TEST_ROOT=/scratch`, with no test weakening or product change.

The summaries independently collect unittest IDs and compare them to successful
runner totals. These are focused `just test-one` runs, not full `test-group`
accounting or full-suite evidence. Source manifests bind HEAD plus all modified
source/test/design files; evidence files generated afterward are not in that
manifest. No live-provider coverage is claimed.

Reproduce from `v12/` with `TMPDIR=/scratch BATON_V12_VENV=/scratch/venv`:

```
just setup
just test-one tests.tools.test_sticky_worker_assignment tests.tools.test_project_source_scaling
```

For the broader selection recorded in its summary, also set
`BATON_V12_STACK_TEST_ROOT=/scratch`. All test roots are outside the checkout.
The initial focused development run also caught ambiguous same-name profile
bytes being admitted; the existing refusal coverage exposed it and the final
candidate preserves that refusal. No unresolved blocker remains.
