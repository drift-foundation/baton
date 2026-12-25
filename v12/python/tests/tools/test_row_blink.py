"""00P: the v11 row-change cue (W33/W105/W336), ported to the v12 Job TUI.

The canonical Job headline is compared across complete adopted snapshots by
full Job UUID, at `Session.poll`'s one adoption boundary. A true transition
arms (or re-arms) the whole visible index row for `BLINK_SECONDS` of elapsed
session-clock time; the first sighting and a reconnect establish a cold
baseline; repaints, keys, filters, timer reads of unchanged facts arm and
extend nothing; the cue expires on the clock alone, without input or another
store read. Everything here runs on deterministic clocks and fed documents —
no terminal, store, engine, provider or network.

The fixture Job shapes repeat `tests.tools.test_job_tui`'s locally on purpose:
this module must stay independent of that file while the parallel TUI batch
edits it.
"""
import copy
import dataclasses
import datetime
import types
import unittest

from tools import job_observation, job_tui, stack

NOW = "2026-11-26T12:00:00.000Z"
EPOCH = datetime.datetime.fromisoformat(NOW.replace("Z", "+00:00")).timestamp()


def queued_job(job_id):
    return {"job_id": job_id, "display_name": job_id, "stages": [
        {"stage_id": job_id + "/implementation", "state": "queued", "kind": "implementation",
         "attempt_id": None, "episode": None, "gates": [], "episodes": [], "allocation": None}]}


def running_job(job_id):
    attempt = "attempt-" + job_id
    return {"job_id": job_id, "display_name": job_id, "stages": [
        {"stage_id": job_id + "/implementation", "state": "running", "kind": "implementation",
         "attempt_id": attempt, "episode": 1, "gates": [],
         "episodes": [{"episode": 1, "attempt_id": attempt}],
         "allocation": {"episode": 1, "assignment_id": attempt},
         "runtime": {"activity": {"attempt_id": attempt, "bytes_observed": 0, "observed_at": NOW}},
         "exchange": {"states": [{"operation": "work", "state": "dispatched"}]}}]}


def document(*jobs, observed_at=NOW):
    return {"schema": stack.STATUS_SCHEMA, "canonical": True, "observed_at": observed_at,
            "incarnation": "publisher", "jobs": [copy.deepcopy(job) for job in jobs]}


def headline(doc, job_id):
    """The canonical index headline the port compares, from the read model."""
    job = next(one for one in doc["jobs"] if one["job_id"] == job_id)
    return job_observation.index_status(job, job_observation.job_view(doc, job))[0]


class Clocks:
    def __init__(self):
        self.now, self.wall = 100.0, EPOCH

    def advance(self, seconds):
        self.now += seconds
        self.wall += seconds


class Fed:
    """A source the test feeds: a document, or an exception to raise."""

    def __init__(self, first=None):
        self.next = first
        self.reads = 0

    def __call__(self):
        self.reads += 1
        if isinstance(self.next, BaseException):
            raise self.next
        return self.next


class Case(unittest.TestCase):
    def session(self, first=None):
        self.clocks = Clocks()
        self.fed = Fed(first)
        return job_tui.Session(self.fed, clock=lambda: self.clocks.now, wall=lambda: self.clocks.wall)

    def read(self, session):
        """Complete one requested refresh deterministically."""
        self.assertTrue(session.read())
        session._reader.join(5)
        self.assertTrue(session.poll())

    def row_of(self, painted, text):
        # 0AF: a Job's row, not the indented detail sub-row under it that may name the Job's phases.
        rows = [index for index, line in enumerate(painted.lines) if text in line and not line.startswith("    ")]
        self.assertEqual(len(rows), 1, (text, painted.lines))
        return rows[0]


class TrueTransitions(Case):
    def test_the_first_sighting_is_a_cold_baseline_and_arms_nothing(self):
        session = self.session(document(queued_job("job-a"), queued_job("job-b")))
        self.read(session)
        self.assertEqual(session.blink_until, {})
        self.assertEqual(session.frame(24, 100).blinking, ())

    def test_a_job_first_seen_in_a_later_snapshot_blinks_like_a_changed_row(self):
        """07P (owner): a Job added after the first snapshot blinks its whole
        visible row for BLINK_SECONDS through the same cue a change arms; the
        Jobs already known stay still."""
        session = self.session(document(queued_job("job-a"), queued_job("job-b")))
        self.read(session)
        self.fed.next = document(queued_job("job-a"), queued_job("job-b"), running_job("job-c"))
        self.clocks.advance(5)
        self.read(session)
        self.assertEqual(session.blink_until, {"job-c": self.clocks.now + job_tui.BLINK_SECONDS})
        painted = session.frame(24, 100)
        self.assertEqual(painted.blinking, (self.row_of(painted, "job-c"),))
        # the next read of the same facts neither extends nor re-arms it
        armed = dict(session.blink_until)
        self.clocks.advance(1)
        self.read(session)
        self.assertEqual(session.blink_until, armed)
        self.clocks.advance(job_tui.BLINK_SECONDS - 1.1)
        self.assertEqual(len(session.frame(24, 100).blinking), 1)
        self.clocks.advance(0.2)
        self.assertEqual(session.frame(24, 100).blinking, ())
        self.assertEqual(session.blink_until, {})

    def test_an_empty_first_snapshot_is_a_baseline_and_a_later_job_blinks(self):
        session = self.session(document())
        self.read(session)
        self.assertEqual(session.blink_until, {})
        self.fed.next = document(queued_job("job-a"))
        self.clocks.advance(5)
        self.read(session)
        painted = session.frame(24, 100)
        self.assertEqual(painted.blinking, (self.row_of(painted, "job-a"),))

    def test_a_true_transition_blinks_the_whole_visible_row_and_rearms(self):
        before = document(queued_job("job-a"), queued_job("job-b"))
        after = document(running_job("job-a"), queued_job("job-b"))
        self.assertNotEqual(headline(before, "job-a"), headline(after, "job-a"))
        session = self.session(before)
        self.read(session)
        self.fed.next = after
        self.clocks.advance(5)
        self.read(session)
        armed_at = self.clocks.now
        self.assertEqual(session.blink_until, {"job-a": armed_at + job_tui.BLINK_SECONDS})
        painted = session.frame(24, 100)
        shown = job_observation.tui_job_headline(headline(after, "job-a"))
        row = self.row_of(painted, "job-a")
        # the WHOLE visible index row of the changed Job, and only it
        self.assertEqual(painted.blinking, (row,))
        self.assertNotIn(self.row_of(painted, "job-b"), painted.blinking)
        # the status words stay readable on the very line that pulses
        self.assertIn(shown, painted.lines[row])
        # selection highlighting is preserved beside the cue, by identity
        self.assertEqual(painted.selected, row)
        # a SUBSEQUENT transition re-arms past the first deadline
        self.clocks.advance(2)
        self.fed.next = before
        self.read(session)
        self.assertEqual(session.blink_until, {"job-a": self.clocks.now + job_tui.BLINK_SECONDS})
        self.clocks.advance(job_tui.BLINK_SECONDS - 0.5)      # past the FIRST deadline
        self.assertEqual(len(session.frame(24, 100).blinking), 1)

    def test_the_cue_expires_by_elapsed_time_without_input_or_another_read(self):
        session = self.session(document(queued_job("job-a")))
        self.read(session)
        self.fed.next = document(running_job("job-a"))
        self.clocks.advance(5)
        self.read(session)
        reads = self.fed.reads
        self.clocks.advance(job_tui.BLINK_SECONDS - 0.1)
        self.assertEqual(len(session.frame(24, 100).blinking), 1)
        self.clocks.advance(0.2)
        painted = session.frame(24, 100)
        self.assertEqual(painted.blinking, ())
        self.assertEqual(session.blink_until, {})
        # no key was pressed and the store was not read again
        self.assertEqual(self.fed.reads, reads)
        self.assertIn("job-a", painted.lines[self.row_of(painted, "job-a")])


class NothingElseTriggers(Case):
    def arm(self, session):
        self.fed.next = document(running_job("job-a"), queued_job("job-b"))
        self.clocks.advance(5)
        self.read(session)
        return dict(session.blink_until)

    def test_unchanged_statuses_repaints_keys_and_timers_never_arm_or_extend(self):
        session = self.session(document(queued_job("job-a"), queued_job("job-b")))
        self.read(session)
        # timer reads of the SAME facts arm nothing on a cold or warm baseline
        self.clocks.advance(5)
        self.read(session)
        self.assertEqual(session.blink_until, {})
        armed = self.arm(session)
        # another timer read with no further change neither extends nor re-arms
        self.clocks.advance(1)
        self.read(session)
        self.assertEqual(session.blink_until, armed)
        # keys and repeated repaints spend nothing and extend nothing
        for key in ("down", "up", "open", "back"):
            session.key(key)
        for _repeat in range(5):
            self.assertEqual(len(session.frame(24, 100).blinking), 1)
        self.assertEqual(session.blink_until, armed)

    def test_filter_changes_never_trigger_and_only_visible_rows_carry_the_cue(self):
        session = self.session(document(queued_job("job-a"), queued_job("job-b")))
        self.read(session)
        session.key("archive-filter")                  # visible -> archived
        session.key("archive-filter")                  # archived -> all
        session.key("archive-filter")                  # all -> visible
        session.key("project-filter")                  # all projects -> unassigned
        session.key("project-filter")                  # unassigned -> all projects
        self.assertEqual(session.blink_until, {})
        self.assertEqual(session.frame(24, 100).blinking, ())
        armed = self.arm(session)
        session.key("archive-filter")                  # archived: the armed row is hidden
        painted = session.frame(24, 100)
        self.assertEqual(painted.blinking, ())
        self.assertEqual(session.blink_until, armed, "a filter repaint touched the countdown")
        session.key("archive-filter")                  # all: the armed row is visible again
        self.assertEqual(len(session.frame(24, 100).blinking), 1)

    def test_a_job_shown_first_by_a_project_switch_or_refilter_never_blinks(self):
        """07P: filters never reach the baseline, so a Job the first snapshot
        already held -- hidden by the project filter until a switch shows it --
        is not new and blinks nothing; only a Job new to the session does."""
        from baton_v12.job_manager import project_views
        first, second = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"

        def bound(job, project):
            return dict(job, project_binding=dict(schema=project_views.SCHEMA, state="bound", project_id=project,
                                                  team_id="team", project_name="p"))

        def doc(*jobs):
            one = document(*jobs)
            one["project_catalog"] = dict(state="available", projects=[
                dict(project_uuid=first, display_name="First"), dict(project_uuid=second, display_name="Second")])
            return one

        known = doc(bound(queued_job("job-a"), first), bound(queued_job("job-b"), second))
        session = self.session(known)
        self.read(session)
        session.filter(first)
        self.assertEqual(session.view.ids(), ["job-a"])
        self.clocks.advance(5)
        self.read(session)
        session.filter(second)                         # job-b appears on screen for the first time
        self.assertEqual(session.view.ids(), ["job-b"])
        for key in ("archive-filter", "archive-filter", "archive-filter", "project-filter", "project-filter"):
            session.key(key)
            self.assertEqual(session.frame(24, 100).blinking, ())
        self.assertEqual(session.blink_until, {})
        # a Job genuinely new to the session still blinks once its project shows
        self.fed.next = doc(bound(queued_job("job-a"), first), bound(queued_job("job-b"), second),
                            bound(queued_job("job-c"), second))
        self.clocks.advance(5)
        self.read(session)
        session.filter(second)
        painted = session.frame(24, 100)
        self.assertEqual(painted.blinking, (self.row_of(painted, "job-c"),))

    def test_the_detail_screen_shows_no_index_cue(self):
        session = self.session(document(queued_job("job-a"), queued_job("job-b")))
        self.read(session)
        armed = self.arm(session)
        session.key("open")
        painted = session.frame(24, 100)
        self.assertEqual(painted.state.screen, job_tui.DETAIL)
        self.assertEqual(painted.blinking, ())
        self.assertEqual(session.blink_until, armed)
        session.key("back")
        self.assertEqual(len(session.frame(24, 100).blinking), 1)


class Reconnect(Case):
    def test_a_reconnect_establishes_a_cold_baseline_and_later_changes_still_arm(self):
        session = self.session(document(queued_job("job-a")))
        self.read(session)
        self.fed.next = OSError("status file gone")
        self.clocks.advance(5)
        self.read(session)
        self.assertFalse(session.snapshot.connected)
        self.assertIsNone(session.blink_baseline)
        # the reconnect snapshot carries a changed headline and a Job never
        # seen before (07P), and blinks NOTHING
        self.fed.next = document(running_job("job-a"), queued_job("job-new"))
        self.clocks.advance(5)
        self.read(session)
        self.assertTrue(session.snapshot.connected)
        self.assertEqual(session.blink_until, {})
        self.assertEqual(session.frame(24, 100).blinking, ())
        # continuity after the reconnect: the next true transition arms again
        self.fed.next = document(queued_job("job-a"), queued_job("job-new"))
        self.clocks.advance(5)
        self.read(session)
        self.assertEqual(session.blink_until, {"job-a": self.clocks.now + job_tui.BLINK_SECONDS})

    def test_a_reconnect_within_the_deadline_carries_no_stale_cue(self):
        session = self.session(document(queued_job("job-a")))
        self.read(session)
        self.fed.next = document(running_job("job-a"))
        self.clocks.advance(5)
        self.read(session)
        self.assertEqual(len(session.frame(24, 100).blinking), 1)
        # the connection is lost while the cue is still armed
        self.fed.next = OSError("status file gone")
        self.clocks.advance(1)
        self.read(session)
        self.assertFalse(session.snapshot.connected)
        # the reconnect lands WITHIN BLINK_SECONDS of the arming, with the
        # SAME headlines: no cue survives the cold re-baseline
        self.fed.next = document(running_job("job-a"))
        self.clocks.advance(1)
        self.read(session)
        self.assertTrue(session.snapshot.connected)
        self.assertEqual(session.blink_until, {})
        self.assertEqual(session.frame(24, 100).blinking, ())
        # a REAL transition after the reconnect still arms normally
        self.fed.next = document(queued_job("job-a"))
        self.clocks.advance(1)
        self.read(session)
        self.assertEqual(session.blink_until, {"job-a": self.clocks.now + job_tui.BLINK_SECONDS})
        self.assertEqual(len(session.frame(24, 100).blinking), 1)


class Composition(Case):
    TERMINAL = types.SimpleNamespace(A_NORMAL=0, A_REVERSE=1 << 1, A_BLINK=1 << 2)

    def test_selection_and_cue_compose_instead_of_replacing_each_other(self):
        painted = job_tui.Frame(lines=("x",) * 6, selected=3, state=job_tui.State(),
                                highlights=(), blinking=(3, 5))
        attribute = lambda row: job_tui.row_attribute(self.TERMINAL, row, painted)
        self.assertEqual(attribute(3), self.TERMINAL.A_REVERSE | self.TERMINAL.A_BLINK)
        self.assertEqual(attribute(5), self.TERMINAL.A_BLINK)
        self.assertEqual(attribute(2), self.TERMINAL.A_NORMAL)
        unarmed = dataclasses.replace(painted, blinking=())
        self.assertEqual(job_tui.row_attribute(self.TERMINAL, 3, unarmed), self.TERMINAL.A_REVERSE)

    def test_a_selected_changed_row_blinks_and_stays_selected_end_to_end(self):
        session = self.session(document(queued_job("job-a")))
        self.read(session)
        self.fed.next = document(running_job("job-a"))
        self.clocks.advance(5)
        self.read(session)
        painted = session.frame(24, 100)
        self.assertEqual(painted.blinking, (painted.selected,))
        self.assertEqual(job_tui.row_attribute(self.TERMINAL, painted.selected, painted),
                         self.TERMINAL.A_REVERSE | self.TERMINAL.A_BLINK)


if __name__ == "__main__":                              # pragma: no cover
    unittest.main()
