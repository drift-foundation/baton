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

Task verification runs under a Linux Landlock read/execute allowlist installed
before exec, inherited by descendants. It requires ABI >= 3, no capabilities
and no mount changes. Only the candidate working directory, declared Python
imports, pinned verifier ephemeral directories, system runtime directories and
minimal devices are readable. Provider HOME and credential-root overlap refuses;
`/proc` and `/sys` have no grant. Symlinks cannot grant access to their targets,
and process memory reads across the Landlock domain are denied. Passed handles
are directory-only, stdin is `/dev/null`, and the environment has closed keys.
An unavailable kernel facility or refused enforcement prevents command execution
and produces an environment/resource cause. No unsandboxed fallback exists.
A matched image rebuild is needed to include `verification_isolation.py`.

This does not remove provider access during an agent turn, nor claim to erase
secrets already copied by a provider into candidate content. Agent-turn output
withholding is unchanged. Masking remains a backstop for incidental or copied
values; it is not the verification credential-access boundary.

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
The `attempt logs ... locators` and `attempt logs ... read` commands remain the detailed readers.
A historical attempt without a retained locator reports availability unknown.
Rebuild matched worker images to deliver the changed adapter/response contract;
this change selects no deployment or live run.

Verification gates preserve an already composed `TMPDIR`, including their Python
temporary directories and default disk-fixture roots. `/scratch` remains only a
fallback when no temporary root was delivered; it is not added to the Landlock
allowlist. A failing child that reports permission denial under the enforced
Landlock read boundary is classified as `environment/resource` and names that
boundary. The diagnostic does not claim to distinguish Landlock from ordinary
filesystem permissions, which can both return EACCES.

Selected Claude and Codex homes remain provider-only. Environment composition
and descriptor revalidation preserve the separately created verifier HOME;
CODEX_HOME is never carried into verification. A missing working directory
receives no Landlock grant and is reported by the process launcher as a missing
path, preserving the existing invocation and verification limit contract.
