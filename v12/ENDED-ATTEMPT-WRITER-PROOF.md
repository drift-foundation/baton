# Ended-attempt writer proof

Status: revised design for independent design review and explicit owner approval;
not approved for code or installation. Frozen product source:
`58ba27a787f095876b25ffc40f2e286afc128ab2`; input design candidate:
`00268fdb93c32fa3c13396377965ed94bacc4788`.
Scope: ended-attempt settlement and its use by owner-selected phase Start, within
`v12`. This delivery changes this document only. No engine, provider, installation,
permission or live field operation was performed. The field workaround is **not
retired** by this design.

## 1. Problem and evidence boundary

The task supplies this field observation: on **cc0208de, review episode 1**, the
exact reviewer container had been destroyed, but its allocation stayed reserved.
An unrelated Docker volume had root-owned ancestry that the manager could not
traverse. Writer exclusion was therefore uncertain. The owner temporarily granted
traversal rights to establish exclusion. These are supplied observations, not a
field transcript independently collected in this worker. No exact container ID,
full Job UUID, daemon version or ACL command is inferred from the short identifier.

The frozen source independently confirms the mechanism:

| Source (paths relative to `v12/`) | Confirmed behavior |
| --- | --- |
| `python/src/baton_v12/worker_manager/intake.py:6248`, `settle_ended_attempt` | Requires the exact ended runtime, original assignment, token and returned start submission; excludes surviving helpers; calls `prove_no_writable_mount` on the selected workspace's parent; records retained cleanup and returns the token before capacity release. |
| `python/src/baton_v12/worker_manager/oci.py:3729`, `OciAdapter.prove_no_writable_mount` | Inventories all containers, including stopped and foreign containers, and checks writable mounts against protected regions. An inspection failure or ambiguous mount refuses. |
| `python/src/baton_v12/worker_manager/oci.py:3781`, `_volume_regions` | Inspects local-volume backing, verifies the engine-root-derived mountpoint, then physically resolves it. A Docker path string is deliberately insufficient. |
| `python/src/baton_v12/worker_manager/answered_recovery.py:153`, `prospective_regions` | Resolves each existing component physically, including symlinks, and maps filesystem regions through mount information. Permission errors refuse. Missing tails are judged prospectively; they do not mean absence of possible writes. |
| `python/src/baton_v12/job_manager/owner_settlement.py`, `settle` | Standalone settlement journals intent, uses retained cleanup, validates returned token, ends the exact review attachment, and releases the selected allocation. Recovery-required allocations remain held. |
| `python/tools/owner_phase_start.py`, `_settle_prior` and `_start` | Owner Start settles this Job's ended reservations before a fresh phase admission; preserves stable request and assignment operands for replay. |
| `python/tests/tools/test_stage_execution.py`, `field_inventory`, `InventoryEngine`, volume alias cases | Existing simulated inventories cover exited containers, missing binds and local volumes, including inaccessible ancestry. Their historical field comments concern W386542; they are not independent evidence of cc0208de. |
| `python/tests/tools/test_owner_phase_start.py`, `OwnerPhaseStart`, `InstalledFieldShape` | Existing installed-surface fixtures exercise real stores/dispatch with simulated daemon/provider boundaries. They provide reuse points, not proof of the proposed installation. |

Thus inaccessible unrelated volume ancestry can prevent the source path from
reaching release. The supplied cc0208de allocation state is consistent with that
path. This audit does not establish its exact historical call sequence or claim a
new executed reproduction. Reproduction and correction evidence are planned below.

The refusal is safe under the frozen conservative rule. The proposed correction
is a trust-scoped classification of inaccessible administrator-controlled storage,
with checked engine-access preconditions and fresh proof at resource reuse.
Ignoring volumes, trusting path prefixes, running the whole manager as root, or
requesting ACL changes on every recovery does not fix that capability.

## 2. Required invariants and approval gate

Follow `DESIGN.md` DB-1–7, TOK-1–11, HOST-2–8, ART-7–9, REC-3/5/6,
standalone owner settlement, owner-directed Start and SEC-1–5. This is the explicit
ended-attempt recovery proof required by the November 30 settlement selection.
It does not introduce global writer discovery or an output scan into ordinary
confined-container completion. Output readability and acceptance remain separate.

Only positively confirmed absence under the proposed trust-scoped rule permits release. Keep exact authority, Work,
assignment generation, attempt, runtime, launch operation, token domain/generation,
owner and allocation bindings. Preserve standalone settlement without starting any
phase. Start remains a separate authenticated owner decision on the same Job and
candidate. Provider health, recovery-required capacity and credential policy stay
under their existing owners. No automatic provider retry, health clearing, reseed,
new budget, verdict or acceptance is selected.

The next milestone is independent review of these exact design bytes. Explicit
owner approval must then bind the reviewed design, implementation scope, supported
installation profile and verification scope before any code changes. A reviewer
answer alone is not owner approval. Implemented bytes require a separate independent
code review. Any approved normative change must be reflected in `DESIGN.md` before
implementation; this proposal itself changes no normative rule. The installation
profile below is an explicit approval operand, not an assumption about the field.

## 3. Revised proposal: trust-scoped proof in the existing manager

This section supersedes the privileged metadata service and sole-daemon-owner
proposal in `00268fdb`. No service, privileged resolver, new ACL, sudo rule,
helper container or dedicated daemon is proposed. The existing unprivileged host
manager and Docker adapter supply the evidence through their existing engine
access and bounded host metadata operations. Docker socket access is already
root-equivalent authority; calling the manager unprivileged describes its host
UID, not a restriction on that engine authority. Worker containers do not receive
that authority.

### 3.1 Meaning of absence and trust boundary

The proposed rule is **no surviving writer that an untrusted actor could
construct**, with explicit administrator-controlled classifications. `absent`
means confirmed absence under this rule, not physical inspection of every byte
of every root-only backing directory. `writer-present` means an observed writable
overlap, including a restartable stopped container. `unknown` means insufficient
or contradictory evidence. Only `absent` permits cleanup commitment and eventual
release. Every container is inventoried, regardless of state, label, owner or
restart policy; the rule never exempts a volume by name or exempts a whole engine.

SEC-1 trusts the kernel, engine and root-equivalent administrators. Agents cannot
create host mounts, use a Docker endpoint, alter launch labels or reach other
attempt roots. An invisible alias inside an exclusively root-controlled branch
requires administrator action. Traversing that branch with new privilege does
not protect against that trusted actor. Conversely, Baton-created lost launches,
retained stopped containers and wrongly derived mounts remain in scope: all
Baton-labelled containers must have every writable mount resolved. They cannot
use the administrator-controlled exception to hide a Baton defect.

The owner direction supplied with this phase accepts this trust-scoped rule as
the design direction. It narrows the normative meaning of writer exclusion; it
is not implementation approval. Before code, the owner must approve the reviewed
bytes and scope, the owning decision must preserve this supersession, and
`DESIGN.md` must state the rule, its deployment preconditions, reuse proof and
administrator-race limits. This native worker does not maintain host dossiers.

### 3.2 Installation profile and checked socket trust

The proposed first supported profile is local Linux Docker Engine with the
manager observing the host filesystem/mount namespace, known local storage and
ordinary local volumes (including classified bind and memory-only options).
Multiple Baton instances may share the daemon with disjoint managed roots and
independent stores. One active manager per instance remains required. Rootless,
remote/Desktop VM engines, plugin/network volumes and unqualified namespace
translations remain unsupported. Do not move the deployment to a dedicated daemon:
containers on another daemon can still bind the same host paths.

Installation adds a versioned, administrator-owned trust configuration and
preflight to the existing package, not filesystem traversal privilege. It pins
expected endpoint and engine identity, managed roots/instance identities, trusted
administrator identities and the supported host endpoint inventory. Preflight
runs at installation and is refreshed for each proof and each reuse admission.
It must verify and record:

- Unix socket owner, group, mode and effective access policy, including ACLs
  where present; supplementary and primary membership of the socket group
  (normally `docker`), compared with the configured trusted administrators.
  Unresolved identity lookup or an untrusted effective socket user fails closed.
  The trusted host manager account must be explicitly accounted for; a managed
  worker/run account is not trusted merely because it has a nologin shell.
- The manager's effective Docker context and endpoint agree with the installed
  endpoint. Reject environment/context overrides. Verify no TCP listener for any
  qualified daemon and no unaccounted daemon socket. Discoverable additional
  Unix endpoints must be inventoried, with the same access and container checks;
  inability to cover one means unknown, not ignoring its volumes.
- No container in these inventories has a daemon socket mounted, directly,
  through an alias or via a parent directory. Unknown mount resolution that
  could expose a socket fails this precondition. Worker launch construction must
  also reject socket mounts and `DOCKER_HOST`; do not inspect or retain full
  container environments to make this check. Verify the closed launch payload
  before dispatch and retain its safe policy outcome.

A client context alone cannot prove daemon listening configuration, and
`getent group docker` alone cannot prove effective socket access. Qualification
must establish a supported bounded observation method: effective daemon/service
listener configuration, host listener/socket metadata, configured socket locations
and account/access metadata, without broad filesystem traversal or secret reads.
Use projected metadata only; do not retain raw process arguments, environment,
service files or Docker inspect documents. If these observations are unavailable,
inconsistent or incomplete for the installed profile, return unknown. An
administrator-maintained endpoint manifest is a pinned trust assumption checked
against observable listeners, not an attestation that a hidden endpoint is
impossible. Endpoint discovery does not recursively search the host filesystem.
An undisclosed endpoint created by root is outside SEC-1's guarantee; an observed
extra endpoint cannot be dismissed on that basis.

The supplied review reports `baton-w339626` and `baton-w339626-v3` in `docker` on
the current host. No host inspection or account change occurred here. Their
removal is **pending host qualification**, not a completed prerequisite. The
owner must remove their root-equivalent access or explicitly classify them as
trusted administrators before qualification, and the qualification must verify
that effective access, including existing processes/sessions, matches the ruling.
No per-recovery account or ACL change is part of the mechanism.

### 3.3 Mount classification and safe evidence

The adapter derives protected roots from the exact selected attempt and governed
resources. Protect at least the existing workspace-parent conflict region plus
any governed worker home/review-line roots involved; never shrink the domain to
one output folder. Resolve and pin these roots physically. Inaccessible protected
roots are unknown and cannot receive an administrator-controlled exemption.

Inventory all containers, then read only the needed identity/label/mount
projection. Labels identify the Baton instance/attempt and launch, including
containers created before their reply was recorded. They are attribution, not
proof of authorization. Attribute by the existing `baton.v12.` contract and
installed instance mapping; do not silently invent an instance label the frozen
contract lacks. Incomplete or contradictory attribution is unknown when mounts
reach or may reach managed roots. Any unsupported attribution needed to apply an
exception is unknown. Check every writable mount as follows:

1. **Baton-labelled containers, any instance:** resolve all writable mount sources
   physically and compare to the selected protected regions. An inaccessible
   source is unknown, even if root-owned. An overlapping retained/stopped or
   lost-create container holds. Do not restrict inventory to recorded runtime IDs
   or the selected instance. Incomplete labels never make an overlapping mount
   harmless; known overlap holds, and uncertain attribution is recorded.
2. **Unlabelled containers:** physically resolve each accessible source using
   symlinks, nested/stacked bind identities, both containment directions and
   prospective missing tails. Observed overlap always holds. Path-prefix
   difference, missing source or read-only status of another mount is no proof
   of independence. Read-only mounts may be excluded only with typed access
   evidence; unknown flags hold.
3. **Untraversable ancestry:** for an unlabelled mount only, allow an
   administrator-controlled classification if every physical directory component
   from `/` through the first untraversable directory is root-owned and has no
   group/other write permission, and section 3.2 passes. Use `lstat` for each
   reachable component and the first untraversable component itself. Follow
   visible symlinks by resolving and checking their physical target ancestry;
   do not mistake symlink mode bits or a lexical prefix for directory authority.
   Check effective ACL permissions where supported; unknown ACL/mount semantics,
   non-root ownership, group/other writability, or inability to stat that first
   directory means unknown. Do not inspect descendants past it or infer their
   contents. Known overlap through already visible mount topology still holds.
4. **Local volumes:** inspect driver/options/backing for every used volume. A
   plain local volume with no options and a consistent engine-root-derived
   mountpoint may classify as administrator-controlled storage only under the
   qualified engine/access profile, for an unlabelled container and without
   contrary alias evidence. Resolve accessible backing and reject any observed
   overlap; root-inaccessible backing uses the ancestry rule above. Check source
   versus mountpoint consistency. A local volume with `device`/`o=bind` or
   `rbind` is judged by its device path using the same rules, never by the
   Docker volume name or data-root prefix. Memory-only options must all agree;
   unknown driver/options, conflicting tmpfs/bind declarations or ambiguous
   backing hold. Baton-labelled mounts still require full resolution.

The ordinary manager performs only metadata resolution for the selected roots
and inventory-derived source dependencies, with bounded depth/hops/time. No
recursive content scan, credential file read, permission repair or new arbitrary
path API is needed. Exhaustion, partial inventory, disappearing objects during
inspection and malformed evidence yield unknown; bounded observation retries
may resolve them, but no truncated result may become absence.

The typed observation binds installation/profile version, engine endpoints and
identities, manager observation session, operation, full Work/authority assignment
and generation, attempt/runtime/launch, token domain/generation/owner, allocation,
protected root identities and metadata revisions, observation interval and inventory
digest. Retain the socket/preflight result and each administrator-controlled
classification: safe container ID, volume name when applicable, classification
kind, depth and owner of the first untraversable component (or not applicable for
fully observed local storage). Do not expose unrelated paths, raw labels,
credentials, environment or raw engine errors. The trusted adapter supplies this
record; a worker JSON assertion or copied historical receipt cannot supply proof.

### 3.4 Concurrent launches, reuse and freshness limits

Use per-resource exclusion, not a daemon-wide in-process guard. Before any host
preparation or Docker create, atomically reserve the derived mount conflict domains
and reject overlap with another reserved allocation, outstanding token, launch
intent or retained resource hold. Resolve aliases before reservation and revalidate
root versions before effect. Concurrent overlapping admissions must not both pass
a read-then-create check. Include worker-scoped provider homes and review lines,
not only attempt output roots. A launch intent remains exclusionary across a lost
create reply; reconciliation uses creation-time labels and exact identity before
any replacement. The selected attempt's unresolved create/start submission holds
settlement even if one inventory is empty.

Existing exact authority claim generations supplement this resource fence; they
do not prove physical absence. All same-instance launch paths must use these
owners. Other Jobs with disjoint regions can launch throughout observation,
cleanup and capacity release. Other instances may progress concurrently with
separate stores and disjoint roots. Two independent instances governing the same
root violate installation exclusivity; a local reservation does not fence another
store. Qualification verifies the configured disjointness and accessible aliases;
root reconfiguration behind that check is a trusted-administrator action.

An admission inheriting any worker-scoped directory must reserve it, obtain a
**new** writer proof over all inherited regions, then check applicable custody
seals before preparation or launch. An old release receipt is never reuse
permission. Retained provider homes are included without reading credential
contents for writer proof; their existing policy, not an invented credential
snapshot/digest, controls retention. Review-line custody digests remain required.
Failed/unknown reuse proof holds admission without undoing the historical release.
After manager restart, re-prove an uncommitted admission under its exact reservation
and reconcile uncertain create effects instead of launching again.

Reobserve the exact selected runtime absent after retirement and immediately
before cleanup commitment; refresh inventory and relevant metadata and compare
versions. An observed reappearance, overlapping container, changed endpoint,
changed ancestry/root identity or unresolved engine effect invalidates the
uncommitted observation. Disjoint concurrent launches need not freeze the daemon:
inspect additions, reject incomplete evidence and establish that changes are
irrelevant to the protected domain before accepting a refreshed observation.
Manager restart, observation timeout or loss of exclusive instance/resource
ownership requires a fresh proof. A stored digest is evidence of an observation,
not a lease on Docker state.

**Administrator races outside the guarantee:** there is no enforceable fence on
root/Docker-group clients, host mount operations or daemon reconfiguration. An
administrator can add/remove a bind, create a container, replace a directory,
change permissions or expose another socket between any two checks, including
between final observation and cleanup commit, token return or launch. This is
outside the guarantee both before and after commit. Only a change actually seen
by a required observation can cause a refusal on that basis. Double scans do not
guarantee detection, and this design adds neither an authorization plugin nor a
continuous event monitor claiming such a guarantee. Autonomous restart of a
retained container does not evade inventory: its writable mounts count even
while stopped. Unexpected observed runtime reappearance always holds.

Re-proof at reuse detects a surviving observable overlap, not every transient
administrator action after release. A removed alias can leave altered bytes;
existing custody seals detect covered content changes. They do not prove absence
of past writes, cover every provider-home byte, or prevent changes after the
reuse observation. Do not promise that a pre-commit administrator mount always
invalidates proof or that every post-commit mount is caught on reuse.

### 3.5 Ordered settlement

Apply the owner-supplied deployed order: **fresh proof -> cleanup commit -> exact
token return -> end exact authority assignment/generation -> scheduler capacity
release**. Each step uses its existing owner and stable operation identity;
external engine/filesystem/account I/O stays outside DB transactions. Cleanup
commit conditionally rechecks original attempt, assignment/generation, launch,
operation and token identity. Authority ending must condition on the originally
selected assignment and generation, never whichever assignment is current later.
Keep review-attachment ending in its existing appropriate owner path; it is not
a substitute for authority assignment ending. Capacity release follows confirmed
exact authority ending and checks the exact allocation and remaining health gates.

The frozen checkout predates the deployed change identified in review as
`378a4326`. That object is unavailable here. The deployed order is a supplied
requirement, not a source-confirmed claim about this checkout. Before code,
rebase the implementation plan on the selected current source and verify the
actual authority-ending API and replay receipts. Do not reproduce or overwrite
the deployed fix from this stale baseline.

## 4. Settlement and interruption semantics

Standalone `manager settle-attempt` remains available without phase Start.
Authenticate the owner and bind exact Job/phase/episode/attempt and complete
assignment/token/allocation identity. Start may call the same lower settlement
owner but cannot make settlement itself choose a phase. Stores do not commit
atomically together; journal intent and recover each owner transition separately.

| Durable boundary / interruption | Recovery requirement |
| --- | --- |
| Intent reserved, before retirement | Revalidate exact identities and launch closure; resume the same retirement operation, holding uncertain engine effects. |
| Runtime removed, before proof | Preserve removal and terminal facts; obtain fresh socket trust, inventory and physical metadata evidence. No old-episode relaunch. |
| Proof observed/journalled, cleanup not committed | Re-prove after interruption/session loss. Earlier observations remain history, never permission to commit after restart. |
| Cleanup committed, token return incomplete | Resume exact token-return operation; never return a later generation or rewrite committed cleanup evidence. |
| Token returned, authority claim not yet ended | Validate committed cleanup/token receipts; end only the original exact authority assignment and generation through its owner. A newer claim cannot be ended by stale or fresh settlement operation IDs. Hold/report mismatched or ambiguous authority state. |
| Authority claim ended, allocation still reserved | Verify the exact ending receipt, cleanup/token receipts and original allocation; retain any recovery-required/health hold. Release only that allocation once. |
| Allocation released, outer receipt/reply missing | Reconcile the durable release and preceding exact receipts; complete/return the same outcome without another release or launch. |

Replay of an already committed cleanup resumes the remaining obligations; it does
not require a new filesystem proof to rewrite that historical settlement. Future
reuse always has its own fresh proof. An already-ended authority claim needs its
exact attributable ending evidence; absence of a current claim alone is not such
a receipt. Ending another generation is forbidden even for a newly minted
settlement request. Concurrent identical calls and standalone/Start callers must
converge through the same lower operations. Changed operands refuse. Once all
steps are complete, replay returns historical receipts even if a successor now
owns capacity; it does not mutate the successor.

One release means one durable allocation transition. Preserve inaccessible output,
failed/unknown outcomes, sealed evidence, old verdicts and workspace locators.
Provider-health and recovery-required holds remain with their owners; cleanup
success cannot clear them. There is no result validation, deletion or permission
repair in settlement.

## 5. Owner-selected fresh phase and credential refresh

Exercise a separate owner request for review Start on the original Job/Work and
same frozen candidate/checkpoint after the failed review episode. Use the existing
installed `manager start-phase` surface and its durable operation identity. With no
extra instruction it uses the normal role contract. Keep original deadlines,
independent reviewer constraints, worker selection and Job-control gates. Settlement
alone leaves the phase unchanged and launches nothing.

For the joined acceptance case, initialize a synthetic credential through the
supported credential registry/delivery policy, then replace it with a second
synthetic credential through that policy's supported refresh boundary before fresh
attempt preparation. For an exact-file policy, resolve the current file at new
launch; for seeded-retained homes, use the refreshed retained home and never reread
or reseed from the original source. Do not change policy to make the test pass.
The fake provider at the ordinary provider boundary verifies it received the second
value and records only a test assertion/outcome, never credential bytes in product
logs, receipts, argv, labels, artifacts or this document.

The fresh attempt gets a new runtime, assignment and token generation; the Job,
Work and consumed candidate remain the same. Prior credential exposure is torn down
without deleting the provider-owned source or old evidence. The writer-proof component never
reads credential contents. A refresh does not establish provider health: any health
recovery or eligibility decision must be explicitly selected by the owner through
its existing supported boundary. Missing/invalid refreshed delivery holds before
provider dispatch. Once dispatch is receipted or uncertain, another credential
change cannot cause silent redispatch.

Journal Start before effects using its existing request/assignment/admission
owners. Crash tests cover after settlement, after Start intent, after Authority
transition, after admission, after credential delivery, after container creation,
and after provider receipt but before reply. Exact retries must resolve the same
fresh attempt, one container and one provider invocation. Changed request operands
refuse. A settled request replay never restarts a completed attempt. Reopening a
phase makes its old result historical; it must not let an old verdict authorize
integration while the new review is pending.

## 6. Bounded implementation scope after approval

This delivery revises only this design. The next milestone is independent design
review, then explicit owner approval of the exact revised bytes and implementation
scope. The review supplied with this phase is `review-2026-12-01T01-00-00Z.md`,
SHA-256 `7932a7187927b9cf0511d4b91a823d4ff20acca9d0b7bb36c3325423b3948b42`,
delivered as input text; its external path was not accessed. It supersedes the
review's earlier note. Its suggested unconditional detection of an administrator
mount before commit is explicitly limited by section 3.4, as requested by Owner
Start. No final design approval or completed host account remediation is inferred.

After approval and normative decision recording, the bounded code scope is:

- `DESIGN.md`: reflect the approved trust-scoped rule before implementation.
- `python/src/baton_v12/worker_manager/oci.py`, `answered_recovery.py` and
  `intake.py`: typed inventory/classification evidence, safe diagnostics,
  exact proof bindings, freshness and settlement integration.
- Existing worker-manager launch/resource admission and reuse owners: conditional
  conflict reservation of derived mount domains before effects, creation-time
  label reconciliation, and fresh proof on inherited home/line regions. Audit
  every applicable launch path rather than placing an in-process lock around
  only one caller. No general scheduler or supervisor refactor.
- Existing `python/tools/` installation/preflight/composition and deployment
  documentation: administrator trust configuration, bounded endpoint/access
  observations and automatic per-proof checks. No new privileged service or
  broad filesystem API. The existing manager retains its engine capability.
- Existing Job settlement/Start owners only where required to preserve the
  deployed exact-generation ending order and cross-owner replay. Revalidate
  current source first; do not revert deployed behavior to this frozen checkout.
- Tests under `python/tests`: extend registered modules for real owner behavior
  with simulated external boundaries. A new module requiring registration outside
  that test-change scope needs the appropriate scope selection first. No genuine
  defect coverage may be removed to pass the revised expectation.

Approval must include the concrete endpoint/access observation method and the
supported engine profile. If qualification cannot establish the preconditions
without added privilege or broad access, hold and return a bounded design issue;
do not silently ship a weaker preflight. Independent code review follows
implementation and precedes separately selected supported-engine qualification.
Code approval alone authorizes no live daemon, group, ACL, credential or field
changes.

## 7. Verification plan and field retirement gate

Follow `python/TESTING.md`: prepared interpreter and supported `just test-one`
for focused development, accounted `just test-group GROUP` for selected acceptance,
from `v12/`. Planned affected groups are `manager-pure`, `job_manager` and
`tools-pure`; `manager-engine` is a separately selected real Docker checkpoint.
Use registered serial engine modules or obtain registration scope. No full suite,
live provider or engine execution is selected in this design phase.

Retain exact source identity/header, command, log and JSON ledger together, with
collected/executed/passed/failed/skipped/unrun counts and measured duration. Scratch
belongs outside the checkout. Pure tests simulate engine, account and filesystem
metadata at their normal boundaries and exercise real settlement, token,
authority, scheduler, launch and installed-command owners. They do not fabricate
owner authorization or claim real permission behavior from a fake response.

### Deterministic acceptance matrix

| Case | Required behavior |
| --- | --- |
| Frozen refusal | Destroyed selected reviewer, pending cleanup/reserved allocation, unrelated local volume under inaccessible root-owned ancestry: frozen proof holds. Label this as a simulation of supplied cc0208de facts, not a field replay. |
| Trust-scoped absence | Same shape with verified all-root/non-group-or-other-writable ancestry, qualified socket trust and unlabelled retained stopped container: record administrator-controlled classification, then one cleanup/token/authority/allocation sequence. No ancestry mode/ACL change. |
| Ancestry negatives | A non-root-owned or group/other-writable component at every depth, effective write ACL, unstatable first denied directory, unsupported mount identity, dangling link or ambiguous physical ancestry: unknown, no release. Test `/` and intermediate symlink targets, not just leaf ownership. |
| Baton inventory | Baton-labelled retained/stopped writable overlap holds; a lost-create labelled container without a recorded runtime holds. An inaccessible Baton mount remains unknown even under all-root ancestry. Resolve labelled mounts of other instances too. Missing/contradictory labels on mounts into managed roots hold. |
| Bind and volume aliases | Writable source equal to, above or below protected regions, symlink/nested/stacked bind alias and prospective missing tail hold, running or stopped. Local bind/rbind volume devices use physical resolution. Plain local volumes with accessible overlapping backing hold; inconsistent source/mountpoint, unsupported driver/options and contradictory tmpfs remain unknown. Disjoint backing and confirmed read-only variants can pass. |
| Socket trust | Wrong socket owner/group/mode, untrusted primary/supplementary member or ACL grant, unknown account lookup, TCP listener, wrong context/override, uninventoried endpoint, inaccessible endpoint evidence, socket mount/direct/parent alias or worker `DOCKER_HOST`: unknown/refused with safe reason. A second fully inventoried qualified Unix endpoint is not silently omitted. |
| Reappearing runtime | Selected runtime no longer absent at required reobservation holds; changed identity/name reuse never borrows the old proof. Retained overlapping container restart holds because its stopped mounts already count. Lost or delayed create/start effects remain exclusionary. |
| Concurrent launches | Pause settlement after observation, cleanup and authority ending. Disjoint Job/worker launches proceed. Overlapping mount reservations refuse at each cut, including worker homes/lines and two simultaneously prepared launches. Restart preserves reservations; separate configured instances with disjoint roots progress on the shared daemon. |
| Reuse | Add an observable surviving alias after release: new admission inheriting that root holds on fresh proof. Remove alias after modifying sealed content: custody validation holds where covered. Interrupted admission re-proves; it does not reuse a historical release proof. A transient unobserved admin alias or unsealed home change is not falsely asserted detected. |
| Freshness and uncertainty | Truncated inventory, permission errors outside the narrow exception, topology/root/version changes, engine loss, observation timeout and manager restart invalidate uncommitted proof. Refresh/classify disjoint concurrent inventory changes; never accept a stale or partial result. |
| Identity and release replay | Wrong attempt/runtime/launch, token domain/owner/generation, authority assignment/generation, allocation, candidate or changed operation operands refuse. Interrupt at every section 4 cut, including token returned/authority active and authority ended/allocation reserved. Concurrent retries and lost replies converge to one release. Both a stale operation and a new operation must fail to end a newer authority generation. |
| Queued Job progress | While old allocation is held, an ordinary eligible Job queued for the same worker cannot launch. After exact settlement it admits once under ordinary scheduling with fresh ownership. Keep this separate from the phase-restart fixture. |
| Standalone settlement | Failed/`unable` phase with no accepted verdict, stopped-before-expiry and already-destroyed cases settle without Start, cancellation, provider call, health recovery or result acceptance. Old evidence remains readable. |
| Owner Start and credentials | Separately select same-Job/same-candidate fresh phase, refresh a synthetic credential via the selected existing policy, verify private delivery of the refreshed value at the provider boundary, and obtain exactly one fresh attempt/runtime/provider invocation. Replay across settlement, authority, admission, credential delivery, create and provider-receipt cuts, with no duplicate release/launch. |
| Owner gates | Unauthorized Start/settlement, health/recovery-required holds, expired/cancelled/closed Job, changed candidate and final integration/disposition gates stay enforced. A refresh never clears provider health. |
| Safe evidence | Receipts identify classifications and exact bindings without source paths, secret bytes or raw inspect/env/error dumps. No file-content reads, metadata elevation, helper containers or arbitrary-path proof surface. |

Test outcomes deliberately distinguish an injected change observed before commit
(which holds) from an administrator change after the last observation (outside
the guarantee). A test that mocks guaranteed notification would prove a mechanism
this proposal does not have. Record the limitation rather than reporting that
all administrator races are fenced.

### Supported Docker qualification, separately owner-selected

Before claiming the workaround retired, qualify on a disposable instance using
the field host's actual supported daemon/configuration, without touching cc0208de.
Use disposable data and synthetic provider credentials only. Pin OS/kernel,
Docker client/server and packaged build versions, mount namespace, engine data
root/endpoint inventory and trust configuration. Retain safe socket stat,
`getent group docker` plus effective membership/access checks, context and
listener evidence. Resolve and verify the two managed-run accounts' Docker
access first; this remains pending. Prove the manager runs as an unprivileged UID
and `sudo -n` is unavailable to it for the whole run; retain the sudo audit for
the window through the qualification owner. Never log credential values.

An authorized fixture administrator may prepare root-owned storage once for the
qualification. That setup is not a per-recovery privilege step. Record before/after
ancestry ownership, modes and ACLs, and distinguish fixture setup actions from
manager behavior. The manager may not fall back to sudo, `chmod`, ACL repair,
privileged probes or helper containers during any recovery.

Required real-engine cases:

1. Attach an unrelated local bind-type volume beneath root-owned `0700` ancestry
   to an unlabelled retained stopped container. End a disposable reviewer attempt.
   Demonstrate the frozen refusal, then the revised settlement with unchanged
   permissions: typed administrator-controlled receipt, cleanup commit, one token
   return, exact authority generation ending, one allocation release and one
   ordinary queued Job admission on the same worker. Also exercise plain local
   backing; do not substitute a single mocked volume for Docker semantics.
2. Keep a real writable alias via a traversable symlink/nested bind and via a local
   volume device into protected storage. Running and stopped variants hold; no
   token/authority/capacity release or queued launch occurs. The read-only variant
   passes when otherwise safe. Remove the owned alias container and retry the same
   settlement intent; it releases once. Exercise uncertain/inaccessible ancestry
   that fails the trust rule and verify a hold with no permission repair.
3. Interrupt a real Baton create after Docker has created the labelled container
   but before the reply is recorded. Inventory must find it and hold an affected
   settlement/reuse until the existing launch owner reconciles it. An incomplete
   label or overlapping retained runtime is not ignored as unrelated storage.
4. Exercise concurrent disjoint launches during settlement pauses and overlapping
   admission refusal under actual reservation owners. Add an administrator alias
   before a required reobservation and show the observed overlap holds. Add one
   after the last observation and record that this race is outside the guarantee;
   if retained until reuse, the fresh proof holds admission. Test disappearance
   and reappearance observed by the engine; do not claim detection of unseen
   transient activity. Verify a non-authorized account cannot use the socket.
5. Interrupt at each ordered settlement cut, restart the manager and replay exact
   requests. Verify one release, no newer claim ended, prior evidence preserved,
   and ordinary queue progress. Independently run the owner-selected phase Start
   case on the same Job/candidate with refreshed synthetic delivery and exactly
   one new launch, including lost replies and restart after credential preparation
   and provider receipt. No real model is needed for this question.
6. Fail an actual access/endpoint precondition and engine observation; require a
   safe hold. Verify the packaged preflight really observes the qualified host
   surface as the manager UID; configuration text alone is not evidence that
   unknown sockets, ACLs or listeners are observable.

Retain failed as well as passing receipts and test accounting; clean up only
named disposable fixtures. A pure suite cannot establish real Docker backing,
root-owned ancestry or effective access semantics. A root-run test cannot prove
that the manager needs no traversal grant. A different daemon/profile does not
qualify the field configuration. If the bounded observation method is not viable
there, report that precise unsupported condition and leave the workaround
unretired. Retirement requires supported-engine evidence, independent review and
explicit owner disposition. No field operation, ACL withdrawal, account change
or live credential refresh is authorized or performed by this design delivery.

## 8. Design-delivery verification and remaining gates

Only `v12/ENDED-ATTEMPT-WRITER-PROOF.md` is revised. Verification is the required
regular-file/nonempty check and `git diff --check`; no product tests or live
operations are claimed. The matrices above are future acceptance, not executed
evidence. No code, test expectations, normative specification or permissions
were changed. Standing rulings returned no entries; the supplied Owner Start at
sequence 748 governs this revision. Inbox checks use that cursor and are repeated
before handoff.

Pending: independent review of the revised design, explicit owner approval of
exact bytes/scope and normative recording, implementation on selected current
source, independent code review, then separately selected supported-engine
qualification and owner retirement disposition. The field workaround remains
unretired.
