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
            '--job', 'job-a', '--request-id', operation], clock=lambda: fixtures.NOW, stream=out), 0)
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
            # 00L: the lost reply stays the request's own. The take is
            # committed, the manager's answering pass survives, and the
            # unacknowledged request stays queued for the next pass.
            command.answer_requests(c.job, c.control, clock=lambda: fixtures.NOW)
        original = manual_takeover.receipt_of(c.job, 'job-a')
        self.assertIsNotNone(original)
        self.assertEqual([one['request_id'] for one in manual_takeover.queued(c.job)], [request['request_id']])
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

    def cancelled_answering_review(self):
        """A manual Run with a question awaiting its answer and an answering review,
        cancelled and swept: (the review's attempt, each phase's episodes, the last status)."""
        from baton_v12.job_manager import cancellation
        from tests.tools import test_native_handoffs as native
        c = self.case
        engine_call = type(c.engine).__call__
        def engine_without_helpers(engine, argv, **kwargs):
            if argv[1] == 'ps' and any(word.startswith('name=') for word in argv):
                return engine.answer(stdout='')
            return engine_call(engine, argv, **kwargs)
        self.enterContext(mock.patch.object(type(c.engine), '__call__', engine_without_helpers))
        c.reconnect()
        c.drive(c.job, c.ops, 'implementation', 'waiting')
        attempt = c.only_attempt(c.ops, 'implementation')
        self.assertEqual(c.turn(c.control, 'implementation', attempt, c.mounted(c.ops, 'implementation', attempt),
            edits={'harness.py': "print('partial')\n", 'handoff/request.json': json.dumps(native.REQUEST)}), 0)
        c.drive(c.job, c.ops, 'implementation', 'awaiting-answer')
        c.drive(c.job, c.ops, 'review', 'waiting')
        review = c.only_attempt(c.ops, 'review')
        # No response file: a real held ending, with a simulated provider.
        self.assertEqual(c.turn(c.control, 'review', review, c.mounted(c.ops, 'review', review)), 0)
        c.drive(c.job, c.ops, 'review', 'answering')
        self.take()
        before = projection.status(c.job, c.ops, observed_at=fixtures.NOW)
        self.assertEqual([s['state'] for s in before['jobs'][0]['stages']], ['awaiting-answer', 'answering'])
        history = [episodes.episodes_of(c.job, 'job-a/' + kind) for kind in ('implementation', 'review')]
        cancellation.request(c.job, job_id='job-a', reason='End the paused manual Run')
        for _ in range(12):
            sweep(c.job, c.ops, now=fixtures.NOW)
            doc = projection.status(c.job, c.ops, observed_at=fixtures.NOW)
            if doc['jobs'][0]['cancellation']['shutdown'] == 'complete':
                break
        return review, history, doc

    def test_an_interrupted_cancelled_review_settlement_is_finished_by_the_owner_retry(self):
        """I141 r1 review: the owner's settlement of the cancelled `unable` review is
        interrupted after it holds the capacity for its settlement and before it confirms
        the assignment ending; a manager sweep then settles the review's ending. Retrying
        `run settle-attempt` finishes that exact pending settlement: capacity released,
        nothing left over, shutdown complete."""
        from baton_v12.job_manager import cancellation
        c = self.case
        review, _, doc = self.cancelled_answering_review()
        self.assertEqual(doc['jobs'][0]['cancellation']['shutdown'], 'within-bound')
        c.ops.close()
        with mock.patch.object(scheduler, 'confirm_settlement', side_effect=RuntimeError('interrupted')), \
                self.assertRaises(RuntimeError):
            c.settle_exact(review, phase='review', operation='settle-cancelled-review')
        self.assertTrue(scheduler.settlement_pending(c.job, review))
        c.reconnect()
        sweep(c.job, c.ops, now=fixtures.NOW)
        self.assertIsNotNone(cancellation.fence_of(c.job, 'job-a'))
        # THE MANAGER'S NEXT PASS SETTLES THE REVIEW'S ENDING (`_retire_ended_review`) without
        # confirming the owner's hold. This fixture's review froze no result, so only the
        # correlation of its frozen result is simulated; the conclude act and the ending are real.
        from baton_v12.job_manager import ending, review_driver
        [stage] = [one for act, one in projection.owed_exchange(projection.stage_states(c.job, c.ops))
                   if act == 'conclude' and one['attempt_id'] == review]
        with mock.patch.object(review_driver, 'cancelled_review_evidence',
                               return_value={'result_id': 'simulated', 'manifest_digest': 'sha256:' + '0' * 64,
                                             'receipt_digest': 'sha256:' + '0' * 64, 'outcome': 'cancelled'}):
            c.ops.conclude(stage, submission.job_of(c.job, 'job-a'))
        self.assertIsNotNone(ending.ending_of(c.job, 'job-a/review', 1)['settlement'])
        self.assertEqual((scheduler.settlement_pending(c.job, review), scheduler.allocation_of(c.job, review)['allocation_state']),
                         (True, 'reserved'))
        c.ops.close()
        c.settle_exact(review, phase='review', operation='settle-cancelled-review')
        c.reconnect()
        sweep(c.job, c.ops, now=fixtures.NOW)
        self.assertFalse(scheduler.settlement_pending(c.job, review))
        self.assertEqual(scheduler.allocation_of(c.job, review)['allocation_state'], 'released')
        job = projection.status(c.job, c.ops, observed_at=fixtures.NOW)['jobs'][0]
        self.assertEqual((job['cancellation']['shutdown'], job['cancellation'].get('cleanup', {}).get('leftovers', [])),
                         ('complete', []), json.dumps(job['cancellation']))

    def test_cancelled_question_and_answering_review_are_ended_on_all_surfaces(self):
        from copy import deepcopy
        from tools import job_observation, job_viewer, job_tui, runtime_upgrade
        from tests.tools import test_job_observation as displays
        c = self.case
        review, history, doc = self.cancelled_answering_review()
        if doc['jobs'][0]['cancellation']['shutdown'] != 'complete':
            c.ops.close()
            c.settle_exact(review, phase='review', operation='settle-cancelled-review')
            c.reconnect()
            sweep(c.job, c.ops, now=fixtures.NOW)
            doc = projection.status(c.job, c.ops, observed_at=fixtures.NOW)
        job = doc['jobs'][0]
        self.assertEqual(job['cancellation']['shutdown'], 'complete', json.dumps(job['cancellation']))
        self.assertEqual([s['state'] for s in job['stages']], ['cancelled', 'cancelled'])
        self.assertTrue(all(s['runtime']['execution_runtime'] == 'destroyed' for s in job['stages']))
        self.assertFalse(any(s['owner_start_required'] for s in job['stages']))
        self.assertEqual(history, [episodes.episodes_of(c.job, 'job-a/' + kind) for kind in ('implementation', 'review')])
        # The JSON document is the publisher's status payload; round-trip it
        # through the same read model used by stopped status and the TUI.
        published = json.loads(json.dumps(doc))
        for archived in (False, True):
            published['jobs'][0]['archived'] = archived
            observed = job_observation.job_view(published, published['jobs'][0])
            self.assertEqual(observed['headline'], 'CANCELLED')
            self.assertEqual(observed['open_admitted'], 0)
            self.assertEqual(job_observation.decision_actions(published['jobs'][0], observed['phases']), [])
            for rendered in displays.views(published):
                self.assertNotIn('Owner Start required', rendered)
                self.assertNotIn('start-phase', rendered)
                self.assertNotIn('2 admitted attempt(s) in nonterminal phases', rendered)
            snapshot = job_viewer.read_snapshot(published, received_at=0)
            state = job_tui.State(job_id='job-a', archive='all')
            painted = job_tui.frame(state, snapshot, 0, displays.EPOCH, 80, 200)
            text = '\n'.join(painted.lines)
            self.assertIn('CANCELLED', text)
            self.assertNotIn('DECISION', text)
            self.assertNotIn('Owner Start required', text)
        self.assertEqual(runtime_upgrade.unresolved(doc), [])
        # A terminal display label never excuses a live or unknown runtime.
        for axis in ('running', 'uncertain', 'stopping'):
            unsafe = deepcopy(doc)
            unsafe['jobs'][0]['stages'][1]['runtime']['execution_runtime'] = axis
            self.assertTrue(runtime_upgrade.unresolved(unsafe))

    def test_concurrent_installed_requests_share_one_receipt(self):
        import subprocess
        import sys
        from baton_v12.worker_manager import workspaces
        c = self.case
        while (guard := workspaces.held_manager_instance(c.config['workspace_storage'])) is not None:
            guard.release()
        code = 'from tools import job_manager; from tests.job_manager import fixtures; import sys; raise SystemExit(job_manager.main(sys.argv[1:], clock=lambda: fixtures.NOW))'
        args = [sys.executable, '-B', '-c', code, 'take-manual-control', '--instance', c.places['instance'],
                '--job', 'job-a', '--request-id', 'race']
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
                '--job', 'job-a', '--request-id', 'dispatch-race'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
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


class ManualDirection(unittest.TestCase):
    """Modelled field failures; no live example Job or provider is touched."""
    def setUp(self):
        self.case = start_fixture.OwnerPhaseStart()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def modelled(self, label):
        from pathlib import Path
        from baton_v12.contracts import digest_of_bytes
        from baton_v12.job_manager import failure_analysis, worker_inbox, owner_phase_start
        from baton_v12.worker_manager import frozen_output_of, attempts, review_cycles
        from tools import owner_phase_start as cli, job_observation
        c = self.case
        c.reconnect()
        c.drive(c.job, c.ops, 'implementation', 'waiting')
        producer = c.only_attempt(c.ops, 'implementation')
        model = ('reply_size.py', 'MAX_REPLY_BYTES = 32768\n') if label.startswith('reply-size') else ('headline.py', 'def headline(manual):\n    return "MANUAL" if manual else "FAILED"\n')
        self.assertEqual(c.turn(c.control, 'implementation', producer, c.mounted(c.ops, 'implementation', producer),
            edits={'harness.py': "raise SystemExit(7)\n", model[0]: model[1]}), 0)
        c.drive(c.job, c.ops, 'implementation', 'exceptional')
        for _ in range(3):
            sweep(c.job, c.ops, now=fixtures.NOW)
        original = frozen_output_of(c.control, producer)
        history = episodes.episodes_of(c.job, 'job-a/implementation')
        failure = failure_analysis.classified_failure(c.control, producer)
        c.ops.close()
        candidate = dict(attempt_id=producer, base=failure['candidate']['base'], head=failure['candidate']['head'], correction=None)
        evidence = Path(c.root, 'external.json')
        import subprocess, sys
        fixed = attempts.assignment_of(c.control, producer)
        writer = review_cycles.writer_for_attempt(c.control, attempt_id=producer, generation=fixed['generation'])
        line = review_cycles.line_of(c.control, writer['line_id'])
        external_argv = [sys.executable, '-c', 'import ast, pathlib; ast.parse(pathlib.Path(' + repr(model[0]) + ').read_text()); print("syntax check passed")']
        external = subprocess.run(external_argv, cwd=line['line_path'], capture_output=True, text=True, timeout=10)
        self.assertEqual(external.returncode, 0, external.stderr)
        evidence.write_text(json.dumps(dict(schema='baton.owner-verification/1',
            attempt_id=producer, base=candidate['base'], head=candidate['head'],
            argv=external_argv, status=external.returncode,
            supplier='fixture external verifier', context='offline model of ' + label,
            report=external.stdout + 'Original required command failed with status 7.')))
        reference = dict(path=str(evidence), digest=digest_of_bytes(evidence.read_bytes()))
        operands = dict(job_id='job-a', phase='review', operation_id='adopt-' + label,
            body='Adopt the exact retained ' + label + ' candidate; independently review its evidence.',
            candidate=candidate, evidence=[reference], clock=lambda: fixtures.NOW)
        with self.assertRaisesRegex(ContractRefusal, 'provider'):
            cli.start(c.places['instance'], **dict(operands, provider='unconfigured'))
        self.assertEqual(owner_phase_start.pending(c.job, 'job-a'), [])
        with self.assertRaisesRegex(ContractRefusal, 'another attempt or candidate'):
            cli.start(c.places['instance'], **dict(operands, candidate=dict(candidate, head='c' * 40)))
        with self.assertRaisesRegex(ContractRefusal, 'digest'):
            cli.start(c.places['instance'], **dict(operands, evidence=[dict(reference, digest='sha256:' + '0' * 64)]))
        self.assertEqual(owner_phase_start.pending(c.job, 'job-a'), [])
        if label.startswith('reply-size'):
            with mock.patch.object(cli.owner, 'admit', side_effect=RuntimeError('lost after custody and routing')):
                with self.assertRaisesRegex(RuntimeError, 'lost after custody'):
                    cli.start(c.places['instance'], **operands)
            self.assertEqual(len(owner_phase_start.pending(c.job, 'job-a')), 1)
        candidate_file = Path(c.root, 'candidate.json')
        candidate_file.write_text(json.dumps(candidate))
        output = io.StringIO()
        self.assertEqual(job_manager.main(['start-phase', '--instance', c.places['instance'], '--job', 'job-a',
            '--phase', 'review', '--request-id', operands['operation_id'], '--body', operands['body'],
            '--candidate', str(candidate_file), '--verification', str(evidence)],
            clock=lambda: fixtures.NOW, stream=output), 0)
        selected = json.loads(output.getvalue())
        self.assertEqual(selected['adoption']['verification']['document']['supplier'], 'fixture external verifier')
        self.assertEqual(selected['adoption']['verification']['supplied_by']['participant'], 'baton.slaw')
        self.assertEqual(episodes.episodes_of(c.job, 'job-a/implementation'), history)
        self.assertEqual(frozen_output_of(c.control, producer), original)
        self.assertEqual(cli.start(c.places['instance'], **operands), selected)
        with self.assertRaises(ContractRefusal):
            cli.start(c.places['instance'], **dict(operands, body='different'))
        c.reconnect()
        held = projection.stage_states(c.job, c.ops)
        gates = projection.gates_of(held['job-a/review']['stage'], held)
        self.assertTrue(all(g['open'] for g in gates), gates)
        c.drive(c.job, c.ops, 'review', 'waiting')
        review = c.only_attempt(c.ops, 'review')
        self.assertEqual(review, selected['attempt_id'])
        self.assertEqual(len(c.engine.starts), 2)
        self.assertNotEqual(attempts.assignment_of(c.control, producer)['principal'], attempts.assignment_of(c.control, review)['principal'])
        status = projection.status(c.job, c.ops, observed_at=fixtures.NOW)['jobs'][0]
        self.assertEqual(job_observation.job_view({'observed_at': fixtures.NOW}, status)['headline'], 'FAILED')
        with Authority.open(c.authority_path) as authority:
            page = worker_inbox.phase_start(c.job, authority, 'job-a', review)
        self.assertIn('fixture external verifier', json.dumps(page))
        self.assertIn(label, json.dumps(page))
        self.assertEqual(c.turn(c.control, 'review', review, c.mounted(c.ops, 'review', review),
            edits={'review-report.json': json.dumps(dict(schema='baton.review-report/1', verdict='rejected',
                findings='Independent review: candidate retains a failing required harness; external check does not establish acceptance.'))}), 0)
        for _ in range(6):
            sweep(c.job, c.ops, now=fixtures.NOW)
        attachment = review_cycles.review_for_attempt(c.control, attempt_id=review,
            generation=attempts.assignment_of(c.control, review)['generation'])
        self.assertEqual(attachment['checkpoint_id'], selected['adoption']['checkpoint_id'])
        verdict = review_cycles.current_verdict(c.control, attachment['checkpoint_id'])
        self.assertIsNotNone(verdict)
        self.assertEqual(verdict['disposition'], 'rejected')
        self.assertEqual(frozen_output_of(c.control, producer), original)
        self.assertIsNone(review_cycles.integration_checkpoint(c.control, attachment['line_id']))

    def test_reply_size_df82b7b5(self):
        self.modelled('reply-size-df82b7b5')

    def test_tui_prefix_249e09c6(self):
        self.modelled('TUI-prefix-249e09c6')


    def test_live_writer_is_refused_before_candidate_adoption(self):
        from tools import owner_phase_start as cli
        from baton_v12.job_manager import owner_phase_start
        c = self.case
        c.reconnect()
        c.drive(c.job, c.ops, 'implementation', 'waiting')
        producer = c.only_attempt(c.ops, 'implementation')
        c.ops.close()
        with self.assertRaisesRegex(ContractRefusal, 'cessation'):
            cli.start(c.places['instance'], job_id='job-a', phase='review', operation_id='live',
                body='Review only after the writer has stopped.',
                candidate=dict(attempt_id=producer, base=c.base, head=c.base, correction=None),
                evidence=[], clock=lambda: fixtures.NOW)
        self.assertEqual(owner_phase_start.pending(c.job, 'job-a'), [])
        self.assertIsNone(manual_takeover.receipt_of(c.job, 'job-a'))
