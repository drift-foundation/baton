"""An owner disposition beside, never in place of, ordinary execution history."""

from ..records import read_rows
import json

from ..worker_manager import boundaries
from . import creation, job_integration, main_thread, manual_takeover, scheduler, submission
from .store import job_signature

KIND = 'owner.close-job'
refuse = main_thread._refuse


def receipt_of_operation(connection, operation_id):
    """07H: the owner closure (or completion) recorded under `operation_id`, or None."""
    rows = read_rows(connection, 'operations', columns=('result',), equal=(('kind', KIND), ('state', 'committed'), ('operation_id', operation_id)))
    return next((json.loads(row[0]) for row in rows), None)


def receipt_in(connection, job_id):
    rows = read_rows(connection, 'operations', columns=('result',), equal=(('kind', KIND), ('state', 'committed'),), order=('rowid',))
    return next((receipt for row in rows for receipt in [json.loads(row[0])] if receipt['job_id'] == job_id), None)


LIVE = 'active execution or pending runtime cleanup prevents closure'
# 08X: the installed commands answer this refusal with the owner repair (`tools.manual_job.owner_close_repair`).
NO_CLOSE = 'the installed owner needs close authority in this Work scope'


def complete(store, authority, control, job_id, *, operation_id, message, actor):
    """07H (owner rulings 2026-12-17/18): the owner marks a Run that is not
    live COMPLETED with a free-text message (a commit or anything else). No
    commit proof and no retained candidate are needed. It is an owner closure
    (so every terminal reader counts it and the scheduler admits nothing more
    for the Run), recorded with `completed` and the message as its comment;
    it needs no take-manual-control, and still refuses while execution or
    runtime cleanup is pending. Exact replay returns the original receipt."""
    if type(message) is not str or not message.strip():
        refuse('completion requires a nonblank owner message')
    return close(store, authority, control, job_id, operation_id=operation_id, comment=message, actor=actor, completed=True)


def close(store, authority, control, job_id, *, operation_id, comment, actor, completed=False):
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
        refuse(NO_CLOSE)
    operands = dict(job_id=job_id, operation_id=operation_id, comment=comment, recorded_by=actor)
    if completed:
        operands['completed'] = True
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
    # I141: nothing ends a cancelled Run while its cancellation cleanup is outstanding (the one guard).
    from .cancellation import require_cleaned
    require_cleaned(store, job_id, control)
    if not completed and manual_takeover.receipt_of(store, job_id) is None:
        from .job_archive import step
        refuse('ordinary Job closure requires explicit take-manual-control first: run ' + step('take_manual', job=work_id, run=job_id)
               + ', then close the Job with ' + step('close', job=work_id, outcome='<outcome>'))
    identity = job_integration._phase_identity(store, job_id)
    # 07H: whether the Run is live is decided by `admission_drain.run_states` alone, outside
    # our transaction; under the lock only a change of its allocations is refused (retry).
    from .admission_drain import observer, run_states
    if run_states(store, [job_id], observer(control))[job_id][0]:
        refuse(LIVE)
    allocations = [scheduler.allocation_rows(store, row['stage_id']) for row in rows]

    def perform(connection):
        if receipt_in(connection, job_id) is not None:
            refuse('the owner already closed this Job; a different request is refused')
        from . import host_phases
        host_phases.require_no_open_phase(connection, job_id)
        job_integration._recheck_current(store, job_id, identity)
        if [scheduler.allocation_rows(store, row['stage_id']) for row in rows] != allocations:
            refuse('the Run changed while it was being closed; rerun the same command')
        return dict(operands, work_id=work_id, recorded_at=store._now())

    return store.transact(operation, KIND, signature, perform)
