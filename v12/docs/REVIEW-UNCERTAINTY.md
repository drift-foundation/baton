# Ordinary review uncertainty and owner recovery

A reviewer may substantiate one existing `baton.review-report/1` verdict, or
write a separate `baton.review-uncertainty/1` object with exactly `schema` and
nonempty `findings`. A retained recovery review also supplies its required
`recovery_digest`. Uncertainty carries no `verdict`. Mixed, duplicate, malformed,
missing, failed-provider and foreign-candidate reports do not create an owner
item by inference and never create acceptance.

The worker preserves the report and findings and publishes a separate
`baton.checkpoint-review-uncertainty/1` claim containing `outcome: uncertain`
and its observed base/head/tree. The host validates the exact attempt,
assignment generation, attachment, checkpoint, retained result and optional
recovery evidence through the same custody and attribution owners as ordinary
review. Claude's contributor requirement remains mandatory; uncertainty does not
bypass it. The three verdicts and historical claim namespace are unchanged.

The serving composition delivers one durable Job owner item addressed to the
existing Authority `native_handoff_routing.decision_recipient` (Slawomir in the
selected deployment), only when that routing names this reviewer. Missing or
conflicting routing explicitly holds rather than guessing a recipient. The
owner item references exact retained report/candidate evidence without copying
model prose into the public queue. Restart and duplicate ending delivery replay
one item; changed binding refuses. There is no verdict, acceptance, correction,
integration or automatic retry.

Once the item is delivered, the review ATTEMPT settles exactly as a verdict
ending's does (09V): the reviewer's assignment is fenced, its review
attachment ends with the line back at `review-ready` on the same checkpoint,
the runtime is cleaned up with retained custody, and the ending and allocation
settle. No `run settle-attempt` is needed. The review STAGE stays without a
verdict: it is `answered`, never `completed`, so no dependency on it opens and
the Run schedules nothing until the owner acts. Plain `status` and every status
view show DECISION with the item's structured exits, its phase names read from
the Job's frozen stage records:

- `run start-phase R --phase <producer> --request-id <fresh-uuid> --body <ruling>`
  (add `--evidence <json-ref>` per reference): another round with the owner's ruling;
- `run start-phase R --phase <review> --request-id <fresh-uuid> --candidate <candidate.json>
  --verification <verification.json> --body <reason>`: the same candidate reviewed
  again, the owner's verification (`baton.owner-verification/1`) bound to it as
  review input. The candidate file names the producing attempt and the line's
  current checkpoint (`attempt_id`, `base`, `head`, `correction: null`). Its
  producer completed, so this is a re-review, not the adoption of a
  verification-failed producer: nothing is recovered or taken over. The review an
  owner approval follows (design-code/2's design review) retries against its own
  pinned design checkpoint and takes no candidate, so its exit has only
  `--verification` and `--body`; that verification must be one
  `baton.owner-verification/1` document for the pinned checkpoint (its producer,
  base and head), anything else is refused. Every Start exit's flags come from the one rule
  owner Start itself enforces (`owner_phase_start.start_inputs`);
- `job cancel J --run R --reason <text>`;
- the read-only `run review-uncertainty-items` below.

The first owner Start of the Run admitted after the item, of any phase, or the
Run's cancellation answers the item: `run review-uncertainty-items` then reports
`state: answered` with `answered_by`, that act's operation id, and status follows
the admitted attempt.

Read the delivered queue through the installed manager:

```
run review-uncertainty-items --jobs /absolute/job-store --authority-uuid AUTHORITY_UUID
```

This is read-only and loads no serving factory, engine or credential provider.
The ordinary operator must consume this queue; it is durable owner delivery, not
an email, a provider call or a fabricated Authority handoff response. The existing
clarification response/escalation channel remains separate and refuses a mixed
response plus uncertainty/verdict.

## Failed first-initialization withdrawal

The trusted host owner can invoke the existing D1 operation through:

```
run credential-recovery-withdraw --control /absolute/control-store --attempt ATTEMPT_ID --receipt RECEIPT_ID --decision OWNER_DECISION_ID
```

The command resolves the exact retained provider selection/home mapping; it does
not accept a guessed home or credential source path. The existing home owner
requires proof initialization never succeeded, unchanged home, and a durably
fenced never-started holder. A successful initialization, changed home, uncertain
or started runtime, wrong receipt or missing binding retains the hold. The
original receipt and decision remain in audit history. Duplicate identical
withdrawal replays that audit. Refusals expose only a closed cause.

Withdrawal does not reseed, authorize a future copy, clear other holds, edit
credential bytes or contact the engine/provider. A separate explicit recovery
selection is still needed before the existing retry-authorization API or a new
execution may be used; the command deliberately offers neither. It provides the
bounded D1 operator surface, not general credential replacement or resume.
