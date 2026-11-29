"""Authority-owned project catalog; no Job admission or worker session surface.

The trusted host authenticates the installed owner before minting _Owner. Python
bootstrap access is trusted, like Authority itself; a participant name or an
actor document supplied by a command is never an owner capability.
"""
from dataclasses import dataclass
import json
from uuid import UUID

from .errors import Refusal
from .identity import signature_of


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
    return core._store.get("SELECT name FROM sqlite_master WHERE type='table' AND name='catalog_project'") is not None


def teams(core):
    return core._store.all("SELECT * FROM catalog_team ORDER BY team_uuid") if _present(core) else []


def projects(core):
    return core._store.all("SELECT * FROM catalog_project ORDER BY project_uuid") if _present(core) else []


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
