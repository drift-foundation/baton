# First milestone · review SCH-2n before implementation selection

W386836 covers an opt-in frozen template, the v12 approve-design operation, shared approval status, delivery of the approved assignment, and dispatch through the ordinary manager. The corrected normative hunk is in evidence/DESIGN.patch. K reviews it against M386849. Implementation, integration changes and field execution await separate selection.

## Joined deterministic acceptance case

1. Create an opted-in Job through v12. Drive deterministic design and independent design review to an accepted checkpoint. From supported reads capture the original Job ID, the design Job’s recorded Work binding, checkpoint, head, tree and verdict ID. Publish standing rulings including an explicit replacement. Inspect the proposed work scope, test scope and verification through v12. Sweep before approval and check that code has not started.
2. Approve through the v12 CLI as the authenticated fixture owner. Install a named test seam immediately after the Job Store commits both the approval receipt and the pending continuation, before a scheduling sweep can consume it. Stop there. Reopen the stores and confirm the committed pair is readable. Require zero code episodes, attempts, worker reservations, exchange commands, runtime launches and provider calls at this cut. Check rollback at a pre-commit interruption separately: neither receipt nor continuation may be visible.
3. Restart the manager on those stores. Replay approval from a fresh client and run repeated sweeps. Require the original receipt and exactly the original Job. Compare the new code attempt’s Work directly with the design Work captured in step 1. Require one code episode, attempt and reservation, one implementation runtime launch at the engine seam, one worker command at the exchange and one provider invocation. Replay after launch and restart again; effect counts stay at one.
4. Inspect actual worker input: the approved design bytes, head/tree/checkpoint, implementation work and test scopes, verification and the active ruling texts with their IDs and content digests. The replaced ruling remains readable as history. Complete code implementation. Check that its review attaches to the code checkpoint and the design verdict remains separately readable.

## Negative and compatibility cases

- Run a sibling fixture with an existing ordinary template. Accepted review keeps its existing outcome, produces no design-approval item and schedules no code continuation. Confirm existing template bytes are unchanged.
- Refuse unauthorized approval, stale revision, foreign or non-accepted verdict, and conflicting reuse of an approval identity with changed scope, verification or ruling set. Check that receipts, continuation and effect counts stay unchanged.
- From the post-commit cut, separately replace and withdraw a bound ruling. After restart and sweeps, require a visible hold and zero launches or provider calls. Replay the original approval: its receipt is readable and the hold persists. Fresh owner approval binds the current snapshot and returns a distinct receipt. Both receipts stay readable. Repeated sweeps and replay launch once on the same Job and design Work. Exercise the ordering where replacement wins immediately before launch authorization.
- From the same cut, add a ruling without replacing a bound one. Confirm inbox delivery, unchanged approval binding and one eligible launch.

Use the real approval, review, store, allocation and worker delivery boundaries with deterministic engine and provider fixtures. Keep the five existing controls identified in evidence/transitions.log. The joined cases are planned verification.

2026-11-28, K (baton.claude), claim 386860: M386855 ACCEPTED for owner checkpoint. See review-2026-11-28T15-52-29Z.md.
- **Spec:** SCH-2n (evidence/DESIGN.patch, sha256 56da9fbc…) is accepted as normative text.
- **Next milestone:** after the checkpoint, owner selection of the implementation slice named in
  review-2026-11-28T15-16-33Z.md, "Smallest implementation scope". The joined cases in this PLAN are its acceptance.

2026-11-28, K (baton.claude), claim 386868: proposed the approve-design replay rule for owner decision (evidence/approval-replay-rule/PROPOSAL.md; options A/B/C). It resolves N1 of review-2026-11-28T15-52-29Z.md. Implementation selection waits on this decision if A is chosen.

## 2026-11-28 · Approval replay rule, owner option A (K, claim 386876)

The owner selected A. SCH-2n text: evidence/approval-replay-rule/DESIGN.patch. These cases extend the refusal and ruling cases above. The bullet's "conflicting reuse of an approval identity" now means the same (Job, approval epoch) with different content. The bullet's other refusals stand.

**Lookup order (approve-design).** Only an authenticated owner request reaches it. A refusal changes no receipt, epoch or eligibility.
1. A decision recorded under (Job, epoch) with identical content: return the original receipt. Launch eligibility is unchanged, even if the epoch is superseded.
2. A decision recorded under (Job, epoch) with different content: refuse and name the recorded decision.
3. Nothing recorded under (Job, epoch), and the epoch is not the continuation's current epoch: refuse it as stale or unknown.
4. Otherwise validate the design revision, verdict and current ruling digests. Commit the receipt and eligibility, rechecking the epoch inside the transaction.

**Epoch.** It starts at 0. Before launch, each distinct replacement or withdrawal of a ruling bound by the latest approval advances it once, in the hold transaction. The invalidation's identity is the bound ruling plus its replacing revision or withdrawal record. Replaying that invalidation returns the recorded hold and leaves the epoch unchanged. Launch authorization requires a committed approval at the current epoch whose bound rulings are all current.

**Added acceptance cases** (joined test, deterministic fixtures, from the post-commit cut):
- **Lost reply:** approve at epoch 0, restart, and retry with the same content. The original receipt R0 is returned byte for byte, the continuation is unchanged, and there is one launch.
- **Concurrent identical approvals:** two identical requests at epoch 0 return one receipt to both and make one continuation. A concurrent request with different content is refused naming R0.
- **Replayed invalidation:** replace bound ruling A with B, giving a hold and epoch 1. Replay the same replacement record after restart. The epoch stays 1 and there is one hold.
- **Stale or unknown epoch:** approval at epoch 0 with new content after the hold is refused by step 2. Approval at a never-current epoch, such as 5, is refused by step 3. Receipts, epoch and eligibility are unchanged.
- **A→B→A:** from R0 binding A, replace A with B (epoch 1), then restore A with a new revision record (epoch 2). Replaying R0 returns R0 byte for byte, and the hold and zero launches persist. Fresh approval at epoch 2 binding A returns a new receipt R2. Approval at epoch 1 is refused as stale. R0 and R2 both stay readable. There is one launch on the same Job and design Work.

**Implementation** remains a separate owner selection. The scope from review-2026-11-28T15-16-33Z.md gains `approval_epoch` on the continuation, journalled invalidations, and the epoch check at launch authorization.

## 2026-11-28 · M386882 correction: invalidation follows the replacement chain (K, claim 386884)

This supersedes the Epoch paragraph and the A→B→A case of the option-A section above. The lookup order and the other cases stand. SCH-2n text: evidence/approval-replay-rule/m386882-correction/DESIGN.patch, which replaces evidence/approval-replay-rule/DESIGN.patch, kept as its predecessor.

**Epoch.**
- Before launch, invalidation follows the recorded replacement chain from each ruling message bound by the latest approval: that message, the message recorded as replacing it, and so on.
- Each recorded replacement or withdrawal event on a chain advances the epoch once. The event is identified by its recorded message ID, not its text.
- Replaying or redelivering an event, including after restart, returns the recorded hold and leaves the epoch unchanged.
- A ruling outside every chain is a new inbox ruling. It never advances the epoch, even with text equal to a bound ruling.
- Launch authorization requires a committed approval at the current epoch whose bound rulings are all current.

**A0 → B1 → A2 case (replaces A→B→A):**
- R0 at epoch 0 binds message A0. B1 replaces A0, giving a hold and epoch 1. A2 replaces B1 with A0's text, giving epoch 2.
- Redeliver B1's event after restart, then A2's: the epoch stays 2.
- A delayed epoch-1 approval binding B1 is refused at epoch 2 (lookup step 3).
- Replaying R0 returns R0 byte for byte; dispatch stays held, with zero launches.
- A fresh epoch-2 approval binding A2 returns R2 and makes the continuation eligible.
- R0 and R2 stay readable. There is one launch, on the same Job and design Work.

**Unrelated same-text ruling:** from R0, add message C3 with A0's text, replacing nothing. It is delivered through the inbox, the epoch stays 0, R0 stays eligible and there is one launch.
