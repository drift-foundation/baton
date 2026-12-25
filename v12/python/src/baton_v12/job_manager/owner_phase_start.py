"""Explicit owner selections, distinct from notes and automatic corrections.

The installed entry point holds the instance execution guard while preparing
custody. The Job journal reserves the selection before any cross-owner effect;
that reservation closes ordinary scheduling until admission completes.
"""

from ..records import read_rows
from ..contracts import ContractRefusal, digest
from ..worker_manager import boundaries
from . import episodes, job_control, main_thread, submission
from .store import job_signature

KIND = 'owner.start-phase'
INTENT = KIND + '.intent'
ENDING = 'owner-started'


def refuse(message):
    raise ContractRefusal('refused', 'precondition', message)


def recovered_producer(store, job_id, key):
    """084C3: the selected stage's frozen record (KEY among the Job's frozen stages) and the EXACT PRODUCER a recovery
    of it works on: the stage itself when it produces, the producer it judges when it is a review (`stage_roles.pair`),
    else `None`. One reader for the Start selection and the owner's failed-input recovery."""
    from . import stage_roles
    return producer_of(stage_roles.job_stages(store, job_id), key)


def producer_of(stages, key):
    """`recovered_producer` over frozen stage records STAGES."""
    from . import stage_roles
    selected = stage_roles.stage_of(stages, key)
    if selected is None:
        return None, None
    return selected, (selected if stage_roles.is_producer(selected) else
                      stage_roles.pair(stages, selected) if stage_roles.is_review(selected) else None)


def start_inputs(stages, kind):
    """09V: THE ONE answer to which owner inputs a Start of phase KIND takes, from the Job's frozen stage records
    STAGES (`stage_roles.job_stages`): `candidate`, an exact retained candidate (a producer's prepared correction, a
    review's adoption or re-review pin), and `verification`, an owner-verification document as a review's input.
    The pair an owner approval follows (`design_approval.retried_pair_of`: design-code/2's design and design review)
    retries against its own pinned checkpoint and takes no candidate. Start refuses by it (`require_inputs`) and a
    printed Start exit offers only what it takes (`start_words`)."""
    from . import design_approval, stage_roles
    frozen = stage_roles.stage_of(stages, kind)
    return dict(candidate=kind not in design_approval.retried_pair_of(stages),
                verification=frozen is not None and stage_roles.is_review(frozen))


def require_inputs(stages, kind, *, candidate):
    """Refuse a Start of phase KIND given an input it does not take (`start_inputs`)."""
    if candidate is not None and not start_inputs(stages, kind)['candidate']:
        refuse(f"{kind} Start takes no candidate: it retries against its own pinned checkpoint")


def start_words(stages, job_id, kind, selector, *, body):
    """The words of an owner Start of phase KIND for a printed exit: `--request-id` and `--body` (BODY its
    placeholder), with a review's re-review inputs exactly as `start_inputs` says the phase takes them."""
    takes = start_inputs(stages, kind)
    words = ["run", "start-phase", job_id, "--instance", selector, "--phase", kind, "--request-id", "<fresh-uuid>"]
    if takes["verification"]:
        words += (["--candidate", "<candidate.json>"] if takes["candidate"] else []) + ["--verification", "<verification.json>"]
    return words + ["--body", body]


def selections(store, job_id):
    return main_thread._records(store, KIND, job_id)


def pending(store, job_id):
    from . import start_withdrawal
    completed = {one['operation_id'] for one in selections(store, job_id)}
    completed.update(one['start_operation'] for one in main_thread._records(store, start_withdrawal.KIND, job_id))
    if retirement(store, job_id) is not None:
        return []
    return [one for one in main_thread._records(store, INTENT, job_id) if one['operation_id'] not in completed]


def retirement(store, job_id):
    """Job 039: the cancellation that permanently retired every unadmitted Start.

    `admit` refuses inside its own transaction once the Job is fenced, so an
    unadmitted selection can never run after a committed cancellation or
    deadline expiry. The fence is the durable recorded reason; an admitted
    Start is not pending and keeps the ordinary cancellation path.
    """
    from . import cancellation
    fence = cancellation.fenced(store._connection, job_id)
    if fence is None:
        return None
    return dict(state='retired-by-cancellation', trigger=fence.get('trigger', 'operator'),
                reason=fence['reason'], requested_at=fence['requested_at'])


def for_attempt(store, job_id, attempt_id):
    return next((one for one in selections(store, job_id) if one['attempt_id'] == attempt_id), None)


def current_episode(store, stage_id):
    history = episodes.episodes_of(store, stage_id)
    return history[-1] if history else None


def phase_matches(store, job_id, phase):
    """Resolve a phase instance through its frozen template role, not its name.

    Runtime kinds select built-in contracts; template role names are labels.
    Preserve kind/stage-id selectors for historical callers and refuse ambiguity.
    """
    from . import creation, templates
    rows = submission.stages_of(store, job_id)
    created = creation.created_job_of(store, job_id)
    names = {}
    # 084E1 (review r1 C-a): a team template's stage rows are keyed by its own stage ids, which select them directly;
    # only a built-in's historical rows (runtime kinds) are named through the built-in registry, which holds no team
    # version.
    if created is not None and created['template_version'] in templates.TEMPLATES:
        definition = templates.template_of(created['template_version'])
        names = {one['kind']: one['role'] for one in definition['roles']}
    return [row for row in rows if phase in (row['stage_id'], row['kind'], names.get(row['kind']))]


def selected_line(store, job_id, work_id):
    from .creation import run_scope_of
    from ..worker_manager.review_cycles import line_identity
    # Supplying the legacy identity is also important once a successor exists.
    return line_identity(store.authority_uuid, work_id, run_id=run_scope_of(store, job_id))


def request(store, authority, job_id, phase, *, operation_id, actor, body=None, candidate=None, evidence=(), provider=None, design_input=None):
    """Reserve a deliberate selection once; replay precedes admission guards."""
    actor = main_thread._actor(store, authority, actor)
    boundaries.identity(operation_id, 'Start operation')
    boundaries.identity(job_id, 'Start Job')
    boundaries.identity(phase, 'Start phase')
    if body is not None:
        body = main_thread._text(body)
    operands = dict(job_id=job_id, phase=phase, actor=actor, body=body,
                    candidate=candidate, evidence=list(evidence))
    if provider is not None:
        operands['provider'] = boundaries.text(provider, 'selected provider')
    operation = KIND + ':' + digest(dict(job_id=job_id, operation=operation_id))[7:]
    signature = job_signature(KIND, operands)
    found, previous = store.replay(operation, signature, kind=KIND)
    if found:
        return previous
    from . import manual_direction
    if manual_direction.adopting(candidate):
        manual_direction.verification(candidate, list(evidence), actor=actor)
    count = len(main_thread._messages(store, authority, job_id))

    def reserve(connection):
        from .run_replacement import require_unfenced
        require_unfenced(connection, job_id)
        rows = submission.stages_of(store, job_id)
        selected = phase_matches(store, job_id, phase)
        if len(selected) != 1:
            refuse('Start requires one unambiguous declared phase')
        stage = selected[0]
        from . import design_approval, stage_roles
        stages = stage_roles.job_stages(store, job_id)
        frozen = stage_roles.stage_of(stages, stage['kind']) or stage_roles.key_stage(stage['kind'])
        if not (stage_roles.is_producer(frozen) or stage_roles.is_review(frozen)):
            refuse('this Start contract serves a template\'s produce and review stages')
        require_inputs(stages, stage['kind'], candidate=candidate)
        designing, approval_review = design_approval.retried_pair(store, job_id)
        if stage['kind'] == design_approval.approved_producer(store, job_id):
            # The retry ruling: the approved producer resumes its draft against the original
            # brief. An approved checkpoint is final for this Job; a deliberate
            # change of base or objective uses derived Work, never a retry.
            if design_approval.continuation(store, job_id) is not None:
                refuse(f"this Job's stage {stage['kind']} has already been approved; a deliberate change of objective "
                       f"uses derived Work")
        from . import job_integration
        if job_integration.receipt_of(store, job_id) or job_integration.declined_of(store, job_id):
            refuse('Start cannot replace a final owner integration disposition')
        now = store._now()
        job_control.refuse_closed(connection, job_id, 'owner Start', now=now, stage_id=stage['stage_id'])
        if pending(store, job_id):
            refuse('another owner Start is pending; retry its exact operation')
        # The entire Job must be unallocated, including downstream execution.
        for row in rows:
            live = episodes.live_of(store, row['stage_id'])
            if live is not None:
                episodes._unheld(store, live, row['kind'])
        from . import publication_recovery
        for decision in publication_recovery.decisions_for(store, job_id):
            if publication_recovery.admission_of(store, decision['decision_id']) is not None or any(row['job_id'] == publication_recovery.recovery_job_id(decision['decision_id']) for row in submission.job_rows(store)):
                refuse('a publication recovery already admitted a successor')
        from . import failure_analysis, retained_recovery
        import json
        for row in connection.execute("SELECT result FROM operations WHERE kind=? AND state='committed'", (retained_recovery.SUCCESSOR_INTENT_KIND,)):
            intent = json.loads(row['result'])
            if intent['prior_job_id'] != job_id:
                continue
            failure = failure_analysis.failure_of(store, intent['failure_key'])
            if failure is None:
                refuse('verification recovery reservation lacks its retained failure')
            selectors = failure['selectors']
            producer = current_episode(store, failure['stage_id'])
            if (retained_recovery.successor_of(store, intent['decision_id']) is None or producer is None
                    or producer['attempt_id'] == selectors['attempt_id']):
                refuse('a verification recovery already reserved a successor')
        # A producer's Start also advances the review that judges it (`stage_roles.pair`).
        judged = {one['key'] for one in stages if stage_roles.is_review(one)
                  and (stage_roles.pair(stages, one) or {}).get('key') == stage['kind']}
        advances = [row for row in rows if row['stage_id'] == stage['stage_id'] or row['kind'] in judged]
        prior = {row['stage_id']: current_episode(store, row['stage_id']) for row in advances}
        if any(value is None for value in prior.values()):
            refuse('Start requires reconciled current episodes')
        if stage['kind'] == approval_review:
            from . import scheduler
            design = next(row for row in rows if row['kind'] == designing)
            producer = current_episode(store, design['stage_id'])
            allocation = scheduler.allocation_of(store, prior[stage['stage_id']]['attempt_id'])
            # Owner ruling 2026-12-07: a reviewer interrupted AFTER launch and
            # settled (`cleanup-retained`) retries exactly as a pre-launch
            # failure does; both releases are the reviewer's own positive ending.
            if (not design_input or producer is None
                    or producer['attempt_id'] != design_input['producer'] or design_approval.continuation(store, job_id)
                    or not allocation or allocation['allocation_state'] != 'released'
                    or allocation['release_reason'] not in ('launch-failed-before-runtime', 'cleanup-retained')):
                refuse(f"{approval_review} retry requires the current {designing} checkpoint and a released pre-launch failure or settled interruption")
        number = prior[stage['stage_id']]['episode'] + 1
        _, attempt_id = episodes.identities(store.authority_uuid, stage['stage_id'], number)
        record = dict(operands, operation_id=operation, signature=signature, stage_id=stage['stage_id'],
                    work_id=stage['work_id'], stage_kind=stage['kind'], kind=KIND, attempt_id=attempt_id, prior=prior,
                    thread_id=main_thread.identity(job_id), message_id=operation,
                    author=actor['participant'], after_messages=count,
                    sequence=connection.execute('SELECT coalesce(max(rowid),0)+1 FROM operations').fetchone()[0],
                    recorded_at=now)
        from .creation import run_scope_of
        if run_scope_of(store, job_id) is not None:
            record['line_id'] = selected_line(store, job_id, stage['work_id'])
        if stage['kind'] == approval_review:
            record['design_input'] = design_input
        # 084E1 (review r1 C-b): the phase's frozen kind (produce, review), which custody's Start reads rather than a
        # stage key (`worker_manager.owner_phase_start`).
        frozen, _ = recovered_producer(store, job_id, stage['kind'])
        if frozen is not None:
            record['stage_record_kind'] = frozen['kind']
        if candidate is not None and candidate.get('correction', False) is None:
            from . import stage_roles
            if frozen is None or not stage_roles.is_review(frozen) or not body or not evidence:
                refuse('candidate adoption requires review, an owner reason and exact verification evidence')
            _, producing = recovered_producer(store, job_id, stage['kind'])     # 084C3: the review's exact producer
            producer = next((row for row in rows if producing is not None and row['kind'] == producing['key']), None)
            record['producer'] = current_episode(store, producer['stage_id']) if producer else None
            if record['producer'] is None or record['producer']['attempt_id'] != candidate['attempt_id']:
                refuse('adoption candidate is not the current implementation attempt')
        from . import worker_inbox
        import json
        page = {'entries': [dict(worker_inbox._entry(record), sequence=worker_inbox.MAX_SEQUENCE)],
                'last_sequence': worker_inbox.MAX_SEQUENCE}
        if len(json.dumps(page).encode('utf-8')) > worker_inbox.MAX_BYTES:
            refuse('Start instruction and exact input references exceed the inbox delivery bound')
        return record

    result = store.transact(operation + ':intent', INTENT, job_signature(INTENT, operands), reserve)
    from . import start_withdrawal
    start_withdrawal.require_active(store, result)
    return result


def recovery_authorization(jobs, authority, selection):
    import json
    from . import creation, design_approval
    approval = design_approval.eligible(jobs, selection['job_id']) if design_approval.selected(jobs, selection['job_id']) else None
    created = creation.created_job_of(jobs, selection['job_id'])
    scope = approval['receipt']['assignment']['scope'] if approval else json.loads(created['resolution']).get('scope') if created else None
    return dict(actor=selection['actor'], scope=authority.project_work(selection['work_id'])['scope'],
        scope_paths=scope['work'] + scope['tests'] if scope else None,
        job=submission.job_of(jobs, selection['job_id']), creation=created,
        design=approval, rulings=design_approval.rulings(jobs, selection['job_id']))


def admit(store, custody, authority, selection):
    """Publish fresh episodes atomically after the installed custody preflight.

    Called only while holding the instance guard. No old receipt, ending,
    result, approval or verdict is edited or copied onto a fresh episode.
    """
    operation = selection['operation_id']
    found, previous = store.replay(operation, selection['signature'], kind=KIND)
    if found:
        return previous

    import json
    intent = store.operation_record(operation + ':intent')
    prepared = custody.operation_record('review-line.owner-start:' + operation)
    routed = authority.operation_result(operation)
    if (intent is None or intent['state'] != 'committed' or json.loads(intent['result']) != selection
            or prepared is None or prepared['state'] != 'committed' or routed is None):
        refuse('Start has no exact committed selection, custody preparation and Authority routing')
    from ..worker_manager import implementation_recovery
    recovered = implementation_recovery.of_operation(custody, operation, selection=selection)

    from . import manual_direction
    adoption = None
    if manual_direction.handing_in(custody, selection['candidate']):
        # 0A7: a never-published writer's hand-in; custody's Start froze its checkpoint at the candidate head.
        retained = manual_direction.handed_in(custody, selection['candidate'])
        adoption = dict(custody=retained, checkpoint_id=retained['checkpoint_id'],
            verification=manual_direction.verification(selection['candidate'], selection['evidence'], actor=selection['actor']))
    elif manual_direction.recovering(custody, selection['candidate']):
        row = custody.operation_record(implementation_recovery.REVIEW_KIND + ':' + operation)
        if row is None or row['state'] != 'committed':
            refuse('manual adoption has no validated retained custody')
        retained = json.loads(row['result'])
        from ..worker_manager import review_cycles
        line = review_cycles.line_of(custody, retained['line_id'])
        checkpoint = review_cycles.checkpoint_of(custody, line['current_checkpoint_id'])
        if any(checkpoint['evidence'][k] != selection['candidate'][k] for k in ('base', 'head')):
            refuse('manual adoption checkpoint differs from selected candidate')
        if retained['authority_context'] != recovery_authorization(store, authority, selection):
            refuse('manual adoption authority or approved scope changed before admission')
        adoption = dict(custody=retained, checkpoint_id=checkpoint['checkpoint_id'],
            verification=manual_direction.verification(selection['candidate'], selection['evidence'], actor=selection['actor']))

    def advance(connection):
        from . import start_withdrawal
        start_withdrawal.require_active(store, selection)
        now = store._now()
        job_control.refuse_closed(connection, selection['job_id'], 'owner Start', now=now, stage_id=selection['stage_id'])
        if selection.get('design_input'):
            from . import design_approval
            from ..worker_manager import review_cycles
            pin = selection['design_input']
            retained = json.loads(prepared['result'])
            line = review_cycles.line_of(custody, retained['line_id'])
            designing, _ = design_approval.retried_pair(store, selection['job_id'])
            design = next(row for row in submission.stages_of(store, selection['job_id']) if row['kind'] == designing)
            producer = current_episode(store, design['stage_id'])
            if (line['current_checkpoint_id'] != pin['checkpoint_id'] or line['state'] != 'review-ready'
                    or producer is None or producer['attempt_id'] != pin['producer'] or design_approval.continuation(store, selection['job_id'])):
                refuse('the selected design changed before Start admission')
        if recovered is not None:
            context = recovery_authorization(store, authority, selection)
            if (context != recovered['authority_context'] or
                    not authority.holds_capability(selection['actor']['participant'], 'start-phase', scope=context['scope'])):
                refuse('recovery authority or approved scope changed before Start admission')
        if adoption is not None:
            producer = current_episode(store, selection['producer']['stage_id'])
            if producer != selection['producer']:
                refuse('manual adoption producer was superseded before admission')
        for stage_id, prior in selection['prior'].items():
            current = current_episode(store, stage_id)
            if current != prior:
                refuse('the selected episode changed before Start admission')
            episodes._unheld(store, current, 'selected')
        opened = {}
        for stage_id, prior in selection['prior'].items():
            number = prior['episode'] + 1
            offer, attempt = episodes.identities(store.authority_uuid, stage_id, number)
            connection.execute('UPDATE episodes SET ended_state=?,ended_revision=?,ended_at=? WHERE stage_id=? AND episode=? AND ended_state IS NULL',
                               (ENDING, number, now, stage_id, prior['episode']))
            connection.execute('INSERT INTO episodes(stage_id,episode,offer_id,attempt_id,opened_at,incarnation) VALUES(?,?,?,?,?,?)',
                               (stage_id, number, offer, attempt, now, store.incarnation))
            opened[stage_id] = dict(episode=number, attempt_id=attempt, offer_id=offer)
        result = dict(selection, opened=opened, admitted_at=now)
        if recovered is not None:
            result['recovery_input'] = recovered
        if adoption is not None:
            result['adoption'] = adoption
        return result
    return store.transact(operation, KIND, selection['signature'], advance)


QUEUE = KIND + '.request'
ANSWER = KIND + '.answer'


def request_identity(operands):
    return QUEUE + ':' + digest(dict(job_id=operands['job_id'], operation=operands['operation_id']))[7:]


def enqueue(store, instance, operands):
    """A request to the existing manager, not an admission or a new scheduler."""
    identity = request_identity(operands)
    request = dict(request_id=identity, instance=str(instance), operands=operands)
    from . import start_withdrawal
    def active_request(value):
        withdrawal = start_withdrawal.withdrawal_of(store, start_withdrawal.target_operation(operands['job_id'], operands['operation_id']))
        if withdrawal is not None:
            refuse('Start permanently fenced: ' + withdrawal['state'] + '; recovery ' + withdrawal['operation_id'])
        return value
    # Existing signatures are checked before retirement; new queue/retry
    # records check the fence inside their own commit transaction as well.
    original = store.transact(identity, QUEUE, job_signature(QUEUE, request), lambda _: active_request(request))
    request = active_request(original)
    retry = 0
    while (answer := request_answer(store, request)) is not None and 'refusal' in answer:
        retry += 1
        request = dict(original, request_id=identity + ':retry:' + str(retry))
        request = store.transact(request['request_id'], QUEUE, job_signature(QUEUE, request), lambda _: active_request(request))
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
            refuse('queued Start answer has no matching admission receipt')
        return {'receipt': receipt}
    return answer


def queued(store):
    """047: derived once per store change (`journal_memo`)."""
    from .projection_cache import journal_memo
    return journal_memo(store, "owner_phase_start.queued", _queued)


def _queued(store):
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


def acknowledge(store, request, answer, record, *, what, stream=None):
    """Record one performed request's answer; a failure stays the request's own.

    Job 00L. The performed act is journalled under its own operation and an
    exact retry replays it, so a refusal while recording THIS acknowledgment
    after a committed action must not stop the serving manager, repeat the act
    or silently hide what was committed. The first failure is answered by a
    bounded fallback refusal that exposes the affected request and names the
    runnable fix; if even that cannot be recorded, the request stays queued for
    the next serving pass and the reason is reported, never raised.
    """
    import sys
    import traceback
    from ..contracts import ContractRefusal
    out = stream if stream is not None else sys.stderr
    try:
        return record(store, request, answer)
    except Exception as failure:                             # noqa: BLE001
        traceback.print_exc(file=out)
        head = ('refusal' if isinstance(failure, ContractRefusal)
                else type(failure).__name__)
        fallback = {'refusal': dict(category='ambiguous', code='operation', message=(
            f"the serving manager performed {what} request {request['request_id']} and could not record "
            f"its acknowledgment ({head}: {str(failure)[:1024]}); any committed receipt and effects are "
            f"retained -- run the same command again to read the recorded outcome"))}
        try:
            return record(store, request, fallback)
        except Exception:                                    # noqa: BLE001
            traceback.print_exc(file=out)
            print(f"{what} request {request['request_id']}: no acknowledgment could be confirmed "
                  f"recorded; if it is still unanswered the next serving pass retries it",
                  file=out, flush=True)
            return None
