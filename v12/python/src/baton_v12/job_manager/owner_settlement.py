"""Durable owner settlement requests and exact attributable receipts."""

from ..records import read_rows
import json

from ..contracts import ContractRefusal, digest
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


def select(store, operands, *, control=None, managed_integration=False, installed=None):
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
    # 05L: the two direct-integration owner acts are selected over a
    # recovery-required allocation (a legacy `uncertain` integration row). They
    # are only SELECTED here; `settle` admits the ending and the release only
    # on what the runtime owner records (`_fenced`, `_recorded_ceased`).
    if allocation['allocation_state'] == 'recovery-required' and operands.get('ending') not in ('resolve-start', 'direct-integration') \
            and not _cancelled(store, stage):
        _refuse_recovery_required(operands, stage, managed_integration, installed, control)
    return stage, allocation


def _managed_integration(operations):
    """Whether this composition runs integration as a managed preparation (an ordinary worker runtime)."""
    given = getattr(getattr(operations, 'deployment', None), 'given', None)
    return type(given) is dict and given.get('integration_preparation') is True


def _argv(installed, words):
    """05L-D round 3: ONE BATON COMMAND AS DATA (an argv of exact words).

    `installed` is the installed command renderer of the caller that knows the
    selected instance (`command_errors.installed_line` with `--instance`: the
    owner commands and the serving manager pass it), and the argv is what its
    line splits back into. A caller that knows no instance passes none: the
    argv then starts with the bare command name and names no instance, and the
    command that selected the instance completes it before it is printed.
    """
    import shlex
    from ..worker_manager.integration_retirement import BATON
    if installed is None:
        return [BATON, *[str(word) for word in words]]
    return shlex.split(installed([shlex.quote(str(word)) for word in words]))


# Round 4 (C-d). WHAT WORKS FOR A MANAGED INTEGRATION HELD FOR RECOVERY depends on
# one recorded fact: whether its phase attempt names a runtime.
#
#   no runtime id  the preparation runs under its OWN attempt, which holds no
#                  phase allocation. The previewed settlement removal (02U)
#                  refuses the phase attempt ("an attempt with no runtime has
#                  nothing to remove"), and the preparation's own owner holds a
#                  start that identified no runtime for human inspection
#                  (`integration_worker.ManagedPreparation._failed_start`). The
#                  Job's cancellation is the command that works.
#   a runtime id   the apply runs under the phase attempt. The serving manager
#                  asks Docker about that runtime on every tick, and a running
#                  apply goes on. The previewed removal plans it and is then
#                  refused by the integration worker's own workspace adoption,
#                  and its capacity root stays open; a cancellation does not
#                  complete over an apply that died. So neither is advertised.
#
# NO SUPPORTED COMMAND RECOVERS EITHER ONE'S CAPACITY, and the refusal says so.
# The direct-integration commands refuse a managed deployment and are never named.
MANAGED_APPLY = ("no supported command recovers a managed integration while its apply names a runtime. With the manager serving, "
                 "its next tick asks Docker about that runtime and a running apply goes on; one that stopped without an answer "
                 "needs human inspection on the host, and its integration capacity stays held")
MANAGED_PREPARATION = ("no supported command recovers a managed integration whose phase attempt names no runtime: its preparation "
                       "runs under another attempt, which the phase's recorded reason in status names, and a preparation whose "
                       "start identified no runtime needs human inspection and cleanup on the host. The Job can be cancelled: "
                       "that ends the Job, and the serving manager then stops and removes its preparation and apply workers, "
                       "found through Docker by their attempt labels, and releases the integration capacity (06A); "
                       "the Job's status lists any worker still being cleaned up")


def _managed_recovery(stage, control, installed=None):
    """(what is true, the exits that work) for a MANAGED integration phase held for recovery.

    Every command names the instance through `installed`, or is completed by
    the command that selected it (`completed_exits`). The cancellation's
    reason is the owner's own, so that exit is a TEMPLATE: `fill` names it.
    """
    from ..worker_manager import attempts
    from ..worker_manager.integration_retirement import _exit
    runtime = attempts.attempt_runtime_of(control, stage["attempt_id"])
    if runtime is not None and runtime["runtime_id"] is not None:
        # Round 5 (C-d): whoever names the instance puts it ahead of `--json`, where status reads it (`command_errors.selecting`).
        return MANAGED_APPLY, [_exit("status", _argv(installed, ["status", "--json"]), "read what the manager records for this Run now; it changes nothing")]
    return MANAGED_PREPARATION, [
        _exit("cancel", _argv(installed, ["job", "cancel", stage["work_id"], "--reason", "<why>"]),
              "end this Job, with your own reason", fill=["<why>"])]


def _refuse_recovery_required(operands, stage=None, managed_integration=False, installed=None, control=None):
    """Refuse a settlement over a recovery-required allocation, naming the recovery that works for THIS attempt."""
    from ..worker_manager.integration_retirement import _exit, _refusal
    if stage is not None and stage['kind'] == 'integration' and not managed_integration:
        # 05L-D: a DIRECT integration is never sent to the removal preview. Docker's
        # answer by the journalled name settles it, with no owner confirmation.
        # Round 3: the command is data (`exits`), never inside this sentence.
        raise _refusal('refused', 'precondition',
                       "settlement cannot discharge a recovery-required allocation: this integration attempt's runtime is "
                       "not settled yet. The serving manager's next tick settles it from Docker's answer for its start's "
                       "container name; settle it now, then retry this settlement",
                       [_exit("settle", _argv(installed, ["attempt", "resolve-start", "--attempt", operands['attempt_id']]),
                              "settle this integration start now, from Docker's answer")])
    if stage is not None and stage['kind'] == 'integration':
        # Round 4 (C-d): a MANAGED integration is told what works for what its phase attempt records.
        said, exits = _managed_recovery(stage, control, installed)
        raise _refusal('refused', 'precondition', "settlement cannot discharge a recovery-required allocation: " + said, exits)
    # 02U: every other stage kind keeps the sentence it had.
    refuse(f"settlement cannot discharge a recovery-required allocation (runtime state is "
           f"UNCERTAIN: check the host); with the manager "
           f"stopped, run `run settlement-preview {operands['job_id']} --attempt "
           f"{operands['attempt_id']}`, then `run settlement-remove {operands['job_id']}` with the previewed "
           f"--digest and a --reason, then retry this settlement")


def _fenced(control, attempt_id):
    """05L: the runtime owner journalled "nothing started" for this attempt's start."""
    from ..worker_manager import integration_retirement
    return integration_retirement._nothing_started(control, attempt_id)


def _recorded_ceased(control, stage):
    """05L: the runtime owner records this integration attempt's EXACT runtime stopped or absent.

    That recorded fact (Docker's answer by the start's journalled name) is what
    admits the integration ending over a quarantined allocation, and the
    ending's committed retirement is what releases it. `uncertain` itself, or a
    start with no id and no recorded "nothing started", is never admitted.
    """
    from ..worker_manager import attempts
    runtime = attempts.attempt_runtime_of(control, stage['attempt_id'])
    return (stage['kind'] == 'integration' and runtime is not None and runtime['runtime_id'] is not None
            and runtime['execution_runtime'] in ('quiescent', 'destroyed'))


def ordinary_exits(store, operands):
    """05R round 3 (G3), round 4 (G3a): the ORDINARY settlement of this
    attempt as one complete installed command, STRUCTURED like every exit
    (`[{label, command, text}]`, `command` the argv): `run settle-attempt R
    --phase P --attempt A --instance I --request-id K`, the Run first, as that
    command takes it, naming this store's instance; or, with `command` None,
    the plain statement that none can be printed. The request id is
    derived from the act, so a paste replays."""
    from . import temp_space_ledger, worker_lock
    text = "settle this attempt with its ordinary settlement"
    selector = worker_lock.selector_of(store)
    if selector is None:
        return [temp_space_ledger.exit_of('settle', text + '; ' + worker_lock.NO_SELECTOR)]
    words = ['run', 'settle-attempt', operands['job_id'], '--phase', operands['phase'], '--attempt', operands['attempt_id']]
    return [temp_space_ledger.exit_of('settle', text, [worker_lock.executable(), *words, '--instance', selector,
                                                       '--request-id', worker_lock.request_id(*words, 'ordinary-settlement')])]


def ordinary_said(store, operands):
    """The same exit as one phrase of a refusal."""
    from . import temp_space_ledger, worker_lock
    command = temp_space_ledger.line_of(ordinary_exits(store, operands)[0])
    return 'run exactly: ' + command if command else worker_lock.NO_SELECTOR


def settle(store, control, operations, operands, actor, binding, *, installed=None):
    from ..worker_manager import attempts, review_cycles, tokens
    operation = identity(operands)
    given = dict(operands=operands, actor=actor, binding=binding)
    signature = job_signature(KIND, given)
    found, result = replay(store, operands, actor, binding)
    if found:
        _clear_settled_hold(store, result)
        return result
    stage, allocation = select(store, operands, control=control, managed_integration=_managed_integration(operations), installed=installed)
    if operands.get('ending') not in (None, 'direct-integration', 'resolve-start'):
        refuse('unknown owner ending')
    if operands.get('ending') and stage['kind'] != 'integration':
        refuse('direct integration ending requires an integration phase')
    if operands.get('ending') == 'resolve-start':
        # 05L-D: the integration start reconciler, run now at the owner's request. It is
        # the same reconciler the serving manager's tick runs, and nothing more.
        if getattr(operations, 'integrator', None) is None:
            from ..worker_manager.integration_retirement import _exit, _refusal
            raise _refusal('refused', 'precondition', 'this deployment composes no integrator, so it has no integration start to '
                           'settle, and no supported command settles one here',
                           [_exit("status", _argv(installed, ["status"]), "list this instance's Runs")])
        # Round 2 (C-c): through the composition, which commits a pending Job
        # cancellation first and reports only what this call did.
        resolved = (getattr(operations, 'resolve_start', None) or operations.integrator.resolve_start)(stage)
        result = dict(given, operation_id=operation, job_id=stage['job_id'], work_id=stage['work_id'],
                      stage_id=stage['stage_id'], episode=stage['episode'], attempt_id=stage['attempt_id'],
                      start_resolution=resolved, recorded_at=store._now())
        return store.transact(operation, KIND, signature, lambda _: result)
    if operands.get('accept_attribution') is not None:
        return _accept_unconfirmed(store, control, operations, stage, given, operation, signature)
    if _cancelled(store, stage) and getattr(operations, 'clean_up_cancelled', None) is not None and (
            operands.get('ending') is None or _managed_root(store, stage) is not None):
        # 06A (H3/H4): A CANCELLED RUN'S ATTEMPT is settled by running its cleanup
        # again (`run settle-attempt`), and a managed apply held for inspection is
        # ended by the owner's `attempt end-integration`; then the final check. An attempt
        # whose custody another owner settles (03U held-unable) goes on to that settlement.
        cleaned = _cancelled_cleanup(store, control, operations, stage, given, operation, signature,
                                     release_held=operands.get('ending') == 'direct-integration')
        if cleaned is not None:
            return cleaned
    if (allocation['allocation_state'] == 'recovery-required' and not _fenced(control, stage['attempt_id'])
            and not _recorded_ceased(control, stage)):
        # Selected for the direct ending, and nothing records the runtime settled.
        _refuse_recovery_required(operands, stage, _managed_integration(operations), installed, control)
    if stage['kind'] == 'integration' and getattr(operations, 'integrator', None) is not None:
        ended = operations.integrator.end_direct(stage)
        if ended is not None:
            runtime = attempts.attempt_runtime_of(control, stage['attempt_id'])
            if runtime['cleanup'] != 'retained' or runtime['execution_runtime'] not in ('destroyed', 'not-started'):
                refuse('direct integration ending has not committed retirement')
            allocation = _released_for_ending(store, control, stage['attempt_id'], runtime, operands, installed)
            result = dict(given, operation_id=operation, job_id=stage['job_id'], work_id=stage['work_id'],
                          stage_id=stage['stage_id'], episode=stage['episode'], attempt_id=stage['attempt_id'],
                          integration_ending=ended, allocation=allocation, recorded_at=store._now())
            return store.transact(operation, KIND, signature, lambda _: result)
    if operands.get('ending'):
        # 05R: THE SAME OWNER COMMAND ENDS A MANAGED APPLY THE MANAGER STOPPED
        # OVER ITS TEMP SPACE (`attempt end-integration`, the exit its refusal
        # and its status line name): it holds no direct grant, so it is
        # settled below as the stopped attempt it is, and its failure
        # settlement releases its lease and its capacity.
        stopped_apply = getattr(getattr(operations, 'integrator', None), 'stopped_apply', None)
        if stopped_apply is None or not stopped_apply(stage):
            # Round 3 (G3): the other command is printed whole, naming this
            # store's instance, or the refusal says that none can be printed.
            # Round 4 (G3a): and it travels as the refusal's `exits`, as argv.
            from . import temp_space_ledger
            raise temp_space_ledger.with_exits(ContractRefusal('refused', 'precondition', 'this attempt has no direct integration grant; for its ordinary settlement ' + ordinary_said(store, operands)),
                                        ordinary_exits(store, operands))
    # I141: A RETRY OF AN INTERRUPTED SETTLEMENT (its capacity hold recorded, its assignment ending not
    # yet confirmed) finishes that settlement below, the path it was on; it is never answered as finished here.
    finished = None if scheduler.settlement_pending(store, stage['attempt_id']) else _finish_cleanup_hold(store, control, operations, stage)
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
        _refuse_recovery_required(operands)
    review_cycles.end_retained_review(control, attempt_id=stage['attempt_id'])
    assignment = runtime['assignment']
    expected = attempts.assignment_of(control, stage['attempt_id'])
    if (expected is None or assignment['work_ref'] != {'authority_uuid': expected['authority_uuid'], 'work_id': stage['work_id']}
            or expected['work_id'] != stage['work_id'] or assignment['participant'] != expected['participant']
            or assignment['generation'] != expected['generation']):
        refuse('settled runtime and admitted assignment disagree')
    authority_ending = operations.release_settled_assignment(current['worker_id'], assignment, operation + ':authority-release')
    scheduler.confirm_settlement(store, stage['attempt_id'], assignment, authority_ending)
    # 05R: a managed apply the manager stopped over its temp space holds a
    # live target lease and an open capacity root that no report will ever
    # settle. Its failure settlement (cessation and no publication proved,
    # lease and capacity released) is this settlement's own step; it
    # releases the allocation itself, under its own reason.
    settle_failed = getattr(getattr(operations, 'integrator', None), 'settle_failed_apply', None) if stage['kind'] == 'integration' else None
    failed = None if settle_failed is None else settle_failed(stage)
    if failed is None:
        scheduler.release_settled(store, stage['attempt_id'], 'cleanup-retained')
    _clear_settled_hold(store, stage)
    result = dict(given, operation_id=operation, job_id=stage['job_id'], work_id=stage['work_id'],
                  stage_id=stage['stage_id'], episode=stage['episode'], attempt_id=stage['attempt_id'],
                  cleanup=cleanup, authority_ending=authority_ending, allocation=scheduler.allocation_of(store, stage['attempt_id']), recorded_at=store._now())
    if failed is not None:
        result['integration_failure'] = failed
    return store.transact(operation, KIND, signature, lambda _: result)



def _cancelled(store, stage):
    from . import cancellation
    return cancellation.fence_of(store, stage['job_id']) is not None


def _managed_root(store, stage):
    from .integration_capacity import root_of_allocation
    return None if stage['kind'] != 'integration' else root_of_allocation(store, stage['attempt_id'])


def _cancelled_cleanup(store, control, operations, stage, given, operation, signature, *, release_held):
    """06A (H1+H2) for ONE attempt of a cancelled Run, at the owner's request.

    The same cleanup the serving manager runs every tick, whatever any record
    says, then the capacity reconciliation the tick runs, then the final check
    from current facts (`cancellation.leftovers`). Anything still held refuses
    with the supported command for each leftover, as data."""
    from . import cancellation, projection
    from ..worker_manager.integration_retirement import _exit, _refusal
    record = cancellation.fence_of(store, stage['job_id'])
    reason = cancellation.order_reason(store, stage['job_id'], record)
    job = submission.job_of(store, stage['job_id'])
    options = {'release_held': True} if release_held else {}
    try:
        settle = getattr(operations, 'settle_unstarted_attempt', None)
        if settle is not None and cancellation.unstarted_settlement_owed(
                {'runtime': attempts_of(control, stage['attempt_id'])}, cancellation.targets_of(store, stage['job_id'])):
            # 06A r5 (H2): an attempt fenced before it started is ended by the fence's own owner (Work 030).
            settle(stage)
        if _managed_root(store, stage) is not None:
            # 06A r5 (H3): A MANAGED APPLY WHOSE TARGET ALREADY CARRIES ITS PUBLICATION is
            # settled by its integration's own recovery, never undone: the same exchange the
            # serving manager's tick owes this attempt (`projection.owed_exchange`), run here
            # first, exactly as the tick runs it before its cleanup.
            for act, owed in projection.owed_exchange(projection.stage_states(store, operations)):
                if act == 'conclude' and owed['attempt_id'] == stage['attempt_id']:
                    operations.conclude(owed, job)
        answer = operations.clean_up_cancelled(stage, job, reason=reason, **options)
    except ContractRefusal as refusal:
        answer = {'state': 'pending', 'why': str(refusal)}
    if answer is not None and answer.get('deferred') is True:
        return None
    held = projection.stage_states(store, operations)
    scheduler.reconcile_allocations(store, held)
    entry = held.get(stage['stage_id']) or {}
    if scheduler.settlement_pending(store, stage['attempt_id']) or cancellation.cancelled_ended_review(
            entry.get('cancellation'), entry.get('ending'), (entry.get('observed') or {}).get('runtime'),
            scheduler.allocation_of(store, stage['attempt_id'])):
        # I141: THE CAPACITY BELONGS TO AN ORDINARY SETTLEMENT, which it goes on to (the rules
        # `reconcile_allocations` defers to): an interrupted one already holding it for its exact
        # assignment ending (whether or not the review's ending has settled since), or the one a
        # held-unable review whose custody is settled still owes.
        return None
    axes = attempts_of(control, stage['attempt_id'])
    if axes is not None and axes['execution_runtime'] == 'not-started':
        axes = None
    left = [one for one in cancellation.leftovers(
        store, stage['job_id'], [(stage, axes)], facts_of=projection.facts_reader(control),
        integration_of=projection.integration_reader(operations)) if one['stage_id'] == stage['stage_id']]
    if left:
        holds = sorted({hold for one in left for hold in one['holds']})
        raise _refusal('refused', 'precondition',
                       f"the cancelled attempt {stage['attempt_id']} still holds {', '.join(holds)}"
                       + (f" ({answer['why']})" if answer and answer.get('why') else ''),
                       [_exit(one['label'], one['command'], one['text']) for item in left for one in item['exits']])
    if answer is not None and answer.get('state') == 'released' and cancellation.cleaned_of(store, stage['attempt_id']) is None:
        cancellation.record_cleaned(store, job_id=stage['job_id'], attempt_id=stage['attempt_id'], state='released',
                                    acted=answer.get('acted') is True)
    result = dict(given, operation_id=operation, job_id=stage['job_id'], work_id=stage['work_id'],
                  stage_id=stage['stage_id'], episode=stage['episode'], attempt_id=stage['attempt_id'],
                  cancelled_cleanup='done', allocation=scheduler.allocation_of(store, stage['attempt_id']),
                  recorded_at=store._now())
    return store.transact(operation, KIND, signature, lambda _: result)


def attempts_of(control, attempt_id):
    from ..worker_manager import attempts
    return attempts.attempt_runtime_of(control, attempt_id)


def _released_for_ending(store, control, attempt_id, runtime, operands, installed=None):
    """The allocation's ONE release for a committed direct-integration ending.

    05L: a scheduler sweep may already have released this capacity as
    `launch-failed-before-runtime`, from the runtime owner's recorded start
    failure. Both releases share one operation identity, so submitting
    `cleanup-retained` over it would collide. That existing release is
    validated and reused: it must be the released allocation of this attempt,
    and the runtime owner must record no runtime for it. Any other existing
    release goes to the scheduler, which replays an exact repeat and refuses a
    changed one.
    """
    current = scheduler.allocation_of(store, attempt_id)
    if (current is not None and current['allocation_state'] == 'released'
            and current['release_reason'] == 'launch-failed-before-runtime'):
        if runtime['runtime_id'] is not None:
            from ..worker_manager.integration_retirement import _exit, _refusal
            raise _refusal('refused', 'precondition', 'the allocation was released as launch-failed-before-runtime and the attempt '
                           'records runtime ' + str(runtime['runtime_id']) + '; the release and the runtime disagree, so nothing '
                           'is reused. No supported command resolves this; inspect the Run in status',
                           [_exit("status", _argv(installed, ["status"]), "list this instance's Runs")])
        return current
    if current is not None and current['allocation_state'] == 'recovery-required':
        # 05L: THE RELEASE GATE. `release_settled` refuses a recovery-required
        # allocation; the exceptions are the integration start recorded as
        # "nothing started" and the integration attempt whose exact runtime was
        # recorded absent, each with its retirement just committed.
        if not (_fenced(control, attempt_id) if runtime['runtime_id'] is None else runtime['execution_runtime'] == 'destroyed'):
            refuse(_recovery_required(operands, {'kind': 'integration'}))
        return scheduler.release(store, attempt_id, 'cleanup-retained')
    return scheduler.release_settled(store, attempt_id, 'cleanup-retained')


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
