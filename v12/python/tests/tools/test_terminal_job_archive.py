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
        self.assertIn("Run " + self.job + " has not ended", said)
        self.assertIn("baton-v12-stack job cancel " + self.display(1) + " --run " + self.job + " --instance INSTANCE", said)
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
        with mock.patch.object(job_archive, '_mirror', side_effect=RuntimeError('crash cut')):
            with self.assertRaisesRegex(RuntimeError, 'crash cut'):
                self.change(0)
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            receipt = authority.job_archive(self.display(0))
        self.assertTrue(receipt['archived'])
        self.assertEqual(receipt, self.change(0))
        self.assertTrue(self.work_row(self.read(), 0)['archived'])
        # Another unmirrored archive is replayed only AFTER restore committed.
        with mock.patch.object(job_archive, '_mirror', side_effect=RuntimeError('crash cut')):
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
        with self.assertRaisesRegex(Refusal, 'baton-v12-stack job close .* before `baton-v12-stack job archive '):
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
            with self.assertRaisesRegex(ContractRefusal, 'launch.*serving scheduler must finish it .*status --instance INSTANCE'):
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
                                        + self.job + ' --instance INSTANCE --attempt runtime'):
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
    SAMPLE = dict(job='0AB', run='20000000-0000-4000-8000-000000000009', attempt='30000000-0000-4000-8000-000000000001', outcome='cancelled')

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
        for name in self.MODULES:
            module = importlib.import_module(name)
            for key, template in module.STEPS.items():
                with self.subTest(module=name, step=key):
                    self.parses(template.format(**self.SAMPLE))

    def test_refusals_name_commands_only_through_steps(self):
        import ast, importlib, re
        for name in self.MODULES:
            source = Path(importlib.import_module(name).__file__).read_text()
            tree = ast.parse(source)
            steps = next(node for node in tree.body if isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', None) == 'STEPS')
            inside = {id(node) for node in ast.walk(steps)}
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
        self.assertIn("Run " + self.job + " has not ended", said)
        self.assertIn("baton-v12-stack job cancel " + self.display(1) + " --run " + self.job, said)
        self.assertNotIn(run, said)
        host = self.host(run)
        self.assertIsNone(host["closure"])
        self.assertEqual(host["open_phases"], ["implementation"])
        store, _ = self.rows()
        self.assertIsNone(store.operation_record("archive-live"))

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
        """(exit code, stdout, stderr) of one installed command line."""
        import contextlib
        from unittest import mock
        from tools import stack, stack_command
        out, err = io.StringIO(), io.StringIO()
        lifecycle = stack.main  # the stack's own verbs bind sys.stdout when the module loads; hand them this stream
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch.object(stack, "main", lambda argv=None, **named: lifecycle(argv, **dict(named, stream=out))):
            code = stack_command.cli(list(argv))
        return code, out.getvalue(), err.getvalue()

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
        self.assertIn("Job B | Fixture project | Fixture team: MANUAL OPEN   HOST", self.ok("status", "--instance", self.selector))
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
        self.assertIn("baton-v12-stack job finish " + self.display(1) + " --commit C", err)
        self.assertIn("nothing was done", err)
        self.assertEqual(self.closure()["status"], "open")
        self.assertIsNone(HostJobArchive.host(self, run)["closure"])
        # Naming it finishes.
        commit = self.land("The fix", name="named.txt")
        self.assertEqual(self.finish("--commit", commit)["commit"], commit)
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
        answer = self.finish()
        self.assertEqual((answer["outcome"], answer["run"], answer["candidate"], answer["commit"]), ("integrated", self.job_id(), head, landed))
        self.assert_archived()
        self.assertEqual(self.finish()["result"], "already finished and archived")

    def job_id(self):
        return self.job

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
        self.assertNotIn("READY FOR INTEGRATION", err)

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
        self.assertEqual((answer["author"], answer["trailers"]), ("Fixture <f@example.invalid>", []))
        self.assertNotIn("bundle", answer)
        self.assertEqual(self.git(line, "for-each-ref"), refs)
        self.assertEqual([one.name for one in target.parent.iterdir()], ["candidate.diff"])
        # The default output is labelled lines carrying the same facts.
        again = target.parent / "again.diff"
        code, out, err = self.cmd("candidate", "--diff", str(again))
        self.assertEqual(code, 0, err)
        for fact in ("base:     " + base, "head:     " + head, "author:   Fixture <f@example.invalid>", "  moved-to.txt",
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
        err = self.candidate_refused(self.out_dir() / "none.diff", "has no accepted candidate yet", "READY FOR INTEGRATION",
                                     "baton-v12-stack job status " + self.display(1) + " --instance " + self.selector)
        self.assertNotIn("replace-run", err)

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
        from baton_v12.job_manager import reading
        from tests.job_manager.test_job_integration import verdict
        self.candidate(None)
        real = reading.read_status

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
        with mock.patch.object(reading, "read_status", side_effect=accepted):
            code, out, err = self.stack("job", "status", self.display(1), "--instance", self.selector)
        self.assertEqual(code, 0, err)
        runs = json.loads(out)["runs"]
        self.assertEqual([(one["run"], one["headline"]) for one in runs], [(self.job, "READY FOR INTEGRATION")])
        self.assertIn("`baton-v12-stack job candidate " + self.display(1) + " --diff <file>`", runs[0]["reason"])

    def test_an_accepted_candidate_not_found_on_main_refuses_naming_commit(self):
        self.candidate(None)
        code, out, err = self.cmd("finish")
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn("names Job " + self.display(1), err)
        self.assertIn("job finish " + self.display(1) + " --commit C", err)
        self.assertIn("searched " + os.path.realpath(self.source), err)
        self.assertIn("job finish " + self.display(1) + " --repository", err)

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
                self.assertIn("job finish " + self.display(1) + " --repository", err)
                self.assertIn("searched " + os.path.realpath(self.source), err)
        # Naming it finishes, and the instance remembers it for the next finish.
        answer = self.finish("--commit", commit, "--repository", str(elsewhere))
        self.assertEqual((answer["commit"], answer["repository"]), (commit, os.path.realpath(elsewhere)))
        from tools import instance, job_finish
        self.assertEqual(job_finish.recorded_repository(instance.read(self.selector)), os.path.realpath(elsewhere))

    def test_main_naming_the_job_with_other_bytes_finishes_satisfied_elsewhere_via_the_named_command(self):
        head, _ = self.candidate(None)
        fixed = self.land_in(self.source, "Host-fixed instead (" + self.display(1) + ")", "reviewed.txt", "other bytes\n")
        code, out, err = self.cmd("finish")
        self.assertEqual((code, out), (2, ""), err)
        named = "job finish " + self.display(1) + " --commit " + fixed + " --repository " + os.path.realpath(self.source)
        self.assertIn(named, err)
        answer = self.finish(*named.split()[3:])
        self.assertEqual((answer["outcome"], answer["candidate"], answer["commit"]), ("satisfied-elsewhere", head, fixed))
        self.assertIsNotNone(answer["closure"]["job_closure"])
        self.assert_archived()
        self.assertEqual(self.finish(*named.split()[3:])["result"], "already finished and archived")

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
        from tools import instance, job_finish, stack_command
        with mock.patch.object(stack_command, "frozen", return_value=False):
            with self.assertRaisesRegex(instance.InstanceRefusal, "--instance"):
                job_finish.with_own_instance([self.display(1)])
        executable = str(Path(self.selector).parent / instance.DISTRO / "baton-v12-stack")
        with mock.patch.object(stack_command, "frozen", return_value=True), mock.patch.object(sys, "executable", executable):
            self.assertEqual(job_finish.with_own_instance([self.display(1)]), [self.display(1), "--instance", self.selector])
        self.assertEqual(job_finish.with_own_instance(["--instance", "x"]), ["--instance", "x"])

del JobArchiveCase
