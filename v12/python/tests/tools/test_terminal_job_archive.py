"""03H: Jobs (code: Work) are archived, never Runs (code: Job), through real stores and the owner CLI.

The installer fixture supplies an inert runtime; no provider or engine runs.
Capture, nomination and mark-done are the real owner operations.
"""
import io
import re
import os
import unittest
import json
from pathlib import Path
from uuid import uuid4

from baton_v12.authority import Authority, satisfied_elsewhere
from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import job_archive, read_status, submission, successful_done
from baton_v12.job_manager.store import job_signature
from tools import job_manager, job_tui, job_viewer, prerequisite_command
from tests.tools import test_connected_creation
from tests.tools import test_parked_work_nomination as nomination

NOW = "2026-11-30T00:00:00.000Z"
LEGACY_KIND = "job.archive-visibility"  # the retired Run-level journal kind, spelled out so this fixture never drifts


def legacy_archive(store, job_id, operation_id, *, archived=True):
    """A receipt exactly as the retired Run-level `archive-job` verb committed it."""
    operands = dict(job_id=job_id, archived=archived, actor=dict(authority_uuid=store.authority_uuid, principal="owner", participant="baton.slaw"))
    return store.transact(operation_id, LEGACY_KIND, job_signature(LEGACY_KIND, operands),
                          lambda connection: dict(job_id=job_id, archived=archived, operation_id=operation_id, recorded_at=NOW, recorded_by=operands["actor"]))



def installed_command(*argv):
    """(exit code, stdout, stderr) of one installed command line (shared by tests/tools/test_job_export.py)."""
    import contextlib
    from unittest import mock
    from tools import stack, stack_command
    out, err = io.StringIO(), io.StringIO()
    lifecycle = stack.main  # the stack's own verbs bind sys.stdout when the module loads; hand them this stream
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
            mock.patch.object(stack, "main", lambda argv=None, **named: lifecycle(argv, **dict(named, stream=out))):
        code = stack_command.cli(list(argv))
    return code, out.getvalue(), err.getvalue()

class JobArchiveCase(test_connected_creation.ConnectedCreationCase):
    # NominationCase's fixture helpers only; its own tests are not re-run here.
    def setUp(self):
        super().setUp()
        self.installed(jobs=[], line_declared_base="a" * 40, canonical_target_id="target-1")
        self.capture_pair()

    capture_pair = nomination.NominationCase.capture_pair
    start_argv = nomination.NominationCase.start_argv
    start = nomination.NominationCase.start

    def read(self):
        return read_status(self.owned["job_store"], authority_uuid=self.owned["authority_uuid"], incarnation="archive-reader",
                           clock=lambda: NOW, authority_store=self.owned["authority_store"])

    def outcome(self, *argv):
        """`(exit code, stdout, refusal text)`; never raises, so a missing verb fails by assertion."""
        out = io.StringIO()
        try:
            return job_manager.main(list(argv), clock=lambda: NOW, stream=out), out.getvalue(), ""
        except ContractRefusal as refusal:
            return 1, out.getvalue(), refusal.message
        except SystemExit as exit_:
            return exit_.code, out.getvalue(), "exit " + str(exit_.code)

    def cli(self, verb, job, operation):
        code, out, said = self.outcome(verb, "--instance", self.selector, "--job", job, "--request-id", operation)
        self.assertEqual(code, 0, said)
        return json.loads(out)

    def refused(self, verb, job, operation):
        code, out, said = self.outcome(verb, "--instance", self.selector, "--job", job, "--request-id", operation)
        self.assertNotEqual(code, 0, out)
        return said

    def mark(self, job):
        out = io.StringIO()
        self.assertEqual(prerequisite_command.main(["mark-done", "--job", job, "--request-id", str(uuid4()), "--reason", "Owner confirms successful completion",
                                                    "--instance", self.selector], stream=out), 0)

    def workspace_group(self):
        """The deployment's recorded workspace group, which the installed `status` and `job status` read (07F: one read)."""
        from baton_v12.worker_manager import ControlStore, configure_workspace_group
        with ControlStore.open(self.owned["control_store"], incarnation="07f", clock=lambda: NOW) as control:
            configure_workspace_group(control, self.config["workspace_group"])

    def display(self, index):
        with Authority.open_readonly(self.owned["authority_store"]) as authority:
            return authority.work_display_id(self.captures[index]["work_id"])

    def close_work(self, index, outcome="satisfied-elsewhere"):
        with Authority.open(self.owned["authority_store"]) as authority:
            work = self.captures[index]["work_id"]
            if not authority.holds_capability("baton.slaw", "close", scope=authority.project_work(work)["scope"]):
                authority.grant_capability("baton.slaw", "close", scope=authority.project_work(work)["scope"])
            authority.session("baton.slaw").close(dict(work_id=self.captures[index]["work_id"], operation_id=str(uuid4()), outcome=outcome,
                rationale=satisfied_elsewhere.compose("delivered elsewhere", "main-commit", "b" * 40, work) if outcome == "satisfied-elsewhere" else "ended"))

    def ids(self, document, mode):
        view = job_tui.view_of(job_viewer.Snapshot(document, received_at=0, connected=True), archive=mode)
        return set(view.ids())

    def row(self, document, job):
        return next(one for one in document["jobs"] if one["job_id"] == job)

    def work_row(self, document, index):
        return next(one for one in document["works"] if one["work_id"] == self.captures[index]["work_id"])

    def done_run(self):
        """Work B with one Run the owner marked DONE: a terminal outcome with every Run ended."""
        self.start()
        self.mark(self.job)
        return self.display(1)


class ArchiveWork(JobArchiveCase):
    def test_archivable_job_and_its_runs_leave_the_default_view_by_display_id(self):
        job = self.done_run()
        receipt = self.cli("archive-work", job, "archive-b")
        self.assertEqual((receipt["work_id"], receipt["archived"], receipt["runs"]), (self.captures[1]["work_id"], True, [self.job]))
        self.assertEqual(receipt, self.cli("archive-work", job, "archive-b"))  # exact retry replays
        doc = self.read()
        self.assertTrue(self.row(doc, self.job)["archived"])
        self.assertTrue(self.work_row(doc, 1).get("archived"))
        self.assertNotIn(self.job, self.ids(doc, "visible"))
        self.assertIn(self.job, self.ids(doc, "archived"))
        # Completion and attempt history are unchanged; nothing is deleted.
        store, _ = self.rows()
        self.assertEqual(successful_done.receipt_of(store, self.job)["kind"], "owner-marked")
        self.assertTrue(submission.stages_of(store, self.job))

    def test_closed_job_without_runs_is_archivable_by_full_work_id(self):
        self.close_work(0)
        work_id = self.captures[0]["work_id"]
        key = (self.owned["authority_uuid"], work_id)
        self.assertIn(key, self.ids(self.read(), "visible"))  # the closed Work shows by default today
        self.cli("archive-work", work_id, "archive-a")
        doc = self.read()
        self.assertTrue(self.work_row(doc, 0).get("archived"))
        self.assertNotIn(key, self.ids(doc, "visible"))
        self.assertIn(key, self.ids(doc, "archived"))
        self.assertIn(key, self.ids(doc, "all"))
        self.assertIn("ARCHIVED", " ".join(job_viewer.render_list(job_viewer.read_snapshot(dict(doc, archive_filter="all"), received_at=0), now=0, wall_now=0)))

    def test_refused_without_terminal_outcome_naming_how_to_close(self):
        self.start()
        said = self.refused("archive-work", self.display(1), "archive-open")
        self.assertIn("no terminal outcome", said)
        self.assertIn("baton-v12-stack job mark-done " + self.display(1) + " --run " + self.job, said)
        self.assertIn("baton-v12-stack job close " + self.display(1), said)
        self.assertIn("baton-v12-stack job archive " + self.display(1), said)
        store, _ = self.rows()
        self.assertIsNone(store.operation_record("archive-open"))
        self.assertFalse(self.row(self.read(), self.job)["archived"])

    def test_refused_for_an_unfinished_run_naming_cancel_job(self):
        self.start()
        self.close_work(1, outcome="non-satisfying")
        said = self.refused("archive-work", self.display(1), "archive-unfinished")
        self.assertIn("Run " + self.job + " is live", said)
        self.assertIn("baton-v12-stack job cancel " + self.display(1) + " --run " + self.job + " --instance '<instance.json>'", said)
        self.assertIn("baton-v12-stack job cancel-status " + self.display(1) + " --run " + self.job, said)
        store, _ = self.rows()
        self.assertIsNone(store.operation_record("archive-unfinished"))
        self.assertFalse(self.row(self.read(), self.job)["archived"])

    def test_restore_brings_the_job_and_its_runs_back(self):
        job = self.done_run()
        self.cli("archive-work", job, "archive-b")
        restored = self.cli("restore-work", job, "restore-b")
        self.assertFalse(restored["archived"])
        doc = self.read()
        self.assertFalse(self.row(doc, self.job)["archived"])
        self.assertFalse(self.work_row(doc, 1).get("archived"))
        self.assertIn(self.job, self.ids(doc, "visible"))
        self.assertNotIn(self.job, self.ids(doc, "archived"))
        # A delayed exact retry of the archive returns its receipt and does not overwrite the restore.
        self.assertTrue(self.cli("archive-work", job, "archive-b")["archived"])
        self.assertFalse(self.row(self.read(), self.job)["archived"])

    def test_view_filters_jobs_with_their_runs_and_keeps_other_jobs(self):
        job = self.done_run()
        self.close_work(0)
        self.cli("archive-work", job, "archive-b")
        doc = self.read()
        other = (self.owned["authority_uuid"], self.captures[0]["work_id"])
        for mode, present, absent in (("visible", {other}, {self.job}), ("archived", {self.job}, {other}), ("all", {self.job, other}, set())):
            seen = self.ids(doc, mode)
            self.assertTrue(present <= seen, (mode, seen))
            self.assertFalse(absent & seen, (mode, seen))
            selected = job_archive.select(doc, mode)
            self.assertEqual(self.job in {one["job_id"] for one in selected["jobs"]}, self.job in present)
            self.assertEqual(self.captures[1]["work_id"] in {one["work_id"] for one in selected["works"]}, self.job in present)


class FailedRunArchive(JobArchiveCase):
    def test_a_failed_run_with_a_blocked_dependent_stage_is_archivable_without_cancel(self):
        self.start()
        store, _ = self.rows()
        stages = submission.stages_of(store, self.job)
        self.assertGreater(len(stages), 1)
        # The real failure through the episode owner; its dependents stay blocked.
        from baton_v12.job_manager import episodes
        first = stages[0]["stage_id"]
        # A non-replaceable canonical ending ("declined") leaves the phase exceptional.
        episodes.end_episode(store, episodes.live_of(store, first), "declined", 1)
        row = self.row(self.read(), self.job)
        states = [stage["state"] for stage in row["stages"]]
        self.assertEqual(states[0], "exceptional")
        self.assertTrue(all(state == "blocked" for state in states[1:]), states)
        self.close_work(1, outcome="non-satisfying")
        receipt = self.cli("archive-work", self.display(1), "archive-failed")
        self.assertTrue(receipt["archived"])
        self.assertTrue(self.row(self.read(), self.job)["archived"])
        self.assertIsNone(store.operation_record("job.cancel:" + self.job))


class NoRunLevelArchive(JobArchiveCase):
    def test_run_level_verbs_refuse_and_name_the_job_level_command(self):
        self.done_run()
        for verb, successor in (("archive-job", "archive"), ("restore-job", "restore")):
            said = self.refused(verb, self.job, verb + "-run")
            self.assertIn("Runs are never archived", said)
            self.assertIn("baton-v12-stack job " + successor + " J", said)
            store, _ = self.rows()
            self.assertIsNone(store.operation_record(verb + "-run"))
        self.assertFalse(self.row(self.read(), self.job)["archived"])
        # A Run UUID is not a Job: archive-work refuses it and names the listing command.
        self.assertIn("status", self.refused("archive-work", self.job, "run-as-job"))


class LegacyRunArchiveMigration(JobArchiveCase):
    def test_legacy_run_receipts_do_not_archive_their_job(self):
        job = self.done_run()
        store, _ = self.rows()
        legacy_archive(store, self.job, "legacy-archive")
        doc = self.read()
        self.assertFalse(self.row(doc, self.job)["archived"])
        self.assertFalse(self.work_row(doc, 1).get("archived"))
        self.assertIsNone(self.work_row(doc, 1).get("archive_receipt"))
        self.assertIn(self.job, self.ids(doc, "visible"))
        self.assertNotIn(self.job, self.ids(doc, "archived"))
        # The Job-level decision wins over the legacy one, which stays untouched.
        self.cli("restore-work", job, "restore-b")
        doc = self.read()
        self.assertFalse(self.row(doc, self.job)["archived"])
        self.assertFalse(self.work_row(doc, 1).get("archived"))
        self.assertEqual(json.loads(store.operation_record("legacy-archive")["result"])["archived"], True)

    def test_a_legacy_restored_run_keeps_its_job_visible(self):
        self.done_run()
        store, _ = self.rows()
        legacy_archive(store, self.job, "legacy-archive")
        legacy_archive(store, self.job, "legacy-restore", archived=False)
        doc = self.read()
        self.assertFalse(self.row(doc, self.job)["archived"])
        self.assertFalse(self.work_row(doc, 1).get("archived"))
        self.assertIn(self.job, self.ids(doc, "visible"))


class AuthorityArchive(JobArchiveCase):
    def change(self, index, operation='archive', archived=True):
        from baton_v12.worker_manager import ControlStore
        from baton_v12.job_manager.reading import _ReadOnly
        store, _ = self.rows()
        with Authority.open(self.owned['authority_store']) as authority, ControlStore.open_readonly(self.owned['control_store'], incarnation='archive', clock=lambda: NOW) as control:
            return authority.change_job_archive(self.owner, work=self.display(index), archived=archived,
                operation_id=operation, store=store, operations=_ReadOnly(control), control=control)

    def test_zero_run_archive_restore_and_restart_keep_closure(self):
        self.close_work(0)
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            before = authority.project_work(self.captures[0]['work_id'])
        receipt = self.change(0)
        self.assertEqual(receipt, self.change(0))
        key = (self.owned['authority_uuid'], self.captures[0]['work_id'])
        self.assertNotIn(key, self.ids(self.read(), 'visible'))
        self.assertIn(key, self.ids(self.read(), 'archived'))
        self.assertIn(key, self.ids(self.read(), 'all'))
        restored = self.change(0, 'restore', False)
        self.assertEqual(restored, self.change(0, 'restore', False))
        self.assertEqual(receipt, self.change(0))
        self.assertIn(key, self.ids(self.read(), 'visible'))
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            self.assertEqual(before, authority.project_work(self.captures[0]['work_id']))
            self.assertEqual(authority.job_archive(self.display(0)), restored)
        from baton_v12.authority import Refusal
        with self.assertRaisesRegex(Refusal, 'different operands'):
            self.change(0, 'archive', False)

    def test_crash_after_authority_commit_heals_mirror_without_reordering(self):
        from unittest import mock
        self.close_work(0)
        with mock.patch.object(job_archive, 'mirror', side_effect=RuntimeError('crash cut')):
            with self.assertRaisesRegex(RuntimeError, 'crash cut'):
                self.change(0)
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            receipt = authority.job_archive(self.display(0))
        self.assertTrue(receipt['archived'])
        self.assertEqual(receipt, self.change(0))
        self.assertTrue(self.work_row(self.read(), 0)['archived'])
        # Another unmirrored archive is replayed only AFTER restore committed.
        with mock.patch.object(job_archive, 'mirror', side_effect=RuntimeError('crash cut')):
            with self.assertRaises(RuntimeError):
                self.change(0, 'archive-later')
        self.change(0, 'restore', False)
        self.change(0, 'archive-later')
        self.assertFalse(self.work_row(self.read(), 0)['archived'])

    def test_closed_ended_run_preserves_every_existing_receipt(self):
        self.done_run()
        self.close_work(1, 'non-satisfying')
        store, _ = self.rows()
        before = list(store._connection.execute('SELECT * FROM operations ORDER BY rowid'))
        receipt = self.change(1)
        self.assertEqual(receipt['runs'], [self.job])
        self.assertNotIn(self.job, self.ids(self.read(), 'visible'))
        self.assertIn(self.job, self.ids(self.read(), 'archived'))
        self.change(1, 'restore', False)
        self.assertEqual([tuple(row) for row in before], [tuple(row) for row in store._connection.execute('SELECT * FROM operations ORDER BY rowid').fetchall()[:len(before)]])

    def test_open_and_unfinished_jobs_refuse_with_resolving_commands(self):
        from baton_v12.authority import Refusal
        with self.assertRaisesRegex(Refusal, 'baton-v12-stack job close .* before .*`baton-v12-stack job archive '):
            self.change(0)
        self.start()
        self.close_work(1, 'non-satisfying')
        with self.assertRaisesRegex(ContractRefusal, 'job cancel .* --run ' + self.job):
            self.change(1)

    def test_owner_start_and_resource_obligations_cannot_hide_behind_done(self):
        from unittest import mock
        from baton_v12.job_manager import admission_drain, ending, owner_phase_start
        from baton_v12.worker_manager import attempts
        self.done_run()
        self.close_work(1, 'non-satisfying')
        with mock.patch.object(owner_phase_start, 'pending', return_value=[{'operation_id': 'start'}]):
            with self.assertRaisesRegex(ContractRefusal, 'withdraw-start'):
                self.change(1)
        with mock.patch.object(admission_drain, 'pending_effects', return_value=[dict(job_id=self.job, operation_id='launch')]):
            with self.assertRaisesRegex(ContractRefusal, "launch.*serving scheduler must finish it .*status --instance '<instance.json>'"):
                self.change(1)
        with mock.patch.object(ending, 'pending_endings', return_value=[dict(job_id=self.job, attempt_id='ending', stage_id='old-stage', episode=1)]):
            with self.assertRaisesRegex(ContractRefusal, 'unfinished ending.*serving scheduler must finish it'):
                self.change(1)
        record = dict(attempt_id='runtime', token=None, runtime=dict(assignment=dict(work_ref=dict(authority_uuid=self.owned['authority_uuid'], work_id=self.captures[1]['work_id'])), execution_runtime='unknown', cleanup='pending', runtime_id='runtime'))
        from baton_v12.job_manager import scheduler
        stage = submission.stages_of(self.rows()[0], self.job)[0]['stage_id']
        # The attempt's own Run (from its allocation), never the Job, is the
        # settlement selector.
        with mock.patch.object(attempts, 'runtime_recovery_inventory', return_value=[record]), \
                mock.patch.object(scheduler, 'allocation_of', return_value=dict(stage_id=stage)):
            with self.assertRaisesRegex(ContractRefusal, 'live or uncertain runtime.*run settlement-preview '
                                        + self.job + " --instance '<instance.json>' --attempt runtime"):
                self.change(1)
        with mock.patch.object(attempts, 'runtime_recovery_inventory', return_value=[record]):
            with self.assertRaisesRegex(ContractRefusal, 'live or uncertain runtime.*serving scheduler must finish it'):
                self.change(1)


    def test_pending_integration_refuses_even_with_a_terminal_run(self):
        from unittest import mock
        from baton_v12.worker_manager import ControlStore
        from baton_v12.job_manager import scheduler
        self.done_run()
        self.close_work(1, 'non-satisfying')
        store, _ = self.rows()
        stage = dict(submission.stages_of(store, self.job)[0], kind='integration')
        # Deterministic integration-owner observation; no target or engine I/O.
        with ControlStore.open_readonly(self.owned['control_store'], incarnation='integration-check', clock=lambda: NOW) as control:
            with mock.patch.object(submission, 'stages_of', return_value=[stage]), mock.patch.object(scheduler, 'allocation_of', return_value={'allocation_state': 'released'}):
                with self.assertRaisesRegex(ContractRefusal, 'pending or uncertain integration.*serving scheduler must finish it'):
                    job_archive._archive_safety(store, control, self.captures[1]['work_id'], [{'job_id': self.job}], lambda attempt: {'committed': False})
                job_archive._archive_safety(store, control, self.captures[1]['work_id'], [{'job_id': self.job}], lambda attempt: {'committed': True})


class RefusalCommandsParse(unittest.TestCase):
    """Release 31 review: every command an archive refusal names is an
    installed spelling that the release router parses with those operands."""

    MODULES = ('baton_v12.job_manager.job_archive', 'baton_v12.authority.job_archive')
    NAMED = MODULES + ('baton_v12.job_manager.host_phases',)
    SAMPLE = dict(job='0AB', run='20000000-0000-4000-8000-000000000009', attempt='30000000-0000-4000-8000-000000000001', outcome='cancelled',
                  phase='review', instance='/missing/i.json', edge='40000000-0000-4000-8000-000000000002')

    def parses(self, command):
        import contextlib, shlex
        from tools import cli_renames, job_command, stack_command
        argv = shlex.split(command.replace('INSTANCE', '/missing/i.json').replace('NEW_UUID', str(uuid4())))
        self.assertEqual(argv[0], 'baton-v12-stack')
        argv = argv[1:]
        self.assertIsNone(cli_renames.refusal(argv), command)
        self.assertIsNone(cli_renames.flag_refusal(argv), command)  # 05A: flags in the user's spelling
        argv = cli_renames.flag_wire(argv)
        self.assertIn(argv[0], stack_command.COMMANDS, command)
        if argv[0] == 'job':
            row = max((row for row in cli_renames.RENAMES if tuple(argv[:len(row.new)]) == row.new), key=lambda row: len(row.new))
            parser = job_command.owning_parser(row, argv[len(row.new):])
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                try:
                    parser.parse_args(argv[len(row.new):])
                except SystemExit as stopped:
                    self.assertEqual((stopped.code, '--help' in argv), (0, True), command)
            return
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = stack_command.cli(argv)
        # Parsed in full, then refused only for the missing instance.
        self.assertNotEqual(code, 0)
        self.assertIn('there is no instance at /missing/i.json', err.getvalue(), command)

    def test_every_named_command_parses_through_the_release_router(self):
        import importlib
        for name in self.NAMED:
            module = importlib.import_module(name)
            # 082: authority.job_archive names the job manager's table (`step` delegates); host phases hold their own.
            for key in getattr(module, 'STEPS', {}):
                with self.subTest(module=name, step=key):
                    self.parses(module.step(key, **self.SAMPLE).split('`')[1])

    def test_every_named_command_is_rendered_by_the_one_renderer(self):
        """082: a named command is its exact words, quoted by the one rule, with a fresh request id each time."""
        import shlex
        from baton_v12 import command_line
        from baton_v12.authority import job_archive as authority_archive
        from baton_v12.job_manager import job_archive
        close = job_archive.step('close', job='0AB', outcome='<outcome>', instance='/a b/i.json')
        self.assertTrue(close.startswith(command_line.template_label(['<owner-participant>', '<outcome>', '<rationale>'])), close)
        words = shlex.split(close.split('`')[1])
        self.assertEqual(words[:5], [command_line.COMMAND, 'job', 'close', '0AB', '--instance'])
        self.assertEqual(words[5], '/a b/i.json', 'a selector with a space is quoted, so it pastes as one word')
        request = words[words.index('--request-id') + 1]
        self.assertFalse(command_line.placeholder(request), 'a printed retry carries a real request id')
        again = shlex.split(job_archive.step('close', job='0AB', outcome='x').split('`')[1])
        self.assertNotEqual(request, again[again.index('--request-id') + 1], 'two printed retries never share a receipt')
        self.assertIn("--instance '<instance.json>'", job_archive.step('status'), 'no selector: the quoted <instance> blank')
        self.assertEqual(authority_archive.step('view', job='0AB'), job_archive.step('view', job='0AB'), 'one table')
        # Every operand known: no label, the line runs as shown.
        self.assertEqual(job_archive.step('view', job='0AB', instance='/i.json'), "`baton-v12-stack job status 0AB --instance /i.json`")
        # The invocation's selector (`command_line.SELECTED`, set by the dispatcher) completes an owner's command.
        token = command_line.SELECTED.set('/srv/i.json')
        try:
            self.assertEqual(job_archive.step('status'), "`baton-v12-stack status --instance /srv/i.json`")
        finally:
            command_line.SELECTED.reset(token)
        # A dash-leading value stays that option's value (review r1 edge): attached, never a separate word.
        from baton_v12.job_manager import host_phases
        words = shlex.split(host_phases.step('start', run='R', phase='-review', instance='/i.json').split('`')[1])
        self.assertIn('--phase=-review', words)
        self.assertIn('--reason=-urgent', shlex.split(job_archive.step('cancel', job='J', run='R', reason='-urgent').split('`')[1]))

    def test_refusals_name_commands_only_through_steps(self):
        import ast, importlib, re
        for name in self.MODULES:
            source = Path(importlib.import_module(name).__file__).read_text()
            tree = ast.parse(source)
            steps = [node for node in tree.body if isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', None) == 'STEPS']
            inside = {id(node) for one in steps for node in ast.walk(one)}
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in inside:
                    with self.subTest(module=name, text=node.value[:60]):
                        self.assertIsNone(re.search(r'`(baton-v12-stack|manager|job|disposition|status)\b', node.value))


class MultiRunArchive(unittest.TestCase):
    def setUp(self):
        from tests.job_manager import test_run_replacement
        from baton_v12.worker_manager import ControlStore
        self.case = test_run_replacement.Replacement('runTest')
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.store, self.authority = self.case.store, self.case.authority
        self.control = ControlStore.open_readonly(self.case.fixture.owned['control_store'], incarnation='archive', clock=lambda: NOW)
        self.addCleanup(self.control.close)
        self.binding = self.case.accept(self.case.operands(retained=None))

    def close(self):
        self.authority.session('baton.slaw').close(dict(work_id=self.case.work, operation_id='close', outcome='non-satisfying', rationale='Ended'))

    def change(self, operation='archive', archived=True):
        from baton_v12.job_manager.reading import _ReadOnly
        return self.authority.change_job_archive(self.case.owner, work=self.case.work, archived=archived,
            operation_id=operation, store=self.store, operations=_ReadOnly(self.control), control=self.control)

    def test_a_native_decision_follows_a_loaded_one_and_no_delayed_mirror_undoes_a_newer_revision(self):
        """08Y r1/r2 (simulated Job-store receipts, in journal order): `states` keeps the highest Authority revision."""
        work = 'w-simulated'

        def journal(archived, revision=None):
            operation = str(uuid4())
            receipt = dict(work_id=work, archived=archived, operation_id=operation, **({'authority_revision': revision} if revision else {}))
            self.store.transact(operation, job_archive.KIND, job_signature(job_archive.KIND, receipt), lambda connection: receipt)
            return job_archive.states(self.store)[work]['archived']
        self.assertTrue(journal(True, 1))        # a loaded archive (Authority revision 1)
        self.assertFalse(journal(False))         # the owner's native restore follows it
        self.assertFalse(journal(False, 2))      # an Authority restore, revision 2
        self.assertTrue(journal(True))           # native archive
        self.assertFalse(journal(False))         # native restore
        self.assertFalse(journal(True, 1))       # a delayed revision-1 mirror never undoes revision 2

    def test_closed_pending_replacement_refuses_then_names_withdrawal(self):
        self.close()
        with self.assertRaisesRegex(ContractRefusal, 'pending replacement.*withdraw-replacement'):
            self.change()
        self.assertIsNone(self.authority.job_archive(self.case.work))

    def test_closed_superseded_and_done_runs_archive_and_restore_together(self):
        from baton_v12.job_manager import scheduler
        self.assertEqual(scheduler.resume_replacements(self.store, self.authority, self.control)[0]['holds'], [])
        actor = {key: getattr(self.case.owner, key) for key in ('authority_uuid', 'participant', 'principal', 'uid')}
        successful_done.mark(self.store, self.authority, self.control, self.binding['job_id'], operation_id=str(uuid4()), reason='Owner confirms success', actor=actor)
        self.close()
        before = self.authority.job_runs(self.case.work)
        receipt = self.change()
        self.assertEqual(receipt['runs'], sorted([self.case.prior, self.binding['job_id']]))
        from baton_v12.job_manager import projection
        from baton_v12.job_manager.reading import _ReadOnly
        document = projection.status(self.store, _ReadOnly(self.control), observed_at=NOW)
        self.assertEqual({row['job_id'] for row in job_archive.select(document, 'archived')['jobs']}, set(receipt['runs']))
        self.assertEqual(job_archive.select(document, 'visible')['jobs'], [])
        self.assertEqual(len(job_archive.select(document, 'all')['jobs']), 2)
        self.change('restore', False)
        self.assertEqual(before, self.authority.job_runs(self.case.work))
        self.assertEqual(receipt, self.change())
        self.assertFalse(job_archive.states(self.store)[self.case.work]['archived'])


class HostJobArchive(JobArchiveCase):
    """057 (owner ruling 2026-12-16): "SATISFIED is done, so archive should just
    work out of the gate." A Job with a terminal outcome archives with one
    command; a MANUAL host Run has no worker to stop, so the archive ends it
    (any open host phase finishes superseded, with the Job's outcome as its
    evidence), recorded and attributed. Only a Run with live worker stages
    blocks, naming `job cancel`. Real stores and the installed owner commands."""

    COMMIT = "c" * 40

    def stack(self, *argv):
        import contextlib
        from tools import stack_command
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stack_command.cli(list(argv))
        return code, out.getvalue(), err.getvalue()

    def host_run(self, index=1, phase="implementation"):
        code, out, said = self.outcome("open-host-run", "--instance", self.selector, "--work", self.captures[index]["work_id"],
                                       "--request-id", str(uuid4()), "--statement", "Host fix on main", "--phase", phase)
        self.assertEqual(code, 0, said)
        return json.loads(out)["run"]["job_id"]

    def satisfied_elsewhere(self, index=1):
        with Authority.open(self.owned["authority_store"]) as authority:
            scope = authority.project_work(self.captures[index]["work_id"])["scope"]
            if not authority.holds_capability("baton.slaw", "close", scope=scope):
                authority.grant_capability("baton.slaw", "close", scope=scope)
        code, out, err = self.stack("job", "satisfied-elsewhere", self.display(index), "--authority-store", self.owned["authority_store"],
                                    "--authority-uuid", self.owned["authority_uuid"], "--participant", "baton.slaw",
                                    "--request-id", str(uuid4()), "--rationale", "Fixed on main by the host",
                                    "--evidence-kind", "main-commit", "--evidence-reference", self.COMMIT)
        self.assertEqual(code, 0, err)

    def finish(self, run, phase="implementation"):
        code, out, said = self.outcome("finish-host-phase", "--instance", self.selector, "--job", run, "--phase", phase,
                                       "--outcome", "success", "--evidence", self.COMMIT, "--note", "Landed on main")
        self.assertEqual(code, 0, said)

    def host(self, run):
        from baton_v12.job_manager import host_phases
        store, _ = self.rows()
        return host_phases.report(store, run)

    def test_the_stuck_sequence_archives_ends_the_host_run_and_restores(self):
        # Exactly the field state of 04S/04W/04X/04Z/051: open-host-run,
        # satisfied-elsewhere, finish-host-phase, then a plain archive.
        run = self.host_run()
        self.satisfied_elsewhere()
        self.finish(run)
        self.assertIsNone(self.host(run)["closure"])
        receipt = self.cli("archive-work", self.display(1), "archive-host")
        self.assertTrue(receipt["archived"])
        closure = self.host(run)["closure"]
        self.assertEqual(closure["recorded_by"], "baton.slaw")
        self.assertIn("archive of Job " + self.display(1) + " (closed: satisfied-elsewhere)", closure["comment"])
        self.assertEqual([one["finish"]["outcome"] for one in self.host(run)["phases"]], ["success"])  # the owner's own finish is kept
        doc = self.read()
        self.assertEqual(self.row(doc, run)["lifecycle"], "closed")
        self.assertIn(run, self.ids(doc, "archived"))
        self.assertNotIn(run, self.ids(doc, "visible"))
        # Exact retry replays; restore brings the Job and its host Run back.
        self.assertEqual(self.cli("archive-work", self.display(1), "archive-host"), receipt)
        self.assertFalse(self.cli("restore-work", self.display(1), "restore-host")["archived"])
        doc = self.read()
        self.assertIn(run, self.ids(doc, "visible"))
        self.assertEqual(self.host(run)["closure"], closure)

    def test_archive_finishes_an_open_host_phase_superseded_with_the_outcome_as_evidence(self):
        run = self.host_run()
        self.satisfied_elsewhere()
        self.cli("archive-work", self.display(1), "archive-open-phase")
        [phase] = self.host(run)["phases"]
        self.assertEqual((phase["state"], phase["finish"]["outcome"], phase["finish"]["actor"]), ("finished", "superseded", "baton.slaw"))
        self.assertEqual(phase["finish"]["evidence"], ["Job " + self.display(1) + " closed: satisfied-elsewhere", "main-commit " + self.COMMIT])
        self.assertIsNotNone(self.host(run)["closure"])

    def test_a_live_worker_run_still_blocks_archive_naming_cancel_and_ends_nothing(self):
        self.start()
        run = self.host_run()
        self.close_work(1, outcome="non-satisfying")
        said = self.refused("archive-work", self.display(1), "archive-live")
        self.assertIn("Run " + self.job + " is live", said)
        self.assertIn("baton-v12-stack job cancel " + self.display(1) + " --run " + self.job, said)
        self.assertNotIn(run, said)
        host = self.host(run)
        self.assertIsNone(host["closure"])
        self.assertEqual(host["open_phases"], ["implementation"])
        store, _ = self.rows()
        self.assertIsNone(store.operation_record("archive-live"))

    def test_082_the_printed_archive_retry_runs_as_shown_through_the_installed_command(self):
        """082 review r1 (C-b): the refusal an archive OWNER raises, printed by the INSTALLED command, names the
        operator's own instance; its archive retry, pasted unchanged, runs -- refused again for the same open Job,
        never for a missing instance -- and only the blanks the owner chooses are labelled."""
        import shlex
        from baton_v12 import command_line
        job = self.display(0)
        code, out, err = self.stack("job", "archive", job, "--instance", self.selector)
        self.assertNotEqual(code, 0, out)
        self.assertNotIn("<instance.json>", err)
        printed = [shlex.split(one) for one in err.split("`")[1::2]]
        retry = next((words for words in printed if words[1:3] == ["job", "archive"]), None)
        self.assertIsNotNone(retry, err)
        self.assertEqual(retry, [command_line.COMMAND, "job", "archive", job, "--instance", self.selector])
        close = next(words for words in printed if words[1:3] == ["job", "close"])
        self.assertEqual(close[3:6], [job, "--instance", self.selector])
        self.assertIn(command_line.template_label(["<owner-participant>", "<outcome>", "<rationale>"]) + "`" + shlex.join(close), err)
        again = self.stack(*retry[1:])
        self.assertNotEqual(again[0], 0)
        self.assertEqual(again[2].split("`")[0], err.split("`")[0], "the same refusal, not a missing instance")

    def test_082_with_instance_omitted_the_printed_retry_names_the_commands_own_instance(self):
        """082 review r2: `job archive J` with no --instance runs on the command's own instance (059), and every
        command its refusal prints names that instance -- pasted unchanged, the retry runs (the same refusal)."""
        import shlex
        from unittest import mock
        from baton_v12 import command_line
        from tools import instance
        job = self.display(0)
        with mock.patch.object(instance, "own_selector", return_value=self.selector):
            code, out, err = self.stack("job", "archive", job)
            self.assertNotEqual(code, 0, out)
            self.assertNotIn("<instance.json>", err)
            printed = [shlex.split(one) for one in err.split("`")[1::2]]
            retry = next((words for words in printed if words[1:3] == ["job", "archive"]), None)
            self.assertEqual(retry, [command_line.COMMAND, "job", "archive", job, "--instance", self.selector], err)
            again = self.stack(*retry[1:])
        self.assertNotEqual(again[0], 0)
        self.assertEqual(again[2].split("`")[0], err.split("`")[0], "the same refusal, not a missing instance")

    def test_082_the_omitted_selector_is_read_once_before_any_store_opens(self):
        """J143 review r1 (C-a, C-b): the command's own instance is read by the dispatcher, before any Authority
        store opens (DB-1: a printed command inside a transaction never reads the filesystem), and that one read
        is what every printed command names -- a later failing lookup never turns it back into the blank."""
        from unittest import mock
        from baton_v12.authority import Authority
        from tools import instance
        order, opened, read_only = [], Authority.open, Authority.open_readonly

        def own():
            order.append("own")
            return self.selector

        def store(original):
            return lambda *args, **kwargs: (order.append("open"), original(*args, **kwargs))[1]
        self.close_work(0)
        job = self.display(0)
        with mock.patch.object(instance, "own_selector", side_effect=own), \
                mock.patch.object(Authority, "open", side_effect=store(opened)), \
                mock.patch.object(Authority, "open_readonly", side_effect=store(read_only)):
            code, out, err = self.stack("job", "revise", job, "--title", "Renamed", "--request-id", str(uuid4()))
        self.assertIn("own", order, order)
        self.assertIn("open", order, order)
        self.assertNotIn("own", order[order.index("open"):], "no selector lookup once a store is open: " + repr(order))
        self.assertNotIn("<instance.json>", out + err)

    def test_082_one_template_rendering_names_each_blank_once(self):
        """082 review r2 (K): `command_errors.shown` and an owner's `command_line.inline` are one rendering."""
        from baton_v12 import command_line
        from tools import command_errors
        words = ["job", "close", "<job>", "--outcome", "<job>", "--instance", "<instance.json>"]
        self.assertEqual(command_errors.shown(words), command_line.inline(words))
        self.assertTrue(command_line.inline(words).startswith(command_line.template_label(["<job>", "<instance.json>"]) + "`"))

    def test_an_open_host_job_is_refused_naming_its_close_not_cancel(self):
        run = self.host_run()
        said = self.refused("archive-work", self.display(1), "archive-open-job")
        self.assertIn("no terminal outcome", said)
        self.assertNotIn("job cancel", said)
        self.assertIsNone(self.host(run)["closure"])

    def test_mark_done_on_a_closed_host_job_names_archive_not_a_refusing_close(self):
        run = self.host_run()
        self.satisfied_elsewhere()
        code, out, err = self.stack("job", "mark-done", self.display(1), "--instance", self.selector, "--request-id", str(uuid4()),
                                    "--reason", "done")
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn("is already closed (satisfied-elsewhere)", err)
        self.assertIn("baton-v12-stack job archive " + self.display(1), err)
        self.assertNotIn("job close", err)
        self.assertIsNone(self.host(run)["closure"])

class HostRunEnd(JobArchiveCase):
    """07D (owner 2026-12-18): Jobs labelled `later` kept showing MANUAL OPEN
    HOST because their host Runs were open, and `job cancel J` refused with
    `job close` (or only `--run` choices) as its exits. `job end-host-run J`
    ends every open host Run (an open host phase finishes superseded) and keeps
    the Job open, so it shows PARKED again in the installed `status`, the
    viewer, the TUI and `job status J`; `job open-host-run J` reopens it. Real
    stores; every act and read goes through the installed dispatcher."""

    satisfied_elsewhere = HostJobArchive.satisfied_elsewhere
    host = HostJobArchive.host
    COMMIT = HostJobArchive.COMMIT
    PARKED = "PARKED — prerequisites complete; not nominated"

    def setUp(self):
        super().setUp()
        # The deployment's recorded workspace group, which the installed `status` reads (owning API).
        from baton_v12.worker_manager import ControlStore, configure_workspace_group
        with ControlStore.open(self.owned["control_store"], incarnation="07d", clock=lambda: NOW) as control:
            configure_workspace_group(control, self.config["workspace_group"])

    def stack(self, *argv):
        return installed_command(*argv)

    def ok(self, *argv):
        code, out, err = self.stack(*argv)
        self.assertEqual(code, 0, err + out)
        return out

    def open_host(self, statement="Host fix on main"):
        """`job open-host-run J` through the dispatcher; the new host Run."""
        return json.loads(self.ok("job", "open-host-run", self.display(1), "--instance", self.selector, "--request-id", str(uuid4()),
                                  "--statement", statement, "--phase", "implementation"))["run"]["job_id"]

    def labels(self):
        with Authority.open_readonly(self.owned["authority_store"]) as authority:
            return sorted(one["label"] if isinstance(one, dict) else one for one in authority.labels_of(self.captures[1]["work_id"]))

    def viewer_row(self):
        """The Job's row in the viewer list."""
        lines = job_viewer.render_list(job_viewer.read_snapshot(self.read(), received_at=0), now=0, wall_now=0)
        [line] = [one for one in lines if one.startswith("JOB " + self.display(1) + " ")]
        return line

    def tui(self):
        return job_tui.view_of(job_viewer.Snapshot(self.read(), received_at=0, connected=True))

    def key(self):
        return (self.owned["authority_uuid"], self.captures[1]["work_id"])

    def exits(self, err):
        """(runnable, templates): the commands a refusal printed under it, each split back into its argv."""
        import shlex
        from tools import job_observation
        found = [job_observation.split_command_fact(line.strip()) for line in err.splitlines() if job_observation.is_command_fact(line.strip())]
        return ([shlex.split(command) for label, command in found if label == job_observation.COMMAND_FACT.rstrip()],
                [shlex.split(command) for label, command in found if label != job_observation.COMMAND_FACT.rstrip()])

    def cancel_names_end_and_close(self, runs):
        """A3: `job cancel J` refuses, changes nothing, and prints end-host-run (runnable) and close (template)."""
        job = self.display(1)
        before = [self.host(run) for run in runs]
        code, out, err = self.stack("job", "cancel", job, "--instance", self.selector, "--reason", "not now")
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn("has nothing to act on; nothing was done", err)
        for run in runs:
            self.assertIn(run, err)
        self.assertIn("Close the Job in one command", err)
        [end], [close] = self.exits(err)
        self.assertEqual(end, ["baton-v12-stack", "job", "end-host-run", job, "--instance", self.selector])
        self.assertEqual(close, ["baton-v12-stack", "job", "close", job, "--instance", self.selector, "--participant", "OWNER",
                                 "--request-id", "NEW-UUID", "--outcome", "satisfying", "--evidence", "COMMIT", "--rationale", "TEXT"])
        self.assertIn("Template, not runnable as shown; first replace OWNER and NEW-UUID and COMMIT and TEXT", err)
        self.assertEqual([self.host(run) for run in runs], before)
        return end

    def assert_parked(self, ended):
        """A2: PARKED in the installed status, viewer, TUI and `job status J`; every ended Run closed, phase superseded."""
        job = self.display(1)
        for run in ended:
            host = self.host(run)
            self.assertEqual(host["closure"]["recorded_by"], "baton.slaw")
            [phase] = host["phases"]
            self.assertEqual((phase["state"], phase["finish"]["outcome"]), ("finished", "superseded"))
        status = self.ok("status", "--instance", self.selector)
        self.assertIn("Job " + job + " B | Fixture project | Fixture team: " + self.PARKED + "\n", status)
        self.assertNotIn("HOST", status)
        self.assertNotIn("No Jobs observed", status)
        self.assertEqual(self.viewer_row().split("   ", 1)[1], self.PARKED)
        ids = self.tui().ids()
        self.assertIn(self.key(), ids)
        self.assertFalse(set(ended) & set(ids))
        shown = json.loads(self.ok("job", "status", job, "--instance", self.selector))
        self.assertEqual((shown["work"]["status"], shown["work"]["phase"]), ("open", "parked"))

    def assert_reopens(self, earlier):
        """`job open-host-run J` reopens: HOST again everywhere; the ended Runs keep their records; a TUI selection follows."""
        job = self.display(1)
        before = {run: self.host(run) for run in earlier}
        again = self.open_host("Back on the host")
        self.assertNotIn(again, earlier)
        self.assertIsNone(self.host(again)["closure"])
        self.assertEqual({run: self.host(run) for run in earlier}, before)
        # 081: the reopened host Run's row leads with its Job's display ID, like every `status` row.
        self.assertIn("Job " + job + " B | Fixture project | Fixture team: MANUAL OPEN   HOST", self.ok("status", "--instance", self.selector))
        self.assertIn("HOST", self.viewer_row())
        view = self.tui()
        self.assertIn(again, view.ids())
        self.assertEqual(job_tui.settle(job_tui.State(job_id=self.key()), view).job_id, again)
        return again

    def test_one_open_host_run_cancel_names_end_which_parks_the_job_and_reopen_works(self):
        job = self.display(1)
        self.ok("job", "label", job, "--instance", self.selector, "--label", "later", "--request-id", str(uuid4()))
        labelled = self.labels()
        self.assertIn("later", labelled)
        run = self.open_host()
        self.assertIn("MANUAL OPEN   HOST", self.ok("status", "--instance", self.selector))
        end = self.cancel_names_end_and_close([run])
        # The printed exit runs as printed through the installed dispatcher.
        self.assertEqual(self.ok(*end[1:]).strip(), job + ": ended host Run " + run + "; the Job stays open")
        self.assert_parked([run])
        self.assertEqual(self.labels(), labelled)
        self.assertEqual(self.host(run)["phases"][0]["finish"]["evidence"], ["Job " + job + " host Run ended; the Job stays open"])
        # A1: a rerun finds nothing open, exits 0 and records nothing.
        ended = self.host(run)
        self.assertEqual(json.loads(self.ok(*end[1:], "--json"))["ended"], [])
        self.assertEqual(self.host(run), ended)
        # Reopen, then end again with a reason.
        again = self.assert_reopens([run])
        out = json.loads(self.ok("job", "end-host-run", job, "--instance", self.selector, "--reason", "Paused again", "--json"))
        self.assertEqual(out["ended"], [again])
        self.assertEqual(self.host(again)["closure"]["comment"], "Paused again")
        self.assert_parked([run, again])
        self.assertEqual(self.labels(), labelled)

    def test_two_open_host_runs_cancel_names_end_which_ends_both_and_reopen_works(self):
        job = self.display(1)
        runs = sorted([self.open_host("First host fix"), self.open_host("Second host fix")])
        end = self.cancel_names_end_and_close(runs)
        code, out, err = self.stack("job", "cancel", job, "--instance", self.selector, "--reason", "not now")
        self.assertIn("Runs " + ", ".join(runs) + " are Job " + job + "'s open host Runs", err)
        self.assertEqual(sorted(json.loads(self.ok(*end[1:], "--json"))["ended"]), runs)
        self.assert_parked(runs)
        self.assertEqual(json.loads(self.ok(*end[1:], "--json"))["ended"], [])
        self.assert_reopens(runs)

    def test_a_closed_job_is_refused_naming_archive_as_its_exit(self):
        job = self.display(1)
        run = self.open_host()
        self.satisfied_elsewhere()
        code, out, err = self.stack("job", "end-host-run", job, "--instance", self.selector)
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn("is already closed (satisfied-elsewhere)", err)
        [archive], [] = self.exits(err)
        self.assertEqual(archive, ["baton-v12-stack", "job", "archive", job, "--instance", self.selector])
        self.assertIsNone(self.host(run)["closure"])
        self.ok(*archive[1:])
        self.assertIsNotNone(self.host(run)["closure"])


def _keys(value):
    """Every mapping key in a JSON document, recursively."""
    if isinstance(value, dict):
        return [key for key in value] + [inner for one in value.values() for inner in _keys(one)]
    if isinstance(value, list):
        return [inner for one in value for inner in _keys(one)]
    return []


def command_errors_named(step):
    from tools import command_errors
    return command_errors.named(step["command"], step.get("fill") or ())


class JobFinish(JobArchiveCase):
    """059 (owner ruling 2026-12-16): `job finish J`, `job archive J` and
    `job restore J` take only the Job ID; reruns answer "already ..." (exit 0)
    and anything unprovable refuses naming the one missing operand. Real stores,
    real Git repositories and the installed router; the accepted-candidate and
    retained-checkpoint readers are simulated (as in the 04D proof tests)."""

    COMMIT = HostJobArchive.COMMIT
    stack = HostJobArchive.stack
    host_run = HostJobArchive.host_run
    satisfied_elsewhere = HostJobArchive.satisfied_elsewhere

    def git(self, repo, *args):
        import subprocess
        env = dict(os.environ, GIT_AUTHOR_NAME="Fixture", GIT_AUTHOR_EMAIL="f@example.invalid",
                   GIT_COMMITTER_NAME="Fixture", GIT_COMMITTER_EMAIL="f@example.invalid", GIT_CONFIG_NOSYSTEM="1")
        return subprocess.run(["git", "-C", str(repo), *args], env=env, check=True, capture_output=True, text=True).stdout.strip()

    def land(self, subject, name="fix.txt", data="fixed\n"):
        """A commit on the Job's source repository's current branch."""
        Path(self.source, name).write_text(data)
        self.git(self.source, "add", "-A")
        self.git(self.source, "commit", "-qm", subject)
        return self.git(self.source, "rev-parse", "HEAD")

    def cmd(self, verb, *argv):
        return self.stack("job", verb, self.display(1), "--instance", self.selector, *argv)

    def finish(self, *argv):
        code, out, err = self.cmd("finish", "--json", *argv)
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def closure(self):
        with Authority.open_readonly(self.owned["authority_store"]) as authority:
            return authority.project_work(self.captures[1]["work_id"])

    def grant(self):
        with Authority.open(self.owned["authority_store"]) as authority:
            scope = authority.project_work(self.captures[1]["work_id"])["scope"]
            if not authority.holds_capability("baton.slaw", "close", scope=scope):
                authority.grant_capability("baton.slaw", "close", scope=scope)

    def assert_archived(self):
        store, _ = self.rows()
        self.assertTrue(job_archive.states(store)[self.captures[1]["work_id"]]["archived"])

    def test_a_host_fix_finishes_with_only_j_from_its_host_phase_commit_and_reruns(self):
        self.grant()
        commit = self.land("Host fix")
        run = self.host_run()
        code, out, said = self.outcome("finish-host-phase", "--instance", self.selector, "--job", run, "--phase", "implementation",
                                       "--outcome", "success", "--evidence", "commit " + commit, "--note", "Landed")
        self.assertEqual(code, 0, said)
        answer = self.finish()
        self.assertEqual((answer["outcome"], answer["commit"], answer["evidence_from"], answer["archived"]),
                         ("satisfied-elsewhere", commit, "host phase", True))
        self.assertTrue(answer["request_id_generated"])
        self.assertEqual((self.closure()["status"], self.closure()["outcome"]), ("closed", "satisfied-elsewhere"))
        self.assert_archived()
        again = self.finish()
        self.assertEqual(again["result"], "already finished and archived")

    def dependent(self):
        """0AK: Work A (captures[0]) requires the finished Job B (captures[1])."""
        out = io.StringIO()
        self.assertEqual(prerequisite_command.main(["prerequisite", "add", "--work", self.captures[0]["work_id"], "--requires",
                                                    self.captures[1]["work_id"], "--request-id", str(uuid4()), "--instance", self.selector],
                                                   stream=out), 0)
        return json.loads(out.getvalue())

    def released(self):
        out = io.StringIO()
        self.assertEqual(prerequisite_command.main(["prerequisites", "--work", self.captures[0]["work_id"], "--instance", self.selector], stream=out), 0)
        return json.loads(out.getvalue())["ready"]

    def run_release(self, step):
        """Run a named release exactly as printed, its one template word filled."""
        words = [self.display(1) + " delivered on main" if word == "<reason>" else word for word in step["command"][1:]]
        code, out, err = self.stack(*words)
        self.assertEqual(code, 0, err)

    def test_0ak_a_satisfied_elsewhere_finish_names_mark_done_for_its_waiting_dependents(self):
        """0AK (review r1 2/D): `job finish J --commit` does not satisfy J's dependents; its output names the
        command-table `job mark-done J --run R` (with a request id), which runs as printed and releases them."""
        from unittest import mock
        from tools import instance, job_finish
        self.grant()
        self.dependent()
        self.start()
        with mock.patch.object(instance, "own_selector", return_value=self.selector):
            self.assertEqual(self.stack("job", "cancel", self.display(1), "--reason", "fix landed elsewhere")[0], 0)
        answer = self.finish("--commit", self.land("The fix landed by hand"))
        self.assertEqual(answer["outcome"], "satisfied-elsewhere")
        self.assertEqual(answer["waiting_dependents"], [self.display(0)])
        [step] = answer["releases"]
        self.assertEqual(step["command"][1:8], ["job", "mark-done", self.display(1), "--run", self.job, "--instance", self.selector])
        self.assertEqual((step["command"][8], step["command"][10:], step["fill"]), ("--request-id", ["--reason", "<reason>"], ["<reason>"]))
        said = job_finish._human(answer)
        self.assertIn("note: " + self.display(0) + " still waits on " + self.display(1) + ": only an integration or `job mark-done`", said)
        self.assertIn(command_errors_named(step), said)
        # A lost first reply: the archived replay says it too.
        again = self.finish()
        self.assertEqual((again["result"], again["waiting_dependents"]), ("already finished and archived", [self.display(0)]))
        self.assertFalse(self.released())
        self.run_release(step)
        self.assertTrue(self.released())
        self.assertNotIn("releases", self.finish())

    def test_0ak_a_host_only_job_names_the_edge_removal(self):
        """0AK (review r1 2): a Job with host Runs only has no Run `job mark-done` can mark; the dependent's edge removal
        is named instead, and runs as printed."""
        self.grant()
        edge = self.dependent()
        # Review r2 (2): the dependent is already scheduled, waiting on this Job (`--source-base ready`).
        waiting = self.start(work=self.captures[0]["work_id"], job_id=str(uuid4()), request_file=str(Path(self.root, "a-lane.json")),
                             source_commit=None, source_base="ready")
        self.assertEqual(waiting["state"], "waiting")
        self.host_run()
        answer = self.finish("--commit", self.land("Unnamed host fix"))
        [step] = answer["releases"]
        self.assertEqual(step["command"][1:8], ["job", "prerequisite", "remove", self.display(0), "--edge", edge["edge_id"], "--instance"])
        self.assertEqual(step["command"][9], "--request-id")
        self.run_release(step)
        self.assertTrue(self.released())

    def test_0ak_an_unread_dependents_list_is_said_with_its_command(self):
        """0AK (review r2 EDGE): a release that could not be worked out is said in the human line, never only in JSON."""
        from unittest import mock
        from tools import job_finish
        self.grant()
        self.dependent()
        self.host_run()
        with mock.patch.object(job_finish, "_waiting_dependents", side_effect=OSError("gone")):
            answer = self.finish("--commit", self.land("Unnamed host fix"))
        self.assertEqual(answer["dependents_unread"], "OSError: gone")
        said = job_finish._human(answer)
        self.assertIn("could not be read (OSError: gone); list them with `", said)
        self.assertIn(" job dependents " + self.display(1) + " --instance " + self.selector + "`", said)

    def test_0ak_a_finish_without_dependents_names_no_release(self):
        self.grant()
        self.host_run()
        answer = self.finish("--commit", self.land("Unnamed host fix"))
        self.assertNotIn("releases", answer)
        self.assertNotIn("dependents_unread", answer)

    def test_a_host_fix_finishes_from_a_main_commit_naming_the_job(self):
        self.grant()
        self.host_run()
        self.land("Another fix (0ZZ)", name="other.txt")
        commit = self.land("A batch of host fixes (" + self.display(0) + ", " + self.display(1) + ")")
        answer = self.finish()
        self.assertEqual((answer["outcome"], answer["commit"], answer["evidence_from"]), ("satisfied-elsewhere", commit, "commit subject"))
        self.assertEqual(answer["matched_subject"], "A batch of host fixes (" + self.display(0) + ", " + self.display(1) + ")")
        self.assert_archived()

    def test_an_unprovable_host_fix_refuses_naming_the_one_missing_operand(self):
        self.grant()
        run = self.host_run()
        self.land("Unrelated (0ZZ)")
        code, out, err = self.cmd("finish")
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn("baton-v12-stack job finish " + self.display(1) + " --instance " + self.selector + " --commit '<commit>'", err)
        self.assertIn("nothing was done", err)
        self.assertEqual(self.closure()["status"], "open")
        self.assertIsNone(HostJobArchive.host(self, run)["closure"])
        # Naming it finishes: the printed Commit exit, run as printed.
        commit = self.land("The fix", name="named.txt")
        [(argv, code, out, said)] = RunCompletion.replay(self, err, "--commit", commit=commit, path=str(self.source))
        self.assertEqual(code, 0, said)
        self.assertIn(commit, self.closure()["rationale"])
        self.assert_archived()

    def test_an_already_closed_job_just_archives(self):
        self.host_run()
        self.satisfied_elsewhere()
        answer = self.finish()
        self.assertEqual((answer["result"], answer["archived"]), ("already closed", True))
        self.assert_archived()

    def candidate(self, subject, rename=False):
        """A Run with an accepted candidate (simulated readers) and its bytes landed on main.
        07A: `rename` also moves a file in the candidate, so Git's default diff detects a rename."""
        import shutil
        from unittest import mock
        from baton_v12.checkpoint_profiles import GIT_PROFILE
        from baton_v12.contracts import digest
        from baton_v12.job_manager import job_integration
        from baton_v12.worker_manager import review_cycles
        from tests.job_manager.test_job_integration import PHASES, verdict
        self.start()
        line = Path(self.root, "line")
        shutil.rmtree(line, ignore_errors=True)
        self.git(self.source, "clone", "-q", str(self.source), str(line))
        paths = ["reviewed.txt"]
        if rename:
            Path(line, "moved-from.txt").write_text("".join("line %d of a file the candidate renames\n" % at for at in range(200)))
            self.git(line, "add", "-A")
            self.git(line, "commit", "-qm", "before the candidate")
            paths = ["moved-from.txt", "moved-to.txt", "reviewed.txt"]
        base = self.git(line, "rev-parse", "HEAD")
        if rename:
            self.git(line, "mv", "moved-from.txt", "moved-to.txt")
        Path(line, "reviewed.txt").write_text("reviewed bytes\n")
        self.git(line, "add", "-A")
        self.git(line, "commit", "-qm", "candidate")
        head = self.git(line, "rev-parse", "HEAD")
        self.git(line, "update-ref", "refs/checkpoints/reviewed", head)
        tree = self.git(line, "rev-parse", "HEAD^{tree}")
        evidence = {"base": base, "head": head, "tree": tree, "paths": paths, "path_set_digest": digest(paths),
                    "profile": GIT_PROFILE, "reference": "refs/checkpoints/reviewed"}
        eligible = {"line_id": "line-a", "checkpoint_id": "checkpoint-a", "verdict_id": "verdict-a",
                    "checkpoint_digest": "sha256:retained", "evidence": evidence}
        accepted = verdict(base_object=base, head_object=head, tree_object=tree)
        for patch in (mock.patch.object(job_integration, "accepted_candidate", side_effect=lambda *a: (PHASES, dict(accepted))),
                      mock.patch.object(review_cycles, "integration_checkpoint", side_effect=lambda *a: eligible),
                      mock.patch.object(review_cycles, "line_of", return_value={"line_path": str(line)})):
            patch.start()
            self.addCleanup(patch.stop)
        landed = self.land(subject, name="reviewed.txt", data="reviewed bytes\n") if subject else None
        return head, landed

    def test_an_accepted_baton_candidate_on_main_is_recorded_integrated_and_archived(self):
        head, landed = self.candidate("Batch commit (" + self.display(1) + ", 0ZZ)")
        decided = json.loads(self.cmd("decisions")[1])
        self.assertEqual(decided["owner_action"], "integration-due")
        self.assertEqual(decided["run"]["accepted_candidate"], head)
        # 08A (PushCoin D52): the hint names the proven order -- candidate diff, one commit, record-integration with
        # this candidate, then finish -- each as a command rendered from its argv.
        due = decided["due"]
        steps = ["`baton-v12-stack job candidate " + self.display(1) + " --diff '<file>'`", "one commit for this Job",
                 "`baton-v12-stack job record-integration " + self.display(1) + " --candidate " + head
                 + " --commit '<commit>' --repository '<repository>'`", "`--reference refs/heads/main`",
                 "which closes and archives the Job"]
        at = [due.index(one) for one in steps]
        self.assertEqual(at, sorted(at), due)
        self.grant()
        answer = self.finish()
        self.assertEqual((answer["outcome"], answer["run"], answer["candidate"], answer["commit"]), ("integrated", self.job_id(), head, landed))
        self.assert_closed_on(landed, head)
        self.assert_archived()
        self.assertEqual(self.finish()["result"], "already finished and archived")

    def job_id(self):
        return self.job

    # -- 093 (PushCoin D57, owner 2026-12-22): record-integration then finish ends CLOSED and archived ------------------

    def record_integration(self, head, landed, closing=True):
        """`job record-integration J`: (stdout, stderr). stdout is the integration receipt alone; 0A8's closure is said
        on stderr. `closing=False` is an earlier release's record, which left the Job open (SIMULATED: the closure step
        does nothing)."""
        import contextlib
        from unittest import mock
        from tools import job_finish
        kept = contextlib.nullcontext() if closing else mock.patch.object(
            job_finish, "after_integration", side_effect=lambda *a, **kw: dict(job=self.display(1), closed=False, archived=False,
                                                                                 reason="an earlier release", exits=[]))
        with kept:
            code, out, err = self.stack("job", "record-integration", self.display(1), "--instance", self.selector, "--candidate", head,
                                        "--commit", landed, "--repository", str(self.source), "--reference",
                                        "refs/heads/" + self.git(self.source, "symbolic-ref", "--short", "HEAD"))
        self.assertEqual(code, 0, err)
        json.loads(out)  # one JSON line: the receipt
        return out, err

    def assert_closed_on(self, landed, head, archived=True):
        """Closed SATISFYING on the recorded integration (its receipt the acceptance), and archived, in the Authority,
        `job status` and `status`."""
        from tools import disposition_command
        work = self.closure()
        self.assertEqual((work["status"], work["outcome"]), ("closed", "satisfying"))
        prose, accepted = disposition_command._rationale_parts(work["rationale"])
        self.assertTrue(prose.startswith("Integrated as " + landed + " (recorded by baton.slaw with job record-integration at "), prose)
        self.assertNotIn(head, prose)
        self.assertNotIn(self.job, prose)
        self.assertEqual((accepted["schema"], accepted["run"], accepted["candidate"], accepted["commit"]),
                         (disposition_command.RUN_ACCEPTANCE_SCHEMA, self.job, head, landed))
        shown = json.loads(self.stack("job", "status", self.display(1), "--instance", self.selector)[1])
        self.assertEqual((shown["work"]["status"], shown["work"]["outcome"], shown["archive"]["archived"]), ("closed", "satisfying", archived))
        code, out, err = installed_command("status", "--instance", self.selector, "--json", "--archive", "all")
        self.assertEqual(code, 0, err)
        document = json.loads(out)
        [row] = [one for one in document["works"] if one["work_id"] == work["work_id"]]
        self.assertEqual((row["status"], row["archived"]), ("closed", archived))
        self.assertEqual({one["archived"] for one in document["job_rows"] if one["work_id"] == work["work_id"]}, {archived})

    def test_0a8_record_integration_closes_and_archives_the_job_and_a_replay_answers_the_closed_job(self):
        """0A8 (Drift 00K): a successful record-integration closes the Job satisfying on that recorded integration and
        archives it -- the one `job finish` closure -- in the same command; a replay answers the closed Job."""
        head, landed = self.candidate("Integrate (" + self.display(1) + ")")
        self.grant()
        # Review r1 #1: `job close --integration-run R` closes satisfying only on a RECORDED integration: before one,
        # the Run is not terminal, and the operand takes no other acceptance.
        close = ("close", "--participant", "baton.slaw", "--request-id", str(uuid4()), "--outcome", "satisfying",
                 "--integration-run", self.job, "--rationale", "integrated")
        code, out, err = self.cmd(*close)
        self.assertEqual(code, 2, err)
        self.assertIn("Run " + self.job + " of Job " + self.display(1) + " has no recorded integration (`job record-integration`); "
                      "nothing was closed", err)
        code, out, err = self.cmd(*close[:-2], "--proposal", "p", "--rationale", "integrated")
        self.assertEqual(code, 2, err)
        self.assertIn("--integration-run closes --outcome satisfying on the Run's recorded integration alone, not with --proposal", err)
        self.assertEqual(self.closure()["status"], "open")
        # The router's own Job resolution is the one closed: the Run-to-Job reader is never needed (review r1 #4).
        from unittest import mock
        from tools import cli_renames
        with mock.patch.object(cli_renames, "_job_of_run", return_value=None):
            out, err = self.record_integration(head, landed)
        self.assertEqual(err.strip(), self.display(1) + ": finished: integrated at " + landed[:8] + " (accepted candidate), archived")
        self.assertEqual(json.loads(out)["job_id"], self.job)
        self.assert_closed_on(landed, head)
        self.assert_archived()
        # A replay prints the byte-identical receipt and answers the closed, archived Job.
        again, err = self.record_integration(head, landed)
        self.assertEqual(again, out)
        self.assertEqual(err.strip(), self.display(1) + ": already finished and archived")
        self.assertEqual(self.finish()["result"], "already finished and archived")
        self.assert_closed_on(landed, head)
        # Review r1 EDGE: restored, then replayed -- the archive receipt replays but the Job stays visible: said so.
        self.assertEqual(self.cmd("restore", "--request-id", str(uuid4()))[0], 0)
        again, err = self.record_integration(head, landed)
        self.assertEqual(again, out)
        self.assert_restored_replay(err)
        self.assert_closed_on(landed, head, archived=False)

    def assert_restored_replay(self, err):
        """A replay on a closed, restored Job answers it and offers `job archive J` as a command with its instance,
        never archiving it again (review r2 EDGEs)."""
        lines = err.strip().splitlines()
        self.assertEqual(lines[0], self.display(1) + ": already closed; not archived (restored)")
        self.assertTrue(lines[-1].endswith("baton-v12-stack job archive " + self.display(1) + " --instance " + self.selector), lines)
        store, _ = self.rows()
        self.assertFalse(job_archive.states(store)[self.captures[1]["work_id"]]["archived"])

    def test_0a8_record_integration_with_a_run_not_terminal_records_and_names_its_exit_and_job_finish(self):
        """0A8: another Run of the Job is still live (SIMULATED at the one unfinished-Run reader) -- nothing is closed or
        archived; the answer names that Run's exit and `job finish J`."""
        from unittest import mock
        from tools import job_command
        head, landed = self.candidate("Integrate (" + self.display(1) + ")")
        self.grant()
        with mock.patch.object(job_command, "unfinished_runs", return_value=[("run-other", True)]), \
                mock.patch.object(job_command, "require_cleaned"):
            out, err = self.record_integration(head, landed)
        receipt = out
        self.assertIn("recorded; Job " + self.display(1) + " is not closed yet: Job " + self.display(1)
                      + " cannot be closed while a Run is not terminal: Run run-other is live", err)
        commands = [line for line in err.splitlines() if "baton-v12-stack " in line and not line.startswith("recorded")]
        self.assertEqual([line[line.index("baton-v12-stack "):].split()[:2] for line in commands],
                         [["baton-v12-stack", "job"]] * 2)
        self.assertIn("job cancel " + self.display(1) + " --run run-other", commands[0])
        self.assertTrue(commands[-1].endswith("baton-v12-stack job finish " + self.display(1) + " --instance " + self.selector), commands)
        self.assertEqual(json.loads(out)["job_id"], self.job)  # the integration receipt itself stays recorded
        self.assertEqual(self.closure()["status"], "open")
        store, _ = self.rows()
        self.assertFalse(job_archive.states(store).get(self.captures[1]["work_id"], {}).get("archived"))
        # An integrated Job not yet closed exports as it is (open), never closed by the export (093 review r1).
        place = os.path.join(self.root, "export-open-0a8.json")
        self.assertEqual(self.stack("job", "export", "--instance", self.selector, "--output", place)[0], 0)
        [carried] = [one for one in json.loads(Path(place).read_text())["jobs"] if one["job_id"] == self.captures[1]["work_id"]]
        self.assertEqual((carried["state"], carried.get("archived_at")), ("open", None))
        # Once that Run is terminal (the simulation lifted), the printed `job finish J` closes and archives, as printed.
        [(argv, code, out, err)] = RunCompletion.replay(self, err, "job finish")
        self.assertEqual((code, out), (0, self.display(1) + ": finished: integrated at " + landed[:8] + " (accepted candidate), archived\n"), err)
        self.assert_closed_on(landed, head)
        self.assert_archived()
        # Review r2 EDGE: that standalone finish used its own archive request id; restored, then a record-integration
        # replay answers the closed Job and never archives it again.
        self.assertEqual(self.cmd("restore", "--request-id", str(uuid4()))[0], 0)
        out, err = self.record_integration(head, landed)
        self.assertEqual(out, receipt)
        self.assert_restored_replay(err)

    def test_0a8_an_unreadable_closure_state_keeps_the_job_finish_exit(self):
        """Review r2 #4: the closure refused AND its state readback fails (SIMULATED OSError at the archive reader): the
        record stands and stderr still names `job finish J`."""
        from unittest import mock
        from tools import job_command, job_finish
        head, landed = self.candidate("Integrate (" + self.display(1) + ")")
        self.grant()
        with mock.patch.object(job_command, "unfinished_runs", return_value=[("run-other", True)]), \
                mock.patch.object(job_command, "require_cleaned"), \
                mock.patch.object(job_finish, "_archived", side_effect=OSError("store unreadable")):
            out, err = self.record_integration(head, landed)
        self.assertEqual(json.loads(out)["job_id"], self.job)
        self.assertIn("recorded; Job " + self.display(1) + " is not closed yet: store unreadable", err)
        self.assertTrue(err.strip().splitlines()[-1].endswith("baton-v12-stack job finish " + self.display(1) + " --instance " + self.selector), err)
        self.assertEqual(self.closure()["status"], "open")

    def test_0a8_an_archive_refused_after_the_closure_says_closed_not_archived(self):
        """Review r1/r2 C-a: the close succeeds, the archive refuses (SIMULATED at the one archive step): stderr says the
        Job is closed but not archived, and names `job finish J`, which then archives it."""
        from unittest import mock
        from tools import command_errors, job_finish
        head, landed = self.candidate("Integrate (" + self.display(1) + ")")
        self.grant()
        with mock.patch.object(job_finish, "_visibility", side_effect=command_errors.CommandRefusal("archive refused")):
            out, err = self.record_integration(head, landed)
        self.assertIn("recorded; Job " + self.display(1) + " is closed but not archived: archive refused", err)
        self.assertEqual(self.closure()["status"], "closed")
        [(argv, code, out, said)] = RunCompletion.replay(self, err, "job finish")
        self.assertEqual(code, 0, said)
        self.assert_closed_on(landed, head)
        self.assert_archived()

    def test_093_an_acceptance_line_of_no_known_schema_is_prose(self):
        """Review r2 EDGE: a (loaded) rationale whose acceptance line names no known schema -- a list, say -- is prose,
        never a crash of the reader export and pending share."""
        from tools import disposition_command
        for schema in ([], {}, 7, "other"):
            stored = "owner prose\n\n" + disposition_command.ACCEPTANCE_MARKER + json.dumps({"schema": schema})
            self.assertEqual(disposition_command._rationale_parts(stored), (stored, None))

    def test_093_job_close_integration_run_by_a_participant_without_close_names_the_owner_retry_which_closes(self):
        """Review r2 K: the owner retry a close-grant refusal prints keeps --integration-run, and runs as printed."""
        head, landed = self.candidate("Integrate (" + self.display(1) + ")")
        self.grant()
        self.record_integration(head, landed, closing=False)
        code, out, err = self.cmd("close", "--participant", "baton.nobody", "--request-id", str(uuid4()), "--outcome", "satisfying",
                                  "--integration-run", self.job, "--rationale", "Integrated as " + landed)
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn("does not hold the close capability", err)
        self.assertEqual(self.closure()["status"], "open")
        [(argv, code, out, said)] = RunCompletion.replay(self, err, "--integration-run")
        self.assertEqual(code, 0, said)
        self.assertIn(self.job, argv)
        work = self.closure()
        self.assertEqual((work["status"], work["outcome"]), ("closed", "satisfying"))
        self.assertEqual(self.finish()["result"], "already closed")
        self.assert_archived()

    def test_093_an_archived_open_integrated_job_is_closed_by_finish_and_exports_closed_archived(self):
        """The 12.14.2/12.14.4 shape: record-integration, then an archive that left the Job open. `job finish J` (no
        --message) closes it on the recorded integration and keeps it archived; before that, `job export` carries it
        closed and archived, and `job load` loads it so."""
        from tests.tools.test_job_export import ExportAndLoad
        head, landed = self.candidate("Integrate (" + self.display(1) + ")")
        self.grant()
        self.record_integration(head, landed, closing=False)
        code, out, err = self.cmd("archive", "--request-id", str(uuid4()))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.closure()["status"], "open")
        self.assert_archived()
        place = os.path.join(self.root, "export-093.json")
        code, out, err = self.stack("job", "export", "--instance", self.selector, "--output", place)
        self.assertEqual(code, 0, err)
        [carried] = [one for one in json.loads(Path(place).read_text())["jobs"] if one["job_id"] == self.captures[1]["work_id"]]
        self.assertEqual((carried["state"], carried["outcome"], carried["evidence"]), ("closed", "satisfying", None))
        self.assertTrue(carried["rationale"].startswith("Integrated as " + landed + " (recorded by "), carried["rationale"])
        self.assertNotIn(head, carried["rationale"])
        self.assertNotIn(self.job, carried["rationale"])
        shown = json.loads(self.stack("job", "status", self.display(1), "--instance", self.selector)[1])
        self.assertEqual((shown["work"]["status"], shown["archive"]["archived"]), ("open", True))
        archived_at = job_archive.states(self.rows()[0])[self.captures[1]["work_id"]]["recorded_at"]
        self.assertEqual(carried["archived_at"], archived_at)
        answer = self.finish()
        self.assertEqual((answer["outcome"], answer["commit"], answer["evidence_from"], answer["result"], answer["archive"]),
                         ("integrated", landed, "recorded integration", "finished", None))
        self.assert_closed_on(landed, head)
        self.assert_archived()
        self.assertEqual(self.finish()["result"], "already finished and archived")
        # The finished Job exports exactly as the repaired export carried it: the round trip of an integrated Job.
        again = os.path.join(self.root, "export-093-again.json")
        code, out, err = self.stack("job", "export", "--instance", self.selector, "--output", again)
        self.assertEqual(code, 0, err)
        self.assertIn(carried, json.loads(Path(again).read_text())["jobs"])
        # The exported file loads it closed and archived at its source time, into a fresh instance.
        self.works = lambda selector: ExportAndLoad.works(self, selector)
        del self.job  # the Run id this case kept; the installer fixture's own `job` document builder is needed again
        fresh = ExportAndLoad.fresh_instance(self)
        self.NAMED = ExportAndLoad.NAMED  # 084S: a Job that never had a Run is named a template before the load
        ExportAndLoad.named(self, place)
        code, out, err = self.stack("job", "load", "--instance", fresh, "--input", place, "--request-id", str(uuid4()))
        self.assertEqual(code, 0, err)
        self.assertRegex(out, "loaded closed, archived Job .*" + self.captures[1]["work_id"])
        loaded = ExportAndLoad.works(self, fresh)[self.captures[1]["work_id"]]
        self.assertEqual((loaded["status"], loaded["outcome"]), ("closed", "satisfying"))
        self.assertEqual(ExportAndLoad.archived(self, fresh)[self.captures[1]["work_id"]], (True, archived_at))

    # 07A: `job candidate J --diff FILE` -- the accepted candidate's exact bytes, read-only.
    def out_dir(self):
        import tempfile
        place = tempfile.mkdtemp(prefix="v12-07A-out-")
        self.addCleanup(__import__("shutil").rmtree, place, True)
        return Path(place)

    def candidate_refused(self, target, *needles):
        code, out, err = self.cmd("candidate", "--diff", str(target))
        self.assertEqual((code, out), (2, ""), err)
        for needle in ("nothing was written",) + needles:
            self.assertIn(needle, err)
        self.assertFalse(os.path.lexists(target))
        return err

    def assert_replace_fix(self, err):
        """The complete recovery, in order: cancel, confirm shutdown, replace with a request id."""
        cancel = "baton-v12-stack job cancel " + self.display(1) + " --run " + self.job + " --instance " + self.selector + " --reason REASON"
        confirm = "baton-v12-stack job cancel-status " + self.display(1) + " --run " + self.job + " --instance " + self.selector
        replace = "baton-v12-stack job replace-run " + self.display(1) + " --instance " + self.selector + " --expect-run " + self.job + " --request-id "
        at = [err.index(one) for one in (cancel, confirm, replace)]
        self.assertEqual(at, sorted(at), err)
        self.assertRegex(err, re.escape(replace) + r"[0-9a-f-]{36} --reason REASON")
        self.assertNotRegex(err, r"\bINTEGRATE\b")

    def test_candidate_writes_exactly_gits_default_binary_diff_even_for_a_rename_new_file_mode_0600(self):
        import hashlib
        import stat
        import subprocess
        head, _ = self.candidate(None, rename=True)
        line = Path(self.root, "line")
        base = self.git(line, "rev-parse", head + "^")
        refs = self.git(line, "for-each-ref")
        target = self.out_dir() / "candidate.diff"
        code, out, err = self.cmd("candidate", "--diff", str(target), "--json")
        self.assertEqual(code, 0, err)
        answer = json.loads(out)
        expected = subprocess.run(["git", "-C", str(line), "diff", "--binary", base, head], check=True, capture_output=True,
                                  env=dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null")).stdout
        self.assertIn(b"rename from moved-from.txt", expected)
        self.assertEqual(target.read_bytes(), expected)
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        self.assertEqual(answer["sha256"], hashlib.sha256(expected).hexdigest())
        self.assertEqual((answer["base"], answer["head"], answer["paths"], answer["run"], answer["job"]),
                         (base, head, ["moved-from.txt", "moved-to.txt", "reviewed.txt"], self.job, self.display(1)))
        # 08A (D52 addendum): the reviewed tree, so the owner can compare `git write-tree` before committing.
        self.assertEqual(answer["tree"], self.git(line, "rev-parse", head + "^{tree}"))
        self.assertEqual((answer["author"], answer["trailers"]), ("Fixture <f@example.invalid>", []))
        self.assertNotIn("bundle", answer)
        self.assertEqual(self.git(line, "for-each-ref"), refs)
        self.assertEqual([one.name for one in target.parent.iterdir()], ["candidate.diff"])
        # The default output is labelled lines carrying the same facts.
        again = target.parent / "again.diff"
        code, out, err = self.cmd("candidate", "--diff", str(again))
        self.assertEqual(code, 0, err)
        for fact in ("base:     " + base, "head:     " + head, "tree:     " + answer["tree"],
                     "author:   Fixture <f@example.invalid>", "  moved-to.txt",
                     "sha256:   " + answer["sha256"]):
            self.assertIn(fact, out.splitlines())
        self.assertEqual(again.read_bytes(), expected)

    def test_candidate_refuses_an_existing_file_and_a_file_inside_the_instance_writing_nothing(self):
        self.candidate(None)
        existing = self.out_dir() / "kept.diff"
        existing.write_bytes(b"the owner's own bytes")
        code, out, err = self.cmd("candidate", "--diff", str(existing))
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn("choose a new file or remove " + str(existing), err)
        self.assertEqual(existing.read_bytes(), b"the owner's own bytes")
        inside = Path(self.selector).parent / "candidate.diff"
        self.candidate_refused(inside, "is inside the instance directory")

    def test_candidate_without_an_accepted_candidate_refuses_naming_what_to_wait_for(self):
        self.start()
        err = self.candidate_refused(self.out_dir() / "none.diff", "has no accepted candidate yet", "shows INTEGRATE",
                                     "baton-v12-stack job status " + self.display(1) + " --instance " + self.selector)
        self.assertRegex(err, r"\bINTEGRATE\b")  # 0AM review r1: the word itself, never NOT INTEGRATED's substring
        self.assertNotIn("replace-run", err)

    # 08W (D55): a Run at its correction HOLD, and the read-only draft export.
    def held(self, reason="allowance-exhausted"):
        """A correction HOLD on this Job's Run whose producer stage is `code` (no fixed stage name). The hold
        record is SIMULATED at `correction_hold.current` (its real journal is tests.job_manager.test_correction_hold)."""
        from unittest import mock
        from baton_v12.job_manager import correction_hold
        from tests.job_manager import fixtures
        record = fixtures.hold_record(self.job, work_id=self.display(1), reason=reason)
        patch = mock.patch.object(correction_hold, "current", side_effect=lambda store, run: record if run == self.job else None)
        patch.start()
        self.addCleanup(patch.stop)
        return record

    def hold_lines(self):
        import shlex
        return [shlex.join(["baton-v12-stack", "run", "start-phase", self.job, "--instance", self.selector, "--phase", "code",
                            "--request-id", "<fresh-uuid>", "--body", "<guidance>"]),
                shlex.join(["baton-v12-stack", "run", "thread", "ruling", self.job, "--instance", self.selector, "--body",
                            "<revised direction>", "--request-id", "<fresh-uuid>"]),
                shlex.join(["baton-v12-stack", "job", "cancel", self.display(1), "--run", self.job, "--instance", self.selector,
                            "--reason", "<reason>"])]

    def test_08w_candidate_at_a_correction_hold_names_the_hold_and_its_three_exits_never_cancel_and_replace(self):
        from unittest import mock
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import job_integration
        self.start()
        self.held()
        # Job 00A at its hold: the review phase reads finished, so the old advice was cancel + replace-run.
        missing = ContractRefusal("refused", "precondition", "Job " + self.job + " " + job_integration.NO_ACCEPTED)
        with mock.patch.object(job_integration, "accepted_candidate", side_effect=missing):
            err = self.candidate_refused(self.out_dir() / "x.diff", "is held for the owner at a correction HOLD",
                                         "correction-round allowance is exhausted", *self.hold_lines())
        self.assertNotIn("replace-run", err)
        self.assertNotIn("finished without", err)
        self.assertNotIn("--phase implementation", err)
        self.assertIn("--draft", err)
        at = [err.index(one) for one in self.hold_lines()]
        self.assertEqual(at, sorted(at), err)

    def test_08w_decisions_at_a_correction_hold_owe_the_hold_not_a_verification(self):
        self.start()
        self.held("identical-resubmission")
        code, out, err = self.cmd("decisions")
        self.assertEqual(code, 0, err)
        decided = json.loads(out)
        self.assertEqual(decided["owner_action"], "correction-hold")
        self.assertIn("HOLDS for the owner", decided["due"])
        self.assertNotIn("verification", decided["due"])
        for line in self.hold_lines():
            self.assertIn(line, decided["due"])
        held = decided["run"]["correction_hold"]
        self.assertEqual((held["reason"], held["used"], held["allowance"], held["origin"]), ("identical-resubmission", 5, 5, "deployment"))
        self.assertEqual([__import__("shlex").join(one["command"]) for one in held["exits"]], self.hold_lines())
        self.assertEqual(held["exits"][0]["fill"], ["<fresh-uuid>", "<guidance>"])

    def draft_line(self, state="correction-ready", verdict=None):
        """A Run's line whose current checkpoint is a frozen, UNACCEPTED candidate; the line and checkpoint readers
        are SIMULATED (as `candidate` simulates the accepted verdict's), the line repository and Git are real."""
        import shutil
        from unittest import mock
        from baton_v12.checkpoint_profiles import GIT_PROFILE
        from baton_v12.contracts import digest
        from baton_v12.worker_manager import review_cycles
        line = Path(self.root, "line")
        shutil.rmtree(line, ignore_errors=True)
        self.git(self.source, "clone", "-q", str(self.source), str(line))
        base = self.git(line, "rev-parse", "HEAD")
        Path(line, "draft.txt").write_text("unaccepted bytes\n")
        self.git(line, "add", "-A")
        self.git(line, "commit", "-qm", "draft")
        head = self.git(line, "rev-parse", "HEAD")
        self.git(line, "update-ref", "refs/checkpoints/draft", head)
        evidence = {"base": base, "head": head, "tree": self.git(line, "rev-parse", "HEAD^{tree}"), "paths": ["draft.txt"],
                    "path_set_digest": digest(["draft.txt"]), "profile": GIT_PROFILE, "reference": "refs/checkpoints/draft"}
        lines = []
        def line_of(store, line_id):
            lines.append(line_id)
            return {"line_id": line_id, "line_path": str(line), "state": state, "current_checkpoint_id": "checkpoint-d"}
        for patch in (mock.patch.object(review_cycles, "line_of", side_effect=line_of),
                      mock.patch.object(review_cycles, "checkpoint_of", side_effect=lambda store, checkpoint: dict(
                          checkpoint_id=checkpoint, state="frozen", evidence=evidence)),
                      mock.patch.object(review_cycles, "current_verdict", side_effect=lambda store, checkpoint: verdict)):
            patch.start()
            self.addCleanup(patch.stop)
        return head, base, lines

    def test_08w_draft_writes_the_latest_unaccepted_candidate_labelled_and_record_integration_still_refuses_it(self):
        import hashlib
        import stat
        import subprocess
        self.start()
        self.held()
        head, base, lines = self.draft_line()
        target = self.out_dir() / "draft.diff"
        code, out, err = self.cmd("candidate", "--diff", str(target), "--draft", "--json")
        self.assertEqual(code, 0, err)
        answer = json.loads(out)
        expected = subprocess.run(["git", "-C", str(Path(self.root, "line")), "diff", "--binary", base, head], check=True,
                                  capture_output=True, env=dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null")).stdout
        self.assertEqual(target.read_bytes(), expected)
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        self.assertEqual((answer["accepted"], answer["importable"], answer["head"], answer["base"], answer["checkpoint"], answer["paths"]),
                         (False, False, head, base, "checkpoint-d", ["draft.txt"]))
        self.assertIn("NOT ACCEPTED, NOT IMPORTABLE", answer["label"])
        self.assertEqual(answer["sha256"], hashlib.sha256(expected).hexdigest())
        # The line is the Run's own (`owner_phase_start.selected_line`), never a directory search.
        self.assertEqual(set(lines), {answer["line"]})
        # The labelled lines say it first.
        again = target.parent / "again.diff"
        code, out, err = self.cmd("candidate", "--diff", str(again), "--draft")
        self.assertEqual(code, 0, err)
        self.assertTrue(out.splitlines()[0].startswith("DRAFT -- NOT ACCEPTED, NOT IMPORTABLE"), out)
        self.assertIn("latest unaccepted candidate on checkpoint-d", out)
        # Nothing was recorded, and record-integration still refuses the draft head: no accepted verdict holds it.
        code, out, err = self.stack("job", "record-integration", self.display(1), "--instance", self.selector, "--candidate", head,
                                    "--commit", self.git(self.source, "rev-parse", "HEAD"), "--repository", str(self.source),
                                    "--reference", "refs/heads/" + self.git(self.source, "symbolic-ref", "--short", "HEAD"))
        self.assertNotEqual(code, 0, err)
        self.assertEqual(out, "")
        self.assertIn("has phases that have not finished", err)

    def test_08w_draft_of_an_approved_checkpoint_on_a_correction_ready_line_is_not_called_unaccepted(self):
        # An approved design stays the line's current checkpoint while the line moves on: its verdict decides.
        self.start()
        self.draft_line(verdict={"verdict_id": "verdict-design", "disposition": "accepted"})
        target = self.out_dir() / "d.diff"
        code, out, err = self.cmd("candidate", "--diff", str(target), "--draft")
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn("is accepted by verdict verdict-design, not a draft; the Run has not frozen a newer candidate yet", err)
        # Never the ordinary export: it needs the code and delivery review phases this Run has not finished.
        self.assertNotIn("Accepted:", err)
        self.assertIn("baton-v12-stack job status " + self.display(1), err)
        self.assertFalse(os.path.lexists(target))

    def test_08w_a_cancellation_request_retires_the_hold_in_decisions_and_candidate(self):
        from baton_v12.job_manager import JobStore, cancellation
        self.start()
        self.held()
        with JobStore.open(self.owned["job_store"], authority_uuid=self.owned["authority_uuid"], incarnation="test",
                           clock=lambda: NOW) as jobs:
            cancellation.request(jobs, job_id=self.job, reason="owner")
        decided = json.loads(self.cmd("decisions")[1])
        self.assertNotEqual(decided["owner_action"], "correction-hold")
        self.assertNotIn("correction_hold", decided.get("run", {}))
        err = self.candidate_refused(self.out_dir() / "x.diff")
        self.assertNotIn("correction HOLD", err)

    def test_08w_draft_retry_of_an_existing_file_keeps_draft(self):
        self.start()
        self.draft_line()
        existing = self.out_dir() / "kept.diff"
        existing.write_bytes(b"the owner's own bytes")
        code, out, err = self.cmd("candidate", "--diff", str(existing), "--draft")
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn("--diff FILE --draft", err)
        self.assertEqual(existing.read_bytes(), b"the owner's own bytes")

    def test_08w_record_integration_refuses_a_completed_but_unaccepted_draft(self):
        """Every phase finished, the review did not accept: the draft head is still refused. The accepted-candidate
        reader is SIMULATED at its NO_ACCEPTED refusal (as in the 07A tests); the record path is real."""
        from unittest import mock
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import job_integration
        self.start()
        head, _, _ = self.draft_line()
        target = self.out_dir() / "draft.diff"
        self.assertEqual(self.cmd("candidate", "--diff", str(target), "--draft")[0], 0)
        missing = ContractRefusal("refused", "precondition", "Job " + self.job + " " + job_integration.NO_ACCEPTED)
        with mock.patch.object(job_integration, "accepted_candidate", side_effect=missing):
            code, out, err = self.stack("job", "record-integration", self.display(1), "--instance", self.selector, "--candidate", head,
                                        "--commit", self.git(self.source, "rev-parse", "HEAD"), "--repository", str(self.source),
                                        "--reference", "refs/heads/" + self.git(self.source, "symbolic-ref", "--short", "HEAD"))
        self.assertNotEqual(code, 0, err)
        self.assertEqual(out, "")
        self.assertIn(job_integration.NO_ACCEPTED, err)

    def test_08w_draft_of_an_accepted_line_names_the_accepted_export_and_writes_nothing(self):
        self.start()
        self.draft_line(state="accepted")
        target = self.out_dir() / "d.diff"
        code, out, err = self.cmd("candidate", "--diff", str(target), "--draft")
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn("is accepted, not a draft; write it as the accepted candidate; nothing was written", err)
        self.assertIn("baton-v12-stack job candidate " + self.display(1) + " --instance " + self.selector + " --diff FILE\n", err + "\n")
        self.assertFalse(os.path.lexists(target))

    def test_a_finished_run_whose_line_record_is_gone_refuses_with_the_replace_fix_not_a_wait(self):
        from unittest import mock
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import job_integration
        self.candidate(None)
        missing = ContractRefusal("refused", "precondition", "Job " + self.job + " " + job_integration.NO_ACCEPTED)
        with mock.patch.object(job_integration, "accepted_candidate", side_effect=missing):
            err = self.candidate_refused(self.out_dir() / "x.diff", "finished without an accepted, importable candidate")
        self.assert_replace_fix(err)

    def test_an_accepted_candidate_whose_line_record_is_gone_refuses_with_the_replace_fix(self):
        from unittest import mock
        from baton_v12.contracts import ContractRefusal
        from baton_v12.worker_manager import review_cycles
        self.candidate(None)
        with mock.patch.object(review_cycles, "integration_checkpoint",
                               side_effect=ContractRefusal("refused", "precondition", "no development line 'line-a'")):
            err = self.candidate_refused(self.out_dir() / "x.diff", "has no line record line-a holding it (no development line 'line-a')")
        self.assert_replace_fix(err)

    def assert_none_exit(self, err):
        """Round 3: no safe recovery -- a structured none-exit (no command), never replace-run."""
        from tools import job_observation
        self.assertIn("\nNone: no supported command recovers this safely: ", "\n" + err)
        self.assertNotIn(job_observation.COMMAND_FACT, err)
        self.assertNotIn("replace-run", err)

    def test_a_symlinked_or_gitless_line_repository_refuses_with_a_none_exit_and_never_discovers(self):
        import shutil
        from tools import job_finish
        self.candidate(None)
        line = Path(self.root, "line")
        moved = Path(self.root, "line-real")
        shutil.move(str(line), str(moved))
        os.symlink(str(moved), str(line))
        err = self.candidate_refused(self.out_dir() / "link.diff", "cannot be read from its line repository", "not a directory of its own")
        self.assert_none_exit(err)
        os.unlink(line)
        shutil.move(str(moved), str(line))
        # Without its own .git, host Git must not discover an enclosing repository.
        if not Path(self.root, ".git").exists():
            self.git(self.root, "init", "-q")
        shutil.move(str(line / ".git"), str(Path(self.root, "line.git-aside")))
        err = self.candidate_refused(self.out_dir() / "gitless.diff", "has no .git directory of its own")
        self.assert_none_exit(err)
        # The exits as data: one exit, its command None.
        self.assertEqual([one["command"] for one in [job_finish._candidate_refusal("x", job_finish._no_recovery("y")).exits][0]], [None])

    def test_a_deleted_line_repository_refuses_with_the_replace_fix(self):
        import shutil
        self.candidate(None)
        shutil.rmtree(Path(self.root, "line"))
        err = self.candidate_refused(self.out_dir() / "gone.diff", "cannot be read from its line repository", "is missing")
        self.assert_replace_fix(err)

    def test_the_callers_cwd_gitattributes_and_config_do_not_change_the_exported_bytes(self):
        import subprocess
        head, _ = self.candidate(None, rename=True)
        line = Path(self.root, "line")
        expected = subprocess.run(["git", "-C", str(line), "diff", "--binary", head + "^", head], check=True, capture_output=True,
                                  env=dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null")).stdout
        self.assertIn(b"+reviewed bytes", expected)
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        # A caller cwd that marks everything binary, then one that names a textconv driver its own config defines.
        for attributes, textconv in (("* -diff\n", None), ("* diff=evil\n", "tr a-z A-Z")):
            with self.subTest(attributes=attributes):
                caller = self.out_dir()
                self.git(caller, "init", "-q")
                Path(caller, ".gitattributes").write_text(attributes)
                if textconv:
                    self.git(caller, "config", "diff.evil.textconv", textconv)
                os.chdir(caller)
                target = self.out_dir() / "candidate.diff"
                code, out, err = self.cmd("candidate", "--diff", str(target))
                self.assertEqual(code, 0, err)
                self.assertEqual(target.read_bytes(), expected)

    def test_the_output_directory_swapped_for_a_link_into_the_instance_while_reading_is_refused(self):
        from unittest import mock
        from tools import job_finish
        self.candidate(None)
        parent = self.out_dir() / "out"
        parent.mkdir()
        aside = parent.parent / "out-aside"
        home = Path(os.path.realpath(Path(self.selector).parent))
        real = job_finish._line_git
        swapped = []

        def swap_then_read(*args, **kwargs):
            if not swapped:
                os.rename(parent, aside)
                os.symlink(str(home), str(parent))
                swapped.append(True)
            return real(*args, **kwargs)
        with mock.patch.object(job_finish, "_line_git", side_effect=swap_then_read):
            err = self.candidate_refused(parent / "candidate.diff", "changed while the candidate was read")
        self.assertFalse((home / "candidate.diff").exists())
        self.assertEqual(list(aside.iterdir()), [])

    def test_a_missing_or_unwritable_output_directory_refuses_naming_the_fix(self):
        self.candidate(None)
        missing = self.out_dir() / "not" / "yet"
        err = self.candidate_refused(missing / "candidate.diff", "cannot be opened", "create it or choose a writable one",
                                     "mkdir -p -- " + str(missing))
        self.assertFalse(missing.exists())
        if os.geteuid() != 0:
            locked = self.out_dir() / "locked"
            locked.mkdir()
            locked.chmod(0o500)
            self.addCleanup(locked.chmod, 0o700)
            self.candidate_refused(locked / "candidate.diff", "is not writable; choose a writable one")

    def test_job_status_json_names_ready_for_integration_and_the_candidate_command(self):
        from unittest import mock
        from tools import job_status
        from tests.job_manager.test_job_integration import verdict
        self.candidate(None)
        self.workspace_group()
        real = job_status.read_status  # 07F: `job status` reads as `status --json` does

        def accepted(*args, **kwargs):
            # Simulated as the readers above are: every phase finished and the review's verdict published.
            document = real(*args, **kwargs)
            for job in document["jobs"]:
                job["work_dependencies"] = dict(job.get("work_dependencies") or {}, open=True, state="prerequisites complete")
                for stage in job["stages"]:
                    stage["gates"] = [dict(gate, open=True, state="completed") for gate in stage.get("gates") or ()]
                    stage["state"] = "completed"
                    stage["attempt_id"] = stage.get("attempt_id") or "attempt-" + stage["kind"]
                    if stage["kind"] == "review":
                        stage["review_verdict"] = verdict(attempt_id=stage["attempt_id"], importable=True)
            return document
        with mock.patch.object(job_status, "read_status", side_effect=accepted):
            code, out, err = self.stack("job", "status", self.display(1), "--instance", self.selector)
        self.assertEqual(code, 0, err)
        runs = json.loads(out)["runs"]
        self.assertEqual([(one["run"], one["headline"]) for one in runs], [(self.job, "INTEGRATE")])
        self.assertIn("`baton-v12-stack job candidate " + self.display(1) + " --diff <file>`", runs[0]["reason"])

    def test_an_accepted_candidate_not_found_on_main_refuses_naming_commit(self):
        self.candidate(None)
        code, out, err = self.cmd("finish")
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn("names Job " + self.display(1), err)
        finish = "job finish " + self.display(1) + " --instance " + self.selector
        self.assertIn(finish + " --commit '<commit>' --repository '<path>'", err)
        self.assertIn("searched " + os.path.realpath(self.source), err)
        self.assertIn(finish + " --repository '<path>'", err)
        # 07H: the unsettled Run's own exit is named too (queued, so live: cancel).
        self.assertIn("job cancel " + self.display(1) + " --run " + self.job, err)
        # The printed Commit exit, run as printed with the commit that carries the reviewed bytes, integrates it.
        landed = self.land("Unnamed batch", name="reviewed.txt", data="reviewed bytes\n")
        [(argv, code, out, said)] = RunCompletion.replay(self, err, "--commit", commit=landed, path=str(self.source))
        self.assertEqual(code, 0, said)
        self.assertIn("integrated", out)
        self.assert_archived()

    def stale_mirror(self):
        """The Job's source becomes a stale mirror whose origin is the owner's
        repository, where main moves on (the live layout, 059 review)."""
        import shutil
        target = Path(self.root, "owner-main")
        shutil.rmtree(target, ignore_errors=True)
        self.git(self.source, "clone", "-q", str(self.source), str(target))
        self.git(self.source, "remote", "add", "origin", str(target))
        return target

    def land_in(self, repo, subject, name, data="fixed\n"):
        Path(repo, name).write_text(data)
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-qm", subject)
        return self.git(repo, "rev-parse", "HEAD")

    def test_a_stale_source_mirror_finds_main_through_its_origin_with_no_operands(self):
        self.grant()
        self.host_run()
        target = self.stale_mirror()
        commit = self.land_in(target, "Host fix (" + self.display(1) + ")", "fix.txt")
        with self.assertRaises(Exception):
            self.git(self.source, "cat-file", "-e", commit)
        answer = self.finish()
        self.assertEqual((answer["outcome"], answer["commit"], answer["repository"]), ("satisfied-elsewhere", commit, os.path.realpath(target)))
        self.assert_archived()

    def test_an_accepted_candidate_landed_on_main_behind_a_stale_mirror_is_integrated(self):
        head, _ = self.candidate(None)
        target = self.stale_mirror()
        landed = self.land_in(target, "Batch (" + self.display(1) + ")", "reviewed.txt", "reviewed bytes\n")
        answer = self.finish()
        self.assertEqual((answer["outcome"], answer["candidate"], answer["commit"], answer["repository"]),
                         ("integrated", head, landed, os.path.realpath(target)))

    def test_commit_absent_from_the_mirror_but_in_the_target_finishes(self):
        self.grant()
        self.host_run()
        target = self.stale_mirror()
        commit = self.land_in(target, "Unnamed host fix", "fix.txt")
        self.assertEqual(self.finish("--commit", commit[:12])["commit"], commit)

    def test_with_no_resolvable_main_the_refusal_names_repository_and_where_it_looked(self):
        self.grant()
        self.host_run()
        elsewhere = Path(self.root, "unrelated-main")
        self.git(self.source, "clone", "-q", str(self.source), str(elsewhere))
        commit = self.land_in(elsewhere, "The fix", "fix.txt")
        for argv in ((), ("--commit", commit)):
            with self.subTest(argv=argv):
                code, out, err = self.cmd("finish", *argv)
                self.assertEqual((code, out), (2, ""), err)
                self.assertIn("job finish " + self.display(1) + " --instance " + self.selector + " --repository '<path>'", err)
                self.assertIn("searched " + os.path.realpath(self.source), err)
        # Naming it (the printed Commit exit, run as printed) finishes, and the instance remembers it for the next finish.
        [(argv, code, out, said)] = RunCompletion.replay(self, err, "--commit", commit=commit, path=str(elsewhere))
        self.assertEqual(code, 0, said)
        self.assertIn(commit, self.closure()["rationale"])
        from tools import instance, job_finish
        self.assertEqual(job_finish.recorded_repository(instance.read(self.selector)), os.path.realpath(elsewhere))

    def test_main_naming_the_job_with_other_bytes_finishes_satisfied_elsewhere_via_the_named_command(self):
        # 07H (owner ruling 2026-12-18): finish never declines the candidate itself; it names the owner's
        # completion of the Run, then the finish with the commit; both run as printed.
        import shlex
        head, _ = self.candidate(None)
        RunCompletion.held(self)
        fixed = self.land_in(self.source, "Host-fixed instead (" + self.display(1) + ")", "reviewed.txt", "other bytes\n")
        code, out, err = self.cmd("finish")
        self.assertEqual((code, out), (2, ""), err)
        complete = shlex.join(["baton-v12-stack", "job", "complete-run", self.display(1), "--run", self.job, "--instance", self.selector,
                               "--message", "Delivered on main at " + fixed])
        named = ["job", "finish", self.display(1), "--commit", fixed, "--repository", os.path.realpath(self.source), "--instance", self.selector]
        self.assertIn(complete, err)
        self.assertIn(shlex.join(named), err)
        self.assertEqual(self.stack(*named)[0], 2)  # still refused until the Run is terminal
        ran = RunCompletion.replay(self, err)
        self.assertEqual([(argv[:2], code) for argv, code, _, _ in ran], [(["job", "complete-run"], 0), (["job", "finish"], 0)], ran)
        self.assertIn(fixed, self.closure()["rationale"])
        self.assert_archived()
        code, out, err = self.stack(*named, "--json")
        self.assertEqual((code, json.loads(out)["result"]), (0, "already finished and archived"), err)

    def test_the_commit_trailer_counts_only_this_jobs_id_in_the_final_parentheses(self):
        from tools import job_finish
        subject = "Closed Jobs archive in one step (050, 055, 05B, 059, 05A, 05D; SCH-3b, SCH-3c)"
        for one in ("050", "05D", "055", "SCH-3b", "SCH-3c"):
            self.assertTrue(job_finish.subject_names(subject, one), one)
        for one in ("SCH-3", "05", "0AB", "Closed", "archive"):
            self.assertFalse(job_finish.subject_names(subject, one), one)
        self.assertTrue(job_finish.subject_names("Fix (057 ,058)", "058"))
        self.assertTrue(job_finish.subject_names("Fix (057; 058)  ", "057"))
        # A Job id outside the final parentheses is not a trailer entry.
        self.assertFalse(job_finish.subject_names("Fix 050 properly (051)", "050"))
        self.assertFalse(job_finish.subject_names("Fix (050) then more", "050"))
        self.assertFalse(job_finish.subject_names("Fix (050) (051)", "050"))
        self.assertFalse(job_finish.subject_names("No trailer at all", "050"))

    def test_the_default_output_is_one_human_line_per_job_and_json_is_opt_in(self):
        self.grant()
        self.host_run()
        subject = "Host fixes (" + self.display(0) + "; " + self.display(1) + ", SCH-3b)"
        commit = self.land(subject)
        code, out, err = self.cmd("finish")
        self.assertEqual(code, 0, err)
        self.assertEqual(out, self.display(1) + ": finished: satisfied-elsewhere at " + commit[:8] + " (commit subject match: "
                         + subject + "), archived\n")
        code, out, err = self.cmd("finish")
        self.assertEqual((code, out), (0, self.display(1) + ": already finished and archived\n"))
        for verb, line in (("restore", ": restored"), ("restore", ": already visible (not archived)"), ("archive", ": archived"),
                           ("archive", ": already archived")):
            code, out, err = self.cmd(verb)
            self.assertEqual((code, out), (0, self.display(1) + line + "\n"), err)
        code, out, err = self.cmd("archive", "--json")
        self.assertEqual(json.loads(out)["result"], "already archived")

    def test_a_remembered_repository_that_is_gone_is_said_so(self):
        import shutil
        from tools import instance, job_finish
        self.grant()
        self.host_run()
        gone = Path(self.root, "gone-main")
        self.git(self.source, "clone", "-q", str(self.source), str(gone))
        job_finish.remember_repository(instance.read(self.selector), str(gone))
        shutil.rmtree(gone)
        commit = self.land("Host fix (" + self.display(1) + ")")
        code, out, err = self.cmd("finish")
        self.assertEqual(code, 0, err)
        self.assertIn("skipped remembered repository " + str(gone) + " (path is gone)", out)

    def test_a_cancelled_run_without_a_candidate_finishes_elsewhere_with_a_commit_and_a_live_run_refuses(self):
        from unittest import mock
        from tools import instance
        self.grant()
        self.start()
        commit = self.land("The fix landed by hand")
        code, out, err = self.cmd("finish", "--commit", commit)
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn("job cancel " + self.display(1), err)
        self.assertEqual(self.closure()["status"], "open")
        # `job cancel` needs no --instance: it defaults to the command's own.
        with mock.patch.object(instance, "own_selector", return_value=self.selector):
            code, out, err = self.stack("job", "cancel", self.display(1), "--reason", "fix landed elsewhere")
        self.assertEqual(code, 0, err)
        answer = self.finish("--commit", commit)
        self.assertEqual((answer["outcome"], answer["commit"], answer["archived"]), ("satisfied-elsewhere", commit, True))
        self.assertEqual((self.closure()["status"], self.closure()["outcome"]), ("closed", "satisfied-elsewhere"))
        self.assert_archived()
        self.assertEqual(self.finish()["result"], "already finished and archived")

    def test_08A_finish_after_the_run_was_finished_says_it_archived_and_a_rerun_says_already_both(self):
        """08A (PushCoin D52, owner 2026-12-21): `job record-integration` (here `job mark-done`, the same terminal Run
        outcome) finishes the Run; `job finish J` then archives the Job and says so, in JSON and the human line; a
        rerun answers "already finished and archived"."""
        self.start()
        self.mark(self.job)
        code, out, err = self.cmd("finish")
        self.assertEqual((code, out), (0, self.display(1) + ": already finished; archived\n"), err)
        self.assert_archived()
        answer = self.finish()
        self.assertEqual((answer["result"], answer["archived"]), ("already finished and archived", True))
        code, out, err = self.cmd("finish")
        self.assertEqual((code, out), (0, self.display(1) + ": already finished and archived\n"), err)

    def test_decisions_takes_only_j_and_agrees_with_status(self):
        self.start()
        code, out, err = self.cmd("decisions")
        self.assertEqual(code, 0, err)
        decided = json.loads(out)
        self.assertNotIn(decided["owner_action"], ("integration-due", "awaiting-verification"))
        self.assertIsNone(decided["run"]["accepted_candidate"])
        self.assertIn("phases that have not finished", decided["run"]["reason"])
        # 05A: user vocabulary is Job and Run, keys included; the Job's full ID is a value.
        self.assertEqual((decided["job"]["display_id"], decided["job"]["id"]), (self.display(1), self.captures[1]["work_id"]))
        self.assertFalse([key for key in json.dumps(decided) and _keys(decided) if "work" in key.lower()])

    def test_archive_and_restore_take_only_j_and_reruns_say_already(self):
        self.host_run()
        self.satisfied_elsewhere()
        for verb, result in (("archive", "archived"), ("archive", "already archived"), ("restore", "restored"),
                             ("restore", "already visible (not archived)")):
            code, out, err = self.cmd(verb, "--json")
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(out)["result"], result)
        code, out, err = self.stack("manager", "archive-work", "--instance", self.selector, "--job", self.display(1), "--request-id", str(uuid4()))
        self.assertEqual(code, 2, err)
        self.assertIn("job archive " + self.display(1), err)

    def test_the_instance_defaults_to_the_commands_own(self):
        import sys
        from unittest import mock
        from baton_v12 import command_line
        from tools import instance, job_finish, stack_command
        with mock.patch.object(stack_command, "frozen", return_value=False):
            with self.assertRaisesRegex(instance.InstanceRefusal, "--instance"):
                job_finish.with_own_instance([self.display(1)])
        # 09K (round 3): the dispatcher resolves the command's own instance (`stack_command._own`) and hands it over
        # (`command_line.OWN`); `with_own_instance` takes it, never resolving it itself.
        executable = str(Path(self.selector).parent / instance.DISTRO / "baton-v12-stack")
        with mock.patch.object(stack_command, "frozen", return_value=True), mock.patch.object(sys, "executable", executable):
            token = command_line.OWN.set([stack_command._own])
            try:
                self.assertEqual(job_finish.with_own_instance([self.display(1)]), [self.display(1), "--instance", self.selector])
            finally:
                command_line.OWN.reset(token)
        self.assertEqual(job_finish.with_own_instance(["--instance", "x"]), ["--instance", "x"])

def work_of(one):
    """07I: the Job (work id) a TUI row shows, spelled out here so these tests
    do not depend on the TUI's own helper existing: a Job's own row by its
    key's work id, a Run row by the Job it belongs to."""
    key, _seen, record = one
    return key[1] if isinstance(key, tuple) else job_archive.run_work(record)


class RowChangeCue(JobArchiveCase):
    """07I (owner 2026-12-18/19): row changes are visible in the TUI. A label,
    an unlabel and an archive, each through the installed dispatcher
    (`stack_command.cli`), blink the Job's visible index row for
    `BLINK_SECONDS` exactly as a headline transition does; an archived Job's
    row stays on the visible list for the blink, saying ARCHIVED, then goes.
    The cue follows the Job (its work id), never a row key: it still blinks
    when the Job's current Run -- and so its row key -- changes in the same
    refresh (review r1). Real stores; the TUI session reads their status on a
    deterministic clock."""

    stack = HostJobArchive.stack
    host_run = HostJobArchive.host_run
    satisfied_elsewhere = HostJobArchive.satisfied_elsewhere
    COMMIT = HostJobArchive.COMMIT

    def watch(self, index=1):
        """Start the TUI session on Job `index`, after its scenario is set up."""
        self.index, self.shown, self.work = index, self.display(index), self.captures[index]["work_id"]
        with Authority.open(self.owned["authority_store"]) as authority:
            scope = authority.project_work(self.work)["scope"]
            if not authority.holds_capability("baton.slaw", "manage-work-labels", scope=scope):
                authority.grant_capability("baton.slaw", "manage-work-labels", scope=scope)
        self.now = 100.0
        self.session = job_tui.Session(self.read, clock=lambda: self.now, wall=lambda: getattr(self, "wall", 0.0))
        self.refresh()
        self.assertEqual(self.session.blink_until, {})
        self.assertEqual(self.painted().blinking, ())
        self.assertIsNotNone(self.row(self.painted()))
        return self.key()

    def key(self):
        """The Job's current row key on the unfiltered list."""
        return next(one[0] for one in self.session._display.view(None, "all").jobs if work_of(one) == self.work)

    def run_stack(self, verb, *argv):
        code, out, err = self.stack("job", verb, self.shown, "--instance", self.selector, *argv)
        self.assertEqual(code, 0, out + err)

    def refresh(self, seconds=5):
        self.now += seconds
        self.assertTrue(self.session.read())
        self.session._reader.join(10)
        self.assertTrue(self.session.poll())

    def painted(self):
        return self.session.frame(30, 200)

    def row(self, painted):
        """The Job's row, EXACTLY: its first cell (after the selection mark) is
        the display ID, and it is a live row -- never the "not in the current
        snapshot" line of a gone Run, whose first cell is the first three
        characters of its random UUID and may spell a short display ID."""
        rows = [index for index, line in enumerate(painted.lines)
                if line[2:].split(" ", 1)[0] == self.shown and not line.endswith(job_tui.ABSENT)]
        self.assertLessEqual(len(rows), 1, painted.lines)
        return rows[0] if rows else None

    def assert_blinks_then_settles(self, word, present_after):
        painted = self.painted()
        row = self.row(painted)
        self.assertIsNotNone(row, painted.lines)
        self.assertEqual(painted.blinking, (row,))
        self.assertIn(word, painted.lines[row])                 # the change is shown on the same refresh
        self.assertEqual(self.session.blink_until, {self.work: self.now + job_tui.BLINK_SECONDS})
        self.now += job_tui.BLINK_SECONDS - 0.1
        self.assertEqual(self.painted().blinking, (self.row(self.painted()),))
        self.now += 0.2
        painted = self.painted()
        self.assertEqual(painted.blinking, ())
        self.assertEqual(self.session.blink_until, {})
        self.assertEqual(self.row(painted) is not None, present_after, painted.lines)
        return painted

    def test_a_label_and_an_unlabel_blink_the_row_as_a_headline_change_does(self):
        self.done_run()
        self.watch()
        self.run_stack("label", "--label", "rc14")
        self.refresh()
        after = self.assert_blinks_then_settles("rc14", True)
        self.assertIn("rc14", after.lines[self.row(after)])
        self.refresh()                                          # the same facts read again arm nothing
        self.assertEqual(self.painted().blinking, ())
        self.run_stack("unlabel", "--label", "rc14")
        self.refresh()
        painted = self.painted()
        self.assertNotIn("rc14", painted.lines[self.row(painted)])
        self.assertEqual(painted.blinking, (self.row(painted),))
        after = self.assert_blinks_then_settles("DONE", True)
        self.assertNotIn("rc14", after.lines[self.row(after)])

    def test_a_label_with_a_host_run_opened_in_the_same_refresh_still_blinks(self):
        before = self.watch(0)                                  # the Job's own row: no Run yet
        self.run_stack("label", "--label", "rc14")
        self.host_run(0)
        self.refresh()
        self.assertNotEqual(self.key(), before)                 # the row key changed with the label
        after = self.assert_blinks_then_settles("rc14", True)
        self.assertIn("rc14", after.lines[self.row(after)])

    def test_an_archived_job_stays_for_the_blink_saying_archived_then_leaves_the_visible_list(self):
        self.done_run()
        self.watch()
        self.assertNotIn("ARCHIVED", self.painted().lines[self.row(self.painted())])
        self.run_stack("archive")
        self.refresh()
        self.assertNotIn(self.work, {work_of(one) for one in self.session._display.view(None, "visible").jobs})
        self.assert_blinks_then_settles("ARCHIVED", False)
        self.refresh()                                          # it does not come back
        self.assertIsNone(self.row(self.painted()))
        self.session.key("archive-filter")                      # visible -> archived: there it is, still
        self.assertIn("ARCHIVED", self.painted().lines[self.row(self.painted())])

    def test_archiving_a_closed_job_whose_selected_run_switches_keeps_its_row_for_the_blink(self):
        self.done_run()                                         # its worker Run ended DONE
        host = self.host_run()                                  # an open host Run is now its row
        self.satisfied_elsewhere()                              # the Job is closed
        self.assertEqual(self.watch(), host)
        self.run_stack("archive")                               # ends the host Run: the selected Run switches
        self.refresh()
        self.assertNotEqual(self.key(), host)
        self.assertIsNone(next((one for one in self.session._display.view(None, "visible").jobs if work_of(one) == self.work), None))
        self.assert_blinks_then_settles("ARCHIVED", False)

    def test_a_selected_job_archived_under_a_label_filter_and_search_keeps_the_selection_on_its_row(self):
        """Review r2 repro: 120x8, label filter +backlog, search 001, the
        selected host-to-worker Job archived. The selection follows the Job to
        its retained ARCHIVED row for the blink; once the row leaves, it is
        the vanished selected row as for any other (the ABSENT line)."""
        import datetime
        self.wall = datetime.datetime.fromisoformat(NOW.replace("Z", "+00:00")).timestamp()  # fresh: no banner line at 8 rows
        self.done_run()
        host = self.host_run()
        self.satisfied_elsewhere()
        self.assertEqual(self.watch(), host)
        for name in ("labels", "text:+backlog", "open", "search", "text:" + self.shown, "open"):
            self.session.key(name)
        painted = self.session.frame(8, 120)
        self.assertEqual((painted.state.labels, painted.state.query, painted.state.job_id), ("+backlog", self.shown, host))
        self.assertEqual(painted.selected, self.row(painted))
        self.run_stack("archive")
        self.refresh()
        retained = self.key()
        self.assertNotEqual(retained, host)
        painted = self.session.frame(8, 120)
        row = self.row(painted)
        self.assertIsNotNone(row, painted.lines)
        self.assertEqual((painted.selected, painted.blinking, painted.state.job_id), (row, (row,), retained))
        self.assertIn("ARCHIVED", painted.lines[row])
        self.now += job_tui.BLINK_SECONDS - 0.1
        painted = self.session.frame(8, 120)
        self.assertEqual((painted.selected, painted.state.job_id), (self.row(painted), retained))
        self.now += 0.2
        painted = self.session.frame(8, 120)
        self.assertIsNone(self.row(painted))
        self.assertEqual(painted.blinking, ())
        self.assertEqual(painted.state.job_id, retained)
        self.assertTrue(painted.lines[painted.selected].endswith(job_tui.ABSENT), painted.lines)



class RunCompletion(JobArchiveCase):
    """07H (owner RULINGS 2026-12-17, 2026-12-18, 2026-12-19): a Job is closed,
    finished or archived only when every Run is terminal (`run_terminal`), and
    the owner marks a Run that is not live (`run_live`) and not terminal
    COMPLETED with a free-text message (`job complete-run`). Real stores and
    the installed dispatcher; the non-live, non-terminal Run is a real owner
    hold (`job take-manual-control`). Every printed exit is run as printed.
    Only where an accepted verdict is needed are its readers SIMULATED, as in
    the 04D proof tests (`JobFinish.candidate`); no gate reads them."""

    stack = HostJobArchive.stack
    satisfied_elsewhere = HostJobArchive.satisfied_elsewhere
    grant = JobFinish.grant
    closure = JobFinish.closure
    assert_archived = JobFinish.assert_archived
    git = JobFinish.git
    land = JobFinish.land
    MESSAGE = "Landed on main in the batch commit 1234abcd; the kept candidate was pruned"

    def cmd(self, verb, *argv):
        return self.stack("job", verb, self.display(1), "--instance", self.selector, *argv)

    def held(self):
        """The owner holds the Run (`job take-manual-control`): nothing executes and nothing is owed."""
        code, out, err = self.cmd("take-manual-control", "--request-id", str(uuid4()))
        self.assertEqual(code, 0, err)

    def receipt(self):
        from baton_v12.job_manager import owner_closure
        store, _ = self.rows()
        return owner_closure.receipt_in(store._connection, self.job)

    def complete(self, *argv, code=0):
        got, out, err = self.cmd("complete-run", "--run", self.job, "--message", self.MESSAGE, "--json", *argv)
        self.assertEqual(got, code, err)
        return json.loads(out) if code == 0 else err

    def assert_names(self, err, verb, *extra):
        """The refusal prints the exit as its own command line (argv data), and nothing was done."""
        import shlex
        if verb == "complete-run":
            line = ["baton-v12-stack", "job", "complete-run", self.display(1), "--run", self.job, "--instance", self.selector, "--message", "<text>"]
        else:
            line = ["baton-v12-stack", "job", "cancel", self.display(1), "--run", self.job, "--instance", self.selector, "--reason", "<text>"]
        self.assertIn(shlex.join(line), err)
        self.assertIn("nothing was done", err)
        for word in extra:
            self.assertIn(word, err)

    def refused(self, verb, *argv):
        code, out, err = self.cmd(verb, *argv)
        self.assertEqual((code, out), (2, ""), err)
        return err

    def replay(self, err, keep=None, **fills):
        """Run every exit command line the refusal printed (only those containing `keep`, when given), as
        printed, through the installed dispatcher, replacing each template word `<name>` by `fills[name]`;
        `[(argv, code, stdout, stderr)]`."""
        import shlex
        ran = []
        for line in err.splitlines()[1:]:
            if "baton-v12-stack " not in line or (keep is not None and keep not in line):
                continue
            argv = shlex.split(line[line.index("baton-v12-stack "):])[1:]
            argv = [fills[word[1:-1]] if word.startswith("<") and word.endswith(">") else word for word in argv]
            ran.append((argv, *self.stack(*argv)))
        self.assertTrue(ran, err)
        return ran

    def test_a_held_run_of_a_closed_job_is_completed_by_its_printed_command_then_finish_archives_in_one_command(self):
        self.start()
        self.held()
        self.close_work(1)  # the field state: a Job closed before this rule, its Run not terminal
        for verb in ("finish", "archive"):
            self.assert_names(self.refused(verb), "complete-run", "not terminal")
        store, _ = self.rows()
        self.assertFalse(job_archive.states(store).get(self.captures[1]["work_id"], {}).get("archived"))
        self.assertIsNone(self.receipt())
        [(argv, code, out, err)] = self.replay(self.refused("finish"), text=self.MESSAGE)
        self.assertEqual((argv[:2], code), (["job", "complete-run"], 0), err)
        receipt = self.receipt()
        self.assertEqual((receipt["completed"], receipt["comment"], receipt["job_id"], receipt["recorded_by"]["participant"]),
                         (True, self.MESSAGE, self.job, "baton.slaw"))
        # Exact replay returns the original receipt; the same id with another message refuses; a rerun says already.
        self.assertEqual(self.complete("--request-id", receipt["operation_id"])["receipt"], receipt)
        got, _, err = self.stack("job", "complete-run", self.display(1), "--instance", self.selector, "--run", self.job,
                                 "--message", "another", "--request-id", receipt["operation_id"])
        self.assertNotEqual(got, 0, err)
        again = self.complete()
        self.assertEqual((again["result"], again["receipt"]), ("already completed", receipt))
        self.assertEqual(self.receipt(), receipt)
        # Shown COMPLETED with the message in job status, the viewer and the TUI.
        self.workspace_group()
        code, out, err = self.stack("job", "status", self.display(1), "--instance", self.selector)
        self.assertEqual(code, 0, err)
        [run] = json.loads(out)["runs"]
        self.assertEqual((run["run"], run["headline"]), (self.job, "COMPLETED"))
        self.assertIn(json.dumps(self.MESSAGE), run["reason"])
        document = self.read()
        viewed = io.StringIO()
        job_viewer.main(["--job", self.job], source=lambda: document, stream=viewed)
        self.assertIn("COMPLETED", viewed.getvalue())
        self.assertIn(self.MESSAGE, viewed.getvalue())
        painted = "\n".join(map(str, job_tui.frame(job_tui.State(screen=job_tui.DETAIL, job_id=self.job, archive="all"),
                                                   job_viewer.Snapshot(document, received_at=0, connected=True), 0.0, None, 80, 400).lines))
        self.assertIn("COMPLETED", painted)
        self.assertIn(self.MESSAGE, painted)
        # A3: one command, no --commit, no candidate proof.
        code, out, err = self.cmd("finish", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual((json.loads(out)["result"], json.loads(out)["archived"]), ("already closed", True))
        self.assert_archived()

    def test_an_open_job_close_and_satisfied_elsewhere_name_complete_run_then_finish_cites_the_run_and_decisions_agree(self):
        self.grant()
        JobFinish.candidate(self, None)  # an accepted candidate (simulated readers): decisions says integration-due
        self.held()
        decided = json.loads(self.cmd("decisions")[1])
        self.assertEqual(decided["owner_action"], "integration-due")
        err = self.refused("close", "--participant", "baton.slaw", "--request-id", str(uuid4()), "--outcome", "cancelled",
                           "--rationale", "Done elsewhere")
        self.assert_names(err, "complete-run", "cannot be closed")
        code, out, err = self.stack("job", "satisfied-elsewhere", self.display(1), "--authority-store", self.owned["authority_store"],
                                    "--authority-uuid", self.owned["authority_uuid"], "--participant", "baton.slaw",
                                    "--request-id", str(uuid4()), "--rationale", "Fixed on main", "--evidence-kind", "main-commit",
                                    "--evidence-reference", "c" * 40)
        self.assertEqual((code, out), (2, ""), err)
        self.assert_names(err, "complete-run")
        self.assertEqual(self.closure()["status"], "open")
        [(argv, code, out, err)] = self.replay(err, text=self.MESSAGE)
        self.assertEqual((argv[:2], code), (["job", "complete-run"], 0), err)
        # A4: after completion `job decisions` never says INTEGRATE; the Job's closure is due.
        code, out, err = self.cmd("decisions")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["owner_action"], "closure-due")
        self.assertNotRegex(out, r"\bINTEGRATE\b")
        code, out, err = self.cmd("finish", "--json")
        self.assertEqual(code, 0, err)
        answer = json.loads(out)
        self.assertEqual((answer["outcome"], answer["run"], answer["evidence_from"], answer["message"], answer["archived"]),
                         ("satisfied-elsewhere", self.job, "owner message", self.MESSAGE, True))
        closed = self.closure()
        self.assertEqual((closed["status"], closed["outcome"]), ("closed", "satisfied-elsewhere"))
        self.assertEqual(satisfied_elsewhere.parse(closed["rationale"], self.captures[1]["work_id"])[1],
                         {"schema": satisfied_elsewhere.SCHEMA, "kind": "job", "reference": self.job})
        self.assertIn(self.MESSAGE, closed["rationale"])
        self.assert_archived()
        self.assertEqual(json.loads(self.cmd("finish", "--json")[1])["result"], "already finished and archived")

    def test_a_live_run_refuses_everything_naming_job_cancel_and_its_printed_cancel_unblocks_archive(self):
        self.grant()
        self.start()  # queued: a worker may still execute it
        err = self.complete(code=2)
        self.assert_names(err, "cancel", "is live")
        self.assertIsNone(self.receipt())
        err = self.refused("close", "--participant", "baton.slaw", "--request-id", str(uuid4()), "--outcome", "cancelled",
                           "--rationale", "Stop")
        self.assert_names(err, "cancel")
        self.assertNotIn("complete-run", err)
        self.close_work(1)
        for verb in ("finish", "archive"):
            self.assert_names(self.refused(verb), "cancel", "is live")
        self.assertIsNone(self.receipt())
        store, _ = self.rows()
        self.assertFalse(job_archive.states(store).get(self.captures[1]["work_id"], {}).get("archived"))
        [(argv, code, out, err)] = self.replay(self.refused("archive"), text="Not needed")
        self.assertEqual((argv[:2], code), (["job", "cancel"], 0), err)
        code, out, err = self.cmd("archive")
        self.assertEqual(code, 0, err)
        self.assert_archived()
        self.assertEqual(json.loads(self.cmd("finish", "--json")[1])["result"], "already finished and archived")

    def cancelled(self):
        """The Run cancelled through the installed dispatcher; never admitted, so it is CANCELLED at once."""
        self.start()
        code, out, err = self.cmd("cancel", "--run", self.job, "--reason", "Not needed")
        self.assertEqual(code, 0, err)

    def test_a_cancelled_only_job_with_no_commit_names_commit_and_message_and_the_printed_message_finishes(self):
        self.grant()
        self.cancelled()
        err = self.refused("finish")
        place = ["--instance", self.selector]
        import shlex
        for words in (["--commit", "<commit>", "--repository", "<path>"], ["--message", "<text>"]):
            self.assertIn(shlex.join(["baton-v12-stack", "job", "finish", self.display(1), *place, *words]), err)
        self.assertNotIn("candidate", err)
        self.assertEqual(self.closure()["status"], "open")
        ran = self.replay(err, commit="0" * 40, path=str(self.source), text="Not needed: superseded by 0ZZ")
        self.assertEqual([one[1] for one in ran], [2, 0], ran)  # an unknown commit refuses; the message finishes
        closed = self.closure()
        self.assertEqual((closed["status"], closed["outcome"]), ("closed", "satisfied-elsewhere"))
        self.assertEqual(satisfied_elsewhere.parse(closed["rationale"], self.captures[1]["work_id"])[1]["kind"], "job")
        self.assertIn("Not needed: superseded by 0ZZ", closed["rationale"])
        self.assert_archived()

    def test_a_cancelled_only_job_finishes_from_the_main_commit_naming_it_in_one_command(self):
        self.grant()
        self.cancelled()
        commit = self.land("Fixed on the host (" + self.display(1) + ")")
        code, out, err = self.cmd("finish", "--json")
        self.assertEqual(code, 0, err)
        answer = json.loads(out)
        self.assertEqual((answer["outcome"], answer["commit"], answer["evidence_from"], answer["archived"]),
                         ("satisfied-elsewhere", commit, "commit subject", True))

    def test_record_integration_of_a_gone_candidate_names_complete_run(self):
        """The field refusal: the kept candidate's reference is gone from the line repository. The real Git proof
        runs; its accepted-verdict and checkpoint readers are SIMULATED, as in the 04D tests."""
        import shlex
        head, landed = JobFinish.candidate(self, "Batch (" + self.display(1) + ")")
        self.git(Path(self.root, "line"), "update-ref", "-d", "refs/checkpoints/reviewed")
        code, out, err = self.stack("job", "record-integration", self.display(1), "--instance", self.selector, "--candidate", head,
                                    "--commit", landed, "--repository", str(self.source), "--reference", "refs/heads/" +
                                    self.git(self.source, "symbolic-ref", "--short", "HEAD"))
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn("the retained candidate reference is unavailable or changed", err)
        line = ["baton-v12-stack", "job", "complete-run", self.display(1), "--run", self.job, "--instance", self.selector,
                "--message", "Integrated as " + landed]
        self.assertIn(shlex.join(line), err)

    # -- 07H round 3: one decider (`admission_drain.run_states`), items 2 to 6 --

    def test_07h_a_replay_by_request_id_after_a_new_host_run_returns_the_original_receipt(self):
        """Item 2 (review r2 A1): the receipt is looked up by request id BEFORE a Run is selected."""
        self.grant()
        self.start()
        self.held()
        request = str(uuid4())
        first = self.complete("--request-id", request)
        self.assertEqual((first["result"], first["run"]), ("completed", self.job))
        host = HostJobArchive.host_run(self)  # the Job's current Run is now this host Run
        code, out, err = self.stack("job", "complete-run", self.display(1), "--instance", self.selector, "--message", self.MESSAGE,
                                    "--request-id", request, "--json")
        self.assertEqual(code, 0, err)
        again = json.loads(out)
        self.assertEqual((again["run"], again["receipt"]), (self.job, first["receipt"]))
        from baton_v12.job_manager import owner_closure
        store, _ = self.rows()
        self.assertIsNone(owner_closure.receipt_in(store._connection, host))

    def test_07h_finish_on_an_archived_closed_job_with_an_unsettled_run_refuses_naming_complete_run(self):
        """Item 3, the field case: a Job closed and ARCHIVED by the pre-07H build (SIMULATED: its archive did not ask
        `run_states`) with a held Run. finish takes no historical shortcut: it refuses naming complete-run; the
        printed command completes the Run; finish then answers "already finished and archived"."""
        from unittest import mock
        from baton_v12.job_manager import admission_drain
        self.start()
        self.held()
        self.close_work(1)
        with mock.patch.object(admission_drain, "run_states", side_effect=lambda store, ids, operations=None: {one: (False, True, "completed") for one in ids}):
            code, out, err = self.cmd("archive")
        self.assertEqual(code, 0, err)
        self.assert_archived()
        err = self.refused("finish")
        self.assert_names(err, "complete-run", "not terminal")
        self.assertIsNone(self.receipt())
        [(argv, code, out, said)] = self.replay(err, text=self.MESSAGE)
        self.assertEqual((argv[:2], code), (["job", "complete-run"], 0), said)
        code, out, err = self.cmd("finish", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["result"], "already finished and archived")

    def test_07h_finish_message_closes_a_job_whose_only_runs_are_ended_host_runs(self):
        """Item 4 (review r2 A3): no delivering commit, only ended MANUAL host Runs: `finish --message` closes and archives."""
        self.grant()
        run = HostJobArchive.host_run(self)
        code, out, err = self.stack("job", "end-host-run", self.display(1), "--instance", self.selector)
        self.assertEqual(code, 0, err)
        import shlex
        err = self.refused("finish")
        self.assertIn(shlex.join(["baton-v12-stack", "job", "finish", self.display(1), "--instance", self.selector, "--message", "<text>"]), err)
        self.assertEqual(self.closure()["status"], "open")
        code, out, err = self.cmd("finish", "--message", "Fixed by hand on the host; no commit names it", "--json")
        self.assertEqual(code, 0, err)
        answer = json.loads(out)
        self.assertEqual((answer["outcome"], answer["message"], answer["archived"]),
                         ("satisfied-elsewhere", "Fixed by hand on the host; no commit names it", True))
        closed = self.closure()
        self.assertEqual((closed["status"], closed["outcome"]), ("closed", "satisfied-elsewhere"))
        self.assertIn("Fixed by hand on the host", closed["rationale"])
        self.assertIsNotNone(HostJobArchive.host(self, run)["closure"])
        self.assert_archived()

    def host_phase_citing(self, commit):
        """A host Run whose implementation phase finished SUCCESS citing `commit`, then ended (`job end-host-run`)."""
        run = HostJobArchive.host_run(self)
        code, out, said = self.outcome("finish-host-phase", "--instance", self.selector, "--job", run, "--phase", "implementation",
                                       "--outcome", "success", "--evidence", "commit " + commit, "--note", "Fixed on the host")
        self.assertEqual(code, 0, said)
        code, out, err = self.stack("job", "end-host-run", self.display(1), "--instance", self.selector)
        self.assertEqual(code, 0, err)
        return run

    def test_07h_an_off_main_host_phase_commit_is_not_delivery_and_finish_message_closes(self):
        """Round 4 (b): only a commit reachable from main delivers. An ended host Run citing a commit on an abandoned
        branch is ignored (reachability is checked first), so `finish --message` closes and archives the Job."""
        self.grant()
        main = self.git(self.source, "symbolic-ref", "--short", "HEAD")
        self.git(self.source, "checkout", "-q", "-b", "abandoned")
        off = self.land("Abandoned host attempt", name="abandoned.txt")
        self.git(self.source, "checkout", "-q", main)
        self.host_phase_citing(off)
        err = self.refused("finish")
        self.assertIn("--message", err)
        self.assertEqual(self.closure()["status"], "open")
        code, out, err = self.cmd("finish", "--message", "Not delivered by the abandoned branch; done by hand", "--json")
        self.assertEqual(code, 0, err)
        answer = json.loads(out)
        self.assertEqual((answer["outcome"], answer["evidence_from"], answer["archived"]), ("satisfied-elsewhere", "owner message", True))
        self.assertNotIn(off, self.closure()["rationale"])
        self.assert_archived()

    def test_07h_a_host_phase_commit_on_main_still_finishes_as_delivered(self):
        """Round 4 (b), the positive case: a host-phase commit reachable from main is the delivery, even with --message."""
        self.grant()
        landed = self.land("Host fix on main", name="fixed.txt")
        self.host_phase_citing(landed)
        from unittest import mock
        from baton_v12 import host_git
        real, checks = host_git.run, []
        def counted(command, *args, **named):
            if "--is-ancestor" in command.argv:
                checks.append(list(command.argv))
            return real(command, *args, **named)
        with mock.patch.object(host_git, "run", side_effect=counted):
            code, out, err = self.cmd("finish", "--message", "ignored: main delivered it", "--json")
        self.assertEqual(code, 0, err)
        # Round 5: the host commit's reachability from main is checked exactly once.
        self.assertEqual([one[-2:] for one in checks], [[landed, "refs/heads/main"]])
        answer = json.loads(out)
        self.assertEqual((answer["outcome"], answer["commit"], answer["evidence_from"], answer["archived"]),
                         ("satisfied-elsewhere", landed, "host phase", True))
        self.assertIn(landed, self.closure()["rationale"])

    def test_07h_a_repository_without_a_local_main_refuses_and_never_reports_delivery(self):
        """Round 5: a repository holding only an abandoned branch is never read through its current branch:
        finish refuses naming the missing main and the runnable fixes, and nothing is closed or archived."""
        import shlex
        import tempfile
        self.grant()
        lone = Path(tempfile.mkdtemp(prefix="v12-07h-nomain-"))
        self.addCleanup(__import__("shutil").rmtree, lone, True)
        self.git(lone, "init", "-q", "-b", "abandoned")
        Path(lone, "fix.txt").write_text("abandoned\n")
        self.git(lone, "add", "-A")
        self.git(lone, "commit", "-qm", "Abandoned host attempt (" + self.display(1) + ")")
        off = self.git(lone, "rev-parse", "HEAD")
        self.host_phase_citing(off)
        for extra in ([], ["--message", "done by hand"]):
            err = self.refused("finish", "--repository", str(lone), *extra)
            self.assertIn("has no local main branch", err)
            self.assertIn(shlex.join(["git", "-C", str(lone), "fetch", "origin", "main:main"]), err)
            self.assertIn("--repository <path>", err)
            self.assertIn("nothing was done", err)
            self.assertEqual(self.closure()["status"], "open")
        store, _ = self.rows()
        self.assertFalse(job_archive.states(store).get(self.captures[1]["work_id"], {}).get("archived"))

    def test_07h_satisfied_elsewhere_through_an_alias_and_a_missing_commit_still_name_the_run_exit(self):
        """Item 5 (review r2 A2): --authority-store is resolved to its real path before the gate decides whether it
        applies (a symlinked directory alias does not skip it); a --commit that cannot be found names complete-run."""
        import tempfile
        self.grant()
        self.start()
        self.held()
        alias = os.path.join(tempfile.mkdtemp(prefix="v12-07h-alias-"), "stores")
        self.addCleanup(__import__("shutil").rmtree, os.path.dirname(alias), True)
        os.symlink(os.path.dirname(self.owned["authority_store"]), alias)
        code, out, err = self.stack("job", "satisfied-elsewhere", self.display(1), "--authority-store",
                                    os.path.join(alias, os.path.basename(self.owned["authority_store"])),
                                    "--authority-uuid", self.owned["authority_uuid"], "--participant", "baton.slaw",
                                    "--request-id", str(uuid4()), "--rationale", "Fixed on main", "--evidence-kind", "main-commit",
                                    "--evidence-reference", "c" * 40)
        self.assertEqual((code, out), (2, ""), err)
        self.assert_names(err, "complete-run")
        self.assertEqual(self.closure()["status"], "open")
        err = self.refused("finish", "--commit", "0" * 40)
        self.assertIn("is not a commit in any repository", err)
        self.assert_names(err, "complete-run")
        self.assertEqual(self.closure()["status"], "open")

    def test_07h_decisions_of_a_cancelled_run_with_an_old_accepted_verdict_is_closure_due(self):
        """Item 6 (review r2 concern): decisions derives from `run_states`; a cancelled Run whose accepted verdict
        (SIMULATED readers, as in the 04D tests) predates the cancellation never advertises integration due."""
        self.grant()
        JobFinish.candidate(self, None)
        self.assertEqual(json.loads(self.cmd("decisions")[1])["owner_action"], "integration-due")
        code, out, err = self.cmd("cancel", "--run", self.job, "--reason", "Not needed")
        self.assertEqual(code, 0, err)
        code, out, err = self.cmd("decisions")
        self.assertEqual(code, 0, err)
        decided = json.loads(out)
        self.assertEqual(decided["owner_action"], "closure-due")
        self.assertEqual((decided["run"]["terminal"], decided["run"]["disposition"], decided["run"]["accepted_candidate"]),
                         (True, "cancelled", None))
        self.assertNotRegex(out, r"\bINTEGRATE\b")
        self.assertNotIn("job candidate", out)

    def test_the_two_predicates_over_the_real_store(self):
        """`run_states` -> (run_live, run_terminal): queued is live; an owner hold is neither; a completion is terminal."""
        from baton_v12.job_manager import admission_drain
        from baton_v12.worker_manager import ControlStore

        def states():
            store, _ = self.rows()
            with ControlStore.open_readonly(self.owned["control_store"], incarnation="states", clock=lambda: NOW) as control:
                return admission_drain.run_states(store, [self.job], admission_drain.observer(control))[self.job]
        self.grant()
        self.start()
        self.assertEqual(states(), (True, False, None))
        self.held()
        self.assertEqual(states(), (False, False, None))
        self.complete()
        self.assertEqual(states(), (False, True, "completed"))

    def test_a_ready_for_integration_run_is_neither_live_nor_terminal(self):
        """SIMULATED, read model only: the stage states an INTEGRATE Run reads (every phase
        `completed`, nothing executing, no disposition) are given to `run_states` in place of the projection;
        only the classification is under test. The real flows are the owner hold and completion above."""
        from unittest import mock
        from baton_v12.job_manager import admission_drain, projection
        self.start()
        store, _ = self.rows()
        from baton_v12.job_manager.delegation import Unobserved
        real = projection.stage_states(store, Unobserved())
        for states, expected in ((("completed", "completed"), (False, False, None)), (("completed", "exceptional"), (False, True, "failed")),
                                 (("completed", "queued"), (True, False, None)), (("running", "blocked"), (True, False, None))):
            shown = {key: dict(entry, state=state) for (key, entry), state in zip(sorted(real.items()), states)}
            with self.subTest(states=states), mock.patch.object(projection, "stage_states", return_value=shown):
                self.assertEqual(admission_drain.run_states(store, [self.job])[self.job], expected)

class OneRunWordInstalled(JobArchiveCase):
    """07F S1/S3: the Run word through the INSTALLED readers -- `job status J` and `status --json` through
    the dispatcher, then the TUI and the viewer over that `status --json` document -- on real stores with
    the deployment's exchange observer composed (`stage_execution.observation_from`, real). Each precedence
    case layers its stage evidence on the producer's real projection (`reading.status`; SIMULATED evidence,
    labelled), so the stores, catalog, Job row join and observer are the real ones. `job status J` reads
    only J's Runs. Assertions name only members both this build and the base have: the base FAILS."""

    stack = HostRunEnd.stack
    ok = HostRunEnd.ok
    WAIT = {"state": "WAITING", "reason": "account acct-1 was remapped to another login",
            "causes": [{"kind": "account-changed", "reason": "account acct-1 was remapped to another login"}],
            "attempt": {"attempt_id": "attempt-07f", "role": "implementation", "worker_id": "worker-1"}}
    UNREADABLE = "ending record unreadable: decode"

    def setUp(self):
        super().setUp()
        self.workspace_group()
        self.start()
        self.other = str(uuid4())
        self.start(work=self.captures[0]["work_id"], task="Selected A", job_id=self.other, request_file=str(Path(self.root, "other.json")))

    # -- simulated stage evidence, layered on the real projection ---------------------------------------
    @staticmethod
    def attempt(stage, state, runtime=None, admitted=True, attempt="attempt-07f"):
        stage.update(state=state, attempt_id=attempt, episode=1, episodes=[{"episode": 1, "attempt_id": attempt}],
                     runtime=runtime)
        if admitted:
            stage["allocation"] = {"episode": 1, "assignment_id": attempt}
        else:
            stage.pop("allocation", None)

    def cases(self):
        running = {"execution_runtime": "running"}
        from tools import job_observation
        # 06A (accepted, not in this base) names cleanup that needs attention; before it, a cancellation still pending.
        cleanup = getattr(job_observation, "CLEANUP_ATTENTION", "CANCELLATION REQUESTED")
        cleanup_reason = (lambda held: "still holds " + held) if hasattr(job_observation, "CLEANUP_ATTENTION") else (lambda held: "")

        def cancelled(run, stages):
            run["cancellation"] = {"trigger": "owner", "shutdown": "complete"}

        def closed_after_takeover(run, stages):
            cancelled(run, stages)
            run["control_mode"] = "MANUAL"
            run["owner_closure"] = {"recorded_by": {"participant": "baton.slaw"}, "recorded_at": NOW, "comment": "taken over"}

        def recovery_beside_running_review(run, stages):
            self.attempt(stages[0], "completed", {"execution_runtime": "destroyed"})
            self.attempt(stages[1], "running", running, attempt="attempt-review")
            run["owner_decisions"] = [{"kind": "recovery", "state": "pending", "phase": stages[0]["stage_id"], "failure_key": "failure-1",
                                       "decision": {}, "expected": {}}]

        def unreadable_ending(run, stages):
            self.attempt(stages[0], "running", running)

        def confirmed(run, stages):
            self.attempt(stages[0], "running", running)

        def unadmitted_running(run, stages):
            self.attempt(stages[0], "running", running, admitted=False)

        def held(run, stages):
            self.attempt(stages[0], "claimed", {"execution_runtime": "not-started"})
            stages[0]["capacity_wait"] = dict(self.WAIT)

        def claimed(run, stages):
            self.attempt(stages[0], "claimed", {"execution_runtime": "not-started"})

        def reserved(run, stages):
            self.attempt(stages[0], "queued")
            stages[0]["allocation"]["allocation_state"] = "reserved"

        def queued(run, stages):
            pass

        def leftovers(*holds):
            # 06A: the cancelled Run's final cleanup check found these left (SIMULATED leftovers record).
            def change(run, stages):
                self.attempt(stages[0], "claimed", {"execution_runtime": "not-started"})
                run["cancellation"] = {"trigger": "owner", "shutdown": "pending", "cleanup": {"state": "needs-attention", "leftovers": [
                    {"attempt_id": "attempt-07f", "phase": "implementation", "holds": list(holds),
                     "exits": [{"label": "remove", "text": "remove it", "command": ["docker", "rm", "-f", "baton-07f"]}]}]}}
            return change

        def missing_admission(run, stages):
            self.attempt(stages[0], "claimed", {"execution_runtime": "not-started"}, admitted=False)

        def unconfirmed(run, stages):
            self.attempt(stages[0], "running", {"execution_runtime": "not-started"})

        return [
            # (name, change, unreadable stage index or None, word, reason fragment, TUI index words)
            ("terminal: a cancelled Run of an open Job", cancelled, None, "CANCELLED", "Cancellation shutdown complete", "PARKED · CANCELLED"),
            ("terminal: CANCELLED stays after takeover, cancellation and owner closure (r2 repro)", closed_after_takeover, None,
             "CANCELLED", "Cancellation shutdown complete", "PARKED · CLOSED · CANCELLED"),
            ("decision: a pending kind=recovery decision beats another phase running (r2 repro)", recovery_beside_running_review, None,
             "DECISION", "Owner recovery decision required", "DECISION"),
            ("decision: an unreadable ending only the Job row records", unreadable_ending, 0, "DECISION", "Ending record unavailable", "DECISION"),
            ("confirmed running", confirmed, None, "IN PROGRESS", "", "PROGRESS"),
            ("confirmed running wins over missing admission evidence", unadmitted_running, None, "IN PROGRESS", "", "PROGRESS"),
            ("hold: a claimed stage held by an account-mapping change", held, None, "WAITING", "acct-1 was remapped", "WAITING"),
            ("admission: a claimed stage with admission evidence", claimed, None, "ADMITTED", "", "ADMITTED"),
            ("admission: a queued phase on a committed reservation", reserved, None, "ADMITTED", "capacity reserved", "ADMITTED"),
            ("queued", queued, None, "QUEUED", "", "QUEUED"),
            # 06A's cancel leftovers: whatever word this build gives them, every reader gives the same one.
            ("cleanup: a queued entry without a lease is left after cancellation (06A)", leftovers("entry"), None,
             cleanup, cleanup_reason("entry"), None),
            ("cleanup: a preparation container, custody and token are left after cancellation (06A)",
             leftovers("container", "custody", "token"), None, cleanup, cleanup_reason("container, custody, token"), None),
            ("UNKNOWN with a reason: claimed without admission evidence", missing_admission, None, "UNKNOWN", "admission evidence missing", "UNKNOWN"),
            ("UNKNOWN with a reason: a running word without running evidence", unconfirmed, None, "UNKNOWN", "agent not confirmed running", "UNKNOWN"),
        ]

    def replay(self, change, unreadable=None, refuse_other=False):
        """Patches layering one case on the real read; `seen` records each read's Runs and observer."""
        import contextlib
        from unittest import mock
        from baton_v12.job_manager import ending, reading
        real_status, real_ending = reading.status, ending.ending_of
        from tools import job_status
        real_read, seen, reads = job_status.read_status, [], []

        def read_status(job_store, **named):
            # What the one status read composed: its Runs and the deployment's exchange observer.
            reads.append(dict(job_ids=named.get("job_ids"), observed=named.get("observation_factory") is not None))
            return real_read(job_store, **named)

        def status(jobs, operations, **named):
            document = real_status(jobs, operations, **named)
            ids = [one["job_id"] for one in document["jobs"]]
            seen.append(dict(runs=ids))
            if refuse_other and self.other in ids:
                raise ContractRefusal("refused", "precondition", "the other Job's ending record is unreadable (simulated)")
            for run in document["jobs"]:
                if run["job_id"] == self.job:
                    # Simulated as JobFinish's reader is: this Run's prerequisites are complete.
                    run["work_dependencies"] = dict(run.get("work_dependencies") or {}, open=True, state="prerequisites complete")
                    first = run["stages"][0]
                    first.update(state="queued", gates=[dict(gate, open=True, state="completed") for gate in first.get("gates") or ()])
                    change(run, run["stages"])
            return document

        def ending_of(store, stage_id, episode):
            # Only the Job row's read of this Run's ending record is unreadable (`work_views.job_projection`).
            import inspect
            if (unreadable is not None and stage_id.startswith(self.job) and stage_id.endswith("/implementation")
                    and inspect.stack()[1].function == "ending_or_unavailable"):
                raise ContractRefusal("refused", "precondition", self.UNREADABLE)
            return real_ending(store, stage_id, episode)
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(reading, "status", status))
        stack.enter_context(mock.patch.object(ending, "ending_of", ending_of))
        stack.enter_context(mock.patch.object(job_status, "read_status", read_status))
        return stack, seen, reads

    def readers(self):
        """{surface: (word, reason or None, text)} for Run `self.job` through every installed reader."""
        [shown] = json.loads(self.ok("job", "status", self.display(1), "--instance", self.selector))["runs"]
        document = json.loads(self.ok("status", "--instance", self.selector, "--json"))
        [row] = [one for one in document["job_rows"] if (one.get("acting_run") or {}).get("job_id") == self.job]
        view = job_tui.view_of(job_viewer.Snapshot(document, received_at=0, connected=True))
        [(seen, record)] = [(seen, record) for key, seen, record in view.jobs if key == self.job]
        from tools import job_observation
        lines = job_viewer.render_list(job_viewer.read_snapshot(document, received_at=0), now=0, wall_now=0)
        [line] = [one for one in lines if one.startswith("JOB " + self.display(1) + " ")]
        return {"job status": (shown["headline"], shown["reason"], shown["run"]),
                "status --json": (row.get("run_word"), row.get("run_reason"), ""),
                "TUI": (seen["headline"], seen["headline_reason"], job_observation.tui_job_headline(job_observation.index_status(record, seen)[0])),
                "viewer": (None, None, line)}

    def test_every_installed_reader_says_the_same_word_in_precedence_order(self):
        for name, change, unreadable, word, reason, index in self.cases():
            with self.subTest(case=name):
                stack, seen, reads = self.replay(change, unreadable)
                with stack:
                    found = self.readers()
                self.assertEqual([one["job_ids"] for one in reads], [[self.job], None], "job status J reads J's Runs, status --json all")
                self.assertTrue(all(one["observed"] for one in reads), "every read composes the deployment's exchange observer")
                for surface, (said, why, text) in found.items():
                    with self.subTest(surface=surface):
                        if said is not None:
                            self.assertEqual(said, word)
                        if why is not None:
                            self.assertIn(reason, why)
                            self.assertEqual(why, found["job status"][1])
                if index is not None:
                    self.assertEqual(found["TUI"][2], index)
                self.assertIn(word, found["viewer"][2])
                self.assertEqual("   PARKED · " in found["viewer"][2], (index or "").startswith("PARKED · "))

    def test_job_status_reads_only_its_jobs_runs_and_another_jobs_fault_cannot_change_it(self):
        """S1: J's Runs only, with the same inputs; an unreadable ending on the other Job (its projection
        refuses, simulated) leaves `job status J` QUEUED."""
        from unittest import mock
        from tools import job_status
        calls, real = [], job_status.read

        def read(settings, **named):
            calls.append(named.get("job_ids"))
            return real(settings, **named)
        stack, seen, reads = self.replay(lambda run, stages: None, refuse_other=True)
        with stack, mock.patch.object(job_status, "read", read):
            [shown] = json.loads(self.ok("job", "status", self.display(1), "--instance", self.selector))["runs"]
        self.assertEqual(calls, [[self.job]])
        self.assertEqual([one["runs"] for one in seen], [[self.job]])
        self.assertEqual(reads, [dict(job_ids=[self.job], observed=True)])
        self.assertEqual((shown["run"], shown["headline"]), (self.job, "QUEUED"))

    def test_a_deployment_wide_act_naming_another_run_reaches_job_status(self):
        self.deployment_wide_acts("07f r5")

    def test_07q_a_reason_spelling_another_runs_identity_is_no_ownership(self):
        """07Q (07F r5 R2): the operator's free-text lock and pause reason is Run 002's own UUID. A reason is no
        ownership field, so the scoped load behind `job status 001` still holds the lock and the pause."""
        self.deployment_wide_acts(self.other)

    def test_07q_a_request_id_spelling_another_runs_identity_is_no_ownership(self):
        """07Q r2 (07Q r1 review item 1): the operator's `--request-id` (the act's `operation_id`) is Run 002's
        UUID for the lock and its stage id for the pause. An operation id is the operator's choice, no ownership
        field, so the scoped load behind `job status 001` still holds the lock and the pause."""
        self.deployment_wide_acts("07q r2", lock_id=self.other, pause_id=None)

    def deployment_wide_acts(self, reason, lock_id="07f-r5-lock", pause_id="07f-r5-pause"):
        """07F round 5 (R2, the r4 review repro): the sole worker is locked, or its account paused, while Run
        002 holds it (SIMULATED: `live_on` reports 002's allocation, so the journalled act lists 002 inside its
        result, as `worker_lock` and `account_pause` record a live Run); then 002 lets go. The lock and the
        pause belong to no Run, so the scoped load behind `job status 001` holds the same locks and pauses as the
        whole load behind `status --json`, and both installed readers give the same word and reason. (This fixture
        never admits 001, so its word stays QUEUED on both; the review's DECISION/WAITING needs an admitted Run.)"""
        from unittest import mock
        from baton_v12.job_manager import JobStore, account_pause, scheduler, worker_lock
        from tests.job_manager import test_scheduling as pools, test_worker_lock as locks
        worker, account = "impl-a", "claude-team"   # the sole implementation worker and its account
        document = pools.pool(workers=[locks.identified(worker, "implementation", ["implementation"], account),
                                       locks.identified("review-a", "review", ["review"], "codex-solo")])
        with JobStore.open(self.owned["job_store"], authority_uuid=self.owned["authority_uuid"], incarnation="07f-r5", clock=lambda: NOW) as jobs:
            scheduler.activate_pool(jobs, document, pools.principals(document))
            [stage] = [one["stage_id"] for one in submission.stage_rows(jobs) if one["job_id"] == self.other][:1]
        holding = [dict(worker_id=worker, run=self.other, phase="implementation", stage_id=stage, attempt="attempt-002",
                        state="reserved", stage={"stage_id": stage, "job_id": self.other, "kind": "implementation"})]

        def pause():
            # The owner operation itself: this fixture registers no account, which the installed `account pause` asks first.
            from baton_v12.authority.catalog import _Owner
            owner = _Owner(self.owned["authority_uuid"], "fixture.owner", "principal:owner", 0, (str(self.root),))
            with JobStore.open(self.owned["job_store"], authority_uuid=self.owned["authority_uuid"], incarnation="07f-r5", clock=lambda: NOW) as jobs:
                account_pause.pause(jobs, owner, operation_id=pause_id or stage, account=account, reason=reason, selector=self.selector)
        acts = [("pool lock", lambda: self.ok("pool", "lock", worker, "--reason", reason, "--instance", self.selector, "--request-id", lock_id)),
                ("account pause", pause)]
        for name, act in acts:
            with self.subTest(act=name):
                with mock.patch.object(worker_lock, "live_on", return_value=holding), \
                        mock.patch.object(worker_lock, "_move_off", return_value={}):
                    act()
                with JobStore.open_readonly(self.owned["job_store"], authority_uuid=self.owned["authority_uuid"], incarnation="07f-r5", clock=lambda: NOW) as jobs:
                    journalled = [row for row in jobs._connection.execute("SELECT result FROM operations WHERE kind IN (?, ?)", (worker_lock.KIND, account_pause.KIND))]
                self.assertTrue(journalled and all(stage in row[0] for row in journalled), "the act lists Run 002 inside its result")
                # The scoped load (`job status 001`) holds every lock and pause the whole load holds.
                from baton_v12.job_manager import read_snapshot
                with JobStore.open_readonly(self.owned["job_store"], authority_uuid=self.owned["authority_uuid"], incarnation="07f-r5", clock=lambda: NOW) as jobs:
                    whole, scoped = read_snapshot.load(jobs), read_snapshot.load(jobs, job_ids=[self.job])
                    for owner in (worker_lock.state, worker_lock.applying, account_pause.state):
                        self.assertEqual(owner(scoped), owner(whole), owner.__qualname__)
                    self.assertEqual(sorted(worker_lock.applying(scoped)), [worker])
                    if name == "account pause":
                        self.assertIn(account, account_pause.state(scoped))
                stack, seen, reads = self.replay(lambda run, stages: None)    # 001's prerequisites complete (simulated)
                with stack:
                    [shown] = json.loads(self.ok("job", "status", self.display(1), "--instance", self.selector))["runs"]
                    document = json.loads(self.ok("status", "--instance", self.selector, "--json"))
                [row] = [one for one in document["job_rows"] if (one.get("acting_run") or {}).get("job_id") == self.job]
                self.assertEqual((shown["headline"], shown["reason"]), (row.get("run_word"), row.get("run_reason")))


del JobArchiveCase
