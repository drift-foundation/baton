"""Deterministic real owner CLI/stores/dispatch; simulated engine and provider."""
import io
import json
import unittest
from unittest import mock

from baton_v12.authority import Authority
from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import JobStore, episodes, manual_takeover, projection, scheduler, submission, sweep
from tests.job_manager import fixtures
from tests.tools import test_owner_phase_start as start_fixture
from tools import job_manager, manual_takeover as command


class ManualTakeover(unittest.TestCase):
    def setUp(self):
        self.case = start_fixture.OwnerPhaseStart()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def take(self, operation='take'):
        out = io.StringIO()
        self.assertEqual(job_manager.main(['take-manual-control', '--instance', self.case.places['instance'],
            '--job', 'job-a', '--operation', operation], clock=lambda: fixtures.NOW, stream=out), 0)
        return json.loads(out.getvalue())

    def test_idle_replay_restart_explicit_start_and_instructions(self):
        c = self.case
        before = submission.job_rows(c.job)
        receipt = self.take()
        self.assertEqual(receipt['in_flight'], [])
        self.assertEqual(receipt['work_id'], c.work)
        self.assertEqual(self.take(), receipt)
        self.assertEqual(self.take('again'), receipt)
        c.reconnect()
        for _ in range(3):
            sweep(c.job, c.ops, now=fixtures.NOW)
        self.assertEqual(len(c.engine.starts), 0)
        status = projection.status(c.job, c.ops, observed_at=fixtures.NOW)['jobs'][0]
        self.assertEqual(status['control_mode'], 'MANUAL')
        self.assertIsNone(status.get('integration_receipt'))
        c.ops.close()
        with JobStore.open(c.job_path, authority_uuid=c.config['authority_uuid'], incarnation='restart', clock=lambda: fixtures.NOW) as reopened:
            self.assertEqual(manual_takeover.receipt_of(reopened, 'job-a'), receipt)
            from tools import stage_execution
            restarted = stage_execution.operations_from(c.composed_document(line_declared_base=c.base), reopened, c.control,
                engine_run=c.engine, credential_provider=lambda *_: c.secret, clock=lambda: fixtures.NOW, checkout=c.checkout)
            try:
                for _ in range(3):
                    sweep(reopened, restarted, now=fixtures.NOW)
                self.assertEqual(len(c.engine.starts), 0)
            finally:
                restarted.close()
            self.assertFalse(manual_takeover.allowed(reopened, 'job-a', episodes.live_of(reopened, 'job-a/implementation')['attempt_id']))
        chosen = c.select(body='Keep the original scope; inspect the retained evidence.')
        self.assertTrue(manual_takeover.allowed(c.job, 'job-a', chosen['attempt_id']))
        self.assertFalse(manual_takeover.allowed(c.job, 'job-a', episodes.live_of(c.job, 'job-a/review')['attempt_id']))
        c.reconnect()
        c.drive(c.job, c.ops, 'implementation', 'waiting')
        from baton_v12.job_manager import worker_inbox
        with Authority.open(c.authority_path, expected_authority_uuid=c.config['authority_uuid']) as authority:
            page = worker_inbox.phase_start(c.job, authority, 'job-a', chosen['attempt_id'])
        self.assertIn('Keep the original scope', json.dumps(page))
        self.assertEqual(submission.job_rows(c.job), before)

    def test_running_attempt_finishes_but_review_requires_explicit_selection(self):
        c = self.case
        c.reconnect()
        c.drive(c.job, c.ops, 'implementation', 'waiting')
        attempt = c.only_attempt(c.ops, 'implementation')
        mounted = c.mounted(c.ops, 'implementation', attempt)
        receipt = self.take()
        self.assertEqual([one['attempt_id'] for one in receipt['in_flight']], [attempt])
        self.assertEqual(c.turn(c.control, 'implementation', attempt, mounted, edits={'harness.py': "print('takeover')\n"}), 0)
        c.drive(c.job, c.ops, 'implementation', 'completed')
        for _ in range(3):
            sweep(c.job, c.ops, now=fixtures.NOW)
        self.assertEqual(len(c.engine.starts), 1)
        old = episodes.episodes_of(c.job, 'job-a/implementation')
        c.ops.close()
        selected = c.select(phase='review', operation='review', body='Review independently.')
        c.reconnect()
        c.drive(c.job, c.ops, 'review', 'waiting')
        self.assertEqual(c.only_attempt(c.ops, 'review'), selected['attempt_id'])
        self.assertEqual(episodes.episodes_of(c.job, 'job-a/implementation'), old)

    def test_stale_dispatch_and_reservation_refuse_after_acknowledgment(self):
        c = self.case
        c.reconnect()
        held = projection.stage_states(c.job, c.ops)
        owed = projection.owed_acts(c.job, c.ops, held)
        self.assertTrue(owed)
        stage = held['job-a/implementation']['attempt']
        self.take()
        with self.assertRaisesRegex(ContractRefusal, 'manual control'):
            scheduler.reserve(c.job, stage)
        from baton_v12.job_manager import manager
        for act in owed:
            manager._delegate(c.job, c.ops, act, held[act['stage_id']]['attempt'], submission.job_of(c.job, act['job_id']))
        self.assertEqual(len(c.engine.starts), 0)
        self.assertIsNone(scheduler.allocation_of(c.job, stage['attempt_id']))

    def test_queue_survives_lost_reply_and_restart(self):
        c = self.case
        operands = dict(job_id='job-a', operation_id='queued')
        request = manual_takeover.enqueue(c.job, c.places['instance'], operands)
        self.assertIsNone(manual_takeover.receipt_of(c.job, 'job-a'))
        with mock.patch.object(manual_takeover, 'answer_request', side_effect=RuntimeError('lost reply')):
            with self.assertRaisesRegex(RuntimeError, 'lost reply'):
                command.answer_requests(c.job, c.control, clock=lambda: fixtures.NOW)
        original = manual_takeover.receipt_of(c.job, 'job-a')
        self.assertIsNotNone(original)
        with JobStore.open(c.job_path, authority_uuid=c.config['authority_uuid'], incarnation='restart', clock=lambda: fixtures.NOW) as reopened:
            command.answer_requests(reopened, c.control, clock=lambda: fixtures.NOW)
            self.assertEqual(manual_takeover.request_answer(reopened, request)['receipt'], original)
            self.assertEqual(manual_takeover.queued(reopened), [])

    def test_authentication_refuses_without_effect(self):
        c = self.case
        import os
        from tools import manual_job
        with mock.patch.object(manual_job.os, 'geteuid', return_value=os.getuid() + 1):
            with self.assertRaises(ContractRefusal):
                self.take()
        self.assertIsNone(manual_takeover.receipt_of(c.job, 'job-a'))
        self.assertEqual(len(c.engine.starts), 0)

    def test_ordinary_job_still_advances_automatically(self):
        c = self.case
        c.reconnect()
        c.drive(c.job, c.ops, 'implementation', 'waiting')
        attempt = c.only_attempt(c.ops, 'implementation')
        self.assertEqual(c.turn(c.control, 'implementation', attempt, c.mounted(c.ops, 'implementation', attempt),
            edits={'harness.py': "print('automatic')\n"}), 0)
        c.drive(c.job, c.ops, 'review', 'waiting')
        self.assertEqual(len(c.engine.starts), 2)
        self.assertEqual(projection.status(c.job, c.ops, observed_at=fixtures.NOW)['jobs'][0]['control_mode'], 'AUTOMATIC')

    def test_failed_job_with_unstarted_review_preserves_failure(self):
        from baton_v12.worker_manager import frozen_output_of
        c = self.case
        c.reconnect()
        c.drive(c.job, c.ops, 'implementation', 'waiting')
        attempt = c.only_attempt(c.ops, 'implementation')
        self.assertEqual(c.turn(c.control, 'implementation', attempt,
            c.mounted(c.ops, 'implementation', attempt), status=1), 0)
        c.drive(c.job, c.ops, 'implementation', 'exceptional')
        for _ in range(3):
            sweep(c.job, c.ops, now=fixtures.NOW)
        history = episodes.episodes_of(c.job, 'job-a/implementation')
        frozen = frozen_output_of(c.control, attempt)
        self.assertIsNotNone(frozen)
        self.assertIsNone(scheduler.allocation_of(c.job, episodes.live_of(c.job, 'job-a/review')['attempt_id']))
        c.ops.close()
        receipt = self.take()
        self.assertEqual(receipt['in_flight'], [])
        self.assertEqual(episodes.episodes_of(c.job, 'job-a/implementation'), history)
        self.assertEqual(frozen_output_of(c.control, attempt), frozen)
        self.assertEqual(self.take(), receipt)
        chosen = c.select(body='Repair the failure and retain independent review.')
        self.assertNotEqual(chosen['attempt_id'], attempt)
        self.assertEqual(episodes.episodes_of(c.job, 'job-a/implementation')[0]['attempt_id'], history[0]['attempt_id'])
        self.assertEqual(frozen['disposition'], 'unable')
        self.assertEqual(frozen_output_of(c.control, attempt), frozen)
        c.engine.stopped = False
        c.reconnect()
        c.drive(c.job, c.ops, 'implementation', 'waiting')
        self.assertEqual(c.only_attempt(c.ops, 'implementation'), chosen['attempt_id'])

    def test_concurrent_installed_requests_share_one_receipt(self):
        import subprocess
        import sys
        from baton_v12.worker_manager import workspaces
        c = self.case
        while (guard := workspaces.held_manager_instance(c.config['workspace_storage'])) is not None:
            guard.release()
        code = 'from tools import job_manager; from tests.job_manager import fixtures; import sys; raise SystemExit(job_manager.main(sys.argv[1:], clock=lambda: fixtures.NOW))'
        args = [sys.executable, '-B', '-c', code, 'take-manual-control', '--instance', c.places['instance'],
                '--job', 'job-a', '--operation', 'race']
        children = [subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
        answers = []
        for child in children:
            out, err = child.communicate(timeout=40)
            self.assertEqual(child.returncode, 0, err)
            answers.append(json.loads(out))
        self.assertEqual(answers[0], answers[1])
        self.assertEqual(self.take('race'), answers[0])
        self.assertEqual(len(manual_takeover.main_thread._records(c.job, manual_takeover.KIND, 'job-a')), 1)

    def test_serving_dispatch_wins_before_acknowledgment_and_client_queues(self):
        import subprocess
        import sys
        import time
        c = self.case
        c.reconnect()
        code = 'from tools import job_manager; from tests.job_manager import fixtures; import sys; raise SystemExit(job_manager.main(sys.argv[1:], clock=lambda: fixtures.NOW))'
        child = subprocess.Popen([sys.executable, '-B', '-c', code, 'take-manual-control', '--instance', c.places['instance'],
                '--job', 'job-a', '--operation', 'dispatch-race'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: child.poll() is None and child.kill())
        until = time.monotonic() + 10
        while not manual_takeover.queued(c.job) and time.monotonic() < until:
            time.sleep(0.01)
        self.assertTrue(manual_takeover.queued(c.job))
        self.assertIsNone(child.poll())
        self.assertIsNone(manual_takeover.receipt_of(c.job, 'job-a'))
        # This sweep began before takeover acknowledgment and owns dispatch.
        c.drive(c.job, c.ops, 'implementation', 'waiting')
        attempt = c.only_attempt(c.ops, 'implementation')
        command.answer_requests(c.job, c.control, clock=lambda: fixtures.NOW)
        out, err = child.communicate(timeout=10)
        self.assertEqual(child.returncode, 0, err)
        answer = json.loads(out)
        self.assertEqual([row['attempt_id'] for row in answer['in_flight']], [attempt])
        self.assertEqual(self.take('dispatch-race'), answer)
        self.assertEqual(len(c.engine.starts), 1)

    def test_scope_capability_is_required_and_changed_receipt_operands_refuse(self):
        from tools import instance
        from tools.manual_job import _owner_actor
        c = self.case
        actor = _owner_actor(instance.read(c.places['instance']), c.places['instance'])
        with Authority.open(c.authority_path, expected_authority_uuid=c.config['authority_uuid']) as authority:
            scope = authority.project_work(c.work)['scope']
            authority.revoke_capability(actor['participant'], 'start-phase', scope=scope)
        with self.assertRaisesRegex(ContractRefusal, 'start-phase authority'):
            self.take()
        self.assertIsNone(manual_takeover.receipt_of(c.job, 'job-a'))
        with Authority.open(c.authority_path, expected_authority_uuid=c.config['authority_uuid']) as authority:
            authority.grant_capability(actor['participant'], 'start-phase', scope=scope)
        receipt = self.take()
        with Authority.open(c.authority_path, expected_authority_uuid=c.config['authority_uuid']) as authority:
            with self.assertRaises(ContractRefusal) as collision:
                manual_takeover.take(c.job, authority, 'job-a', operation_id='take', actor=dict(actor, uid=actor['uid'] + 1))
        self.assertEqual(collision.exception.code, 'operation-collision')
        self.assertEqual(self.take(), receipt)
