"""Operator discussion carried BY a Work from capture, within Authority ownership.

A thread and its posts belong to the Work row itself, so they exist the moment
a Work does -- before any Job -- and stay reachable under the same Work ID
through nomination, execution, completion and archive without being copied or
reattached: nomination updates the Work row and this relation never moves.

LIKE A LABEL, NOT LIKE A HANDOFF. `work_message` is the worker's attributed
clarification/finding path, bound to an exact assignment and claim; this is
the operator's own notebook on the objective. Opening a thread or posting to
it is archive metadata: it nominates, schedules, reopens and re-authorizes
nothing, is permitted whatever the Work's phase, and requires owner
authentication exactly as capture does -- a session capability is deliberately
not enough to speak as the installed owner.

THE REFERENCE IS RESOLVED BEFORE THE SIGNATURE, so one act retried under its
operation identity converges whichever spelling -- compact or full -- the
operator used; the journalled operands carry the one canonical identity.
"""
from .catalog import _owner
from .display import display_of, resolve
from .errors import Refusal, name_of
from .identity import check_opaque_id, check_text, signature_of
from .labels import canonical_label

# A post is operator prose, bounded like a worker message body: enough for a
# real question or decision note, small enough that a thread stays readable.
MAX_BODY_BYTES = 16384


def _thread_name(value):
    return canonical_label(value, what="a Work thread name")


def _body(value):
    check_text(value, "a discussion post body")
    if not value.strip():
        raise Refusal("a discussion post body must be nonblank")
    if len(value.encode("utf-8")) > MAX_BODY_BYTES:
        raise Refusal(
            f"a discussion post body is at most {MAX_BODY_BYTES} bytes encoded")
    return value


def _recorded(core, owner, recorded):
    """(author, instant, journal instant) of an act: the owner now, or (06C `job load`) the
    author and time a loaded thread or post was originally recorded with."""
    actor = _owner(core, owner)
    now = core._now()
    if recorded is None:
        return actor["participant"], now, now
    author, at = recorded
    check_text(author, "a recorded author")
    check_text(at, "a recorded time")
    return author, at, now


def open_thread(core, owner, *, work, thread, operation_id, recorded=None):
    """One named thread on one Work, as a replayable owner act."""
    author, at, now = _recorded(core, owner, recorded)
    check_opaque_id(operation_id, "every mutating operation needs an operation id, and one")
    named = _thread_name(thread)
    work_id = resolve(core, work)

    def act():
        core._work(work_id)
        if core._store.get("SELECT 1 AS held FROM work_thread WHERE work_id=? AND thread=?",
                           work_id, named) is not None:
            raise Refusal(f"Job {name_of(work_id)} already carries the thread {name_of(named)}")
        core._store.run(
            "INSERT INTO work_thread (work_id, thread, opened_by, operation_id, opened_at) "
            "VALUES (?, ?, ?, ?, ?)", work_id, named, author, operation_id, at)
        return dict(schema="baton.v12.work-thread/1", authority_uuid=core.authority_uuid,
                    work_id=work_id, display_id=display_of(core, work_id), thread=named,
                    opened_by=author, operation_id=operation_id, at=at)

    return core._store.replay(
        operation_id, signature_of("work-thread-open", dict(
            work_id=work_id, thread=named, **({} if recorded is None else dict(recorded=[author, at])))),
        act, at=now)


def post(core, owner, *, work, thread, body, operation_id, recorded=None):
    """One ordered post in one open thread; no scheduling effect of any kind."""
    author, at, now = _recorded(core, owner, recorded)
    check_opaque_id(operation_id, "every mutating operation needs an operation id, and one")
    named = _thread_name(thread)
    said = _body(body)
    work_id = resolve(core, work)

    def act():
        core._work(work_id)
        if core._store.get("SELECT 1 AS held FROM work_thread WHERE work_id=? AND thread=?",
                           work_id, named) is None:
            raise Refusal(
                f"Job {name_of(work_id)} has no thread {name_of(named)}; open it first")
        core._store.run(
            "INSERT INTO work_discussion (work_id, thread, author, body, operation_id, recorded_at) "
            "VALUES (?, ?, ?, ?, ?, ?)", work_id, named, author, said,
            operation_id, at)
        seq = core._store.get("SELECT seq FROM work_discussion WHERE operation_id=?",
                              operation_id)["seq"]
        return dict(schema="baton.v12.work-post/1", authority_uuid=core.authority_uuid,
                    work_id=work_id, display_id=display_of(core, work_id), thread=named,
                    seq=seq, author=author, body=said,
                    operation_id=operation_id, at=at)

    return core._store.replay(
        operation_id,
        signature_of("work-post", dict(work_id=work_id, thread=named, body=said,
                                       **({} if recorded is None else dict(recorded=[author, at])))),
        act, at=now)


def work_of_thread(core, thread):
    """092 M2: the Works holding the thread `thread`, newest first (by opening), as canonical Work IDs. READ-ONLY:
    one query on `work_thread`. Cross-team mail keys a conversation by its thread name, so this is how a message
    finds the Job holding its thread, open or closed, wherever that Job was recorded (export and load keep it)."""
    named = _thread_name(thread)

    def read():
        held = core._store.get(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='work_thread'")
        if held is None:
            return []
        return [row["work_id"] for row in core._store.all(
            "SELECT work_id FROM work_thread WHERE thread=? ORDER BY opened_at DESC, rowid DESC", named)]

    return core._store.read_snapshot(read)


def discussion(core, work, thread=None):
    """Every thread and post of one Work, in publication order. READ-ONLY.

    Both relations are read in one snapshot, filtered by one optional thread
    name. A store an earlier producer wrote has neither table and answers
    with empty collections rather than refusing the Work.
    """
    named = _thread_name(thread) if thread is not None else None

    def read():
        work_id = resolve(core, work)
        core._work(work_id)
        held = core._store.get(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='work_thread'")
        threads, posts = [], []
        if held is not None:
            threads = [dict(row) for row in core._store.all(
                "SELECT thread, opened_by, operation_id, opened_at FROM work_thread "
                "WHERE work_id=? ORDER BY opened_at, thread", work_id)
                if named is None or row["thread"] == named]
            posts = [dict(row) for row in core._store.all(
                "SELECT seq, thread, author, body, operation_id, recorded_at "
                "FROM work_discussion WHERE work_id=? ORDER BY seq", work_id)
                if named is None or row["thread"] == named]
        return dict(authority_uuid=core.authority_uuid, work_id=work_id,
                    display_id=display_of(core, work_id), threads=threads, posts=posts)

    return core._store.read_snapshot(read)
