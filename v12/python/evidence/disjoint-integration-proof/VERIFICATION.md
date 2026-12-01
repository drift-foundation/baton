# Disjoint reviewed Git changes — verification

Base: `58ba27a787f095876b25ffc40f2e286afc128ab2`.
Affected logical group: `job_manager`. No registry or expected existing behavior
was removed. No live operation, provider, deployment or protected repository was used.

Implemented the owner-approved REV-9 correction in the Git adapter only. Changed
whole-file preimages require regular UTF-8 text without NUL, identical modes,
and exact unique context-bearing hunks. Three context lines (or the available
edge context) are protected; drift inside that context conservatively refuses.
An equal-block mapping independently checks the intervening delta. Reconstruction
hashes exact blob bytes in memory and compares the complete result tree; it does
not invoke apply, write objects or touch the target index/worktree.

Prepared environment: `TMPDIR=/scratch BATON_V12_VENV=/scratch/venv just setup`.
Final selected command, from `v12/`:
`just test-one tests.job_manager.test_job_integration`.
Result: 30 collected, 30 executed, 30 passed, 0 failures/errors/skips/unrun;
unittest duration 1.133 seconds. Post-run collection matched every verbose-log
identity; this was a focused test-one run, not a full-suite/accounted group run.

New deterministic fixtures exercise two text paths, multiple shifted hunks,
insertions/deletions, CRLF and absent final newline through record-integration.
The positive uses the owner CLI, distinct evidence and target repositories,
dirty index/worktree snapshots, restart and byte-identical receipt replay.
Negatives cover overlap, changed/missing/duplicated context, ambiguous base,
binary/non-UTF-8 data, mode/type drift, extra target changes, lost intervening
bytes and intervening merge history. Existing authentication, exact-tree,
opaque-adapter, retained-evidence and historical replay tests still pass.
Accepted-candidate/control readers are simulated; Git repositories and reads,
CLI composition and Job receipt persistence are real.

Logs and JSON ledger remain outside the proposal at
`/scratch/disjoint-proof-final.log` and `/scratch/disjoint-proof-final.summary.json`.
The ledger includes collected/executed ids, interpreter/validator, base and tested
file hashes. Earlier logs retain a fixture-reset error (6 subtest errors), its
correction (29 passing tests), and final added history coverage (30 passing).
`git diff --check` passed. No full suite was selected.
