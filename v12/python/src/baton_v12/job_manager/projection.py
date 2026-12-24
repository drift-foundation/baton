"""What a stage IS, derived rather than stored.

W71875. THE ACCEPTANCE VOCABULARY IS A PROJECTION AND NOT A COLUMN. `queued`,
`offered`, `claimed`, `running`, `reviewing`, `changes-requested`,
`integrating`, `completed` and `exceptional` are computed here from two
sources -- this store's receipts of the acts it delegated, and the Worker
Manager's own public reads -- and written nowhere. A column saying "running"
would be a second account of the runtime axis the manager owns, and the moment
the two disagreed a restart would have to choose which to believe.

DEPENDENCIES GATE ON `completed` AND NOTHING ELSE. A predecessor that ended in
`exceptional` leaves its successors blocked, and this leaf does not reopen it:
the first slice's terminal policy is to report and contain. So a gate that
will never open is REPORTED as closed rather than quietly treated as satisfied.

AND `changes-requested` IS NO LONGER ONE OF THOSE, which is W103076's whole
effect here. It was terminal because nothing could open the next round; now
`episodes.advance_correction` ends both of a Job's episodes and opens both
successors in one act, and this projection needs NO new rule to describe the
result. The implementation stage's fresh episode has no receipts, so it falls
back to `queued` exactly as an unstarted one does; the review stage's gate
reads its dependency as `queued` rather than `completed`, so it closes again
by itself. A `changes-requested` state is therefore what a Job looks like
between a verdict and its correction act, rather than where a Job stops.

WHAT THE RUNTIME PROJECTION CARRIES, and what it deliberately does not. The
manager's durable runtime facts are the runtime id, the execution runtime and
the fixed assignment, so those are what a status document names. W71830's
worker-pool ruling separates `worker_id`, `incarnation_id` and `assignment_id`
as three identities; the first two are W71877's to introduce, and inventing
placeholder values for them here would put a fact in an operator's hands that
nothing produced.
"""

from ..records import read_rows

import contextlib
import contextvars
import json

from .. import exits
from ..contracts import ContractRefusal
from ..contracts.errors import name_value
from ..worker_manager import boundaries
from . import (cancellation, delegation, documents, ending, episodes, execution_limits,
               job_control, native_handoffs, scheduler, schema,
               stage_roles, submission, cost_tier)

__all__ = ["ACT_OUTCOMES", "EXCHANGE_OWED", "gates_of", "materialized",
           "owed_acts",
           "deferral_of", "owed_exchange", "receipt_rows", "receipts_of",
           "replaceable",
           "stage_states", "status"]

# What one sweep can answer about one owed act.
ACT_OUTCOMES = ("performed", "adopted", "deferred", "refused")

# How a frozen result's disposition -- the manager's own closed vocabulary --
# reaches the vocabulary an operator reads. `plan-rejected` is a REVIEW's
# verdict, so it means changes were requested; on any other stage the same
# disposition is an ending nobody planned for, which is exceptional and is
# reported as such rather than rounded to the nearest happy state.
_DISPOSITIONS = {"completed": "completed", "unable": "exceptional",
                 "cancelled": "exceptional"}

# Which state a claimed stage with a live runtime is IN, by what the stage is
# for. One vocabulary, three kinds, written down rather than inferred.
# 084B2c (review r2 rule): a template stage by its FROZEN KIND (`produce`, `review`), whatever its key; an operation
# (no template stage) by its own key.
_RUNNING = {"produce": "running", "review": "reviewing", "research": "running", "integration": "integrating",
            # W385695: A PUBLICATION STAGE WITH AN ATTACHED RUNTIME IS RUNNING.
            # It had no entry, so the first publication stage ever served
            # would have raised `KeyError` out of the projection instead of
            # being reported.
            "publication": "running"}


def _verification(store, job_id):
    """081 (Drift 28; review r1 K): this Run's verification argv for the status document
    (`creation.job_verification_of`), contained to THIS Run: a task its delivery reader refuses (a corrupt row,
    an empty document) reads UNKNOWN with that refusal here and never aborts the projection of other Jobs."""
    from . import creation
    try:
        return creation.job_verification_of(store, job_id)
    except (ContractRefusal, ValueError) as refused:
        return {"state": "UNKNOWN", "reason": "this Run's task document could not be read: " + str(getattr(refused, "message", refused))}


def receipt_rows(store):
    return [boundaries.row(record, "a persisted receipt",
                           schema.RECEIPT_COLUMNS)
            for record in read_rows(store._connection, 'receipts', order=('stage_id', 'episode', 'act')).fetchall()]


def receipts_of(store, stage_id, episode):
    """Every receipt for ONE EPISODE of one stage, keyed by the act.

    W73629 put the episode in the key. A replacement legitimately performs its
    own `admit`, and a reader that gathered a stage's receipts across every
    episode would see the abandoned attempt's `admit` and conclude the fresh
    episode had already been offered -- which is the wedge, one layer up.
    """
    boundaries.identity(stage_id, "a stage id")
    return {record["act"]: record for record in
            [boundaries.row(entry, "a persisted receipt",
                            schema.RECEIPT_COLUMNS)
             for entry in read_rows(store._connection, 'receipts', equal=(('stage_id', stage_id), ('episode', episode),), order=('act',)).fetchall()]}


def replaceable(entry):
    """Whether this stage owes a FRESH episode because its last one ended.

    Only an ending in the closed replaceable set answers yes. An episode that
    ended any other way is a stage that stopped, and it is projected as such
    rather than re-offered on this leaf's own authority.
    """
    if entry.get("manual_phase") or entry["episode"] is not None or not entry["history"]:
        return False
    return (entry["history"][-1]["ended_state"]
            in documents.REPLACEABLE_ENDINGS)


# 05R round 8: what the per-attempt boundary names (`<what> failed: <cause>`).
OBSERVING, REFRESHING = "observing this attempt", "the runtime read of this attempt"

# 06M: WHETHER THE PROJECTION BEING DERIVED IS ONE OF A SWEEP'S. Every
# observation a sweep makes -- whichever pass asks for it -- records its first
# fault through `unserved`; any other read (status) records nothing.
_SWEEPING = contextvars.ContextVar("baton_v12_sweeping", default=False)


@contextlib.contextmanager
def sweeping():
    held = _SWEEPING.set(True)
    try:
        yield
    finally:
        _SWEEPING.reset(held)


def _temp_space_failure(store, attempt_id):
    from . import temp_space_ledger
    try:
        return temp_space_ledger.failure_of(store, attempt_id)
    except ContractRefusal:
        return None  # an id no reservation was ever made under


def _temp_space_exits(store, attempt_id, observed):
    """05S: what ends an attempt whose verifier directory was missing or
    invalid, read for THE FAILURE THIS ATTEMPT RECORDED and no other (05S
    review r1): the exits journalled for exactly that refusal, or, when the
    start was already journalled, the one statement that no command does.

    Round 4 (T1): THIS READ HOLDS NO AUTHORITY, SO IT PRINTS NO COMMAND. The
    journal keeps the cancel and re-run pair, not whether it applies; a
    reader that can ask (`temp_space_exits_now`) puts the pair in."""
    from . import temp_space_ledger
    from ..worker_manager import temp_space
    recorded = observed.get("start_failure") or observed.get("preparation_failure") or {}
    message = (recorded.get("failure") or {}).get("message")
    if type(message) is not str:
        return None
    if observed.get("start_failure") and temp_space.VERIFIER_STARTED in message:
        return [exits.exit("none", None, temp_space.VERIFIER_STARTED)]
    try:
        held = temp_space_ledger.verifier_refusal_of(store, attempt_id, message)
    except ContractRefusal:
        return None
    return None if held is None else _exits_unevaluated(held)


def _exits_unevaluated(held):
    """One journalled verifier-directory refusal as a reader WITHOUT the
    Authority shows it: its commands withheld, the reason said, and the
    record's identity (`refusal`) for the reader that evaluates. A record
    that carries no command (none could name the instance) says so itself and
    is shown as it is: there is nothing to evaluate."""
    from ..worker_manager import temp_space
    if not any(one["command"] for one in held["exits"]):
        return [dict(one) for one in held["exits"]]
    return [dict(exits.exit("none", None, temp_space.EXITS_UNEVALUATED), refusal=held["refusal"])]


def temp_space_exits_now(document, store, authority):
    """05S round 4 (T1): THE COMMANDS OF EVERY VERIFIER-DIRECTORY REFUSAL IN
    `document`, EVALUATED BY THIS READ. A status read that holds the Authority
    asks `run_replacement.acceptance` -- the standing checks of `job
    replace-run` itself -- for each Run that carries withheld commands, and:

    - prints the journalled cancel and re-run pair when nothing refuses;
    - says that no supported command applies now, with that function's own
      sentences, when it refuses;
    - says that this read could not tell, with the cause, when the read
      failed (or `authority` is None: the Authority could not be opened);
    - round 5: says that the journalled commands could not be read again,
      with the cause, when THAT read failed.

    Neither failure leaves this function: each is the line of the one refusal
    it concerns, and the rest of status is read as it was.

    NOTHING IS KEPT. The answer is this read's and the next read asks again,
    so a Run that becomes replaceable shows its commands from then on, one
    that stops being (its Job was re-run) stops showing them, and a failed
    read is never remembered as a refusal. The document is not changed in
    place (it may be another reader's too)."""
    from . import account_pause, run_replacement, temp_space_ledger
    from ..worker_manager import temp_space
    answers = {}

    def answer(run):
        if run not in answers:
            try:
                if authority is None:
                    raise OSError("the Authority could not be read")
                work = account_pause.job_of_run(store, run)
                answers[run] = (temp_space.EXITS_REFUSED, ["Run " + str(run) + " names no Job in this store"] if work is None else
                                run_replacement.acceptance(store, authority, work_id=work, run=run)["refusals"])
            except Exception as failure:                    # noqa: BLE001 -- no answer is not a refusal
                answers[run] = (temp_space.EXITS_UNREAD, [getattr(failure, "message", None) or f"{type(failure).__name__}: {failure}"])
        return answers[run]

    def now(run, journalled):
        refusal = next((one.get("refusal") for one in journalled if isinstance(one, dict) and one.get("refusal")), None)
        try:
            held = None if refusal is None else temp_space_ledger.verifier_refusal(store, refusal)
        except Exception as failure:                        # noqa: BLE001 -- said in place; the rest of status is read
            # Round 5: THE JOURNALLED COMMANDS THEMSELVES COULD NOT BE READ
            # AGAIN. That is this refusal's line, with its cause, and no
            # command; nothing else in the document depends on it.
            return [exits.exit("none", None, temp_space.EXITS_UNREAD_JOURNAL + ": " + (
                getattr(failure, "message", None) or f"{type(failure).__name__}: {failure}") + ". " + temp_space.EXITS_AGAIN)]
        if held is None:
            return journalled
        said, why = answer(run)
        if not why:
            return held["exits"]
        return [exits.exit("none", None, said + ": " + "; and ".join(why) + ". " + temp_space.EXITS_AGAIN)]

    jobs, changed = [], False
    for job in document.get("jobs") or ():
        stages = [stage if not stage.get("temp_space_exits") else dict(stage, temp_space_exits=now(job["job_id"], stage["temp_space_exits"]))
                  for stage in job.get("stages") or ()]
        if any(fresh is not stage for fresh, stage in zip(stages, job.get("stages") or ())):
            job, changed = dict(job, stages=stages), True
        jobs.append(job)
    return dict(document, jobs=jobs) if changed else document


def unserved(store, attempt_id, what, fault, *, record=False):
    """05R round 8 (owner ruling 2026-12-17): THE ONE PER-ATTEMPT BOUNDARY.

    WHATEVER RAISES WHILE ONE ATTEMPT IS SERVED FAILS THAT ATTEMPT AND NO
    OTHER, whatever its class: a refusal, an `OSError` of a delivery or
    assignment read, a store error, a defect. The attempt fails with `<what>
    failed: <cause>`, as the terminal failure every reader already knows
    (05J's row, source `manager-unmeasurable`): status shows the cause with
    the ordinary exits, the serving read orders its container stopped, the
    gate refuses every further act of it, and every other attempt of the same
    tick is served as if nothing had happened.

    RECORDED ONCE, BY THE SWEEP (`record`; the first record stands). 06M: a
    projection records the first fault of every observation made inside a
    sweep (`sweeping`), whichever pass derived it; a read outside one
    (status) answers the same document and writes nothing.

    NOTHING IS CONTAINED THAT IS NOT RECORDED. Answers None for an attempt
    that holds no live temp-space reservation: there is no record to fail it
    on, so the fault stays the caller's to raise, as it always was."""
    from . import temp_space_ledger
    try:
        failed = temp_space_ledger.failure_of(store, attempt_id)
        if failed is not None or all(held != attempt_id for held, _ in temp_space_ledger.live(store._connection)):
            return failed
    except ContractRefusal:
        return None
    cause = getattr(fault, "message", None) or f"{type(fault).__name__}: {fault}"
    detail = f"{what} failed: {cause}"
    if record:
        return temp_space_ledger.fail(store, attempt_id, "manager-unmeasurable", detail, None)
    return temp_space_ledger.failure(attempt_id, "manager-unmeasurable", detail, None)


def observing(store, operations, attempt, job, *, writer=None):
    """06M: THE ONE BOUNDARY OF EVERY OBSERVATION A SWEEP MAKES, whichever pass
    asks it (the live episode, an earlier released dispatch, the launch
    pass's check for a recorded ending). Answers (the observation, None), or
    (None, the attempt's failure) when observing raised and THAT attempt --
    by its own id -- holds a reservation to fail it on (`unserved`); inside
    a sweep (`sweeping`) the first fault is recorded on `writer` (the store
    itself, where `store` is a snapshot), and any other read records
    nothing. A fault with nothing to record it on raises, as it always did."""
    try:
        return delegation.observation_of(operations, attempt, job), None
    except Exception as fault:                               # noqa: BLE001
        recording = (writer or store) if _SWEEPING.get() else None
        failure = unserved(recording or store, attempt["attempt_id"], OBSERVING, fault, record=recording is not None)
        if failure is None:
            raise
        return None, failure


def _temp_space_enforcement(store, attempt_id):
    from . import temp_space_ledger
    try:
        return temp_space_ledger.enforcement_of(store, attempt_id)
    except ContractRefusal:
        return None


def _temp_space_remainders(store, jobs):
    """05J round 8 (rule X): EVERY OPEN REMAINDER OF THE JOB STORE IS LISTED
    IN STATUS, whichever attempt left it. A stage's CURRENT attempt already
    carries its own (`temp_space_enforcement`). Every other one is added
    here, as `temp_space_enforcement["remainders"]`, each with its absolute
    manager-derived directory and current reason: an EARLIER attempt of a
    stage under that stage (`of: "earlier"`), and one no stage of this
    document owns -- a judgment's, an analysis's, another Job's -- under
    every stage that has not ended, or under the last stage when all have
    (`of: "other"`), so it is shown at least once whatever is selected.

    Round 9 (A7): A SELECTION WITH NO STAGE AT ALL STILL SHOWS THEM. The
    remainders attached to no selected stage are ANSWERED (the same
    `remaining()` documents), and `status` publishes them as its optional
    top-level `temp_space_remainders`; with a stage to carry each, the
    answer is empty and the document is what it was."""
    from . import temp_space_ledger
    stages = [stage for job in jobs for stage in job.get("stages") or ()]
    try:
        open_ = temp_space_ledger.remaining(store)
    except (ContractRefusal, KeyError, TypeError, ValueError):
        return []
    if not stages:
        return sorted(open_, key=lambda held: held["attempt_id"])
    current = {stage.get("attempt_id") for stage in stages}
    earlier = {episode.get("attempt_id"): stage for stage in stages
               for episode in stage.get("episodes") or () if isinstance(episode, dict)}
    running = [stage for stage in stages
               if stage.get("state") not in ("completed", "changes-requested", "exceptional", "cancelled")]
    for one in sorted(open_, key=lambda held: held["attempt_id"]):
        if one["attempt_id"] in current:
            continue
        owner = earlier.get(one["attempt_id"])
        for stage in ([owner] if owner is not None else running or stages[-1:]):
            held = dict(stage.get("temp_space_enforcement") or {"attempt_id": stage.get("attempt_id")})
            held["remainders"] = [*held.get("remainders", ()), dict(one, of="earlier" if owner is not None else "other")]
            stage["temp_space_enforcement"] = held
    return []


def _temp_space_unstarted(store):
    """05S (review r5 finding 3): EVERY REFUSED, NOT YET CARRIED RECOVERY OF A
    NEVER-STARTED ATTEMPT (`temp_space_ledger.unstarted`),
    for status's optional top-level `temp_space_unstarted`. Such an attempt
    -- a derived judgment, a failure analysis -- belongs to no stage, so it
    is published once, at the top, whatever is selected: a reservation a
    stage may be waiting on is never held without its cause being shown."""
    from . import temp_space_ledger
    try:
        return sorted(temp_space_ledger.unstarted(store), key=lambda held: held["attempt_id"])
    except (ContractRefusal, KeyError, TypeError, ValueError):
        return []


def _observed_state(entry):
    """One stage's state from evidence, before dependencies are considered.

    Returns `None` when nothing has happened to this stage's CURRENT episode
    yet, which is the only case where the gates decide between `blocked` and
    `queued`.

    NO LIVE EPISODE IS TWO DIFFERENT ANSWERS, and W73629 exists because they
    were one. A stage whose episode ended in a replaceable way owes a fresh
    one and is back where an unstarted stage is -- `None` here, so the gates
    decide. A stage whose episode ended any other way is over: an operator has
    to see that, so it is `exceptional` rather than a stage that will quietly
    be offered again.
    """
    stage = entry["stage"]
    receipts = entry["receipts"]
    observed = entry["observed"]
    if entry["episode"] is None:
        return None if replaceable(entry) else "exceptional"
    if (entry.get("managed_failure") or {}).get("settled"):
        return "exceptional"
    # A DURABLY REFUSED ACT IS THE FIRST ANSWER. Whatever else is true of the
    # stage, an act this control plane delegated and the manager refused for
    # good is a condition an operator has to see rather than a state to keep
    # sweeping past.
    if any(record["state"] == "refused" for record in receipts.values()):
        return "exceptional"
    # AND SO IS A START THIS MANAGER RECORDED AS FAILED. W76207: the runtime
    # axis alone could not say this. A failed start is journalled as the
    # manager's own act and reconciliation may ATTACH a runtime id afterwards,
    # so a projection reading only `runtime` reported a stage as `running` on
    # the strength of an identity its start never earned. The owner's record
    # decides, and it is read before the runtime is looked at rather than
    # after, so the attached identity never gets to answer first.
    # ...AND SO IS A PREPARATION THIS MANAGER RECORDED AS FAILED. Re-review
    # [P1]: the two are one answer to this projection and two facts to the
    # manager, which is why they are asked as two members and joined here. A
    # preparation that refused never reached an adapter, so it carries no
    # runtime the axis could have reported either.
    if observed.get("start_failure") is not None \
            or observed.get("preparation_failure") is not None:
        return "exceptional"
    # W126558: AND THEN AN INTEGRATION STAGE'S OWN OBSERVATION, before the
    # generic worker rules and after every named earlier failure guard.
    #
    # Review 2026-09-09T09:13Z [2] and [3]. This branch used to sit below
    # `_ending_owed`, the frozen output and the uncertain-runtime test, and
    # each of those three answered first about evidence that was never an
    # integration attempt's: a `held` document beside somebody's frozen output
    # projected `answering` and owed a conclude the pinned held outcome does
    # not, and a validated `completed` account projected `exceptional` after a
    # later uncertain refresh -- although a completed integration is
    # HISTORICAL evidence of the fixed assignment, and a mutable axis read
    # afterwards is not a fact about it.
    #
    # THE UNCERTAINTY HOLD IS NOT LOST, it is placed where OBSERVATION.md puts
    # it: on `unstarted`, `pending` and `answered`, inside `_integrating`,
    # where it suppresses the automatic act those three would otherwise earn.
    integrated = observed.get("integration")
    if type(integrated) is dict:
        # 05R: AN INTEGRATION ATTEMPT THE MANAGER RECORDED OVER ITS TEMP SPACE
        # HAS STOPPED TOO, and owes no automatic act: without this an apply
        # whose container the manager stopped reads `answering` for ever and
        # every sweep asks for a conclusion the temp-space gate refuses. An
        # account already `completed` or `held` is the document's own answer
        # and is not unmade by a later reading.
        if integrated.get("state") not in ("completed", "held") and entry.get("temp_space_failure") is not None:
            return "exceptional"
        return _integrating(integrated, observed.get("runtime"))
    # 05J: AN ATTEMPT THE MANAGER RECORDED OVER ITS TEMP SPACE HAS STOPPED,
    # and it is read before the ending: an answered terminal beside the
    # terminal capacity row owes no successful ending (the gate in the
    # worker composition refuses it), so it must not project `answering`.
    if entry.get("temp_space_failure") is not None:
        return "exceptional"
    # W81857 review 2026-09-04T03-43-45Z [P1]: THE ENDING IS OWED UNTIL ITS
    # LAST SUBSTEP IS SETTLED, AND A FROZEN OUTPUT IS NOT THAT SUBSTEP.
    #
    # This used to give any frozen output precedence, and `EXCHANGE_OWED` asks
    # `conclude` only for `answering` -- so a process death after
    # `request_freeze` and before intake, retention, the Authority pass and
    # cleanup left durable frozen output that every later sweep read as
    # `completed`. The remaining owed acts were never replayed: the Work was
    # reported finished while its assignment was still live and its result had
    # never reached the review Route.
    #
    # The freeze is the THIRD of seven steps. What says the ending finished is
    # the manager's own cleanup axis, which `authorize_cleanup` is the last
    # step to move, so an answered exchange keeps owing `conclude` until that
    # axis is terminal however much of the middle already committed.
    if entry.get("cancelled_hold"):
        # 02S: the Job's cancellation retired this held ending's runtime,
        # cleanup and reservation; nothing is owed and nothing completed.
        # Owner rule: an owner act never reads as `exceptional`.
        return "cancelled"
    if _ending_owed(entry):
        return "answering"
    # W385331: AND THEN WHETHER THIS EPISODE YIELDED, ASKED BEFORE THE FROZEN
    # OUTPUT IS READ AT ALL.
    #
    # THE POSITION IS THE WHOLE OF THE CORRECTION IT PREVENTS. The branch
    # below reads a `completed` frozen disposition as the stage state
    # `completed`, and `gates_of` opens a dependent's gate on exactly that --
    # so a completed INVOCATION that asked a question would satisfy its
    # dependent's dependency and project the stage as finished. A yield is a
    # completed invocation and an UNFINISHED stage, and those are two facts.
    #
    # AFTER `_ending_owed` BECAUSE THE ENDING STILL HAS TO FINISH. The yield
    # record is committed by the composed ending, and until that ending
    # settles its obligation the stage owes its `conclude` exactly as any
    # other answered attempt does -- the question does not excuse the ending.
    #
    # AND IT IS A FACT ABOUT A COMMITTED RECORD, not about a frozen
    # disposition: `handoff` is this store's own journalled yield, so a stage
    # that merely froze a handoff output without the host committing the
    # message is NOT in this state, and its ending is still owed.
    if entry.get("handoff") is not None and entry.get("continuation") is None:
        return native_handoffs.AWAITING_STATE
    # AND WHETHER THIS REVIEW EPISODE ENDED IN A REPLY. Same position and
    # same reason: the reviewer's invocation completed and the stage is not
    # a completed review, so its dependent's gate must not open on it.
    if entry.get("answer") is not None:
        return native_handoffs.ANSWERED_STATE
    settled = (entry.get("ending") or {}).get("settlement")
    if settled is not None and settled.get("evidence", {}).get("outcome") == "managed-verification-failed":
        return "exceptional"
    from .review_driver import UNCERTAIN_OUTCOME
    if settled is not None and settled.get("evidence", {}).get("outcome") == UNCERTAIN_OUTCOME:
        # 09V: an uncertain review's ATTEMPT settled (runtime ceased and cleaned, allocation released) and the
        # STAGE has no verdict: held for the owner, never `completed`, so no dependency gate opens on it.
        return native_handoffs.ANSWERED_STATE
    if settled is not None and settled.get("evidence", {}).get("outcome") == "cancelled" \
            and entry.get("cancellation") is not None:
        # 02S owner rule: an ending the Job's cancellation retired is
        # `cancelled`, never `exceptional`.
        return "cancelled"
    frozen = observed.get("output")
    if type(frozen) is dict:
        disposition = frozen.get("disposition")
        if disposition == "plan-rejected":
            return "changes-requested" if entry.get("review_stage") else "exceptional"
        if disposition in _DISPOSITIONS:
            return _DISPOSITIONS[disposition]
        # A disposition this build does not recognise is not read as the least
        # alarming one. The manager's vocabulary is closed, so an unknown
        # member means this build and that store disagree about what a
        # disposition is.
        return "exceptional"
    if observed.get("claimed_by") is not None or "claim" in receipts:
        runtime = observed.get("runtime")
        if type(runtime) is dict \
                and runtime.get("execution_runtime") == "uncertain":
            return "exceptional"
        if type(runtime) is dict and runtime.get("runtime_id") is not None:
            return _conversing(entry)
        return "claimed"
    if "admit" in receipts:
        return "offered"
    return None


# W126558: WHAT AN INTEGRATION STAGE'S OWN OBSERVATION MEANS.
#
# `work/records/2026/09/finding-v12-composed-ending-consumer/findings/
# finding-integration-stage-observation/OBSERVATION.md` revision 1.
#
# AN INTEGRATION ATTEMPT WRITES NO EXCHANGE AND FREEZES NO OUTPUT, so every
# member `_conversing` and the frozen-output branch read is honestly absent for
# it -- and absence there is `starting`, which selects `dispatch`, which is a
# worker exchange act nothing on this path can perform. The stage sat at
# `starting` forever and the sweep asked for a dispatch nobody could answer.
_INTEGRATION_STATES = {"pending": "integrating", "answered": "answering",
                       "completed": "completed", "held": "exceptional"}

# WHICH RUNTIME AXIS VALUES EACH OBSERVATION IS CONSISTENT WITH. A pending or
# answered integration names a runtime this manager started; a document that
# reports one without an attached identity is describing a stage that cannot
# be in the state it claims, and it fails closed rather than being projected.
_INTEGRATION_QUIET = ("quiescent", "destroyed")


def _integrating(integrated, runtime):
    """One stage's state from its own integration observation.

    `unstarted` IS THE ONE THAT MUST AGREE WITH THE RUNTIME. It says the
    launch is still owed, so a runtime this manager has already started
    contradicts it -- and a contradiction between a supplied document and this
    manager's own axis is not something to resolve in the document's favour.

    `pending` SPLITS ON THE AXIS rather than on the document. A running
    integration is `integrating` and owes nothing but the ordinary refresh; a
    quiescent or destroyed one is `answering`, so `conclude` reaches the
    driver and the driver decides what a missing or lost result means. That
    decision is not this projection's to make.

    `answered` IS `answering` WHATEVER THE RUNTIME IS DOING, deliberately.
    Concluding changes no Job state by itself: it delegates to the driver,
    which keeps its own quiescence checks and may answer that the runtime is
    still running. The next observation is what proves the result.

    AND `completed` IS NOT SOMETHING THIS PROJECTION EARNS. It is reported
    because the consumer proved the committed account behind it; what is owned
    here is that a document saying so is shaped, bound and consistent.
    """
    state = integrated["state"]
    # COMPLETED AND HELD ARE ANSWERED FIRST AND FROM THE DOCUMENT ALONE.
    # A completed account is historical evidence about the fixed assignment,
    # proved by the consumer before it was written; a later runtime reading
    # cannot unmake it, and `held` owes no act whatever the axis says. Neither
    # earns an automatic act, so neither needs the uncertainty hold below.
    if state in ("completed", "held"):
        return _INTEGRATION_STATES[state]
    axis = runtime.get("execution_runtime") if type(runtime) is dict else None
    attached = type(runtime) is dict and runtime.get("runtime_id") is not None
    # AND THE THREE THAT DO EARN ONE ARE HELD BY AN UNCERTAIN RUNTIME. This is
    # where OBSERVATION.md puts that suppression, and it is the only place it
    # belongs: an uncertain container is not grounds for concluding, and it is
    # not evidence against something already proved.
    if axis == "uncertain":
        return "exceptional"
    if state == "unstarted":
        if attached or (axis is not None and axis != "not-started"):
            return "exceptional"
        return "claimed"
    if not attached:
        return "exceptional"
    if state == "pending":
        return ("answering" if axis in _INTEGRATION_QUIET else "integrating")
    return _INTEGRATION_STATES[state]


# W81857: WHAT AN ATTACHED RUNTIME ACTUALLY MEANS, keyed by the exchange this
# manager can read rather than by the identity it was handed.
#
# The left column is the file exchange's own closed vocabulary and the right is
# this leaf's. `working` becomes the stage-specific active word because the
# worker has published its pre-dispatch receipt, which is the first moment
# anything durable says a provider turn was begun. Everything before that is a
# container that is up.
_EXCHANGE_STATES = {"not-requested": "starting", "waiting": "waiting",
                    "working": None, "answered": "answering",
                    "faulted": "exceptional", "lost": "exceptional",
                    "unreadable": "exceptional"}

# W81857 review [P1]: AND THE RUNTIME AXIS DECIDES WHETHER THE EXCHANGE STATE
# IS STILL TRUE.
#
# `working` says the worker published its pre-dispatch receipt. It does not say
# the worker is still there, and it cannot: a receipt is durable and a process
# is not. A container that died mid-turn keeps a receipt and never publishes a
# terminal, so reading `working` alone recreated the exact defect this Work
# exists to remove -- silence interpreted as progress, one layer down.
#
# So the active word requires BOTH: a receipt, and a runtime this manager
# observes as actually running. Every other axis value with a receipt and no
# terminal is the pinned incomplete/lost outcome -- reported, contained, and
# authorizing no replay, because only a named recovery act with positive
# evidence may turn it into an ending.
_LIVE = "running"

# Which axis values still permit each pre-answer exchange state. An answered
# terminal is deliberately absent from this table: the ending quiesces the
# runtime on purpose, so `answering` is the one state whose correctness does
# not depend on the container still being up.
_REQUIRES_LIVE_RUNTIME = ("not-requested", "waiting", "working")


def _dispatch_fenced(attempt, observed):
    """REC-10: exact cessation or committed intent fences dispatch, not capacity."""
    runtime = observed.get("runtime") or {}
    if runtime.get("attempt_id") != attempt["attempt_id"] or runtime.get("runtime_id") is None:
        return False
    if runtime.get("execution_runtime") in ("quiescent", "destroyed", "absent"):
        return True
    removal = observed.get("removal") or {}
    return (removal.get("attempt_id") == attempt["attempt_id"]
            and removal.get("runtime_id") == runtime["runtime_id"])


def _conversing(entry):
    """Which state a claimed stage with an ATTACHED RUNTIME is actually in.

    THE DEFECT THIS FUNCTION IS, spelled out because the one-line version it
    replaced looked correct for a month. `_observed_state` mapped an attached
    runtime identity straight onto the stage-specific running word, so a
    container that started, read no command, spawned no provider and idled at
    zero CPU was projected `running` -- and elapsed time and process health
    cannot tell that apart from useful execution. A projection whose most
    reassuring answer is also its default is not reporting anything.

    ABSENCE IS `starting`, NOT AN INFERRED FAILURE AND NOT AN INFERRED
    SUCCESS. A control plane holding no exchange read has not looked; a
    deployment that composes no exchange has nothing to look at. Both are
    honestly "the container is up and this control plane cannot see a turn in
    it", and neither is grounds for reporting work in progress or for reporting
    that something went wrong.

    AN UNKNOWN EXCHANGE STATE IS `exceptional` rather than the least alarming
    member of the set. The exchange's vocabulary is closed, so a value outside
    it means this build and that reader disagree about what a state is.

    AND THE TWO AXES ARE READ TOGETHER. Review [P1]: a quiescent or destroyed
    runtime with a receipt and no terminal was projected as the active word,
    because only `uncertain` was treated as exceptional and everything else was
    handed to the exchange mapping alone. A worker that died mid-turn is not
    working, whatever its durable receipt says.
    """
    found = entry["observed"].get("exchange")
    if _dispatch_fenced(entry["attempt"], entry["observed"]):
        return "exceptional"
    if type(found) is not dict:
        return "starting"
    state = found.get("state")
    held = _EXCHANGE_STATES.get(state, "exceptional")
    if state in _REQUIRES_LIVE_RUNTIME:
        runtime = entry["observed"].get("runtime")
        alive = (type(runtime) is dict
                 and runtime.get("execution_runtime") == _LIVE)
        if not alive:
            # INCOMPLETE, AND REPORTED AS SUCH. The turn may have been begun
            # and cannot still be running; nothing here decides whether it was
            # lost, because deciding that is a recovery act with its own
            # positive evidence and its own record.
            return "exceptional"
    # A stage whose frozen records cannot be read has no kind to run by: reported exceptional, never guessed.
    return _RUNNING.get(entry.get("stage_kind") or entry["stage"]["kind"], "exceptional") if held is None else held


# The cleanup axis values that mean the ending REACHED ITS LAST STEP. Anything
# else -- `pending`, `blocked-on-intake` -- is an ending that has not finished,
# whatever committed before it.
_CLEANUP_SETTLED = ("complete", "retained", "failed")


def _ending_owed(entry):
    """Whether a worker's ending still has owed steps, from CANONICAL state.

    LEVEL-TRIGGERED FROM THE LAST SUBSTEP'S OWN AXIS, which is what makes every
    crash boundary in the middle of the ending replayable. The ordered owners
    each journal their own act, so asking again after a partial ending replays
    what committed and performs what did not; what this decides is only whether
    to ask.

    IT TAKES PRECEDENCE OVER THE FROZEN OUTPUT because the freeze is the third
    of seven steps. A stage whose output is frozen and whose assignment has not
    been passed is not `completed`, and reporting it as such is how a result
    that never reached review looked finished.

    W81857 review 2026-09-04T07-00-54Z [P1]: AND IT NO LONGER DEPENDS ON THE
    EXCHANGE BEING READABLE. This used to require an exchange whose state was
    `answered`, which the read-only `job_manager status` surface never has --
    it is given no deployment factory and honestly reports `exchange: null`.
    So the very same durable state that a serving manager called `answering`
    read back as `completed` there, which is the freeze-window defect wearing
    the one disguise the pass-2 correction did not cover: a reader that cannot
    see the exchange was inventing the end of an ending it could not see.
    `exchange: null` says nobody looked; it does not make a false terminal
    state truthful, and a dependent gate must not open on one.

    THE FROZEN OUTPUT IS THE MANAGER'S OWN EVIDENCE THAT A WORKER ANSWERED,
    which is what makes the exchange unnecessary here. Nothing but the ending
    freezes an output, so a frozen result with an unsettled cleanup axis is an
    ending in progress however the reader learned about it -- and both facts
    are the Worker Manager's own, available to every reader that holds its
    control store.

    THE CLEANUP AXIS IS ASKED FIRST, so a settled ending is settled for every
    reader and the answer does not depend on which evidence happened to be
    available.

    W119733: AND A REGISTERED COMPOSED ENDING IS ASKED BEFORE THAT AXIS,
    because the axis is not the last step of one. `authorize_cleanup` is the
    SECOND-TO-LAST act of a composed ending -- the gate discharge and the
    routing that follow it are separate owners' acts -- so a cleanup that
    settled says only that the runtime is gone. A stage whose obligation this
    store registered and never settled is still owed however terminal that
    axis is, and however little of the exchange a reader can see: `exchange:
    null` and `cleanup: retained` together are exactly what a crashed composed
    ending looks like, and reporting it `completed` is what left a Work
    blocked at a gate nobody was going to discharge.

    AN UNREGISTERED STAGE IS UNAFFECTED. A generic ending registers no
    obligation, so the rules below decide it exactly as they did; nothing here
    invents an obligation for a deployment that composes none. And a SETTLED
    obligation does not answer for the axis either -- it falls through to the
    same rules, so a settlement can never make an unfinished cleanup look done.
    """
    registered = entry.get("ending")
    if registered is not None and registered["settlement"] is None:
        return True
    observed = entry["observed"]
    runtime = observed.get("runtime")
    cleanup = runtime.get("cleanup") if type(runtime) is dict else None
    if cleanup in _CLEANUP_SETTLED:
        return False
    found = observed.get("exchange")
    if type(found) is dict and found.get("state") == "answered":
        return True
    return type(observed.get("output")) is dict


def materialized(store, stages=None, *, job_ids=None, holders=()):
    """Every JOB-OWNED row a derivation composes, read at ONE moment.

    W319114. WHY THIS IS A SEPARATE FUNCTION AND WHY IT TAKES NO
    `operations`. The projection joins eight of this store's tables and then
    one other store's observations, and it used to read all nine in
    autocommit statements one after another -- so a concurrent writer could
    commit between any two of them and the composed answer described a state
    the store never held. The measured defect is `status`: `stage_states` read
    the stage rows, a public `submit` committed a new Job, and the Job and
    stage rows read afterwards named a stage the projection had no entry for,
    which raised `KeyError`. The same seam mixes an episode read before an
    advancement with the receipts, ending, deferral and allocation of the
    episode that replaced it.

    SO THE JOB-OWNED HALF IS TAKEN UNDER ONE READ VIEW and the external half
    is not taken here at all. The absent `operations` parameter is the
    enforcement: DB-1 forbids external I/O under a transaction and DB-4
    forbids calling another store while retaining this one's, and a function
    that has no handle on the Worker Manager cannot reach it however it is
    edited later. `stage_states` acquires the observations AFTER this returns.

    The store boundary loads raw records with bounded set queries. Owner
    readers then validate those detached records without SQL, filesystem,
    engine or external callbacks. The validation rules are the same rules
    used by live transactional readers.

    AN EARLIER COHERENT MOMENT IS NOT AN OMISSION. A submission that commits
    after this view is taken is absent from it WHOLE -- its Job, its stages
    and its episodes together -- and the document it is absent from carries
    the instant it was observed. What is excluded is a Job reported without
    its stages, a stage reported without its Job, or an episode reported
    beside another episode's receipts.

    `stages` is the caller's own row set, unchanged in meaning. Selected
    Jobs include their execution phases; related ancestors are available for
    provenance but do not appear as additional rendered Jobs.
    """
    from .integration_capacity import failed_integration_of
    from .publication_execution import execution_gate as publication_gate
    from .retained_recovery import execution_gate
    from . import same_job_recovery

    from . import verification_profiles, creation, project_views, manual, main_thread, owner_phase_start, start_withdrawal, owner_settlement, job_archive, manual_takeover, owner_closure, work_dependencies, successful_done
    from . import correction_hold
    from . import projection_cache
    from .read_snapshot import load
    # 02T: AN UNCHANGED STORE ANSWERS THE RETAINED SNAPSHOT. The mark is read
    # BEFORE the derivation so a concurrent commit can only over-invalidate.
    # The retained entry holds only store-event-determined members; the
    # clock-derived control evaluations are computed on every read, hit or
    # miss (owner ruling 2026-12-14).
    held = projection_cache.cached_snapshot(store, stages, job_ids)
    if held is not None:
        return held
    mark = projection_cache.snapshot_mark(store, stages, job_ids)
    source = store
    store = load(store, job_ids, holders) if holders else load(store, job_ids)
    with store.read_snapshot():
        now = store._now()
        manual_jobs = manual.snapshot_in(store._connection, now)
        selections = {phase["execution_job_id"]: dict(job_id=job["job_id"], phase=phase["phase"], state=phase["state"],
                                                     expired=job["budget"]["expired"], timing=job["budget"]["timing"])
                      for job in manual_jobs for phase in job["phases"]}
        rows = stages if stages is not None else submission.stage_rows(store)
        jobs = submission.job_rows(store)
        owned = {}
        pool = scheduler.active_pool_document(store)
        settlements = owner_settlement.cessation_proofs(store)
        # 02S: HELD endings a committed cancellation retired are not owed.
        cancelled_holds = {key for key, act in ending.superseded_holds(store).items()
                           if act.startswith("job.cancel:")}
        for stage in rows:
            stage_id = stage["stage_id"]
            # NOTHING CANONICAL IS READ FOR A STAGE THAT HAS NO LIVE EPISODE,
            # and that is not an optimization. Its identities belong to an
            # attempt that is over; asking the manager about them would answer
            # with the ended offer's own facts and project a finished attempt
            # as this stage's current one.
            live = episodes.live_of(store, stage_id)
            allocation = scheduler.allocation_of(store, live["attempt_id"]) if live is not None else None
            stage = scheduler.effective_stage(stage, pool, allocation)
            reserved = scheduler.allocation_rows(store, stage_id)
            starts = owner_phase_start.selections(store, stage["job_id"])
            roles = _review_roles(store, stage)
            owned[stage_id] = {
                "takeover_allowed": manual_takeover.allowed(store, stage["job_id"], live["attempt_id"] if live else None),
                "manual_takeover": manual_takeover.receipt_of(store, stage["job_id"]),
                "owner_start_pending": owner_phase_start.pending(store, stage["job_id"]),
                "settlement": settlements.get(live["attempt_id"]) if live else None,
                "cancelled_hold": bool(live) and (stage_id, live["episode"]) in cancelled_holds,
                "owner_start_history": start_withdrawal.views(store, stage["job_id"]),
                "owner_starts": starts,
                # 084C4: the Job's frozen stage records for an adopting owner start, and the lookup's refusal
                # when they cannot be read (kept for the closed gate's state).
                **dict(zip(("frozen_stages", "frozen_stages_refusal"), _adopting_stages(store, stage["job_id"], starts))),
                "stage": stage, "episode": live, "manual_phase": selections.get(stage["job_id"]),
                # 084B3: whether this stage is a review by its frozen kind, the one predicate a response
                # dependency reads (`native_handoffs.response_satisfies_dependency`); 084B2c: and whether it is the
                # Job's delivery review, the one answer READY is read from (`job["delivery_review"]`).
                **roles,
                "recovery_gate": execution_gate(store, stage["job_id"]),
                "same_job_recovery": same_job_recovery.current(store, stage["job_id"]),
                # W385695 / DESIGN REC-9: AND THE PUBLICATION RECOVERY'S OWN
                # GATE, beside REC-8's rather than folded into it. The two
                # close on different facts -- that one on a validated retained
                # candidate handoff, this one on attributable publication
                # custody -- and one member that could mean either would be a
                # reader guessing which recovery it is looking at. Both answer
                # `None` for an ordinary Job, which is what makes composing
                # them cost an ordinary stage nothing.
                # SCOPED TO THE STAGE, because a publication recovery Job
                # carries two of them: the gate is the REVIEW stage's, and a
                # gate that also answered for the publication stage would
                # hold that stage shut behind a handoff only it can produce.
                "publication_gate": publication_gate(store, stage["job_id"],
                                                     stage_id),
                "attempt": (episodes.attempting(stage, live)
                            if live is not None else None),
                "history": episodes.episodes_of(store, stage_id),
                # THE JOB THIS STAGE NAMES, read here rather than beside the
                # observation it is handed to. It is a row of this store, so
                # it belongs in this store's one read view; reading it later
                # is how a stage could be described against a Job another
                # moment held.
                "job": submission.job_of(store, stage["job_id"]),
                # W197661: AND NULL FOR A STAGE WITH NO LIVE EPISODE, on the
                # same rule the receipts beneath follow -- a deferral belongs
                # to the episode that owed the act, and a stage between an
                # ending and its replacement owes nothing.
                # ASKED WHETHER OR NOT THERE IS A LIVE EPISODE, because an
                # unfinished ending outlives the attempt that owed it -- and
                # the earlier note here saying it is null without a live
                # episode is superseded by exactly that.
                #
                # `_settled_acts` is what tells an outstanding reason from a
                # retained one; see `deferral_of`.
                "released_attempts": {one["attempt_id"] for one in episodes.episodes_of(store, stage_id)
                                      if (scheduler.allocation_of(store, one["attempt_id"]) or {}).get("allocation_state") == "released"},
                "deferral": deferral_of(store, stage_id,
                                        _settled_acts(store, stage_id, live)),
                "receipts": (receipts_of(store, stage_id, live["episode"])
                             if live is not None else {}),
                # W119733: THE OBLIGATION THIS STORE REGISTERED FOR THE LIVE
                # EPISODE, and `None` for a stage that registered none. It is
                # read here with the rest so `_ending_owed` decides from one
                # moment's state, and it is read for the LIVE episode only --
                # a prior episode's unsettled obligation is a stage that has
                # moved on, and answering for it here would project a finished
                # attempt as this stage's current one. Resuming those is the
                # sweep's own pass.
                # THE READER IS GIVEN NOTHING AND PROVES EVERYTHING. Review
                # 2026-09-08T16-00-28Z [P2]: this handed down the stage row it
                # already held, and a public reader that accepts a row cannot
                # tell a pass that read it from a caller that invented one.
                # The saving was one row lookup per stage; the cost was that
                # the ownership proof depended on who was asking.
                "ending": (ending.ending_of(store, stage_id, live["episode"])
                           if live is not None else None),
                # W385331: WHAT THIS EPISODE DECLARED IF IT YIELDED, and what
                # has been done about it, read in the SAME view as the episode
                # that owns them. Both are this store's own journalled records,
                # and both are read for the LIVE episode only -- a prior
                # episode's yield is a stage that has moved on, and answering
                # for it here would project a finished attempt as this stage's
                # current one, which is the rule the `ending` member above
                # follows for its own obligation.
                "handoff": (
                    native_handoffs.yield_of(store, stage_id, live["episode"])
                    if live is not None else None),
                "continuation": (
                    native_handoffs.continuation_of(store, stage_id,
                                                    live["episode"])
                    if live is not None else None),
                "answer": (
                    native_handoffs.answer_of(store, stage_id, live["episode"])
                    if live is not None and roles["review_stage"] else None),
                "managed_failure": (
                    failed_integration_of(store, stage_id, live["episode"])
                    if live is not None and stage["kind"] == "integration"
                    else None),
                # 05J: the manager's terminal temp-space (capacity) failure
                # of the live attempt, from the Job store alone.
                "temp_space_failure": (_temp_space_failure(store, live["attempt_id"])
                                       if live is not None else None),
                # THE ALLOCATION AXIS, IN THE SAME VIEW AS THE EPISODE THAT
                # OWNS IT. `_stage_status` used to read these after the
                # projection had been composed, which is how a status could
                # name one episode's attempt beside a reservation made for
                # the next one.
                "allocation_refusal": (
                    scheduler.allocation_refusal_of(store, live["attempt_id"])
                    if live is not None else None),
                "allocations": reserved,
                "allocation": allocation,
                # 05C (SCH-3b): the configured identity of the allocated worker.
                "worker_identity": scheduler.worker_identity_of(store, allocation),
                # 083: the worker that last served the phase (its latest
                # allocation, also after that attempt ended), so a review
                # stays attributed while an implementation correction runs.
                "served_by": scheduler.worker_identity_of(store, allocation or (reserved[-1] if reserved else None)),
                # 05C (SCH-3c): the allocated attempt's cost tier and why.
                "attempt_tier": (cost_tier.attempt_view(store, allocation["assignment_id"])
                                 if allocation and allocation.get("assignment_id") else None),
                "attempt_tiers": _attempt_tiers(store, reserved, allocation),
                "successful_done": successful_done.receipt_of(store, stage["job_id"]),
                # Job 054: THE RUN'S HOLD FOR THE OWNER, journal-derived, so
                # it closes every stage of the Run in the same read view.
                "correction_hold": correction_hold.current(store, stage["job_id"]),
                "design_gate": _design_gate(store, stage)}
        # THE JOBS AND THEIR STAGES, GROUPED FROM THE ONE ROW SET the states
        # are derived from. `stages_of` would be a second read at a second
        # moment, and that second moment is the defect: `stage_rows` orders by
        # (job_id, ordinal) and `stages_of` by ordinal, so grouping here is
        # the same answer taken from the view that already decided.
        grouped = {job["job_id"]: [] for job in jobs}
        for stage in rows:
            grouped.setdefault(stage["job_id"], []).append(stage)
        snapshot = {"store": store, "closures": {job["job_id"]: owner_closure.receipt_in(store._connection, job["job_id"]) for job in jobs},
                "takeovers": {job["job_id"]: manual_takeover.receipt_of(store, job["job_id"]) for job in jobs},
                "archives": job_archive.states(store), "legacy_archives": job_archive.legacy_states(store), "jobs": jobs, "stages": rows, "owned": owned, "manual_jobs": manual_jobs,
                "project_bindings": {job["job_id"]: project_views.binding(store, job["job_id"]) for job in jobs},
                "verification_profiles": {job["job_id"]: verification_profiles.for_job(store, job["job_id"]) or {"state": "legacy-unselected"} for job in jobs},
                "display_names": {job["job_id"]: creation.display_name_of(store, job["job_id"]) for job in jobs},
                "verifications": {job["job_id"]: _verification(store, job["job_id"]) for job in jobs},
                "stages_by_job": grouped,
                "owner_decisions": {job["job_id"]: _decision_records(store, job["job_id"]) for job in jobs},
                "owner_questions": {job["job_id"]: main_thread.outstanding(store, job["job_id"]) for job in jobs},
                # W383215: THE FENCES, IN THE SAME READ VIEW as the episodes
                # they retire, so a stage is never derived beside a request
                # another moment held.
                # W383217: THE FENCE IS EITHER RECORD -- the explicit
                # request or the deadline expiry, whichever triggered first
                # -- and every derivation below reads it as one thing.
                "cancellations": cancellation.fences_of(store),
                "cancellation_targets": cancellation.targets_of(store),
                "job_origins": {job["job_id"]: job_control.job_origin_in(store._connection, job["job_id"]) for job in jobs},
                "limits": {job["job_id"]: submission.execution_limits_of(
                    store, job["job_id"]) for job in jobs}}
        projection_cache.retain_snapshot(source, mark, snapshot)
        # W383217 / 02T (owner ruling 2026-12-14): EACH CONTROLLED JOB'S
        # EVALUATION -- origins are rows above; deadlines reached, the
        # trusted-clock timing and rollback evaluation are CLOCK-DERIVED, so
        # they are computed at every read, against this same read view, and
        # travel only on the returned copy. The retained entry holds no
        # clock-derived value, and the trusted-clock watermark is read from
        # `source` -- the live store -- on this and every later read.
        return dict(snapshot, controls=projection_cache.evaluated_controls(
            snapshot, now, source),
            work_dependency_gates=projection_cache.dependency_gates(snapshot))


def _dependency_gate(snapshot, store, job_id):
    """02T: this Job's Work-dependency gate from the read's one per-Job set;
    a snapshot composed without it (a caller's own) derives it here."""
    gates = snapshot.get("work_dependency_gates")
    if gates is not None and job_id in gates:
        return gates[job_id]
    from . import work_dependencies
    return work_dependencies.gate(store, job_id)


def _observing_outside_a_boundary(store, what):
    """Refuse a derivation that would OBSERVE under this store's transaction.

    W319114 (correction). THE HOLE THE FIRST PASS LEFT. `materialized` takes
    one read view and releases it, so the two-phase shape holds for a caller
    that owns no transaction of its own. A caller that ALREADY holds one is
    the case `read_snapshot` deliberately does not touch -- SQLite has no
    nested transactions and ending somebody else's boundary would commit or
    discard their decision -- so the view it yields is theirs and is STILL
    OPEN when `materialized` returns. The loop below then asked the Worker
    Manager for an observation per live stage with this store's transaction
    held, which is exactly what DB-1 forbids and, because the observation is
    another store's, what DB-4 forbids as well. Reachable with no raw SQL:

        with store.read_snapshot():
            projection.status(store, operations, observed_at=NOW)

    SO THE DERIVATION REFUSES, AND REFUSES FIRST. The answer is not to end
    the caller's boundary and not to observe under it; both of those are the
    defect wearing different clothes. It is to say, before anything external
    is attempted, that this composition cannot be made from inside a
    transaction -- the caller is holding the one thing that makes it illegal,
    and only the caller can release it.

    BEFORE, NOT AFTER, AND UNCONDITIONALLY. The check is the first statement
    of each observing entry point rather than a test inside the per-stage
    loop, so an empty store refuses identically to a populated one and no
    partial set of observations is ever acquired. `refused`/`precondition` is
    §9's pair for a caller-side condition that was never met: nothing was
    read from the other store, nothing was changed, and asking again after
    the boundary is released succeeds.

    `materialized` ITSELF IS STILL LEGITIMATE HERE and is deliberately not
    guarded. It reads only this store's own rows and takes no `operations`
    handle, which is precisely what DB-1 permits inside a transaction.
    """
    if not store.holds_transaction():
        return
    raise ContractRefusal(
        "refused", "precondition",
        f"{what} was asked of the Job store while the caller still holds "
        f"that store's own transaction (handle "
        f"{name_value(store.incarnation)}); composing it reads the Worker "
        f"Manager's canonical observation of every live stage, and DB-1 "
        f"forbids external I/O while a transaction is held, as DB-4 forbids "
        f"calling another store while retaining this one's. Leave "
        f"the `read_snapshot` block -- or commit or roll back the "
        f"transaction you began -- and ask again; to read only this store's "
        f"own rows from inside your boundary, use "
        f"`projection.materialized`, which takes no operations handle. No "
        f"observation was attempted, nothing was changed, and your "
        f"transaction is untouched and still open")


def stage_states(store, operations, stages=None, snapshot=None):
    """Every stage's state and its canonical observation, in one pass.

    The observation is kept beside the state because the status document
    reports both and re-reading the manager a second time would be two
    moments -- a caller comparing one against the other would be comparing a
    stage with itself at two times.

    THE CANONICAL BINDING IS PROVED AS THE OBSERVATION IS ACQUIRED, and this
    is the one pass that makes that true everywhere: the sweep's adoption, the
    derivation of what is owed and the status document all come through here.
    So a control store holding somebody else's offer under this stage's derived
    identity refuses -- it is not adopted as a receipt, and it is not projected
    beside this store's Job either.

    IT IS ONE CALL, NOT TWO, and re-review [P1, 2026-09-03] is why. This pass
    used to prove the offer and then ask for the observation, which read the
    claim, the runtime and the frozen result under a derived ATTEMPT id the
    proof had said nothing about -- so another Job store's offer holding that
    attempt's claim was projected here as this Job's. `observation_of` acquires
    and binds in one operation, and there is no unqualified attempt read left
    for this pass to make.

    AND THE TWO HALVES ARE TAKEN IN TWO PHASES, which is W319114's effect
    here. Every row this store owns comes from `materialized` -- ONE read view
    of this database, already released by the time the loop below runs -- and
    the canonical observations are acquired afterwards, outside it. So a
    concurrent `submit` or correction can no longer commit between two of this
    pass's reads, and no observation, failed or otherwise, is ever attempted
    while this store holds a transaction.

    AND A CALLER THAT ALREADY HELD ONE IS REFUSED RATHER THAN SERVED. Two
    phases are only two phases when the first one's boundary was this pass's
    to release; inside a caller's own `read_snapshot` it is not, and the loop
    below would observe under it. `_observing_outside_a_boundary` says so
    before the materialization, which is where that correction lives.

    `snapshot` lets a caller that needs
    MORE of that same view -- `status` needs the Job rows and the ceilings --
    take it once and derive everything from it rather than taking a second.
    """
    # W319114 (correction): BEFORE THE MATERIALIZATION AND BEFORE EVERY
    # OBSERVATION. A caller that holds this store's own transaction gets a
    # refusal rather than three external reads taken under it; see
    # `_observing_outside_a_boundary`.
    from . import publication_recovery

    _observing_outside_a_boundary(store, "a stage-state derivation")
    snapshot = (snapshot if snapshot is not None
                else materialized(store, stages))
    # 06M: a sweep's boundary records on the store itself; the snapshot's rows refuse every write.
    writer, store = store, snapshot["store"]
    held = {}
    for stage_id, owned in snapshot["owned"].items():
        live = owned["episode"]
        # THE OBSERVATION IS THE ONLY THING ASKED FOR HERE, and it is asked of
        # the OTHER store -- so it is asked with no transaction of this one
        # open. Everything it is composed from was materialized above.
        held[stage_id] = dict(
            owned,
            # 02T: THE ANNOTATED MEMBER IS COPIED, NOT SHARED. The loop below
            # marks a dispatch reason's staleness IN PLACE, and the snapshot
            # these entries come from is retained across derivations -- a mark
            # written into the snapshot's own row would outlive the evidence
            # it was derived from.
            deferral=([dict(one) for one in owned["deferral"]]
                      if owned["deferral"] else owned["deferral"]),
            # 02T: one Work-dependency gate per Job, derived at read (below).
            work_dependency_gate=_dependency_gate(snapshot, store, owned["stage"]["job_id"]),
            cancellation=snapshot["cancellations"].get(
                owned["stage"]["job_id"]),
            cancellation_targets=snapshot["cancellation_targets"].get(
                owned["stage"]["job_id"], []),
            control=snapshot["controls"].get(owned["stage"]["job_id"]),
            observed=delegation.unobserved())
        entry = held[stage_id]
        if live is not None:
            # 05R round 8; 06M: through the one boundary (`observing`). A failed attempt stands unobserved.
            observed, failure = observing(store, operations, owned["attempt"], publication_recovery.stage_job(store, owned["stage"], owned["job"]), writer=writer)
            if failure is None:
                entry["observed"] = observed
            else:
                entry["temp_space_failure"] = failure
        _admit_acceptance(store, entry, live)
        if entry["cancellation"] is not None and entry["stage"]["kind"] in CANCEL_RETIRED_HOLDS \
                and cancellation_held_ending(entry):
            # 02S: a committed cancellation retires a HELD ending's effects.
            entry["observed"] = dict(entry["observed"], held_ending=True)
        for reason in entry.get("deferral") or []:
            if reason["act"] != "dispatch" or reason["attempt_id"] not in owned["released_attempts"]:
                continue
            episode = next((one for one in owned["history"] if one["episode"] == reason["episode"]
                            and one["attempt_id"] == reason["attempt_id"]), None)
            if episode is None:
                continue
            attempt = episodes.attempting(owned["stage"], episode)
            if episode != live:
                allocation = next((one for one in owned["allocations"]
                                   if one["assignment_id"] == episode["attempt_id"]
                                   and one["stage_id"] == stage_id and one["episode"] == episode["episode"]
                                   and one["allocation_state"] == "released"), None)
                if allocation is None:
                    continue
                # An upgraded stage describes today's profile. The earlier
                # offer must instead match its own immutable pool generation;
                # keep the ordinary offer/claim collision proof below intact.
                attempt = dict(attempt, profile_name=allocation["worker_profile_name"],
                               profile_digest=allocation["worker_profile_digest"])
            observed = entry["observed"]
            if episode != live:
                # 06M: the earlier attempt's own observation, through the same boundary under ITS id; failed, it is skipped.
                observed, failure = observing(store, operations, attempt, publication_recovery.stage_job(store, owned["stage"], owned["job"]), writer=writer)
                if failure is not None:
                    continue
            runtime = observed.get("runtime") or {}
            if _dispatch_fenced(attempt, observed) and runtime.get("cleanup") in ("complete", "retained"):
                reason["outstanding"] = False
                reason["why_retained"] = "dispatch ended; cleanup settled and allocation released; retained historical refusal"
        held[stage_id]["state"] = _observed_state(held[stage_id])
        if held[stage_id]["state"] is None and live is not None \
                and owned["allocation_refusal"] is not None:
            held[stage_id]["state"] = "exceptional"
    for entry in held.values():
        if entry["state"] is not None:
            continue
        gates = gates_of(entry["stage"], held)
        entry["state"] = ("queued" if all(gate["open"] for gate in gates)
                          else "blocked")
    return held


# 02S: the stage kinds whose composed ending IS a `review_driver` entry point
# wrapped by `_cancel_retiring` (implementation/design -> `end_implementation`;
# review/design-review -> `end_review_from_result`/`end_response_from_result`),
# so every held return of that path retires the runtime once a committed
# cancellation ordered the stop. Any other held ending (research, integration,
# publication) keeps main's behaviour: no stop is ordered over it.
CANCEL_RETIRED_HOLDS = ("implementation", "design", "review", "design-review")


def cancellation_held_ending(entry):
    from . import cancellation
    return cancellation.held_ending(entry)


def _design_gate(store, stage):
    """084E1: the stage an owner approval continues on its own episodes (`design_approval.gated`: the stage after the
    one a template marks `"approval": "owner"`) waits, gated, until the approval at the current epoch opened it."""
    from . import design_approval
    if not design_approval.gated(store, stage):
        return None
    try:
        state = design_approval.eligible(store, stage['job_id'])
        ready = state['opened'] is not None
    except ContractRefusal:
        ready = False
    return documents.dependency_gate(stage_id=stage['stage_id'], state='design-approval', open=ready)


def _review_roles(store, stage):
    """`native_handoffs.review_roles` of one stage row (whether it is a review, and its Job's delivery review); both
    False (the gate stays shut) for a Job whose frozen stages cannot be read, which its own admission reports."""
    try:
        return native_handoffs.review_roles(store, stage["job_id"], stage["kind"])
    except ContractRefusal:
        return {"stage_kind": None, "review_stage": False, "delivery_review": False}


def gates_of(stage, held):
    """This stage's dependency gates, each with the state that decides it.

    W385695: THE PUBLICATION GATE IS ONE OF THEM, and it is ANDed with the
    dependency gates exactly as REC-8's is. `projection.stage_states` reads it
    for every stage of a publication recovery Job, so a review stage whose
    publication stage is `completed` -- and whose custody or candidate handoff
    is not validated -- is `blocked` rather than `queued`. That is REC-9's
    "Review MUST remain non-runnable until attributable publication custody
    and the exact candidate handoff are validated", kept where eligibility is
    decided rather than at whichever caller happens to check.
    """
    entry = held.get(stage["stage_id"], {})
    recovery = entry.get("recovery_gate")
    gates = [] if recovery is None else [recovery]
    if entry.get("design_gate") is not None:
        gates.append(entry["design_gate"])
    if entry.get("owner_start_pending"):
        gates.append(documents.dependency_gate(stage_id=stage["stage_id"], state="owner-start-pending", open=False))
    if not entry.get("takeover_allowed", True):
        gates.append(documents.dependency_gate(stage_id=stage["stage_id"], state="manual-control", open=False))
    dependency = entry.get("work_dependency_gate")
    if dependency is not None:
        gates.append(documents.dependency_gate(stage_id=stage["stage_id"], state=dependency["state"], open=dependency["open"]))
    if entry.get("successful_done"):
        gates.append(documents.dependency_gate(stage_id=stage["stage_id"], state="DONE", open=False))
    if entry.get("correction_hold"):
        from .correction_hold import GATE_STATE
        gates.append(documents.dependency_gate(stage_id=stage["stage_id"], state=GATE_STATE, open=False))
    publication = entry.get("publication_gate")
    if publication is not None:
        gates.append(publication)
    for gate in json.loads(stage["depends_on"]):
        stage_id = documents.stage_id(gate["job_id"], gate["kind"])
        found = held.get(stage_id)
        # A gate naming a stage this store does not carry cannot be open. The
        # submission boundary refuses an unresolvable dependency, so reaching
        # here means the row set changed underneath us -- and answering `open`
        # would admit a stage whose predecessor nobody can find.
        state = found["state"] if found is not None else None
        # W385331: AND THE ONE OTHER PREDECESSOR STATE THAT OPENS THIS GATE,
        # which is NOT dependency success.
        #
        # `completed` means the predecessor delivered a candidate and the
        # dependent may judge it. `response_satisfies_dependency` answers a
        # different question: the predecessor stopped at a question addressed
        # to this Job's reviewer, so the reviewer's own invocation is what the
        # Work is waiting for. The predecessor is NOT completed, publishes
        # nothing, and its dependent earns no acceptance of any kind from it.
        #
        # THE WINDOW OPENS WHEN THE MESSAGE IS DURABLE AND CLOSES WHEN IT IS
        # ANSWERED, because both halves are facts about committed records --
        # which is what keeps a premature queued ownership window from
        # existing at all: before the yield commits the predecessor is
        # `answering`, and this is shut.
        recovered = entry.get('same_job_recovery')
        recovered_input = (recovered is not None and recovery is not None and recovery['open']
            and entry.get('review_stage') and gate['job_id'] == stage['job_id'] and gate['kind'] == 'implementation'
            and found is not None and found.get('episode') is not None
            and found['episode']['attempt_id'] == recovered['episodes'][stage_id]['attempt_id'])
        from . import manual_direction
        adopted = any(manual_direction.covers(one, entry.get('attempt') or {}, found, entry.get('frozen_stages', ()), gate['kind'])
            for one in entry.get('owner_starts', []) if gate['job_id'] == stage['job_id'])
        opened = adopted or recovered_input or state == "completed" or \
            native_handoffs.response_satisfies_dependency(stage, found, review=entry.get("review_stage"))
        refused = entry.get('frozen_stages_refusal')
        if refused and not opened and gate['job_id'] == stage['job_id'] and any(
                one.get('adoption') and one.get('attempt_id') == (entry.get('attempt') or {}).get('attempt_id')
                for one in entry.get('owner_starts', [])):
            # 084C4: THE ADOPTION COULD NOT BE DECIDED, and the gate says why rather than a bare predecessor state.
            state = f"stage-records-unreadable: {refused}"
        gates.append(documents.dependency_gate(
            stage_id=stage_id, state=state, open=opened))
    return gates


def _adopting_stages(store, job_id, starts):
    """084C4: `(records, refusal)` -- THE JOB'S FROZEN STAGE RECORDS for `manual_direction.covers`, read only when an
    owner start adopted a review (`()` otherwise, so an ordinary stage reads nothing more), and `None` or the lookup's
    refusal message. A read-only snapshot never refuses: unreadable records answer `()`, which opens no gate (fails
    closed), and the adopted review's gate carries the refusal as its state (`gates_of`)."""
    if not any(one.get('adoption') for one in starts):
        return (), None
    try:
        return stage_roles.job_stages(store, job_id), None
    except ContractRefusal as refused:
        return (), refused.message


def predecessor_attempts(stage, held):
    """The exact predecessor attempts this view decided eligibility from.

    `scheduler.reserve` proves them again under its write lock. None marks a
    predecessor with no current attempt, which the reservation refuses.
    """
    planned = {}
    for gate in json.loads(stage["depends_on"]):
        stage_id = documents.stage_id(gate["job_id"], gate["kind"])
        attempt = (held.get(stage_id) or {}).get("attempt")
        planned[stage_id] = None if attempt is None else attempt["attempt_id"]
    return planned


def owed_acts(store, operations, held=None):
    """Every act this control plane owes right now, in a stable order.

    DERIVED FROM PERSISTED STATE, which is the whole point: a restarted
    process answers this from the two stores rather than from an operator's
    memory or a shell transcript.
    """
    held = held if held is not None else stage_states(store, operations)
    owed = []
    for stage_id in sorted(held):
        entry = held[stage_id]
        act = _owed(entry)
        if act is None:
            continue
        # An act is owed BY AN EPISODE, so a stage with none owes nothing here
        # -- what it owes is a replacement, which the sweep opens before it
        # derives anything.
        attempt = entry["attempt"]
        owed.append(documents.act(
            stage_id=stage_id, job_id=attempt["job_id"],
            kind=attempt["kind"], episode=attempt["episode"], act=act,
            operation_id=operations.canonical_operation(
                act, attempt["offer_id"]),
            offer_id=attempt["offer_id"], attempt_id=attempt["attempt_id"],
            work_id=attempt["work_id"]))
    return owed


def control_closed(evaluation, stage_id):
    """Whether one Job's control evaluation closes admission OF THIS STAGE:
    the Job deadline, this stage's own deadline, or uncertain timing."""
    return (evaluation is not None
            and (job_control.closing(evaluation, stage_id=stage_id) is not None
                 or evaluation["timing"] == "uncertain"))


def held(entry):
    """Whether this stage is HELD: nothing is admitted or claimed for it until an owner act (07H: also `run_live`)."""
    # Job 054: A RUN HELD FOR THE OWNER OWES NO ADMISSION AND NO CLAIM.
    # Read-side; `scheduler.reserve` refuses the same hold under its lock.
    if entry.get("successful_done") or entry.get("correction_hold"):
        return True
    if entry.get("owner_start_pending") or not entry.get("takeover_allowed", True):
        return True
    selection = entry.get("manual_phase")
    if selection and (selection["state"] != "selected" or selection["expired"] or selection["timing"] != "trusted"):
        return True
    # W383215: A CANCELLED JOB OWES NO ADMISSION AND NO CLAIM. This is the
    # read-side guard; the write-side fences in `scheduler.reserve` and
    # `PooledManagerOperations.claim` decide a race this projection lost.
    # W383217: A JOB PAST ITS FIRST DEADLINE, OR WHOSE TIMING IS UNCERTAIN,
    # OWES NO ADMISSION AND NO CLAIM. Read-side; the write-side guard
    # `job_control.refuse_closed` decides the race under the owners' locks.
    return entry.get("cancellation") is not None or control_closed(entry.get("control"), entry["stage"]["stage_id"])


def _owed(entry):
    if held(entry) or entry["episode"] is None:
        return None
    if entry["state"] == "queued":
        return "admit"
    # `offered` is the only state a claim is owed from. A claimed, running or
    # terminal stage owes nothing here -- what happens after the claim is the
    # other leaves' work, and a sweep that kept acting would be this one
    # taking it over.
    if entry["state"] == "offered" and "claim" not in entry["receipts"]:
        return "claim"
    return None


# W81857: which stage state owes which exchange act. Both are derived from
# canonical state alone, so an ordinary tick and the first tick after a restart
# ask the same question and get the same answer -- which is what makes the
# crash window between an act and anything recording it cost latency instead of
# a lost turn.
EXCHANGE_OWED = {"starting": "dispatch", "answering": "conclude"}


def owed_exchange(held):
    """Every exchange act this control plane owes right now, in stable order.

    `waiting` AND THE ACTIVE WORD OWE NOTHING, deliberately. A published
    command that the worker has not accepted is the manager having done
    everything it owes, and a worker that has published its receipt is a
    provider turn nobody may interrupt -- asking again in either state would be
    this leaf deciding that silence means something.
    """
    owed = []
    for stage_id in sorted(held):
        entry = held[stage_id]
        act = EXCHANGE_OWED.get(entry["state"])
        if act is None or entry["attempt"] is None:
            continue
        owed.append((act, entry["attempt"]))
    return owed




def _settled_acts(store, stage_id, live):
    """Every (episode, act) this stage has SETTLED, from their own owners.

    W197661 review 2026-09-18T03-18-24Z [3]. A deferral is deleted when its act
    settles; a DELETE that failed leaves the row, and a reader that called
    every stored row outstanding would present a settled act's retained reason
    as a live condition. So the question "has this act settled" is asked of the
    records that own it rather than of the deferral table:

      `admit` and `claim` settle by writing a RECEIPT, which `receipts_of`
      already reads for the live episode.

      `conclude` writes no receipt -- the substeps are journalled by their own
      owners -- so what settles it is that the ending is no longer REGISTERED
      as pending. `pending_endings` enumerates every unsettled one including
      prior episodes, which is precisely the set this needs.
    """
    settled = set()
    if live is not None:
        for act in receipts_of(store, stage_id, live["episode"]):
            settled.add((live["episode"], act))
    outstanding = {(one["stage_id"], one["episode"])
                   for one in ending.pending_endings(store)}
    # AND AN UNREADABLE TABLE ANSWERS NOTHING RATHER THAN RAISING, for the
    # reason `deferral_of` gives: an evidence surface must not take the
    # projection down with it.
    try:
        held = read_rows(store._connection, 'deferrals', columns=('episode',), equal=(('stage_id', stage_id), ('act', 'conclude'),), distinct=True).fetchall()
    except Exception:                                        # noqa: BLE001
        return settled
    for row in held:
        episode = row["episode"]
        # REGISTERED **AND** NO LONGER PENDING. Absence of a pending record is
        # not settlement: an ending that was never registered has nothing that
        # settled it, and reading its reason as retained would be this function
        # quietly deciding an outstanding condition is over. A first cut did
        # exactly that, and the safe direction is the other one -- an
        # unregistered `conclude` reason stays OUTSTANDING.
        try:
            registered = ending.ending_of(store, stage_id, episode)
        except Exception:                                    # noqa: BLE001
            continue
        if registered is not None and (stage_id, episode) not in outstanding:
            settled.add((episode, "conclude"))
    return settled


def deferral_of(store, stage_id, settled=()):
    """Any outstanding reason one of this stage's owed acts did not happen.

    W197661. EXPLICITLY NOT A RECEIPT, and explicitly not a state. `state_of`
    above does not read this and must not: a deferral is a RE-ENTERABLE
    condition -- an ending that will finish on the next tick, a worker that has
    not accepted its offer yet -- and turning one into `exceptional` would
    report a recoverable stage as a dead one. What it adds is the sentence an
    operator could not get before without reading a store or an engine: which
    act, for which attempt, why, since when, and whether it is still happening.

    `since` AND `observed` TOGETHER are what make staleness readable. A reason
    whose `observed` stopped advancing is one whose manager is no longer
    running, which is a different fact from a condition that is still recurring.
    """
    # EVERY OUTSTANDING REASON FOR THIS STAGE, not only the live episode's.
    # Review 2026-09-18T02-59-56Z [R1]: `_recover_endings` explicitly services
    # endings registered by a PRIOR episode -- a stage can have a live episode
    # owing nothing and an older one holding an unfinished ending -- so a
    # reader that selected the live episode alone would hide exactly the case
    # that pass exists for. The episode travels on each entry, so an operator
    # can still tell which attempt a reason belongs to.
    try:
        found = read_rows(store._connection, 'deferrals', equal=(('stage_id', stage_id),)).fetchall()
    except Exception as failure:                             # noqa: BLE001
        # AN EVIDENCE SURFACE MUST NOT TAKE THE PROJECTION DOWN. This is the
        # reason an act has not happened; a reader that raised because it could
        # not find that out would replace an operator's whole picture with the
        # failure of its footnote. It is REPORTED, the way a corrupt capture
        # declaration is, and every other axis still answers.
        return [{"act": None, "episode": None, "attempt_id": None,
                 "operation_id": None, "category": "unavailable",
                 "code": "unreadable",
                 "message": f"this stage's outstanding reasons could not be "
                            f"read ({type(failure).__name__}); this says "
                            f"nothing about the stage itself",
                 "since": None, "observed": None, "incarnation": None}]
    if not found:
        return None
    held = [boundaries.row(one, "a persisted deferral", schema.DEFERRAL_COLUMNS)
            for one in found]
    # A ROW WHOSE ACT HAS SINCE SETTLED IS STALE, AND SAYS SO. Review
    # 2026-09-18T03-18-24Z [3]: `_resolve` deletes the row when the act
    # settles, and a DELETE that FAILED left it behind -- after which this
    # reader labelled every stored row outstanding, so a settled act's retained
    # reason was presented as a live one. The failure is reported to the
    # reconcile report, but a transient report is not the operator surface.
    #
    # WHAT DECIDES IS SOMEBODY ELSE'S RECORD rather than this table's. `settled`
    # is the (episode, act) pairs the caller already read from the receipts and
    # the ending register, so a stale row is identified by the act's own
    # settlement rather than by anything the deferral says about itself.
    stale = set(settled)
    # 02K: a HELD ending an owner start-phase superseded
    # is retained history, and says by which act.
    try:
        superseded = ending.superseded_holds(store)
    except Exception:                                        # noqa: BLE001
        superseded = {}
    def retained(one):
        if (one["episode"], one["act"]) not in stale:
            return None
        act = superseded.get((stage_id, one["episode"])) if one["act"] == "conclude" else None
        if act is not None and act.startswith("job.cancel:"):
            return ("this held ending was superseded by the Job's cancellation " + act
                    + " after its runtime, cleanup and reservation were retired; its reason is retained as history")
        if act is not None:
            return ("this held ending was superseded by owner act " + act
                    + "; its reason is retained as history")
        return ("this act has since settled and its reason could not be "
                "cleared; it is retained evidence rather than an outstanding "
                "condition")
    return [{"act": one["act"], "episode": one["episode"],
             "outstanding": (one["episode"], one["act"]) not in stale,
             "attempt_id": one["attempt_id"],
             "operation_id": one["operation_id"],
             "category": one["category"], "code": one["code"],
             "message": one["message"],
             "since": one["first_seen_at"], "observed": one["last_seen_at"],
             "incarnation": one["incarnation"],
             "why_retained": retained(one),
             **_deferral_exits(store, stage_id, one)}
            for one in sorted(held, key=lambda one: (one["episode"],
                                                       one["act"]))]


# The deferral axis's name for "the runtime could not be asked about", and the
# kind of the journalled record that holds such a reason's commands as data.
REFRESH_ACT = "refresh"
REFRESH_EXITS = "stage.refresh-exits"


def _deferral_exits(store, stage_id, one):
    """05L-D round 3: `{"exits": [...]}` for a reason whose commands were journalled as data, else nothing.

    A refresh reason (05L-D) or any refused owed act (09A: a refused conclude).
    The reason's row names the journalled record by its operation identity
    (`manager._journal_exits`). The record is accepted only as that kind,
    committed, and naming this same stage, episode and attempt; anything else
    publishes no command at all. The commands are never read from `message`.
    """
    if one["operation_id"] is None:
        return {}
    try:
        record = store.operation_record(one["operation_id"])
        if record is None or record["kind"] != REFRESH_EXITS or record["state"] != "committed":
            return {}
        held = json.loads(record["result"])
        if any(held.get(key) != value for key, value in (("stage_id", stage_id), ("episode", one["episode"]), ("attempt_id", one["attempt_id"]))):
            return {}
        return {"exits": held["exits"]} if type(held.get("exits")) is list else {}
    except Exception:                                        # noqa: BLE001
        return {}

# 05Q (review r2): what one attempt's tier record publishes. A record that
# names no catalog version was written by rc.9 (version 1); `model` and
# `level_basis` are absent before 05Q.
_ATTEMPT_TIER = ("tier", "reason", "rebound", "catalog_version", "model", "level_basis", "floor", "floor_basis")


def _attempt_tier(record):
    if record.get("untiered"):
        # 05Q (review r4): an attempt tier selection was not applied to.
        return {"untiered": True, "basis": record.get("basis"), "catalog_version": record.get("catalog_version")}
    return {key: record[key] for key in _ATTEMPT_TIER if key in record and (record[key] is not None or key in _ATTEMPT_TIER[:3])}


def _attempt_tiers(store, rows, allocation):
    held = {}
    for row in rows:
        identity = row.get("assignment_id")
        if identity and not (allocation and allocation.get("assignment_id") == identity):
            record = cost_tier.attempt_view(store, identity)
            if record:
                held[identity] = record
    return held


def _cost_tier(store, job_id, rows):
    """05C: `{"cost_tier": ..., "fit": ...}` members of one Run's status."""
    work_id = next((row["work_id"] for row in rows if row.get("work_id")), None)
    summary = cost_tier.summary(store, job_id, work_id)
    fit = cost_tier.fit_of(store, work_id)
    return {**({"cost_tier": summary} if summary else {}), **({"fit": fit} if fit else {})}


def _correction_hold(snapshot, job_id):
    """Job 054: `{"correction_hold": ...}` for a held Run, else nothing."""
    from . import correction_hold
    held = next((entry.get("correction_hold") for stage_id, entry in snapshot["owned"].items()
                 if entry["stage"]["job_id"] == job_id and entry.get("correction_hold")), None)
    if held is None:
        return {}
    return {"correction_hold": dict(held, message=correction_hold.message(held),
                                    commands=[dict(action=label, command=line)
                                              for label, line in correction_hold.commands(held)])}


def _review_uncertainty(store, job_id):
    """09V: `{"review_uncertainty": item}` while the Run holds one for its owner (`review_uncertainty.held_of`)."""
    from . import review_uncertainty
    held = review_uncertainty.held_of(store, job_id)
    return {} if held is None else {"review_uncertainty": held}


def _review_rounds(store, operations, job_id, stages, gathered):
    """04N: one Job's review rounds; corrections are gathered once per build."""
    if not hasattr(operations, "review_rounds"):
        return None
    if "corrections" not in gathered:
        from .run_progress import corrections
        gathered["corrections"] = corrections(store)
    return operations.review_rounds(store, job_id, stages, gathered=gathered["corrections"])


def _superseded_attempts(store, operations, job_id, stages):
    """Job 055: `{"superseded_attempts": [...]}` when a correction or an
    owner continue superseded an implementation attempt, else nothing."""
    from .run_progress import superseded_attempts
    hook = getattr(operations, "superseded_attempts", None)
    found = hook(store, job_id, stages) if hook is not None else superseded_attempts(store, None, job_id, stages)
    return {"superseded_attempts": found} if found else {}


def _recorded_phase_names(store, job_id):
    """Stage kind -> the phase name this Job's retained resolution records.

    THE JOB'S OWN SELECTION, NOT THE CURRENT REGISTRY. The creation row of
    the Job -- or, for a fresh attempt, of the root of its retry lineage
    (`fresh_attempts.prior_job_id`) -- keeps the resolution the Job was
    admitted under, and each resolved stage carries the name its template
    declared then, or none if it was resolved before names existed. This is
    a read-only status surface, so a missing, circular or unreadable lineage
    answers `{}` (role-derived labels) instead of refusing the status
    document; the full creation reader still reports such a row's integrity
    at the affected Job's admission.
    """
    from . import stage_roles
    origin = stage_roles.origin_job(store, job_id)
    if origin is None:
        return {}
    row = read_rows(store._connection, 'template_jobs', columns=('resolution',), equal=(('job_id', origin),)).fetchone()
    try:
        stages = json.loads(row[0]).get('stages')
    except (TypeError, ValueError, AttributeError):
        return {}
    if type(stages) is not list:
        return {}
    return {stage['kind']: stage['phase'] for stage in stages
            if type(stage) is dict and type(stage.get('kind')) is str
            and type(stage.get('phase')) is str and stage['phase'].strip()}


def facts_reader(control):
    """06A (H2): one attempt's runtime axes now, with whether its workspace token is returned (None: no token)."""
    if control is None:
        return None
    from ..worker_manager import attempts

    def facts(attempt_id):
        axes = attempts.attempt_runtime_of(control, attempt_id)
        if axes is None:
            return None
        token = next((one["token"] for one in attempts.runtime_recovery_inventory(control)
                      if one["attempt_id"] == attempt_id and one.get("token") is not None), None)
        return dict(axes, token_returned=None if token is None else bool(token["returned"]))
    return facts


def cleanup_readers(operations):
    """I141: THE ONE CONSTRUCTION of the readers a cancelled Run's leftovers are judged from
    (`cancellation.reported`'s `facts_of`, `integration_of`), from the reader's `deployment`
    (its control store and coordinator), so status and `admission_drain.run_states` read the same facts."""
    return {"facts_of": facts_reader(getattr(getattr(operations, "deployment", None), "control", None)),
            "integration_of": integration_reader(operations)}


def integration_reader(operations):
    """06A: an apply attempt's target entry and lease state now, when this reader has the coordinator."""
    coordinator = getattr(getattr(operations, "deployment", None), "integration", None)
    if coordinator is None or getattr(coordinator, "_connection", None) is None:
        return None
    from ..contracts import ContractRefusal
    from ..integration import queue, reconciliation

    def held(attempt_id, orchestration_id=None):
        lease = queue.lease_of(coordinator, "managed-lease:" + attempt_id)
        target_id = None if lease is None else lease["canonical_target_id"]
        if target_id is None and orchestration_id is not None:
            # 06A r5 (H4): AN ENTRY QUEUED BEFORE ITS LEASE WAS GRANTED: found at its managed result's target.
            try:
                target_id = reconciliation.managed_result_of(coordinator, orchestration_id)["canonical_target_id"]
            except ContractRefusal:
                return None     # no managed result yet: nothing was enqueued for its apply
        if target_id is None:
            return None
        entry = next((one for one in queue.entries_of(coordinator, target_id)
                      if one["entry_id"] == "managed-entry:" + attempt_id), None)
        if entry is None and lease is None:
            return None
        return {"entry": None if entry is None else entry["state"], "lease": None if lease is None else lease["state"]}
    return held


BOUND_WORKER = "bound-worker"


def bound_worker_wait(store, wait, held):
    """095 (owner Round 13, 2026-12-22): the ordinary capacity WAIT (`scheduler.capacity_wait`) of a ready phase
    held ONLY because its bound worker (the wait's `bound`, the scheduler's own binding decision) holds another
    attempt, with one `bound-worker` cause carrying FACTS, never prose: the worker and what holds it (`busy`: Run,
    Job, phase, reservation instant and that attempt's recorded execution runtime), read from the instance-wide live
    allocations and that attempt's canonical observation in this read (`held`). The words are the reader's
    (`job_observation.bound_wait_text`).
    Display only; any other WAIT (a paused account, temp space, an unbound phase, a worker held by its principal
    alone) is returned as it is."""
    if not isinstance(wait, dict) or wait.get("state") != "WAITING" or not wait.get("bound") or "causes" in wait or "attempt" in wait:
        return wait
    from ..records import Records
    rows = store._connection.tables.get("capacity_allocations", ()) if isinstance(store._connection, Records) else ()
    row = next((one for one in rows if one["worker_id"] == wait["bound"] and one["allocation_state"] == "reserved"
                and one.get("stage_id") and one.get("assignment_id")), None)
    if row is None:
        return wait
    # The attempt's canonical observation as this read made it (`stage_states` -> `observing`: its offer's own claim,
    # never a foreign one); a scoped read loads that Run for it (`read_snapshot._scope`). Unobserved is unknown.
    entry = held.get(row["stage_id"]) or {}
    observed = entry.get("observed") if (entry.get("attempt") or {}).get("attempt_id") == row["assignment_id"] else None
    runtime = observed.get("runtime") if isinstance(observed, dict) else None
    busy = dict(job_id=row.get("job_id"), work_id=row.get("work_id"), stage_id=row["stage_id"], phase=row.get("kind"),
                attempt_id=row["assignment_id"], since=row.get("reserved_at"),
                execution_runtime=runtime.get("execution_runtime") if isinstance(runtime, dict) else None)
    return dict(wait, causes=[dict(kind=BOUND_WORKER, worker_id=wait["bound"], busy=busy, fix=None)])


def unloaded_holders(document, store):
    """095: the Runs (sorted) whose attempt holds a worker a rendered Run's ready phase waits for (its bound-worker
    cause) and that this read's snapshot STORE did not load -- only in a scoped read. Asking again with them as
    `holders` observes those attempts canonically; nothing else widens the read, so another Run's records (a foreign
    claim on an unrelated holder among them) never enter it."""
    from ..records import Records
    if not isinstance(store._connection, Records):
        return []
    loaded = {row["job_id"] for row in store._connection.tables.get("jobs", ())}
    return sorted({stage["capacity_wait"]["causes"][0]["busy"]["job_id"] for job in document.get("jobs", ())
                   for stage in job.get("stages", ()) if _bound_only(stage.get("capacity_wait"))
                   and stage["capacity_wait"]["causes"][0]["busy"].get("job_id") not in (None, *loaded)})


def _bound_only(wait):
    """095: a WAIT whose one cause is a bound worker's (`bound_worker_wait`)."""
    causes = wait.get("causes") if isinstance(wait, dict) else None
    return (isinstance(causes, list) and len(causes) == 1 and isinstance(causes[0], dict)
            and causes[0].get("kind") == BOUND_WORKER and isinstance(causes[0].get("busy"), dict))


def bound_wait_names(job, works):
    """095: a Run's bound-worker waits with the busy Job's display id (`works`: the catalog's Works by id). Nothing
    is stored; a Run without such a wait is returned as it is."""
    stages = job.get("stages") if isinstance(job.get("stages"), list) else []
    if not any(isinstance(stage, dict) and _bound_only(stage.get("capacity_wait")) for stage in stages):
        return job

    def named(wait):
        cause = wait["causes"][0]
        busy = dict(cause["busy"], display_id=(works.get(cause["busy"].get("work_id")) or {}).get("display_id"))
        return dict(wait, causes=[dict(cause, busy=busy)])
    return dict(job, stages=[dict(stage, capacity_wait=named(stage["capacity_wait"]))
                             if isinstance(stage, dict) and _bound_only(stage.get("capacity_wait")) else stage for stage in stages])


def status(store, operations, *, observed_at, job_ids=None):
    """THE status document (`_status`). 095: a read scoped to JOB_IDS over the live store that finds a rendered
    Run's ready phase waiting for a worker whose holding Run it did not load (`unloaded_holders`) reads once more
    with those Runs loaded beside it, never rendered, so that attempt is observed canonically, as the whole read
    observes it. A caller handing a loaded snapshot does the same (`reading._read`)."""
    from ..records import Records
    if isinstance(store._connection, Records):
        return _status(store, operations, observed_at=observed_at, job_ids=job_ids)[0]
    return read_with_holders(lambda holders: _status(store, operations, observed_at=observed_at, job_ids=job_ids,
                                                     holders=holders), job_ids)


def read_with_holders(read, job_ids):
    """095: THE ONE scoped read-and-retry of a status document. READ(holders) answers `(document, the snapshot store
    it read)`, each caller preparing its own snapshot (`status` over the live store, `reading._read` over its loaded
    stores). A read scoped to JOB_IDS whose rendered Run waits for a worker held by a Run it did not load
    (`unloaded_holders`) is read once more with those Runs loaded beside it, never rendered; a whole read once."""
    document, loaded = read(())
    holders = unloaded_holders(document, loaded) if job_ids is not None else []
    return read(holders)[0] if holders else document


def _status(store, operations, *, observed_at, job_ids=None, holders=()):
    """The read-only status document, versioned and whole.

    ONE DOCUMENT FOR EVERY SUBMISSION IN THE STORE, because an operator asking
    "what is running" is not asking about one submission and would otherwise
    have to know what to ask for.

    IT READS AND RECORDS NOTHING, which bounds what it can say. Review [P2,
    2026-09-03]: applying a canonical ending is a durable act, so this pass
    does not attach to the publisher and does not apply one. What it reports is
    what this store has RECORDED, plus the canonical observation of each
    stage's current episode -- so an offer that ended since the last sweep is
    over canonically and still `offered` here until a serving reconciler
    applies it. One tick, in a serving deployment; in a store nobody is
    advancing, exactly as stale as that store is.
    """
    # W319114: ONE MATERIALIZATION, AND EVERY ROW IN THIS DOCUMENT COMES FROM
    # IT. The Job rows, their stage rows and their ceilings used to be read
    # after `stage_states` had already derived from its own reads, so a
    # submission committing in between gave this loop a stage the projection
    # had no entry for -- `held[row["stage_id"]]`, `KeyError`. Both halves now
    # come from the same read view; see `materialized` for why that view is
    # released before a single observation is acquired.
    # W319114 (correction): AND NOT FROM INSIDE A CALLER'S OWN BOUNDARY AT
    # ALL. `stage_states` asks the same question a line later; asking it here
    # too is what makes the refusal precede the materialization rather than
    # follow a read whose answer would be thrown away.
    _observing_outside_a_boundary(store, "a status document")
    snapshot = materialized(store, job_ids=job_ids, holders=holders)
    store = snapshot["store"]
    prepare = getattr(operations, "for_snapshot", None)
    if prepare is not None:
        operations = prepare(snapshot)
    held = stage_states(store, operations, snapshot=snapshot)
    jobs = []
    gathered = {}  # 04N: this build's corrections, read once for every Job
    # 05U round 3 (U3): the attempts that take no pool reservation (a recovery
    # analysis, a derived-result judgment, an integration preparation child)
    # and are held by a paused account NOW, by Run. Derived from this same
    # read view; nothing is paused in most reads, and then this is empty.
    from . import account_pause
    attempt_waits = {}
    for one in account_pause.held_attempts(store):
        attempt_waits.setdefault(one["job_id"], []).append(one)
    delivered = {}
    for job in snapshot["jobs"]:
        stages = []
        # 084B2c (review r2 3/K): which stage is a review, and which delivers, is the one reader's (`review_roles`).
        delivered[job["job_id"]] = None
        for row in snapshot["stages_by_job"][job["job_id"]]:
            entry = held[row["stage_id"]]
            stage = _with_review_verdict(_stage_status(entry, held), operations, entry.get("review_stage"))
            # ADDITIVE: the stage's frozen kind, which a reader decides a stage's behaviour by (never its key).
            stage["stage_kind"] = entry.get("stage_kind")
            if entry.get("delivery_review"):
                delivered[job["job_id"]] = row["kind"]
            if entry["state"] == "queued" and entry.get("attempt") and not entry.get("allocation") and not entry.get("cancellation"):
                stage["capacity_wait"] = bound_worker_wait(store, scheduler.capacity_wait(store, entry["attempt"]), held)
                # 05B (owner 2026-12-16): A READY STAGE NO WORKER CAN EVER
                # TAKE AS FROZEN is a decision, not a queue. Derived on read
                # from the frozen stage and the active pool, so a Run stored
                # before this build is classified with no migration.
                if stage["capacity_wait"] is None:
                    impossible = scheduler.admission_impossible(store, entry["attempt"])
                    if impossible is not None:
                        stage["admission_impossible"] = impossible
                    else:
                        # 05J: a free worker whose disk temp space cannot be
                        # reserved waits (naming the attempts that hold it) or
                        # needs the owner (the disk is short on its own).
                        policy = getattr(operations, "temp_space", None)
                        temp = scheduler.temp_space_wait(store, entry["attempt"], policy)
                        if policy is None and getattr(operations, "temp_space_unassessed", False):
                            # A reader that holds no installed policy SAYS SO
                            # rather than show a queue it did not assess.
                            stage["temp_space_assessment"] = "unavailable"
                        if temp is not None and temp["state"] == "WAITING":
                            stage["capacity_wait"] = temp
                        elif temp is not None:
                            stage["admission_impossible"] = temp
            # 05J: THE MANAGER'S RECORDED TERMINAL CAPACITY FAILURE of this
            # stage's current attempt, with its classification, from the Job
            # store alone (nothing a worker can write or delete).
            if entry.get("attempt"):
                failed = own_failure = entry.get("temp_space_failure") or _temp_space_failure(store, entry["attempt"]["attempt_id"])
                if failed is None and ((entry.get("managed_failure") or {}).get("evidence") or {}).get("temp_space"):
                    # 05R: the integration failed on its PREPARATION child's
                    # temp space: that attempt's own recorded failure is why.
                    failed = _temp_space_failure(store, entry["managed_failure"]["execution_attempt_id"])
                if failed is not None:
                    stage["temp_space_failure"] = failed
                    # 05R: A FAILED INTEGRATION ATTEMPT IS ENDED BY THE OWNER
                    # (its target lease is not released on the manager's own
                    # word), so its status carries the exact command, as a
                    # structured exit, until its allocation is released.
                    #
                    # Round 3 (G3): ONLY WHEN THE FAILED ATTEMPT IS THIS
                    # STAGE'S OWN. A failure of its PREPARATION child is
                    # settled by the manager itself, and between that
                    # settlement's recorded account and its release the
                    # parent's allocation is still held: an owner's ending
                    # advertised then would name an attempt the command does
                    # not end. Status says instead that no command is needed.
                    #
                    # Round 4 (G3a, G3b): AND ONCE THAT SETTLEMENT HAS RELEASED
                    # THE PARENT, THE EXIT IS THE JOB'S RE-RUN, read from the
                    # records on every status. The settlement's own refusal
                    # says it once, to the sweep that performed it; a manager
                    # that died right after settling never reported it, and
                    # no later sweep launches an exceptional stage. So status
                    # is where that remedy is durable: the same structured
                    # exit (`rerun_exits`), the same argv, whoever asks.
                    allocated = stage.get("allocation") or entry.get("allocation") or {}
                    if stage.get("kind") == "integration":
                        from . import temp_space_ledger
                        if allocated.get("allocation_state") not in (None, "released"):
                            stage["temp_space_exits"] = (
                                temp_space_ledger.integration_exits(store, entry["attempt"]["attempt_id"])
                                if own_failure is not None else temp_space_ledger.automatic_settlement_exits())
                        elif own_failure is None and allocated.get("allocation_state") == "released":
                            stage["temp_space_exits"] = temp_space_ledger.rerun_exits(
                                store, job["job_id"], entry["managed_failure"]["execution_attempt_id"])
                # 05S: the exits of an attempt that ended on a missing or
                # invalid verifier directory, as the manager journalled them.
                # That is a recorded failure, so only a stage that reads
                # `exceptional` is asked for them.
                # Batch rc.11: an integration stage whose exits 05R set above keeps them.
                exits = _temp_space_exits(store, entry["attempt"]["attempt_id"], entry["observed"]) if entry["state"] == "exceptional" else None
                if exits is not None and "temp_space_exits" not in stage:
                    stage["temp_space_exits"] = exits
                # Round 7: and what the enforcement journal says of it --
                # unresolved measurements, the stop, the final measurement
                # and any bytes a release left behind.
                enforced = _temp_space_enforcement(store, entry["attempt"]["attempt_id"])
                if enforced is not None:
                    stage["temp_space_enforcement"] = enforced
            read_verifier = getattr(operations, "verifier_diagnostics", None)
            if read_verifier is not None:
                reports = read_verifier(stage)
                stage = documents.stage_status(**stage, verifier_diagnostics=reports)
                streams = [stream for report in reports for stream in report.get("streams", []) if stream.get("locator")]
                if streams:
                    stage["artifacts"] = list(stage.get("artifacts") or []) + [dict(output_name=stream["output_name"], locator=stream["locator"], bytes=stream["bytes"]) for stream in streams]
            # W102482 (00A): EACH NON-CURRENT ATTEMPT'S RETAINED CAUSE, read
            # from the same per-attempt owners the current attempt's
            # observation uses and reported beside the episode history it
            # explains. Optional and additive like the verifier reports above:
            # a surface without the capability publishes exactly what it did
            # before, and nothing branches on the member.
            read_history = getattr(operations, "attempt_cause_history", None)
            if read_history is not None:
                history = read_history(stage)
                if history:
                    stage = documents.stage_status(**stage, attempt_cause_history=history)
            # Job 05K: each attempt's best-effort resume label, read from the
            # same control store; optional and additive like the above.
            read_sessions = getattr(operations, "provider_sessions", None)
            if read_sessions is not None:
                sessions = read_sessions(stage)
                if sessions:
                    stage = documents.stage_status(**stage, provider_sessions=sessions)
            from . import worker_inbox
            cursors = {one["attempt_id"]: worker_inbox.fetched_of(store, job["job_id"], one["attempt_id"]) for one in stage["episodes"]}
            cursors = {attempt: number for attempt, number in cursors.items() if number is not None}
            refused = {one["attempt_id"]: worker_inbox.refused_of(store, job["job_id"], one["attempt_id"]) for one in stage["episodes"]}
            refused = {attempt: reason for attempt, reason in refused.items() if reason is not None}
            if cursors or refused:
                stage["inbox_delivery"] = {"attempts": cursors, "meaning": "delivery only; comprehension and action unknown"}
            if refused:
                stage["inbox_delivery"]["refused"] = refused
            stages.append(stage)
        if job["job_id"] in attempt_waits and snapshot["cancellations"].get(job["job_id"]) is None:
            # 05U round 3 (U3): WAITING with the trusted cause and the exact resume, on the phase it belongs to.
            account_pause.attach(stages, attempt_waits[job["job_id"]])
        jobs.append(documents.job_status(
            job_id=job["job_id"], submission_id=job["submission_id"],
            project_binding=snapshot["project_bindings"][job["job_id"]],
            **({"display_name": snapshot["display_names"][job["job_id"]]}
               if snapshot["display_names"][job["job_id"]] is not None else {}),
            verification_profile=snapshot.get("verification_profiles", {}).get(job["job_id"], {"state": "legacy-unselected"}),
            # 081 (Drift 28): the command this Run's task is verified by (or UNKNOWN); absent for a Run with no own task.
            **({"verification": snapshot["verifications"][job["job_id"]]}
               if snapshot.get("verifications", {}).get(job["job_id"]) is not None else {}),
            created_at=snapshot["job_origins"][job["job_id"]],
            input_digest=job["input_digest"],
            policy_digest=job["policy_digest"],
            test_scope=json.loads(job["test_scope"]),
            terminal_policy=job["terminal_policy"],
            # W156162: THE CEILINGS, REQUESTED AND EFFECTIVE, with their units,
            # their scope and where each effective value came from. This is a
            # READ: it resolves the Job's stored intent against this build's
            # compatibility defaults and writes nothing, and it reports what is
            # CONFIGURED rather than what any command observed -- configuration
            # alone is not evidence that a provider turn ever ran.
            execution_limits=_job_limits(snapshot, job["job_id"]),
            stages=stages,
            review_rounds=_review_rounds(store, operations, job["job_id"], stages, gathered),
            # Job 055: ADDITIVE, and absent when no attempt was superseded.
            **_superseded_attempts(store, operations, job["job_id"], stages),
            # Job 054: ADDITIVE. The Run's current correction hold, with the
            # owner's exact commands; absent when the Run is not held.
            **_correction_hold(snapshot, job["job_id"]),
            # 09V: ADDITIVE. The Run's review uncertainty item held for the owner, with its exits.
            **_review_uncertainty(store, job["job_id"]),
            # 05C (SCH-3c): ADDITIVE. The Run's cost tier (start, current,
            # no-progress rounds and the owner's nomination commands,
            # history) when it is tiered, and the Job's reserved
            # task kind when one is recorded.
            **_cost_tier(store, job["job_id"], snapshot["stages_by_job"][job["job_id"]]),
            # W383215: ADDITIVE, AND DERIVED. The request record and the
            # order records come from the same read view as the stages; the
            # runtime axes are the observations already acquired above.
            cancellation=cancellation.reported(
                snapshot["cancellations"].get(job["job_id"]),
                snapshot["cancellation_targets"].get(job["job_id"], []),
                [held[row["stage_id"]]
                 for row in snapshot["stages_by_job"][job["job_id"]]],
                observed_of=lambda entry: entry["observed"],
                now=observed_at,
                # 06A (H2): and what the Run still holds, from current facts.
                store=store, **cleanup_readers(operations)),
            # W383217: ADDITIVE, AND DERIVED from the same read view: the
            # admitted profile, origins, deadlines, elapsed time, timing and
            # the fence that closed the Job, if one did.
            control=job_control.reported(
                snapshot["controls"].get(job["job_id"]),
                snapshot["cancellations"].get(job["job_id"])),
            # W385263 / M386422: the owner's integration receipt, read from
            # this Job store alone, so DONE needs no serving process.
            **_integration_of(store, job["job_id"])))
    from . import design_approval
    for job in jobs:
        template = next(iter(read_rows(store._connection, 'template_jobs', columns=('template_version',), equal=(('job_id', job['job_id']),))), None)
        job['activity_word'] = 'CODING' if template and template['template_version'].startswith('baton.v12.job-template.implementation-review/') else 'WORKING'
        # Workflow phase naming (verify-001): EVERY STAGE SAYS WHAT ITS PHASE
        # IS CALLED, read from the resolution THIS Job retained when it was
        # created -- never from today's registry, which may since have named
        # a version that recorded no names, renamed a phase, or dropped a
        # custom template. A fresh attempt reads its retry lineage's original
        # creation, so a retry keeps the selection it inherited. A stage whose
        # retained resolution records no name -- admitted before phase names
        # or by plain submission -- is labelled role-derived (`origin:
        # "role"`, the stage kind as the name) rather than relabelled.
        names = _recorded_phase_names(store, job['job_id'])
        for stage in job['stages']:
            named = names.get(stage['kind'])
            stage['phase'] = ({'name': named, 'origin': 'template'} if named
                              else {'name': stage['kind'], 'origin': 'role'})
        takeover = snapshot["takeovers"].get(job["job_id"])
        job["control_mode"] = "MANUAL" if takeover else "AUTOMATIC"
        from . import work_dependencies
        job["work_dependencies"] = _dependency_gate(snapshot, store, job["job_id"])
        # 03F: this Run's replacement, when one is reserved: pending, refused
        # (with the recorded refusal), admitted, active or withdrawn, and the
        # owner's next action.
        from . import run_replacement
        replacement = run_replacement.reported(store, job["job_id"])
        if replacement is not None:
            job["replacement"] = replacement
            superseded = run_replacement.superseded_in(store._connection, job["job_id"])
            if superseded is not None:
                job["superseded"] = superseded
        closure = snapshot["closures"].get(job["job_id"])
        if closure:
            job.update(lifecycle="closed", closed_at=closure["recorded_at"], owner_closure=closure)
        if takeover:
            job["manual_takeover"] = takeover
        approved = design_approval.approving(store, job['job_id'])
        if approved is not None:
            # 084E1: the stage a template marks `"approval": "owner"`, by its frozen record: awaited once that stage
            # succeeded -- a review by its accepted verdict, a producer by its completed checkpoint.
            state = design_approval.continuation(store, job['job_id'])
            held = [stage for stage in job['stages'] if stage['kind'] == approved['key']]
            if stage_roles.is_review(approved):
                verdicts = [stage.get('review_verdict') for stage in held]
                done = next((v for v in verdicts if v and v['disposition'] == 'accepted'), None)
            else:
                done = next((dict(stage_id=stage['stage_id']) for stage in held if stage.get('state') == 'completed'), None)
            # The owner's two commands as structured argv exits (`design_approval.approval_exits`), never one line.
            named = dict(stage=approved['key'], name=approved['name'], exits=design_approval.approval_exits(job['job_id']))
            if state is not None:
                job['design_approval'] = dict(state, **named)
            elif done:
                job['design_approval'] = {'epoch': 0, 'receipt': None, 'opened': None, 'launched': None, 'design': done, **named}
        # 084B2c (review r1 3): the key of the review whose verdict delivers this Job (`native_handoffs.review_roles`,
        # by its frozen records; None when it has none), so a reader takes READY from that stage whatever its key.
        job["delivery_review"] = delivered.get(job['job_id'])
        # 092 M3: the Run's cross-team mail holds -- a launch held on a conversation too long for one phase input,
        # and (plan 3.3) the messages a Run with an accepted delivery verdict never handled -- with their exits.
        mail_facts = _mail_facts(store, operations, job)
        if mail_facts:
            job["mail"] = mail_facts
        job["owner_decisions"] = snapshot["owner_decisions"][job["job_id"]]
        questions = snapshot["owner_questions"][job["job_id"]]
        if questions:
            job["owner_questions"] = questions
    version = documents.STATUS_SCHEMA
    if snapshot["manual_jobs"]:
        from . import manual_status
        jobs = manual_status.combine(jobs, snapshot["manual_jobs"])
        version = documents.MANUAL_STATUS_SCHEMA
    # SCH-2h: host phases from their own journalled records; host Runs have no stages.
    from . import host_phases
    jobs = host_phases.attach(store, jobs)
    if any(job.get("host") for job in jobs):
        version = documents.MANUAL_STATUS_SCHEMA
    # 023: completed shutdown ends unfinished phases for readers, without
    # rewriting the stage/episode journals or feeding display state into the
    # cancellation reconciler. Keep recorded outcomes and all runtime evidence.
    for job in jobs:
        if (job.get("cancellation") or {}).get("shutdown") == "complete":
            for stage in job["stages"]:
                if stage["state"] not in ("completed", "changes-requested", "exceptional", "cancelled"):
                    stage["state"] = "cancelled"
                stage["owner_start_required"] = False
    # 03H: visibility belongs to the Job (Work); its Runs follow it, and a
    # superseded Run is never archived on its own (it leaves the default view, 03L).
    from . import job_archive
    work_archives, visibility = job_archive.decide(jobs, snapshot["archives"], snapshot["legacy_archives"], complete=getattr(store, "_status_selected_jobs", None) is None)
    for job in jobs:
        job["archived"], receipt = visibility[job["job_id"]]
        if receipt:
            job["archive_receipt"] = receipt
    selected = getattr(store, '_status_selected_jobs', None)
    if selected is not None:
        jobs = [job for job in jobs if job['job_id'] in selected]
    unattached = _temp_space_remainders(store, jobs)
    unstarted = _temp_space_unstarted(store)
    return documents.status(
        schema=version, observed_at=observed_at,
        incarnation=store.incarnation,
        # WHETHER THE CANONICAL STORE WAS READ AT ALL. A status assembled
        # without the manager can still report what was submitted and what
        # this store received receipts for, and saying so is the difference
        # between "nothing is running" and "nobody looked".
        canonical=operations.canonical, jobs=jobs, **({"work_archives": work_archives} if work_archives else {}),
        **({"temp_space_remainders": unattached} if unattached else {}),
        **({"temp_space_unstarted": unstarted} if unstarted else {})), store


# 06L: the owner-item outcomes whose reason a FAILED Run shows. A given-up
# analysis is delivered `analysis-failed`; an `analysis-cancelled` item an
# earlier build delivered for a result frozen `cancelled` (its Job not
# cancelled) carries the same kind of reason and is shown the same way.
GIVEN_UP_OUTCOMES = ("analysis-failed", "analysis-cancelled")


def _decision_records(store, job_id):
    """Display-only operands from canonical owner journals, in the status read view.

    A latest hold remains external; approval/denial supersedes that hold. No
    diagnostic text is inspected and no recovery action is issued by this read.
    """
    from . import retained_recovery, publication_recovery, failure_analysis, main_thread
    records = []
    latest = {}
    # The owner's public list sorts operation identity, not commit order.
    # Main-thread's journal reader is chronological, including equal timestamps.
    for record in main_thread._records(store, retained_recovery.DECISION_KIND, job_id):
        if record["job_id"] == job_id:
            latest[record["failure_key"]] = record
    for key, failure in failure_analysis.failures_of(store).items():
        if failure["job_id"] != job_id:
            continue
        decision = latest.get(key)
        item = failure_analysis.owner_item_of(store, key)
        if item is not None or decision is not None:
            records.append(dict(kind="recovery", phase=failure["stage_id"], failure_key=key,
                                state="pending" if decision is None else decision["disposition"],
                                expected=retained_recovery.expected_facts(store, key), decision=decision,
                                # 05S round 6: an analysis that was given up says so
                                # where its Run's failure is shown (`item`: the owner
                                # item's outcome and its reason), present only then.
                                **({"item": {"outcome": item["outcome"], "why": item["why"]}}
                                   if item is not None and item["outcome"] in GIVEN_UP_OUTCOMES else {})))
    latest_publication = {}
    for record in main_thread._records(store, publication_recovery.DECISION_KIND, job_id):
        latest_publication[record["attempt_id"]] = record
    for record in latest_publication.values():
        records.append(dict(kind="publication", phase=record["stage_id"], episode=record["episode"],
                            attempt_id=record["attempt_id"], state=record["disposition"], decision=record))
    return records


def _job_limits(snapshot, job_id):
    """One Job's effective ceilings, resolved through the generation it was
    ADMITTED under rather than through this build's current constants.

    The admitted row comes from the materialized view rather than from a fresh
    read: a Job's ceilings are immutable once recorded, but reading them at a
    second moment is how a Job could be reported whose row the first moment
    did not have.
    """
    held = snapshot["limits"][job_id]
    return execution_limits.resolved(held["requested"],
                                     held["compatibility_generation"])


def _integration_of(store, job_id):
    """`{"integration": receipt}` or `{"integration_declined": receipt}` when the
    owner recorded that disposition (W386746: at most one), else nothing."""
    from . import job_integration, successful_done
    marked = successful_done.owner_receipt(store._connection, job_id)
    result = {"successful_done": dict(kind="owner-marked", receipt=marked)} if marked else {}
    receipt = job_integration.receipt_of(store, job_id)
    if receipt is not None:
        return dict(result, integration=receipt)
    declined = job_integration.declined_of(store, job_id)
    return result if declined is None else dict(result, integration_declined=declined)


def _mail_facts(store, operations, job):
    """092 M3: `{held (with its `reason`), unhandled, exits}` for one Run, each member only when it applies; {} for a Run with neither.
    `held` only while the held attempt is a current attempt of a stage (the phase was not started again);
    `unhandled` is asked (`mail_delivery.unhandled`, through the operations' control read) only of a Run whose
    delivery review recorded an accepted, importable verdict -- the one READY would otherwise be read from. A
    superseded or cancelled Run owes neither. WHILE ITS REPLACEMENT IS IN PROGRESS (09T: `run_replacement.pending`,
    the one predicate integration refuses on) an accepted Run keeps its DECISION independently of mail -- settling
    its last message does not make it READY -- and `replacement` names that Run with its own exits
    (`mail_delivery.replacement_exits`); the replacement exit, already taken, is not offered again. `exits` are the
    standing ones; the replacement is added where it would be accepted (`mail_delivery.exits_now`, with the Authority)."""
    from . import mail_delivery, run_replacement
    if job.get("superseded") or job.get("cancellation") is not None:
        return {}
    replacement = job.get("replacement") or {}
    work = next((stage.get("work_id") for stage in job["stages"] if stage.get("work_id")), None) or "<job>"
    facts = {}
    held = mail_delivery.held_of(store, job["job_id"])
    current = {stage.get("attempt_id") for stage in job["stages"] if stage.get("attempt_id")}
    if held and held[-1]["attempt_id"] in current:
        found = mail_delivery.peers(store, held[-1])
        facts["held"] = dict(held[-1], reason=mail_delivery.TOO_LONG, note=mail_delivery.unclosable(held[-1], found).strip(),
                             exits=mail_delivery.held_exits(held[-1], work, mail_delivery.selector(store), found))
    read = getattr(operations, "mail_unhandled", None)
    accepted = [stage for stage in job["stages"] if stage.get("kind") == job.get("delivery_review")
                and (stage.get("review_verdict") or {}).get("disposition") == "accepted"
                and (stage.get("review_verdict") or {}).get("importable") is True]
    if read is not None and accepted:
        waiting = read(store, job["job_id"])
        if waiting:
            facts["unhandled"] = waiting
            facts["exits"] = mail_delivery.unhandled_exits(work, [one["message_id"] for one in waiting],
                                                           mail_delivery.selector(store))
    fenced = run_replacement.pending(store._connection, job["job_id"]) if accepted else None
    if fenced is not None:
        state = (replacement.get("state") if replacement.get("run_id") == fenced["job_id"] and replacement.get("state")
                 else "admitted" if fenced["admitted"] else "pending")
        facts["replacement"] = dict(run_id=fenced["job_id"], state=state, admitted=fenced["admitted"],
                                    exits=mail_delivery.replacement_exits(fenced, work, mail_delivery.selector(store)))
    return facts


def _with_review_verdict(stage, operations, review):
    """W385263: a review stage's matching verdict, read by the operations' owner.

    ONLY A SURFACE THAT HOLDS A CONTROL STORE CAN ANSWER, so the member is
    added only when `operations` has the read (`reading._ReadOnly` and
    `reading._Observing`); `Unobserved` has none and the member stays absent,
    which says "not looked" rather than "no verdict". The attempt and the
    reviewer's assignment generation are the ones this very document reports.
    """
    read = getattr(operations, "review_verdict", None)
    if read is None or not review:
        return stage
    assignment = (stage.get("runtime") or {}).get("assignment") or {}
    verdict = read(attempt_id=stage.get("attempt_id"),
                   generation=assignment.get("generation"))
    return documents.stage_status(**stage, review_verdict=verdict)


def _owner_start_after_answer(entry, held):
    """A MANUAL continuation needs a new Start, even if its old attempt was allowed."""
    request = entry.get("handoff")
    if not entry.get("manual_takeover") or entry["state"] != "awaiting-answer" or not request or entry.get("continuation") or entry.get("owner_start_pending"):
        return False
    return any(other["stage"]["job_id"] == entry["stage"]["job_id"] and other["state"] == "answered"
               and (other.get("answer") or {}).get("request_id") == request["message_id"]
               and (other.get("answer") or {}).get("disposition") == "answer"
               for other in held.values())


def _admit_acceptance(store, entry, live):
    """02P: the offer is decided by the SAME predicate as the refusal.

    The control store says whether the frozen hold is acceptable ("available");
    this keeps that word only when `owner_settlement.acceptance_admissible`
    also admits the Job-store half (live, unsettled, not cancelled).
    """
    from . import owner_settlement
    observed = entry.get("observed")
    runtime = observed.get("runtime") if type(observed) is dict else None
    if type(runtime) is not dict or runtime.get("model_attribution_acceptance") != "available":
        return
    attempt = entry.get("attempt") or {}
    admitted = live is not None and owner_settlement.acceptance_admissible(
        store, {"job_id": entry["stage"]["job_id"], "stage_id": entry["stage"]["stage_id"],
                "attempt_id": live["attempt_id"], "episode": live["episode"]}, hold_refusal=None)[0]
    if not admitted or attempt.get("attempt_id", live["attempt_id"]) != live["attempt_id"]:
        runtime = {key: value for key, value in runtime.items() if key != "model_attribution_acceptance"}
        entry["observed"] = dict(observed, runtime=runtime)


def _worker_identity(configured, runtime):
    """05C (SCH-3b): the attempt's worker identity as configured, with the
    provider-reported models when available; 08A (D50): with no provider selection recorded yet, the producer's
    own identity for the runtime's record -- pending (the provider has not started) while the runtime has not
    started, never `unconfirmed` before anything could be reported; unconfirmed once it ran without one."""
    from ..worker_manager import model_attribution
    runtime = runtime if type(runtime) is dict else {}
    reported = runtime.get("model_identity")
    return dict(configured, **(reported if type(reported) is dict
                               else model_attribution.reported_identity(None, runtime or None, selected=False)))


def _published_deferral(entry):
    """The stage's reasons as published. Job 09C: A REFUSED CONCLUDE'S COMMANDS (09A) LEAD OUT OF IT ONLY WHILE THE
    LIVE EPISODE STILL OWES THAT CONCLUDE -- the stage is `answering` (`EXCHANGE_OWED`) or its registered ending is
    unsettled. Once an owner act ended the attempt between ticks the reason stays as it is recorded (an unregistered
    conclude's reason is never called settled, `_settled_acts`), but its exits name acts that are over (a log already
    set aside, a start already settled), so it carries none."""
    held = entry.get("deferral")
    live = entry.get("episode")
    if not held or live is None:
        return held
    ending = entry.get("ending")
    if EXCHANGE_OWED.get(entry["state"]) == "conclude" or (ending is not None and not ending.get("settlement")):
        return held
    return [{key: value for key, value in one.items() if key != "exits"}
            if one["act"] == "conclude" and one["episode"] == live["episode"] else one for one in held]


def _stage_status(entry, held):
    """One stage's reported document, composed from already-read rows.

    W319114: IT READS NOTHING. The allocation axis used to be fetched here,
    after the projection had been derived and the Job rows read, so a status
    could name one episode's attempt beside a reservation belonging to the
    next one. Both now travel on the entry `materialized` built.
    """
    stage = entry["stage"]
    live = entry["episode"]
    observed = entry["observed"]
    frozen = observed.get("output")
    runtime = observed.get("runtime")
    allocations = entry["allocations"]
    allocation = entry["allocation"]
    return documents.stage_status(
        **({"settlement": entry["settlement"]} if entry.get("settlement") else {}),
        # Integration's held state projects as exceptional but is not a terminal
        # failure. Do not mask the earlier canonical failure guards.
        owner_start_required=_owner_start_after_answer(entry, held),
        # 05S round 6: a held integration whose result's judging was given up says why.
        **({"judgment_failed": observed["integration"]["judgment_failed"]} if (observed.get("integration") or {}).get("judgment_failed") else {}),
        integration_hold=((observed.get("integration") or {}).get("target_hold")
                          if live is not None and not (entry.get("managed_failure") or {}).get("settled")
                          and observed.get("start_failure") is None and observed.get("preparation_failure") is None
                          and not any(record["state"] == "refused" for record in entry["receipts"].values()) else None),
        owner_start_history=entry.get("owner_start_history", []), owner_starts=entry.get("owner_starts", []), owner_start_pending=entry.get("owner_start_pending", []),
        stage_id=stage["stage_id"], job_id=stage["job_id"],
        kind=stage["kind"], state=entry["state"], work_id=stage["work_id"],
        profile_name=stage["profile_name"],
        profile_digest=stage["profile_digest"],
        # THE CURRENT ATTEMPT, AND NULL WHEN THERE IS NONE. A stage between an
        # ending and its replacement genuinely has no offer, and naming the
        # ended one here would report a finished attempt as the live one --
        # which is the projection half of the defect this Work corrects.
        episode=live["episode"] if live is not None else None,
        offer_id=live["offer_id"] if live is not None else None,
        attempt_id=live["attempt_id"] if live is not None else None,
        # 007: THE WORKER MANAGER'S CLAIM, published only when the canonical observation found it held by this
        # live episode's own offer. Optional; admission evidence when this read's Job snapshot lacks the admit receipt.
        **({"claim": {"episode": live["episode"], "attempt_id": live["attempt_id"], "offer_id": live["offer_id"]}}
           if live is not None and observed.get("claimed_by") is not None and observed["claimed_by"] == live["offer_id"] else {}),
        # AND THE WHOLE HISTORY BESIDE IT. The abandoned episode keeps its
        # identities and its ending here, so a recovered stage shows what
        # happened to it rather than only where it got to.
        episodes=[documents.stage_episode(**record)
                  for record in entry["history"]],
        # W103076: HOW MANY ROUNDS THIS STAGE HAS ALREADY GIVEN BACK, counted
        # from the history rather than stored. An operator reading a stage that
        # is `queued` on episode three needs to see that two rounds were
        # reviewed and returned; the episodes are all there, but a count of the
        # correction endings is the one number the question actually asks for.
        corrections=len([record for record in entry["history"]
                         if record["ended_state"]
                         in documents.CORRECTION_ENDINGS]),
        allocation=allocation, allocations=allocations,
        **({"worker_identity": _worker_identity(entry.get("worker_identity"), runtime)} if entry.get("worker_identity") else {}),
        **({"served_by": entry["served_by"]} if entry.get("served_by") else {}),
        **({"attempt_tier": _attempt_tier(entry["attempt_tier"])} if entry.get("attempt_tier") else {}),
        # 05Q (review r2): and every EARLIER attempt's, by attempt id, so a
        # historical attempt is shown with the tier scale, model@level and
        # level basis it was recorded with.
        **({"attempt_tiers": {key: _attempt_tier(value) for key, value in sorted(entry["attempt_tiers"].items())}}
           if entry.get("attempt_tiers") else {}),
        gates=gates_of(stage, held),
        receipts=[documents.receipt(
            stage_id=record["stage_id"], episode=record["episode"],
            act=record["act"],
            operation_id=record["operation_id"], state=record["state"],
            recorded_at=record["recorded_at"],
            detail=json.loads(record["detail"]))
            for _, record in sorted(entry["receipts"].items())],
        # W197661: WHY AN OWED ACT DID NOT HAPPEN, beside the state and never
        # deciding it. `null` is "nothing is outstanding", which is a different
        # answer from a stage that has never been asked to do anything.
        deferral=_published_deferral(entry),
        # W81857: THE EXCHANGE, REPORTED AS THE DEPLOYMENT ANSWERED IT and
        # never resolved, opened or walked here. `null` says this control plane
        # holds no exchange read, which is a different answer from an exchange
        # that has been read and carries no command yet.
        exchange=(observed.get("exchange")
                  if type(observed.get("exchange")) is dict else None),
        runtime={"runtime_id": runtime.get("runtime_id"),
                 **({"model_attribution": runtime["model_attribution"]} if "model_attribution" in runtime else {}),
                 **({"model_attribution_hold": runtime["model_attribution_hold"]} if "model_attribution_hold" in runtime else {}),
                 **{key: runtime[key] for key in ("model_attribution_acceptance", "provider_failure", "model_identity", "kept_work") if key in runtime},
                 "execution_runtime": runtime.get("execution_runtime"),
                 "cleanup": runtime.get("cleanup"),
                 "assignment": runtime.get("assignment"),
                 # SAFE LOCATORS AND NOTHING ELSE. The activity projection is
                 # a count of observed bytes and the instant they were
                 # received; approver ruling M61707 makes it diagnostic, so
                 # nothing here branches on it.
                 "activity": observed.get("activity")}
        if type(runtime) is dict else None,
        # The frozen result's artifacts carry the manager's own locators. They
        # are reported as the manager recorded them and are not resolved,
        # opened or walked here.
        artifacts=frozen.get("artifacts") if type(frozen) is dict else None,
        # W333486 review340349 blocker 1: THE COMPOSED ATTEMPT DIAGNOSTIC,
        # REPORTED AND BRANCHED ON BY NOTHING. `null` says nobody looked,
        # which is a different answer from a cause that was composed and came
        # back `unknown`. The stage state above is what the existing axes
        # decided and this member does not touch it: a diagnostic cause is not
        # an acceptance and must not become a second route to `exceptional`.
        #
        # W385424: THE SAME RULE COVERS THE WORKER-DECLARED AXIS the producer
        # now carries beside the cause. The whole composed document travels,
        # unread and unedited here, because this leaf answers no question the
        # Worker Manager owns -- and a worker's own account of its ending must
        # not decide a stage state either. `exceptional` keeps coming from the
        # frozen disposition through `_DISPOSITIONS` and from nowhere else.
        attempt_diagnostics=observed.get("diagnostics"),
        diagnostic_degradation=observed.get("diagnostic_degradation"),
        # W386766: A SETTLEMENT REMOVAL AND WHAT IT RETAINED of the ending, as the Worker Manager recorded them.
        **({"removal": observed["removal"]} if type(observed.get("removal")) is dict else {}))
