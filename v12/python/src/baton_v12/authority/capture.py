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


def loaded_by(core, work_id):
    """096: the `job load` (its request id) that recorded this Work, from its immutable capture receipt, or None.
    THE one reading of the Authority's load record; every Job loaded since 06C carries it, so nothing is repaired."""
    return (captured_receipt(core, work_id) or {}).get('load_request_id')


# 096: the label the schedule's prefix refusal has always carried (`tools.job_task.manifest_on_work` names the
# Job's manifest with it), so a never-recorded Work is refused with exactly the words it was before.
JOB_WORK_MANIFEST = "a Job's input manifest on its own Work"


def reference_label(what):
    """The label of `what`'s Work reference, as the manifest composite spelled it."""
    return what + ' Work reference'


def relate_own_work(authority_uuid, work_id, what, loaded):
    """096: THE relation of a Work id to its Authority, for any caller that can reach the Authority's load record.

    A Work is the Authority's own when its id carries the Authority's prefix (`contracts.check_work_ref`, the one
    prefix rule) or when the Authority's own load record holds it: `job load` keeps a Job's full ID, so a loaded
    Job keeps another Authority's prefix. `loaded(work_id)` reads that record (`loaded_by`) and is asked only for a
    foreign prefix, so a caller whose id carries the prefix opens nothing. Any other foreign-prefixed id -- one the
    Authority never recorded -- is refused with the prefix rule's own words. The pure manifest layer cannot see
    the load record, so it no longer relates the two (`contracts.manifest.check_manifest_structure`)."""
    from ..contracts import ContractRefusal, check_work_ref
    try:
        check_work_ref(dict(authority_uuid=authority_uuid, work_id=work_id), what)
    except ContractRefusal as refused:
        if loaded(work_id) is None:
            raise Refusal(refused.message) from None
    return work_id


def check_own_work(core, work_id, what=reference_label(JOB_WORK_MANIFEST)):
    """096: `relate_own_work` inside the Authority."""
    return relate_own_work(core.authority_uuid, work_id, what, lambda work: loaded_by(core, work))


def capture_work(core, owner, *, project_uuid, source, display_name, objective,
                 operation_id, labels=()):
    actor = _owner(core, owner)
    _uuid(operation_id)
    operands = checked(core, owner, project_uuid=project_uuid, source=source, display_name=display_name,
                       objective=objective, labels=labels)
    at = core._now()

    def act():
        # The operation UUID supplies a stable native identity without a Job ID.
        work_id = f'{core.authority_uuid[:8]}-W{UUID(operation_id).int}'
        return record(core, owner, work_id=work_id, operation_id=operation_id, at=at, **operands)

    return core._store.replay(operation_id, signature_of('work-capture', dict(operands, actor=actor)), act, at=at)


def checked(core, owner, *, project_uuid, source, display_name, objective, labels=(), carried=False):
    """A capture's operands, checked before any transaction; labels canonical. `carried` (06C load):
    an exported Job keeps its objective as recorded, even one past `MAX_STATEMENT` from before 08B;
    scheduling it refuses until `job revise` shortens it."""
    _owner(core, owner)
    _uuid(project_uuid)
    _name(display_name)
    check_text(source, 'capture source')
    check_objective(objective, 'capture objective', bounded=not carried)
    return dict(project_uuid=project_uuid, source=source, display_name=display_name,
                objective=objective, labels=list(canonical_label_set(labels)))


def check_objective(objective, what, *, bounded=True):
    """08B: a Job objective is nonblank durable text of at most `templates.MAX_STATEMENT` characters --
    the bound its scheduled request's statement holds, so a captured or revised Job always schedules."""
    from ..job_manager.templates import MAX_STATEMENT, statement_over
    check_text(objective, what)
    if not objective.strip():
        raise Refusal(what + ' must be nonblank')
    if bounded and len(objective) > MAX_STATEMENT:
        raise Refusal(statement_over(len(objective), what='a Job objective'))
    return objective


def record(core, owner, *, work_id, project_uuid, source, display_name, objective, labels, operation_id, at,
           display_id=None, load_request_id=None):
    """Capture one parked Work under `work_id`, inside the caller's transaction.
    06C `job load`: `display_id` keeps a loaded Job's three-character ID, and the
    receipt names the load (`load_request_id`) that recorded it."""
    actor = _owner(core, owner)
    selected = select_project(core, owner, project_uuid, source)
    if core.work_creation(work_id) is not None:
        raise Refusal('capture cannot adopt an existing Job')
    created = core.create_work(work_id, 'parked', contract=V12, phase='parked',
                               labels=labels, operation_id=operation_id + ':work', display_id=display_id)
    # The compact operator-facing Work ID is part of the capture answer:
    # it is what the operator writes down. Historical receipts without the
    # member keep their bytes; readers use the projection either way.
    receipt = dict(schema='baton.v12.work-capture/1', authority_uuid=core.authority_uuid,
                   work_id=work_id, display_id=created['display_id'],
                   project_uuid=project_uuid, source=source,
                   team_uuid=selected['team_uuid'], project_name=selected['display_name'],
                   catalog_revision=selected['history'][-1]['operation_id'],
                   display_name=display_name, objective=objective, objective_revision=1,
                   labels=list(labels), operation_id=operation_id, actor=actor, at=at,
                   **({'load_request_id': load_request_id} if load_request_id is not None else {}))
    core._store.run('INSERT INTO work_capture VALUES (?, ?, ?, ?)', work_id,
                    project_uuid, operation_id, json.dumps(receipt, sort_keys=True))
    return receipt
