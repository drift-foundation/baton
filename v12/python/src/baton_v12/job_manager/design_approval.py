"""SCH-2n, generalised (084E1, DESIGN SCH-2n amendment 2026-12-20): an owner approval and its one continuation.

THE APPROVAL IS A FIELD, NOT A PHASE. A template marks at most one stage `"approval": "owner"`; after that stage
succeeds the Run waits for the owner. Which stage, and what runs next, come from the Job's frozen stage records
(`stage_roles`), never from a stage key or role word. The approved stage is a REVIEW (the approval binds its exact
accepted verdict; design-code/1 and /2) or a PRODUCER (no verdict: the producer's frozen checkpoint; Drift's
design), once it completed: a producer stopped at a question is answered by its review, never approved. The binding
names the next assignment: stage key, role, tier, the worker its slot is bound to (bound first when the approval
commits, so the reservation keeps it), that worker's provider and `model@level` (the tier map's entry, else its own
composed selection), the Job's work and test scope and its verification; the launch runs exactly it. No
design-proposed tier is recorded (O12).

The Job transaction owns approval, epoch invalidation and launch authorization. Custody owns the approved checkpoint
and the subsequent writer. Historical decisions are immutable, and replay never writes the current continuation.
The journal kinds, the `design_continuations` table and the receipt's `design` member (the approved checkpoint,
read by custody's `review_cycles.hold_design_continuation`) keep their recorded names.
"""

from ..records import read_rows
import json

from .. import command_line
from ..contracts import ContractRefusal, canonical_text, digest
from ..provider_policy import assignment as _assignment
from ..worker_manager import boundaries, review_cycles
from . import creation, episodes, job_control, main_thread, native_handoffs, stage_roles
from .store import job_signature

APPROVE = 'design.approve'
OPEN = 'design.open'
LAUNCH = 'design.launch'
STALE = 'design.stale'
# The members of the next assignment an approval binds (DESIGN SCH-2n amendment): one contract, the worker's prompt's
# too (`provider_policy.assignment`).
ASSIGNMENT = _assignment.APPROVAL_ASSIGNMENT


def refuse(message):
    raise ContractRefusal('refused', 'precondition', message)


def _stages(store, job_id):
    """The Job's frozen stage records (`stage_roles.job_stages`: its retry lineage's retained resolution, else the
    records its submission carries; no task bytes read). FAIL CLOSED: when they mark no approval (or cannot be read)
    but the lineage's admitted built-in version marks one, that version's packaged records hold, so a store whose
    records and version disagree never drops the owner's approval."""
    try:
        stages = stage_roles.job_stages(store, job_id)
    except ContractRefusal:
        stages = ()
    if any(stage_roles.approval_after(one) for one in stages):
        return stages
    origin = stage_roles.origin_job(store, job_id)
    packaged = stage_roles.TEMPLATE_STAGES.get(None if origin is None else creation.template_version_of(store, origin), ())
    return packaged if any(stage_roles.approval_after(one) for one in packaged) else stages


def approving(store, job_id):
    """The stage the owner approves after (`stage_roles.approval_after`), or None."""
    return next((one for one in _stages(store, job_id) if stage_roles.approval_after(one)), None)


def continued(store, job_id):
    """`(approved stage, next stage)`: the stage marked for approval and the stage that runs after it; the next is
    None when the approval follows the last stage (design-code/1: its continuation reopens the approved pair)."""
    stages = _stages(store, job_id)
    stage = next((one for one in stages if stage_roles.approval_after(one)), None)
    return stage, (None if stage is None else stage_roles.next_stage(stages, stage))


def _target(store, job_id):
    """The stage the approved continuation runs: the next stage, else (design-code/1) the producer the approved review
    judges."""
    stages = _stages(store, job_id)
    stage, following = continued(store, job_id)
    return following or stage_roles.pair(stages, stage)


def retried_pair(store, job_id):
    """`(producer key, review key)`: the pair an owner approval follows when a later stage continues it (design-code/2's
    design and design review) -- the pair an owner Start corrects or retries before the approval opens its
    continuation -- else `(None, None)`: an approval after a producer, or one whose continuation reopens the pair
    itself (design-code/1)."""
    return retried_pair_of(_stages(store, job_id))


def retried_pair_of(stages):
    """`retried_pair` over frozen stage records STAGES (`stage_roles.job_stages`, or a template's packaged records):
    the approval review a later stage continues (`stage_roles.approval_review`) and the producer it judges."""
    review = stage_roles.approval_review(stages)
    producer = None if review is None else stage_roles.pair(stages, review)
    return (None, None) if producer is None else (producer['key'], review['key'])


def approved_producer(store, job_id):
    """The key of the producer whose checkpoint the approval binds when a later stage continues it (the approved
    producer itself, or the producer the approved review judges), else None: once approved, it is final for the
    Job."""
    stage, following = continued(store, job_id)
    if stage is None or following is None:
        return None
    if stage_roles.is_producer(stage):
        return stage['key']
    return retried_pair(store, job_id)[0]


def selected(store, job_id):
    return approving(store, job_id) is not None


def _unselected(job_id):
    refuse(f"Job {job_id} has no stage marked \"approval\": \"owner\" in its template, so it has no owner approval")


def _named(stage):
    return f"stage {stage['key']} ({stage['name']})"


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
    """The approved checkpoint's binding: after a review, its exact accepted verdict and the checkpoint it judged;
    after a producer, the producer's own frozen checkpoint (no verdict)."""
    stage = approving(store, job_id)
    if stage is None:
        _unselected(job_id)
    state = continuation(store, job_id)
    if state:
        return state['receipt']['design']
    if stage_roles.is_producer(stage):
        return _producer_checkpoint(store, custody, job_id, stage)
    pair = episodes._stored_pair(store, job_id, design=True)
    live = episodes.live_of(store, pair['review']['stage_id'])
    if live is None:
        refuse(f"{_named(stage)} has no review episode")
    attachment = review_cycles.review_for_attempt(custody, attempt_id=live['attempt_id'], generation=_generation(custody, live['attempt_id']))
    if attachment is None:
        refuse(f"{_named(stage)} has no independent review attachment yet; the approval follows its accepted verdict")
    verdict_id = 'verdict-' + digest(dict(attachment_id=attachment['attachment_id'], disposition='accepted'))[7:]
    verdict = review_cycles.verdict_of(custody, verdict_id)
    checkpoint = review_cycles.checkpoint_of(custody, verdict['checkpoint_id'])
    if (verdict['disposition'] != 'accepted' or verdict['work_id'] != pair['implementation']['work_id'] or verdict['authority_uuid'] != store.authority_uuid):
        refuse(f"{_named(stage)} requires its matching accepted independent verdict")
    writer = review_cycles.writer_of(custody, checkpoint['writer_id'])
    if writer['runtime_attempt_id'] != episodes.live_of(store, pair['implementation']['stage_id'])['attempt_id']:
        refuse(f"the verdict does not review this Job's attempt of the stage {_named(stage)} judges")
    return dict(work_id=verdict['work_id'], checkpoint_id=checkpoint['checkpoint_id'], line_id=checkpoint['line_id'],
                head=checkpoint['evidence']['head'], tree=checkpoint['evidence']['tree'], verdict_id=verdict_id,
                implementation_episode=episodes.live_of(store, pair['implementation']['stage_id'])['episode'], review_episode=live['episode'])


def _stage_row(store, job_id, stage):
    from .submission import stages_of
    row = next((one for one in stages_of(store, job_id) if one['kind'] == stage['key']), None)
    if row is None:
        refuse(f"Job {job_id} holds no {_named(stage)}")
    return row


def _producer_checkpoint(store, custody, job_id, stage):
    """An approval after a PRODUCER binds the checkpoint its live attempt froze, which no review has judged."""
    row = _stage_row(store, job_id, stage)
    live = episodes.live_of(store, row['stage_id'])
    if live is not None and native_handoffs.yield_of(store, row['stage_id'], live['episode']) is not None:
        refuse(f"{_named(stage)} stopped at a question, which its review answers; the approval follows its completed "
               f"checkpoint")
    if live is None or not _completed(store, row['stage_id'], live['episode']):
        refuse(f"{_named(stage)} has not completed: the approval follows its settled, successful ending")
    writer = None if live is None else review_cycles.writer_for_attempt(
        custody, attempt_id=live['attempt_id'], generation=_generation(custody, live['attempt_id']))
    line = None if writer is None else review_cycles.line_of(custody, writer['line_id'])
    checkpoint = (None if line is None or line['current_checkpoint_id'] is None
                  else review_cycles.checkpoint_of(custody, line['current_checkpoint_id']))
    if checkpoint is None or checkpoint['writer_id'] != writer['writer_id'] or checkpoint['state'] != 'frozen':
        refuse(f"{_named(stage)} has frozen no checkpoint yet; the approval follows its checkpoint")
    return dict(work_id=line['work_id'], checkpoint_id=checkpoint['checkpoint_id'], line_id=line['line_id'],
                head=checkpoint['evidence']['head'], tree=checkpoint['evidence']['tree'],
                implementation_episode=live['episode'])


def _completed(store, stage_id, episode):
    """Whether the episode's ending is settled and successful: its obligation froze a `completed` result and its
    settlement records no failed managed verification or cancellation (`ending.ending_of`)."""
    from . import ending
    held = ending.ending_of(store, stage_id, episode)
    settled = None if held is None else held['settlement']
    return (settled is not None and held['intent']['disposition'] == 'completed'
            and settled['evidence'].get('outcome') not in ('managed-verification-failed', 'cancelled'))


def _generation(custody, attempt):
    from ..worker_manager.attempts import assignment_of
    return assignment_of(custody, attempt)['generation']


def _slot_worker(store, job_id, target):
    """The worker the continued stage runs on: the Run's binding of its slot; else the one worker the role could take
    now (`worker_lock.reassign_target`: eligible, kept by a fresh choice, open and unlocked), which `approve` binds in
    its own transaction (`_bind_first`), so the reservation keeps it (a bound slot takes its worker or refuses)."""
    from . import cost_tier, scheduler, worker_lock
    bound = scheduler.slot_assignment(store, job_id, cost_tier.slot(target))
    if bound is not None:
        return bound['worker_id']
    row = scheduler.effective_stage(dict(_stage_row(store, job_id, target)), scheduler.active_pool_document(store))
    found = worker_lock.reassign_target(store, row, set())
    if found is None:
        refuse(f"no worker can take {_named(target)} now: none is eligible, or every eligible one is locked or closed; "
               f"run status names why, and the approval is written once one can")
    return found


def running(store, worker_id, tier, *, selection=None, pool=None, mapped=True):
    """`(provider, model@level)` an assignment of WORKER_ID at TIER runs: SELECTION (the attempt's or the worker's
    composed selection, model as configured: `model_catalog.spelled`), else -- MAPPED -- the active tier map's entry for
    the worker's provider at TIER, else the worker's own selection as POOL (a generation's workers by id; the active one
    by default) froze it (`scheduler.identity_of`)."""
    from . import cost_tier, model_catalog, scheduler
    if selection is not None:
        return selection['provider'], model_catalog.spelled(dict(model=selection['requested_model'], level=selection['reasoning_level']))
    worker = (cost_tier._pool(store) if pool is None else pool).get(worker_id) or {}
    provider = worker.get('provider')
    entry = model_catalog.tier_entry(cost_tier.tier_map(store), provider, tier) if provider and mapped else None
    return provider, (model_catalog.spelled(entry) if entry else scheduler.identity_of(worker)['model'])


def assignment(store, job_id, *, worker_of=None):
    """The next assignment the approval binds (`ASSIGNMENT`), from frozen facts only: the continued stage's key and
    role; its tier (its own `tier`, else the Run's default tier, `cost_tier.start_of`); the worker its slot binds
    (`_slot_worker`) and what that worker runs at that tier (`running`: the tier map's entry, else its composed
    selection, its configured worker read through WORKER_OF, the deployment's one lookup the CLI passes); the Job's work and test scope (its retry lineage's retained resolution) and
    its verification argv. Scope and verification are None for a Job submitted directly with no task of its own: its
    delivery's installed scope and verification apply, unchanged."""
    from . import cost_tier
    target = _target(store, job_id)
    if target is None:
        refuse(f"Job {job_id}'s approval is followed by no stage to continue")
    row = _stage_row(store, job_id, target)
    tier, _ = cost_tier.stage_tier(target, cost_tier.start_of(store, row['work_id'], job_id))
    worker = _slot_worker(store, job_id, target)
    mapped = cost_tier.tier_map(store) is not None
    # The worker's own composed selection (`provider_contract.selection`, the model exactly as configured).
    configured = None if mapped or worker_of is None else worker_of(worker)
    selection = (((configured or {}).get('deployment') or {}).get('provider_contract') or {}).get('selection')
    provider, model = running(store, worker, tier, selection=selection)
    origin = stage_roles.origin_job(store, job_id)
    scope = None if origin is None else creation.resolution_of(store, origin)['scope']
    return dict(stage=target['key'], role=target['role'], tier=tier, worker=worker, provider=provider, model=model,
                scope=None if scope is None else {'work': list(scope['work']), 'tests': list(scope['tests'])},
                verification=creation.job_verification_of(store, job_id))


def exits(job_id, *, instance='<instance>'):
    """The owner's two approval commands, as (label, words): each the exact words of an installed command
    (`approval_exits`)."""
    return [('write the approval document (save its output as the file you approve)', ['run', 'approval', job_id, '--instance', instance]),
            ('approve exactly that document', ['run', 'approve', job_id, '--instance', instance, '--document', '<approval.json>'])]


def approval_exits(job_id, *, instance='<instance>'):
    """`exits` as structured exits (`baton_v12.exits`): each the installed command's argv, a template's words to
    fill named -- what a refusal carries and the status read publishes."""
    from .. import exits as _exits
    return [_exits.exit(label, command_line.argv(words), label, fill=command_line.fill_of(words) or None)
            for label, words in exits(job_id, instance=instance)]


def proposal(store, custody, job_id, *, worker_of=None):
    """The approval document `run approval R` writes: the complete operands the owner approves, unchanged, with
    `run approve R --document FILE`. WORKER_OF: the deployment's configured-worker lookup (`assignment`)."""
    stage = approving(store, job_id)
    if stage is None:
        _unselected(job_id)
    state = continuation(store, job_id)
    return dict(job_id=job_id, epoch=0 if state is None else state['epoch'],
                stage=dict(key=stage['key'], name=stage['name'], kind=stage['kind']),
                design=design(store, custody, job_id), assignment=assignment(store, job_id, worker_of=worker_of), rulings=rulings(store, job_id))


def _current_design(custody, expected):
    checkpoint = review_cycles.checkpoint_of(custody, expected['checkpoint_id'])
    line = review_cycles.line_of(custody, expected['line_id'])
    if 'verdict_id' not in expected:
        # After a producer: its frozen, unreviewed checkpoint is still the line's current one.
        if (line['current_checkpoint_id'] != checkpoint['checkpoint_id'] or line['state'] != 'review-ready'
                or checkpoint['state'] != 'frozen' or checkpoint['line_id'] != expected['line_id']
                or line['work_id'] != expected['work_id'] or checkpoint['evidence']['head'] != expected['head']
                or checkpoint['evidence']['tree'] != expected['tree']):
            refuse('stale approved checkpoint: the stage froze another checkpoint since; write the approval again with run approval R')
        return
    verdict = review_cycles.verdict_of(custody, expected['verdict_id'])
    if (line['current_checkpoint_id'] != checkpoint['checkpoint_id'] or line['state'] not in ('accepted', 'correction-ready')
            or checkpoint['state'] != 'frozen' or checkpoint['line_id'] != expected['line_id']
            or checkpoint['evidence']['head'] != expected['head'] or checkpoint['evidence']['tree'] != expected['tree']
            or verdict['checkpoint_id'] != checkpoint['checkpoint_id'] or verdict['work_id'] != expected['work_id']
            or verdict['disposition'] != 'accepted'):
        refuse('stale approved checkpoint or a foreign or non-accepted verdict; write the approval again with run approval R')


def before_commit(receipt):
    """Deterministic interruption seam; exceptions roll back the complete pair."""


def after_commit(receipt):
    """Lost-reply seam: no scheduling or external effect has occurred here."""


def approve(store, custody, authority, request, *, actor, worker_of=None):
    actor = main_thread._actor(store, authority, actor)
    routing = authority.native_routing()
    if routing is None or actor['participant'] != routing['decision_recipient']:
        refuse('run approve requires the authenticated configured owner')
    request = boundaries.document(request, 'owner approval', required=('job_id', 'epoch', 'stage', 'design', 'assignment', 'rulings'))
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
        _unselected(job_id)
    # Canonical content, not Python equality: JSON `true` is not the tier `1`.
    if canonical_text(request) != canonical_text(proposal(store, custody, job_id, worker_of=worker_of)):
        refuse('stale or unknown approval epoch, checkpoint, next assignment or ruling snapshot; write the approval '
               'again with run approval R and approve exactly that document')
    _current_design(custody, request['design'])

    def act(connection):
        state = continuation(store, job_id)
        if state is not None and state['launched'] is not None:
            refuse('the approved continuation is already authorized')
        if canonical_text(request) != canonical_text(proposal(store, custody, job_id, worker_of=worker_of)):
            refuse('approval epoch or ruling snapshot changed before commit')
        _current_design(custody, request['design'])
        _bind_first(store, connection, job_id, request['assignment'])
        receipt = dict(operands, receipt_id=operation, recorded_at=store._now())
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


def _bind_first(store, connection, job_id, bound):
    """Bind the continued stage's slot to the approved worker when the Run has not bound it yet (`_slot_worker`)."""
    from . import cost_tier, scheduler
    slot = cost_tier.slot(_target(store, job_id))
    if scheduler.slot_assignment(store, job_id, slot) is None:
        row = next(one for one in scheduler.pool_workers(store) if one['worker_id'] == bound['worker'])
        scheduler.bind_slot(connection, job_id, slot, row, store._now())


def eligible(store, job_id):
    state = continuation(store, job_id)
    if state is None or state['receipt']['epoch'] != state['epoch']:
        refuse('owner approval required at the current epoch: write it with run approval R, then run approve R --document FILE')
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
    stage, following = continued(store, job_id)
    stages = _stages(store, job_id)
    reviewed = 'verdict_id' in expected
    if reviewed:
        pair = episodes._stored_pair(store, job_id, design=True)
    else:
        pair = {'implementation': _stage_row(store, job_id, stage)}
    live = {kind: episodes.live_of(store, row['stage_id']) for kind, row in pair.items()}
    for kind, value in live.items():
        if value['episode'] != expected[kind + '_episode']:
            refuse('the approved stage\'s episodes changed before its continuation')
        episodes._unheld(store, value, kind)
    closed = job_control.closed_of(store, job_id, store._now())
    if closed is not None:
        refuse(job_control.closed_message(closed, 'opening the approved continuation'))
    # Custody commits independently and replays; no writer can launch until
    # this Job transaction opens the successor episodes and authorizes launch.
    # An approved REVIEW releases its accepted checkpoint for the next writer; an approved producer's unreviewed
    # checkpoint is followed by the next producer as it stands (084C3).
    if reviewed:
        review_cycles.hold_design_continuation(custody, receipt=receipt)
    operation = OPEN + ':' + job_id
    def act(connection):
        current = eligible(store, job_id)
        if current['receipt'] != receipt:
            refuse('approval changed before episode admission')
        job_control.refuse_closed(connection, job_id, 'opening the approved continuation', now=store._now())
        for kind, value in live.items():
            if episodes.live_of(store, value['stage_id']) != value:
                refuse('the approved stage\'s episode changed before admission')
            episodes._unheld(store, value, kind)
        opened = {}
        if following is not None:
            # The stages after the approved one are the Job's own stages: their current episodes continue.
            for one in stages[[held['key'] for held in stages].index(following['key']):]:
                row = _stage_row(store, job_id, one)
                value = episodes.live_of(store, row['stage_id'])
                opened[one['key']] = dict(stage_id=row['stage_id'], episode=value['episode'], attempt_id=value['attempt_id'])
        for kind, value in (() if following is not None else live.items()):
            # design-code/1: the approved pair itself continues, on fresh episodes.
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


def gated(store, stage):
    """Whether STAGE (a stage row) is the stage an approval continues on its own episodes (the stage after the
    approved one), whose dispatch waits for the approval at the current epoch. A review addressed to answer its
    producer's question (`native_handoffs.pending_answer_destination`) is not the continuation, so it is not gated."""
    _, following = continued(store, stage['job_id'])
    if following is None or stage['kind'] != following['key']:
        return False
    if not stage_roles.is_review(following):
        return True
    try:
        return native_handoffs.pending_answer_destination(store, stage) is None
    except ContractRefusal:
        return True  # fail closed: a Job whose answer cannot be read stays gated


def _launched(store, stage, bound, selection=None):
    """What the reserved attempt runs, in the binding's members (`worker`, `tier`, `provider`, `model`): its tier
    record's selection, else SELECTION (a callable: the worker's composed selection the serving deployment delivers),
    else the worker's own as the RESERVATION's pool generation froze it -- never the active pool's."""
    from . import cost_tier, scheduler
    allocation = scheduler.allocation_of(store, stage['attempt_id']) or {}
    worker = allocation.get('worker_id')
    record = cost_tier.attempt_record(store, stage['attempt_id'])
    tier = bound['tier'] if record is None else record['tier']
    held = cost_tier.assigned_selection(store, stage['attempt_id']) or (None if selection is None else selection())
    pool = (scheduler._generation_workers(store, allocation['generation'], allocation.get('generation_digest')) or {}
            if allocation.get('generation') is not None else {})
    # 084B2c (084E1 r3 EDGE): an attempt without a tier record or a supplied selection runs what its reservation's
    # generation froze -- the active tier map is never read for it.
    provider, model = running(store, worker, tier, selection=held, pool=pool, mapped=False)
    return dict(worker=worker, tier=tier, provider=provider, model=model)


def _stale(store, job_id, event):
    """The reserved attempt is not the approved assignment: the approval's epoch advances (as a replaced ruling's
    does, `ruling_event`), so the owner writes and approves the assignment that now runs."""
    def act(connection):
        state = continuation(store, job_id)
        if event not in state['invalidations']:
            state['invalidations'].append(event)
            connection.execute('UPDATE design_continuations SET epoch = epoch + 1, invalidations = ? WHERE job_id = ?',
                               (canonical_text(state['invalidations']), job_id))
        return dict(job_id=job_id, event=event)
    store.transact(STALE + ':' + job_id + ':' + event, STALE, job_signature(STALE, dict(job_id=job_id, event=event)), act)


def _said(one):
    return f"worker {one['worker']} at tier {one['tier']} ({one['provider']} {one['model']})"


def authorize_launch(store, stage, *, selection=None):
    if not selected(store, stage['job_id']):
        return
    state = continuation(store, stage['job_id'])
    if gated(store, stage):
        eligible(store, stage['job_id'])
        if state['opened'] is None:
            refuse('the approved continuation is not open yet')
    target = _target(store, stage['job_id'])
    if (state is None or state['opened'] is None or target is None
            or stage['attempt_id'] != (state['opened'].get(target['key']) or {}).get('attempt_id')):
        return
    # An approval at a stale epoch refuses as such (no further invalidation); the current one is enforced below.
    state = eligible(store, stage['job_id'])
    bound = state['receipt']['assignment']
    launched = _launched(store, stage, bound, selection)
    if state['launched'] is None and any(launched[key] != bound[key] for key in launched):
        # The receipt is enforced at launch: a pool, tier map or binding change after the approval never runs an
        # unapproved assignment.
        from .. import exits as _exits
        from . import cost_tier
        # One invalidation per approved epoch: a later mismatch of the same attempt advances it again.
        _stale(store, stage['job_id'], f"assignment:{stage['attempt_id']}:{state['epoch']}")
        instance = cost_tier.facts(store).get('instance') or '<instance>'
        raise _exits.refusal('refused', 'precondition', (
            f"the reserved attempt runs {_said(launched)}, not the approved {_said(bound)}; the approval is stale: "
            f"write it again with run approval R, then run approve R --document FILE"),
            approval_exits(stage['job_id'], instance=instance))
    operation = LAUNCH + ':' + stage['job_id']
    def act(connection):
        current = eligible(store, stage['job_id'])
        job_control.refuse_closed(connection, stage['job_id'], 'launching the approved continuation', now=store._now())
        result = dict(job_id=stage['job_id'], attempt_id=stage['attempt_id'], receipt_id=current['receipt']['receipt_id'])
        connection.execute('UPDATE design_continuations SET launched = ? WHERE job_id = ?', (canonical_text(result), stage['job_id']))
        return result
    return store.transact(operation, LAUNCH, job_signature(LAUNCH, dict(attempt_id=stage['attempt_id'])), act)
