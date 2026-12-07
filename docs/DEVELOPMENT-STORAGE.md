# Development files and recovery

Development must be recoverable on another computer. An untracked file, a
local commit without a separate copy, or a persistent local directory alone
does not establish that recovery is possible.

| Class | Examples | Where it belongs |
| --- | --- | --- |
| Preserve | Source, tests, fixtures, dependency locks, instructions, decisions, handoffs, required acceptance evidence | Tracked repository paths, committed by the owner and copied to the repository's durable remote or backup |
| Disposable | Rebuildable packages, caches, virtual environments, scratch runs and intermediate outputs | Explicitly ignored paths; use disk-backed `work/scratch/` for development scratch |

Use `/tmp` only for short-lived temporary files, such as compiler side effects.
On this host it consumes memory and does not survive reboot. Do not put
continuation checkpoints, sole copies of evidence, or substantial scratch runs
there. Persistent scratch may also be deleted: promote necessary results to
the owning dossier before relying on them in a handoff.

For required artifacts unsuitable for Git, keep a checked-in manifest with
their durable storage locator, content digest, purpose and retrieval steps.
Verify retrieval before relying on that copy. Credentials belong in an
appropriate secret store, with setup instructions in the repository.

Work dossiers support ongoing work and short-term history. They may be
removed. Product code, builds, test collection, test runners and verification
must work with all development dossiers and past run output absent. If a test
needs an independently reviewed reference, keep the required bytes with the
version's test fixtures. Generate ordinary setup data inside the test's own
workspace. Preserve lasting product decisions in versioned documentation.

Before a checkpoint, identify changed and untracked source and test inputs
and include required recovery instructions. Label unfinished work honestly. Slawomir owns
staging, commits and transfers through Git; agents prepare and verify changes.
A clean status alone does not prove recoverability, since ignored files can
still contain accidental dependencies.

Cleanup must name specific disposable paths and their regeneration procedure.
Do not use bulk deletion or new ignore patterns to hide unclassified work.
Keep live coordination state outside the product repository and recover it
through its supported backup procedures; repository records do not replace
the authoritative Baton ledger.
