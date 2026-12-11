"""REC-8 recovery of nominated Git work, without renominating its Work.

The journal is append-only. An old successor reservation is retained, but a
separate binding retires its dispatch identity and selects the original Job.
"""

from ..records import read_rows
from datetime import datetime, timedelta

from ..contracts import digest
from . import creation, episodes, main_thread, submission
from .store import job_signature

KIND = 'recovery.same-job'
INTENT = KIND + '.intent'


def of_decision(store, decision_id, *, intent=False):
    import json
    row = store.operation_record((INTENT if intent else KIND) + ':' + decision_id)
    return json.loads(row['result']) if row and row['state'] == 'committed' else None


def intents(store):
    import json
    return [json.loads(row['result']) for row in read_rows(store._connection, 'operations', columns=('result',), equal=(('kind', INTENT), ('state', 'committed'),), order=('rowid',))]


def records(store, job_id):
    return main_thread._records(store, KIND, job_id)


def current(store, job_id):
    found = records(store, job_id)
    return found[-1] if found else None


def selected(store, job_id):
    row = store.operation_record(creation.START_SNAPSHOT + ':' + job_id)
    return row is not None


def key(store, job_id):
    held = current(store, job_id)
    return held['verification_attempt_id'] if held else job_id


def retired(store, job_id):
    import json
    return any(json.loads(row['result']).get('retired_job_id') == job_id for row in
        read_rows(store._connection, 'operations', columns=('result',), equal=(('kind', INTENT), ('state', 'committed'),)))


def require_dispatch(store, job_id):
    from .retained_recovery import _refuse
    if retired(store, job_id):
        _refuse('this successor reservation was retired by same-Job verification recovery')


def validate(store, held, *, allow_expired=False):
    """Compare action-specific identities, never notes, priority or store revision."""
    from . import retained_recovery as recovery, failure_analysis, job_control, job_integration
    if not held.get('same_job'):
        return
    if current(store, held['job_id']) != held:
        recovery._refuse('verification recovery was superseded')
    decision = recovery.decision_of(store, held['decision_id'])
    if digest(decision) != held['decision_digest']:
        recovery._refuse('verification approval changed')
    failure = failure_analysis.failure_of(store, held['failure_key'])
    recovery._refuse_cancelled(store, failure, 'same-Job verification')
    if job_integration.receipt_of(store, held['job_id']) or job_integration.declined_of(store, held['job_id']):
        recovery._refuse('Job has a final owner disposition')
    creation.require_nomination_admission(store._connection, held['job_id'])
    if creation.project_binding_of(store, held['job_id']) != held['nomination']:
        recovery._refuse('original nomination changed')
    for stage_id, prior in held['episodes'].items():
        history = episodes.episodes_of(store, stage_id)
        latest = history[-1] if history else None
        if latest is None or latest['attempt_id'] != prior['attempt_id']:
            recovery._refuse('verification input or review attempt was superseded')
    now = store._now()
    closed = job_control.closed_of(store, held['job_id'], now)
    expiry = closed is not None and (closed['cause'] == 'deadline' or
        (closed['cause'] == 'fenced' and closed['fence'].get('trigger', 'operator') != 'operator'))
    if not allow_expired:
        # Effect admission retains the control owner's monotonic watermark.
        # Observation and hold creation must remain readable after expiry.
        job_control.refuse_closed(store._connection, held['job_id'], 'same-Job verification recovery', now=now)
    elif closed is not None and not expiry:
        recovery._refuse(job_control.closed_message(closed, 'same-Job verification recovery'))
    deadline = datetime.fromisoformat(held['bounds']['admitted_at'].replace('Z', '+00:00')) + timedelta(seconds=held['bounds']['overall_job_seconds'])
    if not allow_expired and datetime.fromisoformat(now.replace('Z', '+00:00')) >= deadline:
        recovery._refuse('same-Job verification admission expired; retained evidence requires owner disposition')


def expiry_fence(store, held):
    """Read the immutable recovery clock without resetting the original Job."""
    from . import cancellation, job_control
    fence = cancellation.fence_of(store, held['job_id'])
    if fence is not None:
        return fence
    closed = job_control.closed_of(store, held['job_id'])
    deadline = datetime.fromisoformat(held['bounds']['admitted_at'].replace('Z', '+00:00')) + timedelta(seconds=held['bounds']['overall_job_seconds'])
    now = datetime.fromisoformat(store._now().replace('Z', '+00:00'))
    if now < deadline and (closed is None or closed['cause'] != 'deadline'):
        return None
    when = deadline.isoformat().replace('+00:00', 'Z')
    if closed is not None and closed['cause'] == 'deadline':
        when = min(when, closed['first']['deadline_at'])
    return dict(trigger='job-deadline', requested_at=when,
        reason='same-Job verification admission expired; passed evidence is retained',
        operation_id=KIND + ':' + held['decision_id'])


def review_nomination(store, job_id):
    """Only an admitted review-only continuation may reuse original coverage."""
    from . import retained_recovery as recovery
    for record in recovery._records_of(store, recovery.SUCCESSOR_KIND, recovery.SUCCESSOR_MEMBERS):
        if record['job_id'] != job_id or tuple(record['stages']) != recovery.REVIEW_ONLY_STAGES:
            continue
        lineage = recovery.decision_of(store, record['decision_id'])['lineage']
        held = current(store, lineage['successor_job_id'])
        if held is None:
            return None
        validate(store, held, allow_expired=True)
        account = recovery.verification_of(store, held['job_id'])
        if (record['work_id'] != held['work_id'] or account is None or account['outcome'] != 'passed'
                or lineage['verification_attempt_id'] != held['verification_attempt_id']
                or lineage['verification_result_digest'] != digest(account)):
            recovery._refuse('review continuation no longer names the current passed verification')
        return held['nomination']
    return None


def admit(store, control, *, decision, failure, prior, exclusion, authorization, ownership, now):
    from . import retained_recovery as recovery, job_control
    decision_id, job_id = decision['decision_id'], prior['job_id']
    completed = of_decision(store, decision_id)
    if completed is not None:
        return completed
    candidate = recovery.candidate_now(store, control, decision['failure_key'], expected=failure['candidate'])
    from .retained_verification import candidate_source_profile
    if candidate_source_profile(candidate)['source_profile'] != 'git':
        recovery._refuse('same-Job recovery requires a retained Git candidate')
    old = recovery.successor_intent_of(store, decision_id)
    old_job = recovery.successor_job_id(decision_id)
    with ownership.held(), ownership.invocation(job_id):
        # No admitted old execution can be reinterpreted as a same-Job attempt.
        # Check its Job, journal, scheduler and host independently, including an
        # interrupted create/start whose reply was never recorded here.
        if recovery._committed(store, recovery.SUCCESSOR_KIND, recovery.admit_operation_id(decision_id), recovery.SUCCESSOR_MEMBERS) is not None or any(row['job_id'] == old_job for row in submission.job_rows(store)):
            recovery._refuse('old successor has admission; reconcile its execution before recovery')
        from ..worker_manager import private_verifier
        if private_verifier.request_of(control, recovery.verification_attempt_id(decision_id)) is not None:
            recovery._refuse('old private verifier admission exists; reconcile before recovery')
        evidence = exclusion.evidence_of((recovery.verification_attempt_id(decision_id),))
        if recovery.verification_attempt_id(decision_id) not in evidence or evidence[recovery.verification_attempt_id(decision_id)] is not None:
            recovery._refuse('old verifier execution is present or unknown; reconcile before recovery')
        excluded = recovery._excluded(exclusion, prior['attempt_ids'], when='before')
        work = authorization.work_of(prior['work_id'])
        if work is None or work.get('status') != 'open' or work.get('scope') != decision['owner']['effective_scope']:
            recovery._refuse('original Work or approved scope is no longer current')
        creation.require_nomination_admission(store._connection, job_id)
        nomination = creation.project_binding_of(store, job_id)
        if nomination is None or nomination['work_id'] != prior['work_id']:
            recovery._refuse('original Work nomination is unavailable')
        recovery._refuse_cancelled(store, failure, 'same-Job verification admission')
        job_control.refuse_closed(store._connection, job_id, 'same-Job verification admission', now=now)
        stages = submission.stages_of(store, job_id)
        snapshots = {}
        for stage in stages:
            history = episodes.episodes_of(store, stage['stage_id'])
            if not history:
                recovery._refuse('reconcile original Job episodes before recovery')
            snapshots[stage['stage_id']] = history[-1]
            episodes._unheld(store, history[-1], 'recovery')
        if snapshots[failure['stage_id']]['attempt_id'] != failure['selectors']['attempt_id']:
            recovery._refuse('retained producer is no longer current')
        existing = current(store, job_id)
        if existing is not None:
            from .retained_verification import renewed_failure_of
            renewed = renewed_failure_of(store, job_id)
            if renewed is None or renewed['failure_key'] != decision['failure_key']:
                recovery._refuse('a prior same-Job recovery requires explicit disposition before another admission')
        record = dict(same_job=True, state='intended', failure_key=decision['failure_key'], decision_id=decision_id,
            job_id=job_id, prior_job_id=job_id, work_id=prior['work_id'], submission_id=prior['submission_id'],
            stages=list(decision['stages']), candidate=candidate, correction=decision['correction'],
            verification_attempt_id='same-job-' + digest(dict(job=job_id, decision=decision_id))[7:],
            stage_ids=[job_id + '/review'], review_stage_id=job_id + '/review',
            bounds=recovery.admitted_bounds(recovery.resolved_profile(decision['profile']), admitted_at=now, stages=decision['stages']),
            nomination=nomination, episodes=snapshots, decision_digest=digest(decision),
            retired_job_id=old_job, old_reservation=old, exclusion=excluded, recorded_at=now,
            lineage=None, readiness=recovery.successor_readiness(decision), control=job_control.control_of(store, job_id))
        operands = dict(decision_id=decision_id, decision_digest=digest(decision), job_id=job_id)

        def reserve(connection):
            recovery._fenced_decision(connection, store, decision['failure_key'], decision_id,
                                      stages=tuple(decision['stages']), lineage=None)
            for stage_id, episode in snapshots.items():
                if episodes.episodes_of(store, stage_id)[-1] != episode:
                    recovery._refuse('episode changed during recovery admission')
                episodes._unheld(store, episode, 'recovery')
            return record

        held = store.transact(INTENT + ':' + decision_id, INTENT, job_signature(INTENT, operands), reserve)
        recovery._excluded(exclusion, prior['attempt_ids'], when='after')
        # The intent is also the dispatch fence. Replays consume its exact
        # clocks and bindings, never a reconstructed admission time.
        def finish(connection):
            if held['nomination'] != nomination or held['episodes'] != snapshots or held['candidate'] != candidate:
                recovery._refuse('reserved recovery inputs changed before admission')
            return held
        return store.transact(KIND + ':' + decision_id, KIND, job_signature(KIND, operands), finish)
