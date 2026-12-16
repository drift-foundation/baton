"""03H: Jobs (code: Work) are archived, never Runs (code: Job), through real stores and the owner CLI.

The installer fixture supplies an inert runtime; no provider or engine runs.
Capture, nomination and mark-done are the real owner operations.
"""
import io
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
        self.assertIn("archive-work", said)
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
        for verb, successor in (("archive-job", "archive-work"), ("restore-job", "restore-work")):
            said = self.refused(verb, self.job, verb + "-run")
            self.assertIn("Runs are never archived", said)
            self.assertIn("manager " + successor + " --instance INSTANCE --job JOB", said)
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
        with self.assertRaisesRegex(Refusal, 'baton-v12-stack job close .* before `baton-v12-stack manager archive-work'):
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
        self.assertIn(argv[0], stack_command.COMMANDS, command)
        if argv[0] == 'job':
            row = max((row for row in cli_renames.RENAMES if tuple(argv[:len(row.new)]) == row.new), key=lambda row: len(row.new))
            parser = job_command.owning_parser(row)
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
        self.assertIn("manager archive-work", err)
        self.assertNotIn("job close", err)
        self.assertIsNone(self.host(run)["closure"])

del JobArchiveCase
