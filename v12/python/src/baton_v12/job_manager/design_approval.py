"""SCH-2n: an owner decision and its single same-Job code continuation.

The Job transaction owns approval, epoch invalidation and launch authorization.
Custody owns the accepted design and the subsequent writer. Historical decisions
are immutable, and replay never writes the current continuation.
"""

from ..records import read_rows
import json

from ..contracts import ContractRefusal, canonical_text, digest
from ..worker_manager import boundaries, review_cycles
from . import creation, episodes, job_control, main_thread, role_contract, templates
from .store import job_signature

APPROVE = 'design.approve'
OPEN = 'design.open'
LAUNCH = 'design.launch'


def refuse(message):
    raise ContractRefusal('refused', 'precondition', message)


def selected(store, job_id):
    return creation.template_version_of(store, job_id) in (role_contract.DESIGN_TEMPLATE, role_contract.DESIGN_TEMPLATE_2)


def continuation(store, job_id):
    row = read_rows(store._connection, 'design_continuations', equal=(('job_id', job_id),)).fetchone()
    if row is None:
        return None
    return {key: json.loads(row[key]) if key in ('receipt', 'chains', 'invalidations', 'opened', 'launched') and row[key] is not None else row[key] for key in row.keys()}


def rulings(store, job_id):
    records = sorted((r for kind in (main_thread.RULING, main_thread.DECISION) for r in main_thread._records(store, kind, job_id) if 'supersedes' in r), key=lambda r: r['sequence'])
    replaced = {target for r in records for target in r['supersedes']}
    return [dict(message_id=r['message_id'], content_digest=digest(r), record=r) for r in records if r['message_id'] not in replaced and not r.get('withdrawal')]


def ruling_event(store, record):
    """Called in the SAME transaction that commits a standing ruling event."""
    state = continuation(store, record['job_id'])
    if state is None or state['launched'] is not None:
        return
    event = record['message_id']
    if event in state['invalidations'] or not set(record['supersedes']).intersection(state['chains']):
        return
    state['chains'].append(event)
    state['invalidations'].append(event)
    store._connection.execute('UPDATE design_continuations SET epoch = epoch + 1, chains = ?, invalidations = ? WHERE job_id = ?',
        (canonical_text(state['chains']), canonical_text(state['invalidations']), record['job_id']))


def design(store, custody, job_id):
    if not selected(store, job_id):
        refuse('Job did not select the design-code template at creation')
    state = continuation(store, job_id)
    if state:
        return state['receipt']['design']
    pair = episodes._stored_pair(store, job_id, design=True)
    live = episodes.live_of(store, pair['review']['stage_id'])
    if live is None:
        refuse('design has no review episode')
    attachment = review_cycles.review_for_attempt(custody, attempt_id=live['attempt_id'], generation=_generation(custody, live['attempt_id']))
    if attachment is None:
        refuse('design has no independent review attachment')
    verdict_id = 'verdict-' + digest(dict(attachment_id=attachment['attachment_id'], disposition='accepted'))[7:]
    verdict = review_cycles.verdict_of(custody, verdict_id)
    checkpoint = review_cycles.checkpoint_of(custody, verdict['checkpoint_id'])
    if (verdict['disposition'] != 'accepted' or verdict['work_id'] != pair['implementation']['work_id'] or verdict['authority_uuid'] != store.authority_uuid):
        refuse('design requires its matching accepted independent verdict')
    writer = review_cycles.writer_of(custody, checkpoint['writer_id'])
    if writer['runtime_attempt_id'] != episodes.live_of(store, pair['implementation']['stage_id'])['attempt_id']:
        refuse('verdict does not review this Job design attempt')
    return dict(work_id=verdict['work_id'], checkpoint_id=checkpoint['checkpoint_id'], line_id=checkpoint['line_id'],
                head=checkpoint['evidence']['head'], tree=checkpoint['evidence']['tree'], verdict_id=verdict_id,
                implementation_episode=episodes.live_of(store, pair['implementation']['stage_id'])['episode'], review_episode=live['episode'])


def _generation(custody, attempt):
    from ..worker_manager.attempts import assignment_of
    return assignment_of(custody, attempt)['generation']


def proposal(store, custody, job_id, assignment):
    """Display the complete operands before an owner approves them."""
    assignment = boundaries.document(assignment, 'implementation assignment', required=('statement', 'scope', 'verification'),
                                     optional=('tier', 'tier_reason'))
    main_thread._text(assignment['statement'])
    # 05C (SCH-3c, clarification 8): a design may propose the code phase's
    # starting cost tier with a one-line reason; recorded at approval, and an
    # owner --tier always overrides it.
    if 'tier' in assignment or 'tier_reason' in assignment:
        from . import cost_tier
        # 05Q (review r2): against the tiers the active pool generation froze
        # (this also runs inside the approval's transaction: no catalog file).
        cost_tier.check_tier(assignment.get('tier'), 'a design-proposed tier', tiers=cost_tier.facts(store)['tiers'],
                             instance=cost_tier.facts(store).get('instance'))
        reason = assignment.get('tier_reason')
        if type(reason) is not str or not reason.strip() or '\n' in reason or len(reason) > 200:
            refuse('a design-proposed tier carries tier_reason, one nonblank line of at most 200 characters')
    templates._scope(assignment['scope'], job_id)
    creation._verification(assignment['verification'])
    state = continuation(store, job_id)
    return dict(job_id=job_id, epoch=0 if state is None else state['epoch'], design=design(store, custody, job_id),
                assignment=assignment, rulings=rulings(store, job_id))


def _current_design(custody, expected):
    checkpoint = review_cycles.checkpoint_of(custody, expected['checkpoint_id'])
    line = review_cycles.line_of(custody, expected['line_id'])
    verdict = review_cycles.verdict_of(custody, expected['verdict_id'])
    if (line['current_checkpoint_id'] != checkpoint['checkpoint_id'] or line['state'] not in ('accepted', 'correction-ready')
            or checkpoint['state'] != 'frozen' or checkpoint['line_id'] != expected['line_id']
            or checkpoint['evidence']['head'] != expected['head'] or checkpoint['evidence']['tree'] != expected['tree']
            or verdict['checkpoint_id'] != checkpoint['checkpoint_id'] or verdict['work_id'] != expected['work_id']
            or verdict['disposition'] != 'accepted'):
        refuse('stale design or foreign/non-accepted verdict')


def before_commit(receipt):
    """Deterministic interruption seam; exceptions roll back the complete pair."""


def after_commit(receipt):
    """Lost-reply seam: no scheduling or external effect has occurred here."""


def approve(store, custody, authority, request, *, actor):
    actor = main_thread._actor(store, authority, actor)
    routing = authority.native_routing()
    if routing is None or actor['participant'] != routing['decision_recipient']:
        refuse('approve-design requires the authenticated configured owner')
    request = boundaries.document(request, 'design approval', required=('job_id', 'epoch', 'design', 'assignment', 'rulings'))
    job_id = request['job_id']
    if type(request['epoch']) is not int or request['epoch'] < 0:
        refuse('approval epoch must be a nonnegative integer')
    operands = dict(request, owner=actor)
    operation = f'{APPROVE}:{job_id}:{request["epoch"]}'
    signature = job_signature(APPROVE, operands)
    # Authentication precedes replay. Current eligibility follows replay.
    found, result = store.replay(operation, signature, kind=APPROVE)
    if found:
        return result
    if not selected(store, job_id):
        refuse('Job did not select design-code at creation')
    proposed = proposal(store, custody, job_id, request['assignment'])
    if request != proposed:
        refuse('stale or unknown approval epoch, design, assignment or ruling snapshot')
    _current_design(custody, request['design'])

    def act(connection):
        state = continuation(store, job_id)
        if state is not None and state['launched'] is not None:
            refuse('code continuation already authorized')
        if request != proposal(store, custody, job_id, request['assignment']):
            refuse('approval epoch or ruling snapshot changed before commit')
        _current_design(custody, request['design'])
        receipt = dict(operands, receipt_id=operation, recorded_at=store._now())
        if type(request['assignment'].get('tier')) is int:
            # 05Q (review r2): the tier scale the proposed tier means
            # something on; under another catalog version it is ignored.
            from . import cost_tier
            receipt['tier_catalog_version'] = cost_tier.facts(store)['version']
        if state is None:
            connection.execute('INSERT INTO design_continuations (job_id, epoch, receipt, chains, invalidations) VALUES (?, 0, ?, ?, ?)',
                (job_id, canonical_text(receipt), canonical_text([r['message_id'] for r in request['rulings']]), '[]'))
        else:
            connection.execute('UPDATE design_continuations SET receipt = ?, chains = ? WHERE job_id = ?',
                (canonical_text(receipt), canonical_text([r['message_id'] for r in request['rulings']]), job_id))
        before_commit(receipt)
        return receipt
    result = store.transact(operation, APPROVE, signature, act)
    after_commit(result)
    return result


def eligible(store, job_id):
    state = continuation(store, job_id)
    if state is None or state['receipt']['epoch'] != state['epoch']:
        refuse('design approval required at the current epoch')
    active = {r['message_id']: r['content_digest'] for r in rulings(store, job_id)}
    if state['launched'] is None and any(active.get(r['message_id']) != r['content_digest'] for r in state['receipt']['rulings']):
        refuse('a bound ruling is no longer current')
    return state


def reconcile(store, custody):
    for row in store._connection.execute('SELECT job_id FROM design_continuations WHERE opened IS NULL').fetchall():
        try:
            _open(store, custody, row['job_id'])
        except ContractRefusal:
            continue


def _open(store, custody, job_id):
    state = eligible(store, job_id)
    receipt = state['receipt']
    expected = receipt['design']
    _current_design(custody, expected)
    pair = episodes._stored_pair(store, job_id, design=True)
    live = {kind: episodes.live_of(store, stage['stage_id']) for kind, stage in pair.items()}
    for kind, value in live.items():
        if value['episode'] != expected[kind + '_episode']:
            refuse('design episodes changed before continuation')
        episodes._unheld(store, value, kind)
    closed = job_control.closed_of(store, job_id, store._now())
    if closed is not None:
        refuse(job_control.closed_message(closed, 'opening code continuation'))
    # Custody commits independently and replays; no writer can launch until
    # this Job transaction opens the successor episodes and authorizes launch.
    review_cycles.hold_design_continuation(custody, receipt=receipt)
    operation = OPEN + ':' + job_id
    def act(connection):
        current = eligible(store, job_id)
        if current['receipt'] != receipt:
            refuse('approval changed before episode admission')
        job_control.refuse_closed(connection, job_id, 'opening code continuation', now=store._now())
        for kind, value in live.items():
            if episodes.live_of(store, value['stage_id']) != value:
                refuse('design episode changed before admission')
            episodes._unheld(store, value, kind)
        opened = {}
        from .submission import stages_of
        explicit = any(s['kind'] == 'design' for s in stages_of(store, job_id))
        if explicit:
            for stage in stages_of(store, job_id):
                if stage['kind'] in ('implementation', 'review'):
                    value = episodes.live_of(store, stage['stage_id'])
                    opened[stage['kind']] = dict(stage_id=stage['stage_id'], episode=value['episode'], attempt_id=value['attempt_id'])
        for kind, value in (() if explicit else live.items()):
            number = value['episode'] + 1
            offer, attempt = episodes.identities(store.authority_uuid, value['stage_id'], number)
            connection.execute('UPDATE episodes SET ended_state = ?, ended_revision = ?, ended_at = ? WHERE stage_id = ? AND episode = ?',
                (episodes.CORRECTION_ENDING, number, store._now(), value['stage_id'], value['episode']))
            connection.execute('INSERT INTO episodes (stage_id, episode, offer_id, attempt_id, opened_at, incarnation) VALUES (?, ?, ?, ?, ?, ?)',
                (value['stage_id'], number, offer, attempt, store._now(), store.incarnation))
            opened[kind] = dict(stage_id=value['stage_id'], episode=number, attempt_id=attempt)
        connection.execute('UPDATE design_continuations SET opened = ? WHERE job_id = ?', (canonical_text(opened), job_id))
        return dict(job_id=job_id, opened=opened)
    return store.transact(operation, OPEN, job_signature(OPEN, dict(job_id=job_id)), act)


def authorize_launch(store, stage):
    state = continuation(store, stage['job_id'])
    record = creation.created_job_of(store, stage['job_id'])
    if record and record['template_version'] == role_contract.DESIGN_TEMPLATE_2 and stage['kind'] == 'implementation':
        eligible(store, stage['job_id'])
        if state['opened'] is None:
            refuse('approved phase continuation is not open')
    if state is None or state['opened'] is None or stage['attempt_id'] != state['opened']['implementation']['attempt_id']:
        return
    operation = LAUNCH + ':' + stage['job_id']
    def act(connection):
        current = eligible(store, stage['job_id'])
        job_control.refuse_closed(connection, stage['job_id'], 'launching approved code', now=store._now())
        result = dict(job_id=stage['job_id'], attempt_id=stage['attempt_id'], receipt_id=current['receipt']['receipt_id'])
        connection.execute('UPDATE design_continuations SET launched = ? WHERE job_id = ?', (canonical_text(result), stage['job_id']))
        return result
    return store.transact(operation, LAUNCH, job_signature(LAUNCH, dict(attempt_id=stage['attempt_id'])), act)
