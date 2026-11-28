# Proposal: the replay rule for `approve-design` under SCH-2n (W386836)

- **Author:** K (`baton.claude`), claim 386868, 2026-11-28. Proposal only, for owner decision. It changes no source,
  no DESIGN text and no test.
- **Basis:** SCH-2n as committed in `6ac92941` (`v12/DESIGN.md`), this dossier's FINDING (M386854 entry) and PLAN,
  and the Job Store journal at that commit: `JobStore.transact` / `replay` / `operation_record` in
  `v12/python/src/baton_v12/job_manager/store.py`, and the `job_integration` operation shape.
- **The open question:** N1 of `review-2026-11-28T15-52-29Z.md`. SCH-2n says "exact replay returns the original
  receipt", "conflicting operands under an existing decision identity" refuse, and a fresh approval after a hold
  gets a distinct receipt. It does not say what the decision identity is.

## Recommended rule

1. **An approval epoch on the continuation.** The Job's single design continuation row carries an integer
   `approval_epoch`.
   - It starts at 0 when the design review makes the Job eligible.
   - It increases by one in the same Job Store transaction that records a hold: the replacement or withdrawal of a
     bound ruling before launch.
   - Nothing else changes it. Status shows it beside "Awaiting design approval".
2. **Decision identity = (Job, epoch).**
   - Operation ID: `job.design-approved:` + `digest({"job_id": <Job>, "approval_epoch": <n>})`.
   - The caller sends the epoch it was shown, as an expected epoch, like rename's expected name version in the
     W386374 design.
   - `<Job>` is today's Job ID, and the Job UUID once W386374 is implemented.
3. **Signature = the whole SCH-2n binding.** That is: Job and Work; design checkpoint, head and tree; the accepted
   verdict ID; the owner; the work scope, test scope and verification; each bound ruling's ID and content digest.
4. **The journal decides, as for `record-integration`.**
   - **Same identity, same signature:** `store.replay` returns the stored receipt bytes, at any time, including after
     the epoch has moved on.
   - **Same identity, different signature:** refused as an operation collision, naming the recorded decision. Nothing
     is written.
   - **New identity:** valid only when `n` equals the continuation's current epoch and the continuation is awaiting
     approval. Otherwise refused as stale, and nothing is written. The `perform` step re-reads the epoch inside
     `BEGIN IMMEDIATE`. It commits the receipt, and points the continuation at it as eligible, in one transaction.
5. **A replay never changes eligibility.** Returning a receipt is a read of the journal. Only a commit under the
   current epoch makes the continuation eligible.
6. **Launch is per continuation, not per receipt.** There is one continuation per Job. Launch authorization checks,
   in the same transaction that reserves the code episode, that:
   - the continuation's approved epoch equals its current epoch;
   - every bound ruling is still current.

   The existing episode derivation and reservation then make a repeated sweep a replay. The Job gets at most one
   implementation launch, however many receipts it has.

## The three cases

| Case | How v12 identifies the decision | Receipt returned | Implementation launches |
| --- | --- | --- | --- |
| **1. The reply is lost and the owner retries after a restart** | The same (Job, epoch 0) and the same operands give the same operation ID and signature. | The original receipt R0, byte for byte from the journal. If R0 never committed (the crash was before commit), the retry is the first commit and creates R0 then. | **One.** The continuation committed with R0, or with the retry. The sweep after restart reserves one episode; later sweeps replay it. |
| **2. Two clients submit the same approval at once** | Both send (Job, epoch 0) with identical operands, so the operation ID and signature are the same. `transact` re-reads inside `BEGIN IMMEDIATE`; the second caller finds the first one's row. | **Both get R0.** One commits it and the other replays it. If the operands differ (for example a different scope), the second is refused as a collision and told R0. | **One.** One receipt and one continuation. |
| **3. A bound ruling is replaced before launch, so the owner approves again** | The hold moves the epoch from 0 to 1 and blocks dispatch. The fresh approval is (Job, epoch 1): a new identity whose signature binds the current ruling snapshot. | **R1, a new receipt.** Replaying the epoch-0 request still returns R0, but R0 cannot reopen dispatch, because its epoch is no longer current. A new-epoch request for epoch 0 is refused as stale. Both receipts stay readable. | **One in total.** None while held (R0's epoch is stale at launch authorization), and one after R1, on the same continuation, Job and design Work. If the replacement lands just before launch authorization, that check refuses and the hold wins. |

## Why not a smaller identity

| Candidate identity | Fails | Why |
| --- | --- | --- |
| **Job alone** (the `job_integration.operation_of` shape) | Case 3 | The fresh approval would collide with R0 and be refused, so a hold could never be lifted. |
| **(Job, design checkpoint, ruling-snapshot digest)** | Case 3, A→B→A | Replace ruling A with B and then restore A. The snapshot digest equals R0's again, so the fresh approval would be refused as a collision or replay R0, and the superseded approval would come back. SCH-2n forbids that. |
| **A caller-supplied key** | Cases 1 and 2 | A client that lost its key, or two clients that each make one, produce two receipts for one decision. It also depends on the public replay-key interface that W386374 leaves open. |

The epoch is the smallest thing that separates "the same decision again" from "a new decision after a hold". The
store assigns it and the status shows it, so the client never invents it.

## What this would change, if selected

- **DESIGN (one sentence, owner-approved text).** Proposed addition to SCH-2n, after "Exact replay returns the
  original receipt.":

  > An approval's decision identity is the Job and the continuation's approval epoch, which starts at zero and
  > advances only when a bound ruling is replaced or withdrawn before launch. Its operands are the rest of the
  > binding. A request for an earlier epoch replays that epoch's receipt or is refused, and never makes the
  > continuation eligible.

- **PLAN acceptance:** replace "conflicting reuse of an approval identity" with these cases:
  - a different scope under the same (Job, epoch) is refused;
  - a new-epoch request for a stale epoch is refused;
  - two identical concurrent requests return one receipt;
  - A→B→A ruling replacement needs approval at epoch 2, and replaying R0 leaves the hold in place.
- **Implementation scope:** unchanged from `review-2026-11-28T15-16-33Z.md`, except that the continuation row gains
  `approval_epoch` and launch authorization compares it.

## Owner decision requested

- **A (recommended):** adopt the (Job, approval epoch) rule above. Add the sentence to SCH-2n and the cases to PLAN
  before implementation is selected.
- **B:** leave the identity to the implementation, with the three cases above as its acceptance.
- **C:** another rule. The table of rejected identities shows what it must avoid.
