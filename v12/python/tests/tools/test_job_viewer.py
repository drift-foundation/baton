"""W167896 — the read-only Job viewer, driven over REAL status documents.

EVERY SNAPSHOT HERE COMES FROM `projection.status`. A viewer tested against a
handwritten dictionary proves only that it agrees with the fixture beside it;
the thing worth proving is that it reads what the Job Manager actually
publishes, so these cases submit real Jobs into a real store and view the
document that comes out.

AND THE OWNER IS TRAPPED. The viewer is given sources that raise on every act,
because "performs no act" is the acceptance -- not a property of the code as
currently written, which anybody could change tomorrow.
"""

import io
import json
import os
import sys
import time
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "job_manager"))

from baton_v12.job_manager import Unobserved
from tests.job_manager.fixtures import admitted_submit as submit
from baton_v12.job_manager.projection import status             # noqa: E402
from baton_v12.job_manager.store import JobStore                # noqa: E402

from tools import job_viewer                                    # noqa: E402
from tools.job_viewer import (JobViewer, ViewerRefusal, read_locator,  # noqa: E402
                              read_snapshot, render_detail, render_list)

from fixtures import (FakeOperations, NOW, UUID,                 # noqa: E402
                      submission)

from tests.job_manager import fixtures                          # noqa: E402


def _epoch(stamp):
    import datetime

    return datetime.datetime.fromisoformat(
        stamp[:-1] + "+00:00" if stamp.endswith("Z") else stamp).timestamp()


def _stamp(epoch):
    import datetime

    return datetime.datetime.fromtimestamp(
        epoch, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def rows(listed):
    """Only the stage rows. The banner is deliberately never clipped."""
    return [one for one in listed if one.startswith(("  ", "      "))
            and not one.startswith("JOB ")]


def mine(listed):
    """The first stage's own row and its continuation, and nobody else's.

    The fixture carries three stages and the other two are quiet, so an
    unscoped `assertIn("activity unknown", ...)` would pass on their lines
    whatever the stage under test rendered. The stage's row ends with its
    stage id (the fixed columns); the Run's own reason lines (07F UNKNOWN,
    08W D55 FAILED) may name the stage but are not its row.
    """
    held = []
    for one in listed:
        if one.startswith("  ") and one.endswith("/implementation") and not held:
            held.append(one)
        elif held and one.startswith("      "):
            held.append(one)
        elif held:
            break
    return "\n".join(held)


class ViewerCase(unittest.TestCase):
    """One real store, one real status document."""

    def setUp(self):
        self.root = tempfile.TemporaryDirectory(prefix="v12-job-viewer-")
        self.addCleanup(self.root.cleanup)
        self.now = 1000.0
        self.store = JobStore.open(os.path.join(self.root.name, "jobs.sqlite"),
                                   authority_uuid=UUID, incarnation="v",
                                   clock=lambda: NOW)
        self.addCleanup(self.store.close)
        submit(self.store, submission())

    def document(self):
        return status(self.store, Unobserved(), observed_at=NOW)

    def snapshot(self, document=None, received_at=None):
        return read_snapshot(document if document is not None
                             else self.document(),
                             received_at=self.now if received_at is None
                             else received_at)

    def listed(self, snapshot=None, now=None):
        return "\n".join(render_list(snapshot or self.snapshot(),
                                      now=self.now if now is None else now))


class TheViewShowsTheJobsThatAreThere(ViewerCase):

    def test_two_independent_jobs_are_both_visible_and_distinct(self):
        """The whole reason this Work exists: V12 runs Jobs in parallel and an
        operator could not see them."""
        shown = self.listed()
        self.assertIn("JOB Unnamed (job-a)", shown)
        self.assertIn("JOB Unnamed (job-b)", shown)
        # AND THEIR STAGES DO NOT BLEED TOGETHER. job-a has implementation and
        # review; job-b has implementation alone.
        first = shown.index("JOB Unnamed (job-a)")
        second = shown.index("JOB Unnamed (job-b)")
        self.assertLess(first, second)
        self.assertIn("job-a/review", shown[first:second])
        # AND A BLOCKED STAGE SAYS WHAT IT IS WAITING ON, in identities rather
        # than in the document's own internals.
        self.assertIn("held: waiting on job-a/implementation (queued)", shown)
        self.assertNotIn("'open':", shown)
        self.assertNotIn("job-a/", shown[second:])

    def test_reserved_identities_are_not_presented_as_attempts(self):
        """Phase/work identities remain visible; unadmitted attempt identities do not."""
        detail = "\n".join(render_detail(self.snapshot(), "job-a",
                                          now=self.now))
        stage = self.document()["jobs"][0]["stages"][0]
        self.assertIn(stage["stage_id"], detail)
        self.assertIn(stage["work_id"], detail)
        self.assertNotIn(stage["attempt_id"], detail)
        self.assertNotIn(stage["offer_id"], detail)
        self.assertIn("reserved identity — admission unknown", detail)

    def test_a_foreign_identity_refuses_instead_of_rendering_empty(self):
        """An empty detail view for a Job that is not here reads exactly like
        a Job that is here and idle."""
        with self.assertRaises(ViewerRefusal) as caught:
            render_detail(self.snapshot(), "job-zzz", now=self.now)
        self.assertIn("holds no Run", str(caught.exception))


class NothingIsInvented(ViewerCase):

    def test_an_unobserved_attempt_reports_activity_unknown(self):
        """W61599's source exists now, and absence is still `unknown`.

        THIS FIXTURE CARRIES NO ACTIVITY AT ALL, which is the ordinary case for
        a stage nobody has observed: `attempt_activity_of` keeps "no such
        attempt" and "recorded but unobserved" apart and answers `None` members
        for the second. An empty stream is not progress, and nothing here
        derives liveness from the fact that a read returned.
        """
        self.assertIn("activity unknown", self.listed())
        detail = "\n".join(render_detail(self.snapshot(), "job-a",
                                          now=self.now))
        self.assertRegex(detail, r"activity\s+unknown")

    def test_elapsed_comes_from_source_times_and_not_the_wall_clock(self):
        """A stage whose start nobody recorded has an UNKNOWN elapsed. The
        alternative is measuring how long this program has been looking and
        printing it as how long the Job has been running."""
        document = self.document()
        for stage in document["jobs"][0]["stages"]:
            for episode in stage.get("episodes") or []:
                episode["opened_at"] = None
        shown = self.listed(self.snapshot(document))
        self.assertIn("duration unknown", shown)

    def test_episode_opening_is_not_an_invocation_start(self):
        """An episode is opened before admission/launch and cannot time a turn."""
        document = self.document()
        document["observed_at"] = "2026-09-02T00:05:00.000Z"
        shown = self.listed(self.snapshot(document))
        self.assertIn("duration unknown", shown)
        self.assertNotIn("running 5m00s", shown)

    def test_an_unread_manager_says_nobody_looked(self):
        """`canonical: false` is the difference between "nothing is running"
        and "nobody looked", and the view must not quietly render the first."""
        self.assertFalse(self.document()["canonical"])
        self.assertIn("NOT read", self.listed())


class TheViewNeverHidesItsOwnAge(ViewerCase):

    def test_a_fresh_reading_shows_when_it_was_observed(self):
        shown = self.listed()
        self.assertIn("observed at 2026-09-02T00:00:00.000Z", shown)
        self.assertNotIn("STALE", shown)

    def test_an_unrefreshed_view_becomes_conspicuously_stale(self):
        snapshot = self.snapshot()
        shown = self.listed(snapshot, now=self.now + 60)
        self.assertIn("!! STALE", shown)
        self.assertIn("1m00s ago", shown)

    def test_a_failed_read_disconnects_and_keeps_saying_so(self):
        """The last good reading is kept because it was true once -- as long
        as the view says when."""
        taken = [self.document()]

        def source():
            if not taken:
                raise OSError("the status document went away")
            return taken.pop()

        viewer = JobViewer(source, clock=lambda: self.now, sleeper=lambda _: None)
        viewer.refresh()
        self.assertTrue(viewer.snapshot.connected)
        viewer.refresh()
        self.assertFalse(viewer.snapshot.connected)
        shown = "\n".join(render_list(viewer.snapshot, now=self.now))
        self.assertIn("!! DISCONNECTED", shown)
        self.assertIn("OSError", shown)
        # THE JOBS ARE STILL THERE, under the warning rather than instead of it.
        self.assertIn("JOB Unnamed (job-a)", shown)

    def test_a_reconnect_clears_the_warning(self):
        held = [self.document(), None, self.document()]

        def source():
            taken = held.pop()
            if taken is None:
                raise OSError("briefly gone")
            return taken

        viewer = JobViewer(source, clock=lambda: self.now, sleeper=lambda _: None)
        viewer.refresh()
        viewer.refresh()
        self.assertFalse(viewer.snapshot.connected)
        viewer.refresh()
        self.assertTrue(viewer.snapshot.connected)
        self.assertNotIn("DISCONNECTED",
                         "\n".join(render_list(viewer.snapshot, now=self.now)))
        self.assertEqual((viewer.reads, viewer.failures), (3, 1))


class StaleBytesAreNeverReportedFresh(ViewerCase):
    """REVIEW claim168071 [P1] -- the defect this whole viewer exists to
    prevent, which the first form had.

    `age_seconds` used only the LOCAL read time and every refresh reset it, so
    re-reading one unchanged status file forever reported "read 0s ago" with no
    warning. An old document looked fresh indefinitely under the documented
    polling loop.
    """

    def test_rereading_an_unchanged_document_goes_stale(self):
        """The source is not advancing. Reading it again is not news."""
        document = self.document()
        wall = [_epoch(document["observed_at"])]
        viewer = JobViewer(lambda: document, clock=lambda: self.now,
                           wall=lambda: wall[0], sleeper=lambda _: None)
        viewer.refresh()
        fresh = "\n".join(render_list(viewer.snapshot, now=self.now,
                                       wall_now=wall[0]))
        self.assertNotIn("STALE", fresh)
        # SIXTY LOGICAL SECONDS LATER, same bytes, same successful read.
        wall[0] += 60
        viewer.refresh()
        shown = "\n".join(render_list(viewer.snapshot, now=self.now,
                                       wall_now=wall[0]))
        self.assertIn("!! STALE", shown)
        self.assertIn("observed 1m00s ago", shown)

    def test_an_observation_that_was_already_old_is_stale_on_first_read(self):
        """A view that only watched its own reads would call a two-hour-old
        document fresh the instant it opened it."""
        document = self.document()
        wall = _epoch(document["observed_at"]) + 7200
        snapshot = read_snapshot(document, received_at=self.now)
        self.assertTrue(snapshot.stale(self.now, wall_now=wall))
        self.assertIn("!! STALE", "\n".join(
            render_list(snapshot, now=self.now, wall_now=wall)))

    def test_an_advancing_observation_stays_fresh(self):
        """And the reversal: when the manager IS advancing, the view does not
        cry stale -- so the warning means something when it appears."""
        wall = [_epoch(self.document()["observed_at"])]

        def source():
            held = self.document()
            held["observed_at"] = _stamp(wall[0])
            return held

        viewer = JobViewer(source, clock=lambda: self.now,
                           wall=lambda: wall[0], sleeper=lambda _: None)
        for _ in range(4):
            wall[0] += 1
            viewer.refresh()
            self.assertNotIn("STALE", "\n".join(
                render_list(viewer.snapshot, now=self.now, wall_now=wall[0])))

    def test_an_unreadable_observation_time_is_treated_as_stale(self):
        """A view that cannot tell how old its facts are must not present them
        as current."""
        document = dict(self.document(), observed_at="not an instant")
        snapshot = read_snapshot(document, received_at=self.now)
        self.assertTrue(snapshot.stale(self.now, wall_now=self.now))

    def test_refresh_interval_does_not_change_freshness(self):
        document = self.document()
        started = _epoch(document["observed_at"])
        for interval in (0.1, 1.0, 5.0, 30.0):
            for age in (29.9, 30.0):
                with self.subTest(interval=interval, age=age):
                    stream = io.StringIO()
                    JobViewer(lambda: document, clock=lambda: self.now,
                              wall=lambda: started + age, interval=interval,
                              sleeper=lambda _: None).run(ticks=1, stream=stream)
                    self.assertEqual("!! STALE" in stream.getvalue(), age >= 30)
                    self.assertEqual(job_viewer.stale_after(interval), 30.0)

class AMalformedRefreshDoesNotEndTheView(ViewerCase):
    """REVIEW claim168071 [P2]. The read was inside the handler and the PARSE
    was outside it, so a truncated document -- which the documented shell
    redirection produces while the file is being replaced -- escaped and exited
    the command. A viewer that dies because it caught its source mid-write is
    worse than one that says so and looks again."""

    def viewer(self, held):
        return JobViewer(lambda: held.pop(0), clock=lambda: self.now,
                         sleeper=lambda _: None)

    def test_a_truncated_document_disconnects_and_keeps_the_last_view(self):
        viewer = self.viewer([self.document(), b"{"])
        viewer.refresh()
        viewer.refresh()
        self.assertFalse(viewer.snapshot.connected)
        shown = "\n".join(render_list(viewer.snapshot, now=self.now))
        self.assertIn("!! DISCONNECTED", shown)
        self.assertIn("refused:", shown)
        self.assertIn("JOB Unnamed (job-a)", shown)

    def test_a_json_list_is_refused_rather_than_crashing(self):
        """`held.get` on a list raises AttributeError, which escapes as a
        crash rather than as the refusal this is."""
        with self.assertRaises(ViewerRefusal) as caught:
            read_snapshot(b"[1, 2, 3]", received_at=self.now)
        self.assertIn("one document", str(caught.exception))

    def test_the_loop_retries_after_a_bad_document(self):
        viewer = self.viewer([self.document(), b"{", self.document()])
        viewer.refresh()
        viewer.refresh()
        viewer.refresh()
        self.assertTrue(viewer.snapshot.connected)
        self.assertEqual((viewer.reads, viewer.failures), (3, 1))

    def test_a_nested_malformed_document_never_replaces_the_good_one(self):
        """REVIEW claim168169 [P2]. `{"schema": ..., "jobs": [null]}` carried
        the right schema, passed, REPLACED the last good snapshot, and then
        raised `AttributeError` from the renderer -- outside refresh's handler,
        so the command died holding a view it had already thrown away.
        Validating the top level alone is not validating the document."""
        for broken in ({"jobs": [None]},
                       {"jobs": "not a list"},
                       {"jobs": [{"job_id": "job-a", "stages": [None]}]},
                       {"jobs": [{"job_id": "job-a", "stages": "no"}]},
                       {"jobs": [{"job_id": "job-a", "stages": [
                           {"stage_id": "s", "episodes": [None]}]}]},
                       {"jobs": [{"job_id": "job-a", "stages": [
                           {"stage_id": "s", "artifacts": "no"}]}]}):
            with self.subTest(broken=str(broken)[:40]):
                good = self.document()
                viewer = self.viewer([good, dict(good, **broken)])
                viewer.refresh()
                viewer.refresh()
                self.assertFalse(viewer.snapshot.connected)
                # THE GOOD DOCUMENT IS STILL THERE, and rendering it does not
                # raise.
                shown = "\n".join(render_list(viewer.snapshot, now=self.now))
                self.assertIn("!! DISCONNECTED", shown)
                self.assertIn("JOB Unnamed (job-a)", shown)

    def test_detail_on_a_first_unreadable_snapshot_does_not_exit(self):
        """"I have not managed to look" and "I looked and it is not there"
        are different answers, and only the second is about the Job."""
        viewer = self.viewer([b"{", self.document()])
        viewer.refresh()
        self.assertFalse(viewer.snapshot.connected)
        shown = "\n".join(render_detail(viewer.snapshot, "job-a",
                                         now=self.now))
        self.assertIn("no readable observation yet", shown)
        # AND THE NEXT READ RECOVERS, which is the point of not exiting.
        viewer.refresh()
        self.assertIn("STAGE job-a/implementation",
                      "\n".join(render_detail(viewer.snapshot, "job-a",
                                               now=self.now)))

    def test_a_connected_snapshot_without_the_job_still_refuses(self):
        """A view that answered "not read yet" for a Job that genuinely is not
        in a readable snapshot would hide a real absence."""
        viewer = self.viewer([self.document()])
        viewer.refresh()
        with self.assertRaises(ViewerRefusal):
            render_detail(viewer.snapshot, "job-zzz", now=self.now)

    def test_an_oversize_document_disconnects_rather_than_exiting(self):
        viewer = self.viewer([self.document(),
                              b"x" * (job_viewer.MAX_SNAPSHOT_BYTES + 1)])
        viewer.refresh()
        viewer.refresh()
        self.assertFalse(viewer.snapshot.connected)
        self.assertIn("JOB Unnamed (job-a)", "\n".join(
            render_list(viewer.snapshot, now=self.now)))


class TheIntervalIsFiniteAndPositive(ViewerCase):
    """Zero is convenient in a test that does not want to sleep and is not a
    reason to admit it in the user command."""

    def test_a_spinning_or_nonfinite_interval_refuses(self):
        for wrong in (0, -1, float("nan"), float("inf"), "x", None):
            with self.subTest(interval=repr(wrong)):
                with self.assertRaises(ViewerRefusal):
                    job_viewer.checked_interval(wrong)

    def test_the_command_refuses_one_too(self):
        import io

        stream = io.StringIO()
        code = job_viewer.main(["--status", "/dev/null", "--interval", "0"],
                               stream=stream)
        self.assertEqual(code, 2)
        self.assertIn("spin", stream.getvalue())


class TheBoundsAreHonest(ViewerCase):

    def test_an_oversize_snapshot_refuses_rather_than_omitting_jobs(self):
        """A view that dropped the tail would silently omit Jobs -- and a Job
        an operator cannot see is the failure this Work exists to fix."""
        with self.assertRaises(ViewerRefusal) as caught:
            read_snapshot(b"x" * (job_viewer.MAX_SNAPSHOT_BYTES + 1),
                          received_at=self.now)
        self.assertIn("refusing rather than showing", str(caught.exception))

    def test_a_foreign_schema_refuses(self):
        with self.assertRaises(ViewerRefusal):
            read_snapshot({"schema": "baton.v12.job-status/1"},
                          received_at=self.now)

    def test_a_locator_read_is_bounded_and_visibly_truncated(self):
        place = os.path.join(self.root.name, "result.log")
        with open(place, "wb") as handle:
            handle.write(b"L" * (job_viewer.MAX_LOCATOR_BYTES + 4096))
        shown = read_locator({"locator": place})
        self.assertLess(len(shown), job_viewer.MAX_LOCATOR_BYTES + 400)
        self.assertIn("truncated at", shown)

    def test_an_artifact_without_a_locator_is_unavailable_not_guessed(self):
        with self.assertRaises(ViewerRefusal) as caught:
            read_locator({"output_name": "result", "locator": None})
        self.assertIn("nothing this view is permitted to read",
                      str(caught.exception))

    def test_a_stage_with_no_frozen_output_says_unavailable(self):
        detail = "\n".join(render_detail(self.snapshot(), "job-a",
                                          now=self.now))
        self.assertIn("unavailable (no frozen output", detail)

    def test_read_locator_takes_no_path_operand(self):
        """A HELPER-SHAPE CHECK, and nothing more. Review claim168257: this is
        not evidence of manager permission -- that comes from
        `select_artifact` walking snapshot identities, which
        `test_the_artifact_is_selected_out_of_the_snapshot_by_identity` and the
        owner-produced case hold. Kept because a path operand appearing here
        later would be worth noticing."""
        import inspect

        taken = inspect.signature(read_locator).parameters
        self.assertEqual([one for one in taken], ["artifact", "opener"])


class TheDrillDownIsWiredAndUsesLocatorSemantics(ViewerCase):
    """REVIEW claim168071 [P2]. `main`/`render_detail` never called
    `read_locator`, and the standalone helper opened a locator STRING as a host
    pathname -- so an ordinary `file:///...` retained-result locator failed.
    Taking a dict from the caller was never evidence of manager permission
    either; selection now starts from the snapshot and walks identities.
    """

    def published(self, **changed):
        """A SYNTHETIC artifact in the manager's own artifact SHAPE.

        Labelled accurately after review claim168257: this writes a local file
        and injects an artifact document with a made-up digest. It is useful
        for the locator rules -- `file:///`, relative refusal, non-regular
        refusal, truncation -- because those are about the LOCATOR and not
        about provenance. It is NOT an owner-produced frozen output, and the
        earlier docstring calling it one overstated the fixture.
        `TheOwnerProducedArtifactReachesTheView` is where a real one is
        carried through.
        """
        place = os.path.join(self.root.name, "result.log")
        with open(place, "wb") as handle:
            handle.write(b"the retained result\n")
        held = {"output_name": "result", "artifact_id": "artifact-1",
                "media_type": "text/plain", "bytes": 20,
                "content_digest": "sha256:" + "c" * 64,
                "locator": "file://" + place}
        held.update(changed)
        document = self.document()
        document["jobs"][0]["stages"][0]["artifacts"] = [held]
        return document, held, place

    def test_a_file_uri_locator_is_read_as_a_locator(self):
        """`integration_bundle` already treats `file:///...` as a locator; the
        viewer was opening the whole URI as a filename."""
        _, artifact, place = self.published()
        self.assertTrue(artifact["locator"].startswith("file:///"))
        self.assertEqual(job_viewer.locator_path(artifact["locator"]), place)
        self.assertEqual(read_locator(artifact), "the retained result\n")

    def test_an_absolute_path_locator_also_reads(self):
        _, artifact, place = self.published(locator=None)
        artifact["locator"] = place
        self.assertEqual(read_locator(artifact), "the retained result\n")

    def test_a_relative_reference_is_never_resolved_against_the_cwd(self):
        """Where this program happens to be running is not part of the
        manager's meaning."""
        for wrong in ("result.log", "./result.log", "s3://bucket/key",
                      "file://relative"):
            with self.subTest(locator=wrong):
                with self.assertRaises(ViewerRefusal) as caught:
                    job_viewer.locator_path(wrong)
                self.assertIn("absolute local locators",
                              str(caught.exception))

    def test_the_artifact_is_selected_out_of_the_snapshot_by_identity(self):
        document, artifact, _ = self.published()
        snapshot = read_snapshot(document, received_at=self.now)
        stage = document["jobs"][0]["stages"][0]["stage_id"]
        self.assertEqual(
            job_viewer.select_artifact(snapshot, "job-a", stage, "result"),
            artifact)

    def test_an_unpublished_artifact_or_stage_refuses(self):
        document, _, _ = self.published()
        snapshot = read_snapshot(document, received_at=self.now)
        stage = document["jobs"][0]["stages"][0]["stage_id"]
        for job_id, stage_id, name in (("job-a", stage, "not-published"),
                                       ("job-a", "job-a/nope", "result"),
                                       ("job-zzz", stage, "result")):
            with self.subTest(name=name):
                with self.assertRaises(ViewerRefusal):
                    job_viewer.select_artifact(snapshot, job_id, stage_id,
                                               name)

    def test_a_locator_that_is_not_a_regular_file_refuses(self):
        """A fifo would block this program forever and a symlink would let the
        manager's locator name bytes outside what it published."""
        place = os.path.join(self.root.name, "pipe")
        os.mkfifo(place)
        with self.assertRaises(ViewerRefusal) as caught:
            read_locator({"locator": place})
        self.assertIn("regular file", str(caught.exception))
        linked = os.path.join(self.root.name, "linked.log")
        os.symlink("/etc/hostname", linked)
        with self.assertRaises(ViewerRefusal):
            read_locator({"locator": linked})

    def test_the_drill_down_banner_uses_the_configured_threshold(self):
        """REVIEW claim168257 [P2]. `_drilled` called `_banner` without the
        configured threshold, so a 3 s-old observation was fresh in the Job
        view and STALE in its artifact view at `--interval 5`. One document
        cannot be two ages."""
        document, _, _ = self.published()
        document["observed_at"] = _stamp(time.time() - 3)
        place = os.path.join(self.root.name, "status.json")
        with open(place, "w", encoding="utf-8") as handle:
            json.dump(document, handle)
        stage = document["jobs"][0]["stages"][0]["stage_id"]
        argv = ["--status", place, "--job", "job-a", "--stage", stage,
                "--artifact", "result"]
        wide = io.StringIO()
        self.assertEqual(job_viewer.main(argv + ["--interval", "5"],
                                         stream=wide), 0)
        self.assertNotIn("STALE", wide.getvalue())
        # The same observation has the same age at the default interval.
        narrow = io.StringIO()
        self.assertEqual(job_viewer.main(argv + ["--interval", "1"],
                                         stream=narrow), 0)
        self.assertNotIn("STALE", narrow.getvalue())

    def test_the_command_drills_down_through_identities(self):
        import io

        document, _, _ = self.published()
        place = os.path.join(self.root.name, "status.json")
        with open(place, "w", encoding="utf-8") as handle:
            json.dump(document, handle)
        stage = document["jobs"][0]["stages"][0]["stage_id"]
        stream = io.StringIO()
        code = job_viewer.main(["--status", place, "--job", "job-a",
                                "--stage", stage, "--artifact", "result"],
                               stream=stream)
        self.assertEqual(code, 0)
        shown = stream.getvalue()
        self.assertIn("ARTIFACT result", shown)
        self.assertIn("the retained result", shown)

    def test_drilling_down_without_identities_refuses(self):
        import io

        document, _, _ = self.published()
        place = os.path.join(self.root.name, "status.json")
        with open(place, "w", encoding="utf-8") as handle:
            json.dump(document, handle)
        stream = io.StringIO()
        code = job_viewer.main(["--status", place, "--artifact", "result"],
                               stream=stream)
        self.assertEqual(code, 2)
        self.assertIn("selected by identity", stream.getvalue())


class TheKnownIdentitiesAreShown(ViewerCase):
    """REVIEW claim168071 [P2]. `projection.status` supplies stage.runtime
    including the assignment, and allocation information; the view ignored
    them, so a document carrying a known worker and assignment rendered
    neither."""

    def reserved(self):
        """A REAL scheduler reservation, not an invented allocation document.

        Review claim168169 [P2]: my previous fixture wrote an `allocation_id`
        the scheduler does not publish, so it passed while the viewer missed
        the actual shape -- `assignment_id`, `worker_id`, `participant`,
        `lane`, `generation`, `allocation_state`. A fixture that invents the
        field it is checking proves only that the reader agrees with the
        fixture.
        """
        from tests.job_manager.test_scheduling import pool, principals

        from baton_v12.job_manager import episodes, scheduler
        from baton_v12.job_manager.submission import stage_rows

        document = pool()
        scheduler.activate_pool(self.store, document, principals(document))
        [row] = [one for one in stage_rows(self.store)
                 if one["stage_id"] == "job-a/implementation"]
        live = episodes.live_of(self.store, row["stage_id"])
        allocation = scheduler.reserve(
            self.store, episodes.attempting(dict(row), live))
        return dict(allocation)

    def running(self, allocation=None):
        document = self.document()
        stage = document["jobs"][0]["stages"][0]
        stage["state"] = "running"
        stage["runtime"] = {
            "runtime_id": "runtime-7f3a", "execution_runtime": "oci",
            "assignment": {"work_ref": "0000000a-W1",
                           "participant": "baton.worker", "generation": 3},
            "activity": None}
        stage["allocation"] = allocation or {"episode": stage["episode"], "assignment_id": stage["attempt_id"]}
        return document

    def test_the_real_scheduler_reservation_is_displayed(self):
        """The reservation exists BEFORE any runtime does, so its worker and
        assignment are facts of their own rather than runtime members."""
        allocation = self.reserved()
        snapshot = read_snapshot(self.running(allocation), received_at=self.now)
        detail = "\n".join(render_detail(snapshot, "job-a", now=self.now))
        for member in ("assignment_id", "worker_id", "participant", "lane",
                       "allocation_state"):
            self.assertIn(str(allocation[member]), detail,
                          member + " is not shown")
        self.assertRegex(detail, r"reserved worker\s+" +
                         str(allocation["worker_id"]))
        self.assertRegex(detail, r"reservation state\s+" +
                         str(allocation["allocation_state"]))

    def test_a_reservation_without_a_runtime_still_shows_its_worker(self):
        """An assignment before a runtime exists is exactly the case an
        operator asks about: reserved, not yet started."""
        allocation = self.reserved()
        document = self.document()
        document["jobs"][0]["stages"][0]["allocation"] = allocation
        snapshot = read_snapshot(document, received_at=self.now)
        detail = "\n".join(render_detail(snapshot, "job-a", now=self.now))
        self.assertIn(str(allocation["worker_id"]), detail)
        self.assertIn(str(allocation["assignment_id"]), detail)
        # No runtime fact is asserted when none was published.
        self.assertNotIn("runtime recorded:", detail)

    def test_the_runtime_fixed_assignment_fields_are_rendered(self):
        """These are the runtime's OWN assignment, retained beside the
        scheduler's reservation rather than instead of it."""
        snapshot = read_snapshot(self.running(), received_at=self.now)
        detail = "\n".join(render_detail(snapshot, "job-a", now=self.now))
        for expected in ("runtime-7f3a", "oci", "baton.worker",
                         "0000000a-W1"):
            self.assertIn(expected, detail)
        self.assertRegex(detail, r"assigned gen\s+3")

    def test_an_absent_runtime_and_reservation_say_unknown(self):
        snapshot = self.snapshot()
        detail = "\n".join(render_detail(snapshot, "job-a", now=self.now))
        self.assertNotIn("runtime recorded:", detail)
        self.assertIn("reserved identity — admission unknown", detail)

    def test_an_exact_identifier_is_never_clipped_in_detail(self):
        """A 100-column clamp cut identifiers in half -- precisely the view an
        operator opened the detail for."""
        document = self.running()
        stage = document["jobs"][0]["stages"][0]
        snapshot = read_snapshot(document, received_at=self.now)
        detail = "\n".join(render_detail(snapshot, "job-a", now=self.now))
        self.assertIn(stage["attempt_id"], detail)
        self.assertIn(stage["offer_id"], detail)
        self.assertGreater(max(len(one) for one in detail.splitlines()), 100)


class EachPhaseNamesItsWorker(ViewerCase):
    """083 (owner 2026-12-20): the Job detail names, per phase, the worker
    that served it -- provider, model@level -- from a REAL reservation."""

    def reserved(self):
        """A REAL reservation of impl-a, a claude worker at claude-opus-5-5@medium."""
        from tests.job_manager.test_scheduling import pool, principals

        from baton_v12.job_manager import episodes, model_catalog, scheduler
        from baton_v12.job_manager.submission import stage_rows

        document = pool()
        document["workers"][0]["provider"] = "claude"
        document["workers"][0]["identity"] = model_catalog.identity("claude", "claude-opus-5-5", "max-1", "impl-a", level="medium")
        scheduler.activate_pool(self.store, document, principals(document))
        [row] = [one for one in stage_rows(self.store) if one["stage_id"] == "job-a/implementation"]
        allocation = scheduler.reserve(self.store, episodes.attempting(dict(row), episodes.live_of(self.store, row["stage_id"])))
        self.assertEqual(allocation["worker_id"], "impl-a")

    def test_a_phase_with_no_current_allocation_still_names_the_worker_that_served_it(self):
        """Review r1 (3): once the phase's attempt has no current allocation
        (e.g. a review while an implementation correction runs), it still
        names its latest allocation's worker -- never the current identity."""
        from unittest import mock

        from baton_v12.job_manager import scheduler
        self.reserved()
        with mock.patch.object(scheduler, "allocation_of", return_value=None):
            document = self.document()
        stage = document["jobs"][0]["stages"][0]
        self.assertNotIn("worker_identity", stage)
        self.assertEqual((stage["served_by"]["provider"], stage["served_by"]["model"]), ("claude", "claude-opus-5-5@medium"))
        self.assertIn("  Workers: implementation (role) claude claude-opus-5-5@medium",
                      render_detail(self.snapshot(document), "job-a", now=self.now))

    def test_the_detail_names_the_reserved_workers_provider_and_model_at_level(self):
        self.reserved()
        detail = render_detail(self.snapshot(), "job-a", now=self.now)
        self.assertIn("  Workers: implementation (role) claude claude-opus-5-5@medium", detail)
        listed = self.listed()
        self.assertIn("  Workers: implementation (role) claude claude-opus-5-5@medium", listed.splitlines())


class TheViewerPerformsNoAct(ViewerCase):

    class Trap:
        """Every act the operator surface must not have."""

        def __init__(self, document):
            self._document = document
            self.reads = 0

        def __call__(self):
            self.reads += 1
            return self._document

        def _refuse(self, *_a, **_k):
            raise AssertionError("the viewer performed an act")

        submit = claim = cancel = serve = reconcile = clean = _refuse
        advance = apply = freeze = settle = _refuse

    def test_refreshing_only_reads(self):
        trap = self.Trap(self.document())
        viewer = JobViewer(trap, clock=lambda: self.now, sleeper=lambda _: None)
        viewer.run(ticks=3, stream=open(os.devnull, "w"))
        self.assertEqual(trap.reads, 3)

    def test_the_store_is_unchanged_by_being_viewed(self):
        """The disposable owner state is established before and compared
        after, rather than assumed."""
        before = json.dumps(self.document(), sort_keys=True)
        viewer = JobViewer(lambda: self.document(), clock=lambda: self.now,
                           sleeper=lambda _: None)
        viewer.run(ticks=3, stream=open(os.devnull, "w"))
        render_detail(viewer.snapshot, "job-a", now=self.now)
        self.assertEqual(json.dumps(self.document(), sort_keys=True), before)

    def test_the_module_constructs_no_serving_factory(self):
        """Read the imports rather than the paragraph promising the absence."""
        import ast
        import pathlib

        source = (pathlib.Path(job_viewer.__file__)).read_text(encoding="utf-8")
        names = set()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                names.update(one.name for one in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module)
        self.assertEqual(names, {"argparse", "datetime", "json", "os", "stat",
                                 "sys", "time", "baton_v12.job_manager", "tools",
                                 "tools.job_observation", "baton_v12.job_manager.admission_drain", "baton_v12.fault_detail"})
        fault_imports = [node for node in ast.walk(ast.parse(source))
                         if isinstance(node, ast.ImportFrom) and node.module == "baton_v12.fault_detail"]
        self.assertEqual([[item.name for item in node.names] for node in fault_imports], [["sentence"]])
        drain_imports = [node for node in ast.walk(ast.parse(source))
                         if isinstance(node, ast.ImportFrom) and node.module == "baton_v12.job_manager.admission_drain"]
        self.assertEqual([[item.name for item in node.names] for node in drain_imports], [["summary"]])
        # THE IDENTIFIERS, NOT THE PROSE. A text search here is satisfied --
        # or defeated -- by the very paragraph that promises the absence: the
        # module docstring says "no submit, claim, cancel, serve", so grepping
        # for "serve" finds the promise rather than an act. So this walks what
        # the module actually NAMES.
        used = set()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Name):
                used.add(node.id)
            elif isinstance(node, ast.Attribute):
                used.add(node.attr)
        for absent in ("serve", "submit", "claim", "cancel", "reconcile",
                       "ControlStore", "JobStore", "Deployment", "connect",
                       "execute", "executemany", "commit", "cursor"):
            self.assertNotIn(absent, used)

    def test_a_changed_observation_is_visible_on_the_next_tick(self):
        """THE REFRESH LATENCY, TESTED LOGICALLY RATHER THAN BY WAITING.

        The selected target is a visible update within 2s at 1s polling. What
        makes that true is that a change costs AT MOST ONE INTERVAL -- the
        view never holds a reading for two ticks and never needs a second
        pass to notice. Measuring that with a stopwatch would prove only how
        busy this machine was; measuring the tick count proves the property.
        """
        first = self.document()
        second = self.document()
        second["observed_at"] = "2026-09-02T00:00:05.000Z"
        second["jobs"][0]["stages"][0]["state"] = "running"
        held = [second, first]
        viewer = JobViewer(lambda: held.pop(), clock=lambda: self.now,
                           interval=1.0, sleeper=lambda _: None)
        viewer.refresh()
        self.assertNotRegex("\n".join(render_list(viewer.snapshot, now=self.now)), r"unknown \(reported state: running\)")
        viewer.refresh()
        shown = "\n".join(render_list(viewer.snapshot, now=self.now))
        self.assertRegex(shown, r"unknown \(reported state: running\)")
        self.assertIn("2026-09-02T00:00:05.000Z", shown)
        # ONE tick, not two: at a 1s interval that is a 1s worst case.
        self.assertEqual(viewer.reads, 2)

    def test_the_loop_sleeps_between_reads_and_does_not_spin(self):
        slept = []
        viewer = JobViewer(lambda: self.document(), clock=lambda: self.now,
                           interval=1.0, sleeper=slept.append)
        viewer.run(ticks=4, stream=open(os.devnull, "w"))
        # THREE, not four: the sleep paces the NEXT read and after the last
        # one there is no next read.
        self.assertEqual(slept, [1.0, 1.0, 1.0])


class TheCanonicalReaderIsExercised(ViewerCase):
    """The REAL `projection.status` through a CANONICAL operations surface.

    WHAT THIS IS EVIDENCE OF, stated exactly (review claim168169 [P1]): the
    projection and the formatter, driven with a SIMULATED operations answer.
    `FakeOperations.frozen` is the fixture saying "the manager's answer is
    completed"; it is not the `observation_from` + `_Observing` observation of
    a durable model-free completion account, and the no-act check below is
    against this same fake's recorded calls rather than the real reader's
    owner boundaries.

    `TheRealObservationReaderReachesTheView` is where that reader is actually
    exercised. These cases are kept because the projection and formatter are
    worth covering cheaply -- not because they establish the observation.
    """

    def canonical(self, prepare=None):
        operations = FakeOperations()
        if prepare is not None:
            prepare(operations)
        held = status(self.store, operations, observed_at=NOW)
        self.assertTrue(held["canonical"])
        return operations, held

    def test_a_canonical_read_does_not_carry_the_nobody_looked_warning(self):
        _, held = self.canonical()
        shown = "\n".join(render_list(read_snapshot(held,
                                                     received_at=self.now),
                                       now=self.now))
        self.assertNotIn("NOT read", shown)
        self.assertIn("JOB Unnamed (job-a)", shown)

    def test_two_jobs_stay_isolated_through_the_canonical_reader(self):
        _, held = self.canonical()
        self.assertEqual(sorted(one["job_id"] for one in held["jobs"]),
                         ["job-a", "job-b"])
        shown = "\n".join(render_list(read_snapshot(held,
                                                     received_at=self.now),
                                       now=self.now))
        first, second = shown.index("JOB Unnamed (job-a)"), shown.index("JOB Unnamed (job-b)")
        self.assertNotIn("job-b/", shown[first:second])
        self.assertNotIn("job-a/", shown[second:])

    def test_a_model_free_completed_stage_renders_through_the_real_reader(self):
        """The completion path this viewer has to be able to show, taken from
        the canonical reader rather than from a document written here."""
        def prepare(operations):
            operations.frozen("job-a/implementation", "completed")

        _, held = self.canonical(prepare)
        states = {one["stage_id"]: one["state"]
                  for job in held["jobs"] for one in job["stages"]}
        self.assertEqual(states["job-a/implementation"], "completed")
        snapshot = read_snapshot(held, received_at=self.now)
        shown = "\n".join(render_list(snapshot, now=self.now))
        self.assertIn("completed", shown)
        # AND THE DEPENDENT STAGE IS NO LONGER HELD BEHIND IT.
        self.assertNotEqual(states["job-a/review"], "blocked")

    def test_a_held_stage_says_what_it_is_waiting_on(self):
        _, held = self.canonical()
        shown = "\n".join(render_list(read_snapshot(held,
                                                     received_at=self.now),
                                       now=self.now))
        self.assertIn("held: waiting on job-a/implementation", shown)

    def test_the_canonical_read_performs_no_act(self):
        """The operations surface records every act it is asked for, so an
        empty record is evidence rather than an assurance."""
        operations, held = self.canonical()
        before = list(operations.calls)
        snapshot = read_snapshot(held, received_at=self.now)
        render_list(snapshot, now=self.now)
        render_detail(snapshot, "job-a", now=self.now)
        self.assertEqual(operations.calls, before)
        self.assertEqual([one for one in operations.calls
                          if one[0] not in ("recover",)], [])


class TheRealObservationReaderReachesTheView(
        __import__("tests.tools.test_stage_execution", fromlist=["x"])
        .TwoBoundJobsTraverseServingAndCorrection):
    """REVIEW claim168169 [P1] -- the selected acceptance, over the ACTUAL
    reader.

    `TheCanonicalReaderIsExercised` drives the real projection with a
    SIMULATED operations answer (`FakeOperations.frozen`). That is useful
    evidence about the formatter and the projection and it is labelled as such
    there -- but it is not the current `observation_from` + `_Observing`
    observation of a durable model-free completion account, and the no-act
    check on a fake's own calls cannot establish the real reader's owner and
    factory boundaries.

    So this reuses the existing real fixture the review named and renders what
    that reader actually produces. It builds no provider, runs no engine or
    model, and adds no projection.
    """

    def test_the_view_renders_the_real_model_free_completion(self):
        from contextlib import ExitStack
        from unittest import mock

        from baton_v12.authority import Authority
        from baton_v12.integration import IntegrationStore
        from baton_v12.job_manager import episodes_of, status
        from tools import job_manager, stage_execution

        judges = self.judgment_workers()
        with mock.patch.object(self, "judgment_workers", return_value=judges):
            held, deployment, result_id, result = self.pending_judgments()
        stage = {"job_id": "job-b", "kind": "integration",
                 "stage_id": "job-b/integration",
                 **episodes_of(held.job, "job-b/integration")[-1]}
        document = self.composed_document(
            line_declared_base=self.base, result_judgment_workers=judges,
            **self.traversing())
        for execution in deployment.judges.values():
            self.judgment_turn(held, execution)
        self.tick(held)
        self.drive_job(held.job, held.composed, "job-b", "integration",
                       "completed", ticks=14)

        with ExitStack() as guards:
            # THE SAME NO-ACT TRAPS THE REAL FIXTURE USES, so "read-only" is
            # the owners' own refusal rather than this case's assurance.
            for owner, method in (
                    (Authority, "open"), (Authority, "session"),
                    (IntegrationStore, "open"),
                    (stage_execution, "operations_from"),
                    (stage_execution.Integration, "run"),
                    (stage_execution.Integration, "finish"),
                    (stage_execution.scheduler, "activate_pool"),
                    (stage_execution.review_cycles, "create_line")):
                guards.enter_context(mock.patch.object(
                    owner, method,
                    side_effect=AssertionError("the view acted: " + method)))
            observed = stage_execution.observation_from(
                document, held.job, held.control, checkout=self.checkout)
            projected = status(held.job,
                               job_manager._Observing(held.control, observed),
                               observed_at=NOW)
            # THE VIEWER, over what the real reader produced.
            snapshot = read_snapshot(projected, received_at=1000.0)
            shown = "\n".join(render_list(snapshot, now=1000.0))
            detail = "\n".join(render_detail(snapshot, "job-b", now=1000.0))

        self.assertTrue(snapshot.canonical)
        self.assertNotIn("NOT read", shown)
        # BOTH JOBS, BOUND AND SEPARATE, through the real observation.
        self.assertIn("JOB Unnamed (job-a)", shown)
        self.assertIn("JOB Unnamed (job-b)", shown)
        first, second = shown.index("JOB Unnamed (job-a)"), shown.index("JOB Unnamed (job-b)")
        self.assertNotIn("job-b/", shown[first:second])
        self.assertNotIn("job-a/", shown[second:])
        # THE MODEL-FREE COMPLETION: completed with no runtime at all.
        states = {one["stage_id"]: one["state"]
                  for job in projected["jobs"] for one in job["stages"]}
        self.assertEqual(states["job-b/integration"], "completed")
        self.assertIn("completed", detail)
        # ACTIVITY STAYS UNKNOWN even here, because this completion has no
        # runtime at all and therefore nothing observed it.
        self.assertRegex(detail, r"activity\s+unknown")

    def test_a_foreign_job_still_refuses_against_the_real_reader(self):
        from unittest import mock

        from baton_v12.job_manager import status
        from tools import job_manager, stage_execution

        judges = self.judgment_workers()
        with mock.patch.object(self, "judgment_workers", return_value=judges):
            held, deployment, result_id, result = self.pending_judgments()
        document = self.composed_document(
            line_declared_base=self.base, result_judgment_workers=judges,
            **self.traversing())
        observed = stage_execution.observation_from(
            document, held.job, held.control, checkout=self.checkout)
        projected = status(held.job,
                           job_manager._Observing(held.control, observed),
                           observed_at=NOW)
        snapshot = read_snapshot(projected, received_at=1000.0)
        with self.assertRaises(ViewerRefusal):
            render_detail(snapshot, "job-zzz", now=1000.0)


# ONLY THE TWO CASES BELOW, not the parent's whole suite. Subclassing reuses
# the real fixture -- which is the point -- but `unittest` would otherwise
# discover and re-run every inherited case here, doubling a heavy suite for no
# extra evidence. The loader skips a non-callable attribute, so the inherited
# tests are unbound rather than re-run; the fixture methods they share stay.
_MINE = ("test_the_view_renders_the_real_model_free_completion",
         "test_a_foreign_job_still_refuses_against_the_real_reader")
for _name in [one for one in dir(TheRealObservationReaderReachesTheView)
              if one.startswith("test_") and one not in _MINE]:
    setattr(TheRealObservationReaderReachesTheView, _name, None)


class TheOwnerProducedArtifactReachesTheView(
        __import__("tests.job_manager.test_managed_integration_capacity",
                   fromlist=["x"]).ADecisionIsJournalledBeforeTheWorkExists):
    """REVIEW claim168257 -- an ACTUAL frozen artifact, carried through.

    `TheDrillDownIsWiredAndUsesLocatorSemantics` injects an artifact document
    with a made-up digest; it is honest about the locator RULES and says so,
    but it is not an owner-produced output. This one freezes a real result
    through `request_freeze`, reads the artifacts back through the manager's
    own `frozen_output_of` -- not the freeze call's answer -- carries them
    through the real projection, and then selects and reads by identity.

    The locator is the worker's own, named in the sealed result, so the file
    the view reads is the one the owner recorded rather than one this case
    pointed it at afterwards.
    """

    def frozen_artifacts(self):
        from baton_v12.worker_manager.output import frozen_output_of

        from tests.manager.test_output import OutputCase

        store, stage, allocation, answer = self.registered()
        place = os.path.join(self.root, "retained-result.txt")
        with open(place, "wb") as handle:
            handle.write(b"the owner's own retained result\n")
        outputs = OutputCase.present()
        outputs[0]["artifact"] = dict(outputs[0]["artifact"],
                                      locator="file://" + place)
        self.collected("prepare-attempt-1", outputs=outputs)
        held = frozen_output_of(self._control, "prepare-attempt-1")
        return store, stage, held, place

    def projected(self, store, artifacts):
        """The REAL projection, carrying the owner's own artifacts."""
        from baton_v12.job_manager.projection import status

        operations = fixtures.FakeOperations()
        operations.frozen("job-a/integration", "completed",
                          artifacts=artifacts)
        return status(store, operations, observed_at=fixtures.NOW)

    def test_an_owner_produced_artifact_is_selected_and_read(self):
        store, stage, frozen, place = self.frozen_artifacts()
        [owned] = frozen["artifacts"]
        document = self.projected(store, frozen["artifacts"])
        snapshot = read_snapshot(document, received_at=1000.0)
        # SELECTED BY IDENTITY out of what the projection published.
        chosen = job_viewer.select_artifact(snapshot, "job-a",
                                            "job-a/integration",
                                            owned["output_name"])
        self.assertEqual(chosen["content_digest"], owned["content_digest"])
        self.assertEqual(chosen["locator"], owned["locator"])
        # AND READ, BOUNDED, from the locator the OWNER recorded.
        self.assertEqual(read_locator(chosen),
                         "the owner's own retained result\n")

    def test_the_owners_artifact_is_shown_in_the_detail_view(self):
        store, stage, frozen, place = self.frozen_artifacts()
        [owned] = frozen["artifacts"]
        snapshot = read_snapshot(self.projected(store, frozen["artifacts"]),
                                 received_at=1000.0)
        detail = "\n".join(render_detail(snapshot, "job-a", now=1000.0))
        self.assertIn(owned["output_name"], detail)
        self.assertIn(owned["locator"], detail)
        self.assertNotIn("unavailable (no frozen output",
                         detail.split("STAGE job-a/integration")[-1])

    def test_an_owner_locator_whose_file_is_gone_is_unavailable_not_invented(self):
        """The owner recorded where it put the artifact; if that is no longer
        there, the view says so rather than producing content."""
        store, stage, frozen, place = self.frozen_artifacts()
        [owned] = frozen["artifacts"]
        os.remove(place)
        with self.assertRaises(ViewerRefusal) as caught:
            read_locator(owned)
        self.assertIn("could not be opened", str(caught.exception))


_OWNER_MINE = ("test_an_owner_produced_artifact_is_selected_and_read",
               "test_the_owners_artifact_is_shown_in_the_detail_view",
               "test_an_owner_locator_whose_file_is_gone_is_unavailable_not_invented")
for _name in [one for one in dir(TheOwnerProducedArtifactReachesTheView)
              if one.startswith("test_") and one not in _OWNER_MINE]:
    setattr(TheOwnerProducedArtifactReachesTheView, _name, None)


class TheCommandIsOrdinary(ViewerCase):

    def written(self):
        place = os.path.join(self.root.name, "status.json")
        with open(place, "w", encoding="utf-8") as handle:
            json.dump(self.document(), handle)
        return place

    def test_it_reads_a_status_document_an_operator_already_has(self):
        import io

        stream = io.StringIO()
        code = job_viewer.main(["--status", self.written(), "--ticks", "1",
                                "--interval", "1"], stream=stream)
        self.assertEqual(code, 0)
        self.assertIn("JOB Unnamed (job-a)", stream.getvalue())
        self.assertIn("JOB Unnamed (job-b)", stream.getvalue())

    def test_a_detail_request_for_an_absent_job_refuses_with_status_two(self):
        import io

        stream = io.StringIO()
        code = job_viewer.main(["--status", self.written(), "--job", "job-zzz",
                                "--ticks", "1", "--interval", "1"],
                               stream=stream)
        self.assertEqual(code, 2)
        self.assertIn("refused:", stream.getvalue())


if __name__ == "__main__":                                  # pragma: no cover
    unittest.main()


class TheDurationSaysWhetherItIsStillRunning(ViewerCase):
    """W385431 -- the provider duration, rendered for what it is.

    THE DEFECT: the worker records the provider PROCESS's own `ended_at` when
    that process exits and only then runs its verification command, so the
    duration stops moving while the stage is still open -- and both the list
    row and the detail row said `running 15s`. A frozen figure under a live
    word, getting more convincing as the clock moved.

    THE DOCUMENT IS THE REAL ONE and the stage members are set on it, exactly
    as the activity cases above do: this is about what the RENDERER does with
    a published exchange, and the exchange reader's own correlation rules are
    held by `tests/manager/test_exchange.py` against the real publisher.
    """

    ATTEMPT = "attempt-1"
    STARTED = 30.0
    SEQUENCE = "sequence-1"
    DIGEST = "sha256:" + "c" * 64

    def observed(self, *, state="running", ended=None, **spoiled):
        """One status document whose first stage carries an invocation."""
        document = self.document()
        stage = document["jobs"][0]["stages"][0]
        stage["state"] = state
        stage["attempt_id"] = self.ATTEMPT
        stage["episodes"][0]["attempt_id"] = self.ATTEMPT
        stage["allocation"] = {"episode": stage["episode"], "assignment_id": self.ATTEMPT}
        # W306793: the real publisher pairs a working exchange with a live
        # runtime; the position words need that positive evidence.
        stage["runtime"] = {"execution_runtime": "running"}
        invocation = {"attempt_id": self.ATTEMPT, "operation": "work",
                      "scope": "provider-process", "sequence_id": self.SEQUENCE,
                      "command_digest": self.DIGEST,
                      "started_at": _stamp(_epoch(NOW) - self.STARTED),
                      "deadline_at": _stamp(_epoch(NOW) + 60.0),
                      "ended_at": None if ended is None
                                  else _stamp(_epoch(NOW) - ended)}
        invocation.update(spoiled)
        stage["exchange"] = {"transport": "baton.worker-exchange/1",
                             "sequence_id": self.SEQUENCE, "state": "working",
                             "command": {"sequence_id": self.SEQUENCE,
                                         "command_digest": self.DIGEST},
                             "invocation": invocation}
        return document

    def shown(self, document):
        snapshot = read_snapshot(document, received_at=self.now)
        return ("\n".join(render_list(snapshot, now=self.now)),
                "\n".join(render_detail(snapshot, "job-a", now=self.now)))

    def test_a_LIVE_invocation_is_the_only_one_called_running(self):
        listed, detail = self.shown(self.observed())
        self.assertIn("running 30s", mine(listed.splitlines()))
        self.assertRegex(detail, r"duration\s+running 30s")
        self.assertNotIn("provider ran", listed + detail)
        self.assertNotIn("has not ended", listed + detail)

    def test_an_ENDED_invocation_under_an_OPEN_stage_is_PAST_TENSE(self):
        listed, detail = self.shown(self.observed(ended=15.0))
        row = mine(listed.splitlines())
        self.assertIn("provider ran 15s", row)
        self.assertIn("provider invocation ended after 15s; this stage has "
                      "not ended", row)
        self.assertNotRegex(listed, r"running\s+15s")
        self.assertRegex(detail, r"duration\s+provider ran 15s")
        self.assertIn("provider invocation ended after 15s; this stage has "
                      "not ended", detail)
        # AND NOTHING SAYS THE STAGE OR THE JOB IS DONE.
        self.assertIn("IN PROGRESS", listed)
        self.assertNotIn("timeout not applicable", listed)

    def test_the_FIXED_COLUMNS_still_carry_the_STAGE_ID(self):
        """Review R1's rule: the variable-width sentence goes on its own
        continuation line and the identity an operator came for survives the
        100-column list."""
        listed, _detail = self.shown(self.observed(ended=15.0))
        row = [one for one in listed.splitlines()
               if "job-a/implementation" in one and one.startswith("  ")][0]
        self.assertLessEqual(len(row), 100)
        self.assertTrue(row.endswith("job-a/implementation"))

    def test_a_TERMINAL_stage_reports_the_frozen_duration_and_no_note(self):
        for state in ("completed", "exceptional", "changes-requested"):
            with self.subTest(state=state):
                listed, detail = self.shown(self.observed(state=state,
                                                          ended=15.0))
                self.assertIn("provider ran 15s", mine(listed.splitlines()))
                self.assertNotRegex(listed, r"running\s+15s")
                self.assertNotIn("has not ended", listed + detail)
                self.assertIn("timeout not applicable (stage ended)", listed)

    def test_UNATTRIBUTED_or_MALFORMED_timing_keeps_its_unknown(self):
        for why, spoiled in (("foreign attempt", {"attempt_id": "attempt-9"}),
                             ("malformed ending", {"ended_at": "bad"}),
                             ("another scope", {"scope": "dispatch"}),
                             ("another command",
                              {"command_digest": "sha256:" + "d" * 64})):
            with self.subTest(why=why):
                listed, detail = self.shown(self.observed(**spoiled))
                self.assertIn("duration unknown", mine(listed.splitlines()))
                self.assertNotIn("provider ran", listed + detail)
                self.assertNotIn("has not ended", listed + detail)


class TheTrustedActivityCountIsShownAndNeverEmbellished(ViewerCase):
    """W61599's count reaches the view, and the one distinction that matters.

    THE PRODUCER PUTS IT ON THE ATTEMPT, `delegation` OBSERVES IT AND
    `projection` PUBLISHES IT at `runtime.activity`. This view reads that and
    nothing else -- it gains no store handle, no connection and no second read
    path, which is the rule W167896 was built on.

    THE INSTANT IS THE MANAGER'S RECEIPT TIME. Owner ruling M174788 allows an
    update admitted while the operation was live to ARRIVE AFTER COMPLETION, so
    a relative age is honest only while the stage is live. These cases are
    mostly about that one boundary.
    """

    ATTEMPT = "attempt-1"

    def observed(self, *, state="running", count=1_468_006, ago=4.0,
                 instant=True):
        """One status document whose first stage carries a real activity row."""
        document = self.document()
        stage = document["jobs"][0]["stages"][0]
        stage["state"] = state
        stage["attempt_id"] = "attempt-1"
        stage["runtime"] = {
            "runtime_id": "runtime-7f3a", "execution_runtime": "oci",
            "assignment": {"work_ref": "0000000a-W1",
                           "participant": "baton.worker", "generation": 3},
            "activity": {"attempt_id": self.ATTEMPT,
                         "bytes_observed": count,
                         "observed_at": (_stamp(_epoch(NOW) - ago)
                                         if instant else None)}}
        return document

    def shown(self, document):
        snapshot = read_snapshot(document, received_at=self.now)
        return ("\n".join(render_list(snapshot, now=self.now)),
                "\n".join(render_detail(snapshot, "job-a", now=self.now)))

    # -- absence, in each of the three shapes it arrives in ------------------

    def test_every_shape_of_absence_reports_unknown(self):
        """THREE DIFFERENT ABSENCES, ONE HONEST ANSWER. No runtime at all, a
        runtime with no activity member, and a recorded attempt nobody has
        observed. The first is "nobody looked"; the third is "nothing seen
        yet"; neither is a count."""
        for label, mutate in (
                ("no runtime", lambda stage: stage.pop("runtime", None)),
                ("no member", lambda stage: stage.update(runtime={
                    "runtime_id": "r", "execution_runtime": "oci",
                    "assignment": None})),
                ("unobserved", lambda stage: stage.update(runtime={
                    "runtime_id": "r", "execution_runtime": "oci",
                    "assignment": None,
                    "activity": {"attempt_id": self.ATTEMPT,
                                 "bytes_observed": None,
                                 "observed_at": None}}))):
            with self.subTest(absence=label):
                document = self.document()
                mutate(document["jobs"][0]["stages"][0])
                listed, detail = self.shown(document)
                self.assertIn("activity unknown", listed)
                self.assertRegex(detail, r"activity\s+unknown")

    def test_a_known_zero_is_not_an_unknown_count(self):
        listed, detail = self.shown(self.observed(count=0))
        self.assertIn("activity 0 B", listed)
        self.assertRegex(detail, r"activity\s+0 B")

    # -- a live stage -------------------------------------------------------

    def test_a_live_stage_shows_the_count_and_a_relative_age(self):
        listed, detail = self.shown(self.observed(state="running", ago=4.0))
        self.assertIn("1.40 MiB", listed)
        self.assertIn("activity observed 4s ago", listed)
        self.assertRegex(detail, r"activity\s+1\.40 MiB observed 4s ago")

    def test_the_count_is_read_from_the_snapshot_and_not_invented(self):
        """Two different counts render differently. A view that ignored the
        document would pass every other case in this class."""
        for count, text in ((900, "900 B"), (2048, "2.00 KiB"),
                            (3 << 30, "3.00 GiB")):
            with self.subTest(count=count):
                _listed, detail = self.shown(self.observed(count=count))
                self.assertIn(text, detail)

    # -- the boundary this whole packet exists for --------------------------

    def test_a_terminal_stage_shows_the_instant_and_never_an_age(self):
        """THE CASE THAT WOULD HAVE CAUGHT THE DEFECT. `4s ago` beside
        `completed` invites an operator to read a finished attempt as a running
        one -- and it gets WORSE with time, because the apparent freshness
        improves as the clock moves while nothing is running. A terminal stage
        shows the absolute instant and the word `last`."""
        for state in ("completed", "changes-requested", "exceptional"):
            with self.subTest(state=state):
                document = self.observed(state=state, ago=4.0)
                instant = (document["jobs"][0]["stages"][0]
                           ["runtime"]["activity"]["observed_at"])
                listed, detail = self.shown(document)
                self.assertIn("1.40 MiB", detail)
                self.assertIn("last at " + instant, detail)
                for shown in (listed, detail):
                    self.assertNotIn(" ago", shown.split("activity", 1)[1]
                                     .split("\n", 1)[0])

    def test_a_live_stage_and_a_terminal_one_disagree_on_purpose(self):
        """The same count and the same instant, rendered two ways. This is the
        difference the boundary exists to make, held in one case so it cannot
        be satisfied by a formatter that ignores the state."""
        _l, live = self.shown(self.observed(state="running"))
        _t, done = self.shown(self.observed(state="completed"))
        self.assertRegex(live, r"activity\s+1\.40 MiB observed \d+s ago")
        self.assertNotIn("last at", live)
        self.assertIn("last at", done)
        # The banner's own "read Ns ago" is the snapshot's clock; the activity
        # row is what must carry no relative age.
        self.assertNotIn(" ago", [one for one in done.splitlines()
                                  if "activity" in one][0])

    def test_a_missing_instant_is_unknown_rather_than_now(self):
        """A count with no instant is not a fresh one. Neither rendering may
        substitute the snapshot's own clock for a receipt this manager does not
        have."""
        for state in ("running", "completed"):
            with self.subTest(state=state):
                _listed, detail = self.shown(self.observed(state=state,
                                                           instant=False))
                self.assertIn("1.40 MiB", detail)
                self.assertIn(job_viewer.UNKNOWN,
                              detail.split("activity", 1)[1]
                              .split("\n", 1)[0])
                self.assertNotIn(" ago", detail.split("activity", 1)[1]
                                 .split("\n", 1)[0])

    # -- the two clocks stay apart ------------------------------------------

    def test_snapshot_staleness_and_activity_age_are_separate_clocks(self):
        """A FRESH SNAPSHOT CAN CARRY AN OLD ACTIVITY INSTANT, and that is a
        true and useful thing to show. The banner describes how old the
        OBSERVATION DOCUMENT is; the activity age describes when the manager
        last received a count. Folding either into the other would report one
        program's behaviour as the other's."""
        document = self.observed(state="running", ago=3600.0)
        snapshot = read_snapshot(document, received_at=self.now)
        listed = "\n".join(render_list(snapshot, now=self.now))
        # The snapshot is fresh -- no stale banner -- and the activity is an
        # hour old.
        self.assertNotIn("STALE", listed.upper())
        self.assertIn("1h00m ago", listed)

    # -- and it is still a view ---------------------------------------------

    def test_rendering_activity_opens_no_store_and_performs_no_act(self):
        """The viewer gains NO second read path. Rendering the count touches
        the snapshot it was handed and nothing else."""
        from unittest import mock

        import sqlite3

        document = self.observed()
        with mock.patch.object(sqlite3, "connect",
                               side_effect=AssertionError("opened a store")):
            listed, detail = self.shown(document)
        self.assertIn("1.40 MiB", listed)
        self.assertIn("1.40 MiB", detail)

    def test_activity_changes_no_view_decision(self):
        """IT IS A DIAGNOSTIC AND NOTHING BRANCHES ON IT. Approver ruling
        M61707: a count is not proof of useful work. The rendered lines are
        identical apart from the activity column itself."""
        without = [one for one in self.shown(self.observed(count=0))[0]
                   .splitlines() if not one.startswith("      activity")]
        with_count = [one for one in self.shown(self.observed(count=1_468_006))[0]
                      .splitlines() if not one.startswith("      activity")]
        self.assertEqual(len(without), len(with_count))
        for left, right in zip(without, with_count):
            self.assertEqual(left.split("activity")[0],
                             right.split("activity")[0])


class TheDefaultWidthKeepsEveryFactItCarries(ViewerCase):
    """R1, review 2026-09-15T14-42-20Z. The ordinary CLI renders at 100 columns
    and offers no width operand, so "it fits in detail" is not an answer.

    THE WHOLE-LINE CUT TOOK THE END OF THE TIMESTAMP AND THE ENTIRE STAGE ID.
    That is worse than losing the new field: the identity an operator pastes
    somewhere else is what the list existed to give them, and it went missing on
    ordinary valid counts rather than on malformed input. The fixed-width
    columns keep the identity; the variable-width timing moved to its own
    bounded line, as `reason` already does.
    """

    def observed(self, state, count=1_468_006, ago=4.0):
        document = self.document()
        stage = document["jobs"][0]["stages"][0]
        stage["state"] = state
        stage["attempt_id"] = "attempt-1"
        stage["runtime"] = {
            "runtime_id": "runtime-7f3a", "execution_runtime": "oci",
            "assignment": None,
            "activity": {"attempt_id": "attempt-1", "bytes_observed": count,
                         "observed_at": _stamp(_epoch(NOW) - ago)}}
        return document, stage["stage_id"], \
            stage["runtime"]["activity"]["observed_at"]

    def test_every_terminal_state_keeps_count_instant_and_identity_at_width(self):
        for state in ("completed", "changes-requested", "exceptional"):
            with self.subTest(state=state):
                document, stage_id, instant = self.observed(state)
                snapshot = read_snapshot(document, received_at=self.now)
                listed = render_list(snapshot, now=self.now)
                text = "\n".join(listed)
                # DEFAULT WIDTH, the one the ordinary command uses. The banner
                # is deliberately exempt from clipping -- cutting a warning
                # cuts the warning off the front of the warning -- so the
                # bound is asserted over the stage rows this change touches.
                self.assertTrue(all(len(one) <= 100 for one in rows(listed)),
                                max(rows(listed), key=len))
                self.assertIn("1.40 MiB", text)
                self.assertIn(instant, text, "the instant was clipped")
                self.assertIn(stage_id, text, "the stage identity was lost")
                # SCOPED TO THIS STAGE. The banner carries its own "read 0s
                # ago", which is the snapshot's clock and not the activity's.
                self.assertNotIn(" ago", mine(listed))
                detail = "\n".join(render_detail(snapshot, "job-a",
                                                 now=self.now))
                self.assertIn(instant, detail)
                self.assertIn(stage_id, detail)

    def test_a_live_stage_keeps_its_identity_too(self):
        document, stage_id, _instant = self.observed("running")
        listed = render_list(read_snapshot(document, received_at=self.now),
                             now=self.now)
        self.assertTrue(all(len(one) <= 100 for one in rows(listed)))
        self.assertIn(stage_id, "\n".join(listed))
        self.assertIn("observed 4s ago", "\n".join(listed))

    def test_a_quiet_stage_gains_no_continuation_line(self):
        """`unknown` has no timing to carry, so it costs no line. A view that
        grew a blank row per stage would have made the list worse for the
        ordinary case in order to serve the rare one."""
        document, _id, _instant = self.observed("running", count=None)
        listed = render_list(read_snapshot(document, received_at=self.now),
                             now=self.now)
        self.assertEqual([one for one in listed
                          if one.startswith("      activity")], [])

    def test_a_malformed_instant_cannot_widen_the_line(self):
        """The document is the manager's, but a malformed one does not get to
        decide this program's line width."""
        document, _id, _instant = self.observed("completed")
        (document["jobs"][0]["stages"][0]["runtime"]["activity"]
         ["observed_at"]) = "Z" * 5000
        listed = render_list(read_snapshot(document, received_at=self.now),
                             now=self.now)
        self.assertTrue(all(len(one) <= 100 for one in rows(listed)),
                        max(rows(listed), key=len))


class AnInvalidCountIsUnknownAndNeverAnException(ViewerCase):
    """R2, review 2026-09-15T14-42-20Z. An introduced consumer failure.

    `bytes_observed: 10**400` is valid JSON, far inside the 4 MiB input bound,
    and the previous constant-`unknown` rendering displayed that snapshot
    without complaint. The new float conversion raised `OverflowError` --
    outside `refresh`'s last-good-snapshot handler, and past `main`, which
    catches only `ViewerRefusal`. So the ordinary command could die on a
    document it used to render.

    THE TRUSTED PRODUCER CANNOT EMIT THIS. Its own parser bounds the count, so
    this is about what a consumer must survive rather than an emission anybody
    has observed.
    """

    def carrying(self, count):
        document = self.document()
        stage = document["jobs"][0]["stages"][0]
        stage["state"] = "running"
        stage["attempt_id"] = "attempt-1"
        stage["runtime"] = {"runtime_id": "r", "execution_runtime": "oci",
                            "assignment": None,
                            "activity": {"attempt_id": "attempt-1",
                                         "bytes_observed": count,
                                         "observed_at": NOW}}
        return document

    def test_an_enormous_integer_renders_unknown_through_a_real_json_read(self):
        """THROUGH THE REAL PATH: JSON text, `read_snapshot`, then both
        renderers -- which is where the exception actually occurred."""
        raw = json.dumps(self.carrying(10 ** 400))
        self.assertLess(len(raw), job_viewer.MAX_SNAPSHOT_BYTES)
        snapshot = read_snapshot(json.loads(raw), received_at=self.now)
        listed = render_list(snapshot, now=self.now)
        detail = "\n".join(render_detail(snapshot, "job-a", now=self.now))
        self.assertIn("activity unknown", mine(listed))
        self.assertRegex(detail, r"activity\s+unknown")

    def test_the_ordinary_refresh_and_render_survive_it(self):
        """`refresh` installs the snapshot and rendering happens outside its
        handler, so the crash had to be reproduced through the running view."""
        place = os.path.join(self.root.name, "status.json")
        with open(place, "w", encoding="utf-8") as writing:
            json.dump(self.carrying(10 ** 400), writing)
        # THE ORDINARY SOURCE THE CLI BUILDS, so this drives the real read.
        viewer = JobViewer(job_viewer._source_from(place), interval=1.0)
        taken = viewer.refresh()
        self.assertTrue(taken.connected, taken.failure)
        self.assertIn("activity unknown",
                      mine(render_list(viewer.snapshot, now=self.now)))

    def test_every_out_of_domain_count_is_unknown(self):
        for count in (-1, True, False, 1.5, "1024", None, [1],
                      job_viewer.MAX_ACTIVITY_BYTES + 1, 10 ** 400):
            with self.subTest(count=count):
                snapshot = read_snapshot(self.carrying(count),
                                         received_at=self.now)
                self.assertIn("activity unknown",
                              mine(render_list(snapshot, now=self.now)))

    def test_the_largest_valid_producer_count_still_renders(self):
        """THE BOUND IS A BOUND, not a refusal of every large number. The
        producer's own ceiling is admitted and formatted."""
        snapshot = read_snapshot(
            self.carrying(job_viewer.MAX_ACTIVITY_BYTES), received_at=self.now)
        line = mine(render_list(snapshot, now=self.now))
        self.assertNotIn("activity unknown", line)
        self.assertIn("GiB", line)

    def test_the_viewer_ceiling_is_the_producers_own(self):
        """Two copies of one number, held together. The worker manager's parser
        and this view must agree on what a count may be, or one of them is
        refusing what the other published."""
        from baton_v12.worker_manager import exchange

        self.assertEqual(job_viewer.MAX_ACTIVITY_BYTES,
                         exchange.MAX_ACTIVITY_BYTES)


class TheWorkerDeclaredEndingIsRenderedFromTheRealProjection(ViewerCase):
    """W385424 -- a sealed worker declaration, through `projection.status`.

    THE DOCUMENT IS NOT WRITTEN HERE. The stage reaches `exceptional` through
    the projection's own `_DISPOSITIONS` mapping of a frozen `unable` result,
    and the declaration axis travels on the composed diagnostic exactly as
    `delegation.ManagerOperations.observe` publishes it -- including the
    binding checks that refuse a diagnostic about another attempt. What these
    cases assert is what an operator actually sees on both the list and the
    detail line.

    THE PRODUCER'S OWN MEMBER NAMES drive the fixture, so a rename in
    `failure_cause` fails this case rather than quietly emptying a line.
    """

    def declaration(self, **members):
        from baton_v12.worker_manager import failure_cause

        held = {name: {"known": False, "value": None, "why": "fixture"}
                for name in failure_cause.WORKER_DECLARATION_MEMBERS}
        for name, value in members.items():
            held[name] = {"known": True, "value": value, "source": "fixture"}
        return held

    def failing(self, stage_id="job-a/implementation", declaration=None):
        from baton_v12.job_manager.episodes import identities
        from baton_v12.worker_manager.failure_cause import DIAGNOSTIC_SCHEMA

        operations = FakeOperations()
        operations.frozen(stage_id, "unable")
        _offer, attempt_id = identities(UUID, stage_id, 1)
        if declaration is not None:
            operations.observations[stage_id]["diagnostics"] = {
                "schema": DIAGNOSTIC_SCHEMA, "attempt_id": attempt_id,
                "cause": None, "unknown": {"why": "fixture", "absent": []},
                "absent_records": [], "worker_declaration": declaration}
        held = status(self.store, operations, observed_at=NOW)
        states = {one["stage_id"]: one["state"]
                  for job in held["jobs"] for one in job["stages"]}
        self.assertEqual(states[stage_id], "exceptional")
        return held

    def shown(self, held):
        snapshot = read_snapshot(held, received_at=self.now)
        return ("\n".join(render_list(snapshot, now=self.now)),
                "\n".join(render_detail(snapshot, "job-a", now=self.now)))

    def test_a_PROVIDER_TIMEOUT_is_rendered_on_the_LIST_and_the_DETAIL(self):
        held = self.failing(declaration=self.declaration(
            disposition="unable", declared_ending="provider-failed",
            failure_reason="timeout", seconds_bound=3600,
            seconds_bound_source="job-default",
            verification_attempted=False))
        for rendered in self.shown(held):
            self.assertIn("worker declared unable: the provider did not "
                          "finish (provider timed out)", rendered)
            self.assertIn("1h00m provider bound (job-default)", rendered)
            self.assertIn("verification not attempted", rendered)
            self.assertNotIn("cause unknown", rendered)

    def test_a_FAILED_VERIFICATION_renders_DIFFERENTLY(self):
        held = self.failing(declaration=self.declaration(
            disposition="unable", declared_ending="verification-failed",
            verification_attempted=True, verification_status=1))
        for rendered in self.shown(held):
            self.assertIn("worker declared unable: its own verification "
                          "command failed", rendered)
            self.assertIn("verification ended 1", rendered)
            self.assertNotIn("provider timed out", rendered)

    def test_an_unadmitted_exceptional_state_keeps_unknown_cause(self):
        for rendered in self.shown(self.failing()):
            self.assertIn("unknown (reported state: exceptional)", rendered)
            self.assertIn("cause unknown", rendered)
            self.assertNotIn("worker declared", rendered)

    def test_a_FOREIGN_ATTEMPTS_diagnostic_never_reaches_a_LINE(self):
        """`delegation` refuses a diagnostic about another attempt, so the
        declaration cannot arrive on this stage's row at all."""
        from baton_v12.contracts import ContractRefusal
        from baton_v12.worker_manager.failure_cause import DIAGNOSTIC_SCHEMA

        operations = FakeOperations()
        operations.frozen("job-a/implementation", "unable")
        operations.observations["job-a/implementation"]["diagnostics"] = {
            "schema": DIAGNOSTIC_SCHEMA, "attempt_id": "attempt-somebody-else",
            "cause": None, "worker_declaration": self.declaration(
                disposition="unable", declared_ending="provider-failed")}
        with self.assertRaises(ContractRefusal) as caught:
            status(self.store, operations, observed_at=NOW)
        self.assertIn("another attempt", str(caught.exception))

    def test_the_VIEW_PERFORMS_NO_ACT_while_rendering_a_declaration(self):
        operations = FakeOperations()
        operations.frozen("job-a/implementation", "unable")
        operations.observations["job-a/implementation"]["diagnostics"] = None
        held = status(self.store, operations, observed_at=NOW)
        before = list(operations.calls)
        self.shown(held)
        self.shown(held)
        self.assertEqual(operations.calls, before)


class RecordedPhaseFailureReason(ViewerCase):
    def test_phase_result_reason_is_shared_by_list_and_detail(self):
        from tools import job_observation
        document = self.document()
        job = document['jobs'][0]
        stage = job['stages'][0]
        stage.update(state='exceptional', result={'reason': 'research-custody-refused'})
        snapshot = self.snapshot(document)
        reason = job_observation.stage_view(stage, document['observed_at'])['reason']
        self.assertEqual(reason, 'phase failed: research-custody-refused')
        self.assertIn(reason, '\n'.join(render_detail(snapshot, job['job_id'], now=self.now)))
        self.assertIn(reason, '\n'.join(render_list(snapshot, now=self.now)))
        from tools import job_tui, stack
        self.assertIn(reason, '\n'.join(job_tui._phase_block(job_observation.stage_view(stage, document['observed_at']), True, 200)))
        printed = io.StringIO()
        stack._print_job_outcomes(dict(state='fresh', canonical=True, document=document), printed)
        self.assertIn(reason, printed.getvalue())


class JobsAndRunsAreNamedApart(ViewerCase):
    """S5 (01L, owner 2026-12-15): rows are Jobs by stable display ID, a
    closed Job's row is one word, and Run identities live in detail."""

    def with_works(self, document, outcome="rejected"):
        from baton_v12.job_manager import work_views
        document["works"] = [
            dict(authority_uuid=UUID, work_id="0000000a-W1", display_id="00H", display_name="Ship it",
                 status="closed", outcome=outcome, phase=None, job_id="job-a"),
            dict(authority_uuid=UUID, work_id="0000000a-W9", display_id="00J", display_name="Later",
                 status="open", phase="parked")]
        document["work_read"] = dict(schema=work_views.SCHEMA, state="available", observed_at=NOW)
        return document

    CLOSED = {"satisfying": "DONE", "satisfied-elsewhere": "SATISFIED", "cancelled": "CANCELLED",
              "rejected": "REJECTED", "non-satisfying": "UNSATISFIED", "unheard-of": "CLOSED"}

    def shaped(self, shape):
        """job-a as a settled, queued, running or uncertain Run."""
        document = self.document()
        job = next(one for one in document["jobs"] if one["job_id"] == "job-a")
        if shape in ("settled", "uncertain"):
            job["cancellation"] = {"shutdown": "complete"}
            for stage in job["stages"]:
                # Cancelled before admission: no attempt, so no ending is owed.
                stage.update(state="cancelled", attempt_id=None, episode=None, episodes=[], allocation=None)
        if shape in ("running", "uncertain"):
            stage = job["stages"][0]
            stage.update(state="running" if shape == "running" else "cancelled", attempt_id="attempt-a", episode=1,
                         episodes=[{"episode": 1, "attempt_id": "attempt-a"}], allocation={"episode": 1, "assignment_id": "attempt-a"},
                         runtime={"execution_runtime": "running"})
        return document

    def closed_row(self, document, outcome):
        listed = self.listed(self.snapshot(self.with_works(document, outcome))).splitlines()
        closed = [line for line in listed if line.startswith("JOB 00H ")]
        self.assertEqual(len(closed), 1, listed)
        return closed[0], listed

    def test_rows_are_jobs_and_a_closed_job_with_a_settled_run_says_one_word(self):
        for outcome, word in self.CLOSED.items():
            with self.subTest(outcome=outcome):
                closed, listed = self.closed_row(self.shaped("settled"), outcome)
                self.assertTrue(closed.endswith("   " + word), closed)
                self.assertEqual(len([line for line in listed if line.startswith("JOB 00J ")]), 1, listed)
                self.assertFalse(any(line.startswith("WORK ") for line in listed), listed)
                self.assertIn("Jobs observed " + NOW, listed)
                self.assertFalse(any("Job age" in line for line in listed), listed)

    def test_a_closed_job_whose_run_is_not_settled_never_shows_the_bare_word(self):
        # Review R1: queued, running or uncertain-runtime Runs keep their own
        # headline after the Job's word.
        for outcome, word in self.CLOSED.items():
            for shape in ("queued", "running", "uncertain"):
                with self.subTest(outcome=outcome, shape=shape):
                    closed, _ = self.closed_row(self.shaped(shape), outcome)
                    self.assertIn("   " + word + " · ", closed)
                    self.assertFalse(closed.endswith("   " + word), closed)

    def test_detail_names_the_job_and_its_run_apart(self):
        detail = render_detail(self.snapshot(self.with_works(self.document())), "job-a", now=self.now)
        self.assertIn("  Job ID       00H", detail)
        self.assertIn("  Run UUID     job-a", detail)
        self.assertIn("  Full Job ID: 0000000a-W1", detail)
        self.assertTrue(any(line.startswith("  Run age ") for line in detail), detail)
        joined = "\n".join(detail)
        self.assertNotIn("Work ID", joined)
        self.assertNotIn("Job UUID", joined)
        # The Run's own headline is the detail's evidence, not the Job's outcome word.
        self.assertNotIn("REJECTED", detail[1])

    def status_lines(self, document):
        """The `status` command's Jobs section over this document (`stack._print_job_outcomes`)."""
        from tools import stack
        printed = io.StringIO()
        stack._print_job_outcomes(dict(state="fresh", canonical=True, document=document), printed)
        return printed.getvalue().splitlines()

    def test_status_shows_a_closed_job_and_its_outcome_not_a_bare_failed(self):
        """081 (Drift pilot 35): `status` printed a non-satisfying closed Job's failed Run as `FAILED` with no
        sign the Job is closed. Its row now leads with the Job's display ID and outcome word before the Run's
        word, and the next line says the Job is CLOSED with its outcome -- in `status` and the viewer alike."""
        document = self.with_works(self.document(), "non-satisfying")
        for stage in next(one for one in document["jobs"] if one["job_id"] == "job-a")["stages"]:
            stage["state"] = "exceptional"
        printed = self.status_lines(document)
        row = next(line for line in printed if line.startswith("Job 00H "))
        self.assertTrue(row.startswith("Job 00H Ship it | "), row)
        self.assertTrue(row.endswith(": UNSATISFIED · FAILED"), row)
        self.assertEqual(printed[printed.index(row) + 1], "  Job: CLOSED, outcome non-satisfying")
        listed = self.listed(self.snapshot(document)).splitlines()
        row = next(line for line in listed if line.startswith("JOB 00H "))
        self.assertTrue(row.endswith("   UNSATISFIED · FAILED"), row)
        self.assertEqual(listed[listed.index(row) + 1], "  Job: CLOSED, outcome non-satisfying")
        # An open Job's Run row carries no Job line.
        open_row = next(line for line in printed if line.startswith("Job Unnamed (job-b) "))
        self.assertFalse(printed[printed.index(open_row) + 1].startswith("  Job: "), printed)

    def test_status_tells_two_jobs_of_one_name_apart_by_display_id(self):
        """081 (Drift pilot 30): two Jobs named alike were told apart in `status` only by a Run-prefix suffix,
        which a closed earlier Job carries too. Every `status` row now leads with its Job's display ID."""
        document = self.with_works(self.document(), "non-satisfying")
        document["works"].append(dict(authority_uuid=UUID, work_id="0000000a-W3", display_id="00K", display_name="Ship it",
                                      status="open", phase="active", job_id="job-b"))
        printed = self.status_lines(document)
        # `status` also lists the fixture's parked Job (00J Later); the two named alike are told apart by display ID.
        rows = [line for line in printed if line.startswith("Job ") and " Ship it " in line and " | " in line]
        self.assertEqual([row.split(" | ")[0] for row in rows], ["Job 00H Ship it (job-a)", "Job 00K Ship it (job-b)"], printed)
        self.assertTrue(rows[0].endswith(": UNSATISFIED · QUEUED"), rows[0])  # closed earlier Job, its Run not settled
        self.assertTrue(rows[1].endswith(": QUEUED"), rows[1])

    def test_a_project_filter_keeps_a_directly_created_job_beside_its_run(self):
        """081 review r1: a Job created and scheduled directly has no capture, only its Run's admission receipt.
        `status --project` kept the Run and dropped the Job, so the row lost its display ID and printed a bare
        FAILED. The shared join binds such a Job from its Run's receipt, so the filter keeps both."""
        from baton_v12.job_manager import project_views, work_views
        document = self.document()
        run = next(one for one in document["jobs"] if one["job_id"] == "job-a")
        for stage in run["stages"]:
            stage["state"] = "exceptional"
        run["project_binding"] = dict(schema=project_views.SCHEMA, state="bound", project_id="project-p", team_id="team-t",
                                      project_name="Project P", receipt=dict(work_id="0000000a-W1", project_uuid="project-p"))
        snapshot = dict(authority_uuid=UUID, observed_at=NOW, works=[
            dict(work_id="0000000a-W1", display_id="00H", status="closed", outcome="non-satisfying", phase=None)])
        document.update(work_views.join(document, snapshot, [], {}))
        [work] = project_views.select(document, "project-p")["works"]
        self.assertEqual((work["display_id"], work["project_binding"]["project_id"]), ("00H", "project-p"))
        printed = self.status_lines(project_views.select(document, "project-p"))
        row = next(line for line in printed if line.startswith("Job ") and " | " in line)
        self.assertTrue(row.startswith("Job 00H "), printed)
        self.assertTrue(row.endswith(": UNSATISFIED · FAILED"), row)
        self.assertEqual(printed[printed.index(row) + 1], "  Job: CLOSED, outcome non-satisfying")

    def test_a_parked_job_says_its_state_and_prints_no_ungrounded_command(self):
        """081 review r2 P: an open Job whose Run was cancelled is PARKED in `status` and the viewer. A snapshot
        names no instance and cannot prove a replacement is not already pending, so the line states the Job's
        state alone and prints no command (no placeholder, no possibly stale --expect-run)."""
        from baton_v12.job_manager import work_views
        document = self.with_works(self.document())
        document["works"].append(dict(authority_uuid=UUID, work_id="0000000a-W3", display_id="00K", display_name="Again",
                                      status="open", phase="active", job_id="job-b"))
        next(one for one in document["jobs"] if one["job_id"] == "job-b")["cancellation"] = {"shutdown": "complete"}
        expected = "  Job: PARKED; " + work_views.PARKED_HINT
        printed = self.status_lines(document)
        row = next(line for line in printed if line.startswith("Job 00K "))
        self.assertIn(": PARKED · ", row)
        self.assertEqual(printed[printed.index(row) + 1:printed.index(row) + 3].count(expected), 1, printed)
        listed = self.listed(self.snapshot(document)).splitlines()
        self.assertIn(expected, listed)
        for mark in ("`", "<", "--", "job replace-run", "job close"):
            self.assertNotIn(mark, expected)

    def test_an_empty_run_list_beside_backlog_jobs_says_runs(self):
        document = self.with_works(dict(self.document(), jobs=[]))
        listed = self.listed(self.snapshot(document))
        self.assertIn("(this snapshot reports no Runs", listed)
        self.assertNotIn("reports no Jobs", listed)
        self.assertIn("(this snapshot reports no Jobs", self.listed(self.snapshot(dict(self.document(), jobs=[]))))
