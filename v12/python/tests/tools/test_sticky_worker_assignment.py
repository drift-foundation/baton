"""SCH-3a deterministic admission, allocation and correction proofs. No live providers."""
from tests.job_manager.fixtures import admitted_submit as admitted_document
import copy
import os
import json
import threading
import time
from pathlib import Path
from unittest import mock

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import JobStore, scheduler, submission
from tests.job_manager import fixtures, test_scheduling as scheduling, test_worker_lock as locks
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
        admitted_document(self.jobs, fixtures.submission(jobs=[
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


class AliasOfTheSoleReviewer(locks.Locking, scheduling.PoolCase):
    """084L4 (review r4 item 2, the reviewer's repro): sole reviewer A (review-a, the only worker on the review's
    profile), its alias A' (impl-a: A's principal, producer B's profile) and producer B (impl-b). Creation's frozen
    profiles admit A' and B alike for the implementation; reservation keeps WORKER-level feasibility
    (`cost_tier.binding_sets` via `cost_tier.narrow`), so A' never produces -- with or without a tier map."""

    def prepare(self, tier_map):
        from baton_v12.job_manager import model_catalog
        rows = [dict(scheduling.worker('impl-a', 'implementation', 'baton.impl-a', ['implementation']), provider='codex'),
                dict(scheduling.worker('impl-b', 'implementation', 'baton.impl-b', ['implementation']), provider='codex'),
                dict(scheduling.worker('review-a', 'review', 'baton.review-a', ['review']), provider='claude',
                     profile_name='solo')]
        document = scheduling.pool(workers=rows)
        if tier_map is not None:
            document['catalog'] = model_catalog.frozen(model_catalog.load(), '/inst', tier_map)
        self.activate(document, scheduling.principals(document, {'baton.impl-a': 'principal:review-a'}))
        admitted_document(self.jobs, fixtures.submission(jobs=[fixtures.job('one', stages=[
            fixtures.stage('implementation', 'work:one'), fixtures.stage('review', 'work:one', profile_name='solo')])]))
        return self.attempting(self.jobs, 'one/implementation')

    def check(self, tier_map):
        impl = self.prepare(tier_map)
        with self.assertRaises(ContractRefusal):
            scheduler.reserve(self.jobs, impl, excluded={'worker_ids': ['impl-b']})
        self.assertEqual(scheduler.allocation_rows(self.jobs), [])
        self.assertEqual(scheduler.reserve(self.jobs, impl)['worker_id'], 'impl-b')
        scheduler.release(self.jobs, impl['attempt_id'], 'completed')
        self.assertEqual(scheduler.reserve(self.jobs, self.attempting(self.jobs, 'one/review'))['worker_id'], 'review-a')

    def test_without_a_tier_map_the_alias_never_produces(self):
        self.check(None)

    def test_with_a_tier_map_the_alias_never_produces(self):
        from tests.job_manager.test_cost_tier import MAP
        self.check(MAP)

    def test_without_a_tier_map_recovery_never_recommends_the_alias(self):
        """084L4 review r1 EDGE: the reassignment/recovery choice (`cost_tier.fresh_choice`) is the next reservation's."""
        from baton_v12.job_manager import cost_tier
        impl = self.prepare(None)
        self.assertEqual(cost_tier.fresh_choice(self.jobs, impl, scheduler.hard_eligible(self.jobs, impl)), {'impl-b'})

    def test_a_locked_sole_reviewer_names_its_unlock(self):
        """084L4 review r1 EDGE: when only the locked reviewer completes the Run, the decision is its unlock."""
        impl = self.prepare(None)
        self.locking()
        self.lock('lock-review-a', worker_id='review-a')
        with self.assertRaises(ContractRefusal) as caught:
            scheduler.reserve(self.jobs, impl)
        for words in ('holds a locked or closed worker', 'review-a', 'pool unlock'):
            self.assertIn(words, caught.exception.message)
        self.assertNotIn('no binding set', caught.exception.message)
        self.assertEqual(scheduler.allocation_rows(self.jobs), [])

    def test_a_locked_producer_and_sole_reviewer_are_one_alternative(self):
        """084L4 review r2 EDGE: with B and A both locked, unlocking A alone admits nothing, so the one alternative
        unlocks both, its steps required together."""
        impl = self.prepare(None)
        self.locking()
        self.lock('lock-review-a', worker_id='review-a')
        self.lock('lock-impl-b', worker_id='impl-b')
        with self.assertRaises(ContractRefusal) as caught:
            scheduler.reserve(self.jobs, impl)
        decision = scheduler.admission_impossible(self.jobs, impl)
        self.assertEqual(len(decision['fixes']), 1, decision)
        self.assertIn(' && ', decision['fixes'][0])
        for worker in ('impl-b', 'review-a'):
            self.assertIn(worker, decision['fixes'][0])
        self.assertIn('run exactly ONE of these:\n  1. ' + decision['fixes'][0], caught.exception.message)


class Admission(serving.ServingCase):
    def mixed_pool(self):
        self.pool(two_codex=True)
        given = self.configuration()
        template = next(w for w in given['workers'] if w['role'] == 'review')['deployment']
        candidate = pool.composed(given, template_version=pool.TEMPLATE_VERSION, worker_id='review-b', role='review', participant='baton.review-b',
            image_reference='baton-v12-worker:test', image_digest=self.config['image_digest'], cli_build='0.169.0',
            network=self.config['network'], credential_sources=str(Path(self.root, 'credential-sources.json')),
            credentials=['codex=operator-file:shared'], workspace_group=self.config['workspace_group'],
            task_document=template['task_document'], record_path='work/records/2026/08/finding-v12-work-tags/findings/finding-v12-work-label-protocol-cli',
            checkout=self.checkout, verifier_layout=template['verifier_layout'],
            provider_selection=dict(provider='codex', requested_model='gpt-6-astra', reported_identity='gpt-6-astra', cli_build='0.169.0', reasoning_level='medium'))['worker']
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
        # 084L3 (owner Round 12): every configured worker's profile -- an implementation worker may review too.
        every = {w['deployment']['profile_name'] for w in self.configuration()['workers'] if w['role'] not in ('integration', 'publication', 'research')}
        self.assertTrue(set(profiles) <= every)
        self.assertEqual({p['profile_name'] for p in review['eligible_profiles']}, every)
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

    def test_required_diversity_refuses_a_review_profile_of_the_implementers_provider(self):
        """05B: the 04D pairing (a review profile running only the
        implementer's provider, with diversity required) is refused before
        any effect, naming every exit; a mixed selection is admitted."""
        self.mixed_pool()
        reviewers = {w['worker_id']: w['deployment']['profile_name'] for w in self.configuration()['workers'] if w['role'] == 'review'}
        same = ['--implementation-worker', 'impl-a', '--review-profile', reviewers['review-b'], '--provider-diversity', 'required']
        refused = self.command('Same provider', 'Review on the implementer provider', *same)
        self.assertNotEqual(refused.code, 0)
        # 084B2b (review r1 5): refused UP FRONT, before the request is retained, by its own selection.
        for words in ("this request's own selection (--implementation-worker, --review-profile) cannot run "
                      "implementation-review/1", "must run on a provider other than every producer's (required provider "
                      "diversity)", "change or drop --implementation-worker or --review-profile", "pool add-worker", "--role review",
                      "--provider-diversity preferred", "nothing was created"):
            self.assertIn(words, refused.err)
        store, _ = self.rows()
        self.assertEqual(len(submission.job_rows(store)), 0)
        # The installed router (`baton-v12-stack job create ... --schedule`)
        # prints the refusal as one `refused:` line, never a traceback.
        import subprocess, sys
        from tests.tools.test_creation_while_serving import PYTHON_ROOT
        held = self.argv(task='Installed same provider', statement='Review on the implementer provider', project=self.creation_projects['impl-a'])
        at = held.index('create')
        # The installed router takes the user spellings (05A: `--run-id`, `--job-scope`).
        user = {'--job-id': '--run-id', '--work-scope': '--job-scope'}
        held = [user.get(one, one) for one in held]
        installed = subprocess.run([sys.executable, '-B', '-m', 'tools.stack_command', 'job', 'create', *held[:at], *held[at + 1:], *same, '--schedule'],
                                   cwd=str(PYTHON_ROOT), capture_output=True, text=True, timeout=120,
                                   env=dict(os.environ, PYTHONPATH=os.pathsep.join(['src', '.']), PYTHONDONTWRITEBYTECODE='1'))
        self.assertEqual(installed.returncode, 1, installed.stderr)
        self.assertNotIn('Traceback', installed.stderr)
        refusals = [line for line in installed.stderr.splitlines() if line.startswith('refused:')]
        self.assertEqual(len(refusals), 1, installed.stderr)
        self.assertTrue(refusals[0].startswith("refused: this request's own selection (--implementation-worker, --review-profile) cannot run"), installed.stderr)
        self.assertEqual(installed.stdout, '')
        self.installed_refusal = installed.stderr
        mixed = ['--implementation-worker', 'impl-a', '--review-profile', reviewers['review-a'], '--review-profile', reviewers['review-b'],
                 '--provider-diversity', 'required']
        admitted = self.command('Mixed required', 'Review on another provider', *mixed)
        self.assertEqual(admitted.code, 0, admitted.err)
        preferred = self.command('Same preferred', 'Same provider is allowed when preferred',
                                 '--implementation-worker', 'impl-a', '--review-profile', reviewers['review-b'], '--provider-diversity', 'preferred')
        self.assertEqual(preferred.code, 0, preferred.err)

    def test_a_review_profile_alone_pairs_with_any_independent_producer(self):
        """084L3 review r2 item 2: every worker may produce, but one selected
        reviewer R is refused only when NO producer is independent of it --
        never because R could also produce (R reviewing R) while an
        implementer I -> R pairing is feasible (`cost_tier.binding_sets`)."""
        self.mixed_pool()
        reviewers = {w['worker_id']: w['deployment']['profile_name'] for w in self.configuration()['workers'] if w['role'] == 'review'}
        only = self.command('Review profile alone', 'One reviewer, any producer', '--review-profile', reviewers['review-b'])
        self.assertEqual(only.code, 0, only.err)

    def test_idle_workers_never_let_the_sole_reviewer_produce(self):
        """084L3 review r3 item 2 (the repro): idle workers, the Codex
        implementers and review-a, the only worker on its (Claude) profile,
        and a Job selecting review-a's profile alone. Creation carries the
        feasible pairings (`creation_ports._admissible_review`) into the
        frozen profiles, so dispatch never reserves review-a for the
        implementation -- with every implementer unavailable it waits."""
        from baton_v12.job_manager import attempting, live_of, scheduler, stage_rows
        from tests.job_manager.test_review_driver import Profile
        self.pool(two_codex=True)
        reviewer = next(w['deployment']['profile_name'] for w in self.configuration()['workers'] if w['worker_id'] == 'review-a')
        self.assertEqual([w['worker_id'] for w in self.configuration()['workers'] if w['deployment']['profile_name'] == reviewer], ['review-a'])
        made = self.command('Idle workers', 'Only one reviewer is selected', '--review-profile', reviewer)
        self.assertEqual(made.code, 0, made.err)
        job_id = made.said['job_id']
        jobs, _ = self.started(Profile())
        implementation = next(s for s in submission.stages_of(jobs, job_id) if s['kind'] == 'implementation')
        self.assertNotIn(reviewer, {p['profile_name'] for p in implementation.get('eligible_profiles') or [implementation]})
        row = next(one for one in stage_rows(jobs) if one['stage_id'] == job_id + '/implementation')
        stage = attempting(row, live_of(jobs, row['stage_id']))
        with self.assertRaises(ContractRefusal):
            scheduler.reserve(jobs, stage, excluded={'worker_ids': ['impl-a', 'impl-b']})
        coders = {w['deployment']['profile_name'] for w in self.configuration()['workers'] if w['worker_id'] in ('impl-a', 'impl-b')}
        self.assertEqual({p['profile_name'] for p in implementation.get('eligible_profiles') or [implementation]}, coders)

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
        admitted_document(held.job, fixtures.submission(submission_id='busy-submission', jobs=[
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
        admitted_document(self.jobs, fixtures.submission(jobs=[fixtures.job('one', stages=stages)]))
        return {stage['kind']: self.attempting(self.jobs, 'one/' + stage['kind']) for stage in stages}

    def test_required_code_excludes_sticky_reviewer_provider(self):
        stages = self.prepare_design('required')
        designer = scheduler.reserve(self.jobs, stages['design'])
        scheduler.release(self.jobs, designer['assignment_id'], 'completed')
        reviewer = scheduler.reserve(self.jobs, stages['design-review'])
        self.assertEqual(reviewer['worker_id'], 'review-b')
        scheduler.release(self.jobs, reviewer['assignment_id'], 'completed')
        # 084L: design-code/2's design and implementation share the Run's one producer binding, so the designer codes.
        code = scheduler.reserve(self.jobs, stages['implementation'])
        self.assertEqual(code['worker_id'], designer['worker_id'])
        scheduler.release(self.jobs, code['assignment_id'], 'completed')
        self.assertEqual(scheduler.reserve(self.jobs, stages['review'])['worker_id'], 'review-b')
        self.assertEqual(self.jobs._connection.execute("SELECT COUNT(*) FROM assignment_history WHERE role='review'").fetchone()[0], 1)

    def test_preferred_keeps_same_provider_reviewer_and_restart(self):
        stages = self.prepare_design('preferred')
        designer = scheduler.reserve(self.jobs, stages['design'])
        scheduler.release(self.jobs, designer['assignment_id'], 'completed')
        reviewer = scheduler.reserve(self.jobs, stages['design-review'])
        scheduler.release(self.jobs, reviewer['assignment_id'], 'completed')
        # 084L: the one producer binding -- the designer codes.
        code = scheduler.reserve(self.jobs, stages['implementation'], excluded={'worker_ids': ['impl-a']})
        self.assertEqual(code['worker_id'], designer['worker_id'])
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
        # 084L: the designer holds the one producer binding; with it unavailable the code stage waits and the
        # binding is not moved.
        before = scheduler.role_assignment(self.jobs, 'one', 'implementation')
        with self.assertRaises(ContractRefusal) as caught:
            scheduler.reserve(self.jobs, stages['implementation'], excluded={'worker_ids': ['impl-a', designer['worker_id']]})
        self.assertFalse(caught.exception.durable)
        self.assertEqual(scheduler.role_assignment(self.jobs, 'one', 'implementation'), before)

    def test_code_cannot_be_alias_of_sticky_reviewer(self):
        stages = self.prepare_design('preferred', {'baton.impl-b': 'principal:review-b'})
        designer = scheduler.reserve(self.jobs, stages['design'])
        scheduler.release(self.jobs, designer['assignment_id'], 'completed')
        reviewer = scheduler.reserve(self.jobs, stages['design-review'])
        scheduler.release(self.jobs, reviewer['assignment_id'], 'completed')
        # 084L3 (owner Round 12: a configured role restricts nothing): another worker may code, never the sticky
        # reviewer nor its alias.
        code = scheduler.reserve(self.jobs, stages['implementation'], excluded={'worker_ids': ['impl-a']})
        self.assertNotIn(code['worker_id'], ('impl-a', 'impl-b', reviewer['worker_id']))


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


from tests.tools import test_design_approval as design_fixture


class PoolPolicyTransition(design_fixture.NineWorkerCase):
    """Nine real identities/stores; deterministic provider and engine boundaries only."""
    def initial_configuration(self):
        from baton_v12.contracts import digest
        from tools import job_task, pool_policy
        given = super().initial_configuration()
        original = {'design-codex-default', 'implementation-worker', 'review-claude'}
        for worker in given['workers']:
            deployment = worker['deployment']
            seconds = 3600 if worker['worker_id'] in original else 7200
            deployment['policy_digest'] = digest(pool_policy.policy(seconds))
            manifest = job_task.manifest_on_work(deployment['input_manifest'],
                given['authority_uuid'][:8] + ('-W1' if seconds == 3600 else '-W987'))
            manifest['policy_digest'] = deployment['policy_digest']
            manifest.pop('manifest_digest')
            manifest['manifest_digest'] = digest(manifest)
            deployment['input_manifest'] = manifest
        from baton_v12.authority import Authority
        with Authority.open(self.authority_path) as authority:
            authority.create_work(given['authority_uuid'][:8] + '-W987', 'impl', operation_id='historical-work', contract='v12-assignment-1')
        self.mixed_workers = copy.deepcopy(given['workers'])
        return given

    def drive(self, job, composed, kind, want, ticks=10):
        try:
            return super().drive(job, composed, kind, want, ticks)
        except AssertionError:
            from baton_v12.job_manager import sweep
            self.fail(str(sweep(job, composed, now=fixtures.NOW)))

    def replay_creation(self, argv):
        import contextlib, io
        from tools import job_manager
        first, second = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(job_manager.main(argv, clock=lambda: fixtures.NOW, stream=first), 0)
            self.assertEqual(job_manager.main(argv, clock=lambda: fixtures.NOW, stream=second), 0)
        self.assertEqual(json.loads(first.getvalue()), json.loads(second.getvalue()))

    def transition_args(self, operation='two-hours'):
        from types import SimpleNamespace
        from tools import worker_image_upgrade
        return SimpleNamespace(instance=self.places['instance'], operation=operation,
            expected_configuration=worker_image_upgrade.file_identity(json.loads(Path(self.places['deployment']).read_bytes())))

    def old_job(self, *, transition_before_review=False):
        self.selection_args = ['--implementation-profile', 'implementation-codex-default', '--review-profile', 'review-claude', '--provider-turn-seconds', '3600']
        self.design_role = 'implementation'
        from tools import job_manager, pool_policy
        original_create = job_manager.main
        with mock.patch.object(job_manager, 'main', wraps=original_create) as called:
            held = self.started_design(ordinary=True)
            self.old_create_args = copy.deepcopy(called.call_args.args[0])
        self.assertEqual(self.turn(held.control, 'implementation', held.attempt_id, held.roots,
            edits={'harness.py': "print('old one-hour Job')\n"}), 0)
        if transition_before_review:
            self.drive(held.job, held.composed, 'implementation', 'completed')
            held.composed.close()
            # add-worker preserves the original install input document.
            inputs = json.loads(Path(self.places['install_inputs']).read_bytes())
            inputs['workers'] = [w for w in inputs['workers'] if w['worker_id'] in ('design-codex-default', 'implementation-worker', 'review-claude')]
            Path(self.places['install_inputs']).write_text(json.dumps(inputs))
            self.transition_selection = self.transition_args()
            self.transition_receipt = pool_policy.transition(self.transition_selection)
            self.created_configuration = json.loads(Path(self.places['deployment']).read_bytes())
            self.reconnected(held)
        self.drive(held.job, held.composed, 'review', 'waiting')
        review = self.only_attempt(held.composed, 'review')
        self.assertEqual(self.job_execution_for('review', review)['execution_limits']['boundaries']['provider_turn']['seconds'], 3600)
        accepted = {'review-report.json': json.dumps(dict(schema='baton.review-report/1', verdict='accepted', findings='Independent old Job review.'))}
        self.assertEqual(self.turn(held.control, 'review', review, self.mounted(held.composed, 'review', review), edits=accepted), 0)
        self.drive(held.job, held.composed, 'review', 'completed')
        self.old_id = self.job_id
        self.old_execution = self.job_execution_for('implementation', held.attempt_id)
        self.assertEqual(self.old_execution['execution_limits']['boundaries']['provider_turn']['seconds'], 3600)
        held.composed.close()
        return held

    def test_nine_worker_transition_creation_dispatch_replay_and_history(self):
        from baton_v12.contracts import digest
        from baton_v12.job_manager import creation, scheduler
        from tools import pool_policy
        held = self.old_job(transition_before_review=True)
        old_job = submission.job_of(held.job, self.old_id)
        old_stages = submission.stages_of(held.job, self.old_id)
        old_allocations = scheduler.allocation_rows(held.job)
        old_creation = creation.created_job_of(held.job, self.old_id)
        from baton_v12.worker_manager import attempts
        old_attempts = {a['assignment_id']: attempts._attempt_row(held.control, a['assignment_id']) for a in old_allocations}
        self.assertTrue(all(a['policy_digest'] == old_job['policy_digest'] for a in old_attempts.values()))
        args, receipt = self.transition_selection, self.transition_receipt
        self.assertEqual(pool_policy.transition(args), receipt)
        self.replay_creation(self.old_create_args)
        configured = json.loads(Path(self.places['deployment']).read_bytes())
        self.assertEqual(len(configured['workers']), 9)
        self.assertEqual(len(json.loads(Path(self.places['install_inputs']).read_bytes())['workers']), 9)
        self.assertEqual(len({w['deployment']['principal'] for w in configured['workers']}), 9)
        self.assertEqual(len({w['worker_id'] for w in configured['workers']}), 9)
        for before, after in zip(self.mixed_workers, configured['workers'], strict=True):
            self.assertEqual(before['worker_id'], after['worker_id'])
            self.assertEqual(before['deployment']['input_manifest'], after['deployment']['input_manifest'])
            self.assertEqual(before['deployment']['principal'], after['deployment']['principal'])
        self.design_role = 'design'
        from tools import job_manager
        with mock.patch.object(job_manager, 'main', wraps=job_manager.main) as called:
            self.create_second(held, template=design_fixture.role_contract.DESIGN_TEMPLATE_2,
                selection_args=['--design-profile', 'producer-codex-pushcoin', '--implementation-profile', 'producer-codex-pushcoin', '--review-profile', 'review-claude', '--provider-diversity', 'required'])
            new_create_args = copy.deepcopy(called.call_args.args[0])
        self.replay_creation(new_create_args)
        self.drive(held.job, held.composed, 'design', 'waiting')
        held.attempt_id = self.only_attempt(held.composed, 'design')
        held.roots = self.mounted(held.composed, 'design', held.attempt_id)
        new_job = submission.job_of(held.job, self.job_id)
        self.assertEqual(new_job['policy_digest'], digest(pool_policy.policy(7200)))
        self.assertNotEqual(creation.job_work_of(held.job, self.job_id), old_creation['work_id'])
        with mock.patch.object(self, 'started_design', return_value=held):
            self.exercise_workflow()
        self.assertEqual(submission.job_of(held.job, self.old_id), old_job)
        self.assertEqual(submission.stages_of(held.job, self.old_id), old_stages)
        self.assertEqual(creation.created_job_of(held.job, self.old_id), old_creation)
        self.assertEqual({key: attempts._attempt_row(held.control, key) for key in old_attempts}, old_attempts)
        self.assertEqual([a for a in scheduler.allocation_rows(held.job) if a['stage_id'].startswith(self.old_id + '/')], old_allocations)
        for kind in ('design', 'implementation', 'review'):
            assigned = scheduler.role_assignment(held.job, self.job_id, kind)
            worker = next(w for w in configured['workers'] if w['worker_id'] == assigned['worker_id'])
            self.assertEqual(worker['deployment']['provider_contract']['selection']['provider'], 'claude' if kind == 'review' else 'codex')
        execution = self.job_execution_for('implementation', self.only_attempt(held.composed, 'implementation'))
        self.assertEqual(execution['execution_limits']['boundaries']['provider_turn']['seconds'], 7200)

    def test_interrupted_transition_retries_exactly_and_refuses_drift_or_unauthorized_policy(self):
        from tools import instance, pool_policy
        from tools.fresh_attempt_ports import BindingRefusal, DeploymentBinding
        held = self.old_job()
        from baton_v12.contracts import digest
        from baton_v12.job_manager import creation
        from tools import stage_execution
        configured = stage_execution.held_configuration(json.loads(Path(self.places['deployment']).read_bytes()))
        binding = next(b for b in configured['job_bindings'] if b['job_id'] == self.job_id)
        stage = next(s for s in submission.stages_of(held.job, self.job_id) if s['kind'] == 'implementation')
        bad_job = dict(submission.job_of(held.job, self.job_id), policy_digest=digest(pool_policy.policy(7200)))
        with self.assertRaises(ContractRefusal):
            stage_execution.servable_workers(configured, binding, stage, bad_job, creation.job_task_of(held.job, self.job_id))
        args = self.transition_args()
        original = instance.publish
        def interrupted(path, value):
            if str(path) == self.places['deployment']:
                raise OSError('simulated power loss before second publication')
            return original(path, value)
        with mock.patch.object(instance, 'publish', side_effect=interrupted):
            with self.assertRaisesRegex(OSError, 'power loss'):
                pool_policy.transition(args)
        with self.assertRaises(BindingRefusal):
            with DeploymentBinding(Path(self.places['destination']))._publishing():
                pass
        other = copy.copy(args)
        other.operation = 'different'
        with self.assertRaises(pool.PoolRefusal):
            pool_policy.transition(other)
        place = Path(self.places['deployment'])
        unchanged = place.read_bytes()
        drifted = json.loads(unchanged)
        drifted['policy_generation'] += 1
        place.write_text(json.dumps(drifted))
        with self.assertRaisesRegex(pool.PoolRefusal, 'drift'):
            pool_policy.transition(args)
        place.write_bytes(unchanged)
        with self.assertRaisesRegex(ContractRefusal, 'pending'):
            stage_execution.operations_from(json.loads(unchanged), held.job, held.control, checkout=self.checkout)
        receipt = pool_policy.transition(args)
        self.assertEqual(pool_policy.transition(args), receipt)
        import io
        output = io.StringIO()
        self.assertEqual(pool.main(['transition-policy', '--instance', args.instance, '--request-id', args.operation,
            '--expected-configuration', args.expected_configuration], stream=output), 0)
        self.assertEqual(json.loads(output.getvalue()), receipt)
        self.assertFalse(Path(self.places['destination'], pool_policy.INTENT).exists())
        given = json.loads(Path(self.places['deployment']).read_bytes())['workers'][0]['deployment']
        with self.assertRaisesRegex(ContractRefusal, 'not authorized'):
            pool_policy.for_policy(given, 'sha256:' + 'f' * 64)
        given[pool_policy.MEMBER]['supported'].append('sha256:' + 'f' * 64)
        with self.assertRaisesRegex(ContractRefusal, 'unsupported'):
            pool_policy.selection(given)
        # Receipt publication can succeed before pending-journal removal.
        later = self.transition_args('lost-reply')
        unlink = Path.unlink
        def lost_reply(path, *args, **kwargs):
            if path.name == pool_policy.INTENT:
                raise OSError('simulated lost reply after receipt')
            return unlink(path, *args, **kwargs)
        with mock.patch.object(Path, 'unlink', lost_reply):
            with self.assertRaisesRegex(OSError, 'lost reply'):
                pool_policy.transition(later)
        self.assertEqual(pool_policy.transition(later), pool_policy.transition(later))
        self.assertFalse(Path(self.places['destination'], pool_policy.INTENT).exists())
        with mock.patch('tools.manual_job._owner_actor', side_effect=ContractRefusal('policy', 'denied', 'not authenticated')):
            with self.assertRaisesRegex(ContractRefusal, 'authenticated'):
                pool_policy.transition(args)
