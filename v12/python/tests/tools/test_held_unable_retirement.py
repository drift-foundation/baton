"""D-l field shapes, simulated only at provider and engine boundaries."""
import os
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from baton_v12.job_manager import episodes, scheduler, status
from baton_v12.worker_manager import attempts, frozen_output_of, intake, model_attribution, review_cycles
from tests.job_manager import fixtures
from tests.tools import test_cancel_retained_proposal as retained
from tests.tools import test_owner_phase_start as starts
from tests.tools import test_provider_selection as providers
from tools import job_observation


class HeldUnableRetirement(unittest.TestCase):
    def test_e91df7bc_deadline_empty_stdout_retained_commit(self):
        case = providers.CodexToClaude()
        self.addCleanup(case.doCleanups)
        case.setUp()
        retained.scenario(case, owner_settled=True)

    def test_e91df7bc_owner_settlement_interrupted_before_capacity_release(self):
        case = providers.CodexToClaude()
        self.addCleanup(case.doCleanups)
        case.setUp()
        retained.scenario(case, owner_settled=True, interrupted_settlement=True)

    def test_e91df7bc_settlement_after_a_rollout_changed_the_composed_input(self):
        # D-ag (00H): a rollout between the attempt's start and the owner's
        # settlement changed the worker's composed input and its profile.
        # Settlement and the cancellation's conclude still end the ENDED
        # attempt. The rolled identities are applied where this worker
        # COMPARES them (adapter description, stage match, offer claim);
        # composing a whole new provider profile is beyond this fixture.
        from baton_v12.job_manager import owner_settlement
        from tools import single_worker
        case = providers.CodexToClaude()
        self.addCleanup(case.doCleanups)
        case.setUp()
        Worker = single_worker._SingleWorker
        original_given, original_adapter, settle = Worker._given_for, Worker._adapter, owner_settlement.settle
        rolled, describing = [], []
        def given_for(worker, stage=None):
            given = original_given(worker, stage)
            if stage is None or not (rolled and describing):
                return given
            return dict(given, input_manifest=dict(given["input_manifest"], manifest_digest="sha256:" + "4" * 64))
        def adapter(worker, *args, **kwargs):
            describing.append(True)
            try:
                return original_adapter(worker, *args, **kwargs)
            finally:
                describing.pop()
        def comparing(original):
            def compare(worker, *args, **kwargs):
                if not rolled:
                    return original(worker, *args, **kwargs)
                kept = worker.given
                worker.given = dict(kept, profile_name="rolled-" + kept["profile_name"], profile_digest="sha256:" + "5" * 64)
                try:
                    return original(worker, *args, **kwargs)
                finally:
                    worker.given = kept
            return compare
        def settle_after_rollout(*args, **kwargs):
            rolled.append(True)
            return settle(*args, **kwargs)
        with mock.patch.object(Worker, "_given_for", given_for), mock.patch.object(Worker, "_adapter", adapter), \
                mock.patch.object(Worker, "_matches", comparing(Worker._matches)), \
                mock.patch.object(Worker, "_claim", comparing(Worker._claim)), \
                mock.patch.object(owner_settlement, "settle", settle_after_rollout):
            retained.scenario(case, owner_settled=True)
        self.assertTrue(rolled)

    def held_review_fixture(self):
        class Fixture(starts.OwnerPhaseStart, providers.SelectedBase):
            def turn(self, control, role, *args, **kwargs):
                self.current_role = role
                return providers.SelectedBase.turn(self, control, role, *args, **kwargs)
            provider = providers.SelectedBase.provider
            worker = providers.SelectedBase.worker

            def bootstrap_document(self):
                for stage in self.submission['jobs'][0]['stages']:
                    stage['profile_digest'] = self.config['profile_digest']
                return super().bootstrap_document()

        c = Fixture('test_standalone_implementation_settlement')
        self.addCleanup(c.doCleanups)
        c.setUp()
        return c

    def test_e20a2225_auth_failure_settlement_then_fresh_review(self):
        c = self.held_review_fixture()
        original = c.provider
        def failed_provider(**kwargs):
            run = original(**kwargs)
            def invoke(argv, **options):
                if argv[0] == 'claude' and '--version' not in argv and c.current_role == 'review':
                    import claude_agent
                    self.assertFalse(Path(claude_agent.worker_response.ROOT, 'response.json').exists())
                    os.write(options['stderr'], b'HTTP 401 authentication failed (simulated)\n')
                    return subprocess.CompletedProcess(argv, 1)
                return run(argv, **options)
            return invoke
        # stopped_field drives the real worker's answered/unable and sealed
        # intake before owner settlement, without waiting for token expiry.
        with mock.patch.object(c, 'provider', failed_provider):
            old = c.stopped_field()
        assessment = model_attribution.assessment_of(c.control, old)
        self.assertEqual(assessment['cause'], 'model-attribution-missing')
        self.assertEqual(frozen_output_of(c.control, old)['disposition'], 'unable')
        selected = model_attribution.selection_of(c.control, old)
        self.assertIn(b'401', Path(selected['logs_root'], old, 'provider.stderr.log').read_bytes())
        receipt = intake.intake_receipt_of(c.control, old)
        fixed = attempts.assignment_of(c.control, old)
        attached = review_cycles.review_for_attempt(c.control, attempt_id=old, generation=fixed['generation'])
        checkpoint = review_cycles.checkpoint_of(c.control, attached['checkpoint_id'])
        old_history = episodes.episodes_of(c.job, 'job-a/review')
        settlement = c.settle_exact(old)
        self.assertEqual(settlement['allocation']['allocation_state'], 'released')
        self.assertEqual(c.settle_exact(old), settlement)
        self.assertEqual(model_attribution.assessment_of(c.control, old), assessment)
        self.assertEqual(episodes.episodes_of(c.job, 'job-a/review'), old_history)
        c.reconnect()
        view = status(c.job, c.ops, observed_at=fixtures.NOW)['jobs'][0]
        self.assertIn('start-phase', job_observation.job_view({'observed_at': fixtures.NOW}, view)['headline_reason'])
        c.ops.close()
        fresh = c.select('review', 'retry-held-review')
        self.assertEqual(c.select('review', 'retry-held-review'), fresh)
        self.assertNotEqual(fresh['attempt_id'], old)
        c.reconnect()
        c.drive(c.job, c.ops, 'review', 'waiting')
        replacement = review_cycles.review_for_attempt(c.control, attempt_id=fresh['attempt_id'],
            generation=attempts.assignment_of(c.control, fresh['attempt_id'])['generation'])
        self.assertEqual(replacement['checkpoint_id'], checkpoint['checkpoint_id'])
        self.assertNotEqual(replacement['attachment_id'], attached['attachment_id'])
        replacement_assignment = attempts.assignment_of(c.control, fresh['attempt_id'])
        producer = review_cycles.writer_of(c.control, checkpoint['writer_id'])
        producer_assignment = attempts.assignment_of(c.control, producer['runtime_attempt_id'])
        self.assertEqual(replacement_assignment['participant'], fixed['participant'])
        self.assertNotEqual(replacement_assignment['participant'], producer_assignment['participant'])
        self.assertNotEqual(scheduler.allocation_of(c.job, fresh['attempt_id'])['canonical_principal'],
                            scheduler.allocation_of(c.job, producer['runtime_attempt_id'])['canonical_principal'])
        self.assertEqual(review_cycles.checkpoint_of(c.control, checkpoint['checkpoint_id']), checkpoint)
        self.assertEqual(intake.intake_receipt_of(c.control, old), receipt)
        self.assertEqual(model_attribution.assessment_of(c.control, old), assessment)
        self.assertEqual(len(episodes.episodes_of(c.job, 'job-a/review')), len(old_history) + 1)
        c.finish_review(fresh['attempt_id'], 'accepted')
        self.assertEqual(model_attribution.assessment_of(c.control, fresh['attempt_id'])['outcome'], 'matched')
        completed = status(c.job, c.ops, observed_at=fixtures.NOW)['jobs'][0]
        self.assertNotEqual(job_observation.job_view({'observed_at': fixtures.NOW}, completed)['headline'], 'DECISION NEEDED')

    def test_02k_held_final_review_ending_is_recorded_shown_and_stays_decision(self):
        """02K (owner decision 2026-12-11), the final-review half: a review
        whose frozen result carries no model attribution holds its ending
        (`model-attribution-missing`). The reason is durable with its category,
        code, detail and attempt; status names it; a manager restart keeps
        it; the owner's settle-attempt (replay-safe) does not close or fail
        it, the Job stays DECISION, and the owner's start-phase re-runs it."""
        from baton_v12.job_manager import ending, sweep
        c = self.held_review_fixture()
        original = c.provider
        def failed_provider(**kwargs):
            run = original(**kwargs)
            def invoke(argv, **options):
                if argv[0] == 'claude' and '--version' not in argv and c.current_role == 'review':
                    os.write(options['stderr'], b'HTTP 401 authentication failed (simulated)\n')
                    return subprocess.CompletedProcess(argv, 1)
                return run(argv, **options)
            return invoke
        with mock.patch.object(c, 'provider', failed_provider):
            old = c.stopped_field()
        self.assertEqual(model_attribution.assessment_of(c.control, old)['cause'], 'model-attribution-missing')
        c.reconnect()
        for _ in range(3):
            sweep(c.job, c.ops, now=fixtures.NOW)
        def rows():
            return [dict(one) for one in c.job._connection.execute(
                "SELECT episode, act, attempt_id, category, code, message FROM deferrals WHERE stage_id = 'job-a/review'")]
        [row] = rows()
        self.assertEqual((row['act'], row['attempt_id'], row['category'], row['code']),
                         ('conclude', old, 'held', 'attribution/model-attribution-missing'))
        self.assertIn('model-attribution-missing', row['message'])
        view = status(c.job, c.ops, observed_at=fixtures.NOW)['jobs'][0]
        stage = next(one for one in view['stages'] if one['stage_id'] == 'job-a/review')
        self.assertTrue(job_observation.held_ending(stage).startswith('ending held (attribution/model-attribution-missing): '))
        # A manager restart over the same stores keeps the same recorded reason.
        c.ops.close()
        c.reconnect()
        for _ in range(3):
            sweep(c.job, c.ops, now=fixtures.NOW)
        self.assertEqual(rows(), [row])
        self.assertIsNone(ending.ending_of(c.job, 'job-a/review', row['episode'])['settlement'])
        c.ops.close()
        settlement = c.settle_exact(old)
        self.assertEqual(c.settle_exact(old), settlement)
        self.assertEqual(settlement['allocation']['allocation_state'], 'released')
        c.reconnect()
        for _ in range(3):
            sweep(c.job, c.ops, now=fixtures.NOW)
        # Settlement does not remove an attribution hold: still recorded, not
        # failed, and DECISION until the owner's explicit start-phase.
        self.assertEqual(rows(), [row])
        view = status(c.job, c.ops, observed_at=fixtures.NOW)['jobs'][0]
        stage = next(one for one in view['stages'] if one['stage_id'] == 'job-a/review')
        self.assertNotEqual(stage['state'], 'exceptional')
        shown = job_observation.job_view({'observed_at': fixtures.NOW}, view)
        self.assertEqual(shown['headline'], 'DECISION')
        self.assertIn('start-phase', shown['headline_reason'])
        # The held ending IS owed before the owner's start (the negative
        # control for the supersession asserted below).
        self.assertIn(('job-a/review', row['episode']),
                      [(one['stage_id'], one['episode']) for one in ending.pending_endings(c.job)])
        c.ops.close()
        fresh = c.select('review', 'rerun-held-review')
        self.assertNotEqual(fresh['attempt_id'], old)
        self.assertIsNone(model_attribution._read(c.control, 'provider.attribution-ending', old))
        self.assertEqual(c.select('review', 'rerun-held-review'), fresh)
        # 02K review F2: the owner's start-phase SUPERSEDES the old held ending.
        # It is no longer owed or concluded, its recorded reason stays as
        # history, and the new attempt proceeds to completion.
        self.assertNotIn(('job-a/review', row['episode']),
                         [(one['stage_id'], one['episode']) for one in ending.pending_endings(c.job)])
        self.assertIn(('job-a/review', row['episode']), ending.superseded_holds(c.job))
        self.assertIsNone(ending.ending_of(c.job, 'job-a/review', row['episode'])['settlement'])
        self.assertEqual(rows(), [row])
        c.reconnect()
        c.drive(c.job, c.ops, 'review', 'waiting')
        for _ in range(3):
            report = sweep(c.job, c.ops, now=fixtures.NOW)
            self.assertNotIn(old, [one.get('attempt_id') for one in report['spoken']])
        c.finish_review(fresh['attempt_id'], 'accepted')
        self.assertEqual(rows(), [row])
        view = status(c.job, c.ops, observed_at=fixtures.NOW)['jobs'][0]
        stage = next(one for one in view['stages'] if one['stage_id'] == 'job-a/review')
        self.assertEqual(stage['state'], 'completed')
        self.assertNotEqual(job_observation.job_view({'observed_at': fixtures.NOW}, view)['headline'], 'DECISION')
        # WITHOUT the supersession the old ending is owed again and is
        # concluded on the very next tick -- the behaviour the fix removes.
        with mock.patch.object(ending, 'superseded_holds', return_value={}):
            self.assertIn(('job-a/review', row['episode']),
                          [(one['stage_id'], one['episode']) for one in ending.pending_endings(c.job)])
            report = sweep(c.job, c.ops, now=fixtures.NOW)
            self.assertIn(old, [one.get('attempt_id') for one in report['spoken']])
