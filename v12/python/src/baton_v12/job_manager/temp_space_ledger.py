"""05J: WORKER TEMP-SPACE RESERVATIONS, HELD BY THE JOB STORE.

A worker attempt's disk temp space (DESIGN ART-1a) is reserved at admission
and released at settlement, and it is reserved IN THE SAME ACT that reserves
the scheduler allocation: `scheduler.reserve` asks `admit` inside its own
transaction, so the allocation row and the reservation row commit together or
not at all. A reservation is one journal row (`KIND`) carrying the attempt id
and its bytes. It may be DELIVERED exactly while its allocation is live
(`active`): a released allocation ends the delivery, whichever existing path
released it -- ordinary settlement, stale recovery, cleanup, a never-started
attempt that was reconciled.

THE ACCOUNTING HOLD OUTLIVES THE ALLOCATION (round 8, rule X). Admission
counts a reservation (`live`) until its CLOSURE IS COMMITTED: the manager
emptied the attempt's scratch, read it back empty, and the Job store holds
that (a release row with `reclaimed` true, or `remainder_ended` after a
release that left something). Releasing the allocation, a release row that
left a remainder, and a removal whose record could not be written all leave
the hold where it was, and the sweep that runs before every reservation and
on every tick finishes and records the removal. So nothing is admitted
against bytes that are still on the disk or against a removal nobody
recorded.

AN ATTEMPT WITH NO ALLOCATION (a derived judgment, a failure analysis) is
reserved by `reserve` when its runtime is started; it may be delivered until
`release` records its release, which the worker composition writes after it
positively observes the writer stopped and the attempt settled (its cleanup
axis terminal), or ended before any start. Its hold ends at closure, as
every other.

NOTHING A WORKER CAN WRITE IS READ HERE. The worker's delivery document in
its scratch is an output of this ledger, never an input to it.

A TERMINAL CAPACITY FAILURE IS A ROW HERE TOO (`fail`, `failure_of`). The
manager writes it when ITS OWN MEASUREMENT finds an attempt over its temp
space -- nothing a worker says is a source, and no worker text enters the
row -- and from then on the row alone answers: deleting the worker's scratch
or the worker itself changes nothing, the classification (`temp-space`) is
kept, and the worker composition stops the container, starts no further
runtime and publishes no further command for that attempt. The row carries
the remedy as one complete command generated from the manager's own policy
(`fix`), or None when no command exists.

EVERY RESERVATION IS RECLAIMED ONCE (`unreleased`, `release`). A release row
records that the manager removed the attempt's temp bytes after its writer
was confirmed stopped or never started, and whether every byte went. For an
attempt with an allocation the row is bookkeeping (the allocation decides
liveness); for one without it is what ends the reservation.

EVERY ENFORCEMENT FACT IS A ROW BEFORE IT IS ACTED ON (round 7), and each is
read back from the store by whoever acts next -- a restarted manager, a
replayed ending -- never from process memory:

- a STRIKE (`strike`, `strikes`, `cleared`): one unmeasurable read of an
  attempt. Strikes are counted in runs; a measurement that succeeds closes
  the run (one row, written only when the run is not empty), and the
  `UNMEASURED_LIMIT`-th strike of a run is final: nothing clears it.
- the STOP (`stop_intended`, `stop_answered`, `stop_of`): that the manager
  set out to stop the exact runtime, that the engine ACCEPTED the order, and
  that the engine itself observed that runtime quiescent. Each is its own
  row, written when it becomes true, so an accepted order stays accepted
  whatever a later reconciliation refuses.
- the FINAL MEASUREMENT (`finalize`, `final_of`): what the manager measured
  in the attempt's scratch AFTER its writer positively ceased. Nothing is
  published, settled, removed or released for an attempt until this row, or
  the final strike, exists (`concluded`).
- SUCCESS IS A POSITIVE RECORD (round 8, rule W; `verdict_of`): a stopped
  attempt is within its temp space only when the store holds a final
  measurement that says `within`. The absence of a failure row proves
  nothing. A durable verdict of `over` or `unmeasurable` whose failure row
  could not be written still fails the attempt, and the row is owed
  (`owed_failure`) and written by whoever reads next.
- a FAILURE SETTLEMENT (`settlement_intended`, `settlement_recorded`): that
  the manager set out to end a failed, stopped attempt nobody else will
  end, and that its cleanup reached a terminal state.
- the EMPTYING INTENT (`emptying_intended`) is written before anything is
  removed from a settled attempt's scratch; a store that cannot take it
  removes nothing.
- the RELEASE is written AFTER THE ATTEMPT'S SCRATCH WAS EMPTIED at its
  settlement (owner 2026-12-16) and says what was ACTUALLY REMOVED and what
  REMAINS (`removed`, `retained`, and `why` anything stayed); `reclaimed` is
  True only when the manager measured the scratch empty afterwards. Bytes
  that remain are a REMAINDER the ledger keeps open (`remainders`): the
  manager empties again on later ticks and after a restart, each pass that
  removed something or met a different obstacle is its own row (`emptied`),
  and the remainder closes only when the scratch is read back empty and
  that pass is committed (`remainder_ended`). Remaining bytes are never
  reported as reclaimed. Every row that leaves something names the
  attempt's scratch by its ABSOLUTE MANAGER-DERIVED PATH and the current
  reason, so status lists each remainder where an operator can find it
  (`remaining`).

- the UNSTARTED RECOVERY (05S; `unstarted_intended`, `unstarted_refused`,
  `unstarted_carried`, `unstarted`): that the manager set out to end a
  NEVER-STARTED attempt whose reservation no allocation will end (fence,
  settle, release), each time that recovery was refused for a different
  reason, and that its ending WAS CARRIED to both owners (the Authority's
  fence and gate discharge, the control store's settlement). The carried row
  is the ending's outcome and the release row is the reservation's: 05J's
  settlement releases a settled attempt's bytes on its own evidence (no
  writer can exist), so an ending half-carried at the Authority is found by
  its intent with no carried row (`unstarted_owed`), whatever became of the
  reservation. An intended recovery that is refused and not yet carried is
  what status lists (`unstarted`), so neither a held reservation nor a
  half-ended attempt is ever silent.

- the VERIFIER EXIT (05S; `verifier_refused`, `verifier_exits_of`): that an
  attempt ended because its verifier temp directory was missing or invalid,
  with its exits as data (label, complete command or None, plain text), so
  status prints each command verbatim on its own line.

EVERY INTEGRITY REFUSAL HERE SAYS WHAT TO DO (`_broken`): each names a
runnable fix, or says plainly that none exists inside Baton and what the
operator does instead.
"""

import hashlib
import json
import os
import shlex

from ..contracts import ContractRefusal
from ..records import Records, read_rows
from ..worker_manager import temp_space as sizing
from .store import job_signature

__all__ = ["KIND", "RELEASE_KIND", "RELEASED_AT_STOP", "released_at_stop", "CLEANUP_REFUSED_KIND", "cleanup_refused", "cleanup_owed", "FAILED_KIND", "CLASSIFICATION", "admit", "reserve",
           "reservation_of", "release", "released", "unreleased", "live", "ended", "blocking",
           "fail", "failure", "failure_of", "failures", "installed_setting", "snapshot",
           "UNMEASURED_LIMIT", "strike", "strikes", "cleared", "stop_intended", "stop_answered", "stop_of",
           "finalize", "final_of", "concluded", "remainders", "remainder_ended", "enforcement_of", "emptied",
           "active", "closed", "verdict_of", "judgment", "owed_failure", "remaining",
           "settlement_intended", "settlement_recorded", "settlement_of", "emptying_intended", "emptying_of",
           "unstarted_intended", "unstarted_refused", "unstarted_carried", "unstarted_owed", "unstarted_of", "unstarted",
           "verifier_refused", "verifier_exits_of", "verifier_refusal", "verifier_refusal_of",
           "NO_STORE_FIX", "NO_CALLER_FIX", "READ_AGAIN_FIX"]

KIND = "temp-space.reserve"
RELEASE_KIND = "temp-space.release"
FAILED_KIND = "temp-space.failed"
# The classification a terminal capacity failure keeps, wherever it is read.
CLASSIFICATION = "temp-space"
# Both are the manager's own: it measured the attempt over its reservation,
# or it could not measure it on consecutive polls and fails it closed.
FAILURE_SOURCES = ("manager-measured", "manager-unmeasurable")
# Round 7: the enforcement journal (see the module text).
UNMEASURED_KIND = "temp-space.unmeasured"
MEASURED_KIND = "temp-space.measured"
STOP_INTENDED_KIND = "temp-space.stop-intended"
STOP_ACCEPTED_KIND = "temp-space.stop-accepted"
STOP_CONFIRMED_KIND = "temp-space.stop-confirmed"
FINAL_KIND = "temp-space.final"
REMAINDER_ENDED_KIND = "temp-space.remainder-ended"
# Round 7b: one later emptying pass of a settled attempt's scratch that removed something.
EMPTIED_KIND = "temp-space.emptied"
# Round 8: the restartable settlement of a failed, stopped attempt (intent, then outcome).
SETTLEMENT_INTENDED_KIND = "temp-space.failure-settlement-intended"
# Round 8: the manager set out to empty a settled attempt's scratch (written before the first removal).
EMPTYING_INTENDED_KIND = "temp-space.emptying-intended"
SETTLEMENT_KIND = "temp-space.failure-settled"
# 05S: the recovery of a never-started attempt's allocation-less reservation
# (intent, then each refusal whose reason changed; the outcome is the release).
UNSTARTED_INTENDED_KIND = "temp-space.unstarted-recovery-intended"
UNSTARTED_REFUSED_KIND = "temp-space.unstarted-recovery-refused"
UNSTARTED_CARRIED_KIND = "temp-space.unstarted-recovery-carried"
VERIFIER_REFUSED_KIND = "temp-space.verifier-refused"
# 06L round 3: the cleanup of a stopped judgment or analysis that the recovery
# pass could not settle yet (one row per change of reason; None: it settled).
CLEANUP_REFUSED_KIND = "temp-space.stopped-cleanup-refused"
MAX_WHY = 512
# What each integrity refusal of this ledger tells its reader to do (`_broken`).
NO_STORE_FIX = ("No Baton command repairs or rewrites a Job-store row, so none fixes this: stop this instance's "
                "manager, then either run the Baton release that wrote the row or restore the instance's Job "
                "store from your own backup of it, and start the manager again")
NO_CALLER_FIX = ("No command or setting changes this: it is a defect in the Baton code that called the ledger, "
                 "not in your installation; nothing was recorded, so report this message to whoever maintains "
                 "this Baton release")
READ_AGAIN_FIX = "Run the same status command again; no other command is needed"
# Consecutive unmeasurable reads that fail an attempt closed (owner 2026-12-16).
UNMEASURED_LIMIT = 3
FINAL_OUTCOMES = ("within", "over")
SNAPSHOT_ENFORCED = "temp_space_enforced"
MAX_FAILURE_DETAIL = 2048
# The snapshot tables a read-only status derives from (`snapshot`).
SNAPSHOT_LIVE = "temp_space_live"
SNAPSHOT_FAILED = "temp_space_failed"
SNAPSHOT_ENDED = "temp_space_ended"
SNAPSHOT_UNSTARTED = "temp_space_unstarted"
SNAPSHOT_VERIFIER = "temp_space_verifier_refused"
LIVE_ALLOCATIONS = ("reserved", "recovery-required")


def _broken(what, remedy):
    """One integrity refusal of this ledger: what is wrong, then what to do
    about it -- a runnable fix, or the plain statement that Baton has none
    and what the operator does instead (`NO_STORE_FIX`, `NO_CALLER_FIX`,
    `READ_AGAIN_FIX`). No refusal here is raised any other way."""
    return ContractRefusal("integrity", "schema", f"{what}. {remedy}")


def _operation(kind, attempt_id):
    sizing._attempt(attempt_id)
    return kind + ":" + attempt_id


def _held(row):
    try:
        held = json.loads(row["result"])
    except (TypeError, ValueError):
        held = None
    if type(held) is not dict or set(held) != {"attempt_id", "bytes", "command"}:
        raise _broken(f"temp-space reservation {row['operation_id']} is not the attempt, bytes and command "
                      f"this build journals", NO_STORE_FIX)
    return held


def _closures(connection):
    """The attempts whose reservation's CLOSURE IS COMMITTED: a release row
    that measured the scratch empty, or a release that left a remainder
    whose end is journalled. Two reads, whatever the number of attempts."""
    ended_ = {row["operation_id"][len(REMAINDER_ENDED_KIND) + 1:] for row in read_rows(
        connection, "operations", columns=("operation_id",),
        equal=(("kind", REMAINDER_ENDED_KIND), ("state", "committed")))}
    found = set()
    for row in read_rows(connection, "operations", columns=("operation_id", "result"),
                         equal=(("kind", RELEASE_KIND), ("state", "committed"))):
        attempt = row["operation_id"][len(RELEASE_KIND) + 1:]
        try:
            whole = json.loads(row["result"]).get("reclaimed") is True
        except (TypeError, ValueError, AttributeError):
            whole = False
        if whole or attempt in ended_:
            found.add(attempt)
    return found


def closed(store, attempt_id):
    """Whether this attempt's reservation is CLOSED: its scratch was emptied,
    read back empty, and that is committed. Only then is its hold gone."""
    held = released(store, attempt_id)
    return held is not None and (held.get("reclaimed") is True or store.operation_record(
        _operation(REMAINDER_ENDED_KIND, attempt_id)) is not None)


def active(store, attempt_id):
    """Whether this attempt's reservation may still be DELIVERED to it: its
    allocation is live, or it has none and no release is recorded. (The
    accounting hold is `live`, which lasts longer: until closure.)"""
    if reservation_of(store, attempt_id) is None:
        return False
    allocation = read_rows(store._connection, "stage_allocations", columns=("allocation_state",),
                           equal=(("assignment_id", attempt_id),)).fetchone()
    if allocation is not None:
        return allocation["allocation_state"] in LIVE_ALLOCATIONS
    return released(store, attempt_id) is None


def live(connection, exclude=None):
    """Every reservation admission still COUNTS, as (attempt id, bytes), from
    the journal alone: each one whose closure is not committed (`_closures`).
    Neither a released allocation nor a release row that left a remainder
    ends the hold -- only the committed record that the scratch was emptied
    and read back empty does (round 8, rule X). Over a status snapshot these
    are the rows `snapshot` read from the real store under the snapshot's
    own read transaction -- the actual reservations, instance-wide, never
    an estimate."""
    if isinstance(connection, Records):
        if SNAPSHOT_LIVE not in connection.tables:
            raise _broken("this status snapshot could not read the temp-space reservations, so nothing is "
                          "assumed about them", READ_AGAIN_FIX)
        return [(row["attempt_id"], row["bytes"]) for row in connection.tables[SNAPSHOT_LIVE]
                if row["attempt_id"] != exclude]
    found, over = [], _closures(connection)
    for row in read_rows(connection, "operations",
                         columns=("operation_id", "result"),
                         equal=(("kind", KIND), ("state", "committed"))):
        held = _held(row)
        attempt = held["attempt_id"]
        if attempt == exclude or attempt in over:
            continue
        found.append((attempt, held["bytes"]))
    return found


def ended(connection):
    """The attempts whose reservation is over but whose temp roots the
    manager has not reclaimed yet (no release row): disk that comes back at
    the next sweep. Over a status snapshot, the rows `snapshot` read."""
    if isinstance(connection, Records):
        return [row["attempt_id"] for row in connection.tables.get(SNAPSHOT_ENDED, ())]
    found = []
    for row in read_rows(connection, "operations", columns=("operation_id", "result"),
                         equal=(("kind", KIND), ("state", "committed"))):
        attempt = _held(row)["attempt_id"]
        if read_rows(connection, "operations", columns=("operation_id",),
                     equal=(("operation_id", _operation(RELEASE_KIND, attempt)),)).fetchone() is not None:
            continue
        allocation = read_rows(connection, "stage_allocations", columns=("allocation_state",),
                               equal=(("assignment_id", attempt),)).fetchone()
        if allocation is not None and allocation["allocation_state"] not in LIVE_ALLOCATIONS:
            found.append(attempt)
    return found


def blocking(connection, attempt_id, policy):
    """None when `policy`'s storage can hold this attempt's temp space beside
    every other live reservation, else the refusal sentence naming the
    blocking attempts and the remedy. A read: it reserves nothing."""
    size, command = policy.setting()
    short = sizing.shortage(policy.storage, size, command,
                            live(connection, exclude=attempt_id))
    return None if short is None else str(short)


def _short(storage, size, command, holders):
    """05R round 5 (C-a): None when `storage` can hold `size` more temp bytes
    beside `holders`, else THE SHORTAGE AS THE REFUSAL AN ADMISSION OR A
    RESERVATION RAISES: the assessment's own sentence, and its remedy as the
    refusal's structured exits (the complete `pool set-temp-space` command as
    argv, or `none` with the reason no command exists). A setting that is not
    a valid size, or a setting document that cannot be read, refuses before
    this with its own exits (`sizing._size`, `sizing.configured`); both are
    carried by whoever carries the refusal -- the scheduler's allocation, the
    manager's report (`manager._reason`), a preparation's recorded ending."""
    short = sizing.shortage(storage, size, command, holders)
    if short is None:
        return None
    return ContractRefusal("refused", "precondition", str(short), exits=getattr(short, "exits", None) or None)


def admit(store, connection, attempt_id, policy):
    """Reserve inside the caller's open transaction (the allocation's own).

    A shortage refuses WITHOUT `durable`, so the allocation is not written
    either and the next tick re-decides: waiting for running attempts is a
    wait, not an ending."""
    if store.operation_record(_operation(KIND, attempt_id)) is not None:
        return reservation_of(store, attempt_id)
    size, command = policy.setting()
    refusal = _short(policy.storage, size, command, live(connection, exclude=attempt_id))
    if refusal is not None:
        refusal.temp_space = refusal.message
        raise refusal
    held = {"attempt_id": attempt_id, "bytes": size, "command": command}
    return store.journal_within(connection, _operation(KIND, attempt_id), KIND,
                                job_signature(KIND, held), held)


def reserve(store, attempt_id, policy):
    """Reserve, as its own act, for an attempt the scheduler did not admit
    (or one admitted before this build). Replays an existing reservation."""
    found = reservation_of(store, attempt_id)
    if found is not None:
        return found
    size, command = policy.setting()
    held = {"attempt_id": attempt_id, "bytes": size, "command": command}

    def perform(connection):
        refusal = _short(policy.storage, size, command, live(connection, exclude=attempt_id))
        if refusal is not None:
            raise refusal
        return held

    return store.transact(_operation(KIND, attempt_id), KIND,
                          job_signature(KIND, held), perform)


def reservation_of(store, attempt_id):
    """This attempt's reservation (attempt id, bytes, command), or None."""
    row = store.operation_record(_operation(KIND, attempt_id))
    if row is None or row["state"] != "committed":
        return None
    return _held(row)


def release(store, attempt_id, reclaimed, removed=None, retained=None, why=None, scratch=None):
    """Record the release of one settled attempt's reservation, and what
    became of its bytes. Written AFTER the removal it describes; the first
    record stands.

    HONEST ACCOUNTING: `removed` is the bytes the manager actually removed
    and `retained` the bytes it measured still in the scratch afterwards
    (None: it could not measure). `reclaimed` may be True ONLY when the
    scratch was emptied and read back empty; it is what closes the
    reservation and ends its hold (`live`). Anything else leaves a remainder
    (`remainders`), which is never reported as reclaimed and keeps the hold;
    `why` says what kept it there and `scratch` is the directory, absolute,
    as the manager derives it."""
    if not (scratch is None or (type(scratch) is str and os.path.isabs(scratch))):
        raise _broken("a temp-space release names the attempt's scratch by its absolute path", NO_CALLER_FIX)
    if type(reclaimed) is not bool or not (why is None or type(why) is str) \
            or not all(one is None or (type(one) is int and one >= 0) for one in (removed, retained)):
        raise _broken("a temp-space release says whether every byte was reclaimed, the bytes removed and "
                      "retained, and why anything stayed", NO_CALLER_FIX)
    if reclaimed and retained != 0:
        raise _broken("a temp-space release reports its bytes reclaimed only when the manager measured the "
                      "scratch empty afterwards", NO_CALLER_FIX)
    held = {"attempt_id": attempt_id, "reclaimed": reclaimed, "removed": removed, "retained": retained}
    if why and not reclaimed:
        held["why"] = why[:MAX_WHY]
    if scratch is not None and not reclaimed:
        held["scratch"] = scratch
    found = store.operation_record(_operation(RELEASE_KIND, attempt_id))
    if found is not None:
        return json.loads(found["result"])
    return store.transact(_operation(RELEASE_KIND, attempt_id), RELEASE_KIND,
                          job_signature(RELEASE_KIND, held), lambda _c: held)


def released(store, attempt_id):
    """This attempt's release row ({attempt_id, reclaimed}), or None."""
    found = store.operation_record(_operation(RELEASE_KIND, attempt_id))
    return None if found is None or found["state"] != "committed" else json.loads(found["result"])


# rc.11 batch C (merge review r1; 06L scoped): THE OWNING ATTEMPTS WHOSE STOPPED
# RESERVATION IS RELEASED WITHOUT WAITING FOR TERMINAL CLEANUP. Their identity
# namespaces: `single_worker.JudgmentExecution` mints `judgment-<identity>`,
# `failure_analysis.analysis_attempt_id` mints `analysis-<key>`; every other
# attempt (`episodes`: `attempt-<identity>`) is not one of them.
RELEASED_AT_STOP = ("judgment-", "analysis-")


def released_at_stop(attempt_id):
    """Whether this reservation's OWNING attempt is a judgment or a failure
    analysis: only such an attempt, stopped and holding no allocation, goes
    from its durable final measurement to reclamation and release without
    waiting for terminal cleanup (06L). Every other attempt -- a direct
    integrator, a managed preparation child, an ordinary phase attempt --
    waits for its cleanup (05J round 7b, 05R). Decided by the attempt, never
    by which worker or port runs the sweep."""
    return type(attempt_id) is str and attempt_id.startswith(RELEASED_AT_STOP)


def unreleased(store):
    """Every reservation the manager has not reclaimed yet, as (attempt id,
    bytes, allocation state or None): the worker composition's sweep reclaims
    each one whose writer is confirmed stopped or never started."""
    connection, found = store._connection, []
    # ONE READ OF THE RELEASES, not one per reservation: this is asked on
    # every tick, and its cost must not grow by a query per finished attempt.
    over = {row["operation_id"] for row in read_rows(connection, "operations", columns=("operation_id",),
                                                     equal=(("kind", RELEASE_KIND),))}
    for row in read_rows(connection, "operations", columns=("operation_id", "result"),
                         equal=(("kind", KIND), ("state", "committed"))):
        if RELEASE_KIND + row["operation_id"][len(KIND):] in over:
            continue
        held = _held(row)
        attempt = held["attempt_id"]
        allocation = read_rows(connection, "stage_allocations", columns=("allocation_state",),
                               equal=(("assignment_id", attempt),)).fetchone()
        found.append((attempt, held["bytes"], None if allocation is None else allocation["allocation_state"]))
    return found


def _document(store, operation_id):
    """One committed journal row's result document, or None."""
    row = store.operation_record(operation_id)
    if row is None or row["state"] != "committed":
        return None
    try:
        held = json.loads(row["result"])
    except (TypeError, ValueError):
        held = None
    if type(held) is not dict:
        raise _broken(f"temp-space record {row['operation_id']} is not a document this build journals",
                      NO_STORE_FIX)
    return held


def _journal(store, kind, operation_id, held):
    """Journal one enforcement fact; the first record of an identity stands."""
    found = _document(store, operation_id)
    if found is not None:
        return found
    return store.transact(operation_id, kind, job_signature(kind, {"operation": operation_id}), lambda _c: held)


def _run(store, attempt_id):
    """The current strike run of one attempt: how many runs a successful
    measurement has closed."""
    run = 0
    while store.operation_record(f"{_operation(MEASURED_KIND, attempt_id)}:{run}") is not None:
        run += 1
    return run


def strikes(store, attempt_id):
    """How many CONSECUTIVE unmeasurable reads of this attempt are journalled
    (0 to `UNMEASURED_LIMIT`), read from the store alone."""
    run, count = _run(store, attempt_id), 0
    while count < UNMEASURED_LIMIT and store.operation_record(
            f"{_operation(UNMEASURED_KIND, attempt_id)}:{run}:{count + 1}") is not None:
        count += 1
    return count


def strike(store, attempt_id):
    """Journal one more unmeasurable read and answer the count it makes. The
    final strike is never exceeded and never cleared."""
    count = strikes(store, attempt_id)
    if count >= UNMEASURED_LIMIT:
        return count
    run = _run(store, attempt_id)
    _journal(store, UNMEASURED_KIND, f"{_operation(UNMEASURED_KIND, attempt_id)}:{run}:{count + 1}",
             {"attempt_id": attempt_id, "run": run, "strike": count + 1})
    return count + 1


def cleared(store, attempt_id):
    """A measurement succeeded: close the strike run (a row only when the
    run holds a strike, so a healthy attempt writes nothing). A run that
    reached the final strike stays. Answers the count that stands."""
    count = strikes(store, attempt_id)
    if count == 0 or count >= UNMEASURED_LIMIT:
        return count
    run = _run(store, attempt_id)
    _journal(store, MEASURED_KIND, f"{_operation(MEASURED_KIND, attempt_id)}:{run}",
             {"attempt_id": attempt_id, "run": run, "cleared": count})
    return 0


def stop_intended(store, attempt_id, runtime_id):
    """Journal, BEFORE the engine is asked, that the manager set out to stop
    this attempt's exact runtime."""
    return _journal(store, STOP_INTENDED_KIND, _operation(STOP_INTENDED_KIND, attempt_id),
                    {"attempt_id": attempt_id, "runtime_id": runtime_id})


def stop_answered(store, attempt_id, runtime_id, *, accepted, quiescent):
    """Journal what the ENGINE answered to a stop of this exact runtime: that
    it accepted the order (`accepted`), and that it observed the runtime
    quiescent afterwards (`quiescent`). Each fact is its own row, written
    once, the first time it is true; nothing un-writes it."""
    if accepted:
        _journal(store, STOP_ACCEPTED_KIND, _operation(STOP_ACCEPTED_KIND, attempt_id),
                 {"attempt_id": attempt_id, "runtime_id": runtime_id})
    if quiescent:
        _journal(store, STOP_CONFIRMED_KIND, _operation(STOP_CONFIRMED_KIND, attempt_id),
                 {"attempt_id": attempt_id, "runtime_id": runtime_id})
    return stop_of(store, attempt_id)


def stop_of(store, attempt_id):
    """The journalled stop of one attempt: {intended, accepted, confirmed},
    each the runtime id it was recorded for, or None."""
    found = {}
    for name, kind in (("intended", STOP_INTENDED_KIND), ("accepted", STOP_ACCEPTED_KIND),
                       ("confirmed", STOP_CONFIRMED_KIND)):
        held = _document(store, _operation(kind, attempt_id))
        found[name] = None if held is None else held.get("runtime_id")
    return found


def finalize(store, attempt_id, outcome, total, held, ceased):
    """Journal THE FINAL MEASUREMENT of one attempt: what the manager
    measured in its scratch (`total` bytes against the reserved `held`)
    after its writer positively ceased (`ceased` says what proved that).
    The first record stands."""
    if outcome not in FINAL_OUTCOMES or type(total) is not int or total < 0 \
            or type(held) is not int or type(ceased) is not str or not ceased:
        raise _broken("a final temp-space measurement says within or over, the bytes measured, the bytes "
                      "reserved and what proved the writer ceased", NO_CALLER_FIX)
    return _journal(store, FINAL_KIND, _operation(FINAL_KIND, attempt_id),
                    {"attempt_id": attempt_id, "outcome": outcome, "total": total, "bytes": held, "ceased": ceased})


def final_of(store, attempt_id):
    """This attempt's final measurement, or None."""
    return _document(store, _operation(FINAL_KIND, attempt_id))


def concluded(store, attempt_id):
    """Whether this attempt's temp space has its DURABLE LAST WORD: the final
    measurement, or the final unmeasurable strike. Until then nothing of it
    is published, removed or released. It says a verdict exists, NOT that it
    is a good one: `verdict_of` says which."""
    return final_of(store, attempt_id) is not None or strikes(store, attempt_id) >= UNMEASURED_LIMIT


def verdict_of(store, attempt_id):
    """THE DURABLE VERDICT on one attempt's temp space: `within` or `over`
    (its final measurement), `unmeasurable` (its final strike), or None
    while the store holds neither. Success is `within` and nothing else: no
    reader may take a missing failure row for it (round 8, rule W)."""
    if strikes(store, attempt_id) >= UNMEASURED_LIMIT:
        return "unmeasurable"
    final = final_of(store, attempt_id)
    return None if final is None else final.get("outcome")


def judgment(held, total=None):
    """What the manager's measurement of `total` bytes (None: it could not
    measure on `UNMEASURED_LIMIT` consecutive reads) is against the
    reservation `held`, as the operands of its failure: (source, detail,
    fix). One wording, whoever writes the row and whenever."""
    attempt_id = held["attempt_id"]
    if total is None:
        return ("manager-unmeasurable",
                f"the manager could not measure attempt {attempt_id}'s temporary space on {UNMEASURED_LIMIT} "
                f"consecutive measurements (an entry it cannot read, or a tree changed under every walk), "
                f"so its reserved {sizing.SETTING} of {held['bytes']} bytes cannot be held and it "
                f"fails closed", None)
    wanted = min(max(2 * held["bytes"], 2 * total), sizing.MAX_BYTES)
    return ("manager-measured",
            f"the manager measured {total} bytes in attempt {attempt_id}'s temporary space, "
            f"above its reserved {sizing.SETTING} of {held['bytes']} bytes",
            None if held["command"] is None else f"{held['command']} {wanted}")


def owed_failure(store, attempt_id):
    """THE FAILURE A DURABLE VERDICT OWES AND THE STORE DOES NOT HOLD YET
    (round 8, rule W), as a failure document, or None. A final measurement
    that says `over`, or a final strike, whose failure row was never
    written -- the write failed, and so did the marker -- is still a
    failure: it is derived here from the verdict and the reservation, both
    durable, so the attempt fails on every read and the row is written by
    the first one the store accepts."""
    if failure_of(store, attempt_id) is not None:
        return None
    held, verdict = reservation_of(store, attempt_id), verdict_of(store, attempt_id)
    if held is None or verdict not in ("over", "unmeasurable"):
        return None
    return failure(attempt_id, *judgment(held, final_of(store, attempt_id)["total"] if verdict == "over" else None))


def emptying_intended(store, attempt_id, scratch):
    """Journal, BEFORE ANYTHING IS REMOVED, that the manager set out to empty
    this settled attempt's scratch (`scratch`: its absolute path). The intent
    of the removal whose outcome is the release row; a release that leaves a
    remainder keeps the intent standing for every later pass."""
    if type(scratch) is not str or not os.path.isabs(scratch):
        raise _broken("a temp-space emptying names the attempt's scratch by its absolute path", NO_CALLER_FIX)
    return _journal(store, EMPTYING_INTENDED_KIND, _operation(EMPTYING_INTENDED_KIND, attempt_id),
                    {"attempt_id": attempt_id, "scratch": scratch})


def emptying_of(store, attempt_id):
    """This attempt's journalled emptying intent, or None."""
    return _document(store, _operation(EMPTYING_INTENDED_KIND, attempt_id))


def settlement_intended(store, attempt_id, reason):
    """Journal, BEFORE anything is ended, that the manager set out to settle
    this failed, stopped attempt (`reason` is what it tells the ending)."""
    return _journal(store, SETTLEMENT_INTENDED_KIND, _operation(SETTLEMENT_INTENDED_KIND, attempt_id),
                    {"attempt_id": attempt_id, "reason": reason})


def settlement_recorded(store, attempt_id, cleanup):
    """Journal that the failure settlement REACHED A TERMINAL CLEANUP STATE
    (`cleanup`, as the control store records it)."""
    return _journal(store, SETTLEMENT_KIND, _operation(SETTLEMENT_KIND, attempt_id),
                    {"attempt_id": attempt_id, "cleanup": cleanup})


def settlement_of(store, attempt_id):
    """This attempt's failure settlement: {intended, settled}, each its
    document or None."""
    return {"intended": _document(store, _operation(SETTLEMENT_INTENDED_KIND, attempt_id)),
            "settled": _document(store, _operation(SETTLEMENT_KIND, attempt_id))}


def unstarted_intended(store, attempt_id, reason):
    """05S: journal, BEFORE ANYTHING IS FENCED, that the manager set out to
    end this never-started attempt and release the reservation no allocation
    will end (`reason` is what it tells the fence). The first record stands."""
    if type(reason) is not str or not reason.strip():
        raise _broken("an unstarted temp-space recovery says why the attempt is ended", NO_CALLER_FIX)
    return _journal(store, UNSTARTED_INTENDED_KIND, _operation(UNSTARTED_INTENDED_KIND, attempt_id),
                    {"attempt_id": attempt_id, "reason": reason[:MAX_WHY]})


def _refusals(store, attempt_id):
    """This attempt's recorded unstarted-recovery refusals, in order."""
    found = []
    while True:
        held = _document(store, f"{_operation(UNSTARTED_REFUSED_KIND, attempt_id)}:{len(found) + 1}")
        if held is None:
            return found
        found.append(held)


def unstarted_refused(store, attempt_id, why, unattributed=None):
    """05S: journal that this attempt's unstarted recovery WAS REFUSED and
    why, in the refusing owner's words. One row per CHANGE of reason, so a
    recovery refused for the same reason on every tick costs one row and
    status always shows the current obstacle. Recorded with no intent when the
    attempt's own composition could not even be rebuilt: nothing was fenced.
    `why` None says that such an obstacle IS GONE, so it is no longer listed.
    Answers the standing row, None when there is none.

    Round 4 (T2): `unattributed` is EVERY RETAINED DISPATCH NOBODY COULD
    IDENTIFY ([{place, cause}]) while this attempt's own was not found: kept
    whole beside `why`, each with its own cause, and attributed to no
    attempt. `why` is bounded; this list is not shortened to fit it."""
    if why is not None and (type(why) is not str or not why.strip()):
        raise _broken("a refused unstarted temp-space recovery says why it was refused", NO_CALLER_FIX)
    if unattributed is not None and (why is None or type(unattributed) is not list or any(
            type(one) is not dict or set(one) != {"place", "cause"} or any(type(one[key]) is not str or not one[key] for key in one)
            for one in unattributed)):
        raise _broken("the unidentified dispatches beside a refused unstarted recovery are each a place and its cause", NO_CALLER_FIX)
    why, passes = why and str(why)[:MAX_WHY], _refusals(store, attempt_id)
    beside = [{"place": one["place"], "cause": one["cause"][:MAX_WHY]} for one in unattributed or ()]
    if passes and (passes[-1]["why"], passes[-1].get("unattributed") or []) == (why, beside) or not passes and why is None:
        return passes[-1] if passes else None
    count = len(passes) + 1
    return _journal(store, UNSTARTED_REFUSED_KIND, f"{_operation(UNSTARTED_REFUSED_KIND, attempt_id)}:{count}",
                    {"attempt_id": attempt_id, "pass": count, "why": why, **({"unattributed": beside} if beside else {})})


def unstarted_carried(store, attempt_id):
    """05S: journal that this never-started attempt's ending WAS CARRIED: its
    fence and its gate discharge answered at the Authority and its
    settlement is committed in the control store (or it had ended before any
    start and owed neither). The outcome of `unstarted_intended`; the first
    record stands. The reservation's own outcome is the release row."""
    return _journal(store, UNSTARTED_CARRIED_KIND, _operation(UNSTARTED_CARRIED_KIND, attempt_id),
                    {"attempt_id": attempt_id})


def unstarted_of(store, attempt_id):
    """This attempt's unstarted recovery: {intended, refused, carried}, the
    intent document, the newest refusal and the outcome, each None when
    there is none."""
    passes = _refusals(store, attempt_id)
    return {"intended": _document(store, _operation(UNSTARTED_INTENDED_KIND, attempt_id)),
            "refused": passes[-1] if passes else None,
            "carried": _document(store, _operation(UNSTARTED_CARRIED_KIND, attempt_id))}


def _kind_rows(connection, kind):
    return [json.loads(row["result"]) for row in read_rows(
        connection, "operations", columns=("operation_id", "result"),
        equal=(("kind", kind), ("state", "committed")))]


def _recoveries(connection):
    """05S: the rows of its four journal kinds, by kind, IN ONE READ: every
    status takes them, and a fixed cost is still a cost."""
    found = {UNSTARTED_REFUSED_KIND: [], UNSTARTED_CARRIED_KIND: [], UNSTARTED_INTENDED_KIND: [], VERIFIER_REFUSED_KIND: []}
    for row in read_rows(connection, "operations", columns=("kind", "result"),
                         equal=(("state", "committed"),), within=(("kind", tuple(found)),)):
        found[row["kind"]].append(json.loads(row["result"]))
    return found


def _verifier_operation(attempt_id, message):
    return _operation(VERIFIER_REFUSED_KIND, attempt_id) + ":" + hashlib.sha256(message.encode("utf-8")).hexdigest()


def verifier_refused(store, attempt_id, message, exits):
    """05S (review r5 finding 7): journal the exits of one refusal of a missing
    or invalid verifier directory: each {label, command (one complete line, or
    None), text}. The first record of a refusal stands.

    Round 4 (T1), WHAT IS JOURNALLED IS THE COMMANDS, NEVER WHETHER THEY
    APPLY: the cancel and re-run pair as it would be printed. Whether `job
    replace-run` would accept the Run is asked again by every reader
    (`projection.temp_space_exits_now`), so no answer of one moment -- least
    of all a read that failed -- outlives it. Round 6: only a PHASE attempt
    has exits to journal; an attempt that is no phase of a Run is given up
    and composes none.

    BOUND TO THE ONE REFUSAL THEY BELONG TO (05S review r1): the identity is
    the attempt AND `message`, the refusal about to be recorded as the
    attempt's failure. They are journalled before that record, so a manager
    that dies in between leaves exits no failure names; a later, unrelated
    ending of the same attempt has another message and never finds them."""
    if type(message) is not str or not message:
        raise _broken("the exits of a refused verifier directory name the refusal they belong to", NO_CALLER_FIX)
    if type(exits) is not list or not exits or any(
            type(one) is not dict or set(one) != {"label", "command", "text"} or type(one["label"]) is not str
            or type(one["text"]) is not str or not (one["command"] is None or (
                type(one["command"]) is str and one["command"] and one["command"].isprintable())) for one in exits):
        raise _broken("a refused verifier directory carries its exits, each a label, one complete command or none, and its text",
                      NO_CALLER_FIX)
    operation_id = _verifier_operation(attempt_id, message)
    return _journal(store, VERIFIER_REFUSED_KIND, operation_id, {"attempt_id": attempt_id, "refusal": operation_id, "exits": exits})


def verifier_exits_of(store, attempt_id, message):
    """The exits of this attempt's refused verifier directory, or None.
    `message` is the failure RECORDED for the attempt: exits journalled for
    any other refusal are not its."""
    held = verifier_refusal(store, _verifier_operation(attempt_id, message))
    return None if held is None else [dict(one) for one in held["exits"]]


def verifier_refusal_of(store, attempt_id, message):
    """The whole journalled record of this attempt's refusal `message`
    ({attempt_id, refusal, exits}), or None."""
    return verifier_refusal(store, _verifier_operation(attempt_id, message))


def verifier_refusal(store, refusal):
    """One journalled verifier-directory refusal by its identity (its
    `refusal` member), or None."""
    if isinstance(store._connection, Records):
        held = next((row for row in store._connection.tables.get(SNAPSHOT_VERIFIER, ()) if row["refusal"] == refusal), None)
    else:
        held = _document(store, refusal)
    return None if held is None else dict(held, exits=[dict(one) for one in held["exits"]])


def _cleanup_refusals(connection):
    """06L round 3: every stopped-cleanup refusal row, by attempt, in order."""
    found = {}
    for held in sorted(_kind_rows(connection, CLEANUP_REFUSED_KIND), key=lambda one: one["pass"]):
        found.setdefault(held["attempt_id"], []).append(held)
    return found


def cleanup_refused(store, attempt_id, why):
    """06L round 3: journal that the settlement of this STOPPED judgment's or
    analysis's runtime was refused and why (`why` None: it has settled since).
    One row per change of reason, so the same refusal on every tick costs one
    row; the latest row is the current report, and an attempt whose latest
    row has a reason is retried on every pass (`cleanup_owed`), whatever
    became of its reservation. Answers the standing row, None when none."""
    if why is not None and (type(why) is not str or not why.strip()):
        raise _broken("a refused stopped-runtime cleanup says why it was refused", NO_CALLER_FIX)
    why = why and why[:MAX_WHY]
    passes = _cleanup_refusals(store._connection).get(attempt_id, [])
    if passes and passes[-1]["why"] == why or not passes and why is None:
        return passes[-1] if passes else None
    count = len(passes) + 1
    return _journal(store, CLEANUP_REFUSED_KIND, f"{_operation(CLEANUP_REFUSED_KIND, attempt_id)}:{count}",
                    {"attempt_id": attempt_id, "pass": count, "why": why})


def cleanup_owed(store):
    """06L round 3: {attempt_id: why} for every stopped runtime whose cleanup
    the latest pass could not settle: what the next pass retries."""
    return {attempt_id: passes[-1]["why"] for attempt_id, passes in _cleanup_refusals(store._connection).items()
            if passes[-1]["why"] is not None}


def unstarted_owed(store):
    """05S: the attempts whose unstarted recovery is INTENDED AND NOT
    CARRIED, sorted: what every recovery pass takes up again, whether or not
    the reservation is still held. Two reads, whatever their number."""
    connection = store._connection
    carried = {held["attempt_id"] for held in _kind_rows(connection, UNSTARTED_CARRIED_KIND)}
    return sorted(held["attempt_id"] for held in _kind_rows(connection, UNSTARTED_INTENDED_KIND)
                  if held["attempt_id"] not in carried)


def unstarted(store):
    """05S: EVERY NEVER-STARTED ATTEMPT WHOSE RECOVERY WAS REFUSED AND IS NOT
    CARRIED YET, each as {attempt_id, bytes (reserved), released (whether the
    reservation's CLOSURE is on record: a release that left a remainder is
    still counted by every admission, so it is not one), reason (why the manager set out to
    end it; None when it could not rebuild the attempt's composition, so set
    out to end nothing), why (the CURRENT refusal)}: the reservations a stage may be
    waiting on that no ending will release until the recovery succeeds, and
    the attempts whose ending some owner still refuses. This is what status
    lists. One that was carried since is not listed, whatever was refused
    before. Over a status snapshot, the rows `snapshot` read."""
    connection = store._connection
    if isinstance(connection, Records):
        return [dict(row) for row in connection.tables.get(SNAPSHOT_UNSTARTED, ())]
    return _unstarted(connection, _recoveries(connection))


def _unstarted(connection, recoveries):
    """`unstarted` over the real store's `_recoveries`, with a few more reads
    only when some recovery was refused, whatever the number of attempts."""
    refused = {}
    for held in sorted(recoveries[UNSTARTED_REFUSED_KIND], key=lambda one: one["pass"]):
        refused[held["attempt_id"]] = held
    if not refused:
        return []
    carried = {held["attempt_id"] for held in recoveries[UNSTARTED_CARRIED_KIND]}
    over = _closures(connection)
    reserved = {held["attempt_id"]: held["bytes"] for held in _kind_rows(connection, KIND)}
    intended = {held["attempt_id"]: held["reason"] for held in recoveries[UNSTARTED_INTENDED_KIND]}
    return [{"attempt_id": attempt_id, "bytes": reserved[attempt_id], "released": attempt_id in over,
             "reason": intended.get(attempt_id), "why": held["why"],
             **({"unattributed": held["unattributed"]} if held.get("unattributed") else {})}
            for attempt_id, held in sorted(refused.items())
            if held["why"] is not None and attempt_id in reserved and attempt_id not in carried
            and (attempt_id in intended or attempt_id not in over)]


def remainder_ended(store, attempt_id, observed):
    """Journal that the bytes a release left behind were OBSERVED GONE
    (`observed` says how), which closes the remainder."""
    return _journal(store, REMAINDER_ENDED_KIND, _operation(REMAINDER_ENDED_KIND, attempt_id),
                    {"attempt_id": attempt_id, "observed": observed})


def _remains(held):
    """Whether one release document leaves a remainder: anything but a
    release that measured the scratch empty."""
    return held.get("reclaimed") is not True


def _passes(store, attempt_id):
    """This attempt's later emptying passes, in order."""
    found = []
    while True:
        held = _document(store, f"{_operation(EMPTIED_KIND, attempt_id)}:{len(found) + 1}")
        if held is None:
            return found
        found.append(held)


def emptied(store, attempt_id, removed, retained, why=None, scratch=None):
    """Journal ONE LATER EMPTYING PASS over a settled attempt's remainder:
    the bytes that pass actually removed, what the manager measured still
    there afterwards (None: it could not measure), why anything stayed NOW,
    and the scratch's absolute path. Written only for a pass that changed
    something -- the bytes, or the reason -- so a remainder nothing can
    remove costs no row per tick and status always shows the current
    obstacle. It never closes the remainder: `remainder_ended` does, once
    the scratch is read back empty and this pass is committed."""
    if not (scratch is None or (type(scratch) is str and os.path.isabs(scratch))):
        raise _broken("a temp-space emptying pass names the attempt's scratch by its absolute path", NO_CALLER_FIX)
    if not (why is None or type(why) is str) \
            or not all(one is None or (type(one) is int and one >= 0) for one in (removed, retained)):
        raise _broken("a temp-space emptying pass says the bytes it removed, the bytes retained and why "
                      "anything stayed", NO_CALLER_FIX)
    count = len(_passes(store, attempt_id)) + 1
    return _journal(store, EMPTIED_KIND, f"{_operation(EMPTIED_KIND, attempt_id)}:{count}",
                    {"attempt_id": attempt_id, "pass": count, "removed": removed, "retained": retained,
                     "why": None if why is None else why[:MAX_WHY], "scratch": scratch})


def _standing(release_row, passes):
    """What a released attempt still keeps, after its release and every
    later emptying pass: (retained now, why, bytes removed in all)."""
    last = passes[-1] if passes else release_row
    removed = [one.get("removed") for one in (release_row, *passes)]
    return (last.get("retained"), last.get("why"),
            None if any(one is None for one in removed) else sum(removed))


def _place(release_row, passes):
    """The scratch a remainder is in, as the newest row that names it says."""
    return next((one["scratch"] for one in (*reversed(passes), release_row) if one.get("scratch")), None)


def remainders(store):
    """Every OPEN REMAINDER as (attempt id, bytes it still keeps, or None
    when that could not be measured): released attempts whose scratch was
    not measured empty at release and has not been measured empty since.
    The bytes are what the LAST emptying pass left. They are still on the
    disk -- the free-space reading every admission uses counts them -- and
    they are never reported as reclaimed."""
    return [(one["attempt_id"], one["retained"]) for one in remaining(store)]


def remaining(store):
    """EVERY OPEN REMAINDER OF THE WHOLE JOB STORE, whichever attempt left
    it -- a stage's current attempt, an earlier one, or one that never had a
    scheduler allocation (a judgment, an analysis) -- each as {attempt_id,
    retained (bytes, None when unmeasured), why (the CURRENT reason),
    scratch (the directory's absolute manager-derived path, None for a row
    written before it was recorded)}. This is what status lists, so that
    what Baton could not remove can be found and removed by hand."""
    connection = store._connection
    if isinstance(connection, Records):
        return [{"attempt_id": row["attempt_id"], "retained": row["retained"], "why": row.get("why"),
                 "scratch": row.get("scratch")}
                for row in connection.tables.get(SNAPSHOT_ENFORCED, ()) if row.get("remainder")]
    found = []
    for row in read_rows(connection, "operations", columns=("operation_id", "result"),
                         equal=(("kind", RELEASE_KIND), ("state", "committed"))):
        held = json.loads(row["result"])
        if not _remains(held):
            continue
        if store.operation_record(_operation(REMAINDER_ENDED_KIND, held["attempt_id"])) is not None:
            continue
        passes = _passes(store, held["attempt_id"])
        retained, why, _removed = _standing(held, passes)
        found.append({"attempt_id": held["attempt_id"], "retained": retained, "why": why,
                      "scratch": _place(held, passes)})
    return found


def enforcement_of(store, attempt_id):
    """What the journal says of one attempt's enforcement, for status: None
    when there is nothing to say, else {attempt_id, unmeasured (strikes
    standing), stop ({intended, accepted, confirmed}), final (the final
    measurement or None), release (the release document or None), remainder
    (True while released bytes remain), retained (what it keeps now), why
    (what keeps it NOW), scratch (the remainder's absolute directory) and
    removed (bytes removed in all, None when a pass could not measure)}."""
    sizing._attempt(attempt_id)
    connection = store._connection
    if isinstance(connection, Records):
        return next((dict(row) for row in connection.tables.get(SNAPSHOT_ENFORCED, ())
                     if row["attempt_id"] == attempt_id), None)
    # ONE READ for the usual case (status asks this for every stage): the
    # fixed identities and the first strike run together.
    first = [f"{_operation(UNMEASURED_KIND, attempt_id)}:0:{n}" for n in range(1, UNMEASURED_LIMIT + 1)]
    fixed = {name: _operation(kind, attempt_id) for name, kind in (
        ("intended", STOP_INTENDED_KIND), ("accepted", STOP_ACCEPTED_KIND), ("confirmed", STOP_CONFIRMED_KIND),
        ("final", FINAL_KIND), ("release", RELEASE_KIND), ("ended", REMAINDER_ENDED_KIND))}
    closed = f"{_operation(MEASURED_KIND, attempt_id)}:0"
    held = {row["operation_id"]: json.loads(row["result"]) for row in read_rows(
        connection, "operations", columns=("operation_id", "result"),
        equal=(("state", "committed"),), within=(("operation_id", [*fixed.values(), closed, *first]),))}
    if closed in held:
        count = strikes(store, attempt_id)
    else:
        count = 0
        while count < UNMEASURED_LIMIT and first[count] in held:
            count += 1
    stop = {name: (held[fixed[name]].get("runtime_id") if fixed[name] in held else None)
            for name in ("intended", "accepted", "confirmed")}
    final, release_row = held.get(fixed["final"]), held.get(fixed["release"])
    remainder = release_row is not None and _remains(release_row) and fixed["ended"] not in held
    if not count and final is None and release_row is None and not any(stop.values()):
        return None
    # Later emptying passes exist only for a release that left a remainder,
    # so the usual case stays the one read above.
    passes = _passes(store, attempt_id) if release_row is not None and _remains(release_row) else []
    retained, why, removed = (None, None, None) if release_row is None else _standing(release_row, passes)
    return {"attempt_id": attempt_id, "unmeasured": count, "stop": stop, "final": final, "release": release_row,
            "remainder": remainder, "retained": 0 if release_row is not None and not remainder else retained,
            "why": why if remainder else None, "removed": removed,
            "scratch": _place(release_row, passes) if remainder else None}


def _failure(row):
    try:
        held = json.loads(row["result"])
    except (TypeError, ValueError):
        held = None
    if type(held) is not dict or set(held) != {"attempt_id", "classification", "source", "detail", "fix"} \
            or held["classification"] != CLASSIFICATION or held["source"] not in FAILURE_SOURCES \
            or type(held["detail"]) is not str or not (held["fix"] is None or type(held["fix"]) is str):
        raise _broken(f"temp-space failure {row['operation_id']} is not the attempt, classification, source, "
                      f"detail and fix this build journals", NO_STORE_FIX)
    return held


def failure(attempt_id, source, detail, fix):
    """The failure document: what the manager measured (`detail`, which
    carries no command) and the remedy as ONE complete command generated
    from the manager's policy (`fix`), or None when none exists."""
    if source not in FAILURE_SOURCES or type(detail) is not str or not detail \
            or not (fix is None or (type(fix) is str and fix and sizing._command(fix.rsplit(" ", 1)[0]))):
        raise _broken("a temp-space failure names its source, says what was measured and carries the "
                      "manager's own fix command or none", NO_CALLER_FIX)
    return {"attempt_id": attempt_id, "classification": CLASSIFICATION, "source": source,
            "detail": detail[:MAX_FAILURE_DETAIL], "fix": fix}


def fail(store, attempt_id, source, detail, fix):
    """Record THE terminal capacity failure of one attempt, under the
    manager's authority. The first record stands: a later judgment of the
    same attempt answers it unchanged."""
    found = failure_of(store, attempt_id)
    if found is not None:
        return found
    held = failure(attempt_id, source, detail, fix)
    return store.transact(_operation(FAILED_KIND, attempt_id), FAILED_KIND,
                          job_signature(FAILED_KIND, {"attempt_id": attempt_id}), lambda _c: held)


def failure_of(store, attempt_id):
    """This attempt's terminal capacity failure, or None."""
    sizing._attempt(attempt_id)
    connection = store._connection
    if isinstance(connection, Records):
        return next((dict(row) for row in connection.tables.get(SNAPSHOT_FAILED, ())
                     if row["attempt_id"] == attempt_id), None)
    row = store.operation_record(_operation(FAILED_KIND, attempt_id))
    if row is None or row["state"] != "committed":
        return None
    return _failure(row)


# 05R round 3 (G3): what an exit says when no command can be printed for it.
NO_INTEGRATION_EXIT = ("No supported command exists for it here: this Job store is not inside an installed instance, "
                       "and the ending (`attempt end-integration`) acts only on the installed instance it names")
AUTOMATIC_SETTLEMENT = ("no command is needed, and none ends it: the failed attempt is this integration's own "
                        "preparation, which the manager settles itself; its next sweep finishes that settlement "
                        "and releases the Run's worker")


def exit_of(label, text, argv=None):
    """05R round 4 (G3a), round 6: ONE EXIT, in the one shape every exit of
    this instance has -- `{"label", "command", "text"}`, built by the one
    constructor (`integration_retirement._exit`, through `sizing._exit`).
    `command` is the complete ARGV (the words a reader runs, exactly), or
    None for a remedy that is not a command; `text` is prose."""
    return sizing._exit(label, text, argv)


def line_of(exit):
    """Round 6: an exit's command as the ONE SHELL LINE every reader prints
    for it (`shlex.join` of its argv), or None when it names no command."""
    return None if exit["command"] is None else shlex.join(exit["command"])


def with_exits(refusal, exits):
    """The same refusal, carrying its exits as its own member (`exits`)."""
    return sizing._with_exits(refusal, exits)


def integration_exits(store, attempt_id):
    """05R: THE OWNER'S EXIT FROM AN INTEGRATION ATTEMPT THE MANAGER STOPPED
    OVER ITS TEMP SPACE, STRUCTURED: `[{"label", "command", "text"}]`.

    ONE EXISTING OWNER COMMAND ENDS BOTH KINDS (`attempt end-integration`):
    a direct integration is ended through its grant and a held target keeps
    its block and its evidence; a managed apply is settled as failed once its
    cessation and the absence of any publication are proved, and its lease
    and its capacity are released. It derives a stable request id from the
    attempt, so running it twice is one act.

    THE COMMAND IS COMPLETE (round 3, G3): it names the attempt AND the
    instance this Job store belongs to (`--instance <its instance.json>`,
    `worker_lock.selector_of`). The command's own default is the instance
    of whichever installation runs it, so an exit that left the instance out
    would, copied from another instance's status, address the wrong
    installation. A STORE OUTSIDE ANY INSTALLED INSTANCE HAS NO SUCH
    COMMAND, and the exit says exactly that: `command` is None and `text`
    states that no supported command exists.

    `command` is the argv, the command as its own words, so no reader
    extracts it from a sentence; a reader prints it quoted for a shell,
    verbatim on its own line (`line_of`); `text` is prose only. The first word is the installed
    command (`baton-v12-stack`, or the running bundle's executable)."""
    from . import worker_lock
    if type(attempt_id) is not str or not attempt_id:
        raise ContractRefusal("refused", "payload", "an integration exit names one attempt")
    text = ("end this stopped integration attempt: a direct integration keeps a held target's block and "
            "evidence, a managed apply releases its lease and its capacity once no publication is proved")
    selector = worker_lock.selector_of(store)
    if selector is None:
        return [exit_of("end", text + ". " + NO_INTEGRATION_EXIT)]
    return [exit_of("end", text, [worker_lock.executable(), "attempt", "end-integration", "--attempt", attempt_id, "--instance", selector])]


def integration_exit_said(exits):
    """The same exit as ONE SENTENCE of a refusal: the complete command, or
    plainly that none exists. One wording, whoever raises the refusal."""
    command = line_of(exits[0])
    return ("To end it, as the installed owner run exactly: " + command) if command else NO_INTEGRATION_EXIT


def automatic_settlement_exits():
    """05R round 3 (G3): what status shows INSTEAD of an owner's exit while
    the manager's own settlement of a failed PREPARATION is unfinished: the
    explicit statement that no command is needed, as the same structure."""
    return automatic_exits(AUTOMATIC_SETTLEMENT)


def automatic_exits(text):
    """05R round 4 (G3a): the remedy NO COMMAND IS NEEDED, as an exit: the
    manager does it itself, and `text` says when."""
    return [exit_of("automatic", text)]


def no_command_exits(text):
    """05R round 4 (G3a): the remedy NO SUPPORTED COMMAND EXISTS, as an exit."""
    return [exit_of("none", text)]


def refused(category, code, message, exits):
    """05R round 4 (G3a): ONE REFUSAL WITH ITS REMEDY, as a sentence of its
    message AND as its `exits` member (`with_exits`), so a
    refusal raised here states no remedy it does not also carry."""
    return ContractRefusal(category, code, message, exits=exits)


# 05R round 4: why a Job is run again after a preparation's temp-space failure.
PREPARATION_FAILED = "integration preparation ended on a temp-space failure"
NO_RERUN_INSTANCE = ("No supported command can be printed for a new Run here: this Job store is not inside an installed "
                     "instance, so none can name it")
NO_RERUN_JOB = "No supported command can be printed for a new Run: this attempt names no Run of a Job in this store"


def rerun_exits(store, run_id, attempt_id, why=PREPARATION_FAILED):
    """05R round 4 (G3a, G3b): HOW THE OWNER RUNS A JOB AGAIN after one of
    its integration attempts ended for good, STRUCTURED like every exit:
    `job replace-run <job> --instance <its instance.json> --expect-run <the
    ended Run> --request-id <derived from the attempt> --reason <why>`, or,
    with `command` None, plainly why none can be printed.

    A PURE FUNCTION OF THE RECORDS: the Job is read from the store, the
    instance is the store's own, and the request id is derived from the
    attempt alone. So every pass that asks -- the settlement that ended the
    preparation and any replay of it after an interruption -- emits the SAME
    exit, and a paste of either is one act."""
    import uuid
    from . import account_pause, worker_lock
    text = "run the Job again as a new Run: " + why
    selector, job = worker_lock.selector_of(store), account_pause.job_of_run(store, run_id)
    if selector is None:
        return [exit_of("re-run", text + ". " + NO_RERUN_INSTANCE)]
    if job is None:
        return [exit_of("re-run", text + ". " + NO_RERUN_JOB)]
    request = uuid.UUID(bytes=uuid.uuid5(uuid.NAMESPACE_URL, "baton:05R:replace-run:" + attempt_id).bytes, version=4)
    return [exit_of("re-run", text, [worker_lock.executable(), "job", "replace-run", job, "--instance", selector,
                                            "--expect-run", run_id, "--request-id", str(request), "--reason", why])]


def rerun_exit_said(exits):
    """The same exit as one sentence of a refusal."""
    command = line_of(exits[0])
    if command:
        return "To run the Job again, as the installed owner run exactly: " + command
    return NO_RERUN_INSTANCE if NO_RERUN_INSTANCE in exits[0]["text"] else NO_RERUN_JOB


def failures(connection):
    """Every recorded terminal capacity failure."""
    return [_failure(row) for row in read_rows(connection, "operations", columns=("operation_id", "result"),
                                               equal=(("kind", FAILED_KIND), ("state", "committed")))]


def snapshot(connection):
    """The instance-wide tables a detached status snapshot carries: the
    ACTUAL live reservations, the recorded failures, the enforcement journal
    and (05S) the refused unstarted recoveries and verifier directories, read
    from the real store inside the snapshot's read transaction."""
    recoveries = _recoveries(connection)
    return {SNAPSHOT_LIVE: [{"attempt_id": attempt, "bytes": held} for attempt, held in live(connection)],
            SNAPSHOT_ENDED: [{"attempt_id": attempt} for attempt in ended(connection)],
            SNAPSHOT_FAILED: failures(connection),
            SNAPSHOT_ENFORCED: _enforced(connection),
            SNAPSHOT_UNSTARTED: _unstarted(connection, recoveries),
            SNAPSHOT_VERIFIER: recoveries[VERIFIER_REFUSED_KIND]}


def _enforced(connection):
    """The enforcement journal of every attempt that has one, for a detached
    status snapshot (`enforcement_of` reads it back). ONE READ PER KIND, never
    one per attempt: a snapshot's cost does not grow with the reservations."""
    def rows(kind):
        return [json.loads(row["result"]) for row in read_rows(
            connection, "operations", columns=("operation_id", "result"),
            equal=(("kind", kind), ("state", "committed")))]

    def by_attempt(kind):
        return {held["attempt_id"]: held for held in rows(kind)}

    runs, struck = {}, {}
    for held in rows(MEASURED_KIND):
        runs[held["attempt_id"]] = max(runs.get(held["attempt_id"], 0), held["run"] + 1)
    for held in rows(UNMEASURED_KIND):
        if held["run"] == runs.get(held["attempt_id"], 0):
            struck[held["attempt_id"]] = max(struck.get(held["attempt_id"], 0), held["strike"])
    stops = {name: by_attempt(kind) for name, kind in (("intended", STOP_INTENDED_KIND),
                                                       ("accepted", STOP_ACCEPTED_KIND),
                                                       ("confirmed", STOP_CONFIRMED_KIND))}
    finals, releases, ended_ = by_attempt(FINAL_KIND), by_attempt(RELEASE_KIND), by_attempt(REMAINDER_ENDED_KIND)
    later = {}
    for held in sorted(rows(EMPTIED_KIND), key=lambda one: one["pass"]):
        later.setdefault(held["attempt_id"], []).append(held)
    found = []
    for attempt_id in sorted(set(struck) | set(finals) | set(releases) | set().union(*stops.values())):
        stop = {name: (held[attempt_id]["runtime_id"] if attempt_id in held else None) for name, held in stops.items()}
        release_row = releases.get(attempt_id)
        remainder = release_row is not None and _remains(release_row) and attempt_id not in ended_
        retained, why, removed = (None, None, None) if release_row is None \
            else _standing(release_row, later.get(attempt_id, []))
        found.append({"attempt_id": attempt_id, "unmeasured": struck.get(attempt_id, 0), "stop": stop,
                      "final": finals.get(attempt_id), "release": release_row, "remainder": remainder,
                      "retained": 0 if release_row is not None and not remainder else retained,
                      "why": why if remainder else None, "removed": removed,
                      "scratch": _place(release_row, later.get(attempt_id, [])) if remainder else None})
    return found


def installed_setting(store):
    """The pool temp-space bytes and the complete command that changes them,
    RESOLVED NOW from the installed instance this Job store belongs to
    (`worker_lock.selector_of`: the same rule every printed command uses).

    A store that is not inside an installed instance (a focused fixture, a
    hand-written bootstrap) gets the default size and NO command, and every
    refusal then says plainly that no supported command changes it."""
    from . import worker_lock
    selector = worker_lock.selector_of(store)
    if selector is None:
        return sizing.DEFAULT_BYTES, None
    destination = os.path.dirname(selector)
    # The instance's own installed command (`tools.instance.layout`), so the
    # printed line runs as pasted whatever PATH the reader has.
    command = shlex.join([os.path.join(destination, "distro", worker_lock.COMMAND),
                          "pool", "set-temp-space", "--instance", selector, "--bytes"])
    return sizing.configured(destination, command), command
