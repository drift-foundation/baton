"""Durable owner settlement requests and exact attributable receipts."""

from ..records import read_rows
import json

from ..contracts import digest
from . import episodes, scheduler, submission
from .owner_phase_start import refuse, phase_matches
from .store import job_signature

KIND = 'owner.settle-attempt'
QUEUE = KIND + '.request'


def identity(operands):
    return KIND + ':' + digest(dict(job_id=operands['job_id'], operation=operands['operation_id']))[7:]


def replay(store, operands, actor, binding):
    operation = identity(operands)
    recorded = store.operation_record(operation)
    if recorded and recorded['kind'] == KIND and recorded['state'] == 'committed':
        # Runtime digest identifies the build that performed the original act.
        # Authenticate the caller and check every other installation operand.
        original = json.loads(recorded['result'])
        binding = dict(binding, runtime_digest=original['binding']['runtime_digest'])
    signature = job_signature(KIND, dict(operands=operands, actor=actor, binding=binding))
    return store.replay(operation, signature, kind=KIND)


def cessation_proofs(store):
    """Summarize only committed settlement receipts within the status read snapshot."""
    # The primary-key prefix bounds this status read even on a large journal.
    rows = read_rows(store._connection, 'operations', columns=('result',), equal=(('kind', KIND), ('state', 'committed'),), glob=(('operation_id', KIND + ':*'),))
    proofs = {}
    for row in rows:
        result = json.loads(row['result'])
        if 'cleanup' not in result:
            # 02K: a settlement that finished a cleanup-only held ending
            # through its own conclude retained no custody of its own.
            continue
        cleanup = result['cleanup']
        allocation = result['allocation']
        token = cleanup['token']
        attempt = result['attempt_id']
        if (cleanup['attempt_id'] == allocation['assignment_id'] == attempt
                and cleanup['state'] == 'absent' and cleanup['cleanup'] == 'retained'
                and cleanup['runtime_id'] == token['container'] and allocation['allocation_state'] == 'released'
                and allocation['stage_id'] == result['stage_id'] and allocation['episode'] == result['episode']):
            proof = {key: result[key] for key in ('operation_id', 'job_id', 'work_id', 'stage_id', 'episode', 'attempt_id')}
            proofs[attempt] = dict(proof, runtime_id=cleanup['runtime_id'], worker_id=allocation['worker_id'],
                                   domain=token['domain'], generation=token['generation'])
    return proofs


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
    if record is None:
        return None
    answer = json.loads(record['result'])
    if 'receipt_operation' in answer:
        found, receipt = store.replay(answer['receipt_operation'], answer['receipt_signature'], kind=KIND)
        if not found:
            refuse('queued settlement answer has no matching committed receipt; '
                   'retry the exact settle-attempt command for its recorded outcome')
        return {'receipt': receipt}
    return answer


def queued(store):
    """047: derived once per store change (`journal_memo`)."""
    from .projection_cache import journal_memo
    return journal_memo(store, "owner_settlement.queued", _queued)


def _queued(store):
    rows = read_rows(store._connection, 'operations', columns=('result',), equal=(('kind', QUEUE), ('state', 'committed'),), order=('rowid',))
    return [request for row in rows for request in [json.loads(row['result'])] if request_answer(store, request) is None]


def answer_request(store, request, answer):
    # Job 00L, on the accepted Start receipt-reference fix: the committed
    # receipt is journalled under its own operation, so the acknowledgment
    # stores a bounded reference. Re-owning the whole receipt here pushed a
    # result at the configured document bounds over them -- a refusal while
    # recording the acknowledgment after the committed settlement.
    if 'receipt' in answer:
        receipt = answer['receipt']
        given = {key: receipt[key] for key in ('operands', 'actor', 'binding')}
        answer = dict(receipt_operation=receipt['operation_id'],
                      receipt_signature=job_signature(KIND, given))
    return store.transact(request['request_id'] + ':answer', KIND + '.answer',
                          job_signature(KIND + '.answer', request), lambda _: answer)


def select(store, operands):
    matches = phase_matches(store, operands['job_id'], operands['phase'])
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
        refuse(_recovery_required(operands))
    return stage, allocation


def _recovery_required(operands):
    # 02U: name the supported owner recovery, derived from the same operands.
    return (f"settlement cannot discharge a recovery-required allocation (runtime state is "
            f"UNCERTAIN: check the host); with the manager "
            f"stopped, run `run settlement-preview {operands['job_id']} --attempt "
            f"{operands['attempt_id']}`, then `run settlement-remove {operands['job_id']}` with the previewed "
            f"--digest and a --reason, then retry this settlement")


def settle(store, control, operations, operands, actor, binding):
    from ..worker_manager import attempts, review_cycles, tokens
    operation = identity(operands)
    given = dict(operands=operands, actor=actor, binding=binding)
    signature = job_signature(KIND, given)
    found, result = replay(store, operands, actor, binding)
    if found:
        _clear_settled_hold(store, result)
        return result
    stage, allocation = select(store, operands)
    if operands.get('ending') not in (None, 'direct-integration'):
        refuse('unknown owner ending')
    if operands.get('ending') and stage['kind'] != 'integration':
        refuse('direct integration ending requires an integration phase')
    if operands.get('accept_attribution') is not None:
        return _accept_unconfirmed(store, control, operations, stage, given, operation, signature)
    if stage['kind'] == 'integration' and getattr(operations, 'integrator', None) is not None:
        ended = operations.integrator.end_direct(stage)
        if ended is not None:
            runtime = attempts.attempt_runtime_of(control, stage['attempt_id'])
            if runtime['cleanup'] != 'retained' or runtime['execution_runtime'] not in ('destroyed', 'not-started'):
                refuse('direct integration ending has not committed retirement')
            allocation = scheduler.release_settled(store, stage['attempt_id'], 'cleanup-retained')
            result = dict(given, operation_id=operation, job_id=stage['job_id'], work_id=stage['work_id'],
                          stage_id=stage['stage_id'], episode=stage['episode'], attempt_id=stage['attempt_id'],
                          integration_ending=ended, allocation=allocation, recorded_at=store._now())
            return store.transact(operation, KIND, signature, lambda _: result)
    if operands.get('ending'):
        refuse('this attempt has no direct integration grant; use run settle-attempt for its ordinary settlement')
    finished = _finish_cleanup_hold(store, control, operations, stage)
    if finished is not None:
        result = dict(given, operation_id=operation, job_id=stage['job_id'], work_id=stage['work_id'],
                      stage_id=stage['stage_id'], episode=stage['episode'], attempt_id=stage['attempt_id'],
                      ending=finished, recorded_at=store._now())
        return store.transact(operation, KIND, signature, lambda _: result)
    intent = dict(given, stage=stage, allocation=allocation)
    store.transact(operation + ':intent', KIND + '.intent', job_signature(KIND + '.intent', given), lambda _: intent)
    scheduler.hold_settlement(store, stage['attempt_id'])
    cleanup = operations.settle_ended_attempt(stage=stage, retire_stopped=True)
    runtime = attempts.attempt_runtime_of(control, stage['attempt_id'])
    token = tokens.token_of(control, cleanup['token']['domain'], cleanup['token']['generation'])
    if (runtime['execution_runtime'] != 'destroyed' or runtime['cleanup'] != 'retained'
            or not token['returned'] or token['execution'] != stage['attempt_id']
            or token['container'] != runtime['runtime_id']):
        refuse('settlement requires committed custody and exact returned token before capacity release')
    current = scheduler.allocation_of(store, stage['attempt_id'])
    if current['allocation_state'] == 'recovery-required':
        refuse(_recovery_required(operands))
    review_cycles.end_retained_review(control, attempt_id=stage['attempt_id'])
    assignment = runtime['assignment']
    expected = attempts.assignment_of(control, stage['attempt_id'])
    if (expected is None or assignment['work_ref'] != {'authority_uuid': expected['authority_uuid'], 'work_id': stage['work_id']}
            or expected['work_id'] != stage['work_id'] or assignment['participant'] != expected['participant']
            or assignment['generation'] != expected['generation']):
        refuse('settled runtime and admitted assignment disagree')
    authority_ending = operations.release_settled_assignment(current['worker_id'], assignment, operation + ':authority-release')
    scheduler.confirm_settlement(store, stage['attempt_id'], assignment, authority_ending)
    scheduler.release_settled(store, stage['attempt_id'], 'cleanup-retained')
    _clear_settled_hold(store, stage)
    result = dict(given, operation_id=operation, job_id=stage['job_id'], work_id=stage['work_id'],
                  stage_id=stage['stage_id'], episode=stage['episode'], attempt_id=stage['attempt_id'],
                  cleanup=cleanup, authority_ending=authority_ending, allocation=scheduler.allocation_of(store, stage['attempt_id']), recorded_at=store._now())
    return store.transact(operation, KIND, signature, lambda _: result)



def _accept_unconfirmed(store, control, operations, stage, given, operation, signature):
    """Work 02P: the owner accepts a held result whose model use is unconfirmed.

    Never automatic and never for a provider failure. The acceptance is
    recorded beside the frozen assessment (which is unchanged); the ending's
    own `conclude` then proceeds exactly as for a matched result. If it cannot
    finish now, the manager's next tick retries it; no custody is settled here.
    """
    from ..contracts import ContractRefusal
    from ..worker_manager import model_attribution
    if given['operands']['accept_attribution'] != 'unconfirmed':
        refuse('attribution acceptance names an unknown choice')
    admitted, reason = acceptance_admissible(store, stage, hold_refusal=model_attribution.hold_refusal(control, stage['attempt_id']))
    if not admitted:
        refuse(reason)
    accepted = model_attribution.accept_unconfirmed(control, stage['attempt_id'], operation_id=operation, actor=given['actor'])
    try:
        answer = operations.conclude(stage, submission.job_of(store, stage['job_id']))
        concluded = {'outcome': answer.get('outcome')} if isinstance(answer, dict) else {'concluding': True}
    except ContractRefusal as refusal:
        concluded = {'concluding': True, 'pending': str(refusal)[:2000]}
    result = dict(given, operation_id=operation, job_id=stage['job_id'], work_id=stage['work_id'],
                  stage_id=stage['stage_id'], episode=stage['episode'], attempt_id=stage['attempt_id'],
                  attribution_acceptance=accepted, ending=concluded, recorded_at=store._now())
    return store.transact(operation, KIND, signature, lambda _: result)


def acceptance_admissible(store, stage, *, hold_refusal):
    """02P: THE ONE RULE for owner acceptance of unconfirmed attribution.

    Both the status offer (`model_attribution_acceptance: available`) and the
    `settle-attempt --accept-unconfirmed-attribution` refusal ask this, so the
    offer and the refusal cannot disagree. `hold_refusal` is the control-store
    half (`model_attribution.hold_refusal`): None when the frozen hold itself
    is acceptable. Answers (True, None) or (False, reason).
    """
    from . import cancellation, ending
    attempt = stage['attempt_id']
    if cancellation.fence_of(store, stage['job_id']) is not None:
        # The manager gates endings of a cancelled Job; this verb must not
        # bypass that by concluding directly.
        return False, 'attribution acceptance refused: the Job is cancelled'
    latest = (episodes.episodes_of(store, stage['stage_id']) or [None])[-1]
    if (latest is None or latest['attempt_id'] != attempt or latest['episode'] != stage['episode']
            or latest['ended_state'] is not None):
        return False, 'attribution acceptance requires the phase\'s current live attempt; this attempt was replaced'
    allocation = scheduler.allocation_of(store, attempt)
    if allocation is None or allocation['allocation_state'] != 'reserved':
        return False, 'attribution acceptance requires an unsettled allocation; this attempt is already released or settled'
    if (store.operation_record('allocation.settlement-hold:' + attempt) is not None
            or ending.settlement_of(store, stage['stage_id'], stage['episode']) is not None):
        return False, 'attribution acceptance refused: this attempt has a settlement intent or a settled ending'
    if hold_refusal is not None:
        return False, hold_refusal
    return True, None


def _clear_settled_hold(store, stage):
    """02K: no held reason survives an ending that has settled. Idempotent;
    asked on the first settlement and on every replay, so a crash between the
    ending's settlement and the reason's removal leaves nothing stale. A hold
    that settlement does not remove (anything but runtime cleanup) stays
    recorded and DECISION until the owner's explicit start-phase or
    cancel-job; a cleanup-only hold is finished by the next `conclude`."""
    from . import ending, manager
    registered = ending.ending_of(store, stage['stage_id'], stage['episode'])
    if registered is not None and registered['settlement'] is not None:
        manager._resolve(store, {'stage_id': stage['stage_id'], 'episode': stage['episode'], 'act': 'conclude'})


def _finish_cleanup_hold(store, control, operations, stage):
    """02K item 1: a held ending whose ONLY blocker is runtime cleanup.

    The verdict (or answer) is already recorded; what the owner's settlement
    removes is the cleanup. So the settlement first asks the ending's own
    `conclude` again -- the accepted cleanup, gate discharge and routing, with
    the reviewer's verdict intact -- and records that it finished. If the
    cleanup still cannot settle, nothing is answered here and the ordinary
    retained-custody settlement below proceeds; the hold stays recorded and
    DECISION. Any other hold is never finished, closed or relabelled here.
    """
    from . import ending, manager
    from ..contracts import ContractRefusal
    held = next((row for row in (held_rows(store, stage)) if row['code'].startswith('cleanup/')), None)
    if held is None:
        return None
    try:
        operations.conclude(stage, submission.job_of(store, stage['job_id']))
    except ContractRefusal as refusal:
        # The cleanup may have settled and a LATER step of the same ending be
        # waiting on the scheduler (a correction round opens only after the
        # reviewer's capacity is released); the manager's next ticks finish
        # it, so the owner's retained-custody settlement must not run over a
        # runtime the ending itself already cleaned up.
        from ..worker_manager import attempts
        runtime = attempts.attempt_runtime_of(control, stage['attempt_id'])
        # ONLY the scheduler wait: the ending's own cleanup committed and the
        # correction round waits for the reviewer's capacity, which the
        # ending's own release returns on the next ticks. `retained` is the
        # retention policy's positive cleanup (artifacts kept, runtime
        # absent), the value the ending's own `authorize_cleanup` commits.
        # Every other refusal falls through to the ordinary retained-custody
        # settlement, which releases custody, the assignment and capacity.
        if (runtime['execution_runtime'] == 'destroyed' and runtime['cleanup'] in ('retained', 'complete')
                and _scheduler_wait(store, stage)):
            return {'concluding': True, 'pending': str(refusal)[:2000]}
        return None
    registered = ending.ending_of(store, stage['stage_id'], stage['episode'])
    if registered is None or registered['settlement'] is None:
        return None
    manager._resolve(store, {'stage_id': stage['stage_id'], 'episode': stage['episode'], 'act': 'conclude'})
    return registered['settlement']['evidence']


def held_rows(store, stage):
    """02K: the recorded held-ending reasons of this exact attempt."""
    from . import manager, projection
    return [row for row in projection.deferral_of(store, stage['stage_id']) or []
            if row.get('act') == 'conclude' and row.get('episode') == stage['episode']
            and row.get('attempt_id') == stage['attempt_id'] and row.get('category') == manager.HELD_CATEGORY]


def _scheduler_wait(store, stage):
    """02K: the state of a correction round waiting for the reviewer's
    capacity -- decided on state, never on refusal wording: this attempt's
    allocation is still held and nothing blocks its automatic release, so the
    manager's next ticks release it and the ending finishes."""
    from . import episodes, integration_capacity
    allocation = scheduler.allocation_of(store, stage['attempt_id'])
    return (allocation is not None and allocation['allocation_state'] in episodes._HOLDING
            and integration_capacity.release_blocker(store, stage['attempt_id']) is None)
