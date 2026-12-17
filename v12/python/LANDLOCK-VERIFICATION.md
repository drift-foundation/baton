# Verification read isolation

Task verification enforces a Linux Landlock read allowlist BY DEFAULT. The
documented opt-out is `BATON_VERIFICATION_ISOLATION=off` in the worker adapter
environment; it disables credential read isolation for verification, so output
tails are withheld in that mode while the structured failure cause remains.
Any other value — unset, the legacy `landlock`, or a typo — enforces the
boundary: a misspelled setting fails closed into isolation, never silently out
of it. The variable is adapter configuration, not a verification-command
operand.

The adapter prepares the allowlist before fork and enforces it before
executing candidate code. Linux Landlock ABI 3 or later is required;
unavailable or failed enforcement refuses verification rather than silently
running without isolation.

## The rule set: deny credentials only

Owner ruling 2026-12-15 (03Q round 3): workers run inside Baton's Docker
images precisely so they may read broadly and download prerequisites, so
verification may read EVERYTHING EXCEPT CREDENTIALS. The network is not
restricted. Landlock is an allowlist, so "everything except X" is built by
filesystem structure (`verification_isolation.Boundary._grant_all_but`):

1. The credential roots are the adapter's credential root
   (`/run/baton/credentials`, always), the worker's credential root, and the
   selected provider home; a caller may name more (the host sweep names the
   host's provider homes and broker root).
2. Every proper ancestor of a credential root, starting at `/`, is listed by
   the unconfined supervisor before fork. Each entry in it is granted
   (directories: execute, read, list and REFER beneath; other files: execute
   and read) unless it is a credential root or itself an ancestor of one.
3. Credential roots and their ancestors get NO rule. Nothing beneath a
   credential root is readable, by any spelling, and an ancestor of one is
   reachable by path but cannot itself be LISTED (`/` is always such an
   ancestor; so is `/var/tmp` when a credential fixture lives under it).
4. Symlinks receive no rule: access resolves to the target and is judged
   there, so `/etc/resolv.conf` reads its `/run/systemd/resolve/...` target
   and a link into a credential root stays denied. Entries the supervisor
   cannot open are skipped; they were unreadable anyway. An entry created in
   an ancestor AFTER preparation is not granted.
5. `/proc` and `/sys` are ordinary granted trees: listing, `stat`, `status`,
   `mountinfo` and another process's state read normally. Another process's
   ENVIRONMENT, MEMORY, descriptor targets (`/proc/<pid>/fd/<n>`), `root` and
   `cwd` aliases stay unreadable because Landlock refuses ptrace-mode access
   from inside the domain to any process outside it (the supervising parent,
   init). Descriptor NUMBERS of another process can be listed; what they
   point to cannot be resolved or opened. Through any alias the final object
   is judged by its real path, so `/proc/self/root/<credential>` and an fd
   alias to a credential are denied by rule 3.
6. Explicitly named roots (checkout, `HOME`, `TMPDIR`, `XDG_CACHE_HOME`,
   `PYTHONPYCACHEPREFIX`, `PYTHONPATH` entries, the given disk roots, passed
   verification directories) are still checked: one that OVERLAPS a credential
   root (encloses it or lies inside it) refuses verification outright.
   Optional `/scratch` and `/dev/shm` are skipped rather than refused.
7. The supervisor's live mount table (`/proc/<supervisor-pid>/mountinfo`) keeps
   its own explicit rule, delivered to descendants in
   `BATON_VERIFICATION_MOUNTINFO` (validated as a numeric-PID mountinfo path;
   nested verification reuses it). The supervisor keeps an O_PATH descriptor
   on it open for the boundary's life. OBSERVED: the earlier boundary that
   granted only this file lost the grant intermittently under load in the 03Q
   host sweep. HYPOTHESIS, not proven: a Landlock rule names an inode, and a
   procfs lookup after dentry reclaim instantiates a new, ungranted one. The
   pin is kept although `/proc` is now granted as a tree.

What is protected is therefore credential CONTENT and process secrets, judged
by path structure: a hard link or a second bind mount of a credential placed
elsewhere would not be covered, and the worker images mount credentials only
at their credential roots. Writes are the worker's ordinary policy; REFER
permits moves and links within granted trees, and a credential cannot be
linked or moved out of its root.

## What confinement cannot do: setgid

Landlock requires `no_new_privs`, so a confined verifier cannot gain a group
through `sg`/`newgrp` (setgid fails with EPERM). Owner ruling 2026-12-15
(03Q): `tests.manager.test_maintenance.TheDoubleRunsTheProgramAsTheDeclaredIdentity.test_a_member_group_is_adopted_through_sg_and_really_takes_effect`
is opted out of CONFINED runs only. It skips when the boundary's own delivered
marker (`BATON_VERIFICATION_MOUNTINFO`) is present AND the kernel reports
`NoNewPrivs: 1`, never on a failed setgid; it is registered in
`OPTIONAL_SKIPS` with that reason. Host runs and release gates run it and it
must pass there; the sibling
`test_the_sg_proof_is_skipped_only_inside_the_verification_boundary` proves
the decision and, outside the boundary, that the proof runs and passes.

## Mediated process accounting (fallback)

Process accounting (`tools.stage_execution._issuing_domain()`,
`_process_started(pid)` and `tools.stack._proc`) reads `/proc`, which the
round-3 boundary grants. Where `/proc` is DENIED -- a stricter confinement, a
hidepid mount -- the adapter's NARROW mediated reader serves from outside the
boundary (`verification_isolation.ProcessAccountingReader`); its unix-socket
address is delivered in `BATON_PROCESS_ACCOUNTING`. It answers exactly three
queries: `domain` (the PID namespace identity and boot id that scope recorded
start ticks), `started <pid>` (one process's state and start ticks, or a
positive absence) and `descendants` (the pid numbers of the CONNECTING
process's own live descendants, identified by `SO_PEERCRED`, never by an
operand) — never a command line, an environment, a descriptor listing or any
credential byte. The image's command supervisor (`worker/bounded_command.py`)
uses `descendants` when its `/proc` scan is denied; without an answer the
denial propagates and the command is accounted unfinished. The adapter carries
the delivered address into the environments of the supervisors it launches
only when its own environment holds one; production adapters are never
confined, so their closed provider environments are unchanged. Readers prefer
their own `/proc` and consult the reader only when a read was DENIED; without
a delivered reader a denied read stays unknown and fails closed. An issuing
domain stitched from two PID views is refused: the mediated boot identity is
believed only when the reader's own namespace identity matches the caller's.
Nested verification adopts the already delivered address.

## The given disk root

Suites that need real storage outside the checkout read
`BATON_V12_DISK_ROOT` and `BATON_V12_STACK_TEST_ROOT`
(`tests/manager/disk_roots.py`, `tools/environment.py`,
`tests/tools/test_stack.py`). The adapter declares both names, and the sweep
driver gives each gate a run-private one. Like everything else it is readable;
one that overlaps a credential or provider-home root refuses verification
outright, so every credential-unreadability proof holds.

Descriptor-safe path walkers use O_PATH for ancestors and acquire read access
only on the final directory or file, so they work although `/` and other
ancestors of a credential root cannot be listed.

## Gates and the sweep

Run `sh v12/python/verify-landlock-compat.sh` for the focused deterministic
compatibility and credential-denial regressions, and
`sh v12/python/verify-03Q-landlock-default.sh` for the default-enablement,
opt-out and mediated-accounting checks. Set `BATON_LANDLOCK_COMPAT_SUMMARY`
to retain the compat gate's accounted JSON ledger alongside the console log.
Both gates use plain `python3 -B`, no frozen build or live provider.

A gate sweep must enter the real boundary; setting the enablement variable
alone does not confine the shell running the gates.
`python3 -B v12/python/tools/landlock_sweep.py` runs every `verify-*.sh` gate
inside a real `verification_isolation.Boundary` with the adapter's environment
shape, the delivered accounting reader and the host's credential roots
forbidden (the worker credential roots, and the invoking user's provider homes
and broker root, so a host sweep never reads a real login), retries failures once without the
boundary so pre-existing container failures are never attributed to isolation,
and writes one sweep document. Inside a worker it defaults to
`/baton/out/attachments/landlock-sweep.json`: list it in `response.json` and the
manager retains it by digest bound to the candidate. Never add it to the source
proposal; new files under `v12/python/evidence/` are refused at publication.
Outside a worker `--output` is required; a host-committed record at
`v12/python/evidence/landlock-sweep.json` is a deliberate host act with an
explicit `--output`. The document's `source` names HEAD and, for an uncommitted candidate, a
digest of the change set the gates ran on. Run it with the scratch root
(`--root`) OUTSIDE every Git repository: the suites refuse fixture roots
inside one. `--group NAME`, run with the prepared interpreter, runs one whole
`just test-group NAME` inside the same boundary (the boundary grants the
driver's own `sys.prefix`, as the adapter grants its verifier environment).

Tests that observe processes use `tools.stack._proc` /
`tools.stage_execution._process_started`, which fall back to the mediated
reader where `/proc` is denied, and treat an unreadable state as a failure,
never as "gone". A composed environment that launches the command supervisor carries
`BATON_PROCESS_ACCOUNTING` when present.
