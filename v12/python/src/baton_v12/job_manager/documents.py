"""The versioned documents this control plane reads and answers with.

W71875. Two documents cross this leaf's boundary and they travel in opposite
directions: a SUBMISSION arrives from an operator or another program, and a
STATUS document leaves for one. Both carry an explicit schema name with its
version in it, because a control plane that accepts "whatever the last build
wrote" cannot tell an old operator from a wrong one.

WHAT IS OWNED HERE AND WHAT IS NOT. The submission is caller input and is
owned member by member: exact built-in data, a closed member set, closed
vocabularies, resolvable stage-scoped dependencies and no cycle. The status
document is this build's own answer and is assembled through closed
constructors, which fix its SHAPE and say nothing about its members' values --
the same split `worker_manager.boundaries` and `worker_manager.documents` make
one layer down, for the same reason.

THE SUBMISSION IS NOT A PLAN OF SHELL COMMANDS. It names Jobs, their immutable
input identities, the stages each Job owes, the runtime profile each stage
requests, the bounded test-change scope the Work was accepted with, and the
terminal policy. Everything else -- which worker runs it, where its workspace
is, what a reviewer decides, what an integrator imports -- belongs to the other
leaves of W71830 and is deliberately absent rather than stubbed.

THE DOCUMENT, WRITTEN OUT ONCE. Two independent Jobs from one baseline, one of
them with a review stage gated on its own implementation:

    {
      "schema": "baton.v12.job-submission/1",
      "submission_id": "sub-1",
      "jobs": [
        {
          "job_id": "job-a",
          "input_digest": "sha256:...",
          "policy_digest": "sha256:...",
          "test_scope": ["v12/python/tests/job_manager"],
          "terminal_policy": "report-and-hold",
          "stages": [
            {"kind": "implementation", "work_id": "0000000a-W1",
             "profile_name": "reference", "profile_digest": "sha256:...",
             "depends_on": []},
            {"kind": "review", "work_id": "0000000a-W2",
             "profile_name": "reviewer", "profile_digest": "sha256:...",
             "depends_on": [{"job_id": "job-a",
                             "kind": "implementation"}]}
          ]
        },
        {
          "job_id": "job-b",
          "input_digest": "sha256:...",
          "policy_digest": "sha256:...",
          "test_scope": [],
          "terminal_policy": "report-and-hold",
          "stages": [
            {"kind": "implementation", "work_id": "0000000a-W3",
             "profile_name": "reference", "profile_digest": "sha256:...",
             "depends_on": []}
          ]
        }
      ]
    }

Every member is required and no other member is admitted, so a document that
grows a field this build does not name is refused rather than half-read. A
stage is identified by its Job and its kind, which is why one Job carries at
most one stage of each kind and why a dependency names exactly that pair.
"""

from . import execution_limits, job_control
from ..contracts import (ContractRefusal, canonical_text,
                         check_relative_path, own)
from ..contracts.errors import name_value, sample_of
from ..worker_manager import boundaries

__all__ = ["ACTS", "CONTRACTS", "CORRECTION_ENDINGS", "DEPENDENCY_MEMBERS",
           "EPISODE_ENDINGS", "EXCLUSION_ENDINGS", "RESUME_ENDINGS",
           "ABANDONED_RESTART_SCHEMA", "abandoned_restart",
           "EXCHANGE_ACTS", "stage_exchange",
           "JOB_MEMBERS",
           "MAX_JOBS", "MAX_STAGES", "ORDINARY_STAGE_KINDS",
           "PUBLICATION_STAGE", "RECOVERY_STAGES",
           "REPLACEABLE_ENDINGS", "STAGE_KINDS",
           "STAGE_MEMBERS", "STAGE_STATES", "STATUS_SCHEMA",
           "SUBMISSION_CONTROL_SCHEMA", "SUBMISSION_CONTROL_SCHEMAS",
           "SUBMISSION_LIMITS_SCHEMAS", "SUBMISSION_RECOVERY_SCHEMA",
           "SUBMISSION_MEMBERS", "SUBMISSION_SCHEMA", "SUBMISSION_SCHEMAS",
           "TERMINAL_POLICIES",
           "TERMINAL_STAGE_STATES", "act", "correction", "dependency_gate", "recovery_gate",
           "recovery_verification",
           "job_status",
           "owned_submission", "read_submission", "receipt", "reconciliation",
           "stage_episode", "stage_id", "stage_launch", "stage_status",
           "status",
           "fresh_attempt_admitted",
           "publication_act", "publication_gate",
           "publication_handoff",
           "recovery_analysis", "recovery_successor",
           "stage_key", "submission_recorded", "submission_signature", "sweep_report",
           "template_job_created"]

# W156162 moved this to /2. A Job may now carry `execution_limits`, and a
# reader written against /1 would see a Job whose provider turn and verification
# commands have ceilings it does not know were configured. The version is in the
# name so that reader is told rather than left to find out.
#
# /1 IS STILL READ, AND THAT IS THE POINT. The owner's decision preserves every
# runner default for a Job that states nothing, and a /1 submission states
# nothing -- so it resolves to exactly the behaviour it had before this Work.
# Refusing /1 would have made a compatibility promise into a migration.
SUBMISSION_SCHEMA = "baton.v12.job-submission/2"
# W383217 / LIM-5 added /3: a Job may carry `control`, the versioned finite
# control profile it is admitted under. /2 stays the ordinary document for a
# Job that selects no profile and /1 for one that configures nothing; only a
# Job that selects a profile needs /3, for the reason /2 exists: one intent,
# one identity.
SUBMISSION_CONTROL_SCHEMA = "baton.v12.job-submission/3"
# W385695 / DESIGN REC-9 added /4, and it is the ONE generation that admits a
# `publication` stage. The version is in the name for the reason /2 and /3 are:
# a build written against /3 would read a publication stage as a kind it does
# not know and -- because `scheduler._lane` used to map every non-review stage
# to the implementation lane -- would OFFER it to an implementation worker.
# An older binary must refuse this document rather than serve it wrongly, and
# refusing an unrecognised schema name is the only refusal it already has.
#
# IT IS NOT A WIDER /3. A /4 Job is one publication stage followed by one
# review stage on the original Work, and nothing else: no implementation, no
# verification and no integration. So the shape is checked against the
# generation rather than against a flag, and /1 to /3 keep exactly the
# three-kind vocabulary they shipped with.
SUBMISSION_RECOVERY_SCHEMA = "baton.v12.job-submission/4"
RESEARCH_SUBMISSION_SCHEMA = "baton.v12.research-phase-submission/1"
SUBMISSION_SCHEMAS = ("baton.v12.job-submission/1", SUBMISSION_SCHEMA,
                      SUBMISSION_CONTROL_SCHEMA, SUBMISSION_RECOVERY_SCHEMA, RESEARCH_SUBMISSION_SCHEMA)
# Which submitted members each version admits. `execution_limits` is optional
# even in /2: a Job that configures nothing is the ordinary case.
SUBMISSION_LIMITS_SCHEMAS = (SUBMISSION_SCHEMA, SUBMISSION_CONTROL_SCHEMA,
                             SUBMISSION_RECOVERY_SCHEMA)
# AND /4 CARRIES A CONTROL PROFILE LIKE /3 DOES, because a recovery Job is
# admitted under the owner-approved finite profile and a generation that could
# not state one would be a recovery nothing bounds.
SUBMISSION_CONTROL_SCHEMAS = (SUBMISSION_CONTROL_SCHEMA,
                              SUBMISSION_RECOVERY_SCHEMA)
# W73629 moved this to /2. A stage now reports the EPISODES it has been through
# and its offer/attempt identities name the current one, so a reader written
# against /1 would see one stage's history as the stage itself. The version is
# in the name so that reader is told rather than left to find out.
# W81857 moved this to /3. A stage no longer reports `running` on the
# strength of an attached runtime identity: the vocabulary gains
# `starting`, `waiting` and `answering`, and every stage carries the
# canonical file-exchange projection beside its runtime. A reader written
# against /2 would see a started container it used to be told was working, and
# the version is in the name so that reader is told rather than left to find
# out.
# W71877 moved this to /4. A stage now reports its scheduler allocation
# history beside the Worker Manager's assignment and runtime identities.
# W156162 moved this to /5. A Job now reports its requested and EFFECTIVE
# execution limits with their units, scope and origins, and a reader written
# against /4 would not know a ceiling had been configured at all.
# W333486: AND /7 ADDS `attempt_diagnostics` TO EVERY STAGE. What an older
# reader would not know was recorded is WHICH COMPONENT OF THE WORKER MANAGER
# ORDERED THIS ATTEMPT'S RUNTIME STOPPED, under which operation identity, with
# what engine outcome, and whether cessation was established -- plus the token
# axis, the revocation and the completion the token journal holds. A /6 reader
# sees a stage with no diagnostic and reads it as "nobody looked", which is
# the honest thing for it to read: the member is OPTIONAL in the contract, so
# a document composed before it existed is still a valid one.
#
# AND IT IS A DIAGNOSTIC, NOT A STATE. Nothing in the projection branches on
# it and no stage state is derived from it; a diagnostic cause is not an
# acceptance and must not become a second route to `exceptional`.
# W383217 / LIM-5: AND /9 ADDS THE ADDITIVE `control` MEMBER to every Job --
# the admitted profile, the derived origins, deadlines and elapsed time, the
# trusted-clock timing and the fence that closed it -- and `trigger` to the
# cancellation report, which now also reports a deadline expiry. No stage
# state changed; a /8 reader sees a Job whose deadlines it does not know are
# enforced, which is why the version moved.
STATUS_SCHEMA = "baton.v12.job-status/9"
MANUAL_STATUS_SCHEMA = "baton.v12.job-status/10"

# The three stages this milestone's vertical slice has. They are a CLOSED
# vocabulary rather than free text because the projection below maps each one
# onto the state an operator reads -- `reviewing` is what a claimed review
# stage is, and a kind nobody named could only be projected as a guess.
#
# W385695 / DESIGN REC-9 ADDED THE FOURTH, and it is deliberately a member of
# the one closed vocabulary rather than a second one living beside it. A
# publication stage is a stage this control plane carries: the projection maps
# it onto a state an operator reads, the scheduler allocates it in a lane of
# its own, and a kind nobody named could only be projected as a guess -- which
# is the sentence above, unchanged.
#
# WHICH DOCUMENT MAY NAME IT IS A DIFFERENT QUESTION, and `ORDINARY_STAGE_KINDS`
# is that answer: /1 to /3 and every ordinary template keep the three kinds
# they shipped with, and `publication` is reachable only through the `/4`
# recovery generation the output-publication-recovery owner admits.
#
# 084S (review r6 C-b; re-plan 2026-12-22): A SUBMITTED STAGE IS KEYED BY ITS
# TEMPLATE STAGE KEY, and `STAGE_KINDS` is no longer the closed list of keys.
# It stays only as the vocabulary of the keys a stage is read by WITHOUT a
# frozen record -- the built-in keys and the operations (publication,
# integration, research) -- and gates no worker or lane. `stage_key` is the
# one rule.
PUBLICATION_STAGE = "publication"
STAGE_KINDS = ("implementation", PUBLICATION_STAGE, "review", "integration", "research", "design", "design-review")
ORDINARY_STAGE_KINDS = ("implementation", "review", "integration", "design", "design-review")
# THE EXACT ORDERED SET A /4 JOB IS, compared as a SEQUENCE because the order
# is part of the selection: publication is the producer edge the review
# consumes, and the reverse would be a review of something nothing published.
RECOVERY_STAGES = (PUBLICATION_STAGE, "review")
# ONE SPELLING, PROVED AT IMPORT. `job_control` keeps the publication stage
# kind too -- it has to, because the finite control's per-stage sub-bound is a
# fact about that KIND and `job_control` cannot import this module without a
# cycle. Two spellings of one identity are two chances for a sub-bound to stop
# applying to the stage it bounds, and a failing import is the only way to be
# told about it before a recovery runs unbounded.
if PUBLICATION_STAGE != job_control.PUBLICATION_STAGE_KIND:  # pragma: no cover
    raise AssertionError(
        f"the stage vocabulary names {PUBLICATION_STAGE!r} and the control "
        f"owner bounds {job_control.PUBLICATION_STAGE_KIND!r}; one stage kind "
        f"has one spelling")

# W71830's first-slice ruling, as a vocabulary of exactly one member: a wedged
# or failed Job is REPORTED AND CONTAINED, and this leaf does not discard,
# accept or reassign its output. A second policy is a later decision with a
# later record; an enum of one says the decision was made rather than skipped.
TERMINAL_POLICIES = ("report-and-hold",)

# What a stage may be, in the vocabulary the acceptance bullet names. Every
# one of these is DERIVED at read time from persisted receipts plus canonical
# manager state -- none of them is a column this leaf advances on its own.
# W81857 added three, and the reason each one exists is that the state it
# replaced was a lie.
#
# `starting` is a claimed stage whose runtime is attached and which this
# control plane has NOT commanded, or cannot see a command for. It is what
# `running` used to say, and saying `running` there is the whole defect: the
# retained W71917 container was healthy, idle and projected as work in
# progress for as long as anybody cared to look.
#
# `waiting` is a stage whose command is published and whose worker has not
# accepted it yet. The manager has done everything it owes and the container
# has not answered -- which is a real, bounded, ordinary state and is not the
# same as either of its neighbours.
#
# `answering` is a stage whose worker published a valid terminal answer and
# whose output is not frozen yet. The turn is over and the ending is owed;
# calling that `completed` would report a result nobody has taken custody of,
# and calling it `running` would report a provider that has stopped.
STAGE_STATES = ("blocked", "queued", "offered", "claimed", "starting",
                "waiting", "running", "reviewing", "integrating", "answering",
                "changes-requested", "completed", "exceptional", "cancelled")

# Where a stage stops being something this control plane owes an act for.
# `changes-requested` is terminal FOR THIS LEAF and not for the pipeline: the
# same-line correction cycle is W71918's, and inventing a second offer here
# would be this leaf building the state machine it was told not to build.
# 02S: `cancelled` is a stage whose HELD ending the Job's committed
# cancellation retired -- an owner act, never shown as `exceptional`.
TERMINAL_STAGE_STATES = ("changes-requested", "completed", "exceptional", "cancelled")

# Which canonical offer endings END THIS STAGE'S EXECUTION EPISODE.
#
# A TERMINAL OFFER IS NOT A TERMINAL STAGE, and review [P1, 2026-09-03] is what
# that sentence cost. `claimed` is terminal for the OFFER -- there is nothing
# further to do to it -- and it is the one ending that means the stage's
# execution is going WELL: the claim was taken, the attempt the offer froze is
# the one now running, and everything the projection reports about that stage
# from here comes from that same attempt. Ending the episode on it cleared the
# stage's current offer and attempt identities, stopped observing the running
# attempt, and reported a claimed stage as `exceptional` at its next restart --
# a stage that was working, broken by the machinery meant to recover the ones
# that were not.
#
# So this set is the offer endings that end an EXECUTION, and `claimed` is
# deliberately absent from it. The others all mean the same thing in different
# words: this offer will never produce a claim, so nothing is going to run on
# the attempt it froze.
EPISODE_ENDINGS = ("abandoned-after-restart", "claim-refused", "declined",
                   "expired", "settlement-expired")

# Which of those endings make the stage's episode REPLACEABLE, as a
# closed set with one member.
#
# W73629 reproduced and corrected exactly one: an offer a different manager
# incarnation abandoned because nothing durable proved its bearer was ever
# delivered. Nobody decided anything about that stage, so re-admitting it takes
# back nothing.
#
# `expired` and `declined` are DELIBERATELY ABSENT and are not oversights. An
# expired offer WAS delivered and its worker did not accept in time; a declined
# one was answered. Whether either should be re-offered, offered elsewhere, or
# reported is a scheduling policy decision that belongs to the pool leaf, and
# quietly re-offering here would be this leaf making it. Neither is hidden: an
# episode ending outside this set is recorded, stays in the status history, and
# projects the stage `exceptional`, so an operator sees a stage that stopped
# rather than one silently retrying.
# W128698: THE SECOND WAY AN EPISODE BECOMES REPLACEABLE, and it is NOT an
# offer ending.
#
# An operator declares an attempt abandoned; W128682 fences its generation,
# destroys the runtime and discharges the gate; W128692 restores the checkout
# to its retained checkpoint and excludes the old writer. What is left is a
# LIVE episode whose attempt can never answer, and nothing could end it -- so
# `manager._replace` never opened a successor and the Job stopped there. That
# is the defect W119114 measured.
#
# IT IS ITS OWN CLOSED SET, exactly as `CORRECTION_ENDINGS` is and for the same
# reason. `EPISODE_ENDINGS` is the Worker Manager's offer vocabulary minus
# `claimed` -- `manager.py` asserts that equality -- and nothing about an
# operator's declaration is something that happened to an OFFER: it was
# accepted, the claim was taken, a container ran. Putting this word in that set
# would break that assert at import and would file a claimed, executing round
# under a word for an offer nobody took.
EXCLUSION_ENDINGS = ("abandoned-after-exclusion",)

# Job 05K (owner rulings 2026-12-16, option C and design K): THE THIRD WAY,
# and again not an offer ending. An implementation or design attempt the
# manager decided to resume ran its resumed turn in place on its line, the
# turn was not proved, and the Worker Manager ended the attempt as an
# abandoned correction and restored the line to the checkpoint the correction
# was based on (`session_continuity.abandon`,
# `review_cycles.restore_abandoned_correction`). The episode ends here and the
# ordinary sweep opens exactly ONE fresh successor of the same round. It is
# not a failure of the work: it neither counts toward nor resets a
# no-progress streak (`cost_tier.streak`), and it opens no correction round.
RESUME_ENDINGS = ("resume-discarded",)

# Which of those endings make the stage's episode REPLACEABLE, as a closed set.
REPLACEABLE_ENDINGS = ("abandoned-after-restart", "abandoned-after-exclusion", "resume-discarded")

# Stated rather than assumed, and restated by W128698. A replaceable ending is
# an ending in ONE of the two vocabularies: the offer endings this control
# plane acts on, or the exclusion ending an operator's declaration reaches. It
# is deliberately not "an ending in EPISODE_ENDINGS" any more, because that set
# is the OFFER vocabulary and this ending is not an offer's.
assert frozenset(REPLACEABLE_ENDINGS) <= (
    frozenset(EPISODE_ENDINGS) | frozenset(EXCLUSION_ENDINGS) | frozenset(RESUME_ENDINGS))
assert not (frozenset(EXCLUSION_ENDINGS) & frozenset(EPISODE_ENDINGS))
assert not (frozenset(RESUME_ENDINGS) & (frozenset(EPISODE_ENDINGS) | frozenset(EXCLUSION_ENDINGS)))

# W103076: HOW AN EPISODE ENDS WHEN THE LINE ASKED FOR CHANGES, and it is a
# SEPARATE SET rather than a new member of `EPISODE_ENDINGS`.
#
# `EPISODE_ENDINGS` is exactly the Worker Manager's offer vocabulary minus
# `claimed` -- `manager.py` asserts that equality, and the assert is right.
# Every one of those endings is something that happened to an OFFER. A
# correction is not: the offer was accepted, the claim was taken, the worker
# answered and a reviewer read what it produced. What ends here is the
# episode, because the stage is going to be attempted again on the same
# development line, and calling that `declined` or `expired` would file a
# completed round of work under a word for an offer nobody took.
#
# IT IS DELIBERATELY NOT REPLACEABLE. `REPLACEABLE_ENDINGS` is what the sweep
# re-offers on its own authority; a correction opens both successors inside
# the SAME transaction that ends both predecessors, so by the time any sweep
# looks there is nothing owed. A correction ending that was also replaceable
# would be a second opener racing the first.
# 08V: defined once in `baton_v12.episode_endings`, which the dependency-free status reader imports too.
from ..episode_endings import CORRECTION_ENDINGS  # noqa: E402

assert not (frozenset(CORRECTION_ENDINGS) & frozenset(EPISODE_ENDINGS))
assert not (frozenset(CORRECTION_ENDINGS) & frozenset(REPLACEABLE_ENDINGS))
assert not (frozenset(CORRECTION_ENDINGS) & frozenset(EXCLUSION_ENDINGS))

# The two acts this leaf derives and delegates. Both are control-plane acts on
# the admission half of a stage; starting a runtime, freezing an output,
# deciding a review and importing a proposal are other leaves' operations and
# are absent here rather than represented by a placeholder.
ACTS = ("admit", "claim")

# W81857: THE TWO EXCHANGE ACTS, and they are deliberately not members of
# `ACTS`. `ACTS` is the closed set this leaf writes RECEIPTS for; these two
# write none, because the durable command file and each ending substep's own
# journalled operation are the records, and a second account of either here is
# the one this leaf could not keep true across the crash window it exists for.
EXCHANGE_ACTS = ("dispatch", "conclude")

# Bounds on one submission. A control plane that accepts an unbounded document
# accepts an unbounded amount of durable work from one call.
MAX_JOBS = 64
# 084S: a Job carries a template file's stages (`templates.MAX_FILE_STAGES`, 8)
# and one operation after them; `test_documents` holds the two together.
MAX_STAGES = 9

SUBMISSION_MEMBERS = ("schema", "submission_id", "jobs")
JOB_MEMBERS = ("job_id", "input_digest", "policy_digest", "test_scope",
               "terminal_policy", "stages")
# W156162: and the one OPTIONAL member, admitted only by the version that names
# it. A /1 document carrying it is refused as the unknown member it is there.
JOB_LIMIT_MEMBER = "execution_limits"
# W383217: and the second optional member, admitted only by /3.
JOB_CONTROL_MEMBER = "control"
STAGE_MEMBERS = ("kind", "work_id", "profile_name", "profile_digest",
                 "depends_on")
DEPENDENCY_MEMBERS = ("job_id", "kind")


def _refuse(message):
    raise ContractRefusal("integrity", "schema", message)


def stage_id(job_id, kind):
    """The one spelling of a stage's identity, derived from what names it.

    A stage is one Job's one attempt at one kind, so its identity is those two
    facts and nothing else. Deriving it means a resubmission of the same
    intent addresses the same rows without an operator having to keep an id
    stable by hand -- which is what makes the submission idempotent from the
    caller's side rather than only from the store's.
    """
    return f"{job_id}/{kind}"


def read_submission(payload):
    """Decode submission TEXT and own it.

    The decode is where the trust domain is crossed, so the decode is where
    the owner lives -- `boundaries.adopted`'s rule, applied to a document that
    arrives on a file handle or a pipe instead of out of our own store.
    """
    return owned_submission(boundaries.adopted(payload, "a job submission"))


def owned_submission(document):
    """One submission, proved and returned in this build's own member order.

    THE ORDER IS THE POINT of returning a new document rather than the
    caller's. The submission's canonical text is its durable identity, and two
    spellings of one intent must not be two identities -- so the normalized
    document is what is signed, stored and compared, and a caller that spells
    its members in another order or pretty-prints its JSON resubmits the same
    submission rather than a conflicting one.
    """
    taken = boundaries.document(document, "a job submission",
                                required=SUBMISSION_MEMBERS)
    if taken["schema"] not in SUBMISSION_SCHEMAS:
        _refuse(f"a job submission is one of "
                f"{', '.join(name_value(one) for one in SUBMISSION_SCHEMAS)}; "
                f"this is {name_value(taken['schema'])}. The version is IN the "
                f"schema name because a control plane that reads an "
                f"unrecognised document as its own turns an old operator into "
                f"a wrong one")
    submission_id = boundaries.identity(taken["submission_id"],
                                        "a submission id")
    jobs = _sequence(taken["jobs"], "a job submission's jobs", MAX_JOBS)
    # W385695: AND A RECOVERY GENERATION CARRIES EXACTLY ONE JOB. The owner's
    # selection is "exactly one publication stage followed by one review
    # stage, ONE approved recovery selection"; a `/4` document carrying two
    # Jobs would be two recoveries admitted on one decision, which is the
    # duplicate effect the admission fence exists to prevent arriving one
    # layer earlier.
    if taken["schema"] == RESEARCH_SUBMISSION_SCHEMA and len(jobs) != 1:
        _refuse("a selected MANUAL phase admits one research execution Job")
    if taken["schema"] == SUBMISSION_RECOVERY_SCHEMA and len(jobs) != 1:
        _refuse(f"an {name_value(SUBMISSION_RECOVERY_SCHEMA)} submission "
                f"carries exactly one Job and this one carries {len(jobs)}; "
                f"one owner decision admits one recovery")
    owned = [_job(entry, taken["schema"]) for entry in jobs]
    _unique([one["job_id"] for one in owned], "job id", "a job submission")
    _resolvable(owned)
    # THE DOCUMENT KEEPS ITS OWN VERSION. The normalized text is the durable
    # identity a resubmission is compared against, so rewriting a /1 caller's
    # document as /2 would give one intent two identities -- and would make an
    # old signed operation unreplayable after this build shipped.
    return {"schema": taken["schema"], "submission_id": submission_id,
            "jobs": owned}


def _sequence(value, what, limit):
    if type(value) is not list or value == []:
        _refuse(f"{what} is a non-empty list; this is {name_value(value)}")
    if len(value) > limit:
        _refuse(f"{what} carries {len(value)} entries and this build admits "
                f"{limit}; an unbounded submission is an unbounded amount of "
                f"durable work from one call")
    return value


def _unique(values, what, where):
    seen = set()
    repeated = set()
    for one in values:
        if one in seen:
            repeated.add(one)
        seen.add(one)
    if repeated:
        repeated = sorted(repeated)
        _refuse(f"{where} names {what} {sample_of(repeated)} more than once; "
                f"one identity naming two things is the conflict this control "
                f"plane refuses rather than resolves")


def _job(entry, schema=SUBMISSION_SCHEMA):
    optional = ((JOB_LIMIT_MEMBER,) if schema in SUBMISSION_LIMITS_SCHEMAS
                else ())
    optional += ((JOB_CONTROL_MEMBER,) if schema in SUBMISSION_CONTROL_SCHEMAS
                 else ())
    taken = boundaries.document(entry, "a submitted Job", required=JOB_MEMBERS,
                                optional=optional)
    job_id = boundaries.identity(taken["job_id"], "a Job id")
    input_digest = boundaries.text(taken["input_digest"],
                                   "a Job's input digest")
    policy_digest = boundaries.text(taken["policy_digest"],
                                    "a Job's policy digest")
    if taken["terminal_policy"] not in TERMINAL_POLICIES:
        _refuse(f"a Job's terminal policy is one of "
                f"{', '.join(TERMINAL_POLICIES)}; this is "
                f"{name_value(taken['terminal_policy'])}")
    # THE BOUNDED TEST-CHANGE SCOPE TRAVELS WITH THE JOB. AGENTS.md makes an
    # accepted Work's explicit test scope the case-specific authority a later
    # reviewer and integrator check a proposal against, so a submission that
    # could not carry it would push that authority back into a message thread.
    # This leaf STORES it and enforces nothing with it: what a reviewer and an
    # integrator do with the scope is W71918's and W71878's.
    scope = _paths(taken["test_scope"], job_id)
    stages = _sequence(taken["stages"], f"Job {job_id}'s stages", MAX_STAGES)
    owned = [_stage(job_id, one, schema) for one in stages]
    from . import stage_roles
    stage_roles.carried(owned, f"Job {job_id}'s stages")
    _unique([one["kind"] for one in owned], "stage kind", f"Job {job_id}")
    _generation_shape(job_id, owned, schema)
    held = {"job_id": job_id, "input_digest": input_digest,
            "policy_digest": policy_digest, "test_scope": scope,
            "terminal_policy": taken["terminal_policy"], "stages": owned}
    # W156162: PRESENT ONLY WHEN THE JOB STATED IT. An absent member and an
    # empty object are different intents and both are admitted; what is not
    # admitted is this build inventing the member for a Job that never wrote
    # it, which would give every /1 Job a /2 identity.
    if JOB_LIMIT_MEMBER in taken:
        # AND A PRESENT NULL IS NOT AN OPTIONAL OBJECT. Review
        # 2026-09-13T01:13:49Z R2: `owned_execution_limits(None)` is an
        # INTERNAL convenience for a Job that stated nothing, and calling it for
        # a member the document really carries admitted `execution_limits: null`
        # and preserved that null as normalized intent. The contract is omit the
        # member or provide an object; the empty object stays admitted.
        if taken[JOB_LIMIT_MEMBER] is None:
            _refuse(f"a Job's {JOB_LIMIT_MEMBER} is an object of settings, "
                    f"omitted entirely when the Job configures nothing; this "
                    f"is {name_value(None)}, which is neither")
        held[JOB_LIMIT_MEMBER] = execution_limits.owned_execution_limits(
            taken[JOB_LIMIT_MEMBER])
    # W383217: THE CONTROL PROFILE, present only when the Job selected one,
    # and AGREEING with the ceilings the Job resolves to. The agreement is
    # proved again where the generation is stamped (`submission._job`); here
    # it refuses at the document, which is where a template resolution
    # learns it before anything is recorded.
    if JOB_CONTROL_MEMBER in taken:
        if taken[JOB_CONTROL_MEMBER] is None:
            _refuse(f"a Job's {JOB_CONTROL_MEMBER} names a control profile, "
                    f"omitted entirely when the Job selects none; this is "
                    f"{name_value(None)}, which is neither")
        held[JOB_CONTROL_MEMBER] = job_control.owned_control(
            taken[JOB_CONTROL_MEMBER])
        job_control.agreeing(held[JOB_CONTROL_MEMBER],
                             execution_limits.resolved(
                                 execution_limits.admission_requested(
                                     held.get(JOB_LIMIT_MEMBER), held[JOB_CONTROL_MEMBER]),
                                 execution_limits.CURRENT_GENERATION))
    return held


def _paths(value, job_id):
    """The scope as a PATH SET, in one spelling each.

    Review [P1]: this owned each entry as text alone, and text alone accepted
    `../outside.py`, `/absolute.py` and `v12//dup.py` unchanged. That is not
    input tolerance here: the scope IS the bounded test-change authority a
    later reviewer and integrator check a proposal against, so an entry that
    climbs out of the repository or names one place twice is an authority
    nobody can evaluate against a changed-path list.

    `check_relative_path` is the contract that already says what a repository
    path is -- absolute, backslash, NUL, and empty, `.` or `..` segments are
    all refused there -- and reaching for it rather than restating it keeps one
    rule for every v12 path. Duplicates are refused on top of it, because two
    spellings of one authority set are two things a reviewer could be reading.
    """
    if type(value) is not list:
        _refuse(f"a Job's test scope is a list of repository-relative paths, "
                f"empty when the Work changes none; this is "
                f"{name_value(value)}")
    if len(value) > MAX_JOBS:
        _refuse(f"a Job's test scope names {len(value)} paths and this build "
                f"admits {MAX_JOBS}")
    scope = [check_relative_path(one, "a test-scope path") for one in value]
    _unique(scope, "test-scope path", f"Job {job_id}")
    return scope


def stage_key(value, what, *, recorded):
    """084S: THE ONE RULE for the stage key a submitted stage, or a dependency, names (the store's `kind`).

    A stage carrying its template's frozen record (`stage`, RECORDED) is keyed by that record's key: any stage key
    a template file admits (`provider_policy.assignment.is_stage_key`, the one grammar), whose record says what the
    stage is. A stage carrying none is read through its key alone (`stage_roles.key_stage`), so its key is one of
    `STAGE_KINDS`. A dependency is RECORDED too: it names a stage `_resolvable` finds in the same submission."""
    from ..provider_policy.assignment import SLUG_LIMIT, is_stage_key
    if value in STAGE_KINDS:
        return value
    if not recorded:
        _refuse(f"{what} is one of {', '.join(STAGE_KINDS)}, or a template's stage key when the stage carries the "
                f"frozen record (`stage`) its template resolution wrote; this is {name_value(value)}")
    if not is_stage_key(value):
        _refuse(f"{what} is a template stage key: a slug of 1-{SLUG_LIMIT} lowercase letters, digits and single "
                f"hyphens (for example 'design-review'); this is {name_value(value)}")
    return value


def _generation_shape(job_id, owned, schema):
    """WHICH STAGE SET THIS SUBMISSION GENERATION ADMITS.

    TWO RULES AND THEY ARE TWO. A /1 to /3 Job may not carry a publication
    stage at all -- the kind did not exist in the vocabulary those documents
    were written against, and admitting one would be this build reading an
    operator's ordinary submission as a recovery. A /4 Job is EXACTLY one
    publication stage followed by one review stage, with the review gated on
    that publication, which is the shape the owner selected: no implementation
    to redispatch, no verification to repeat, no integration nobody chose.

    THE ORDER IS COMPARED AS A SEQUENCE, not as a set, for `RECOVERY_STAGES`'
    reason; and the review's dependency is compared because a /4 whose review
    gated on nothing would be a review admitted beside its own producer.
    """
    kinds = tuple(one["kind"] for one in owned)
    if schema == RESEARCH_SUBMISSION_SCHEMA:
        if kinds != ("research",) or owned[0]["depends_on"]:
            _refuse("a selected research assignment admits exactly one independent research stage")
        return owned
    # 084T: a template stage keyed `research` is a producer; only the MANUAL operation needs its phase.
    from . import stage_roles
    if any(stage_roles.is_research_operation(one["kind"], one.get("stage")) for one in owned):
        _refuse("a research stage needs a selected MANUAL phase")
    if schema != SUBMISSION_RECOVERY_SCHEMA:
        # 084S: the publication OPERATION; a recorded template stage keyed `publication` is an ordinary stage.
        if any(stage_roles.is_operation(one["kind"], PUBLICATION_STAGE, one.get("stage")) for one in owned):
            _refuse(f"Job {name_value(job_id)} carries a "
                    f"{name_value(PUBLICATION_STAGE)} stage and this "
                    f"submission is {name_value(schema)}; a publication stage "
                    f"is admitted only by {name_value(SUBMISSION_RECOVERY_SCHEMA)}, "
                    f"which is the output-publication-recovery generation. An "
                    f"ordinary Job's stages are "
                    f"{', '.join(ORDINARY_STAGE_KINDS)}")
        return owned
    if kinds != RECOVERY_STAGES:
        _refuse(f"an output-publication recovery Job carries "
                f"{', '.join(RECOVERY_STAGES)} in that order; Job "
                f"{name_value(job_id)} carries {', '.join(kinds) or 'nothing'}. "
                f"A recovery publishes an existing output and hands it to "
                f"review, and it never redispatches the work that produced it "
                f"or repeats the producer's own verifier")
    from . import stage_roles
    review = [one for one in owned if stage_roles.is_review(stage_roles.key_stage(one["kind"]))][0]
    gates = {stage_id(one["job_id"], one["kind"]) for one in
             review["depends_on"]}
    wanted = stage_id(job_id, PUBLICATION_STAGE)
    if gates != {wanted}:
        _refuse(f"Job {name_value(job_id)}'s review stage gates on "
                f"{sample_of(sorted(gates)) if gates else 'nothing'} and a "
                f"recovery review consumes exactly {name_value(wanted)}; the "
                f"publication is the producer edge this review is about")
    return owned


def _stage(job_id, entry, schema=SUBMISSION_SCHEMA):
    taken = boundaries.document(entry, f"a stage of Job {job_id}",
                                required=STAGE_MEMBERS, optional=("eligible_profiles", "provider_diversity", "resource_bounds",
                                                                  # 084A2: the frozen stage record (`stage_roles`).
                                                                  "stage"))
    kind = stage_key(taken["kind"], "a stage kind", recorded="stage" in taken)
    from . import stage_roles
    work_id = boundaries.text(taken["work_id"], f"the Work {kind} stage names")
    profile_name = boundaries.text(taken["profile_name"],
                                   "a requested profile name")
    profile_digest = boundaries.text(taken["profile_digest"],
                                     "a requested profile digest")
    depends = _sequence_or_empty(taken["depends_on"],
                                 f"Job {job_id}'s {kind} dependencies")
    gates = [_dependency(job_id, kind, one) for one in depends]
    _unique([stage_id(one["job_id"], one["kind"]) for one in gates],
            "dependency", f"Job {job_id}'s {kind} stage")
    from .profile_choices import own as choices
    owned = {**choices(taken), "kind": kind, "work_id": work_id, "profile_name": profile_name,
             "profile_digest": profile_digest, "depends_on": gates}
    if "stage" in taken:
        # The record a template resolution froze for this stage: its key is the stage's persisted `kind` (schema 19)
        # and its dependencies are this stage's same-Job gates.
        record = stage_roles.owned_record(taken["stage"], f"Job {job_id}'s {kind} stage record")
        if record["key"] != kind or sorted(record["depends_on"]) != sorted(
                gate["kind"] for gate in gates if gate["job_id"] == job_id):
            _refuse(f"Job {name_value(job_id)}'s {kind} stage carries the frozen record of stage "
                    f"{name_value(record['key'])} with the dependencies {record['depends_on']}; a stage's record "
                    f"names that stage and its own gates. Re-resolve the request")
        owned["stage"] = record
    # 084S: what the stage IS comes from its frozen record when it carries one, never from its key's spelling.
    if "provider_diversity" in taken and not stage_roles.is_review(stage_roles.stage_of_document(owned)):
        _refuse("provider diversity is a review requirement")
    return owned


def _sequence_or_empty(value, what):
    # A stage with no predecessor is the ordinary case -- it is what lets two
    # Jobs fork from one baseline and run at once -- so an empty list is a
    # legitimate answer here and a missing member is still not.
    if type(value) is not list:
        _refuse(f"{what} is a list of stage-scoped dependencies, empty when "
                f"the stage has none; this is {name_value(value)}")
    if len(value) > MAX_JOBS * MAX_STAGES:
        _refuse(f"{what} names more dependencies than this build admits")
    return value


def _dependency(job_id, kind, entry):
    taken = boundaries.document(entry, f"a dependency of Job {job_id}'s "
                                       f"{kind} stage",
                                required=DEPENDENCY_MEMBERS)
    named = boundaries.identity(taken["job_id"], "a depended-on Job id")
    stage_key(taken["kind"], "a dependency's stage kind", recorded=True)
    if named == job_id and taken["kind"] == kind:
        _refuse(f"Job {name_value(job_id)}'s {kind} stage depends on itself; a "
                f"stage that gates on its own completion is never eligible")
    return {"job_id": named, "kind": taken["kind"]}


def _resolvable(jobs):
    """Every dependency names a stage this submission actually carries, and
    the graph has no cycle.

    BOTH, AND IN THIS ORDER. An unresolvable dependency is the likelier
    operator mistake and has the clearer diagnostic; a cycle is the one that
    would otherwise be discovered as "nothing is ever eligible", which reads
    as the scheduler being broken rather than as the submission being wrong.
    """
    present = {stage_id(job["job_id"], stage["kind"]): stage["depends_on"]
               for job in jobs for stage in job["stages"]}
    missing = sorted({stage_id(gate["job_id"], gate["kind"])
                      for gates in present.values() for gate in gates
                      if stage_id(gate["job_id"], gate["kind"])
                      not in present})
    if missing:
        _refuse(f"this submission gates on {sample_of(missing)}, which it does "
                f"not carry; a dependency on a stage outside the submission "
                f"is a gate nothing in it can ever open")
    _acyclic(present)


def _acyclic(present):
    # Kahn's ordering, over a graph whose size this document's own bounds have
    # already fixed. What survives with unmet gates is exactly the cycle.
    pending = {one: {stage_id(gate["job_id"], gate["kind"])
                     for gate in gates} for one, gates in present.items()}
    settled = set()
    moved = True
    while moved:
        moved = False
        for one in sorted(pending):
            if pending[one] <= settled:
                settled.add(one)
                del pending[one]
                moved = True
    if pending:
        _refuse(f"this submission's stage dependencies form a cycle through "
                f"{sample_of(sorted(pending))}; no stage in a cycle is ever "
                f"eligible, and refusing it at submission is the only moment "
                f"an operator can be told which stages are involved")


def submission_signature(owned):
    """The durable identity of one submitted intent.

    The canonical text of the NORMALIZED document, so an exact resubmission
    replays and a submission that changes any member of the intent collides
    rather than quietly rewriting durable rows.
    """
    return canonical_text(own(owned, what="a job submission"))


# -- the outbound half -------------------------------------------------------
#
# name -> (required, optional). One table, so "what does this control plane
# answer with" has a written answer rather than a survey of return statements.
# W128698: what ending one abandoned correction's episode answers. The two
# provider operation identities ride it because they are what authorized the
# act, and a consumer holding this document can re-read both of them.
ABANDONED_RESTART_SCHEMA = "baton.v12.abandoned-episode-restart/1"

CONTRACTS = {
    "stage.abandoned-restart": (("schema", "operation_id", "job_id",
                                 "stage_id", "episode", "attempt_id",
                                 "assignment", "line_id", "checkpoint_id",
                                 "preparation_operation_id",
                                 "discharge_operation_id", "ended_state"),
                                ()),
    "submission.recorded": (("submission_id", "signature", "jobs", "stages",
                             "recorded_at"), ()),
    # W358969 / DESIGN REC-7: ONE ADMITTED FRESH ATTEMPT, and every fact the
    # decision rested on. The linkage members are required rather than
    # optional because a retry whose document did not name what it replaces
    # would be a new Job with no account of why it exists -- and the operator
    # reading it after the next failure is the one who needs that account.
    "fresh-attempt.admitted": (("job_id", "prior_job_id",
                                "prior_submission_id", "prior_attempt_ids",
                                "prior_states", "work", "binding",
                                "submission_id", "stages", "exclusion",
                                "recorded_at"), ()),
    # W361912 / DESIGN SCH-1a: ONE ORDINARY JOB CREATED FROM A TEMPLATE, and
    # every fact the creation rested on. `resolution` and `resolution_digest`
    # are required rather than optional because the digest IS the identity of
    # the selected intent: W361910's acceptance review records that the task
    # statement, the acceptance contract and the selected work scope can all
    # differ while the normalized submission stays identical, so a document
    # naming only the submission could not say what was created.
    # The resolution's members travel FLATTENED here and the whole document
    # lives in the reservation row: `contracts.canonical` historically bounded a document at
    # depth 8, and a resolution carrying a normalized submission is already at
    # that bound, so `resolution` as a member is an answer nothing could
    # journal. `creation.resolution_of` is the provenance read.
    # Preserve this historical shape and replay bytes under the depth-16 limit.
    # W383217: `control` is the profile the request selected, when it did.
    "template-job.created": (("job_id", "work_id", "submission_id",
                              "resolution_digest", "template", "task",
                              "source", "scope", "acceptance", "overrides",
                              "rules", "execution_limits", "derivation",
                              "work", "binding", "stages", "servable",
                              "recorded_at"), ("control", "display_name", "project_binding", "verification_profile",
                                               # 081: the argv the Job's own task carries (`creation.task_verification`).
                                               "verification")),
    "stage.act": (("stage_id", "job_id", "kind", "episode", "act",
                   "operation_id", "offer_id", "attempt_id", "work_id"), ()),
    "stage.receipt": (("stage_id", "episode", "act", "operation_id", "state",
                       "recorded_at", "detail"), ()),
    "stage.dependency-gate": (("stage_id", "state", "open"), ()),
    "stage.recovery-gate": (("job_id", "open", "reason", "decision_id", "candidate", "lineage"), ()),
    # W385695 / DESIGN REC-9: THE PUBLICATION RECOVERY'S OWN REVIEW GATE, and
    # a separate contract from REC-8's rather than a widened one. The two
    # gates close on different facts -- that one on a validated retained
    # candidate handoff, this one on attributable publication custody -- and
    # one document that could mean either would be a reader guessing which
    # recovery it is looking at. `runnable` and `prerequisites` are required
    # members because an answer that said a gate is closed without saying
    # whether anything could run, or what is still owed, is the answer that
    # reads as progress.
    #
    # W385695 checkpoint 2 ADDS TWO OPTIONAL MEMBERS and changes no required
    # one. `bindings` is the exact custody/handoff binding set this gate was
    # decided against -- which is what a closed gate owes a reader once the
    # prerequisites ARE installed and the missing thing is a fact about one
    # execution rather than about this build -- and `stage_id` names the
    # review stage the gate is on. Optional, because the checkpoint-1 shape
    # that carried neither is still a valid rendering of a gate decided before
    # any execution existed.
    "stage.publication-gate": (("job_id", "open", "reason", "decision_id",
                                "prior_job_id", "candidate", "runnable",
                                "prerequisites"), ("bindings", "stage_id")),
    # W385695 checkpoint 2: THE VALIDATED PUBLICATION -> REVIEW HANDOFF, and
    # the ONE record that opens the gate above. Every member is a binding the
    # gate is decided on rather than a description of one: the owner decision,
    # the ORIGINAL failed attempt and its candidate, the NEW publication
    # attempt, the frozen result it published, the custody it entered, the
    # intake receipt that proves it, and the review stage plus the reviewer
    # input and servability the next stage is admitted against.
    "stage.publication-handoff": (("decision_id", "job_id", "prior_job_id",
                                   "review_stage_id", "publication_stage_id",
                                   "publication_attempt_id", "failed_attempt_id",
                                   "candidate", "output", "provenance",
                                   "custody", "intake", "reviewer",
                                   "deadline", "handed_at"), ()),
    # W385695 checkpoint 2: ONE ACT of the publication execution pass. `act`
    # is `stage`, `publish`, `custody` or `hand-off`; `outcome` is the same
    # closed set every other level-triggered pass answers with -- did this
    # tick perform it, hold it, or find it refused. `detail` carries only
    # closed words this manager owns: a contained refusal's typed category and
    # code, or the attempt the act was about. Never a refusal's prose and
    # never a worker's message.
    "publication.execution": (("decision_id", "job_id", "act", "outcome"),
                              ("detail",)),
    # One attempt at admitting one stage. `ended_state` is null while it is
    # live, and the three ending members travel together because an ending
    # nobody can order against the next assertion is not one.
    "stage.episode": (("stage_id", "episode", "offer_id", "attempt_id",
                       "opened_at", "incarnation", "ended_state",
                       "ended_revision", "ended_at"), ()),
    # `episode`, `offer_id` and `attempt_id` name the CURRENT episode and are
    # null between an ending and its replacement; `episodes` is the whole
    # append-only history, which is where an abandoned attempt stays visible.
    # W81857: `exchange` is the canonical file-exchange projection, beside
    # the runtime rather than folded into it. The two answer different
    # questions -- whether a container is up, and whether a turn is happening
    # inside it -- and the whole of this Work is that the first one was being
    # read as the second. `null` means this control plane holds no exchange
    # read at all, which is "nobody looked" and is deliberately distinguishable
    # from an exchange that has been looked at and carries no command.
    # W103076: ONE CORRECTION ROUND, which is one act about two stages. The
    # line, checkpoint and verdict identities are what AUTHORIZED the round and
    # are reported rather than stored; `ended` names the episode each stage
    # left, and the two episode documents are the ones it entered.
    "stage.correction": (("job_id", "work_id", "line_id", "checkpoint_id",
                          "verdict_id", "corrected_at", "ended",
                          "implementation", "review"), ()),
    "stage.status": (("stage_id", "job_id", "kind", "state", "work_id",
                      "profile_name", "profile_digest", "episode", "offer_id",
                      "attempt_id", "episodes", "corrections", "allocation",
                      "allocations", "gates", "receipts", "deferral",
                      "runtime", "exchange", "artifacts"),
                     ("capacity_wait", "admission_impossible", "temp_space_failure", "temp_space_exits", "temp_space_assessment", "temp_space_enforcement", "worker_identity", "served_by", "attempt_tier", "attempt_tiers", "owner_start_required", "integration_hold", "judgment_failed", "settlement", "owner_start_history", "owner_starts", "owner_start_pending", "inbox_delivery", "attempt_diagnostics", "diagnostic_degradation", "selected_at", "settled_at", "result", "execution_job_id", "execution_cancellation", "review_verdict", "removal", "verifier_diagnostics", "attempt_cause_history", "provider_sessions", "phase", "claim",
                      # 084B2c: the stage's frozen kind (`produce`, `review`; None for an operation), which a
                      # reader decides its behaviour by, never its key.
                      "stage_kind")),
    # Job 007 added the OPTIONAL `claim` member: `{"episode", "attempt_id",
    # "offer_id"}` of the live episode, present only when the canonical
    # observation found the Worker Manager's claim held by that episode's own
    # offer. The viewer reports it as a detail fact (job_observation
    # `claim_admits`: canonical snapshot, exactly one open episode row, one
    # offer id) when the Job snapshot of the same read does not carry the admit
    # receipt yet; the Job and control stores are read as separate snapshots.
    # It changes no headline. Absent means no such claim was observed.
    # Job 05U (round 8): the OPTIONAL `capacity_wait` observation publishes
    # `causes`: `[{"kind", "reason", "detail", "fix"}]`, and a credential-hold
    # cause (`kind` `account-changed`) adds `expected`, `actual` and `exits`:
    # `[{"label": "restore" | "cancel" | "re-run", "command": <one complete
    # shell command, or null when none can be printed>, "text": <prose>}]`.
    # CONTRACT: `detail`, `reason` and `text` are prose and carry no command;
    # a command is only ever a `fix` or an exit's `command`, so a reader may
    # escape prose and must print a command verbatim on its own line.
    # Optional and additive: a reader that ignores `exits` reads as before.
    # Workflow phase naming (verify-001) added the OPTIONAL `phase` member:
    # `{"name", "origin"}`, where `name` is the selected template's own display
    # name for this stage and `origin` is `template`, or the stage kind under
    # `origin` `role` for a Job without a registered template version --
    # labelled role-derived rather than relabelled. Optional and additive, so
    # a reader that ignores it reads exactly as before; the stage's persisted
    # `kind` and `stage_id` are unchanged and remain the identities commands
    # take.
    # Job 05K added the OPTIONAL `provider_sessions` member: one record per
    # implementation or design attempt that was given a best-effort resume
    # decision -- resumed, fresh and why, the session ids and the provider's
    # reported usage. A diagnostic like the cause history below: nothing
    # branches on it and no stage state is derived from it.
    # W102482 (00A) added the OPTIONAL `attempt_cause_history` member: each
    # NON-CURRENT attempt the episode history names, with its own attached
    # `runtime_id` and the retained per-attempt `diagnostics` and `removal`
    # records -- the same shapes `attempt_diagnostics` and `removal` carry for
    # the current attempt, bound to their own attempt id instead of vanishing
    # when a successor episode opens. Optional and additive, so a reader that
    # ignores it reads exactly as before, and it is a diagnostic: nothing
    # branches on it and no stage state is derived from it.
    # W386766 added the OPTIONAL `removal` member: a settlement removal of the stage's attempt (`reason`) and the
    # terminal facts retained before its exchange was removed (`terminal`, `null` when none was recorded).
    # W385263 added the OPTIONAL `review_verdict` member on a review stage: the
    # one durable verdict bound to that stage's attempt and candidate
    # checkpoint (`review_verdicts.matching`), `null` when the store was read
    # and none matches, and ABSENT when no control store was read. Optional and
    # additive, so a /9 or /10 reader that ignores it reads exactly as before.
    # W156162 added `execution_limits`, which is why STATUS_SCHEMA moved to /5.
    # W197661 added `deferral` to `stage.status`, which is why it is at /6: a
    # reader that must not mistake a re-enterable deferral for a state has to
    # be able to tell which shape it is holding.
    # W383215 / LIM-5 added the ADDITIVE `cancellation` member, which is why
    # STATUS_SCHEMA is at /8: null for a Job nobody cancelled, and the
    # `job.cancellation-report` document otherwise. No stage state changed.
    # W383217 / LIM-5 added the ADDITIVE `control` member, which is why
    # STATUS_SCHEMA is at /9: null for a Job admitted under no profile, and
    # the `job.control-report` document otherwise.
    "job.status": (("job_id", "submission_id", "input_digest",
                    "policy_digest", "test_scope", "terminal_policy",
                    "execution_limits", "stages"), ("cancellation",
                                                    "control", "created_at", "mode", "lifecycle", "budget", "closed_at",
                                                    "integration", "integration_declined", "display_name", "project_binding", "archived", "archive_receipt", "control_mode", "manual_takeover", "owner_closure", "successful_done", "work_dependencies", "verification_profile", "superseded", "host", "review_rounds", "correction_hold", "review_uncertainty", "superseded_attempts", "cost_tier", "fit",
                                                    # 081: the argv the Job's own task carries (`creation.job_verification_of`).
                                                    "verification")),
    # W385263 / M386422 added the OPTIONAL `integration` member: the owner's
    # integration receipt (`job_integration.record`), present only once it is
    # recorded. Optional and additive, so a reader that ignores it is unchanged.
    # W386746 added the OPTIONAL `integration_declined` member the same way: the
    # owner's final decision not to integrate the accepted candidate
    # (`job_integration.decline`). At most one of the two is ever present.
    # W383217: ONE JOB'S ADMITTED CONTROL, journalled inside its submission.
    "job.control": (("operation_id", "job_id", "profile", "resolved",
                     "admitted_at", "incarnation"), ()),
    # W383217: THE FIRST DEADLINE REACHED, as a fence. `requested_at` IS the
    # deadline instant (the LIM-5 trigger); `observed_at` is when a manager
    # noticed, which is evidence of the gap and never the trigger.
    "job.expiry": (("operation_id", "job_id", "trigger", "stage_id",
                    "reason", "requested_at", "deadline_at", "observed_at",
                    "incarnation"), ()),
    # W385331 added the ADDITIVE `continuations` member: the resolved
    # continuation allowance and what this Job has spent of it, reported
    # BESIDE the correction account and never merged with it. An operator
    # reading a held Job has to be able to see which of the two allowances is
    # exhausted, and one combined number cannot say.
    "job.control-report": (("profile", "resolved", "timing", "observed_at",
                            "watermark", "job", "stages", "corrections",
                            "fence"), ("continuations",)),
    # One Job the sweep's control pass decided about this tick.
    "job.control-notice": (("job_id", "outcome"),
                           ("trigger", "stage_id", "deadline_at", "detail")),
    # W383215: ONE JOB'S EXPLICIT CANCELLATION, as this store committed it.
    # `requested_at` is the LIM-5 shutdown trigger and never moves; `observed`
    # is what the request found at that instant, evidence rather than the
    # target set the sweep acts on.
    # W383217: `trigger` is `operator` on every new record, so the request
    # and the expiry fence read as one shape; a record from before it is
    # read as the operator's.
    "job.cancellation": (("operation_id", "job_id", "reason", "requested_at",
                          "incarnation", "observed"), ("trigger",)),
    # One ORDER the sweep placed for one exact target through an existing
    # owner; `evidence` carries that owner's returned identities. It proves
    # an order, never cessation.
    "job.cancellation-target": (("operation_id", "job_id", "stage_id",
                                 "episode", "attempt_id", "effect",
                                 "recorded_at", "evidence"), ()),
    # W383217 (review 2026-11-19T00-20-37Z P2): the ONE reason this store
    # gave the stop owners for a Job, journalled with the first order and
    # replayed for every later one, whichever fence record is in force.
    "job.cancellation-reason": (("operation_id", "job_id", "reason",
                                 "fence_operation_id", "recorded_at"), ()),
    "job.cancellation-target-status": (("stage_id", "episode", "attempt_id",
                                        "state", "runtime", "cleanup",
                                        "cessation", "orders"), ()),
    # W383217: `trigger` says WHICH fence this report follows -- the
    # operator's request or a stage/Job deadline -- and `observed_at` carries
    # an expiry's late observation beside the trigger it never replaces.
    "job.cancellation-report": (("operation_id", "job_id", "reason",
                                 "requested_at", "trigger_at", "trigger",
                                 "shutdown_bound_seconds", "elapsed_seconds",
                                 "shutdown", "targets"), ("observed_at", "cleanup")),
    # One target the sweep's cancellation pass asked an owner about this tick.
    "stage.cancellation": (("stage_id", "episode", "attempt_id", "effect",
                            "outcome"), ("detail",)),
    # 03H added the OPTIONAL `work_archives` member: each Job's (Work's)
    # current owner visibility receipt, present only when one exists.
    # 05J round 9 (A7) added the OPTIONAL `temp_space_remainders` member:
    # the open temp-space remainders no selected stage carries (a selection
    # with no stage at all), present only when there is one.
    # 05S added the OPTIONAL `temp_space_unstarted` member: the refused
    # recoveries of never-started attempts whose temp-space reservation is
    # still held (no stage owns such an attempt), present only when there
    # is one.
    "status": (("schema", "observed_at", "incarnation", "canonical",
                "jobs"), ("work_archives", "temp_space_remainders", "temp_space_unstarted")),
    "reconciliation": (("stage_id", "episode", "act", "outcome",
                        "operation_id"), ("detail",)),
    # W76207: ONE claimed stage's attempt at becoming a live worker. It is a
    # separate document from a reconciliation because it settles no receipt --
    # the acts it drives are journalled by the Worker Manager, and what this
    # leaf reports is which stage it asked for, and what came back.
    "stage.launch": (("stage_id", "episode", "attempt_id", "outcome"),
                     ("runtime_id", "detail")),
    # `recovered` is the manager's OWN restart report and is null on an
    # ordinary tick, so a reader can tell a resumed process from a running
    # one without keeping count of ticks. `observed` counts the canonical
    # state assertions this tick applied and `replaced` names the episodes it
    # opened because an earlier one ended -- a recovery that did something is
    # reported rather than inferred from the acts that followed it. `started`
    # names every claimed stage this tick asked the deployment to launch,
    # whatever came back.
    # W81857: `spoken` names every stage this tick published a command for
    # or drove through its ending, whatever came back. It is separate from
    # `started` for the reason `started` is separate from `acts`: they settle
    # no receipt, and what this leaf reports is which stage it asked for.
    # W85500: `refreshed` names every live attempt this tick asked the engine
    # about before it projected anything. It is separate from `observed` for
    # the reason `spoken` is separate from `started`: `observed` is canonical
    # state this manager drained, and this is the RUNTIME axis, which no
    # canonical assertion carries.
    # W383215: `cancelled` names every target the cancellation pass acted on
    # this tick, present only when it acted on one.
    # W383217: `expired` names every Job the control pass decided about this
    # tick (a journalled expiry, a replay, or a hold), present only then.
    # W385623: `analysed` names every act the retained-verification-failure
    # recovery pass performed, held or reported this tick, present only when
    # a deployment configures an analysis seam and the pass answered at all.
    "sweep": (("observed_at", "recovered", "observed", "replaced", "acts",
               "started", "spoken", "refreshed"),
              ("analysed", "cancelled", "expired")),
    # W385623: one act of the retained-failure recovery pass. `act` is
    # `observe`, `dispatch` or `deliver`; `outcome` is the same closed set
    # every other level-triggered pass answers with -- did this tick perform
    # it, hold it, or find it refused. `failure_key` is null for an ending
    # whose evidence refused before a key could be derived from it, which is
    # the reported invalid-candidate case and not a silent skip. `detail`
    # carries only closed words this manager owns: a contained refusal's
    # typed category and code, the recovery disposition the act reached, the
    # owner item's own outcome, or the reconciled dispatch state. Never a
    # refusal's prose and never a worker's message.
    "recovery.analysis": (("failure_key", "stage_id", "act", "outcome"),
                          ("detail",)),
    # W385625 / REC-8: one act of the retained VERIFICATION pass. `act` is
    # `materialize`, `execute`, `hand-off`, `renew` or `hold`; `outcome` is
    # the same closed set every other level-triggered pass answers with --
    # did this tick perform it, hold it, or find it refused. `job_id` is the
    # SUCCESSOR's, because that is the execution being advanced, and the
    # failure key beside it is the original ending the whole recovery is
    # about. `detail` carries only closed words this manager owns: a
    # contained refusal's typed category and code, the measured candidate
    # digest, the verification's own outcome and exit status, or the renewed
    # failure key. Never a refusal's prose, never a command's output.
    "recovery.verification": (("failure_key", "job_id", "act", "outcome"),
                              ("detail",)),
    # W385624 / REC-8: THE ONE LINKED VERIFICATION/REVIEW-ONLY SUCCESSOR one
    # approved owner decision admitted. Every member is a BINDING rather than
    # a copy: the failure and the decision it consumed, the retained
    # candidate's own base/head/digests, the exact approved corrected command
    # and its execution context digest, the selected stage set, the
    # owner-approved finite bounds and the LIM-5 control the submission
    # journalled, the host evidence the admission rested on, and `readiness`
    # -- which names the acts still OWED so an answer carrying a Job id
    # cannot read as a recovery that happened. `fence` is the target Job's own
    # expiry when it has one and NULL when it has none -- required rather
    # than optional, because "this admission looked and found no fence" and
    # "nobody looked" are different facts and an absent member says the
    # second one.
    "recovery.successor": (("failure_key", "decision_id", "job_id",
                            "prior_job_id", "work_id", "submission_id",
                            "stages", "work", "binding", "candidate",
                            "correction", "bounds", "control", "exclusion",
                            "fence", "readiness", "stage_ids",
                            "verification_attempt_id", "recorded_at"), ()),
    # One live attempt's runtime refresh. `state` is what the reconciliation
    # recorded, or null when this tick could not ask. `detail` carries only
    # what this manager itself can name: a contained refusal's typed category
    # and code, or `uncertain / engine-unreachable` plus the type name of the
    # failure a deployment reported its engine with. Never a refusal's prose
    # and never an engine's message -- both are composed from bytes a worker
    # or a daemon wrote, and a sweep report is read by whoever watches the
    # service.
    "stage.refresh": (("stage_id", "episode", "attempt_id", "state"),
                      ("detail",)),
    # One claimed, started stage's attempt at being COMMANDED, or at being
    # ended after it answered. `act` is `dispatch` or `conclude`; `outcome` is
    # the same closed set a launch answers with, because the question is the
    # same one: did this tick perform it, defer it, or find it refused.
    "stage.exchange": (("stage_id", "episode", "attempt_id", "act",
                        "outcome"), ("detail",)),
}


def _emit(name, members):
    required, optional = CONTRACTS[name]
    missing = [member for member in required if member not in members]
    if missing:
        raise ContractRefusal(
            "integrity", "schema",
            f"this build assembled a {name} document without "
            f"{', '.join(missing)}; an answer that does not match its "
            f"contract is one no receiver can own")
    allowed = frozenset(required) | frozenset(optional)
    extra = sorted(member for member in members if member not in allowed)
    if extra:
        raise ContractRefusal(
            "integrity", "schema",
            f"this build assembled a {name} document carrying "
            f"{', '.join(extra)}, which its contract does not name")
    ordered = tuple(required) + tuple(member for member in optional
                                      if member in members)
    return {member: members[member] for member in ordered}


def submission_recorded(**members):
    return _emit("submission.recorded", members)


def fresh_attempt_admitted(**members):
    return _emit("fresh-attempt.admitted", members)


def template_job_created(**members):
    """W361912: the answer one ordinary template creation journals."""
    return _emit("template-job.created", members)


def act(**members):
    return _emit("stage.act", members)


def receipt(**members):
    return _emit("stage.receipt", members)


def recovery_gate(**members):
    return _emit("stage.recovery-gate", members)


def publication_gate(**members):
    """W385695: the review gate of one approved publication recovery.

    CLOSED UNTIL A VALIDATED HANDOFF EXISTS, which is REC-9's own sentence and
    is the whole of what this document reports: which decision it is about,
    which candidate, and -- when it is shut -- the exact binding that is
    missing. `open` is never a field a caller supplies: it is derived from the
    committed handoff record by the owner that emits this.
    """
    return _emit("stage.publication-gate", members)


def publication_handoff(**members):
    """W385695: the validated publication->review candidate handoff."""
    return _emit("stage.publication-handoff", members)


def publication_act(**members):
    """W385695 checkpoint 2: one act of the publication execution pass."""
    return _emit("publication.execution", members)


def dependency_gate(**members):
    return _emit("stage.dependency-gate", members)


def stage_episode(**members):
    return _emit("stage.episode", members)


def correction(**members):
    return _emit("stage.correction", members)


def abandoned_restart(**members):
    """W128698: the one episode an explicit abandonment recovery ended."""
    return _emit("stage.abandoned-restart", members)


def stage_status(**members):
    return _emit("stage.status", members)


def job_status(**members):
    return _emit("job.status", members)


def status(**members):
    return _emit("status", members)


def reconciliation(**members):
    return _emit("reconciliation", members)


def stage_launch(**members):
    return _emit("stage.launch", members)


def stage_exchange(**members):
    return _emit("stage.exchange", members)


def stage_refresh(**members):
    return _emit("stage.refresh", members)


def sweep_report(**members):
    return _emit("sweep", members)


def recovery_verification(**members):
    return _emit("recovery.verification", members)


def recovery_analysis(**members):
    """W385623: one act of the retained-failure recovery pass."""
    return _emit("recovery.analysis", members)


def recovery_successor(**members):
    """W385624: the one linked successor an owner decision admitted."""
    return _emit("recovery.successor", members)


def job_cancellation(**members):
    """W383215: the committed cancellation request of one Job."""
    return _emit("job.cancellation", members)


def job_cancellation_target(**members):
    return _emit("job.cancellation-target", members)


def job_cancellation_reason(**members):
    return _emit("job.cancellation-reason", members)


def job_cancellation_target_status(**members):
    return _emit("job.cancellation-target-status", members)


def job_cancellation_report(**members):
    return _emit("job.cancellation-report", members)


def stage_cancellation(**members):
    return _emit("stage.cancellation", members)


def job_control_record(**members):
    """W383217: the admitted control of one Job. Named `_record` because
    the owner module `job_control` is imported here under its own name."""
    return _emit("job.control", members)


def job_expiry(**members):
    return _emit("job.expiry", members)


def job_control_report(**members):
    return _emit("job.control-report", members)


def job_control_notice(**members):
    return _emit("job.control-notice", members)
