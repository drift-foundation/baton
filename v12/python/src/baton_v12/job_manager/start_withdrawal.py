"""Permanent retirement of one unadmitted owner Start, never an attempt ending.

The installed composition owns instance exclusion. These transactions own the
admission/withdrawal decision across connections; no external owner is called
inside them. Incomplete reconciliation retains the effective pending Start.
"""

from ..records import read_rows
import json

from ..contracts import ContractRefusal, digest
from ..worker_manager import boundaries
from . import episodes, main_thread, manual_takeover, owner_phase_start as start, projection, scheduler, submission
from .store import job_signature

KIND = 'owner.withdraw-start'
INTENT = KIND + '.intent'
CONTRACT = 'baton.withdraw-start/1'


def record(store, operation):
    row = store.operation_record(operation)
    return None if row is None or row['state'] != 'committed' else json.loads(row['result'])


def target_operation(job_id, caller):
    boundaries.identity(caller, 'original Start operation')
    return start.KIND + ':' + digest(dict(job_id=job_id, operation=caller))[7:]


def withdrawal_of(store, operation):
    for row in read_rows(store._connection, 'operations', columns=('result',), equal=(('kind', INTENT), ('state', 'committed'),)):
        intent = json.loads(row['result'])
        if intent['start_operation'] == operation:
            return record(store, intent['operation_id']) or intent
    return None


def require_active(store, selection):
    withdrawal = withdrawal_of(store, selection['operation_id'])
    if withdrawal is not None:
        raise ContractRefusal('refused', 'precondition',
            'Start permanently fenced: ' + withdrawal['state'] + '; recovery ' + withdrawal['operation_id'])
    if record(store, selection['operation_id'] + ':intent') != selection:
        start.refuse('Start has no exact active intent')


def _unchanged(store, selection):
    if record(store, selection['operation_id']) is not None:
        start.refuse('an admitted Start cannot be withdrawn')
    if record(store, selection['operation_id'] + ':intent') != selection:
        start.refuse('the original Start intent changed')
    producer = selection.get('producer')
    if producer and start.current_episode(store, producer['stage_id']) != producer:
        start.refuse('withdrawal held: adopted producer was superseded')
    for stage_id, prior in selection['prior'].items():
        if start.current_episode(store, stage_id) != prior:
            start.refuse('the selected episode changed before withdrawal')
    for stage in submission.stages_of(store, selection['job_id']):
        if any(one['allocation_state'] != 'released' for one in scheduler.allocation_rows(store, stage['stage_id'])):
            start.refuse('withdrawal held: allocation requires its existing settlement owner: ' + stage['stage_id'])


def reserve(store, authority, *, job_id, start_operation, operation_id, reason, actor, contract=CONTRACT):
    actor = main_thread._actor(store, authority, actor)
    boundaries.identity(operation_id, 'withdrawal operation')
    boundaries.identity(job_id, 'withdrawal Job')
    if contract != CONTRACT:
        start.refuse('unsupported withdrawal contract')
    if type(reason) is not str or not reason.strip() or len(reason) > 1000:
        start.refuse('withdrawal reason must be nonblank and at most 1000 characters')
    target = target_operation(job_id, start_operation)
    selection = record(store, target + ':intent')
    if selection is None or selection['job_id'] != job_id or selection['actor']['authority_uuid'] != store.authority_uuid:
        start.refuse('no exact Start intent in this Job and Authority')
    rows = submission.stages_of(store, job_id)
    if {one['work_id'] for one in rows} != {selection['work_id']} or any(one['kind'] == 'research' for one in rows):
        start.refuse('withdrawal requires one ordinary Job and Work')
    if not authority.holds_capability(actor['participant'], 'start-phase', scope=authority.project_work(selection['work_id'])['scope']):
        start.refuse('the installed owner needs start-phase authority in this Work scope')
    operation = KIND + ':' + digest(dict(job_id=job_id, operation=operation_id))[7:]
    operands = dict(contract=contract, job_id=job_id, work_id=selection['work_id'], actor=actor,
                    start_operation=target, caller_start_operation=start_operation, intent_digest=digest(selection), reason=reason)
    signature = job_signature(KIND, operands)
    found, receipt = store.replay(operation, signature, kind=KIND)
    if found:
        return receipt

    def act(connection):
        previous = withdrawal_of(store, target)
        if previous is not None:
            start.refuse('Start already belongs to recovery ' + previous['operation_id'])
        if manual_takeover.receipt_of(store, job_id) is None:
            start.refuse('withdrawal requires explicit take-manual-control first')
        _unchanged(store, selection)
        return dict(operands, operation_id=operation, signature=signature, selection=selection,
                    state='withdrawal-pending', recorded_at=store._now())
    return store.transact(operation + ':intent', INTENT, job_signature(INTENT, operands), act)


def finish(store, intent, effects):
    def act(connection):
        if withdrawal_of(store, intent['start_operation']) != intent:
            start.refuse('withdrawal ownership changed')
        _unchanged(store, intent['selection'])
        return dict(intent, state='withdrawn', effects=effects)
    return store.transact(intent['operation_id'], KIND, intent['signature'], act)


def require_fresh_integration(store, job_id):
    """Retirement is not a new review outcome or renewed old acceptance.

    Keep this apart from the shared closure recheck: ordinary commented closure
    is deliberately allowed once withdrawal finishes. A later admitted Start
    advances the original episodes and its ordinary review decides eligibility.
    """
    for receipt in main_thread._records(store, KIND, job_id):
        if all(start.current_episode(store, stage_id) == prior for stage_id, prior in receipt['selection']['prior'].items()):
            start.refuse('withdrawn Start does not restore historical integration acceptance; select and complete a fresh Start')


def inventory(store, control, authority, intent):
    """Observe owning APIs outside transactions. No preparation or repair."""
    from ..worker_manager import attempts, owner_phase_start as custody
    selection = intent['selection']
    _unchanged(store, selection)
    history = [one for stage in submission.stages_of(store, intent['job_id'])
               for one in episodes.episodes_of(store, stage['stage_id'])]
    for stage in submission.stages_of(store, intent['job_id']):
        for episode in episodes.episodes_of(store, stage['stage_id']):
            if attempts.attempt_runtime_of(control, episode['attempt_id']) is None and 'admit' in projection.receipts_of(store, stage['stage_id'], episode['episode']):
                start.refuse('withdrawal held: admitted attempt lacks runtime evidence: ' + episode['attempt_id'])
    effects = custody.withdrawal_inventory(control, selection=selection, attempt_ids=[one['attempt_id'] for one in history])
    operation = selection['operation_id']
    nomination = record(store, 'role.reassign:' + operation + ':provider')
    if nomination is not None:
        # Never silently reverse an owner binding or let a later Start inherit
        # a provider switch whose only consumer has been withdrawn.
        binding = scheduler.role_assignment(store, intent['job_id'], selection['stage_kind'])
        if (nomination['job_id'] != intent['job_id'] or nomination['role'] != selection['stage_kind']
                or binding is None or binding['worker_id'] != nomination['expected_worker_id']):
            start.refuse('withdrawal held: restore the prior role binding through owner reassignment')
    manual_id = manual_takeover.KIND + ':' + digest(dict(job_id=intent['job_id'], operation=operation + ':manual'))[7:]
    takeover = record(store, manual_id)
    if takeover is not None and takeover != manual_takeover.receipt_of(store, intent['job_id']):
        start.refuse('withdrawal held: MANUAL takeover receipt changed')
    work = authority.project_work(intent['work_id'])
    if work['gate'] is not None:
        start.refuse('withdrawal held: Authority gate requires its existing settlement owner: ' + work['gate']['token'])
    custody.prove_assignment(control, work['assignment'])
    routed = authority.operation_result(selection['operation_id'])
    held_route = authority.operation_result(selection['operation_id'] + ':route-held')
    assigned = record(store, selection['operation_id'] + ':assignment')
    before = record(store, selection['operation_id'] + ':observation')
    if routed is not None:
        if assigned is None or routed['prior_assignment'] != assigned['expect'] or work['assignment'] is not None or work['route'] != routed['route']:
            start.refuse('withdrawal held: Authority Start routing or assignment drift')
        expected_generation = (assigned['expect'] or {}).get('generation')
        if expected_generation is None and before is not None:
            expected_generation = before['generation_counter']
        if expected_generation is None or work['generation_counter'] != expected_generation:
            start.refuse('withdrawal held: Authority generation cannot be correlated')
    elif assigned is not None and assigned['expect'] != work['assignment']:
        start.refuse('withdrawal held: frozen assignment drift')
    elif before is not None and (before['assignment'] != work['assignment'] or before['generation_counter'] != work['generation_counter']):
        start.refuse('withdrawal held: observed assignment generation drift')
    elif before is None:
        # Legacy selections: only recorded claims on original episodes can
        # establish a nonzero generation. Never infer it from the proposed id.
        from ..worker_manager import claimed_offers_for
        claims = [claim['claim_generation'] for one in history for claim in claimed_offers_for(control, one['attempt_id'])]
        if work['generation_counter'] and work['generation_counter'] not in claims:
            start.refuse('withdrawal held: legacy Authority generation lacks original custody evidence')
    if routed is None and held_route is None and before is not None and work['route'] != before['route']:
        start.refuse('withdrawal held: original Authority route drift')
    if before is not None and 'line' in before and effects['preparation'] is None:
        old_line, line = before['line'], effects['line']
        if old_line != line:
            if not old_line or not line or old_line['line_id'] != line['line_id']:
                start.refuse('withdrawal held: original line identity changed')
            freezes = [json.loads(one['result']) for one in effects['recovered_freezes']]
            adopted = (effects['adopted_checkpoint'] is not None and effects['adopted_checkpoint'] == line['current_checkpoint_id']
                       and effects['adoption_base_checkpoint'] == old_line['current_checkpoint_id'])
            if not adopted and not any(one['intent']['line_id'] == line['line_id'] and one['intent']['checkpoint_id'] == line['current_checkpoint_id']
                    and one['intent']['based_checkpoint_id'] == old_line['current_checkpoint_id'] for one in freezes):
                start.refuse('withdrawal held: original line changed without an exact recovered freeze')
    if held_route is not None and work['route'] != held_route['to_route']:
        start.refuse('withdrawal held: review gate routing drift')
    return dict(effects, provider_nomination=nomination, takeover=takeover, authority=work, routing=routed, held_routing=held_route, assignment_operand=assigned)


def reconcile(store, control, authority, intent):
    if intent['state'] == 'withdrawn':
        return intent
    try:
        effects = inventory(store, control, authority, intent)
        # Shared instance ownership prevents ordinary effects during observation;
        # compare again to expose unexpected owner drift before final commit.
        if inventory(store, control, authority, intent) != effects:
            start.refuse('withdrawal held: owner inventory changed')
        return finish(store, intent, effects)
    except ContractRefusal as error:
        result = dict(intent, unresolved=dict(operation=intent['operation_id'], reason=str(error)))
        kind = KIND + '.hold'
        store.transact(intent['operation_id'] + ':hold:' + digest(result)[7:], kind, job_signature(kind, result), lambda _: result)
        return result


def views(store, job_id):
    result = []
    for selection in main_thread._records(store, start.INTENT, job_id):
        withdrawal = withdrawal_of(store, selection['operation_id'])
        holds = [one for one in main_thread._records(store, KIND + '.hold', job_id) if one['start_operation'] == selection['operation_id']]
        if withdrawal and withdrawal['state'] == 'withdrawal-pending' and holds:
            withdrawal = holds[-1]
        answers = []
        for row in read_rows(store._connection, 'operations', columns=('result',), equal=(('kind', start.QUEUE), ('state', 'committed'),)):
            request = json.loads(row['result'])
            if target_operation(request['operands']['job_id'], request['operands']['operation_id']) == selection['operation_id']:
                answer = start.request_answer(store, request)
                if answer is not None:
                    answers.append(dict(request_id=request['request_id'], answer=answer))
        state = withdrawal['state'] if withdrawal else 'admitted' if record(store, selection['operation_id']) else 'pending'
        retired = start.retirement(store, job_id) if state not in ('admitted', 'withdrawn') else None
        result.append(dict(selection=selection, intent_digest=digest(selection), withdrawal=withdrawal, answers=answers,
                           refusals=[one for one in main_thread._records(store, start.KIND + '.failure', job_id) if one['start_operation'] == selection['operation_id']],
                           state=retired['state'] if retired else state, retirement=retired))
    return result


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
            start.refuse('queued withdrawal answer has no matching receipt')
        return {'receipt': receipt}
    return answer


def queued(store):
    import json
    rows = read_rows(store._connection, 'operations', columns=('result',), equal=(('kind', QUEUE), ('state', 'committed'),), order=('rowid',))
    return [request for row in rows for request in [json.loads(row['result'])]
            if store.operation_record(request['request_id'] + ':answer') is None]


def answer_request(store, request, answer):
    if 'receipt' in answer:
        receipt = answer['receipt']
        answer = dict(receipt_operation=receipt['operation_id'], receipt_signature=receipt['signature'])
    return store.transact(request['request_id'] + ':answer', ANSWER,
                          job_signature(ANSWER, request), lambda _: answer)
