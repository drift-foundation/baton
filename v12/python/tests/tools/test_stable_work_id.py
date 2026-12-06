"""The stable compact Work ID at the production boundary, with real stores.

ONE STORY, PROVED END TO END on the installed fixtures the nomination suite
already runs: a newly captured Work carries a compact operator-facing Work ID
from capture; threads, discussion, tags and labels attach to it BY that ID
while it is parked and before any Job exists, with zero scheduling effects;
owner nomination then updates the existing Work row, and the same thread,
posts, tags and labels answer under the original Work ID without being copied
or reattached. The TUI index and detail put the compact ID first from PARKED
through nomination and under the archive filter, on wide and on 60-column
terminals, and Job/attempt identifiers stay secondary.

WHAT IS REAL. Real Authority, Job and Control stores through the installed
instance fixture, the real CLI entered as argv, the real shared snapshot
through `read_status`, and the real TUI `frame`. No live provider, engine,
network or model; everything disposable lives under the test root.
"""

import contextlib
import io
import json
import uuid
from pathlib import Path

from baton_v12.authority import Authority, Refusal
from baton_v12.job_manager import submission, work_views
from tools import job_tui, work_command
from tests.tools import test_connected_creation, test_job_tui, test_parked_work_nomination

NOW = "2026-12-06T12:00:00.000Z"


class StableWorkIdCase(test_connected_creation.ConnectedCreationCase):
    capture_pair = test_parked_work_nomination.NominationCase.capture_pair
    start_argv = test_parked_work_nomination.NominationCase.start_argv
    start = test_parked_work_nomination.NominationCase.start

    def setUp(self):
        super().setUp()
        self.installed(jobs=[], line_declared_base="a" * 40, canonical_target_id="target-1")
        self.capture_pair()
        self.compact = self.captures[1]["display_id"]

    def command(self, argv, expected=0):
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            code = work_command.main(argv)
        self.assertEqual(code, expected, errors.getvalue())
        return json.loads(output.getvalue()) if expected == 0 else errors.getvalue()

    def annotate(self, verb, *extra, work=None, expected=0):
        return self.command([verb, "--instance", self.selector,
                             "--work", work or self.compact, *extra],
                            expected=expected)

    def snapshot_document(self):
        from baton_v12.job_manager.reading import read_status
        return read_status(self.owned["job_store"], authority_uuid=self.owned["authority_uuid"],
                           incarnation="observer", clock=lambda: NOW,
                           authority_store=self.owned["authority_store"])

    def discussion_rows(self):
        held = self.annotate("discussion")
        return [(one["thread"], one["seq"], one["body"], one["author"])
                for one in held["posts"]], [one["thread"] for one in held["threads"]]


class CapturedAnnotationsSurviveNomination(StableWorkIdCase):
    def test_annotations_by_compact_id_then_nomination_keeps_them_uncopied(self):
        receipt = self.captures[1]
        self.assertEqual(receipt["display_id"], self.compact)
        self.assertRegex(self.compact, r"\AW[1-9][0-9]*\Z")
        store, _ = self.rows()
        self.assertEqual(submission.job_rows(store), [])

        # The Work is discussed, tagged and labelled BY ITS COMPACT ID while
        # parked, before any Job exists.
        opened = self.annotate("open-thread", "--thread", "main",
                               "--operation-id", str(uuid.uuid4()))
        self.assertEqual(opened["work_id"], receipt["work_id"])
        for body in ("scope question", "owner note"):
            self.annotate("post", "--thread", "main", "--body", body,
                          "--operation-id", str(uuid.uuid4()))
        tagged = self.annotate("tag-work", "--tag", "release=2026.12",
                               "--operation-id", str(uuid.uuid4()))
        self.assertEqual(tagged["display_id"], self.compact)
        with Authority.open(self.owned["authority_store"]) as authority:
            authority.grant_capability("baton.slaw", "manage-work-labels")
        labelled = self.command(["label-work",
                                 "--authority-store", self.owned["authority_store"],
                                 "--authority-uuid", self.owned["authority_uuid"],
                                 "--participant", "baton.slaw", "--work", self.compact,
                                 "--operation-id", "op-roadmap", "--label", "roadmap"])
        self.assertEqual(labelled["work_id"], receipt["work_id"])
        before_posts, before_threads = self.discussion_rows()
        self.assertEqual(len(before_posts), 2)
        self.assertEqual(before_threads, ["main"])

        # None of that scheduled anything: still parked, zero Jobs, zero
        # submissions, no selection.
        self.assertEqual(submission.job_rows(store), [])
        with Authority.open_readonly(self.owned["authority_store"]) as authority:
            self.assertEqual(authority.project_work(receipt["work_id"])["phase"], "parked")
            self.assertIsNone(authority.work_selection(receipt["work_id"]))

        # `work show` answers by the compact ID and leads with it.
        shown = self.command(["show", "--instance", self.selector,
                              "--work", self.compact])
        self.assertEqual(shown["display_id"], self.compact)
        self.assertEqual(shown["work_id"], receipt["work_id"])
        self.assertEqual(shown["admission"], "not-selected")
        self.assertEqual([one["body"] for one in shown["discussion"]["posts"]],
                         ["scope question", "owner note"])
        self.assertEqual(shown["tags"], [{"key": "release", "value": "2026.12",
                                          "at": shown["tags"][0]["at"]}])

        # Prerequisites accept the compact spelling and retain canonical IDs.
        from tools import prerequisite_command
        output = io.StringIO()
        prerequisite_command.main(["prerequisite", "add", "--instance", self.selector,
                                   "--work", self.captures[0]["display_id"],
                                   "--requires", self.compact,
                                   "--request", str(uuid.uuid4())], stream=output)
        edge = json.loads(output.getvalue())
        self.assertEqual(edge["work_id"], self.captures[0]["work_id"])
        self.assertEqual(edge["requires"], receipt["work_id"])

        # NOMINATION BY THE COMPACT ID updates the existing Work row; the Job
        # UUID stays a secondary execution reference.
        answered = self.start(work=self.compact)
        self.assertEqual(answered["work_id"], receipt["work_id"])
        exact = self.start()
        self.assertEqual(answered, exact)
        with Authority.open_readonly(self.owned["authority_store"]) as authority:
            projected = authority.project_work(receipt["work_id"])
            self.assertEqual(projected["phase"], "queued")
            self.assertEqual(projected["display_id"], self.compact)
            self.assertEqual(authority.resolve_work(self.compact), receipt["work_id"])
            self.assertEqual(authority.work_capture(receipt["work_id"]), receipt)
            held = authority.work_selection(receipt["work_id"])
            self.assertEqual(held["selection"]["job_id"], self.job)

        # The SAME rows answer under the original Work ID: same threads, same
        # post sequence numbers, same tags and labels -- nothing was copied,
        # reattached or renamed by nomination.
        after_posts, after_threads = self.discussion_rows()
        self.assertEqual((after_posts, after_threads), (before_posts, before_threads))
        self.assertEqual(self.annotate("tags")["tags"][0]["value"], "2026.12")
        read_back = self.command(["labels",
                                  "--authority-store", self.owned["authority_store"],
                                  "--authority-uuid", self.owned["authority_uuid"],
                                  "--work", self.compact])
        self.assertIn("roadmap", read_back["labels"])
        self.assertEqual(read_back["display_id"], self.compact)
        posted = self.annotate("post", "--thread", "main", "--body", "post-nomination",
                               "--operation-id", str(uuid.uuid4()))
        self.assertEqual(posted["seq"], 3)

    def test_restart_replay_and_unknown_compact_references(self):
        receipt = self.captures[1]
        # A fresh handle with empty process memory replays the exact capture,
        # compact ID included, byte for byte.
        with Authority.open(self.owned["authority_store"]) as authority:
            replayed = authority.capture_work(
                self.owner, project_uuid=self.creation_project, source=self.source,
                display_name="B", objective="Implement objective B", labels=["backlog"],
                operation_id=receipt["operation_id"])
            self.assertEqual(json.dumps(replayed, sort_keys=True),
                             json.dumps(receipt, sort_keys=True))
            # A later capture that shares the leading digits extends ITS OWN
            # spelling; the existing Work keeps the ID the operator wrote down.
            decimal = receipt["work_id"].split("-W", 1)[1]
            shared = uuid.UUID(int=int((decimal[:6] + "5" * 38)[:38]), version=4)
            added = authority.capture_work(
                self.owner, project_uuid=self.creation_project, source=self.source,
                display_name="Colliding", objective="Collides on purpose",
                labels=[], operation_id=str(shared))
            self.assertNotEqual(added["display_id"], receipt["display_id"])
            self.assertTrue(added["display_id"].startswith("W" + decimal[:4]))
            self.assertEqual(authority.work_display_id(receipt["work_id"]),
                             receipt["display_id"])
        said = self.annotate("tags", work="W99999999999", expected=2)
        self.assertIn("no Work carries the compact Work ID", said)
        missing = self.start_argv(work="W99999999999")
        from baton_v12.contracts import ContractRefusal
        from tools import job_manager
        with self.assertRaisesRegex((Refusal, ContractRefusal), "no Work carries"):
            job_manager.main(missing)


class TheCompactIdLeadsEveryPresentation(StableWorkIdCase):
    def read(self, fed):
        session = job_tui.Session(fed)
        test_job_tui.read(session)
        return session

    def test_index_detail_narrow_terminal_nomination_and_archive(self):
        doc = self.snapshot_document()
        row = next(work for work in doc["works"]
                   if work["work_id"] == self.captures[1]["work_id"])
        self.assertEqual(row["display_id"], self.compact)
        fed = test_job_tui.Fed(doc)
        session = self.read(fed)
        target = (self.owned["authority_uuid"], self.captures[1]["work_id"])
        while session.state.job_id != target:
            session.key("down")
        painted = session.frame(24, 160)
        line = painted.lines[painted.selected]
        # FIRST on the row: the selection mark, then the compact Work ID.
        self.assertTrue(line.startswith("> " + self.compact + " " + row["display_name"] + " |"), line)
        # A 60-column terminal cuts the tail, never the leading ID.
        narrow = session.frame(8, 60)
        self.assertTrue(narrow.lines[narrow.selected].startswith("> " + self.compact), narrow.lines)
        self.assertLessEqual(max(len(one) for one in narrow.lines), 60)
        session.key("open")
        painted = session.frame(24, 200)
        self.assertTrue(painted.lines[0].startswith(self.compact + " " + row["display_name"] + " |"), painted.lines[0])
        self.assertIn("Work ID: " + self.compact, "\n".join(painted.lines))
        session.key("back")

        # Through nomination: the Work's row becomes the Job's, the compact
        # Work ID stays first and the Job UUID prefix follows as secondary.
        self.start()
        fed.next = self.snapshot_document()
        test_job_tui.read(session)
        self.assertEqual(session.state.job_id, self.job)
        painted = session.frame(24, 160)
        line = painted.lines[painted.selected]
        self.assertTrue(line.startswith("> " + self.compact + " " + self.job[:3]), line)
        session.key("open")
        painted = session.frame(24, 200)
        self.assertTrue(painted.lines[0].startswith(self.compact + " "), painted.lines[0])
        session.key("back")

        # The archive filter keeps the identity: an archived Job's row still
        # leads with its Work's compact ID under `--archive all`.
        archived = dict(fed.next, jobs=[dict(job, archived=True)
                                        for job in fed.next["jobs"]])
        from tools import job_viewer
        for mode in ("archived", "all"):
            selected = __import__("baton_v12.job_manager.job_archive", fromlist=["select"]).select(archived, mode)
            self.assertEqual(len(selected["jobs"]), 1)
        snapshot = job_viewer.read_snapshot(dict(archived, archive_filter="all"), received_at=1000.0)
        lines = job_viewer.render_list(snapshot, now=1000.0)
        said = next(one for one in lines if one.startswith("JOB "))
        self.assertTrue(said.startswith("JOB " + self.compact + " "), said)
        self.assertIn("ARCHIVED", said)
        detail = "\n".join(job_viewer.render_detail(snapshot, self.job, now=1000.0))
        self.assertIn("Work ID      " + self.compact, detail)
        self.assertIn("Job UUID     " + self.job, detail)

    def test_filters_duplicates_and_an_earlier_producers_snapshot(self):
        doc = self.snapshot_document()
        # Project filtering keeps the Works and their IDs.
        from baton_v12.job_manager import project_views
        filtered = project_views.select(doc, self.creation_project)
        self.assertEqual({work["display_id"] for work in filtered["works"]},
                         {one["display_id"] for one in self.captures})
        # Duplicate display names stay distinguishable by the leading ID.
        displays = [work["display_id"] for work in doc["works"]]
        self.assertEqual(len(displays), len(set(displays)))
        # A snapshot an earlier producer published carries no display member:
        # the rows render with the old blank prefix and an honest detail line.
        legacy = dict(doc, works=[{key: value for key, value in work.items()
                                   if key != "display_id"} for work in doc["works"]])
        work_views.validate(legacy)
        fed = test_job_tui.Fed(legacy)
        session = self.read(fed)
        target = (self.owned["authority_uuid"], self.captures[1]["work_id"])
        while session.state.job_id != target:
            session.key("down")
        painted = session.frame(24, 160)
        self.assertTrue(painted.lines[painted.selected].startswith("> " + "".ljust(3) + " " + self.captures[1]["display_name"] + " |"))
        session.key("open")
        self.assertIn("Work ID: none (written by an earlier producer)",
                      "\n".join(session.frame(24, 200).lines))


if __name__ == "__main__":
    import unittest
    unittest.main()
