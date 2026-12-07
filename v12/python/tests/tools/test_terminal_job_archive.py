"""Deterministic archive visibility through real stores and the owner CLI.

The installer fixture supplies an inert runtime; no provider or engine runs.
"""
import io
import json
from pathlib import Path
from unittest import mock
from uuid import uuid4

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import JobStore, job_archive, manual, read_status, submission, successful_done
from tools import instance, job_manager, job_tui, job_viewer, prerequisite_command
from tests.tools import test_connected_creation
from tests.tools import test_parked_work_nomination as nomination

NOW = "2026-11-30T00:00:00.000Z"


class TerminalJobArchive(test_connected_creation.ConnectedCreationCase):
    def setUp(self):
        super().setUp()
        self.installed(owner_participant="baton.slaw")
        self.selector = instance.layout(self.state)["instance"]
        self.ids = sorted([str(uuid4()), str(uuid4())])
        store, _ = self.rows()
        self.closures = []
        for job in self.ids:
            admitted_manual(store, job, dict(scope=["v12"], wall_seconds=100))
            self.closures.append(manual.close_job(store, job))
        store.close()

    def read(self):
        return read_status(self.owned["job_store"], authority_uuid=self.owned["authority_uuid"],
                           incarnation="archive-reader", clock=lambda: NOW)

    def command(self, command, job, operation):
        out = io.StringIO()
        self.assertEqual(job_manager.main([command, "--instance", self.selector, "--job", job,
                                          "--operation", operation], clock=lambda: NOW, stream=out), 0)
        return json.loads(out.getvalue())

    def test_two_terminal_jobs_restart_restore_history_and_readonly_views(self):
        before = self.read()
        receipt = self.command("archive-job", self.ids[0], "archive-one")
        self.assertEqual(receipt, self.command("archive-job", self.ids[0], "archive-one"))
        with mock.patch.object(JobStore, "open", side_effect=AssertionError("viewer opened writable store")):
            doc = self.read()  # A fresh read-only connection after the writer closed.
            snap = job_viewer.Snapshot(doc, received_at=0, connected=True)
            self.assertEqual(job_tui.view_of(snap).ids(), [self.ids[1]])
            self.assertEqual(job_tui.view_of(snap, archive="archived").ids(), [self.ids[0]])
            self.assertEqual(set(job_tui.view_of(snap, archive="all").ids()), set(self.ids))
            for args, present, absent in (([], self.ids[1], self.ids[0]), (["--archive", "archived"], self.ids[0], self.ids[1])):
                out = io.StringIO()
                self.assertEqual(job_viewer.main(args, source=self.read, stream=out), 0)
                self.assertIn(present, out.getvalue())
                self.assertNotIn(absent, out.getvalue())
            out = io.StringIO()
            self.assertEqual(job_viewer.main(["--job", self.ids[0]], source=self.read, stream=out), 0)
            self.assertIn(self.ids[0], out.getvalue())
            self.assertIn("CLOSED", out.getvalue())
            session = job_tui.Session(self.read)
            self.addCleanup(session.close)
            session.read()
            session._reader.join(timeout=5)
            self.assertTrue(session.poll(), "the read-only archive snapshot did not finish")
            session.key(job_tui.key_name(ord('a')))
            self.assertEqual(session.state.archive, "archived")
            self.assertEqual(session.state.job_id, self.ids[0])
            self.assertIn("Jobs: archived", "\n".join(session.frame(24, 160).lines))
        restored = self.command("restore-job", self.ids[0], "restore-one")
        self.assertFalse(restored["archived"])
        self.assertEqual(set(job_tui.view_of(job_viewer.Snapshot(self.read(), received_at=0)).ids()), set(self.ids))
        self.assertEqual(job_archive.select(self.read(), "archived")["jobs"], [])
        # A delayed exact retry returns its receipt without overwriting the newer restore.
        self.assertEqual(self.command("archive-job", self.ids[0], "archive-one"), receipt)
        self.assertFalse(self.read()["jobs"][0]["archived"])
        with self.assertRaises(ContractRefusal):
            self.command("archive-job", self.ids[1], "archive-one")
        store, _ = self.rows()
        for job, closure in zip(self.ids, self.closures):
            self.assertEqual(manual.close_job(store, job), closure)
        self.assertEqual(json.loads(store.operation_record("archive-one")["result"]), receipt)
        self.assertEqual(json.loads(store.operation_record("restore-one")["result"]), restored)
        after = self.read()
        for job in after["jobs"]:
            job.pop("archive_receipt", None)
        self.assertEqual(after, before)
        # Restoring does not make the next independent archive request a replay.
        self.command("archive-job", self.ids[0], "archive-again")
        self.assertTrue(self.read()["jobs"][0]["archived"])

    def test_open_unknown_and_non_uuid_refused(self):
        store, _ = self.rows()
        opened = str(uuid4())
        admitted_manual(store, opened, dict(scope=["v12"], wall_seconds=100))
        for job in (opened, str(uuid4()), "display-name"):
            with self.assertRaises(ContractRefusal):
                self.command("archive-job", job, "refuse-" + job)
        self.assertFalse(any(job["archived"] for job in self.read()["jobs"]))

    def test_parked_work_visibility_and_linked_work_do_not_change(self):
        self.command("archive-job", self.ids[0], "archive-one")
        doc = self.read()
        parked = dict(authority_uuid=self.owned["authority_uuid"], work_id="parked", phase="parked", job_id=None)
        linked = dict(parked, work_id="linked", job_id=self.ids[0])
        doc.update(works=[parked, linked])
        for mode in job_archive.MODES:
            view = job_tui.view_of(job_viewer.Snapshot(doc, received_at=0), archive=mode)
            self.assertIn((parked["authority_uuid"], "parked"), view.ids())
            self.assertNotIn((linked["authority_uuid"], "linked"), view.ids())

    def test_retired_ordinary_job_keeps_cancellation_and_stage_history(self):
        from baton_v12.job_manager import cancellation
        from tests.job_manager.fixtures import admitted_submit as submit
        from tests.job_manager import fixtures
        store, _ = self.rows()
        job = str(uuid4())
        submit(store, fixtures.submission(jobs=[fixtures.job(job)]))
        cancelled = cancellation.request(store, job_id=job, reason="Retired before admission")
        before = next(row for row in self.read()["jobs"] if row["job_id"] == job)
        self.assertEqual(before["cancellation"]["shutdown"], "complete")
        self.command("archive-job", job, "retired-archive")
        self.command("restore-job", job, "retired-restore")
        after = next(row for row in self.read()["jobs"] if row["job_id"] == job)
        after.pop("archive_receipt")
        self.assertEqual(after, before)
        self.assertEqual(cancellation.request(store, job_id=job, reason="Retired before admission"), cancelled)

    def test_owner_marked_done_is_not_minted_by_archive(self):
        self.command("archive-job", self.ids[0], "archive-one")
        store, _ = self.rows()
        for job in self.ids:
            self.assertIsNone(successful_done.receipt_of(store, job))

    def test_stack_filters_and_owner_authentication(self):
        from tools import stack
        self.command("archive-job", self.ids[0], "archive-one")
        for mode, ids in (("visible", [self.ids[1]]), ("archived", [self.ids[0]]), ("all", self.ids)):
            out = io.StringIO()
            self.assertEqual(stack.status(self.state, reader=self.read, as_json=True, archive=mode, stream=out), 0)
            self.assertEqual([job["job_id"] for job in json.loads(out.getvalue())["jobs"]], ids)
        with mock.patch("tools.job_tui.main", return_value=0) as tui:
            stack.tui(self.state, interval=5, archive="archived")
            self.assertEqual(tui.call_args.args[0][-2:], ["--archive", "archived"])
        with mock.patch("tools.manual_job.os.geteuid", return_value=-1):
            with self.assertRaises(ContractRefusal):
                self.command("restore-job", self.ids[0], "unauthenticated")
        self.assertTrue(self.read()["jobs"][0]["archived"])


class OwnerMarkedDoneArchive(nomination.NominationCase):
    """A committed successful owner.mark-done receipt is the Job's authoritative
    completion fact, so the exact owner-marked Job archives and restores like
    every other terminal disposition, through the real owner commands."""

    def read(self):
        return read_status(self.owned["job_store"], authority_uuid=self.owned["authority_uuid"],
                           incarnation="archive-reader", clock=lambda: NOW)

    def command(self, command, job, operation):
        out = io.StringIO()
        self.assertEqual(job_manager.main([command, "--instance", self.selector, "--job", job,
                                          "--operation", operation], clock=lambda: NOW, stream=out), 0)
        return json.loads(out.getvalue())

    def mark(self, job, request):
        out = io.StringIO()
        self.assertEqual(prerequisite_command.main(["mark-done", "--job", job, "--request", request,
                                                    "--reason", "Owner confirms successful completion",
                                                    "--instance", self.selector], stream=out), 0)
        return json.loads(out.getvalue())

    def archived_of(self, job):
        return next(row for row in self.read()["jobs"] if row["job_id"] == job)["archived"]

    def test_owner_marked_done_archives_restores_and_open_job_refuses(self):
        self.start()
        done_job = self.start(work=self.captures[0]["work_id"], job_id=str(uuid4()),
                              request_file=str(Path(self.root, "a-start.json")))["job_id"]
        request = str(uuid4())
        done = self.mark(done_job, request)
        store, _ = self.rows()
        history = submission.stages_of(store, done_job)
        completion = successful_done.receipt_of(store, done_job)
        self.assertEqual(completion, dict(kind="owner-marked", receipt=done))
        receipt = self.command("archive-job", done_job, "archive-done")
        self.assertTrue(receipt["archived"])
        # The exact retry replays the committed receipt rather than re-deciding.
        self.assertEqual(receipt, self.command("archive-job", done_job, "archive-done"))
        doc = self.read()
        marked = next(row for row in doc["jobs"] if row["job_id"] == done_job)
        self.assertEqual(marked["successful_done"]["kind"], "owner-marked")
        self.assertTrue(marked["archived"])
        snap = job_viewer.Snapshot(doc, received_at=0, connected=True)
        self.assertEqual(job_tui.view_of(snap).ids(), [self.job])
        self.assertEqual(job_tui.view_of(snap, archive="archived").ids(), [done_job])
        self.assertEqual(set(job_tui.view_of(snap, archive="all").ids()), {self.job, done_job})
        self.assertEqual([row["job_id"] for row in job_archive.select(doc, "archived")["jobs"]], [done_job])
        restored = self.command("restore-job", done_job, "restore-done")
        self.assertFalse(restored["archived"])
        self.assertEqual(set(job_tui.view_of(job_viewer.Snapshot(self.read(), received_at=0)).ids()),
                         {self.job, done_job})
        # A delayed exact retry returns its receipt without overwriting the newer restore.
        self.assertEqual(self.command("archive-job", done_job, "archive-done"), receipt)
        self.assertFalse(self.archived_of(done_job))
        # An open Job without a terminal receipt still refuses, before and after.
        for operation in ("open-refused-before", "open-refused-after"):
            with self.assertRaises(ContractRefusal):
                self.command("archive-job", self.job, operation)
        self.assertFalse(self.archived_of(self.job))
        # Completion and attempt history survive archive and restore unchanged.
        self.assertEqual(submission.stages_of(store, done_job), history)
        self.assertEqual(successful_done.receipt_of(store, done_job), completion)
        self.assertEqual(self.mark(done_job, request), done)
        # Restoring does not make the next independent archive request a replay.
        self.command("archive-job", done_job, "archive-again")
        self.assertTrue(self.archived_of(done_job))


from tests.job_manager.fixtures import admitted_manual
