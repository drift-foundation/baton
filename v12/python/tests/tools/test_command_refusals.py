"""Installed CLI error contract. Real parsers and isolated stores; no live services."""
import contextlib
import io
import re
import subprocess
import sys
import unittest

import argparse
import importlib
import json
from unittest import mock
from pathlib import Path
from tools import command_errors, stack_command
# Each independent parser reachable through the installed dispatcher. Parsers
# added by pool/stack helpers are recursively included in their owning tree.
MODULES = {
 'stack': ([], []), 'job_manager': (['manager'], []),
 'bootstrap': (['bootstrap'], []), 'work_command': (['work'], []),
 'work_show': (['work','show'], []), 'work_annotations': (['work'], []),
 'prerequisite_command': (['work'], []), 'pool': (['pool'], []),
 'disposition_command': (['disposition'], []), 'dossier_command': (['record'], []),
 'project_catalog': (['catalog'], []), 'attempt_logs_command': (['logs'], []),
 'job_viewer': (['view'], []), 'writer_preflight': (['writer-preflight'], []),
 'owner_phase_start': (['manager','start-phase'], ['--operation','fixture']),
 'owner_settlement': (['manager','settle-attempt'], []),
 'job_thread': (['manager','thread'], []), 'manual_job': (['manager'], []),
 'admission_control': (['manager'], []), 'job_archive_command': (['manager'], []),
 'start_work': (['manager','start-work'], []),
 'worker_assignment': (['manager','reassign-worker'], []),
 'manual_takeover': (['manager','take-manual-control'], []),
 'host_phase': (['manager'], []),
 'start_withdrawal': (['manager','withdraw-start'], []),
 'replace_run': (['manager','replace-run'], []),
 'replacement_withdrawal': (['manager','withdraw-replacement'], []),
 'design_approval_command': (['manager'], []),
 'recover_answered': (['manager','recover-answered'], []),
 'job_integration_command': (['manager'], []), 'credential_recovery': (['manager'], []), 'credential_sweep': (['manager'], []),
 'review_uncertainty': (['manager'], []), 'stopped_settlement': (['manager'], []),
 'job_cancellation': (['manager'], []), 'recovery_decision': (['manager'], []),
 'publication_decision': (['manager'], []),
}


class Captured(BaseException):
    pass

def leaves(parser, path):
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return [leaf for name, child in action.choices.items() for leaf in leaves(child, path + [name])]
        if not action.option_strings and action.choices:
            return [path + [name] for name in action.choices]
    return [path]


def inventory():
    result = []
    for name, (prefix, extra) in MODULES.items():
        parsers = []
        def capture(parser, *args, **kw):
            parsers.append(parser)
            raise Captured
        with mock.patch.object(argparse.ArgumentParser, 'parse_known_args', capture):
            try:
                importlib.import_module('tools.' + name).main([])
            except Captured:
                pass
        assert len(parsers) == 1, (name, parsers)
        for path in leaves(parsers[0], []):
            argv = prefix + path + extra
            if name == 'prerequisite_command' and path == ['mark-done']:
                argv = ['manager', 'mark-done']
            if name == 'manual_job' and path == ['create']:
                argv += ['--mode', 'manual']
            if name == 'job_manager':
                argv = ['manager', '--store', '/missing/jobs', '--incarnation', 'refusal-test', '--authority-uuid', '0' * 32] + path
            result.append(dict(module=name, argv=argv))
    result.append(dict(module='attempt_diagnostics', argv=['attempt-diagnostics']))
    return result


INVENTORY = Path(__file__).resolve().parents[1] / 'fixtures' / 'command-entry-points.json'


def refusal(message='expected refusal'):
    from baton_v12.contracts import ContractRefusal
    return ContractRefusal('refused', 'precondition', message)


class CommandAssertions:
    def invoke(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stack_command.cli(argv)
        return code, out.getvalue(), err.getvalue()

    def refused(self, result, contains=None):
        code, out, err = result
        self.assertNotEqual(code, 0, result)
        self.assertEqual(out, '', result)
        self.assertEqual(len(err.splitlines()), 1, result)
        self.assertTrue(err.startswith('refused: '), result)
        self.assertNotIn('Traceback', err)
        self.assertNotIn('Failed to execute script', err)
        if contains:
            self.assertIn(contains, err)


class InstalledErrors(CommandAssertions, unittest.TestCase):
    def test_inventory_matches_all_parser_leaves_and_installed_top_level_commands(self):
        entries = json.loads(INVENTORY.read_text())
        self.assertEqual(entries, inventory())
        self.assertEqual({one['argv'][0] for one in entries} | {'identity'}, set(stack_command.COMMANDS))
        spec = Path(__file__).resolve().parents[2] / 'packaging' / 'stack.spec'
        self.assertIn('stack_command.py', spec.read_text())
        # No independent wheel-installed console entry can evade the boundary.
        import tomllib
        project = tomllib.loads((spec.parent.parent / 'pyproject.toml').read_text())['project']
        self.assertFalse(project.get('scripts'))
        # Adding an independent delegated command parser requires inventory
        # coverage, even when stack_command's top-level names stay unchanged.
        import ast
        for module in ('stack_command', 'job_manager', 'work_command'):
            tree = ast.parse((spec.parent.parent / 'tools' / (module + '.py')).read_text())
            delegated = {node.func.value.id for node in ast.walk(tree)
                         if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                         and node.func.attr == 'main' and isinstance(node.func.value, ast.Name)}
            self.assertLessEqual(delegated, set(MODULES) | {'attempt_diagnostics'})

    def test_unexpected_fault_is_bounded_and_debug_is_explicit(self):
        for debug in (False, True):
            with self.subTest(debug=debug), mock.patch.dict(stack_command.COMMANDS, {'identity': mock.Mock(side_effect=RuntimeError('broken\n' + 'x' * 5000))}):
                code, out, err = self.invoke((['--debug'] if debug else []) + ['identity'])
            self.assertEqual(code, 1)
            self.assertEqual(out, '')
            self.assertTrue(err.startswith('error: RuntimeError: broken\\n'))
            if debug:
                self.assertIn('Traceback (most recent call last)', err)
            else:
                self.assertEqual(len(err.splitlines()), 1)
                self.assertLessEqual(len(err.rstrip('\n')), command_errors.MAX_DIAGNOSTIC)
            self.assertFalse(command_errors.active())

    def test_expected_exceptions_and_string_exits_are_one_line_even_with_debug(self):
        from tools import instance
        for error in (refusal('first\nsecond\r\x1b[31m'), OSError('missing file'), ValueError('invalid JSON'),
                      instance.InstanceRefusal('bad instance'), SystemExit('missing operations')):
            with self.subTest(error=type(error).__name__), mock.patch.dict(stack_command.COMMANDS, {'identity': mock.Mock(side_effect=error)}):
                self.refused(self.invoke(['--debug', 'identity']))
        # Library dispatch remains exception-based.
        with mock.patch.dict(stack_command.COMMANDS, {'identity': mock.Mock(side_effect=refusal())}):
            with self.assertRaises(type(refusal())):
                stack_command.main(['identity'])

    def test_success_replay_help_and_numeric_exit_codes_survive(self):
        for code in (0, 1, 2, 7, None):
            for exception in (False, True):
                handler = mock.Mock(side_effect=SystemExit(code)) if exception else mock.Mock(return_value=code)
                with mock.patch.dict(stack_command.COMMANDS, {'identity': handler}):
                    self.assertEqual(self.invoke(['identity']), (code, '', ''))
        for argv in ([], ['--help'], ['--version'], ['manager', '--help'], ['manager', 'thread', '--help']):
            code, out, err = self.invoke(argv)
            self.assertEqual(code, 0, (argv, err))
            self.assertTrue(out)
            self.assertEqual(err, '')

    def test_existing_caught_refusals_move_to_stderr(self):
        from tools import instance
        cases = [
            (['bootstrap', '--inputs', '/missing/refusal-input'], None),
            (['repository'], None),
            (['view', '--status', '/missing/status', '--artifact', 'x'], None),
            (['manager', 'drain-status', '--instance', '/missing/instance'], None),
            (['writer-preflight', '--configuration', '/missing/config'], None),
            (['attempt-diagnostics', '/missing/status'], None),
            (['manager', 'credential-recovery-withdraw', '--control', '/missing/control', '--attempt', 'a', '--receipt', 'r', '--decision', 'd'], None),
        ]
        for argv, _ in cases:
            with self.subTest(argv=argv):
                self.refused(self.invoke(argv))
        with mock.patch.object(instance, 'read', side_effect=instance.InstanceRefusal('first\nsecond')):
            self.refused(self.invoke(['status', '--instance', '/missing/instance']))

    def test_unknown_command(self):
        self.refused(self.invoke(['not-a-command']))

    def test_source_and_frozen_script_exit_without_bootloader_exception(self):
        # The spec uses this exact script. Execute it as __main__ with the
        # frozen markers; an unhandled error would escape runpy to the launcher.
        script = """
import runpy, sys
from unittest import mock
from tools import job_manager
from baton_v12.contracts import ContractRefusal
sys.frozen = True
sys._MEIPASS = '/unused/frozen-resources'
sys.argv = ['baton-v12-stack', 'manager', 'settle-stopped']
with mock.patch.object(job_manager, 'main', side_effect=ContractRefusal('refused', 'precondition', 'held manager lock')):
    runpy.run_module('tools.stack_command', run_name='__main__')
"""
        done = subprocess.run([sys.executable, '-B', '-c', script], capture_output=True, text=True, timeout=30)
        self.refused((done.returncode, done.stdout, done.stderr), 'held manager lock')

    def test_start_phase_and_settle_attempt_dispatch_after_parsing(self):
        from tests.tools import test_owner_phase_start as fixtures
        from tools import owner_phase_start, owner_settlement
        fixture = fixtures.OwnerPhaseStart()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        for verb, module, function, extra in (
            ('start-phase', owner_phase_start, 'start', []),
            ('settle-attempt', owner_settlement, 'settle', ['--attempt', 'attempt-a'])):
            argv = ['manager', verb, '--instance', fixture.places['instance'], '--job', 'job-a', '--phase', 'implementation', '--operation', 'stable-operation', *extra]
            with self.subTest(verb=verb), mock.patch.object(module, function, side_effect=refusal('precondition held')) as owner:
                self.refused(self.invoke(argv), 'precondition held')
                owner.assert_called_once()
                self.assertEqual(owner.call_args.args[0], fixture.places['instance'])
            with mock.patch.object(module, function, return_value={'replay': True}) as owner:
                for _ in range(2):
                    code, out, err = self.invoke(argv)
                    self.assertEqual((code, json.loads(out), err), (0, {'replay': True}, ''))
                self.assertEqual(owner.call_count, 2)

    def test_start_phase_and_settle_attempt_missing_instance_refused_before_dispatch(self):
        import tempfile
        from tools import owner_phase_start, owner_settlement
        with tempfile.TemporaryDirectory(prefix='missing-owner-instance-') as directory:
            selector = str(Path(directory, 'missing-instance.json'))
            for verb, module, function, extra in (
                ('start-phase', owner_phase_start, 'start', []),
                ('settle-attempt', owner_settlement, 'settle', ['--attempt', 'attempt-a'])):
                argv = ['manager', verb, '--instance', selector, '--job', 'job-a', '--phase', 'implementation', '--operation', 'stable-operation', *extra]
                with self.subTest(verb=verb), mock.patch.object(module, function) as owner:
                    self.refused(self.invoke(argv), 'there is no instance at ' + selector)
                    owner.assert_not_called()


class RealOwnerRefusals(CommandAssertions, unittest.TestCase):
    # Fixture composition, not inheritance: only these selected scenarios run.
    def fixture(self, case):
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def test_settle_stopped_held_lock_then_success_and_replay(self):
        from tests.tools import test_stopped_settlement_command as fixtures
        from baton_v12.worker_manager import workspaces
        from tools import job_manager
        fixture = self.fixture(fixtures.InstalledSettlement('test_packaged_manager_dispatch_reads_status'))
        request = fixture.preview()['request']
        path = Path(fixture.root, 'command-refusal-request.json')
        path.write_text(json.dumps(request))
        argv = ['manager', 'settle-stopped', '--instance', fixture.places['instance'], '--document', str(path)]
        guard = workspaces.hold_manager_instance(fixture.control, fixture.storage)
        try:
            # A separate process must contend with the real flock, not borrow
            # the same-process guard. It reaches no engine before refusing.
            done = subprocess.run([sys.executable, '-B', '-m', 'tools.stack_command', *argv], capture_output=True, text=True, timeout=30)
            self.refused((done.returncode, done.stdout, done.stderr), 'manager')
        finally:
            guard.release()
        with mock.patch.object(job_manager, '_utc_clock', return_value=lambda: fixtures.fixtures.NOW):
            first = self.invoke(argv)
            replay = self.invoke(argv)
        self.assertEqual(first, replay)
        self.assertEqual(first[0], 0, first)
        self.assertEqual(first[2], '')
        self.assertEqual(json.loads(first[1])['settlement']['state'], 'settled')

    def test_thread_answer_unescalated_request_changes_nothing(self):
        from tests.tools import test_job_main_thread as fixtures
        fixture = self.fixture(fixtures.MainConversation('test_case_1_legacy_main_and_stable_identity'))
        held = fixture.yielded()
        places = fixture.install_stopped()
        argv = ['manager', 'thread', 'answer', '--instance', places['instance'], '--job', 'job-a',
                '--request', held['message']['message_id'], '--phase', 'job-a/implementation',
                '--checkpoint', held['checkpoint_id'], '--body', 'owner answer']
        done = subprocess.run([sys.executable, '-B', '-m', 'tools.stack_command', *argv], capture_output=True, text=True, timeout=30)
        self.refused((done.returncode, done.stdout, done.stderr), 'escalat')
        from baton_v12.job_manager import JobStore, main_thread
        with JobStore.open_readonly(places['job_store'], authority_uuid=fixture.AUTHORITY, incarnation='assert', clock=fixture.clock) as jobs:
            self.assertIsNone(main_thread.decision_of(jobs, 'job-a', held['message']['message_id']))


# Each inventoried leaf has an independently accounted test id. Invalid operands
# exercise its actual parser without opening stores or running engine effects.
def parser_case(entry):
    def test(self):
        self.refused(self.invoke(entry['argv'] + ['--not-a-baton-option']))
    return test


def contract_case(name):
    def test(self):
        with mock.patch.dict(stack_command.COMMANDS, {name: mock.Mock(side_effect=refusal('held precondition'))}):
            self.refused(self.invoke([name]), 'held precondition')
    return test


class EntryPoints(CommandAssertions, unittest.TestCase):
    pass


for index, entry in enumerate(json.loads(INVENTORY.read_text())):
    name = re.sub('[^a-z0-9]+', '_', '_'.join(entry['argv']))
    setattr(EntryPoints, f'test_parser_{index:03d}_{name}', parser_case(entry))
for name in stack_command.COMMANDS:
    setattr(EntryPoints, 'test_contract_' + name.replace('-', '_'), contract_case(name))
