"""Creating an ORDINARY JOB from a versioned template. W361912.

DESIGN SCH-1a, owner 2026-10-24. "Ordinary creation MUST NOT require
operator-authored manifests or bespoke launch packets, nor duplicate
admission, uniqueness or recovery in a helper. The Job manager owns validation
and admission of the instantiated workflow through the existing owning APIs.
The CLI requests the operation and reports its result."

WHAT WAS MISSING, AND IT IS NOT THE RESOLVER. W361910 delivered
`templates.resolve`, `templates.owned_resolution` and
`templates.submission_for_admission`, and its acceptance review is explicit
that those are "not an atomic admission, cross-owner recovery protocol or full
workflow execution proof". What this module adds is the operation that spends
a resolution: one manager-owned act that reserves the identity, composes the
Work authorization and the deployment binding through their owners, records
the submission and journals the whole thing replayably.

AND THE OTHER HALF IS THAT NOBODY COULD SUPPLY THE RESOLVER'S OPERANDS.
`templates.resolve` needs a configuration naming each role's
`profile_name`/`profile_digest`, and a source naming the Job's `input_digest`
and `policy_digest`. Those four are not an operator's to know, and the rule
that proves it is `stage_execution._disagreements` -- the scheduler's own
comparison, which decides which configured worker may serve a stage by
checking, per stage, the serving worker's `launch_role` against the stage
kind, its manifest `work_ref.work_id` against the binding's Work, its
`profile_name` and `profile_digest` against the stage's,
`job_input_identity(manifest)` against the Job's `input_digest`, and its
`policy_digest` against the Job's. Every one of those is a fact the DEPLOYMENT
holds about the workers it installed. An operator typing them is configuring
the pool from a Job, and typing one wrong produces a configuration that
validates cleanly and whose stages no worker can ever be selected for -- which
is the failure the pilot actually recorded.

SO THE REQUEST IS INPUT ONLY and the derivation is a port. The caller supplies
the template selection, the task, the two scopes, the acceptance criteria and
the permitted overrides. `derivation` answers what this deployment installed;
this module holds it to the shape `templates.resolve` requires and then asks
the SELECTOR whether the result can actually be served, because a derivation
this module believed and the scheduler would reject is the same defect wearing
a different coat.

THE FULL RESOLUTION DIGEST IS THE IDENTITY OF THE SELECTED INTENT, and that is
W361910's acceptance review speaking: "Task statement, acceptance and work
scope can differ without changing the legacy submission; a submission
signature alone is therefore insufficient to identify that complete selected
intent." So the reservation records `resolution_digest`, a replay is the same
digest, and a second request whose statement, acceptance or work scope differs
refuses as the different creation it is -- even though `submission.submit`
would have replayed it happily.

THE ORDER OF THE CUTS IS THE RECOVERY STORY, and it is `fresh_attempt`'s
order, for `fresh_attempt`'s reasons.

  1. derive the deployment's facts and resolve -- no store is touched
  2. hold the instance, then re-derive and re-resolve inside the guard
  3. CUT A: reserve the identity, the submission name and the resolution
     digest, inside this store's write lock
  4. acquire the holder, so exactly one admission publishes this identity's
     external effects
  5. CUT B: the Work authorization, then the deployment binding. A binding
     with no Job is INERT, so it is the safe half to publish first
  6. ask the selector whether each resolved stage can be served, with the
     binding now published
  7. agree the compatibility generation and take the submission THROUGH
     `templates.submission_for_admission`, which is the accepted consumption
     contract
  8. CUT C: `submission.submit`
  9. mark the intent created and journal the answer

NOTHING OUTSIDE THIS STORE IS TOUCHED BEFORE CUT A. That ordering is
`fresh_attempt`'s own correction carried forward: its first cut authorized the
Work first, so a request differing from a recorded one minted a Work on the
Authority and THEN refused as a collision -- an effect performed for an
operation that was never admitted.

WHAT THIS MODULE DOES NOT OWN. It records no second account of a submission,
an offer, a runtime or a review; `submission.submit` still owns submission
identity and atomicity and `fresh_attempt.admit` still owns retry, both
untouched. It performs no Git operation, opens no container, reads no
credential and takes no review decision. It does not schedule: whether the
created Job then RUNS is the serving loop's, and this module stops at a
recorded, bound, servable Job.
"""

from ..records import read_rows

import json
import sqlite3
import uuid

from ..contracts import ContractRefusal, digest
from ..contracts.errors import name_value, sample_of
from ..worker_manager import boundaries
from . import (documents, execution_limits, role_capability, role_contract,
               submission, templates)
from .schema import check_authority
from .store import job_signature

__all__ = ["generated_work_id", "intent_of", "job_work_of", "project_binding_of",
           "recorded_creation", "project_source_of", "project_pool_of", "job_candidate_cap_of",
           "ACQUIRE_KIND", "CREATE_KIND", "DERIVATION_MEMBERS",
           "INSTALLED_SOURCE", "INTENT_KIND", "PROFILE_MEMBERS",
           "create_operation_id", "create_template_job", "created_job_of",
           "created_job_rows", "intent_operation_id",
           "job_task_of", "job_verification_of", "resolution_of", "submission_id_for",
           "task_verification"]

START_REQUEST_SCHEMA = "baton.v12.start-work-request/1"
START_SNAPSHOT = "template_job.start-snapshot"
SOURCE_SNAPSHOT = "template_job.source-snapshot"
ACTIVATE_KIND = "template_job.work-activate"

PROJECT_REQUEST_SCHEMA = "baton.v12.project-job-request/1"
PROJECT_BIND_KIND = "template_job.project-bind"

INTENT_KIND = "template_job.intend"
ACQUIRE_KIND = "template_job.acquire"
CREATE_KIND = "template_job.create"

# What the deployment's derivation port must answer. CLOSED, because a member
# this module does not resolve is a fact somebody believes is being used.
DERIVATION_MEMBERS = ("work_id", "input_digest", "policy_digest", "profiles")
# W363066: AND THE TWO A SELECTION-AWARE DERIVATION ADDS. A deployment that
# answers them delivers THIS Job's own task; one that does not is serving the
# installed task, which is the behaviour every Job had before this and is
# preserved rather than broken.
TASK_MEMBERS = ("task_document", "input_manifest")
# W385331 (review 2026-11-20T23-15-20Z C1): what each configured lane DECLARES,
# `{role: {worker_id: outputs}}`, as the deployment's own actual composed
# inputs. Optional in the derivation's shape, because a derivation port that
# predates this member still answers for the baseline workflow; a template that
# binds a result contract REQUIRES it, below.
DECLARATION_MEMBERS = ("declarations", "verification_profiles")
# 02O: each lane's eligible workers' OWN resource bounds, `{kind: [caps...]}`.
# A stage's `resource_bounds` is the per-member maximum across a lane and so
# is only an upper bound; a request must also fit ONE real worker.
WORKER_BOUNDS_MEMBER = "worker_bounds"
PROFILE_MEMBERS = ("profile_name", "profile_digest")

# The one source a creation may select: the one this instance installed. An
# enum of one says the decision was made rather than skipped --
# `documents.TERMINAL_POLICIES` is the same shape for the same reason -- and a
# second member would be a source-profile decision nobody has made.
INSTALLED_SOURCE = "installed"


def _refuse(message, *, category="integrity", code="schema", durable=False):
    raise ContractRefusal(category, code, message, durable=durable)


def intent_operation_id(job_id):
    return f"{INTENT_KIND}:{job_id}"


def acquire_operation_id(job_id, holder):
    return f"{ACQUIRE_KIND}:{job_id}:{holder}"


def create_operation_id(job_id):
    return f"{CREATE_KIND}:{job_id}"


def ordinary_uuid(value, *, what="ordinary Job id"):
    """Only the canonical OS-random UUIDv4 wire shape is admitted."""
    try:
        parsed = uuid.UUID(value) if type(value) is str else None
    except ValueError:
        parsed = None
    if parsed is None or parsed.version != 4 or str(parsed) != value:
        _refuse(f"an {what} must be a canonical UUIDv4")
    return value


def submission_id_for(job_id):
    """`templates.submission_id_for`'s spelling, reached rather than copied."""
    return templates.submission_id_for(job_id)


def create_template_job(store, operations, *, request, derivation,
                        authorization, binding, ownership, project_admission=None):
    """Create one ordinary Job from a versioned template, or replay doing so.

    Answers a `template-job.created` document. Every refusal names the fact
    that stopped it and says whether anything was published.

    `operations` is accepted and deliberately UNUSED for any decision: it is
    the manager's canonical-operations object, and a creation issues no offer,
    starts no runtime and takes no claim. It is in the signature because the
    reads this operation performs are the same reads the serving loop's object
    exposes, and a later slice that needs one will not change this surface.
    """
    for port, what in ((derivation, "the deployment derivation port"),
                       (authorization, "the Work authorization port"),
                       (binding, "the deployment binding port"),
                       (ownership, "the instance ownership port")):
        if port is None:
            _refuse(f"an ordinary creation composes four owners and {what} is "
                    f"absent; this operation does not decide an owner's fact "
                    f"for it by assuming one",
                    category="refused", code="precondition")
    _one_instance(store, {"the deployment derivation port": derivation,
                          "the Work authorization port": authorization,
                          "the deployment binding port": binding,
                          "the instance ownership port": ownership})

    # THE REQUEST IS OWNED, AND ITS IDENTITY IS THE CALLER'S INTENT ALONE.
    #
    # Review 2026-10-26T19-22-51Z R2: the first cut resolved against the
    # DERIVATION before it replayed, and keyed the journal signature on the
    # resulting resolution digest -- so an identical caller request repeated
    # after this deployment's own inputs moved was refused as a "different
    # creation" instead of replaying the creation it had already performed.
    # The reviewer's probe completed a creation, changed one derived digest
    # and repeated the same request, and got a refusal.
    #
    # THE TWO FACTS ARE DIFFERENT AND NOW THEY ARE SEPARATE. What the caller
    # asked for is immutable: the template selection, the task, the two
    # scopes, the acceptance criteria and the overrides. What this deployment
    # derives is a fact about the pool at the moment of admission. A replay is
    # keyed on the first; the second is RECORDED as the created Job's
    # provenance and is never compared on replay.
    asked = _asked(request)
    operands = _identity_of(asked)

    # AND A REPLAY ANSWERS BEFORE THE DEPLOYMENT IS ASKED ANYTHING AT ALL.
    # The earlier claim's own case comment promised this and the code did not
    # deliver it; the derivation is now reached only past this point, so a
    # recorded creation costs the deployment nothing and cannot start refusing
    # later because the pool moved on -- `fresh_attempt.admit`'s rule, and the
    # same stale-check defect it removes.
    found, value = _recorded(store, operands, asked)
    if found:
        return value

    # Request identity is retained before admission preparation, on API calls
    # as well as on the installed command's serving-manager path.
    from . import creation_requests
    instance = ownership.instance()
    place = dict(instance=instance["root"], authority=instance["authority_store"],
                 route=asked["request"].get("work_route"))
    if project_admission is not None and "project_uuid" in asked["request"]:
        project_admission.validate(asked["request"]["project_uuid"])
        prior_acceptance = creation_requests.status(store, asked["job_id"])
        frozen_source = prior_acceptance.get("source") if prior_acceptance else None
        if frozen_source is None:
            snapshot_kind = START_SNAPSHOT if asked["request"].get("capture") else SOURCE_SNAPSHOT
            snapshot = store.operation_record(f"{snapshot_kind}:{asked['job_id']}")
            if snapshot is not None:
                frozen_source = json.loads(json.loads(snapshot["result"])["derived"]).get("project_source")
            elif asked["request"].get("capture"):
                frozen_source = project_admission.nomination_source(asked["request"].get("source_commit"))
            elif hasattr(binding, "source_binding"):
                frozen_source = binding.source_binding(asked["request"]["project_uuid"], project_admission.source)
        accepted = creation_requests.record(store, asked["request"], place, source=frozen_source)
    else:
        accepted = None

    with ownership.held() as owner, ownership.invocation(operands["job_id"]):
        found, value = _recorded(store, operands, asked)
        if found:
            return value
        # DERIVED AND RESOLVED EXACTLY ONCE, INSIDE THE GUARD. The derivation
        # reads this instance's own configuration, and the one writer that
        # could change it is a manager whose guard this now holds -- so there
        # is nothing composed outside the guard to go stale, and no comparison
        # between two readings for anybody to get wrong. The first cut read it
        # twice and compared them, which is how R2's replay came to depend on
        # a fact the caller never stated.
        if "project_uuid" not in asked["request"] or project_admission is None:
            _refuse("new ordinary Jobs require an explicit registered project UUID and host creation authority",
                    category="refused", code="precondition")
        nomination = asked["request"].get("capture")
        if nomination is not None:
            project_admission.validate_capture(nomination)
        snapshot_kind = START_SNAPSHOT if nomination is not None else SOURCE_SNAPSHOT
        snapshot = store.operation_record(f"{snapshot_kind}:{asked['job_id']}")
        if snapshot is not None:
            found, value = store.replay(f"{snapshot_kind}:{asked['job_id']}", job_signature(snapshot_kind, operands), kind=snapshot_kind)
            derived, resolution = json.loads(value["derived"]), templates.owned_resolution(json.loads(value["resolution"]))
        else:
            # Select the source before task/manifest derivation: their frozen
            # identity must describe the same base the line will materialize.
            # Replays above keep the original snapshot, including old tasks.
            if accepted is not None and accepted.get("source") is not None:
                project_source = accepted["source"]
            elif nomination is not None:
                project_source = project_admission.nomination_source(asked["request"].get("source_commit"))
            else:
                project_source = (binding.source_binding(asked["request"]["project_uuid"], project_admission.source)
                                  if hasattr(binding, "source_binding") else None)
            derived, resolution = _resolved(asked, derivation, project_source=project_source)
            if project_source is not None:
                derived["project_source"] = project_source
                derived["project_pool"] = "implementation_worker" not in asked["request"]
        if nomination is not None and resolution["task"]["work_id"] != nomination["work_id"]:
            _refuse("nomination derivation changed the captured Work")
        project_admission.validate(asked["request"]["project_uuid"])
        # BEFORE THE FIRST EFFECT: no reservation, no Work, no binding has
        # been made yet, and a Job the configured lanes cannot serve under the
        # selected result contract is refused right here (W385331 C1).
        _declared_contract(derived, resolution["template"]["version"])
        if nomination is not None:
            from .job_control import require_ordinary_profile
            require_ordinary_profile(resolution["submission"]["jobs"][0].get("control"))
        # W29401: THE LABELS TRAVEL WITH THE DERIVED MEMBERS and deliberately
        # NOT with the three in `operands` above: `_intent_of` is what the
        # replay signature is taken over, and the labels are already inside
        # `request_digest`. Adding a fourth member there would change the
        # signature of every creation, labelled or not, for a fact the digest
        # already carries.
        held = dict(operands,
                    display_name=asked["task"]["task_id"],
                    work_id=resolution["task"]["work_id"],
                    template_version=resolution["template"]["version"],
                    labels=asked["labels"],
                    resolution_digest=templates.resolution_digest(resolution))
        held["project_uuid"] = asked["request"]["project_uuid"]
        if "project_source" in derived:
            held["project_source"] = derived["project_source"]
            held["project_pool"] = derived.get("project_pool", False)
        if nomination is not None:
            held["capture"] = nomination
        if "implementation_worker" in asked["request"]:
            held["implementation_worker"] = asked["request"]["implementation_worker"]
        answer = _owned(store, resolution=resolution, operands=held,
                        derived=derived, authorization=authorization,
                        binding=binding, owner=owner, project_admission=project_admission)
        if accepted is not None:
            creation_requests.settle(store, accepted, "created", dict(job_id=asked["job_id"], operation_id=create_operation_id(asked["job_id"])))
        return answer


def _identity_of(asked):
    return {"job_id": asked["job_id"],
            "submission_id": asked["submission_id"],
            "request_digest": asked["request_digest"]}


def _replayed(store, operands):
    """The journal's `(found, answer)` for the creation these identity operands sign, or its collision."""
    return store.replay(create_operation_id(operands["job_id"]), job_signature(CREATE_KIND, operands), kind=CREATE_KIND)


def _recorded(store, operands, asked=None):
    """`(found, answer)` for a creation this store already completed."""
    try:
        found, value = _replayed(store, operands)
    except ContractRefusal as collision:
        if collision.code != "operation-collision":
            raise
        legacy = _legacy_replay(store, asked)
        if legacy is not None:
            return True, legacy
        # AN OPERATION COLLISION HERE IS A CHANGED CALLER INTENT, and the
        # generic sentence does not say so. The operation identity is the Job
        # and the signature carries the digest of the REQUEST, so a second
        # request under this identity whose statement, acceptance contract,
        # selected work scope, template selection or overrides differ
        # collides -- which is exactly the case W361910's acceptance review
        # says a submission signature could not have caught, because the
        # normalized submission is byte-identical for three of those five.
        raise _changed(store, operands) from collision
    return found, value


def _legacy_replay(store, asked):
    """J141: the receipt of a creation recorded BEFORE 07U that this request, naming its template, repeats; else None.

    07U (owner ruling 2026-12-19) made an operator's creation name its template, so a creation recorded before it --
    no template in its request, which resolved the configured default -- is repeated today with `--template`. Its
    identity stays exactly as recorded (the digest of the request without the template); the repeat replays it only
    when the recorded Job resolved that very template from the configured default. Any other difference is the
    changed intent `_changed` refuses."""
    if asked is None or "template" not in asked["request"]:
        return None
    request = {name: value for name, value in asked["request"].items() if name != "template"}
    operands = dict(_identity_of(asked), request_digest=digest(request))
    try:
        found, value = _replayed(store, operands)
    except ContractRefusal as collision:
        if collision.code != "operation-collision":
            raise
        return None
    selected = (value or {}).get("template") or {}
    if found and selected.get("origin") == "configured-default" and selected.get("version") == asked["request"]["template"]:
        return value
    return None


def intent_of(request):
    """W386365: the identity of one request, and the owned request itself.

    What a caller that is NOT performing the creation may know about it: the
    Job identity it resolves to, its submission identity and the digest of
    the intent. `creation_requests` records these beside the request so the
    serving manager can perform exactly what was asked.
    """
    asked = _asked(request)
    return dict(_identity_of(asked), request=asked["request"])


def recorded_creation(store, request):
    """W386365: `(found, answer)` for this exact request, asking no owner.

    The replay `create_template_job` begins with, alone. A different request
    under the same Job identity is refused as the changed intent it is.
    """
    asked = _asked(request)
    return _recorded(store, _identity_of(asked), asked)


def generated_work_id(authority_uuid, job_id):
    """W386365: the one Work an ordinary Job is created under.

    Every ordinary Job has its own Work, so two independent Jobs never share
    a claim. Derived from the Authority and the Job identity alone, so a
    repeated or resumed creation names the same Work.
    """
    check_authority(authority_uuid, what="a created Job's Authority")
    # ANY JOB NAME THE CREATION ACCEPTS: the name is digested, never spelled
    # into the Work identity, so its length and grammar do not matter here.
    boundaries.text(job_id, "a Job id")
    namespace = digest(["template-job.work", authority_uuid, job_id])
    return f"{authority_uuid[:8]}-W{1 + int(namespace[7:39], 16)}"


def _changed(store, operands):
    """The refusal a second, different creation under one identity gets."""
    held = created_job_of(store, operands["job_id"])
    recorded = held["request_digest"] if held is not None else None
    return ContractRefusal(
        "refused", "precondition",
        f"Job {name_value(operands['job_id'])} is already the creation of a "
        f"DIFFERENT request: this store records the request "
        f"{name_value(recorded)} and this one is "
        f"{name_value(operands['request_digest'])}. A caller's intent is the "
        f"task statement, the acceptance criteria, the two scopes, the "
        f"template selection and the overrides -- and the normalized "
        f"submission carries none of the first three, so two requests that "
        f"would submit byte-identical documents are still two creations. "
        f"Create the changed intent under another Job identity; the recorded "
        f"one is untouched", durable=True)


def _owned(store, *, resolution, operands, derived, authorization,
           binding, owner, project_admission):
    """Everything that happens while this process owns the instance."""
    job_id = operands["job_id"]
    document = resolution["submission"]
    _task_agrees(resolution, derived)
    # A LABELLED CREATION AGAINST WORK IT DID NOT MAKE REFUSES BEFORE THE
    # RESERVATION (W385292 review): the identity is not spent on a request
    # that can never succeed, and the refusal's own guidance -- add the
    # labels as their own act, then submit without --label under a new
    # acceptance identity. An identity ALREADY reserved is left to the
    # reservation and to `_authorized`, which report the reservation that
    # exists rather than denying it.
    if "capture" not in operands:
        _relabel_refused(store, authorization, operands)

    # -- CUT A: the reservation, before any other owner is mutated.
    _reserved(store, operands, resolution, document, derived)

    # -- AND EXACTLY ONE RUNNER OWNS THIS IDENTITY'S EFFECTS. The reservation
    #    says the identity is spoken for and says nothing about who may act on
    #    it; this compare-and-swap is what a second concurrent caller loses.
    _acquired(store, operands, owner=owner)

    # -- CUT B: the Work authorization, then the binding. Both idempotent, and
    #    the binding is inert until the Job exists.
    project_binding = project_admission.bind(operands)
    _record_project_binding(store, operands, project_binding)
    if "project_source" in operands and any(operands["project_source"][key] != project_binding[key] for key in ("project_uuid", "source")):
        _refuse("retained project source differs from Authority binding")
    if "capture" in operands:
        operands = dict(operands, work_selection=project_binding)
        authorized = {"state": "nominated", "work_id": operands["work_id"]}
    else:
        authorized = _authorized(authorization, operands)
        authorized["state"] = "created"
    bound = _bound(binding, operands, resolution=resolution)

    # -- THE SELECTOR DECIDES SERVABILITY, not this module and not the
    #    derivation port. Asked AFTER the binding is published, because
    #    `servable_workers` compares against the binding -- and asked for
    #    EVERY resolved stage, because a review worker on another Work is the
    #    exact case `_job_workers` was corrected for.
    servable = _servable(binding, resolution, reserved=job_id,
                         task=derived.get("task_document"),
                         cap=_manifest_cap(derived.get("input_manifest"), resolution["template"]["version"]))

    # -- THE ACCEPTED CONSUMPTION CONTRACT, inside the operation. W361910's
    #    review: "W361912 owns those existing acceptance obligations and must
    #    preserve the generation agreement through its operation rather than
    #    treating a precheck as authority." So the document this submits is
    #    the one that verb answers, and a resolution this build would no
    #    longer produce refuses here with the binding already published and
    #    nothing recorded.
    try:
        taken = templates.submission_for_admission(
            resolution, generation=execution_limits.CURRENT_GENERATION)
    except ContractRefusal as refusal:
        raise _incomplete(f"the resolution this creation composed is no "
                          f"longer consumable: {refusal.message}",
                          reserved=job_id) from refusal

    if "capture" in operands:
        activated = project_admission.activate(project_binding)
        store.transact(f"{ACTIVATE_KIND}:{job_id}", ACTIVATE_KIND,
                       job_signature(ACTIVATE_KIND, project_binding), lambda connection: activated)

    # -- CUT C: the submission, and the completion that closes the intent.
    try:
        recorded = submission.submit(store, taken)
    except ContractRefusal as refusal:
        if refusal.code == "operation-collision":
            raise ContractRefusal(
                "refused", "precondition",
                f"the submission for this creation collided with an "
                f"operation this store had already settled: "
                f"{refusal.message}. The identity {name_value(job_id)} is "
                f"RESERVED and its binding may already be published; "
                f"repeating this request cannot change an immutable outcome, "
                f"so create the Job under another submission identity") \
                from refusal
        raise _incomplete(f"the submission for this creation was refused: "
                          f"{refusal.message}", reserved=job_id) from refusal
    # THE DERIVATION IN THE ANSWER IS THE ONE THIS CREATION USED, not a third
    # reading of the port. Asking again would record facts the Job was not
    # composed from if anything had moved -- which is the whole class of
    # defect the re-read inside the guard exists to catch.
    return _completed(store, operands, resolution=resolution,
                      derivation=derived, work=authorized,
                      bound=bound, servable=servable, recorded=recorded,
                      project_binding=project_binding)


def _incomplete(why, *, reserved):
    """A refusal PAST the reservation, reported as the incomplete act it is.

    `fresh_attempt._incomplete`'s rule: the reservation and whatever the Work
    authorization and the binding already published REMAIN. The creation is
    incomplete rather than undone, and the one way forward is to fix what is
    named and run the same request again.
    """
    return ContractRefusal(
        "refused", "precondition",
        f"{why}. The Job identity {name_value(reserved)} is RESERVED and its "
        f"Work authorization and deployment binding may already be "
        f"published: this creation is INCOMPLETE rather than undone, no "
        f"submission was recorded, and running the same request again "
        f"finishes it once what is named above is repaired")


# -- the request, and what the deployment answers ----------------------------

def _asked(request):
    """The caller's request, owned by the resolver's own contract.

    NOT A SECOND SCHEMA. `templates.resolve` already owns a
    `baton.v12.job-template-request/1` member by member, including the two
    scopes, the acceptance list and the permitted overrides -- so this takes
    exactly that document and adds the one thing a creation needs and a pure
    resolution does not: a client-retained UUID and required display name.

    WHAT IS OMITTED HERE AND SUPPLIED LATER. `work_id` is the DEPLOYMENT's --
    the configured workers hold a Work in their own input manifests and
    `_disagreements` compares against it, so a caller naming one would be
    choosing which installed workers can serve the Job it is creating. The
    `job_id` is the client-retained UUIDv4. Everything else is the caller's
    and travels verbatim into the resolution.
    """
    taken = boundaries.document(
        request, "an ordinary Job creation request",
        required=("schema", "task", "source_selection", "scope",
                  "acceptance"),
        optional=("template", "overrides", "control", "verification",
                  "labels", "implementation_worker", "work_route", "project_uuid", "capture", "source_commit", "eligible_profiles", "provider_diversity", "verification_profile"))
    from . import verification_profiles
    versions = {verification_profiles.REQUEST_SCHEMA: templates.REQUEST_SCHEMA,
                'baton.v12.project-job-request/2': PROJECT_REQUEST_SCHEMA,
                'baton.v12.start-work-request/2': START_REQUEST_SCHEMA}
    original_schema = taken['schema']
    if original_schema in versions:
        if 'verification_profile' in taken:
            verification_profiles.selection(taken['verification_profile'])
        taken['schema'] = versions[original_schema]
    elif 'verification_profile' in taken:
        _refuse('verification_profile requires a profile-aware creation version')
    if taken["schema"] not in (templates.REQUEST_SCHEMA, PROJECT_REQUEST_SCHEMA, START_REQUEST_SCHEMA):
        _refuse(f"an ordinary Job creation request is "
                f"{name_value(templates.REQUEST_SCHEMA)}, the resolver's own "
                f"request contract; this is "
                f"{name_value(taken['schema'])}")
    if taken["schema"] in (PROJECT_REQUEST_SCHEMA, START_REQUEST_SCHEMA):
        if "project_uuid" not in taken:
            _refuse("a project creation requires an explicit project UUID")
        ordinary_uuid(taken["project_uuid"], what="explicit project UUID")
    elif "project_uuid" in taken:
        _refuse("project selection requires the versioned project creation request")
    if taken["schema"] == START_REQUEST_SCHEMA:
        from ..authority.identity import check_work_id
        capture = taken.get("capture")
        if (type(capture) is not dict or capture.get("schema") != "baton.v12.work-capture/1"
                or capture.get("project_uuid") != taken["project_uuid"] or type(capture.get("objective_revision")) is not int or capture["objective_revision"] < 1):
            # Job 015: nomination binds the CURRENT revision; the Authority
            # rechecks it is current inside the reservation transaction.
            _refuse("start-work requires its project-bound capture at its current objective revision")
        check_work_id(capture.get("work_id"))
        check_authority(capture.get("authority_uuid"), what="captured Authority")
        if "labels" in taken or type(taken["task"]) is not dict or taken["task"].get("statement") != capture.get("objective"):
            _refuse("start-work preserves captured objective and labels")
    elif "capture" in taken:
        _refuse("capture requires start-work request version")
    if "source_commit" in taken:
        if taken["schema"] != START_REQUEST_SCHEMA:
            _refuse("source_commit requires start-work")
        boundaries.text(taken["source_commit"], "exact nomination Git commit")
    task = boundaries.document(taken["task"], "a creation request's task",
                               required=("task_id", "statement", "job_id"),
                               optional=("submission_id",))
    boundaries.text(task["task_id"], "a Job display name")
    if not task["task_id"].strip():
        _refuse("a Job display name must be nonblank")
    templates.check_statement(boundaries.text(task["statement"], "a task statement"))
    # THE SOURCE SELECTION IS A CHOICE, NOT A DIGEST. A creation names WHICH
    # of this deployment's installed sources it runs against; the digests that
    # selection resolves to are the deployment's to state. An enum of one is
    # how this build says the decision was made rather than skipped --
    # `documents.TERMINAL_POLICIES` is the same shape for the same reason.
    if taken["source_selection"] != INSTALLED_SOURCE:
        _refuse(f"a creation's source selection is one of "
                f"{name_value(INSTALLED_SOURCE)}; this is "
                f"{name_value(taken['source_selection'])}. The input and "
                f"policy digests a Job carries are facts about the workers "
                f"this deployment installed, and a request that could state "
                f"them would be configuring the pool from a Job")
    # THE TWO SHAPES THIS OPERATION NEEDS BEFORE IT CAN COMPOSE A TASK.
    #
    # W363066: a creation composes this Job's own task document from the
    # acceptance criteria and the two scopes, and it has to do that BEFORE
    # `templates.resolve` runs -- the task decides the Job's input identity
    # and the input identity is an operand of the resolution. So this owns
    # their SHAPES here, and reaching into them unvalidated is the R4 defect
    # one Work over: `acceptance: null` left a TypeError and a `scope` missing
    # a member left a KeyError at a surface whose whole job is to refuse.
    #
    # THE RESOLVER STILL OWNS THE SEMANTICS. The path rule, the duplicate
    # refusal, the bounds and the non-empty work scope are
    # `templates._scope` and `templates._acceptance`, reached a few lines
    # later and not restated here. What this owns is only enough to compose.
    acceptance = taken["acceptance"]
    if type(acceptance) is not list or not acceptance \
            or not all(type(one) is str and one for one in acceptance):
        _refuse(f"a creation request's acceptance is a non-empty list of "
                f"criteria; this is {name_value(acceptance)}")
    scope = boundaries.document(taken["scope"],
                                "a creation request's scope",
                                required=("work", "tests"))
    for member in ("work", "tests"):
        if type(scope[member]) is not list \
                or not all(type(one) is str and one for one in scope[member]):
            _refuse(f"a creation request's {member} scope is a list of "
                    f"repository-relative paths; this is "
                    f"{name_value(scope[member])}")
    # THE IDENTITIES ARE DERIVED FROM THE REQUEST ALONE, here, before any
    # owner is asked anything -- which is what lets the replay above be keyed
    # on the caller's intent. `work_id` is NOT among them: it is the
    # deployment's, and a creation that needed it to find its own journal
    # entry would be R2 again.
    job_id = ordinary_uuid(task["job_id"])
    submission_id = boundaries.identity(
        task["submission_id"] if "submission_id" in task
        else submission_id_for(job_id), "a submission id")
    # W321608 (reusable kickoff): THE VERIFICATION A DEFINED JOB RUNS IS THE
    # REQUEST'S WHEN IT STATES ONE. OBS-0 makes ordinary kickoff input-only;
    # a coding Job whose focused tests could only be named by re-installing
    # the deployment's task document would need an installation per Job.
    # Absent, the deployment's installed argv travels exactly as before.
    verification = (_verification(taken["verification"])
                    if "verification" in taken else None)
    # W29401: THE WORK LABELS THIS CREATION STATES, NORMALIZED INTO THE
    # REQUEST BEFORE IT IS DIGESTED.
    #
    # Normalized here rather than at the Authority alone, for the reason this
    # digest is taken over the OWNED request at all: `--label Release-Foo` and
    # `--label release-foo` are one key and therefore one caller intent, and a
    # digest over the as-given spellings would make them two creations under
    # one Job identity -- a collision about nothing. The authority's own
    # helper decides it, so there is no second grammar here: it lowers,
    # validates the opaque-key alphabet, refuses two operands that are one key
    # after normalization, and sorts.
    #
    # ABSENT IS NOT THE SAME AS EMPTY. A request without the member says
    # nothing about labels, which is what every creation before this option
    # meant; the member is rewritten only when it is there.
    if "work_route" in taken:
        boundaries.text(taken["work_route"], "the requested Work route")
    if "implementation_worker" in taken:
        boundaries.identity(taken["implementation_worker"], "the selected implementation worker")
    labels = None
    if "labels" in taken:
        labels = _labels(taken["labels"])
        taken["labels"] = list(labels)
    taken["schema"] = original_schema
    return {"request": taken, "task": task, "job_id": job_id,
            "submission_id": submission_id, "acceptance": acceptance,
            "scope": scope, "verification": verification, "labels": labels,
            # THE IMMUTABLE CALLER INTENT, as one digest over the OWNED
            # request. Owned rather than as-given, so two spellings of one
            # intent -- a different member order, a pretty-printed document --
            # are one creation, which is `documents.owned_submission`'s own
            # reason for returning a normalized document.
            "request_digest": digest(taken)}


# A verification argv a request may carry: one command, as the worker runs
# it -- an argument vector, never a shell line. Bounded where it is accepted,
# like the statement and the criteria.
MAX_VERIFICATION_WORDS = 64
MAX_VERIFICATION_WORD = 16384


def _verification(value):
    if type(value) is not list or not value \
            or not all(type(one) is str and one for one in value):
        _refuse(f"a creation request's verification is a non-empty list of "
                f"argument words, the command the worker runs over the "
                f"candidate; this is {name_value(value)}")
    if len(value) > MAX_VERIFICATION_WORDS:
        _refuse(f"a creation request's verification names at most "
                f"{MAX_VERIFICATION_WORDS} argument words; this one names "
                f"{len(value)}", category="integrity", code="limit")
    for one in value:
        if len(one) > MAX_VERIFICATION_WORD:
            _refuse(f"a verification argument word is at most "
                    f"{MAX_VERIFICATION_WORD} characters; one here is "
                    f"{len(one)}", category="integrity", code="limit")
    return list(value)


def _labels(value):
    """A creation request's Work labels, as the AUTHORITY's canonical set.

    W29401. THE GRAMMAR, THE NORMALIZATION AND THE DUPLICATE REFUSAL ARE
    W29400's AND ARE NOT RESTATED HERE. `canonical_label_set` is the accepted
    helper every other door to a Work label goes through, including
    `Authority.create_work` a few cuts downstream -- so a request validated
    here and a Work created from it cannot come to two different conclusions
    about the same operands. It lowers, validates the opaque-key alphabet,
    refuses two operands that are one key after normalization, sorts, and
    refuses a member that is not text at all.

    AND ITS SENTENCE IS CARRIED, not paraphrased. That helper refuses with
    the authority's own `Refusal`, which is another owner's typed refusal
    about an operand THIS caller wrote -- so the sentence travels verbatim
    into this operation's own refusal vocabulary. One boundary, one refusal
    type: every other member of a creation request refuses as a
    `ContractRefusal`, and a caller catching one kind for the acceptance list
    and another for the labels would be two boundaries for one request.

    THE ONE THING THIS OWNS is the count, and it owns it HERE rather than
    leaving it to the write transaction. `canonical_label_set` deliberately
    does not bound the cardinality, because how many labels a Work would then
    hold is a fact about the Work; `Authority.create_work` does bound it --
    but it is reached in cut B, with the Job identity already reserved. A
    request naming more labels than any Work can hold is a correctable
    mistake about the REQUEST, so it refuses before any effect, which is this
    operation's own ordering discipline.

    IMPORTED LOCALLY. This module is the Job manager's and the authority is a
    separate owner; `templates`, `documents` and `submission` all stay free of
    it, and the one thing crossing the boundary is a validator, by call.
    """
    from ..authority.errors import Refusal
    from ..authority.labels import MAX_LABELS, canonical_label_set

    try:
        wanted = canonical_label_set(value,
                                     what="a creation request's labels")
    except Refusal as refusal:
        _refuse(str(refusal))
    if len(wanted) > MAX_LABELS:
        _refuse(f"a Work holds at most {MAX_LABELS} labels and this creation "
                f"names {len(wanted)}", category="integrity", code="limit")
    return wanted


def _resolved(asked, derivation, held=None, *, project_source=None):
    """The resolution, from the caller's request and the deployment's facts.

    THE DERIVATION IS HELD TO A CLOSED SHAPE before it is believed. It is a
    port over another owner's documents, and a port that answered a missing
    profile as `None` would resolve a Job whose stage requests a profile named
    `null` -- which `documents` admits as text and the selector can never
    match.
    """
    task = asked["task"]
    job_id = asked["job_id"]
    # THE SELECTION THE DEPLOYMENT NEEDS BEFORE IT CAN COMPOSE THIS JOB'S OWN
    # TASK. W363066: the task bytes decide the Job's input identity and the
    # input identity is an operand of `templates.resolve`, so a selection that
    # waited for a resolution could never be made. Every member of it is one
    # the request already owns, except the Work -- which is the deployment's
    # own answer, taken from a first derivation that composes no task.
    #
    # THE TEMPLATE VERSION IS RESOLVED THE SAME WAY `templates.resolve`
    # RESOLVES IT -- the request's selection or this build's default -- rather
    # than guessed. `_configuration_for` names no `default_template`, so the
    # resolver reads `templates.DEFAULT_TEMPLATE`, and `template_of` proves
    # the version here so an unknown one refuses before a task is composed.
    version = (asked["request"]["template"]
               if "template" in asked["request"]
               else templates.DEFAULT_TEMPLATE)
    templates.template_of(version)
    # THE WORK IS NOT IN THE SELECTION. It is the deployment's own answer, so
    # the port adds it -- which is what keeps this ONE reading of the
    # configuration rather than two.
    selection = {
        "job_id": job_id, "statement": task["statement"],
        "acceptance": list(asked["acceptance"]),
        "scope": {"work": list(asked["scope"]["work"]),
                  "tests": list(asked["scope"]["tests"])},
        "template_version": version}
    if asked["request"]["schema"] in ("baton.v12.job-template-request/2", "baton.v12.project-job-request/2", "baton.v12.start-work-request/2") and "project_uuid" in asked["request"]:
        selection["verification_project"] = asked["request"]["project_uuid"]
    if "capture" in asked["request"]:
        selection["nominated_work"] = asked["request"]["capture"]["work_id"]
        selection["project_uuid"] = asked["request"]["capture"]["project_uuid"]
        selection["team_uuid"] = asked["request"]["capture"]["team_uuid"]
    if "implementation_worker" in asked["request"]:
        selection["implementation_worker"] = asked["request"]["implementation_worker"]
    for key in ("eligible_profiles", "provider_diversity"):
        if key in asked["request"]:
            selection[key] = asked["request"][key]
    if asked.get("verification") is not None:
        selection["verification"] = list(asked["verification"])
    if project_source is not None:
        selection["source_revision"] = project_source["revision"]
    derived = (_derived(derivation, selection=selection) if held is None
               else held)
    request = dict(asked["request"])
    from . import verification_profiles
    modern = asked["request"]["schema"] in (verification_profiles.REQUEST_SCHEMA, "baton.v12.project-job-request/2", "baton.v12.start-work-request/2")
    request["schema"] = verification_profiles.REQUEST_SCHEMA if modern else templates.REQUEST_SCHEMA
    request.pop("project_uuid", None)
    request.pop("capture", None)
    request.pop("source_commit", None)
    del request["source_selection"]
    request.pop("implementation_worker", None)
    request.pop("eligible_profiles", None)
    request.pop("provider_diversity", None)
    request.pop("work_route", None)
    # THE VERIFICATION IS THE TASK'S, NOT THE RESOLUTION'S: it reached the
    # worker through the composed task bytes above and is inside the Job's
    # input identity; the resolver's request contract does not carry it.
    request.pop("verification", None)
    # AND THE LABELS ARE THE WORK'S, NOT THE RESOLUTION'S. W29401: a Work
    # label is cross-cutting metadata on the Work this Job runs under, and
    # nothing in a submission, a stage, a profile or a selector reads one.
    # Leaving it in would hand the resolver a member its own request contract
    # does not have -- and the contract is closed, so it would refuse.
    request.pop("labels", None)
    request["task"] = {"job_id": boundaries.identity(job_id, "a Job id"),
                       "work_id": derived["work_id"],
                       "statement": task["statement"]}
    # ALWAYS STATED, because the identity was already derived from the request
    # and the resolver must not re-derive a second one.
    request["task"]["submission_id"] = asked["submission_id"]
    request["source"] = {"input_digest": derived["input_digest"],
                         "policy_digest": derived["policy_digest"]}
    configuration = {'schema': templates.CONFIGURATION_SCHEMA, 'profiles': derived['profiles']}
    if modern:
        if 'verification_profiles' not in derived:
            _refuse('Verifier setup error: profile-unavailable; install the deployment verifier registry')
        configuration['verification_profiles'] = derived['verification_profiles']
        if 'project_uuid' in asked['request'] and configuration['verification_profiles']['project'] != asked['request']['project_uuid']:
            _refuse('Verifier setup error: profile-unavailable; configure the selected project verifier registry')
    resolution = templates.resolve(request, configuration=configuration)
    _fits_one_worker(derived, resolution)
    return derived, resolution


def _fits_one_worker(derived, resolution):
    """02O: refuse, before any effect, a per-phase resource request that no
    single eligible worker's OWN bounds hold (a split maximum such as
    {cpu of A, memory of B} passes the lane ceiling and fits nobody)."""
    lanes = derived.get(WORKER_BOUNDS_MEMBER)
    if lanes is None:
        return
    from . import worker_resources
    requested = ((resolution["submission"]["jobs"][0].get(documents.JOB_LIMIT_MEMBER) or {})
                 .get("worker_resources") or {})
    for kind, request in requested.items():
        lane = lanes.get("review" if kind == "design-review" else kind)
        if lane is None:
            continue
        fitting = []
        for bound in lane:
            try:
                worker_resources.resolve(request, worker_resources.caps(bound))
                fitting.append(bound)
            except ContractRefusal:
                continue
        if not fitting:
            _refuse(f"no configured {kind} worker's own resource bounds hold "
                    f"this Job's request {name_value(request)}; a Job is "
                    f"created only when one worker can run each phase",
                    category="refused", code="precondition")


def _derived(derivation, selection=None):
    answered = (derivation.derived() if selection is None
                else derivation.derived(selection=selection))
    # THE TASK MEMBERS ARE OPTIONAL AND ARE OWNED WHEN PRESENT. A deployment
    # whose derivation does not compose a per-Job task answers four members
    # and its Jobs run the installed task exactly as they did before this
    # Work; one that does answers six, and then the task bytes and the
    # manifest that names them travel together or neither travels.
    taken = boundaries.document(answered,
                                "this deployment's derived Job facts",
                                required=DERIVATION_MEMBERS,
                                optional=TASK_MEMBERS + DECLARATION_MEMBERS
                                + (WORKER_BOUNDS_MEMBER,))
    if "verification_profiles" in taken:
        from . import verification_profiles
        verification_profiles.registry(taken["verification_profiles"])
    present = [one for one in TASK_MEMBERS if one in taken]
    if present and len(present) != len(TASK_MEMBERS):
        _refuse(f"this deployment derived {', '.join(present)} without "
                f"{', '.join(one for one in TASK_MEMBERS if one not in taken)}"
                f"; a Job's task bytes and the manifest that names them are "
                f"one fact and half of it is a delivery no validator would "
                f"accept",
                category="refused", code="precondition")
    for member in ("work_id", "input_digest", "policy_digest"):
        boundaries.text(taken[member], f"this deployment's derived {member}")
    profiles = boundaries.document(
        taken["profiles"], "this deployment's derived runtime profiles",
        optional=documents.STAGE_KINDS)
    if not profiles:
        _refuse(f"this deployment derived no runtime profile for any stage "
                f"kind; a creation requests the profile its installed "
                f"workers carry, and there is nothing here to request",
                category="refused", code="precondition")
    for kind in profiles:
        one = boundaries.document(profiles[kind],
                                  f"the derived {kind} runtime profile",
                                  required=PROFILE_MEMBERS, optional=("eligible_profiles", "provider_diversity", "resource_bounds"))
        for member in PROFILE_MEMBERS:
            boundaries.text(one[member], f"a derived {member}")
    if present:
        boundaries.text(taken["task_document"], "a derived task document")
        boundaries.document(taken["input_manifest"],
                            "a derived per-Job input manifest")
    return taken


def _declared_contract(derived, version):
    """DESIGN, development role-contract admission (owner 2026-10-28):
    "Before fresh creation effects, the Job manager MUST validate that
    contract against ... the actual composed inputs."

    W385331, review 2026-11-20T23-15-20Z C1. The first composer cut let an
    ordinary `/3` creation succeed against workers that declared the legacy
    single output; the adapter then refused at the first turn, after the
    reservation, the Work and the binding were durable. The actual composed
    inputs are the deployment's own declarations (`derived["declarations"]`,
    `{role: {worker_id: outputs}}`), and the rule they are held to is
    `role_capability.declared_result_contract`, the one owned exactness --
    never a comparison written here.

    THE BASELINE WORKFLOW IS UNCHANGED. A template bound to no descriptor, or
    to the baseline one (`/1`, `/2`), asks nothing: every installed instance
    declares the proven legacy shape for it, and `_servable` still asks the
    selector the question it always asked. A handoff-capable template REQUIRES
    the declarations and refuses, naming the lane, when a deployment states
    none or states different ones.
    """
    contract = role_contract.contract_for(version)
    if contract is None or not role_contract.is_handoff_capable(version):
        return None
    declarations = derived.get("declarations")
    if type(declarations) is not dict:
        _refuse(f"template {name_value(version)} binds the result contract "
                f"{name_value(contract['schema'])} and this deployment states "
                f"no worker declarations to hold to it; a Job is admitted "
                f"against the actual composed inputs or not at all",
                category="refused", code="precondition")
    kinds = {one["role"]: one["kind"] for one in templates.template_of(version)["roles"]}
    # 07R (P6): EVERY configured worker of EVERY role is held to it (any of them may be handed the Run), and the
    # refusal names every one that disagrees, in every role -- not the first by id or role -- with the templates
    # they all fit and a retry the request file accepts.
    refused = {}
    for declared in contract["roles"]:
        role = declared["role"]
        from .stage_roles import assignment_role
        lanes = declarations.get(assignment_role(kinds[role]))
        if type(lanes) is not dict or not lanes:
            _refuse(f"template {name_value(version)} declares the {role} "
                    f"role and this deployment states no {role} worker "
                    f"declarations; a required role with no lane cannot be "
                    f"served", category="refused", code="precondition")
        for worker_id in sorted(lanes):
            try:
                role_capability.declared_result_contract(
                    contract, lanes[worker_id],
                    what=f"the configured {role} worker {name_value(worker_id)}")
            except ContractRefusal as refusal:
                refused[(role, worker_id)] = (refusal, lanes[worker_id])
    if refused:
        first = next(iter(refused.values()))[0]
        raise ContractRefusal(first.category, first.code, str(first) + _fitting_templates(version, refused))
    return contract


def _fitting_templates(version, refused):
    """07R (P6): the refusal's fix. `refused` maps (role, worker id) to (refusal, declared outputs). Names every
    refused worker by role, the installed templates of `version`'s shape whose result contract all of them fit, and
    the retry: a changed template under the retained request file is refused as changed operands
    (`creation_ports.retain_request`), so the retry names a new request file.

    07U (owner ruling 2026-12-19, the template is required): only a template whose result contract the workers'
    declarations pass is named -- a legacy single-output worker serves no review turn of `/1` or `/2` either (the
    adapter refuses it) -- the requested template's own family first; and always the rebuild that makes the
    requested one served: `pool add-worker W --template T` recomposes a configured worker in place for T."""
    shape = [one["kind"] for one in templates.template_of(version)["roles"]]
    fitting = []
    for other in sorted(templates.TEMPLATES):
        if (other == version or not role_contract.is_handoff_capable(other)
                or [one["kind"] for one in templates.template_of(other)["roles"]] != shape):
            continue
        try:
            for _, outputs in refused.values():
                role_capability.declared_result_contract(role_contract.contract_for(other), outputs)
        except ContractRefusal:
            continue
        fitting.append(other)
    fitting.sort(key=lambda other: (other.split("/")[0] != version.split("/")[0], other))
    roles = {}
    for role, worker_id in refused:
        roles.setdefault(role, []).append(worker_id)
    # The fix comes before the list and the list is capped, so the installed CLI's bounded diagnostic
    # (command_errors.MAX_DIAGNOSTIC) never cuts the retry off.
    named = named_workers(roles)
    rebuild = (f"rebuild each in place for {templates.short_name(version)} (INSTALL.md, \"Rebuild workers for a "
               f"template\"), then run the same `job create` again")
    if not fitting:
        return f". No other installed template of this shape fits every configured worker that disagrees; {rebuild}. They are: {named}"
    return (f". Run `job create` again with --template {templates.short_name(fitting[0])}, with a NEW --request-file "
            f"(the retained one holds this template, and changed operands under it are refused) and without the "
            f"original --run-id (leave it out and one is generated, or pass a new \"$(uuidgen)\"); or {rebuild}. "
            f"Every configured worker that disagrees fits {', '.join(fitting)}: {named}")


_NAMED_WORKERS = 8


def named_workers(roles):
    """`role: 'a', 'b' and N more; role: ...` for {role: [worker id]}, capped per role so a bounded diagnostic always
    has room for what follows (07R P6; 07U shares it with the scheduling fit refusal)."""
    return "; ".join(f"{role}: {', '.join(name_value(one) for one in workers[:_NAMED_WORKERS])}"
                     + (f" and {len(workers) - _NAMED_WORKERS} more" if len(workers) > _NAMED_WORKERS else "")
                     for role, workers in roles.items())


def _servable(binding, resolution, *, reserved, task=None, cap=None):
    """Every resolved stage can be served by a worker this deployment holds.

    THE TASK THIS JOB WILL BE DELIVERED IS AN OPERAND, and it has to be.

    W361912, found by driving the real `create` command against a real
    install. A Job created against a deployment that composes a per-Job task
    submits THAT task's Job-scoped input identity -- `_task_agrees` refuses
    the creation if it does not -- and the selector derives a worker's
    compatibility from the document the worker would serve the Job under.
    That document is composed from the Job's task, which the selector reads
    through `job_task_reader` from the `template_jobs` row... which THIS
    operation has not written yet, because the servability question is asked
    before anything is submitted. So every configured worker was judged
    against the INSTALLED identity, disagreed with the submitted one, and the
    creation refused with "this deployment configures no worker that can
    serve the 'implementation', 'review' stage of the Job this request
    creates" -- for a pool that could serve it perfectly well once the row
    existed.

    THE DERIVATION ALREADY HAS THE DOCUMENT, so it is passed rather than
    re-read: the same bytes `_task_agrees` holds the submitted identity to,
    and the same bytes the row will carry. A deployment that composes no
    per-Job task passes `None` and the selector compares the installed
    document exactly as it did before.

    ASKED OF THE SELECTOR, which is `stage_execution.servable_workers` behind
    the port -- not re-derived here. A comparison written in this module would
    be a copy of the scheduler's rule, and the pilot measured what that copy
    costs: a configuration that validated cleanly and whose stages no worker
    could ever be selected for.

    AND ASKED FOR EVERY STAGE. `_job_workers` was corrected for exactly the
    narrower version of this: compatibility derived for the implementation
    kind alone reserved a review worker on another Work, leaving capacity held
    for a stage that could never be served.
    """
    entry = resolution["submission"]["jobs"][0]
    answered = {}
    empty = []
    version = resolution["template"]["version"]
    for stage in entry["stages"]:
        # THE SELECTED TEMPLATE TRAVELS WITH THE QUESTION for a handoff-capable
        # workflow, so the selector holds each lane's declarations to the
        # contract (W385331 C1); a baseline template asks exactly what it
        # always asked.
        selection = ({"template": version}
                     if role_contract.is_handoff_capable(version) else {})
        # 07V: and the candidate cap the Job is created with, beside its task.
        if cap is not None:
            selection["cap"] = cap
        held = binding.serving(entry["job_id"], stage=stage, job=entry,
                               task=task, **selection)
        answered[stage["kind"]] = sorted(held or ())
        if not held:
            empty.append(stage["kind"])
    if empty:
        raise _incomplete(
            f"this deployment configures no worker that can serve the "
            f"{sample_of(sorted(empty))} stage of the Job this request "
            f"creates, so nothing would ever run it", reserved=reserved)
    return answered


# -- the other owners --------------------------------------------------------

def _one_instance(store, ports):
    """Every owner answers for the SAME instance, or nothing is attempted.

    `fresh_attempt._one_instance`'s rule and its reason: a caller composed
    the real ports over an unrelated EMPTY control store and the admission
    read its absences as this instance's own history. A port that declares no
    instance is UNBOUND and accepted, which is what lets a unit case compose
    stand-ins that answer for no deployment.
    """
    declared = {}
    for what, port in ports.items():
        named = port.instance() if hasattr(port, "instance") else None
        if named is not None:
            declared[what] = named
    roots = {what: one.get("root") for what, one in declared.items()}
    distinct = sorted({one for one in roots.values() if one is not None})
    if len(distinct) > 1:
        _refuse(f"these owners answer for {len(distinct)} different "
                f"deployments -- {sample_of(distinct)} -- and an ordinary "
                f"creation is composed against one instance: "
                f"{json.dumps(roots, sort_keys=True)}",
                category="refused", code="precondition")
    for what, one in declared.items():
        named = one.get("authority_uuid")
        if named is not None and named != store.authority_uuid:
            _refuse(f"{what} answers for Authority {name_value(named)} and "
                    f"this Job store is bound to "
                    f"{name_value(store.authority_uuid)}; a Job created here "
                    f"derives its episode identities in this store's "
                    f"namespace and nobody else's",
                    category="refused", code="precondition")
    return declared


def _authorized(authorization, operands):
    """The Work this Job runs under, reused when it is open or created once.

    THE WORK IS THE DEPLOYMENT'S DERIVATION and this port's to confirm. The
    configured workers hold a Work in their own input manifests, so a created
    Job runs under that Work or no installed worker can serve it -- which the
    selector is asked about a few lines later. What this does is prove the
    Authority really holds it, through the Authority's own API.

    W29401: AND ITS CREATE-TIME LABELS, WHEN THIS CREATION MAKES IT.

    A request's labels are applied by the one act that creates the Work, in
    the same transaction, so a reader never sees that Work for an instant
    without the labels it was created with -- which is the property
    `Authority.create_work` owns and the reason the labels travel to it rather
    than being added afterwards.

    AND A WORK THIS CREATION DID NOT MAKE IS NEVER MUTATED HERE. The
    deployment's derived Work is shared by every Job bound to it, so a second
    creation that silently added labels would be changing the metadata of Work
    somebody else stood up -- with no `manage-work-labels` decision, no
    attributable actor and no label event anybody authorized. So it refuses
    and names the verb that does it properly.

    THE ONE EXCEPTION IS PROVED, NOT ASSUMED (W385292 review). A creation
    that minted the Work with its labels and then refused at the binding or
    the selector leaves a Work that already carries exactly what this request
    asks for -- and so does an UNRELATED Work somebody else stood up and
    labelled by their own authorized act, when it happens to carry the same
    set, or a superset of it. The first cut read both as "already in the
    asked-for state" and reused either, which admitted a labelled creation
    against Work it did not make. Now the Work's own creation record decides:
    the act that mints the Work is named by `work_operation_id`, which is
    derived from the Job id, so the Authority itself says WHICH creation made
    the Work -- and only that creation, asking again for exactly the labels
    it minted, reuses it with labels. Every other labelled creation against
    an existing Work refuses, by name, before the reservation
    (`_relabel_refused`), and the refusal names the verb that labels shared
    Work as an authorized act of its own. A creation that states no labels
    reuses the Work exactly as it always did.

    PAST THE RESERVATION THERE ARE THREE ANSWERS, NOT ONE SENTENCE (W385292
    correction review R2). The first correction sent every labelled reuse
    that was not a plain finish through the pre-reservation sentence, which
    told this creation's OWN Work that it "was not made by this creation" and
    told a reserved identity to "repeat without --label" -- a retry the
    reserved intent refuses as a collision. So:

      * this creation's own minted Work, still carrying exactly the minted
        set: the interrupted creation finishes, as `_incomplete` promised;
      * this creation's own minted Work, relabelled since by an authorized
        act: INCOMPLETE, by name -- `_own_work_changed` says what was minted,
        what is carried now, the exact unlabel-then-label acts that restore
        the minted set within the Authority's label capacity so the same
        request finishes, and that a new identity without --label is the
        other way;
      * Work another act made, found only now because it appeared between
        the pre-reservation check and this authorization: the reservation
        exists and CANNOT complete, and `_unrelated_after_reservation` says
        so, names the recorded minting operation, and requires a new Job
        identity without --label. It never claims nothing was reserved.
    """
    work_id = operands["work_id"]
    wanted = operands.get("labels") or ()
    held = authorization.work_of(work_id)
    if held is None:
        created = authorization.create_work(
            work_id, operation_id=_minting_act(operands), labels=wanted)
        return {"work_id": work_id, "state": "created",
                # WHAT WAS ASKED FOR, under its own name. The labels the Work
                # actually CARRIES are `projection.labels`; on the reuse
                # branch below a non-empty `requested_labels` can only be this
                # creation's own minted set, read back from the Work it made.
                "requested_labels": list(wanted), "projection": created}
    state = held.get("state") if type(held) is dict else None
    if state is not None and state != "open":
        raise _incomplete(
            f"Work {name_value(work_id)} is {name_value(state)} and an "
            f"ordinary Job is created under an OPEN Work; a closed Work "
            f"cannot take a claim, so nothing would ever run this Job",
            reserved=operands["job_id"])
    carried = sorted(held.get("labels") or ()) if type(held) is dict else []
    if wanted and not _minted_here(authorization, operands):
        # THE PROVENANCE HALF, proved again past the reservation: the Work
        # this creation runs under is proved at the moment it is reused, not
        # only before the reservation, and a Work that appeared in between
        # is somebody else's.
        raise _unrelated_after_reservation(authorization, operands, held)
    if wanted and carried != list(wanted):
        # THE LABEL HALF: this creation's own minted Work carries something
        # else by now -- an authorized act changed it since -- and a creation
        # that reported `requested_labels` it did not leave on the Work would
        # be claiming an act it did not perform. The repair is named exactly,
        # and `_incomplete`'s promise holds once it is made.
        raise _incomplete(_own_work_changed(operands, held),
                          reserved=operands["job_id"])
    return {"work_id": work_id, "state": "reused",
            "requested_labels": list(wanted), "projection": held}


def work_operation_id(job_id, work_id):
    """The identity of the act that mints the deployment's derived Work.

    IT NAMES THE JOB, AND THAT IS THE PROVENANCE. `Authority.work_creation`
    answers the operation that made a Work, so a later creation asks the
    Authority -- rather than inferring from a matching label set -- whether
    it is the one that minted the Work it is about to reuse. Every Job bound
    to the deployment runs under this one Work; the record names the creation
    that got there first, and a Work minted before this identity carried the
    Job (`<kind>.work:<work_id>` alone) is simply nobody's to relabel.

    AND IT CARRIES THE JOB AS A DIGEST, NOT AS TEXT (W385292 correction
    review R1). A Job id is durable text of any length and shape --
    `boundaries.identity` -- while an Authority operation id is the frozen
    opaque grammar: at most 160 characters of `[A-Za-z0-9._:-]`. The first
    correction appended the raw Job id, so a 130-character id or
    `job/segment` -- ids every creation had admitted before, labelled or not
    -- was refused by the Authority at the minting act, past the
    reservation. The canonical digest of the pair `{job_id, work_id}` is the
    same 96 characters for every Job id and every Work id, is deterministic,
    and is distinct for distinct pairs, so the record still answers "which
    creation" to anyone holding the Job id, and no Job id the manager admits
    can fail the Authority's grammar here.
    """
    return (f"{CREATE_KIND}.work:"
            f"{digest({'job_id': job_id, 'work_id': work_id})}")


def _minting_act(operands):
    return work_operation_id(operands["job_id"], operands["work_id"])


def _minted_by(authorization, work_id):
    """The operation identity the Work's creation record carries, or `None`
    for a Work this Authority does not attribute to any recorded creation."""
    minted = authorization.minted_by(work_id)
    return minted.get("operation_id") if type(minted) is dict else None


def _minted_here(authorization, operands):
    """Whether THIS creation is the one that minted the existing Work.

    THE AUTHORITY'S RECORD, NOT A LABEL COMPARISON: a matching set proves
    nothing about who made the Work, which is what the first cut got wrong.
    The record's operation identity is derived from the Job id
    (`work_operation_id`), so the question has exactly one honest answer.
    """
    return (_minted_by(authorization, operands["work_id"])
            == _minting_act(operands))


def _relabel_refused(store, authorization, operands):
    """A labelled creation against Work it did not make, refused BEFORE the
    reservation and before any owner is asked to publish anything.

    NOTHING IS SPENT. `_incomplete`'s promise -- fix what is named and run the
    same request again -- cannot hold for this refusal, because no repair
    makes a creation the author of Work it did not make; so the Job identity
    has no Job reservation. Its queued request still binds its UUID; changed
    operands require a fresh UUID. A closed
    Work is left to `_authorized`, which refuses it on its own terms.

    AND IT SPEAKS ONLY WHEN THERE IS NO RESERVATION (W385292 correction
    review R2). An identity this store already holds a creation row for --
    an earlier run of this creation that found the Work only after it had
    reserved, or a different request under the same name -- is not "nothing
    was reserved", so the reservation decides: `_reserved` refuses a changed
    intent as the collision it is and `_authorized` reports the Work against
    the reservation that exists.
    """
    if not operands.get("labels"):
        return
    if created_job_of(store, operands["job_id"]) is not None:
        return
    held = authorization.work_of(operands["work_id"])
    if held is None:
        return
    state = held.get("state") if type(held) is dict else None
    if state is not None and state != "open":
        return
    if _minted_here(authorization, operands):
        # THIS CREATION'S OWN WORK: the reservation decides whether the
        # request is the same intent, and `_authorized` whether the Work
        # still carries what it minted.
        return
    _refuse(_relabel_sentence(operands, held,
                              _minted_by(authorization, operands["work_id"]))
            + ". Nothing was reserved by this request, no Work or binding "
            "was touched and no submission was recorded. The accepted request keeps its original "
            "operands; use a new Job identity for a request without --label",
            category="refused", code="precondition")


def _whose(recorded):
    """How a Work's creation record reads in a refusal.

    THE OPERATION IS SHOWN WHOLE when it is the frozen opaque grammar the
    Authority records -- a 96-character minting identity is useless at
    `name_value`'s sixty -- and named by the generic renderer otherwise.
    """
    if recorded is None:
        return ("has no creation record this Authority attributes to a "
                "creation")
    if (type(recorded) is str and 0 < len(recorded) <= 160
            and recorded.isascii() and recorded.isprintable()
            and " " not in recorded):
        return f"was made by the operation `{recorded}`"
    return f"was made by the operation {name_value(recorded)}"


def _relabel_sentence(operands, held, recorded):
    """The pre-reservation refusal, naming the verb that does it."""
    work_id = operands["work_id"]
    carried = sorted(held.get("labels") or ()) if type(held) is dict else []
    return (f"this creation asks for Work labels "
            f"{sample_of(sorted(operands['labels']))} and would reuse the "
            f"existing Work {name_value(work_id)}, which carries "
            f"{sample_of(carried) or 'none'} and was not made by this "
            f"creation: it {_whose(recorded)}; create-time labels are "
            f"applied only by the act that MAKES a Work, and a creation "
            f"neither relabels Work it did not make nor claims labels it did "
            f"not apply -- whether the labels it names are new, already "
            f"carried or carried among others. Add them as their own "
            f"authorized act -- `baton-v12-stack job label "
            f"{work_id} --label <value>`; changed creation operands require a fresh UUID "
            f"and retained request without --label")


def _own_work_changed(operands, held):
    """This creation's own minted Work, relabelled since: what was minted,
    what is carried, and the exact acts that make the same request finish.

    THE REMOVING ACT COMES FIRST. The Authority holds a Work to
    `labels.MAX_LABELS` and refuses an addition at that limit until a label
    is removed, so a minted set of the full 32 that lost one label and
    gained another still holds 32: an `unlabel-work` of the extra labels
    is viable at every size, and only after it is the `label-work` of the
    missing ones (W385292 correction review, full-capacity recovery). The
    acts are named in the order they are run; the same request finishes
    once the Work carries exactly the minted set again, whichever size it
    is."""
    work_id = operands["work_id"]
    wanted = sorted(operands["labels"])
    carried = sorted(held.get("labels") or ()) if type(held) is dict else []
    missing = [one for one in wanted if one not in carried]
    extra = [one for one in carried if one not in wanted]
    acts = []
    if extra:
        acts.append(f"`baton-v12-stack job unlabel {work_id}"
                    + "".join(f" --label {one}" for one in extra) + "`")
    if missing:
        acts.append(f"`baton-v12-stack job label {work_id}"
                    + "".join(f" --label {one}" for one in missing) + "`")
    return (f"this creation minted the Work {name_value(work_id)} carrying "
            f"exactly {sample_of(wanted)}, which its reserved request names, "
            f"and an authorized label act has changed the Work since: it now "
            f"carries {sample_of(carried) or 'none'}. Create-time labels are "
            f"applied only in the act that MAKES a Work, so this creation "
            f"neither relabels its Work now nor reports labels it did not "
            f"leave there. Either restore exactly the minted set -- "
            f"{' and then '.join(acts)} -- and run the same request again, "
            f"which finishes this creation, or create the Job under a new "
            f"Job identity without --label")


def _unrelated_after_reservation(authorization, operands, held):
    """Work another act made, found past this creation's reservation.

    THE RESERVATION IS REAL AND IT CANNOT COMPLETE. The reserved intent names
    the labels, so the one retry that could reuse this Work -- without
    --label -- is a different intent and collides; and no repair makes this
    creation the author of Work it did not make. So the refusal says both,
    names the operation that did make the Work, and requires a new Job
    identity. It is durable: running the same request again changes nothing.
    """
    work_id = operands["work_id"]
    job_id = operands["job_id"]
    carried = sorted(held.get("labels") or ()) if type(held) is dict else []
    recorded = _minted_by(authorization, work_id)
    return ContractRefusal(
        "refused", "precondition",
        f"this creation asks for Work labels "
        f"{sample_of(sorted(operands['labels']))}, and the Work "
        f"{name_value(work_id)} it runs under {_whose(recorded)}, not by "
        f"this creation, and carries {sample_of(carried) or 'none'}: it "
        f"appeared between this creation's check and its authorization. The "
        f"Job identity {name_value(job_id)} is RESERVED for exactly this "
        f"labelled request and that reservation CANNOT complete: create-time "
        f"labels are applied only by the act that MAKES a Work, no repair "
        f"makes this creation the author of Work it did not make, and "
        f"repeating this request without --label is a different intent that "
        f"the reservation refuses as a collision. Create the Job under a NEW "
        f"Job identity without --label; labels for an existing Work are "
        f"their own authorized act -- `baton-v12-stack job label "
        f"{work_id} --label <value>`. The reservation of "
        f"{name_value(job_id)} stays recorded and incomplete: no binding "
        f"and no submission was recorded for it", durable=True)


def _bound(binding, operands, *, resolution):
    """This Job's deployment binding, published through its owner.

    IDEMPOTENT AND INERT. `bootstrap.prepare` revalidates the whole deployment
    and refuses to move anything a repeated bootstrap must preserve, and a
    binding for a Job this store does not hold selects nothing -- so this is
    the safe half to publish before the submission.
    """
    job_id = operands["job_id"]
    selected = operands.get("implementation_worker")
    existing = binding.binding_of(job_id)
    if existing is not None:
        if existing.get("project_pool", False) != operands.get("project_pool", False):
            raise _incomplete("deployment execution selection differs from retained admission", reserved=job_id)
        if existing.get("project_source") != operands.get("project_source"):
            raise _incomplete("deployment project source differs from retained admission", reserved=job_id)
        if existing.get("work_selection") != operands.get("work_selection"):
            raise _incomplete("deployment nomination differs from its durable selection", reserved=job_id)
        if selected is not None and existing.get("source_worker_id") != selected:
            raise _incomplete(f"Job {job_id!r} is already bound to another implementation worker", reserved=job_id)
        if existing.get("job_work_id") not in (None, operands["work_id"]):
            raise _incomplete(
                f"this deployment already binds Job {name_value(job_id)} to "
                f"Work {name_value(existing.get('job_work_id'))} and this "
                f"creation runs under {name_value(operands['work_id'])}; a "
                f"Job's Work is a fact about the Job",
                reserved=job_id)
        return existing
    # NOTHING IS CAUGHT HERE, which is `fresh_attempt._bound`'s posture and
    # the rule W361910's R4 review stated: unexpected programmer faults stay
    # visible rather than being translated into "your deployment refused".
    # `fresh_attempt_ports.BindingRefusal` is already an operator-facing
    # sentence about this instance and the thing it says is what has to be
    # fixed, so it propagates as itself; what this module adds is the
    # INCOMPLETE account below for the refusals it does decide.
    published = binding.create_binding(
        job_id, work_id=operands["work_id"],
        template_version=operands["template_version"],
        **({"implementation_worker": selected} if selected is not None else {}),
        **({"work_selection": operands["work_selection"]} if "work_selection" in operands else {}),
        **({"project_source": operands["project_source"]} if "project_source" in operands else {}),
        **({"project_pool": True} if operands.get("project_pool") else {}))
    if published is None:
        raise _incomplete(f"this deployment reported no binding for Job "
                          f"{name_value(job_id)} after publishing one",
                          reserved=job_id)
    if selected is not None and published.get("source_worker_id") != selected:
        raise _incomplete(f"Job {job_id!r} was published with another implementation worker", reserved=job_id)
    return published


# -- the three durable cuts in this store ------------------------------------

def _reserved(store, operands, resolution, document, derived):
    """CUT A: the identity, the submission name and the DIGEST, in one lock.

    THE PRIMARY KEY makes two concurrent requests one creation. The recorded
    request plus the recorded resolution digest make a THIRD request carrying
    a different selected intent a refusal rather than a quiet resumption of
    somebody else's Job.

    AND THE DIGEST IS WHY THIS IS NOT JUST A SUBMISSION. W361910's acceptance
    review: the statement, the acceptance contract and the selected work scope
    can all differ while the normalized submission stays byte-identical, so a
    reservation comparing submissions alone would hand the second caller back
    the first one's Job and call it their creation.
    """
    signature = job_signature(INTENT_KIND, _intent_of(operands))
    intended = job_signature("submission.record", document)
    provenance = json.dumps(resolution, sort_keys=True, ensure_ascii=False)
    # THIS JOB'S OWN TASK, OR NULL FOR A DEPLOYMENT THAT COMPOSES NONE. The
    # bytes are stored because the path they were read from is never reopened:
    # a recorded Job runs the task it was created with, and a later
    # configuration change cannot move it. `job_task_of` is the reader the
    # serving composition asks.
    task_document = derived.get("task_document")

    def act(connection):
        from . import manual
        manual.refuse_reserved(connection, operands["job_id"], operands["submission_id"])
        # THE ORDINARY JOB TABLE, INSIDE THE SAME LOCK. An identity an
        # ordinary submission or a fresh attempt already holds is not free,
        # and finding that out at `submit` would be finding it out with a
        # Work and a binding already published for it.
        taken = connection.execute(
            "SELECT job_id FROM jobs WHERE job_id = ?",
            (operands["job_id"],)).fetchone()
        if taken is not None:
            _refuse(f"Job {name_value(operands['job_id'])} is already "
                    f"recorded in this store; a creation cannot take an "
                    f"identity that names another pipeline",
                    category="refused", code="precondition", durable=True)
        # THE OTHER RESERVATION RELATION, by BOTH names. R1 made this
        # symmetric; it was already half right here and the submission-name
        # half was a separate query below. One statement, both names.
        retried = connection.execute(
            "SELECT job_id, submission_id FROM fresh_attempts WHERE "
            "job_id = ? OR submission_id = ?",
            (operands["job_id"], operands["submission_id"])).fetchone()
        if retried is not None:
            _refuse(f"{name_value(retried[0])} is RESERVED by a fresh "
                    f"attempt recorded under submission "
                    f"{name_value(retried[1])}; that admission is in "
                    f"progress or incomplete and owns the identity, so a "
                    f"creation taking the name would strand whatever it has "
                    f"already published",
                    category="refused", code="precondition")
        # AND THE SUBMISSION IDENTITY'S OWN HISTORY, in this store's journal
        # as well as its rows. `fresh_attempt._reserved` review R15: an
        # identity can be permanently settled with no `submissions` row at
        # all, and an absent row is not a free name. None of these is durable
        # for THIS operation: the remedy is another submission identity for
        # the same Job, which is the same intent operation id, so sealing
        # them here would make the remedy impossible.
        journalled = connection.execute(
            "SELECT signature, state FROM operations WHERE operation_id = ?",
            (submission.operation_id(operands["submission_id"]),)).fetchone()
        if journalled is not None and journalled[0] != intended:
            named = submission.operation_id(operands["submission_id"])
            _refuse(f"the submission operation {name_value(named)} "
                    f"is already settled in this store's journal as "
                    f"{name_value(journalled[1])} for a DIFFERENT document, "
                    f"so that identity can never record this one. An "
                    f"operation's outcome is immutable and repeating this "
                    f"request will not change it: choose another submission "
                    f"identity. Nothing was reserved and no Work or binding "
                    f"was touched", category="refused", code="precondition")
        recorded = connection.execute(
            "SELECT signature FROM submissions WHERE submission_id = ?",
            (operands["submission_id"],)).fetchone()
        if recorded is not None and recorded[0] != intended:
            _refuse(f"submission {name_value(operands['submission_id'])} is "
                    f"already recorded in this store for a different "
                    f"document; a creation cannot take a submission identity "
                    f"that names another intent",
                    category="refused", code="precondition")
        held = connection.execute(
            "SELECT request, request_digest, state FROM template_jobs "
            "WHERE job_id = ?", (operands["job_id"],)).fetchone()
        if held is not None:
            if json.loads(held[0]) != _intent_of(operands):
                _refuse(f"Job {name_value(operands['job_id'])} is already "
                        f"reserved for a different creation; one identity "
                        f"names one Job and a second intent reusing it would "
                        f"take over the first one's",
                        category="refused", code="precondition", durable=True)
            return _intent(operands, state=held[2])
        try:
            connection.execute(
                "INSERT INTO template_jobs (job_id, work_id, submission_id, "
                "template_version, state, request, request_digest, "
                "resolution_digest, resolution, task_document, "
                "submission_signature, intended_at, created_at, "
                "incarnation) "
                "VALUES (?, ?, ?, ?, 'intended', ?, ?, ?, ?, ?, ?, ?, NULL, "
                "?)",
                (operands["job_id"], operands["work_id"],
                 operands["submission_id"], operands["template_version"],
                 json.dumps(_intent_of(operands), sort_keys=True,
                            ensure_ascii=False),
                 operands["request_digest"],
                 operands["resolution_digest"], provenance, task_document,
                 intended, store._now(), store.incarnation))
        except sqlite3.IntegrityError:
            # THE LOSER OF THE RACE READS WHO WON, inside its own still-open
            # transaction, so the identity it names is the one really there.
            won = connection.execute(
                "SELECT job_id FROM template_jobs WHERE submission_id = ?",
                (operands["submission_id"],)).fetchone()
            _refuse(f"submission "
                    f"{name_value(operands['submission_id'])} is already "
                    f"reserved by the creation of Job "
                    f"{name_value(won[0] if won is not None else None)}; one "
                    f"submission identity names one creation",
                    category="refused", code="precondition", durable=True)
        if "capture" in operands or "project_source" in derived:
            kind = START_SNAPSHOT if "capture" in operands else SOURCE_SNAPSHOT
            store.journal_within(connection, f"{kind}:{operands['job_id']}", kind,
                                 job_signature(kind, _intent_of(operands)),
                                 dict(derived=json.dumps(derived), resolution=json.dumps(resolution)))
        return _intent(operands, state="intended")

    return store.transact(intent_operation_id(operands["job_id"]),
                          INTENT_KIND, signature, act)


def _acquired(store, operands, *, owner):
    """Take exclusive ownership of THIS creation's external effects.

    Reservation alone does not exclude simultaneous external effects. Both
    ownership locks must be held; the new incarnation then records its
    ownership and can continue an interrupted ordinary creation.
    """
    holder = _holder(store, owner)
    signature = job_signature(ACQUIRE_KIND,
                              dict(_intent_of(operands), holder=holder))

    def act(connection):
        # The instance guard and per-UUID invocation lock are both held.
        # Their kernel lifetime excludes the previous process; an incarnation
        # string alone must not strand an interrupted ordinary creation.
        changed = connection.execute(
            "UPDATE template_jobs SET holder = ? WHERE job_id = ? AND state = 'intended'",
            (holder, operands["job_id"])).rowcount
        if changed != 1:
            _refuse("the ordinary creation reservation is no longer pending")
        return {"job_id": operands["job_id"], "holder": holder}

    return store.transact(
        acquire_operation_id(operands["job_id"], holder), ACQUIRE_KIND,
        signature, act)


def _holder(store, owner):
    """`fresh_attempt._holder`'s identity: the guard and the incarnation."""
    named = getattr(owner, "holder", None)
    return f"{store.incarnation}@{named if named else 'no-instance'}"


def _intent_of(operands):
    """The three members that identify one caller's creation.

    THE DERIVED MEMBERS ARE DELIBERATELY ABSENT. `work_id`,
    `template_version` and `resolution_digest` are facts about the pool and
    the build at the moment of admission; including any of them in the
    identity is R2 -- an identical request refused because the deployment
    moved underneath a creation it had already performed.
    """
    return {"job_id": operands["job_id"],
            "submission_id": operands["submission_id"],
            "request_digest": operands["request_digest"]}


def _intent(operands, *, state):
    return {"job_id": operands["job_id"], "work_id": operands["work_id"],
            "submission_id": operands["submission_id"],
            "template_version": operands["template_version"],
            "resolution_digest": operands["resolution_digest"],
            "state": state}


def _completed(store, operands, *, resolution, derivation, work, bound,
               servable, recorded, project_binding):
    """CUT C: the intent becomes a creation, and the answer is journalled.

    THE WHOLE RESOLUTION TRAVELS IN THE ANSWER, and so does its digest. A
    caller repeating the command is told the same thing the first one was
    told, including which selected intent was created and which deployment
    facts it was derived from -- so "what is this Job" is a question the store
    answers rather than one an operator reconstructs from a submission that
    carries none of it.
    """
    # THE JOURNAL SIGNATURE IS THE CALLER'S INTENT, not the derived facts.
    # `_intent_of` is exactly what the replay compares, so the two have to be
    # the same three members or a completed creation could never replay.
    signature = job_signature(CREATE_KIND, _intent_of(operands))
    # THE RESOLUTION'S MEMBERS TRAVEL FLATTENED, not nested, and that is a
    # structural fact rather than a preference. `contracts.canonical` historically bounded a
    # document at depth 8; a resolution carrying a normalized submission is
    # already at that bound, so an answer with `resolution` as a member is one
    # `store.transact` refuses to journal. The whole document is kept in the
    # reservation row instead -- `resolution_of` reads it back -- and what is
    # here is every member of it except the submission, whose own identity is
    # `submission_id` and whose bytes `submission_of` holds.
    # Preserve this historical shape and replay bytes under the depth-16 limit.
    answer = documents.template_job_created(
        job_id=operands["job_id"], work_id=operands["work_id"],
        submission_id=operands["submission_id"],
        resolution_digest=operands["resolution_digest"],
        template=dict(resolution["template"]),
        task=dict(resolution["task"]), source=dict(resolution["source"]),
        scope={"work": list(resolution["scope"]["work"]),
               "tests": list(resolution["scope"]["tests"])},
        display_name=operands["display_name"], project_binding=project_binding,
        acceptance=list(resolution["acceptance"]),
        overrides={name: dict(value) for name, value
                   in resolution["overrides"].items()},
        rules={name: dict(value)
               for name, value in resolution["rules"].items()},
        execution_limits=resolution["execution_limits"],
        derivation=derivation, work=work, binding=bound,
        stages=list(recorded["stages"]), servable=servable,
        recorded_at=recorded["recorded_at"],
        # 081 (Drift 28): the command this Job is verified by, at the top level (else only inside the
        # derivation's task-document string); null when the deployment composed no per-Job task.
        verification=task_verification(derivation.get("task_document")),
        # W383217: the control profile the request selected, visibly.
        **({"verification_profile": resolution["verification_profile"]} if "verification_profile" in resolution else {}),
        **({"control": dict(resolution["control"])}
           if "control" in resolution else {}))

    def act(connection):
        changed = connection.execute(
            "UPDATE template_jobs SET state = 'created', created_at = ? "
            "WHERE job_id = ? AND state = 'intended'",
            (store._now(), operands["job_id"])).rowcount
        if changed == 0:
            held = connection.execute(
                "SELECT state FROM template_jobs WHERE job_id = ?",
                (operands["job_id"],)).fetchone()
            if held is None:
                _refuse(f"the reservation for "
                        f"{name_value(operands['job_id'])} is gone between "
                        f"this operation's own two cuts")
        return answer

    return store.transact(create_operation_id(operands["job_id"]),
                          CREATE_KIND, signature, act)


# -- the owned reads ---------------------------------------------------------

def created_receipt(store, job_id):
    """The committed creation receipt of this Run, or None (none committed here)."""
    record = store.operation_record(create_operation_id(job_id))
    if record is None or record["kind"] != CREATE_KIND or record["state"] != "committed":
        return None
    result = record["result"]
    if isinstance(result, str):
        result = json.loads(result)
    return result if isinstance(result, dict) and result.get("job_id") == job_id else None


def display_name_of(store, job_id):
    """The name in the committed creation receipt; legacy Jobs have none."""
    name = (created_receipt(store, job_id) or {}).get("display_name")
    return name if isinstance(name, str) and name.strip() else None


def created_job_rows(store):
    from . import schema

    return [boundaries.row(record, "a persisted template Job",
                           schema.TEMPLATE_JOB_COLUMNS)
            for record in read_rows(store._connection, 'template_jobs', order=('intended_at', 'job_id')).fetchall()]


def created_job_of(store, job_id):
    """One creation's reservation, or `None` for a Job nobody created here."""
    from . import schema

    boundaries.identity(job_id, "a Job id")
    record = read_rows(store._connection, 'template_jobs', equal=(('job_id', job_id),)).fetchone()
    return (None if record is None else boundaries.row(
        record, "a persisted template Job", schema.TEMPLATE_JOB_COLUMNS))


def template_version_of(store, job_id):
    """The admitted template selection, without reading task delivery bytes.

    Projection needs this internal scheduling fact even when a retained task
    cannot be delivered. The full creation/task reader still validates its row
    and reports that integrity refusal at the affected Job's admission.
    """
    from . import schema

    record = read_rows(store._connection, 'template_jobs', columns=('template_version',), equal=(('job_id', job_id),)).fetchone()
    return (None if record is None else boundaries.row(
        record, "a persisted template Job",
        {"template_version": schema.TEMPLATE_JOB_COLUMNS["template_version"]})["template_version"])


def _task_agrees(resolution, derived, *, recorded=False):
    """This Job's submitted input identity IS the task it will be delivered.

    W363066. The whole finding is that these two can disagree: a Job whose
    `input_digest` named the installed task while its delivery named the
    requested one, or the reverse, is a Job the selector refuses for every
    stage -- so the agreement is checked HERE, inside the operation, before
    anything is reserved, rather than discovered at reservation time.

    A DEPLOYMENT THAT COMPOSES NO PER-JOB TASK IS NOT A DISAGREEMENT. Its
    Jobs run the installed task, which is what every Job did before this Work
    and is explicitly preserved.
    """
    if "input_manifest" not in derived:
        return
    from ..contracts.manifest import job_input_identity, names_job_input

    named = job_input_identity(derived["input_manifest"],
                               what="a created Job's own input")
    submitted = resolution["submission"]["jobs"][0]["input_digest"]
    # 03F: A RECORDED identity (a replacement re-submitting its predecessor's
    # frozen input) is held to `names_job_input`, the reader that also accepts
    # the pre-02O projection a Job admitted before 02O recorded. A fresh
    # creation still derives and must name the current projection.
    if recorded and names_job_input(derived["input_manifest"], submitted,
                                    what="a created Job's own input"):
        return
    if named != submitted:
        _refuse(f"this Job's submitted input identity is "
                f"{name_value(submitted)} and the manifest naming its own "
                f"task identifies as {name_value(named)}; a Job whose "
                f"delivered task and submitted input disagree is one no "
                f"configured worker can serve, and nothing has been reserved")


def job_task_of(store, job_id):
    """THIS Job's own task document, or `None` for one that has no own task.

    The narrow read the serving composition asks, and the reason it is a read
    rather than a remembered value is `job_execution_reader`'s: "a value
    remembered from admission would be a second account of a fact the Job
    owner holds."

    `None` IS AN ORDINARY ANSWER. A Job created before this Work, submitted
    by hand, or created against a deployment that composes no per-Job task has
    no own task, and its delivery is the installed one exactly as before.

    AND IT FOLLOWS THE RETRY LINEAGE, which is W364834.

    A fresh attempt carries the prior Job's specification VERBATIM --
    `_composed`'s own rule: "the input digest, the policy digest, the test
    scope, the terminal policy, the stage kinds, their profiles and their
    execution limits are the operator's selections and are carried
    verbatim". For a template-created Job that submitted input digest IS its
    own task's Job-scoped identity, so a retry that answered `None` here
    would be a Job whose declared identity is its task's and whose delivery
    is the installed one -- which `single_worker._matches` refuses as
    "another bootstrap input", and which the selector refuses one step
    earlier as a Job no configured worker can serve. Measured end to end
    before this existed; see `tests/tools/test_retry_task_lineage.py`.

    THE LINEAGE IS THE PRODUCT'S OWN DURABLE RECORD, not a copy and not an
    inference. `fresh_attempts.prior_job_id` is the retry relation's
    NOT NULL column and the schema's own reason for keeping two relations
    rather than widening one; this read walks it. So a retried Job's task is
    owned by the creation that made it, immutable where that creation wrote
    it, and reachable from every successor -- rather than duplicated into
    each retry's row, which would be a second account of one fact, or
    recovered from the deployment's installed bytes, which a configuration
    change moves.

    BOUNDED AND CYCLE-SAFE. The chain is walked with the identities already
    seen; a store whose rows point in a circle is a refusal rather than a
    loop, because answering a delivery question from a corrupt lineage is
    worse than saying so.
    """
    created = _creation_behind(store, job_id)
    return None if created is None else created["task_document"]


def task_verification(task_document):
    """081 (Drift pilot 28): the verification argv a Job's own task document carries -- the request's
    `verification` when it stated one, else the deployment's installed command the task was composed from --
    or `None` for no own task (or one that is not a JSON document with an argv; the delivery's own reader
    refuses such a task, and a report of it never aborts here). THE ONE READ of that member for the
    creation reply and `job status`; the task document stays the single record of it."""
    try:
        held = json.loads(task_document) if isinstance(task_document, str) else None
    except ValueError:
        return None
    held = held.get("verification") if isinstance(held, dict) else None
    return list(held) if type(held) is list and all(type(one) is str for one in held) else None


def job_verification_of(store, job_id):
    """081: `task_verification` of this Job's own task (`job_task_of`, retry lineage included)."""
    return task_verification(job_task_of(store, job_id))


def job_work_of(store, job_id):
    """W386365: the Work GENERATED for the creation behind this Job, or `None`.

    An ordinary Job is created under its own Work and a fresh attempt at it
    runs on that same Work, so the answer follows the retry lineage exactly
    as `job_task_of` does and for the same reason: the creation is the one
    record of the fact. `None` for a Job with no creation behind it, and for
    one created under a Work that is not the one generated for it -- every
    Job that existed before ordinary Jobs had their own -- whose delivery
    names the installed Work exactly as before.
    """
    created = _creation_behind(store, job_id)
    if created is None:
        return None
    bound = project_binding_of(store, created["job_id"])
    if bound is not None and bound["schema"] == "baton.v12.project-work-job-binding/1":
        if bound["work_id"] != created["work_id"] or bound["request_digest"] != created["request_digest"]:
            _refuse("nominated Work disagrees with creation")
        return bound["work_id"]
    generated = generated_work_id(store.authority_uuid, created["job_id"])
    return generated if created["work_id"] == generated else None


def _snapshot_derived(store, job_id):
    """The derivation a created Job's ONE input snapshot froze (`SOURCE_SNAPSHOT` or `START_SNAPSHOT`), or None
    when it has not exactly one."""
    snapshots = [store.operation_record(f'{kind}:{job_id}') for kind in (SOURCE_SNAPSHOT, START_SNAPSHOT)]
    snapshots = [row for row in snapshots if row is not None]
    if len(snapshots) != 1:
        return None
    return json.loads(json.loads(snapshots[0]['result'])['derived'])


def job_candidate_cap_of(store, job_id):
    """07V: the candidate cap THIS Job was created with where it is not its template's own, else None.

    Read from the manifest its creation froze (`_snapshot_derived`), along the retry lineage `job_task_of` follows;
    a replacement Run's own snapshot inherits its predecessor's (`admit_replacement`). So every Run of a Job is
    served under the cap the Job was created with, whatever `pool set-candidate-cap` says now."""
    created = _creation_behind(store, job_id)
    derived = None if created is None else _snapshot_derived(store, created["job_id"])
    return None if derived is None else _manifest_cap(derived.get("input_manifest"), created["template_version"])


def _manifest_cap(manifest, version):
    """The candidate cap a Job's own manifest declares where it is larger than `version`'s own, else None."""
    from . import role_contract
    if type(manifest) is not dict:
        return None
    return role_contract.job_candidate_cap(role_contract.candidate_cap(manifest.get("outputs") or []), version)


def _creation_behind(store, job_id):
    """The creation row at the root of this Job's retry lineage, or `None`."""
    boundaries.identity(job_id, "a Job id")
    seen = []
    held = job_id
    while True:
        if held in seen:
            _refuse(f"the retry lineage of Job {name_value(job_id)} returns "
                    f"to {name_value(held)}; a Job's task is read from the "
                    f"creation that made it and a circular lineage names no "
                    f"creation", category="integrity", code="schema")
        seen.append(held)
        created = created_job_of(store, held)
        if created is not None:
            return created
        prior = _retried_from(store, held)
        if prior is None:
            return None
        held = prior


def _retried_from(store, job_id):
    """Which Job this one is a fresh attempt at, or `None`.

    READ FROM THE RETRY RELATION ITSELF rather than derived from the
    identity. `fresh_attempt.successor_of` composes a legible name --
    `job-a-retry-2` -- and parsing it back would be this module inventing a
    lineage out of a string an operator may have overridden with
    `--job-id`. The row is the fact.
    """
    held = read_rows(store._connection, 'fresh_attempts', columns=('prior_job_id',), equal=(('job_id', job_id),)).fetchone()
    return None if held is None else held[0]


def resolution_of(store, job_id):
    """The FULL resolution one created Job was created from.

    OWNED ON THE WAY OUT, through the resolver's own owner, because a row is
    this build's own write and is still receiver input the moment it is read
    back -- a store somebody edited by hand is exactly where an unchecked
    read would hand a consumer a resolution nobody resolved.

    THIS IS THE PROVENANCE HALF. The retained resolution digest says
    WHICH selected intent; this gives the document, which says what that
    intent was -- the statement, the acceptance contract and the selected
    work scope, none of which the submission has anywhere to carry.
    """
    from . import schema

    boundaries.identity(job_id, "a Job id")
    # Read only resolution provenance. Its schema and digest checks below
    # remain independent of task delivery and its full-row integrity check.
    held = read_rows(store._connection, 'template_jobs', columns=('resolution', 'resolution_digest'), equal=(('job_id', job_id),)).fetchone()
    if held is None:
        return None
    held = boundaries.row(held, "a persisted template Job",
                          {key: schema.TEMPLATE_JOB_COLUMNS[key]
                           for key in ("resolution", "resolution_digest")})
    resolution = templates.owned_resolution(json.loads(held["resolution"]))
    found = digest(resolution)
    if found != held["resolution_digest"]:
        _refuse(f"the resolution stored for Job {name_value(job_id)} digests "
                f"to {name_value(found)} and its reservation records "
                f"{name_value(held['resolution_digest'])}; a row and the "
                f"identity it is filed under cannot disagree")
    return resolution


def project_pool_of(store, job_id):
    """Only new, explicitly recorded pool semantics broaden an old binding."""
    snapshots = [store.operation_record(f"{kind}:{job_id}") for kind in (SOURCE_SNAPSHOT, START_SNAPSHOT)]
    snapshots = [row for row in snapshots if row is not None]
    if not snapshots:
        from . import same_job_recovery, recovery_admission
        for row in read_rows(store._connection, 'operations', columns=('result',), equal=(('kind', recovery_admission.KIND), ('state', 'committed'),)):
            receipt = json.loads(row[0])
            if receipt.get("job_id") == job_id:
                return receipt["root"].get("project_pool", False) is True
        nomination = same_job_recovery.review_nomination(store, job_id)
        return project_pool_of(store, nomination['job_id']) if nomination else False
    if len(snapshots) != 1 or snapshots[0]["state"] != "committed":
        _refuse("the Job execution selection snapshot is inconsistent")
    derived = json.loads(json.loads(snapshots[0]["result"])["derived"])
    return derived.get("project_pool", False) is True


def project_source_of(store, job_id):
    """The frozen project input; legacy Jobs have no inferred association."""
    snapshots = [store.operation_record(f"{kind}:{job_id}") for kind in (SOURCE_SNAPSHOT, START_SNAPSHOT)]
    snapshots = [row for row in snapshots if row is not None]
    if not snapshots:
        from . import same_job_recovery
        nomination = same_job_recovery.review_nomination(store, job_id)
        if nomination:
            return project_source_of(store, nomination['job_id'])
        binding = project_binding_of(store, job_id)
        if binding is not None and binding.get("revision") is not None:
            return {key: binding[key] for key in ("project_uuid", "source", "revision")}
        return None
    if len(snapshots) != 1 or snapshots[0]["state"] != "committed":
        _refuse("the Job source admission snapshot is inconsistent")
    derived = json.loads(json.loads(snapshots[0]["result"])["derived"])
    source = derived.get("project_source")
    if source is None:  # Earlier nominated Jobs retain their original meaning.
        return None
    boundaries.document(source, "a retained Job project source", required=("project_uuid", "source", "revision"))
    receipt = project_binding_of(store, job_id)
    if receipt is None or any(receipt[key] != source[key] for key in ("project_uuid", "source")):
        _refuse("the Job source admission differs from its project binding")
    return source


def project_binding_of(store, job_id):
    """Durable admission snapshot, readable offline; None means unbound legacy."""
    with store.read_snapshot():
        record = store.operation_record(f"{PROJECT_BIND_KIND}:{job_id}")
        if record is None:
            completed = store.operation_record(create_operation_id(job_id))
            if completed is not None and completed["state"] == "committed":
                value = completed["result"]
                value = json.loads(value) if isinstance(value, str) else value
                if isinstance(value, dict) and "project_binding" in value:
                    _refuse("a bound Job is missing its durable project admission snapshot")
            return None
    if record["kind"] != PROJECT_BIND_KIND or record["state"] != "committed":
        _refuse("the Job project binding journal is inconsistent")
    result = record["result"]
    result = json.loads(result) if isinstance(result, str) else result
    if not isinstance(result, dict) or result.get("schema") not in ("baton.v12.project-job-binding/1", "baton.v12.project-work-job-binding/1") or result.get("job_id") != job_id or result.get("authority_uuid") != store.authority_uuid:
        _refuse("the Job project admission snapshot is inconsistent")
    for name in ("project_uuid", "team_uuid"):
        ordinary_uuid(result.get(name), what=name)
    return result


def _record_project_binding(store, operands, receipt):
    expected = {key: operands[key] for key in ("job_id", "work_id", "project_uuid", "request_digest")}
    expected["authority_uuid"] = store.authority_uuid
    if type(receipt) is not dict or any(receipt.get(k) != v for k, v in expected.items()):
        _refuse("Authority project binding disagrees with the reserved creation")
    return store.transact(f"{PROJECT_BIND_KIND}:{operands['job_id']}", PROJECT_BIND_KIND,
                          job_signature(PROJECT_BIND_KIND, expected), lambda connection: receipt)


def require_nomination_admission(connection, job_id):
    snapshot = read_rows(connection, 'operations', columns=('1',), equal=(('operation_id', f"{START_SNAPSHOT}:{job_id}"), ('state', 'committed'))).fetchone()
    if snapshot is None:
        return
    binding = read_rows(connection, 'operations', columns=('result',), equal=(('operation_id', f"{PROJECT_BIND_KIND}:{job_id}"), ('state', 'committed'))).fetchone()
    activation = read_rows(connection, 'operations', columns=('result',), equal=(('operation_id', f"{ACTIVATE_KIND}:{job_id}"), ('state', 'committed'))).fetchone()
    if binding is None or activation is None:
        _refuse("nominated Work admission incomplete", category="refused", code="precondition")
    bound, activated = json.loads(binding[0]), json.loads(activation[0])
    if any(bound[k] != activated[k] for k in ("authority_uuid", "job_id", "work_id", "request_digest")) or bound['operation_id'] != activated['selection_operation']:
        _refuse("nominated Work activation disagrees with selection")


def run_scope_of(store, job_id):
    """Original lines stay Work-addressed; elected successors have Run scope."""
    from .run_replacement import BIND
    return job_id if any(json.loads(row[0])['job_id'] == job_id for row in read_rows(store._connection, "operations", columns=("result",), equal=(("kind", BIND), ("state", "committed")))) else None


def admit_replacement(store, binding):
    """Consume an elected frozen contract; never resolve current deployment.

    Admission journals inputs only. The acting transfer is a separate barrier
    and both allocation and external effect entry require its local receipt.
    """
    from . import run_replacement
    operation = 'run-replacement.admitted:' + binding['operation_id']
    reserved = run_replacement.receipt(store, binding['operation_id'], run_replacement.RESERVE)
    if reserved is None or run_replacement.receipt(store, binding['operation_id'], run_replacement.BIND) != binding:
        _refuse('replacement admission requires the exact committed binding')
    resolution = reserved['resolution']
    document = templates.submission_for_admission(resolution)
    prior = _creation_behind(store, reserved['predecessor'])
    if prior is None:
        _refuse('replacement predecessor has no frozen creation inputs')
    derived = _snapshot_derived(store, prior['job_id'])
    if derived is None:
        _refuse('replacement predecessor has no exact input snapshot')
    _task_agrees(resolution, derived, recorded=True)
    derived = dict(derived, project_source=reserved['source'])
    prior_binding = project_binding_of(store, prior['job_id'])
    project = dict(prior_binding, job_id=reserved['job_id'], request_digest=reserved['request_digest'],
                   operation_id=binding['selection']['operation_id'], **reserved['source'])
    # This is a new admission snapshot, not a rewrite of the first selection.
    project['replacement'] = binding
    signature = job_signature('run-replacement.admitted', binding)
    def perform(connection):
        if run_replacement.receipt(store, binding['operation_id'], run_replacement.BIND) != binding:
            _refuse('replacement binding changed before admission')
        if run_replacement.withdrawn_in(connection, binding['operation_id']) is not None:
            _refuse('replacement was withdrawn by the owner; it is not admitted')
        if any(reserved[key] != binding[key] for key in ('job_id', 'work_id', 'predecessor')):
            _refuse('replacement reservation and binding disagree')
        operands = _intent_of(reserved)
        at = store._now()
        connection.execute('INSERT INTO template_jobs (job_id,work_id,submission_id,template_version,state,request,request_digest,resolution_digest,resolution,task_document,submission_signature,intended_at,created_at,incarnation) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (reserved['job_id'],reserved['work_id'],reserved['submission_id'],resolution['template']['version'],'created',
             json.dumps(operands, sort_keys=True), reserved['request_digest'], templates.resolution_digest(resolution),
             json.dumps(resolution, sort_keys=True), prior['task_document'], job_signature('submission.record', document), at, at, store.incarnation))
        store.journal_within(connection, f'{SOURCE_SNAPSHOT}:{reserved["job_id"]}', SOURCE_SNAPSHOT,
            job_signature(SOURCE_SNAPSHOT, operands), dict(derived=json.dumps(derived), resolution=json.dumps(resolution)))
        store.journal_within(connection, f'{PROJECT_BIND_KIND}:{reserved["job_id"]}', PROJECT_BIND_KIND,
            job_signature(PROJECT_BIND_KIND, operands), project)
        return binding
    result = store.transact(operation, 'run-replacement.admitted', signature, perform)
    submission._submit_owned(store, document, replacement=result)
    return result


def require_replacement_consumption(store, connection, owned, binding):
    from . import run_replacement
    if type(binding) is not dict or run_replacement.receipt(store, binding.get('operation_id'), run_replacement.BIND) != binding:
        _refuse('replacement consumption lacks its exact binding')
    reserved = run_replacement.receipt(store, binding['operation_id'], run_replacement.RESERVE)
    admitted = store.operation_record('run-replacement.admitted:' + binding['operation_id'])
    if (admitted is None or admitted['state'] != 'committed' or json.loads(admitted['result']) != binding
            or reserved['resolution']['submission'] != owned):
        _refuse('replacement consumption differs from its frozen admitted contract')
