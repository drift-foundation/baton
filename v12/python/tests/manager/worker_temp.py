"""05J: a delivered worker temp space, for any case that runs the adapter.

The worker refuses to run any child without the manager's delivery: a disk
`/scratch` it owns, the temp-space document, and the verifier's disk TMPDIR
bound at `VERIFIER_TEMP_TARGET` as a mount point under immutable ancestors.
An unprivileged test can create none of the mounts, so this stands them in,
LABELLED SIMULATED MOUNTS: a real disk-backed directory for `/scratch`, the
manager's own `temp_space.deliver` for the document and the verifier
directory (the Job-store reservation is `temp_space_ledger`'s, driven by the
cases about it),
and a mount table that is this process's real one plus ONE synthetic line
naming the verifier directory as an ext4 mount. The ancestor proof is stood
down for that one path only, because root-owned read-only scaffolding cannot
be made here; `test_worker_temp_space` drives the shipped constants instead.
"""
import contextlib
import os
import tempfile
import uuid
from unittest import mock

from tests.manager import disk_roots

import claude_agent                                          # noqa: E402
from claude_agent import ClaudeAgent                         # noqa: E402

COMMAND = ("/srv/acme/distro/baton-v12-stack pool set-temp-space "
           "--instance /srv/acme/instance.json --bytes")


@contextlib.contextmanager
def bound(scratch, *, mounted=True):
    """Run the adapter as if `scratch` were bound at `/scratch` and its
    verifier directory at `VERIFIER_TEMP_TARGET`. `mounted=False` leaves the
    verifier directory out of the mount table (an ordinary directory)."""
    from baton_v12.worker_manager import temp_space
    verifier = os.path.join(scratch, temp_space.VERIFIER_DIRECTORY)
    with open("/proc/self/mountinfo", encoding="utf-8") as reading:
        real = reading.read()
    descriptor, table = tempfile.mkstemp(prefix="v12-05j-mountinfo-")
    with os.fdopen(descriptor, "w", encoding="utf-8") as writing:
        writing.write(real)
        if mounted:
            writing.write(f"999999 1 0:999 / {verifier} rw,relatime "
                          f"shared:1 - ext4 /dev/simulated rw\n")
    original = ClaudeAgent._proved_ancestors

    def ancestors(self, place, facts):
        if place == verifier:
            return None
        return original(self, place, facts)

    try:
        with mock.patch.object(claude_agent, "TEMP_DISK_ROOT", scratch), \
                mock.patch.object(claude_agent, "VERIFIER_TEMP_TARGET",
                                  verifier), \
                mock.patch.object(ClaudeAgent, "MOUNTINFO", table), \
                mock.patch.object(ClaudeAgent, "_proved_ancestors",
                                  ancestors):
            yield verifier
    finally:
        os.unlink(table)


def delivered(case, size=None, command=COMMAND, *, admit=True, mounted=True):
    """Deliver a temp space to `case`; answers (storage, scratch, verifier).

    The attempt id is unique per case (`case.temp_attempt_id`), because it is
    also the process marker every child carries and a stop kills by."""
    from baton_v12.worker_manager import temp_space
    storage = disk_roots.disk_backed_under(case)
    os.chmod(storage, 0o700)
    attempt = "attempt-" + uuid.uuid4().hex
    case.temp_attempt_id = attempt
    scratch = os.path.join(storage, attempt, "scratch")
    os.makedirs(scratch, mode=0o700)
    os.chmod(scratch, 0o700)
    if admit:
        temp_space.deliver(storage, scratch, attempt,
                           size or temp_space.MIN_BYTES, command)
    verifier = case.enterContext(bound(scratch, mounted=mounted))
    return storage, scratch, verifier


_DEFAULT = []


# The shipped constants, as the module defined them before any emulation.
SHIPPED = {}


def _installed(scratch, verifier, table):
    """Point the adapter module at one emulated delivery, process-wide."""
    if not SHIPPED:
        SHIPPED.update(TEMP_DISK_ROOT=claude_agent.TEMP_DISK_ROOT,
                       VERIFIER_TEMP_TARGET=claude_agent.VERIFIER_TEMP_TARGET,
                       MOUNTINFO=ClaudeAgent.MOUNTINFO)
    claude_agent.TEMP_DISK_ROOT = scratch
    claude_agent.VERIFIER_TEMP_TARGET = verifier
    ClaudeAgent.MOUNTINFO = table
    original = getattr(ClaudeAgent._proved_ancestors, "_baton_05j_original",
                       ClaudeAgent._proved_ancestors)

    def ancestors(self, place, facts):
        if place == claude_agent.VERIFIER_TEMP_TARGET and place in _EMULATED:
            return None
        return original(self, place, facts)

    ancestors._baton_05j_original = original
    ClaudeAgent._proved_ancestors = ancestors


_EMULATED = set()


def _table_with(verifier):
    with open("/proc/self/mountinfo", encoding="utf-8") as reading:
        real = reading.read()
    descriptor, table = tempfile.mkstemp(prefix="v12-05j-mountinfo-")
    with os.fdopen(descriptor, "w", encoding="utf-8") as writing:
        writing.write(real)
        writing.write(f"999999 1 0:999 / {verifier} rw,relatime "
                      f"shared:1 - ext4 /dev/simulated rw\n")
    return table


def process_default():
    """THE CONTAINER'S DELIVERY, EMULATED ONCE PER TEST PROCESS.

    Every in-process harness that runs the real adapter (stage, publication,
    review, integration, execution-limit, ... fixtures) stands in for a
    container; a container always has the manager's `/scratch`, its document
    and the verifier mount. This installs one such delivery for the whole
    process -- a real disk directory, delivered by the manager's own
    `temp_space.deliver` -- so those harnesses keep exercising what they are
    about. Cases ABOUT the delivery patch their own (`delivered`, `bound`),
    and the refusals without one are driven explicitly in
    `test_worker_temp_space`. Removed at process exit.
    """
    if _DEFAULT:
        return _DEFAULT[0]
    import atexit
    from baton_v12.worker_manager import temp_space
    storage = os.path.realpath(tempfile.mkdtemp(
        prefix="v12-05j-process-", dir=disk_roots.disk_backed_root()))
    attempt = "attempt-process-" + uuid.uuid4().hex
    scratch = os.path.join(storage, attempt, "scratch")
    os.makedirs(scratch, mode=0o700)
    os.chmod(scratch, 0o700)
    temp_space.deliver(storage, scratch, attempt, temp_space.MIN_BYTES, COMMAND)
    verifier = os.path.join(scratch, temp_space.VERIFIER_DIRECTORY)
    table = _table_with(verifier)
    _EMULATED.add(verifier)
    _installed(scratch, verifier, table)
    atexit.register(disk_roots.remove_owned_root, storage)
    atexit.register(os.unlink, table)
    _DEFAULT.append((storage, scratch, verifier))
    return _DEFAULT[0]




def emulate_mounts(mounts):
    """For a fake engine running the worker from a composed argv: bind the
    `/scratch` and verifier mounts it composed, as the container would --
    and ONLY those. A composition missing either gets no substitute: the
    adapter is pointed back at its shipped targets, which this host does not
    have, so it refuses exactly as a real container would."""
    from baton_v12.worker_manager import oci
    scratch = mounts.get(oci.SCRATCH_TARGET)
    verifier = mounts.get(oci.VERIFIER_TEMP_TARGET)
    if scratch is None or verifier is None:
        shipped()
        return
    table = _table_with(verifier)
    _EMULATED.add(verifier)
    _installed(scratch, verifier, table)


def shipped():
    """Point the adapter back at its SHIPPED targets (`/scratch`,
    `/scratch-verifier`, the real mount table): the harness default off."""
    if not SHIPPED:
        return
    claude_agent.TEMP_DISK_ROOT = SHIPPED["TEMP_DISK_ROOT"]
    claude_agent.VERIFIER_TEMP_TARGET = SHIPPED["VERIFIER_TEMP_TARGET"]
    ClaudeAgent.MOUNTINFO = SHIPPED["MOUNTINFO"]
