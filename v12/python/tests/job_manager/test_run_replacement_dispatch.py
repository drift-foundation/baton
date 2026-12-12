"""S3 transactional finality checks using real Authority and Run owners.

The installed fixture simulates deployment/provider boundaries. No provider or
engine is invoked. Interpositions order real owner commits, not forged receipts.
"""
from unittest import TestCase, mock
from uuid import uuid4

from baton_v12.contracts import ContractRefusal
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
        with self.assertRaisesRegex(ContractRefusal, 'final owner disposition'):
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
            with self.assertRaisesRegex(ContractRefusal, 'final owner disposition'):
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
