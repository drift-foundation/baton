# Nine-worker deterministic qualification

This implements the reviewed design at `48abfea211309f18f67f053820ae671f371c1161`.
The retained [design proposal](https://github.com/drift-foundation/baton/blob/574d87cd508fe067b29c4c9df8683ac83e0a73fc/v12/NINE-WORKER-QUALIFICATION.md) describes the
pre-implementation inventory; [DESIGN](../../../../docs/DESIGN.md) now specifies the new
behavior. Field installation and live provider qualification remain separately
selected. No live concurrency or provider throughput claim is made here.

`design-code/2` freezes four stages: design, design-review, implementation and
review. Assignment roles are design, review, implementation and review. The
reviewer remains independent and sticky across both phases. Required diversity
constrains code selection against that reviewer; preferred diversity preserves
stickiness. Codex Default and Codex Pushcoin count as one provider. Owner approval
still binds the exact accepted design and gates code launch. `design-code/1`
retains its frozen template and descriptor bytes and its original two-stage,
same-implementer continuation.

Compose designers with the normal `pool compose-worker --role design`, an
explicit provider selection and `--template-version design-code/2`. A designer
gets a distinct `*-fresh-design` profile and an actual delivered design role.
Composition rejects designer/reviewer and designer/implementer identity sharing.
Ordinary creation can select `--design-profile`, `--implementation-profile` and
`--review-profile`; unpinned selection uses the normal pool. A three-worker pool
without designers refuses the new template before launch. Designers share the
existing producer scheduling lane but are eligible only for design stages.
Each configured slot needs its own worker, canonical principal and private
provider home; the execution-line owner continues to serialize phases within a
Job and isolate lines across Jobs.

## Evidence and reproduction

Affected logical groups: `tools-pure`, `job_manager`, `manager-pure`. No full-suite,
engine, install or live-provider checkpoint is selected. From `v12/`, run
`just setup` once, then from the repository root:

```sh
python3 v12/python/tests/scenarios/nine-worker/run.py in-flight /scratch/nine-final/in-flight
python3 v12/python/tests/scenarios/nine-worker/run.py workflow /scratch/nine-final/workflow
python3 v12/python/tests/scenarios/nine-worker/run.py matrix /scratch/nine-final/matrix
python3 v12/python/tests/scenarios/nine-worker/run.py focused /scratch/nine-final/focused
python3 v12/python/tests/scenarios/nine-worker/run.py providers /scratch/nine-final/providers
```

For independent concurrent matrix shards, replace `matrix` with `matrix-ordinary`,
`matrix-design`, and `matrix-legacy`, each with a separate output directory.
Use fresh output directories on disk outside the checkout. The wrapper runs the
supported `just test-one` recipe with the prepared interpreter. It independently
collects exact ids, reconciles verbose started/passed ids and executed count,
rejects skips/unstarted cases/duplicates, records durations and verifies unchanged
content-bound source identity. Logs, JSON ledger, source identities, header and
SHA-256 manifest stay together outside the product change. `workloads.json`
retains the complete configurations, input/configuration digests, progress and
launch/settlement observations, actual context locators and completion counts.
Only fake credential references occur in those configurations.

The matrix exercises real creation, scheduling, worker delivery, publication,
review, approval and ending owners with synthetic engine/provider boundaries.
`NineWorkerQualification` pins three separate Jobs to cover all nine slots;
`Comparison` additionally runs unpinned Jobs. Progress hooks run at the actual
fake-provider invocation boundary. A logical barrier holds all launched attempts
until the next settlement sweep: multiple provider progress observations inside
that interval record logical scheduling progress, including each subscription.
This measurement counts progress events within the same logical tick. The fake
provider calls execute sequentially, so this trace alone cannot establish two
workers making progress while both provider calls are in flight. Completion means every required stage and independent review
completed, with code continuation launched where applicable; human integration
is separate.

The comparable workload is six ordinary Jobs in each pool with identical frozen
source and scripted inputs. The separate design pipeline is nine `design-code/2`
Jobs in the nine-worker pool. The legacy baseline is nine `design-code/1` Jobs in
the three-worker pool; it is not an identical-semantics speed comparison. The raw
result reports measured maximum overlap/progress and per-tick completions rather
than assuming nine slots imply nine concurrent executions.

`DesignCorrections` exercises rejection in both phases, restart and approval
replay, retaining three distinct actual home paths and the same role assignments.
Sticky-assignment tests cover required/preferred diversity, producer alias
exclusion, unavailable capacity and existing reassignment/recovery behavior.
Existing pool/source/context tests cover principal and writable-root rejection,
allocation races, shared-subscription capacity, source isolation and attribution.

Test expectation changes: template/contract inventories add only `/2`; the
creation test now expects the existing generation-2 default of 7200 seconds.
The legacy native-handoff fixture explicitly selects 3600 seconds to match its
frozen generation-1 profile. Neither change alters product execution limits.
New tests belong to the existing parallel execution registry and `tools-pure`.

`InFlight` separately dispatches a designer Job and an ordinary implementation
Job to distinct workers sharing each of the three synthetic subscription profiles.
The already-dispatched worker turns run in separate forked processes so container
root globals cannot leak between them. At the normal provider invocation seam,
the first call enters and waits; the second enters before either can return.
Explicit parent/child handshakes then require both calls to write observable
progress into their distinct execution checkouts before either is released.
The same event-order detector sees no overlapping progress in each subscription's
serial control, which finishes the first turn before starting the second.
Thirty-second message bounds and terminate/join/kill cleanup bound failures;
no sleeps or elapsed-time throughput inference establish overlap. The manager
is quiescent during these worker turns, then the separate matrix exercises full
Job completion. Raw `in-flight.json` retains turn identities and event order.

All current runs are producer evidence. The independently classified verifier
prerequisites and unchanged approved command are retained in
[VERIFIER-DIAGNOSIS.md](https://github.com/drift-foundation/baton/blob/574d87cd508fe067b29c4c9df8683ac83e0a73fc/v12/qualification/nine-worker/VERIFIER-DIAGNOSIS.md). Independent verifier execution
remains pending the separately selected layout repair.
