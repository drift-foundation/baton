# Installed command errors

`baton-v12-stack` is the sole installed host executable (`packaging/stack.spec`).
The wheel declares no independent console scripts. Its source equivalent is
`python3 -m tools.stack_command`. Both execute `stack_command.cli`; `main` remains
an exception-based Python dispatcher for internal callers.

All installed routes use the same error boundary, including nested manager
commands dispatched before the manager's own parser. Expected contract,
authority, instance, binding, filesystem and value/precondition errors return a
nonzero status and one `refused: ...` line on stderr. Existing locally handled
refusal exit codes are preserved. Parser errors return 2 without a usage block;
`--help` still prints help and succeeds. Successful and replay results and their
exit codes are unchanged.

Unexpected exceptions return 1 with `error: ExceptionType: message` on stderr.
Diagnostic lines are capped at 2048 characters and control characters are
escaped. A leading `--debug` explicitly enables unexpected-error tracebacks:

```
baton-v12-stack --debug manager settle-stopped ...
```

Expected refusals remain concise even with debug enabled. The executable catches
errors before returning to PyInstaller, so a refusal cannot generate its
"Failed to execute script" diagnostic. No stderr/stdout buffering is introduced;
long-running commands retain their streaming behavior. Python callers outside
the installed boundary retain their streams, parser behavior and exceptions.

The maintained inventory is `tests/fixtures/command-entry-points.json`. It covers
all parser leaves under stack_command's installed commands, including the two
start-phase routes, settle-attempt, settle-stopped and every thread action.
`tests.tools.test_command_refusals` checks the inventory against the constructed
parser trees and the installed dispatch table. Every leaf has an individually
accounted parser refusal test; every top-level dispatch has a contract-refusal
test. The suite also checks real manager-lock contention, an unescalated thread
answer, unchanged settlement replay, post-parse phase/attempt refusal handling,
existing local catches, debug diagnostics and the frozen script entry boundary.
The frozen-entry check simulates launcher markers; it does not claim a rebuilt
PyInstaller artifact or deployment verification.


## Renamed commands (01L S6a, S6b)

Owner ruling 2026-12-15: the CLI moves to the final nouns (Job = J, what code
calls Work; Run = R, what code calls Job). Old verbs are removed, not aliased.
An old spelling exits 2 with one line naming the exact new command, operands
kept in their order, for example:

```
$ baton-v12-stack manager close-worker impl-a --instance /i/instance.json --operation-id op-1
refused: renamed: `manager close-worker` is now `pool close-worker`; use `baton-v12-stack pool close-worker impl-a --instance /i/instance.json --operation-id op-1`
```

S6b moved every Job-level verb to `job VERB J`: J is the first operand after
the verb, a display ID such as `0AB` or the full `<8 hex>-W<n>` Work ID. A
verb that acts on a Run (`mark-done`, `cancel`, `cancel-status`,
`take-manual-control`, `record-integration`, `decline-integration`, `close`)
reads the Job's current Run selection once, pins its revision and Run, and
checks the pin again immediately before the owning act, which acts on that
exact Run: a concurrent replacement refuses rather than retargeting. An old
`--job R` is never reused as J; its refusal names the Job that owns R when
the `--instance` it named can be read:

```
$ baton-v12-stack manager mark-done --instance /i/instance.json --job 6f1c...e2 --operation-id op-1 --reason delivered
refused: renamed: `manager mark-done` is now `job mark-done J`; use `baton-v12-stack job mark-done 0AB --instance /i/instance.json --operation-id op-1 --reason delivered`
```

`job close J` checks the Job closure's operands first, then composes each
Run's closure and the Job closure: a Run that already ended or whose
cancellation completed keeps its own ending; a Run under owner control
(take-manual-control, MANUAL or an open host Run) is closed first with the
rationale as its comment (an open host phase refuses, naming
`manager finish-host-phase`); a live Run refuses, naming `job cancel` and
`job take-manual-control`. Run verbs act on the current Run (an open host
Run, else the selected Run); `--run R` names another Run of the same Job.
A MANUAL research container belongs to no Job and closes with
`run close R --instance I` (the old close-job operands and replay); the
`manager close-job` refusal names `run close R` for such a Run and
`job close J` otherwise, and `run close` refuses a Run that has a Job. `job create` requires `--schedule` in this release
(creation with zero Runs is not installed yet).

`tools/cli_renames.py` is the one table. Dispatch of the new spelling, the
refusal, the "Renamed: use ..." lines in `--help` and this map are all derived
from it. Retained request documents and receipts keep their parser-era
operands; only the command line changed.

| Old spelling | New spelling |
| --- | --- |
| `manager serve` | `scheduler serve` |
| `manager prepare-stop` | `instance prepare-stop` |
| `manager lossless-stop` | `instance lossless-stop` |
| `manager resume-execution` | `instance resume-execution` |
| `manager credential-sweep` | `instance credential-sweep` |
| `manager close-worker` | `pool close-worker` |
| `manager reopen-worker` | `pool reopen-worker` |
| `manager retire-worker` | `pool retire-worker` |
| `work upgrade-display-ids` | `admin upgrade-display-ids` |
| `record recovery-manifest` | `admin recovery-manifest` |
| `record recovery-check` | `admin recovery-check` |
| `job-store` | `admin run-store` |
| `authority-store` | `admin authority-store` |
| `writer-preflight` | `admin writer-preflight` |
| `logs` | `attempt logs` |
| `attempt-diagnostics` | `attempt diagnostics` |
| `work list` | `job list` |
| `work show --work X` | `job status J` |
| `work label-work --work X` | `job label J` |
| `work unlabel-work --work X` | `job unlabel J` |
| `work labels --work X` | `job labels J` |
| `work tag-work --work X` | `job tag J` |
| `work untag-work --work X` | `job untag J` |
| `work tags --work X` | `job tags J` |
| `work open-thread --work X` | `job thread open J` |
| `work post --work X` | `job thread post J` |
| `work discussion --work X` | `job discussion J` |
| `work prerequisite add --work X` | `job prerequisite add J` |
| `work prerequisite remove --work X` | `job prerequisite remove J` |
| `work prerequisites --work X` | `job prerequisites J` |
| `work dependents --work X` | `job dependents J` |
| `record bind --work X` | `job record bind J` |
| `record read --work X` | `job record read J` |
| `record cite --work X` | `job record cite J` |
| `record verify --work X` | `job record verify J` |
| `disposition pending --work X` | `job decisions J` |
| `disposition approve --work X` | `job approve J` |
| `disposition deny --work X` | `job reject J` |
| `disposition integrated --work X` | `job integrated J` |
| `disposition satisfied-elsewhere --work X` | `job satisfied-elsewhere J` |
| `disposition close --work X` | `job close J` |
| `manager close-job --job X` | `job close J` |
| `manager create` | `job create` |
| `manager submit` | `job submit` |
| `manager start-work --work X` | `job schedule J` |
| `manager mark-done --job X` | `job mark-done J` |
| `manager cancel-job --job X` | `job cancel J` |
| `manager cancel-status --job X` | `job cancel-status J` |
| `manager take-manual-control --job X` | `job take-manual-control J` |
| `manager record-integration --job X` | `job record-integration J` |
| `manager decline-integration --job X` | `job decline-integration J` |

Designed and held for an owner decision (not applied; the old spelling still
works): instance lifecycle verbs are invoked by deployed justfiles and
`release.deploy` through whichever runtime is installed, and
`instance_maintenance.upgrade` runs the drain verbs on both the old and the new
runtime.

| Old spelling | Held new spelling |
| --- | --- |
| `manager drain-admissions` | `scheduler drain` |
| `manager resume-admissions` | `scheduler resume` |
| `manager drain-status` | `scheduler drain-status` |
| `start` | `instance start` |
| `stop` | `instance stop` |
| `publish` | `instance publish` |
| `repository` | `instance repository` |
| `upgrade-runtime` | `instance upgrade-runtime` |
| `bootstrap` | `instance bootstrap` |
