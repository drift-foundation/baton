"""A Job's progress status: a short dated "what is happening now" (Job 05N).

PROGRESS IS NOT A PHASE (owner rulings 2026-12-16). It belongs to the Job, not
to a Run, so it survives Run replacement and may be set whatever the Job's
phase, parked included. Setting it nominates, schedules, reopens and
re-authorizes nothing. Every status is kept: the relation is append-only and
the latest row is the current status.

NOT A DISCUSSION POST. A Work thread post is unbounded operator prose and is
delivered to a running worker's inbox; a status is at most `MAX_CHARACTERS`
characters, is never delivered to a worker, and needs no thread to exist.

THE AUTHOR IS RECORDED TRUTHFULLY (owner ruling 2026-12-16, option A). The act
is the authenticated installed owner's. `author` names the participant the
status is from when that is not the owner (the copilot, a host fixer); the
row then keeps `author` = that participant and `attested_by` = the owner who
vouched for it, and readers show both. Omitted, the owner is the author.

A WORKER IS NEVER A DELEGATED AUTHOR, and that is decided HERE, at the
mutation boundary (review rounds 1-3). A worker is every participant that
handles a route on this Authority (`route_handler`: what install and the
bootstrap repeat register, `pool add-worker` included) and every participant
the instance's deployment configuration lists as a worker (`pool
compose-worker --admit` publishes one there and registers no handler).

THE MEMBERSHIP IS BOUND HERE, NEVER SUPPLIED BY A CALLER (review round 3).
No operand of the setter or of the validator names a worker set. The setter
finds the deployment configuration itself, from its own store's place in the
instance (`<root>/db/authority.sqlite3` -> `<root>/deployment.json`, the
names `tools.instance.layout` owns), and accepts it only when it is a regular
file owned by the authenticated owner account that names THIS Authority (its
uuid and this very store file). Anything else -- no file, a link, another
account's file, another Authority's document, a malformed worker list -- makes
the membership UNAVAILABLE and every delegated author is refused: fail
closed. The owner's own status and an exact retry never read it.

HELD THROUGH COMMIT. Every publisher of the deployment configuration holds an
exclusive lock on `<root>/.fresh-attempt.publication` (`DeploymentBinding.
_publishing`) while it replaces the file. A new delegated act takes that lock
SHARED before its transaction begins, reads the membership inside the
transaction, and releases the lock only after the commit: a worker cannot be
admitted between the check and the record. (Lock order is the publishers':
the publication lock, then the store.) A publisher that keeps the lock longer
than `PUBLICATION_WAIT` seconds gets the act refused (`Busy`), nothing
recorded. Workers post only through their own output channel (slice 2).

REPLAY FIRST. An exact retry of an accepted status returns its original
receipt whatever has changed since (a route, the membership): eligibility is
checked inside the transaction, and only for a NEW act. `faults` is the ONE
validator: the setter raises its first fault and the CLI collects all of
them, so a printed retry is checked by the same rules as a real call.
"""
import contextlib
import fcntl
import json
import os
import stat
import time

from ..records import Records, read_rows
from .catalog import _owner
from .display import display_of, resolve
from .errors import Refusal
from .identity import check_opaque_id, check_participant, check_text, signature_of

MAX_CHARACTERS = 255


def text_of(value):
    """The status text, bounded; never truncated."""
    check_text(value, "a progress status")
    if not value.strip():
        raise Refusal("a progress status must be nonblank")
    if len(value) > MAX_CHARACTERS:
        raise Refusal(f"a progress status is at most {MAX_CHARACTERS} characters and this one has "
                      f"{len(value)}; cut {len(value[MAX_CHARACTERS:])} characters and retry")
    return value


COLUMNS = ("seq", "author", "attested_by", "body", "operation_id", "recorded_at")


def _present(core):
    return read_rows(core._store._db, "sqlite_master", columns=("name",),
                     equal=(("type", "table"), ("name", "work_progress"))).fetchone() is not None


# The instance's own names, relative to the root that holds the store
# directory. `tools.instance.layout` and `fresh_attempt_ports.DeploymentBinding`
# own them; tests.tools.test_job_progress holds these to that layout.
DEPLOYMENT = "deployment.json"
PUBLICATION_LOCK = ".fresh-attempt.publication"
MAX_DEPLOYMENT_BYTES = 4 * 1024 * 1024
# How long a new delegated act waits for a publisher to release the lock.
PUBLICATION_WAIT = 10.0


class Busy(Refusal):
    """The deployment configuration is being published; nothing was recorded
    and the same call may simply be retried."""


class _Unavailable(Exception):
    pass


def _root(core):
    """The instance root this store sits in: <root>/<stores>/<store file>."""
    return os.path.dirname(os.path.dirname(os.path.realpath(str(core._store.path))))


def deployment_place(core):
    """Where this Authority's deployment configuration is, by its own store."""
    return os.path.join(_root(core), DEPLOYMENT)


def configured_workers(core, uid):
    """The participants the instance's deployment configuration lists as
    workers, read from the deployment bound to THIS Authority and owned by
    the authenticated account `uid`. Raises `_Unavailable` naming why when
    that document cannot be shown to be this Authority's own."""
    place = deployment_place(core)
    try:
        descriptor = os.open(place, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        raise _Unavailable("there is no deployment configuration at " + place) from None
    except OSError as failure:
        raise _Unavailable(place + " could not be opened (" + type(failure).__name__ + ")") from None
    with os.fdopen(descriptor, "rb") as handle:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != uid:
            raise _Unavailable(place + " is not a regular file owned by the authenticated owner account")
        if info.st_mode & 0o022 and os.stat(os.path.dirname(place)).st_mode & 0o011:
            raise _Unavailable(place + " is writable by group or others")
        raw = handle.read(MAX_DEPLOYMENT_BYTES + 1)
    try:
        document = json.loads(raw.decode("utf-8")) if len(raw) <= MAX_DEPLOYMENT_BYTES else None
    except ValueError:
        document = None
    if type(document) is not dict:
        raise _Unavailable(place + " is not one JSON deployment configuration")
    named = document.get("authority_store")
    try:
        own = (document.get("authority_uuid") == core.authority_uuid and type(named) is str
               and os.path.samefile(named, str(core._store.path)))
    except OSError:
        own = False
    if not own:
        raise _Unavailable(place + " does not name this Authority and its store")
    workers = document.get("workers")
    held = [one.get("deployment") if type(one) is dict else None for one in workers] if type(workers) is list else None
    if held is None or any(type(one) is not dict or type(one.get("participant")) is not str for one in held):
        raise _Unavailable(place + " does not list its workers as participants")
    return frozenset(one["participant"] for one in held)


@contextlib.contextmanager
def _publication_held(core, uid):
    """The deployment's publication lock, SHARED, from before the transaction
    until after its commit; yields False (and holds nothing, and creates
    nothing) when this store has no deployment configuration of its own
    beside it, which the act then refuses."""
    try:
        configured_workers(core, uid)
    except _Unavailable:
        yield False
        return
    place = os.path.join(_root(core), PUBLICATION_LOCK)
    try:
        descriptor = os.open(place, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    except OSError:
        yield False
        return
    try:
        deadline = time.monotonic() + PUBLICATION_WAIT
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
                break
            except (BlockingIOError, PermissionError):
                if time.monotonic() >= deadline:
                    raise Busy("the instance's deployment configuration is being published by another command, so "
                               "the progress author cannot be checked against its workers yet") from None
                time.sleep(0.02)
        yield True
    finally:
        os.close(descriptor)


def author_of(core, author, uid, *, held=True):
    """A delegated author (`--as`), validated: team.member grammar, then not a
    worker -- neither handling a route nor listed by the deployment
    configuration bound to this Authority (`configured_workers`; `uid` is the
    authenticated owner account). `held` False means the caller could not
    hold that configuration against publication: refused."""
    check_participant(author, what="the progress author (--as)")
    try:
        workers = configured_workers(core, uid)
        if not held:
            raise _Unavailable(deployment_place(core) + " changed while this status was being recorded")
    except _Unavailable as reason:
        raise Refusal("the instance's configured worker membership could not be read (" + str(reason) + "), so the "
                      "progress author cannot be shown not to be a worker; a delegated author is refused until it can") from None
    if author in workers:
        raise Refusal("the progress author is a configured worker of this instance; a worker's status comes "
                      "only through its own output channel")
    if core._store.get("SELECT 1 AS held FROM route_handler WHERE participant=? LIMIT 1", author) is not None:
        raise Refusal("the progress author is a worker participant of this instance (it handles a route); "
                      "a worker's status comes only through its own output channel")
    return author


def signature(work_id, author, body):
    return signature_of("work-progress", dict(work_id=work_id, author=author, body=body))


def request_state(core, operation_id, work_id, author, body):
    """'new', 'replay' (the exact act is already journalled) or 'conflict'
    (the id is journalled for other operands or retired). READ-ONLY."""
    prior = core._store.operation_row(operation_id)
    if prior is None:
        return "new"
    if prior["state"] == "committed" and prior["signature"] == signature(work_id, author, body):
        return "replay"
    return "conflict"


def faults(core, owner, *, work_id, text, operation_id, author=None):
    """EVERY fault of one proposed `job progress` call, as {field: refusal}:
    'request', 'author', 'text', 'conflict'. Empty means the call records (or
    exactly replays). READ-ONLY; the setter applies the same rules, and like
    it takes no worker set from its caller."""
    actor = _owner(core, owner)
    found = {}
    try:
        check_opaque_id(operation_id, "a request id")
    except Refusal as refusal:
        found["request"] = str(refusal)
    speaker = actor["participant"] if author is None else author
    state = "new"
    if "request" not in found:
        try:
            check_participant(speaker, what="the progress author (--as)")
            state = request_state(core, operation_id, work_id, speaker, text)
        except Refusal:
            pass
    if state == "replay":
        return found
    if state == "conflict":
        found["conflict"] = ("the request id " + operation_id + " already recorded a different act")
    if author is not None and author != actor["participant"]:
        try:
            author_of(core, author, actor["uid"])
        except Refusal as refusal:
            found["author"] = str(refusal)
    try:
        text_of(text)
    except Refusal as refusal:
        found["text"] = str(refusal)
    return found


def set_progress(core, owner, *, work, text, operation_id, author=None):
    """Record one progress status on one Job, as a replayable owner act."""
    actor = _owner(core, owner)
    check_opaque_id(operation_id, "every mutating operation needs an operation id, and one")
    said = text_of(text)
    speaker = actor["participant"] if author is None else check_participant(author, what="the progress author (--as)")
    attested = None if speaker == actor["participant"] else actor["participant"]
    work_id = resolve(core, work)
    at = core._now()
    held = [False]

    def act():
        # Eligibility is a NEW act's question, asked inside the transaction
        # and under the publication lock: an exact retry never reaches here
        # (`replay` answers it first).
        if attested is not None:
            author_of(core, speaker, actor["uid"], held=held[0])
        core._work(work_id)
        core._store.run(
            "INSERT INTO work_progress (work_id, author, attested_by, body, operation_id, recorded_at) "
            "VALUES (?, ?, ?, ?, ?, ?)", work_id, speaker, attested, said, operation_id, at)
        seq = core._store.get("SELECT seq FROM work_progress WHERE operation_id=?", operation_id)["seq"]
        return dict(schema="baton.v12.work-progress/1", authority_uuid=core.authority_uuid,
                    work_id=work_id, display_id=display_of(core, work_id), seq=seq,
                    author=speaker, attested_by=attested, body=said,
                    operation_id=operation_id, at=at)

    def record():
        return core._store.replay(operation_id, signature(work_id, speaker, said), act, at=at)

    # The owner's own status and an exact retry read no membership and wait
    # for no publisher. (A retry that stopped being exact between this read
    # and the transaction holds nothing, and `act` then refuses it.)
    if attested is None or request_state(core, operation_id, work_id, speaker, said) == "replay":
        return record()
    with _publication_held(core, actor["uid"]) as held[0]:
        return record()


def _rows(core, work_id):
    if not _present(core):
        return []
    return [dict(row) for row in read_rows(core._store._db, "work_progress", columns=COLUMNS,
                                           equal=(("work_id", work_id),), order=("seq",))]


def latest_by_work(core):
    """{work_id: its latest status} for every Job that has one, in ONE read.

    `work_snapshot` reads a detached snapshot whose `work_progress` already
    holds only each Job's latest row (`read_snapshot.load`), so this is one
    pass over at most one row per Job; on a live store it is one indexed
    query. Never the history, never a query per Job."""
    if not _present(core):
        return {}
    if isinstance(core._store._db, Records):
        rows = read_rows(core._store._db, "work_progress", columns=("work_id",) + COLUMNS, order=("seq",))
    else:
        rows = core._store.all("SELECT work_id, " + ", ".join(COLUMNS) + " FROM work_progress WHERE seq IN "
                               "(SELECT MAX(seq) FROM work_progress GROUP BY work_id) ORDER BY seq")
    held = {}
    for row in rows:
        row = dict(row)
        held[row.pop("work_id")] = row
    return held


def history(core, work):
    """Every status of one Job, oldest first. READ-ONLY."""
    def read():
        work_id = resolve(core, work)
        core._work(work_id)
        return dict(authority_uuid=core.authority_uuid, work_id=work_id,
                    display_id=display_of(core, work_id), progress=_rows(core, work_id))

    return core._store.read_snapshot(read)
