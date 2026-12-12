"""S3 transactional finality checks using real Authority and Run owners.

The installed fixture simulates deployment/provider boundaries. No provider or
engine is invoked. Interpositions order real owner commits, not forged receipts.
"""
from unittest import TestCase, mock
from uuid import uuid4

from baton_v12.contracts import ContractRefusal
from baton_v12.authority import Refusal
from baton_v12.job_manager import admission_drain, episodes, run_replacement, submission, successful_done
from baton_v12.worker_manager import ControlStore
from tests.job_manager import test_run_replacement


class Finality(TestCase):
    def setUp(self):
        self.case = test_run_replacement.Replacement('runTest')
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.store = self.case.store
        self.control = ControlStore.open_readonly(self.case.fixture.owned['control_store'], incarnation='s3-finality', clock=lambda: '2026-09-02T00:00:00.000Z')
        self.addCleanup(self.control.close)
        self.done_args = dict(operation_id=str(uuid4()), reason='Owner confirms success', actor={key: getattr(self.case.owner, key) for key in ('authority_uuid', 'participant', 'principal', 'uid')})

    def done(self):
        return successful_done.mark(self.store, self.case.authority, self.control, self.case.prior, **self.done_args)

    def test_done_first_refuses_replacement_without_reservation(self):
        done = self.done()
        with self.assertRaisesRegex((ContractRefusal, Refusal), 'final owner disposition|completed Job'):
            self.case.accept(self.case.operands())
        self.assertEqual(run_replacement.reservations(self.store._connection), [])
        self.assertEqual(self.done(), done)
        self.assertEqual(self.case.authority.job_runs(self.case.work)['selected_job_id'], self.case.prior)

    def test_replacement_first_refuses_late_done_and_retains_binding(self):
        operands = self.case.operands()
        binding = self.case.accept(operands)
        with self.assertRaisesRegex(ContractRefusal, 'fenced by replacement'):
            self.done()
        self.assertIsNone(successful_done.receipt_of(self.store, self.case.prior))
        self.assertEqual(self.case.accept(operands), binding)
        self.assertEqual(self.case.authority.job_runs(self.case.work)['acting_job_id'], self.case.prior)

    def test_replacement_wins_between_completion_observation_and_commit(self):
        transact = self.store.transact
        operands = self.case.operands()
        def interpose(operation, kind, signature, action):
            if kind == successful_done.KIND:
                self.case.accept(operands)
            return transact(operation, kind, signature, action)
        with mock.patch.object(self.store, 'transact', interpose):
            with self.assertRaisesRegex(ContractRefusal, 'fenced by replacement'):
                self.done()
        self.assertIsNone(successful_done.receipt_of(self.store, self.case.prior))
        self.assertIsNotNone(run_replacement.receipt(self.store, operands['operation_id'], run_replacement.BIND))

    def test_completion_wins_between_replacement_validation_and_reservation(self):
        transact = self.store.transact
        def interpose(operation, kind, signature, action):
            if kind == run_replacement.RESERVE:
                self.done()
            return transact(operation, kind, signature, action)
        with mock.patch.object(self.store, 'transact', interpose):
            with self.assertRaisesRegex((ContractRefusal, Refusal), 'final owner disposition|completed Job'):
                self.case.accept(self.case.operands())
        self.assertEqual(run_replacement.reservations(self.store._connection), [])
        self.assertIsNotNone(successful_done.receipt_of(self.store, self.case.prior))


class DispatchIntents(TestCase):
    def setUp(self):
        self.case = test_run_replacement.Replacement('runTest')
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.store = self.case.store
        stage = submission.stages_of(self.store, self.case.prior)[0]
        self.stage = episodes.attempting(stage, episodes.live_of(self.store, stage['stage_id']))

    def test_replacement_refuses_new_intent_without_journalling_refusal(self):
        self.case.accept(self.case.operands())
        before = self.store._connection.execute('SELECT COUNT(*) FROM operations').fetchone()[0]
        with self.assertRaisesRegex(ContractRefusal, 'fenced by replacement') as raised:
            admission_drain.begin_effect(self.store, self.stage, 'launch')
        self.assertFalse(raised.exception.durable)
        self.assertEqual(self.store._connection.execute('SELECT COUNT(*) FROM operations').fetchone()[0], before)
        self.assertEqual(admission_drain.pending_effects(self.store), [])

    def test_replacement_wins_immediately_before_intent_commit(self):
        transact = self.store.transact
        def interpose(operation, kind, signature, action):
            if kind == admission_drain.EFFECT_KIND:
                self.case.accept(self.case.operands())
            return transact(operation, kind, signature, action)
        with mock.patch.object(self.store, 'transact', interpose):
            with self.assertRaisesRegex(ContractRefusal, 'fenced by replacement'):
                admission_drain.begin_effect(self.store, self.stage, 'dispatch')
        self.assertEqual(admission_drain.pending_effects(self.store), [])

    def test_unresolved_intent_is_retained_but_replay_cannot_call_again(self):
        intent = admission_drain.begin_effect(self.store, self.stage, 'launch')
        before = dict(self.store.operation_record(intent['operation_id']))
        self.case.accept(self.case.operands())
        with self.assertRaisesRegex(ContractRefusal, 'fenced by replacement'):
            admission_drain.begin_effect(self.store, self.stage, 'launch')
        self.assertEqual(dict(self.store.operation_record(intent['operation_id'])), before)
        self.assertEqual(admission_drain.pending_effects(self.store), [intent])
        self.assertEqual(admission_drain.end_effect(self.store, intent), intent)
        self.assertEqual(admission_drain.end_effect(self.store, intent), intent)
        self.assertEqual(admission_drain.pending_effects(self.store), [])

    def test_nested_admitted_call_and_settlement_survive_racing_replacement(self):
        with admission_drain.effect(self.store, self.stage, 'launch'):
            self.case.accept(self.case.operands())
            with admission_drain.effect(self.store, self.stage, 'launch'):
                self.assertEqual(len(admission_drain.pending_effects(self.store)), 1)
        self.assertEqual(admission_drain.pending_effects(self.store), [])
        with self.assertRaisesRegex(ContractRefusal, 'fenced by replacement'):
            admission_drain.begin_effect(self.store, self.stage, 'launch')

    def test_failed_admitted_call_stays_pending_and_other_run_progresses(self):
        with self.assertRaisesRegex(RuntimeError, 'uncertain'):
            with admission_drain.effect(self.store, self.stage, 'launch'):
                self.case.accept(self.case.operands())
                raise RuntimeError('uncertain external call')
        pending = admission_drain.pending_effects(self.store)
        self.assertEqual(len(pending), 1)
        # This owner takes a stage identity, not a runtime fixture. A separate
        # Run's journal remains available; no instance-wide stop is synthesized.
        other = dict(self.stage, job_id=str(uuid4()), attempt_id='other-attempt')
        with admission_drain.effect(self.store, other, 'launch'):
            self.assertEqual(len(admission_drain.pending_effects(self.store)), 2)
        self.assertEqual(admission_drain.pending_effects(self.store), pending)


class Successor(TestCase):
    def setUp(self):
        self.case = test_run_replacement.Replacement('runTest')
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.store = self.case.store
        self.control = ControlStore.open_readonly(self.case.fixture.owned['control_store'], incarnation='s3-successor', clock=lambda: '2026-09-02T00:00:00.000Z')
        self.addCleanup(self.control.close)

    def test_admission_transfer_and_restart_keep_exact_frozen_inputs(self):
        from baton_v12.job_manager import creation, scheduler, work_dependencies
        binding = self.case.accept(self.case.operands(retained=None))
        with self.assertRaisesRegex(ContractRefusal, 'acting-Run'):
            scheduler.require_run_dispatch(self.store, binding['job_id'])
        before = creation.job_task_of(self.store, self.case.prior)
        results = scheduler.resume_replacements(self.store, self.case.authority, self.control)
        self.assertEqual(results[0]['holds'], [])
        runs = self.case.authority.job_runs(self.case.work)
        self.assertEqual(runs['acting_job_id'], binding['job_id'])
        self.assertEqual(creation.job_task_of(self.store, binding['job_id']), before)
        self.assertEqual(creation.resolution_of(self.store, binding['job_id']), run_replacement.receipt(self.store, binding['operation_id'], run_replacement.RESERVE)['resolution'])
        scheduler.require_run_dispatch(self.store, binding['job_id'])
        work_dependencies.refresh(self.store, self.case.authority)
        work_dependencies.require_ready(self.store, binding['job_id'])
        self.assertEqual(scheduler.resume_replacements(self.store, self.case.authority, self.control), [])
        self.assertEqual(self.case.fixture.start(), self.case.first)

    def test_uncertain_old_dispatch_holds_then_exact_end_allows_transfer(self):
        from baton_v12.job_manager import scheduler
        stage = submission.stages_of(self.store, self.case.prior)[0]
        stage = episodes.attempting(stage, episodes.live_of(self.store, stage['stage_id']))
        intent = admission_drain.begin_effect(self.store, stage, 'launch')
        binding = self.case.accept(self.case.operands(retained=None))
        result = scheduler.resume_replacements(self.store, self.case.authority, self.control)
        self.assertEqual(result[0]['holds'][0]['identity'], intent['operation_id'])
        self.assertEqual(self.case.authority.job_runs(self.case.work)['acting_job_id'], self.case.prior)
        self.assertEqual(submission.stages_of(self.store, binding['job_id']), [])
        admission_drain.end_effect(self.store, intent)
        scheduler.resume_replacements(self.store, self.case.authority, self.control)
        self.assertEqual(self.case.authority.job_runs(self.case.work)['acting_job_id'], binding['job_id'])


class RunLines(TestCase):
    def test_successors_have_distinct_lines_and_original_replay_is_unchanged(self):
        from tests.manager import test_review_cycles as fixture
        from baton_v12.worker_manager import review_cycles, source_boundary, owner_phase_start
        case = fixture.ReviewCycles('runTest')
        case.setUp()
        self.addCleanup(case.tearDown)
        first = case.line()
        second = review_cycles.create_line(case.store, source=source_boundary.nominate_source(case.source), declared_base=fixture.BASE,
            profile=case.profile, authority_uuid=fixture.AUTHORITY, work_id=fixture.WORK, run_id=str(uuid4()))
        self.assertNotEqual(first['line_id'], second['line_id'])
        self.assertNotEqual(review_cycles.line_of(case.store, first['line_id'])['line_path'], review_cycles.line_of(case.store, second['line_id'])['line_path'])
        self.assertEqual(case.line(), first)
        self.assertIsNone(owner_phase_start.inspect(case.store, authority_uuid=fixture.AUTHORITY, work_id=fixture.WORK,
            attempt_ids=[], line_id=review_cycles.line_identity(fixture.AUTHORITY, fixture.WORK, run_id=str(uuid4()))))
        self.assertEqual(owner_phase_start.inspect(case.store, authority_uuid=fixture.AUTHORITY, work_id=fixture.WORK,
            attempt_ids=[], line_id=first['line_id'])['line_id'], first['line_id'])


class JoinedDispatch(TestCase):
    def test_live_predecessor_settles_before_one_successor_and_fresh_review(self):
        from tests.tools.test_parked_work_nomination import JoinedNomination
        from baton_v12.job_manager import creation, templates, scheduler
        from baton_v12.worker_manager import review_cycles
        case = JoinedNomination('runTest')
        self.addCleanup(case.doCleanups)
        case.setUp()
        held = case.deployment()
        case.capture_pair()
        first = case.start()
        case.adopted(held)
        old = case.driven(held, case.job)
        original = creation.resolution_of(held['jobs'], case.job)
        request = templates._request_of(original)
        successor = str(uuid4())
        request['task'] = dict(request['task'], job_id=successor, submission_id='replacement-' + successor)
        resolved = templates.resolve(request, configuration=templates._configuration_of(original))
        binding = run_replacement.replace_run(held['jobs'], held['composed'].authority, case.owner,
            operation_id=str(uuid4()), instance_id=case.owned['root'], work_id=first['work_id'], expect_run=case.job,
            expect_revision=1, reason='Fresh execution of unchanged objective', resolution=resolved,
            source=creation.project_source_of(held['jobs'], case.job))
        case.ticked(held, rounds=2)
        self.assertEqual(len(case.engine.starts), 1)
        self.assertEqual(held['composed'].authority.job_runs(first['work_id'])['acting_job_id'], case.job)
        self.assertEqual(case.turn(held, 'implementation', old['attempt_id'], case.job), 0)
        new = case.driven(held, successor)
        self.assertEqual(len(case.engine.starts), 2)
        self.assertEqual(held['composed'].authority.job_runs(first['work_id'])['acting_job_id'], successor)
        old_line = held['composed'].deployment.line_for(case.job)
        new_line = held['composed'].deployment.line_for(successor)
        self.assertNotEqual(old_line['line_id'], new_line['line_id'])
        self.assertNotEqual(old_line['line_path'], new_line['line_path'])
        self.assertEqual(case.turn(held, 'implementation', new['attempt_id'], successor), 0)
        review = case.driven(held, successor, kind='review')
        reviewer = case.worker_of(held['composed'], 'review')
        attachment = review_cycles.review_for_attempt(held['control'], attempt_id=review['attempt_id'],
            generation=reviewer.stage.deployment.generation_of(review['attempt_id']))
        checkpoint = review_cycles.checkpoint_of(held['control'], attachment['checkpoint_id'])
        case._judging = case.reviewing_agent(checkpoint['evidence'], verdict='accepted')
        self.assertEqual(case.turn(held, 'review', review['attempt_id'], successor), 0)
        case.driven(held, successor, kind='review', want='completed')
        self.assertEqual(len(case.engine.starts), 3)
        allocations = scheduler.allocation_rows(held['jobs'])
        self.assertEqual(len([one for one in allocations if one['stage_id'].startswith(successor)]), 2)
        self.assertEqual(len({one['canonical_principal'] for one in allocations if one['stage_id'].startswith(successor)}), 2)
        self.assertIsNone(successful_done.receipt_of(held['jobs'], case.job))
        self.assertEqual(binding['predecessor'], case.job)


class SnapshotBoundary(TestCase):
    setUp = Successor.setUp

    # This is a focused boundary reproduction. The assertion is the required
    # inherited independence contract, not permission to change snapshot scope.
    def test_scoped_snapshot_preserves_predecessor_producer_exclusions(self):
        from baton_v12.job_manager import scheduler, work_dependencies, read_snapshot
        rows = submission.stages_of(self.store, self.case.prior)
        producer = next(row for row in rows if row['kind'] == 'implementation')
        reviewer = next(row for row in rows if row['kind'] == 'review')
        workers = [dict(worker_id=name, lane=lane, participant='baton.' + name,
                        profile_name=stage['profile_name'], profile_digest=stage['profile_digest'], eligible_kinds=[stage['kind']])
                   for name, lane, stage in [('impl-a', 'implementation', producer), ('impl-b', 'implementation', producer), ('review-a', 'review', reviewer)]]
        pool = dict(schema=scheduler.ORDINARY_POOL_SCHEMA, variant='s3-snapshot', separation_class='provider-diverse', workers=workers)
        scheduler.activate_pool(self.store, pool, {one['participant']: 'principal:' + one['worker_id'] for one in workers})
        work_dependencies.refresh(self.store, self.case.authority)
        old = episodes.attempting(producer, episodes.live_of(self.store, producer['stage_id']))
        allocation = scheduler.reserve(self.store, old)
        self.assertEqual(allocation['worker_id'], 'impl-a')
        scheduler.release(self.store, old['attempt_id'], 'declined')
        binding = self.case.accept(self.case.operands(retained=None))
        scheduler.resume_replacements(self.store, self.case.authority, self.control)
        work_dependencies.refresh(self.store, self.case.authority)
        successor_rows = submission.stages_of(self.store, binding['job_id'])
        successor_producer = next(row for row in successor_rows if row['kind'] == 'implementation')
        successor_producer = episodes.attempting(successor_producer, episodes.live_of(self.store, successor_producer['stage_id']))
        scheduler.reserve(self.store, successor_producer, excluded={'worker_ids': ['impl-a']})
        successor_review = next(row for row in successor_rows if row['kind'] == 'review')
        live = scheduler._exclusions(self.store._connection, successor_review, None)
        scoped = read_snapshot.load(self.store, job_ids=[binding['job_id']])
        detached = scheduler._exclusions(scoped._connection, successor_review, None)
        self.assertIn('impl-a', live[0])
        self.assertIn('impl-b', live[0])
        self.assertEqual(detached, live, 'a scoped successor read must retain all carried-producer independence facts')
