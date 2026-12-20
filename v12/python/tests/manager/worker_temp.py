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
import json
import os
import shutil
import tempfile
import uuid
from unittest import mock

from tests.manager import disk_roots

import claude_agent                                          # noqa: E402
from claude_agent import ClaudeAgent                         # noqa: E402

COMMAND = ("/srv/acme/distro/baton-v12-stack pool set-temp-space "
           "--instance /srv/acme/instance.json --bytes")


def roots(scratch):
    """07X: the verifier mounts of one delivered `scratch`, `(name, place)`
    in the worker's order: TMPDIR, then `claude_agent.VERIFIER_ROOT_TARGETS`'
    names, each bound from its `temp_space.VERIFIER_DIRECTORIES` entry."""
    from baton_v12.worker_manager import temp_space
    return tuple((name, os.path.join(scratch, directory)) for name, directory
                 in zip(_names(), temp_space.VERIFIER_DIRECTORIES, strict=True))


def _names():
    return ("TMPDIR", *(name for name, _target in claude_agent.VERIFIER_ROOT_TARGETS))


def _lines(places):
    """One synthetic ext4 mount-table line per verifier place, each its own mount."""
    return "".join(f"{999999 - index} 1 0:{999 - index} / {place} rw,relatime "
                   f"shared:1 - ext4 /dev/simulated rw\n" for index, place in enumerate(places))


@contextlib.contextmanager
def bound(scratch, *, mounted=True):
    """Run the adapter as if `scratch` were bound at `/scratch` and its
    verifier directories at their fixed targets. `mounted=False` leaves them
    out of the mount table (ordinary directories). Answers TMPDIR's place."""
    held = roots(scratch)
    places = {place for _name, place in held}
    table = _table_with(place for _name, place in held if mounted)
    original = ClaudeAgent._proved_ancestors

    def ancestors(self, place, facts):
        if place in places:
            return None
        return original(self, place, facts)

    try:
        with mock.patch.object(claude_agent, "TEMP_DISK_ROOT", scratch), \
                mock.patch.object(claude_agent, "VERIFIER_TEMP_TARGET",
                                  held[0][1]), \
                mock.patch.object(claude_agent, "VERIFIER_ROOT_TARGETS",
                                  held[1:]), \
                mock.patch.object(ClaudeAgent, "MOUNTINFO", table), \
                mock.patch.object(ClaudeAgent, "_proved_ancestors",
                                  ancestors):
            yield held[0][1]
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


def _installed(scratch, held, table):
    """Point the adapter module at one emulated delivery, process-wide."""
    if not SHIPPED:
        SHIPPED.update(TEMP_DISK_ROOT=claude_agent.TEMP_DISK_ROOT,
                       VERIFIER_TEMP_TARGET=claude_agent.VERIFIER_TEMP_TARGET,
                       VERIFIER_ROOT_TARGETS=claude_agent.VERIFIER_ROOT_TARGETS,
                       MOUNTINFO=ClaudeAgent.MOUNTINFO)
    claude_agent.TEMP_DISK_ROOT = scratch
    claude_agent.VERIFIER_TEMP_TARGET = held[0][1]
    claude_agent.VERIFIER_ROOT_TARGETS = held[1:]
    _EMULATED.update(place for _name, place in held)
    ClaudeAgent.MOUNTINFO = table
    original = getattr(ClaudeAgent._proved_ancestors, "_baton_05j_original",
                       ClaudeAgent._proved_ancestors)

    def ancestors(self, place, facts):
        if place in _EMULATED and place in (
                claude_agent.VERIFIER_TEMP_TARGET,
                *(one for _name, one in claude_agent.VERIFIER_ROOT_TARGETS)):
            return None
        return original(self, place, facts)

    ancestors._baton_05j_original = original
    ClaudeAgent._proved_ancestors = ancestors


_EMULATED = set()


def _table_text(places):
    """This process's real mount table plus one synthetic line per place."""
    with open("/proc/self/mountinfo", encoding="utf-8") as reading:
        return reading.read() + _lines(places)


def _table_with(places):
    descriptor, table = tempfile.mkstemp(prefix="v12-05j-mountinfo-")
    with os.fdopen(descriptor, "w", encoding="utf-8") as writing:
        writing.write(_table_text(places))
    return table


# What `for_child` writes in `root`, read only by `CHILD_INSTALLER`, which the
# `-c` fixture programs (`tests/fixtures/claude_foreground.py`,
# `guarded_roles_entry.py`) run where this package is not importable.
CHILD_TABLE = "mountinfo"
CHILD_ROOTS = "verifier-roots.json"
CHILD_INSTALLER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                               "fixtures", "verifier_roots_child.py")


def for_child(root, scratch, *, mounted=True):
    """07X: the same emulation as `bound`, AS DATA for a child process: the
    mount table at `<root>/CHILD_TABLE` and the `(name, place)` verifier roots
    at `<root>/CHILD_ROOTS`, plus `CHILD_INSTALLER`, the one program that
    interprets them. `mounted=False` leaves the verifier lines out."""
    shutil.copyfile(CHILD_INSTALLER, os.path.join(root, os.path.basename(CHILD_INSTALLER)))
    held = roots(os.path.realpath(scratch))
    with open(os.path.join(root, CHILD_TABLE), "w", encoding="utf-8") as writing:
        writing.write(_table_text(place for _name, place in held if mounted))
    with open(os.path.join(root, CHILD_ROOTS), "w", encoding="utf-8") as writing:
        json.dump(held, writing)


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
    held = roots(scratch)
    verifier = held[0][1]
    table = _table_with(place for _name, place in held)
    _installed(scratch, held, table)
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
    held = tuple((name, mounts.get(target)) for name, target
                 in zip(_names(), oci.VERIFIER_TARGETS, strict=True))
    if scratch is None or any(place is None for _name, place in held):
        shipped()
        return
    table = _table_with(place for _name, place in held)
    _installed(scratch, held, table)


def shipped():
    """Point the adapter back at its SHIPPED targets (`/scratch`,
    `/scratch-verifier`, the real mount table): the harness default off."""
    if not SHIPPED:
        return
    claude_agent.TEMP_DISK_ROOT = SHIPPED["TEMP_DISK_ROOT"]
    claude_agent.VERIFIER_TEMP_TARGET = SHIPPED["VERIFIER_TEMP_TARGET"]
    claude_agent.VERIFIER_ROOT_TARGETS = SHIPPED["VERIFIER_ROOT_TARGETS"]
    ClaudeAgent.MOUNTINFO = SHIPPED["MOUNTINFO"]
