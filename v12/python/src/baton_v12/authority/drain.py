"""Instance admission permits: durable submission lineage receipts.

The permit is committed in the same Authority transaction as Work creation or
nomination. Admission is the API's role and commits whether the Scheduler is
serving, draining or stopped (owner ruling for 00W); the drain epoch lives in
the Job store and gates only first dispatch. Replay of a committed admission
returns its original receipt.
"""

from ..records import read_documents as read_rows
import json

from .catalog import _owner
from .errors import Refusal
from .identity import check_text, signature_of


def permit(core, *, instance_id, job_id, request_digest, operation_id, work_id, association=None, project_binding=None):
    """Called only inside the admission owner's committing transaction."""
    check_text(instance_id, "instance identity")
    operands = dict(instance_id=instance_id, job_id=job_id, request_digest=request_digest,
                    operation_id=operation_id, work_id=work_id)
    if association is not None:
        operands["association"] = association
        operands["project_binding"] = project_binding
    prior = core._store.get("SELECT receipt FROM admission_permits WHERE job_id=?", job_id)
    if prior is not None:
        receipt = json.loads(prior["receipt"])
        if any(receipt[k] != v for k, v in operands.items()):
            raise Refusal("Job admission permit belongs to different operands")
        return receipt
    receipt = dict(schema="baton.v12.job-admission-permit/1", authority_uuid=core.authority_uuid, at=core._now(), **operands)
    core._store.run("INSERT INTO admission_permits VALUES (?, ?, ?)", job_id, instance_id, json.dumps(receipt, sort_keys=True))
    return receipt


def permits(core, instance_id):
    check_text(instance_id, "instance identity")
    return [json.loads(row["receipt"]) for row in read_rows(core._store._db, 'admission_permits', columns=('receipt',), equal=(('instance_id', instance_id),), order=('rowid',)).fetchall()]


class _Continuation:
    """Capability produced only by the recovery owner after journal validation."""
    def __init__(self, relation):
        self.relation = relation


def recovery_permit(core, *, instance_id, job_id, work_id, operation_id, request_digest, continuation=None, association=None, owner=None, work_creation=None):
    if continuation is not None and type(continuation) is not _Continuation:
        raise Refusal("continuation requires validated recovery-owner lineage")
    relation = continuation.relation if continuation is not None else None
    operands = dict(instance_id=instance_id, job_id=job_id, work_id=work_id,
                    operation_id=operation_id, request_digest=request_digest, continuation=relation)
    if association is not None:
        operands["association"] = association
    if work_creation is not None:
        operands["work_creation"] = work_creation
    def act():
        if relation is None:
            from .catalog import select_project, work_project
            if association is None:
                raise Refusal("new recovery admission requires a project/source association")
            if association["authority_uuid"] != core.authority_uuid or association["instance_id"] != instance_id:
                raise Refusal("recovery association belongs to another instance")
            selected = select_project(core, owner, association["project_uuid"], association["source"])
            binding = dict(schema="baton.v12.project-job-binding/1", authority_uuid=core.authority_uuid,
                           job_id=job_id, work_id=work_id, project_uuid=association["project_uuid"],
                           source=association["source"], revision=association["revision"],
                           team_uuid=selected["team_uuid"], project_name=selected["display_name"],
                           catalog_revision=selected["history"][-1]["operation_id"], request_digest=request_digest,
                           operation_id=operation_id, actor=_owner(core, owner), at=core._now())
            existing_work = core.work_creation(work_id)
            existing_project = work_project(core, work_id) if existing_work is not None else None
            if existing_project is not None and existing_project["project_uuid"] != association["project_uuid"]:
                raise Refusal("selected Work belongs to a different project")
            if existing_work is None and work_creation is None:
                raise Refusal("recovery requires an existing Work or explicit selected Work creation")
            receipt = permit(core, instance_id=instance_id, job_id=job_id, work_id=work_id,
                          operation_id=operation_id, request_digest=request_digest,
                          association=association, project_binding=binding)
            if existing_work is None:
                core.create_work(work_id, work_creation["route"], contract=work_creation["contract"],
                                 operation_id=work_creation["operation_id"])
                core._store.run("INSERT INTO work_project VALUES (?, ?, ?, ?)", work_id, job_id,
                                association["project_uuid"], json.dumps(binding, sort_keys=True))
            return receipt
        prior = core._store.get("SELECT receipt FROM admission_permits WHERE job_id=?", job_id)
        if prior is not None:
            held = json.loads(prior["receipt"])
            if any(held.get(k) != v for k, v in operands.items()):
                raise Refusal("successor admission belongs to different recovery lineage")
            return held
        receipt = dict(schema="baton.v12.continuation-permit/1", authority_uuid=core.authority_uuid,
                       at=core._now(), **operands)
        core._store.run("INSERT INTO admission_permits VALUES (?, ?, ?)", job_id, instance_id, json.dumps(receipt, sort_keys=True))
        return receipt
    return core._store.replay(operation_id, signature_of("recovery-admission", operands), act, at=core._now())
