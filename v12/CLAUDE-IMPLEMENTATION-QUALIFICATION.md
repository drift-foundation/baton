# Claude implementation capacity qualification

This qualification prepares an additional Claude implementation worker through
existing pool composition and dispatch. It does not activate a field worker or
change the existing reviewer. The captured objective is distinct implementation
capacity with separate identity, context and checkout, compatible installed
source, independent review choices, disposable dispatch evidence and a rollback
path. Field activation remains an explicit owner selection.

## Reproducible disposable evidence

The focused class is
`tests.manager.test_claude_agent.ClaudeImplementationCapacity`, in the existing
`manager-pure` group and parallel execution registry. It covers:

- `pool.compose` writes a distinct `impl-claude` worker without changing the
  deployment; `pool.admit` adds it while preserving every existing worker,
  including the reviewer. Principals, nominated sources and launch homes differ.
- Ordinary Job creation selects that worker; exact creation replay and the
  normal `stage_execution.operations_from` / scheduler sweep produce exactly
  one implementation launch. Its actual delivered home record binds the new
  worker and Job; other workers' homes are neither reused nor created.
- The installed-worker qualifier reads synthetic images assembled from this
  checkout's Dockerfile COPY instructions, validates Claude's entrypoint and
  compares installed bytes with source. The same image works for distinct
  implementation and review identities; changed adapter bytes refuse.
- The real Claude adapter, worker exchange, candidate publication and review
  owners execute with a deterministic provider. Implementation and review have
  different principals, assignments, worker IDs and actual HOME paths. Both
  role labels and attribution are checked through the normal owners.
- With a Claude producer, the scheduler prefers an eligible Codex reviewer,
  permits a distinct Claude reviewer when cross-provider review is only
  preferred and Codex is busy, and waits when cross-provider review is required.

These are complementary boundary tests, not one live end-to-end execution.
The installed-dispatch fixture has synthetic repository contents and a simulated
engine/checkpoint profile. The adapter fixture uses disposable real Git
repositories and simulated provider/credential mounts. The image qualifier uses
a scripted engine and never starts an image. No real credential, provider,
Docker daemon, installed field source or production context is qualified.
Same-provider independence means separate principal/runtime/context, not a
claim that two subscriptions are different providers.

Run from `v12/` with disk-backed scratch outside the checkout:

```sh
export TMPDIR=/scratch BATON_V12_VENV=/scratch/venv
umask 022
just setup
just test-one tests.manager.test_claude_agent tests.manager.test_claude_context
just test-one tests.tools.test_parallel_runner.TheRealRegistryDescribesTheRealTree tests.tools.test_parallel_runner.TheDeclaredInputsCoverWhatTheTestsRead
```

The registry checks belong to `tools-pure`. No full suite, engine group or live
provider run is selected. The adapter fixture suppresses an ambient native Job
inbox because its standalone test tasks have no inbox delivery; this preserves
the existing prompt expectation rather than accepting unrelated Job text.

## Field preparation and compatibility

Before selecting activation, retain the exact installed runtime identity,
worker image IDs, CLI build, deployment and installation inputs, pool generation,
active Jobs/attempts, role assignments, source heads and context locators. Preserve
the existing reviewer entry and routing. Use an owner-selected new participant
and worker ID; never repurpose the review identity or its provider home.

Compose with the installed command and explicit deployment operands. Below,
`STACK` is the installed executable, `DEPLOYMENT` its absolute configuration,
and the remaining variables are recorded operator selections. `TASK` and
`RECORD` are the installed task and repository-relative record accepted by the
composer; `SOURCE` is the checkout the selected image was built from. Use the
same coherent image/build/model/network provenance throughout qualification.
A profile name already certified with different contents will refuse; an image
reference alone is not compatibility evidence.

```sh
"$STACK" pool compose-worker --deployment "$DEPLOYMENT" \
  --worker-id "$NEW_WORKER" --participant "$NEW_PARTICIPANT" \
  --role implementation --provider claude \
  --image-reference "$IMAGE_REFERENCE" --image-digest "$IMAGE_ID" \
  --cli-build "$CLI_BUILD" --requested-model "$MODEL" \
  --reported-identity "$REPORTED_MODEL" --network "$NETWORK" \
  --credential-sources "$CREDENTIAL_REGISTRY" \
  --credential "claude=operator-file:$CREDENTIAL_REFERENCE" \
  --workspace-group "$WORKSPACE_GROUP" --task-document "$TASK" \
  --record "$RECORD" --checkout "$SOURCE" \
  --template baton.v12.job-template.implementation-review/3 \
  --verifier-layout "$SOURCE/v12/worker/verifier-layout-marker.json" \
  --into "$CANDIDATE_WORKER"
```

Expected result: one fresh candidate document, no Job, no launch and no pool
mutation. Read its derived nominated-source and launch paths. The existing
installer provisions independent sources and prerequisites; `pool add-worker`
does not clone a source or add an Authority route handler. Establish those
prerequisites through the supported installation/Authority owners before
admission. A linked worktree, shared writable checkout or reused home does not
satisfy isolation. Retained provider homes are keyed by Authority, Job and
worker; a common storage parent is not a shared mutable home.

Measure every configured image against the exact selected source using the
prepared interpreter from that source's `v12/python` directory:

```sh
PYTHONPATH=src:. "$PREPARED_PYTHON" -m tools.installed_worker \
  --deployment "$QUALIFICATION_DEPLOYMENT" --source "$SOURCE/v12" \
  --report "$QUALIFICATION_REPORT"
```

This requires separately selected engine access: it creates never-started,
network-disabled inspection containers and removes those exact containers.
Expect `QUALIFIED` for every worker and retain the JSON per-file digests.
It does not verify a field login, provider behavior or operating-system isolation.
Verify the installed host package as well as worker bytes; Claude's current
credential contract requires the manager and image to agree on the read-only
consumer mount and protected adjacent state. An old manager/image pair must
refuse, not fall back to a writable credential. Rehearse the chosen manifest,
source, homes and dispatch in a disposable instance before any field admission.

## Activation and rollback boundary

After owner selection, stop new admissions through the deployment's supported
service procedure, allow existing Jobs to reach safe boundaries, and retain
positive cessation/settlement evidence for affected attempts. A stopped manager
alone is not proof that its workers stopped. Preserve live assignments and
context; do not rewrite an admitted Job to consume a newly selected profile.
The deployment publication fence may refuse pool changes while serving.

Once prerequisites and the independently reviewed qualification are satisfied:

```sh
"$STACK" pool add-worker --deployment "$DEPLOYMENT" --worker "$CANDIDATE_WORKER"
```

Read back the whole configuration: exactly one added worker and the derived
pool generation may change. The next normal manager activation uses that pool;
it does not dispatch work merely because capacity was added. Select the new
implementation worker explicitly for a bounded canary Job on its registered
project/source. Preserve the captured Work objective when nominating it. Freeze
eligible review profiles and the intended provider-diversity policy at admission;
adding capacity does not broaden an older Job's review choices.

Rollback before admission is simply to retain the unused candidate and leave
the field configuration untouched. After admission, keep the new worker idle
and select the previously qualified implementation worker for new Jobs. Existing
Jobs retain their assignments. If an affected Job needs another worker, first
settle its exact attempt; the authenticated owner can then request:

```sh
"$STACK" manager reassign-worker --instance "$INSTANCE_SELECTOR" \
  --job "$JOB" --role implementation --worker "$PREVIOUS_WORKER" \
  --expected-worker "$NEW_WORKER" --operation "$REASSIGNMENT_OPERATION"
```

This may refuse if the old worker does not satisfy that Job's frozen profile,
source binding or other eligibility. Retain the hold and original evidence;
do not edit stores, reset context or pretend a different Job is a continuation.
No supported `pool remove-worker` verb is provided by this composer. Retiring
capacity or restoring an older deployment after new Jobs/generations exist
requires a separately reviewed operation; copying an old configuration over
current bindings is not a safe rollback. Preserve both runtime versions and
all retained state for recovery.

Outstanding field qualification: actual installed source/image equality,
provisioned participant/route and project/source eligibility, independent
checkout metadata, real UID/mount protections and current Claude credential
binding, real provider attribution, any selected context restoration, canary
review and safe coexistence with live Jobs. This candidate supplies deterministic
coverage and the preparation/rollback procedure, not those field observations.

## Recorded verification, 2026-12-02

Evidence is retained in [qualification/claude-implementation](qualification/claude-implementation/README.md).
The requested two-module run collected/executed/passed 403 tests in 87.441
seconds, with no skips, failures, errors or unrun cases. Registry/input checks
collected/executed/passed 8 tests in 3.488 seconds. The earlier two-module run
had one ambient-inbox fixture failure (402/403 passed); its log is retained.
These are focused `test-one` runs, with independent collection reconciled to
the verbose logs, not full-suite or `test-group --account` certification.
