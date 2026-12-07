# Ended-attempt writer proof — successor design addendum

Status: design checkpoint for native independent review. Implementation requires
subsequent explicit owner design approval. This addendum records the binding
C1–C3 approved by owner ruling
`main.ruling:515f209aa19cba969e5f0469e5904cdded1b57054dd2e4dee2525d6ea791469f`
(sequence 4864) and the Owner Start at sequence 4865. It supplements the carried
design without modifying its frozen bytes or historical provenance.

## Checkpoint and provenance

- Selected base: `81f018fd19abfcd9a16454ee44f5542ff09c47e7` (`81f018fd`).
- Reviewed carried-design commit:
  `068ec59fbd52e5b688b490a16523404779d8c571` (`068ec59f`), directly above that base.
- Original design checkpoint: `a19de5315f09a28d036d20991a4bd1117019ef4f`,
  available in the read-only source under `refs/baton/carry/a1d0220f-design`.
- Original Job: `a1d0220f-3c1f-45a6-b98f-267f85ed3895`.
- Original Work: `f86a9f41-W298253381091963873390331936106212452497`.
- Successor Work: `f86a9f41-W188041558362106655093651360918876327627`.
- Carried document: `v12/ENDED-ATTEMPT-WRITER-PROOF.md`, regular mode `100644`,
  Git blob `97e7bee318276f48db3380f41ab68532e2bce8d7`.

The original document's source references and delivery observations remain
historical. The successor implementation targets the selected base above with
the following binding clarifications; its historical source is not a rollback
target. The eventual whole delta requires independent review.

## Binding C1 — attributable authority ending before capacity release

Before releasing capacity require an attributable ending for the exact Work,
participant and generation. If the current claim differs, verify its historical
ending via `assignment_events`. Any legitimate ending owner counts. Preserve
newer claims and hold if evidence is missing.

Preserve the deployed exact-generation release order: writer proof and cleanup,
token return, attributable authority ending, then allocation release. A missing
current claim is not ending evidence. Replay must preserve newer assignments
and release only the original allocation. Deterministic acceptance must cover
historical ending by a legitimate different owner, a newer current claim,
missing ending evidence, and interruption/replay across the release boundaries.

## Binding C2 — derive domains from actual launch mounts

Derive reservation and reuse domains from the actual launch mounts. Cover the
nested writable Claude directory and single-file read-only credential bind,
allow intentional nesting within an attempt, and test both.

Preserve current OCI mount changes and access modes. Domain derivation must
account for the delivered mount topology rather than assuming a flat provider
home. Intentional nesting within one attempt must not defeat fencing against
other attempts. Deterministic acceptance must exercise both mount forms,
cross-attempt writable conflicts, and fresh proof when reusing their governed
regions, while preserving the read-only credential binding.

## Binding C3 — current base and provider credential policies

Use base `81f018fd`, Claude `mounted-readonly` and Codex `seeded-retained` in the
implementation assignment and `DESIGN.md`. Test a fresh Claude launch receiving
refreshed credentials read-only at the consumer path without writing credentials
into its home.

After owner design approval, the implementation assignment and normative update
must carry these exact selections. Preserve the existing OCI credential mounts
and Codex retained credential lifecycle. Use synthetic credentials and the normal
provider boundary for deterministic verification; record assertions without
credential contents. The Claude test must establish refreshed delivery at the
consumer path, read-only access, and no credential copy into its writable home.

## Delivery and remaining gates

This episode adds only this regular, uncommitted addendum. HEAD remains
`068ec59fbd52e5b688b490a16523404779d8c571`; the carried document remains byte-identical.
Independent design review must verify base, head, whole path set, original blob
and mode, and these addendum bytes. The first commit above the base remains the
exact original one-file carry; adapter collection receives the uncommitted
addendum for the owner-authorized two-file design checkpoint.

No implementation, test changes or normative `DESIGN.md` edits are selected in
this episode. The carried local Linux Docker profile, trust-scoped writer proof,
conservative unknown outcome, per-attempt fencing, re-proof at reuse, exact
generation and authority release ordering, and verification boundaries remain
binding together with C1–C3. Implementation follows owner design approval and
requires deterministic tests and independent code review. Supported-engine field
qualification remains separately selected before owner disposition can retire
the workaround. This checkpoint neither performs field operations nor retires
the workaround.
