# Ordinary Job integration proof verification

Owner-selected scope: v12/DESIGN.md and v12/python. All edits are uncommitted.
Affected groups: job_manager and tools-pure. No live provider, engine, Job,
installation or target repository was used. All Git writes were fixture setup.

The requested `just setup && just test-one tests.job_manager.test_job_integration`
passed: 27 tests, 1.424 seconds (test body), zero failures/errors/skips.
See integration-proof-verification.log.

The final focused selection passed: 39 collected, 39 executed, 39 passed,
zero skipped/unrun/failed; 6.842 seconds wall time. Selection, exact IDs,
prepared interpreter/validator versions and output-derived accounting are in
focused.summary.json; final-focused.log retains the verbose supported test-one
output. Separate unittest collection was compared with the started/passed IDs.
This is focused accounting, not a full-group or full-suite claim. The source
identities before/after match; they describe the tested v12 source before these
evidence files were copied into the checkout.

An earlier exploratory selection of the integration module, complete
owner-phase-start module and complete observation module ran 176 tests in
84.876 seconds with one error: InstalledFieldShape could not read its fixture's
publication-instance/instance.json. The exact traceback is retained in
exploratory-failure.log. This is not a passing broader-run claim. Its other
175 tests passed; the final focused run separately verifies both changed
owner-phase tests and the relevant observation class.

Test changes preserve journal/race assertions while supplying a trusted test
adapter instead of caller-asserted target trees. The two owner-phase tests use
the real Git adapter and real retained line repository. New tests use real
Git repositories plus simulated accepted-candidate/control readers; the normal
owner CLI test simulates instance/auth binding, with a separate authentication
refusal case. They do not claim live provider or installation coverage.

Native Git proof selects --reference refs/heads/<branch>, with the existing
--repository and --commit operands. It verifies retained reviewed objects from
the control-bound line, hashes literal object bytes, compares unchanged touched
preimages and the complete resulting tree, and reads no index/worktree content.
It supports bounded single-parent history, regular files/executable files and
symlinks; merges, submodules, non-UTF-8 paths and empty subtrees refuse. Existing
exact-tree CLI use without --reference remains available. Opaque non-Git proof
is demonstrated by a deterministic trusted adapter in tests only.

Worker inbox checked through sequence 0 before handoff: no new entries; no
standing owner rulings were returned. No clarification request is pending.
