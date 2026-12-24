"""Installed CLI error contract. Real parsers and isolated stores; no live services."""
import contextlib
import io
import re
import shlex
import subprocess
import sys
import unittest

import argparse
import importlib
import json
import os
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
 'project_catalog': (['catalog'], []), 'attempt_logs_command': (['attempt', 'logs'], []),
 'job_viewer': (['view'], []), 'writer_preflight': (['admin', 'writer-preflight'], []),
 'owner_phase_start': (['manager','start-phase'], ['--request-id','fixture']),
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
 'design_approval_command': (['run'], []),
 'recover_answered': (['manager','recover-answered'], []),
 'job_integration_command': (['manager'], []), 'credential_recovery': (['manager'], []), 'credential_sweep': (['manager'], []),
 'review_uncertainty': (['manager'], []), 'stopped_settlement': (['manager'], []),
 'job_cancellation': (['manager'], []), 'recovery_decision': (['manager'], []),
 'publication_decision': (['manager'], []),
 'account_command': (['account'], []),
 'template_command': (['template'], []),
 'mail_command': (['mail'], []),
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


def installed(argv):
    """01L S6b: an old argv in its current installed spelling, J looked up from
    the `--instance` it names (for callers that still compose old argv)."""
    from tools import cli_renames
    found = cli_renames.match(list(argv), lookup=cli_renames._job_of_run)
    return found[1] if found else list(argv)


def _captured(call):
    parsers = []
    def capture(parser, *args, **kw):
        parsers.append(parser)
        raise Captured
    with mock.patch.object(argparse.ArgumentParser, 'parse_known_args', capture), \
            contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        try:
            call()
        except Captured:
            pass
    return parsers


def handler_parser(row):
    """The parser that serves one renamed spelling, or None (no argparse).

    A handler that keeps its verb as a subcommand is descended into, so the
    tree starts at the new leaf rather than at the owning module's root."""
    from tools import cli_renames
    if row.new[0] in ('job', 'run'):
        from tools import job_command
        return job_command.owning_parser(row)
    parsers = _captured(lambda: cli_renames.call(row, []))
    if not parsers:
        return None
    parser = parsers[0]
    verb = dict(row.extra).get('verb') or dict(row.extra).get('command')
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction) and verb in action.choices:
            return action.choices[verb]
    return parser


def inventory():
    """Every installed leaf, in its CURRENT spelling (01L S6a: an old spelling
    is never an entry point; tools/cli_renames.py translates it)."""
    from tools import cli_renames
    result = []
    for name, (prefix, extra) in MODULES.items():
        parsers = _captured(lambda: importlib.import_module('tools.' + name).main([]))
        assert len(parsers) == 1, (name, parsers)
        for path in leaves(parsers[0], []):
            argv = prefix + path + extra
            if name == 'prerequisite_command' and path == ['mark-done']:
                argv = ['manager', 'mark-done']
            if name == 'manual_job' and path == ['create']:
                argv += ['--mode', 'manual']
            if name == 'job_manager':
                argv = ['manager', '--store', '/missing/jobs', '--incarnation', 'refusal-test', '--authority-uuid', '0' * 32] + path
            if name == 'stack' and path[0] in ('run-store', 'authority-store'):
                argv = ['admin'] + path
            moved = cli_renames.match(argv)
            if moved and moved[0].new[0] in ('job', 'run'):
                # A Job verb's leaf is its new words; J and the owning
                # parser's operands are supplied per invocation.
                argv = list(moved[0].new) + (extra + (['--mode', 'manual'] if '--mode' in argv else [])
                                             if moved[0].flag is None else [])
            elif moved:
                argv = moved[1]
            if argv not in [one['argv'] for one in result]:
                result.append(dict(module=name, argv=argv))
    for row in cli_renames.RENAMES:
        parser = handler_parser(row)
        module = row.handler.split(':')[0].split('.')[-1]
        paths = leaves(parser, []) if parser is not None else [[]]
        for path in paths:
            entry = dict(module=module, argv=list(row.new) + path)
            if entry['argv'] not in [one['argv'] for one in result]:
                result.append(entry)
    # `run close R`: the Run-addressed closure of a Run that belongs to no Job.
    from tools import job_command
    [parser] = _captured(lambda: job_command.run_main([]))
    result += [dict(module='job_command', argv=['run'] + path) for path in leaves(parser, [])]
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
        # The table's handlers are imported by name: the bundle carries each.
        self.assertIn('hidden += _renames.handler_modules()', spec.read_text())
        import importlib
        from tools import cli_renames
        for module in cli_renames.handler_modules():
            self.assertTrue(callable(getattr(importlib.import_module(module), 'main', None))
                            or module == 'tools.job_command', module)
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
        for argv in ([], ['--help'], ['--version'], ['manager', '--help'], ['run', 'thread', '--help']):
            code, out, err = self.invoke(argv)
            self.assertEqual(code, 0, (argv, err))
            self.assertTrue(out)
            self.assertEqual(err, '')

    def test_existing_caught_refusals_move_to_stderr(self):
        from tools import instance
        cases = [
            (['instance', 'bootstrap', '--inputs', '/missing/refusal-input'], None),
            (['instance', 'repository'], None),
            (['view', '--status', '/missing/status', '--artifact', 'x'], None),
            (['scheduler', 'drain-status', '--instance', '/missing/instance'], None),
            (['admin', 'writer-preflight', '--configuration', '/missing/config'], None),
            (['attempt', 'diagnostics', '/missing/status'], None),
            (['instance', 'prepare-stop', '--instance', '/missing/instance', '--request-id', 'op'], None),
            (['pool', 'close-worker', 'impl-a', '--instance', '/missing/instance', '--request-id', 'op'], None),
            (['account', 'list', '--instance', '/missing/instance'], None),
            (['account', 'add', 'claude-a', '--instance', '/missing/instance', '--request-id', 'op'], None),
            (['manager', 'credential-recovery-withdraw', '--control', '/missing/control', '--attempt', 'a', '--receipt', 'r', '--decision', 'd'], None),
        ]
        for argv, _ in cases:
            with self.subTest(argv=argv):
                self.refused(self.invoke(argv))
        with mock.patch.object(instance, 'read', side_effect=instance.InstanceRefusal('first\nsecond')):
            self.refused(self.invoke(['status', '--instance', '/missing/instance']))

    def test_unknown_command(self):
        self.refused(self.invoke(['not-a-command']))
        self.refused(self.invoke(['scheduler', 'not-a-verb']), 'serves drain, drain-status, resume, serve')

    def test_01L_S6c_settlement_document_verbs_take_exactly_one_of_r_or_document(self):
        run = '11111111-1111-4111-8111-111111111111'
        for verb in ('settle-stopped', 'settlement-status'):
            with self.subTest(verb=verb):
                said = 'baton-v12-stack run ' + verb
                self.refused(self.invoke(['run', verb, '--instance', '/missing/i.json']),
                             '`' + said + '` takes exactly one of R (the Run) or --document (the retained settlement request), '
                             'and was given neither: use `' + said + ' R --instance <instance.json> ...` or `'
                             + said + ' --instance <instance.json> --document <request.json>`')
                self.refused(self.invoke(['run', verb, run, '--instance', '/missing/i.json', '--document', 'request.json']),
                             '`' + said + '` takes exactly one of R (the Run) or --document (the retained settlement request), not both')

    def test_01L_S6c_fresh_attempt_keeps_every_operand_under_run_fresh_attempt(self):
        """`manager fresh-attempt` is not `job replace-run`: its caller-chosen
        identities, --project and --source-commit and its store triple all
        carry to `run fresh-attempt R`, R being the prior Run."""
        run = '11111111-1111-4111-8111-111111111111'
        operands = ['--control', 'c', '--authority', 'a', '--instance', '/st', '--route', 'r', '--job-id', 'n',
                    '--work-id', 'W7', '--submission-id', 's', '--project', 'P', '--source-commit', 'f' * 40]
        # 05A: the suggestion spells the renamed flags as the new leaf takes them.
        shown = ' '.join(operands).replace('--job-id', '--run-id').replace('--work-id', '--job')
        # Job 078: the dispatcher hands the rename lookup the resolved selector (`--instance=<real path>`).
        shown = shown.replace('--instance /st', '--instance=' + os.path.realpath('/st'))
        self.refused(self.invoke(['manager', '--store', '/s', '--incarnation', 'i', '--authority-uuid', 'u',
                                  'fresh-attempt', '--prior-job', run, *operands]),
                     'is now `run fresh-attempt R`; use `baton-v12-stack run fresh-attempt ' + run
                     + ' --store /s --incarnation i --authority-uuid u ' + shown + '`')
        # The former flags on the new leaf refuse, naming the new spelling.
        self.refused(self.invoke(['run', 'fresh-attempt', run, '--work-id', 'W7']),
                     'renamed: `--work-id` on `run fresh-attempt` is now `--job`; use `--job W7`')
        self.refused(self.invoke(['job', 'create', '--job-id=n']), 'renamed: `--job-id` on `job create` is now `--run-id`; use `--run-id n`')
        self.refused(self.invoke(['view', '--job', 'R']), 'renamed: `--job` on `view` is now `--run`; use `--run R`')

    def test_every_old_spelling_is_refused_naming_the_exact_new_one(self):
        """01L S6a, owner 2026-12-15: no aliases and no dead ends."""
        from tools import cli_renames
        run = '11111111-1111-4111-8111-111111111111'
        for row in cli_renames.RENAMES:
            if not row.old:
                continue  # 059: a new verb (`job finish`) has no old spelling to refuse.
            common = ['--instance', '/missing/i.json', '--request-id', 'op-1']
            job_valued = row.flag == '--work' or row.slot == 'work' or row.old in cli_renames.JOB_VALUED
            old = list(row.old) + ([row.flag, '0AB' if job_valued else run] if row.flag else []) + common
            # S6b: J follows the verb; an old --job R is never reused as J (the
            # instance is missing, so the refusal names the Job of that Run).
            # A Run-acting verb keeps naming that Run as `--run R` (J alone is
            # J's current Run); `job close` closes the whole Job.
            # S6c: a Run verb takes that R first.
            if row.flag is None:
                item = []
            elif job_valued:
                item = ['0AB']
            elif row.slot in ('R', 'R?'):
                item = [run]
            else:
                item = ['<Job-of-Run-' + run + '>'] + (['--run', run] if row.slot == 'run' else [])
            adds = [word for before, after in row.say if before == '+' for word in after]
            # Job 078: the dispatcher hands every consumer (the rename lookup too) `--instance=<real path>`.
            new = list(row.new) + item + ['--instance=' + os.path.realpath('/missing/i.json'), *common[2:]] + adds
            if row.old == ('manager', 'close-job'):
                # A Job-owned Run closes with its Job: `job close J`'s own operands, not the old ones.
                new = ['job', 'close', '<J>', '--instance', '/missing/i.json', '--participant', '<owner-participant>',
                       '--request-id', '<new-uuid>', '--outcome', '<outcome>', '--rationale', '<text>']
            with self.subTest(old=row.old):
                self.refused(self.invoke(old), 'use `' + cli_renames.spelled(new) + '`')
                code, out, err = self.invoke(old + ['--help'])
                self.assertEqual(code, 2, (row.old, out, err))
                self.assertIn('is now `' + ' '.join(row.new) + cli_renames._item(row) + '`', err)
                code, out, err = self.invoke(list(row.new) + ['--help'])
                self.assertEqual((code, err), (0, ''), row.new)
        # Operands keep their order, and a verb after the manager's store
        # triple is found where it stands.
        self.refused(self.invoke(['manager', '--store', '/s', '--incarnation', 'i', '--authority-uuid', 'u',
                                  'serve', '--control', 'c', '--operations', 'm:f']),
                     'use `baton-v12-stack scheduler serve --store /s --incarnation i --authority-uuid u '
                     '--control c --operations m:f`')
        self.refused(self.invoke(['logs', '--logs', '/l', '--attempt', 'a', 'read', '--stream', 'provider.stderr']),
                     'use `baton-v12-stack attempt logs --logs /l --attempt a read --stream provider.stderr`')
        self.refused(self.invoke(['--debug', 'job-store', '--instance', '/i.json', 'convert', '--settled-status', 's']),
                     'use `baton-v12-stack admin run-store --instance=/i.json convert --settled-status s`')
        # The module boundary refuses too, not only the installed router.
        from tools import job_manager
        with self.assertRaises(command_errors.CommandRefusal) as raised:
            job_manager.main(['prepare-stop', '--instance', '/missing/i.json'])
        self.assertIn('instance prepare-stop', str(raised.exception))

    def test_an_old_run_operand_keeps_naming_that_run(self):
        """Release 31 review: J alone acts on J's CURRENT Run, so a rewrite of
        an old `--job R` names R as `--run R` for every Run-acting verb."""
        from tools import cli_renames
        run, job = '20000000-0000-4000-8000-000000000009', '0000000a-W7'
        rows = [row for row in cli_renames.RENAMES if row.flag == '--job' and row.slot == 'run']
        self.assertGreaterEqual({row.old[1] for row in rows}, {'cancel-job', 'cancel-status', 'mark-done', 'take-manual-control',
                                                              'record-integration', 'decline-integration'})
        for row in rows:
            with self.subTest(old=row.old):
                old = [*row.old, '--instance', '/i.json', '--job', run]
                for lookup in (lambda rest, item: job, None):
                    found, new = cli_renames.match(old, lookup=lookup)
                    self.assertEqual(new[new.index('--run') + 1], run)
                    self.assertIn('--run ' + run, cli_renames.spelled(new))
                    self.assertNotIn('--job', new)
                self.assertEqual(cli_renames.match(old, lookup=lambda rest, item: job)[1][len(row.new)], job)
        # `job close` closes the whole Job and has no --run operand.
        found, new = cli_renames.match(['manager', 'close-job', '--instance', '/i.json', '--job', run],
                                       lookup=lambda rest, item: job)
        self.assertNotIn('--run', new)

    def test_01L_S6e_lifecycle_and_drain_verbs_are_renamed_and_served(self):
        # Owner RULINGS 2026-12-15: no lifecycle exception; nothing is held.
        from tools import cli_renames
        self.assertEqual(cli_renames.HELD, ())
        moved = {('start',): 'instance start', ('stop',): 'instance stop', ('publish',): 'instance publish',
                 ('repository',): 'instance repository', ('upgrade-runtime',): 'instance upgrade-runtime',
                 ('bootstrap',): 'instance bootstrap', ('manager', 'drain-admissions'): 'scheduler drain',
                 ('manager', 'resume-admissions'): 'scheduler resume', ('manager', 'drain-status'): 'scheduler drain-status'}
        for old, new in moved.items():
            with self.subTest(old=old):
                self.assertNotIn(old[0], stack_command.COMMANDS if len(old) == 1 else ())
                self.refused(self.invoke([*old, '--instance', '/missing/i.json']),
                             'renamed: `' + ' '.join(old) + '` is now `' + new + '`; use `baton-v12-stack ' + new
                             + ' --instance=' + os.path.realpath('/missing/i.json') + '`')
        # The new spellings reach their owners.
        code, out, err = self.invoke(['scheduler', 'drain-status', '--instance', '/missing/instance'])
        self.assertNotIn('renamed', err)
        self.refused((code, out, err), 'there is no instance at')
        for verb in ('start', 'stop', 'publish', 'repository', 'upgrade-runtime'):
            with self.subTest(verb=verb):
                code, out, err = self.invoke(['instance', verb, '--instance', '/missing/instance'])
                self.assertEqual(code, 2, err)
                self.assertNotIn('renamed', err)

    def test_help_and_map_come_from_the_one_table(self):
        from tools import cli_renames
        refusals = Path(__file__).resolve().parents[2] / 'COMMAND-REFUSALS.md'
        text = refusals.read_text()
        for line in cli_renames.map_lines():
            self.assertIn(line, text)
        for line in cli_renames.map_lines(cli_renames.HELD):
            self.assertIn(line, text)
        # S6b: the whole `work`, `disposition` and `record` families moved;
        # their bare names refuse naming where their verbs went.
        for family in ('work', 'disposition', 'record'):
            self.refused(self.invoke([family, '--help']), '`baton-v12-stack job --help`')
        code, out, err = self.invoke(['job', '--help'])
        for verb, row in cli_renames.nouns()['job'].items():
            self.assertIn(verb + '  ' + row.purpose, out)
        for family in ('manager',):
            code, out, err = self.invoke([family, '--help'])
            self.assertEqual(code, 0, err)
            for verb, said in cli_renames.moved_help(family).items():
                self.assertIn(said, out.replace('\n', ' '), (family, verb))
        code, out, err = self.invoke(['--help'])
        for old, said in cli_renames.top_level_moved().items():
            self.assertIn(old, out)
            self.assertIn(said, out)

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
sys.argv = ['baton-v12-stack', 'manager', 'status']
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
            argv = ['run', verb, 'job-a', '--instance', fixture.places['instance'], '--phase', 'implementation', '--request-id', 'stable-operation', *extra]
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
                argv = ['run', verb, 'job-a', '--instance', selector, '--phase', 'implementation', '--request-id', 'stable-operation', *extra]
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
        argv = ['run', 'settle-stopped', '--instance', fixture.places['instance'], '--document', str(path)]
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
        argv = ['run', 'thread', 'answer', 'job-a', '--instance', places['instance'],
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


class RefusalExitsReachTheOwner(unittest.TestCase):
    """R144 (owner rule 2026-12-21): EVERY place that shows a refusal prints its exit commands, through the one
    renderer (`command_errors.exit_lines` / `print_exits`, `job_observation.exit_command_text`). Asserted on the text
    the owner reads: the installed CLI's stderr, and a reporter that prints a refusal without raising it. A real
    owner's refusal (`cost_tier.check_tier`, an argv exit) and a real older owner's whole-line exits
    (`cost_tier.nomination_exits`) -- no live service."""

    INSTANCE = '/inst/instance.json'

    def unserved(self):
        """The real refusal of a tier the map does not serve: one `pool set-tier` exit (a template: <provider>)."""
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import cost_tier
        try:
            cost_tier.check_tier(3, tiers=[1, 2], instance=self.INSTANCE)
        except ContractRefusal as refusal:
            return refusal
        self.fail('tier 3 was accepted')

    def stderr_of(self, command):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = command_errors.run(command, [])
        # A ContractRefusal exits 1, a CommandRefusal keeps the parser's 2 (`command_errors.run`).
        self.assertIn(code, (1, 2))
        self.assertEqual(out.getvalue(), '')
        return err.getvalue()

    def assert_printed(self, text, error):
        """The refusal's line, then each exit's command line WHOLE (r3 reproduced none printed)."""
        from baton_v12 import exits
        held = exits.exits_of(error)
        self.assertTrue(held)
        for one in held:
            line = one['command'] if type(one['command']) is str else shlex.join(one['command'])
            self.assertIn(line, text)
        self.assertEqual(command_errors.exit_lines(error), text.splitlines()[1:])

    def test_a_refusal_relayed_from_another_owners_message_prints_the_causes_exits(self):
        """job_export.py:374-376, replace_run.py:291-292 and every handler that re-raises a caught refusal's message:
        the cause's exits travel with the chain (`exits.carried`), whatever the relaying owner's refusal type."""
        from baton_v12.contracts import ContractRefusal
        from tools import job_export, replace_run
        cause = self.unserved()
        def relayed(message):
            raise command_errors.relayed(cause, message)
        for relay in (lambda message: replace_run._refuse(message + '; nothing was replaced'),
                      job_export._refuse, relayed):
            def command(argv, relay=relay):
                try:
                    raise cause
                except ContractRefusal as refusal:
                    relay(refusal.message)
            with self.subTest(relay=relay):
                text = self.stderr_of(command)
                self.assertTrue(text.startswith('refused: --tier 3 is a tier no provider'), text)
                self.assertIn(shlex.join(cause.exits[0]['command']), text)
                self.assertIn('<provider>', text.splitlines()[-1])

    def test_a_serving_managers_recorded_refusal_keeps_its_fix_commands(self):
        """084E1 (084B2b review r1): a creation a serving manager refused is RECORDED with the refusal's exits
        (`job_manager.refusal_answer`), and the command that reads the answer back -- from the manager's own attempt
        or from a waiting client -- raises it with them (`answered_refusal`), printed whole on the CLI."""
        from types import SimpleNamespace
        from baton_v12 import exits
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import creation_requests
        from tools import job_manager
        cause = self.unserved()
        answer = job_manager.refusal_answer(cause)
        self.assertEqual(answer['exits'], cause.exits)
        self.assertEqual(json.loads(json.dumps(answer)), answer)
        self.assertNotIn('exits', job_manager.refusal_answer(refusal()))
        held = dict(job_id='run-1', request_id='creation-request-1', attempts=1, state='refused', answer=answer)
        with mock.patch.object(creation_requests, 'attempt_status', lambda *args, **kw: held):
            text = self.stderr_of(lambda argv: job_manager._requested(
                SimpleNamespace(no_wait=False, wait_seconds=1), io.StringIO(), None, {}, held))
        self.assertTrue(text.startswith('refused: the serving manager refused creation request creation-request-1: '), text)
        self.assert_printed(text, job_manager.answered_refusal(answer))
        # Review r1 C-c: an attempt a retry replaced raises its immutable refusal receipt with the same exits.
        store = SimpleNamespace(_connection=None, replay=lambda *args, **kw: (True, dict(answer=answer)))
        with mock.patch.object(creation_requests, '_row', lambda *args: None), \
                self.assertRaises(ContractRefusal) as replaced:
            creation_requests.attempt_status(store, 'run-1', 'creation-request-1', 1)
        self.assertEqual(exits.exits_of(replaced.exception), cause.exits)
        self.assertEqual(str(replaced.exception), answer['message'])

    def test_a_whole_line_an_older_owner_journalled_is_printed_verbatim(self):
        """A cost tier nomination's (`worker_lock.leave`) exits are whole lines, never split into characters: printed
        verbatim on the CLI and in a status reader's facts."""
        from baton_v12 import exits
        from baton_v12.job_manager import cost_tier, worker_lock
        from tools import job_observation
        with mock.patch.object(worker_lock, 'selector_of', lambda store: self.INSTANCE):
            held = cost_tier.nomination_exits(None, job_id='run-1', work_id='job-1', tier=2, why='no progress')
        self.assertEqual([type(one['command']) for one in held], [str, str])
        error = exits.attach(command_errors.CommandRefusal('held at its nomination'), held)
        def command(argv):
            raise error
        text = self.stderr_of(command)
        self.assertEqual(text.splitlines()[0], 'refused: held at its nomination')
        self.assert_printed(text, error)
        facts = job_observation.exit_facts(job_observation.shown_exits(held))
        self.assertEqual([one for one in facts if one.startswith(job_observation.COMMAND_FACT)],
                         [job_observation.COMMAND_FACT + one['command'] for one in held])

    def test_a_reporter_that_prints_a_refusal_without_raising_prints_its_exits(self):
        """`manager recover-answered` reports `Recovery held: ...` and returns 1 (no `command_errors.run` between):
        the refusal's exits follow it, through the same renderer."""
        from tools import recover_answered
        cause = self.unserved()
        stream = io.StringIO()
        with mock.patch.object(recover_answered, 'recover', side_effect=cause):
            code = recover_answered.main(['--instance', self.INSTANCE, '--job', 'job-a', '--attempt', 'a-1',
                                          '--manifest', 'm', '--head', 'h', '--episode', '1'], stream=stream)
        self.assertEqual(code, 1)
        text = stream.getvalue()
        self.assertTrue(text.startswith('Recovery held: --tier 3 is a tier no provider'), text)
        self.assert_printed(text, cause)


class NoAbbreviations(unittest.TestCase):
    """Job 078 (owner 2026-12-18): allow_abbrev=False on EVERY argparse parser, read from the source.

    `command_errors.ArgumentParser` (and every subparser `add_parser` builds from it) forces it. Every other
    parser -- `argparse.ArgumentParser(...)`, a class deriving from it, and each `add_parser` in a module that
    builds one -- passes `allow_abbrev=False` where it is constructed."""
    ROOTS = ('tools', 'src', '../worker')

    @staticmethod
    def offending(text):
        import ast
        tree = ast.parse(text)
        plain = {node.name for node in ast.walk(tree) if isinstance(node, ast.ClassDef)
                 and any(ast.unparse(base) == 'argparse.ArgumentParser' for base in node.bases)}
        plain |= {'ArgumentParser' for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
                  and node.module == 'argparse' and any(one.name == 'ArgumentParser' for one in node.names)}
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
        built = [call for call in calls if ast.unparse(call.func) == 'argparse.ArgumentParser'
                 or (isinstance(call.func, ast.Name) and call.func.id in plain)]
        added = [call for call in calls if isinstance(call.func, ast.Attribute) and call.func.attr == 'add_parser'] if built else []
        refuse = lambda call: not any(one.arg == 'allow_abbrev' and isinstance(one.value, ast.Constant)
                                      and one.value.value is False for one in call.keywords)
        return sorted(call.lineno for call in built + added if refuse(call))

    def test_every_parser_in_the_source_refuses_abbreviations(self):
        here = Path(__file__).resolve().parents[2]
        found = {}
        for root in self.ROOTS:
            for path in sorted((here / root).rglob('*.py')):
                text = path.read_text()
                if 'ArgumentParser' in text or 'add_parser' in text:
                    lines = self.offending(text)
                    if lines:
                        found[str(path.relative_to(here))] = lines
        self.assertEqual(found, {}, 'pass allow_abbrev=False to these parsers (Job 078)')

    def test_the_scan_sees_each_spelling(self):
        bad = ('import argparse\nclass Q(argparse.ArgumentParser): pass\n'
               'a = argparse.ArgumentParser()\nb = Q(add_help=False)\nc = a.add_subparsers().add_parser("x")\n'
               'd = argparse.ArgumentParser(allow_abbrev=True)\n')
        self.assertEqual(self.offending(bad), [3, 4, 5, 6])
        good = ('import argparse\nfrom tools import command_errors\na = argparse.ArgumentParser(allow_abbrev=False)\n'
                'b = a.add_subparsers().add_parser("x", allow_abbrev=False)\n')
        self.assertEqual(self.offending(good), [])
        self.assertEqual(self.offending('from tools import command_errors\n'
                                        'p = command_errors.ArgumentParser()\np.add_subparsers().add_parser("x")\n'), [])

    def test_the_installed_parser_class_forces_it_on_parsers_and_subparsers(self):
        parser = command_errors.ArgumentParser(prog='x', allow_abbrev=True)
        parser.add_argument('--instance')
        leaf = parser.add_subparsers(dest='verb').add_parser('leaf')
        leaf.add_argument('--request-id')
        self.assertFalse(parser.allow_abbrev)
        self.assertFalse(leaf.allow_abbrev)
        for argv in (['--inst', 'A'], ['leaf', '--req', 'r']):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                parser.parse_args(argv)


class EntryPoints(CommandAssertions, unittest.TestCase):
    pass


for index, entry in enumerate(json.loads(INVENTORY.read_text())):
    name = re.sub('[^a-z0-9]+', '_', '_'.join(entry['argv']))
    setattr(EntryPoints, f'test_parser_{index:03d}_{name}', parser_case(entry))
for name in stack_command.COMMANDS:
    setattr(EntryPoints, 'test_contract_' + name.replace('-', '_'), contract_case(name))
