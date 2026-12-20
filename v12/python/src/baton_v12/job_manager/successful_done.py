"""Successful Job completion is a durable owner fact, never a display string."""

from ..records import read_rows
import json
from ..worker_manager import attempts, boundaries, events, offers
from . import creation, episodes, job_integration, main_thread, projection, scheduler, submission
from .store import job_signature

KIND = 'owner.mark-done'


def owner_receipt(connection, job_id):
    return next((value for row in read_rows(connection, 'operations', columns=('result',), equal=(('kind', KIND), ('state', 'committed'),), order=('rowid',))
                 for value in [json.loads(row[0])] if value['job_id'] == job_id and value.get('outcome') == 'success'), None)


def receipt_of(store, job_id):
    integrated = job_integration.receipt_of(store, job_id)
    if integrated:
        return dict(kind='integration', receipt=integrated)
    marked = owner_receipt(store._connection, job_id)
    return dict(kind='owner-marked', receipt=marked) if marked else None


def _released_preparation_failure(store, control, stage, episode, runtime):
    # Pending is the initial cleanup value, not an unresolved intake or failed
    # credential cleanup. Never broaden this exception to those concrete holds.
    if runtime['cleanup'] != 'pending' or runtime['execution_runtime'] != 'not-started' or runtime['runtime_id'] is not None:
        return False
    proof = attempts.provider_home_cessation_of(control, episode['attempt_id'])
    if not proof or not proof.get('ended_before_start'):
        return False
    allocation = scheduler.allocation_of(store, episode['attempt_id'])
    return bool(allocation and allocation['stage_id'] == stage['stage_id']
                and allocation['episode'] == episode['episode']
                and allocation['assignment_id'] == episode['attempt_id']
                and allocation['allocation_state'] == 'released'
                and allocation['release_reason'] == 'launch-failed-before-runtime')


def _released_preclaim_expiry(store, control, stage, episode):
    # Issued-only expiry is terminal: it never minted a claim operation, so
    # there is no runtime to clean up. Absence alone is not this proof.
    if (episode['stage_id'] != stage['stage_id'] or episode['ended_state'] != 'expired'
            or episode['ended_revision'] != events.offer_state_revision('expired') or not episode['ended_at']):
        return False
    proof = offers.preclaim_expiry_of(control, episode['offer_id'])
    if not proof or (proof['runtime_attempt_id'], proof['work_id'], proof['authority_uuid']) != (
            episode['attempt_id'], stage['work_id'], store.authority_uuid):
        return False
    receipts = projection.receipts_of(store, stage['stage_id'], episode['episode'])
    admission = receipts.get('admit')
    if (not admission or admission['state'] not in ('performed', 'adopted') or 'claim' in receipts
            or admission['operation_id'] != 'offer.issue:' + episode['offer_id']):
        return False
    job = submission.job_of(store, stage['job_id'])
    if (proof['input_digest'], proof['policy_digest']) != (job['input_digest'], job['policy_digest']):
        return False
    allocation = scheduler.allocation_of(store, episode['attempt_id'])
    return bool(allocation and allocation['stage_id'] == stage['stage_id']
                and allocation['episode'] == episode['episode']
                and allocation['assignment_id'] == episode['attempt_id']
                and allocation['participant'] == proof['participant']
                and allocation['allocation_state'] == 'released'
                and allocation['release_reason'] == 'expired'
                and not scheduler.settlement_pending(store, episode['attempt_id']))


def _released_settlement_expiry(store, authority, control, stage, episode):
    # The OTHER half of the pre-claim shape: the acceptance committed and froze
    # the claim identity, nothing ever claimed it, and the Authority positively
    # retired that exact operation as settlement-expired. A missing runtime is
    # never this proof, and an issued-only `expired` ending never reaches here.
    if (episode['stage_id'] != stage['stage_id'] or episode['ended_state'] != 'settlement-expired'
            or episode['ended_revision'] != events.offer_state_revision('settlement-expired') or not episode['ended_at']):
        return False
    proof = offers.settlement_expiry_of(control, episode['offer_id'])
    if not proof or (proof['runtime_attempt_id'], proof['work_id'], proof['authority_uuid']) != (
            episode['attempt_id'], stage['work_id'], store.authority_uuid):
        return False
    # Positive retirement evidence, read from the Authority's own journal: the
    # frozen claim identity died retired, under the signature acceptance froze,
    # with the disposition and reason the settlement recorded. A committed or
    # still-open claim operation is not a retirement.
    retired = authority.operation_record(proof['claim_operation_id'])
    if (not retired or retired['state'] != 'retired'
            or retired['signature'] != proof['claim_signature']
            or not isinstance(retired['detail'], dict)
            or retired['detail'].get('disposition') != 'settlement-expired'
            or retired['detail'].get('reason') != proof['decision_reason']):
        return False
    receipts = projection.receipts_of(store, stage['stage_id'], episode['episode'])
    admission = receipts.get('admit')
    if (not admission or admission['state'] not in ('performed', 'adopted')
            or admission['operation_id'] != 'offer.issue:' + episode['offer_id']):
        return False
    # The claim receipt is recorded when a sweep settled or adopted the act and
    # absent when the ending applied first; a receipt naming anything but this
    # offer's refused settlement is another episode's evidence.
    settlement = receipts.get('claim')
    if settlement is not None and (settlement['state'] != 'refused'
            or settlement['operation_id'] != 'offer.settle:' + episode['offer_id']):
        return False
    job = submission.job_of(store, stage['job_id'])
    if (proof['input_digest'], proof['policy_digest']) != (job['input_digest'], job['policy_digest']):
        return False
    allocation = scheduler.allocation_of(store, episode['attempt_id'])
    return bool(allocation and allocation['stage_id'] == stage['stage_id']
                and allocation['episode'] == episode['episode']
                and allocation['assignment_id'] == episode['attempt_id']
                and allocation['participant'] == proof['participant']
                and allocation['allocation_state'] == 'released'
                and allocation['release_reason'] == 'settlement-expired'
                and not scheduler.settlement_pending(store, episode['attempt_id']))


def mark(store, authority, control, job_id, *, operation_id, reason, actor):
    projection._observing_outside_a_boundary(store, "owner successful DONE")
    boundaries.identity(job_id, "Job identity")
    creation.ordinary_uuid(operation_id)
    reason = job_integration._reason(reason)
    actor = main_thread._actor(store, authority, actor)
    manual_job = store._connection.execute('SELECT * FROM manual_jobs WHERE job_id=?', (job_id,)).fetchone()
    def manual_phases():
        return [dict(row) for row in store._connection.execute('SELECT * FROM manual_phases WHERE job_id=? ORDER BY phase', (job_id,))]
    phases = manual_phases() if manual_job else []
    executions = [phase['execution_job_id'] for phase in phases] if manual_job else [job_id]
    rows = [row for execution in executions for row in submission.stages_of(store, execution)]
    works = {row['work_id'] for row in rows}
    if not manual_job and len(works) != 1:
        main_thread._refuse('mark-done requires a fully admitted Job with one Work; nominate the Work first')
    work_id = next(iter(works)) if len(works) == 1 else None
    if any(not authority.holds_capability(actor['participant'], 'close', scope=authority.project_work(work)['scope']) for work in works):
        main_thread._refuse('mark-done requires installed owner close authority')
    creation.require_nomination_admission(store._connection, job_id)
    operands = dict(job_id=job_id, work_id=work_id, authority_uuid=store.authority_uuid,
                    operation_id=operation_id, reason=reason, actor=actor, outcome='success')
    signature = job_signature(KIND, operands)
    found, value = store.replay(operation_id, signature, kind=KIND)
    if found:
        record_satisfying(store, authority, job_id)
        return value
    from .cancellation import require_cleaned
    for execution in executions:
        require_cleaned(store, execution, control)  # I141: the one guard
    identity = {execution: job_integration._phase_identity(store, execution) for execution in executions}
    for row in rows:
        for episode in episodes.episodes_of(store, row['stage_id']):
            runtime = attempts.attempt_runtime_of(control, episode['attempt_id'])
            if runtime is not None:
                if runtime['execution_runtime'] not in ('not-started', 'quiescent', 'destroyed') or runtime['cleanup'] not in ('complete', 'retained'):
                    if not _released_preparation_failure(store, control, row, episode, runtime):
                        main_thread._refuse('mark-done requires settled runtime and cleanup')
            elif (projection.receipts_of(store, row['stage_id'], episode['episode'])
                    or episode['ended_state'] in ('expired', 'settlement-expired')):
                if not (_released_preclaim_expiry(store, control, row, episode)
                        or _released_settlement_expiry(store, authority, control, row, episode)):
                    main_thread._refuse('mark-done lacks settled runtime evidence')
    def perform(connection):
        integrated = job_integration.receipt_of(store, job_id)
        if integrated:
            return integrated
        if owner_receipt(connection, job_id):
            main_thread._refuse('Job already owner-marked DONE; replay its original request')
        from . import host_phases
        host_phases.require_no_open_phase(connection, job_id)
        for execution, held_identity in identity.items():
            job_integration._recheck_current(store, execution, held_identity)
        if manual_job and (manual_phases() != phases or any(phase['selected_at'] and not phase['settled_at'] for phase in phases)):
            main_thread._refuse('mark-done requires unchanged settled MANUAL selections')
        if any(a['allocation_state'] != 'released' for row in rows for a in scheduler.allocation_rows(store, row['stage_id'])):
            main_thread._refuse('mark-done requires settled allocations')
        return dict(operands, work_ids=sorted(works), recorded_at=store._now())
    result = store.transact(operation_id, KIND, signature, perform)
    record_satisfying(store, authority, job_id)
    return result


def record_satisfying(store, authority, job_id):
    from ..authority import run_selection
    done = receipt_of(store, job_id)
    binding = creation.project_binding_of(store, job_id)
    if done is None or binding is None:
        return None
    runs = authority.job_runs(binding['work_id'])
    if runs['selected_job_id'] != job_id:
        return None  # Historical completion never satisfies a newer selection.
    return run_selection.record_done(authority._core, work_id=binding['work_id'], job_id=job_id, receipt=done['receipt'])
