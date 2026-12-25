"""CLI intake with real selectors/stores; execution and busy-manager seams simulated."""
from contextlib import chdir, redirect_stderr
import argparse
import contextlib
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

    # -- Job 078 (owner 2026-12-18): the thin dispatcher reads --instance once --------------

    def project_link(self, target, name='project'):
        """Owners name an instance by project: a link to its timestamp directory."""
        Path(self.cwd, name).symlink_to(target, target_is_directory=True)
        return name + '/instance.json'

    def installed(self, argv, **patches):
        """`baton-v12-stack ARGV` through the real dispatcher and its error rendering: (status, stdout, stderr)."""
        from tools import stack_command
        out, errors = io.StringIO(), io.StringIO()
        with chdir(self.cwd), redirect_stderr(errors), mock.patch('sys.stdout', out), \
                mock.patch.object(job_manager, '_utc_clock', return_value=lambda: fixtures.NOW):
            status = stack_command.cli(argv)
        return status, out.getvalue(), errors.getvalue()

    def take(self, *operands):
        return ['job', 'take-manual-control', self.case.work, *operands, '--request-id', 'take']

    def test_repeated_abbreviated_and_missing_instance_are_refused_before_dispatch(self):
        """Through the installed command: nothing resolved, read or dispatched; one structured exit per
        instance named, `--instance=PATH` once at the end of the words; a template when none is named."""
        from tools import stack_command
        typed = self.project_link(Path(self.selector).parent)
        B = 'other/instance.json'
        cases = {
            'repeated': (self.take('--instance', typed, '--instance', B), 'the instance 2 times', [typed, B]),
            'repeated, = form': (self.take('--instance=' + typed, '--instance', typed), 'the instance 2 times', [typed]),
            'abbreviation beside the flag': (self.take('--instance', typed, '--inst', B), 'an abbreviation', [typed, B]),
            'abbreviation alone': (self.take('--inst', typed), '--inst, an abbreviation', [typed]),
            'abbreviation, = form': (self.take('--insta=' + typed), '--insta, an abbreviation', [typed]),
            'missing at the end': ([*self.take(), '--instance'], 'without its instance.json', []),
            'missing, = form': (self.take('--instance='), 'without its instance.json', []),
            'missing before a flag': (['job', 'take-manual-control', self.case.work, '--instance', '--request-id', 'take'],
                                      'without its instance.json', []),
            'stack verb, repeated': (['status', '--instance', typed, '--instance', B, '--json'], 'the instance 2 times', [typed, B]),
        }
        for label, (argv, said, named) in cases.items():
            with self.subTest(label), mock.patch.object(stack_command.os.path, 'realpath', side_effect=AssertionError('resolved')), \
                    mock.patch.object(stack_command, '_dispatch', side_effect=AssertionError('dispatched')), \
                    mock.patch.object(instance, 'read', side_effect=AssertionError('read')), \
                    self.assertRaisesRegex(command_errors.CommandRefusal, said) as refused:
                with chdir(self.cwd):
                    stack_command.main(argv)
            self.assertIn('Nothing was run', str(refused.exception))
            exits = refused.exception.exits
            for one in exits:
                self.assertEqual(one['command'][0], command_errors.installed_argv([])[0])
                self.assertEqual([word for word in one['command'] if word.startswith('--inst')], [one['command'][
                    one['command'].index(next(w for w in one['command'] if w.startswith('--instance=')))]])
            if named:
                self.assertEqual([next(w for w in one['command'] if w.startswith('--instance=')) for one in exits],
                                 ['--instance=' + one for one in named])
                self.assertNotIn('fill', exits[0])
            else:
                [one] = exits
                self.assertEqual(one['fill'], ['<instance.json>'])
                self.assertIn('--instance=<instance.json>', one['command'])
            # The printed form: one stderr refusal line, then each exit's command whole; status 2.
            status, out, errors = self.installed(argv)
            self.assertEqual(status, 2, errors)
            self.assertTrue(errors.startswith('refused: '), errors)
            self.assertEqual(out, '')
        self.assertEqual(manual_takeover.owner.queued(self.case.job), [])

    def parses_whole(self, words, also=()):
        """Run `baton-v12-stack WORDS` through the real dispatcher until a parser holding the real selector has
        parsed the whole remaining command line (the outermost parse returns the selector and no unparsed word);
        any argparse error anywhere fails. Stops there, before the verb acts. Returns the real selector seen."""
        from tools import stack_command
        class Parsed(BaseException):
            pass
        original, depth, seen = argparse.ArgumentParser.parse_known_args, [0], []
        def parse(parser, args=None, namespace=None):
            depth[0] += 1
            try:
                namespace, extras = original(parser, args, namespace)
            finally:
                depth[0] -= 1
            values = [value for value in vars(namespace).values() if isinstance(value, str)]
            # A composing verb (`job schedule`) hands its inner parser the instance's destination it read from it.
            if depth[0] == 0 and not extras and {self.selector, os.path.dirname(self.selector), *also} & set(values):
                seen.append(self.selector)
                raise Parsed
            return namespace, extras
        def error(parser, message):
            raise AssertionError(parser.prog + ': ' + message)
        with chdir(self.cwd), redirect_stderr(io.StringIO()), mock.patch('sys.stdout', io.StringIO()), \
                mock.patch.object(argparse.ArgumentParser, 'parse_known_args', parse), \
                mock.patch.object(argparse.ArgumentParser, 'error', error), \
                mock.patch.object(job_manager, '_utc_clock', return_value=lambda: fixtures.NOW):
            try:
                stack_command.main(list(words))
            except Parsed:
                return seen[0]
        self.fail('no parser took the whole command line with the real selector: ' + repr(words))

    @staticmethod
    def leaf_parser(argv):
        """The parser `baton-v12-stack ARGV --help` shows, or None."""
        from tools import stack_command
        class Shown(BaseException):
            pass
        held = []
        def show(parser, *args, **kwargs):
            held.append(parser)
            raise Shown
        with mock.patch.object(argparse.ArgumentParser, 'print_help', show), \
                mock.patch.object(argparse.ArgumentParser, 'format_help', show), \
                redirect_stderr(io.StringIO()), mock.patch('sys.stdout', io.StringIO()):
            try:
                command_errors.run(stack_command.main, [*argv, '--help'])
            except Shown:
                pass
        return held[0] if held else None

    def operands_for(self, argv, parser):
        """Words that satisfy the leaf's required operands (other than --instance), in the owner's spelling
        (a renamed flag as renamed, 05A): J is this Job, R this Run, anything else the first value its type takes."""
        from tools import cli_renames
        spelled = {old: new for _, old, new, _, _ in cli_renames._flag_rows(argv)}
        def value(action):
            if action.choices:
                return str(list(action.choices)[0])
            name = (action.dest or '').upper()
            if name in ('J', 'WORK', 'ITEM'):
                return self.case.work
            if name in ('R', 'RUN'):
                return self.case.JOB_ID
            for one in ('x', '1', '00000000-0000-4000-8000-000000000000', '{}'):
                try:
                    if action.type is None or action.type(one) is not None:
                        return one
                except Exception:                                    # noqa: BLE001
                    continue
            return 'x'
        positional, options = [], []
        chosen = set()
        for group in parser._mutually_exclusive_groups:
            if group.required and not any('--instance' in a.option_strings for a in group._group_actions):
                chosen.add(group._group_actions[0])
        for action in parser._actions:
            if isinstance(action, argparse._HelpAction) or '--instance' in action.option_strings:
                continue
            if not action.option_strings:
                if action.nargs not in ('?', '*', argparse.SUPPRESS):
                    positional.append(value(action))
            elif action.required or action in chosen:
                flag = spelled.get(action.option_strings[0], action.option_strings[0])
                options += [flag] + ([] if action.nargs == 0 else [value(action)])
        if tuple(argv) in (('run', 'settle-stopped'), ('run', 'settlement-status')):
            # Exactly one of R or --document: R.
            if '--document' in options:
                del options[options.index('--document'):options.index('--document') + 2]
            positional = [self.case.JOB_ID]
        if tuple(argv) == ('job', 'submit'):
            # The Run-store triple `job submit` still takes beside --instance (not marked required in its help).
            options += ['--store', 'x', '--incarnation', 'x', '--authority-uuid', '0' * 32]
        if '--mode' in argv:
            options.append('--schedule')
            del options[options.index('--mode'):options.index('--mode') + 2]
        return positional + options

    def test_every_installed_verb_parses_its_refusal_exit_whole(self):
        """Job 078 r2: for EVERY installed entry point whose parser takes --instance (the fixture inventory of
        `baton-v12-stack` leaves), a repeated selector is refused and its exit -- `--instance=PATH` at the end of
        the words -- run through the real installed entry, parses whole with the selector's real path."""
        from tests.tools.test_command_refusals import INVENTORY
        from baton_v12.authority import Authority
        from tools import cli_renames, item_selector, job_command, stack_command
        typed = self.project_link(Path(self.selector).parent)
        # SIMULATED, AND ONLY THIS: a Job verb resolves the Run or prerequisite edge it names BEFORE it parses its
        # leaf, and this fixture holds neither for every verb. Here each named Run and edge exists; the parse is real.
        self.enterContext(mock.patch.object(item_selector, 'run', return_value=None))
        self.enterContext(mock.patch.object(job_command, '_run_stores', lambda rest: contextlib.nullcontext((None, None, None))))
        self.enterContext(mock.patch.object(Authority, 'prerequisite_edge', return_value={'work_id': self.case.work}))
        self.enterContext(mock.patch.object(Authority, 'work_capture', return_value={'objective': 'parked'}))
        checked, skipped = [], []
        for entry in json.loads(INVENTORY.read_text()):
            argv = entry['argv']
            if argv[0] == 'manager':
                continue                          # an old family: refused naming its new spelling
            parser = job_command.manual_create_parser() if '--mode' in argv else self.leaf_parser(argv)
            # A `tools.stack` verb reads --instance on the stack's top-level parser, not its leaf.
            stacked = getattr(stack_command.COMMANDS.get(argv[0]), 'selector_first', False) or any(
                row.handler in ('tools.stack_command:lifecycle', 'tools.stack:admin_main') and tuple(argv[:len(row.new)]) == row.new
                for row in cli_renames.RENAMES)
            if parser is None or not (stacked or any('--instance' in action.option_strings for action in parser._actions)):
                skipped.append(' '.join(argv))
                continue
            # The reviewer's r1 shape: the first selector right after the noun, before the verb and its operands.
            words = [argv[0], '--instance', typed, *argv[1:], *self.operands_for(argv, parser), '--instance', typed]
            with self.subTest(argv=argv):
                with chdir(self.cwd), self.assertRaisesRegex(command_errors.CommandRefusal, 'the instance 2 times') as refused:
                    stack_command.main(words)
                [one] = refused.exception.exits
                end = one['command'].index('--') if '--' in one['command'] else len(one['command'])
                self.assertEqual(one['command'][end - 1], '--instance=' + typed)
                self.assertEqual(self.parses_whole(one['command'][1:]), self.selector)
                checked.append(' '.join(argv))
        # Every other installed leaf takes no --instance (its help names none).
        self.assertEqual(sorted(skipped), sorted([
            'instance bootstrap', 'pool policy-identity', 'pool install-images', 'pool compose-worker', 'job approve',
            'job reject', 'job integrated', 'job satisfied-elsewhere', 'job record bind', 'job record read',
            'job record cite', 'job record verify', 'attempt logs locators', 'attempt logs read', 'attempt logs follow',
            'view', 'admin writer-preflight', 'run credential-recovery-withdraw', 'run review-uncertainty-items',
            'scheduler serve', 'admin recovery-check', 'attempt diagnostics']))
        self.assertEqual(len(checked), 141)  # 0A9: + pool set-provider-turn; 14.6 (092 M1, M2): + mail setup, send, list, show, receive; (M3): + mail settle; 14.5: + pool set-resources, pool models, job rounds; 07D: + job end-host-run; 07H: + job complete-run; 07Y: + pool set-verification; 06C: + job export, job load; 07V: + pool set-candidate-cap; 084: + pool set-tier, template add, template check, template list, template show
        for must in ('account list', 'pool check', 'job status', 'status', 'instance start', 'admin run-store show', 'job end-host-run',
                     'pool set-verification', 'job rounds'):
            self.assertIn(must, checked)

    # 09K (owner 2026-12-23; copilot rule round 3): the installed leaves that take no instance selection at all, and
    # why -- everything else, omitted, runs on the command's own instance or (from a release) refuses naming --instance.
    NEEDS_NO_INSTANCE = {
        'instance bootstrap': 'creates an instance from install inputs',
        'pool policy-identity': 'digests a policy file', 'pool install-images': 'loads images for a pool being built',
        'pool compose-worker': 'composes a worker document from files',
        'attempt logs locators': 'reads a --logs root it is given', 'attempt logs read': 'reads a --logs root it is given',
        'attempt logs follow': 'reads a --logs root it is given', 'view': 'replays a snapshot file it is given',
        'admin writer-preflight': 'qualifies a manifest it is given', 'admin recovery-check': 'checks a restored set it is given',
        'attempt diagnostics': 'reads a status document it is given',
        'run credential-recovery-withdraw': 'names its Run store (--store/--authority-uuid)',
        'run review-uncertainty-items': 'names its Run store (--store/--authority-uuid)',
        'scheduler serve': 'the serving process, started by `instance start` with its stores',
    }

    # 09K: a leaf that takes an instance operand it never needs, so from a release it refuses for its own reason.
    INSTANCE_UNUSED = {'run publication-status': 'reads one committed decision by --decision-id',
                       'job submit': 'reads its instance only with --request-id (refused naming --instance: below)'}

    def unselected(self, argv, parser):
        """`operands_for` without any instance selection (the Authority pair a leaf requires included)."""
        words, kept, at = self.operands_for(argv, parser), [], 0
        while at < len(words):
            if words[at] in ('--authority-store', '--authority-uuid') and words[at] in {
                    flag for action in parser._actions if '--authority-store' in [one for one in parser._actions
                                                                                   for one in one.option_strings]
                    for flag in action.option_strings}:
                at += 2
                continue
            kept.append(words[at])
            at += 1
        return kept

    def every_leaf(self):
        """(argv, its parser, whether it takes an instance selection) of every installed leaf in the inventory."""
        from tests.tools.test_command_refusals import INVENTORY
        from tools import cli_renames, job_command, stack_command
        for entry in json.loads(INVENTORY.read_text()):
            argv = entry['argv']
            if argv[0] == 'manager':
                continue                          # an old family: refused naming its new spelling
            parser = job_command.manual_create_parser() if '--mode' in argv else self.leaf_parser(argv)
            stacked = getattr(stack_command.COMMANDS.get(argv[0]), 'selector_first', False) or any(
                row.handler in ('tools.stack_command:lifecycle', 'tools.stack:admin_main') and tuple(argv[:len(row.new)]) == row.new
                for row in cli_renames.RENAMES)
            options = {flag for action in (parser._actions if parser else ()) for flag in action.option_strings}
            yield argv, parser, stacked or bool({'--instance', '--authority-store'} & options)

    def simulated_lookups(self):
        """SIMULATED, AND ONLY THIS (as in the refusal-exit table): the Run or edge a verb names before its parse."""
        from baton_v12.authority import Authority
        from tools import item_selector, job_command
        self.enterContext(mock.patch.object(item_selector, 'run', return_value=None))
        self.enterContext(mock.patch.object(job_command, '_run_stores', lambda rest: contextlib.nullcontext((None, None, None))))
        self.enterContext(mock.patch.object(Authority, 'prerequisite_edge', return_value={'work_id': self.case.work}))
        self.enterContext(mock.patch.object(Authority, 'work_capture', return_value={'objective': 'parked'}))
        # And `job satisfied-elsewhere`'s terminal-Run gate, which runs after the instance is resolved, before the parse.
        self.enterContext(mock.patch.object(job_command, '_require_terminal_runs', return_value=None))

    def test_09K_every_installed_leaf_omitting_the_instance_runs_on_its_own(self):
        """09K: from an installed distro (`instance.own_selector` is this instance), EVERY leaf of the inventory given
        no selection parses whole with this instance -- as --instance, its root, or its Authority store for a leaf
        that takes only --authority-store/--authority-uuid (`job approve`, `job record read`) -- before it acts;
        the leaves that take none are exactly `NEEDS_NO_INSTANCE`."""
        self.simulated_lookups()
        self.enterContext(mock.patch.object(instance, 'own_selector', lambda: self.selector))
        authority = self.case.places['authority_store']
        checked, none = [], []
        for argv, parser, selecting in self.every_leaf():
            if parser is None or not selecting:
                none.append(' '.join(argv))
                continue
            with self.subTest(argv=argv):
                self.assertEqual(self.parses_whole([*argv, *self.unselected(argv, parser)], also=(authority,)), self.selector)
                checked.append(' '.join(argv))
        self.assertEqual(sorted(none), sorted(self.NEEDS_NO_INSTANCE))
        for must in ('status', 'tui', 'monitor', 'job status', 'job labels', 'job schedule', 'job close', 'job record read',
                     'job approve', 'template list', 'template show', 'template check', 'run fresh-attempt',
                     'run publication-inspect', 'run publication-decide', 'job submit', 'job list', 'pool check'):
            self.assertIn(must, checked)

    def test_09K_from_a_release_every_instance_leaf_refuses_naming_instance(self):
        """09K: from a release's command (frozen, no instance of its own), every leaf that takes an instance and is
        given none refuses naming --instance; none of them succeeds (template list/show/check included)."""
        from tools import stack, stack_command
        self.simulated_lookups()
        def ran(*_, **__):
            raise AssertionError('a stack verb acted without an instance')
        for name in ('start', 'stop', 'status', 'monitor', 'tui', 'publish'):
            self.enterContext(mock.patch.object(stack, name, ran))
        self.enterContext(mock.patch.object(stack_command, 'frozen', lambda: True))
        self.enterContext(mock.patch.dict(os.environ, {}, clear=False))
        os.environ.pop(stack.ROOT_ENV, None)
        refused = []
        for argv, parser, selecting in self.every_leaf():
            if parser is None or not selecting or ' '.join(argv) in self.INSTANCE_UNUSED:
                continue
            with self.subTest(argv=argv):
                status, out, errors = self.installed([*argv, *self.unselected(argv, parser)])
                self.assertNotEqual(status, 0, out + errors)
                self.assertIn('--instance', errors)
                refused.append(' '.join(argv))
        for must in ('status', 'tui', 'template list', 'template show', 'template check', 'job record read', 'job approve'):
            self.assertIn(must, refused)
        # `job submit` reads its instance only for a request (`--request-id`); then it refuses naming it too.
        from tools import job_manager
        with self.assertRaisesRegex(instance.InstanceRefusal, '--instance'):
            job_manager._deployment_root(None)

    def test_a_template_and_a_dash_value_exit_parse_whole(self):
        """A missing value prints a template whose filled form parses whole; `-` is a value, not a missing one."""
        from tools import stack_command
        typed = self.project_link(Path(self.selector).parent)
        with chdir(self.cwd), self.assertRaises(command_errors.CommandRefusal) as refused:
            stack_command.main([*self.take(), '--instance'])
        [one] = refused.exception.exits
        self.assertEqual(one['fill'], ['<instance.json>'])
        self.assertEqual(self.parses_whole([word.replace('<instance.json>', typed) for word in one['command'][1:]]), self.selector)
        for argv in (['account', 'list', '--instance', '-', '--instance', typed], ['account', 'list', '--inst', '-']):
            with self.subTest(argv=argv), chdir(self.cwd), self.assertRaises(command_errors.CommandRefusal) as refused:
                stack_command.main(argv)
            self.assertNotIn('without its instance.json', str(refused.exception))
            self.assertEqual(refused.exception.exits[0]['command'][1:], ['account', 'list', '--instance=-'])
            self.assertEqual(refused.exception.exits[0]['command'].count('-'), 0)
        handed = []
        with chdir(self.cwd), mock.patch.dict(stack_command.COMMANDS, {'account': lambda operands: handed.append(operands) or 0}):
            stack_command.main(['account', 'list', '--instance', '-'])
        self.assertEqual(handed, [['list', '--instance=' + os.path.join(self.cwd, '-')]])

    def test_old_spelling_lookups_read_the_real_path(self):
        """Job 078 r2 (the `/bin/../instance.json` repro): the rename lookup that names J for an old spelling is
        given the resolved argv. `stores-link/../instance.json` is this instance by the kernel's `..` and a
        decoy by a lexical one; every instance read names the real selector."""
        from tools import stack_command
        self.project_link(self.case.places['stores'], name='stores-link')
        Path(self.cwd, 'instance.json').write_text('{}')
        reads, read = [], instance.read
        with chdir(self.cwd), mock.patch.object(instance, 'read', side_effect=lambda path: reads.append(str(path)) or read(path)), \
                self.assertRaisesRegex(command_errors.CommandRefusal, 'take-manual-control') as refused:
            stack_command.main(['manager', 'take-manual-control', '--job', self.case.JOB_ID, '--instance',
                                'stores-link/../instance.json', '--request-id', 't'])
        self.assertTrue(reads)
        self.assertEqual(set(reads), {self.selector})
        # J was found through this instance's Authority (an unknown Run is `<Job-of-Run-R>`).
        self.assertNotIn('<Job-of-Run-', str(refused.exception))
        self.assertIn('--instance=' + self.selector, str(refused.exception))
        self.assertEqual(manual_takeover.owner.queued(self.case.job), [])

    def test_a_link_and_kernel_dotdot_reach_the_verb_as_the_real_path(self):
        """The verb is given the command line unchanged but for the one selector, `--instance=<realpath>`,
        where the owner typed it; `stores-link/../instance.json` is the kernel's `..`, not a lexical one."""
        from tools import stack_command
        typed = self.project_link(Path(self.selector).parent)
        self.project_link(self.case.places['stores'], name='stores-link')
        self.assertNotEqual(os.path.normpath(os.path.join(self.cwd, 'stores-link/../instance.json')), self.selector)
        seen = []
        record = lambda operands: seen.append(list(operands)) or 0
        with chdir(self.cwd), mock.patch.dict(stack_command.COMMANDS, {'job': record, 'status': record, 'account': record}):
            self.assertEqual(stack_command.main(['job', 'status', 'J', '--instance', typed, '--json']), 0)
            self.assertEqual(stack_command.main(['status', '--instance=' + typed, '--json']), 0)
            self.assertEqual(stack_command.main(['account', 'list', '--instance', 'stores-link/../instance.json']), 0)
            self.assertEqual(stack_command.main(['account', 'list', '--json', '--', '--instance', 'x']), 0)
        self.assertEqual(seen, [['status', 'J', '--instance=' + self.selector, '--json'],
                                ['--instance=' + self.selector, '--json'],
                                ['list', '--instance=' + self.selector],
                                ['list', '--json', '--', '--instance', 'x']])

    def test_a_job_command_runs_through_the_project_link(self):
        """`job take-manual-control J --instance project/instance.json`: the owner gate accepts the real
        path and the queued request (so its replay) names it, never the link. A's manager is busy (simulated)."""
        typed = self.project_link(Path(self.selector).parent)
        with mock.patch.object(manual_takeover, '_start', side_effect=workspaces.ManagerActive(
                'refused', 'precondition', 'fixture serving manager')), mock.patch('time.monotonic', side_effect=[0, 31]):
            status, out, errors = self.installed(self.take('--instance', typed))
        self.assertEqual(status, 0, errors)
        self.assertEqual(json.loads(out)['state'], 'pending')
        self.assertEqual([one['instance'] for one in manual_takeover.owner.queued(self.case.job)], [self.selector])

    def test_pool_and_account_commands_run_through_the_project_link(self):
        """`pool check` and `account list` through the link: each verb's own parser and instance checks run on
        the real path (every instance read names it) and the command completes as it does on the real path."""
        typed = self.project_link(Path(self.selector).parent)
        read = instance.read
        # An empty broker root of the test's own: no host account is read.
        broker = Path(self.cwd, 'broker')
        broker.mkdir(mode=0o700)
        self.enterContext(mock.patch.dict(os.environ, {'BATON_BROKER_ROOT': str(broker)}))
        # 07Z: a printed retry carries a fresh request id each run (`command_line.fresh_request_id`); one fixed id
        # here, so the two runs compare exactly in everything else.
        from baton_v12 import command_line
        self.enterContext(mock.patch.object(command_line, 'fresh_request_id', return_value='00000000-0000-4000-8000-000000000142'))
        for argv in (['pool', 'check', '--instance'], ['account', 'list', '--instance']):
            results = []
            for selector in (self.selector, typed):
                reads = []
                with self.subTest(argv=argv, selector=selector), \
                        mock.patch.object(instance, 'read', side_effect=lambda path: reads.append(str(path)) or read(path)):
                    results.append(self.installed([*argv, selector]))
                    self.assertTrue(reads)
                    self.assertEqual(set(reads), {self.selector})
            self.assertEqual(results[0], results[1])
            self.assertNotIn('unrecognized', results[1][2])
            self.assertNotIn(typed, ''.join(results[1][1:]))
        # account list completes; pool check reaches its pool preflight (the fixture's inputs are not production's).
        self.assertEqual(results[0][0], 0, results[0])
        self.assertIn(str(broker), results[0][1])

    def test_owner_gate_accepts_the_real_path_and_still_refuses_another_instance(self):
        typed = self.project_link(Path(self.selector).parent)
        real = os.path.realpath(os.path.join(self.cwd, typed))
        self.assertEqual(real, self.selector)
        self.assertEqual(manual_job._owner_actor(instance.read(real), real)['participant'],
                         manual_job._owner_actor(instance.read(self.selector), self.selector)['participant'])
        other = Path(self.cwd, 'other')
        other.mkdir()
        Path(other, 'instance.json').write_bytes(Path(self.selector).read_bytes())
        with self.assertRaises(instance.InstanceRefusal):
            instance.selector_path(str(other / 'instance.json'))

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
