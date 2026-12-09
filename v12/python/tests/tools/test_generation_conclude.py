"""D-o: real pool generations/stores; simulated provider and engine only."""
import copy
import unittest
from types import SimpleNamespace
from unittest import mock

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import episodes, scheduler
from tests.job_manager import test_scheduling as pools
from tests.tools import test_cancel_retained_proposal as retained
from tests.tools import test_owner_phase_start as starts
from tests.tools import test_provider_selection as providers
from tools import instance


def upgraded_document(case):
    """A new immutable pool generation with the same workers and profiles.

    Pinning explicit stage image eligibility changes the pool document, as
    runtime image upgrades do, without requiring an image build or live engine.
    """
    original = case.composed_document
    def document(**kwargs):
        result = original(**kwargs)
        worker = next(row for row in result['workers'] if row['role'] == 'implementation')
        result['pool_generation'] = 2
        result['stage_image_upgrades'] = {'job-a/implementation': {
            'kind': 'implementation', 'worker_id': worker['worker_id'],
            'original_name': worker['deployment']['profile_name'],
            'original_digest': worker['deployment']['profile_digest']}}
        return result
    case.enterContext(mock.patch.object(case, 'composed_document', side_effect=document))
    if hasattr(case, 'places'):
        instance.publish(case.places['deployment'], document(line_declared_base=case.base))


class GenerationRouting(unittest.TestCase):
    def prepare(self, *, released=True, removed=False, changed=False, admitted=True):
        case = pools.PoolCase()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.activate()
        stage = case.attempts([pools.job('one', stages=[pools.stage('implementation', 'work:one')])])[0]
        allocation = scheduler.reserve(case.jobs, stage)
        if released:
            scheduler.release(case.jobs, stage['attempt_id'], 'cleanup-retained')
        second = pools.pool('fallback')
        if removed:
            second['workers'] = [row for row in second['workers'] if row['worker_id'] != allocation['worker_id']]
        if changed:
            next(row for row in second['workers'] if row['worker_id'] == allocation['worker_id'])['participant'] = 'replacement-participant'
        if removed or changed:
            # Current pool admission already refuses stranding this history.
            # Reconstruct a pre-drain pool to exercise the conclusion guard.
            case.activate_legacy(second, pools.principals(second))
        else:
            case.activate(second)
        workers = {}
        for row in scheduler._required_workers(case.jobs):
            operation = mock.Mock(port=SimpleNamespace(participant=row['participant']))
            operation.canonical_operation.side_effect = lambda act, offer: act + ':' + offer
            operation.receipt_of.return_value = {'admitted': True} if admitted else None
            operation.conclude.return_value = {'concluded': stage['attempt_id']}
            workers[(row['generation'], row['worker_id'])] = operation
        pooled = scheduler.PooledManagerOperations(case.jobs, workers, resolved_principals=pools.principals(second))
        return case, stage, scheduler.allocation_of(case.jobs, stage['attempt_id']), pooled

    def test_released_admitted_attempt_concludes_on_same_identity_and_replays(self):
        case, stage, allocation, pooled = self.prepare()
        expected = {'concluded': stage['attempt_id']}
        self.assertEqual(pooled.conclude(stage, {}), expected)
        self.assertEqual(pooled.conclude(stage, {}), expected)
        worker = pooled.workers[(2, allocation['worker_id'])]
        self.assertEqual(worker.conclude.call_count, 2)
        for other in pooled.workers.values():
            if other is not worker:
                other.conclude.assert_not_called()
        self.assertEqual(scheduler.allocation_of(case.jobs, stage['attempt_id']), allocation)

    def test_live_prior_generation_uses_its_retained_attachment(self):
        case, stage, allocation, pooled = self.prepare(released=False)
        pooled.conclude(stage, {})
        pooled.workers[(1, allocation['worker_id'])].conclude.assert_called_once_with(stage, {})
        pooled.workers[(2, allocation['worker_id'])].conclude.assert_not_called()

    def test_missing_live_generation_never_falls_back(self):
        case, stage, allocation, pooled = self.prepare(released=False)
        del pooled.workers[(1, allocation['worker_id'])]  # simulate attachment drift
        for action in ('conclude', 'launch', 'dispatch', 'admit'):
            with self.subTest(action=action), self.assertRaisesRegex(ContractRefusal, 'which this attachment does not hold'):
                getattr(pooled, action)(stage, {})
        for operation in pooled.workers.values():
            for action in ('conclude', 'launch', 'dispatch', 'admit'):
                getattr(operation, action).assert_not_called()

    def test_stale_attachment_refuses_new_admission(self):
        case, stage, allocation, pooled = self.prepare()
        pools.submit(case.jobs, pools.submission(submission_id='fresh-submission', jobs=[
            pools.job('fresh', stages=[pools.stage('implementation', 'work:fresh')])]))
        fresh = case.attempting(case.jobs, 'fresh/implementation')
        # Reservation selects generation 2, but this stale attachment has none
        # of that generation. Admission must not route by worker id alone.
        pooled.workers = {(1, key[1]): value for key, value in pooled.workers.items()}
        with self.assertRaisesRegex(ContractRefusal, 'which this attachment does not hold'):
            pooled.admit(fresh, {})
        for operation in pooled.workers.values():
            operation.admit.assert_not_called()

    def test_released_history_cannot_launch_or_dispatch(self):
        case, stage, allocation, pooled = self.prepare()
        for action in ('launch', 'dispatch'):
            with self.subTest(action=action), self.assertRaises(ContractRefusal):
                getattr(pooled, action)(stage, {})
        for operation in pooled.workers.values():
            operation.launch.assert_not_called()
            operation.dispatch.assert_not_called()

    def test_removed_worker_refuses_by_identity(self):
        case, stage, allocation, pooled = self.prepare(removed=True)
        with self.assertRaisesRegex(ContractRefusal, 'recorded worker .* is absent from the current pool'):
            pooled.conclude(stage, {})
        for operation in pooled.workers.values():
            operation.conclude.assert_not_called()

    def test_changed_participant_refuses(self):
        case, stage, allocation, pooled = self.prepare(changed=True)
        with self.assertRaisesRegex(ContractRefusal, 'changed participant or canonical principal'):
            pooled.conclude(stage, {})
        for operation in pooled.workers.values():
            operation.conclude.assert_not_called()

    def test_never_admitted_released_reservation_cannot_use_successor(self):
        case, stage, allocation, pooled = self.prepare(admitted=False)
        with self.assertRaisesRegex(ContractRefusal, 'no admitted offer'):
            pooled.conclude(stage, {})


class GenerationEndings(unittest.TestCase):
    def test_cancel_held_unable_after_upgrade_preserves_retained_commits(self):
        case = providers.CodexToClaude()
        self.addCleanup(case.doCleanups)
        case.setUp()
        def upgrade(case, job, control, composed):
            self.assertEqual(scheduler.active_generation(job)['generation'], 1)
            upgraded_document(case)
        # Real held-attribution-invalid output, owner settlement, restart at
        # generation 2, cancel retirement interrupted after commit, exact
        # replay, shutdown complete, retained Git/artifact bytes unchanged.
        retained.scenario(case, owner_settled=True, after_settlement=upgrade)

    def test_settle_attempt_after_upgrade_then_same_job_review_retry(self):
        case = starts.OwnerPhaseStart('test_standalone_implementation_settlement')
        self.addCleanup(case.doCleanups)
        case.setUp()
        old = case.stopped_field()
        allocation = scheduler.allocation_of(case.job, old)
        self.assertEqual(allocation['generation'], 1)
        upgraded_document(case)
        receipt = case.settle_exact(old)
        self.assertEqual(receipt['allocation']['allocation_state'], 'released')
        self.assertEqual(scheduler.active_generation(case.job)['generation'], 2)
        self.assertEqual(case.settle_exact(old), receipt)
        history = copy.deepcopy(episodes.episodes_of(case.job, 'job-a/review'))
        fresh = case.select('review', 'retry-after-pool-upgrade')
        self.assertEqual(case.select('review', 'retry-after-pool-upgrade'), fresh)
        self.assertNotEqual(fresh['attempt_id'], old)
        case.reconnect()
        case.drive(case.job, case.ops, 'review', 'waiting')
        self.assertEqual(scheduler.allocation_of(case.job, fresh['attempt_id'])['generation'], 2)
        ended = episodes.episodes_of(case.job, 'job-a/review')[:-1]
        self.assertEqual(len(ended), len(history))
        for before, after in zip(history, ended):
            self.assertEqual({key: value for key, value in after.items() if not key.startswith('ended_')},
                             {key: value for key, value in before.items() if not key.startswith('ended_')})
            self.assertEqual(after['ended_state'], 'owner-started')
        case.finish_review(fresh['attempt_id'], 'accepted')
        self.assertEqual(scheduler.allocation_of(case.job, old)['generation'], 1)
