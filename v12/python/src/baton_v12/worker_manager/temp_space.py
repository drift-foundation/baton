"""05J: THE POOL'S WORKER TEMP SPACE -- SETTING, RESERVATION, DELIVERY, RECLAIM.

A worker build follows `TMPDIR`. The runtime's `/tmp` is a 64 MiB `noexec`
tmpfs (`source_boundary.SCRATCH_MOUNTS`), which a compiler or a real build
outgrows on size and on `noexec`. So every attempt's `TMPDIR` lives on its own
disk-backed, exec-permitted scratch (`oci.SCRATCH_TARGET`), and this module
owns how big that temporary space may be and how it is accounted:

  - the SETTING is pool-wide, one small instance document
    (`<instance>/config/worker-temp-space.json`), default 20 GiB, written by
    `baton-v12-stack pool set-temp-space` (`write_setting`);
  - ADMISSION RESERVES, and the reservation is NOT kept here. It is a
    journal row in the Job store (`job_manager.temp_space_ledger`), written by
    the same transaction that reserves the scheduler allocation and live
    exactly while that allocation is (an attempt with no allocation -- a
    judgment, an analysis -- holds it until its explicit release). This
    module answers the disk arithmetic (`assessment`, `shortage`): the
    storage's free bytes, less what every other live reservation has not yet
    used, must cover the setting. What an attempt has used is THIS manager's
    measurement of its WHOLE scratch (`attempt_usage`: no name in it can
    hide usage), which follows no link, counts each inode once, credits
    nothing that is also linked from outside, and on any uncertainty keeps the whole
    reservation. No document a worker can write enters that sum;
  - the DELIVERY (`deliver`) is a read-only document in the attempt's scratch
    naming its attempt id, the size, the setting and the complete command
    that changes it, plus the verifier's own temp directory
    (`VERIFIER_DIRECTORY`), which the runtime binds at a fixed target under
    immutable image scaffolding. The worker reads its bound from it; the
    manager never reads it back;
  - RECLAIM IS ONE GUARDED PATH (`settle`, round 8): NOTHING is removed from
    an attempt's scratch before the attempt settles, and at settlement the
    WHOLE scratch is emptied (`empty`, owner 2026-12-16) through one held
    descriptor, following nothing and crossing no mount: `/scratch` is
    disposable, nothing Baton reads later lives in it, and a root the
    worker renamed goes like everything else. `settle` is that removal
    WITH ITS ACCOUNT: what was actually removed, what the manager measured
    still there, and whether the scratch was read back EMPTY. Bytes or
    entries an emptying could not remove are never reported as reclaimed;
    the Job store releases the hold only after that is committed;
  - a DECISION THE JOB STORE COULD NOT TAKE (a full disk) is kept as a
    manager-owned marker beside the scratch lock (`pending_put`,
    `pending_of`, `pending_cleared`), in a directory no worker has a mount
    of, so a restarted manager reads it back and writes the row.

THE GUARANTEE, STATED AS WHAT IT IS (DESIGN ART-1a). A rootless launch has no
kernel byte bound over an ordinary bind. The MANAGER measures each attempt's
whole scratch (`attempt_usage`) on its serving read and at every gate; over the
reservation, it records the terminal failure and stops the exact container
through the engine. The worker enforces nothing and is not trusted to. It is
a polled, best-effort bound and NOT a kernel quota: between two measurements
a writer can go past it, bounded by the reserved headroom. A bounded volume
or quota is later work.
"""

import errno
import fcntl
import json
import os
import stat
import time

from ..contracts import ContractRefusal
from . import source_boundary, workspaces

__all__ = ["SETTING", "CONFIG", "CONFIG_SCHEMA", "DELIVERY_SCHEMA",
           "DOCUMENT", "VERIFIER_DIRECTORY", "VERIFIER_DIRECTORIES", "TEMP_PREFIX", "LOCK",
           "DEFAULT_BYTES", "MIN_BYTES", "MAX_BYTES",
           "Policy", "resolved", "configured", "write_setting", "deliver", "shortage",
           "assessment", "attempt_usage", "measured", "settle", "empty", "scratch_of",
           "PENDING", "STOP_ACCEPTED", "STOP_CONFIRMED", "pending_put", "pending_of", "pending_cleared",
           "NO_DELIVERY_COMMAND", "NO_SETTING_COMMAND"]

SETTING = "pool temp-space"
CONFIG = os.path.join("config", "worker-temp-space.json")
CONFIG_SCHEMA = "baton.v12.worker-temp-space/1"
DELIVERY_SCHEMA = "baton.v12.temp-space/3"
# The worker reads `<scratch>/<DOCUMENT>`, makes its temp roots as
# `<scratch>/<TEMP_PREFIX>*`, and is given `<scratch>/<VERIFIER_DIRECTORY>`
# bound at its fixed verifier target. `claude_agent` spells the same names and
# a structural test pins the two together.
DOCUMENT = ".baton-temp-space.json"
VERIFIER_DIRECTORY = ".baton-verifier-tmp"
# 07X: AND THE VERIFIER'S HOME, CACHE AND BYTECODE ROOTS, each its own
# directory beside it, bound at its own fixed target (`oci.VERIFIER_TARGETS`,
# in this order). The image's 4 and 8 MiB tmpfs roots filled at once under a
# pip or npm cache (Drift pilot); these are disk inside this reservation, and
# each is a mount point in the runtime, so no process sharing the worker's uid
# can rename or replace one. TMPDIR's directory first, as delivered since 05J.
VERIFIER_DIRECTORIES = (VERIFIER_DIRECTORY, ".baton-verifier-home",
                        ".baton-verifier-cache", ".baton-verifier-pycache")
TEMP_PREFIX = "baton-temp-"
# One lock over the workspace storage serializes deliveries.
LOCK = ".baton-temp-space.lock"
# Round 7: decisions the Job store could not take yet, one marker per attempt.
PENDING = ".baton-temp-space-pending"
# Round 8: the kinds of ENGINE ANSWER kept the same way when the Job store could
# not take them (a stop the engine accepted; a runtime it observed quiescent).
STOP_ACCEPTED, STOP_CONFIRMED = "stop-accepted", "stop-confirmed"
DEFAULT_BYTES = 20 * 1024 ** 3
# STRICTLY ABOVE THE WHOLE PRIVATE TMPFS SCRATCH, for the reason
# `source_boundary.MIN_WORKSPACE_BYTES` is: a temp space no larger than `/tmp`
# would make the move to disk a change of name rather than of capacity.
MIN_BYTES = 256 * 1024 ** 2
MAX_BYTES = 2 ** 53 - 1
_MAX_DOCUMENT_BYTES = 4096
_MAX_COMMAND = 4096
assert MIN_BYTES > source_boundary.SCRATCH_AGGREGATE_BYTES


# 05R round 4 (G3a): A REMEDY IS A STRUCTURE, NEVER ONLY A SENTENCE. Every
# refusal these rules raise that states a remedy carries it beside its message
# as `exits`.
#
# Round 6 (RULINGS 2026-12-17): ONE SHAPE AND ONE CONSTRUCTOR, the instance's
# own (`integration_retirement._exit`, 05L-D): `[{"label", "command", "text"}]`
# (and `fill` for a template), where `command` IS THE ARGV -- the complete
# command as a list of its exact words, which a reader runs as they are and
# prints as `shlex.join(command)`; nothing is taken out of prose -- and `text`
# is prose only. A remedy that is NOT a command is the same structure with
# `command` None: `none` (no supported command exists) or `automatic` (none is
# needed: the manager does it itself). 05R keeps no shape of its own: this
# door and the Job store's (`temp_space_ledger.exit_of`) only hand their
# words to that constructor, and every reader of an exit -- the retirement's
# `_exits_of`, the manager's `_exits`, the command's `exit_lines`, status --
# reads the one shape whoever raised it.
def _exit(label, text, argv=None):
    # Imported here: that module imports the runtime owners, which import this one.
    from .integration_retirement import _exit as constructed
    return constructed(label, argv, text)


def _with_exits(refusal, exits):
    """The same refusal, carrying its exits as its own member."""
    refusal.exits = [dict(one) for one in exits]
    return refusal


# 05R round 4 (G3c): what a delivery that cannot be made says of its remedy.
NO_DELIVERY_COMMAND = ("No supported command repairs a temp-space delivery: the manager makes it in the scratch the "
                       "attempt's own home provisioned and replaces nothing it did not make there, so this "
                       "attempt is not delivered and its runtime is not started")


# 05R round 5 (C-a): what a setting refusal says of its remedy when the
# deployment is not an installed instance, as a sentence and as its exit.
NO_SETTING_COMMAND = ("No supported command changes the setting of this "
                      "deployment, which is not an installed instance")
# The setting is resolved at each use, which is when a corrected one is read.
_SETTING_READ = "it is read again at the next admission, reservation and delivery"


def _setting_exits(fix, text):
    """05R round 5 (C-a): THE POOL COMMAND IS AN EXIT BEFORE ANY DELIVERY TOO.
    A refusal over the setting -- one that is not a valid size, a document
    that cannot be read, a storage that cannot hold it -- names the complete
    `pool set-temp-space` command, and that command is the `fix` exit: its
    own words as the exit's argv (`fix`, the complete line, split exactly as a
    shell would), never only a sentence. Where no command exists (`fix` None) the exit is `none`
    and `text` says why."""
    import shlex
    return [_exit("none", text) if fix is None else _exit("fix", text, shlex.split(fix))]


def _refuse(message, code="limit", category="integrity", fix=None, remedy=None):
    # 05R round 5 (C-a): the remedy as the refusal's structured exits, built
    # HERE, where the refusal is: every path that carries the refusal on
    # (admission, reservation, delivery, the preparation ending) carries them
    # with it. Round 8: handed to the constructor, which bounds the sentence.
    refusal = ContractRefusal(category, code, message, exits=None if remedy is None else _setting_exits(fix, remedy))
    # The complete command that fixes it, apart from the sentence, so a
    # status can print it verbatim on its own line; None when none exists.
    refusal.temp_space_fix = fix
    raise refusal


# 05S (review r5 finding 7): what a missing or invalid verifier directory owes.
# BEFORE THE START IS JOURNALLED the refusal is recorded as the attempt's
# preparation failure, which is terminal, and the manager empties the scratch
# when the attempt ends. So nothing is removed by hand and nothing here is
# started again: the exit is a new Run. Its two complete commands name the
# instance, the Job and the Run, which this boundary does not know; the worker
# composition adds them (`single_worker._verifier_refused`), recognizing the
# refusal by its `temp_space_new_run` member, never by its words. Round 6
# (owner 2026-12-17): for a PHASE attempt only. A failure analysis or a
# derived-result judgment is given up with the plain cause (`temp_space_cause`)
# and no command, and its Run reads FAILED with that cause.
#
# AFTER THE START IS JOURNALLED (a directory lost in the instant since the last
# proof) there is no such exit: no ending acts on a journalled start that made
# no container, so a cancel does not complete and `replace-run` refuses. The
# runtime adapter, which is only ever called after that journal, says THAT
# instead (`_verifier_started`), and names no command.
VERIFIER_EXIT = ("This attempt ends and does not start again. The manager empties its scratch when it ends, so nothing is "
                 "removed by hand, and a new Run gets a scratch of its own: cancel this Run and re-run its Job")


# 05S round 4 (T1): THE PAIR IS PRINTED ONLY WHEN `job replace-run` WOULD
# ACCEPT THE RUN, and that is asked of the command's own standing checks
# (`run_replacement.acceptance`: the Job's current Run, no attempted
# integration, a frozen source and resolution), by the worker composition
# before it prints and again by every status read. Nothing else decides it,
# and NO ANSWER IS KEPT: what is journalled with the refusal is the pair
# itself, as data, never whether it applies.
#
# So a refusal completed while that function refuses says THIS, with the
# function's own sentences; one completed while it could not be read says
# `VERIFIER_UNREAD`, with the cause -- which is no refusal, and is not kept as
# one; and both end in where the answer is read again (`VERIFIER_AGAIN`).
VERIFIER_NO_COMMAND = ("This attempt ends and does not start again. The manager empties its scratch when it ends, so nothing is "
                       "removed by hand. No supported command applies now: the exit of this refusal is to cancel its Run and "
                       "re-run its Job, and `job replace-run` would not accept that Run")
VERIFIER_UNREAD = ("This attempt ends and does not start again. The manager empties its scratch when it ends, so nothing is "
                   "removed by hand. No command is printed now: the exit of this refusal is to cancel its Run and re-run its "
                   "Job, and whether `job replace-run` would accept that Run could not be read")
VERIFIER_AGAIN = ("That answer is not kept: the commands are evaluated again each time status is read, and are printed there "
                  "whenever `job replace-run` would accept the Run")
# Round 5: and when the read that failed is the one the commands themselves
# are composed from (the instance, or the Run's Job where the attempt's stage
# names none), there is no pair to journal: the refusal says THIS, and does not
# promise an evaluation that has nothing to evaluate.
VERIFIER_UNCOMPOSED = ("The commands themselves could not be composed either, so none is recorded and status has none to "
                       "evaluate for this refusal")
# What a status reader says in the commands' place: one that holds no Authority
# (it cannot read the Job's current Run, so it evaluates nothing), and one
# whose own evaluation refused or failed.
EXITS_UNEVALUATED = ("the commands that cancel this Run and re-run its Job are printed only where `job replace-run` would "
                     "accept the Run; this reader holds no Authority to ask that of, so it prints none. The instance's own "
                     "status evaluates them at each read")
EXITS_REFUSED = "no supported command applies now: `job replace-run` would not accept this Run"
EXITS_UNREAD = ("no command is printed by this read: whether `job replace-run` would accept this Run could not be read")
EXITS_UNREAD_JOURNAL = "no command is printed by this read: the commands journalled for this refusal could not be read again"
EXITS_AGAIN = "Evaluated again at each status read"


VERIFIER_STARTED = ("No supported command completes this recovery. This attempt's start was already journalled and no "
                    "container was made for it, so the attempt cannot be ended as finished and a re-run is refused; "
                    "cancelling the Run ends it, releasing its custody once Docker lists no container for it")


def _verifier_refusal(message, plain=None):
    refusal = ContractRefusal("integrity", "path", f"{message}. {VERIFIER_EXIT}")
    refusal.temp_space_fix, refusal.temp_space_new_run, refusal.temp_space_cause = None, True, message
    # rc.11 batch (owner option C): the bare fact, which an integration attempt states (`_for_integration`).
    refusal.temp_space_plain = plain or message
    return refusal


def _verifier_started(refusal, settled):
    """C-f (05S review r1): the same refusal met AFTER the start was
    journalled: its classification and cause unchanged, its exit replaced by
    the statement that there is none, then what the adapter `settled`."""
    said = ContractRefusal(refusal.category, refusal.code, f"{refusal.temp_space_cause}. {VERIFIER_STARTED}; {settled}")
    said.temp_space_fix, said.temp_space_new_run = None, False
    return said


def _for_integration(refused):
    """rc.11 batch (owner option C, 2026-12-17): THE VERIFIER REMEDY IS SPLIT BY ROLE.
    A phase attempt's missing or invalid verifier directory is ended by a new Run
    (05S: `VERIFIER_EXIT`, the worker composition names the commands). An
    integration attempt or its preparation child is ended by the owner, so for
    it the same refusal states 05R's remedy: no supported command repairs the
    delivery, as its sentence and its `none` exit. Any other refusal is itself."""
    if getattr(refused, "temp_space_new_run", False) is not True:
        return refused
    plain = getattr(refused, "temp_space_plain", None) or refused.temp_space_cause
    said = ContractRefusal(refused.category, refused.code, plain.rstrip(". ") + ". " + NO_DELIVERY_COMMAND)
    said.temp_space_fix, said.temp_space_new_run = None, False
    return _with_exits(said, [_exit("none", NO_DELIVERY_COMMAND)])


def _size(value, what, command=None):
    if type(value) is not int or not MIN_BYTES <= value <= MAX_BYTES:
        _refuse(f"{what} is not a whole number of bytes from {MIN_BYTES} to "
                f"{MAX_BYTES}; the {SETTING} setting is one. "
                + _fixed(command, DEFAULT_BYTES, "set a valid one"),
                code="schema", fix=None if command is None else f"{command} {DEFAULT_BYTES}",
                remedy=NO_SETTING_COMMAND if command is None else f"set a valid {SETTING} setting; {_SETTING_READ}")
    return value


def _fixed(command, size, verb):
    """The complete fix, or the plain statement that none exists."""
    if command is None:
        return NO_SETTING_COMMAND + "."
    return f"To {verb}, run `{command} {size}`."


def _directory(value, what):
    """An absolute, canonical, ordinary directory, never a link."""
    if type(value) is not str or not value or "\0" in value \
            or not os.path.isabs(value) or os.path.normpath(value) != value:
        _refuse(f"{what} is not an absolute canonical path", code="path")
    try:
        held = os.lstat(value)
    except OSError as failed:
        _refuse(f"{what} cannot be read ({type(failed).__name__})",
                code="path")
    if not stat.S_ISDIR(held.st_mode):
        _refuse(f"{what} is not an ordinary directory; links and special "
                f"files are refused", code="path")
    if os.path.realpath(value) != value:
        _refuse(f"{what} resolves through a link", code="path")
    return value


def _command(value):
    """The complete command short of its byte value, or None for a
    deployment that is not an installed instance (no command exists)."""
    if value is None:
        return None
    if type(value) is not str or not value or len(value) > _MAX_COMMAND \
            or any(ord(one) < 32 for one in value) \
            or not value.endswith(" --bytes"):
        _refuse("a temp-space command is one bounded line ending in "
                "`--bytes`, to which the byte value is appended",
                code="schema")
    return value


def _read_document(place, schema, members, what):
    """One bounded, no-follow JSON document; None when absent."""
    try:
        descriptor = os.open(place, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    except OSError as failed:
        _refuse(f"{what} {place} cannot be read ({type(failed).__name__})",
                code="path")
    try:
        raw = os.read(descriptor, _MAX_DOCUMENT_BYTES + 1)
    finally:
        os.close(descriptor)
    try:
        held = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        held = None
    if (len(raw) > _MAX_DOCUMENT_BYTES or type(held) is not dict
            or sorted(held) != sorted(members) or held["schema"] != schema):
        _refuse(f"{what} {place} is not a {schema} document with exactly "
                f"{', '.join(sorted(members))}", code="schema")
    return held


def _written(place, body, mode):
    """Replace `place` atomically; a link at `place` is replaced, not followed."""
    partial = place + ".partial"
    try:
        os.unlink(partial)
    except FileNotFoundError:
        pass
    descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                         | os.O_NOFOLLOW, mode)
    try:
        os.write(descriptor, body)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    os.chmod(partial, mode)
    os.replace(partial, place)


def configured(root, command=None):
    """The pool's configured temp-space bytes: the instance document's, else
    the 20 GiB default. `root` is the instance destination and `command` the
    complete set-temp-space command short of its byte value (None when this
    is not an installed instance). A malformed document refuses with the
    command that rewrites it."""
    _directory(root, "the instance destination")
    _command(command)
    try:
        held = _read_document(os.path.join(root, CONFIG), CONFIG_SCHEMA,
                              ("schema", "bytes"), f"the {SETTING} document")
    except ContractRefusal as failed:
        try:
            _refuse(failed.message + ". " + _fixed(command, DEFAULT_BYTES, "rewrite it with the default"),
                    code=failed.code, category=failed.category,
                    fix=None if command is None else f"{command} {DEFAULT_BYTES}",
                    remedy=NO_SETTING_COMMAND if command is None else f"rewrite the {SETTING} setting document with the default; {_SETTING_READ}")
        except ContractRefusal as said:
            raise said from failed
    if held is None:
        return DEFAULT_BYTES
    return _size(held["bytes"], f"the {SETTING} document's bytes", command)


def write_setting(root, limit, command=None):
    """Set the pool's temp-space bytes; it takes effect at the next attempt."""
    _directory(root, "the instance destination")
    _command(command)
    _size(limit, f"the requested {SETTING}", command)
    folder = os.path.join(root, os.path.dirname(CONFIG))
    os.makedirs(folder, mode=0o755, exist_ok=True)
    place = os.path.join(root, CONFIG)
    _written(place, (json.dumps({"schema": CONFIG_SCHEMA, "bytes": limit},
                                sort_keys=True) + "\n").encode("utf-8"),
             0o644)
    return place


_PINNED = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


# C-e (05S review r1): how coarse an inode's change time may be. The kernel
# stamps it from a clock that advances once per tick (at most 10 ms), so a
# change made after this manager read the time can carry a stamp up to one
# tick older. Anything changed within this of the walk's start is not settled.
_CTIME_GRAIN = 20 * 10 ** 6


class _Tally:
    """Allocated bytes of the inodes met under pinned roots, EACH ONCE across
    every root given to it, however many names or moves it was met through.

    `credited` is what provably belongs to the measured roots alone:
    directories, files with one link, and every file ALL of whose links were
    met inside them ON STABLE EVIDENCE. `shared` is everything else with more
    than one link: what is also reachable by a name outside (a hard link into
    a workspace, or into another attempt), and what CHANGED WHILE IT WAS
    MEASURED. A worker can make such a link for nothing, so it is never
    credited to the attempt as temp bytes it has used up -- the admission
    arithmetic keeps reserving for it -- nor as bytes its emptying gives
    back, while the manager's bound, which is held to the larger number,
    counts it (`total`).

    WHAT STABLE EVIDENCE IS (05S review r1, C-e). A walk is not a snapshot:
    a worker that moves its one inside link into a directory not walked yet
    has that link met twice, under two names, and two meetings are no longer
    two links. So the names are counted as (directory, name), never as
    meetings, and they count only while the inode's CHANGE TIME is the same
    at every meeting and older than the walk. Linking, unlinking and renaming
    all stamp it, and no unprivileged writer can set it back; so an unchanged
    one proves that every name met was still there when the last was."""

    def __init__(self):
        self._met = {}              # inode: [links, its names, bytes, change time, settled]
        self._before = time.time_ns() - _CTIME_GRAIN

    def _add(self, found, parent, name):
        links = 1 if stat.S_ISDIR(found.st_mode) else max(found.st_nlink, 1)
        held = self._met.setdefault((found.st_dev, found.st_ino), [links, set(), 0, found.st_ctime_ns, True])
        held[0], held[2] = max(held[0], links), max(held[2], found.st_blocks * 512)
        if held[0] > 1:
            place = os.fstat(parent)
            held[1].add((place.st_dev, place.st_ino, name))
            held[4] = held[4] and found.st_ctime_ns == held[3] and found.st_ctime_ns < self._before

    @property
    def unsettled(self):
        """Whether a file with several links changed during (or just before)
        the walk, so that measuring again may credit what this one did not."""
        return any(links > 1 and not settled for links, _names, _size, _changed, settled in self._met.values())

    @property
    def credited(self):
        return sum(size for links, names, size, _changed, settled in self._met.values()
                   if links <= 1 or (settled and len(names) >= links))

    @property
    def shared(self):
        return self.total - self.credited

    @property
    def total(self):
        return sum(size for _links, _names, size, _changed, _settled in self._met.values())


def _traversed(descriptor, entered, left=None):
    """Visit everything under one PINNED directory, ITERATIVELY, with no
    recursion and ONE held descriptor however deep or wide the tree is.

    Every step is relative to an open descriptor and opened no-follow, so a
    name swapped for a link while this runs is refused by the kernel, never
    followed. A directory's entries are read and its listing closed before
    any child is opened. A child is entered by opening its name under the
    current directory and proving it is the inode that was listed; the walk
    returns by opening `..` and proving it is the directory it came from
    (identities are remembered, descriptors are not), so a directory moved
    while it is walked is a failed walk, never a walk of somewhere else.

    `entered(current, entry, found)` is called for each entry and answers
    whether to descend into it (directories only). `left(parent, name)` is
    called after a directory was walked and the walk is back in its parent.
    False when any part could not be read or pinned. Closes `descriptor`."""
    current = descriptor
    trail = []                    # (this directory's identity, its pending children)
    try:
        opened = os.fstat(current)
        identity, pending = (opened.st_dev, opened.st_ino), None
        while True:
            if pending is None:
                pending = []
                with os.scandir(current) as entries:
                    for entry in entries:
                        try:
                            found = entry.stat(follow_symlinks=False)
                        except FileNotFoundError:
                            continue
                        if entered(current, entry.name, found) and stat.S_ISDIR(found.st_mode):
                            pending.append((entry.name, (found.st_dev, found.st_ino)))
            if pending:
                name, expected = pending.pop()
                try:
                    child = os.open(name, _PINNED, dir_fd=current)
                except FileNotFoundError:
                    continue
                opened = os.fstat(child)
                if (opened.st_dev, opened.st_ino) != expected:
                    os.close(child)
                    return False
                trail.append((identity, pending, name))
                os.close(current)
                current, identity, pending = child, expected, None
                continue
            if not trail:
                return True
            identity, pending, name = trail.pop()
            parent = os.open("..", _PINNED, dir_fd=current)
            os.close(current)
            current = parent
            opened = os.fstat(current)
            if (opened.st_dev, opened.st_ino) != identity:
                return False
            if left is not None:
                left(current, name)
    except OSError:
        return False
    finally:
        try:
            os.close(current)
        except OSError:
            pass


def _walked(descriptor, tally):
    """Add everything under one PINNED directory to `tally` (`_traversed`).
    False when any part could not be read or pinned (the caller keeps the
    whole reservation). Closes `descriptor`."""
    def entered(current, name, found):
        tally._add(found, current, name)
        return True
    return _traversed(descriptor, entered)


def _pinned(place):
    """`place` opened as an ordinary directory without following a link, or
    None when it is absent; OSError when it is anything else."""
    try:
        return os.open(place, _PINNED)
    except FileNotFoundError:
        return None


def _pinned_scratch(storage, attempt_id):
    """ONE ATTEMPT'S SCRATCH, PINNED COMPONENT BY COMPONENT (round 9, A4,
    rule X): the workspace storage is opened no-follow, then `<attempt>`
    under that descriptor, then `scratch` under that one -- each an ordinary
    directory, none a link -- so a link put in an INTERMEDIATE place (the
    attempt's home swapped for one) is refused by the kernel exactly as one
    in the last place is, never followed to another tree. After each step
    the directory is proved to be on the storage's own device: no mount is
    crossed on the way down. The intermediate descriptors are closed.

    Answers the scratch's descriptor (the caller closes it), None when the
    scratch is absent, and raises OSError for anything else."""
    try:
        held = os.open(storage, _PINNED)
    except FileNotFoundError:
        return None
    try:
        device = os.fstat(held).st_dev
        for name in (attempt_id, "scratch"):
            try:
                child = os.open(name, _PINNED, dir_fd=held)
            except FileNotFoundError:
                return None
            os.close(held)
            held = child
            if os.fstat(held).st_dev != device:
                raise OSError(errno.EXDEV, "an attempt's scratch is not on its workspace storage's filesystem")
        found, held = held, None
        return found
    finally:
        if held is not None:
            os.close(held)


def measured(place):
    """Allocated bytes under one directory (every inode once, shared links
    included: this is what a guard is held to), or None when unmeasurable."""
    _directory(place, "a temp-space root")
    try:
        descriptor = _pinned(place)
    except OSError:
        return None
    if descriptor is None:
        return None
    tally = _Tally()
    return tally.total if _walked(descriptor, tally) else None


def attempt_usage(storage, attempt_id):
    """What one attempt holds on its disk scratch now, measured by THIS
    manager over `<storage>/<attempt>/scratch`: a `_Tally`, or None when it
    is uncertain.

    THE WHOLE SCRATCH IS MEASURED, NOT THE NAMES IN IT. The scratch is bound
    writable into the worker, so every name inside it is the worker's to
    rename or replace: a temp root moved to another name, the verifier's
    directory renamed while it stays mounted, or an empty directory put in
    a root's place would all hide usage from a measurement that looked for
    `baton-temp-*`. The one identity a worker cannot change is the scratch
    directory itself, whose name lives in a parent the worker has no mount
    of. So the manager pins THAT directory, no-follow, and counts everything
    under it, whatever it is called. (A rename out of it into another mount
    is refused by the kernel as a cross-device move.)

    NOTHING IS FOLLOWED. Every directory is opened no-follow relative to its
    pinned parent; a link is counted as the entry it is and never entered,
    and each inode is counted once. An absent scratch holds nothing; a
    scratch that is a link, or anything unreadable, is uncertain. So is one
    reached through a link: the attempt's home is pinned no-follow too
    (`_pinned_scratch`)."""
    _attempt(attempt_id)
    try:
        scratch = _pinned_scratch(storage, attempt_id)
    except OSError:
        return None
    tally = _Tally()
    if scratch is None:
        return tally
    return tally if _walked(scratch, tally) else None


def resolved(setting):
    """Ask a deployment's setting capability now: (bytes, command), checked."""
    if not callable(setting):
        _refuse("a temp-space setting is read through the deployment's "
                "capability", code="schema")
    answered = setting()
    if type(answered) is not tuple or len(answered) != 2:
        _refuse("a temp-space setting is (bytes, command)", code="schema")
    size, command = answered
    _command(command)
    return _size(size, f"the configured {SETTING}", command), command


class Policy:
    """One deployment's worker temp space: the workspace storage every
    attempt's scratch lives under, and the setting, RESOLVED AT EACH USE from
    the installed instance (so a `set-temp-space` reaches the next attempt
    with no restart). `setting` is the deployment's capability answering
    (bytes, complete command short of its value, or None)."""

    def __init__(self, storage, setting):
        self.storage = _directory(storage, "the manager's workspace storage")
        if not callable(setting):
            _refuse("a temp-space policy is given the capability that reads "
                    "its installed setting", code="schema")
        self._setting = setting

    def setting(self):
        return resolved(self._setting)

    def scratch_of(self, attempt_id):
        return os.path.join(self.storage, _attempt(attempt_id), "scratch")


def _attempt(value):
    """One attempt id: a single path component the manager minted."""
    if type(value) is not str or not value or len(value) > 256 \
            or "/" in value or "\0" in value or value in (".", "..") \
            or any(ord(one) < 33 for one in value):
        _refuse("an attempt id is one bounded path component", code="schema")
    return value


def _free(storage):
    found = os.statvfs(storage)
    return found.f_bavail * found.f_frsize


def assessment(storage, limit, command, live, ended=()):
    """The disk arithmetic of one reservation of `limit` bytes on `storage`
    beside `live`, as a document status can project and a refusal can say.

    `live` is every OTHER live reservation as (attempt id, bytes), read from
    the Job store. Each still reserves its bytes less what it has provably
    used up itself (this manager's own no-follow measurement, `credited`), or
    ALL of them when that cannot be measured; the storage's free bytes less
    that sum must cover `limit`. `ended` names attempts whose reservation is
    over but whose temp roots are not reclaimed yet.

    FREE IS READ BEFORE AND AFTER THE MEASUREMENTS and the smaller reading is
    used. A credit is only sound against a free reading taken with it: a
    writer that grew after the first reading would be credited bytes that
    reading still called free. So when the two readings disagree everything
    is measured once more, and if they still disagree NO usage is credited:
    every live reservation keeps its full bytes (`settled` is False). A file
    with several links that changed while it was measured is measured once
    more too, a moment later, and is never credited on a reading it moved
    under (`_Tally`): neither against a reservation nor as `reclaimable`.

    `reclaimable` is what the scratches of `live` and `ended` occupy now AND
    THEIR EMPTYING WOULD GIVE BACK (None when any is unmeasurable): each
    attempt's `credited` bytes, the inodes every link of which is inside its
    own scratch, on stable evidence. Bytes also linked from OUTSIDE a scratch
    (05S, review r5 finding 6) are not counted: removing the scratch's name for them frees
    nothing while the other name stands, and a worker can make such a link
    for nothing, so counting them would turn a storage that can never hold
    the setting into an endless wait. A shortage `reclaimable` would cover
    is a wait, not a setting the storage can never hold (`recoverable`).

    Answers `fits`, the numbers, the `holders` (attempt id, bytes, used --
    None when uncertain -- and still), and the remedy as ONE complete command
    (`fix`) or the plain reason none exists (`no_fix`), and the sentence.

    05R round 5 (C-a): AND THE SAME REMEDY AS `exits`, the structure a
    refusal of this shortage carries (`temp_space_ledger.admit` / `reserve`):
    the command as its argv (`fix`), or `none` with the reason no command
    exists -- beside the waiting and the freeing of disk, which are not
    commands of this product and are said in the exit's text."""
    _directory(storage, "the manager's workspace storage")
    _size(limit, f"the configured {SETTING}", command)
    _command(command)
    live = list(live)
    for attempt_id, held in live:
        _attempt(attempt_id)
        _size(held, "a live temp-space reservation's bytes")
    ended = [_attempt(one) for one in ended]
    for last in (False, True):
        before = _free(storage)
        usages = {attempt_id: attempt_usage(storage, attempt_id)
                  for attempt_id in [one for one, _held in live] + ended}
        after = _free(storage)
        settled = before == after
        moving = any(one is not None and one.unsettled for one in usages.values())
        if last or (settled and not moving):
            break
        if moving:
            time.sleep(2 * _CTIME_GRAIN / 10 ** 9)
    free = min(before, after)
    reserved, holders = 0, []
    for attempt_id, held in live:
        usage = usages[attempt_id]
        used = None if usage is None or not settled else usage.credited
        still = held if used is None else max(held - used, 0)
        holders.append({"attempt_id": attempt_id, "bytes": held, "used": used, "still": still})
        reserved += still
    reclaimable = (None if any(one is None for one in usages.values())
                   else sum(one.credited for one in usages.values()))
    room = free - reserved
    recoverable = reclaimable is None or free + reclaimable >= limit
    fix = no_fix = None
    if command is None:
        no_fix = ("no supported command changes the setting of this "
                  "deployment, which is not an installed instance")
    elif room >= MIN_BYTES:
        fix = f"{command} {min(room, MAX_BYTES)}"
    else:
        no_fix = (f"no setting fits because less than {MIN_BYTES} bytes, the "
                  f"setting's floor, remain")
    blocking_ids = sorted(one["attempt_id"] for one in holders if one["still"])
    blocking = (f"live attempts {', '.join(blocking_ids[:8])}"
                + (f" and {len(blocking_ids) - 8} more" if len(blocking_ids) > 8 else "")
                + f" still reserve {reserved} bytes" if blocking_ids
                else "no live attempt reserves any of it")
    # `cause` carries no command: a status prints the remedy verbatim on its
    # own line. `text` is the refusal sentence, which carries its fix.
    cause = (f"worker temp space on {storage} is short: {free} bytes are free, "
             f"{blocking}, so {room} bytes remain and the {SETTING} setting is "
             f"{limit} bytes"
             + ("" if settled else "; the disk changed while it was measured, so no "
                                   "usage was credited against a live reservation")
             + ("" if not reclaimable else f"; {reclaimable} bytes of attempt temp "
                                           f"space come back when those attempts end and are reclaimed"))
    text = (f"{cause}. Wait for those attempts to end, free disk space "
            f"on {storage}, or "
            + (f"lower the setting with `{fix}`" if fix is not None else no_fix))
    otherwise = f"wait for those attempts to end or free disk space on {storage}"
    exits = _setting_exits(fix, f"lower the {SETTING} setting to what {storage} can hold now ({_SETTING_READ}); otherwise {otherwise}"
                           if fix is not None else f"{otherwise}; {no_fix}")
    return {"fits": room >= limit, "storage": storage, "limit": limit, "command": command,
            "free": free, "reserved": reserved, "room": room, "holders": holders,
            "settled": settled, "reclaimable": reclaimable, "recoverable": recoverable,
            "fix": fix, "no_fix": no_fix, "cause": cause, "text": text, "exits": exits}


def shortage(storage, limit, command, live):
    """None when `storage` can hold `limit` more temp bytes beside `live`,
    else the refusal sentence naming the blocking attempts and the fix
    (`assessment` is the same arithmetic as a document); the sentence
    carries the same remedy as its `exits` (`_Shortage`)."""
    found = assessment(storage, limit, command, live)
    return None if found["fits"] else _Shortage(found["text"], found["exits"])


class _Shortage(str):
    """05R round 5 (C-a): the shortage sentence `shortage` answers, CARRYING
    ITS REMEDY AS `exits` (the assessment's own: the pool command as argv, or
    `none`). It is the sentence wherever a sentence is read; a caller that
    raises it as a refusal (`temp_space_ledger.admit` / `reserve`) takes the
    structure from the same answer, so the measurement is made once and the
    remedy is never read back out of the words."""

    def __new__(cls, text, exits):
        said = super().__new__(cls, text)
        said.exits = [dict(one) for one in exits]
        return said


def _undelivered(refused):
    """05R round 4 (G3c): A DELIVERY THAT CANNOT BE MADE STATES ITS REMEDY,
    AS A SENTENCE AND AS A STRUCTURED EXIT. A refusal that already carries
    exits is itself: a reserved size that is not a valid setting carries the
    pool command as argv, or `none` where the deployment has no command
    (round 5, C-a: built where the size is validated, `_size`). Any other
    -- a scratch that is not the attempt's own provisioned directory, one on
    memory or a noexec mount, a verifier name something else stands at -- has
    no supported command: its message says so (its own sentence when it
    already does, `NO_DELIVERY_COMMAND` otherwise) and its exit is `none`."""
    if getattr(refused, "exits", None):
        return refused
    # rc.11 batch (owner option C, 2026-12-17): a missing or invalid verifier
    # directory is 05S's refusal, whose exit is a new Run for a phase attempt
    # (`temp_space_new_run`); it is itself here, and an integration attempt
    # states 05R's remedy for it (`_for_integration`).
    if getattr(refused, "temp_space_new_run", False) is True:
        return refused
    stated = any(one in refused.message for one in ("No command changes this", "No supported command"))
    said = ContractRefusal(refused.category, refused.code, refused.message if stated else refused.message.rstrip(". ") + ". " + NO_DELIVERY_COMMAND, durable=refused.durable)
    said.temp_space_fix = None
    return _with_exits(said, [_exit("none", NO_DELIVERY_COMMAND)])


def deliver(storage, scratch_delivered, attempt_id, limit, command):
    """Deliver one attempt's RESERVED temp space: its read-only document and
    the verifier's directory, after proving the scratch is disk that permits
    exec. The reservation itself is the Job store's; nothing here admits.

    05R round 4 (G3c): every refusal of it carries its remedy (`_undelivered`)."""
    try:
        return _delivered(storage, scratch_delivered, attempt_id, limit, command)
    except ContractRefusal as refused:
        said = _undelivered(refused)
        if said is refused:
            raise
        raise said from refused


def _delivered(storage, scratch_delivered, attempt_id, limit, command):
    _directory(storage, "the manager's workspace storage")
    _directory(scratch_delivered, "an attempt scratch")
    _attempt(attempt_id)
    if scratch_delivered != os.path.join(storage, attempt_id, "scratch"):
        _refuse("an attempt scratch is `<storage>/<attempt>/scratch` under "
                "the manager's workspace storage, named by its attempt id",
                code="path")
    _size(limit, f"the reserved {SETTING}", command)
    _command(command)
    kind = None
    for point, found in workspaces.mount_table(
            what="the filesystem an attempt scratch is on"):
        if scratch_delivered == point \
                or scratch_delivered.startswith(point.rstrip("/") + "/"):
            if kind is None or len(point) >= len(kind[0]):
                kind = (point, found)
    if kind is None or kind[1] in source_boundary.MEMORY_FILESYSTEMS:
        _refuse(f"the attempt scratch {scratch_delivered} is on "
                f"{kind[1] if kind else 'an unknown filesystem'}, not disk; "
                f"worker TMPDIR is disk capacity under the {SETTING} setting. "
                f"No command changes this: put the instance's workspace "
                f"storage {storage} on a disk filesystem", code="path")
    lock = os.open(os.path.join(storage, LOCK),
                   os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if os.statvfs(scratch_delivered).f_flag & os.ST_NOEXEC:
            _refuse(f"the attempt scratch {scratch_delivered} is on a noexec "
                    f"mount; worker TMPDIR must permit executing what a build "
                    f"compiles there. No command changes this: remount the "
                    f"workspace storage {storage} without noexec", code="path")
        for directory in VERIFIER_DIRECTORIES:
            verifier = os.path.join(scratch_delivered, directory)
            try:
                os.mkdir(verifier, 0o700)
            except FileExistsError:
                if not stat.S_ISDIR(os.lstat(verifier).st_mode):
                    raise _verifier_refusal(f"{verifier} is not an ordinary directory, so the verifier's disk TMPDIR cannot be delivered",
                                            plain=f"{verifier} is not an ordinary directory")
            os.chmod(verifier, 0o700)
        body = {"schema": DELIVERY_SCHEMA, "attempt_id": attempt_id,
                "bytes": limit, "setting": SETTING, "command": command}
        _written(os.path.join(scratch_delivered, DOCUMENT),
                 (json.dumps(body, sort_keys=True) + "\n").encode("utf-8"),
                 0o444)
        return body
    finally:
        os.close(lock)


def _mounted_under(place):
    """The mount points AT OR BELOW one directory in this manager's own mount
    table, or None when the table cannot be read (which is never read as
    "no mounts here": the answer protects a recursive removal)."""
    try:
        table = workspaces.mount_table(what="the filesystems mounted under an attempt scratch")
    except ContractRefusal:
        return None
    bases = {place.rstrip("/"), os.path.realpath(place).rstrip("/")}
    return sorted({point for point, _kind in table
                   if any(point.rstrip("/") == base or point.startswith(base + "/") for base in bases)})


def empty(storage, attempt_id):
    """EMPTY ONE ATTEMPT'S WHOLE SCRATCH (owner 2026-12-16: `/scratch` is
    disposable and Baton empties it when the attempt settles). Everything
    under `<storage>/<attempt>/scratch` goes, whatever it is called -- a
    root the worker renamed is content like any other -- and the scratch
    directory itself stays, empty. None when everything went, else one
    sentence saying what stayed and why.

    ITERATIVE, ONE HELD DESCRIPTOR, NOTHING FOLLOWED (`_traversed`): the
    scratch is pinned no-follow, every directory is entered by a no-follow
    open under its pinned parent with its identity proved, and every other
    entry -- a link included -- is unlinked as the entry it is, relative to
    that descriptor. A tree deeper than any recursion or path length is
    removed the same way.

    NO MOUNT IS CROSSED. Nothing is removed at all while this manager's
    mount table shows a filesystem mounted at or below the scratch (or the
    table cannot be read), and during the walk a directory on another
    device than the scratch is neither entered nor removed.

    IDEMPOTENT. A pass that was interrupted, or that could not remove
    something, leaves what it left; the next pass removes what it can. The
    caller measures what remains and accounts for exactly that."""
    _directory(storage, "the manager's workspace storage")
    place = os.path.join(storage, _attempt(attempt_id), "scratch")
    mounts = _mounted_under(place)
    if mounts is None:
        return "this manager could not read its mount table, so nothing under the scratch was removed"
    if mounts:
        return f"a filesystem is mounted at {mounts[0]}, so nothing under the scratch was removed"
    try:
        # Round 9 (A4): pinned component by component, so a link in the
        # attempt's home is refused as one in the scratch's own place is.
        descriptor = _pinned_scratch(storage, attempt_id)
    except OSError as failure:
        return f"the scratch is not a directory this manager can open ({type(failure).__name__})"
    if descriptor is None:
        return None
    try:
        device = os.fstat(descriptor).st_dev
    except OSError as failure:
        os.close(descriptor)
        return f"the scratch could not be read ({type(failure).__name__})"
    stayed = []

    def entered(current, name, found):
        if stat.S_ISDIR(found.st_mode):
            if found.st_dev != device:
                stayed.append(f"{name} (on another filesystem)")
                return False
            try:
                # No-follow: a name that is a link is refused, never followed.
                os.chmod(name, 0o700, dir_fd=current, follow_symlinks=False)
            except (OSError, ValueError, NotImplementedError):
                pass
            # A directory this manager cannot enter stays, AND THE WALK GOES
            # ON: one obstacle must not keep its siblings on the disk.
            try:
                reachable = os.access(name, os.R_OK | os.W_OK | os.X_OK, dir_fd=current)
            except OSError:
                reachable = False
            if not reachable:
                stayed.append(f"{name} (this manager may not enter it)")
            return reachable
        try:
            os.unlink(name, dir_fd=current)
        except FileNotFoundError:
            pass
        except OSError as failure:
            stayed.append(f"{name} ({type(failure).__name__})")
        return False

    def left(parent, name):
        try:
            os.rmdir(name, dir_fd=parent)
        except FileNotFoundError:
            pass
        except OSError as failure:
            stayed.append(f"{name} ({type(failure).__name__})")

    whole = _traversed(descriptor, entered, left)
    if stayed:
        return (f"{len(stayed)} entr{'y' if len(stayed) == 1 else 'ies'} could not be removed, the first "
                f"{stayed[0][:200]}")
    if not whole:
        return "a directory under the scratch could not be read or changed while it was walked"
    return None


def scratch_of(storage, attempt_id):
    """THE ABSOLUTE PATH OF ONE ATTEMPT'S SCRATCH, derived by the manager
    from its own workspace storage and the attempt id it minted -- never
    from anything a worker wrote. It is what a remainder is listed under."""
    return os.path.join(os.path.abspath(_directory(storage, "the manager's workspace storage")),
                        _attempt(attempt_id), "scratch")


def _left(storage, attempt_id):
    """What is STILL IN one attempt's scratch, read through one pinned
    no-follow descriptor: the entry names (at most 8), an empty list for a
    scratch that is empty or absent, or None when it cannot be read (which
    is never read as "empty")."""
    try:
        descriptor = _pinned_scratch(storage, _attempt(attempt_id))
    except OSError:
        return None
    if descriptor is None:
        return []
    try:
        with os.scandir(descriptor) as entries:
            return sorted(entry.name for _count, entry in zip(range(8), entries))
    except OSError:
        return None
    finally:
        os.close(descriptor)


def settle(storage, attempt_id, measured_before=None):
    """EMPTY one settled attempt's scratch AND ACCOUNT FOR IT HONESTLY:
    {whole, removed, retained, why, scratch}.

    ONE REMOVAL PATH (round 8, rule X). This is the only way Baton removes
    anything from an attempt's scratch, and it removes through `empty`
    alone: one held descriptor, nothing followed, no mount crossed. There
    is no other, earlier or lighter removal; a caller that may not settle
    yet removes nothing.

    `whole` IS A POSITIVE FINDING, IN ORDER: the emptying reported no
    obstacle, THEN the scratch was read back through a pinned descriptor
    and holds NO ENTRY (`_left`; an entry that occupies no block is still
    an entry), THEN the manager measured it at zero bytes. Anything else --
    an entry that stayed, a scratch that cannot be read back or measured --
    is not whole, and `why` says which.

    `retained` is what THIS manager measures in the attempt's whole scratch
    after the removal (None when it cannot measure it) and `removed` is what
    actually went: the bytes measured before (`measured_before`, the final
    measurement or the standing remainder when the caller holds one, else a
    measurement taken now) less what remains. Whatever could not be removed
    is still on the disk, still counted by every free-space reading and
    never reported as reclaimed. `scratch` is the directory, absolute, as
    the manager derives it (`scratch_of`)."""
    place = scratch_of(storage, attempt_id)
    before = attempt_usage(storage, attempt_id)
    why = empty(storage, attempt_id)
    left = _left(storage, attempt_id)
    after = attempt_usage(storage, attempt_id)
    retained = None if after is None else after.total
    started = measured_before if measured_before is not None else (None if before is None else before.total)
    removed = None if retained is None or started is None else max(started - retained, 0)
    if why is None and left is None:
        why = "the scratch could not be read back after it was emptied, so it is not known to be empty"
    elif why is None and left:
        why = (f"{'at least ' if len(left) >= 8 else ''}{len(left)} entr{'y' if len(left) == 1 else 'ies'} "
               f"remained after it was emptied, the first {left[0][:200]}")
    elif why is None and retained is None:
        why = "what remains in the scratch could not be measured after it was emptied"
    elif why is None and retained:
        why = "it was not all removed"
    whole = why is None and left == [] and retained == 0
    return {"whole": whole, "removed": removed, "retained": retained, "why": None if whole else why,
            "scratch": place}


def _pending_place(storage, attempt_id, kind=None):
    _directory(storage, "the manager's workspace storage")
    if kind not in (None, STOP_ACCEPTED, STOP_CONFIRMED):
        _refuse("a kept temp-space record is the failure decision or one of the engine's stop answers",
                code="schema")
    return os.path.join(storage, PENDING if kind is None else f"{PENDING}.{kind}", _attempt(attempt_id))


def pending_put(storage, attempt_id, document, kind=None):
    """Keep one decision the Job store could not take, durably, where no
    worker can reach: `<storage>/.baton-temp-space-pending/<attempt>` (the
    storage root is mounted into no worker). THE MARKER'S EXISTENCE IS THE
    FACT -- an empty file needs no data block, so it can be made on a disk
    too full to hold the row -- and the document is written into it when
    there is room. True when the marker exists afterwards.

    Round 8: `kind` keeps an ENGINE ANSWER the same way, each kind in its
    own directory beside the first (`STOP_ACCEPTED`, `STOP_CONFIRMED`): what
    the engine said is never lost to a journal write that failed."""
    place = _pending_place(storage, attempt_id, kind)
    try:
        os.mkdir(os.path.dirname(place), 0o700)
    except FileExistsError:
        pass
    except OSError:
        return False
    try:
        held = os.open(place, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    except OSError:
        return False
    try:
        try:
            if os.fstat(held).st_size == 0:
                os.write(held, (json.dumps(document, sort_keys=True) + "\n").encode("utf-8"))
            os.fsync(held)
        except OSError:
            pass                        # the empty marker still stands
    finally:
        os.close(held)
    try:
        parent = os.open(os.path.dirname(place), _PINNED)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    except OSError:
        pass
    return True


def pending_of(storage, attempt_id, kind=None):
    """The decision kept for this attempt: its document, an empty document
    when only the marker could be written, or None when there is none."""
    place = _pending_place(storage, attempt_id, kind)
    try:
        held = os.open(place, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        return None
    except OSError:
        return {}
    try:
        body = os.read(held, _MAX_DOCUMENT_BYTES + 1)
    except OSError:
        return {}
    finally:
        os.close(held)
    try:
        found = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return {}
    return found if type(found) is dict else {}


def pending_cleared(storage, attempt_id, kind=None):
    """The Job store holds the row now: drop the marker."""
    try:
        os.unlink(_pending_place(storage, attempt_id, kind))
    except FileNotFoundError:
        pass
