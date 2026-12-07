"""Durable intake, independent of permission to admit or execute a Job.

The immutable request and its original acceptance live in the Job journal.
Eligibility observations are separate journal entries. No retry changes the
request, its sequence, its source pin, or an attempt counter.
"""
import json

from ..contracts import ContractRefusal, digest
from .store import job_signature

ACCEPT = "admission.request-accepted"
STATUS = "admission.request-status"
BIND = "admission.document-bound"


def _refuse(message):
    raise ContractRefusal("refused", "precondition", message)


def _result(store, operation):
    record = store.operation_record(operation)
    if record is None or record["state"] != "committed":
        return None
    value = record["result"]
    return json.loads(value) if isinstance(value, str) else value


def accept(store, *, request_id, instance_id, project_uuid, source, source_commit, workflow, scope, intent):
    from .creation import ordinary_uuid
    from ..source_profiles.checkout import check_declared_base, ProfileRefusal
    from ..worker_manager.boundaries import text
    ordinary_uuid(request_id, what="request identity")
    ordinary_uuid(project_uuid, what="explicit project UUID")
    for value, label in ((instance_id, "instance"), (source, "source"), (workflow, "workflow")):
        text(value, label)
    try:
        check_declared_base(source_commit)
    except ProfileRefusal as exc:
        _refuse("request requires an exact source commit: " + str(exc))
    operands = dict(request_id=request_id, instance_id=instance_id, authority_uuid=store.authority_uuid,
                    project_uuid=project_uuid, source=source, source_commit=source_commit,
                    workflow=workflow, scope=scope, intent=intent, intent_digest=digest(intent))
    def perform(connection):
        sequence = connection.execute("SELECT COALESCE(MAX(rowid),0)+1 FROM operations").fetchone()[0]
        return dict(schema="baton.v12.request-accepted/1", sequence=sequence, accepted_at=store._now(), **operands)
    return store.transact(ACCEPT + ":" + request_id, ACCEPT, job_signature(ACCEPT, operands), perform)


def observation(store, request_id, state, *, reason=None, admission=None):
    if state not in ("accepted", "held-drain", "held-eligibility", "admitting", "admitted", "withdrawn", "refused"):
        _refuse("unknown request state")
    operands = dict(request_id=request_id, state=state, reason=reason, admission=admission)
    def perform(connection):
        current = status(store, request_id)
        if current is None:
            _refuse("unknown acceptance request")
        if current["state"] in ("admitted", "withdrawn", "refused"):
            _refuse("request is already " + current["state"])
        return dict(operands, observed_at=store._now())
    return store.transact(STATUS + ":" + digest(operands)[7:], STATUS, job_signature(STATUS, operands), perform)


def status(store, request_id):
    acceptance = _result(store, ACCEPT + ":" + request_id)
    if acceptance is None:
        return None
    row = store._connection.execute("SELECT result FROM operations WHERE kind=? AND state='committed' AND json_extract(result,'$.request_id')=? ORDER BY rowid DESC LIMIT 1", (STATUS, request_id)).fetchone()
    current = json.loads(row[0]) if row else dict(state="accepted", reason=None, admission=None)
    reserved = store.operation_record("admission.document-reserved:" + request_id)
    if reserved is not None and reserved["state"] == "refused":
        current = dict(state="refused", reason=json.loads(reserved["refusal"]), admission=None)
    return dict(current, request_id=request_id, acceptance=acceptance)


def pending(store):
    requests = [json.loads(row[0]) for row in store._connection.execute("SELECT result FROM operations WHERE kind=? AND state='committed' ORDER BY rowid, json_extract(result,'$.request_id')", (ACCEPT,))]
    return [current for item in requests if (current := status(store, item["request_id"]))["state"] not in ("admitted", "withdrawn", "refused")]


def document_binding(store, submission_id):
    return _result(store, BIND + ":" + submission_id)


def submit_document(store, document, *, request_id, project_uuid, source_commit, project_admission, ownership, publish=True):
    """One host-authenticated request and one permit for an unchanged document.

    Member identities and stage Works belong to the document. The Authority
    admission Work belongs to the request, and never adopts a member Work.
    """
    from . import creation, documents, submission
    from ..authority.errors import Refusal
    owned = documents.owned_submission(document)
    if owned["schema"] == documents.RESEARCH_SUBMISSION_SCHEMA:
        _refuse("research submissions require a MANUAL phase selection")
    signature = job_signature(submission._KIND, owned)
    found, result = store.replay(submission.operation_id(owned["submission_id"]), signature, kind=submission._KIND)
    if found:
        return result
    if project_admission is None or ownership is None:
        _refuse("new document submission requires request UUID, explicit project UUID, source commit and installed host authority")
    project_admission.validate(project_uuid)
    source = project_admission.nomination_source(source_commit)
    if source["project_uuid"] != project_uuid:
        _refuse("source pin belongs to a different selected project")
    identity = ownership.instance()
    if project_admission.instance_id != identity["root"] or project_admission.authority.authority_uuid != store.authority_uuid:
        _refuse("document admission owners belong to different instances")
    receipt = accept(store, request_id=request_id, instance_id=identity["root"], project_uuid=project_uuid,
                     source=source["source"], source_commit=source_commit, workflow=owned["schema"],
                     scope=dict(tests=[job["test_scope"] for job in owned["jobs"]], route=project_admission.authorization._route), intent=owned)
    with ownership.held(), ownership.invocation(request_id):
        current = status(store, request_id)
        if current["state"] == "refused":
            reason = current["reason"]
            raise ContractRefusal(reason["category"], reason["code"], reason["message"], durable=True)
        if current["state"] == "withdrawn":
            _refuse("request was withdrawn")
        found, result = store.replay(submission.operation_id(owned["submission_id"]), signature, kind=submission._KIND)
        if found:
            return result
        # Reserve both document and member identities before the cross-store
        # permit. All downstream writers recheck this journal in their lock.
        reservation_kind = "admission.document-reserved"
        operands = dict(request_id=request_id, submission_id=owned["submission_id"], signature=signature,
                        job_ids=[job["job_id"] for job in owned["jobs"]])
        def reserve(connection):
            submission.validate_available(store, connection, owned, signature)
            for row in connection.execute("SELECT result FROM operations WHERE kind=? AND state='committed'", (reservation_kind,)):
                prior = json.loads(row[0])
                if (prior["submission_id"] == owned["submission_id"] or set(prior["job_ids"]) & set(operands["job_ids"])) and prior["request_id"] != request_id:
                    _refuse("document or member identity belongs to another acceptance request")
            return operands
        try:
            store.transact(reservation_kind + ":" + request_id, reservation_kind, job_signature(reservation_kind, operands), reserve)
        except ContractRefusal as exc:
            if status(store, request_id)["state"] != "refused":
                observation(store, request_id, "refused", reason=dict(category=exc.category, code=exc.code, message=str(exc)))
            raise
        bound = document_binding(store, owned["submission_id"])
        if bound is None:
            try:
                binding = project_admission.bind(dict(job_id=request_id, project_uuid=project_uuid,
                    work_id=creation.generated_work_id(store.authority_uuid, request_id), request_digest=signature))
            except (ContractRefusal, Refusal) as exc:
                if exc.code != "held-drain":
                    raise
                observation(store, request_id, "held-drain", reason=dict(code="held-drain", message=str(exc)))
                return status(store, request_id)
            permits = project_admission.authority.admission_permits(identity["root"])
            permit = next((item for item in permits if item["job_id"] == request_id), None)
            if permit is None or permit["request_digest"] != signature:
                _refuse("document admission permit is missing or inconsistent")
            bound = dict(request_id=request_id, submission_id=owned["submission_id"], signature=signature,
                         acceptance=receipt, binding=binding, permit=permit)
            store.transact(BIND + ":" + owned["submission_id"], BIND, job_signature(BIND, operands), lambda connection: bound)
        if bound["request_id"] != request_id or bound["signature"] != signature:
            _refuse("document belongs to another admission request")
        if not publish:
            return bound
        result = submission.submit(store, owned)
        observation(store, request_id, "admitted", admission=bound)
        return result


MANUAL_WORKFLOW = "baton.v12.manual-container/1"
MANUAL_BIND = "admission.manual-bound"


class AdmissionPending(ContractRefusal):
    """An unstarted continuation hold; never a phase settlement."""
    def __init__(self, message):
        super().__init__("refused", "precondition", message)


def manual_binding(store, job_id):
    bound = _result(store, MANUAL_BIND + ":" + job_id)
    if bound is not None:
        return bound
    row = store._connection.execute("SELECT receipt FROM admission_legacy_roots WHERE job_id=? AND kind='manual.create'", (job_id,)).fetchone()
    return None if row is None else dict(job_id=job_id, legacy_receipt=json.loads(row[0]), binding=None)


def require_manual_lineage(store, execution):
    from . import manual, admission_drain
    if admission_drain.execution_state(store)["open"] is not None:
        raise AdmissionPending("MANUAL dispatch held by execution stop")
    phase = manual.phase_for_execution(store, execution)
    if phase is None or manual_binding(store, phase["job_id"]) is None:
        raise AdmissionPending("MANUAL root admission lineage is missing; reconcile before dispatch")


def create_manual(store, job_id, document, *, request_id, project_uuid, source_commit, project_admission, ownership):
    from . import creation, manual
    from ..authority.errors import Refusal
    doc = manual.create_document(job_id, document, now=store._now())
    signature = job_signature("manual.create", dict(job_id=job_id, document=doc))
    operation = "manual.create:" + digest(dict(job_id=job_id))[7:]
    found, result = store.replay(operation, signature, kind="manual.create")
    if found:
        return result
    project_admission.validate(project_uuid)
    source = project_admission.nomination_source(source_commit)
    identity = ownership.instance()
    if source["project_uuid"] != project_uuid or project_admission.instance_id != identity["root"] or project_admission.authority.authority_uuid != store.authority_uuid:
        _refuse("MANUAL admission association differs from the selected project or instance")
    receipt = accept(store, request_id=request_id, instance_id=identity["root"], project_uuid=project_uuid,
                     source=source["source"], source_commit=source_commit, workflow=MANUAL_WORKFLOW,
                     scope=dict(work=doc["scope"], route=project_admission.authorization._route), intent=dict(job_id=job_id, **doc))
    with ownership.held(), ownership.invocation(request_id):
        current = status(store, request_id)
        if current["state"] == "refused":
            reason = current["reason"]
            raise ContractRefusal(reason["category"], reason["code"], reason["message"], durable=True)
        if current["state"] == "withdrawn":
            _refuse("request was withdrawn")
        kind = "admission.manual-reserved"
        operands = dict(request_id=request_id, job_id=job_id, signature=signature)
        def reserve(connection):
            manual._require_available(connection, job_id)
            for row in connection.execute("SELECT result FROM operations WHERE kind=? AND state='committed'", (kind,)):
                prior = json.loads(row[0])
                if prior["job_id"] == job_id and prior["request_id"] != request_id:
                    _refuse("MANUAL identity belongs to another acceptance request")
            return operands
        try:
            store.transact(kind + ":" + job_id, kind, job_signature(kind, operands), reserve)
        except ContractRefusal as exc:
            observation(store, request_id, "refused", reason=dict(category=exc.category, code=exc.code, message=str(exc)))
            raise
        bound = manual_binding(store, job_id)
        if bound is None:
            try:
                binding = project_admission.bind(dict(job_id=request_id, project_uuid=project_uuid,
                    work_id=creation.generated_work_id(store.authority_uuid, request_id), request_digest=signature))
            except (ContractRefusal, Refusal) as exc:
                if exc.code != "held-drain":
                    raise
                observation(store, request_id, "held-drain", reason=dict(code="held-drain", message=str(exc)))
                return status(store, request_id)
            permit = next((item for item in project_admission.authority.admission_permits(identity["root"]) if item["job_id"] == request_id), None)
            if permit is None or permit["request_digest"] != signature:
                _refuse("MANUAL admission permit is missing or inconsistent")
            bound = dict(operands, acceptance=receipt, binding=binding, permit=permit)
            store.transact(MANUAL_BIND + ":" + job_id, MANUAL_BIND, job_signature(MANUAL_BIND, operands), lambda connection: bound)
        if bound["request_id"] != request_id or bound["signature"] != signature:
            _refuse("MANUAL identity belongs to another acceptance request")
        result = manual.create(store, job_id, doc)
        observation(store, request_id, "admitted", admission=bound)
        return result
