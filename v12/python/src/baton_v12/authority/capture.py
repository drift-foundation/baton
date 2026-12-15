"""Owner capture of parked Work, wholly within Authority transaction ownership."""

from ..records import read_documents as read_rows
import json
from uuid import UUID

from .catalog import _name, _owner, _uuid, select_project
from .errors import Refusal
from .identity import V12, check_text, check_work_id, signature_of
from .labels import canonical_label_set


def work_capture(core, work_id):
    """The capture receipt at its CURRENT objective revision (Job 015), or None
    for an uncaptured/historical Work. Unrevised: the stored bytes exactly."""
    from .objective_revision import current
    return current(core, captured_receipt(core, work_id))


def captured_receipt(core, work_id):
    """The immutable capture receipt itself (objective revision 1)."""
    check_work_id(work_id)
    if read_rows(core._store._db, 'sqlite_master', columns=('name',), equal=(('type', 'table'), ('name', 'work_capture'),)).fetchone() is None:
        return None
    row = read_rows(core._store._db, 'work_capture', columns=('receipt',), equal=(('work_id', work_id),)).fetchone()
    return None if row is None else json.loads(row['receipt'])


def capture_work(core, owner, *, project_uuid, source, display_name, objective,
                 operation_id, labels=()):
    actor = _owner(core, owner)
    _uuid(operation_id)
    _uuid(project_uuid)
    _name(display_name)
    check_text(source, 'capture source')
    check_text(objective, 'capture objective')
    if not objective.strip():
        raise Refusal('capture objective must be nonblank')
    wanted = canonical_label_set(labels)
    operands = dict(project_uuid=project_uuid, source=source, display_name=display_name,
                    objective=objective, labels=list(wanted), actor=actor)
    at = core._now()

    def act():
        selected = select_project(core, owner, project_uuid, source)
        # The operation UUID supplies a stable native identity without a Job ID.
        work_id = f'{core.authority_uuid[:8]}-W{UUID(operation_id).int}'
        if core.work_creation(work_id) is not None:
            raise Refusal('capture cannot adopt an existing Work')
        created = core.create_work(work_id, 'parked', contract=V12, phase='parked',
                                   labels=wanted, operation_id=operation_id + ':work')
        # The compact operator-facing Work ID is part of the capture answer:
        # it is what the operator writes down. Historical receipts without the
        # member keep their bytes; readers use the projection either way.
        receipt = dict(schema='baton.v12.work-capture/1', authority_uuid=core.authority_uuid,
                       work_id=work_id, display_id=created['display_id'],
                       project_uuid=project_uuid, source=source,
                       team_uuid=selected['team_uuid'], project_name=selected['display_name'],
                       catalog_revision=selected['history'][-1]['operation_id'],
                       display_name=display_name, objective=objective, objective_revision=1,
                       labels=list(wanted), operation_id=operation_id, actor=actor, at=at)
        core._store.run('INSERT INTO work_capture VALUES (?, ?, ?, ?)', work_id,
                        project_uuid, operation_id, json.dumps(receipt, sort_keys=True))
        return receipt

    return core._store.replay(operation_id, signature_of('work-capture', operands), act, at=at)
