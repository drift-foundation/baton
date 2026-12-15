"""Installed help follows real dispatch and parser trees; no instance or build."""
import argparse
import ast
import contextlib
import importlib
import inspect
import io
import re
from pathlib import Path
import subprocess
import sys
import textwrap
import unittest
from unittest import mock

from tools import stack_command
from tests.tools import test_command_refusals as parsers


def capture(module):
    held = []

    def stop(parser, *args, **kwargs):
        held.append(parser)
        raise parsers.Captured

    with mock.patch.object(argparse.ArgumentParser, 'parse_known_args', stop):
        try:
            module.main([])
        except parsers.Captured:
            pass
    if len(held) != 1:
        raise AssertionError((module.__name__, held))
    return held[0]


def early_verbs(module):
    """Read argv[0] dispatch tests, including imported COMMANDS collections.

    Deliberately independent of the help maps: adding a branch/table entry to
    the dispatcher must change the expected set even if help is untouched.
    Unknown dispatch expressions fail closed instead of silently disappearing.
    """
    tree = ast.parse(textwrap.dedent(inspect.getsource(module.main)))
    imported = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == 'tools':
            imported.update({alias.asname or alias.name: importlib.import_module('tools.' + alias.name) for alias in node.names})
    found = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare) or ast.unparse(node.left) != 'argv[0]':
            continue
        for op, value in zip(node.ops, node.comparators):
            if isinstance(value, ast.Attribute) and isinstance(value.value, ast.Name):
                values = getattr(imported[value.value.id], value.attr)
            else:
                values = ast.literal_eval(value)
            if isinstance(op, ast.Eq):
                values = [values]
            elif not isinstance(op, ast.In):
                raise AssertionError(ast.unparse(node))
            found.update(values)
    return {verb for verb in found if not verb.startswith('-')}


def trees(parser, path=(), ancestors=()):
    """All parser nodes, including nested verbs and aliases, with inherited options."""
    yield path, parser, ancestors
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, child in action.choices.items():
                yield from trees(child, (*path, name), (*ancestors, parser))


def verbs(parser):
    found = set()
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            found.update(action.choices)
        elif not action.option_strings and action.choices:
            found.update(action.choices)
    return found


class InstalledHelp(unittest.TestCase):
    def help(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stack_command.cli([*argv, '--help'])
        self.assertEqual(code, 0, (argv, err.getvalue()))
        self.assertEqual(err.getvalue(), '', argv)
        return out.getvalue()

    def assert_purpose(self, text, verb):
        self.assertRegex(text, r'(?m)^[ \t]*' + re.escape(verb) + r'(?:[ \t]+\([^\n]+\))?(?:[ \t]{2,}|\n[ \t]{20,})\S', verb)

    def test_every_dispatched_verb_has_a_parent_purpose(self):
        top = self.help([])
        for verb in stack_command.COMMANDS:
            with self.subTest(family='stack', verb=verb):
                self.assert_purpose(top, verb)
        # 01L S6b: `work`, `disposition` and `record` verbs are `job` verbs,
        # checked with the other table nouns below.
        families = {('manager',): 'job_manager', ('pool',): 'pool',
                    ('catalog',): 'project_catalog', ('attempt', 'logs'): 'attempt_logs_command'}
        for family, name in families.items():
            module = importlib.import_module('tools.' + name)
            parser = capture(module)
            expected = verbs(parser) | set(getattr(module, "VERBS", {}))
            if family in (('manager',), ('work',)):
                expected |= early_verbs(module)
            from tools import cli_renames
            expected -= cli_renames.moved(family[0])
            for verb in expected:
                with self.subTest(family=family, verb=verb):
                    self.assert_purpose(self.help(list(family)), verb)
        # 01L S6a: every verb of every new noun has a purpose in that noun's help.
        from tools import cli_renames
        for noun, table in cli_renames.nouns().items():
            for verb in table:
                with self.subTest(noun=noun, verb=verb):
                    self.assert_purpose(self.help([noun]), verb)
                    if ' ' in verb:
                        self.assert_purpose(self.help([noun, verb.split(' ')[0]]), verb.split(' ', 1)[1])
        # These families share stack's parser; their children are actual parsers.
        stack = capture(importlib.import_module('tools.stack'))
        for path, parser, ancestors in trees(stack):
            if path and path[0] in ('run-store', 'authority-store'):
                for verb in verbs(parser):
                    with self.subTest(path=path, verb=verb):
                        self.assert_purpose(self.help(['admin', *path]), verb)
        for prefix, name in ((['run', 'thread'], 'job_thread'),):
            for path, parser, ancestors in trees(capture(importlib.import_module('tools.' + name))):
                if name == 'prerequisite_command' and path != ('prerequisite',):
                    continue
                for verb in verbs(parser):
                    self.assert_purpose(self.help(prefix + list(path)), verb)

    def test_all_parser_operands_are_visible_in_installed_leaf_help(self):
        from tools import cli_renames
        for name, (prefix, extra) in parsers.MODULES.items():
            parser = capture(importlib.import_module('tools.' + name))
            for path, child, ancestors in trees(parser):
                if any(isinstance(action, argparse._SubParsersAction) for action in child._actions):
                    continue
                selected = prefix + list(path)
                if name == 'stack' and path and path[0] in ('run-store', 'authority-store'):
                    selected = ['admin', *path]
                if name == 'job_manager':
                    selected = ['manager', '--store', '/unused/jobs', '--incarnation', 'help', '--authority-uuid', '0' * 32, *path]
                if name == 'prerequisite_command' and path == ('mark-done',):
                    selected = ['manager', 'mark-done']
                # Positional command choices share a single parser.
                commands = next((a.choices for a in child._actions if not a.option_strings and a.choices), None)
                variants = [selected + [verb] for verb in commands] if commands else [selected]
                # A moved verb is checked against its new owner's parser below.
                variants = [argv for argv in variants if cli_renames.match(argv) is None]
                for argv in variants:
                    with self.subTest(module=name, argv=argv):
                        help_text = self.help(argv)
                        for owner in (*ancestors, child):
                            for action in owner._actions:
                                for option in action.option_strings:
                                    self.assertIn(option, help_text, (argv, option))
                                if not action.option_strings and not isinstance(action, argparse._SubParsersAction):
                                    self.assertIn(action.metavar or action.dest if not action.choices else str(next(iter(action.choices))), help_text)

    def test_renamed_leaves_show_their_owning_parser_operands(self):
        """01L S6a: each new spelling's help shows every operand its handler parses."""
        from tools import cli_renames
        for row in cli_renames.RENAMES:
            parser = parsers.handler_parser(row)
            if parser is None:      # a document reader with no argparse tree (attempt diagnostics)
                self.assertIn('usage: ' + cli_renames.spelled(row.new), self.help(list(row.new)))
                continue
            for path, child, ancestors in trees(parser):
                if any(isinstance(action, argparse._SubParsersAction) for action in child._actions):
                    continue
                argv = list(row.new) + list(path)
                with self.subTest(argv=argv):
                    help_text = self.help(argv)
                    for owner in (*ancestors, child):
                        for action in owner._actions:
                            for option in action.option_strings:
                                self.assertIn(option, help_text, (argv, option))

    def test_option_selected_forms_show_both_parsers(self):
        from tools import owner_phase_start, manual_job, job_manager
        manual = capture(manual_job)
        ordinary = capture(job_manager)
        nodes = {path: parser for path, parser, _ in trees(manual)}
        ordinary_create = next(parser for path, parser, _ in trees(ordinary) if path == ('create',))
        cases = [('start-phase', [capture(owner_phase_start), nodes[('start-phase',)]], ['--operation', 'op']),
                 ('create', [ordinary_create, nodes[('create',)]], ['--mode', 'manual'])]
        for verb, forms, selector in cases:
            for selection in ([], selector, [selector[0] + '=' + selector[1]]):
                with self.subTest(verb=verb, selection=selection):
                    # S6b: ordinary and MANUAL creation are `job create --schedule`.
                    from tools import job_command
                    text = self.help(['job', 'create', *selection] if verb == 'create' else ['run', verb, *selection])
                    hidden = job_command._SUPPLIED[('job', 'create')] if verb == 'create' else {'--job'}
                    for parser in forms:
                        for action in parser._actions:
                            for option in action.option_strings:
                                if option not in hidden:
                                    self.assertIn(option, text)

    def test_every_top_level_command_answers_help_without_an_instance(self):
        for verb in stack_command.COMMANDS:
            with self.subTest(verb=verb):
                result = subprocess.run([sys.executable, '-B', '-m', 'tools.stack_command', verb, '--help'],
                                        cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, (verb, result.stderr))
                self.assertTrue(result.stdout.strip(), verb)
                self.assertEqual(result.stderr, '', verb)

    def test_document_readers_and_thread_help(self):
        from tools import attempt_diagnostics
        stream = io.StringIO()
        self.assertEqual(attempt_diagnostics.main(['--help'], stream=stream), 0)
        self.assertIn('<status-document.json>', stream.getvalue())
        self.assertIn('no operands', self.help(['identity']))
        text = self.help(['run', 'thread', 'read'])
        self.assertIn('while services run or are stopped', text)
        self.assertNotIn('with services stopped', text)

    def test_drift_guard_rejects_an_undocumented_dispatch(self):
        from tools import work_command, job_manager, admission_control
        self.assertIn('open-thread', early_verbs(work_command))
        self.assertIn('label-work', verbs(capture(work_command)))
        with mock.patch.object(admission_control, 'COMMANDS', (*admission_control.COMMANDS, 'undocumented-fixture-verb')):
            self.assertIn('undocumented-fixture-verb', early_verbs(job_manager))
            with self.assertRaises(AssertionError):
                self.assert_purpose(self.help(['manager']), 'undocumented-fixture-verb')
        with mock.patch.dict(stack_command.COMMANDS, {'undocumented-fixture-verb': lambda argv: 0}):
            with self.assertRaises(AssertionError):
                self.assert_purpose(self.help([]), 'undocumented-fixture-verb')
