"""S3 transactional finality checks using real Authority and Run owners.

The installed fixture simulates deployment/provider boundaries. No provider or
engine is invoked. Interpositions order real owner commits, not forged receipts.
"""
from unittest import TestCase, mock
from uuid import uuid4

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import run_replacement, successful_done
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
