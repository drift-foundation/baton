# Standalone owner settlement candidate evidence

Implementation for Work `d9ea0096-W75816028551889014947842424904028768138`.
Owner selection is pinned in `v12/DESIGN.md`; operator syntax and refusal/retry
behavior are documented in `v12/python/DEPLOYMENT.md`.

## Verification

From `v12/`, with `TMPDIR=/scratch` and `BATON_V12_VENV=/scratch/venv`:

```sh
just setup && just test-one tests.tools.test_stopped_settlement_command tests.tools.test_owner_phase_start
```

48 collected independently with the prepared interpreter, 48 executed, 48 passed;
zero failures, errors, skips, missing or unexpected tests. Test duration 107.193s;
setup plus command duration 107.498s. This is focused `test-one` evidence with an
independent collection comparison, not a full-suite or `test-group` accounting
claim. The selected test group is `tools-pure`; affected production owners are
Job scheduling and worker custody/runtime settlement.

The adjacent log includes the interpreter, validator and source header. The JSON
ledger records every collected/executed ID and outcome. Source identities before
and after the run are identical. They bind the candidate source before these
verification artifacts were promoted from scratch; no product/test source changed
when promoting them. No live engine, provider, blocked Job, manager or timer was
operated. Engine and provider process boundaries are deterministic simulations;
Authority, Job, Control, token, custody, allocation, journal and CLI owners are real.

## Covered behavior

- Answered `unable` review with missing report, sealed custody and outstanding
  unexpired token: exact termination/removal, preserved terminal and sealed bytes,
  unchanged original Job/Work and episodes, no verdict or extra invocation.
- Implementation settlement with the same exact-selection contract.
- Another Job reserves the released reviewer; stale replay leaves its allocation
  unchanged. A separate deliberate Start creates a fresh review episode.
- Two concurrent CLI processes submit to a serving manager and receive identical
  durable receipts. Fresh store/composition handles replay lost replies.
- Interrupted token return and post-removal writer-exclusion refusal resume;
  the exact container is removed once. Reservation remains held until token
  return and custody are proved.
- Wrong attempt/phase, foreign engine identity, active or uncertain runtime,
  surviving writer/mount, changed replay, unauthorized caller and recovery holds
  refuse without unsafe capacity release.
- Existing stopped-settlement, removal and owner Start regressions remain passing.

New tests are in the existing `tests.tools.test_owner_phase_start` module, with no
registry change or copied test classes. The preexisting installed recovery test
needed current selector/project-catalog prerequisites before ordinary creation;
those were supplied through real owners, preserving its original failure and
recovery assertions. Development runs also caught and corrected journal signature
kind disagreement, outstanding-token root-adoption misuse, and incomplete simulated
engine name-filter behavior. Only the final unchanged-source run is passing evidence.

## Review handoff

Edits are uncommitted. This is implementation evidence, not an independent verdict.
The configured `field.claude-review` phase still owns independent substantive
review of these exact candidate bytes and the required check. No review report or
acceptance has been authored on its behalf. There is no clarification request.
