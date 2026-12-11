# Verification failure diagnostics

New unable responses require `category`, `reason`, `step` and `test_ids` in the
body. Categories are `dependency/tooling`, `environment/resource`, `test-failure`
and `other`. Reason and step are nonempty single-line strings bounded at 2 KiB;
unknown test IDs use an empty list (at most 20 IDs). Research submission accepts
the same object as its `unable` argument. Historical sealed reason-only responses
remain readable; new responses must meet the current contract.

The shared Claude/Codex implementation adapter records `verification.cause`,
`stdout_tail`, `stderr_tail` and `tail_state` in `result.json`, alongside the
original argv/status. A missing executable is a dependency/tooling failure, a
timeout is an environment/resource failure with its actual configured bound,
and explicit unittest/pytest failure lines identify tests. Other nonzero exits
remain `other` unless output explicitly reports a missing dependency. Causes
are worker observations, not independent verdicts.

Each tail retains at most 4096 UTF-8 bytes, read from the invocation's own span
of its held regular log inode. The read window is 64 KiB; a clipped first line
is dropped. Registered credential values and credential-shaped text are masked
before truncation. If the registered-slot redaction contract cannot be read,
child prose is suppressed. Missing capture is explicit in `tail_state`.

The manager reads only digest-bound sealed result bytes. It publishes a bounded
one-line cause (512 characters, with explicit truncation) used by status and TUI
and delivered in `implementation-response.json` for review. Full cause fields
and tails remain in the sealed result. Old results keep explicit unknown/missing
cause text, without guessing from raw transcripts.

Raw logs remain in the existing manager-owned attempt directory, outside launch
cleanup. Status observes its retained provider-selection locator; inaccessible
or missing storage names the observed reason, without claiming why it vanished.
The `logs ... locators` and `logs ... read` commands remain the detailed readers.
A historical attempt without a retained locator reports availability unknown.
Rebuild matched worker images to deliver the changed adapter/response contract;
this change selects no deployment or live run.
