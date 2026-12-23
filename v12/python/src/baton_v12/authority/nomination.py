"""Owner-selected first Job on captured Work. No Job-store or runtime effects."""

from ..records import read_documents as read_rows
import json
import hashlib
from .catalog import _owner, _uuid, select_project
from .capture import check_own_work, work_capture
from .errors import Refusal
from .identity import V12, check_work_id, check_text, signature_of


def work_selection(core, work_id):
    check_work_id(work_id)
    if read_rows(core._store._db, 'sqlite_master', columns=('name',), equal=(('type', 'table'), ('name', 'work_job_selection'),)).fetchone() is None:
        return None
    row = read_rows(core._store._db, 'work_job_selection', columns=('receipt', 'activation'), equal=(('work_id', work_id),)).fetchone()
    if row is None:
        return None
    return dict(state='activated' if row['activation'] else 'reserved',
                selection=json.loads(row['receipt']), activation=json.loads(row['activation']) if row['activation'] else None)


def _eligible(core, work_id, phase):
    work = core._work(work_id)
    if (work['status'] != 'open' or work['phase'] != phase or work['handler'] is not None
            or work['live_generation'] is not None or work['gate'] is not None or work['contract'] != V12):
        raise Refusal('nomination requires open unclaimed ungated native Job in phase ' + phase)
    return work


def reserve_work_job(core, owner, *, capture, source, job_id, request_digest, route, producers, instance_id=None):
    actor = _owner(core, owner)
    _uuid(job_id)
    check_text(request_digest, 'nomination intent digest')
    check_text(route, 'nomination route')
    if type(capture) is not dict or capture.get('authority_uuid') != core.authority_uuid:
        raise Refusal('nomination capture belongs to another Authority')
    work_id = capture.get('work_id')
    check_work_id(work_id)
    # 096: the schedule is where a Work id meets this Authority, so the prefix relation is decided here: a Job
    # loaded with another Authority's prefix is this one's by its load record; a never-recorded one refuses.
    check_own_work(core, work_id)
    operation = 'work-job-select:' + job_id
    if not isinstance(producers, (tuple, list)) or not producers:
        raise Refusal('nomination requires configured implementation participants')
    operands = dict(capture=capture, source=source, job_id=job_id, request_digest=request_digest,
                    route=route, producers=list(producers), actor=actor)
    at = core._now()
    # An already committed pre-drain operation retains its original signature.
    # Only exact historical operands replay; new requests always bind the instance.
    historical = core._store.operation_row(operation)
    if historical is not None and historical["signature"] == signature_of("work-job-select", operands):
        return core._store.replay(operation, signature_of("work-job-select", operands),
                                  lambda: (_ for _ in ()).throw(Refusal("historical admission is not committed")), at=at)
    if instance_id is not None:
        operands["instance_id"] = instance_id
    def act():
        current = work_capture(core, work_id)
        if current != capture:
            from .objective_revision import stale_nomination
            raise Refusal(stale_nomination(capture, current))
        selected = select_project(core, owner, capture['project_uuid'], source)
        winner = work_selection(core, work_id)
        if winner is not None:
            raise Refusal('Job already selected by Run ' + winner['selection']['job_id'])
        _eligible(core, work_id, 'parked')
        from .drain import permit
        permit(core, instance_id=instance_id, job_id=job_id, request_digest=request_digest,
               operation_id=operation, work_id=work_id)
        if not producers or not any(core.authorize(p, route=route, scope=core._work(work_id)["scope"]) for p in producers):
            raise Refusal('nomination route has no configured implementation worker')
        receipt = dict(schema='baton.v12.project-work-job-binding/1', authority_uuid=core.authority_uuid,
                       work_id=work_id, job_id=job_id, project_uuid=capture['project_uuid'],
                       team_uuid=capture['team_uuid'], source=source, project_name=selected['display_name'],
                       catalog_revision=selected['history'][-1]['operation_id'],
                       capture_operation=capture['operation_id'], objective_revision=capture['objective_revision'],
                       objective=capture['objective'], capture_digest=_capture_digest(capture),
                       selection_epoch=1, request_digest=request_digest, operation_id=operation,
                       route=route, actor=actor, at=at)
        from .prerequisites import graph
        receipt['prerequisites'] = dict(schema='baton.v12.work-ordering/1', revision=graph(core, work_id)['revision'])
        core._store.run('INSERT INTO work_job_selection VALUES (?, ?, ?, NULL)', work_id, job_id, json.dumps(receipt, sort_keys=True))
        from . import run_selection
        run_selection.insert_entry(core._store._db, dict(work_id=work_id, revision=1, job_id=job_id,
            predecessor=None, operation_id=operation, operands_digest=run_selection.digest_bytes(signature_of('work-job-select', operands)),
            receipt_store='authority', receipt=json.dumps(receipt, sort_keys=True), disposition='reserved'))
        core._store.run('INSERT INTO work_run_state VALUES (?, 1, ?, NULL, NULL, NULL)', work_id, job_id)
        return receipt
    return core._store.replay(operation, signature_of('work-job-select', operands), act, at=at)


def activate_work_job(core, owner, selection):
    actor = _owner(core, owner)
    if type(selection) is not dict or selection.get('schema') != 'baton.v12.project-work-job-binding/1' or selection.get('authority_uuid') != core.authority_uuid:
        raise Refusal('activation requires a native selection from this Authority')
    check_work_id(selection.get('work_id'))
    check_text(selection.get('operation_id'), 'selection operation')
    operation = selection['operation_id'] + ':activate'
    at = core._now()
    def act():
        held = work_selection(core, selection['work_id'])
        if held is None or held['selection'] != selection:
            raise Refusal('activation requires the exact durable nomination')
        select_project(core, owner, selection['project_uuid'], selection['source'])
        capture = work_capture(core, selection['work_id'])
        if _capture_digest(capture) != selection['capture_digest']:
            raise Refusal('captured objective or association changed')
        _eligible(core, selection['work_id'], 'parked')
        receipt = dict(schema='baton.v12.work-job-activation/1', authority_uuid=core.authority_uuid, work_id=selection['work_id'],
                       job_id=selection['job_id'], selection_operation=selection['operation_id'],
                       request_digest=selection['request_digest'], actor=actor, at=at)
        core._store.run("UPDATE work SET phase='queued', route=? WHERE work_id=?", selection['route'], selection['work_id'])
        core._store.run('UPDATE work_job_selection SET activation=? WHERE work_id=?', json.dumps(receipt, sort_keys=True), selection['work_id'])
        core._store.run('UPDATE work_run_state SET acting_job_id=? WHERE work_id=? AND revision=1 AND selected_job_id=?',
                        selection['job_id'], selection['work_id'], selection['job_id'])
        # 02I (01L S8): the first entry records the activation, as the
        # conversion and `run_selection.original_entry` derive it from these
        # same receipts; a live store and a converted one keep one history.
        core._store.run("UPDATE work_run_history SET disposition='activated' WHERE work_id=? AND revision=1 AND job_id=? AND disposition='reserved'",
                        selection['work_id'], selection['job_id'])
        return receipt
    return core._store.replay(operation, signature_of('work-job-activate', dict(selection=selection, actor=actor)), act, at=at)


def _capture_digest(capture):
    return 'sha256:' + hashlib.sha256(signature_of('capture', capture).encode('utf-8')).hexdigest()
