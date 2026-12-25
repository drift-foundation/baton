"""Authenticated owner Start of a declared phase on the original Job."""
from tools import command_errors
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

from baton_v12.authority import Authority, claim_signature
from baton_v12 import contracts
from baton_v12.contracts import digest, digest_of_bytes
from baton_v12.job_manager import JobStore, episodes, owner_phase_start as owner, scheduler, start_withdrawal, submission
from baton_v12.worker_manager import AuthorityPort, ControlStore, claimed_offers_for
from baton_v12.worker_manager import owner_phase_start as custody, review_cycles
from tools import instance, single_worker, stack, stage_execution, stopped_settlement
from tools.fresh_attempt_ports import InstanceOwnership
from tools.manual_job import _owner_actor
from baton_v12.job_manager import manual_direction


def _reference(value):
    if type(value) is not dict or set(value) != {'path', 'digest'}:
        owner.refuse('an input reference has exactly path and digest')
    path = Path(value['path'])
    if not path.is_absolute() or path.is_symlink():
        owner.refuse('Start input references require absolute regular files')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            owner.refuse('Start input is not a regular file')
        raw = os.read(fd, 32769)
    finally:
        os.close(fd)
    if len(raw) > 32768 or digest_of_bytes(raw) != value['digest']:
        owner.refuse('Start input exceeds its bound or differs from its exact digest')
    try:
        text = raw.decode('utf-8')
    except UnicodeError:
        owner.refuse('Start correction and evidence must be UTF-8 text')
    return dict(value, text=text)


def _inputs(candidate, evidence, line):
    held = None
    if candidate is not None:
        if type(candidate) is not dict or set(candidate) != {'attempt_id', 'base', 'head', 'correction'}:
            owner.refuse('candidate requires attempt_id, base, head and correction')
        if line is None or candidate['base'] != line['declared_base']:
            owner.refuse('candidate base differs from this Job development line')
        for key in ('base', 'head'):
            value = candidate[key]
            if type(value) is not str or len(value) != 40 or any(c not in '0123456789abcdef' for c in value):
                owner.refuse('candidate identities are full Git SHA-1 object IDs')
        if manual_direction.adopting(candidate):
            materials = [_reference(one) for one in evidence]
            manual_direction.verification(candidate, materials, actor=None)
            return candidate, materials
        correction = _reference(candidate['correction'])
        # Validate only in a disposable copy. Never apply owner content to the
        # product checkout or retained producer's line.
        with tempfile.TemporaryDirectory(prefix='baton-start-') as root:
            environment = {'PATH': os.defpath, 'HOME': root, 'GIT_CONFIG_NOSYSTEM': '1',
                           'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_TERMINAL_PROMPT': '0'}
            def git(*args, input=None):
                done = subprocess.run(['git', '-c', 'core.hooksPath=' + os.devnull, *args], input=input, capture_output=True, timeout=30, env=environment)
                if done.returncode:
                    owner.refuse('prepared correction is unsafe, ambiguous or does not apply to the selected Git head')
                return done.stdout
            clone = str(Path(root, 'candidate'))
            git('clone', '--no-hardlinks', '--no-checkout', '--', review_cycles.line_git(line["line_path"]), clone)
            git('-C', clone, 'checkout', '--detach', candidate['head'])
            git('-C', clone, 'merge-base', '--is-ancestor', candidate['base'], candidate['head'])
            git('-C', clone, 'apply', '--index', '--check', '--', input=correction['text'].encode())
            git('-C', clone, 'apply', '--index', '--', input=correction['text'].encode())
            changes = git('-C', clone, 'diff', '--raw', '--no-abbrev', '--no-renames', '-z', 'HEAD').split(b'\0')
            for entry in changes:
                if entry.startswith(b':') and any(mode in entry.split()[:2] for mode in (b':120000', b'120000', b':160000', b'160000')):
                    owner.refuse('prepared correction changes a symlink or Git submodule')
        held = dict(candidate, correction=correction)
    materials = [_reference(one) for one in evidence]
    if len(json.dumps(dict(candidate=held, evidence=materials)).encode()) > 40000:
        owner.refuse('Start inputs exceed the bounded inbox delivery; use concise evidence')
    return held, materials


def owner_inputs(stages, kind, candidate, evidence, *, line, pinned=None, actor=None):
    """09V: THE ONE validation of the inputs given to an owner Start of phase KIND, `(candidate, materials)`: the
    inputs the phase takes (`owner.start_inputs`), the candidate and evidence files (`_inputs`: a review's exact
    candidate binds its owner verification), and for the review that takes no candidate (the approval-followed
    design review) evidence that is exactly one `baton.owner-verification/1` document for its PINNED checkpoint
    (`attempt_id`, `base`, `head`). Start calls it; printed exits are tested against it."""
    owner.require_inputs(stages, kind, candidate=candidate)
    candidate, materials = _inputs(candidate, evidence, line)
    if pinned is not None and candidate is None and materials:
        manual_direction.verification(dict(pinned, correction=None), materials, actor=actor)
    return candidate, materials


def _pinned(control, design_input):
    """The candidate identity a pinned design input names (its producer and checkpoint's base and head), or None."""
    if design_input is None:
        return None
    from baton_v12.worker_manager import review_cycles
    evidence = review_cycles.checkpoint_of(control, design_input['checkpoint_id'])['evidence']
    return dict(attempt_id=design_input['producer'], base=evidence['base'], head=evidence['head'])


def _reviewer_ceased(control, attempt_id):
    """Positive cessation of the failed design reviewer, either way it ended.

    Owner ruling 2026-12-07: a reviewer that LAUNCHED and was interrupted
    settles through `settle-attempt` and then retries exactly as a pre-launch
    failure does. Both are the same positive fact -- the reviewer cannot still
    be acting -- proved by the ended-before-start cessation record or by the
    settled runtime's own committed custody (destroyed, cleanup retained or
    complete, token returned).
    """
    from baton_v12.worker_manager import attempts
    from baton_v12.worker_manager import owner_phase_start as custody
    if (attempts.provider_home_cessation_of(control, attempt_id) or {}).get('ended_before_start'):
        return True
    record = next((one for one in attempts.runtime_recovery_inventory(control)
                   if one['attempt_id'] == attempt_id), None)
    return record is not None and custody._ceased(control, record)


def _design_input(jobs, control, rows, stage, line=None):
    """The pinned input of a retry of the review an owner approval follows (`design_approval.retried_pair`): the
    current checkpoint of the producer it judges."""
    from baton_v12.job_manager import design_approval
    from baton_v12.worker_manager import review_cycles
    if design_approval.continuation(jobs, stage['job_id']) is not None:
        owner.refuse(f"this Job's {stage['kind']} has already been approved")
    designing, _ = design_approval.retried_pair(jobs, stage['job_id'])
    design = next(row for row in rows if row['kind'] == designing)
    producer = episodes.live_of(jobs, design['stage_id'])
    if producer is None:
        owner.refuse(f"{stage['kind']} requires a current {designing} producer")
    failed = episodes.live_of(jobs, stage['stage_id'])
    failed_id = failed['attempt_id'] if failed else None
    if not failed_id or not _reviewer_ceased(control, failed_id):
        owner.refuse(f"{stage['kind']} retry requires the selected reviewer ended before launch or settled after interruption")
    if line is None:
        line = custody.inspect(control, line_id=owner.selected_line(jobs, stage['job_id'], stage['work_id']), failed_review=failed_id, authority_uuid=jobs.authority_uuid,
                               work_id=stage['work_id'], attempt_ids=[producer['attempt_id']])
    custody.reviewable(control, line)
    checkpoint = review_cycles.checkpoint_of(control, line['current_checkpoint_id'])
    writer = review_cycles.writer_of(control, checkpoint['writer_id'])
    if checkpoint['state'] != 'frozen' or writer['runtime_attempt_id'] != producer['attempt_id']:
        owner.refuse(f"{stage['kind']} checkpoint differs from the current {designing} producer")
    return dict(checkpoint_id=checkpoint['checkpoint_id'], producer=producer['attempt_id'])


def _start(selector_path, *, job_id, phase, operation_id, body=None, candidate=None, evidence=(), provider=None, clock):
    selected = instance.read(selector_path)
    with stack.admission(Path(selected['state'])), ExitStack() as opened:
        instance.verify(selected)
        actor = _owner_actor(selected, selector_path)
        configuration = stopped_settlement._document(selected['deployment'])
        places = instance.layout(selected['destination'])
        if configuration['authority_uuid'] != selected['authority_uuid'] or Path(configuration['authority_store']).resolve() != Path(places['authority_store']).resolve():
            owner.refuse('Start deployment and installed Authority differ')
        options = dict(incarnation='owner-start', clock=clock)
        jobs = opened.enter_context(JobStore.open(selected['job_store'], authority_uuid=selected['authority_uuid'], **options))
        control = opened.enter_context(ControlStore.open(selected['control_store'], **options))
        authority = opened.enter_context(Authority.open(places['authority_store'], expected_authority_uuid=selected['authority_uuid']))
        rows = submission.stages_of(jobs, job_id)
        matches = owner.phase_matches(jobs, job_id, phase)
        if len(matches) != 1:
            owner.refuse('Start requires one unambiguous declared phase')
        stage = matches[0]
        # 084E1: the pair an owner approval follows (design-code/2's design and design review), by the frozen lookup.
        from baton_v12.job_manager import design_approval
        designing, approval_review = design_approval.retried_pair(jobs, job_id)
        # 084E1 (review r2 C-a): what the phase IS, by its frozen record (`owner.recovered_producer`): a producer, a
        # review, and the producer it writes or judges -- never a stage key.
        from baton_v12.job_manager import stage_roles
        frozen, writing = owner.recovered_producer(jobs, job_id, stage['kind'])
        producing = frozen is not None and stage_roles.is_producer(frozen)
        reviewing = frozen is not None and stage_roles.is_review(frozen)
        work = authority.project_work(stage['work_id'])
        if not authority.holds_capability(actor['participant'], 'start-phase', scope=work['scope']):
            owner.refuse("the installed owner needs the start-phase capability in this Job's scope")
        requested = dict(job_id=job_id, phase=phase, operation_id=operation_id,
                         body=body, candidate=candidate, evidence=list(evidence), **({'provider': provider} if provider is not None else {}))
        if jobs.operation_record(owner.request_identity(requested)) is not None:
            owner.enqueue(jobs, selector_path, requested)  # enforce the queued original operands after restart too
        # Replay is selected solely by stable caller operands, before reading
        # mutable runtime, line or input files. Retained input text is journalled.
        operation = owner.KIND + ':' + digest(dict(job_id=job_id, operation=operation_id))[7:]
        old = jobs.operation_record(operation)
        intent = jobs.operation_record(operation + ':intent')
        if old is not None or intent is not None:
            record = json.loads((old or intent)['result'])
            original_candidate = record['candidate']
            refs = original_candidate if original_candidate is None or manual_direction.adopting(original_candidate) else dict(original_candidate, correction={key: original_candidate['correction'][key] for key in ('path', 'digest')})
            original_evidence = [{key: item[key] for key in ('path', 'digest')} for item in record['evidence']]
            if record.get('provider') != provider:
                owner.refuse('Start operation was already used with another provider')
            if (record['phase'], record['body'], refs, original_evidence, record['actor']) != (phase, body, candidate, list(evidence), actor):
                owner.refuse('Start operation was already used with different operands')
            if old is not None:
                return record
            start_withdrawal.require_active(jobs, record)
            opened.enter_context(InstanceOwnership.of(control, configuration).held())
            selection = record
        else:
            opened.enter_context(InstanceOwnership.of(control, configuration).held())
            _settle_prior(configuration, jobs, control, rows, stage)
            custody.prove_assignment(control, authority.assignment_of(stage['work_id']))
            live = [owner.current_episode(jobs, row['stage_id']) for row in rows]
            failed = owner.current_episode(jobs, stage['stage_id']) if stage['kind'] == approval_review else None
            line = custody.inspect(control, line_id=owner.selected_line(jobs, stage['job_id'], stage['work_id']), failed_review=failed['attempt_id'] if failed else None, authority_uuid=selected['authority_uuid'], work_id=stage['work_id'],
                                   attempt_ids=[one['attempt_id'] for one in live if one])
            from baton_v12.worker_manager import implementation_recovery, frozen_output_of
            recovered = implementation_recovery.current(control, line) if line is not None else None
            if recovered is not None:
                failed = frozen_output_of(control, recovered['attempt_id'])
                if not producing or failed is None or failed['disposition'] != 'unable':
                    owner.refuse(f"the recovered input already belongs to its selected implementation successor "
                                 f"{recovered['attempt_id']} on Run {recovered['job_id']}, so no further Start resumes this line"
                                 + implementation_recovery.next_action(recovered, instance=selector_path))
            # 09V: the given inputs by the one rule a printed exit is checked against too (`owner_inputs`); the
            # approval-followed review's verification is bound to its pinned design checkpoint.
            design_input = _design_input(jobs, control, rows, stage, line) if stage['kind'] == approval_review else None
            # 0A7: a review Start of a still-`writing` line is a hand-in or nothing; every refusal of its inputs names
            # the hand-in exits (`_hand_in_refusal`).
            hand_in = line is not None and line['state'] == 'writing' and not producing
            given = candidate
            try:
                candidate, evidence = owner_inputs(stage_roles.job_stages(jobs, job_id), stage['kind'], candidate, evidence,
                                                   line=line, pinned=_pinned(control, design_input), actor=actor)
                profile = stage_execution._profile_of(configuration, None)
                if line is not None:
                    if hand_in and not manual_direction.handing_in(control, candidate):
                        _hand_in_refusal(jobs, job_id, stage['kind'], selector_path, 'review requires a published checkpoint, '
                                         'and the line is still writing with no hand-in of its settled writer')
                    if candidate is not None:
                        from baton_v12.worker_manager import attempts, review_cycles
                        original = next((one for one in live if one and one['attempt_id'] == candidate['attempt_id']), None)
                        if original is None or profile.head_of(line['line_path']) != candidate['head']:
                            owner.refuse('candidate does not identify the current retained producer and Git head')
                        fixed = attempts.assignment_of(control, candidate['attempt_id'])
                        writer = review_cycles.writer_for_attempt(control, attempt_id=candidate['attempt_id'], generation=fixed['generation'])
                        if writer is None or writer['line_id'] != line['line_id']:
                            owner.refuse('candidate belongs to another development line')
                if provider is not None:
                    manual_direction.provider_workers(jobs, stage, provider)
                if reviewing and not manual_direction.recovering(control, candidate):
                    custody.reviewable(control, line)
                if manual_direction.adopting(candidate):
                    if not reviewing or not body or not body.strip():
                        owner.refuse('adoption needs review and a nonblank owner reason')
                    manual_direction.verification(candidate, evidence, actor=actor)
            except contracts.ContractRefusal as error:
                from baton_v12 import exits
                if hand_in and manual_direction.adopting(given) and not exits.carried(error):
                    _hand_in_refusal(jobs, job_id, stage['kind'], selector_path, str(error), error)
                raise
            selection = owner.request(jobs, authority, job_id, phase, operation_id=operation_id, actor=actor,
                                      body=body, candidate=candidate, evidence=evidence, provider=provider, design_input=design_input)
        try:
            start_withdrawal.require_active(jobs, selection)
            # Pending replay is still a new admission: current gates precede
            # custody retention and Authority effects, not just episode insertion.
            _settle_prior(configuration, jobs, control, rows, stage)
            from baton_v12.job_manager import job_control, job_integration
            job_control.refuse_closed(jobs._connection, job_id, 'owner Start', now=jobs._now(), stage_id=stage['stage_id'])
            if job_integration.receipt_of(jobs, job_id) or job_integration.declined_of(jobs, job_id):
                owner.refuse('Start cannot replace a final owner integration disposition')
            if stage['kind'] == approval_review and _design_input(jobs, control, rows, stage) != selection['design_input']:
                owner.refuse(f"the {designing} checkpoint changed before the {approval_review} retry")
            from baton_v12.job_manager.store import job_signature
            if jobs.operation_record(operation + ':observation') is None:
                observed = authority.project_work(stage['work_id'])
                observed_line = custody.inspect(control, line_id=owner.selected_line(jobs, stage['job_id'], stage['work_id']), failed_review=selection['prior'][stage['stage_id']]['attempt_id'] if stage['kind'] == approval_review else None, authority_uuid=selected['authority_uuid'], work_id=stage['work_id'],
                                                attempt_ids=[one['attempt_id'] for one in selection['prior'].values() if one])
                jobs.transact(operation + ':observation', 'owner.start-observation',
                              job_signature('owner.start-observation', {'operation': operation}),
                              lambda _: dict({key: observed[key] for key in ('assignment', 'generation_counter', 'route')}, line=observed_line))
            if selection.get('provider') is not None:
                manual_direction.nominate_provider(jobs, stage, selection['provider'], operation=operation, actor=actor)
            if manual_direction.recovering(control, selection['candidate']):
                from baton_v12.job_manager import manual_takeover
                manual_takeover.take(jobs, authority, job_id, operation_id=operation + ':manual', actor=actor)
            recovery = _failed_input(configuration, jobs, control, authority, selection)
            # Use the declared outgoing implementation route for review. For
            # a writer phase (implementation or design) reuse the original
            # claim route of its own stage, never an endpoint alias.
            # 084L (owner Round 12): the workers THE ONE ELIGIBILITY (`scheduler.eligible`) admits to this phase, from
            # the whole Run under its pins (`scheduler.run_bindings`); a configured role restricts nothing.
            from baton_v12.job_manager import cost_tier
            eligible, _ = scheduler.eligible_among(configuration['workers'], stage_roles.job_stages(jobs, stage['job_id']),
                                                   scheduler.stage_record(jobs, stage),
                                                   bound=scheduler.run_bindings(jobs, stage['job_id']),
                                                   context=cost_tier.eligibility_context(jobs, stage))
            producer = next(row for row in rows if writing is not None and row['kind'] == writing['key'])
            prior = episodes.episodes_of(jobs, producer['stage_id'])
            routes = {claim['work_route'] for one in prior for claim in claimed_offers_for(control, one['attempt_id'])}
            if stage['kind'] == approval_review:
                failed = selection['prior'][stage['stage_id']]['attempt_id']
                routes = {claim['work_route'] for claim in claimed_offers_for(control, failed)}
            elif reviewing:
                # 084L3 (owner Round 12): the outgoing review route every worker that may produce hands on to when it
                # produces (`single_worker.lane_given`), whatever its configured role.
                routes = {single_worker.lane_given(one['deployment'], scheduler.PRODUCER_LANE)['review_route']
                          for one in scheduler.stage_workers(configuration['workers'])}
            if not routes and producing:
                routes = {work['route']}
            if len(routes) != 1:
                owner.refuse('the selected phase has no unambiguous configured route')
            route = routes.pop()
            workers = [one for one in eligible if authority.handles_route(route, one['deployment']['participant'])]
            if not workers:
                owner.refuse('no configured phase-specific worker handles the selected route')
            fixed = authority.assignment_of(stage['work_id'])
            custody.prove_assignment(control, fixed)
            custody.prepare(control, selection=selection, profile=stage_execution._profile_of(configuration, None),
                            retention_policy_digest=configuration['retention_policy_digest'], recovery=recovery)
            start_withdrawal.require_active(jobs, selection)
            custody.discharge_review_gate(control, authority, selection, route, configuration['retention_policy_digest'],
                lambda participant: AuthorityPort(single_worker._AuthoritySession(authority.session(participant)), claim_signature))
            # Freeze the exact assignment operand before asking Authority, so a
            # lost reply never selects the new generation on retry.
            key = operation + ':assignment'
            from baton_v12.job_manager.store import job_signature
            assigned = jobs.transact(key, 'owner.start-assignment', job_signature('owner.start-assignment', {'operation': operation}),
                                     lambda _: {'expect': fixed})
            start_withdrawal.require_active(jobs, selection)
            authority.session(actor['participant']).start_phase({'work_id': stage['work_id'], 'operation_id': operation,
                                                               'to_route': route, 'expect': assigned['expect']})
            return owner.admit(jobs, control, authority, selection)
        except Exception as error:
            from baton_v12.contracts import ContractRefusal
            from baton_v12.checkpoint_profiles import ProfileRefusal
            from baton_v12.worker_manager import implementation_recovery
            if isinstance(error, implementation_recovery.RecoveryRefusal):
                error = error.at_instance(selector_path)
            elif producing and isinstance(error, (ContractRefusal, ProfileRefusal)) and not any(word in str(error) for word in ('manager ', 'baton-v12-stack ')):
                message = str(error) + implementation_recovery.next_action(selection, instance=selector_path)
                error = (ContractRefusal(error.category, error.code, message) if isinstance(error, ContractRefusal)
                         else ProfileRefusal(message))
            # Retain direct refusals as well as serving queue answers, only
            # after owner authentication and the exact intent are established.
            from baton_v12.job_manager.store import job_signature
            kind = owner.KIND + '.failure'
            failure = dict(job_id=job_id, start_operation=operation, type=type(error).__name__, message=str(error))
            jobs.transact(operation + ':failure:' + digest(failure)[7:], kind, job_signature(kind, failure),
                          lambda _: dict(failure, recorded_at=clock()))
            raise error


def _hand_in_refusal(jobs, job_id, review, selector, message, cause=None):
    """0A7 (Drift 00J): refuse a review Start of a `writing` line (no hand-in, or a hand-in whose candidate or
    verification is wrong) with MESSAGE and its exits: hand the settled writer's exact kept head in to this review
    with the owner's verification, or resume the writer it judges."""
    from baton_v12 import exits
    from baton_v12.job_manager import job_words, stage_roles
    stages = stage_roles.job_stages(jobs, job_id)
    _, producer = owner.producer_of(stages, review)
    found = [job_words.word_exit('hand in', owner.start_words(stages, job_id, review, selector, body='<reason>'),
                                 'once the writer attempt is settled, publish its kept head and review it: the '
                                 'candidate file names the producing attempt and the exact retained head and base with '
                                 'correction null, and the baton.owner-verification/1 document verifies that head')]
    if producer is not None:
        found.append(job_words.word_exit('resume the writer', owner.start_words(stages, job_id, producer['key'], selector, body='<ruling>'),
                                         'resume the retained ' + producer['key'] + ' phase so its writer publishes'))
    category, code = (cause.category, cause.code) if cause is not None else ('refused', 'precondition')
    raise exits.refusal(category, code, message, found) from cause


def _failed_input(configuration, jobs, control, authority, selection):
    from baton_v12.job_manager import failure_analysis
    from baton_v12.worker_manager import failure_cause, frozen_output_of
    from baton_v12.job_manager import owner_phase_start as selected_start, stage_roles
    if manual_direction.rereviewing(control, selection['candidate']):
        return None
    adopt = manual_direction.adopting(selection['candidate'])
    # 084C3: the selected stage's FROZEN record and its exact producer classify the recovery, never a key's word.
    selected, producing = selected_start.recovered_producer(jobs, selection['job_id'], selection['stage_kind'])
    if producing is None or not (adopt or stage_roles.is_producer(selected)):
        if adopt:
            owner.refuse('adoption requires a review of exactly one producer')
        return None
    if adopt and manual_direction.handing_in(control, selection['candidate']):
        return None  # 0A7: custody's Start freezes the never-published writer's head (`custody.prepare`)
    prior =selection['producer'] if adopt else selection['prior'][selection['stage_id']]
    if adopt:
        from baton_v12.worker_manager import implementation_recovery, review_cycles, attempts
        key = implementation_recovery.REVIEW_KIND + ':' + selection['operation_id']
        row = control.operation_record(key)
        if row is not None:
            retained = json.loads(row['result'])
            if retained['authority_context'] != owner.recovery_authorization(jobs, authority, selection):
                owner.refuse('adoption authority or scope changed')
            profile = stage_execution._profile_of(configuration, None)
            line = review_cycles.line_of(control, retained['line_id'])
            profile.validate_recovery_input(line['line_path'], retained['evidence'], residue=retained['protocol_residue'])
            review_cycles.freeze_recovered_checkpoint(control, attempt_id=prior['attempt_id'],
                generation=attempts.assignment_of(control, prior['attempt_id'])['generation'],
                profile=stage_execution._profile_of(configuration, None),
                candidate={k: selection['candidate'][k] for k in ('base', 'head')})
            return None
    original = prior['attempt_id']
    frozen = frozen_output_of(control, original)
    if frozen is None or frozen['disposition'] != 'unable':
        if adopt:
            owner.refuse('adoption requires a sealed verification-failed producer')
        return None
    declaration = failure_cause.declaration_of(failure_cause.attempt_failure_cause_of(control, original))
    if declaration is None or failure_cause.decode(declaration['declared_ending']) != (True, 'verification-failed'):
        if adopt:
            owner.refuse('adoption requires a declared verification failure')
        return None
    failure = failure_analysis.classified_failure(control, original)
    authorization = owner.recovery_authorization(jobs, authority, selection)
    stage = next(row for row in submission.stages_of(jobs, selection['job_id']) if row['kind'] == producing['key'])
    operations = stopped_settlement._composed(configuration, jobs, control)
    try:
        retained = operations.recover_failed_input(stage=dict(stage, **prior), selection=selection, failure=failure,
            stage_class=selected['kind'],
            authorization=authorization, profile=stage_execution._profile_of(configuration, None),
            retention_policy_digest=configuration['retention_policy_digest'])
        if adopt:
            review_cycles.freeze_recovered_checkpoint(control, attempt_id=original, generation=failure['generation'],
                profile=stage_execution._profile_of(configuration, None),
                candidate={k: selection['candidate'][k] for k in ('base', 'head')})
            return None
        return retained
    finally:
        operations.close()


def start(selector_path, *, job_id, phase, operation_id, body=None, candidate=None, evidence=(), provider=None, clock):
    """Perform under the instance guard, or ask its serving owner to perform."""
    from baton_v12.worker_manager import workspaces
    operands = dict(job_id=job_id, phase=phase, operation_id=operation_id,
                    body=body, candidate=candidate, evidence=list(evidence), **({'provider': provider} if provider is not None else {}))
    try:
        return _start(selector_path, **operands, clock=clock)
    except workspaces.ManagerActive:
        pass
    selected = instance.read(selector_path)
    with JobStore.open(selected['job_store'], authority_uuid=selected['authority_uuid'], incarnation='owner-start-client', clock=clock) as jobs:
        request = owner.enqueue(jobs, selector_path, operands)
        import time
        until = time.monotonic() + 30
        while True:
            answer = owner.request_answer(jobs, request)
            if answer is not None:
                if 'refusal' in answer:
                    from baton_v12.job_manager import creation_requests
                    raise creation_requests.answered_refusal(answer['refusal'])  # with the exits it recorded
                return answer['receipt']
            if time.monotonic() >= until:
                return dict(state='pending', request_id=request['request_id'], job_id=job_id,
                            message='The serving manager will perform this request; retry identical operands for its receipt.')
            time.sleep(0.2)


def answer_requests(jobs, control, *, clock):
    """Called by the sole serving manager between sweeps, borrowing its guard."""
    from baton_v12.contracts import ContractRefusal
    for request in owner.queued(jobs):
        try:
            selected = instance.read(request['instance'])
            if (Path(selected['job_store']).resolve() != Path(jobs.database).resolve()
                    or Path(selected['control_store']).resolve() != Path(control.database).resolve()):
                owner.refuse('Start request names another serving instance')
            result = _start(request['instance'], **request['operands'], clock=clock)
        except ContractRefusal as error:
            from tools.job_manager import refusal_answer
            answer = {'refusal': refusal_answer(error)}  # its exits travel as data, beside the prose
        except Exception as error:
            # Retain any committed Start intent, custody and routing. One
            # failed request must not terminate the serving manager.
            import traceback
            traceback.print_exc(file=sys.stderr)
            answer = {'refusal': dict(category='ambiguous', code='operation',
                message=f'Start stopped on {type(error).__name__}: {error}; its durable state is retained.')}
        else:
            answer = {'receipt': result}
        owner.acknowledge(jobs, request, answer, owner.answer_request, what='Start')


def main(argv, *, clock=None, stream=None):
    from tools.job_manager import _utc_clock
    given = operands(argv)
    result = start(given.pop('instance'), **given, clock=clock or _utc_clock())
    print(json.dumps(result, sort_keys=True), file=stream or sys.stdout)
    return 0


def operands(argv):
    """The Start operands of the installed argv (its files read; `--verification` one more evidence reference)."""
    parser = command_errors.ArgumentParser(description=__doc__)
    for name in ('instance', 'job', 'phase'):
        parser.add_argument('--' + name, required=True)
    command_errors.request_id(parser, dest='operation', required=True)
    parser.add_argument('--body')
    parser.add_argument('--provider', help='eligible configured provider for this declared phase')
    parser.add_argument('--candidate', help='JSON exact retained attempt/base/head; with correction null a review re-reviews it, adopts a verification-failed producer, or hands in a settled writer that never published (timed out)')
    parser.add_argument('--verification', help='owner-verification JSON file; retain its exact bytes and digest as evidence')
    parser.add_argument('--evidence', action='append', default=[], help='JSON path/digest reference (repeatable)')
    args = parser.parse_args(argv)
    args.instance = instance.selector_path(args.instance)
    candidate = None if args.candidate is None else json.loads(Path(args.candidate).read_text())
    evidence = [json.loads(one) for one in args.evidence]
    if args.verification is not None:
        path = Path(args.verification).absolute()
        evidence.append(dict(path=str(path), digest=digest_of_bytes(path.read_bytes())))
    return dict(instance=args.instance, job_id=args.job, phase=args.phase, operation_id=args.operation, body=args.body,
                candidate=candidate, evidence=evidence, provider=args.provider)


def _settle_prior(configuration, jobs, control, rows, selected):
    """Settle only this Job's ended reservations through their original owners."""
    from baton_v12.job_manager import scheduler, job_control, job_integration
    from baton_v12.worker_manager import attempts, model_attribution, review_cycles
    job_id = selected['job_id']
    job_control.refuse_closed(jobs._connection, job_id, 'owner Start', now=jobs._now(), stage_id=selected['stage_id'])
    if job_integration.receipt_of(jobs, job_id) or job_integration.declined_of(jobs, job_id):
        owner.refuse('Start cannot replace a final owner integration disposition')
    wanted = []
    for row in rows:
        episode = episodes.live_of(jobs, row['stage_id'])
        if episode is None:
            continue
        allocation = scheduler.allocation_of(jobs, episode['attempt_id'])
        if allocation is None or allocation['allocation_state'] == 'released':
            continue
        runtime = attempts.attempt_runtime_of(control, episode['attempt_id'])
        if allocation['allocation_state'] == 'recovery-required':
            owner.refuse('Start cannot release a recovery-required provider allocation; '
                         'attempt ' + episode['attempt_id'] + ' holds that outstanding recovery')
        # Work 033: a provider failure produced no acceptable work. Its runtime
        # was POSITIVELY observed stopped (`quiescent`); Start settles it as
        # non-work through the ordinary settlement owner below. Anything that
        # might still execute (running, uncertain, start-requested) refuses.
        non_work = (runtime is not None and runtime['execution_runtime'] == 'quiescent'
                    and model_attribution.provider_failure(control, episode['attempt_id']) is not None
                    and model_attribution.acceptance_of(control, episode['attempt_id']) is None)
        if not non_work and (runtime is None or runtime['execution_runtime'] != 'destroyed'):
            from baton_v12 import exits
            from baton_v12.job_manager import owner_settlement
            raise exits.refusal('refused', 'precondition', 'Start requires exact prior runtime cessation; attempt '
                                + episode['attempt_id'] + "'s runtime is "
                                + ('not recorded' if runtime is None else repr(runtime['execution_runtime']))
                                + ' and settling that execution is the outstanding obligation',
                                owner_settlement.ordinary_exits(jobs, dict(job_id=job_id, phase=row['kind'], attempt_id=episode['attempt_id'])))
        wanted.append(dict(row, **episode, non_work=non_work))
    if not wanted:
        return
    operations = stopped_settlement._composed(configuration, jobs, control)
    try:
        for stage in wanted:
            attempt = stage['attempt_id']
            runtime = attempts.attempt_runtime_of(control, attempt)
            scheduler.hold_settlement(jobs, attempt)
            if runtime['cleanup'] not in ('complete', 'retained'):
                if stage['non_work']:
                    operations.settle_ended_attempt(stage={key: value for key, value in stage.items() if key != 'non_work'}, retire_stopped=True)
                    if attempts.attempt_runtime_of(control, attempt)['execution_runtime'] != 'destroyed':
                        owner.refuse('Start settlement of a provider failure requires the exact runtime destroyed')
                else:
                    operations.settle_ended_attempt(stage={key: value for key, value in stage.items() if key != 'non_work'})
            review_cycles.end_retained_review(control, attempt_id=attempt)
            from baton_v12.worker_manager import tokens
            inventory = next(one for one in attempts.runtime_recovery_inventory(control) if one['attempt_id'] == attempt)
            if not inventory['token'] or not inventory['token']['returned']:
                owner.refuse('Start settlement requires the exact returned token')
            allocation = scheduler.allocation_of(jobs, attempt)
            ending = operations.release_settled_assignment(allocation['worker_id'], runtime['assignment'], 'owner-start-settlement:' + attempt)
            scheduler.confirm_settlement(jobs, attempt, runtime['assignment'], ending)
            scheduler.release(jobs, attempt, 'cleanup-retained')
    finally:
        operations.close()
