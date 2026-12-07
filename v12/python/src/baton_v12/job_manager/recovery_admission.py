"""Admission lineage for recovery, separate from immutable recovery receipts.

The recovery owner calls this after validating its decision and reserving its
exact document, before authorization or binding effects. No Authority I/O occurs
inside a Job transaction. A reservation is the durable request identity.
"""
import json

from ..contracts import ContractRefusal, digest
from ..authority.drain import AdmissionHeld, _Continuation
from ..authority.errors import Refusal
from .store import job_signature

KIND = "admission.recovery-bound"
HOLD = "admission.recovery-held"
ASSOCIATION = "admission.recovery-association"


def bound(store, submission_id):
    record = store.operation_record(KIND + ":" + submission_id)
    if record is None or record["state"] != "committed":
        return None
    return json.loads(record["result"])


def root(store, job_id):
    from . import creation, submission, request_acceptance
    job = submission.job_of(store, job_id)
    receipt = store.operation_record(submission.operation_id(job["submission_id"]))
    if receipt is None or receipt["state"] != "committed":
        raise request_acceptance.AdmissionPending("original Job admission receipt is missing")
    # Original submissions are complete admission receipts. New submissions
    # can only be recorded after the common gate; historical receipts retain
    # their meaning without inventing a nomination or project association.
    return dict(job_id=job_id, submission_id=job["submission_id"],
                submission_receipt=json.loads(receipt["result"]),
                project_binding=creation.project_binding_of(store, job_id),
                project_source=creation.project_source_of(store, job_id), project_pool=creation.project_pool_of(store, job_id))


def association_of(store, operation_id):
    record = store.operation_record(ASSOCIATION + ":" + operation_id)
    return None if record is None or record["state"] != "committed" else json.loads(record["result"])


def accept_association(store, authorization, *, operation_id, prior_job_id, document,
                       reserved, project_uuid=None, source_commit=None, persist=True):
    """Write-once selection beside the existing recovery identity.

    Old CUT A bytes remain untouched. For new requests this acceptance commits
    atomically with CUT A; its signature binds the exact document and selection together.
    """
    from . import creation, request_acceptance
    from .creation import ordinary_uuid
    permit_reader = getattr(authorization, "existing_admission_permit", None)
    existing = permit_reader(document["jobs"][0]["job_id"]) if callable(permit_reader) else None
    previous = association_of(store, operation_id)
    if previous is not None:
        if (previous["document_digest"] != digest(document)
                or project_uuid is not None and previous["project_uuid"] != project_uuid
                or source_commit is not None and previous["revision"] != source_commit):
            raise ContractRefusal("refused", "precondition", "recovery association differs from the accepted request")
        return previous
    if existing is not None:
        original = existing.get("association")
        if original is not None and ((project_uuid is not None and project_uuid != original["project_uuid"])
                or (source_commit is not None and source_commit != original["revision"])):
            raise ContractRefusal("refused", "precondition", "recovery association differs from the committed permit")
        return None
    binding = creation.project_binding_of(store, prior_job_id)
    pin = creation.project_source_of(store, prior_job_id)
    if binding is not None:
        if project_uuid is not None and project_uuid != binding["project_uuid"]:
            raise ContractRefusal("refused", "precondition", "recovery project must equal the original Job project")
        project_uuid = binding["project_uuid"]
    if pin is not None:
        if source_commit is not None and source_commit != pin["revision"]:
            raise ContractRefusal("refused", "precondition", "recovery source must equal the retained source pin")
        source_commit = pin["revision"]
    if project_uuid is None or source_commit is None:
        if reserved:
            return None
        raise ContractRefusal("refused", "precondition", "new recovery Job requires explicit project UUID, source commit and installed host authority")
    ordinary_uuid(project_uuid, what="project UUID")
    validate = getattr(authorization, "recovery_association", None)
    if not callable(validate):
        raise request_acceptance.AdmissionPending("recovery project validation port is unavailable")
    selected = validate(project_uuid=project_uuid, source_commit=source_commit)
    if (selected["project_uuid"] != project_uuid or selected["revision"] != source_commit
            or selected["authority_uuid"] != store.authority_uuid
            or selected["instance_id"] != authorization.instance()["root"]):
        raise ContractRefusal("refused", "precondition", "recovery association belongs to another instance or source")
    project_reader = getattr(authorization, "work_project", None)
    if callable(project_reader):
        work_id = document["jobs"][0]["stages"][0]["work_id"]
        work_project = project_reader(work_id)
        if work_project is not None and work_project["project_uuid"] != project_uuid:
            message = "selected Work belongs to a different project"
            if reserved:
                message += "; incomplete admission reserved as " + document["jobs"][0]["job_id"] + "; run the same request again"
            raise ContractRefusal("refused", "precondition", message)
    value = dict(selected, request_id=operation_id, prior_job_id=prior_job_id, document=document, document_digest=digest(document),
                 work_route=getattr(authorization, "_route", None))
    if not persist:
        return value
    return store.transact(ASSOCIATION + ":" + operation_id, ASSOCIATION,
                          job_signature(ASSOCIATION, value), lambda connection: value)


def journal_association(store, connection, association):
    if association is not None:
        store.journal_within(connection, ASSOCIATION + ":" + association["request_id"], ASSOCIATION,
                             job_signature(ASSOCIATION, association), association)


def admit(store, authorization, *, operation_id, prior_job_id, document, work_id, continuation=None):
    from . import submission, request_acceptance
    signature = job_signature(submission._KIND, document)
    submission_id = document["submission_id"]
    job_id = document["jobs"][0]["job_id"]
    found, receipt = store.replay(submission.operation_id(submission_id), signature, kind=submission._KIND)
    if found:
        return dict(state="admitted", historical_submission=receipt)
    prior = bound(store, submission_id)
    if prior is not None:
        if prior["signature"] != signature:
            raise ContractRefusal("refused", "precondition", "recovery document differs from admission lineage")
        return prior
    lineage = root(store, prior_job_id)
    relation = None if continuation is None else dict(root=lineage, **continuation)
    association = association_of(store, operation_id) if relation is None else None
    permit_reader = getattr(authorization, "existing_admission_permit", None)
    existing = permit_reader(job_id) if callable(permit_reader) else None
    if relation is None and association is None and existing is None:
        observation = dict(state="held-association", request_id=operation_id, job_id=job_id,
                           submission_id=submission_id, reason=dict(code="missing-association"))
        store.transact(HOLD + ":" + digest(observation)[7:], HOLD, job_signature(HOLD, observation), lambda connection: observation)
        return observation
    if not callable(getattr(authorization, "admission_permit", None)):
        raise request_acceptance.AdmissionPending("recovery Authority admission port is unavailable")
    intent = dict(document=document, relation=relation)
    if association is not None:
        intent["association"] = association
    try:
        if existing is not None and (existing["work_id"] != work_id or existing["operation_id"] != "admission:" + operation_id):
            raise ContractRefusal("refused", "precondition", "recovery permit belongs to another reservation")
        permit = existing if existing is not None else authorization.admission_permit(operation_id="admission:" + operation_id,
            job_id=job_id, work_id=work_id, request_digest=digest(intent),
            association=association,
            continuation=None if relation is None else _Continuation(relation))
    except AdmissionHeld as held:
        observation = dict(state="held-drain", request_id=operation_id, job_id=job_id,
                           submission_id=submission_id, reason=dict(code=held.code, epoch=held.epoch))
        store.transact(HOLD + ":" + digest(observation)[7:], HOLD, job_signature(HOLD, observation), lambda connection: observation)
        return observation
    except Refusal as failure:
        raise ContractRefusal("refused", failure.code or "precondition",
            str(failure) + "; admission is incomplete under reservation " + job_id + "; run the same request again") from failure
    result = dict(signature=signature, permit=permit, root=lineage, submission_id=submission_id,
                  request_id=operation_id, job_id=job_id, state="admitted", association=association)
    snapshot = permit.get("project_binding") if association is not None else None
    if snapshot is None and relation is not None and lineage["project_binding"] is not None:
        snapshot = dict(lineage["project_binding"], job_id=job_id, work_id=work_id)
        # Coverage remains owned by the original elected nomination. This
        # successor snapshot is a project association, not another election.
        snapshot.pop("prerequisites", None)
        if lineage["project_source"] is not None:
            snapshot.update(lineage["project_source"])
    if snapshot is not None:
        from . import creation
        store.transact(creation.PROJECT_BIND_KIND + ":" + job_id, creation.PROJECT_BIND_KIND,
                       job_signature(creation.PROJECT_BIND_KIND, snapshot), lambda connection: snapshot)
    return store.transact(KIND + ":" + submission_id, KIND, job_signature(KIND, result), lambda connection: result)


def pending(store):
    """Pending recovery operations in original acceptance order, including CUT A."""
    from . import fresh_attempt, retained_recovery, same_job_recovery, publication_recovery
    items = {}
    for row in store._connection.execute("SELECT rowid, kind, result FROM operations WHERE state='committed' ORDER BY rowid"):
        if row["kind"] not in (ASSOCIATION, fresh_attempt.INTENT_KIND, retained_recovery.SUCCESSOR_INTENT_KIND, publication_recovery.INTENT_KIND):
            continue
        value = json.loads(row["result"])
        if row["kind"] == ASSOCIATION:
            operation = value["request_id"]
            document = value["document"]
            item = dict(operation_id=operation, prior_job_id=value["prior_job_id"],
                        job_id=document["jobs"][0]["job_id"], submission_id=document["submission_id"],
                        work_id=document["jobs"][0]["stages"][0]["work_id"])
        elif row["kind"] == fresh_attempt.INTENT_KIND:
            operation = fresh_attempt.admit_operation_id(value["job_id"])
            item = {key: value[key] for key in ("prior_job_id", "job_id", "submission_id", "work_id")}
            item["operation_id"] = operation
        elif row["kind"] == publication_recovery.INTENT_KIND:
            operation = publication_recovery.admit_operation_id(value["decision_id"])
            item = dict(operation_id=operation, decision_id=value["decision_id"], job_id=value["job_id"],
                        submission_id=value["submission_id"], recovery_kind="publication")
        else:
            if value.get("retired_job_id") is not None:
                continue
            operation = retained_recovery.admit_operation_id(value["decision_id"])
            item = dict(operation_id=operation, decision_id=value["decision_id"], job_id=value["job_id"], submission_id=value["submission_id"])
        if store.operation_record(operation) is not None or same_job_recovery.retired(store, item["job_id"]):
            continue
        if store._connection.execute("SELECT 1 FROM jobs WHERE job_id=?", (item["job_id"],)).fetchone() is not None:
            continue
        if operation.startswith(retained_recovery.SUCCESSOR_KIND + ":"):
            item["decision_id"] = operation[len(retained_recovery.SUCCESSOR_KIND) + 1:]
        items.setdefault(operation, dict(item, acceptance_sequence=row["rowid"]))
    return sorted(items.values(), key=lambda item: (item["acceptance_sequence"], item["operation_id"]))


def observe_hold(store, request, *, code, message):
    observation = dict(state="held-eligibility", request_id=request["operation_id"], job_id=request["job_id"],
                       submission_id=request["submission_id"], reason=dict(code=code, message=message))
    return store.transact(HOLD + ":" + digest(observation)[7:], HOLD, job_signature(HOLD, observation), lambda connection: observation)
