"""W383215 / DESIGN LIM-5: explicit Job cancellation and the admission fence.

WHAT THIS OWNS. One durable, replayable CANCELLATION REQUEST per Job, journalled
in this store before any external effect, and the FENCE every admission owner
of this store reads inside its own write transaction: a fenced Job reserves no
worker, claims no offer, launches no runtime, opens no replacement episode, no
correction round and no fresh attempt. The request names the Job, the reason
and the moment it was committed; that moment is the shutdown-attempt trigger
LIM-5 measures from, and nothing moves it afterwards.

WHAT IT DOES NOT OWN, deliberately. Cessation. A request is an intent and a
fence; it is not an ending, not a verdict, not a cleanup and not cessation
evidence. The serving sweep carries the request out through the EXISTING
owners -- `request_cancellation` for an attached runtime, the pre-attach
assignment fence for a claimed attempt that never started -- and those owners'
own axes and endings are the only account of whether anything ceased. A
`job.cancel.target` record proves that an ORDER was placed for one exact
target; reconciliation keeps looking at the target every tick afterwards.

TWO STORES, NO CROSS-STORE TRANSACTION. Everything here that runs inside a
transaction reads this database only. The control store's attempt axes are
read by the callers AFTER this store's boundary is released, and are handed in
as plain documents.
"""

from ..records import read_rows

import json
from datetime import datetime, timezone

from ..contracts import digest
from ..contracts.errors import name_value, refuse as _refuse
from ..worker_manager import boundaries
from . import documents, episodes, stage_roles, submission
from .store import job_signature

__all__ = ["REQUEST_KIND", "TARGET_KIND", "EFFECTS", "TARGET_STATES",
           "SETTLED_STATES", "SHUTDOWN_STATES", "SHUTDOWN_BOUND_SECONDS",
           "TRIGGERS", "REASON_KIND",
           "request_operation_id", "target_operation_id", "request",
           "reason_operation_id", "order_reason", "over",
           "fence_of", "fenced", "fences_of", "refuse_fenced", "requests_of",
           "targets_of", "record_target", "effect_for", "target_state",
           "reported", "report", "observed_from", "leftovers",
           "record_cleaned", "cleaned_of", "record_tried", "tried_of"]

REQUEST_KIND = "job.cancel"
TARGET_KIND = "job.cancel.target"
# W383217 (review 2026-11-19T00-20-37Z P2): THE ONE REASON THE STOP OWNERS
# ARE GIVEN for a Job, journalled when the first order is placed. The
# owners' stop operation is one per attempt and signed over its reason, so
# a Job whose fence is rediscovered as an earlier deadline after an
# operator's request was already carried out must keep ordering with the
# wording it first used, or a retry collides on the owner's own journal.
REASON_KIND = "job.cancel.reason"

# W383217: WHAT CAN CLOSE A JOB. The operator's explicit request, or the
# first stage/Job deadline reached under the Job's admitted control
# (`job_control.expire`). Both are journalled fences this module reads; the
# EARLIEST TRIGGER INSTANT is the Job's fence, decided from the records --
# the request's committed instant, the expiry's deadline instant -- never
# from which one a sweep happened to observe first. A tie goes to the
# explicit request.
TRIGGERS = ("operator", "stage-deadline", "job-deadline")

# THE TWO EFFECTS THE SWEEP CAN ORDER, each through one existing owner.
ORDER_CESSATION = "order-cessation"
FENCE_UNSTARTED = "fence-unstarted"
EFFECTS = (ORDER_CESSATION, FENCE_UNSTARTED)

# What one target of a request is reported as. `ceased`,
# `retired-before-admission`, `fenced-unstarted` and `ended-before-request`
# are SETTLED for the shutdown attempt: nothing of that target can still be
# executing. Everything else is still being reconciled.
# `ended-before-request` is any ending this request did not order: the
# attempt ended on its own account, before or beside the request, and its
# outcome, verdict and output stand exactly as the owners recorded them.
# `order-failed` is the owner's own record that its stop did not cross for
# the attached runtime; the pass asks again on the next tick. `ending-in-
# progress` is a worker that answered, whose ending the ending owners drive.
TARGET_STATES = ("retired-before-admission", "awaiting-offer-lapse",
                 "pending", "fenced-unstarted", "ordered", "order-failed",
                 "ending-in-progress", "ceased", "ended-before-request",
                 "held-unknown")
SETTLED_STATES = frozenset(("retired-before-admission", "fenced-unstarted",
                            "ceased", "ended-before-request"))

# LIM-5: a bounded shutdown attempt after the trigger, reported separately.
SHUTDOWN_BOUND_SECONDS = 120
SHUTDOWN_STATES = ("complete", "within-bound", "unresolved", "unknown-time")

# The cancellation owner's outcomes that mean its stop did NOT cross.
_FAILED_OUTCOMES = frozenset(("stop-failed", "engine-unavailable",
                              "fenced-not-ordered"))
_CEASED_CLEANUP = frozenset(("complete", "retained"))


def request_operation_id(job_id):
    """ONE request per Job, so a repeat replays and a changed one collides."""
    return f"{REQUEST_KIND}:{job_id}"


def reason_operation_id(job_id):
    return REASON_KIND + ":" + job_id


def target_operation_id(authority_uuid, job_id, stage_id, episode, attempt_id,
                        effect):
    """One order per exact target and effect.

    Bound to the Authority namespace, the Job, the stage, the EPISODE and the
    attempt, so a replacement episode of the same stage -- which this fence
    forbids, but which a store from before the fence may hold -- can never
    replay an order placed for its predecessor.
    """
    return TARGET_KIND + ":" + digest({
        "authority_uuid": authority_uuid, "job_id": job_id,
        "stage_id": stage_id, "episode": episode, "attempt_id": attempt_id,
        "effect": effect})[len("sha256:"):]


def request(store, *, job_id, reason):
    """Record the explicit cancellation of one Job, effectively once.

    REPLAY IS BY IDENTITY AND SIGNATURE. The same Job and reason answer the
    committed record; the same Job with another reason is an operation
    collision, because one Job has one cancellation and a second account of it
    would be the second ledger this Work refuses to invent.

    WHAT IS OBSERVED IS EVIDENCE, NOT THE TARGET SET. The stages and live
    episodes seen inside this commit are recorded so a reader can see what the
    request found; what the sweep acts on is derived afresh on every tick from
    the live rows, so an admission that won a race against this fence is still
    found and reconciled afterwards.
    """
    boundaries.identity(job_id, "a Job id")
    reason = boundaries.text(reason, "a cancellation reason")
    if not reason.strip():
        _refuse("a cancellation carries the operator's own reason; calling "
                "this operation IS the request, so a blank one is a request "
                "nobody made", category="integrity", code="schema")
    operands = {"job_id": job_id, "reason": reason}
    signature = job_signature(REQUEST_KIND, operands)
    operation_id = request_operation_id(job_id)

    def act(connection):
        if submission.job_of(store, job_id) is None:
            _refuse(f"Job {name_value(job_id)} is not held by this store; a "
                    f"cancellation names work this manager admitted")
        observed = []
        for stage in submission.stages_of(store, job_id):
            live = episodes.live_of(store, stage["stage_id"])
            observed.append({
                "stage_id": stage["stage_id"], "kind": stage["kind"],
                "episode": live["episode"] if live is not None else None,
                "attempt_id": (live["attempt_id"] if live is not None
                               else None),
                "episodes": len(episodes.episodes_of(store,
                                                     stage["stage_id"]))})
        return documents.job_cancellation(
            operation_id=operation_id, job_id=job_id, reason=reason,
            requested_at=store._now(), incarnation=store.incarnation,
            observed=observed, trigger="operator")

    return store.transact(operation_id, REQUEST_KIND, signature, act)


def _request_in(connection, job_id):
    row = read_rows(connection, 'operations', columns=('state', 'result'), equal=(('operation_id', request_operation_id(job_id)), ('kind', REQUEST_KIND),)).fetchone()
    if row is None or row["state"] != "committed" or row["result"] is None:
        return None
    return json.loads(row["result"])


def _earliest(request, expiry):
    """The Job's fence: the earliest trigger, the explicit request on a tie."""
    if request is None:
        return expiry
    if expiry is None or request["requested_at"] <= expiry["requested_at"]:
        return request
    return expiry


def fenced(connection, job_id):
    """The fence of one Job, read on THIS connection, or None.

    This is the read every admission owner makes inside its own write
    transaction. It is two rows of this database and nothing else: the
    explicit request and the deadline expiry (W383217), whichever triggered
    first. The answer carries `trigger`, `reason` and `requested_at` -- the
    LIM-5 trigger instant the shutdown bound runs from -- whichever record
    it is.
    """
    from . import job_control

    return _earliest(_request_in(connection, job_id),
                     job_control.expiry_in(connection, job_id))


def fence_of(store, job_id):
    boundaries.identity(job_id, "a Job id")
    return fenced(store._connection, job_id)


def refuse_fenced(connection, job_id, what):
    """Refuse `what` for a cancelled Job, ORDINARILY, inside the caller's act.

    Ordinary rather than durable: the fence is already the durable fact, and
    recording a second refused outcome under the admission's own identity
    would make a cancelled Job's stages `exceptional`, which is a stage that
    FAILED. A cancelled stage did not fail; it was retired.
    """
    held = fenced(connection, job_id)
    if held is not None:
        if held.get("trigger", "operator") == "operator":
            _refuse(f"Job {name_value(job_id)} was cancelled at "
                    f"{held['requested_at']} ({held['reason']}); {what} is "
                    f"not admitted after an explicit cancellation")
        _refuse(f"Job {name_value(job_id)} expired at "
                f"{held['requested_at']} ({held['reason']}); {what} is not "
                f"admitted after the deadline")
    return None


def requests_of(store):
    """Every committed cancellation this store holds, by Job."""
    held = {}
    for row in read_rows(store._connection, 'operations', columns=('result',), equal=(('kind', REQUEST_KIND), ('state', 'committed'),), nonnull=('result',)):
        record = json.loads(row["result"])
        held[record["job_id"]] = record
    return held


def fences_of(store):
    """Every Job's fence -- the earliest of its request and its expiry."""
    from . import job_control

    requests = requests_of(store)
    expiries = job_control.expiries_of(store)
    return {job_id: _earliest(requests.get(job_id), expiries.get(job_id))
            for job_id in set(requests) | set(expiries)}


def targets_of(store, job_id=None):
    """Every committed order record, by Job, oldest first."""
    held = {}
    for row in read_rows(store._connection, 'operations', columns=('result',), equal=(('kind', TARGET_KIND), ('state', 'committed'),), nonnull=('result',), order=('settled_at',)):
        record = json.loads(row["result"])
        if job_id is None or record["job_id"] == job_id:
            held.setdefault(record["job_id"], []).append(record)
    return held if job_id is None else held.get(job_id, [])


def record_target(store, *, job_id, stage_id, episode, attempt_id, effect,
                  evidence):
    """Journal that ONE order was placed for one exact target.

    Written AFTER the owner's call returned, because the owner's own journal
    is where the act is replayable; this is this store's account of having
    asked. It carries the owner's returned identities so a reader can follow
    the order to the record that will eventually prove cessation.
    """
    if effect not in EFFECTS:
        _refuse(f"a cancellation order has one of {EFFECTS}; this is "
                f"{name_value(effect)}", category="integrity", code="schema")
    operands = {"authority_uuid": store.authority_uuid, "job_id": job_id,
                "stage_id": stage_id, "episode": episode,
                "attempt_id": attempt_id, "effect": effect}
    operation_id = target_operation_id(**operands)
    signature = job_signature(TARGET_KIND, operands)

    def act(connection):
        if fenced(connection, job_id) is None:
            _refuse(f"no cancellation of Job {name_value(job_id)} is "
                    f"committed; an order is placed for a request that exists",
                    category="integrity", code="schema")
        return documents.job_cancellation_target(
            operation_id=operation_id, job_id=job_id, stage_id=stage_id,
            episode=episode, attempt_id=attempt_id, effect=effect,
            recorded_at=store._now(), evidence=evidence)

    return store.transact(operation_id, TARGET_KIND, signature, act)


def order_reason(store, job_id, fence):
    """The reason every stop order of this Job carries, journalled ONCE.

    Signed over the Job alone, so the call that finds the record committed
    replays it whatever record is the fence by then: the first order's
    wording is the Job's wording. `fence` is the record in force when the
    FIRST order is placed, and its `operation_id` is kept beside the reason
    so a reader can follow which account the owners were told.
    """
    operation_id = reason_operation_id(job_id)
    signature = job_signature(REASON_KIND, {"job_id": job_id})

    def act(connection):
        if fenced(connection, job_id) is None:
            _refuse(f"no cancellation of Job {name_value(job_id)} is "
                    f"committed; an order's reason follows a fence that "
                    f"exists", category="integrity", code="schema")
        return documents.job_cancellation_reason(
            operation_id=operation_id, job_id=job_id,
            reason=fence["reason"], fence_operation_id=fence["operation_id"],
            recorded_at=store._now())

    return store.transact(operation_id, REASON_KIND, signature, act)["reason"]


# -- what the sweep decides, per target, from the owners' live facts ---------


def _order_of(targets, attempt_id, effect):
    for record in targets:
        if record["attempt_id"] == attempt_id and record["effect"] == effect:
            return record
    return None


def _ceased(axes):
    return (axes["execution_runtime"] == "destroyed"
            or axes["cleanup"] in _CEASED_CLEANUP)


def _owner_ordered(observed, axes):
    """Whether the cancellation OWNER recorded that both boundaries crossed
    for the runtime that is attached NOW.

    Review 2026-11-18T19-56-12Z P1: `_order_quiescence` moves the axis to
    `cancel-requested` before it asks the adapter to stop, so the axis is an
    intent. The owner's own `attempt.cessation-outcome` record is where the
    answer lives: `ordered` means the agent and the runtime both accepted;
    `stop-failed`, `engine-unavailable` and `fenced-not-ordered` mean they
    did not. A record for another runtime identity is another generation's
    account and says nothing about this one.
    """
    cessation = observed.get("cessation")
    if cessation is None or cessation.get("outcome") != "ordered":
        return False
    if axes["runtime_id"] is not None:
        return cessation.get("runtime_id") == axes["runtime_id"]
    # IN-FLIGHT START: nothing attached yet, and the owner resolved the
    # token-bound container itself and ordered it. Its record names that
    # identity; a later attachment of the same identity keeps this true, and
    # a different one is ordered afresh above.
    return cessation.get("runtime_id") is not None


def _never_started(axes):
    """POSITIVELY never started: no identity attached AND the axis still says
    so. `start-requested` with nothing attached is an in-flight start whose
    reply may have been lost -- review 2026-11-18T20-12-59Z -- and belongs to
    the exact-generation cancellation owner, which resolves the token-bound
    runtime. `intake._no_start_declared` refuses anything else, rightly.
    """
    return axes["runtime_id"] is None and axes["execution_runtime"] == "not-started"


SETTLE_UNSTARTED = "settle-unstarted"


def unstarted_settlement_owed(observed, targets=(), pending_effect=False):
    """Work 030: a fenced never-started target whose ending is unfinished.

    The fence was recorded for this exact attempt and nothing is attached;
    the axis still carries the fence's `cancel-requested` with cleanup
    `pending`, or the settlement is terminal and this store still holds the
    failed launch's in-flight dispatch intent (`pending_effect`), which the
    settlement's replay ends. The owner (`intake.settle_fenced_unstarted`)
    proves the rest.
    """
    axes = observed.get("runtime")
    if axes is None or axes["runtime_id"] is not None:
        return False
    if _order_of(targets, axes["attempt_id"], FENCE_UNSTARTED) is None:
        return False
    return ((axes["execution_runtime"] == "cancel-requested" and axes["cleanup"] == "pending")
            or (pending_effect and axes["execution_runtime"] == "destroyed" and axes["cleanup"] == "complete"))


def over(entry):
    """Whether this stage's WORK IS OVER by the owners' evidence alone.

    W383217 (review 2026-11-19T00-20-37Z P1): the deadline of a stage that
    is over closes nothing, and a Job whose every stage is over is never
    fenced by a deadline that passes later. OVER IS NOT A LABEL. The
    projection's `exceptional` covers an uncertain runtime, a durable
    refusal beside an attached runtime and a failed start -- none of which
    is cessation, and each of which the cancellation pass still has to order
    or fence. So this reads what `effect_for` reads: a live attempt is over
    when its runtime axes say ceased; a stage with no live episode is over
    when its last episode ended in a way nothing replaces.
    """
    if entry["episode"] is None:
        history = entry["history"]
        if not history or history[-1]["ended_at"] is None:
            return False
        return history[-1]["ended_state"] not in documents.REPLACEABLE_ENDINGS
    axes = (entry.get("observed") or {}).get("runtime")
    return axes is not None and _ceased(axes)


def effect_for(state, observed, targets=()):
    """Which effect one live target owes RIGHT NOW, or None.

    LEVEL-TRIGGERED ON THE OWNERS' FACTS, never on an earlier order. The
    runtime axes, the frozen output and the cancellation owner's recorded
    outcome are read on this tick; a stop the owner recorded as failed, or a
    runtime that attached after a fence for a not-yet-started attempt, is
    simply ordered again, and the owner replays what it already committed and
    performs what it has not. Nothing suppresses unfinished stop work: not
    the request record, not a stage's terminal label, not the intent axis.
    """
    axes = observed.get("runtime")
    attempt_id = observed.get("attempt_id")
    if axes is None:
        # No attempt row: nothing of this attempt was ever activated. A
        # CLAIMED stage holds a live assignment, which the composition that
        # would have launched it fences instead.
        return FENCE_UNSTARTED if state == "claimed" else None
    if _ceased(axes):
        return None
    fenced = _order_of(targets, axes["attempt_id"], FENCE_UNSTARTED)
    if fenced is not None and axes["runtime_id"] is None:
        # The Authority fence answered synchronously and this store recorded
        # it; nothing attached since. A runtime attaching later is handled
        # below like any attached runtime.
        return None
    if _never_started(axes):
        return FENCE_UNSTARTED
    if observed.get("output") is not None and not observed.get("held_ending"):
        # The worker ANSWERED. Its ending and cleanup are the ending owners'
        # own path; ordering a cancellation over an answered attempt would
        # be a second ending beside the ruled one. 02S: unless that ending
        # HELD -- it retires nothing -- and the Job is cancelled: then the
        # stop is ordered here and only the held delivery is not retried.
        return None
    if _owner_ordered(observed, axes):
        return None
    del attempt_id
    return ORDER_CESSATION


def held_ending(entry):
    """02S: the LIVE attempt's registered ending is unsettled and HELD.

    Held means the manager recorded the conclude's reason on the deferral
    axis, category `held`, for this exact attempt and episode, and it is
    still outstanding. Nothing is relabelled; this only reads.
    """
    live, registered = entry.get("episode"), entry.get("ending")
    if live is None or not registered or registered.get("settlement") is not None:
        return False
    intent = registered.get("intent") or {}
    if intent.get("attempt_id") != live["attempt_id"] or intent.get("episode") != live["episode"]:
        return False
    return any(one["act"] == "conclude" and one["category"] == "held" and one["outstanding"]
               and one["attempt_id"] == live["attempt_id"] and one["episode"] == live["episode"]
               for one in entry.get("deferral") or ())


def held_unable_selected(jobs, control, stage, role, disposition):
    """The ONE held-unable cancellation predicate (03U reuses it, never copies it).

    A producer attempt that ended `unable`, that its Job's cancellation fence
    selected by exact stage, episode and attempt, and whose model attribution
    is `held`: its cancellation belongs to `review_driver.retire_held_unable`.
    Answers that held assessment or None.

    084C2: WHAT THE STAGE IS COMES FROM THE JOB'S FROZEN RECORD (`stage_roles`),
    never a role word. `role` is no longer read; its callers (wave-3 owners of
    `admission_drain` and `tools/stage_execution`) drop it in turn.
    """
    del role
    if disposition != "unable" or not stage.get("job_id"):
        return None
    from ..worker_manager import model_attribution
    fence = fence_of(jobs, stage["job_id"])
    if (selected_attempt(fence, stage["stage_id"], stage["episode"], stage["attempt_id"])
            and _is_producer_of_job(jobs, stage["job_id"], stage["kind"])):
        account = model_attribution.assessment_of(control, stage["attempt_id"])
        if account and account["outcome"] == "held":
            return account
    return None


def _is_producer_of_job(jobs, job_id, key):
    """Whether stage KEY of JOB_ID is a producer in the Job's frozen stage records."""
    record = stage_roles.stage_of(stage_roles.job_stages(jobs, job_id), key)
    return record is not None and stage_roles.is_producer(record)


def selected_stage_attempt(jobs, stage):
    """Job 086 (D44): whether the Job's OPERATOR cancellation selected this
    stage's exact live attempt (`selected_attempt` over its own fence)."""
    if not stage.get("job_id"):
        return False
    return selected_attempt(fence_of(jobs, stage["job_id"]), stage["stage_id"], stage["episode"], stage["attempt_id"])


def selected_attempt(fence, stage_id, episode, attempt_id):
    return (fence is not None and fence.get("trigger") == "operator" and any(
        seen["stage_id"] == stage_id and seen["episode"] == episode and seen["attempt_id"] == attempt_id
        for seen in fence["observed"]))


def pending_unable_retirement(entry, observed):
    """A producer's unable ending that `held_unable_selected` leaves to `retire_held_unable`, not yet settled.

    084C2: this and `cancelled_ended_review` hold no Job store, so they read the stage key through the lookup's
    Job-less reader (`stage_roles.key_stage`); their callers gain the store when they move to `job_stages`."""
    intent = (entry.get("ending") or {}).get("intent")
    return bool(intent and entry["ending"]["settlement"] is None and intent["disposition"] == "unable"
                and stage_roles.is_producer(stage_roles.key_stage(entry["stage"]["kind"])) and (observed.get("runtime") or {}).get("model_attribution_hold")
                and selected_attempt(entry.get("cancellation"), intent["stage_id"], intent["episode"], intent["attempt_id"]))


def cancelled_ended_review(fence, ending, runtime, allocation):
    if not fence or not ending or not runtime or not allocation or allocation["allocation_state"] == "released":
        return False
    intent = ending.get("intent")
    if not intent or ending["settlement"] is not None or not stage_roles.is_review(stage_roles.key_stage(intent["kind"])) or intent["disposition"] != "unable":
        return False
    return (runtime.get("execution_runtime") == "destroyed" and runtime.get("cleanup") in ("pending", "retained")
            and allocation["assignment_id"] == intent["attempt_id"]
            and selected_attempt(fence, intent["stage_id"], intent["episode"], intent["attempt_id"]))


def target_state(entry, observed, targets, requested_at):
    """One target's reported state, from persisted rows and live facts only.

    `entry` is a `projection.materialized` owned entry (episode, history,
    receipts, attempt); `observed` carries the control store's `runtime`
    axes, the frozen `output` and the cancellation `cessation` record for the
    live attempt; `targets` are this Job's order records.
    """
    live = entry["episode"]
    if live is None:
        last = entry["history"][-1] if entry["history"] else None
        if last is None or last["ended_at"] is None:
            return "retired-before-admission"
        return ("ended-before-request" if last["ended_at"] < requested_at
                else "ceased")
    attempt_id = live["attempt_id"]
    ordered = _order_of(targets, attempt_id, ORDER_CESSATION)
    fenced_unstarted = _order_of(targets, attempt_id, FENCE_UNSTARTED)
    axes = observed.get("runtime")
    if axes is None:
        receipts = entry["receipts"]
        if "admit" not in receipts:
            return "retired-before-admission"
        if "claim" not in receipts:
            return "awaiting-offer-lapse"
        return "fenced-unstarted" if fenced_unstarted is not None else "pending"
    if (pending_unable_retirement(entry, observed)
            or cancelled_ended_review(entry.get("cancellation"), entry.get("ending"), axes, entry.get("allocation"))):
        return "ending-in-progress"
    if _ceased(axes):
        # OVER, AND WHOSE DOING IT WAS: an attempt this request ordered or
        # fenced is `ceased`; one that ended with no order from this request
        # ended on its own account, and its outcome is preserved untouched.
        return ("ceased" if ordered is not None
                or fenced_unstarted is not None else "ended-before-request")
    if fenced_unstarted is not None and axes["runtime_id"] is None:
        # The pre-attach fence moves the axis to `cancel-requested` with
        # nothing to stop; the fence record is what says the assignment was
        # ended.
        return "fenced-unstarted"
    if _never_started(axes):
        return "pending"
    if observed.get("output") is not None:
        return "ending-in-progress"
    if axes["execution_runtime"] == "uncertain":
        return "held-unknown"
    if _owner_ordered(observed, axes):
        return "ordered"
    cessation = observed.get("cessation")
    if cessation is not None and cessation.get("runtime_id") == axes["runtime_id"] \
            and cessation.get("outcome") in _FAILED_OUTCOMES:
        return "order-failed"
    return "pending"


def _instant(value):
    for grammar in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return datetime.strptime(value, grammar).replace(
                tzinfo=timezone.utc)
        except (TypeError, ValueError):
            continue
    return None


CLEANED_KIND = "job.cancel.cleaned"
CLEANED_STATES = ("released",)


def record_cleaned(store, *, job_id, attempt_id, state, acted):
    """06A (H1): journal, once, that the cleanup of one cancelled attempt answered `released`.

    Only so later ticks stop asking Docker about it. Status never reads it:
    what is left is read from current facts (`leftovers`), and `run
    settle-attempt` runs the cleanup again whatever is recorded. `acted`:
    whether this cleanup removed a container or settled custody itself."""
    boundaries.identity(attempt_id, "a cancelled attempt id")
    if acted is not True and acted is not False:
        _refuse("a cleaned attempt says whether the cleanup acted, as a boolean", category="integrity", code="schema")
    if state not in CLEANED_STATES:
        _refuse(f"a cleaned attempt is one of {CLEANED_STATES}; this is {name_value(state)}",
                category="integrity", code="schema")
    operands = {"job_id": job_id, "attempt_id": attempt_id, "state": state, "acted": acted}
    return store.transact(CLEANED_KIND + ":" + attempt_id, CLEANED_KIND,
                          job_signature(CLEANED_KIND, operands), lambda _connection: dict(operands))


def cleaned_of(store, attempt_id):
    """The cleanup record of one cancelled attempt (`record_cleaned`), or None."""
    import json
    held = store.operation_record(CLEANED_KIND + ":" + attempt_id)
    if held is None or held.get("state") != "committed" or held.get("kind") != CLEANED_KIND:
        return None
    return json.loads(held["result"])


TRIED_KIND = "job.cancel.cleanup-tried"


def record_tried(store, job_id):
    """06A (H3): journal, once, that the serving manager has run this cancelled Run's cleanup.

    From then on a leftover is a hiccup the owner is shown with its commands
    (`needs-attention`); before it, the cleanup is simply `pending`."""
    boundaries.identity(job_id, "a cancelled Job id")
    return store.transact(TRIED_KIND + ":" + job_id, TRIED_KIND, job_signature(TRIED_KIND, {"job_id": job_id}),
                          lambda _connection: {"job_id": job_id})


def tried_of(store, job_id):
    held = store.operation_record(TRIED_KIND + ":" + job_id)
    return held is not None and held.get("state") == "committed" and held.get("kind") == TRIED_KIND


# The target states of an attempt that never asked Docker for a container,
# or that ended on its own before the request: nothing of it is cleaned up here.
_NO_WORKER_STATES = ("retired-before-admission", "awaiting-offer-lapse", "fenced-unstarted")
LABEL = "baton.v12.runtime_attempt_id"


def _exit(label, command, text):
    return {"label": label, "command": command, "text": text}


def _docker_exits(attempt_id, runtime_id):
    """The supported Docker commands for a worker container: found by its attempt label, removed by its id."""
    found = _exit("find", ["docker", "ps", "--all", "--no-trunc", "--filter", "label=" + LABEL + "=" + attempt_id,
                           "--format", "{{.ID}}"],
                  "list every container carrying this attempt's label")
    if runtime_id is None:
        return [found, _exit("remove", None, "remove each container id the find lists with `docker rm --force <id>`")]
    return [found, _exit("remove", ["docker", "rm", "--force", runtime_id], "stop and remove its container by id")]


def _instance(store):
    from .worker_lock import selector_of
    selector = selector_of(store)
    return [] if selector is None else ["--instance", selector]


def _settle_exit(store, stage, holds):
    from .worker_lock import request_id
    words = ["run", "settle-attempt", stage["job_id"], "--phase", stage["kind"], "--attempt", stage["attempt_id"],
             *_instance(store)]
    # The request id is derived from the act and what is still held: a re-print replays, a new state is a new request.
    from .worker_lock import executable
    return _exit("clean-up", [executable(), *words, "--request-id", request_id(*words, "cancel-cleanup", *holds)],
                 "run this cancelled attempt's cleanup again now and release what it still holds (a managed "
                 "apply first runs the integration step the manager's tick owes it, whose recovery settles a "
                 "publication its target already carries, never undone)")


def _end_exit(store, stage):
    from .worker_lock import executable
    return _exit("end-integration", [executable(), "attempt", "end-integration", "--attempt", stage["attempt_id"], *_instance(store)],
                 "end this cancelled managed apply held for inspection: its lease and capacity are released and "
                 "its target keeps the block and its evidence")


def leftovers(store, job_id, owed, *, facts_of=None, integration_of=None):
    """06A (H2/H3): WHAT A CANCELLED RUN STILL HOLDS, from current facts, each with the commands that clear it.

    `owed` are `(stage, axes)` of the Run's attempts that asked Docker for a
    container (`stage` carries job_id, kind, stage_id and attempt_id; `axes`
    their runtime record now). Every fact is read on every call, never a
    cleanup record: the runtime axes (a container Docker was last seen
    holding), the attempt's custody and workspace token (`facts_of`, when the
    reader has the control store), its capacity allocation, and for a managed
    integration its capacity root and members and its target lease and entry
    (`integration_of`, when the reader has the coordinator). Empty: the
    cleanup is done. Every item's exits are the supported commands: Docker's
    own for a container, `run settle-attempt` (which runs this cleanup again)
    for custody, token, capacity, membership, lease or entry, and `attempt
    end-integration` for an apply held for inspection."""
    from .integration_capacity import root_of_allocation, unfinished_of_job
    from .scheduler import allocation_of
    roots = {root["stage_id"]: (root, live) for root, live in unfinished_of_job(store, job_id)}
    owed = list(owed)
    covered = {stage["stage_id"] for stage, _axes in owed}
    for stage_id in sorted(set(roots) - covered):
        # A MANAGED INTEGRATION WHOSE OWN ATTEMPT NEVER STARTED still holds its root, its
        # preparation and its capacity: read under the root's own assignment, with no runtime.
        root = roots[stage_id][0]
        owed.append(({"job_id": job_id, "kind": "integration", "stage_id": stage_id,
                      "attempt_id": root["root_assignment_id"]}, None))
    found = []
    for stage, axes in owed:
        attempt_id, holds = stage["attempt_id"], []
        if axes is not None:
            settled = axes.get("cleanup") in ("complete", "retained")      # its container removed and custody settled
            if axes.get("execution_runtime") != "destroyed" and not settled and not stage.get("unstarted"):
                holds.append("container")
            if not settled:
                holds.append("custody")
        facts = {} if facts_of is None or axes is None else (facts_of(attempt_id) or {})
        if facts.get("token_returned") is False:
            holds.append("token")
        allocation = allocation_of(store, attempt_id)
        if allocation is not None and allocation["allocation_state"] != "released":
            holds.append("capacity")
        owner = root_of_allocation(store, attempt_id) if stage.get("kind") == "integration" else None
        held = None if integration_of is None else integration_of(
            attempt_id, None if owner is None else owner["orchestration_id"])
        entry = None if held is None else held.get("entry")
        if held is not None and held.get("lease") == "live":
            holds.append("lease")
        if entry in ("queued", "leased"):
            holds.append("entry")
        root = roots.get(stage["stage_id"])
        if root is not None:
            for member in root[1]:
                if member["execution_attempt_id"] == attempt_id:
                    holds.append("membership")
                    continue
                # ITS PREPARATION WORKER: a separate attempt with its own container, custody and
                # workspace token (06A r5, H4), each released by the integration's cleanup.
                prepared = {} if facts_of is None else (facts_of(member["execution_attempt_id"]) or {})
                worker = []
                if prepared.get("execution_runtime") not in (None, "not-started"):
                    done = prepared.get("cleanup") in ("complete", "retained")
                    if prepared.get("execution_runtime") != "destroyed" and not done:
                        worker.append("container")
                    if not done:
                        worker.append("custody")
                if prepared.get("token_returned") is False:
                    worker.append("token")
                if worker:
                    found.append({"stage_id": stage["stage_id"], "phase": member["phase"],
                                  "attempt_id": member["execution_attempt_id"], "holds": worker,
                                  "exits": (_docker_exits(member["execution_attempt_id"], prepared.get("runtime_id"))
                                            if "container" in worker else []) + [_settle_exit(store, stage, worker)]})
                holds.append("membership")
            if "capacity" not in holds:
                holds.append("capacity")
        if not holds:
            continue
        exits = _docker_exits(attempt_id, axes.get("runtime_id")) if "container" in holds else []
        if entry == "held":
            exits.append(_end_exit(store, stage))
        else:
            exits.append(_settle_exit(store, stage, holds))
        found.append({"stage_id": stage["stage_id"], "phase": stage.get("kind"),
                      "attempt_id": attempt_id, "holds": sorted(set(holds), key=holds.index), "exits": exits})
    return found


def reported(record, targets, entries, *, observed_of, now, store, facts_of=None, integration_of=None):
    """The additive `cancellation` member of one Job's status, or None.

    THE TRIGGER IS THE COMMITTED REQUEST INSTANT. Elapsed time is measured
    from `requested_at` as this store stamped it; a retry, a restart, a
    replay or a manager that was not running do not restart the bound, and an
    instant this reader cannot order against the request is reported as
    `unknown-time` rather than as time that has not passed.
    """
    if record is None:
        return None
    reported_targets, owed = [], []
    settled = True
    for entry in entries:
        attempt = entry["attempt"]
        observed = observed_of(entry) if attempt is not None else {}
        observed = observed if observed is not None else {}
        axes = observed.get("runtime")
        cessation = observed.get("cessation")
        state = target_state(dict(entry, cancellation=record), observed, targets, record["requested_at"])
        if state == "ended-before-request" and attempt is not None:
            cleaned = cleaned_of(store, attempt["attempt_id"])
            if cleaned is not None and cleaned["acted"]:
                state = "ceased"        # this cancellation's own cleanup ended it (06A)
        settled = settled and state in SETTLED_STATES
        if attempt is not None and axes is not None and axes["execution_runtime"] != "not-started" \
                and state not in _NO_WORKER_STATES:
            owed.append((dict(entry["stage"], attempt_id=attempt["attempt_id"]), axes))
        elif attempt is not None and axes is not None and state == "fenced-unstarted":
            # 06A r5 (H2): A CLAIMED ATTEMPT FENCED BEFORE IT STARTED has no container, but
            # its custody, token and capacity are settled after the fence: checked the same way.
            owed.append((dict(entry["stage"], attempt_id=attempt["attempt_id"], unstarted=True), axes))
        orders = [one for one in targets
                  if attempt is not None
                  and one["attempt_id"] == attempt["attempt_id"]]
        reported_targets.append(documents.job_cancellation_target_status(
            stage_id=entry["stage"]["stage_id"],
            episode=attempt["episode"] if attempt is not None else None,
            attempt_id=attempt["attempt_id"] if attempt is not None else None,
            state=state,
            runtime=(axes["execution_runtime"] if axes is not None else None),
            cleanup=(axes["cleanup"] if axes is not None else None),
            cessation=(None if cessation is None else {
                "outcome": cessation.get("outcome"),
                "runtime_id": cessation.get("runtime_id"),
                "effects": list(cessation.get("effects") or ())}),
            orders=[{"effect": one["effect"],
                     "operation_id": one["operation_id"],
                     "recorded_at": one["recorded_at"]} for one in orders]))
    left = leftovers(store, record["job_id"], owed, facts_of=facts_of, integration_of=integration_of)
    tried = tried_of(store, record["job_id"])
    # 06A (H2): THE FINAL CHECK, from current facts on every read: the cleanup
    # is done only when nothing is left; otherwise, once every target has
    # been acted on, it needs attention and each leftover names its commands.
    settled = settled and not left
    started = _instant(record["requested_at"])
    observed = _instant(now)
    if settled:
        shutdown, elapsed = "complete", None
    elif started is None or observed is None or observed < started:
        shutdown, elapsed = "unknown-time", None
    else:
        elapsed = int((observed - started).total_seconds())
        shutdown = ("unresolved" if elapsed >= SHUTDOWN_BOUND_SECONDS
                    else "within-bound")
    return documents.job_cancellation_report(
        operation_id=record["operation_id"], job_id=record["job_id"],
        reason=record["reason"], requested_at=record["requested_at"],
        trigger_at=record["requested_at"],
        trigger=record.get("trigger", "operator"),
        shutdown_bound_seconds=SHUTDOWN_BOUND_SECONDS,
        elapsed_seconds=elapsed, shutdown=shutdown,
        targets=reported_targets,
        **({"observed_at": record["observed_at"]}
           if "observed_at" in record else {}),
        **({"cleanup": {"state": "done"}} if settled else
           {"cleanup": {"state": "needs-attention" if tried else "pending", "leftovers": left}}))


def observed_from(control, attempt_id):
    """The three owner facts the report reads, from a control store handle.

    The same members the serving projection's observation carries; for a
    reader that has no deployment to observe through.
    """
    from ..worker_manager import attempt_runtime_of, frozen_output_of
    from ..worker_manager.failure_cause import attempt_cessation_outcome_of

    return {"runtime": attempt_runtime_of(control, attempt_id),
            "output": frozen_output_of(control, attempt_id),
            "cessation": attempt_cessation_outcome_of(control, attempt_id,
                                                      "cancellation")}


def report(jobs, job_id, *, observed_of, now, facts_of=None):
    """One Job's cancellation report from a Job store handle, read-only.

    The Job rows are materialized under one read view and that view is
    released before `axes_of` is asked anything about another store.
    """
    from . import projection

    boundaries.identity(job_id, "a Job id")
    # 059 (performance): only this Job's rows. A whole-store materialization
    # took about 0.8 s on a live store, once per Run `job close` probes.
    snapshot = projection.materialized(jobs, job_ids=[job_id])
    if job_id not in snapshot["stages_by_job"]:
        _refuse(f"Job {name_value(job_id)} is not held by this store")
    record = snapshot["cancellations"].get(job_id)
    entries = [snapshot["owned"][row["stage_id"]]
               for row in snapshot["stages_by_job"][job_id]]
    return reported(record, snapshot["cancellation_targets"].get(job_id, []),
                    entries, observed_of=observed_of, now=now,
                    store=jobs, facts_of=facts_of)


CLEANUP_OUTSTANDING = "its cancellation cleanup is outstanding"


def cleanup_outstanding(store, job_id, control):
    """07W: the cancellation report of Run `job_id` while its cleanup is outstanding (shutdown not
    `complete`), else None -- what `require_cleaned` refuses on, for a caller that waits instead."""
    from .admission_drain import cancellation_report, observer
    if fence_of(store, job_id) is None:
        return None
    report = cancellation_report(store, job_id, observer(control))
    return None if report is None or report["shutdown"] == "complete" else report


def require_cleaned(store, job_id, control):
    """I141 (owner ruling 2026-12-20): THE ONE GUARD. No receipt or effect that records a terminal
    outcome for a CANCELLED Run -- completion, closure, integration, decline, DONE, finish or archive --
    while its cancellation cleanup is outstanding (06A's final check: shutdown not `complete`).

    Read as `admission_drain.run_states` judges it (`admission_drain.cancellation_report`, whose cleanup
    facts are status's: `projection.cleanup_readers`, with the manager observation of `control`); a Run
    with no cancellation passes. The refusal names
    each leftover's supported commands (`run settle-attempt` for custody, token, capacity, ...) as data."""
    from ..worker_manager.integration_retirement import _exit, _refusal
    report = cleanup_outstanding(store, job_id, control)
    if report is None:
        return
    left = (report.get("cleanup") or {}).get("leftovers") or []
    exits = [one for item in left for one in item["exits"]]
    held = "; ".join("attempt " + item["attempt_id"] + " (" + item["phase"] + ") holds " + ", ".join(item["holds"]) for item in left)
    raise _refusal("refused", "precondition",
                   "Run " + job_id + " was cancelled and " + CLEANUP_OUTSTANDING + " (shutdown " + str(report["shutdown"])
                   + ((": " + held) if held else "") + "); nothing that ends the Run is recorded until it is done. "
                   + ("Run each printed command (`run settle-attempt` runs the cleanup again), then rerun"
                      if exits else "The serving manager is still carrying the cancellation out; rerun once `job cancel-status` reports "
                      "shutdown complete"),
                   [_exit(one["label"], one["command"], one["text"], one.get("fill")) for one in exits])
