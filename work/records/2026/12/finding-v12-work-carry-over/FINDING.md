# FINDING: carrying a Job's work to a new Work on a newer base

Status: proposed. The owner has chosen the direction (§2). The rules in §3 are approved in two layers:

- **Invariants, for approval now:** CARRY-1, -2, -3, -4, -7 and -9. They state what must always hold. Once approved, pin them here with their date and reflect them in `v12/DESIGN.md` before implementation.
- **Mechanism, settled by design review:** CARRY-5, -6 and -8. They describe how the carry works, and stay proposals until a reviewed design for the carry operation is approved. Fixing them now would decide details before they have been designed.
- **CARRY-10 (drift report)** is an independent, read-only deliverable. Approve it separately; it can ship first.

Recorded by Claude (reviewer and discussion) on 2026-12-01. The Work binding is pending; see PLAN.

## 1. Observation: Job a1d0220f (2026-12-01)

- **The base was fixed when the Job was created.** Job `a1d0220f-3c1f-45a6-b98f-267f85ed3895` ("Prove ended attempts have no remaining writers without per-retry sudo") was requested with `source_selection: installed`. Its line was created on the then-installed source `58ba27a7`.
- **Main moved during the design phase**, which took about 9 hours:
  - `378a4326`: release the exact authority claim when settling.
  - `391b1777`: Claude credential binding. This adds a writable provider-home `.claude` bind and a read-only credential-file bind in `oci.run_vector`.
  - `5fbf8dd2`: prerequisite gating at scheduler admission.
  - `81f018fd`: REV-9 disjoint edits.
- **The installed runtime moved too.** `81f018fd` is now installed.
- **The approved design requires behaviour the line does not contain.** The design was approved at line head `a19de531`, which is `58ba27a7` plus `v12/ENDED-ATTEMPT-WRITER-PROOF.md` only. It requires preserving `378a4326`'s settlement order, and its §3.5 forbids reproducing that on the stale base.
- **The implementer stopped.** Implementation attempt 3 escalated question `message-637259be5ccb99b5105184e1`: `378a4326` is not in the line repository, so its preservation cannot be verified. That stop was correct.
- **The other drift overlaps this feature's code.** The writer proof, the launch overlap check and the re-check before reuse all live in `oci.py`, beside the mounts `391b1777` added.

Source-confirmed facts (main `81f018fd`):

- **One line per (Authority, Work), with an immutable base.** `review_lines` is `UNIQUE (authority_uuid, work_id)`, with one immutable `declared_base` (`worker_manager/schema.py` ~919). A new Job on the same Work with another base refuses: "this Authority and Work already own a line under different immutable operands" (`review_cycles._reserved_line`, ~1723).
- **A new line starts with head equal to the base** (`checkpoint_profiles.materialize`). There is no way to seed it with earlier work.
- **The base is threaded through much of the system:**
  - the Job document (`line_declared_base`, `creation_ports`);
  - the worker task (`job_task`);
  - admission (`role_capability`);
  - review (`review_driver`: claim base equals line base);
  - the verification context (candidate base equals task base);
  - recovery paths, the integration bundle and Owner Start candidates.

  About 26 source files read it.
- **Existing input channels are too small for real implementation work.** Owner answers are text only, at most 16 KiB. Owner Start `--candidate` corrections are at most 32 KiB and require `base == line.declared_base`.
- **Precedent from this session.** On 2026-11-30, candidate `0b91e2ed` re-applied the accepted project-filter change `3cd1de98` onto newer main `635d0463`, with one manual resolution in `projection.py`. It was then independently reviewed to confirm both behaviours survived and nothing unrelated was introduced. That is the proposed flow, done by hand.

## 2. Owner direction (2026-12-01, in review discussion)

1. **Workers and agents never advance their own base.** A Job does sometimes need to catch up.
2. **Adopt a new Work when catching up.** Bases stay immutable, for safety. Refreshing a base inside a Job was considered and rejected (§4).
3. **Prior work must not be lost.** Drift can happen at any point during implementation, not only between design and implementation. The progress so far has to move to the new Work without going through main:
   - fold the newer upstream into a side branch;
   - carry the result over to the new Work;
   - resume there.

   Integration into main happens only when the work finishes, as in ordinary multi-contributor Git.

## 3. Proposed rules

**CARRY-1. Bases are immutable.** *[invariant]* A line's base never changes. Catching up creates a successor Work and Job whose line is based on an exact upstream commit, by default the installed source. The predecessor's line, custody, checkpoints and verdicts are kept unchanged as history.

**CARRY-2. Only the owner decides.** *[invariant]*
- Only an authenticated owner operation creates a carry-over successor.
- A worker or reviewer can request one by escalating a question that names the missing upstream commits, as `a1d0220f` did. It never fetches, rebases or selects a base itself.

**CARRY-3. Carry only durable checkpoints, at a quiet point.** *[invariant]*
- The source of a carry is one frozen checkpoint of the predecessor line: its exact base, head and tree. It is never a live workspace.
- The predecessor's Job must have no running attempt. Normally it is held on a question, between episodes, or stopped by the owner.

**CARRY-4. The successor's base is an upstream commit, and the carried work stays reviewable.** *[invariant]*
- The successor's base is the upstream commit, never a side-branch commit that contains carried work. Otherwise later review would treat that unreviewed work as base and never judge it.
- The carried work arrives as content above the base: the first commit in the successor line, with provenance recorded. Its final candidate is the whole delta from the new base, so the work is judged in full.

**CARRY-5. The port is a normal, reviewable step.** *[mechanism]* Fold upstream into the predecessor's delta (predecessor base → checkpoint head), in a disposable copy:
- **Clean replay or merge:** the result seeds the successor line directly. Use replay for linear history; use a merge only when replay cannot express the change.
- **Conflict:** the successor's first episode is "port this delta onto base Y". A worker does it as assigned work, it is reviewed like any correction, and the conflicted inputs are supplied as retained material.

Nothing is resolved silently, and the owner is never required to resolve by hand. The owner may still supply a resolution as an input.

**CARRY-6. Delivery that scales.** *[mechanism]* The carried delta and its provenance travel as an immutable digested bundle, not as answer text or a 32 KiB correction. Reuse the bundle and custody pattern of `integration_bundle`. The successor line receives the needed objects through that bundle, so it never has access to the protected repository.

**CARRY-7. Approvals carry only for identical bytes.** *[invariant]*
- Design approvals and accepted verdicts carry to the successor only if the ported delta is byte-identical to what they certified. A doc-only design always qualifies.
- Anything else needs re-approval or review in the successor.
- Every reuse records why it was allowed.

**CARRY-8. Close and forward the predecessor.** *[mechanism]*
- The owner closes the predecessor Job and Work with a forwarding link to the successor: Work ID, line, carry receipt.
- Dependency edges that pointed at the predecessor are moved to the successor in the graph. Whether a supported operation for this exists is still open.
- Questions and rulings still in force are restated in the successor request or ruled again. They are not inherited implicitly.

**CARRY-9. Receipt and replay.** *[invariant]*
- One owner operation with a stable ID records a receipt containing:
  - the actor;
  - the predecessor Job, Work, line and checkpoint (base, head, tree);
  - the successor's base;
  - the delta and bundle digests;
  - whether the port was clean or a port episode was opened;
  - which approvals carried.
- An identical retry replays the receipt. Different operands refuse. An interruption converges on exactly one successor.

**CARRY-10. Drift report at decision points (read-only).** *[separate deliverable]*
- At design approval and at each owner Start, report how far the installed source has moved past the line's base.
- The report shows the number of commits and those touching paths the line changed or the design names.
- It changes nothing. It only lets the owner choose to continue or carry before more work is built on a stale base.

## 4. Rejected alternative: refreshing the base inside a Job

The alternative was to move a line's base within the same Job and Work, replaying its delta, with approvals carried by delta digest. It was rejected on 2026-12-01 for these reasons:
- The base is an identity input across about 26 source files and two stores: the Job document, the task, admission, review, the verification context, recovery and integration.
- A refresh would need a schema migration and cross-store crash recovery.
- Every reader of "the base" would have to choose the right one for each episode. One wrong choice quietly weakens what a review verdict certified.

A new Work keeps every existing invariant and adds only the carry operation. Reconsider only if carries become frequent enough for the cost of a successor to dominate.

## 5. Interactions to settle during design

- **Seeding.** Line materialization currently ends at head equal to base. It needs a seeded first commit from a verified bundle, or a first "carried" checkpoint written by the owner operation.
- **Context reuse.** The successor starts without the predecessor's worker context unless context reuse later supports a carry. The handoff must carry the predecessor's last handoff and open obligations as material.
- **Dependency graph.** Supported owner operations exist: `prerequisite add`, `prerequisite remove` and `dependents` (`authority/prerequisites.py`, `tools/prerequisite_command.py`). Constraints confirmed in source on 2026-12-01:
  - `add` is allowed only while the dependent Work is parked and not yet nominated.
  - `remove` on a nominated dependent requires the manager's allocation fence.
  - The two operations are separate, not atomic.
  - Since `5fbf8dd2`, a dependent is released only by its prerequisite's successful DONE. A predecessor closed without success would therefore block its dependents permanently, so forwarding is mandatory, not optional.

  Safe order without a new operation:
  1. Create the successor parked.
  2. Add the predecessor's own prerequisites to the successor.
  3. For each dependent, add the edge to the successor first, then remove the edge to the predecessor. An extra gate is safe; a missing one is not.
  4. Only after that, close the predecessor.

  A dependent that is already nominated needs the fenced removal path.
- **Integration.** The successor's final candidate declares the new base, so REV-9 disjoint-edit import only has to cover drift after the carry.
- **Repeated carries.** A long implementation may carry more than once. Each successor forwards to the next, and provenance chains through the receipts.

## 6. Acceptance (outline)

Use deterministic focused tests with real line, checkpoint, verdict, Job and Authority owners, and disposable repositories. The cases:
- **Clean carry of a doc-only design.**
  - The successor is based on the new upstream and its first commit is the carried doc.
  - The design approval carries.
  - The next implementation attempt sees the upstream commits.
  - The predecessor is closed and forwarded.
- **Clean carry in the middle of implementation.** The code delta replays, and the final candidate's delta against the new base contains the carried work and the new work.
- **Conflicting carry.**
  - No successor seed is written silently.
  - A port episode is opened with the conflicted inputs, and its result is reviewed.
- **Refusals:**
  - a non-owner actor, or a request from a worker surface;
  - a running attempt;
  - a live-workspace source;
  - an upstream base that does not descend from or contain the predecessor's base;
  - a bundle with a mismatched digest.
- **Approvals:** a non-identical delta never carries an approval.
- **Replay and interruption converge** to one successor and one receipt.
- **History:** the predecessor's checkpoints, verdicts and custody still verify unchanged.
- **Drift report:** it names the overlapping commits and mutates nothing.
- **Integration:** the a1d0220f-shaped case integrates onto the new main without a manual port.

## Owner decision of 2026-12-01

The owner approved CARRY-1, -2, -3, -4, -7 and -9 as written in §3 and selected the manual carry of a1d0220f. This supersedes their pending status above. CARRY-5, -6 and -8 remain design questions. CARRY-10 remains a separate selection. Native Work f86a9f41-W257415419041851774139712830046454049463 binds this dossier under finding-v12-work-carry-over-c1a86807.

### 2026-12-01 — owner approval for the writer-proof successor

K accepted design commit 068ec59f on 81f018fd. The owner adopted C1–C3 in the independent review retained at evidence/manual-a1d0220f/review-2026-12-01T17-52-07Z.md. Require evidence of the exact assignment ending before freeing capacity, derive writer domains from actual launch mounts, and use the current credential policies on 81f018fd. The successor Job thread records the full ruling as main.ruling:515f209aa19cba969e5f0469e5904cdded1b57054dd2e4dee2525d6ea791469f.
