"""Owner-supplied verification is input to independent review, never a verdict."""
import json

from . import stage_roles
from .owner_phase_start import refuse

SCHEMA = 'baton.owner-verification/1'


def adopting(candidate):
    return type(candidate) is dict and candidate.get('correction', False) is None


def rereviewing(custody, candidate):
    """09V: an exact candidate (correction null) whose producer already completed asks a re-review pinned to that
    retained checkpoint, owner verification as review input. Nothing failed, so nothing is recovered, adopted or
    taken over; custody's Start still requires the candidate to be the line's current checkpoint."""
    from ..worker_manager import frozen_output_of
    if not adopting(candidate) or type(candidate.get('attempt_id')) is not str or not candidate['attempt_id']:
        return False
    frozen = frozen_output_of(custody, candidate['attempt_id'])
    return frozen is not None and frozen['disposition'] == 'completed'


def recovering(custody, candidate):
    """An adopting candidate that is not a re-review: review adoption of a verification-failed producer, or the
    owner's hand-in of a writer that never published (`handing_in`)."""
    return adopting(candidate) and not rereviewing(custody, candidate)


def handing_in(custody, candidate):
    """0A7 (Drift 00J, owner 2026-12-24): an adopting candidate whose producer NEVER PUBLISHED and was never released
    -- a writer that timed out: its provider failure sealed `unable` (or it sealed nothing) and its writer is either
    still the `writing` line's active one or was revoked by the one never-released-writer freeze
    (`review_cycles.freeze_unreleased_recovered_checkpoint`, its committed RECOVER_WRITER_KIND act). A completed
    producer is a re-review (`rereviewing`); a released verification-failed one is recovered through its release
    (`recover_failed_input`), never here. The owner's review Start publishes the freeze at the candidate head and
    binds the owner verification as the review's input. Durable facts only, so a replayed Start answers the same
    before, during and after the freeze."""
    from ..worker_manager import attempts, review_cycles
    if type(candidate) is not dict or type(candidate.get('attempt_id')) is not str or not candidate['attempt_id']:
        return False
    if not recovering(custody, candidate) or attempts.attempt_runtime_of(custody, candidate['attempt_id']) is None:
        return False
    writer = review_cycles.writer_for_attempt(custody, attempt_id=candidate['attempt_id'],
                                              generation=attempts.assignment_of(custody, candidate['attempt_id'])['generation'])
    if writer is None:
        return False
    if writer['state'] == 'active':
        return review_cycles.line_of(custody, writer['line_id'])['state'] == 'writing'
    return custody.operation_record(review_cycles.RECOVER_WRITER_KIND + ':' + writer['writer_id']) is not None


def handed_in(custody, candidate):
    """The custody a hand-in's adoption binds (`owner_phase_start.admit`, `review_response.files_for`): the line's
    current checkpoint, frozen by CANDIDATE's never-released writer under its recovery fence at the exact base and
    head, or a refusal."""
    from ..worker_manager import attempts, review_cycles
    writer = review_cycles.writer_for_attempt(custody, attempt_id=candidate['attempt_id'],
                                              generation=attempts.assignment_of(custody, candidate['attempt_id'])['generation'])
    current = None if writer is None else review_cycles.line_of(custody, writer['line_id'])['current_checkpoint_id']
    checkpoint = None if current is None else review_cycles.checkpoint_of(custody, current)
    if (checkpoint is None or checkpoint['writer_id'] != writer['writer_id'] or checkpoint['state'] != 'frozen'
            or (checkpoint['fence'] or {}).get('intent', {}).get('kind') != review_cycles.RECOVERY_FENCE_KIND
            or any(checkpoint['evidence'][key] != candidate[key] for key in ('base', 'head'))):
        refuse('the hand-in has no frozen checkpoint of its producer at the selected candidate')
    return dict(kind='hand-in', line_id=checkpoint['line_id'], checkpoint_id=checkpoint['checkpoint_id'],
                producer=dict(writer_id=writer['writer_id'], runtime_attempt_id=writer['runtime_attempt_id'],
                              generation=writer['assignment_generation'], based_checkpoint_id=writer['based_checkpoint_id']),
                evidence=checkpoint['evidence'])


def verification(candidate, materials, *, actor):
    """Validate the exact input-to-review binding shared by CLI and smoke check."""
    if not adopting(candidate) or set(candidate) != {'attempt_id', 'base', 'head', 'correction'}:
        refuse('review adoption requires an exact candidate with correction null')
    for key in ('base', 'head'):
        value = candidate[key]
        if type(value) is not str or len(value) != 40 or any(c not in '0123456789abcdef' for c in value):
            refuse('adoption needs full retained Git base and head object IDs')
    if not isinstance(candidate['attempt_id'], str) or not candidate['attempt_id']:
        refuse('adoption requires the producing attempt')
    if len(materials) != 1:
        refuse('adoption requires one exact owner-verification evidence document')
    material = materials[0]
    from ..contracts import digest_of_bytes
    if digest_of_bytes(material['text'].encode('utf-8')) != material['digest']:
        refuse('verification evidence bytes differ from their digest')
    try:
        document = json.loads(material['text'])
    except (ValueError, TypeError):
        refuse('verification evidence must be a JSON owner-verification document')
    members = {'schema', 'attempt_id', 'base', 'head', 'argv', 'status', 'supplier', 'context', 'report'}
    if type(document) is not dict or set(document) != members or document['schema'] != SCHEMA:
        refuse('verification evidence requires schema, attempt_id, base, head, argv, status, supplier, context and report')
    if any(document[key] != candidate[key] for key in ('attempt_id', 'base', 'head')):
        refuse('verification evidence names another attempt or candidate')
    if type(document['status']) is not int or document['status'] != 0:
        refuse('external verification must report exit status zero; failure remains retained')
    if type(document['argv']) is not list or not document['argv'] or any(type(v) is not str or not v.strip() or '\0' in v for v in document['argv']):
        refuse('verification evidence needs the exact nonempty command argv')
    for key in ('supplier', 'context', 'report'):
        if type(document[key]) is not str or not document[key].strip():
            refuse('verification evidence needs a nonblank ' + key)
    return dict(document=document, digest=material['digest'], supplied_by=actor,
                basis='owner-supplied external verification; not adapter-observed or independent acceptance')


def provider_workers(store, stage, provider):
    """Use the scheduler's profile and hard-independence rules before selection."""
    from . import scheduler, profile_choices
    pool = scheduler.active_pool_document(store)
    if not pool:
        refuse('provider nomination requires an active worker pool')
    required = scheduler.effective_stage(stage, pool)
    change = pool.get('stage_image_upgrades', {}).get(stage['stage_id'], {})
    providers = {w['worker_id']: w.get('provider') for w in pool['workers']}
    workers = [w for w in scheduler.pool_workers(store) if providers.get(w['worker_id']) == provider
        and scheduler.worker_serves(w, scheduler.stage_record(store, stage))
        and scheduler.upgrade_allows(change, w['worker_id'], w['profile_name'], w['profile_digest'])
        and profile_choices.matches(required, w['profile_name'], w['profile_digest'])]
    ids, participants, principals = scheduler._exclusions(store._connection, stage, None)
    _, hard = scheduler.provider_ranking(store, stage, workers)
    eligible = [w for w in workers if w['worker_id'] not in ids | hard
        and w['participant'] not in participants and w['canonical_principal'] not in principals]
    if not eligible:
        refuse('selected provider has no eligible independent worker for this phase')
    return eligible


def nominate_provider(store, stage, provider, *, operation, actor):
    """Explicit nomination may reassign a settled role through its normal owner."""
    from . import scheduler
    workers = provider_workers(store, stage, provider)
    binding = scheduler.role_assignment(store, stage['job_id'], stage['kind'])
    if binding and binding['worker_id'] not in {w['worker_id'] for w in workers}:
        chosen = min(workers, key=lambda w: w['worker_id'])
        scheduler.reassign(store, operation_id=operation + ':provider', job_id=stage['job_id'],
            role=stage['kind'], worker_id=chosen['worker_id'], expected_worker_id=binding['worker_id'],
            actor=actor, expected_generation=scheduler.active_generation(store)['generation'])


def covers(selection, stage, predecessor, stages, gate_kind):
    """Open only the selected review's exact adopted predecessor dependency.

    STAGES are the Job's frozen stage records (`stage_roles.job_stages`) and GATE_KIND the stage key of the dependency
    being opened: the selection must name the Job's delivery review and the gate its delivering producer, whatever the
    template calls them (084C4)."""
    adopted = selection.get('adoption')
    final, producer = stage_roles.delivery_review(stages), stage_roles.delivering(stages)
    return bool(adopted and final is not None and producer is not None
        and selection['stage_kind'] == final['key'] and gate_kind == producer['key']
        and selection['attempt_id'] == stage.get('attempt_id')
        and predecessor and predecessor.get('episode')
        and predecessor['episode']['attempt_id'] == selection['candidate']['attempt_id'])
