"""09K (owner 2026-12-23, PushCoin): every installed verb runs on its own instance; status lists parked Jobs.

`status`, `monitor` and `tui` with --instance omitted read the instance whose distro holds the command
(`instance.own_selector`) and never BATON_V12_STACK_ROOT or the XDG state root; a required --instance of any
installed verb defaults the same way (`command_errors.own_instance`); a parked Job with no Run (a `job load` on a
fresh instance) is a `status` row and a TUI row. Deterministic: installed fixtures, no Docker, no provider."""
import contextlib
import io
import json
import os
import shlex
import unittest
from unittest import mock

from tools import stack
from tests.tools import test_connected_creation as _connected  # a module, never its TestCase (TESTING §6)
from tests.tools import test_job_export as _job_export


class AParkedLoadedJobIsListedAndAVerbReadsItsOwnInstance(_connected.ConnectedCreationCase):
    """09K (owner 2026-12-23, PushCoin): `status` lists an open parked Job that has no Run -- one `job load`
    made on a fresh instance -- and the TUI lists it from the same `status --json`; with --instance omitted a stack
    verb reads the instance its own distro belongs to (`instance.own_selector`) and, with none of its own, refuses
    naming --instance instead of reading BATON_V12_STACK_ROOT or the XDG state root."""

    # The export/load fixture's own steps, reached as attributes of its module (never a second copy).
    stack = _job_export.ExportAndLoad.stack
    create = _job_export.ExportAndLoad.create
    export = _job_export.ExportAndLoad.export
    named = _job_export.ExportAndLoad.named
    fresh_instance = _job_export.ExportAndLoad.fresh_instance
    load = _job_export.ExportAndLoad.load
    works = _job_export.ExportAndLoad.works
    NAMED = _job_export.ExportAndLoad.NAMED

    def setUp(self):
        super().setUp()
        from tools import instance
        self.installed(jobs=[], line_declared_base='a' * 40, canonical_target_id='target-1')
        self.selector = instance.layout(self.state)['instance']
        self.parked = self.create('Parked idea', 'Loaded and never run')
        path, _ = self.export(self.selector, 'parked.json')
        self.fresh = self.fresh_instance()
        self.load(self.fresh, path)
        self.assertEqual(self.works(self.fresh)[self.parked]['phase'], 'parked')

    def status_text(self, *argv):
        out = io.StringIO()
        code = stack.main([*argv, 'status'], stream=out)
        return code, out.getvalue()

    def test_status_lists_the_parked_loaded_job(self):
        code, text = self.status_text('--instance', self.fresh)
        self.assertEqual(code, 0, text)
        self.assertIn('Parked idea', text)
        self.assertIn('PARKED', text)
        self.assertNotIn('No Jobs observed', text)
        self.assertIn('jobs       1 observed', text)  # review r1: Jobs, never Runs

    def test_J_verbs_and_templates_default_to_the_commands_own(self):
        """Review r1 (1, 2): a J verb resolves its instance before the Job is looked up; `template` reads it too."""
        from tools import instance
        display = self.works(self.fresh)[self.parked]['display_id']
        with mock.patch.object(instance, 'own_selector', lambda: self.fresh):
            out, _ = self.stack('job', 'status', display)
            self.assertIn('Parked idea', out)
            self.stack('job', 'labels', display)  # exit 0: the Job was found in the own instance
            out, _ = self.stack('template', 'list')
        self.assertNotIn('Templates installed in an instance', out)

    def test_a_deployment_root_verb_is_given_the_own_instances_root(self):
        """Review r1 (3, 5): `run fresh-attempt` and `job submit` take the deployment's root; an instance.json, given
        or defaulted, names its directory."""
        from tools import instance, job_manager
        root = os.path.dirname(os.path.realpath(self.fresh))
        self.assertEqual(instance.destination_of(self.fresh), root)
        self.assertEqual(instance.destination_of(root), root)
        self.assertEqual(job_manager._deployment_root(self.fresh), root)
        with self.assertRaisesRegex(instance.InstanceRefusal, '--instance'):  # round 3: a leaf never defaults itself
            job_manager._deployment_root(None)

    def test_publication_verbs_default_the_instance_and_its_Authority(self):
        """Review r1 (4)."""
        from tools import instance, publication_decision
        from baton_v12 import command_line
        err = io.StringIO()
        # SIMULATED, AND ONLY THIS: the installed dispatcher's handover of its own instance (`command_line.OWN`).
        token = command_line.OWN.set([lambda: self.fresh])
        self.addCleanup(command_line.OWN.reset, token)
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            publication_decision.main(['--store', 's', '--authority-uuid', 'u', '--incarnation', 'i', '--control', 'c',
                                       'publication-inspect'])
        self.assertIn('needs --episode, --job, --stage', err.getvalue())

    def test_a_source_reader_says_which_exported_root_it_reads(self):
        from tools import instance
        def none():
            raise instance.InstanceRefusal('not installed')
        exported = os.path.join(self.root, 'exported-root')
        err = io.StringIO()
        with mock.patch.object(instance, 'own_selector', none), contextlib.redirect_stderr(err):
            self.assertEqual(stack.own_instance('status', {stack.ROOT_ENV: exported}), None)
        self.assertIn('state root: ' + exported + ' (' + stack.ROOT_ENV + '; no --instance named)', err.getvalue())

    def test_the_tui_lists_the_parked_loaded_job(self):
        from tools import job_observation, job_tui, job_viewer
        shown = io.StringIO()
        self.assertEqual(stack.main(['--instance', self.fresh, 'status', '--json'], stream=shown), 0)
        view = job_tui.view_of(job_viewer.Snapshot(json.loads(shown.getvalue()), received_at=0, connected=True))
        rows = {record.get('work_id'): job_observation.index_status(record, seen)[0] for _, seen, record in view.jobs}
        self.assertIn(self.parked, rows)
        self.assertIn('PARKED', rows[self.parked])

    def test_an_omitted_instance_is_the_commands_own(self):
        from tools import instance
        with mock.patch.object(instance, 'own_selector', lambda: self.fresh), \
                mock.patch.dict(os.environ, {stack.ROOT_ENV: os.path.join(self.root, 'unrelated-root')}):
            # Through the installed dispatcher, which hands the leaf its own instance; the stack's output captured.
            shown, original = io.StringIO(), stack.main
            with mock.patch.object(stack, 'main', lambda argv=None, **named: original(argv, **dict(named, stream=shown))):
                self.stack('status')
            text = shown.getvalue()
        self.assertIn('Parked idea', text)
        self.assertNotIn('unrelated-root', text)

    def test_an_operators_selector_wins_and_no_default_is_injected_beside_it(self):
        """Round 4 (owner 2026-12-23): installed `job list --authority-uuid U` is the operator's selection: the
        default is not injected, so the refusal names the missing half, never "the Authority twice"."""
        from tools import instance
        uuid = 'a' * 32
        with mock.patch.object(instance, 'own_selector', lambda: self.fresh):
            _, err = self.stack('job', 'list', '--authority-uuid', uuid, expected=2)
        self.assertIn('missing --authority-store (given --authority-uuid ' + uuid + ')', err)
        self.assertNotIn('twice', err)

    def test_job_list_and_a_required_instance_default_to_the_commands_own(self):
        from tools import instance
        with mock.patch.object(instance, 'own_selector', lambda: self.fresh):
            out, _ = self.stack('job', 'list')
        self.assertIn(self.parked, out)

    def never_run(self):
        """Each verb's own action, refused here: a refusal under test must come before any of them."""
        def ran(*_, **__):
            raise AssertionError('the verb ran instead of refusing')
        patches = [mock.patch.object(stack, name, ran) for name in ('status', 'monitor', 'tui', 'start', 'stop')]
        for one in patches:
            one.start()
            self.addCleanup(one.stop)

    def test_with_no_instance_of_its_own_a_release_refuses_naming_instance(self):
        self.never_run()
        from tools import instance, stack_command
        def none():
            raise instance.InstanceRefusal('this command is not running from an installed instance')
        own = os.path.join('<instance>', 'distro', 'baton-v12-stack')
        for argv, spoken in ((['status'], ['status']), (['tui'], ['tui']), (['monitor', '--todo'], ['monitor', '--todo']),
                             (['start'], ['instance', 'start']), (['stop'], ['instance', 'stop']),
                             (['snapshot', '--verify', 'S'], ['snapshot', '--verify', 'S']),
                             ):
            with self.subTest(argv=argv), mock.patch.object(instance, 'own_selector', none), \
                    mock.patch.object(stack_command, 'frozen', lambda: True), \
                    mock.patch.dict(os.environ, {stack.ROOT_ENV: os.path.join(self.root, 'unrelated-root')}):
                out = io.StringIO()
                self.assertEqual(stack.main(argv, stream=out), 2)
                said = out.getvalue()
                # Review r1: every operand kept, run by the instance's OWN command (any other executable is refused).
                self.assertIn(shlex.join([own, *spoken, '--instance', os.path.join('<instance>', 'instance.json')]), said)
                self.assertIn('first replace <instance>', said)
                self.assertNotIn('unrelated-root', said)
        # Review r2: a NEW runtime installs itself: its retry is this command naming the instance, every operand kept.
        with mock.patch.object(stack_command, 'frozen', lambda: True):
            for argv in (['upgrade', '--distro', 'D'], ['upgrade-runtime', '--distro', 'D']):
                with self.subTest(argv=argv):
                    out = io.StringIO()
                    self.assertEqual(stack.main(argv, stream=out), 2)
                    from tools import command_errors
                    self.assertIn(shlex.join(command_errors.installed_argv(command_errors.selecting(
                        (['instance'] if argv[0] == 'upgrade-runtime' else []) + argv, '<instance.json>'))), out.getvalue())
                    self.assertIn('first replace <instance.json>', out.getvalue())

    def test_from_source_status_monitor_and_tui_never_read_the_XDG_root_unasked(self):
        self.never_run()
        from tools import instance
        def none():
            raise instance.InstanceRefusal('this command is not running from an installed instance')
        environ = {k: v for k, v in os.environ.items() if k != stack.ROOT_ENV}
        for verb in ('status', 'tui', 'monitor'):
            with self.subTest(verb=verb), mock.patch.object(instance, 'own_selector', none):
                out = io.StringIO()
                self.assertEqual(stack.main([verb], stream=out, environ=environ), 2)
                self.assertIn("run it with the instance's own command", out.getvalue())


class AnInstalledVerbsRequiredInstanceIsItsOwn(unittest.TestCase):
    """09K: `command_errors.ArgumentParser` hands the one leaf that takes a selection the dispatcher's own instance
    (`command_line.OWN`), in that leaf's form; a forwarded --instance reaches a pair-only leaf as its Authority pair."""

    def handed(self, own):
        """SIMULATED, AND ONLY THIS: the installed dispatcher's handover (`stack_command.main` sets it)."""
        from baton_v12 import command_line
        token = command_line.OWN.set([lambda: own] if own else None)
        self.addCleanup(command_line.OWN.reset, token)

    def parser(self):
        from tools import command_errors
        parser = command_errors.ArgumentParser(prog="noun")
        verbs = parser.add_subparsers(dest="verb", required=True)
        verbs.add_parser("one").add_argument("--instance", required=True)
        either = verbs.add_parser("either").add_mutually_exclusive_group(required=True)
        either.add_argument("--inputs")
        either.add_argument("--instance")
        verbs.add_parser("optional").add_argument("--instance", default=None)
        return parser

    def test_omitted_it_is_the_own_instance_and_given_it_is_kept(self):
        for argv, expected in ((["one"], "/own/instance.json"), (["one", "--instance=/x.json"], "/x.json"),
                               (["one", "--instance", "/x.json"], "/x.json"), (["either"], "/own/instance.json"),
                               (["either", "--inputs", "i.json"], None), (["optional"], "/own/instance.json")):
            with self.subTest(argv=argv):
                self.handed("/own/instance.json")
                self.assertEqual(self.parser().parse_args(argv).instance, expected)
        # Handed to ONE leaf: a second parse in the same invocation is given nothing.
        self.handed("/own/instance.json")
        self.assertEqual(self.parser().parse_args(["one"]).instance, "/own/instance.json")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.parser().parse_args(["one"])

    def test_a_pair_only_leaf_takes_the_instance_as_its_Authority_pair(self):
        from tools import command_errors, instance
        parser = command_errors.ArgumentParser(prog="pair")
        parser.add_argument("--authority-store", required=True)
        parser.add_argument("--authority-uuid", required=True)
        with mock.patch.object(instance, "authority_of", lambda place: ("/s/" + place, "u" * 32)):
            self.handed("own.json")
            taken = parser.parse_args([])
            self.assertEqual((taken.authority_store, taken.authority_uuid), ("/s/own.json", "u" * 32))
            taken = parser.parse_args(["--instance", "typed.json"])
            self.assertEqual(taken.authority_store, "/s/typed.json")
        self.handed(None)
        with mock.patch.object(command_errors, "active", lambda: True), self.assertRaisesRegex(command_errors.CommandRefusal, "--instance"):
            parser.parse_args([])

    def test_the_pair_form_takes_the_one_instance_before_the_separator_and_keeps_the_rest(self):
        """Round 4 (review r3 D): `_authority_form` reads --instance with `cli_renames._take` over the words before
        `--`, keeping every other word and the whole suffix in order -- 36 cases."""
        import itertools
        from tools import command_errors, instance
        cases = list(itertools.product(([], ["a"], ["--x", "1"]), (["--instance", "I"], ["--instance=I"]), ([], ["b"]),
                                       ([], ["--"], ["--", "--instance", "z"])))
        self.assertEqual(len(cases), 36)
        with mock.patch.object(instance, "authority_of", lambda place: ("S/" + place, "U")):
            for before, selector, after, suffix in cases:
                with self.subTest(args=before + selector + after + suffix):
                    self.assertEqual(command_errors._authority_form(before + selector + after + suffix, ["--authority-store", "--authority-uuid"]),
                                     ["--authority-store=S/I", "--authority-uuid=U", *before, *after, *suffix])

    def test_with_none_of_its_own_the_parser_refuses_naming_instance(self):
        from tools import command_errors
        self.handed(None)
        with mock.patch.object(command_errors, "active", lambda: True):
            with self.assertRaises(command_errors.CommandRefusal) as raised:
                self.parser().parse_args(["one"])
        self.assertIn("--instance", str(raised.exception))

    def test_help_is_never_given_a_default(self):
        from baton_v12 import command_line
        self.handed("/own/instance.json")
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            self.parser().parse_args(["one", "--help"])
        self.assertEqual(command_line.take_own(), "/own/instance.json")  # help took nothing

    def test_the_stack_help_names_its_selection_after_the_verb(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            stack.main(["tui", "--help"])
        self.assertIn("Options after the verb (inherited from its parent; e.g. `tui --instance INSTANCE`)", out.getvalue())
        self.assertNotIn("before the verb", out.getvalue())
        # Review r1: this module's own run (the source recipes) takes them before the verb, and says so.
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            stack.main(["tui", "--help"], dispatched=False)
        self.assertIn("Options before the verb (inherited from its parent)", out.getvalue())
        self.assertIn("this command's own instance)", out.getvalue())
