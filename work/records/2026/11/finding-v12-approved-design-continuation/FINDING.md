# A reviewed design continues to implementation in its original v12 Job

## Owner ruling · 2026-11-28

The operator uses v12 throughout the design-to-merge workflow. Prepare a design and review the exact revision independently. Surface the reviewed design and outstanding decisions to the owner in v12. Owner approval of that revision, with the applicable owner rulings, authorizes implementation in the same Job. Implementation produces a candidate for independent code review and correction; the owner retains the final integration decision. Each revision, review, ruling and outcome remains inspectable. A design verdict alone grants no implementation or merge authority.

First acceptance: the owner approves the reviewed design in v12; the manager stops after approval commits and before dispatch. On restart the same Job launches exactly one implementation attempt using the approved revision and owner rulings. Repeating the approval creates no second launch. The operator needs no v11 relay, manual record copy, second Job creation, host-side approval script or manual redispatch. This is a product requirement and an investigation. No deployment, protected Git mutation or field run was selected.

## Assessment at 5deab5ad983705e55e4499e0f5bdfb6ab29c11a4

| Transition | What v12 already does | Boundary |
| --- | --- | --- |
| Task → retained design → independent design review | W386374/M386812 used the ordinary implementation/review template to produce DESIGN.md and an accepted verdict on exact head f4479609. The operator can inspect status, checkpoint and verdict. | The implementation slot was used to write the design. The ordinary Job regards this accepted output as ready for integration. It has no subsequent code assignment bound to it. |
| Discussion → owner rulings | Job main-thread ruling and answer operations persist messages, explicit replacements and targeted answers. The phase-start inbox freezes a page per attempt; the worker can fetch further entries. Both roles receive their Job’s rulings. | A standalone ruling has no scheduling effect. A targeted answer continues a specific outstanding handoff and requires its request and checkpoint. A completed favorable review is not such a request. |
| Reviewed proposal → approval | Authority Session.review and Session.approve provide independent judgments and owner receipts for proposals. W325034 proved that boundary separately. | There is no joined operator operation taking the completed design’s approved checkpoint and creating a code implementation obligation in its existing Job. |
| Approval/continuation → execution | The manager already reconciles a durable obligation, derives stable episode/attempt identities, reserves a worker and publishes an exchange command. The owner-answer path demonstrates same-Job restart and single resumption on a yielded checkpoint. | Its existing task and continuation have different semantics. Reopening the completed design task would ask for DESIGN.md again. MANUAL start-phase currently selects report-only research; retry-fresh uses a successor Job. |
| Implementation → review → correction | The ordinary driver retains the implementation candidate, attaches independent review and opens correction for changes-requested. Accepted review preserves the exact candidate. | A code verdict must be bound to the implementation candidate. The earlier design verdict must remain readable and cannot accept later code. |
| Reviewed code → owner integration/closure | v12 exposes read-back and owner record-integration for an existing exact-tree target commit, and decline-integration for a genuine decision against import. Optional integration Jobs can prepare proposals. | record-integration records an existing commit; it does not perform the protected-main merge. M386812’s one-file import on a different parent already demonstrated the exact-tree limitation (M386824). End-to-end owner-controlled merge through v12 remains a later boundary. |

Source owners: job_manager/{templates,creation,review_driver,review_verdicts,main_thread,worker_inbox,episodes,manager,manual,job_integration}.py; tools/{job_manager,stage_execution,job_task}.py; authority/core.py (Session.approve and integrate). In particular, review_driver.open_correction requires changes-requested, worker_inbox.phase_start journals by attempt ID, and manual.add_phase checks for the research contract. The exact-tree refusal is in job_integration.record. These are existing boundaries to reuse.

## Smallest missing capability

Add one v12 owner decision at the Job API and expose it through the v12 operator CLI. When the exact current design has a matching accepted independent verdict, status should show “Awaiting design approval” and its revision. Selecting that revision records who approved it and makes one code implementation assignment eligible. An ordinary accepted implementation with no design workflow keeps its existing outcome.

Proposed binding: Job and Work, design head/tree and checkpoint, independent verdict ID, authenticated owner, approved implementation task/scope and verification, and the identities/content digests of the applicable active owner rulings. Persist references to retained bytes. Keep the decision visible separately from both review verdicts. Reuse the existing authority owner receipt where it supplies the judgment. Journal a unique same-Job continuation linked to that receipt. If authority and Job journals commit separately, recover through the same operation identity; a receipt without its scheduler projection is recoverable. Return the original receipt on exact replay. Fence stale revisions and conflicting operands before launch. New or superseding rulings remain visible through the inbox; a material conflict with the approved contract holds for owner resolution.

The manager derives the one implementation episode from this committed continuation, using normal reservation and replay. It delivers a code assignment based on the approved design and scope, preserves its checkpoint and rulings in the worker input, and later routes the code candidate to ordinary independent review. No new generic scheduler, repeated provider design review, or automatic mainline integration is required for this slice.

## Existing Work and evidence

Search covered approval, design, workflow, same Job, phase, rulings and merge. W325034 owns the closed proposal-approval proof; W386530 owns standing-ruling delivery; W386413 owns targeted owner answers; W386295 owns MANUAL research; W371076 owns an ordinary-template proof plan; W321608 owns the broader adoption pilot. W386374 owns Job identity and supplied the field example. None owns this approved-design continuation. W386836 tracks the missing transition independently.

Five focused tests passed in the disposable pinned export (job_manager and tools-pure). They cover accepted review scheduling no correction, changes-requested opening correction, replay of exchange dispatch, replacement of standing rulings, and same-Job restart for a targeted answer. See evidence/transitions.log for exact IDs. These are component and adjacent workflow proofs; the design-approval acceptance case is still missing.

## 2026-11-28 · M386854, correction following M386849

Slawomir authorized baton.prompt to prepare this text correction without a claim and return it to K for delta review. This exception ends at handoff. SCH-2n in the successor patch supersedes the preceding tentative cross-store and “material conflict” proposals.

Select the workflow by frozen template version at Job creation. The design review makes the opted-in Job eligible for an owner decision. The receipt binds the original Job and Work, design checkpoint/head/tree, matching independent accepted verdict ID, authenticated owner, implementation work scope, test scope, verification, and each active ruling’s stable ID and content digest. Display the proposed implementation scope before approval. Commit the receipt and its single pending code continuation in one Job Store transaction. This leaves one durable decision to reconcile after restart.

Freeze the ruling set at approval. Additional rulings arrive through the Job inbox. Replacement or withdrawal of any bound ruling before launch holds the continuation. The owner can issue a fresh approval for the current snapshot while held. Preserve the earlier receipt, and bind the same pending continuation to the new decision; a replay of the old decision cannot reopen dispatch. Each decision has its own replay identity. Reusing that identity with changed operands refuses. The scheduler checks eligibility against the current bound rulings at launch authorization, including after restart. Ordinary Jobs retain their existing templates and outcomes.

## 2026-11-28 · Proposed approval replay rule (K, claim 386868), pending owner decision

The owner asked for a replay rule for approve-design under SCH-2n, covering three cases: a lost reply retried after restart, concurrent identical approvals, and re-approval after a bound ruling is replaced. K proposes that the decision identity is (Job, approval epoch). The epoch lives on the single continuation and advances only with a hold. The rest of the SCH-2n binding is the signature. This is a proposal, not a ruling. See evidence/approval-replay-rule/PROPOSAL.md.

## 2026-11-28 · Owner ruling: approval replay rule, option A

Slawomir selected option A of evidence/approval-replay-rule/PROPOSAL.md. An approval's decision identity is (Job, approval epoch), and the rest of the SCH-2n binding is its content. Pin the lookup order:
- an exact historical replay returns the original receipt without changing launch eligibility;
- conflicting content, or an unknown or stale approval, is refused.

The epoch advances once per distinct pre-launch invalidation of a bound ruling. Replaying the same replacement or withdrawal does not advance it again. When ruling A is replaced by B and then restored to A, the original receipt stays readable and fresh approval is still required. Implementation remains a separate selection.

Reconciled against HEAD 6a5cae1f: ordinary creation now binds a client-retained UUIDv4 (M386851). The Job component of the approval identity is that Job identity; the epoch stays store-assigned, so this ruling is unaffected. Text delta: evidence/approval-replay-rule/DESIGN.patch.

## 2026-11-28 · Owner clarification after M386882

Slawomir directed that invalidation follow the recorded replacement chain from each ruling bound by R0. In the A0 → B1 → A2 case, each replacement event advances the epoch once, even though A2 restores A0's text. Replaying either event leaves the epoch unchanged. A delayed epoch-1 approval is refused at epoch 2, and replaying R0 returns its receipt and keeps dispatch held. This supersedes the "ruling bound by the latest approval" test in the option-A text. C found that test cannot reach epoch 2, because A2's direct target is B1, which R0 never bound (review-2026-11-28T17-52-52Z.md). See evidence/approval-replay-rule/m386882-correction/DESIGN.patch.

## 2026-11-28 · M386890 · native implementation selection

Slawomir selected implementation and independent review through an ordinary v12 Job on a0930310 and explicitly authorized baton.prompt to author and rehearse its launch packet offline without a v11 claim. This exception ends with packet delivery. Field build, installation and dispatch are separate selections.

### Owner ruling · M386895 development tool baseline, E386897

Every Baton development worker image must include Python with working venv and pip bootstrap and a pinned just executable usable by the non-root worker. This applies to Codex, Claude and future specialized development workers including Drift. Project dependencies are installed from the selected checkout. Qualify as the runtime user by creating a disposable venv from a just recipe and running its python -m pip, then running just setup and a representative just test-one on the pinned source. The live Job remains held pending owner selection.

### 2026-11-28 · Owner direction for future worker image selection

Slawomir approved readable Docker tags that can include versions of major components, including a Drift compiler and framework. An image may have multiple tags. Record exact component versions as image labels. At Job admission, show the selected tag and pin its resolved digest for each selected worker image. Attempts record the digest actually used. Moving a tag affects future selections only. Switching a held Job requires an explicit owner decision. Component-version search and an environment catalog can wait. This direction applies to future image-selection work; the current SCH-2n Job continues under its existing scope.
