"""W383217 / DESIGN LIM-5: the persisted finite control of one Job.

WHAT THIS OWNS. One versioned CONTROL PROFILE per Job -- the admitted
correction-round allowance and the stage/Job wall deadlines -- journalled in
this store INSIDE the submission that admits the Job, so a Job and its
control are one durable fact or none. The deadlines are DERIVED from durable
origins this store already holds: the Job's own `submissions.recorded_at`
(durable accepted creation, queue time included) and, per stage, the Worker
Manager's OWN journalled instant of the stage's `admit` operation as this
store carries it in the admit receipt's `detail.settled_at`. That instant is
the execution admission before preparation; a delayed reply or a restart
adoption records the same owner instant, and the earliest over all episodes
of a stage is the origin, so a replacement or a correction never resets it.

THE TRUSTED CLOCK MODEL. Immutable origins are not enough: a clock that
reads origin+200 and then origin+100 is still "after the origin" and would
lose a hundred known seconds. So this store persists a monotonic WATERMARK
(`meta` key `control.watermark`): the latest instant any control evaluation
of this store observed. Known elapsed time is measured from the LATER of the
clock and the watermark; a clock earlier than the watermark is `uncertain`
-- a rollback, or a restart on another clock basis -- which HOLDS new
admission and is reported, while deadlines the watermark already reached stay
reached and every fence and its reconciliation continue untouched.

THE TRIGGER IS DETERMINISTIC. `deadline_at` is origin plus the profile's
seconds, derived from durable rows, so every observer -- this incarnation,
the next one, a concurrent sweep -- derives the same instant and the expiry
record is signed over it. The record's observation instant is evidence of
when a manager noticed, never a substitute for the trigger: the shutdown
bound runs from the deadline, and a manager that was not serving reports the
gap rather than continuous enforcement.

WHAT IT DOES NOT OWN. Cessation, outputs, verdicts and settlement. A reached
deadline is carried out through `cancellation`: the expiry record is one more
fence the existing owners read, and the serving sweep orders exact-generation
cessation through the owners that already prove whether anything ceased.
"""

from ..records import read_rows

import json
from datetime import datetime, timezone

from ..contracts import ContractRefusal
from ..contracts.errors import name_value
from ..worker_manager import boundaries
from .store import job_signature

__all__ = ["CONTINUATIONS", "CONTROL_KIND", "EXPIRY_KIND",
           "NATIVE_HANDOFF_PROFILE", "HEAVY_NATIVE_HANDOFF_PROFILE",
           "SUCCESSOR_RECOVERY_PROFILE", "PUBLICATION_RECOVERY_PROFILE",
           "PUBLICATION_STAGE_KIND", "RECOVERY_PROFILES",
           "RECOVERY_PROFILE_OWNERS", "SUB_BOUNDS",
           "sub_bound_of", "stage_sub_bound_in", "PROFILES", "PROFILE_MEMBERS",
           "continuation_allowance", "continuations_used_in",
           "refuse_continuation",
           "TRIGGERS", "TIMING", "WATERMARK_KEY", "control_operation_id",
           "expiry_operation_id", "owned_control", "resolved", "agreeing",
           "record_within", "control_in", "control_of", "controls_of",
           "RESUME_ALLOWANCE_KIND", "RESUME_ALLOWANCE_POLICY", "RESUME_ALLOWANCE_POLICIES",
           "reserve_resume", "reconcile_resume", "resume_reservation_in",
           "resume_allowance_in", "resume_allowance_seconds", "resume_permitted",
           "expiry_in", "expiry_of", "expiries_of", "watermark_in",
           "advance_watermark", "observe", "job_origin_in",
           "stage_origin_in",
           "evaluate", "closing", "closed_of", "refuse_closed",
           "refuse_uncertain", "require_ordinary_profile",
           "closed_message", "rounds_used_in",
           "DEFAULT_CORRECTION_ROUNDS", "MAX_CORRECTION_ROUNDS",
           "configured_rounds", "correction_allowance_in",
           "refuse_round", "expire", "reported", "report"]

CONTROL_KIND = "job.control"
EXPIRY_KIND = "job.expire"
WATERMARK_KEY = "control.watermark"
TRIGGERS = ("stage-deadline", "job-deadline")
TIMING = ("trusted", "uncertain")
UNITS = "seconds"

# THE FROZEN PROFILES, in the shape `execution_limits.GENERATIONS` keeps and
# for the same reason: a profile a Job was admitted under is never edited; a
# changed policy is a new entry. The first documentation profile is owner
# E383183 / DESIGN LIM-5 exactly: one implementation and one independent
# review with zero correction rounds, 4800 s per stage from execution
# admission, 9960 s per Job from durable accepted creation, 3600 s per
# provider invocation and 900 s per verification command.
PROFILE_MEMBERS = ("correction_rounds", "stage_seconds", "job_seconds",
                   "provider_turn_seconds", "verification_command_seconds")

# The one profile W385331 adds, named once so no caller spells it twice.
NATIVE_HANDOFF_PROFILE = "native-handoff/1"
HEAVY_NATIVE_HANDOFF_PROFILE = "native-handoff-heavy/1"
# W385624 / DESIGN REC-8: the finite control of one RETAINED-RECOVERY
# verification/review successor. Owner M385612 approved the definition record
# `stage1-verification-review/1` (`a4be8b48`'s sibling,
# `5a6a420e416caab0942f9709939ae01f1f2d9dabbd13e09ff3b03ea08d2932fb`), and
# `retained_recovery` holds those exact bytes and proves at import that this
# entry states the same five bounds. A NEW immutable entry rather than a reuse
# of `documentation/1`, which happens to carry the same numbers: a Job's
# control profile is the policy it was ADMITTED under, and two different owner
# approvals sharing one name would make the admitted policy unattributable.
SUCCESSOR_RECOVERY_PROFILE = "stage1-verification-review/1"
# W385695 / DESIGN REC-9: the finite control of one OUTPUT-PUBLICATION
# recovery Job. Owner-selected in the consolidated FINDING entry, and a NEW
# immutable entry for `SUCCESSOR_RECOVERY_PROFILE`'s reason: a Job's control
# profile is the policy it was ADMITTED under, and two different owner
# approvals sharing one name would make the admitted policy unattributable --
# even though four of the five numbers here are `documentation/1`'s.
#
# WHAT IS DIFFERENT ABOUT IT is not in `PROFILE_MEMBERS` at all: it is the
# PUBLICATION STAGE'S OWN SUB-BOUND, which lives in `SUB_BOUNDS` below for
# exactly the reason the continuation allowance lives in `CONTINUATIONS` --
# `PROFILE_MEMBERS` is closed and is what `resolved()` projects, so a sixth
# member would change the resolved bytes of every profile that was already
# admitted.
PUBLICATION_RECOVERY_PROFILE = "output-publication-review/1"
# THE ONE SPELLING OF THE PUBLICATION STAGE KIND THIS MODULE COMPARES. It is
# here rather than imported from `documents` because `documents` imports THIS
# module, and `documents` proves the two agree at its own import -- so there
# is one spelling and a drift is a failing import rather than a sub-bound that
# silently stops applying.
PUBLICATION_STAGE_KIND = "publication"
# EVERY PROFILE AN ORDINARY SUBMISSION MAY NOT NAME. `require_ordinary_profile`
# reads this tuple rather than one profile, which is the correction the
# checkpoint-1 documentation needed: a guard that named one recovery policy
# while a second existed would have let an ordinary create/submit/fresh-attempt
# admit a Job under the publication recovery's own finite control.
RECOVERY_PROFILES = (SUCCESSOR_RECOVERY_PROFILE, PUBLICATION_RECOVERY_PROFILE)
# WHICH OWNER ADMITS EACH, named so the refusal says where to go instead of
# only that this door is shut. The words are the admission operations' own.
RECOVERY_PROFILE_OWNERS = {
    SUCCESSOR_RECOVERY_PROFILE: "retained-recovery successor admission",
    PUBLICATION_RECOVERY_PROFILE: "output-publication-recovery admission",
}


def require_ordinary_profile(control):
    """Recovery policy is admitted only by its own recovery owner.

    ONE GUARD OVER EVERY RECOVERY PROFILE, and it is the ONLY thing standing
    between an ordinary submission and a finite control that belongs to an
    owner decision. `submission.submit`, `templates` and `fresh_attempt` all
    call it; the recovery owners reach the atomic writer that does not.

    W385695 WIDENED IT FROM ONE PROFILE TO THE TABLE. It named REC-8's
    profile alone, so the day REC-9's was added an ordinary create, submit or
    fresh attempt could have admitted a Job under the publication recovery's
    own finite control -- and `publication_recovery`'s module documentation
    claimed a guard over it that did not exist. One table, read here.
    """
    profile = (control or {}).get("profile")
    if profile in RECOVERY_PROFILES:
        raise ContractRefusal(
            "refused", "precondition",
            f"{profile} requires {RECOVERY_PROFILE_OWNERS[profile]}: a "
            f"recovery's finite control is admitted only through the owner "
            f"that selected it, and never by an ordinary creation, "
            f"submission or fresh attempt. A Job admitted under it without "
            f"that owner's decision is a recovery nobody approved")


PROFILES = {
    "documentation/1": {"correction_rounds": 0, "stage_seconds": 4800,
                        "job_seconds": 9960, "provider_turn_seconds": 3600,
                        "verification_command_seconds": 900},
    # W385331: THE MINIMAL HANDOFF-CAPABLE PROFILE, and a NEW entry rather
    # than a widened `documentation/1` -- which is this table's standing rule
    # ("a profile a Job was admitted under is never edited") and the slice's
    # own instruction in the same words: add a new immutable profile revision,
    # do not widen documentation/1 in place.
    #
    # EVERY NUMBER HERE IS `documentation/1`'S, UNCHANGED. Zero code-correction
    # rounds, 4800 s per stage, 9960 s per Job, 3600 s per provider invocation
    # and 900 s per verification command. What this profile adds is ONE
    # RESOLVED CONTINUATION, and that allowance is deliberately NOT a member of
    # this document -- see `CONTINUATIONS` below.
    NATIVE_HANDOFF_PROFILE: {"correction_rounds": 0, "stage_seconds": 4800,
                             "job_seconds": 9960,
                             "provider_turn_seconds": 3600,
                             "verification_command_seconds": 900},
    # Owner M385638: a new immutable duration selection, not an extension
    # of any admitted Job. Clarification/correction policy stays unchanged.
    HEAVY_NATIVE_HANDOFF_PROFILE: {"correction_rounds": 0, "stage_seconds": 9000,
                                   "job_seconds": 21600,
                                   "provider_turn_seconds": 7200,
                                   "verification_command_seconds": 900},
    # Owner M385612, through STAGE-1-CONTRACT.md section 5: overall 9960 s
    # including queue from the accepted successor admission, 4800 s per stage
    # from each stage's own execution admission, 3600 s per review provider
    # invocation, 900 s per verification command (the approved corrected
    # verifier and the review's own required verification alike), and ZERO
    # automatic corrections and retries.
    SUCCESSOR_RECOVERY_PROFILE: {"correction_rounds": 0,
                                 "stage_seconds": 4800,
                                 "job_seconds": 9960,
                                 "provider_turn_seconds": 3600,
                                 "verification_command_seconds": 900},
    # Owner M385703 and the consolidated W385695 selection: overall 9960 s
    # including queue from the durable recovery admission, 4800 s per stage
    # from each stage's own execution admission, 3600 s per REVIEW provider
    # invocation including its investigation and tests, 900 s per reviewer
    # verification command, and zero automatic corrections, retries and
    # continuations. The publication stage's additional 900 s sub-bound is in
    # `SUB_BOUNDS`.
    PUBLICATION_RECOVERY_PROFILE: {"correction_rounds": 0,
                                   "stage_seconds": 4800,
                                   "job_seconds": 9960,
                                   "provider_turn_seconds": 3600,
                                   "verification_command_seconds": 900},
}

# -- the per-stage sub-bound, in its own frozen table ------------------------
#
# W385695 / DESIGN REC-9. ONE PROFILE, ONE STAGE KIND, ONE CEILING, and it is
# an ABSOLUTE BOUND FROM A DURABLE ORIGIN rather than a worker-local timer:
# `evaluate` derives it from the SAME `stage_origin_in` instant the stage
# deadline is derived from -- the Worker Manager's own journalled instant of
# the stage's `admit` operation -- so a restarted worker, a replacement
# episode and a second observer all derive the same wall. The contract states
# the negative in both directions and so does this: "it is not merely a
# worker-local 900 s timer reset by restart".
#
# A SUB-BOUND IS NARROWER THAN THE STAGE IT IS INSIDE, never wider, and that
# is proved at import below rather than trusted.
SUB_BOUNDS = {
    PUBLICATION_RECOVERY_PROFILE: {PUBLICATION_STAGE_KIND: 900},
}
for _profile, _bounds in SUB_BOUNDS.items():             # pragma: no branch
    for _kind, _seconds in _bounds.items():
        if _profile not in PROFILES \
                or _seconds > PROFILES[_profile]["stage_seconds"] \
                or _seconds > PROFILES[_profile]["job_seconds"] \
                or _seconds <= 0:                         # pragma: no cover
            raise AssertionError(
                f"the {_profile} sub-bound for a {_kind} stage states "
                f"{_seconds} seconds, which is not a finite ceiling inside "
                f"the stage and Job it is inside")
del _profile, _bounds, _kind, _seconds


def sub_bound_of(profile, kind):
    """The additional seconds one profile bounds one stage KIND at, or None.

    `None` IS THE ORDINARY ANSWER and is not a missing policy: a profile that
    states no sub-bound for a kind bounds that stage at `stage_seconds`, which
    is the only ceiling every Job before this revision ever had.
    """
    return SUB_BOUNDS.get(profile, {}).get(kind)


def stage_sub_bound_in(connection, job_id, stage_id):
    """ONE stage's absolute sub-bound, derived from durable rows. A read.

    Answers the profile, the seconds, the ORIGIN instant and the derived
    absolute deadline -- or `None` when this Job's profile bounds this stage
    kind no further. `restart_resets` is reported as `False` in the document
    rather than left to a reader's charity, because the thing this bound must
    never be is a clock a process restart moves.
    """
    control = control_in(connection, job_id)
    if control is None:
        return None
    row = connection.execute(
        "SELECT kind FROM stages WHERE stage_id = ? AND job_id = ?",
        (stage_id, job_id)).fetchone()
    if row is None:
        return None
    seconds = sub_bound_of(control["profile"], row["kind"])
    if seconds is None:
        return None
    origin = stage_origin_in(connection, stage_id)
    certain = origin is not None and origin != "uncertain"
    return {"profile": control["profile"], "stage_id": stage_id,
            "kind": row["kind"], "seconds": seconds, "units": UNITS,
            "origin": origin if certain else None,
            "origin_is": "the persisted stage execution admission",
            "restart_resets": False,
            "deadline_at": _deadline(origin, seconds) if certain else None}
CONTROL_MEMBERS = ("profile",)

# -- the continuation allowance, in its own table ----------------------------
#
# W385331. A SEPARATE FROZEN TABLE AND DELIBERATELY NOT A SIXTH
# `PROFILE_MEMBERS` ENTRY, for exactly the reason `role_contract` keeps its
# template binding out of `templates.TEMPLATE_MEMBERS`: that tuple is closed
# and it is what `resolved()` projects, so adding a member to it would have
# added one to `documentation/1`'s resolved document too -- and the resolved
# document of an already admitted profile is the policy a running Job is
# admitted under. Keeping documentation/1 immutable means keeping its BYTES
# immutable, not only its numbers.
#
# ZERO IS THE ANSWER FOR EVERY PROFILE THAT DOES NOT NAME ONE, and it is
# written out for `documentation/1` rather than defaulted, because "this
# profile permits no continuation" is a policy statement and a missing key is
# not one.
#
# WHAT A CONTINUATION IS NOT. It is not a correction round: it consumes no
# correction allowance, it resets no stage or Job clock, and
# `rounds_used_in` -- which counts `CORRECT_KIND` operations -- cannot see it.
# A profile with one continuation and zero correction rounds is therefore
# exactly what the slice selects: one more implementation invocation and its
# necessary response invocation, and still no code-correction round.
CONTINUATIONS = {"documentation/1": 0, NATIVE_HANDOFF_PROFILE: 1,
                 HEAVY_NATIVE_HANDOFF_PROFILE: 1,
                 # W385624: ZERO, written out rather than defaulted, because
                 # "this profile permits no continuation" is the owner's
                 # policy statement and a missing key is not one. The approved
                 # definition says zero automatic retries and zero automatic
                 # corrections; a recovery round is a new owner decision.
                 SUCCESSOR_RECOVERY_PROFILE: 0,
                 # W385695: zero, written out for the same reason. The owner
                 # selected zero corrections, retries and continuations; a
                 # further publication is a new owner decision.
                 PUBLICATION_RECOVERY_PROFILE: 0}


# -- the resume allowance, as its own versioned admission policy -------------
#
# Job 05K, owner ruling 2026-12-16 (2b and option C; review r3 F1). A
# best-effort resume never shares time: the resumed attempt has the full
# provider-turn bound, and when it is discarded ONE fresh successor attempt
# has the full bound again. A profile's stage and Job walls were sized for one
# such attempt, so a Job admitted from this policy on has each wall moved by
# one provider-turn bound plus the cleanup reserve for every attempt of it
# that ended `resume-discarded` -- the stage's own wall for its own discarded
# resumes, the Job's wall for all of them.
#
# IT IS A NEW RECORD AND NEVER AN EDIT. The policy is journalled beside the
# control in the Job's own admission transaction, under its own operation, and
# the frozen profile tables and the control record's bytes are unchanged. A
# Job whose control was admitted WITHOUT it keeps exactly the limits it was
# admitted under: its walls never move, and so it is never offered a resume
# (`resume_permitted`). A Job with no control has no wall to move.
RESUME_ALLOWANCE_KIND = "job.control.resume-allowance"
RESUME_ALLOWANCE_POLICY = "resume-allowance/1"
RESUME_ALLOWANCE_POLICIES = {
    RESUME_ALLOWANCE_POLICY: {"provider_turns": 1, "cleanup_seconds": 120},
}
RESUME_DISCARDED_ENDING = "resume-discarded"


def resume_allowance_operation_id(job_id):
    return f"{RESUME_ALLOWANCE_KIND}:{job_id}"


def resume_allowance_seconds(policy, resolved_control):
    """What ONE discarded resume moves a wall by, under one frozen policy."""
    held = RESUME_ALLOWANCE_POLICIES[policy]
    return held["provider_turns"] * resolved_control["provider_turn_seconds"] + held["cleanup_seconds"]


def resume_allowance_in(connection, job_id):
    return _committed(connection, resume_allowance_operation_id(job_id), RESUME_ALLOWANCE_KIND)


def resume_permitted(store, job_id):
    """Whether this Job's admitted allowances can pay for a discarded resume
    and its fresh successor: it has no control (no wall), or it was admitted
    under a resume allowance policy this build holds."""
    boundaries.identity(job_id, "a Job id")
    if control_in(store._connection, job_id) is None:
        return True
    held = resume_allowance_in(store._connection, job_id)
    return held is not None and held.get("policy") in RESUME_ALLOWANCE_POLICIES


RESUME_RESERVATION_KIND = "job.control.resume-reservation"
RESUME_RECONCILED_KIND = "job.control.resume-reconciled"
RESUME_CONSUMED, RESUME_RELEASED = "consumed", "released"


def reserve_resume(store, job_id, stage_id, attempt_id):
    """Reserve this Job's allowance for ONE resumed attempt, before its
    resume is decided (review r4 F1). From this record on the stage's
    wall and the Job's already include one fresh successor, so a resume that
    is discarded late cannot leave its successor less than a full attempt.

    True when the attempt may resume: the Job has no control (no wall to
    move), or the reservation is journalled (once per attempt; a replay
    answers it). False for a Job whose controls were admitted before the
    allowance policy: nothing is reserved and the attempt runs fresh."""
    boundaries.identity(job_id, "a Job id")
    boundaries.identity(attempt_id, "a runtime attempt id")
    if control_in(store._connection, job_id) is None:
        return True
    held = resume_allowance_in(store._connection, job_id)
    if held is None or held.get("policy") not in RESUME_ALLOWANCE_POLICIES:
        return False
    document = {"job_id": job_id, "stage_id": stage_id, "attempt_id": attempt_id, "policy": held["policy"]}
    store.transact(f"{RESUME_RESERVATION_KIND}:{attempt_id}", RESUME_RESERVATION_KIND,
                   job_signature(RESUME_RESERVATION_KIND, document), lambda connection: document)
    return True


def reconcile_resume(store, attempt_id, outcome):
    """Settle one reservation EXACTLY ONCE: `consumed` (the resume was
    discarded and its successor uses the allowance) or `released` (the
    attempt ended any other way and the walls return to where they were).
    The first record stands; a later call with either word answers it.
    `None` for an attempt that reserved nothing."""
    boundaries.identity(attempt_id, "a runtime attempt id")
    if outcome not in (RESUME_CONSUMED, RESUME_RELEASED):
        _refuse("a resume reservation is reconciled as consumed or released")
    if _committed(store._connection, f"{RESUME_RESERVATION_KIND}:{attempt_id}", RESUME_RESERVATION_KIND) is None:
        return None
    operation_id = f"{RESUME_RECONCILED_KIND}:{attempt_id}"
    held = _committed(store._connection, operation_id, RESUME_RECONCILED_KIND)
    if held is not None:
        return held
    document = {"attempt_id": attempt_id, "outcome": outcome}
    return store.transact(operation_id, RESUME_RECONCILED_KIND,
                          job_signature(RESUME_RECONCILED_KIND, document), lambda connection: document)


def resume_reservation_in(connection, attempt_id):
    """`None`, or the attempt's reservation with its `outcome`: `consumed`,
    `released`, or `None` while it is still reserved."""
    held = _committed(connection, f"{RESUME_RESERVATION_KIND}:{attempt_id}", RESUME_RESERVATION_KIND)
    if held is None:
        return None
    settled = _committed(connection, f"{RESUME_RECONCILED_KIND}:{attempt_id}", RESUME_RECONCILED_KIND)
    return dict(held, outcome=None if settled is None else settled["outcome"])


def _resume_extension(connection, job_id, policy, stage_rows):
    """{stage id: seconds} its resume reservations move its wall by; empty
    for a Job admitted without the allowance.

    A reservation counts from the moment it is made (before the resume) while
    its attempt is live, and for good once it is reconciled `consumed`. One
    reconciled `released` counts nothing. A reservation nobody reconciled
    (the manager died between the ending and the record) is read from its
    episode's own ending, so the answer never depends on that record's
    timing: `resume-discarded` is consumed, any other ending is released."""
    held = resume_allowance_in(connection, job_id)
    if held is None or held.get("policy") not in RESUME_ALLOWANCE_POLICIES:
        return {}
    each = resume_allowance_seconds(held["policy"], policy)
    moved = {}
    for stage_id in stage_rows:
        count = 0
        for row in read_rows(connection, 'episodes', columns=('attempt_id', 'ended_state'),
                             equal=(('stage_id', stage_id),)).fetchall():
            if row["attempt_id"] is None:
                continue
            reserved = resume_reservation_in(connection, row["attempt_id"])
            if reserved is None or reserved["outcome"] == RESUME_RELEASED:
                continue
            if reserved["outcome"] == RESUME_CONSUMED or row["ended_state"] in (None, RESUME_DISCARDED_ENDING):
                count += 1
        if count:
            moved[stage_id] = count * each
    return moved


def _refuse(message, *, category="refused", code="precondition"):
    raise ContractRefusal(category, code, message)


def control_operation_id(job_id):
    return f"{CONTROL_KIND}:{job_id}"


def expiry_operation_id(job_id):
    """ONE expiry per Job: the first deadline reached closes it, and a later
    observer of the same durable deadline replays rather than collides."""
    return f"{EXPIRY_KIND}:{job_id}"


# -- the submitted member ----------------------------------------------------

def owned_control(value):
    """The one member a Job states: which frozen profile it is admitted under.

    A profile this build does not carry is a STALE SELECTION and is refused
    rather than guessed, exactly as an unknown compatibility generation is.
    """
    taken = boundaries.document(value, "a Job's control",
                                required=CONTROL_MEMBERS)
    profile = boundaries.text(taken["profile"], "a Job's control profile")
    if profile not in PROFILES:
        _refuse(f"a Job's control profile is one of "
                f"{', '.join(sorted(PROFILES))}; this is "
                f"{name_value(profile)}. A profile this build does not hold "
                f"is a control it cannot enforce, and guessing one would "
                f"admit the Job under a policy nobody selected",
                category="integrity", code="schema")
    return {"profile": profile}


def resolved(profile):
    """The frozen numbers of one profile, with their units, as a document."""
    held = PROFILES[owned_control({"profile": profile})["profile"]]
    return {"profile": profile, "units": UNITS,
            **{member: held[member] for member in PROFILE_MEMBERS}}


def agreeing(control, limits):
    """The profile pins the per-invocation ceilings; a Job whose resolved
    execution limits say otherwise is refused at submit rather than admitted
    under two accounts of one ceiling. The profile enlarges nothing: these
    are the existing runner defaults, restated by the owner's selection.
    """
    held = resolved(control["profile"])
    bounds = limits["boundaries"]
    pairs = (("provider_turn", "provider_turn_seconds"),
             ("ordinary_verification", "verification_command_seconds"))
    for boundary, member in pairs:
        if bounds[boundary]["seconds"] != held[member]:
            _refuse(f"control profile {name_value(held['profile'])} pins "
                    f"{member} at {held[member]} {UNITS} and this Job "
                    f"resolves {boundary} to {bounds[boundary]['seconds']}; "
                    f"a Job is admitted under one account of its ceilings",
                    category="integrity", code="schema")
    return held


# -- the persisted record, written inside the submission ----------------------

def record_within(store, connection, *, job_id, control, limits):
    """Journal the control INSIDE the caller's admission transaction.

    The row is this store's operations journal, keyed per Job, so a store
    holding the Job without its control cannot exist and no schema changes.
    """
    from . import documents

    held = agreeing(control, limits)
    operation_id = control_operation_id(job_id)
    operands = {"job_id": job_id, "profile": held["profile"],
                "resolved": {member: held[member]
                             for member in PROFILE_MEMBERS}}
    record = documents.job_control_record(
        operation_id=operation_id, job_id=job_id, profile=held["profile"],
        resolved=held, admitted_at=store._now(),
        incarnation=store.incarnation)
    recorded = store.journal_within(connection, operation_id, CONTROL_KIND,
                                    job_signature(CONTROL_KIND, operands), record)
    # Job 05K: the resume allowance this Job is admitted under, in the same
    # act and as its own record; the control's bytes above are unchanged.
    allowance = {"job_id": job_id, "policy": RESUME_ALLOWANCE_POLICY,
                 "seconds_per_discarded_resume": resume_allowance_seconds(RESUME_ALLOWANCE_POLICY, held)}
    store.journal_within(connection, resume_allowance_operation_id(job_id), RESUME_ALLOWANCE_KIND,
                         job_signature(RESUME_ALLOWANCE_KIND, allowance), allowance)
    return recorded


def _committed(connection, operation_id, kind):
    row = read_rows(connection, 'operations', columns=('state', 'result'), equal=(('operation_id', operation_id), ('kind', kind),)).fetchone()
    if row is None or row["state"] != "committed" or row["result"] is None:
        return None
    return json.loads(row["result"])


def control_in(connection, job_id):
    return _committed(connection, control_operation_id(job_id), CONTROL_KIND)


def control_of(store, job_id):
    boundaries.identity(job_id, "a Job id")
    return control_in(store._connection, job_id)


def _by_job(store, kind):
    held = {}
    for row in read_rows(store._connection, 'operations', columns=('result',), equal=(('kind', kind), ('state', 'committed'),), nonnull=('result',)):
        record = json.loads(row["result"])
        held[record["job_id"]] = record
    return held


def controls_of(store):
    return _by_job(store, CONTROL_KIND)


def expiry_in(connection, job_id):
    return _committed(connection, expiry_operation_id(job_id), EXPIRY_KIND)


def expiry_of(store, job_id):
    boundaries.identity(job_id, "a Job id")
    return expiry_in(store._connection, job_id)


def expiries_of(store):
    return _by_job(store, EXPIRY_KIND)


# -- the trusted clock -------------------------------------------------------

def _instant(value):
    for grammar in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return datetime.strptime(value, grammar).replace(
                tzinfo=timezone.utc)
        except (TypeError, ValueError):
            continue
    return None


def watermark_in(connection):
    row = read_rows(connection, 'meta', columns=('value',), equal=(('key', WATERMARK_KEY),)).fetchone()
    return None if row is None else row["value"]


def advance_watermark(connection, now):
    """Record `now` as observed, never moving the watermark backwards.

    ONE STATEMENT, because two observers reach this concurrently. W385624
    found it: the first cut READ the row, inserted when it was absent and
    updated when `now` was later, so two concurrent admissions against one
    store both found no watermark and both inserted -- and the loser died on
    `UNIQUE constraint failed: meta.key` inside a caller's transaction, which
    is a FAULT rather than the refusal that caller was entitled to. A
    read-then-write check is not a check when somebody else may write between
    the two; the upsert below decides it in the database, which is where both
    writers actually meet.

    THE SEMANTICS ARE UNCHANGED and the comparison is the same one: the row
    moves only when the new instant is LATER, and what is answered is the
    EFFECTIVE watermark -- `now` when it advanced and the standing value when
    it did not. Instants compare lexicographically by the frozen grammar
    `boundaries.instant` holds `now` to, which is what makes SQLite's own text
    comparison the same answer Python's `>` was.
    """
    boundaries.instant(now, "a control evaluation instant")
    connection.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO "
        "UPDATE SET value = excluded.value WHERE excluded.value > meta.value",
        (WATERMARK_KEY, now))
    return watermark_in(connection)


def observe(store, now):
    """Advance the persisted watermark to `now` as this store's own write."""
    return advance_watermark(store._connection, now)


# -- the durable origins -----------------------------------------------------

def job_origin_in(connection, job_id):
    job = read_rows(connection, 'jobs', columns=('submission_id',), equal=(('job_id', job_id),)).fetchone()
    row = None if job is None else read_rows(connection, 'submissions', columns=('recorded_at',), equal=(('submission_id', job['submission_id']),)).fetchone()
    return None if row is None else row['recorded_at']


def stage_origin_in(connection, stage_id):
    """The OWNER'S instant of the stage's first admission, or None.

    Read from every admit receipt of the stage, performed or adopted alike:
    `detail.settled_at` is the Worker Manager's journal stamp of the
    `offer.issue` it committed, carried here verbatim. The local
    `recorded_at` of the receipt is deliberately not read -- it is when this
    store learned, which a delayed reply or a restart moves.
    """
    earliest = None
    for row in read_rows(connection, 'receipts', columns=('detail',), equal=(('stage_id', stage_id), ('act', 'admit'),), within=(('state', ('performed', 'adopted',)),)):
        detail = json.loads(row["detail"])
        settled = detail.get("settled_at")
        if type(settled) is not str:
            # A receipt without the owner's instant is UNCERTAIN, not absent:
            # it says an admission happened and does not say when.
            return "uncertain"
        if earliest is None or settled < earliest:
            earliest = settled
    return earliest


def _seconds_between(later, earlier):
    one, two = _instant(later), _instant(earlier)
    if one is None or two is None:
        return None
    return int((one - two).total_seconds())


def _deadline(origin, seconds):
    try:
        return boundaries.deadline(origin, seconds, "a control deadline")
    except ContractRefusal:
        return None


_ROW_WATERMARK = object()


def evaluate(connection, job_id, now, *, stages=None,
             watermark=_ROW_WATERMARK):
    """One Job's control evaluation at `now`, from durable rows only.

    PURE: reads this database and writes nothing, so a status read and a
    guard inside another owner's transaction get the same answer. `timing`
    is `uncertain` when `now` is earlier than the watermark OR THAN ANY
    DURABLE ORIGIN of this Job (review 2026-11-19T00-20-37Z P3: a first
    sweep or a restart behind the submission's own instant is a rollback
    this store can see without a watermark), when an origin cannot be
    ordered, or when a receipt holds no owner instant. The clock the
    deadlines and the elapsed times are decided against is the LATEST of
    `now`, the watermark and the origins -- the latest instant this store
    durably knows happened -- so a rollback never un-reaches a deadline and
    never reports less elapsed time than the rows already prove.

    `watermark` is for a caller whose `connection` is DETACHED ROWS of the
    store it serves (owner ruling 2026-12-14): the sweep's own watermark
    advance is deliberately discounted from the snapshot cache's event
    watermark, so a detached copy's `meta` row can sit behind the live
    store's; such a caller reads the live row itself and passes it here,
    and the value stands in for this connection's row. The live watermark
    never moves backwards, so it is never less evidence than the row it
    replaces. Left unset, the row of `connection` decides, exactly as
    before.
    """
    control = control_in(connection, job_id)
    if control is None:
        return None
    policy = control["resolved"]
    if watermark is _ROW_WATERMARK:
        watermark = watermark_in(connection)
    job_origin = job_origin_in(connection, job_id)
    stage_rows = stages if stages is not None else [
        row["stage_id"] for row in read_rows(connection, 'stages', columns=('stage_id',), equal=(('job_id', job_id),), order=('ordinal',))]
    # W385695: WHICH KIND EACH STAGE IS, because a sub-bound is a fact about a
    # stage KIND and the caller may have handed in stage ids alone.
    kinds = {row["stage_id"]: row["kind"] for row in read_rows(connection, 'stages', columns=('stage_id', 'kind'), equal=(('job_id', job_id),))}
    origins = {stage_id: stage_origin_in(connection, stage_id)
               for stage_id in stage_rows}
    evidence = [one for one in (watermark, job_origin, *origins.values())
                if one is not None and one != "uncertain"
                and _instant(one) is not None]
    latest = max(evidence) if evidence else None
    timing = "trusted"
    if _instant(now) is None:
        timing = "uncertain"
        clock = latest
    elif latest is not None and now < latest:
        timing = "uncertain"
        clock = latest
    else:
        clock = now
    # Job 05K: a discarded resume moves its stage's wall and the Job's by one
    # full attempt, for a Job admitted under the resume allowance only.
    resume_moved = _resume_extension(connection, job_id, policy, stage_rows if stages is None else [
        row["stage_id"] for row in read_rows(connection, 'stages', columns=('stage_id',), equal=(('job_id', job_id),))])
    job_deadline = (_deadline(job_origin, policy["job_seconds"] + sum(resume_moved.values()))
                    if job_origin is not None else None)
    if job_origin is None or job_deadline is None:
        timing = "uncertain"
    reached = []
    job_view = {"origin": job_origin, "deadline_at": job_deadline,
                "elapsed_seconds": (_seconds_between(clock, job_origin)
                                    if clock is not None
                                    and job_origin is not None else None),
                "reached": (clock is not None and job_deadline is not None
                            and clock >= job_deadline)}
    if job_view["reached"]:
        reached.append((job_deadline, 1, "", "job-deadline", None))
    stage_views = []
    for stage_id in stage_rows:
        origin = origins[stage_id]
        if origin == "uncertain":
            timing = "uncertain"
            origin = None
        deadline = (_deadline(origin, policy["stage_seconds"] + resume_moved.get(stage_id, 0))
                    if origin is not None else None)
        wall = deadline
        if origin is not None and deadline is None:
            timing = "uncertain"
        # W385695 / DESIGN REC-9: THE ADDITIONAL ABSOLUTE SUB-BOUND, derived
        # from the SAME durable origin as the stage deadline and ENFORCED HERE
        # rather than reported beside an unenforced stage wall. A publication
        # stage of a recovery Job is bounded at 900 s from its persisted
        # execution admission AND by the 4800 s stage wall AND by the Job's
        # own 9960 s; the ceiling that closes it is the EARLIEST, because a
        # Job cannot be inside two of its own bounds and past one of them.
        #
        # NOTHING CHANGES FOR A PROFILE THAT STATES NO SUB-BOUND: `seconds` is
        # None, `sub_bound` is None, and `deadline_at` is exactly the stage
        # wall it has always been.
        seconds = sub_bound_of(policy["profile"], kinds.get(stage_id))
        sub = None
        if seconds is not None:
            inner = _deadline(origin, seconds) if origin is not None else None
            if origin is not None and inner is None:      # pragma: no cover
                timing = "uncertain"
            sub = {"kind": kinds.get(stage_id), "seconds": seconds,
                   "units": UNITS, "origin": origin, "deadline_at": inner,
                   "restart_resets": False,
                   "origin_is": "the persisted stage execution admission",
                   "reached": (clock is not None and inner is not None
                               and clock >= inner)}
            if inner is not None and (deadline is None or inner < deadline):
                deadline = inner
        view = {"stage_id": stage_id, "origin": origin,
                # THE CEILING THAT FENCES THIS STAGE, which is the earliest
                # of the two, and the profile's own stage wall BESIDE it. A
                # reader has to be able to see both: an operator told only the
                # narrower one cannot tell which bound closed the Job, and a
                # reader told only the wall would think a fenced stage still
                # had time left.
                "deadline_at": deadline,
                "stage_wall_at": wall,
                "sub_bound": sub,
                "elapsed_seconds": (_seconds_between(clock, origin)
                                    if clock is not None and origin is not None
                                    else None),
                "reached": (clock is not None and deadline is not None
                            and clock >= deadline)}
        if view["reached"]:
            reached.append((deadline, 0, stage_id, "stage-deadline",
                            stage_id))
        stage_views.append(view)
    del reached
    held = {"profile": control["profile"], "resolved": policy,
            "timing": timing, "observed_at": now, "watermark": watermark,
            "job": job_view, "stages": stage_views,
            "corrections": {"allowance": policy["correction_rounds"],
                            "used": rounds_used_in(connection, job_id)},
            # W385331: AND THE CONTINUATION ACCOUNT, beside the correction one
            # and never merged with it. An operator reading a held Job has to
            # be able to see which of the two allowances is exhausted, and one
            # combined number cannot say.
            "continuations": {
                "allowance": CONTINUATIONS[control["profile"]],
                "used": continuations_used_in(connection, job_id)}}
    # THE RAW FIRST DEADLINE over every stage, finished or not: a reader's
    # convenience. Which deadline CLOSES the Job is `closing`'s question,
    # and it depends on which stages are already over.
    held["first"] = closing(held, any_stage=True)
    return held


def closing(evaluation, *, stage_id=None, any_stage=False, finished=()):
    """The first reached deadline that closes ONE question, or None.

    THE JOB DEADLINE ALWAYS COUNTS. A STAGE DEADLINE COUNTS FOR THE STAGE
    IT BOUNDS: reserving, claiming, launching or replacing that stage after
    it is refused, and the sweep fences the Job when it is reached while the
    stage is still unfinished. A stage that finished within its allowance
    never "reaches" it -- `finished` names those, from the projection that
    can see their outputs -- so a deadline that passes after useful work
    finished closes nothing and manufactures no cancellation of it. With
    neither `stage_id` nor `any_stage` only the Job deadline is asked, which
    is a correction round's question.

    Deterministic: by instant, then a stage before the Job at the same
    instant, then stage id, so every observer derives the same trigger.
    """
    if evaluation is None:
        return None
    reached = []
    job = evaluation["job"]
    if job["reached"]:
        reached.append((job["deadline_at"], 1, "", "job-deadline", None))
    for view in evaluation["stages"]:
        if not view["reached"] or view["stage_id"] in finished:
            continue
        if not any_stage and view["stage_id"] != stage_id:
            continue
        reached.append((view["deadline_at"], 0, view["stage_id"],
                        "stage-deadline", view["stage_id"]))
    if not reached:
        return None
    deadline, _, _, trigger, which = sorted(reached)[0]
    return {"trigger": trigger, "stage_id": which, "deadline_at": deadline}


def closed_of(store, job_id, now=None, *, stage_id=None, any_stage=False):
    """Why this Job admits nothing more for one question, or None. A read."""
    from . import cancellation

    from . import owner_closure
    from .successful_done import owner_receipt
    if owner_receipt(store._connection, job_id):
        return {"cause": "owner-done"}
    closure = owner_closure.receipt_in(store._connection, job_id)
    if closure is not None:
        return {'cause': 'owner-closed', 'closure': closure}
    now = store._now() if now is None else now
    fence = cancellation.fenced(store._connection, job_id)
    if fence is not None:
        return {"cause": "fenced", "fence": fence}
    from . import manual_execution
    owner_fence = manual_execution.closed(store._connection, job_id, now)
    if owner_fence is not None:
        return owner_fence
    held = evaluate(store._connection, job_id, now)
    if held is None:
        return None
    first = closing(held, stage_id=stage_id, any_stage=any_stage)
    if first is not None:
        return {"cause": "deadline", "first": first}
    if held["timing"] == "uncertain":
        return {"cause": "uncertain", "watermark": held["watermark"]}
    return None


def closed_message(closed, what):
    """One sentence saying why `what` is not admitted, from `closed_of`."""
    if closed["cause"] == "owner-done":
        return f"the owner marked this Job DONE; {what} is not admitted"
    if closed["cause"] == "owner-closed":
        return f"the owner closed this Job; {what} is not admitted"
    if closed["cause"] == "manual-selection":
        return f"MANUAL phase is {closed['state']}; {what} requires an outstanding selection"
    if closed["cause"] == "fenced":
        fence = closed["fence"]
        return (f"the Job was {'cancelled' if fence.get('trigger', 'operator') == 'operator' else 'expired'} at "
                f"{fence['requested_at']} ({fence['reason']}); {what} is not "
                f"admitted after the fence")
    if closed["cause"] == "deadline":
        first = closed["first"]
        return (f"the Job reached its {first['trigger']} at "
                f"{first['deadline_at']}; {what} is not admitted after the "
                f"deadline")
    return (f"the Job's timing is uncertain (watermark "
            f"{name_value(closed.get('watermark'))}); {what} is held")


def refuse_closed(connection, job_id, what, *, now, stage_id=None,
                  any_stage=False):
    """Refuse `what` ORDINARILY inside the caller's own transaction when the
    Job is fenced, when the Job deadline -- or the named stage's -- is
    reached by the trusted clock, or when timing is uncertain. The watermark
    is advanced on the same connection, so an act that COMMITS carries the
    instant it was decided against; a refused act rolls back with its
    transaction and leaves the sweep's own watermark standing.
    """
    from . import cancellation

    from . import owner_closure
    from .successful_done import owner_receipt
    if owner_receipt(connection, job_id):
        _refuse(f"the owner marked this Job DONE; {what} is not admitted", category="refused", code="precondition")
    if owner_closure.receipt_in(connection, job_id) is not None:
        _refuse(f'the owner closed this Job; {what} is not admitted', category='refused', code='precondition')
    cancellation.refuse_fenced(connection, job_id, what)
    from . import manual_execution
    owner_fence = manual_execution.closed(connection, job_id, now)
    if owner_fence is not None:
        _refuse(closed_message(owner_fence, what), category="refused", code="precondition")
    held = evaluate(connection, job_id, now)
    if held is None:
        return None
    advance_watermark(connection, now)
    first = closing(held, stage_id=stage_id, any_stage=any_stage)
    if first is not None:
        _refuse(f"Job {name_value(job_id)} reached its {first['trigger']} "
                f"at {first['deadline_at']}"
                + (f" (stage {name_value(first['stage_id'])})"
                   if first["stage_id"] is not None else "")
                + f"; {what} is not admitted after the deadline")
    if held["timing"] == "uncertain":
        _refuse(f"Job {name_value(job_id)}'s timing is uncertain (clock "
                f"{name_value(now)}, watermark "
                f"{name_value(held['watermark'])}); {what} is held until the "
                f"clock is trusted again")
    return held


def refuse_uncertain(connection, job_id, what, *, now):
    """Hold `what` ORDINARILY while this Job's timing is uncertain; a reached
    deadline is NOT asked here. For the one boundary that admits a NEW Job
    (a fresh attempt), whose own control starts afresh."""
    held = evaluate(connection, job_id, now)
    if held is None:
        return None
    advance_watermark(connection, now)
    if held["timing"] == "uncertain":
        _refuse(f"Job {name_value(job_id)}'s timing is uncertain (clock "
                f"{name_value(now)}, watermark "
                f"{name_value(held['watermark'])}); {what} is held until the "
                f"clock is trusted again")
    return held


# -- the correction allowance ------------------------------------------------

def run_lineage_in(connection, job_id):
    """The bound replacement ancestry; reservations alone confer no lineage."""
    from .run_replacement import BIND
    parents = {value['job_id']: value['predecessor'] for row in read_rows(connection, "operations", columns=("result",), equal=(("kind", BIND), ("state", "committed"))) for value in [json.loads(row[0])]}
    lineage = []
    while job_id is not None:
        if job_id in lineage:
            raise ContractRefusal('integrity', 'schema', 'cyclic replacement lineage')
        lineage.append(job_id)
        job_id = parents.get(job_id)
    return lineage


def rounds_used_in(connection, job_id):
    """Rounds this Job already spent: committed correction OPERATIONS, one
    per round -- never the two episode-ending rows one round writes."""
    from .episodes import CORRECT_KIND

    used = 0
    for row in read_rows(connection, 'operations', columns=('result',), equal=(('kind', CORRECT_KIND), ('state', 'committed'),), nonnull=('result',)):
        if json.loads(row["result"]).get("job_id") in run_lineage_in(connection, job_id):
            used += 1
    return used


def continuation_allowance(profile):
    """How many resolved continuations one profile permits.

    A PROFILE THIS BUILD DOES NOT CARRY IS A STALE SELECTION, answered by
    `owned_control` rather than by a second membership test here -- so the
    refusal a caller gets is the one `resolved` already gives.
    """
    held = owned_control({"profile": profile})["profile"]
    return CONTINUATIONS[held]


def continuations_used_in(connection, job_id):
    """Continuations this Job already spent: committed continuation
    OPERATIONS, one per resolved continuation.

    THE MIRROR OF `rounds_used_in` AND A DIFFERENT COUNT. It reads the
    continuation kind and nothing else, so a correction round is invisible here
    and a continuation is invisible there -- which is what makes "one
    continuation and zero correction rounds" two allowances rather than one
    shared pool.
    """
    from .native_handoffs import CONTINUE_KIND

    used = 0
    for row in read_rows(connection, 'operations', columns=('result',), equal=(('kind', CONTINUE_KIND), ('state', 'committed'),), nonnull=('result',)):
        if json.loads(row["result"]).get("job_id") in run_lineage_in(connection, job_id):
            used += 1
    return used


def refuse_continuation(connection, job_id):
    """Refuse a continuation this Job's admitted profile does not permit.

    EXHAUSTION HOLDS AND REPORTS HONESTLY; it does not fall back to a
    correction round, to a fresh attempt or to success. And REPLAY DOES NOT
    SPEND TWICE: the count is over committed continuation operations, so an
    exact retry of a continuation that already committed replays its own
    operation before ever reaching this guard.
    """
    control = control_in(connection, job_id)
    if control is None:
        return None
    allowance = CONTINUATIONS[control["profile"]]
    used = continuations_used_in(connection, job_id)
    if used >= allowance:
        _refuse(f"Job {name_value(job_id)} is admitted under control profile "
                f"{name_value(control['profile'])}, which permits "
                f"{allowance} resolved continuation(s) and {used} were used; "
                f"the answer stands recorded and the execution stays held")
    return {"allowance": allowance, "used": used}


# Job 054 (owner decision 2026-12-15): EVERY implementation-review Run has a
# finite correction-round allowance. A Run admitted under a control profile
# keeps that profile's frozen `correction_rounds`; every other Run -- which
# before this decision had no bound at all, and so ran 25 identical rounds in
# the 04R incident -- is bounded by the deployment's configured
# `correction_rounds` (the stage-execution configuration, beside
# `correction_policy`), and by this default when the deployment names none.
# Nothing is persisted per Run, so a Run admitted before this decision reads
# the same answer as a new one.
DEFAULT_CORRECTION_ROUNDS = 5
# THE CONFIGURABLE RANGE. Zero is a policy ("every changes-requested verdict
# goes to the owner"); the ceiling keeps a typo from reopening the unbounded
# loop this allowance exists to close.
MAX_CORRECTION_ROUNDS = 100


def configured_rounds(value, what="a configured correction-round allowance"):
    """One configured allowance, typed: an integer from 0 to the ceiling."""
    if type(value) is not int or not 0 <= value <= MAX_CORRECTION_ROUNDS:
        _refuse(f"{what} is an integer from 0 to {MAX_CORRECTION_ROUNDS}; "
                f"this is {name_value(value)}. Set `correction_rounds` in "
                f"the deployment configuration to such a number, or remove "
                f"it to use the default of {DEFAULT_CORRECTION_ROUNDS}")
    return value


def correction_allowance_in(connection, job_id, configured=None):
    """This Run's correction-round allowance and where it came from. A read.

    `configured` is the deployment's own `correction_rounds`, or None.
    """
    control = control_in(connection, job_id)
    if control is not None:
        return {"allowance": control["resolved"]["correction_rounds"],
                "origin": f"control profile {control['profile']}"}
    if configured is not None:
        return {"allowance": configured_rounds(configured),
                "origin": "deployment correction_rounds"}
    return {"allowance": DEFAULT_CORRECTION_ROUNDS, "origin": "default"}


def refuse_round(connection, job_id, configured=None):
    allowance = correction_allowance_in(connection, job_id, configured)
    used = rounds_used_in(connection, job_id)
    if used >= allowance["allowance"]:
        _refuse(f"Run {name_value(job_id)}'s {allowance['origin']} "
                f"permits {allowance['allowance']} correction round(s) and "
                f"{used} were used; the changes-requested verdict "
                f"stands, no round is opened and the Run holds for the "
                f"owner. Continue one owner-directed round with `run "
                f"start-phase {job_id} --phase implementation --request-id "
                f"<fresh-uuid> --instance <instance>`, or cancel with `job "
                f"cancel <job> --reason <reason> --instance <instance>`")
    return {"allowance": allowance["allowance"], "used": used,
            "origin": allowance["origin"]}


# -- the expiry record -------------------------------------------------------

def expire(store, *, job_id, trigger, stage_id, deadline_at, observed_at):
    """Journal that this Job's FIRST deadline was reached: the fence.

    Signed over the durable trigger, never over the observation, so a
    restart or a concurrent sweep that derives the same deadline replays
    this record. `requested_at` is the deadline instant -- LIM-5's trigger
    the shutdown bound runs from -- and `observed_at` is when a manager
    noticed, reported beside it.
    """
    from . import documents

    if trigger not in TRIGGERS:
        _refuse(f"an expiry trigger is one of {TRIGGERS}; this is "
                f"{name_value(trigger)}", category="integrity", code="schema")
    boundaries.instant(deadline_at, "a control deadline")
    boundaries.instant(observed_at, "an expiry observation instant")
    operands = {"job_id": job_id, "trigger": trigger, "stage_id": stage_id,
                "deadline_at": deadline_at}
    operation_id = expiry_operation_id(job_id)
    signature = job_signature(EXPIRY_KIND, operands)
    reason = (f"{trigger} reached at {deadline_at}"
              + (f" (stage {stage_id})" if stage_id is not None else ""))

    def act(connection):
        from . import manual
        selection = manual.execution_gate(connection, job_id, observed_at)
        manual_expired = (selection is not None and selection["state"] == "selected" and selection["expired"]
                          and selection["deadline_at"] == deadline_at and trigger == "job-deadline")
        if control_in(connection, job_id) is None and not manual_expired:
            _refuse(f"Job {name_value(job_id)} holds no control; a deadline "
                    f"is reached under a profile", category="integrity",
                    code="schema")
        advance_watermark(connection, observed_at)
        return documents.job_expiry(
            operation_id=operation_id, job_id=job_id, trigger=trigger,
            stage_id=stage_id, reason=reason, requested_at=deadline_at,
            deadline_at=deadline_at, observed_at=observed_at,
            incarnation=store.incarnation)

    return store.transact(operation_id, EXPIRY_KIND, signature, act)


# -- the report --------------------------------------------------------------

def reported(evaluation, fence):
    from . import documents

    if evaluation is None:
        return None
    return documents.job_control_report(
        profile=evaluation["profile"], resolved=evaluation["resolved"],
        timing=evaluation["timing"], observed_at=evaluation["observed_at"],
        watermark=evaluation["watermark"], job=evaluation["job"],
        stages=evaluation["stages"], corrections=evaluation["corrections"],
        continuations=evaluation["continuations"],
        fence=(None if fence is None else {
            "trigger": fence.get("trigger", "operator"),
            "requested_at": fence["requested_at"],
            "operation_id": fence["operation_id"]}))


def report(store, job_id, *, now):
    """One Job's control report from a store handle; a read."""
    from . import cancellation

    boundaries.identity(job_id, "a Job id")
    with store.read_snapshot():
        evaluation = evaluate(store._connection, job_id, now)
        fence = cancellation.fenced(store._connection, job_id)
    return reported(evaluation, fence)
