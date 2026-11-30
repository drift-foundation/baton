"""Durable owner settlement requests and exact attributable receipts."""
import json

from ..contracts import digest
from . import episodes, scheduler, submission
from .owner_phase_start import refuse
from .store import job_signature

KIND = 'owner.settle-attempt'
QUEUE = KIND + '.request'


def identity(operands):
    return KIND + ':' + digest(dict(job_id=operands['job_id'], operation=operands['operation_id']))[7:]


def enqueue(store, instance, operands, actor):
    request = dict(request_id=identity(operands) + ':request', instance=str(instance), operands=operands, actor=actor)
    original = store.transact(request['request_id'], QUEUE, job_signature(QUEUE, request), lambda _: request)
    request = original
    retry = 0
    while (answer := request_answer(store, request)) is not None and 'refusal' in answer:
        retry += 1
        request = dict(original, request_id=original['request_id'] + ':retry:' + str(retry))
        request = store.transact(request['request_id'], QUEUE, job_signature(QUEUE, request), lambda _: request)
    return request


def request_answer(store, request):
    record = store.operation_record(request['request_id'] + ':answer')
    return None if record is None else json.loads(record['result'])


def queued(store):
    rows = store._connection.execute("SELECT result FROM operations WHERE kind=? AND state='committed' ORDER BY rowid", (QUEUE,))
    return [request for row in rows for request in [json.loads(row['result'])] if request_answer(store, request) is None]


def answer_request(store, request, answer):
    return store.transact(request['request_id'] + ':answer', KIND + '.answer',
                          job_signature(KIND + '.answer', request), lambda _: answer)


def select(store, operands):
    rows = submission.stages_of(store, operands['job_id'])
    matches = [row for row in rows if operands['phase'] in (row['stage_id'], row['kind'])]
    if len(matches) != 1:
        refuse('settlement requires one unambiguous declared phase of the selected Job')
    row = matches[0]
    matches = [one for one in episodes.episodes_of(store, row['stage_id']) if one['attempt_id'] == operands['attempt_id']]
    if len(matches) != 1:
        refuse('settlement attempt does not belong to the selected Job and phase')
    stage = episodes.attempting(row, matches[0])
    allocation = scheduler.allocation_of(store, operands['attempt_id'])
    if allocation is None or any(allocation[key] != stage[key] for key in ('stage_id', 'episode')):
        refuse('settlement has no exact allocation')
    if allocation['allocation_state'] == 'recovery-required':
        refuse('settlement cannot discharge a recovery-required allocation')
    return stage, allocation


def settle(store, control, operations, operands, actor, binding):
    from ..worker_manager import attempts, review_cycles, tokens
    operation = identity(operands)
    given = dict(operands=operands, actor=actor, binding=binding)
    signature = job_signature(KIND, given)
    found, result = store.replay(operation, signature, kind=KIND)
    if found:
        return result
    stage, allocation = select(store, operands)
    intent = dict(given, stage=stage, allocation=allocation)
    store.transact(operation + ':intent', KIND + '.intent', job_signature(KIND + '.intent', given), lambda _: intent)
    cleanup = operations.settle_ended_attempt(stage=stage, retire_stopped=True)
    runtime = attempts.attempt_runtime_of(control, stage['attempt_id'])
    token = tokens.token_of(control, cleanup['token']['domain'], cleanup['token']['generation'])
    if (runtime['execution_runtime'] != 'destroyed' or runtime['cleanup'] != 'retained'
            or not token['returned'] or token['execution'] != stage['attempt_id']
            or token['container'] != runtime['runtime_id']):
        refuse('settlement requires committed custody and exact returned token before capacity release')
    current = scheduler.allocation_of(store, stage['attempt_id'])
    if current['allocation_state'] == 'recovery-required':
        refuse('settlement cannot discharge a recovery-required allocation')
    review_cycles.end_retained_review(control, attempt_id=stage['attempt_id'])
    scheduler.release_settled(store, stage['attempt_id'], 'cleanup-retained')
    result = dict(given, operation_id=operation, job_id=stage['job_id'], work_id=stage['work_id'],
                  stage_id=stage['stage_id'], episode=stage['episode'], attempt_id=stage['attempt_id'],
                  cleanup=cleanup, allocation=scheduler.allocation_of(store, stage['attempt_id']), recorded_at=store._now())
    return store.transact(operation, KIND, signature, lambda _: result)
