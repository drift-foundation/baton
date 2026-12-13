# Verification read isolation

Task verification currently enables Linux Landlock only when
`BATON_VERIFICATION_ISOLATION=landlock` is set in the worker adapter environment.
The compatibility fixes are implemented, but the full sweep and required module
acceptance remain incomplete; default enablement is deliberately deferred.
The adapter prepares the
allowlist before fork and enforces it before executing candidate code. Linux
Landlock ABI 3 or later is required; unavailable or failed enforcement refuses
verification rather than silently running without isolation.

To disable it explicitly, set `BATON_VERIFICATION_ISOLATION=off` in the worker
adapter environment. This disables credential read isolation for verification.
Output tails are withheld in that mode; the structured failure cause remains.
Only `landlock` enables enforcement in this retained candidate; an unset
variable or any other value leaves isolation disabled.
The variable is adapter configuration, not a verification-command operand.

The allowlist includes the checkout, declared verification environment roots,
public runtime files, PTYs (`/dev/ptmx` and `/dev/pts`), and process-shared memory
(`/dev/shm`). Task-private `/scratch` supplies executable disk-backed temporary
storage when the image's verifier HOME/TMPDIR are noexec tmpfs. Optional scratch
and shared-memory roots are omitted if they overlap a protected provider home
or credential root. Explicit environment roots overlapping protected state
refuse verification. Cross-directory moves and hard links work only within
admitted roots; a credential cannot be linked into an admitted directory.

General `/proc` reads, parent environment/memory/fd aliases, root directory
listing and provider credential reads remain denied. Filesystem probing uses
exactly the live `/proc/<supervisor-pid>/mountinfo` inode granted before
execution. `BATON_VERIFICATION_MOUNTINFO` carries that locator to descendants;
it is validated as a numeric-PID mountinfo path. The supervisor must stay alive
and share the verifier's mount namespace. Nested verification reuses the
original locator. Readers prefer their own mount table when accessible and
fall back only on PermissionError; missing or malformed sources still fail.
No rule on `/proc/self` is used: its inode would resolve to the wrong process
when rules are created before fork.

Descriptor-safe path walkers use O_PATH for ancestors and acquire read access
only on the final admitted directory or file. This preserves no-follow checks
without granting directory listing on `/` or another ancestor.

Run `sh v12/python/verify-landlock-compat.sh` for the focused deterministic
compatibility and credential-denial regressions. Set
`BATON_LANDLOCK_COMPAT_SUMMARY` to retain its accounted JSON ledger alongside
the console log. The gate uses plain `python3 -B`, no frozen build or live
provider. A gate sweep must enter the real boundary; setting the enablement
variable alone does not confine the shell running the gates.
