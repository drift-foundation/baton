# Disposable retained-recovery Docker qualification

This is a host-operator procedure, separate from field retry and deployment.
Owner ruling 32722 assigns the historical export, pinned image, enforced storage
and actual Docker execution to the host. The implementation's deterministic
fixtures do not qualify a Docker daemon or the field candidate. Before release,
post the actual outcome and durable evidence locator to this Job's main thread.
A failed or incomplete qualification is evidence, not release acceptance.

## Inputs and preparation

Use the reviewed implementation checkout and its prepared Python interpreter.
Provide a read-only historical export for Job
`b8b60795-f83a-4852-8cf6-320b395d23f4`, producer
`attempt-ac1425164c3317f427e45243cc5593f6d416c070151ae60d8ae1f496f2e5f44d`.
It must include frozen proposal custody and genuine Git transport, original `/2`
task bytes, assignment/writer/checkpoint, original failed verification and owner
approval. Retain the accepted base objects separately, read-only. Do not recreate
historical records from the hashes printed below or change the old task to `/4`.

On an isolated disposable export, use the existing `recovery-item` and
`recovery-decide` admission operations with the exported authorization and
settlement evidence. Bind the exact correction below and the declared `/2`
recovery context (Docker `private-verifier/1`, candidate cwd, empty environment,
OCI image selector). Use a distinct qualification decision and fresh verifier
attempt. Preserve historical approval; any qualification-specific approval and
limits are separate records. Do not run a scheduler, implementation, reviewer
provider or field recovery as part of this qualification command.

The host supplies a trusted `module:factory` context manager, following the
existing explicit deployment-capability pattern. It receives keyword arguments
`configuration`, `root`, `socket_path`; it yields exactly the relevant handles:

- `jobs`: the disposable `JobStore` containing the supported admitted recovery;
- `seam`: `tools.recovery_execution.VerificationSeam`, with that export's control
  store, current clocks, private recovery workspace and `ManagedCommandRunner`;
- `provisioner`: the same enforced-storage capability passed to
  `tools.private_verifier_storage.compose` for source and runtime storage.

The factory closes its handles on exit. It must never connect to live stores,
import by writing database rows, create owner receipts, patch clocks to bypass
expiry, supply test doubles, or rewrite the original failure. Its configuration
names the export, base object source, immutable toolchain pins, admitted limits,
non-root uid/gid and enforced quota provisioner. The source `admission_for`
callback supplies the original task bytes and producer bindings; the
`retained_request_for` callback supplies the fresh admitted request. Compose
with the actual `DockerAPI(socket_path)` and the actual source/storage/resource
owners. The factory must restrict mutable roots (including runtime roots) to the
selected disposable root. All quota and mount setup belongs to the host
provisioner, which must query enforcement, never substitute free-space checks.
Retain the factory/configuration identity with the evidence.

This is an explicit site adapter input, not a bundled field-export importer.
Export preparation uses the operator's supported backup/export procedures; this
command does not migrate or repair a live store. If those procedures cannot
supply an admitted disposable recovery, report that limitation before executing.

Preload the approved immutable verifier image containing the verifier entry
points, Python, `just` and the pinned offline dependencies. Use executable,
nodev,nosuid disk storage with enforced source and execution quotas. No image
build, pull, package download or ambient Docker endpoint is performed by this
entry. The image must be inspectable by its `sha256:` ID on the selected daemon.

## Command

Set the operator inputs below to absolute paths or explicit identities; no
values are inferred. Keep the report and the service's bulky stream/journal
artifacts outside the proposal and source checkout.

```sh
cd /path/to/reviewed/baton/v12/python
PREPARED="$(python3 -m tools.environment interpreter)"
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src "$PREPARED" -m tools.qualify_retained_recovery \
  --factory "$QUALIFICATION_FACTORY" \
  --configuration "$QUALIFICATION_CONFIGURATION" \
  --disposable-root "$QUALIFICATION_ROOT" \
  --docker-socket "$QUALIFICATION_DOCKER_SOCKET" \
  --decision-id "$QUALIFICATION_DECISION" \
  --job b8b60795-f83a-4852-8cf6-320b395d23f4 \
  --producer attempt-ac1425164c3317f427e45243cc5593f6d416c070151ae60d8ae1f496f2e5f44d \
  --base 339a02f8d6e758b83b3bffa418efe881ea2da9cf \
  --head 878d640f881b0d019a785a2ae406c1a3752297c1 \
  --candidate-digest sha256:cca87b4ccab52b53b44ff429a2a282d1cf11a058706f4001d9e6457895c8d443 \
  --image "$QUALIFICATION_IMAGE_ID" \
  --approved-command '["sh","-ec","cd v12 && just test-one tests.tools.test_design_approval tests.tools.test_sticky_worker_assignment"]' \
  --report "$QUALIFICATION_REPORT"
```

The runner checks the selected historical candidate, approval, image and concrete
Docker composition before execution. It requires no pre-existing managed source
record for the producer. Ordinary preparation proves frozen custody, task digest,
base/head and bundle prerequisites; storage checks enforce the provisioner's
quota and mount requirements. It materializes and executes via the existing
retained-recovery entries, replays the execution entry, and creates a review
handoff only on a verified pass. It does not accept a review or release anything.

The report binds the fresh verification attempt, exact request, daemon-observed
result, immutable image, candidate and preserved failure/decision digest. Exit
0 means this qualification command observed a verified pass; exit 1 means a
failed command or exception. An exception writes an `incomplete` report; inspect
the retained service journal for the exact phase and runtime. Never retry an
uncertain effect using a new decision. To reconcile the same operation, reuse
the same disposable state/decision and choose a new report path; existing reports
are never overwritten. The production service owns cessation and replay.

Retain the report, input/factory/configuration digests, source identity, Docker
inspection, quota enforcement evidence, bounded command streams and original
historical export. Record measured duration and test counts from the approved
command (it is `test-one`, so do not call it an accounted group run). Post the
fresh verifier attempt, actual passed/failed/incomplete outcome and evidence
locator before release. Independent review of the proposal remains required;
field retry, owner acceptance, integration and deployment remain separate.
