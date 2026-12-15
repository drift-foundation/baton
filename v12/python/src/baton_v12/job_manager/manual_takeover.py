"""Durable owner control of an ordinary Job; never an ending or acceptance."""

from ..records import read_rows
from ..contracts import digest
from ..worker_manager import boundaries
from . import episodes, main_thread, owner_phase_start, submission
from .store import job_signature

KIND = 'owner.take-manual-control'
refuse = owner_phase_start.refuse


def receipt_of(store, job_id):
    records = main_thread._records(store, KIND, job_id)
    return records[0] if records else None


def allowed(store, job_id, attempt_id):
    from . import owner_closure
    if owner_closure.receipt_in(store._connection, job_id) is not None:
        return False
    receipt = receipt_of(store, job_id)
    if receipt is None:
        return True
    if attempt_id in {one['attempt_id'] for one in receipt['in_flight']}:
        return True
    for selection in owner_phase_start.selections(store, job_id):
        if selection['attempt_id'] == attempt_id:
            if selection['sequence'] > receipt['sequence']:
                return True
            # An adopting Start reserves its intent before taking MANUAL control.
            takeover = KIND + ':' + digest(dict(job_id=job_id, operation=selection['operation_id'] + ':manual'))[7:]
            if selection.get('adoption') and receipt['operation_id'] == takeover:
                return True
    return False


def require_start(store, stage):
    if owner_phase_start.pending(store, stage['job_id']):
        owner_phase_start.refuse('owner Start is pending; scheduling remains fenced')
    if not allowed(store, stage['job_id'], stage['attempt_id']):
        owner_phase_start.refuse('manual control requires an explicit owner start-phase selection')


def take(store, authority, job_id, *, operation_id, actor):
    """Trusted installed command leaf, called under exclusive instance ownership.

    The serving manager executes this between sweeps. Allocated/admitted attempts
    have already begun admission and may finish; no later attempt inherits that
    permission. The transaction also serializes the scheduler reservation fence.
    """
    actor = main_thread._actor(store, authority, actor)
    boundaries.identity(job_id, 'takeover Job')
    boundaries.identity(operation_id, 'takeover operation')
    rows = submission.stages_of(store, job_id)
    works = {row['work_id'] for row in rows}
    if len(works) != 1 or any(row['kind'] == 'research' for row in rows):
        owner_phase_start.refuse('takeover requires one ordinary Job and Work')
    work_id = next(iter(works))
    work = authority.project_work(work_id)
    if not authority.holds_capability(actor['participant'], 'start-phase', scope=work['scope']):
        owner_phase_start.refuse('the installed owner needs start-phase authority in this Work scope')
    operands = dict(job_id=job_id, actor=actor)
    operation = KIND + ':' + digest(dict(job_id=job_id, operation=operation_id))[7:]

    def perform(connection):
        previous = receipt_of(store, job_id)
        if previous:
            return previous
        from . import projection, scheduler
        in_flight = []
        for row in rows:
            for allocation in scheduler.allocation_rows(store, row['stage_id']):
                if allocation['allocation_state'] != 'released':
                    in_flight.append(dict(stage_id=row['stage_id'], phase=row['kind'], attempt_id=allocation['assignment_id'],
                                          episode=allocation['episode']))
            live = episodes.live_of(store, row['stage_id'])
            if live is None or scheduler.allocation_of(store, live['attempt_id']) is not None:
                continue
            if 'admit' in projection.receipts_of(store, row['stage_id'], live['episode']):
                in_flight.append(dict(stage_id=row['stage_id'], phase=row['kind'], attempt_id=live['attempt_id'], episode=live['episode']))
        return dict(operands, operation_id=operation, work_id=work_id, control_mode='MANUAL',
                    in_flight=in_flight, recorded_at=store._now(),
                    sequence=connection.execute('SELECT coalesce(max(rowid),0)+1 FROM operations').fetchone()[0])
    return store.transact(operation, KIND, job_signature(KIND, operands), perform)


QUEUE = KIND + '.request'
ANSWER = KIND + '.answer'


def request_identity(operands):
    return QUEUE + ':' + digest(dict(job_id=operands['job_id'], operation=operands['operation_id']))[7:]


def enqueue(store, instance, operands):
    """A request to the existing manager, not an admission or a new scheduler."""
    identity = request_identity(operands)
    request = dict(request_id=identity, instance=str(instance), operands=operands)
    original = store.transact(identity, QUEUE, job_signature(QUEUE, request), lambda _: request)
    request = original
    retry = 0
    while (answer := request_answer(store, request)) is not None and 'refusal' in answer:
        retry += 1
        request = dict(original, request_id=identity + ':retry:' + str(retry))
        request = store.transact(request['request_id'], QUEUE, job_signature(QUEUE, request), lambda _: request)
    return request


def request_answer(store, request):
    import json
    record = store.operation_record(request['request_id'] + ':answer')
    if record is None:
        return None
    answer = json.loads(record['result'])
    if 'receipt_operation' in answer:
        found, receipt = store.replay(answer['receipt_operation'], answer['receipt_signature'], kind=KIND)
        if not found:
            refuse('queued takeover answer has no matching committed receipt; '
                   'retry the exact take-manual-control command for its recorded outcome')
        return {'receipt': receipt}
    return answer


def queued(store):
    import json
    rows = read_rows(store._connection, 'operations', columns=('result',), equal=(('kind', QUEUE), ('state', 'committed'),), order=('rowid',))
    return [request for row in rows for request in [json.loads(row['result'])]
            if request_answer(store, request) is None]


def answer_request(store, request, answer):
    # Job 00L, on the accepted Start receipt-reference fix: the committed
    # receipt is journalled under its own operation, so the acknowledgment
    # stores a bounded reference rather than re-owning the whole receipt.
    if 'receipt' in answer:
        receipt = answer['receipt']
        answer = dict(receipt_operation=receipt['operation_id'],
                      receipt_signature=job_signature(KIND, dict(job_id=receipt['job_id'], actor=receipt['actor'])))
    return store.transact(request['request_id'] + ':answer', ANSWER,
                          job_signature(ANSWER, request), lambda _: answer)
