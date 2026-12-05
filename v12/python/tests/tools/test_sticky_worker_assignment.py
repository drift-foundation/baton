"""SCH-3a deterministic admission, allocation and correction proofs. No live providers."""
import copy
import json
import threading
import time
from pathlib import Path
from unittest import mock

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import JobStore, scheduler, submission
from tests.job_manager import fixtures, test_scheduling as scheduling
from tests.tools import test_creation_while_serving as serving
from tests.tools import test_stage_execution as lifecycle
from tools import instance, job_manager, pool, worker_assignment


class Allocation(scheduling.PoolCase):
    def prepare(self, diversity=None):
        document = scheduling.pool()
        for worker in document['workers']:
            worker['provider'] = 'codex' if worker['worker_id'] != 'review-b' else 'claude'
        self.activate(document)
        review = fixtures.stage('review', 'work:one')
        if diversity:
            review['provider_diversity'] = diversity
        submission.submit(self.jobs, fixtures.submission(jobs=[
            fixtures.job('one', stages=[fixtures.stage('implementation', 'work:one'), review]),
            fixtures.job('two', stages=[fixtures.stage('implementation', 'work:two'), fixtures.stage('review', 'work:two')]),
            fixtures.job('three', stages=[fixtures.stage('implementation', 'work:three')])]))
        return self.attempting(self.jobs, 'one/implementation'), self.attempting(self.jobs, 'one/review')

    def test_diversity_preference_and_mandatory_wait(self):
        impl, review = self.prepare('required')
        self.assertEqual(scheduler.reserve(self.jobs, impl)['worker_id'], 'impl-a')
        # Hold only the cross-provider reviewer; an available same-provider
        # subscription never satisfies a mandatory cross-provider requirement.
        blocker = self.attempting(self.jobs, 'two/review')
        scheduler.reserve(self.jobs, blocker, excluded={'worker_ids': ['review-a']})
        with self.assertRaises(ContractRefusal):
            scheduler.reserve(self.jobs, review)
        scheduler.release(self.jobs, blocker['attempt_id'], 'completed')
        self.assertEqual(scheduler.reserve(self.jobs, review)['worker_id'], 'review-b')

    def test_soft_diversity_and_independent_same_provider(self):
        impl, review = self.prepare('preferred')
        scheduler.reserve(self.jobs, impl)
        blocker = self.attempting(self.jobs, 'two/review')
        scheduler.reserve(self.jobs, blocker, excluded={'worker_ids': ['review-a']})
        allocation = scheduler.reserve(self.jobs, review)
        self.assertEqual(allocation['worker_id'], 'review-a')
        self.assertNotEqual(allocation['canonical_principal'], scheduler.allocation_of(self.jobs, impl['attempt_id'])['canonical_principal'])

    def test_preferred_provider_outranks_unused_same_provider(self):
        impl, review = self.prepare()
        scheduler.reserve(self.jobs, impl)
        blocker = self.attempting(self.jobs, 'two/review')
        scheduler.reserve(self.jobs, blocker, excluded={'worker_ids': ['review-a']})
        scheduler.release(self.jobs, blocker['attempt_id'], 'completed')
        self.assertEqual(scheduler.reserve(self.jobs, review)['worker_id'], 'review-b')

    def test_rotation_ties_and_continuations_do_not_age_assignment(self):
        first, _ = self.prepare()
        self.assertEqual(scheduler.reserve(self.jobs, first)['worker_id'], 'impl-a')
        scheduler.release(self.jobs, first['attempt_id'], 'completed')
        second = self.attempting(self.jobs, 'two/implementation')
        self.assertEqual(scheduler.reserve(self.jobs, second)['worker_id'], 'impl-b')
        scheduler.release(self.jobs, second['attempt_id'], 'completed')
        # Constant fixture clock gives equal timestamps; stable ID wins.
        third = self.attempting(self.jobs, 'three/implementation')
        self.assertEqual(scheduler.reserve(self.jobs, third)['worker_id'], 'impl-a')
        self.assertEqual(self.jobs._connection.execute('SELECT COUNT(*) FROM assignment_history').fetchone()[0], 3)
        scheduler.reserve(self.jobs, third)
        self.assertEqual(self.jobs._connection.execute('SELECT COUNT(*) FROM assignment_history').fetchone()[0], 3)

    def test_busy_bound_coder_waits_across_restart_and_recovery(self):
        first, _ = self.prepare()
        scheduler.reserve(self.jobs, first)
        scheduler.release(self.jobs, first['attempt_id'], 'completed')
        second = self.attempting(self.jobs, 'two/implementation')
        scheduler.reserve(self.jobs, second, excluded={'worker_ids': ['impl-b']})
        correction = fixtures.successor(self.jobs, first)
        before = scheduler.role_assignment(self.jobs, 'one', 'implementation')
        with self.assertRaisesRegex(ContractRefusal, 'bound worker'):
            scheduler.reserve(self.jobs, correction)
        self.jobs.close()
        self.jobs = self.store(incarnation='restarted')
        self.assertEqual(scheduler.role_assignment(self.jobs, 'one', 'implementation'), before)
        scheduler.require_recovery(self.jobs, second['attempt_id'])
        with self.assertRaises(ContractRefusal):
            scheduler.reserve(self.jobs, correction)
        scheduler.release(self.jobs, second['attempt_id'], 'recovered-and-settled')
        self.assertEqual(scheduler.reserve(self.jobs, correction)['worker_id'], 'impl-a')
        self.assertEqual(self.jobs._connection.execute('SELECT COUNT(*) FROM assignment_history').fetchone()[0], 2)

    def test_reassignment_is_role_scoped_safe_and_replay_exact(self):
        first, review = self.prepare()
        scheduler.reserve(self.jobs, first)
        scheduler.reserve(self.jobs, review)
        before = scheduler.role_assignment(self.jobs, 'one', 'review')
        operands = dict(operation_id='owner-1', job_id='one', role='implementation', worker_id='impl-b', expected_worker_id='impl-a', actor=dict(participant='owner', principal='owner-principal', uid=0, authority_uuid=fixtures.UUID))
        with self.assertRaisesRegex(ContractRefusal, 'safe settlement'):
            scheduler.reassign(self.jobs, **operands)
        scheduler.release(self.jobs, first['attempt_id'], 'completed')
        receipt = scheduler.reassign(self.jobs, **operands)
        self.assertEqual(scheduler.reassign(self.jobs, **operands), receipt)
        with self.assertRaises(ContractRefusal):
            scheduler.reassign(self.jobs, **dict(operands, worker_id='impl-a'))
        self.assertEqual(scheduler.role_assignment(self.jobs, 'one', 'review'), before)
        self.assertEqual(scheduler.reserve(self.jobs, fixtures.successor(self.jobs, first))['worker_id'], 'impl-b')

    def test_continuation_keeps_original_age_with_distinct_timestamps(self):
        first, _ = self.prepare()
        scheduler.reserve(self.jobs, first)
        scheduler.release(self.jobs, first['attempt_id'], 'completed')
        self.instants.append(fixtures.SOON)
        second = self.attempting(self.jobs, 'two/implementation')
        scheduler.reserve(self.jobs, second)
        scheduler.release(self.jobs, second['attempt_id'], 'completed')
        self.instants.append(fixtures.LATER)
        correction = fixtures.successor(self.jobs, first)
        scheduler.reserve(self.jobs, correction)
        scheduler.release(self.jobs, correction['attempt_id'], 'completed')
        third = self.attempting(self.jobs, 'three/implementation')
        self.assertEqual(scheduler.reserve(self.jobs, third)['worker_id'], 'impl-a')

    def test_concurrent_jobs_reserve_distinct_workers_once(self):
        first, _ = self.prepare()
        barrier = threading.Barrier(2)
        answers, errors = [], []
        def allocate(job):
            try:
                with JobStore.open(self.job_path, authority_uuid=fixtures.UUID, incarnation=job, clock=self.clock) as store:
                    stage = self.attempting(store, job + '/implementation')
                    barrier.wait(10)
                    answers.append(scheduler.reserve(store, stage))
            except BaseException as error:
                errors.append(error)
        threads = [threading.Thread(target=allocate, args=(job,)) for job in ('one', 'two')]
        for thread in threads: thread.start()
        for thread in threads: thread.join(20)
        self.assertEqual(errors, [])
        self.assertEqual({a['worker_id'] for a in answers}, {'impl-a', 'impl-b'})
        self.assertEqual(len(scheduler.allocation_rows(self.jobs)), 2)


class Admission(serving.ServingCase):
    def mixed_pool(self):
        self.pool(two_codex=True)
        given = self.configuration()
        template = next(w for w in given['workers'] if w['role'] == 'review')['deployment']
        candidate = pool.composed(given, worker_id='review-b', role='review', participant='baton.review-b',
            image_reference='baton-v12-worker:test', image_digest=self.config['image_digest'], cli_build='0.169.0',
            network=self.config['network'], credential_sources=str(Path(self.root, 'credential-sources.json')),
            credentials=['codex=operator-file:shared'], workspace_group=self.config['workspace_group'],
            task_document=template['task_document'], record_path='work/records/2026/08/finding-v12-work-tags/findings/finding-v12-work-label-protocol-cli',
            checkout=self.checkout, verifier_layout=template['verifier_layout'],
            provider_selection=dict(provider='codex', requested_model='gpt-6-astra', reported_identity='gpt-6-astra', cli_build='0.169.0'))['worker']
        inputs = json.loads(Path(self.state, 'install-inputs.json').read_text())
        inputs['workers'].append(candidate)
        self.bootstrapped(inputs)
        return [w['deployment']['profile_name'] for w in self.configuration()['workers'] if w['role'] == 'review']

    def options(self, profiles):
        return ['--implementation-worker', 'impl-a', '--review-profile', profiles[0], '--review-profile', profiles[1], '--provider-diversity', 'preferred']

    def test_default_creation_freezes_all_distinct_eligible_profiles(self):
        profiles = self.mixed_pool()
        result = self.command('Pool profiles', 'Use the qualified project pool')
        self.assertEqual(result.code, 0, result.err)
        jobs, _ = self.rows()
        review = next(s for s in submission.stages_of(jobs, result.said['job_id']) if s['kind'] == 'review')
        self.assertEqual({p['profile_name'] for p in review['eligible_profiles']}, set(profiles))
        self.assertEqual(self.command('Pool profiles', 'Use the qualified project pool').said, result.said)

    def test_direct_mixed_creation_exact_replay_and_frozen_profiles(self):
        profiles = self.mixed_pool()
        result = self.command('Mixed', 'Select a compatible reviewer', *self.options(profiles))
        self.assertEqual(result.code, 0, result.err)
        repeated = self.command('Mixed', 'Select a compatible reviewer', *self.options(profiles))
        self.assertEqual(repeated.said, result.said, repeated.err)
        store, _ = self.rows()
        stages = submission.stages_of(store, result.said['job_id'])
        review = next(s for s in stages if s['kind'] == 'review')
        self.assertEqual({p['profile_name'] for p in review['eligible_profiles']}, set(profiles))
        self.assertEqual(review['provider_diversity'], 'preferred')
        self.assertEqual(len(submission.job_rows(store)), 1)
        denied = self.command('Mixed', 'Changed intent', *self.options(profiles))
        self.assertNotEqual(denied.code, 0)

    def test_shared_subscription_allows_concurrent_distinct_workers(self):
        self.pool(two_codex=True)
        inputs = json.loads(Path(self.state, 'install-inputs.json').read_text())
        coders = [w for w in inputs['workers'] if w['role'] == 'implementation']
        coders[1]['deployment']['credential_profile'] = copy.deepcopy(coders[0]['deployment']['credential_profile'])
        self.bootstrapped(inputs)
        self.engine = serving.SERVING['engine'] = lifecycle._ConcurrentEngine()
        serving.SERVING['credential_provider'] = lambda provider, reference: b'synthetic-shared-subscription'
        def script():
            commands = [('shared-' + suffix, 'Independent task ' + suffix) for suffix in ('a', 'b')]
            answers = self.together(*commands)
            for answer in answers:
                self.assertEqual(answer.code, 0, answer.err)
            deadline = time.monotonic() + 30
            while sum(record['running'] for record in self.engine.records.values()) < 2:
                if time.monotonic() > deadline:
                    self.fail(self.diagnosis())
                time.sleep(0.05)
            self.assertEqual(sum(record['running'] for record in self.engine.records.values()), 2)
            for command, answer in zip(commands, answers):
                self.assertEqual(self.command(*command).said, answer.said)
            self.assertEqual(len(self.engine.records), 2)
        self.serve(script)

    def test_serving_mixed_creation_replay_has_one_submission(self):
        profiles = self.mixed_pool()
        def script():
            first = self.command('Serving mixed', 'Select reviewer while serving', *self.options(profiles))
            self.assertEqual(first.code, 0, first.err)
            second = self.command('Serving mixed', 'Select reviewer while serving', *self.options(profiles))
            self.assertEqual(first.said, second.said, second.err)
            self.assertEqual(len(self.recorded().jobs), 1)
        self.serve(script)


    def test_authenticated_owner_reassigns_only_review_and_replays_after_restart(self):
        from baton_v12.authority import Authority
        from baton_v12.job_manager import episodes
        from tools import stage_execution
        profiles = self.mixed_pool()
        result = self.command('Owner selection', 'Reassign only review', *self.options(profiles))
        self.assertEqual(result.code, 0, result.err)
        job_id = result.said['job_id']
        jobs, _ = self.rows()
        given = stage_execution.held_configuration(self.configuration())
        with Authority.open(self.owned['authority_store']) as authority:
            principals = {w['deployment']['participant']: authority.principal_of(w['deployment']['participant']) for w in given['workers']}
        scheduler.activate_pool(jobs, stage_execution._pool(given, principals), principals)
        stages = {s['kind']: episodes.attempting(s, episodes.live_of(jobs, s['stage_id'])) for s in submission.stages_of(jobs, job_id)}
        scheduler.reserve(jobs, stages['implementation'], excluded={'worker_ids': ['impl-b']})
        review = scheduler.reserve(jobs, fixtures.planned(jobs, stages['review']))
        self.assertEqual(review['worker_id'], 'review-a')
        producer = scheduler.role_assignment(jobs, job_id, 'implementation')
        selector = instance.layout(self.state)['instance']
        operands = dict(job_id=job_id, role='review', worker_id='review-b', expected_worker_id='review-a', operation_id='owner-review-reassign', clock=job_manager._utc_clock())
        with self.assertRaisesRegex(ContractRefusal, 'safe settlement'):
            worker_assignment.reassign(selector, **operands)
        scheduler.release(jobs, review['assignment_id'], 'deterministic-offer-settled')
        with mock.patch.object(worker_assignment, '_owner_actor', side_effect=ContractRefusal('policy', 'denied', 'not authenticated')):
            with self.assertRaisesRegex(ContractRefusal, 'authenticated'):
                worker_assignment.reassign(selector, **operands)
        receipt = worker_assignment.reassign(selector, **operands)
        self.assertEqual(worker_assignment.reassign(selector, **operands), receipt)
        with self.assertRaises(ContractRefusal):
            worker_assignment.reassign(selector, **dict(operands, worker_id='review-a'))
        self.assertEqual(scheduler.role_assignment(jobs, job_id, 'implementation'), producer)
        self.assertEqual(scheduler.role_assignment(jobs, job_id, 'review')['worker_id'], 'review-b')
        self.assertEqual(jobs._connection.execute('SELECT COUNT(*) FROM assignment_history').fetchone()[0], 3)
        self.assertEqual(len(scheduler.allocation_rows(jobs)), 2)


class Correction(lifecycle.ComposedOneJobCase):
    REPORT = lifecycle.TheComposedJobTraversesReviewAndAcceptance.REPORT
    reviewed = lifecycle.TheComposedJobTraversesReviewAndAcceptance.reviewed
    tick = lifecycle.TheComposedJobTraversesReviewAndAcceptance.tick

    def setUp(self):
        super().setUp()
        from baton_v12.authority import Authority
        with Authority.open(self.authority_path) as authority:
            self.second_principal = authority.principal_of('baton.second')
            authority.add_route_handler(fixtures.ROUTE, 'baton.second')
            self.other_reviewer = authority.principal_of('baton.reviewer-2')
            authority.add_route_handler('rview', 'baton.reviewer-2')
        review = next(s for s in self.submission['jobs'][0]['stages'] if s['kind'] == 'review')
        review['eligible_profiles'] = [dict(profile_name=name, profile_digest=review['profile_digest']) for name in ('aaa-review', review['profile_name'])]
        review['profile_name'] = 'aaa-review'

    def composed_document(self, **members):
        from tools import stage_execution
        given = super().composed_document(**members)
        given['schema'] = stage_execution.MULTI_CONFIG_SCHEMA
        given['job_bindings'] = [dict(job_id='job-a', job_work_id=self.work, review_work_id=self.work,
            line_declared_base=self.base, canonical_target_id=self.base, source_worker_id='implementation-worker')]
        second = self.worker('implementation', participant='baton.second', principal=self.second_principal)
        second['worker_id'] = 'implementation-worker-b'
        given['workers'].append(second)
        alternative = self.worker('review', participant='baton.reviewer-2', principal=self.other_reviewer,
            profile_name='aaa-review', review_route=self.INTEGRATION_ROUTE)
        alternative['worker_id'] = 'review-worker-b'
        given['workers'].append(alternative)
        return given

    def states(self, job, composed):
        from baton_v12.job_manager import status
        result = status(job, composed, observed_at=fixtures.NOW)
        return {s['kind']: s['state'] for j in result['jobs'] if j['job_id'] == 'job-a' for s in j['stages']}

    def worker_of(self, composed, role):
        # The original line explicitly owns its source worker. The other
        # matching coder is genuine configured idle capacity, not its source.
        return next(one['operations']._worker for one in composed.workers if one['worker_id'] == role + '-worker')

    def test_review_correction_wait_restart_and_exact_execution_counts(self):
        from baton_v12.job_manager import sweep
        from tools import stage_execution
        held = self.reviewed(verdict='changes-requested')
        first = scheduler.role_assignment(held.job, 'job-a', 'implementation')
        reviewer = scheduler.role_assignment(held.job, 'job-a', 'review')
        self.assertNotEqual(first['canonical_principal'], reviewer['canonical_principal'])
        # Deterministic capacity blocker, reserved through the real scheduler.
        submission.submit(held.job, fixtures.submission(submission_id='busy-submission', jobs=[
            fixtures.job('busy', stages=[fixtures.stage('implementation', 'work:busy')])]))
        from baton_v12.job_manager import episodes
        stage = submission.stages_of(held.job, 'busy')[0]
        episode = episodes.live_of(held.job, stage['stage_id'])
        blocker = episodes.attempting(stage, episode)
        scheduler.reserve(held.job, blocker, excluded={'worker_ids': ['implementation-worker-b']})
        # Do not run the synthetic blocker as a product Job: only job-a is
        # bound by this deployment, and the blocker proves scheduler capacity.
        for _ in range(4):
            sweep(held.job, held.composed, now=fixtures.NOW)
        allocations = scheduler.allocation_rows(held.job)
        self.assertEqual(len([a for a in allocations if a['stage_id'] == 'job-a/implementation']), 1)
        self.assertFalse(any(a['worker_id'] == 'implementation-worker-b' for a in allocations))
        self.assertEqual(len([v for v in self.engine.starts if '--entrypoint' not in v]), 2)
        # Reconstruct the serving manager over reopened Job storage; no extra
        # producer or review turn appears while the binding remains occupied.
        held.composed.close()
        path = held.job.database
        held.job.close()
        held.job = JobStore.open(path, authority_uuid=self.config['authority_uuid'], incarnation='sticky-restart', clock=lambda: fixtures.NOW)
        self.addCleanup(held.job.close)
        held.composed = stage_execution.operations_from(self.composed_document(line_declared_base=self.base), held.job, held.control,
            engine_run=self.engine, credential_provider=lambda provider, reference: self.secret,
            clock=lambda: fixtures.NOW, checkout=self.checkout)
        self.addCleanup(held.composed.close)
        self._composed = held.composed
        self.assertEqual(scheduler.role_assignment(held.job, 'job-a', 'implementation'), first)
        sweep(held.job, held.composed, now=fixtures.NOW)
        self.assertEqual(len([v for v in self.engine.starts if '--entrypoint' not in v]), 2)
        scheduler.release(held.job, blocker['attempt_id'], 'deterministic-blocker-settled')
        self.drive(held.job, held.composed, 'implementation', 'waiting', ticks=12)
        attempts = self.worker_of(held.composed, 'implementation').stage._prepared
        correction = next(a for a in attempts if a != held.attempt_id)
        self.assertEqual(self.turn(held.control, 'implementation', correction, self.mounted(held.composed, 'implementation', correction),
            edits={'harness.py': "print('corrected after independent review')\n"}), 0)
        self.drive(held.job, held.composed, 'review', 'waiting', ticks=12)
        review = next(a for a in self.worker_of(held.composed, 'review').stage._prepared if a != held.review)
        self.assertEqual(self.turn(held.control, 'review', review, self.mounted(held.composed, 'review', review),
            edits={'review-report.json': json.dumps(self.REPORT)}), 0)
        self.drive(held.job, held.composed, 'review', 'completed', ticks=12)
        self.assertEqual(len([v for v in self.engine.starts if '--entrypoint' not in v]), 4)
        self.assertEqual(scheduler.role_assignment(held.job, 'job-a', 'review'), reviewer)
        self.assertEqual(len(scheduler.allocation_rows(held.job, 'job-a/implementation')), 2)
        self.assertEqual(len(scheduler.allocation_rows(held.job, 'job-a/review')), 2)


class DesignAssignments(scheduling.PoolCase):
    def prepare_design(self, diversity, aliases=None):
        document = scheduling.pool()
        document['workers'].append(scheduling.worker('designer', 'implementation', 'baton.designer', ['design']))
        for worker in document['workers']:
            worker['provider'] = 'claude' if worker['worker_id'] in ('review-b', 'impl-b') else 'codex'
            if worker['lane'] == 'review':
                worker['eligible_kinds'].append('design-review')
        self.activate(document, scheduling.principals(document, aliases))
        stages = [fixtures.stage(kind, 'work:one') for kind in ('design', 'design-review', 'implementation', 'review')]
        for stage in stages:
            if stage['kind'] in ('design-review', 'review'):
                stage['provider_diversity'] = diversity
        submission.submit(self.jobs, fixtures.submission(jobs=[fixtures.job('one', stages=stages)]))
        return {stage['kind']: self.attempting(self.jobs, 'one/' + stage['kind']) for stage in stages}

    def test_required_code_excludes_sticky_reviewer_provider(self):
        stages = self.prepare_design('required')
        designer = scheduler.reserve(self.jobs, stages['design'])
        scheduler.release(self.jobs, designer['assignment_id'], 'completed')
        reviewer = scheduler.reserve(self.jobs, stages['design-review'])
        self.assertEqual(reviewer['worker_id'], 'review-b')
        scheduler.release(self.jobs, reviewer['assignment_id'], 'completed')
        code = scheduler.reserve(self.jobs, stages['implementation'])
        self.assertEqual(code['worker_id'], 'impl-a')
        scheduler.release(self.jobs, code['assignment_id'], 'completed')
        self.assertEqual(scheduler.reserve(self.jobs, stages['review'])['worker_id'], 'review-b')
        self.assertEqual(self.jobs._connection.execute("SELECT COUNT(*) FROM assignment_history WHERE role='review'").fetchone()[0], 1)

    def test_preferred_keeps_same_provider_reviewer_and_restart(self):
        stages = self.prepare_design('preferred')
        designer = scheduler.reserve(self.jobs, stages['design'])
        scheduler.release(self.jobs, designer['assignment_id'], 'completed')
        reviewer = scheduler.reserve(self.jobs, stages['design-review'])
        scheduler.release(self.jobs, reviewer['assignment_id'], 'completed')
        code = scheduler.reserve(self.jobs, stages['implementation'], excluded={'worker_ids': ['impl-a']})
        self.assertEqual(code['worker_id'], 'impl-b')
        scheduler.release(self.jobs, code['assignment_id'], 'completed')
        self.jobs.close()
        self.jobs = self.store(incarnation='design-restart')
        self.assertEqual(scheduler.reserve(self.jobs, stages['review'])['worker_id'], reviewer['worker_id'])

    def test_required_waits_without_binding_when_only_review_provider_can_code(self):
        stages = self.prepare_design('required')
        designer = scheduler.reserve(self.jobs, stages['design'])
        scheduler.release(self.jobs, designer['assignment_id'], 'completed')
        reviewer = scheduler.reserve(self.jobs, stages['design-review'])
        scheduler.release(self.jobs, reviewer['assignment_id'], 'completed')
        with self.assertRaises(ContractRefusal) as caught:
            scheduler.reserve(self.jobs, stages['implementation'], excluded={'worker_ids': ['impl-a']})
        self.assertFalse(caught.exception.durable)
        self.assertIsNone(scheduler.role_assignment(self.jobs, 'one', 'implementation'))

    def test_code_cannot_be_alias_of_sticky_reviewer(self):
        stages = self.prepare_design('preferred', {'baton.impl-b': 'principal:review-b'})
        designer = scheduler.reserve(self.jobs, stages['design'])
        scheduler.release(self.jobs, designer['assignment_id'], 'completed')
        reviewer = scheduler.reserve(self.jobs, stages['design-review'])
        scheduler.release(self.jobs, reviewer['assignment_id'], 'completed')
        with self.assertRaises(ContractRefusal):
            scheduler.reserve(self.jobs, stages['implementation'], excluded={'worker_ids': ['impl-a']})


class DesignerIndependence(lifecycle.StageCase):
    def test_designer_cannot_share_reviewer_participant(self):
        workers = self.document()['workers']
        workers.append(self.worker('design', participant='baton.reviewer', principal='designer-principal'))
        self.assertEqual(self.refused(workers=workers).category, 'policy')

    def test_designer_cannot_alias_reviewer_principal(self):
        workers = self.document()['workers']
        workers.append(self.worker('design', participant='baton.designer', principal='reviewer-principal'))
        self.assertEqual(self.refused(workers=workers).category, 'policy')

    def test_designer_cannot_share_implementer_identity(self):
        workers = self.document()['workers']
        workers.append(self.worker('design'))
        self.assertEqual(self.refused(workers=workers).category, 'policy')

    def test_independent_designer_is_composable(self):
        workers = self.document()['workers']
        workers.append(self.worker('design', participant='baton.designer', principal='designer-principal'))
        self.held(workers=workers)
