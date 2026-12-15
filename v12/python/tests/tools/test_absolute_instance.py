"""CLI intake with real selectors/stores; execution and busy-manager seams simulated."""
from contextlib import chdir, redirect_stderr
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from baton_v12.worker_manager import workspaces
from tests.job_manager import fixtures
from tests.tools import test_owner_phase_start as fixture
from tools import (command_errors, instance, job_manager, manual_job, manual_takeover,
                   owner_phase_start, owner_settlement, start_withdrawal)


class AbsoluteInstance(unittest.TestCase):
    def setUp(self):
        self.case = fixture.OwnerPhaseStart()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.selector = self.case.places['instance']
        self.cwd = self.enterContext(tempfile.TemporaryDirectory(prefix='instance-caller-'))
        self.relative = os.path.relpath(self.selector, self.cwd)

    def invoke(self, command, extra, selector=None):
        output = io.StringIO()
        with chdir(self.cwd):
            status = job_manager.main([command, '--instance', selector or self.relative,
                '--job', 'job-a', *extra], clock=lambda: fixtures.NOW, stream=output)
        self.assertEqual(status, 0)
        return json.loads(output.getvalue())

    def queued(self, module, command, perform, operands, extra):
        for seeded in (False, True):
            with self.subTest(already_stored=seeded):
                operation = operands['operation_id'] + ('-stored' if seeded else '-new')
                arguments = list(extra)
                arguments[arguments.index('--request-id') + 1] = operation
                self.queue_case(module, command, perform, dict(operands, operation_id=operation), arguments, seeded)

    def queue_case(self, module, command, perform, operands, extra, seeded):
        owner = module.owner
        actor = manual_job._owner_actor(instance.read(self.selector), self.selector)
        def enqueue():
            if module is owner_settlement:
                return owner.enqueue(self.case.job, self.selector, operands, actor)
            return owner.enqueue(self.case.job, self.selector, operands)

        # A pre-existing absolute request must replay byte-for-byte on CLI retry.
        original = enqueue() if seeded else None
        with mock.patch.object(module, perform, side_effect=workspaces.ManagerActive('refused', 'precondition', 'fixture serving manager')), \
                mock.patch('time.monotonic', side_effect=[0, 31]):
            result = self.invoke(command, extra)
        self.assertEqual(result['state'], 'pending')
        request = owner.queued(self.case.job)[0]
        if original is None:
            original = enqueue()
        self.assertEqual(request, original)
        self.assertEqual(request['instance'], self.selector)
        self.assertTrue(Path(request['instance']).is_absolute())

        # The serving manager reads the durable selector from a different cwd.
        receipt = {'state': 'withdrawn'} if module is start_withdrawal else {'fixture': 'receipt'}
        if module in (owner_phase_start, start_withdrawal):
            # These queues store a pointer to the execution owner's receipt.
            # Supply a labelled simulated receipt through the real store API.
            from baton_v12.job_manager.store import job_signature
            receipt.update(operation_id='fixture:' + operands['operation_id'], signature=job_signature(owner.KIND, operands))
            self.case.job.transact(receipt['operation_id'], owner.KIND, receipt['signature'], lambda _: receipt)
        elif module in (owner_settlement, manual_takeover):
            # 00L: these queues now store the same kind of pointer, signed as
            # each owner signs its own receipt. A labelled simulated receipt.
            from baton_v12.job_manager.store import job_signature
            if module is owner_settlement:
                receipt.update(operands=operands, actor='fixture-actor', binding=None)
                signed = {key: receipt[key] for key in ('operands', 'actor', 'binding')}
            else:
                receipt.update(job_id=operands['job_id'], actor='fixture-actor')
                signed = dict(job_id=receipt['job_id'], actor=receipt['actor'])
            receipt['operation_id'] = 'fixture:' + operands['operation_id']
            self.case.job.transact(receipt['operation_id'], owner.KIND, job_signature(owner.KIND, signed), lambda _: receipt)
        def perform_request(path, *args, **kwargs):
            self.assertEqual(path, self.selector)
            instance.verify(instance.read(path))
            self.assertEqual(enqueue(), original)
            return receipt
        with chdir(Path(self.cwd).parent), mock.patch.object(module, perform, side_effect=perform_request) as called:
            module.answer_requests(self.case.job, self.case.control, clock=lambda: fixtures.NOW)
        called.assert_called_once()
        self.assertEqual(owner.request_answer(self.case.job, original), {'receipt': receipt})
        self.assertEqual(enqueue(), original)

    def test_settle_attempt_relative_and_absolute_replay(self):
        self.queued(owner_settlement, 'settle-attempt', '_perform',
            dict(job_id='job-a', phase='implementation', attempt_id='attempt-a', operation_id='settle'),
            ['--phase', 'implementation', '--attempt', 'attempt-a', '--request-id', 'settle'])

    def test_start_phase_relative_and_absolute_replay(self):
        self.queued(owner_phase_start, 'start-phase', '_start',
            dict(job_id='job-a', phase='implementation', operation_id='start', body=None, candidate=None, evidence=[]),
            ['--phase', 'implementation', '--request-id', 'start'])

    def test_take_manual_control_relative_and_absolute_replay(self):
        self.queued(manual_takeover, 'take-manual-control', '_start',
            dict(job_id='job-a', operation_id='take'), ['--request-id', 'take'])

    def test_withdraw_start_relative_and_absolute_replay(self):
        self.queued(start_withdrawal, 'withdraw-start', '_withdraw',
            dict(job_id='job-a', start_operation='start', operation_id='withdraw', reason='owner request'),
            ['--start-operation', 'start', '--request-id', 'withdraw', '--reason', 'owner request'])

    def test_take_manual_control_current_symlink_is_refused(self):
        link = Path(self.cwd, 'current')
        link.symlink_to(Path(self.selector).parent, target_is_directory=True)
        errors = io.StringIO()
        with chdir(self.cwd), redirect_stderr(errors):
            status = command_errors.run(job_manager.main, ['take-manual-control', '--instance',
                'current/instance.json', '--job', 'job-a', '--request-id', 'take'])
        self.assertEqual(status, 1)
        self.assertTrue(errors.getvalue().startswith('refused: '), errors.getvalue())
        self.assertIn('canonical selector', errors.getvalue())
        self.assertEqual(manual_takeover.owner.queued(self.case.job), [])

    def test_mark_done_relative_selector(self):
        from baton_v12.job_manager import successful_done
        with mock.patch.object(successful_done, 'mark', return_value={'recorded': True}) as record, \
                mock.patch.object(manual_job, '_owner_actor', wraps=manual_job._owner_actor) as actor:
            self.assertEqual(self.invoke('mark-done', ['--request-id', '11111111-1111-4111-8111-111111111111',
                '--reason', 'delivered']), {'recorded': True})
        record.assert_called_once()
        self.assertEqual(actor.call_args.args[1], self.selector)

    def test_archive_and_restore_relative_selector(self):
        from baton_v12.job_manager import job_archive
        from tools import job_archive_command
        authority = mock.MagicMock()
        authority.__enter__.return_value.job_runs.return_value = {}
        for command in ('archive-work', 'restore-work'):
            with self.subTest(command=command), mock.patch.object(job_archive, 'change', return_value={'recorded': True}) as record, \
                    mock.patch.object(job_archive_command.Authority, 'open_readonly', return_value=authority), \
                    mock.patch.object(manual_job, '_owner_actor', wraps=manual_job._owner_actor) as actor:
                self.assertEqual(self.invoke(command, ['--request-id', command]), {'recorded': True})
                record.assert_called_once()
                self.assertEqual(actor.call_args.args[1], self.selector)

    def test_cancel_job_relative_selector_and_replay(self):
        first = self.invoke('cancel-job', ['--reason', 'owner cancellation'])
        again = self.invoke('cancel-job', ['--reason', 'owner cancellation'], selector=self.selector)
        self.assertEqual(first['request'], again['request'])
        self.assertEqual(first['binding']['instance'], str(Path(self.selector).parent))
        self.assertEqual(self.invoke('cancel-status', [])['request'], first['request'])

    def test_invalid_selector_refuses_before_enqueue(self):
        Path(self.cwd, 'bad.json').write_text('{}')
        with mock.patch.object(owner_settlement.owner, 'enqueue') as enqueue:
            with self.assertRaises(instance.InstanceRefusal):
                self.invoke('settle-attempt', ['--phase', 'implementation', '--attempt', 'attempt-a',
                    '--request-id', 'settle'], selector='bad.json')
        enqueue.assert_not_called()

    def test_changed_runtime_refuses_before_enqueue(self):
        Path(self.case.places['command']).write_text('changed runtime')
        with mock.patch.object(owner_phase_start.owner, 'enqueue') as enqueue:
            with self.assertRaisesRegex(instance.InstanceRefusal, 'not the one'):
                self.invoke('start-phase', ['--phase', 'implementation', '--request-id', 'start'])
        enqueue.assert_not_called()
