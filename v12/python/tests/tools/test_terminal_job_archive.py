"""03H: Jobs (code: Work) are archived, never Runs (code: Job), through real stores and the owner CLI.

The installer fixture supplies an inert runtime; no provider or engine runs.
Capture, nomination and mark-done are the real owner operations.
"""
import io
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
        code, out, said = self.outcome(verb, "--instance", self.selector, "--job", job, "--operation", operation)
        self.assertEqual(code, 0, said)
        return json.loads(out)

    def refused(self, verb, job, operation):
        code, out, said = self.outcome(verb, "--instance", self.selector, "--job", job, "--operation", operation)
        self.assertNotEqual(code, 0, out)
        return said

    def mark(self, job):
        out = io.StringIO()
        self.assertEqual(prerequisite_command.main(["mark-done", "--job", job, "--request", str(uuid4()), "--reason", "Owner confirms successful completion",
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
        self.assertIn("manager mark-done", said)
        self.assertIn("disposition close", said)
        self.assertIn("archive-work", said)
        store, _ = self.rows()
        self.assertIsNone(store.operation_record("archive-open"))
        self.assertFalse(self.row(self.read(), self.job)["archived"])

    def test_refused_for_an_unfinished_run_naming_cancel_job(self):
        self.start()
        self.close_work(1, outcome="non-satisfying")
        said = self.refused("archive-work", self.display(1), "archive-unfinished")
        self.assertIn("Run " + self.job + " has not ended", said)
        self.assertIn("manager cancel-job --instance INSTANCE --job " + self.job, said)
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
    def test_legacy_run_receipts_keep_their_job_hidden_until_restored(self):
        job = self.done_run()
        store, _ = self.rows()
        legacy_archive(store, self.job, "legacy-archive")
        doc = self.read()
        self.assertTrue(self.row(doc, self.job)["archived"])
        self.assertTrue(self.work_row(doc, 1).get("archived"))  # the Job is hidden with its Run, nothing reappears
        self.assertEqual(self.work_row(doc, 1)["archive_receipt"]["migrated_from"][0]["operation_id"], "legacy-archive")
        self.assertNotIn(self.job, self.ids(doc, "visible"))
        self.assertIn(self.job, self.ids(doc, "archived"))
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


del JobArchiveCase
