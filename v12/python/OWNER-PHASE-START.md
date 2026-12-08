# Owner-directed Start on an existing Job

The authenticated installed host CLI accepts:

```sh
/absolute/instance/distro/baton-v12-stack manager start-phase \
  --instance /absolute/instance/instance.json --job JOB \
  --phase implementation --operation OWNER-UNIQUE-REQUEST-ID \
  --body 'Apply the prepared correction and retain concise evidence.'
```

Use the installed stack command. The equivalent prepared-source entry point is
`python -m tools.stack_command manager`. The phase is a declared template phase name, stage ID or an unambiguous
`implementation`, `review`, `design` or `design-review` kind. Omit `--body` to use
the normal role, inputs, process and output contract. Ordinary thread notes never
schedule execution.
The existing MANUAL `start-phase` command without `--operation` remains available.

The installed owner must have the scoped `start-phase` capability; new bootstrap
owner grants include it. Existing installations require their normal explicit
capability grant before using this new action. The command works while the manager
serves: it durably queues the request and the sole manager performs it between
sweeps under its existing execution guard. With no serving manager the command
performs the same operation under that guard. A response still pending after
30 seconds names the request; repeat the exact command for its final receipt.
No routine supervisor stop is needed.

Start requires positively settled prior runtimes and an accounted current
Authority assignment. It can settle an ended reservation as described below;
active or uncertain writers still refuse. It refuses
completed owner integration/disposition receipts and admitted publication successors.
For a rejected review, it routes the Work while still fenced, then uses the
cleanup owner's recorded absence proof to discharge that review's exact runtime
gate. Unrelated or unresolved gates remain closed.

An unintegrated checkpoint can be reviewed again after acceptance or rejection.
The new attempt becomes current; the old outcome stays readable as history.
Integration and dependent actions wait for the new outcome, including while the
new reviewer has not answered or reports uncertainty. Only its new verdict governs
the next transition. Historical verdicts, receipts and messages are never rewritten.
Control schema 19 remains readable; the first Start upgrades its verdict table to
schema 20 atomically under instance ownership, removing only the obsolete unique
checkpoint constraint. Other schema versions retain their existing refusal rules.

Every deliberate request uses a new operation ID and creates a fresh attempt on
the same Job and Work. Retry the identical ID and operands after interruption;
it returns the original receipt and attempt, including across restart and
concurrent callers. A pending request fences ordinary scheduling until its exact
retry completes or an explicit owner withdrawal finishes. Never change operands under an existing operation ID. Committed
replay precedes runtime and deadline admission checks. New starts retain the
original Job/stage clock origins and refuse expired, cancelled or fenced Jobs.
They do not consume automatic correction rounds or grant additional budgets.

For a failed publication with a positively settled retained producer, provide
`--candidate /absolute/candidate.json` with exactly:

```json
{
  "attempt_id": "ORIGINAL-ATTEMPT",
  "base": "FULL-40-HEX-DECLARED-BASE",
  "head": "FULL-40-HEX-RETAINED-HEAD",
  "correction": {"path": "/absolute/correction.patch", "digest": "sha256:HEX"}
}
```

Add separate concise evidence with repeated
`--evidence '{"path":"/absolute/evidence.txt","digest":"sha256:HEX"}'`.
References are exact UTF-8 regular files, at most 32 KiB each, with a combined
40 KiB input bound and the ordinary inbox delivery bound. Keep full logs in
retained worker evidence areas. Git binary patches can describe deletion of a
large generated file compactly. The host validates the original writer, line,
base and current retained head, checks and applies the correction only in a
disposable Git clone, and rejects symlink/submodule changes. It never imports
correction bytes into the product checkout. The implementation worker receives
the original retained line and the exact journalled correction and evidence in
its attempt-bound inbox before its provider starts. It must apply and verify the
correction under its normal contract; independent native review then receives
that exact verified checkpoint.

Read-only stage status includes `owner_starts`, `owner_start_pending`,
`owner_start_history` (original intent, refusals and withdrawal), fresh
attempt identity and ordinary state. Historical failures, results, approvals and
verdicts remain recorded. An old publication approval cannot race a pending or
completed same-Job Start into admitting a separate recovery successor.

Per the 2026-12-07 owner retry ruling, retry opens one replacement attempt for
the same phase of the same Job across every supported role. A replacement is
admitted only after the exact prior writer can no longer write, settled through
the accepted settlement owners; a retry held on that proof names the specific
outstanding settlement (the exact attempt and its obligation) to the operator.
An interrupted never-released writer's retained commit is frozen as its recovery
checkpoint — committed and mid-write progress preserved, never accepted — and
the replacement implementation resumes its edits against the original base.
A replacement review stays pinned to the exact candidate checkpoint and can
resume owner notes and test evidence. A `design` phase retry resumes the
retained draft against the original brief; it takes no candidate, advances its
design-review pair, and is refused once the design is approved — a deliberate
change of base or objective uses derived Work. Replaying the same retry,
including across manager interruption and restart, yields exactly one
replacement attempt. `sh v12/python/verify-same-job-retry.sh` is the selected
deterministic verification of these cases.

An ended attempt whose exchange answered but whose phase report is missing can
be restarted with the same command. Start asks the original allocated worker to
prove the exact runtime absent, its launch settled and token returned, and to
exclude custody writers and writable container mounts. It retains the workspace
and exchange through the shared cleanup owner, then releases only that attempt's
reservation. A missing review report ends its old attachment without creating a
verdict; review restarts on the original candidate without rerunning implementation.
An implementation restart retains the clean original Git head as its recovery
checkpoint. Optional instructions and evidence reach the new attempt normally.
A dirty or otherwise unreadable retained line remains a reported consumption
blocker; Start does not reset or discard it.

Start refuses a `recovery-required` allocation and does not clear provider context,
credential, attribution, eligibility or Job-control holds. A separate gap remains:
this version has no durable provider-wide owner quarantine independent of an
attempt reservation. Reservation release is not proof of provider eligibility.
Adding that quarantine and its owner release policy requires separate work.

An obsolete unadmitted selection can be permanently fenced with authenticated
`withdraw-start --start-operation ORIGINAL --operation RECOVERY --reason TEXT`
after explicit ordinary manual takeover. See [the installed recovery procedure](DEPLOYMENT.md#abandon-an-unadmitted-ordinary-start).
Incomplete reconciliation continues to block scheduling and closure; completed
withdrawal permits ordinary commented closure and archive, without restoring
historical integration acceptance. Exact retries preserve the original receipt.
