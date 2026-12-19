"""035: one idempotency operand, `--request-id`, on every owner/operator command.

No instance, store or build: parser trees, the installed router and the
cross-runtime spelling are exercised directly.
"""
import argparse
import contextlib
import importlib
import io
import json
import os
import unittest
from unittest import mock

from tools import cli_renames, command_errors, stack_command
from tests.tools import test_cli_help as help_tests
from tests.tools import test_command_refusals as parsers

RETIRED = command_errors.RETIRED_REQUEST_OPERANDS


def leaves():
    for name in parsers.MODULES:
        for path, child, ancestors in help_tests.trees(help_tests.capture(importlib.import_module('tools.' + name))):
            if not any(isinstance(action, argparse._SubParsersAction) for action in child._actions):
                yield name, path, [action for owner in (*ancestors, child) for action in owner._actions]


class OneOperand(unittest.TestCase):
    def invoke(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stack_command.cli(argv)
        return code, out.getvalue(), err.getvalue()

    def test_every_leaf_offers_only_request_id_with_one_help_text(self):
        offered = 0
        for name, path, actions in leaves():
            with self.subTest(module=name, path=path):
                for action in actions:
                    if command_errors.REQUEST_ID in action.option_strings:
                        offered += 1
                        self.assertEqual(action.help, command_errors.REQUEST_ID_HELP)
                    for old in set(action.option_strings) & set(RETIRED):
                        if old == '--request' and name == 'job_thread':
                            # `run thread answer --request` names the phase
                            # request answered; it is not a retry identity.
                            self.assertIn('not a retry identity', action.help)
                            continue
                        self.assertEqual(action.help, argparse.SUPPRESS, (old, action.help))
        self.assertGreater(offered, 30)

    def test_help_says_what_the_id_is(self):
        code, out, err = self.invoke(['scheduler', 'drain', '--help'])
        self.assertEqual(code, 0, err)
        said = ' '.join(out.split())
        self.assertIn('--request-id ID', said)
        self.assertIn('a fresh UUID you generate; the same id with the same arguments replays the original result; '
                      'the same id with different arguments refuses', said)
        for old in RETIRED:
            self.assertNotIn(old + ' ', said)

    def test_a_former_operand_refuses_naming_request_id(self):
        cases = [
            (['scheduler', 'drain', '--instance', '/missing/i.json', '--operation-id', 'r-1', '--reason', 'why'], '--operation-id'),
            (['job', 'mark-done', '0AB', '--instance', '/missing/i.json', '--request', 'r-1', '--reason', 'why'], '--request'),
            (['run', 'start-phase', 'job-a', '--instance', '/missing/i.json', '--phase', 'review', '--operation', 'r-1'], '--operation'),
            (['catalog', 'register-team', '--instance', '/missing/i.json', '--team', 't', '--name', 'n', '--operation-id', 'r-1'], '--operation-id'),
        ]
        for argv, old in cases:
            with self.subTest(argv=argv):
                code, out, err = self.invoke(argv)
                self.assertNotEqual(code, 0)
                self.assertEqual(out, '')
                self.assertIn('`' + old + '` is now `--request-id`; use `--request-id r-1`', err)

    def test_an_old_line_refuses_with_its_whole_new_line(self):
        code, out, err = self.invoke(['manager', 'drain-admissions', '--instance', '/missing/i.json',
                                      '--operation-id', 'r-1', '--reason', 'why'])
        self.assertNotEqual(code, 0)
        self.assertIn('use `baton-v12-stack scheduler drain --instance=' + os.path.realpath('/missing/i.json') + ' --request-id r-1 --reason why`', err)

    def test_thread_answer_keeps_its_request_operand(self):
        self.assertEqual(cli_renames.request_spelling(['run', 'thread', 'answer', 'R', '--request', 'q-1']),
                         ['run', 'thread', 'answer', 'R', '--request', 'q-1'])
        self.assertEqual(cli_renames.request_spelling(['job', 'mark-done', 'J', '--request=q-1']),
                         ['job', 'mark-done', 'J', '--request-id=q-1'])


class EachRuntimeItsOwnSpelling(unittest.TestCase):
    OLD = ['manager', 'drain-admissions', '--instance', 'I', '--operation-id', 'r-1', '--reason', 'why']

    def test_spelling_levels(self):
        self.assertEqual(cli_renames.SPELLING, 3)
        self.assertEqual(cli_renames.spoken_by({}, self.OLD), self.OLD)
        self.assertEqual(cli_renames.spoken_by({'cli_spelling': 2}, self.OLD),
                         ['scheduler', 'drain', '--instance', 'I', '--operation-id', 'r-1', '--reason', 'why'])
        self.assertEqual(cli_renames.spoken_by({'cli_spelling': 3}, self.OLD),
                         ['scheduler', 'drain', '--instance', 'I', '--request-id', 'r-1', '--reason', 'why'])
        answer = ['manager', 'thread', 'answer', '--job', 'R', '--request', 'q-1']
        self.assertNotIn('--request-id', cli_renames.spoken_by({'cli_spelling': 3}, answer))

    def test_this_runtime_reports_spelling_3(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            stack_command.main(['identity'])
        self.assertEqual(json.loads(out.getvalue())['cli_spelling'], 3)


class OneReceiptField(unittest.TestCase):
    def printed(self, receipt, argv):
        def act(operands):
            print(json.dumps(receipt))
            return 0
        out = io.StringIO()
        with mock.patch.dict(stack_command.COMMANDS, {'job': act}), contextlib.redirect_stdout(out):
            self.assertEqual(stack_command.main(argv), 0)
        return json.loads(out.getvalue())

    def test_the_callers_id_is_shown_as_request_id(self):
        shown = self.printed({'operation_id': 'r-1', 'replayed': True}, ['job', 'mark-done', 'J', '--request-id', 'r-1'])
        self.assertEqual(shown, {'request_id': 'r-1', 'replayed': True})

    def test_a_derived_or_absent_id_is_shown_as_recorded(self):
        self.assertEqual(self.printed({'operation_id': 'r-1:close'}, ['job', 'close', 'J', '--request-id', 'r-1']),
                         {'operation_id': 'r-1:close'})
        self.assertEqual(self.printed({'operation_id': 'r-1'}, ['job', 'status', 'J']), {'operation_id': 'r-1'})


if __name__ == '__main__':
    unittest.main()
