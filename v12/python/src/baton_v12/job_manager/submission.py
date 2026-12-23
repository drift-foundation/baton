"""Recording one submitted intent, atomically and effectively once.

W71875. THE WHOLE SUBMISSION IS ONE ACT. A submission that recorded two of its
three Jobs and then failed would leave a pipeline nobody described, so the
Jobs, their stages and the submission row are written inside one transaction
and journalled under one operation identity.

IDEMPOTENCE AND CONFLICT ARE THE SAME MECHANISM, seen from two sides. The
operation identity is derived from the submission id, and the signature is the
canonical text of the NORMALIZED document -- so replaying the same intent
returns the first outcome, and reusing a submission id for a different intent
collides at the journal instead of rewriting durable rows. A Job id already
recorded under ANOTHER submission is refused durably, because the conflict is
a fact about the store rather than a transient condition a retry could clear.
"""

from ..records import read_rows

import json

from ..contracts import ContractRefusal
from ..contracts.errors import name_value, sample_of
from ..worker_manager import boundaries
from . import documents, episodes, execution_limits, job_control, schema
from .store import job_signature

__all__ = ["job_of", "job_rows", "jobs_of", "stage_rows", "stages_of",
           "submission_of", "submission_rows", "submit"]

_KIND = "submission.record"


def operation_id(submission_id):
    """The one derived identity a submission's record is journalled under.

    Derived rather than supplied, so an operator resubmitting the same
    document cannot make it a new act by forgetting what the last one was
    called.
    """
    return f"{_KIND}:{submission_id}"


def submit(store, document, *, request_id=None, project_uuid=None, source_commit=None, project_admission=None, ownership=None):
    """Record one submission, or replay the outcome of recording it.

    Answers a `submission.recorded` document naming the stage ids this
    submission created, which is what a caller needs to ask for status
    afterwards.
    """
    owned = documents.owned_submission(document)
    if owned["schema"] == documents.RESEARCH_SUBMISSION_SCHEMA:
        raise ContractRefusal("refused", "precondition", "research submissions require a MANUAL phase selection through the serving manager")
    for job in owned["jobs"]:
        job_control.require_ordinary_profile(job.get("control"))
    if any(value is not None for value in (request_id, project_uuid, source_commit, project_admission, ownership)):
        from .request_acceptance import submit_document
        return submit_document(store, owned, request_id=request_id, project_uuid=project_uuid,
                               source_commit=source_commit, project_admission=project_admission, ownership=ownership)
    return _submit_owned(store, owned)


def _submit_owned(store, owned, *, manual_execution=None, replacement=None):
    # Internal normalized submission; recovery validates its exact reserved
    # document before reaching this shared atomic writer.
    submission_id = owned["submission_id"]
    # THE NORMALIZED DOCUMENT IS THE OPERANDS, not a member wrapping it. The
    # canonical serialization is bounded by depth, and one decorative level of
    # nesting is the difference between a submission this build can sign and
    # one it refuses for a reason that has nothing to do with the operator.
    signature = job_signature(_KIND, owned)

    def act(connection):
        from . import manual
        validate_available(store, connection, owned, signature, manual_execution=manual_execution, replacement=replacement)
        _require_admission(store, owned, signature, manual_execution)
        recorded_at = store._now()
        connection.execute(
            "INSERT INTO submissions (submission_id, signature, document, "
            "incarnation, recorded_at) VALUES (?, ?, ?, ?, ?)",
            (submission_id, signature,
             json.dumps(owned, sort_keys=True, ensure_ascii=False),
             store.incarnation, recorded_at))
        stages = []
        for ordinal, job in enumerate(owned["jobs"]):
            _job(connection, store, submission_id, ordinal, job)
            for position, stage in enumerate(job["stages"]):
                stages.append(_stage(connection, store, job["job_id"],
                                     position, stage, recorded_at))
        return documents.submission_recorded(
            submission_id=submission_id, signature=signature,
            jobs=[job["job_id"] for job in owned["jobs"]], stages=stages,
            recorded_at=recorded_at)

    return store.transact(operation_id(submission_id), _KIND, signature, act)


def validate_available(store, connection, owned, signature, *, manual_execution=None, replacement=None):
    """Validate every store-dependent submission guard before spending a permit."""
    submission_id = owned["submission_id"]
    from . import manual
    for job in owned["jobs"]:
        job_id = job["job_id"]
        from .same_job_recovery import require_dispatch
        require_dispatch(store, job_id)
        from .creation import require_nomination_admission
        require_nomination_admission(connection, job_id)
        if replacement is not None:
            from .creation import require_replacement_consumption
            require_replacement_consumption(store, connection, owned, replacement)
        elif manual_execution is None:
            manual.refuse_reserved(connection, job_id, submission_id)
        else:
            gate = manual.execution_gate(connection, job_id, store._now())
            if (gate is None or manual_execution != job_id or submission_id != job_id
                    or gate["state"] != "selected" or gate["timing"] != "trusted" or gate["expired"]):
                raise ContractRefusal("refused", "precondition", "research submission requires a current MANUAL selection")
    _unclaimed(connection, submission_id, owned, signature)


def _require_admission(store, owned, signature, manual_execution):
    from . import creation, request_acceptance, recovery_admission, same_job_recovery
    for job in owned["jobs"]:
        same_job_recovery.require_dispatch(store, job["job_id"])
    bound = request_acceptance.document_binding(store, owned["submission_id"]) or recovery_admission.bound(store, owned["submission_id"])
    if bound is not None:
        if bound["signature"] != signature:
            raise ContractRefusal("refused", "precondition", "document differs from its admission receipt")
        return
    for job in owned["jobs"]:
        if creation.project_binding_of(store, job["job_id"]) is not None:
            continue
        if manual_execution == job["job_id"]:
            # Root lineage and explicit phase selection are checked in the same lock.
            request_acceptance.require_manual_lineage(store, manual_execution)
            continue
        # Recovery writers must retain exact document lineage before reaching
        # this atomic recorder. A reservation alone is not an admission.
        lineage = request_acceptance.document_binding(store, owned["submission_id"])
        if lineage is None:
            raise ContractRefusal("refused", "precondition",
                "new document submission requires request UUID, explicit project UUID, source commit and installed host authority; no admission lineage is journalled")


# THE RESERVATION RELATIONS, as one statement. Both tables carry the same
# three identifying columns for the same reason -- a reservation owns a Job
# name AND a submission name, and only the exact document it was taken for may
# consume it -- so the union is the whole of "who already owns this identity".
# A fourth column names which admission it is, so the refusal below can say so
# without the caller guessing from the shape.
_RESERVATIONS = (
    "SELECT job_id, submission_id, submission_signature, "
    "'fresh attempt' AS by FROM fresh_attempts "
    "WHERE submission_id = ? OR job_id IN ({names}) "
    "UNION ALL "
    "SELECT job_id, submission_id, submission_signature, "
    "'template creation' AS by FROM template_jobs "
    "WHERE submission_id = ? OR job_id IN ({names})")


def _unclaimed(connection, submission_id, owned, signature):
    """Refuse a Job identity another submission already holds, BEFORE writing.

    THE ORDER IS WHAT KEEPS THE SUBMISSION ATOMIC. A durable refusal is itself
    a committed outcome, so `transact` keeps the writes that preceded it --
    which is right for an act whose partial effect IS the outcome and exactly
    wrong for this one: a submission that recorded its first Job and refused
    its second would leave half a pipeline behind a sealed refusal. So the
    whole conflict is decided in one read before the first insert, and the
    refusal it raises has nothing to keep.

    DURABLE, because it is not a race a caller can retry out of. Two intents
    claim one identity and the first one recorded is the one the pipeline is
    running, so the resubmission is told the same thing every time rather than
    something new once the store has moved on.

    The read decides INSIDE the write lock `transact` already holds, so no
    concurrent submission can insert between this check and the inserts below.
    """
    wanted = [job["job_id"] for job in owned["jobs"]]
    for row in connection.execute("SELECT result FROM operations WHERE kind='admission.document-reserved' AND state='committed'"):
        held = json.loads(row[0])
        # A completed reservation is historical lineage. Existing submission
        # replay and the settled Job-identity check below own its conflicts.
        if connection.execute("SELECT 1 FROM submissions WHERE submission_id=?", (held["submission_id"],)).fetchone() is not None:
            continue
        if (held["submission_id"] == submission_id or set(held["job_ids"]) & set(wanted)) and (held["submission_id"] != submission_id or held["signature"] != signature):
            raise ContractRefusal("refused", "precondition", "document or member identity is reserved by another admission request")
    # W358969 review R6: AND THE IDENTITIES A FRESH ATTEMPT HAS RESERVED.
    #
    # ONE IDENTITY HAS ONE OWNER, and until now this knew about only half of
    # them. A fresh attempt reserves its Job id durably before it publishes a
    # deployment binding for it, precisely so no second writer can take that
    # name in between -- and an ordinary submission went straight past the
    # reservation and recorded the Job anyway, which left the retry holding a
    # binding for somebody else's pipeline and refusing at its own submit.
    # The reservation is in this store, the check belongs in this store's own
    # conflict decision, and it is made in the same lock as the one below.
    #
    # THE RETRY'S OWN SUBMISSION IS NOT A CONFLICT WITH ITSELF. The row
    # records which submission the reservation is for, so the one submission
    # the reservation exists to admit passes and every other is refused.
    # W358969 review R9: THE RESERVATION NAMES AN INTENT, NOT A NAME. The
    # first cut exempted any submission whose id matched, so a second writer
    # reusing that id with a DIFFERENT document recorded its own Jobs under
    # the reserved identity and the retry published a binding for a pipeline
    # nobody had described. What passes is the exact document the reservation
    # was taken for, compared by the canonical signature this store itself
    # computed when it reserved.
    # W358969 review R12: BY SUBMISSION IDENTITY AS WELL AS BY JOB.
    #
    # The first cut loaded reservations whose JOB ids occurred in the
    # incoming document, so a second submission that reused the reserved
    # SUBMISSION id for an entirely different Job saw no reservation at all
    # and recorded itself -- and the retry, whose operation identity is
    # derived from that submission id, then collided after it had already
    # published a deployment binding. A reservation owns both names.
    # W361912 review 2026-10-26T19-22-51Z R1: AND THE IDENTITIES A TEMPLATE
    # CREATION HAS RESERVED, which is the SAME sentence a third time.
    #
    # `creation._reserved` writes `template_jobs` before it publishes a Work
    # authorization or a deployment binding, exactly as a fresh attempt writes
    # `fresh_attempts`, and for exactly the same reason. This query knew about
    # two of the three relations -- so the reviewer's probe interrupted a
    # creation after its binding was published, called this API with the
    # reserved Job identity and a DIFFERENT document, and recorded it. The
    # creation then refused at its own submit with its binding stranded, while
    # telling the operator that repeating the request would finish it.
    #
    # ONE QUERY OVER BOTH RELATIONS, because two queries are two chances to
    # add a third relation to only one of them. The columns are deliberately
    # the same three in both tables, and `_RESERVATIONS` names them once.
    reserved = sorted(
        (row[0], row[1], row[2], row[3]) for row in connection.execute(
            _RESERVATIONS.format(
                names=", ".join("?" * len(wanted))),
            (submission_id,) + tuple(wanted) + (submission_id,)
            + tuple(wanted)))
    conflicting = [one for one in reserved
                   if one[1] != submission_id or one[2] != signature]
    if conflicting:
        held = conflicting[0]
        # WHICH NAME WAS TAKEN, said plainly, because the two are different
        # mistakes: one submission reusing a reserved Job, and one reusing a
        # reserved submission id for something else entirely.
        overlapping = [one for one, _, _, _ in conflicting if one in wanted]
        # WHICH KIND OF ADMISSION HOLDS IT, named from the relation the row
        # came from rather than assumed. The remedy is the same either way and
        # the sentence should still be true.
        by = held[3]
        raise ContractRefusal(
            "refused", "precondition",
            # THE ARTICLE IS THE SENTENCE'S, NOT THE COLUMN'S. The two
            # branches need different ones, so `by` is the bare noun -- the
            # first cut put "a" in the column and the non-overlapping branch
            # read "by the a fresh attempt", which `test_fresh_attempt`
            # caught.
            (f"{sample_of(overlapping)} is RESERVED by a {by} "
             if overlapping else
             f"submission {name_value(submission_id)} is RESERVED by the "
             f"{by} for Job {name_value(held[0])}, which is not in "
             f"this document; the admission ")
            + f"recorded under submission {name_value(held[1])}"
            + (" for a different document than this one"
               if held[1] == submission_id and overlapping else "")
            + "; that admission is in progress or incomplete and owns the "
              "identity, so a second submission taking the name would "
              "strand whatever it has already published")
        # ORDINARY, NOT DURABLE, and the difference matters here. A durable
        # refusal is a committed OUTCOME FOR THIS OPERATION IDENTITY -- and
        # this operation identity is derived from the submission id, which
        # belongs to the reservation holder. Sealing a refusal under it would
        # let an intruder's rejected document permanently poison the one
        # submission the reservation exists to admit, which is a worse
        # outcome than the collision. The conflict below is durable because
        # the identity there really is settled by another pipeline.
    taken = sorted(
        row[0] for row in connection.execute(
            "SELECT job_id FROM jobs WHERE submission_id != ? AND job_id IN "
            "(" + ", ".join("?" * len(wanted)) + ")",
            (submission_id,) + tuple(wanted)))
    if taken:
        raise ContractRefusal(
            "refused", "precondition",
            f"{sample_of(taken)} is already recorded by another submission; "
            f"one Job identity names one pipeline, and a second submission "
            f"reusing it would silently take over the first one's stages",
            durable=True)


def _job(connection, store, submission_id, ordinal, job):
    # NO LOCAL CONSTRAINT HANDLER. `_unclaimed` decided the one conflict this
    # table can have, inside the same lock, so an integrity error reaching
    # here would be a defect in that decision rather than a caller's mistake
    # -- and `transact` rolls a fault back whole, which is what a defect
    # deserves and what a durable refusal would not do.
    connection.execute(
        "INSERT INTO jobs (job_id, submission_id, ordinal, input_digest, "
        "policy_digest, test_scope, terminal_policy) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (job["job_id"], submission_id, ordinal, job["input_digest"],
         job["policy_digest"],
         json.dumps(job["test_scope"], ensure_ascii=False),
         job["terminal_policy"]))
    # W156162: ITS REQUESTED CEILINGS AND THE GENERATION IT IS ADMITTED UNDER.
    #
    # EVERY Job gets a row, including one that configured nothing, and review
    # 2026-09-13T01:13:49Z R1 is why: the preserved DEFAULTS are as much a part
    # of a Job's admitted configuration as an override is. A Job with no row
    # would have nothing pinning its 3600, and a later default change would
    # reinterpret it -- which is the exact defect the probe demonstrated.
    requested = execution_limits.admission_requested(
        job.get(documents.JOB_LIMIT_MEMBER), job.get(documents.JOB_CONTROL_MEMBER))
    if execution_limits.CURRENT_GENERATION >= 3:
        from . import worker_resources
        selections = requested.get("worker_resources", {})
        if set(selections) - {stage["kind"] for stage in job["stages"]}:
            raise ContractRefusal("integrity", "schema", "resource request names an absent phase")
        requested["worker_resources"] = {
            stage["kind"]: worker_resources.resolve(selections.get(stage["kind"]), stage.get("resource_bounds"))
            for stage in job["stages"]}
    connection.execute(
        "INSERT INTO job_execution_limits (job_id, requested, "
        "compatibility_generation) VALUES (?, ?, ?)",
        (job["job_id"],
         json.dumps(requested, sort_keys=True, ensure_ascii=False),
         execution_limits.CURRENT_GENERATION))
    # W383217: AND ITS CONTROL, IN THE SAME ACT. A Job that selected a
    # profile is admitted with it or not at all; the record is journalled on
    # this connection, agreeing with the ceilings the generation just stamped
    # resolves to, and nothing admits the Job without it.
    if documents.JOB_CONTROL_MEMBER in job:
        job_control.record_within(
            store, connection, job_id=job["job_id"],
            control=job[documents.JOB_CONTROL_MEMBER],
            limits=execution_limits.resolved(
                requested, execution_limits.CURRENT_GENERATION))


def _stage(connection, store, job_id, ordinal, stage, recorded_at):
    """One submitted stage, and the first episode that will try to admit it.

    THE STAGE AND ITS FIRST EPISODE ARE ONE ACT. W73629 moved the offer and
    attempt identities onto the episode, because a stage can outlive the offer
    that was trying to admit it -- but a stage with no episode at all would be
    one nothing could ever admit, so the first one is opened here rather than
    waiting for a sweep to notice it is missing.

    New identities are DERIVED once in `open_first`, then stored on the
    episode. Schema migration separately preserves the plain identities an
    old store already used; new stores use bounded worker-contract identities
    from their first episode onward.
    """
    stage_id = documents.stage_id(job_id, stage["kind"])
    connection.execute(
        "INSERT INTO stages (stage_id, job_id, ordinal, kind, work_id, "
        "profile_name, profile_digest, depends_on) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (stage_id, job_id, ordinal, stage["kind"], stage["work_id"],
         stage["profile_name"], stage["profile_digest"],
         json.dumps(stage["depends_on"], sort_keys=True, ensure_ascii=False)))
    episodes.open_first(connection, store, stage_id, recorded_at)
    return stage_id


# -- the owned reads ---------------------------------------------------------
#
# One crossing per table. The store is a receiving trust domain like any
# other: this process did not write the bytes it is reading, and a durable
# value that no longer round-trips is exactly the case a control store exists
# to survive.

def submission_rows(store):
    return [boundaries.row(record, "a persisted submission",
                           schema.SUBMISSION_COLUMNS)
            for record in read_rows(store._connection, 'submissions', order=('recorded_at', 'submission_id')).fetchall()]


def submission_of(store, submission_id):
    boundaries.identity(submission_id, "a submission id")
    found = read_rows(store._connection, 'submissions', equal=(('submission_id', submission_id),)).fetchone()
    if found is None:
        return None
    return boundaries.row(found, "a persisted submission",
                          schema.SUBMISSION_COLUMNS)


def job_rows(store):
    return [boundaries.row(record, "a persisted Job", schema.JOB_COLUMNS)
            for record in read_rows(store._connection, 'jobs', order=('submission_id', 'ordinal')).fetchall()]


def execution_limits_of(store, job_id):
    """One Job's admitted execution configuration: what it asked for, and the
    frozen compatibility generation its preserved defaults come from.

    W156162. The public immutable reader: a Job's own intent, owned on the way
    out of the store exactly as it was owned on the way in, with absence as an
    ordinary answer rather than a refusal. Resolution to effective per-boundary
    seconds belongs to `execution_limits.resolved`, which this deliberately
    does not do -- what a Job asked for and what a boundary gets are two facts,
    and a reader that conflated them could not report a preserved default as
    one.
    """
    boundaries.identity(job_id, "a Job id")
    found = read_rows(store._connection, 'job_execution_limits', equal=(('job_id', job_id),)).fetchone()
    if found is None:
        # A JOB ADMITTED BEFORE THIS FEATURE. It configured nothing and ran
        # under the four numbers generation 0 freezes, and saying so is what
        # keeps it meaning what it meant rather than inheriting a later default.
        return {"requested": None,
                "compatibility_generation":
                    execution_limits.LEGACY_GENERATION}
    row = boundaries.row(found, "a persisted Job execution limit",
                         schema.JOB_EXECUTION_LIMIT_COLUMNS)
    held = row["requested"]
    return {"requested": execution_limits.requested_from_row(
                held if isinstance(held, str)
                else json.dumps(held, sort_keys=True, ensure_ascii=False)),
            "compatibility_generation": execution_limits.owned_generation(
                row["compatibility_generation"])}


def job_execution_context(store, job_id, *, attempt_id,
                          runtime_input_digest, runtime_policy_digest):
    """The launch carrier's `job_execution`, composed by the JOB'S OWN OWNER.

    W156162 PLAN item 3: "resolve through the immutable public Job reader at
    launch preparation". This is that reader. The Worker Manager's launch
    carrier states what a container is running; deciding WHICH configuration
    that is belongs here, where the Job's admitted settings and the generation
    it was admitted under are held -- and a Worker Manager composing it from
    parts would be a second party resolving a Job's configuration.

    THE JOB'S IDENTITIES AND THE RUNTIME'S ARE BOTH STATED. A review or a
    derived judgment legitimately runs over a frozen input that is not the
    Job's original one, so the runtime's actual input and policy identities are
    the caller's to supply and are carried beside the Job's rather than
    compared with them. What this owner will not do is invent either.

    IT READS AND WRITES NOTHING ELSE. No store mutation, no resolution stored:
    the effective values are derived from the Job's own settings under its own
    frozen generation every time, which is what makes a later default change
    unable to reinterpret it.
    """
    held = execution_limits_of(store, job_id)
    episode = read_rows(store._connection, 'episodes', columns=('stage_id',), equal=(('attempt_id', attempt_id),)).fetchone()
    phase = None if episode is None else read_rows(store._connection, 'stages', columns=('kind',), equal=(('stage_id', episode['stage_id']), ('job_id', job_id))).fetchone()
    phase_pins = {}
    if phase is not None and held["compatibility_generation"] >= 3:
        from . import worker_resources
        stage = next(entry for entry in stages_of(store, job_id) if entry["kind"] == phase["kind"])
        phase_pins = {"stage_kind": phase["kind"], "resource_bounds": stage.get("resource_bounds", worker_resources.defaults(held["compatibility_generation"]))}
    return {**phase_pins, "job_id": boundaries.identity(job_id, "a Job id"),
            "attempt_id": boundaries.identity(attempt_id,
                                              "a runtime attempt id"),
            "job_input_digest": job_of(store, job_id)["input_digest"],
            "job_policy_digest": job_of(store, job_id)["policy_digest"],
            "runtime_input_digest": boundaries.text(
                runtime_input_digest, "a runtime's input digest"),
            "runtime_policy_digest": boundaries.text(
                runtime_policy_digest, "a runtime's policy digest"),
            "execution_limits": execution_limits.resolved(
                held["requested"], held["compatibility_generation"]),
            "execution_limits_digest": _sealed(execution_limits.resolved(
                held["requested"], held["compatibility_generation"]))}


def boundary_seconds(store, job_id, boundary):
    """One Job's effective ceiling at ONE boundary, from its own owner.

    W156162. Not every consumer of a Job's ceilings is composing a launch: the
    host-side reconciled owners run the deployment's required test in THIS
    process, so there is no container, no delivery and no document -- and
    `job_execution_context` would oblige a caller with none of those to invent
    an attempt id and two runtime digests it has no fact for.

    WHAT IT WILL NOT DO IS LET A CALLER NAME A BOUNDARY NOBODY OWNS. The
    boundary set is this owner's, so an unknown one is a refusal here rather
    than a `KeyError` in whichever assembly asked -- and, like every other
    reader on this path, the answer is resolved through the generation the Job
    was ADMITTED under rather than today's defaults.
    """
    if boundary not in execution_limits.BOUNDARIES:
        raise ContractRefusal(
            "integrity", "schema",
            f"{name_value(boundary)} is not an execution boundary this build "
            f"owns; a ceiling can only be asked for where one is defined")
    # AND THE JOB MUST EXIST BEFORE ITS CONFIGURATION IS RESOLVED. Review
    # 2026-09-13T03:27:43Z [P2]: `execution_limits_of`'s missing-row answer is a
    # COMPATIBILITY answer for a Job admitted before this table existed, and it
    # cannot tell that apart from a Job nobody ever submitted -- so a misspelled
    # or foreign id came back with the preserved defaults and a host path ran
    # under ceilings belonging to nothing. `job_execution_context` already asks
    # `job_of`; this reader did not.
    #
    # THE COMPATIBILITY ANSWER IS UNTOUCHED. A Job this store HOLDS with no
    # limits row still resolves through generation 0 exactly as it did; what is
    # refused is a name the store does not hold at all.
    job_of(store, job_id)
    held = execution_limits_of(store, job_id)
    return execution_limits.resolved(
        held["requested"],
        held["compatibility_generation"])["boundaries"][boundary]["seconds"]


def _sealed(document):
    """The canonical digest the launch carrier compares against.

    One spelling, written here because the Job owner is what produces the
    document and the carrier is what checks it; two spellings of one digest
    would be two components disagreeing about a seal neither could debug.
    """
    import hashlib

    return "sha256:" + hashlib.sha256(
        json.dumps(document, sort_keys=True, separators=(",", ":"),
                   ensure_ascii=False, allow_nan=False)
        .encode("utf-8")).hexdigest()


def job_of(store, job_id):
    """The one Job a stage row names.

    Stage rows carry the Job id and nothing the Job owns, so every reader that
    needs the immutable input identity, the policy digest or the bounded scope
    comes back here for it. A stage naming a Job this store does not hold is a
    refusal rather than an absence: the two tables are written in one
    transaction, so reaching that state means the rows were changed underneath
    the process rather than that the caller asked for something optional.
    """
    boundaries.identity(job_id, "a Job id")
    found = read_rows(store._connection, 'jobs', equal=(('job_id', job_id),)).fetchone()
    if found is None:
        raise ContractRefusal(
            "refused", "precondition",
            f"stage rows name Job {name_value(job_id)} and this store holds "
            f"no such Job")
    return boundaries.row(found, "a persisted Job", schema.JOB_COLUMNS)


def jobs_of(store, submission_id):
    boundaries.identity(submission_id, "a submission id")
    return [boundaries.row(record, "a persisted Job", schema.JOB_COLUMNS)
            for record in read_rows(store._connection, 'jobs', equal=(('submission_id', submission_id),), order=('ordinal',)).fetchall()]


def stage_rows(store):
    return [_stage_record(store, record)
            for record in read_rows(store._connection, 'stages', order=('job_id', 'ordinal')).fetchall()]


def stage_row(store, stage_id):
    """ONE stage's validated row, or None -- read, never accepted.

    02T: readers that prove one stage used to walk `stage_rows` whole, which
    validated every stage of every Job per question and made a per-stage pass
    quadratic in the store. Same read boundary, same validation, one row.
    """
    boundaries.identity(stage_id, "a stage id")
    record = read_rows(store._connection, 'stages',
                       equal=(('stage_id', stage_id),)).fetchone()
    return None if record is None else _stage_record(store, record)


def stages_of(store, job_id):
    boundaries.identity(job_id, "a Job id")
    return [_stage_record(store, record)
            for record in read_rows(store._connection, 'stages', equal=(('job_id', job_id),), order=('ordinal',)).fetchall()]


def _submitted_entry(store, job_id):
    """The Job's own entry in the submission document it was admitted in, or `None`."""
    job = job_of(store, job_id)
    row = None if job is None else read_rows(store._connection, 'submissions', columns=('document',), equal=(('submission_id', job['submission_id']),)).fetchone()
    return None if row is None else next((j for j in json.loads(row["document"]).get("jobs", []) if j["job_id"] == job_id), None)


def submitted_stages(store, job_id):
    """The Job's stages exactly as submitted (dependencies and, 084A2, frozen records included), in order."""
    entry = _submitted_entry(store, job_id)
    return [] if entry is None else list(entry["stages"])


def _stage_record(store, record):
    stage = boundaries.row(record, "a persisted stage", schema.STAGE_COLUMNS)
    original = next((s for s in submitted_stages(store, stage["job_id"]) if s["kind"] == stage["kind"]), {})
    from .profile_choices import own
    return dict(stage, **own(original))
