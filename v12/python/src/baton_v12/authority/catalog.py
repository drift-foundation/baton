"""Authority-owned project catalog; no Job admission or worker session surface.

The trusted host authenticates the installed owner before minting _Owner. Python
bootstrap access is trusted, like Authority itself; a participant name or an
actor document supplied by a command is never an owner capability.
"""

from ..records import read_documents as read_rows
from dataclasses import dataclass
import json
from uuid import UUID

from .errors import Refusal
from .identity import check_opaque_id, signature_of


@dataclass(frozen=True)
class _Owner:
    authority_uuid: str
    participant: str
    principal: str
    uid: int
    sources: tuple[str, ...]


def _owner(core, owner):
    if type(owner) is not _Owner or owner.authority_uuid != core.authority_uuid:
        raise Refusal("project catalog mutation requires authenticated installed owner authority")
    return {"participant": owner.participant, "principal": owner.principal, "uid": owner.uid,
            "authority_uuid": owner.authority_uuid}


def _uuid(value):
    try:
        parsed = UUID(value) if type(value) is str else None
    except ValueError:
        parsed = None
    if parsed is None or parsed.version != 4 or str(parsed) != value:
        raise Refusal("catalog identity must be a canonical UUIDv4")
    return value


def _name(value):
    if type(value) is not str or not value.strip() or len(value) > 4096:
        raise Refusal("catalog display name must be nonblank text of at most 4096 characters")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise Refusal("catalog display name must be UTF-8 text") from None
    return value


def _present(core):
    # An old schema-7 read-only store has no catalog. Writable open adds these
    # independent tables; it changes no old columns, signatures or receipts.
    return read_rows(core._store._db, 'sqlite_master', columns=('name',), equal=(('type', 'table'), ('name', 'catalog_project'),)).fetchone() is not None


def teams(core):
    return read_rows(core._store._db, 'catalog_team', order=('team_uuid',)).fetchall() if _present(core) else []


def projects(core):
    return read_rows(core._store._db, 'catalog_project', order=('project_uuid',)).fetchall() if _present(core) else []


def project(core, project_uuid):
    _uuid(project_uuid)
    def read():
        row = core._store.get("SELECT * FROM catalog_project WHERE project_uuid=?", project_uuid) if _present(core) else None
        if row is None:
            raise Refusal("unknown catalog project UUID")
        events = core._store.all("SELECT receipt FROM catalog_event WHERE project_uuid=? ORDER BY sequence", project_uuid)
        return dict(row, history=[json.loads(event["receipt"]) for event in events])
    return core._store.read_snapshot(read)


def register_team(core, owner, team_uuid, display_name, operation_id):
    actor = _owner(core, owner)
    _uuid(team_uuid)
    _name(display_name)
    at = core._now()
    operands = dict(team_uuid=team_uuid, display_name=display_name, actor=actor)
    def act():
        if core._store.get("SELECT team_uuid FROM catalog_team WHERE team_uuid=?", team_uuid):
            raise Refusal("catalog team UUID already registered")
        receipt = dict(operands, operation_id=operation_id, kind="team-register", at=at)
        core._store.run("INSERT INTO catalog_team VALUES (?, ?, ?)", team_uuid, display_name, operation_id)
        return receipt
    return core._store.replay(operation_id, signature_of("catalog-team-register", operands), act, at=at)


def register_project(core, owner, project_uuid, display_name, team_uuid, source, operation_id):
    actor = _owner(core, owner)
    _uuid(project_uuid)
    _uuid(team_uuid)
    _name(display_name)
    if type(source) is not str:
        raise Refusal("project source must explicitly name an allowed installed source")
    at = core._now()
    operands = dict(project_uuid=project_uuid, display_name=display_name, team_uuid=team_uuid, source=source, actor=actor)
    def act():
        if source not in owner.sources:
            raise Refusal("project source must explicitly name an allowed installed source")
        if not core._store.get("SELECT team_uuid FROM catalog_team WHERE team_uuid=?", team_uuid):
            raise Refusal("unknown registered owning team")
        if core._store.get("SELECT project_uuid FROM catalog_project WHERE project_uuid=?", project_uuid):
            raise Refusal("catalog project UUID already registered")
        receipt = dict(operands, operation_id=operation_id, kind="project-register", at=at)
        core._store.run("INSERT INTO catalog_project VALUES (?, ?, ?, ?, ?)", project_uuid, display_name, team_uuid, source, operation_id)
        _event(core, project_uuid, operation_id, receipt)
        return receipt
    return core._store.replay(operation_id, signature_of("catalog-project-register", operands), act, at=at)


def rename_project(core, owner, project_uuid, display_name, operation_id):
    actor = _owner(core, owner)
    _uuid(project_uuid)
    _name(display_name)
    at = core._now()
    operands = dict(project_uuid=project_uuid, display_name=display_name, actor=actor)
    def act():
        row = core._store.get("SELECT * FROM catalog_project WHERE project_uuid=?", project_uuid)
        if row is None:
            raise Refusal("unknown catalog project UUID")
        receipt = dict(operands, previous_name=row["display_name"], operation_id=operation_id, kind="project-rename", at=at)
        core._store.run("UPDATE catalog_project SET display_name=? WHERE project_uuid=?", display_name, project_uuid)
        _event(core, project_uuid, operation_id, receipt)
        return receipt
    return core._store.replay(operation_id, signature_of("catalog-project-rename", operands), act, at=at)


def _event(core, project_uuid, operation_id, receipt):
    core._store.run("INSERT INTO catalog_event(project_uuid, operation_id, receipt) VALUES (?, ?, ?)",
                    project_uuid, operation_id, json.dumps(receipt, sort_keys=True))


def work_project(core, work_id):
    # 08B: through `read_rows`, so the detached status snapshot (`read_snapshot`) answers it too.
    if read_rows(core._store._db, 'sqlite_master', columns=('name',), equal=(('type', 'table'), ('name', 'work_project'),)).fetchone() is None:
        return None
    row = read_rows(core._store._db, 'work_project', columns=('receipt',), equal=(('work_id', work_id),)).fetchone()
    if row is not None:
        return json.loads(row["receipt"])
    from .capture import work_capture
    return work_capture(core, work_id)


def select_project(core, owner, project_uuid, source):
    _owner(core, owner)
    row = project(core, project_uuid)
    if source not in owner.sources or row["source"] != source:
        raise Refusal("selected project is incompatible with the installed Job source")
    if not core._store.get("SELECT team_uuid FROM catalog_team WHERE team_uuid=?", row["team_uuid"]):
        raise Refusal("selected project has no registered owning team")
    return row


def create_project_work(core, owner, *, project_uuid, source, job_id, work_id,
                        request_digest, route, contract, labels, operation_id, instance_id=None):
    actor = _owner(core, owner)
    _uuid(job_id)
    _uuid(project_uuid)
    check_opaque_id(operation_id, "a project Work creation operation")
    binding_operation = operation_id + ":project"
    operands = dict(project_uuid=project_uuid, source=source, job_id=job_id,
                    work_id=work_id, request_digest=request_digest, route=route,
                    contract=contract, labels=list(labels), actor=actor)
    at = core._now()

    # An already committed pre-drain operation retains its original signature.
    # Only exact historical operands replay; new requests always bind the instance.
    historical = core._store.operation_row(binding_operation)
    if historical is not None and historical["signature"] == signature_of("project-work-create", operands):
        return core._store.replay(binding_operation, signature_of("project-work-create", operands),
                                  lambda: (_ for _ in ()).throw(Refusal("historical admission is not committed")), at=at)
    if instance_id is not None:
        operands["instance_id"] = instance_id

    def act():
        # Selection, Work minting and association share the Authority transaction.
        selected = select_project(core, owner, project_uuid, source)
        from .drain import permit
        permit(core, instance_id=instance_id, job_id=job_id, request_digest=request_digest,
               operation_id=binding_operation, work_id=work_id)
        if core.work_creation(work_id) is not None:
            raise Refusal("project creation cannot adopt an existing unbound Job")
        core.create_work(work_id, route, contract=contract, labels=labels,
                         operation_id=operation_id)
        receipt = dict(schema="baton.v12.project-job-binding/1", authority_uuid=core.authority_uuid,
                       work_id=work_id, job_id=job_id, project_uuid=project_uuid,
                       team_uuid=selected["team_uuid"], source=source,
                       project_name=selected["display_name"],
                       catalog_revision=selected["history"][-1]["operation_id"],
                       request_digest=request_digest, operation_id=binding_operation,
                       actor=actor, at=at)
        core._store.run("INSERT INTO work_project VALUES (?, ?, ?, ?)", work_id, job_id,
                        project_uuid, json.dumps(receipt, sort_keys=True))
        return receipt

    return core._store.replay(binding_operation, signature_of("project-work-create", operands), act, at=at)
