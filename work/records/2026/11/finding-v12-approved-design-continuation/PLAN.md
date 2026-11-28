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
