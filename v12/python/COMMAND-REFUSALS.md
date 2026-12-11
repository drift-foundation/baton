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
