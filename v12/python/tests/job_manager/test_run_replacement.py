"""S2 real-store acceptance with installed deterministic source/runtime fixtures.

No Scheduler, provider or engine runs. Faults interrupt the three real commits;
concurrent callers open independent connections and meet before election.
"""
import copy
import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock
from uuid import uuid4

from baton_v12.authority import Authority, Refusal
from baton_v12.authority import run_selection
from baton_v12.authority.identity import V12
from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import JobStore, creation, manual, submission, templates
from baton_v12.job_manager import admission_drain, run_replacement
from tests.tools import test_parked_work_nomination


class Replacement(unittest.TestCase):
    def setUp(self):
        self.fixture = test_parked_work_nomination.NominationCase('runTest')
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.first = self.fixture.start()
        self.store, _ = self.fixture.rows()
        self.authority = Authority.open(self.fixture.owned['authority_store'])
        self.addCleanup(self.authority.dispose)
        self.owner = self.fixture.owner
        self.work = self.first['work_id']
        self.prior = self.first['job_id']

    def operands(self, **changes):
        original = creation.resolution_of(self.store, self.prior)
        request = templates._request_of(original)
        request['task'] = dict(request['task'], job_id=str(uuid4()), submission_id='replacement-' + str(uuid4()))
        resolution = templates.resolve(request, configuration=templates._configuration_of(original))
        result = dict(operation_id=str(uuid4()), instance_id=self.fixture.owned['root'], work_id=self.work, expect_run=self.prior,
                      expect_revision=1, reason='Retry unchanged acceptance', resolution=resolution,
                      source=creation.project_source_of(self.store, self.prior),
                      retained=dict(head='b' * 40, tree='c' * 40, producing_attempt='retained-attempt'))
        result.update(changes)
        return result

    def accept(self, operands):
        return run_replacement.replace_run(self.store, self.authority, self.owner, **operands)

    def assert_inert(self, operands):
        job = operands['resolution']['task']['job_id']
        self.assertEqual(submission.stages_of(self.store, job), [])
        self.assertIsNone(creation.created_job_of(self.store, job))
        with self.assertRaisesRegex(ContractRefusal, 'replacement'):
            submission.submit(self.store, operands['resolution']['submission'])
        with self.assertRaisesRegex(ContractRefusal, 'replacement'):
            manual._require_available(self.store._connection, job)
        with self.assertRaisesRegex(ContractRefusal, 'replacement'):
            manual.refuse_reserved(self.store._connection, str(uuid4()), operands['resolution']['submission']['submission_id'])

    def test_accept_stopped_and_draining_keeps_original_schedule_and_lineage(self):
        admission_drain.drain_admissions(self.store, self.owner, operation_id='drain', instance_id=self.fixture.owned['root'], reason='hold dispatch')
        operands = self.operands()
        receipt = self.accept(operands)
        self.assertEqual(self.accept(operands), receipt)
        self.assertEqual(self.fixture.start(), self.first)
        history = self.authority.job_runs(self.work)
        self.assertEqual(history['selected_job_id'], receipt['job_id'])
        self.assertEqual(history['acting_job_id'], self.prior)
        self.assertEqual(history['revision'], 2)
        lineage = {row['job_id']: row for row in self.store.run_lineage()}
        self.assertEqual(lineage[receipt['job_id']]['predecessor'], self.prior)
        bound = json.loads(lineage[receipt['job_id']]['receipt'])
        self.assertEqual(bound['original_review_base'], self.fixture.nomination_commit)
        self.assertEqual(bound['retained'], operands['retained'])
        self.assert_inert(operands)
        next_request = self.operands(expect_run=receipt['job_id'], expect_revision=2)
        with self.assertRaisesRegex(Refusal, 'pending'):
            self.accept(next_request)

    def test_changed_replay_and_changed_acceptance_refuse_without_new_effects(self):
        operands = self.operands()
        changed = copy.deepcopy(operands)
        changed['resolution']['acceptance'] = ['Different success criteria']
        with self.assertRaisesRegex(ContractRefusal, 'acceptance') as caught:
            self.accept(changed)
        # 085 (D46): the refusal names the supported path, a new Job that supersedes this one.
        said = str(caught.exception)
        from baton_v12.job_manager import job_words
        self.assertIn(job_words.SUCCESSOR, said)
        self.assertEqual(run_replacement.reservations(self.store._connection), [])
        receipt = self.accept(operands)
        for key, value in [('reason', 'Changed'), ('expect_revision', 2), ('retained', None)]:
            with self.subTest(key=key), self.assertRaises(ContractRefusal):
                self.accept(dict(operands, **{key: value}))
        self.assertEqual(self.accept(operands), receipt)

    def test_closed_foreign_and_unauthorized_refuse_before_reservation(self):
        operands = self.operands()
        with self.assertRaises(Refusal):
            run_replacement.replace_run(self.store, self.authority, 'baton.slaw', **operands)
        with self.assertRaisesRegex(Refusal, 'stale or foreign'):
            self.accept(dict(operands, expect_run=str(uuid4())))
        self.authority.session('baton.slaw').close(dict(work_id=self.work, operation_id='close', outcome='non-satisfying', rationale='ended'))
        with self.assertRaisesRegex(Refusal, 'open Job'):
            self.accept(operands)
        self.assertEqual(run_replacement.reservations(self.store._connection), [])

    def test_restart_at_reservation_election_binding_and_lost_reply(self):
        operands = self.operands()
        with mock.patch.object(run_selection, 'replace', side_effect=RuntimeError('cut reservation')):
            with self.assertRaisesRegex(RuntimeError, 'cut reservation'):
                self.accept(operands)
        self.assert_inert(operands)
        self.assertEqual(self.authority.job_runs(self.work)['revision'], 1)
        original = run_selection.replace
        def cut(*args):
            original(*args)
            raise RuntimeError('cut election')
        self.reopen()
        with mock.patch.object(run_selection, 'replace', cut), self.assertRaisesRegex(RuntimeError, 'cut election'):
            self.accept(operands)
        self.assertEqual(self.authority.job_runs(self.work)['revision'], 2)
        self.assert_inert(operands)
        self.reopen()
        transact = self.store.transact
        def lost(operation, kind, signature, action):
            result = transact(operation, kind, signature, action)
            if kind == run_replacement.BIND:
                raise RuntimeError('lost binding reply')
            return result
        with mock.patch.object(self.store, 'transact', lost), self.assertRaisesRegex(RuntimeError, 'lost binding reply'):
            self.accept(operands)
        receipt = run_replacement.receipt(self.store, operands['operation_id'], run_replacement.BIND)
        self.reopen()
        self.assertEqual(self.accept(operands), receipt)
        self.assertEqual(len(self.authority.job_runs(self.work)['history']), 2)
        self.assertEqual(len(self.store.run_lineage()), 2)

    def reopen(self):
        self.authority.dispose()
        self.authority = Authority.open(self.fixture.owned['authority_store'])
        self.addCleanup(self.authority.dispose)
        self.store.close()
        self.store, _ = self.fixture.rows()

    def test_two_real_callers_elect_one_successor_and_loser_stays_inert(self):
        operands = [self.operands(), self.operands()]
        barrier = threading.Barrier(2)
        original = run_selection.replace
        def elect(*args):
            barrier.wait(timeout=30)
            return original(*args)
        def call(operand):
            with Authority.open(self.fixture.owned['authority_store']) as authority:
                with JobStore.open(self.fixture.owned['job_store'], authority_uuid=self.store.authority_uuid,
                                   incarnation='caller', clock=lambda: '2026-09-02T00:00:00.000Z') as store:
                    try:
                        return run_replacement.replace_run(store, authority, self.owner, **operand)
                    except Refusal as exc:
                        return exc
        with mock.patch.object(run_selection, 'replace', elect), ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(call, operands))
        self.assertEqual(sum(isinstance(result, dict) for result in results), 1)
        self.assertEqual(len(run_replacement.reservations(self.store._connection)), 2)
        self.assertEqual(len(self.authority.job_runs(self.work)['history']), 2)
        for operand, result in zip(operands, results):
            self.assert_inert(operand)
            if isinstance(result, Refusal):
                with self.assertRaises(Refusal):
                    self.accept(operand)
            else:
                self.assertEqual(self.accept(operand), result)

    def test_identity_collision_cannot_elect_and_original_receipts_stay_exact(self):
        operands = self.operands()
        original = self.authority.job_runs(self.work)
        operands['resolution'] = creation.resolution_of(self.store, self.prior)
        with self.assertRaises(ContractRefusal):
            self.accept(operands)
        self.assertEqual(self.authority.job_runs(self.work), original)
        self.assertEqual(run_replacement.reservations(self.store._connection), [])

    def test_binding_tamper_refuses_lineage_but_legacy_rows_are_unchanged(self):
        old = self.store.run_lineage()
        operands = self.operands()
        receipt = self.accept(operands)
        self.assertEqual(self.store.run_lineage()[0], old[0])
        forged = dict(receipt, original_review_base='d' * 40)
        self.store._connection.execute('UPDATE operations SET result=? WHERE operation_id=?',
            (json.dumps(forged), run_replacement.BIND + ':' + operands['operation_id']))
        with self.assertRaisesRegex(ContractRefusal, 'reserved contract'):
            self.store.run_lineage()

    def test_exact_replay_after_close_and_source_loss_uses_original_receipt(self):
        operands = self.operands()
        receipt = self.accept(operands)
        self.authority.session('baton.slaw').close(dict(work_id=self.work, operation_id='closed-after', outcome='non-satisfying', rationale='ended'))
        self.reopen()
        with mock.patch.object(run_replacement, '_verify_source', side_effect=AssertionError('replay must not resolve source again')):
            self.assertEqual(self.accept(operands), receipt)
        with self.assertRaises(Refusal):
            self.accept(self.operands())

    def test_invalid_source_and_changed_scope_leave_no_reservation(self):
        operands = self.operands()
        with self.assertRaisesRegex(ContractRefusal, 'unavailable'):
            self.accept(dict(operands, source=dict(operands['source'], revision='0' * 40)))
        changed = copy.deepcopy(operands)
        changed['resolution']['scope']['work'] = ['different']
        with self.assertRaisesRegex(ContractRefusal, 'scope'):
            self.accept(changed)
        self.assertEqual(run_replacement.reservations(self.store._connection), [])

    def test_reservation_refusal_rolls_back_and_never_elects(self):
        operands = self.operands()
        original = self.authority.job_runs(self.work)
        # Fail at the real reservation guard, within the Run store transaction.
        with mock.patch.object(manual, '_require_available', side_effect=ContractRefusal('refused', 'precondition', 'occupied identity')):
            with self.assertRaisesRegex(ContractRefusal, 'occupied identity'):
                self.accept(operands)
        self.assertEqual(run_replacement.reservations(self.store._connection), [])
        self.assertEqual(self.authority.job_runs(self.work), original)
        self.assertEqual(submission.stages_of(self.store, operands['resolution']['task']['job_id']), [])

    def test_same_operation_concurrent_callers_replay_one_complete_receipt(self):
        operands = self.operands()
        barrier = threading.Barrier(2)
        original = run_selection.replace
        def elect(*args):
            barrier.wait(timeout=30)
            return original(*args)
        def call(_):
            with Authority.open(self.fixture.owned['authority_store']) as authority:
                with JobStore.open(self.fixture.owned['job_store'], authority_uuid=self.store.authority_uuid,
                                   incarnation='same-caller', clock=lambda: '2026-09-02T00:00:00.000Z') as store:
                    return run_replacement.replace_run(store, authority, self.owner, **operands)
        with mock.patch.object(run_selection, 'replace', elect), ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(call, range(2)))
        self.assertEqual(results[0], results[1])
        self.assertEqual(len(run_replacement.reservations(self.store._connection)), 1)
        self.assertEqual(len(self.authority.job_runs(self.work)['history']), 2)

    def test_proposed_run_bound_to_foreign_job_without_history_is_refused(self):
        operands = self.operands()
        job_id = operands['resolution']['task']['job_id']
        foreign = creation.generated_work_id(self.store.authority_uuid, job_id)
        self.authority.create_project_work(self.owner, project_uuid=self.fixture.creation_project,
            source=self.fixture.source, job_id=job_id, work_id=foreign,
            request_digest='sha256:' + 'f' * 64, route='impl', contract=V12, labels=[],
            operation_id='foreign-direct', instance_id=self.fixture.owned['root'])
        self.assertEqual(self.authority.job_runs(foreign)['selected_job_id'], job_id)
        with self.assertRaisesRegex(Refusal, 'already has a selection'):
            self.accept(operands)
        self.assertEqual(run_replacement.reservations(self.store._connection), [])
        self.assertEqual(self.authority.job_runs(self.work)['revision'], 1)

    def test_elected_replacement_identity_refuses_later_direct_creation(self):
        operands = self.operands()
        bound = self.accept(operands)
        job_id = bound['job_id']
        with self.assertRaisesRegex(Refusal, 'permit belongs to different operands'):
            self.authority.create_project_work(self.owner, project_uuid=self.fixture.creation_project,
                source=self.fixture.source, job_id=job_id,
                work_id=creation.generated_work_id(self.store.authority_uuid, job_id),
                request_digest='sha256:' + 'f' * 64, route='impl', contract=V12, labels=[],
                operation_id='later-direct', instance_id='/another-instance')
        self.assertEqual(self.accept(operands), bound)
        self.assert_inert(operands)

    def test_foreign_instance_refuses_before_reservation(self):
        with self.assertRaisesRegex(Refusal, 'another instance'):
            self.accept(self.operands(instance_id='/foreign-instance'))
        self.assertEqual(run_replacement.reservations(self.store._connection), [])
