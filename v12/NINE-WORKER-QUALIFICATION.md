# Nine-worker project pool: design and qualification plan

Status: proposed design for independent review and authenticated owner approval.
This is the design deliverable of Work
`f86a9f41-W161501512891852565265034286314684745071`, project
`41411a7b-1845-4475-a454-9842a9d744a3`. It is not nine-worker qualification,
implementation approval, or field activation evidence. Source inspected:
`339a02f8d6e758b83b3bffa418efe881ea2da9cf`, 2026-12-03 UTC.

The owner already selected the nine-worker outcome in [DESIGN, SCH-3 and
SCH-3a](DESIGN.md). The [selection record](../work/records/2026/12/finding-v12-nine-project-workers-79800f5a/FINDING.md)
records the existing three workers as `impl-codex-default`,
`impl-codex-pushcoin`, and `review-claude`. That historical inventory is an
input, not a fresh inspection of an installed service. This worker has no
installed deployment snapshot or live qualification authority.

## Configuration and identity

For each registered project, configure these nine logical slots. The names below
are proposed stable worker IDs within its isolated instance; when projects share
an instance, prefix them with the project UUID to avoid collisions. Retain any
already installed IDs rather than renaming active workers. Each row requires a
distinct participant resolving to a distinct canonical principal, a role-bound
profile, private execution checkout, and private provider context. Aliases of one
principal do not supply additional capacity.

| Worker ID | Subscription | Provider | Execution role | Capacity |
|---|---|---|---|---|
| design-codex-default | codex-default | codex | design | 1 |
| impl-codex-default | codex-default | codex | implementation | 1 |
| review-codex-default | codex-default | codex | review | 1 |
| design-codex-pushcoin | codex-pushcoin | codex | design | 1 |
| impl-codex-pushcoin | codex-pushcoin | codex | implementation | 1 |
| review-codex-pushcoin | codex-pushcoin | codex | review | 1 |
| design-claude | claude | claude | design | 1 |
| impl-claude | claude | claude | implementation | 1 |
| review-claude | claude | claude | review | 1 |

“design” is a proposed new runtime role, not a currently accepted composer operand.
Context identity includes Authority, Job and exact worker ID; restoring one
worker never restores a sibling's context. Retain distinct HOME/context locators
and actual canonical paths, not just nine labels. Read-only credential inputs may
represent the same subscription, but writable credential state, homes and
checkouts must remain private under each provider's credential contract.
Capacity is per worker/principal, not per credential reference, provider or
subscription. Three different workers in a subscription may execute concurrently
on independent Jobs. Codex Default and Codex Pushcoin are one provider for review
diversity; separate subscriptions alone provide no provider diversity.

Smaller pools remain supported. They need not acquire nine workers to keep their
existing admitted Jobs running. A new design workflow without a qualified
designer must report missing capacity/profile eligibility rather than silently
route to an implementer. Old frozen templates retain their existing semantics.

## Actual workflow trace and confirmed gaps

The following is a static trace of the normal installed-workflow code in this
source, corroborated by retained deterministic evidence. It does not claim that
a live installation has these exact bytes.

1. Ordinary creation freezes a project/source, revision, template and eligible
   profiles. Unpinned project selection is supported by the current admission
   and dispatch path; see [project-pool evidence](python/evidence/project-pool-selection/README.md).
2. In `python/src/baton_v12/job_manager/templates.py`, `_AUTHORED[DESIGN_CODE]`
   copies `IMPLEMENTATION_REVIEW_3`. In `role_contract.py`, `_DESIGN` copies
   `_HANDOFF`. Neither introduces a designer stage or worker capability.
3. `python/tools/stage_execution.py:operations_from` assembles the normal
   operations; `_pool` derives eligible kinds from each configured worker role.
   `scheduler.reserve` selects by kind, profile, independence, occupancy and
   sticky role assignment. `StageDeployment.worker_for` resolves the actual
   recorded allocation, not list position. The initial design is therefore an
   **implementation** stage assigned to an **implementation** worker.
4. Candidate publication and `review_driver`/`review_cycles` create a frozen
   checkpoint and an independent review attachment. An accepted design review
   is detected in `StageExecution` (the `design_review` branch).
   `design_approval.design` requires the exact accepted verdict and verifies
   its writer attempt against the implementation episode. Completion alone
   does not satisfy this check.
5. `design_approval.proposal` presents the design and implementation assignment.
   `approve` validates the authenticated owner, epoch, checkpoint, verdict and
   ruling snapshot. Receipt and pending continuation are transactional.
   `_open` opens new episodes of the **same implementation/review stage pair**;
   `authorize_launch` gates the code attempt. Corrections retain the assignments.
   Thus code presently uses the same worker as design, not a separate implementer.
6. `scheduler.role_assignment` keys continuity by Job and stage kind;
   `_exclusions` and `provider_ranking` find producers through implementation
   (and, for independence, publication) allocations. They do not know a design
   producer. Simply adding a design label would lose those guarantees.

Other closed boundaries confirm this is not a configuration-only change:
`documents.STAGE_KINDS`/`ORDINARY_STAGE_KINDS`,
`stage_execution.WORKER_ROLES`, `bootstrap.WORKER_ROLES`,
`pool.REVIEW_ROUTES`, and `provider_policy.LABEL_ROLES` do not support a design
worker. `scheduler.STAGE_LANES` has no design entry. Multiple assumptions about
one implementation/review pair live in `episodes`, design approval, dispatch,
context delivery and projections. Nine renamed implementation workers would
neither satisfy designer routing nor separate design/code sticky assignments.

## Proposed bounded implementation

Introduce a new frozen design-code template and matching role contract; retain
`design-code/1` bytes and existing admissions. Recommended name: `design-code/2`,
subject to design approval. Use explicit design and code producer stages and
separate design-review and code-review stages. Owner approval remains a durable
gate, not an agent worker. Human integration remains separate and does not add
a tenth required worker to this matrix.

Separate a stage's identity/purpose from its assignment role. Design stages bind
`design`, code stages bind `implementation`, and both review stages bind `review`.
The single sticky reviewer assignment for the Job survives the design/code
boundary; its review attempts use independently delivered candidate snapshots.
Corrections return to the relevant original producer and reviewer. Do not clear
an implementation binding or relabel an existing stage to force a designer/code
handoff. New versioned admissions make these distinctions explicit.

The minimum coherent changes are:

- Extend the closed contracts, role/profile validation, composer and provider
  instruction delivery with design. Deliver an actual design role and its bounded
  output/task contract to both providers; do not disguise it as research or
  implementation. Reuse candidate publication machinery where its contracts fit.
- Extend template admission, stage/episode lookup, approval and projections for
  the explicit phase pairs and assignment-role mapping. Preserve design verdicts
  when code begins. Bind approved design bytes, scope, verification and rulings
  to the code handoff; retain epoch invalidation and exactly-once continuation.
- Freeze project source/revision and eligible profiles independently for all
  roles. Validate composer/install source bindings for all nine slots. Ordinary
  unpinned creation must select designers through the normal scheduler; pins
  constrain eligibility without changing input identity.
- Reuse the transactional reservation and canonical-principal exclusion owners.
  Include design producers in review independence, attribution and diversity
  lookup. Rank review against the candidate being reviewed, with subscription
  identity kept separate. Keep least-recent assignment and stable-ID tie breaks.
- Retain one sticky binding per Job assignment role, including design. Extend
  settled authenticated reassignment, restart, recovery holds and private context
  lookup to that role. Never transfer the designer's mutable context to code.
- Extend normal status/readback and installed-worker qualification so an operator
  can see design versus code, worker, provider, review gate and approval hold.
  No parallel scheduler, authority store or bespoke launch path is needed.

These changes span `python/src/baton_v12/job_manager`, affected
`worker_manager` review/context owners, `provider_policy`, and `python/tools`
composition/admission/qualification. Tests stay in `python/tests`. Determine
exact touched files from the approved implementation diff; this is a bounded
workflow change, not a general supervisor refactor.

## Decisions to bind at design approval

The nine slots, subscription concurrency and designer routing are already owner
rulings. Do not ask for them again. The following proposed semantics should be
explicitly accepted with this design before implementation:

- Use the versioned explicit-phase model above, retaining one sticky reviewer
  across design and code. A second independent review assignment per phase is
  an alternative, but would change the proposed Job-role continuity contract.
- With a sticky reviewer and a hard cross-provider requirement, code selection
  must exclude that reviewer's provider before binding the implementer. If no
  such implementer is available, wait. With preferred diversity, keep the reviewer
  even when its provider matches the eventual implementer; stickiness wins over
  a new soft preference. Never replace it implicitly to improve ranking.
- Review independence excludes both design and code producers (and publication
  recovery producers). The nine dedicated roles satisfy this naturally; aliases,
  reassignment and recovery must also fail closed. Design/code are separate
  workers in this configuration, not an extra claim of provider independence.

Independent design review should assess these choices and the test matrix.
Authenticated owner approval must bind the exact accepted design revision,
implementation/test scopes, verification and current rulings through SCH-2n.
Any product amendment must be reflected in DESIGN before dependent code. No
production code, tests or installed configuration are changed by this proposal.
No missing decision prevents delivering this design for its normal review gate.

## Deterministic qualification after approval

Use one disposable registered project and real normal creation, composition,
scheduling, approval, publication, context and review owners. Simulate providers
and engine observations at their existing boundaries. Use isolated Git fixture
repositories and disk-backed scratch outside the source tree. Do not fabricate
owner receipts; exercise the authenticated fixture-owner interface. No live
provider, Docker run, install or broad stress test is selected by this plan.

| Case | Required observations and assertions |
|---|---|
| Nine-slot composition | Nine distinct worker IDs, participants and canonical principals; role/profile/credential subscription mapping; nine disjoint actual writable roots and context identities; exactly one execution capacity per worker. Invalid aliases, shared writable homes, wrong roles and uncertified profiles refuse. |
| Normal designer routing | Unpinned ordinary creation of the new template reaches `operations_from`, real scheduler allocation, delivered design role and provider invocation on a designer. No implementer is allocated before independent design acceptance and owner approval. Exercise all three designer subscriptions. |
| All nine assignable | Record at least one real simulated provider turn, publication and successful stage outcome for every matrix cell. Use pins only in a separate matrix exercise; also test unpinned selection, least-recent assignment and tie order. Enumerating configuration or calling `reserve` alone does not pass. |
| Independence/diversity | Design and code review deny producer identity/principal aliases and shared mutable context. Claude producers prefer eligible Codex reviewers; Codex producers prefer Claude. Busy cross-provider capacity permits independent same-provider review only under preferred policy; required waits. Two Codex subscriptions never satisfy required diversity. |
| Sticky continuity | Design correction, code correction, store/manager restart and busy assigned-worker cases retain the exact role worker and context. Continuation does not age a new assignment. Authenticated settled reassignment changes only the selected role and never frozen source. |
| Capacity/races | Barrier-controlled independent Jobs overlap on distinct workers sharing each subscription. Competing dispatchers/sweeps and replay produce one allocation/offer/command per attempt, never two live reservations for one worker or principal. Recovery-required capacity stays occupied; unrelated workers progress. |
| Approval/ending | Rejected/stale design, wrong owner, superseded ruling and stale epoch block code. Exact approval replay, restart between approval and launch, and repeated sweeps create one continuation. Accepted design is preserved; rejected code still needs correction and its own accepted review. |
| Source/context isolation | All attempts use the same frozen project input when selected, independent private lines, no sibling context inheritance, no shared Git metadata, and unchanged unrelated roots. Field context reuse remains separately qualified. |

Extend `tests.tools.test_design_approval` (including `ProviderPairings`),
`test_sticky_worker_assignment`, `test_pool`, `test_project_source_scaling`, and
focused job-manager/provider/context tests as affected. Primary groups:
`tools-pure`, `job_manager`, `manager-pure`; select `authority` only if its
contracts change. New modules require exactly one registry and one logical group.
Do not inherit another module's concrete test classes to multiply collection.
Follow [TESTING.md](python/TESTING.md): prepared interpreter, focused
`just test-one` selections from `v12/`, and relevant registry checks. Retain logs,
JSON collected/executed/outcome ledgers, header, measured duration and before/after
source identities together under `v12/qualification/nine-worker/`. Reconcile
`test-one` collection explicitly; it is not the accounting runner. All required
skips, errors and unstarted cases fail qualification. No full suite is implied.

### Three-versus-nine comparison protocol

Run the same finite deterministic workload in fresh isolated instances with the
historical three-worker configuration and proposed nine-worker configuration.
Freeze source, task bytes, scripted provider responses/durations, release order,
review verdicts, approval delay and manager polling policy. Retain configuration
and input digests. Use barrier events and logical clock ticks rather than treating
wall-clock speed as provider performance.

Run two separately labelled comparisons:

1. Compatibility workload: six ordinary implementation/review Jobs with identical
   scripts and preferred diversity. Both pools support it. Collect simultaneous
   progressing attempts and completed stages/Jobs at identical ticks; observe
   how the three-reviewer pool changes the old one-reviewer bottleneck.
2. Design-code workload: nine independent Jobs, with a deterministic pipeline
   warm-up so design, code and review can overlap across different Jobs. On the
   new template the old pool must explicitly report missing designers: zero
   design launches, not a covert implementation fallback. Also report the old
   `design-code/1` workflow as a distinct legacy baseline; it performs design and
   code on the same implementation assignment. Do not call this template change
   an identical-semantics throughput comparison.

For each run retain timestamp/tick, Job/stage/attempt, worker/principal,
subscription/provider, reservation/launch/progress/settlement events, context
locator, verdict and completed-Job count. Prove simultaneous **progress** using
at least two progress observations inside overlapping launch-to-settlement
intervals, including same-subscription workers; reservations alone are not proof.
Report maximum overlap, completions per tick, waits by reason and final outcomes.
The configurations offer at most three and nine simultaneous worker executions,
respectively; these are capacity ceilings, not measured results or promised
speedups. Qualification must report actual observed values, including bottlenecks,
and require all nine workers to execute. No benchmark has been run for this plan.

## Reused evidence and remaining field work

[Claude implementation qualification](CLAUDE-IMPLEMENTATION-QUALIFICATION.md)
provides distinct Claude implementation composition/admission, synthetic installed
image qualification, adapter publication/review and diversity coverage. Its
retained run reports 403/403 tests passing and eight registry/input checks;
those historical results do not qualify a new designer role or a field login.

[Provider-pairing evidence](evidence/provider-pairings/README.md) reports two
unpinned design-code Jobs with reversed Claude/Codex Pushcoin author/reviewer
pairs, correction/restart, ten simulated provider calls and matching allocations,
commands and attribution. Its focused run reports 23/23 tests passing. It proves
the existing implementation-role design path, not a dedicated designer or the
complete three-subscription matrix. [Project-pool evidence](python/evidence/project-pool-selection/README.md)
adds frozen source, shared-subscription concurrency and sticky assignment
coverage. These retained artifacts are the supplied Work inputs; no new host
claims, dossier maintenance or live Work lookup is performed here.

After accepted implementation and deterministic qualification, separately select:

1. Installation preparation: capture exact host/runtime/image/CLI identities,
   installed pool generation, registered project/source, principals, route
   capabilities, active attempts and context locators. Provision the six missing
   slots without replacing the existing three identities. Compose each supported
   role through the installed composer; the current composer cannot do design.
2. Installed-byte qualification: measure host and all worker images against the
   reviewed source with `tools.installed_worker`, retaining digests. This tool's
   engine inspection requires its own selected access. Validate mounts, UID,
   independent Git metadata, writable-home protection and private credential
   state; synthetic images cannot establish those facts.
3. Provider qualification: run bounded selected canaries for each subscription
   and new role through normal dispatch. Verify authentication, role delivery,
   actual invocation/attribution, publication, independent review and selected
   context restoration. Preserve Codex's configured-model/unknown-participation
   limitation; Claude evidence must meet its own stronger attribution contract.
   Measure actual same-subscription concurrency and provider limits without
   inferring it from deterministic fixtures or selecting broad load tests.
4. Field activation: owner selects the reviewed deployment generation after
   safe-boundary preparation. Preserve active assignments and old immutable
   profiles. Adding capacity must not widen old Jobs' frozen eligibility. Use
   the supported composer/admission operations, then bounded normal workflow
   canaries and readback of all nine identities.
5. Rollback: before admission retain unused candidates; after admission stop
   selecting new capacity for new Jobs, preserve existing Jobs and safely settle
   affected attempts. Use authenticated role reassignment only when compatible.
   Do not copy an old deployment over current state or delete contexts. The
   current composer has no general `pool remove-worker`; retirement requires a
   separately reviewed supported operation.

Exact commands depend on the selected installed build's supported role/template
schema and explicit deployment path. The existing Claude qualification supplies
current compose/add-worker and installed-worker command patterns; do not execute
a guessed `--role design` against today's closed composer.

## This candidate's verification and handoff

This candidate changes only this document. Static inspection traced normal
creation, template/role contracts, scheduler allocation, independent review,
approval and code continuation at the source identity above. No new automated
qualification, provider call, installation, engine execution or throughput
measurement is claimed. Historical evidence is explicitly identified above.

Next bounded milestone: independently review this design and bind the listed
choices through owner approval; then implement and run the deterministic matrix
and comparison under the same Work's approved continuation. Acceptance of this
design document is not completion of the nine-worker behavioral acceptance.
