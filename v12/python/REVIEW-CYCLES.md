# Persistent review cycles

W71918 adds a Worker Manager custody object above disposable implementation and
review attempts. One development line is keyed by `(authority_uuid, work_id)`
and stored under the workspace store's reserved `.baton-review-lines/`
namespace. An assignment ID cannot select that namespace, and ordinary attempt
cleanup cannot remove it.

The line lifecycle is:

```text
idle -> writing -> freezing -> review-ready -> reviewing
                                                | accepted
                                                | rejected
                                                ` correction-ready -> writing
```

Every writer and reviewer attachment names an activated runtime attempt and its
exact assignment generation. A line has at most one writer. Checkpoint
preparation first requires the writer attempt's exact attached runtime to be
positively quiescent with a terminal disposition, atomically revokes the
database grant, and fences that assignment generation through its Authority
session. The frozen checkpoint binds the committed fence evidence. Previously
minted writer boundaries recheck the live grant at adoption and mount
composition, so revocation also invalidates capabilities already in memory.
Only then may the profile retain immutable evidence; no writable mount can
coexist with read-only review. Review admission also
compares worker, participant, and principal identities with the checkpoint's
producer and refuses if any identity is shared.

`changes-requested` preserves the same checkout and grants a fresh writer based
on the current checkpoint. The next freeze increments the revision; all older
checkpoint evidence remains resolvable. Only an `accepted` verdict creates an
integration-eligibility row. A verdict requires the reviewer's exact runtime
to be positively quiescent, its disposition to be `completed`, its output to
be frozen or sealed, and its result to retain separate `findings` and `logs`
outputs. Sealed output additionally requires accepted intake for the exact
result and manifest, matching artifact identities and measurements, and a
retained decision for every review artifact. The manager fences the review assignment
and binds that fence and the frozen-result summary—including the manifest
digest locating the retained result—to the verdict. Eligibility is revalidated
against that exact checkpoint, completed review attempt, result, fence, and
verdict rather than the mutable line path.

For the current W71830 milestone, ordinary implementer tests and independent
technical review replace the prerequisite for a separate clean verifier. The
reviewer's verification axis is preserved as recorded, including `none`,
`failed` or `unable`; recording a technical verdict does not certify required
tests or set that axis to `passed`. Integration admission separately checks
the exact retained ordinary-test evidence against the trusted test requirements.
An accepted technical review alone does not establish passed tests or authorize
integration. The separate ordinary-test admission implementation is owned by
W112029, and W112039 gates joined acceptance of both capabilities.

## Committed next-role handoff

After the owning driver finishes, the original participant calls the Authority
session's `route_fenced` with `expect`, `operation_id`, `fence_operation_id`,
`from_route` and `to_route`. The source route must match that generation's
committed claim authorization. The named cancellation must have committed for
the exact original v12 assignment, and the Job must remain open and unclaimed
at that generation, on its original route, with its original runtime-quiescence
gate and `block` phase intact. The act changes only the route and atomically
records the assignment, cancellation operation, routes, phase and gate.

That receipt is the selected handoff commit; the consumer associates it with
the retained checkpoint or verdict. The order is owning driver completion,
committed route change with the gate intact, positive absence discharge, then
local ending acknowledgement. Neither role can claim through the gate; after
discharge, the next claim must be authorized for the new route. Cancellation
and ordinary live-assignment `pass_work` retain their existing behavior.

An exact retry replays the committed receipt before checking current Job
eligibility, including after later movement; changing operands under the same
operation identity refuses. A fresh operation cannot route a later generation
or treat an already moved route as the original claim route. On a lost answer,
reconcile or replay that stable operation before selecting another stage.
Unfinished computation may be abandoned and repeated from the last committed
handoff and its retained checkpoint after safely stopping or fencing the old
worker. Preserve committed effects and custody; an intermediate checkpoint
alone does not establish a committed handoff.

The consumer uses existing route operands: `review_route` selects the configured
next role, while a changes-requested handoff uses the producer attempt's unique
correlated committed `work_route` from `claimed_offers_for`. This introduces no
configuration schema or generalized historical routing capability. Consumer
wiring and the ordinary one-Run lifecycle proof require separate acceptance.

## Deployment wiring

### Selected native Codex reviewer

The ordinary `pool compose-worker` path accepts `--role review` with an explicit
Codex provider/model/build selection and `codex=operator-file:REFERENCE` credential
mapping. The reference is an operator-configured registry key, not a privileged
account name. Use a distinct participant/principal, worker identity and credential
reference from the producer. Composition derives the `codex-fresh-review`
runtime profile and uses `codex_entry.py`, the shared worker instructions and
the ordinary review-report protocol. A review is not delivered the legacy qualified
provider context; like every stage it resumes only its own earlier session on the same
worker (owner ruling 2026-12-24). No existing deployment or Run selection is changed by enabling
this capability in source.

The admitted Run's exact review profile remains mandatory. A Run explicitly bound
to Claude review waits for compatible Claude capacity; a free Codex subscription
does not supply provider diversity for a Codex producer. The pool's derived
`separation_class` describes its membership, not a per-Run permission to reroute.
Select the appropriate reviewer before admission. Existing admitted bindings
cannot be silently changed to gain capacity.

Qualification has separate layers: shared policy declares the review role;
composition binds its profile, credential reference and route; installed-worker
measurement checks the selected image's entrypoint and code; runtime admission
and attribution check the exact image, invocation, role label, instructions and
framed completion evidence; the review driver binds a normal verdict to the
frozen checkpoint. Codex attribution is explicitly configured-model acceptance,
with actual contributors unknown. A successful invocation is not a verdict.

Offline coverage in `tests.tools.test_provider_selection.NativeCodexReview`
uses real stores, scheduler, worker exchange, Git checkpoint and verdict owners,
with synthetic engine observations and provider output. It reserves Claude
capacity through the scheduler, then demonstrates two Codex launches/turns and
one exact-checkpoint verdict, or a waiting Claude-bound review. This is not an
observed running Claude provider. `InstalledCodexReviewer` in
`test_creation_while_serving` exercises installer/composer selection with no Run
launch. The Codex selection and attribution tests cover capability and evidence
refusals. These simulations do not qualify credentials, authentication, a deployed
image, Docker confinement or live model behavior. Deployment must separately
select and measure a matched host/worker build, authorize the review participant
on the installed review route, resolve its own credential reference, and qualify
the actual provider invocation and review report. No production credentials or
provider calls are needed for the deterministic tests.

The generic manager receives a checkpoint profile capability. The included
`GitCheckpointProfile` owns all Git argument vectors and retains checkpoints
under `refs/baton/checkpoints/<line-id>/<revision>`. Its injected runner accepts
one tuple argument vector and returns exactly:

```python
{"returncode": 0, "stdout": "...", "stderr": "..."}
```

The runner must execute without shell interpolation. A nonzero result becomes
a profile refusal; extra or missing result members are refused. The profile
freezes only a clean committed worktree and records exact base, head, tree,
sorted path set, path-set digest, and retained reference. A deployment without
an equivalent immutable-checkpoint profile must refuse this workflow rather
than copy the candidate between roles.

Every line creation and writer/reviewer custody act derives its root from the
Worker Manager's committed `workspace_storage` configuration; none accepts a
caller-supplied storage path. The manager proves that line storage is
disk-backed but performs no predictive free-space preflight, reservation, or
live quota check. Concrete
allocation, mount, write, and `ENOSPC` failures belong to the affected attempt
and do not delete the durable line or retained checkpoints. `line_status`
accepts an operator-supplied storage-meter capability and reports accumulated
bytes and entries separately from lifecycle state. Live byte and entry
ceilings remain W91072's hardening boundary.

For an implementation runtime, `writer_boundary` composes the nominated source
read-only at `/input/source` and the persistent line directly writable at
`/output`; there is no whole-tree copy. For review, `review_boundary` mounts the
current line read-only at `/input/source` and retains the review attempt's own
separate writable `/output`. It repeats the checkpoint profile's current-line
validation immediately before composing that mount, after confirming that no
writer grant exists.

## Recovery

All externally visible mutations use the manager operation journal. A freeze
has an additional durable `preparing` state because writer revocation must
commit before the external Authority fence and profile work. The fence has its
own effectively-once manager and Authority operation identities. If the
process, Authority call, or profile fails in that window, retrying the same
writer resumes the same checkpoint revision, fence, and retained reference; it
never restores the writer or allocates a later revision. Review completion uses
the same resumable exact-generation fence before its verdict transaction. Line
creation similarly records its immutable source, base, profile,
and custody path in `materializing` state before the one profile checkout; a
restart resumes that checkout and changed recovery operands refuse. Exact
operation retries replay, while reuse with changed operands refuses as an
operation collision.

A checkpoint's fence is one of two kinds, and `checkpoint_of` authenticates the
kind it finds against that kind's own committed act. A recovery fence is also
bound to the row that carries it: the act's identity is derived from the row's
own writer, and the proof's checkpoint, writer, line, attempt, generation and
candidate must be the row's, its writer's and its sealed evidence's. The ordinary
kind is the writer's assignment finalization. The other is the recovery fence
(`review-line.recovery-fence`, DESIGN REC-9 owner clarification 2026-11-23),
under which `freeze_unreleased_recovered_checkpoint` freezes the exact
owner-approved candidate of a writer that was never released because its
producer faulted at output publication. That operation requires the writer to
be the attempt's own, still active, on a line still at the checkpoint it was
granted on; the attempt's runtime positively absent with a settled cleanup and
exactly one committed removal read back through its own family reader; no
later writer; and the clean checkout's head equal to the approved candidate
and its base equal to the line's declared base. One transaction revokes the
writer (reason `recovered`), writes the fenced `preparing` checkpoint row and
moves the line to `freezing`; the profile freeze then completes exactly as an
ordinary one does, and a retry resumes the same checkpoint. A hold changes
nothing. The recovery fence ends no assignment and installs no gate, is never
an attempt's own current fence, and a writer revoked as recovered is refused
where the writer's own assignment fence is required (provider-context
finalization). The released
case keeps `freeze_recovered_checkpoint` and its committed release.

After successful ordinary cleanup, eligibility and exact review-ending replay
read retained history instead of asking the destroyed runtime to become
quiescent. This requires the exact ended attachment, committed verdict and fence,
matching frozen result, accepted intake and retained artifacts, and the matching
committed `runtime.destroy` operation under that receipt and retention policy.
The operation must prove positive runtime absence and retained cleanup. Its
result and workspace custody receipts must exactly match the committed
normalization receipts, including their attempt, root, operation and account.
The custody owner reads and validates those records against the recorded
workspace store without requiring an adapter or running another helper. A bare
`destroyed` axis, missing history or unresolved provider teardown is insufficient.
Destruction cannot create a first verdict.

The ending compares the original completion and retention operands on replay
and returns the same verdict account without another worker, fence, freeze,
intake or destroy call. An unsettled cleanup remains held. Retained custody
bytes remain outside the disposable execution roots and can be reopened after
cleanup. This covers immediate completion replay; it does not introduce an
automatic restart or recovery service.

The Worker Manager schema is version 18. It has the repository's standing
fresh-store rollout boundary: older control stores are refused, not migrated or
guessed across.
