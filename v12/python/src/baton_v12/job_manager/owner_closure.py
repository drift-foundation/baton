"""An owner disposition beside, never in place of, ordinary execution history."""

from ..records import read_rows
import json

from ..worker_manager import boundaries, attempts
from . import creation, episodes, job_integration, main_thread, manual_takeover, projection, scheduler, submission
from .store import job_signature

KIND = 'owner.close-job'
refuse = main_thread._refuse


def receipt_in(connection, job_id):
    rows = read_rows(connection, 'operations', columns=('result',), equal=(('kind', KIND), ('state', 'committed'),), order=('rowid',))
    return next((receipt for row in rows for receipt in [json.loads(row[0])] if receipt['job_id'] == job_id), None)


def close(store, authority, control, job_id, *, operation_id, comment, actor):
    creation.ordinary_uuid(job_id)
    boundaries.identity(operation_id, 'closure operation')
    if type(comment) is not str or not comment.strip():
        refuse('closure requires a nonblank owner comment')
    actor = main_thread._actor(store, authority, actor)
    rows = submission.stages_of(store, job_id)
    works = {row['work_id'] for row in rows}
    if len(works) != 1 or any(row['kind'] == 'research' for row in rows):
        refuse('closure requires one ordinary Job and Work')
    work_id = next(iter(works))
    if not authority.holds_capability(actor['participant'], 'close', scope=authority.project_work(work_id)['scope']):
        refuse('the installed owner needs close authority in this Work scope')
    operands = dict(job_id=job_id, operation_id=operation_id, comment=comment, recorded_by=actor)
    signature = job_signature(KIND, operands)
    operation = operation_id
    found, receipt = store.replay(operation, signature, kind=KIND)
    if found:
        return receipt
    from . import run_replacement
    superseded = run_replacement.superseded_in(store._connection, job_id)
    if superseded is not None:
        # 03F2: a superseded Run already has its final disposition; closing it
        # returns that receipt, every time.
        return superseded
    # The replacement fence is the real blocker; its refusal names its exit.
    run_replacement.require_unfenced(store._connection, job_id)
    if manual_takeover.receipt_of(store, job_id) is None:
        refuse('ordinary Job closure requires explicit take-manual-control first: run `job take-manual-control <job> --run '
               + job_id + ' --instance INSTANCE --operation NEW-UUID`, then close the Job with `job close <job> --instance INSTANCE --participant OWNER --operation-id NEW_UUID --outcome OUTCOME --rationale TEXT`')
    identity = job_integration._phase_identity(store, job_id)
    # Observe other owners only outside our transaction. All attempts, including
    # replaced ones, must have settled their runtime obligations. Admission is
    # serialized below against allocations and Start intents in this journal.
    for row in rows:
        for episode in episodes.episodes_of(store, row['stage_id']):
            runtime = attempts.attempt_runtime_of(control, episode['attempt_id'])
            if runtime is not None:
                if runtime['execution_runtime'] not in ('not-started', 'quiescent', 'destroyed') or runtime['cleanup'] not in ('complete', 'retained'):
                    refuse('active execution or pending runtime cleanup prevents closure')
            elif 'admit' in projection.receipts_of(store, row['stage_id'], episode['episode']):
                refuse('admitted execution without settled runtime evidence prevents closure')

    def perform(connection):
        if receipt_in(connection, job_id) is not None:
            refuse('the owner already closed this Job; a different request is refused')
        from . import host_phases
        host_phases.require_no_open_phase(connection, job_id)
        job_integration._recheck_current(store, job_id, identity)
        for row in rows:
            if any(one['allocation_state'] != 'released' for one in scheduler.allocation_rows(store, row['stage_id'])):
                refuse('active execution or pending runtime cleanup prevents closure')
        return dict(operands, work_id=work_id, recorded_at=store._now())

    return store.transact(operation, KIND, signature, perform)
