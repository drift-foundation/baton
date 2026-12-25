"""W386308: the read-only TUI, first slice -- the contract's numbered cases 1 to 17.

Cases 1 to 11, 13 and 15 to 17 drive the pure parts (`settle`, `step`, `frame`)
and `Session` with scripted keys and snapshot sequences; no terminal exists.
Cases 12 and 14 run the real program as a child. Case 12 allocates its OWN
pseudo-terminal and sets `TERM` itself, because a worker runs verification with
no terminal and a closed environment; it fails rather than skips when no
terminal description loads.

Every expected word is taken from `job_observation.job_view` for the same
document, never from a copied literal: the TUI adds no words of its own.
"""
import copy
import dataclasses
import datetime
import json
import os
import pty
import select
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time
import re
import threading
import unittest
from unittest import mock
from pathlib import Path

from tools import job_observation, job_tui, job_viewer, stack, stack_command
from tests.job_manager import test_creation as creation_tests
from tests.tools import release_fixture
from baton_v12.job_manager import status

NOW = "2026-11-26T12:00:00.000Z"
EPOCH = datetime.datetime.fromisoformat(NOW.replace("Z", "+00:00")).timestamp()
_PYTHON = Path(__file__).resolve().parents[2]

A1_ATTEMPT = "attempt-5c8cded2904fc3d5832ec474e045dde81fa63a770b5903e97a07abff7af532a2"


def held_job(job_id="job-w385263-a1", hold="model-attribution-missing"):
    """The retained A1 shape: implementation held for the owner, review waiting on it."""
    runtime = {"model_attribution_hold": hold} if hold else {}
    return {"job_id": job_id, "display_name": job_id, "stages": [
        {"stage_id": job_id + "/implementation", "state": "answering", "kind": "implementation",
         "attempt_id": A1_ATTEMPT, "episode": 1, "gates": [],
         "episodes": [{"attempt_id": A1_ATTEMPT, "episode": 1}],
         "allocation": {"assignment_id": A1_ATTEMPT, "episode": 1}, "runtime": runtime},
        {"stage_id": job_id + "/review", "state": "blocked", "kind": "review",
         "attempt_id": "attempt-review", "episode": 1,
         "gates": [{"open": False, "stage_id": job_id + "/implementation", "state": "answering"}],
         "episodes": [{"attempt_id": "attempt-review", "episode": 1}], "allocation": None}]}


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
         "runtime": {"execution_runtime": "running",
                     "activity": {"attempt_id": attempt, "bytes_observed": 0, "observed_at": NOW}},
         "exchange": {"states": [{"operation": "work", "state": "dispatched"}]}}]}


def settled_run(job_id):
    """A Run that has ended: cancellation shutdown complete, no live runtime."""
    job = queued_job(job_id)
    job["stages"][0]["state"] = "cancelled"
    job["cancellation"] = {"shutdown": "complete"}
    return job


def document(*jobs, observed_at=NOW, schema=None):
    return {"schema": schema or stack.STATUS_SCHEMA, "canonical": True, "observed_at": observed_at,
            "incarnation": "publisher", "jobs": [copy.deepcopy(job) for job in jobs]}


def seen(doc, job_id):
    job = next(one for one in doc["jobs"] if one["job_id"] == job_id)
    return job_observation.job_view(doc, job)


class Clocks:
    def __init__(self):
        self.now, self.wall = 100.0, EPOCH

    def advance(self, seconds):
        self.now += seconds
        self.wall += seconds


class Fed:
    """A source the test feeds: a document, raw bytes, or an exception to raise."""

    def __init__(self, first=None):
        self.next = first
        self.reads = 0

    def __call__(self):
        self.reads += 1
        if isinstance(self.next, BaseException):
            raise self.next
        return self.next


def read(session):
    """Complete a requested refresh deterministically for synchronous view cases."""
    if session._reader is not None:
        session._reader.join(5)
        if not session.poll():
            raise AssertionError("refresh did not complete")
    session.read()
    session._reader.join(5)
    if not session.poll():
        raise AssertionError("refresh did not complete")


def words(lines):
    """09Q: header row 2 -- the page's own words and the team and project --
    without the spaces that right-justify it."""
    return lines[1].strip()


def justified(left, right, columns):
    """09Q: a header row as painted: `left` at the left edge, `right` ending at the last cell."""
    return left + " " * (columns - len(left) - len(right)) + right


def phase_rows(lines):
    """09R: the Phases list rows among `lines`, each as (selected, number, label, status): its columns as laid
    out (`job_tui._step_lines`), the blank ones dropped; a row's last cell is its status while it has no outcome."""
    rows = []
    for line in lines:
        cells = re.split(r"\s{2,}", line[2:].strip())
        if line[:2] in ("> ", "  ") and cells and cells[0].isdigit() and len(cells) >= 3:
            rows.append((line.startswith("> "), cells[0], cells[1], cells[-1]))
    return rows


def every_row(session, rows=40, columns=120):
    """09R: the Details' painted lines with each Phases list row selected in turn -- the Job's information
    first, then each phase -- as one list (the pane shows only the selected row's content)."""
    session.key("home")
    lines = list(session.frame(rows, columns).lines)
    held = session.view.job(session.state.job_id)
    for _ in job_tui._steps(session.view, held)[0]:
        session.key("down")
        lines.extend(session.frame(rows, columns).lines)
    return lines


class Case(unittest.TestCase):
    def session(self, first=None, *, diagnostics=True):
        """094: these cases pin the phase diagnostics, which a Run's Details show unchanged with `d`
        (`State.diagnostics`); the plain default is `tests.tools.test_job_rounds`."""
        self.clocks = Clocks()
        self.fed = Fed(first)
        session = job_tui.Session(self.fed, clock=lambda: self.clocks.now, wall=lambda: self.clocks.wall)
        session.state = dataclasses.replace(session.state, diagnostics=diagnostics)
        return session

    def painted(self, session, rows=24, columns=100):
        return session.frame(rows, columns)

    def text(self, session, rows=24, columns=100):
        return "\n".join(self.painted(session, rows, columns).lines)

    def selected_line(self, session, rows=24, columns=100):
        painted = self.painted(session, rows, columns)
        self.assertIsNotNone(painted.selected, painted.lines)
        return painted.lines[painted.selected]

    def selected_rows(self, session, columns=100, rows=24):
        """0AF: the selected Job's row and its indented detail sub-row ("" when it has none)."""
        painted = self.painted(session, rows, columns)
        self.assertIsNotNone(painted.selected, painted.lines)
        after = painted.lines[painted.selected + 1] if painted.selected + 1 < len(painted.lines) else ""
        return painted.lines[painted.selected], after if after.startswith("    ") else ""


class TabKeys(Case):
    """09R (owner 2026-12-23): every tab's direct key is shown twice -- first in its tab label, emphasised, and in
    the bottom key line -- on every page: J W ? everywhere, and 1 2 on a Job's Details."""

    def pages(self):
        session = self.session(document(running_job("run-1"), queued_job("run-2")))
        read(session)
        yield "list", session
        session.key("search")
        session.key("text:r")
        session.key("open")
        yield "list with a committed search", session
        session.key("back")
        session.key("workers")
        yield "workers", session
        session.key("help")
        yield "help", session
        session.key("jobs")
        session.key("open")
        yield "details: the Phases list", session
        session.key("open")
        yield "details: a phase's pane", session
        session.key("tab-2")
        yield "details: Messages", session
        session.key("inbox")
        yield "main inbox", session

    def test_every_tab_key_is_in_its_tab_label_and_in_the_key_line(self):
        for page, session in self.pages():
            with self.subTest(page=page):
                frame = session.frame(40, 220)
                details = session.state.screen == job_tui.DETAIL
                for key, name, _ in job_tui.VIEWS + (job_tui.DETAIL_TABS if details else ()):
                    row = 0 if (key, name) in [(one[0], one[1]) for one in job_tui.VIEWS] else next(
                        at for at, line in enumerate(frame.lines) if line.startswith("[1 Phases]"))
                    start = frame.lines[row].index("[" + key + " " + name) + 1
                    self.assertIn((row, start, start + len(key)), frame.keys, (key, "emphasised in its label"))
                    # Copilot 2026-12-23: ? is Help on every page, a focused pane's too -- no exemption.
                    self.assertIn(" " + key + " " + name.lower(), frame.lines[-1], (key, "in the key line"))

    def test_the_tab_keys_lead_the_key_line_so_a_narrow_screen_keeps_them(self):
        for page, session in self.pages():
            with self.subTest(page=page):
                bottom = session.frame(24, 60).lines[-1]
                lead = job_tui.DETAIL_TAB_KEYS if session.state.screen == job_tui.DETAIL else ""
                self.assertTrue(bottom.startswith((lead + job_tui.TAB_KEYS)[:20]) or bottom.startswith(job_tui.HELP_KEYS[:20]), bottom)


class TabBar(Case):
    """083 (owner 2026-12-20): no fixed 'Baton v12' prefix; every view's title
    starts with a tab per view of the ONE list (`VIEWS`), each in brackets,
    the current one reverse video (marked plainly without that attribute),
    then the current view's counts."""

    class Terminal:
        A_NORMAL, A_REVERSE, A_BLINK, A_BOLD, A_UNDERLINE = 0, 1, 2, 4, 8
        error = RuntimeError
        attributes = 1

        @classmethod
        def termattrs(cls):
            return cls.attributes

    class Window:
        def __init__(self, rows):
            self.rows, self.overpainted = [""] * rows, []

        def erase(self):
            pass

        def addnstr(self, row, column, text, n, attribute):
            self.rows[row] = text[:n]

        def addstr(self, row, column, text, attribute):
            self.overpainted.append((row, column, text, attribute))

        def refresh(self):
            pass

    def test_every_view_title_starts_with_all_tabs_and_marks_its_own(self):
        session = self.session(document(queued_job("job-a"), running_job("job-b")))
        loading = self.painted(session)
        self.assertEqual(loading.lines[:3], ("[J Jobs][W Workers][? Help]", "", "Loading first snapshot…"))
        self.assertEqual(loading.lines[0][slice(*loading.tab)], "[J Jobs]")
        read(session)
        listed = self.painted(session)
        # 09Q: the tabs on row 1, the page's words right-justified on row 2.
        self.assertEqual(listed.lines[:2], ("[J Jobs][W Workers][? Help]", justified("", "2 Jobs · 0 need a decision", 100)))
        self.assertEqual(listed.tab, (0, 8))
        self.assertEqual(listed.keys, ((0, 1, 2), (0, 9, 10), (0, 20, 21)))     # 09R: each tab's key, bold and underlined
        for screen, tab in ((job_tui.WORKERS, "[W Workers]"), (job_tui.HELP_PAGE, "[? Help]")):
            session.state = dataclasses.replace(session.state, screen=screen)
            painted = self.painted(session)
            with self.subTest(screen=screen):
                self.assertTrue(painted.lines[0].startswith("[J Jobs][W Workers][? Help]"), painted.lines[0])
                self.assertEqual(painted.lines[0][slice(*painted.tab)], tab)
        self.assertNotIn("Baton v12", "\n".join(self.painted(session).lines))
        # A Run's detail is not a view of the list: no tab is marked there, but it has the same two rows.
        session.state = dataclasses.replace(session.state, screen=job_tui.LIST)
        session.key("open")
        self.assertEqual(session.state.screen, job_tui.DETAIL)
        self.assertEqual(self.painted(session).tab, ())
        self.assertEqual(self.painted(session).lines[0], "[J Jobs][W Workers][? Help]")
        self.assertTrue(words(self.painted(session).lines).startswith("job-a"), self.painted(session).lines[:2])

    def test_the_tabs_come_from_the_one_list_of_views(self):
        self.assertEqual(job_tui.tab_bar(job_tui.WORKERS), ("[J Jobs][W Workers][? Help]", (8, 19)))
        self.assertEqual(job_tui.tab_bar(job_tui.DETAIL), ("[J Jobs][W Workers][? Help]", ()))
        with mock.patch.object(job_tui, "VIEWS", job_tui.VIEWS + (("T", "Teams", "teams"),)):
            self.assertEqual(job_tui.tab_bar("teams"), ("[J Jobs][W Workers][? Help][T Teams]", (27, 36)))
            session = self.session(document(queued_job("job-a")))
            read(session)
            self.assertEqual(self.painted(session).lines[0], "[J Jobs][W Workers][? Help][T Teams]")
            self.assertEqual(words(self.painted(session).lines), "1 Job · 0 need a decision")

    def test_the_current_tab_is_reverse_video_or_plainly_marked(self):
        session = self.session(document(queued_job("job-a")))
        read(session)
        session.state = dataclasses.replace(session.state, screen=job_tui.WORKERS)
        painted = self.painted(session)
        for attributes, expected in ((1, ("[W Workers]", 1)), (0, ("[W WORKERS]", 0))):
            self.Terminal.attributes = attributes
            self.addCleanup(setattr, self.Terminal, "attributes", 1)
            window = self.Window(24)
            job_tui.paint(window, painted, 100, self.Terminal)
            with self.subTest(attributes=attributes):
                self.assertEqual(window.rows[0], painted.lines[0])
                # 09R: then each tab's key bold and underlined (4 | 8), the current tab's in reverse video too
                self.assertEqual([(row, column, text, attribute) for row, column, text, attribute in window.overpainted if row == 0],
                                 [(0, 8, *expected), (0, 1, "J", 12), (0, 9, "W", 12 | attributes), (0, 20, "?", 12)])

    def test_at_60_columns_the_counts_stay_whole_and_shorten_only_when_their_row_is_too_narrow(self):
        """09Q: the counts have row 2 to themselves, so 60 columns keeps the whole words; the fewer-cells
        form is for a row too narrow for them, after the team and project have gone."""
        session = self.session(with_works(document(), progress_work("work-p", name="Parked Job")))
        read(session)
        wide, narrow = words(self.painted(session, 24, 100).lines), words(self.painted(session, 24, 60).lines)
        self.assertRegex(wide, r"^(\d+) Jobs? · 0 need a decision · 1 without a Run$")
        self.assertEqual(narrow, wide)
        counted = wide.split(" ", 1)[0]
        short = counted + " Job" + ("" if counted == "1" else "s") + " · 0 to decide · 1 no Run"
        state = dataclasses.replace(session.state, site=("PushCoin · pc-app",))
        whole = (wide, short)
        self.assertEqual(job_tui._header(state, whole, len(wide) + 20)[1], justified("", wide + " | PushCoin · pc-app", len(wide) + 20))
        self.assertEqual(job_tui._header(state, whole, len(wide))[1], wide)
        self.assertEqual(job_tui._header(state, whole, len(wide) - 1)[1], justified("", short, len(wide) - 1))

    def test_the_detail_names_each_phases_worker(self):
        """083: per phase, under its label, the worker that last served it: provider, model@level
        (the shared composer), in the scrollable Job information block."""
        job = running_job("job-a")
        job["stages"][0]["phase"] = {"name": "Build", "origin": "template"}
        job["stages"][0]["served_by"] = {"vendor": "anthropic", "family": "opus", "model": "claude-opus-5-5@medium",
                                         "account": "max-1", "worker": "impl-a", "provider": "claude"}
        job["stages"].append({"stage_id": "job-a/review", "state": "queued", "kind": "review", "attempt_id": None,
                              "episode": None, "gates": [], "episodes": [], "allocation": None,
                              "served_by": {"vendor": "openai", "family": "astra", "model": "gpt-6.3-astra@medium",
                                            "account": "codex-a", "worker": "review-a", "provider": "codex"}})
        doc = document(job)
        session = self.session(doc)
        read(session)
        session.key("open")
        said = "Workers: Build claude claude-opus-5-5@medium; review (role) codex gpt-6.3-astra@medium"
        self.assertEqual(seen(doc, "job-a")["workers"], said)
        session.key("home")                                     # 09R: the Phases list's first row, the Job's information
        self.assertTrue(session.state.info)
        self.assertIn("  " + said, self.painted(session, 30, 200).lines)
        self.assertIn(said, " ".join(line.strip() for line in self.painted(session, 30, 60).lines))  # wrapped whole

    def test_at_60_by_8_a_four_phase_detail_keeps_its_phase_rows(self):
        """Review r1 (9, 10): the workers line scrolls with the information
        block; it never pins the phase rows off a small screen."""
        job = running_job("job-a")
        for kind in ("review", "integration", "verification"):
            job["stages"].append({"stage_id": "job-a/" + kind, "state": "queued", "kind": kind, "attempt_id": None,
                                  "episode": None, "gates": [], "episodes": [], "allocation": None})
        for stage in job["stages"]:
            stage["served_by"] = {"vendor": "anthropic", "model": "claude-opus-5-5@medium", "provider": "claude"}
        session = self.session(document(job))
        read(session)
        session.key("open")
        painted = self.painted(session, 8, 60)
        self.assertIsNotNone(painted.selected, painted.lines)
        self.assertIn("implementation", painted.lines[painted.selected])
        self.assertFalse(any(line.lstrip().startswith("Workers:") for line in painted.lines[:2]), painted.lines)


class VersionHeader(Case):
    """07J (owner 2026-12-19): EVERY page title ends with what `--version` prints.
    V3: the page's own title is never cut for it -- the version line shrinks by
    whole forms (detail, then commit, then all of it) and is never `…`-cut."""

    LINE = "baton " + release_fixture.EXAMPLES[1] + " (08711cb5, cleanliness unknown)"
    WIDTHS = (60, 100, 120)

    def pages(self):
        """(name, state) for every page, from one snapshot WITH data: Jobs, a Run, workers (at least one)."""
        session = self.session(workers_snapshot())
        read(session)
        self.assertTrue(session.snapshot.document["admission_control"]["workers"])
        found = [("list", session.state)]
        session.key("open")
        self.assertEqual(session.state.screen, job_tui.DETAIL)
        found.append(("details", session.state))
        session.key("inbox")
        self.assertEqual(session.state.screen, job_tui.THREAD)
        found.append(("main inbox", session.state))
        found.append(("workers", dataclasses.replace(session.state, screen=job_tui.WORKERS)))
        found.append(("help", dataclasses.replace(session.state, screen=job_tui.HELP_PAGE)))
        found.append(("absent details", dataclasses.replace(session.state, screen=job_tui.DETAIL, job_id="job-gone")))
        return session, found

    BAR = "[J Jobs][W Workers][? Help]"

    def title(self, session, state, columns, line, view=None):
        """09Q: the page's two header rows."""
        state = dataclasses.replace(state, version=line)
        if view is not None:
            return job_tui.frame(state, session.snapshot, 100.0, EPOCH + 29, 24, columns, view=view).lines[:2]
        session.state = state
        return self.painted(session, 24, columns).lines[:2]

    def checked(self, name, columns, plain, versioned, line):
        """09Q: row 2 (the page's words) is untouched by the version; row 1 is the tabs, then -- ending at the
        last cell -- the longest whole form of the version that fits two cells past the tabs (or none)."""
        rungs = job_tui._version_rungs(line)
        self.assertEqual(versioned[1], plain[1], (name, columns))
        self.assertEqual(plain[0], self.BAR, (name, columns))
        fitting = [r for r in rungs if len(self.BAR) + 2 + len(r) <= columns]
        self.assertEqual(versioned[0], justified(self.BAR, fitting[0], columns) if fitting else self.BAR, (name, columns))
        self.assertNotIn("…", versioned[0])
        self.assertLessEqual(job_tui.cells(versioned[1]), columns, (name, columns))

    def test_every_page_at_60_100_and_120_columns_keeps_its_title_whole(self):
        session, pages = self.pages()
        broken = job_tui.View(failure="project filter is broken")
        seen = {}
        for columns in self.WIDTHS + (200,):
            for name, state in pages + [("filter unavailable", pages[0][1])]:
                view = broken if name == "filter unavailable" else None
                plain = self.title(session, state, columns, "", view)
                versioned = self.title(session, state, columns, self.LINE, view)
                with self.subTest(page=name, columns=columns):
                    self.checked(name, columns, plain, versioned, self.LINE)
                seen[name, columns] = versioned
        for name, _ in pages:                           # wide enough: every page carries the full line
            self.assertTrue(seen[name, 200][0].endswith("  " + self.LINE), seen[name, 200])
        self.assertTrue(words(seen["list", 60]).startswith("2 Jobs · "), seen["list", 60])
        self.assertTrue(words(seen["workers", 100]).startswith("Workers 5"), seen["workers", 100])
        self.assertTrue(words(seen["main inbox", 60]).startswith("Main inbox | running-job"), seen["main inbox", 60])
        # Review r2's case: Workers with workers at 100 columns never shows a stump such as `| b…`.
        self.assertNotIn("| b…", "".join(seen["workers", 100]))

    def test_a_wide_job_name_is_fitted_by_DISPLAY_CELLS_in_the_painted_title(self):
        """07J item 1 (review r3 A3): a parked Job named 日本語版の確認 -- 7 characters, 14 cells. The header is
        fitted by `cells`, as `paint` cuts, so the PAINTED rows stay whole, row 2 is right-justified by cells
        and the version appears only in a whole form or not at all (it once painted `baton 12.14` at 100 columns)."""
        class Terminal:
            A_NORMAL, A_REVERSE, A_BLINK, A_BOLD, A_UNDERLINE = 0, 1, 2, 4, 8
            error = RuntimeError

        class Window:
            def __init__(self, rows, columns):
                self.columns, self.rows = columns, [""] * rows

            def erase(self):
                self.rows = [""] * len(self.rows)

            def addnstr(self, row, column, text, n, attribute):
                self.rows[row] = text[:n]

            def addstr(self, row, column, text, attribute):
                pass

            def refresh(self):
                pass

        name = "日本語版の確認"
        self.assertEqual(job_tui.cells(name), 2 * len(name))
        session = self.session(with_works(document(), progress_work("work-jp", name=name)))
        read(session)
        session.filter("unassigned")
        pages = {"list": session.state}
        session.key("open")
        self.assertEqual(session.state.job_id, ("authority", "work-jp"))
        pages["details"] = session.state
        shown = set()
        for line, page, state in [(one, *two) for one in (self.LINE, "baton " + release_fixture.EXAMPLES[0] + " (08711cb5, dirty)")
                                  for two in pages.items()]:
            rungs = job_tui._version_rungs(line)
            for columns in self.WIDTHS:
                session.state = dataclasses.replace(state, version="")
                plain = session.frame(24, columns).lines[:2]
                session.state = dataclasses.replace(state, version=line)
                frame = session.frame(24, columns)
                window = Window(24, columns)
                job_tui.paint(window, frame, columns, Terminal)
                with self.subTest(line=line, page=page, columns=columns):
                    self.assertEqual(tuple(window.rows[:2]), frame.lines[:2])     # the paint cut nothing
                    self.assertEqual(window.rows[1], plain[1])                     # the page's own words are whole
                    if page == "details":
                        self.assertTrue(window.rows[1].lstrip().startswith(name), window.rows[1])
                        self.assertEqual(job_tui.cells(window.rows[1]), columns)   # right-justified by cells
                    fitting = [r for r in rungs if len(self.BAR) + 2 + job_tui.cells(r) <= columns]
                    self.assertEqual(window.rows[0], justified(self.BAR, fitting[0], columns) if fitting else self.BAR)
                    shown.add(window.rows[0].strip()[len(self.BAR):].strip())
        self.assertGreater(len(shown), 1, shown)              # the widths exercise more than one form

    def test_the_version_shrinks_by_whole_forms(self):
        self.assertEqual(job_tui._version_rungs(self.LINE),
                         [self.LINE, "baton " + release_fixture.EXAMPLES[1] + " (08711cb5)", "baton " + release_fixture.EXAMPLES[1]])
        clean = "baton " + release_fixture.EXAMPLES[0] + " (08711cb5)"
        self.assertEqual(job_tui._version_rungs(clean), [clean, "baton " + release_fixture.EXAMPLES[0]])
        state = job_tui.State(version=self.LINE)
        bar, short, bare = self.BAR, "baton " + release_fixture.EXAMPLES[1] + " (08711cb5)", "baton " + release_fixture.EXAMPLES[1]
        for columns, expected in ((200, justified(bar, self.LINE, 200)), (29 + len(short), justified(bar, short, 29 + len(short))),
                                  (28 + len(short), justified(bar, bare, 28 + len(short))), (29 + len(bare), justified(bar, bare, 29 + len(bare))),
                                  (28 + len(bare), bar), (27, bar), (10, "[J Jobs][…")):
            self.assertEqual(job_tui._header(state, "T" * 20, columns), [expected, ("T" * 20).rjust(columns) if columns > 20 else "T" * 9 + "…"], columns)

    def test_a_job_without_a_run_carries_it_too(self):
        from baton_v12.job_manager import work_views, project_views
        work = dict(authority_uuid='authority', work_id='work-1', display_name='Stored title', phase='parked', labels=[],
                    project_binding=dict(schema=project_views.SCHEMA, state='unassigned', project_id=None))
        session = self.session(dict(document(), works=[work],
                                    work_read=dict(schema=work_views.SCHEMA, state='available', observed_at=NOW)))
        session.state = dataclasses.replace(session.state, version=self.LINE)
        read(session)
        session.filter('unassigned')
        lines = self.painted(session, 24, 200).lines
        self.assertEqual(lines[:2], (justified(self.BAR, self.LINE, 200), justified("", "1 Job · 0 need a decision · 1 without a Run", 200)))
        session.key("open")
        self.assertEqual(session.state.screen, job_tui.DETAIL)
        lines = self.painted(session, 24, 200).lines
        self.assertEqual(lines[0], justified(self.BAR, self.LINE, 200))
        self.assertTrue(words(lines).startswith("Stored title"), lines[:2])

    def test_a_retired_instance_says_so_under_every_page_title(self):
        """08D (finding D51): the TUI of a retired instance (`instance.retired`) paints that sentence right under
        every page's header; an instance that is not retired paints nothing there."""
        retired = "retired: the team name acme names the live instance /i/acme (/i/acme-v6)"
        session, pages = self.pages()
        for name, state in pages:
            with self.subTest(page=name):
                session.state = dataclasses.replace(state, retired=retired)
                painted = self.painted(session, 24, 100).lines
                self.assertIn(retired, painted[job_tui.HEADER_ROWS:job_tui.HEADER_ROWS + 2], painted[:4])  # the workers page keeps its role line first
                session.state = state
                self.assertNotIn(retired, self.painted(session, 24, 100).lines)
        loading = job_tui.Session(Fed(None), retired=retired)
        self.assertEqual(loading.state.retired, retired)
        self.assertEqual(loading.frame(24, 100).lines[job_tui.HEADER_ROWS], retired, "the loading screen says so too")

    def test_without_a_version_the_titles_are_unchanged(self):
        session = self.session(document(queued_job("job-a")))
        read(session)
        self.assertEqual(self.painted(session).lines[:2], (self.BAR, justified("", "1 Job · 0 need a decision", 100)))

    def test_the_program_reads_the_version_line_once_from_the_command(self):
        made = []

        class Stop(Exception):
            pass

        def recorded(*operands, **named):
            made.append(named.get("version"))
            raise Stop()
        observed = []

        def line(observe=True):
            observed.append(observe)
            return self.LINE
        with mock.patch.object(stack_command, "version_line", line), \
                mock.patch.object(job_tui, "Session", recorded):
            with self.assertRaises(Stop):
                job_tui.run("unused", source=Fed(None))
        self.assertEqual(made, [self.LINE])
        self.assertEqual(observed, [False], "the read-only TUI never runs the repository tool for its title")


class BackgroundRefresh(Case):
    def blocked(self, session, replacement):
        entered, release = threading.Event(), threading.Event()
        calls = []

        def source():
            calls.append(threading.get_ident())
            entered.set()
            if not release.wait(5):
                raise RuntimeError("test did not release reader")
            if isinstance(replacement, Exception):
                raise replacement
            return replacement

        session.viewer._source = source
        self.addCleanup(release.set)
        return entered, release, calls

    def finish(self, session, release):
        release.set()
        session._reader.join(5)
        self.assertFalse(session._reader.is_alive())
        self.assertTrue(session.poll())

    def test_blocked_read_keeps_navigation_single_flight_and_identity_on_completion(self):
        session = self.session(document(held_job("a"), held_job("b")))
        read(session)
        old = session.snapshot
        changed = held_job("b")
        changed["stages"].reverse()
        entered, release, calls = self.blocked(session, document(changed, held_job("a")))
        self.assertTrue(session.read())
        self.assertTrue(entered.wait(5))
        try:
            session.key("down")
            session.key("open")
            session.key("down")
            self.assertEqual((session.state.job_id, session.state.stage_id), ("b", "b/review"))
            for _ in range(10):
                session.key("read")
                self.assertFalse(session.read())
                self.assertFalse(session.due())
                self.assertFalse(session.poll())
                self.assertIs(session.snapshot, old)
                self.assertIn("b", self.text(session))
            self.clocks.advance(31)
            self.assertIn("STALE", self.text(session))
            self.assertEqual(len(calls), 1)
            self.assertNotEqual(calls[0], threading.get_ident())
        finally:
            self.finish(session, release)
        self.assertIsNot(session.snapshot, old)
        self.assertEqual((session.state.job_id, session.state.stage_id), ("b", "b/review"))
        self.assertEqual((session.state.job_at, session.state.stage_at), (0, 0))
        self.assertFalse(session.due())
        self.clocks.advance(5)
        self.assertTrue(session.due())

    def test_model_preparation_is_background_and_atomic_even_on_failure(self):
        from unittest import mock
        session = self.session(document(held_job("a"), held_job("b")))
        read(session)
        old = session.snapshot
        self.fed.next = document(held_job("new"))
        entered, release = threading.Event(), threading.Event()
        ui = threading.get_ident()

        def build(*args):
            self.assertNotEqual(threading.get_ident(), ui)
            entered.set()
            if not release.wait(5):
                raise RuntimeError("test did not release builder")
            raise ValueError("broken display model")

        with mock.patch.object(job_tui, "view_of", side_effect=build):
            session.read()
            self.assertTrue(entered.wait(5))
            try:
                self.assertIs(session.snapshot, old)
                session.key("down")
                self.assertEqual(session.state.job_id, "b")
                self.assertIn("b", self.text(session))
                session.key("archive-filter")
                session.key("filter")
                session.filter(None)
                session.key("archive-filter")
            finally:
                self.finish(session, release)
            self.assertIs(session.snapshot.document, old.document)
            self.assertEqual(session.snapshot.received_at, old.received_at)
            self.assertFalse(session.snapshot.connected)
            self.assertIn("DISCONNECTED", self.text(session))
            self.assertIn("broken display model", session.snapshot.failure)
        read(session)
        self.assertTrue(session.snapshot.connected)
        self.assertEqual(session.view.ids(), ["new"])

    def test_successful_read_rebuilds_a_reused_source_mapping(self):
        doc = document(held_job("a"))
        session = self.session(doc)
        read(session)
        doc["jobs"] = [held_job("b")]
        self.assertEqual(session.snapshot.jobs()[0]["job_id"], "a")
        read(session)
        self.assertEqual(session.view.ids(), ["b"])

    def test_first_blocked_read_shows_loading_until_complete(self):
        session = self.session()
        entered, release, calls = self.blocked(session, document(held_job("a")))
        session.read()
        self.assertTrue(entered.wait(5))
        try:
            for key in ("down", "open", "read", "archive-filter", "project-filter"):
                session.key(key)
                painted = session.frame(24, 100)
                self.assertIn("Loading first snapshot…", painted.lines)
                self.assertIsNone(painted.selected)
                self.assertNotIn("0 Jobs", "\n".join(painted.lines))
                self.assertFalse(session.poll())
            self.assertEqual(len(calls), 1)
            session.key("quit")
            self.assertTrue(session.state.quit)
            self.assertTrue(session._reader.is_alive())
        finally:
            session.close()
            release.set()
            session._reader.join(5)
        self.assertFalse(session.poll())

    def test_loading_is_replaced_by_success_or_initial_failure(self):
        for result in (document(), FileNotFoundError("missing snapshot")):
            with self.subTest(result=type(result).__name__):
                session = self.session(result)
                self.assertIn("Loading first snapshot…", self.text(session))
                read(session)
                self.assertNotIn("Loading", self.text(session))
                if isinstance(result, Exception):
                    self.assertIn("not read yet: FileNotFoundError", self.text(session))
                    self.assertIn("no snapshot has been read", self.text(session))
                else:
                    self.assertIn("no Jobs in this snapshot", self.text(session))

    def test_blocked_failure_keeps_last_good_view_and_current_selection(self):
        session = self.session(document(held_job("a"), held_job("b")))
        read(session)
        old = session.snapshot
        entered, release, calls = self.blocked(session, OSError("reader unavailable"))
        session.read()
        self.assertTrue(entered.wait(5))
        try:
            session.key("down")
            session.key("open")
            session.key("down")
            self.assertIs(session.snapshot, old)
            self.assertIn("b", self.text(session))
            session.key("read")
            self.assertEqual(len(calls), 1)
        finally:
            self.finish(session, release)
        self.assertIs(session.snapshot.document, old.document)
        self.assertEqual(session.snapshot.received_at, old.received_at)
        self.assertEqual((session.state.job_id, session.state.stage_id), ("b", "b/review"))
        self.assertEqual(session.view.ids(), ["a", "b"])
        self.assertIn("DISCONNECTED", self.text(session))
        self.assertEqual(session.snapshot.failure, "OSError")
        self.fed.next = document(held_job("b"), held_job("a"))
        session.viewer._source = self.fed
        read(session)
        self.assertTrue(session.snapshot.connected)
        self.assertEqual((session.state.job_id, session.state.stage_id), ("b", "b/review"))

    def test_curses_loop_navigates_and_quits_before_reader_is_released(self):
        import curses
        from unittest import mock
        from contextlib import ExitStack
        session = self.session(document(held_job("a"), held_job("b")))
        read(session)
        entered, release, calls = self.blocked(session, document(held_job("new")))
        self.clocks.advance(5)
        ui = threading.get_ident()
        keys = iter((ord("j"), ord("l"), ord("j"), ord("r"), ord("r"), ord("q")))
        painted = []

        def on_ui(*args):
            self.assertEqual(threading.get_ident(), ui)

        def getch():
            on_ui()
            self.assertTrue(entered.wait(5))
            self.assertFalse(release.is_set())
            return next(keys)

        screen = mock.Mock()
        for name in ("keypad", "timeout", "erase", "refresh"):
            getattr(screen, name).side_effect = on_ui
        screen.getmaxyx.side_effect = lambda: (on_ui() or (24, 100))
        screen.get_wch.side_effect = getch
        screen.addnstr.side_effect = lambda *args: (on_ui(), painted.append(args[2]))
        try:
            with ExitStack() as patches:
                patches.enter_context(mock.patch.object(job_tui, "Session", return_value=session))
                patches.enter_context(mock.patch.object(curses, "initscr", side_effect=lambda: (on_ui() or screen)))
                for name in ("noecho", "cbreak", "curs_set", "nocbreak", "echo", "endwin"):
                    patches.enter_context(mock.patch.object(curses, name, side_effect=on_ui))
                self.assertEqual(job_tui.run("unused"), 0)
                curses.endwin.assert_called_once()
            self.assertTrue(session.state.quit)
            self.assertEqual((session.state.job_id, session.state.stage_id), ("b", "b/review"))
            self.assertTrue(session._reader.is_alive())
            self.assertTrue(session._reader.daemon)
            self.assertEqual(len(calls), 1)
            self.assertTrue(any("b" in line for line in painted))
            self.assertFalse(session.read())
            old = session.snapshot
        finally:
            release.set()
            session._reader.join(5)
        self.assertFalse(session.poll())
        self.assertIs(session.snapshot, old)


class PhaseRowWording(Case):
    def test_phase_progress_and_admission_have_distinct_words(self):
        job = held_job("job-a", hold=None)
        impl, review = job["stages"]
        impl["runtime"] = {"execution_runtime": "running"}
        for state, expected in (("running", "running"), ("claimed", "admitted · waiting for worker to start"),
                                ("waiting", "admitted"), ("completed", "done")):
            with self.subTest(state=state):
                impl["state"] = state
                phases = seen(document(job), "job-a")["phases"]
                self.assertEqual(phases[0]["row_position"], expected)
                self.assertEqual(phases[1]["row_position"], "waiting for implementation")
        impl.pop("allocation")
        impl["state"] = "running"
        # 07F: positive running evidence is running, admission evidence or not; without it admission is unknown.
        self.assertEqual(seen(document(job), "job-a")["phases"][0]["row_position"], "running")
        impl["runtime"] = {"execution_runtime": "uncertain"}
        self.assertIn("admission unknown", seen(document(job), "job-a")["phases"][0]["row_position"])


class JobUuidColumn(Case):
    def test_unique_duplicate_and_colliding_prefixes_keep_full_selection(self):
        from baton_v12.job_manager import project_views
        ids = ["abc11111-1111-4111-8111-111111111111", "abc22222-2222-4222-8222-222222222222", "def33333-3333-4333-8333-333333333333"]
        jobs = [dict(queued_job(identity), display_name=name, project_binding=dict(
            schema=project_views.SCHEMA, state="bound", project_id=project,
            project_name=project, team_id="team", team_name="Team"))
            for identity, name, project in zip(ids, ("Unique", "Duplicate", "Duplicate"), ("p", "q", "q"))]
        doc = document(*jobs)
        doc["project_catalog"] = dict(state="available", projects=[dict(project_uuid=p) for p in ("p", "q")])
        session = self.session(doc)
        read(session)
        for columns in (60, 100, 160):
            lines = self.painted(session, columns=columns).lines
            for index, identity in enumerate(ids):
                self.assertEqual(lines[5 + index][2:6], identity[:3] + " ")
                self.assertTrue(lines[5 + index][6:].startswith(jobs[index]["display_name"]))
        for identity in ids:
            self.assertEqual(session.state.job_id, identity)
            session.key("open")
            self.assertEqual(session.state.job_id, identity)
            self.assertEqual(session.state.stage_id, identity + "/implementation")
            session.key("back")
            session.key("down")
        session.key("home")
        session.key("down")
        self.fed.next = dict(doc, jobs=list(reversed(jobs)))
        read(session)
        self.assertEqual(session.state.job_id, ids[1])
        session.filter("q")
        self.assertEqual(session.state.job_id, ids[1])
        self.assertEqual(self.selected_line(session)[2:6], "abc ")
        session.key("open")
        self.assertEqual(session.state.stage_id, ids[1] + "/implementation")
        session.key("back")
        session.filter("p")
        self.assertEqual(session.state.job_id, ids[0])
        self.assertEqual(self.selected_line(session)[2:6], "abc ")


class RecordedNames(creation_tests.CreationCase, Case):
    def test_ordinary_duplicate_names_reach_published_snapshot_and_keep_identity(self):
        name = "Repair the Jobs viewer"
        ids = [creation_tests.fixture_uuid("viewer-one"), creation_tests.fixture_uuid("viewer-two")]
        for job_id in ids:
            receipt = self.created(request=creation_tests.request(task={
                "task_id": name, "job_id": job_id, "statement": creation_tests.STATEMENT}))
            self.assertEqual(receipt["display_name"], name)
        changes = self.jobs._connection.total_changes
        doc = status(self.jobs, self.acts, observed_at=NOW)
        self.assertEqual({job["job_id"]: job["display_name"] for job in doc["jobs"]},
                         dict.fromkeys(ids, name))
        # The real publisher transports manager status verbatim. Only its
        # subprocess boundary is simulated; creation, store and projection run.
        settings = {"BATON_V12_JOB_STORE": self.job_path,
                    "BATON_V12_CONTROL_STORE": self.control_path,
                    "BATON_V12_AUTHORITY_UUID": creation_tests.UUID}
        def publish(document):
            def manager_status(argv, **kwargs):
                self.assertIn("status", argv)
                return subprocess.CompletedProcess(argv, 0, json.dumps(document), "")
            self.assertTrue(stack.publish_once(self.root, settings, runner=manager_status))
        publish(doc)
        session = job_tui.Session(lambda: stack.snapshot_path(self.root).read_bytes(), clock=lambda: 100.0, wall=lambda: EPOCH)
        read(session)
        ordered = [job["job_id"] for job in doc["jobs"]]
        lines = self.painted(session).lines
        for index, job_id in enumerate(ordered):
            headline = job_observation.index_status(next(job for job in doc["jobs"] if job["job_id"] == job_id), seen(doc, job_id))[0]
            self.assertEqual(lines[5 + index][2:6], job_id[:3] + " ")
            self.assertIn(name, lines[5 + index])
            self.assertNotIn("(" + job_id[:8] + ")", lines[5 + index])
            self.assertTrue(lines[5 + index].endswith(headline))
            # 098: the row carries no project cell (a page title names the instance catalog's project).
            self.assertNotIn("Fixture project", lines[5 + index])
            self.assertNotIn(job_id, self.text(session))

        for index, job_id in enumerate(ordered):
            if index:
                session.key("down")
            session.key("open")
            self.assertEqual(session.state.job_id, job_id)
            self.assertTrue(words(self.painted(session, columns=160).lines).startswith(name))
            # 098 (review r1): the Details title no longer repeats the project; the body names it.
            self.assertNotIn("Fixture project", words(self.painted(session, columns=160).lines).split(" | ")[0])
            session.key("home")    # 09R: the Job's information is the Phases list's first row
            self.assertTrue(any(line.startswith("  Project: Fixture project · Team: ") for line in self.painted(session, rows=40, columns=160).lines))
            session.key("back")
        doc["jobs"].reverse()
        publish(doc)
        read(session)
        self.assertEqual(session.state.job_id, ordered[-1])
        self.assertEqual(self.painted(session).selected, 5)  # beneath the 09Q two-row header and the 05D header and rule
        session.key("open")
        self.assertIn(ordered[-1][:8], words(self.painted(session).lines))
        read(session)
        self.assertEqual(session.state.job_id, ordered[-1])
        self.assertEqual(self.jobs._connection.total_changes, changes)


class TheList(Case):
    def test_unusable_names_show_unnamed_and_id(self):
        for name in (None, "", " \t", 42, [], {}):
            with self.subTest(name=name):
                job = dict(queued_job("legacy-job"), display_name=name)
                session = self.session(document(job))
                read(session)
                self.assertTrue(self.selected_line(session).startswith("> leg Unnamed (legacy-job) "))

    def test_names_preserve_status_and_supplied_spacing(self):
        for job in (queued_job("one"), running_job("two"), held_job("three")):
            for name in ("  Shared name  ", "A long name " * 20):
                with self.subTest(job=job["job_id"], name=name):
                    job["display_name"] = name
                    doc = document(job)
                    session = self.session(doc)
                    read(session)
                    row = self.selected_line(session, columns=60)
                    self.assertTrue(row.endswith(job_observation.tui_job_headline(job_observation.index_status(job, seen(doc, job["job_id"]))[0])))
                    if len(name) < 20:
                        self.assertTrue(row.startswith("> " + job["job_id"][:3] + " " + name))

    def test_case_01_one_row_per_job_with_headline_reason_and_counts(self):
        doc = document(running_job("job-run"), held_job("job-held"), queued_job("job-wait"))
        session = self.session(doc)
        read(session)
        lines = self.painted(session).lines
        headlines = {job_id: seen(doc, job_id) for job_id in ("job-run", "job-held", "job-wait")}
        self.assertEqual(sum(view["headline"] == job_tui.DECISION_NEEDED for view in headlines.values()), 1)
        self.assertIn("3 Jobs · 1 needs a decision", lines[1])
        rows = [line for line in lines if line[6:].startswith("job-")]
        self.assertEqual([row[6:].split()[0] for row in rows], ["job-run", "job-held", "job-wait"])
        for row, job_id in zip(rows, ("job-run", "job-held", "job-wait")):
            self.assertTrue(row.rstrip().endswith(job_observation.tui_job_headline(job_observation.index_status(next(job for job in doc["jobs"] if job["job_id"] == job_id), headlines[job_id])[0])), row)
        reasons = [line.strip() for line in lines[job_tui.HEADER_ROWS:] if line.startswith("    ")]
        self.assertEqual(reasons, [])
        session.key("down")
        session.key("open")
        self.assertIn(headlines["job-held"]["headline_reason"], self.text(session, columns=200))

    def test_case_02_the_retained_a1_case_carries_exactly_the_read_models_strings(self):
        doc = document(held_job())
        view = seen(doc, "job-w385263-a1")
        self.assertEqual(view["headline"], "DECISION")
        session = self.session(doc)
        read(session)
        listed = self.painted(session, columns=120).lines
        self.assertIn(view["labelled_headline"], listed[5])
        self.assertEqual(listed[6], "")
        session.key("open")
        detail = self.painted(session, rows=30, columns=160).lines
        self.assertEqual(words(detail), "job-w385263-a1   " + view["labelled_headline"])   # 098: the binding is in the body
        self.assertEqual(detail[2], "[1 Phases][2 Messages]")
        self.assertEqual(detail[3].strip(), view["headline_reason"])
        self.assertTrue(detail[4].strip().startswith(view["summary"] + " · Run age "), detail[4])
        detail = every_row(session, 30, 160)
        body = [line.strip() for line in detail]
        implementation, review = view["phases"]
        for phase in (implementation, review):   # 09R: each selected phase's pane is its diagnostic block
            self.assertIn("> " + phase["phase_label"] + " " + phase["row_position"], detail)
        for phase in (implementation, review):
            self.assertIn(phase["reason"], body)
        self.assertIn("attempt 1 " + A1_ATTEMPT + " · admitted", body)
        for fact in implementation["facts"]:
            self.assertIn(" ".join(fact.split()), " ".join(" ".join(body).split()))
        self.assertIn(implementation["duration"] + " · " + implementation["timeout"] + " · activity "
                      + implementation["activity"] + " · operation " + implementation["operation"], body)
        self.assertIn(implementation["model_attribution"], body)

    def test_case_03_a_selected_job_that_comes_to_need_a_decision_changes_in_place(self):
        before = document(queued_job("job-a"), held_job("job-b", hold=None))
        after = document(queued_job("job-a"), held_job("job-b"))
        self.assertNotEqual(seen(before, "job-b")["headline"], job_tui.DECISION_NEEDED)
        session = self.session(before)
        read(session)
        session.key("down")
        self.assertEqual(session.state.job_id, "job-b")
        first = self.painted(session)
        self.assertIn("0 need a decision", first.lines[1])
        self.fed.next = after
        read(session)
        second = self.painted(session)
        self.assertEqual(session.state.job_id, "job-b")
        self.assertEqual(second.selected, first.selected)
        self.assertIn(seen(after, "job-b")["labelled_headline"], second.lines[second.selected])
        self.assertEqual(second.lines[second.selected + 1], "")
        session.key("open")
        self.assertIn(seen(after, "job-b")["headline_reason"], self.text(session, columns=200))
        self.assertIn("1 needs a decision", second.lines[1])

    def test_case_04_the_selection_follows_its_job_through_insertion_and_reordering(self):
        session = self.session(document(queued_job("job-a"), queued_job("job-b"), queued_job("job-c")))
        read(session)
        session.key("down")
        self.assertEqual(session.state.job_id, "job-b")
        for jobs in ((queued_job("job-new"), queued_job("job-a"), queued_job("job-b"), queued_job("job-c")),
                     (queued_job("job-c"), queued_job("job-b"), queued_job("job-new"), queued_job("job-a")),
                     tuple(queued_job("job-%02d" % index) for index in range(30)) + (queued_job("job-b"),)):
            self.fed.next = document(*jobs)
            read(session)
            self.assertEqual(session.state.job_id, "job-b")
            line = self.selected_line(session, rows=10)
            self.assertTrue(line.startswith("> job job-b "), line)

    def test_case_05_a_vanished_job_is_one_line_and_never_stale_content(self):
        first = document(queued_job("job-a"), held_job("job-b"), queued_job("job-c"))
        session = self.session(first)
        read(session)
        session.key("down")
        self.fed.next = document(queued_job("job-a"), queued_job("job-c"))
        read(session)
        self.assertEqual(session.state.job_id, "job-b")
        text = self.text(session)
        self.assertEqual(self.selected_line(session), "> job job-b" + job_tui.ABSENT)
        self.assertNotIn("DECISION", text)
        self.assertNotIn(seen(first, "job-b")["headline_reason"], text)
        rows = [line[6:].split()[0] for line in self.painted(session).lines if line[6:].startswith("job-")]
        self.assertEqual(rows, ["job-a", "job-b", "job-c"])       # it keeps its place until the operator moves
        session.key("open")
        detail = self.painted(session).lines
        self.assertEqual(words(detail), "job-b" + job_tui.ABSENT)
        self.assertIn("Esc back", detail[-1])
        session.key("back")
        session.key("down")
        self.assertEqual(session.state.job_id, "job-c")
        self.assertNotIn("job-b", self.text(session))
        # and upward from the vanished row selects the neighbour above
        session = self.session(first)
        read(session)
        session.key("down")
        self.fed.next = document(queued_job("job-a"), queued_job("job-c"))
        read(session)
        session.key("up")
        self.assertEqual(session.state.job_id, "job-a")


class TheDetail(Case):
    def test_case_06_the_selected_phase_is_kept_and_a_vanished_one_is_one_line(self):
        job = held_job("job-a")
        session = self.session(document(job))
        read(session)
        session.key("open")
        session.key("down")
        self.assertEqual(session.state.stage_id, "job-a/review")
        changed = held_job("job-a")
        changed["stages"][0]["state"] = "completed"
        changed["stages"][0]["runtime"] = {}
        changed["stages"][1]["gates"][0].update(open=True, state="completed")
        changed["stages"][1]["state"] = "queued"
        after = document(changed)
        self.fed.next = after
        read(session)
        self.assertEqual(session.state.stage_id, "job-a/review")
        phases = seen(after, "job-a")["phases"]
        review = phases[1]
        self.assertEqual(phase_rows([self.selected_line(session, columns=160)]), [(True, "2", review["phase_label"], review["row_position"])])
        gone = held_job("job-a")
        gone["stages"] = gone["stages"][:1]
        self.fed.next = document(gone)
        read(session)
        self.assertEqual(session.state.stage_id, "job-a/review")
        self.assertEqual(self.selected_line(session), "> job-a/review" + job_tui.ABSENT)
        self.assertNotIn(review["row_position"], self.text(session, columns=160))
        session.key("up")
        self.assertEqual(session.state.stage_id, "job-a/implementation")


def long_job(job_id="field-survey"):
    """A finished research phase with more recorded facts than a short screen holds."""
    def phase(name, attempt):
        return {"stage_id": job_id + "/" + name, "kind": "research", "state": "completed", "episode": 1,
                "attempt_id": attempt, "episodes": [{"episode": 1, "attempt_id": attempt}],
                "allocations": [{"assignment_id": attempt, "episode": 1, "worker_id": "field-research"}],
                "runtime": {"runtime_id": "runtime-" + name, "execution_runtime": "destroyed",
                            "model_attribution": "Requested: field-fixture; attribution: matched"},
                "artifacts": [{"output_name": "findings"}], "selected_at": NOW, "gates": [],
                "result": {"attempt_id": attempt, "locator": "file:///retained/" + name + "/findings"}}
    return {"job_id": job_id, "mode": "MANUAL", "lifecycle": "open",
            "budget": {"charged_seconds": 29, "limit_seconds": 360},
            "stages": [phase("guide", "attempt-guide"), phase("overview", "attempt-overview")]}


class TheDetailOfALongPhase(Case):
    """Review 2026-11-26T03-55-01Z [2]: a selected phase taller than the screen
    showed only its first lines, and no key reached the rest. 09R: the phase
    is in the pane below the Phases list; Enter gives the pane the keys, and
    its row stays selected in the list while its lines move."""

    def setUp(self):
        self.doc = document(long_job(), schema=stack.MANUAL_STATUS_SCHEMA)
        self.view = seen(self.doc, "field-survey")
        self.guide = self.view["phases"][0]
        label = "guide · research"
        self.block = job_tui._phase_block(self.guide, True, 80, label=label, label_width=len(label))  # as the pane paints it at 80 columns
        self.session = self.session(self.doc)
        read(self.session)
        self.session.key("open")

    def shown(self, rows=12, columns=80):
        return self.painted(self.session, rows, columns)

    def test_case_06_the_last_fact_of_a_tall_phase_is_reachable_and_the_phase_stays_selected(self):
        self.assertEqual(self.session.state.stage_id, "field-survey/guide")
        first = self.shown()
        row = first.lines[first.selected]
        self.assertEqual(phase_rows([row])[0][:3], (True, "1", "guide · research"))
        self.assertEqual(first.lines[-1], job_tui.DETAIL_KEYS[:79] + "…")             # the list holds the keys
        last_fact, attribution = "      " + self.guide["facts"][-1], "      " + self.guide["model_attribution"]
        self.assertNotIn(attribution, first.lines)
        self.session.key("open")                                                      # Enter: the pane holds the keys
        self.assertEqual(self.session.state.focus, "pane")
        reached = set(self.shown().lines)
        for pressed in range(len(self.block)):
            self.session.key("down")
            painted = self.shown()
            self.assertEqual(self.session.state.stage_id, "field-survey/guide", pressed)
            self.assertEqual(painted.lines[painted.selected], row)                      # its row stays selected
            reached.update(painted.lines)
        for line in self.block:
            self.assertIn(line, reached)                                               # every line was shown at some point
        self.assertIn(last_fact, reached)
        self.assertEqual(self.shown().lines[-2], attribution)                         # and the very last line is on screen now
        place = self.session.state.pane_at
        self.session.key("down")                                                      # nowhere further
        self.assertEqual(self.session.state.pane_at, place)
        # a refresh in the middle of it keeps both the phase and the place
        self.fed.next = copy.deepcopy(self.doc)
        read(self.session)
        self.assertEqual((self.session.state.stage_id, self.session.state.pane_at), ("field-survey/guide", place))
        self.assertIn(attribution, self.shown().lines)
        # Esc gives the keys back to the list; only then does ↓ select the next phase, from its top
        self.session.key("back")
        self.assertEqual((self.session.state.screen, self.session.state.focus), (job_tui.DETAIL, "list"))
        self.session.key("down")
        self.assertEqual((self.session.state.stage_id, self.session.state.pane_at), ("field-survey/overview", (0, 0)))
        self.session.key("up")
        self.assertEqual((self.session.state.stage_id, self.session.state.pane_at), ("field-survey/guide", (0, 0)))
        self.assertEqual(self.shown().lines, first.lines)
        self.session.key("up")                                                        # above the first phase: the Job's information
        self.assertTrue(self.session.state.info)
        self.session.key("up")
        self.assertTrue(self.session.state.info)

    def test_step_spare_moves_the_end_and_page_limits_by_the_freshness_row(self):
        # 05I: a fresh snapshot paints no freshness line, so one more row is visible and
        # one fewer line is hidden; `spare=1` says so, `spare=0` is the stale layout.
        state, view = dataclasses.replace(self.session.state, focus="pane"), self.session.view
        stale_end = job_tui.step(state, "end", view, rows=12, columns=80, spare=0)
        fresh_end = job_tui.step(state, "end", view, rows=12, columns=80, spare=1)
        self.assertEqual(stale_end.pane_at, (0, fresh_end.pane_at[1] + 1))
        self.assertGreater(fresh_end.pane_at, (0, 0))
        at_end = dataclasses.replace(state, pane_at=stale_end.pane_at)
        for key in ("pgdn", "down", "half-down"):
            # From the stale end, the stale layout has nowhere to go; the fresh one clamps to its own, earlier, end.
            stale = job_tui.step(at_end, key, view, rows=12, columns=80, spare=0)
            fresh = job_tui.step(at_end, key, view, rows=12, columns=80, spare=1)
            self.assertEqual((stale.pane_at, fresh.pane_at), (stale_end.pane_at, fresh_end.pane_at))
        far = job_tui.step(state, "pgdn", view, rows=4 + len(self.block), columns=80, spare=1)
        self.assertLessEqual(far.pane_at, fresh_end.pane_at)
        # The fresh paint of the spare=1 state needs no clamping; the stale one does.
        self.session.state = fresh_end
        self.assertEqual(self.shown().state.pane_at, fresh_end.pane_at)
        self.session.state = stale_end
        self.assertEqual(self.shown().state.pane_at, fresh_end.pane_at)

    def test_end_reaches_the_last_line_under_a_team_notice(self):
        """08D review r1: the team notice takes a row under the title, and the pane's limits count it, so End still
        shows the last phase's last line."""
        self.session.state = dataclasses.replace(self.session.state, retired="retired: the team name acme names the live instance /i/acme")
        self.shown()
        self.session.key("end")
        self.session.key("open")
        self.session.key("end")
        shown = self.shown()
        self.assertEqual(shown.lines[job_tui.HEADER_ROWS], self.session.state.retired)
        self.assertEqual(shown.lines[-2], "      " + self.view["phases"][1]["model_attribution"])

    def test_at_60_by_8_with_every_notice_a_phase_row_stays_and_end_reaches_the_last_line(self):
        """09Q review r1: the team notice, a freshness line and the headline reason beneath the two-row header left
        Details no body row. 09R: the summary and then the reason give way, so one phase row and one pane row stay;
        End in the pane -- measured at the painted width -- shows the phase's last line."""
        self.session.state = dataclasses.replace(self.session.state, retired="retired: the team name acme names the live instance /i/acme")
        self.clocks.wall += 600                           # stale: the freshness line is painted
        self.assertTrue(self.view["headline_reason"])
        shown = self.shown(8, 60)
        self.assertTrue(shown.lines[job_tui.HEADER_ROWS + 1].startswith("!! STALE"), shown.lines)
        self.assertIsNotNone(shown.selected)
        self.assertLess(shown.selected, 7, shown.lines)       # a phase row, never the key bar
        self.assertIn("guide", shown.lines[shown.selected])
        self.session.key("open")
        for _ in range(3):
            self.session.key("end")
            shown = self.shown(8, 60)
        held = self.session.view.job(self.session.state.job_id)
        label = "guide · research"
        block = job_tui._phase_block(held[1]["phases"][0], True, 60, label=label, label_width=len(label))
        self.assertEqual(shown.lines[-2], block[-1], shown.lines)

    def test_end_measures_the_phase_at_the_painted_width(self):
        """09Q review r1 (K): a stale queued Job at 60x8 -- its phase wraps at 60 columns, so End measured without
        the width stopped short and its last wrapped line stayed hidden."""
        session = Case.session(self, document(queued_job("job-a")), diagnostics=False)   # the plain phase wraps at 60
        read(session)
        session.key("open")
        session.key("open")
        self.clocks.wall += 600
        for _ in range(3):
            session.frame(8, 60)
            session.key("end")
        shown = session.frame(8, 60)
        held = session.view.job(session.state.job_id)
        pane = job_tui._detail_page(session.state, session.view, held, 8, 60, [""])["pane"]
        wide = job_tui._detail_page(session.state, session.view, held, 8, 1 << 10, [""])["pane"]
        self.assertGreater(sum(len(pane.block(index)) for index in range(pane.count)),
                           sum(len(wide.block(index)) for index in range(wide.count)))     # it wraps
        self.assertEqual(shown.lines[-2], pane.block(pane.count - 1)[-1], shown.lines)

    def test_case_10_page_home_and_end_within_and_between_tall_phases(self):
        self.shown()                                                               # the keys move through the painted size
        self.session.key("open")
        height = job_tui._detail_page(self.session.state, self.session.view, self.session.view.job(self.session.state.job_id),
                                      12, 80, [])["pane height"]
        self.session.key("pgdn")
        self.assertEqual((self.session.state.stage_id, self.session.state.pane_at), ("field-survey/guide", (0, height)))
        self.session.key("half-up")
        self.assertEqual(self.session.state.pane_at, (0, height - height // 2))
        self.session.key("pgup")
        self.assertEqual(self.session.state.pane_at, (0, 0))
        self.session.key("g")
        self.session.key("g")                                                      # gg: the top
        self.assertEqual(self.session.state.pane_at, (0, 0))
        self.session.key("back")
        self.session.key("end")                                                    # in the list, End selects the last phase
        self.assertEqual(self.session.state.stage_id, "field-survey/overview")
        self.session.key("open")
        self.session.key("end")
        overview = "      " + self.view["phases"][1]["model_attribution"]
        self.assertEqual(self.shown().lines[-2], overview)                         # End shows the last phase's last line
        self.session.key("back")
        self.session.key("home")                                                   # Home: the list's first row, the Job's information
        self.assertTrue(self.session.state.info)
        self.session.key("down")
        self.assertEqual((self.session.state.stage_id, self.session.state.pane_at), ("field-survey/guide", (0, 0)))
        # on a screen that holds everything nothing scrolls
        tall = self.shown(rows=60)
        self.assertEqual(tall.lines[-1], job_tui.DETAIL_KEYS[:79] + "…")
        for line in self.block:
            self.assertIn(line, tall.lines)


class PhaseNames(Case):
    """W386361 acceptance cases; snapshots are deterministic, with no live provider."""

    def detail(self, job):
        doc = document(job, schema=stack.MANUAL_STATUS_SCHEMA)
        session = self.session(doc)
        read(session)
        session.key("open")
        return session, seen(doc, job["job_id"])["phases"]

    def test_case_01_manual_research_phases_have_distinct_names(self):
        session, phases = self.detail(long_job())
        rows = phase_rows(self.painted(session, rows=40).lines)
        expected = [(True, "1", "guide · research", phases[0]["row_position"]), (False, "2", "overview · research", phases[1]["row_position"])]
        self.assertNotEqual(expected[0][2:], expected[1][2:])
        for row in expected:
            self.assertIn(row, rows)
        # A named Job also keeps role-derived labels, which carry the honest
        # "(role)" marker (verify-001) since no template named their phases.
        job = queued_job("job-a")
        job["stages"].append(dict(job["stages"][0], stage_id="job-a/a", kind="research"))
        session, phases = self.detail(job)
        rows = phase_rows(self.painted(session).lines)
        self.assertIn((True, "1", "implementation (role)", phases[0]["row_position"]), rows)
        self.assertIn((False, "2", "a · research", phases[1]["row_position"]), rows)
        job["stages"][1]["stage_id"] = "job-a/overview"
        session, phases = self.detail(job)
        self.assertIn((True, "1", "implementation (role)", phases[0]["row_position"]), phase_rows(self.painted(session).lines))

    def test_case_02_refresh_preserves_overview_identity_and_label(self):
        job = long_job()
        session, phases = self.detail(job)
        self.painted(session, rows=40)
        session.key("down")
        self.assertEqual(session.state.stage_id, "field-survey/overview")
        third = dict(job["stages"][0], stage_id="field-survey/extra")
        job["stages"] = [job["stages"][1], third, job["stages"][0]]
        self.fed.next = document(job, schema=stack.MANUAL_STATUS_SCHEMA)
        read(session)
        self.assertEqual(session.state.stage_id, "field-survey/overview")
        self.assertEqual(session.state.stage_at, 0)
        self.assertEqual(phase_rows([self.selected_line(session, rows=50)]), [(True, "1", "overview · research", phases[1]["row_position"])])

    def test_case_03_ordinary_rows_are_role_derived_and_say_so(self):
        """Superseded byte-equality (W386361) by verify-001: a Run without a
        template phase name keeps its role-derived label and is marked
        "(role)" rather than silently reading like a template's own name."""
        session, phases = self.detail(held_job("job-a"))
        rows = phase_rows(self.painted(session).lines)
        for number, (chosen, phase) in enumerate(zip((True, False), phases), 1):
            self.assertEqual(phase["phase_label"], phase["role"] + " (role)")
            self.assertIn((chosen, str(number), phase["phase_label"], phase["row_position"]), rows)
            self.assertNotIn("·", phase["phase_label"])

    def test_case_04_missing_invalid_and_role_only_ids_keep_old_row(self):
        for identity in ("research", None, 42, [], {}, "", "unknown", "job-a/", "job-a/unknown"):
            with self.subTest(stage_id=identity):
                job = queued_job("job-a")
                phase = job["stages"][0]
                phase["kind"] = "research"
                if identity is None:
                    del phase["stage_id"]
                else:
                    phase["stage_id"] = identity
                session, phases = self.detail(job)
                self.assertEqual(phase_rows([self.selected_line(session)]), [(True, "1", "research (role)", phases[0]["row_position"])])

    def test_case_05_prefixed_role_is_not_duplicated(self):
        job = queued_job("job-a")
        job["stages"][0].update(stage_id="job-a/research", kind="research")
        session, phases = self.detail(job)
        self.assertEqual(phase_rows([self.selected_line(session)]), [(True, "1", "research (role)", phases[0]["row_position"])])

    def test_case_06_foreign_prefix_is_shown_whole(self):
        for identity in ("job-ab/overview", "other/overview", "overview", "job-a"):
            with self.subTest(stage_id=identity):
                job = queued_job("job-a")
                job["stages"][0].update(stage_id=identity, kind="research")
                session, phases = self.detail(job)
                self.assertEqual(phase_rows([self.selected_line(session)]), [(True, "1", identity + " · research", phases[0]["row_position"])])

    def test_case_07_long_name_is_ellipsized_without_wrapping(self):
        """09R: in the Phases list the label is cut to its column with `…`; the pane below says it whole."""
        job = queued_job("job-a")
        job["stages"][0].update(stage_id="job-a/" + "long-name-" * 12, kind="research")
        session, _ = self.detail(job)
        session.key("diagnostics")    # the plain pane names the phase whole (its diagnostic block cuts its head)
        painted = self.painted(session, columns=60)
        label = ("long-name-" * 12)[:job_tui.STEP_WIDTHS[1] - 1] + "…"
        self.assertEqual(phase_rows([painted.lines[painted.selected]])[0][2], label)
        self.assertEqual(sum("long-name" in line for line in painted.lines[:painted.selected + 1]), 1)
        self.assertTrue(all(len(line) <= 60 for line in painted.lines))
        self.assertIn("long-name-" * 12, "".join(line.strip() for line in painted.lines[painted.selected + 1:]))

    def test_case_08_tall_phase_keeps_named_first_line_pinned(self):
        """09R: the selected row stays in the list while its phase scrolls in the pane below (Enter, then ↓)."""
        session, phases = self.detail(long_job())
        first = self.painted(session, rows=12)
        expected = first.lines[first.selected]
        self.assertEqual(phase_rows([expected]), [(True, "1", "guide · research", phases[0]["row_position"])])
        session.key("open")
        session.key("down")
        second = self.painted(session, rows=12)
        self.assertEqual(second.lines[second.selected], expected)
        self.assertEqual(session.state.stage_id, "field-survey/guide")
        self.assertEqual(session.state.pane_at, (0, 1))
        self.assertNotEqual(first.lines[-2], second.lines[-2])

    def test_case_09_vanished_named_phase_keeps_absent_line(self):
        job = long_job()
        session, _ = self.detail(job)
        job["stages"] = job["stages"][1:]
        self.fed.next = document(job, schema=stack.MANUAL_STATUS_SCHEMA)
        read(session)
        self.assertEqual(session.state.stage_id, "field-survey/guide")
        self.assertEqual(self.selected_line(session), "> field-survey/guide — not in the current snapshot")

    def test_case_10_named_labels_leave_other_phase_lines_and_list_unchanged(self):
        job = long_job()
        session, phases = self.detail(job)
        lines = self.painted(session, rows=60).lines
        old_block = job_tui._phase_block(phases[0], True, 100)
        at = lines.index("> guide · research " + phases[0]["row_position"])     # 09R: the pane's diagnostic block
        self.assertEqual(list(lines[at + 1:at + len(old_block)]), old_block[1:])
        session.key("back")
        before = self.painted(session).lines
        for phase in job["stages"]:
            phase["stage_id"] = "field-survey/research"
        self.fed.next = document(job, schema=stack.MANUAL_STATUS_SCHEMA)
        read(session)
        self.assertEqual(self.painted(session).lines, before)


class Freshness(Case):
    def test_case_07_stale_at_thirty_seconds_on_both_screens_and_fresh_again(self):
        session = self.session(document(held_job("job-a")))
        read(session)
        for screen in ("list", "detail"):
            if screen == "detail":
                session.key("open")
            self.clocks.now, self.clocks.wall = 100.0, EPOCH + 29
            self.fed.next = document(held_job("job-a"))
            read(session)
            # 05I: 29 s is fresh, and a fresh snapshot paints no freshness line.
            self.assertNotIn("STALE", self.text(session))
            self.assertFalse(any(line.startswith("observed ") for line in self.painted(session).lines))
            self.clocks.wall = EPOCH + 30
            said = self.painted(session).lines[job_tui.HEADER_ROWS]
            self.assertEqual(said, "!! STALE observed 30s ago; observed " + NOW)
            later = (datetime.datetime.fromtimestamp(EPOCH + 30, datetime.timezone.utc)
                     .isoformat(timespec="milliseconds").replace("+00:00", "Z"))
            self.fed.next = document(held_job("job-a"), observed_at=later)
            read(session)
            self.assertNotIn("STALE", self.text(session))
        # Reading the same old observation again does not make it fresh.
        self.clocks.wall = EPOCH + 600
        read(session)
        self.assertIn("!! STALE", self.painted(session).lines[job_tui.HEADER_ROWS])
        self.assertEqual(job_observation.STALE_SECONDS, 30.0)

    def test_case_07b_a_fresh_snapshot_has_no_freshness_line_and_the_body_gains_a_row(self):
        for screen in (job_tui.LIST, job_tui.DETAIL, job_tui.THREAD, job_tui.WORKERS):
            with self.subTest(screen=screen):
                session = self.session(document(held_job("job-a")))
                read(session)
                if screen != job_tui.LIST:
                    session.key("open")
                if screen == job_tui.THREAD:
                    session.key("inbox")
                if screen == job_tui.WORKERS:
                    session.state = dataclasses.replace(session.state, screen=job_tui.WORKERS)
                self.clocks.now, self.clocks.wall = 100.0, EPOCH + 29
                fresh = self.painted(session, rows=30).lines
                self.clocks.wall = EPOCH + 30
                stale = self.painted(session, rows=30).lines
                self.assertEqual(len(fresh), len(stale))
                self.assertFalse(any("observed" in line and "old)" in line for line in fresh))
                self.assertFalse(any("STALE" in line for line in fresh))
                self.assertEqual(sum(line.startswith("!! STALE observed 30s ago; observed " + NOW) for line in stale), 1)
                said = next(i for i, line in enumerate(stale) if line.startswith("!! STALE"))
                # The same screen minus that one line, one row longer at the foot.
                rest = stale[:said] + stale[said + 1:]
                self.assertEqual(fresh[:len(rest) - 1], rest[:-1])
                self.assertEqual(fresh[-1], stale[-1])

    def test_case_07c_the_freshness_line_and_origin_come_back_with_stale_disconnected_and_unread(self):
        session = self.session(document(held_job("job-a")))
        read(session)
        for screen in (job_tui.LIST, job_tui.DETAIL, job_tui.THREAD, job_tui.WORKERS):
            if screen == job_tui.DETAIL:
                session.key("open")
            if screen == job_tui.THREAD:
                session.key("inbox")
            if screen == job_tui.WORKERS:
                session.state = dataclasses.replace(session.state, screen=job_tui.WORKERS)
            self.clocks.now, self.clocks.wall = 100.0, EPOCH + 29
            self.assertEqual(job_tui.banner(session.snapshot, 100.0, EPOCH + 29), "")
            self.clocks.wall = EPOCH + 31
            self.assertTrue(any(line.startswith("!! STALE observed 31s ago") for line in self.painted(session, rows=30).lines), screen)
        # The 048 origin note rides only with a line that is shown.
        snap = copy.copy(session.snapshot)
        snap.origin = "from the test"
        self.assertEqual(job_tui.banner(snap, 100.0, EPOCH + 29), "")
        self.assertTrue(job_tui.banner(snap, 100.0, EPOCH + 31).endswith("; from the test"))
        # A down publisher is abnormal like STALE: its note alone shows while fresh.
        down = copy.copy(session.snapshot)
        down.origin = "in-process read (slow): no publisher is running"
        self.assertEqual(job_tui.banner(down, 100.0, EPOCH + 29), down.origin)
        painted = job_tui.frame(session.state, down, 100.0, EPOCH + 29, 30, 100, view=session.view).lines
        self.assertIn(down.origin, painted)
        self.assertEqual(sum("observed" in line for line in painted), 0)
        # Any other origin stays hidden while fresh.
        self.assertEqual(job_tui.banner(snap, 100.0, EPOCH + 29), "")
        # The project-filter failure screen has no blank in the freshness line's place.
        broken = job_tui.View(failure="project filter is broken")
        fresh = job_tui.frame(session.state, session.snapshot, 100.0, EPOCH + 29, 12, 100, view=broken).lines
        head = ("[J Jobs][W Workers][? Help]", justified("", "Project filter unavailable", 100))      # 083: still the Jobs view
        self.assertEqual(fresh[:3], head + ("project filter is broken",))
        self.assertEqual(len(fresh), 12)
        stale = job_tui.frame(session.state, session.snapshot, 100.0, EPOCH + 31, 12, 100, view=broken).lines
        self.assertEqual(stale[:4], head + (stale[2], "project filter is broken"))
        self.assertTrue(stale[2].startswith("!! STALE"))
        self.assertEqual(len(stale), 12)

    def test_case_08_a_failed_read_says_why_and_keeps_the_last_good_content(self):
        good = document(held_job("job-a"))
        malformed = document(held_job("job-a"))
        malformed["jobs"].append("not a Job")
        unknown = document(held_job("job-a"), schema="baton.v12.job-status/999")
        failures = (FileNotFoundError(2, "No such file or directory"),
                    b'{"schema": "baton.v12.job-status/9", "jobs": [',
                    b" " * (job_viewer.MAX_SNAPSHOT_BYTES + 1),
                    json.dumps(unknown).encode(), json.dumps(malformed).encode())
        for failure in failures:
            with self.subTest(failure=repr(failure)[:40]):
                session = self.session(good)
                read(session)
                kept = self.painted(session).lines[3:6]  # fresh: no freshness line above them
                self.clocks.advance(7)
                self.fed.next = failure
                read(session)
                painted = self.painted(session, columns=260)
                self.assertEqual(painted.lines[2], "!! DISCONNECTED last read 7s ago; observed " + NOW + "; "
                                 + str(session.snapshot.failure))
                self.assertTrue(str(session.snapshot.failure))
                # on a narrow terminal the cause is what is cut, never the ages
                self.assertTrue(self.painted(session, columns=60).lines[2].startswith(
                    "!! DISCONNECTED last read 7s ago; observed 2026-11-26T12:00"))
                self.assertEqual(self.painted(session).lines[4:7], kept)
                session.key("open")
                self.assertTrue(self.painted(session).lines[2].startswith("!! DISCONNECTED "))
                self.fed.next = good
                read(session)
                self.assertNotIn("DISCONNECTED", self.text(session))

    def test_case_09_no_status_file_at_start_says_not_read_yet_and_stays_up(self):
        session = self.session(FileNotFoundError(2, "No such file or directory"))
        first = self.painted(session)
        self.assertEqual(first.lines[2], "Loading first snapshot…")
        self.assertNotIn("0 Jobs", "".join(first.lines[:2]))
        read(session)
        said = self.painted(session).lines[2]
        self.assertTrue(said.startswith("not read yet"), said)
        self.assertIn("FileNotFoundError", said)
        for key in ("down", "open", "back", "next", "read"):
            session.key(key)
        self.assertFalse(session.state.quit)
        self.fed.next = document(held_job("job-a"))
        read(session)
        self.assertIn("job-a", self.text(session))


class Keys(Case):
    def test_case_10_every_key_at_the_top_middle_and_bottom_and_unknown_keys(self):
        jobs = [queued_job("job-a"), held_job("job-b"), queued_job("job-c"), held_job("job-d"), queued_job("job-e")]
        session = self.session(document(*jobs))
        read(session)
        self.assertEqual(session.state.job_id, "job-a")
        moves = (("up", "job-a"), ("down", "job-b"), ("down", "job-c"), ("end", "job-e"), ("down", "job-e"),
                 ("up", "job-d"), ("home", "job-a"), ("pgdn", "job-e"), ("pgup", "job-a"))
        for key, expected in moves:
            session.key(key)
            self.assertEqual(session.state.job_id, expected, key)
        # Without a committed search, n leaves selection in place.
        for expected in ("job-a", "job-a", "job-a"):
            session.key("next")
            self.assertEqual(session.state.job_id, expected)
        before = session.state
        for unknown in (None, "x", "tab", 7):
            self.assertEqual(session.key(unknown), before)
        self.assertEqual(session.key("back"), before)             # nowhere to go back to on the list
        session.key("down")
        session.key("open")
        self.assertEqual((session.state.screen, session.state.stage_id), ("detail", "job-b/implementation"))
        # 09R: above the first phase is the Job's information row (Home goes there too).
        for key, expected in (("up", (True, "job-b/implementation")), ("down", (False, "job-b/implementation")), ("down", (False, "job-b/review")),
                              ("down", (False, "job-b/review")), ("home", (True, "job-b/review")), ("end", (False, "job-b/review"))):
            session.key(key)
            self.assertEqual((session.state.info, session.state.stage_id), expected, key)
        held = session.state
        self.assertEqual(session.key("next"), held)               # n belongs to the list
        session.key("back")
        self.assertEqual((session.state.screen, session.state.job_id), ("list", "job-b"))
        reads = self.fed.reads
        session.key("read")
        session._reader.join(5)
        self.assertTrue(session.poll())
        self.assertEqual(self.fed.reads, reads + 1)
        # n with one, and with none
        one = self.session(document(queued_job("job-a"), held_job("job-b")))
        read(one)
        for _ in range(2):
            one.key("next")
            self.assertEqual(one.state.job_id, "job-a")
        none = self.session(document(queued_job("job-a"), queued_job("job-b")))
        read(none)
        self.assertEqual(none.key("next").job_id, "job-a")
        self.assertTrue(session.key("quit").quit)
        # the terminal's key codes
        import curses
        for code, name in ((curses.KEY_UP, "up"), (ord("k"), "up"), (curses.KEY_DOWN, "down"), (ord("j"), "down"),
                           (curses.KEY_PPAGE, "pgup"), (curses.KEY_NPAGE, "pgdn"), (curses.KEY_HOME, "home"),
                           (curses.KEY_END, "end"), (10, "open"), (curses.KEY_ENTER, "open"), (curses.KEY_RIGHT, "open"),
                           (27, "back"), (curses.KEY_LEFT, "back"), (curses.KEY_BACKSPACE, "back"), (127, "back"),
                           (ord("n"), "next"), (ord("r"), "read"), (ord("q"), "quit"), (3, "quit"),
                           (ord("x"), None), (curses.KEY_F1, None), (-1, None)):
            self.assertEqual(job_tui.key_name(code, curses), name, code)

    def test_case_11_narrow_wide_long_and_resized_terminals_keep_the_selection(self):
        long_reason = held_job("job-" + "x" * 70)
        jobs = [queued_job("job-%02d" % index) for index in range(40)] + [long_reason]
        session = self.session(document(*jobs))
        read(session)
        for _ in range(25):
            session.key("down")
        self.assertEqual(session.state.job_id, "job-25")
        for rows, columns in ((24, 60), (12, 200), (9, 61), (40, 100), (8, 60)):
            painted = self.painted(session, rows, columns)
            self.assertEqual(len(painted.lines), rows)
            self.assertTrue(all(len(line) <= columns for line in painted.lines), (rows, columns))
            self.assertTrue(painted.lines[painted.selected].startswith("> job job-25 "), (rows, columns))
            self.assertEqual(session.state.job_id, "job-25")
        session.key("end")
        narrow = self.painted(session, 24, 60)
        self.assertIn("…", narrow.lines[narrow.selected])
        self.assertTrue(narrow.lines[narrow.selected].endswith(job_tui.DECISION_NEEDED))
        self.assertTrue(narrow.lines[narrow.selected + 1].endswith("…"))      # the reason is cut, not wrapped
        self.assertEqual(len(narrow.lines[narrow.selected + 1]), 60)
        # the offset moves only when it has to
        session.key("home")
        top = self.painted(session, 12, 100).state.job_top
        session.key("down")
        self.assertEqual(self.painted(session, 12, 100).state.job_top, top)
        small = self.painted(session, 7, 100)
        self.assertEqual(small.lines[0], "terminal too small: needs 60x8")
        self.assertIsNone(small.selected)
        self.assertTrue(self.painted(session, 24, 59).lines[0].startswith("terminal too small"))
        self.assertTrue(self.selected_line(session, 24, 100).startswith("> job job-01 "))


def _terminal():
    """The first terminal description that loads, or a failure -- never a skip."""
    for name in ("xterm", "vt100", "linux", "ansi"):
        done = subprocess.run([sys.executable, "-c", "import curses,sys;curses.setupterm(sys.argv[1],1)", name],
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if done.returncode == 0:
            return name
    raise AssertionError("no terminal description loads for xterm, vt100, linux or ansi; "
                         "the clean-exit cases cannot run here and are not skipped")


def _environment(term=None):
    held = {"PATH": "/usr/bin:/bin", "PYTHONPATH": "src:.", "PYTHONDONTWRITEBYTECODE": "1", "LANG": "C.UTF-8"}
    if term:
        held["TERM"] = term
    return held


class TheRealProgram(unittest.TestCase):
    def setUp(self):
        self._room = tempfile.TemporaryDirectory(prefix="v12-job-tui-")
        self.addCleanup(self._room.cleanup)
        self.status = os.path.join(self._room.name, "status.json")
        with open(self.status, "w") as stream:
            json.dump(document(held_job()), stream)

    def under_a_terminal(self, *, send=None, sign=None, size=None, expect=b"DECISION"):
        term = _terminal()
        master, slave = pty.openpty()
        if size is not None:
            import fcntl
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", size[0], size[1], 0, 0))
        self.addCleanup(lambda: [os.close(fd) for fd in (master, slave) if _open(fd)])
        before = termios.tcgetattr(slave)

        def controlling():
            os.setsid()
            import fcntl
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

        child = subprocess.Popen([sys.executable, "-B", "-m", "tools.job_tui", "--status", self.status],
                                 stdin=slave, stdout=slave, stderr=slave, cwd=str(_PYTHON),
                                 env=_environment(term), preexec_fn=controlling)
        drawn, deadline = b"", time.monotonic() + 20
        while expect not in drawn and time.monotonic() < deadline:
            if select.select([master], [], [], 0.2)[0]:
                try:
                    drawn += os.read(master, 65536)
                except OSError:
                    break
        self.assertIn(expect, drawn, "the program never drew what was expected")
        self.drawn = drawn
        if send is not None:
            os.write(master, send)
        if sign is not None:
            child.send_signal(sign)
        deadline = time.monotonic() + 20
        self.after = b""                                            # what it drew after the keys were sent
        while child.poll() is None and time.monotonic() < deadline:
            if select.select([master], [], [], 0.05)[0]:
                try:
                    self.after += os.read(master, 65536)
                except OSError:
                    pass
        while child.poll() is not None and select.select([master], [], [], 0)[0]:
            try:
                self.after += os.read(master, 65536)
            except OSError:
                break
        if child.poll() is None:
            child.kill()
            child.wait()
            self.fail("the program did not exit")
        self.assertEqual(termios.tcgetattr(slave), before, "terminal attributes were not restored")
        with self.assertRaises(ProcessLookupError):                 # no child of its own is left behind
            os.killpg(child.pid, 0)
        return child.returncode

    def test_case_12_q_ctrl_c_and_sigterm_restore_the_terminal_and_leave_nothing(self):
        self.assertEqual(self.under_a_terminal(send=b"q"), 0)
        self.assertEqual(self.under_a_terminal(send=b"\x03"), 0)
        self.assertEqual(self.under_a_terminal(sign=signal.SIGTERM), 128 + signal.SIGTERM)

    def test_the_real_terminal_completes_with_tab_and_help_opens_its_page(self):
        """067: the Tab key and `:help` through the real curses loop, on a
        pseudo-terminal: `:h`, Tab, Enter paints the help page before `q`."""
        self.assertEqual(self.under_a_terminal(send=b":h\t\rq", size=(30, 100)), 0)
        self.assertIn(b"list every command, or explain one", self.after)       # Tab's answer, then the page's row
        self.assertIn(b"(where :help was opened)", self.after)
        self.assertIn(job_tui.HELP_KEYS.strip().encode(), self.after)
        self.assertEqual(self.under_a_terminal(send=b":nope\rq", size=(30, 100)), 0)
        self.assertIn(b":help lists every command", self.after)

    def test_case_11_the_real_program_accepts_exactly_60_by_8_and_refuses_one_less(self):
        """Review 2026-11-26T03-55-01Z [1]: the loop laid out one column short, so
        a terminal of exactly the stated minimum was told it was too small."""
        self.assertEqual(self.under_a_terminal(send=b"q", size=(job_tui.MIN_ROWS, job_tui.MIN_COLUMNS)), 0)
        self.assertIn(b"job-w385263-a1", self.drawn)
        self.assertNotIn(b"terminal too small", self.drawn)
        for rows, columns in ((job_tui.MIN_ROWS, job_tui.MIN_COLUMNS - 1), (job_tui.MIN_ROWS - 1, job_tui.MIN_COLUMNS)):
            self.assertEqual(self.under_a_terminal(send=b"q", size=(rows, columns), expect=b"terminal too small"), 0)
            self.assertNotIn(b"DECISION", self.drawn)

    def test_case_14_without_a_terminal_it_refuses_with_exit_2_and_draws_nothing(self):
        done = subprocess.run([sys.executable, "-B", "-m", "tools.job_tui", "--status", self.status],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
                              cwd=str(_PYTHON), env=_environment())
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertEqual(done.stdout, "")
        self.assertIn("refused: the TUI needs a terminal", done.stderr)
        self.assertIn("monitor", done.stderr)


def _open(fd):
    try:
        os.fstat(fd)
        return True
    except OSError:
        return False


class ItOnlyReads(Case):
    def test_case_13_a_whole_session_opens_only_the_status_file_read_only(self):
        with tempfile.TemporaryDirectory(prefix="v12-job-tui-") as room:
            status = os.path.join(room, "status.json")
            with open(status, "w") as stream:
                json.dump(document(held_job("job-a"), queued_job("job-b")), stream)

            def whole_session():
                clocks = Clocks()
                session = job_tui.Session(job_tui.source_from(status), clock=lambda: clocks.now, wall=lambda: clocks.wall)
                for key in ("read", "down", "open", "down", "read", "back", "next", "up", "read"):
                    session.key(key)
                    if key == "read":
                        session._reader.join(5)
                        self.assertTrue(session.poll())
                    session.frame(24, 100)
                    clocks.advance(6)
                    if session.due():
                        read(session)
                return session

            whole_session()                     # once unobserved, so lazy imports are not mistaken for reads
            events, watching = [], [True]

            def audit(event, args):
                if watching[0] and event in ("open", "sqlite3.connect", "subprocess.Popen", "os.remove",
                                             "os.rename", "os.mkdir", "os.rmdir", "socket.connect", "os.truncate"):
                    events.append((event, args))

            sys.addaudithook(audit)
            before = sorted(os.listdir(room))
            try:
                session = whole_session()
            finally:
                watching[0] = False
            self.assertGreaterEqual(len(events), 3)
            for event, args in events:
                self.assertEqual(event, "open", (event, args))
                self.assertIsInstance(args[0], str, args)
                self.assertEqual(args[0], status)
                flags = args[2] if len(args) > 2 and isinstance(args[2], int) else os.O_RDONLY
                self.assertEqual(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND), 0, args)
            self.assertEqual(sorted(os.listdir(room)), before)
            self.assertEqual(session.state.screen, "list")


class WhatItIsBuiltOn(Case):
    def test_case_15_manual_jobs_show_the_read_models_labelled_headline_and_counts(self):
        opened = queued_job("study-open")
        opened.update(mode="MANUAL", lifecycle="open", budget={"charged_seconds": 3, "limit_seconds": 60})
        opened["stages"][0].update(kind="research", selected_at=None)
        closed = queued_job("study-closed")
        closed.update(mode="MANUAL", lifecycle="closed", closed_at=NOW)
        closed["stages"][0].update(kind="research", selected_at=None)
        doc = document(opened, closed, schema=stack.MANUAL_STATUS_SCHEMA)
        session = self.session(doc)
        read(session)
        text = self.text(session, columns=120)
        for job_id in ("study-open", "study-closed"):
            view = seen(doc, job_id)
            self.assertTrue(view["labelled_headline"].startswith("MANUAL"), view["labelled_headline"])
            job = opened if job_id == "study-open" else closed
            self.assertIn(job_observation.index_status(job, view)[0], text)
        self.assertNotIn(seen(doc, "study-closed")["headline_reason"], text)
        session.key("down")
        session.key("open")
        self.assertIn(seen(doc, "study-closed")["headline_reason"], self.text(session, columns=200))
        self.assertIn("never selected", seen(doc, "study-closed")["headline_reason"])
        session.key("down")
        session.key("open")
        detail = self.painted(session, columns=120).lines
        self.assertEqual(words(detail), "study-closed   " + seen(doc, "study-closed")["labelled_headline"])   # 098: the binding is in the body
        self.assertIn(seen(doc, "study-closed")["summary"], detail[4])

    def test_case_16_it_edits_nothing_it_is_built_on_and_is_reachable_beside_monitor(self):
        source = (_PYTHON / "tools" / "job_tui.py").read_text()
        for private in ("job_viewer._", "job_observation._", "sqlite3", "subprocess", "socket"):
            self.assertNotIn(private, source, private)
        for name in ("job_view", "job_age"):
            self.assertIn("job_observation." + name, source)
        self.assertIn("tui", stack_command.COMMANDS)
        self.assertIn("monitor", stack_command.COMMANDS)
        from unittest import mock
        with mock.patch.object(job_tui, "main", return_value=0) as entered:
            self.assertEqual(stack.main(["--root", "/srv/state", "tui", "--interval", "2"]), 0)
        entered.assert_called_once_with(["--status", str(stack.snapshot_path("/srv/state")), "--interval", "2.0"])
        with mock.patch.object(stack, "main", return_value=0) as entered:
            stack_command.COMMANDS["tui"](["--instance", "/srv/d/instance.json", "--interval", "9"])
        entered.assert_called_once_with(["--instance", "/srv/d/instance.json", "tui", "--interval", "9"])

    def test_case_17_a_review_held_for_its_report_shows_the_read_models_sentence(self):
        job = held_job("job-a", hold=None)
        job["stages"][0].update(state="completed", runtime={})
        job["stages"][1].update(
            state="answering", gates=[{"open": True, "stage_id": "job-a/implementation", "state": "completed"}],
            allocation={"assignment_id": "attempt-review", "episode": 1},
            attempt_diagnostics={"schema": "baton.v12.attempt-failure-cause/1", "attempt_id": "attempt-review",
                                 "worker_declaration": {"review_report": {"known": True, "value": "missing"}}})
        doc = document(job)
        phases = seen(doc, "job-a")["phases"]
        review = phases[1]
        self.assertEqual(review["reason"], "Review held: review report missing")
        session = self.session(doc)
        read(session)
        session.key("open")
        session.key("down")
        lines = self.painted(session, columns=120).lines
        at = lines.index("> " + review["phase_label"] + " " + review["row_position"])   # 09R: the selected phase's pane
        self.assertEqual(lines[at + 1].strip(), review["reason"])


class ProjectFilters(Case):
    def test_header_cycles_catalog_names_with_exact_uuid_membership(self):
        from baton_v12.job_manager import project_views
        first = "11111111-1111-4111-8111-111111111111"
        second = "22222222-2222-4222-8222-222222222222"
        empty = "33333333-3333-4333-8333-333333333333"
        jobs = [queued_job("first"), queued_job("second"), queued_job("legacy"), queued_job("unknown")]
        for job, project in zip(jobs, (first, second)):
            job["project_binding"] = dict(schema=project_views.SCHEMA, state="bound", project_id=project,
                                          team_id="team", project_name="Old admission name")
        jobs[2]["project_binding"] = dict(schema=project_views.SCHEMA, state="unassigned", project_id=None)
        doc = document(*jobs)
        doc["project_catalog"] = dict(state="available", projects=[
            dict(project_uuid=first, display_name="Baton-v12"),
            dict(project_uuid=second, display_name="Baton-v12"),
            dict(project_uuid=empty, display_name="Empty project")])
        original = copy.deepcopy(doc)
        session = self.session(doc)
        read(session)
        for project, name, ids in ((None, "All projects", ["first", "second", "legacy", "unknown"]),
                                   ("unassigned", "Unassigned", ["legacy"]),
                                   (first, "Baton-v12", ["first"]),
                                   (second, "Baton-v12", ["second"]),
                                   (empty, "Empty project", []),
                                   (None, "All projects", ["first", "second", "legacy", "unknown"])):
            with self.subTest(project=project):
                self.assertEqual(session.state.project, project)
                self.assertEqual(session.view.ids(), ids)
                self.assertIn(f"Filter: {name}; 1 Job(s) have unavailable bindings; Jobs: visible",
                              self.painted(session, columns=200).lines[2])
                session.key("filter")
        session.filter(first)
        self.fed.next = copy.deepcopy(doc)
        self.fed.next["project_catalog"]["projects"][0]["display_name"] = "Renamed project"
        read(session)
        self.assertEqual(session.state.project, first)
        self.assertEqual(session.view.ids(), ["first"])
        self.assertIn("Filter: Renamed project;", self.text(session, columns=200))
        self.assertEqual(doc, original)

    def test_header_missing_names_and_unavailable_catalog_are_honest(self):
        from baton_v12.job_manager import project_views
        project = "41411a7b-1845-4475-a454-9842a9d744a3"
        job = dict(queued_job("known"), project_binding=dict(schema=project_views.SCHEMA, state="bound",
                   project_id=project, team_id="team", project_name="Old admission name"))
        for catalog in (None, dict(state="unavailable", projects=[dict(project_uuid=project, display_name="Stale")]),
                        dict(state="available", projects=[]),
                        *(dict(state="available", projects=[dict(project_uuid=project, display_name=name)])
                          for name in (None, "", "   ", 42))):
            with self.subTest(catalog=catalog):
                doc = document(job)
                doc["project_catalog"] = catalog
                session = self.session(doc)
                read(session)
                session.filter(project)
                self.assertEqual(session.state.project, project)
                self.assertEqual(session.view.ids(), ["known"])
                self.assertIn(f"Filter: Project name unavailable ({project}); Jobs: visible",
                              self.painted(session, columns=200).lines[2])

    def test_cycle_handles_unknown_binding_and_empty_catalog_project(self):
        from baton_v12.job_manager import project_views
        unknown = dict(queued_job("unknown"), project_binding=None)
        legacy = dict(queued_job("legacy"), project_binding=dict(schema=project_views.SCHEMA, state="unassigned", project_id=None))
        doc = document(unknown, legacy)
        doc["project_catalog"] = dict(state="available", projects=[dict(project_uuid="empty")])
        session = self.session(doc)
        read(session)
        self.assertIn("1 Job(s) have unavailable bindings", self.text(session, columns=160))
        session.key("filter")
        self.assertEqual(session.state.project, "unassigned")
        self.assertEqual(session.state.job_id, "legacy")
        session.key("filter")
        self.assertEqual(session.state.project, "empty")
        self.assertIsNone(session.state.job_id)
        self.assertIn("no Jobs in this filter", self.text(session))
        session.key("filter")
        self.assertIsNone(session.state.project)
        self.assertEqual(session.state.job_id, "unknown")
        self.assertEqual(project_views.project_ids(dict(doc, project_catalog=None)), [])

    def test_bad_binding_snapshot_preserves_selection_and_last_good_read(self):
        from baton_v12.job_manager import project_views
        job = dict(queued_job("known"), project_binding=dict(schema=project_views.SCHEMA, state="unassigned", project_id=None))
        good = document(job)
        session = self.session(good)
        read(session)
        for invalid in ([], "unassigned", dict(schema="future", state="unassigned"),
                        dict(schema=project_views.SCHEMA, state="unassigned", project_id="p"),
                        dict(schema=project_views.SCHEMA, state="bound", project_id=["p"])):
            with self.subTest(binding=invalid):
                self.fed.next = document(dict(job, project_binding=invalid))
                read(session)
                self.assertEqual(session.snapshot.document, good)
                self.assertFalse(session.snapshot.connected)
                self.assertEqual(session.state.job_id, "known")
                session.key("filter")
                self.text(session)

    def test_filters_duplicate_names_refresh_and_unavailable_are_distinct(self):
        from baton_v12.job_manager import project_views
        import io
        first, second = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
        jobs = [queued_job(first), queued_job(second), queued_job("legacy"), queued_job("old-producer")]
        for job, project in zip(jobs, ("project-a", "project-b")):
            job.update(display_name="Design review", project_binding=dict(schema=project_views.SCHEMA, state="bound",
                       project_id=project, team_id="team", project_name=project, team_name="Baton"))
        jobs[2]["project_binding"] = dict(schema=project_views.SCHEMA, state="unassigned", project_id=None)
        doc = document(*jobs)
        doc["project_catalog"] = dict(state="available", projects=[dict(project_uuid=key) for key in ("project-a", "project-b", "empty")])
        session = self.session(doc)
        read(session)
        session.key("down")
        self.assertEqual(session.state.job_id, second)
        session.filter("project-a")
        self.assertEqual(session.state.job_id, first)
        self.assertNotIn(job_tui.ABSENT, self.text(session))
        session.filter(None)
        session.key("down")
        self.assertEqual(session.state.job_id, second)
        session.key("open")
        self.assertIn("Design review", self.text(session))
        session.key("home")    # 09R: the Job's information is the Phases list's first row
        self.assertIn("project-b", self.text(session))
        # A changed filter deliberately clears the excluded detail selection.
        session.filter("empty")
        self.assertIsNone(session.state.job_id)
        self.assertIn("no Jobs in this filter", self.text(session))
        session.filter("unassigned")
        self.assertEqual(session.state.job_id, "legacy")
        self.assertEqual(job_tui.view_of(session.snapshot, "unassigned").ids(), ["legacy"])
        self.assertEqual(project_views.labels(doc, jobs[3])["project_name"], "Binding unavailable")
        with self.assertRaisesRegex(ValueError, "unknown project UUID"):
            session.filter("missing")
        for option, expected in ((["--project", "project-a"], "project-a"), (["--unassigned"], "Unassigned"), (["--project", "empty"], "no Jobs")):
            out = io.StringIO()
            self.assertEqual(job_viewer.main(option, source=lambda: doc, stream=out), 0)
            self.assertIn(expected, out.getvalue())
        out = io.StringIO()
        self.assertEqual(job_viewer.main(["--project", "missing"], source=lambda: doc, stream=out), 2)
        self.assertIn("unknown project UUID", out.getvalue())
        out = io.StringIO()
        self.assertEqual(job_viewer.main(["--project", "empty"], source=lambda: doc, stream=out), 0)
        self.assertIn("no Jobs in this filter", out.getvalue())
        self.assertNotIn("snapshot reports no Jobs", out.getvalue())
        # Name changes and reordered snapshots never retarget a selected UUID.
        session.filter(None)
        session.key("home")
        session.key("down")
        changed = document(*reversed(jobs))
        changed["jobs"][-2]["display_name"] = "Renamed"
        state = job_tui.settle(session.state, job_tui.view_of(job_viewer.read_snapshot(changed, received_at=100)))
        self.assertEqual(state.job_id, second)

    def test_stack_forwards_filters_to_monitor_and_tui(self):
        from unittest import mock
        with mock.patch.object(job_tui, "main", return_value=0) as run:
            self.assertEqual(stack.main(["--root", "/scratch/state", "tui", "--unassigned"]), 0)
            self.assertIn("--unassigned", run.call_args.args[0])
        with tempfile.TemporaryDirectory() as root:
            stack.snapshot_path(Path(root)).parent.mkdir(parents=True, exist_ok=True)
            stack.snapshot_path(Path(root)).write_text(json.dumps(document()))
            with mock.patch.object(job_viewer, "main", return_value=0) as run:
                self.assertEqual(stack.main(["--root", root, "monitor", "--project", "project-a"]), 0)
                self.assertEqual(run.call_args.args[0][-2:], ["--project", "project-a"])
        with self.assertRaises(SystemExit):
            job_tui.main(["--status", "unused", "--unassigned", "--project", "p"])




from tests.tools import test_connected_creation, test_parked_work_nomination


class ParkedVisibility(test_connected_creation.ConnectedCreationCase):
    capture_pair = test_parked_work_nomination.NominationCase.capture_pair
    start_argv = test_parked_work_nomination.NominationCase.start_argv
    start = test_parked_work_nomination.NominationCase.start

    def setUp(self):
        super().setUp()
        self.installed(jobs=[], line_declared_base='a' * 40, canonical_target_id='target-1')
        self.capture_pair()

    def snapshot_document(self):
        from baton_v12.job_manager.reading import read_status
        return read_status(self.owned['job_store'], authority_uuid=self.owned['authority_uuid'],
                           incarnation='observer', clock=lambda: NOW,
                           authority_store=self.owned['authority_store'])

    def test_normal_snapshot_start_filters_details_and_nomination(self):
        from baton_v12.job_manager import work_views
        from unittest import mock
        from tools.creation_ports import ProjectAdmission
        doc = self.snapshot_document()
        self.assertEqual(doc['jobs'], [])
        self.assertEqual(len(doc['works']), 2)
        ids = [work_views.identity(w) for w in doc['works']]
        fed = Fed(doc)
        for project, expected in ((None, ids), (self.creation_project, ids), ('unassigned', [])):
            session = job_tui.Session(fed, project=project)
            read(session)
            self.assertEqual(job_tui.view_of(session.snapshot, project).ids(), expected)
            session.filter(None)
            self.assertEqual(job_tui.view_of(session.snapshot).ids(), ids)
        session = job_tui.Session(fed)
        read(session)
        text = '\n'.join(session.frame(24, 160).lines)
        self.assertIn('PARKED', text)
        for work in doc['works']:
            self.assertIn(work['display_name'], text)
            self.assertIn(work['project_binding']['project_name'], text)
            self.assertIn(work['project_binding']['team_name'], text)
        session.key('filter')
        self.assertEqual(session.state.project, 'unassigned')
        self.assertIsNone(session.state.job_id)
        while session.state.project is not None:
            session.key('filter')
        self.assertEqual(len(job_tui.view_of(session.snapshot).ids()), 2)
        target = (self.owned['authority_uuid'], self.captures[1]['work_id'])
        while session.state.job_id != target:
            session.key('down')
        session.key('open')
        text = '\n'.join(session.frame(24, 200).lines)
        self.assertIn(self.captures[1]['objective'], text)
        self.assertIn(target[1], text)
        self.assertNotIn('Run age', text)
        # A partial selection stays visible until the matching Job is observed.
        bind = ProjectAdmission.bind
        def interrupt(port, operands):
            bind(port, operands)
            raise RuntimeError('simulated admission interruption')
        with mock.patch.object(ProjectAdmission, 'bind', interrupt), self.assertRaises(RuntimeError):
            self.start()
        fed.next = self.snapshot_document()
        read(session)
        self.assertEqual(session.state.job_id, target)
        self.assertIn('admission incomplete', '\n'.join(session.frame(24, 200).lines))
        self.start()
        fed.next = self.snapshot_document()
        read(session)
        self.assertEqual(session.state.job_id, self.job)
        self.assertEqual(session.state.screen, 'detail')
        session.key('back')
        self.assertEqual(len(job_tui.view_of(session.snapshot).ids()), 2)
        self.assertNotIn(target, job_tui.view_of(session.snapshot).ids())
        self.assertNotIn(job_tui.ABSENT, '\n'.join(session.frame(24, 160).lines))
        session.filter('unassigned')
        session.filter(None)
        self.assertEqual(len(job_tui.view_of(session.snapshot).ids()), 2)

    def test_reads_do_not_change_stores_and_unavailable_is_not_empty(self):
        from baton_v12.job_manager import project_views
        paths = [Path(self.owned[key]) for key in ('authority_store', 'job_store', 'control_store')]
        before = [path.read_bytes() for path in paths]
        for _ in range(2):
            doc = self.snapshot_document()
            session = job_tui.Session(lambda: doc, project=self.creation_project)
            read(session)
            for key in ('filter', 'filter', 'open', 'down', 'back', 'read'):
                session.key(key)
                if key == 'read':
                    session._reader.join(5)
                    self.assertTrue(session.poll())
                session.frame(8, 60)
        self.assertEqual(before, [path.read_bytes() for path in paths])
        missing = project_views.catalog(doc, str(Path(self.root, 'absent.sqlite3')), self.owned['authority_uuid'])
        session = job_tui.Session(lambda: missing)
        read(session)
        self.assertIn('Backlog unavailable', '\n'.join(session.frame(24, 300).lines))


class WorkIdentity(Case):
    def test_parked_titles_are_literal_on_initial_read_and_refresh(self):
        from baton_v12.job_manager import work_views, project_views
        works = [dict(authority_uuid='authority', work_id=f'work-{i}', display_name=name,
                      phase='parked', labels=['focus'],
                      project_binding=dict(schema=project_views.SCHEMA, state='unassigned', project_id=None))
                 for i, name in enumerate(('Stored title', 'Work planning', 'Work'))]
        doc = dict(document(), works=works[:1],
                   work_read=dict(schema=work_views.SCHEMA, state='available', observed_at=NOW))
        original = copy.deepcopy(works)
        session = self.session(doc)
        read(session)
        # W211466647071854241437277679612267107710: `project | team` moved to
        # shared right-hand columns before the status; the stored title is
        # still literal and leftmost, now followed by column padding.
        self.assertTrue(self.selected_line(session)[6:].startswith('Stored title '))
        identity = session.state.job_id
        self.fed.next = dict(doc, works=works)
        read(session)
        self.assertEqual(session.state.job_id, identity)
        session.filter('unassigned')
        session.key('labels')
        session.key('text:+focus')
        session.key('open')
        for work in works:
            with self.subTest(title=work['display_name']):
                session.key('search')
                session.key('text:' + work['work_id'])
                session.key('open')
                session.key('next')
                self.assertEqual(session.state.job_id, ('authority', work['work_id']))
                self.assertTrue(self.selected_line(session)[6:].startswith(work['display_name'] + ' '))
                self.assertIn('PARKED', self.selected_line(session))
                session.key('back')  # clear search
                session.key('search')
                session.key('text:' + work['display_name'])
                session.key('open')
                for _ in works:
                    if session.state.job_id == ('authority', work['work_id']):
                        break
                    session.key('next')
                painted = session.frame(24, 200)
                self.assertTrue(any(painted.lines[row][start:end] == work['display_name']
                                    for row, start, end in painted.highlights))
                session.key('back')
                session.key('open')
                self.assertTrue(words(session.frame(24, 200).lines).startswith(work['display_name'] + '   '))   # 098: no project | team in the title
                self.assertIn(work['work_id'], self.text(session))
                session.key('back')
        self.assertEqual(works, original)

    def test_duplicate_names_reordering_old_schema_and_launch_filters(self):
        from baton_v12.job_manager import work_views, project_views
        from unittest import mock
        works = [dict(authority_uuid=authority, work_id='same-work', display_name='Same name', phase='parked',
                      project_binding=dict(schema=project_views.SCHEMA, state='unassigned', project_id=None))
                 for authority in ('authority-a', 'authority-b')]
        doc = dict(document(queued_job('same-work')), works=works,
                   work_read=dict(schema=work_views.SCHEMA, state='available', observed_at=NOW))
        session = self.session(doc)
        read(session)
        session.key('end')
        self.assertEqual(self.selected_line(session)[2:6], '    ')
        self.assertTrue(self.selected_line(session)[6:].startswith('Same name'))
        self.assertEqual(session.state.job_id, ('authority-b', 'same-work'))
        self.fed.next = dict(doc, works=list(reversed(works)))
        read(session)
        self.assertEqual(session.state.job_id, ('authority-b', 'same-work'))
        self.assertEqual(len(job_tui.view_of(session.snapshot).ids()), 3)
        session.key('open')
        self.assertIn('authority-b', self.text(session))
        for args, expected in (([], None), (['--project', 'p'], 'p'), (['--unassigned'], 'unassigned')):
            with mock.patch.object(sys.stdin, 'isatty', return_value=True), mock.patch.object(sys.stdout, 'isatty', return_value=True), mock.patch.object(job_tui, 'run', return_value=0) as run:
                self.assertEqual(job_tui.main(['--status', 'snapshot'] + args), 0)
                self.assertEqual(run.call_args.kwargs.get('project'), expected)
        self.fed.next = document()
        read(session)
        session.key('back')
        self.assertIn('Backlog unavailable', self.text(session, columns=200))
        self.fed.next = dict(doc, works=[None])
        read(session)
        self.assertFalse(session.snapshot.connected)


if __name__ == '__main__':
    unittest.main()


class LargeSnapshots(unittest.TestCase):
    """Deterministic large export through the installed command's TUI dispatch.

    BATON_LARGE_TUI_COMMAND selects an actual built executable for the same
    checks; the portable default runs its production dispatcher from source.
    No manager, engine or provider is started.
    """

    def setUp(self):
        from baton_v12.job_manager import project_views, work_views
        self.room = tempfile.TemporaryDirectory(prefix='large-tui-')
        self.addCleanup(self.room.cleanup)
        self.root = Path(self.room.name)
        self.path = stack.snapshot_path(self.root)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        jobs = []
        for index in range(260):
            job = queued_job(f'00000000-0000-4000-8000-{index:012d}')
            job['display_name'] = f'large-job-{index:04d}'
            job['project_binding'] = dict(schema=project_views.SCHEMA, state='bound', project_id='large-project', team_id='team')
            job['archived'] = index == 0
            job['stages'][0]['artifacts'] = [dict(output_name=f'evidence-{part}', bytes=10000,
                content_digest='sha256:' + 'a' * 64, locator='/retained/' + 'e' * 1024 + f'/{index}/{part}') for part in range(16)]
            jobs.append(job)
        self.doc = document(*jobs)
        self.doc['works'] = [dict(authority_uuid='authority', work_id=f'work-{i}', phase='parked',
            display_name=f'large-work-{i}', objective=f'Preserved objective {i}',
            project_binding=dict(schema=project_views.SCHEMA, state='unassigned', project_id=None)) for i in range(12)]
        self.doc['work_read'] = dict(schema=work_views.SCHEMA, state='available', observed_at=NOW)
        self.body = json.dumps(self.doc).encode()
        self.assertGreater(len(self.body), 4 * 1024 * 1024)
        self.assertLess(len(self.body), 16 * 1024 * 1024)
        self.path.write_bytes(self.body)
        self.target = jobs[-1]['job_id']

    def session(self, limit=job_viewer.MAX_SNAPSHOT_BYTES):
        session = job_tui.Session(job_tui.source_from(self.path, max_snapshot_bytes=limit), max_snapshot_bytes=limit)
        self.addCleanup(session.close)
        read(session)
        return session

    def test_complete_large_view_filters_full_identity_detail_and_refresh(self):
        session = self.session()
        self.assertTrue(session.snapshot.connected, session.snapshot.failure)
        self.assertEqual(session.snapshot.document, self.doc)
        self.assertEqual(len(session.view.ids()), 259 + 12)
        session.filter('large-project')
        session.key('end')
        self.assertEqual(session.state.job_id, self.target)
        session.key('open')
        self.assertIn('large-job-0259', '\n'.join(session.frame(40, 180).lines))
        self.assertEqual(session.view.job(self.target)[2], self.doc['jobs'][-1])
        self.doc['jobs'].reverse()
        self.doc['jobs'][0]['display_name'] = 'refreshed-tail-job'
        self.path.write_text(json.dumps(self.doc))
        read(session)
        self.assertEqual(session.state.job_id, self.target)
        self.assertIn('refreshed-tail-job', '\n'.join(session.frame(40, 180).lines))
        session.key('back')
        session.key('archive-filter')
        self.assertEqual(session.view.ids(), [self.doc['jobs'][-1]['job_id']])
        session.key('archive-filter')
        self.assertEqual(len(session.view.ids()), 260)
        session.filter('unassigned')
        self.assertEqual(len(session.view.ids()), 12)
        session.key('end')
        session.key('open')
        self.assertEqual(session.state.job_id, ('authority', 'work-11'))
        self.assertIn('Preserved objective 11', '\n'.join(session.frame(40, 180).lines))

    def test_failed_refresh_keeps_complete_view_and_recovers(self):
        session = self.session(limit=len(self.body))
        previous = session.snapshot.document
        previous_view = session.view
        for bad, message in ((self.body + b' ', 'refusing'), (b'{', 'not readable'),
                             (json.dumps(dict(self.doc, jobs=[None])).encode(), 'every Run')):
            self.path.write_bytes(bad)
            read(session)
            self.assertFalse(session.snapshot.connected)
            self.assertIn(message, session.snapshot.failure)
            self.assertIs(session.snapshot.document, previous)
            self.assertIs(session.view, previous_view)
            self.assertIn('DISCONNECTED', '\n'.join(session.frame(24, 180).lines))
        self.path.unlink()
        read(session)
        self.assertFalse(session.snapshot.connected)
        self.assertIs(session.snapshot.document, previous)
        self.path.write_bytes(self.body)
        read(session)
        self.assertTrue(session.snapshot.connected)
        self.assertEqual(session.snapshot.document, previous)

    def test_limit_is_explicit_and_bounded_for_file_and_durable_bytes(self):
        refused = self.session(4 * 1024 * 1024)
        self.assertIsNone(refused.snapshot.document)
        self.assertIn('4194304', refused.snapshot.failure)
        # Same serialized bytes as job_status.source returns for an instance.
        viewer = job_viewer.JobViewer(lambda: self.body, max_snapshot_bytes=len(self.body))
        self.assertEqual(viewer.refresh().document, self.doc)
        viewer = job_viewer.JobViewer(lambda: self.body, max_snapshot_bytes=len(self.body) - 1)
        self.assertFalse(viewer.refresh().connected)
        for limit in (0, -1, True, 1.5, 1024 * 1024 * 1024 + 1):
            with self.assertRaises(job_viewer.ViewerRefusal):
                job_tui.source_from(self.path, max_snapshot_bytes=limit)

    def test_explicit_larger_budget_admits_a_complete_snapshot_above_default(self):
        large = self.body + b' ' * (job_viewer.MAX_SNAPSHOT_BYTES + 1 - len(self.body))
        self.path.write_bytes(large)
        refused = self.session()
        self.assertFalse(refused.snapshot.connected)
        admitted = self.session(len(large))
        self.assertTrue(admitted.snapshot.connected, admitted.snapshot.failure)
        self.assertEqual(admitted.snapshot.document, self.doc)

    def test_instance_entry_forwards_limit_to_the_shared_reader(self):
        from tools import job_status
        source = lambda: self.body
        def run(place, **kwargs):
            session = job_tui.Session(kwargs['source'], max_snapshot_bytes=kwargs['max_snapshot_bytes'])
            self.addCleanup(session.close)
            read(session)
            self.assertTrue(session.snapshot.connected, session.snapshot.failure)
            self.assertEqual(session.snapshot.document, self.doc)
            return 0
        from unittest import mock
        with mock.patch.object(stack, 'configured', return_value='settings'), mock.patch.object(job_status, 'source', return_value=source) as reader, mock.patch.object(job_tui, 'run', side_effect=run), mock.patch.object(sys.stdin, 'isatty', return_value=True), mock.patch.object(sys.stdout, 'isatty', return_value=True):
            self.assertEqual(stack.tui(self.root, interval=5, environ={stack.REQUIRED[0]: 'configured'}, max_snapshot_bytes=len(self.body)), 0)
            reader.assert_called_once_with('settings', published=stack.snapshot_path(self.root),
                                           publisher=mock.ANY, max_snapshot_bytes=len(self.body))
            # 04B: the fallback is judged by this root's publisher record.
            self.assertFalse(reader.call_args.kwargs['publisher']())

    def terminal(self, arguments, actions):
        import fcntl
        master, slave = pty.openpty()
        self.addCleanup(lambda: [os.close(fd) for fd in (master, slave) if _open(fd)])
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 32, 180, 0, 0))
        before = termios.tcgetattr(slave)
        executable = os.environ.get('BATON_LARGE_TUI_COMMAND')
        command = [executable] if executable else [sys.executable, '-B', '-m', 'tools.stack_command']
        env = _environment(_terminal())
        env['PYTHONPATH'] = os.pathsep.join((str(_PYTHON), str(_PYTHON / 'src')))
        # Select only our disposable exported snapshot, never an installed instance.
        env = {k: v for k, v in env.items() if not k.startswith('BATON_')}
        child = subprocess.Popen(command + ['tui', '--root', str(self.root), '--interval', '3600'] + arguments,
                                 stdin=slave, stdout=slave, stderr=slave, cwd='/', env=env, start_new_session=True)
        def cleanup():
            if child.poll() is None:
                child.kill()
            child.wait(timeout=10)
        self.addCleanup(cleanup)
        transcript = bytearray()
        for send, expect in actions:
            if callable(send):
                send = send()
            if send:
                os.write(master, send)
            received = bytearray()
            deadline = time.monotonic() + 25
            while expect not in received and time.monotonic() < deadline:
                if select.select([master], [], [], .1)[0]:
                    received.extend(os.read(master, 65536))
            transcript.extend(received)
            self.assertIn(expect, received, transcript.decode(errors='replace'))
        os.write(master, b'q')
        self.assertEqual(child.wait(timeout=10), 0)
        self.assertEqual(termios.tcgetattr(slave), before)

    def test_production_entry_reproduces_old_bound(self):
        self.terminal(['--max-snapshot-bytes', '4194304'], [(None, b'4194304')])

    def test_production_entry_reaches_tail_detail_and_refresh(self):
        def refresh():
            self.doc['jobs'][-1]['display_name'] = 'UPDATED-TAIL'
            self.path.write_text(json.dumps(self.doc))
            return b'r'
        self.terminal(['--project', 'large-project'], [(None, b'large-job-0001'),
            (b'G', b'large-job-0259'), (b'\n', b'd diagnostics'), (b'd', b'evidence-15'), (refresh, b'UPDATED-TAIL')])


class SearchNKey(Case):
    def test_n_without_committed_search_keeps_selection_despite_visible_decisions(self):
        session = self.session(document(queued_job('a'), held_job('b'), held_job('c')))
        self.addCleanup(session.close)
        read(session)
        self.assertEqual(session.view.job('b')[1]['headline'], job_tui.DECISION_NEEDED)
        for movement in ('home', 'down', 'end'):
            session.key(movement)
            before = session.state
            for _ in range(3):
                session.key(job_tui.key_name(ord('n')))
                self.assertEqual(session.state, before)
        session.key('search')
        session.key('open')  # Committing an empty query is also inactive.
        before = session.state
        session.key(job_tui.key_name(ord('n')))
        self.assertEqual(session.state, before)

    def test_default_footer_has_no_decision_shortcut(self):
        session = self.session(document(queued_job('a'), held_job('b')))
        self.addCleanup(session.close)
        read(session)
        footer = self.painted(session, columns=300).lines[-1]
        self.assertIn('/ search', footer)
        self.assertNotIn('n decision', footer)
        self.assertNotIn('n next', footer)

    def test_curses_n_is_text_while_typing_or_editing_a_query(self):
        import curses
        from contextlib import ExitStack
        from unittest import mock
        session = self.session(document(queued_job('a'), held_job('b')))
        self.addCleanup(session.close)
        read(session)

        def keys():
            yield '/'
            yield 'n'
            self.assertEqual((session.state.draft, session.state.query, session.state.job_id), ('n', '', 'a'))
            yield '\n'
            self.assertEqual(session.state.query, 'n')
            yield '/'
            yield 'n'
            self.assertEqual((session.state.draft, session.state.query, session.state.job_id), ('nn', 'n', 'a'))
            yield '\x1b'
            yield 'q'

        screen = mock.Mock()
        screen.getmaxyx.return_value = (24, 180)
        screen.get_wch.side_effect = keys()
        with ExitStack() as patches:
            patches.enter_context(mock.patch.object(job_tui, 'Session', return_value=session))
            patches.enter_context(mock.patch.object(session, 'due', return_value=False))
            patches.enter_context(mock.patch.object(curses, 'initscr', return_value=screen))
            for name in ('noecho', 'cbreak', 'curs_set', 'nocbreak', 'echo', 'endwin'):
                patches.enter_context(mock.patch.object(curses, name))
            self.assertEqual(job_tui.run('unused'), 0)
        self.assertTrue(session.state.quit)


class WorkSearch(unittest.TestCase):
    def setUp(self):
        from baton_v12.job_manager import project_views, work_views
        self.doc = document(held_job('not-a-work-uuid'))
        self.doc['works'] = [dict(authority_uuid='authority', work_id=f'f86a9f41-W{1000+i}',
            display_name='needle needle' if i in (0, 20, 39, 40) else f'ordinary {i}',
            phase='parked', labels=['focus'] if i != 40 else [],
            project_binding=dict(schema=project_views.SCHEMA, state='unassigned', project_id=None)) for i in range(41)]
        self.doc['works'][39]['job_id'] = 'pending-job'
        self.doc['work_read'] = dict(schema=work_views.SCHEMA, state='available', observed_at=NOW)
        self.fed = Fed(self.doc)
        self.session = job_tui.Session(self.fed)
        self.addCleanup(self.session.close)
        read(self.session)

    def commit(self, text, field='search'):
        self.session.key(field)
        self.session.key('text:' + text)
        self.session.key('open')

    def test_filtered_hits_offscreen_both_directions_and_clear(self):
        s = self.session
        self.commit('+focus', 'labels')
        s.filter('unassigned')
        self.commit('needle')
        self.assertEqual(len(s.view.ids()), 40)
        self.assertEqual(len(job_tui.search_hits(s.view, s.state.query)), 3)
        first = s.state.job_id
        initial = s.frame(10, 180)
        self.assertEqual(len(initial.highlights), 2)
        s.key('next')
        self.assertEqual(s.state.job_id[1], 'f86a9f41-W1020')
        painted = s.frame(10, 180)
        self.assertGreater(painted.state.job_top, 0)
        self.assertIn('needle needle', painted.lines[painted.selected])
        s.key('next')
        self.assertEqual(s.state.job_id[1], 'f86a9f41-W1039')
        self.assertIn('PARKED', '\n'.join(s.frame(10, 180).lines))
        s.key(job_tui.key_name(ord('n')))
        self.assertEqual(s.state.job_id, first)  # Forward wrap skips the hidden match.
        s.key(job_tui.key_name(ord('p')))
        self.assertEqual(s.state.job_id[1], 'f86a9f41-W1039')
        s.key(job_tui.key_name(ord('p')))
        s.key(job_tui.key_name(ord('p')))
        self.assertEqual(s.state.job_id, first)
        self.assertEqual(s.frame(10, 180).state.job_top, 0)
        s.key('filter')
        self.assertEqual(s.state.job_id[1], 'f86a9f41-W1039')
        s.key('back')
        self.assertEqual((s.state.query, s.state.labels, s.state.project, s.state.archive), ('', '+focus', 'unassigned', 'visible'))
        s.key('filter')
        self.assertIsNone(s.state.project)

    def test_name_full_and_short_id_no_hits_refresh_and_filter_changes(self):
        s = self.session
        for query in ('needle', 'f86a9f41-W1039', 'W1039'):
            self.commit(query)
            s.key('next')
            self.assertIn(s.state.job_id, job_tui.search_hits(s.view, query))
            s.key('back')
        self.commit('not-a-work-uuid')
        self.assertEqual(job_tui.search_hits(s.view, s.state.query), [])
        before = s.state.job_id
        s.key('next')
        s.key('filter')
        self.assertEqual(s.state.job_id, before)
        self.assertIn('0 hits', '\n'.join(s.frame(10, 180).lines))
        s.key('back')
        self.commit('needle')
        s.key('end')
        excluded = s.state.job_id
        self.commit('+focus', 'labels')
        self.assertNotIn(excluded, s.view.ids())
        s.key('next')
        chosen = s.state.job_id
        self.fed.next = dict(self.doc, works=list(reversed(self.doc['works'])))
        read(s)
        self.assertEqual(s.state.job_id, chosen)
        s.key('next')
        self.assertNotEqual(s.state.job_id, excluded)
        # 03H: the archive filter applies to Jobs (Works) too; none here is archived.
        s.key('archive-filter')
        self.assertEqual(s.state.archive, 'archived')
        self.assertEqual(job_tui.search_hits(s.view, s.state.query), [])
        s.key('archive-filter')
        self.assertEqual(s.state.archive, 'all')
        self.assertEqual(len(job_tui.search_hits(s.view, s.state.query)), 3)
        s.key('back')
        s.key('labels')
        s.key('erase')
        s.key('back')
        self.assertEqual(s.state.labels, '+focus')
        s.key('search')
        s.key('open')
        self.assertEqual(s.state.query, '')

    def test_project_filter_recomputes_and_clearing_search_disables_next(self):
        from baton_v12.job_manager import project_views
        self.doc['works'][40]['project_binding'] = dict(schema=project_views.SCHEMA, state='bound', project_id='other', team_id='team')
        self.fed.next = self.doc
        read(self.session)
        self.commit('needle')
        self.assertEqual(len(job_tui.search_hits(self.session.view, 'needle')), 4)
        self.session.key('project-filter')
        self.assertEqual(self.session.state.project, 'unassigned')
        self.assertEqual(len(job_tui.search_hits(self.session.view, 'needle')), 3)
        for _ in range(5):
            self.session.key('next')
            self.assertNotEqual(self.session.state.job_id[1], 'f86a9f41-W1040')
        self.session.key('back')
        self.session.filter(None)
        before = self.session.state
        self.session.key('next')
        self.assertEqual(self.session.state, before)

    def test_terminal_search_entry_and_clear(self):
        # Real production dispatcher/curses input, isolated exported fixture.
        room = tempfile.TemporaryDirectory(prefix='work-search-')
        self.addCleanup(room.cleanup)
        self.root = Path(room.name)
        path = stack.snapshot_path(self.root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.doc))
        LargeSnapshots.terminal(self, [], [(None, b'needle'), (b'/W1039\n', b'1 hits'),
            (b'n', b'PARKED'), (b'\x1b', b'labels'), (b'/absent\n', b'0 hits'), (b'\x1b', b'labels')])


class ConciseIndexStatus(Case):
    """Index presentation leaves the complete observation and identity intact."""

    def test_complete_review_status_remains_concise_without_claiming_integration(self):
        observed = dict(headline='ALL PHASES COMPLETE · REVIEW ACCEPTED',
                        labelled_headline='ALL PHASES COMPLETE · REVIEW ACCEPTED', headline_reason='Not integrated')
        self.assertEqual(job_observation.index_status({}, observed), ('ALL PHASES COMPLETE', 'Not integrated'))
        self.assertEqual(observed['headline'], 'ALL PHASES COMPLETE · REVIEW ACCEPTED')

    def test_lifecycle_headline_spellings_are_preserved(self):
        for headline in ('AWAITING ASSIGNMENT', 'CANCELLATION REQUESTED',
                         'Awaiting owner approval: Design review', 'Approved',
                         'WAITING FOR AN ANSWER', 'INTEGRATE',
                         'ALL PHASES COMPLETE'):
            with self.subTest(headline=headline):
                observed = dict(headline=headline, labelled_headline=headline, headline_reason='Detail only')
                self.assertEqual(job_observation.index_status({}, observed), (headline, 'Detail only'))

    def test_other_rows_keep_read_model_markers_and_reasons(self):
        manual = dict(queued_job('manual'), mode='MANUAL', lifecycle='open')
        archived = dict(queued_job('archived'), archived=True)
        question = dict(queued_job('question'), owner_questions=[
            dict(state='open', kind='escalation', destination='owner', checkpoint_id='checkpoint', request_id='request', phase='implementation', question='Choose a direction')])
        for job, marker in ((manual, 'DECISION'), (archived, 'ARCHIVED'),
                            (question, 'DECISION'), (held_job(), 'DECISION')):
            for columns in (60, 220):
                with self.subTest(job=job['job_id'], columns=columns):
                    doc = document(job)
                    session = self.session(doc)
                    self.addCleanup(session.close)
                    read(session)
                    session.key('archive-filter')
                    session.key('archive-filter')
                    observed = seen(doc, job['job_id'])
                    self.assertEqual(job_observation.index_status(job, observed)[1], observed['headline_reason'])
                    self.assertIn(marker, self.selected_line(session, columns=columns))
                    if columns == 220 and observed['headline_reason']:
                        self.assertNotIn(observed['headline_reason'], self.text(session, columns=columns))
                    session.key('open')
                    self.assertIn(marker, self.text(session, rows=30, columns=columns))

    def test_a_closed_work_shows_its_one_word_outcome(self):
        # Owner 2026-12-11: a closed Work never shows its absent phase ("NONE")
        # or "NOMINATED" for a Job it once had; it shows one outcome word.
        cases = {"satisfying": "DONE", "satisfied-elsewhere": "SATISFIED", "cancelled": "CANCELLED",
                 "rejected": "REJECTED", "non-satisfying": "UNSATISFIED", "unheard-of": "CLOSED"}
        for outcome, word in cases.items():
            for job_id in (None, "job-1"):
                with self.subTest(outcome=outcome, job_id=job_id):
                    record = dict(work_id="W9", status="closed", phase=None, outcome=outcome, job_id=job_id)
                    self.assertEqual(job_observation.index_status(record, {"kind": "work"}), (word, ""))
                    self.assertNotIn(" ", word)
        open_parked = dict(work_id="W9", status="open", phase="parked", outcome=None)
        self.assertEqual(job_observation.index_status(open_parked, {"kind": "work"})[0], "PARKED")

    def test_parked_prerequisite_and_nomination_variants(self):
        from baton_v12.job_manager import project_views, work_views
        variants = [({}, 'PARKED'),
                    ({'dependency_view': {'ready': True, 'reason': ''}}, 'prerequisites complete; not nominated'),
                    ({'dependency_view': {'ready': False, 'reason': 'waiting on prerequisite W1'}}, 'waiting on prerequisite W1'),
                    ({'prerequisites': {'edges': ['W1']}}, 'prerequisite observation unavailable'),
                    ({'job_id': 'pending-job', 'nomination': {'state': 'selected'}}, 'admission incomplete / join pending')]
        for columns in (60, 220):
            for extra, reason in variants:
                with self.subTest(columns=columns, extra=extra):
                    work = dict(authority_uuid='authority', work_id='W2', display_name='Task', phase='parked',
                                status='open', gate='owner hold', labels=['focus'],
                                project_binding=dict(schema=project_views.SCHEMA, state='unassigned', project_id=None), **extra)
                    doc = dict(document(), works=[work], work_read=dict(schema=work_views.SCHEMA, state='available', observed_at=NOW))
                    before = copy.deepcopy(doc)
                    session = self.session(doc)
                    self.addCleanup(session.close)
                    read(session)
                    session.filter('unassigned')
                    for field, query in (('labels', '+focus'), ('search', 'Task')):
                        session.key(field)
                        session.key('text:' + query)
                        session.key('open')
                    painted = self.painted(session, columns=columns)
                    self.assertTrue(painted.lines[painted.selected].endswith('  PARKED'))
                    self.assertEqual(session.state.job_id, ('authority', 'W2'))
                    self.assertEqual(job_tui.search_hits(session.view, 'W2'), [('authority', 'W2')])
                    self.assertEqual(session.view.job(('authority', 'W2'))[2], work)
                    self.assertIn(reason, session.view.job(('authority', 'W2'))[1]['headline'])
                    session.key('open')
                    detail = self.text(session, rows=30, columns=columns)
                    self.assertIn('Status: open', detail)
                    self.assertIn('Phase: parked', detail)
                    self.assertIn('Gate: owner hold', detail)
                    self.assertIn('Nomination:', detail)
                    self.assertIn('Prerequisites:', detail)
                    if columns == 220:
                        self.assertIn(reason, detail)
                    self.assertEqual(session.snapshot.document, before)
                    self.assertEqual(doc, before)

    def test_closed_owner_job_retains_failed_history_and_archive_filter(self):
        from baton_v12.job_manager import project_views
        job = queued_job('462-full-job-identity')
        job.update(display_name='Task', control_mode='MANUAL', lifecycle='closed',
                   project_binding=dict(schema=project_views.SCHEMA, state='unassigned', project_id=None),
                   owner_closure=dict(recorded_by=dict(participant='owner'), recorded_at=NOW, comment='Keep the evidence'))
        job['stages'][0].update(state='exceptional')
        doc = document(job)
        before = copy.deepcopy(doc)
        for columns in (60, 220):
            with self.subTest(columns=columns):
                session = self.session(doc)
                self.addCleanup(session.close)
                read(session)
                self.assertEqual(seen(doc, job['job_id'])['headline'], 'FAILED')
                self.assertEqual(session.view.job(job['job_id'])[2], job)
                observed = seen(doc, job['job_id'])
                self.assertEqual(job_observation.index_status(job, observed)[1], observed['headline_reason'])
                self.assertTrue(self.selected_line(session, columns=columns).endswith(job_observation.index_status(job, observed)[0]))
                index = self.text(session, columns=columns)
                for marker in ('M FAILED',):
                    self.assertIn(marker, index)
                if columns == 220:
                    self.assertNotIn(observed['headline_reason'], index)
                session.key('open')
                self.assertEqual(session.state.job_id, job['job_id'])
                detail = self.text(session, rows=30, columns=columns)
                self.assertIn('MANUAL', detail)
                # The role-derived phase label ("implementation (role)",
                # verify-001) widens the row; 60 columns cut the final word.
                self.assertIn('exceptional' if columns == 220 else 'reported state: exceptiona', detail)
                if columns == 220:
                    self.assertIn('FAILED', detail)
                    self.assertIn('Keep the evidence', detail)
                session.key('back')
                session.key('archive-filter')
                self.assertEqual(session.view.ids(), [])
                session.key('archive-filter')
                self.assertEqual(session.view.ids(), [job['job_id']])
                observed = seen(doc, job['job_id'])
                self.assertEqual(job_observation.index_status(job, observed)[1], observed['headline_reason'])
                self.assertTrue(self.selected_line(session, columns=columns).endswith(job_observation.index_status(job, observed)[0]))
                self.assertEqual(session.snapshot.document, before)
                self.assertEqual(doc, before)


    def test_closed_job_outcomes_keep_read_model_labels_reasons_and_archives(self):
        from tests.tools import test_job_observation as observations
        fixture = observations.AllPhasesCompleteShowsOnlyItsOwnVerdict
        variants = [({'mode': 'MANUAL', 'successful_done': True}, 'DONE', 'owner marked successful'),
                    ({'integration': copy.deepcopy(fixture.RECEIPT)}, 'DONE', 'Integrated as'),
                    ({'integration_declined': copy.deepcopy(fixture.DECLINED)}, 'NOT INTEGRATED', 'Owner declined')]
        for extra, headline, reason in variants:
            for archived in (False, True):
                for columns in (60, 220):
                    with self.subTest(headline=headline, extra=extra, archived=archived, columns=columns):
                        job = queued_job(fixture.JOB)
                        job.update(lifecycle='closed', archived=archived, display_name='Task', **extra)
                        if 'mode' not in extra:
                            job.update(control_mode='MANUAL', owner_closure=dict(
                                recorded_by=dict(participant='owner'), recorded_at=NOW, comment='Retain outcome'))
                        doc = document(job)
                        before = copy.deepcopy(doc)
                        observed = seen(doc, job['job_id'])
                        self.assertEqual(observed['headline'], headline)
                        self.assertIn(reason, observed['headline_reason'])
                        self.assertEqual(job_observation.index_status(job, observed)[1], observed['headline_reason'])
                        session = self.session(doc)
                        self.addCleanup(session.close)
                        read(session)
                        self.assertEqual(session.view.ids(), [] if archived else [job['job_id']])
                        session.key('archive-filter')
                        self.assertEqual(session.view.ids(), [job['job_id']] if archived else [])
                        session.key('archive-filter')
                        self.assertEqual(session.view.ids(), [job['job_id']])
                        line = self.selected_line(session, columns=columns)
                        if columns == 220:
                            self.assertTrue(line.endswith(job_observation.index_status(job, observed)[0]))
                            self.assertNotIn(reason, self.text(session, columns=columns))
                        else:
                            self.assertIn(job_observation.index_status(job, observed)[0], line)
                        session.key('open')
                        self.assertEqual(session.state.job_id, job['job_id'])
                        detail = self.text(session, rows=40, columns=columns)
                        self.assertIn(observed['labelled_headline'][:20], detail)
                        if columns == 220:
                            self.assertIn(headline, detail)
                            self.assertIn(reason, detail)
                            if archived:
                                self.assertIn('ARCHIVED', detail)
                        self.assertEqual(session.snapshot.document, before)
                        self.assertEqual(doc, before)


class IntegratedIndexRows(Case):
    """Integration receipts stay in detail across every index filter."""

    def test_integrated_rows_and_full_detail_across_filters(self):
        from baton_v12.job_manager import project_views
        from tests.tools import test_job_observation as observations
        fixture = observations.AllPhasesCompleteShowsOnlyItsOwnVerdict
        project = '11111111-1111-4111-8111-111111111111'
        empty = '22222222-2222-4222-8222-222222222222'
        for binding in ('bound', 'unassigned'):
            for archived in (False, True):
                for columns in (60, 300):
                    with self.subTest(binding=binding, archived=archived, columns=columns):
                        job = dict(queued_job(fixture.JOB), display_name='Integrated task',
                                   archived=archived,
                                   integration=copy.deepcopy(fixture.RECEIPT),
                                   project_binding=dict(schema=project_views.SCHEMA, state=binding,
                                                        project_id=project if binding == 'bound' else None,
                                                        team_id='team' if binding == 'bound' else None))
                        doc = document(job)
                        doc['project_catalog'] = dict(state='available', projects=[
                            dict(project_uuid=project, display_name='Project'),
                            dict(project_uuid=empty, display_name='Empty')])
                        before = copy.deepcopy(doc)
                        session = self.session(doc)
                        self.addCleanup(session.close)
                        read(session)
                        for archive in ('visible', 'archived', 'all'):
                            self.assertEqual(session.state.archive, archive)
                            for selected in (None, 'unassigned', project, empty):
                                session.filter(selected)
                                included = (archive == 'all' or (archive == 'archived') == archived) and (
                                    selected is None or selected == (project if binding == 'bound' else 'unassigned'))
                                self.assertEqual(session.view.ids(), [job['job_id']] if included else [])
                                index = self.text(session, columns=columns)
                                self.assertNotIn('Integrated as', index)
                                self.assertNotIn(fixture.RECEIPT['target']['commit'], index)
                                if included:
                                    line = self.selected_line(session, columns=columns)
                                    self.assertIn('Integrated task', line)
                                    self.assertIn('DONE', line)
                                    session.key('open')
                                    detail = self.text(session, rows=40, columns=300)
                                    self.assertIn(seen(doc, job['job_id'])['headline_reason'], detail)
                                    for value in (fixture.RECEIPT['target']['commit'],
                                                  fixture.RECEIPT['candidate']['head_object'],
                                                  fixture.RECEIPT['recorded_by']['participant'],
                                                  fixture.RECEIPT['recorded_at']):
                                        self.assertIn(value, detail)
                                    session.key('back')
                            session.key('archive-filter')
                        self.assertEqual(session.snapshot.document, before)
                        self.assertEqual(doc, before)

    def test_pending_integration_and_owner_decision_index_messages(self):
        from tests.tools import test_job_observation as observations
        fixture = observations.AllPhasesCompleteShowsOnlyItsOwnVerdict
        pending = fixture().snapshot(copy.deepcopy(fixture.VERDICT))['jobs'][0]
        pending['display_name'] = 'Pending task'
        # 012: only an owner escalation is a DECISION; a routed question alone is not.
        question = dict(queued_job('question'), display_name='Owner task', owner_questions=[
            dict(state='open', kind='escalation', destination='owner', checkpoint_id='checkpoint',
                 request_id='request', phase='implementation', question='Choose a direction')])
        declined = dict(queued_job(fixture.JOB), display_name='Declined task',
                        integration_declined=copy.deepcopy(fixture.DECLINED))
        for job, expected in ((pending, 'INTEGRATE'), (question, 'DECISION'),
                              (declined, 'NOT INTEGRATED')):
            doc = document(job)
            observed = seen(doc, job['job_id'])
            session = self.session(doc)
            self.addCleanup(session.close)
            read(session)
            line = self.selected_line(session, columns=300)
            self.assertIn(job['display_name'], line)
            self.assertIn(expected, line)
            self.assertNotEqual(observed['headline'], 'DONE')
            self.assertEqual(job_observation.index_status(job, observed)[1], observed['headline_reason'])
            if expected == 'INTEGRATE':
                # 0AM (review r1): the compact word is the column; the model's whole detail -- the candidate and the
                # command -- is the row's sub-row (0AF), cut only by the width.
                self.assertTrue(observed['headline_reason'].startswith('Accepted candidate '), observed['headline_reason'])
                self.assertEqual(job_observation.index_reason(observed), observed['headline_reason'])
                row, under = self.selected_rows(session, columns=500)
                self.assertRegex(row, r'\bINTEGRATE$')
                self.assertEqual(under.strip(), observed['headline_reason'])
                self.assertTrue(self.selected_rows(session, columns=100)[1].strip().startswith('Accepted candidate '))
            session.key('open')
            self.assertIn(observed['headline_reason'], self.text(session, rows=40, columns=500))


class LayoutNomination(unittest.TestCase):
    """W211466647071854241437277679612267107710: parked Work and Job rows show
    `project | team` together on the right, immediately before the status.

    The Work or Job name keeps the left of the row; the project and the team
    sit in the same columns on every row, across short and long names and
    narrow and wide terminals. Selection, identity, filters and search
    highlighting are unchanged, including a stored title starting with Work.
    Portable and deterministic: an in-memory exported snapshot, the production
    frame code and the installed dispatcher's terminal entry; no live
    instance, engine, provider or prepared virtual environment is assumed.
    """

    LONG = 'A very long stored backlog title that keeps going past the name column'

    def setUp(self):
        from baton_v12.job_manager import project_views, work_views
        alpha = dict(schema=project_views.SCHEMA, state='bound', project_id='proj-a',
                     team_id='team-a', project_name='Alpha', team_name='Blue team')
        beta = dict(alpha, project_id='proj-b', project_name='Beta project', team_name='Crimson reviewers')
        self.doc = document(
            dict(queued_job('aaaa1111-0000-4000-8000-000000000001'), display_name='Short Job',
                 project_binding=dict(alpha)),
            dict(held_job('bbbb2222-0000-4000-8000-000000000002'),
                 display_name='A Job whose display name runs much longer than its neighbours',
                 project_binding=dict(beta)))
        self.doc['project_catalog'] = dict(state='available', projects=[
            dict(project_uuid=key) for key in ('proj-a', 'proj-b')])
        self.doc['works'] = [
            dict(authority_uuid='authority', work_id='f86a9f41-W1', display_name='Work',
                 phase='parked', project_binding=dict(alpha)),
            dict(authority_uuid='authority', work_id='f86a9f41-W2', display_name=self.LONG,
                 phase='parked', project_binding=dict(schema=project_views.SCHEMA,
                                                      state='unassigned', project_id=None)),
            dict(authority_uuid='authority', work_id='f86a9f41-W3', display_name='Work in flight',
                 phase='parked', job_id='pending-job', project_binding=dict(beta))]
        self.doc['work_read'] = dict(schema=work_views.SCHEMA, state='available', observed_at=NOW)
        for index, work in enumerate(self.doc['works'], 1):
            work['display_id'] = f'W{2350 + index}'
        # These Jobs are independent of the three parked Works below.
        self.original = copy.deepcopy(self.doc)
        self.fed = Fed(self.doc)
        self.session = job_tui.Session(self.fed)
        self.addCleanup(self.session.close)
        read(self.session)

    def shown_rows(self, columns, rows=24):
        """The painted Work and Job rows, in the view's own order: body lines
        that are not reason or Work-id continuations (content at column 4),
        beneath the pinned column header and its rule (05D)."""
        painted = self.session.frame(rows, columns)
        body = painted.lines[job_tui.HEADER_ROWS + 4:rows - 1]
        shown = [line for line in body
                 if line.strip() and not (line.startswith('    ') and line[4] != ' ')]
        return painted, shown

    def test_mixed_rows_share_attribution_columns_across_widths(self):
        view = self.session.view
        self.assertEqual(len(view.jobs), 5)
        for columns in (200, 120, 80, 60):
            with self.subTest(columns=columns):
                painted, shown = self.shown_rows(columns)
                self.assertEqual(len(shown), len(view.jobs), painted.lines)
                # 098: no `project | team` cell on any row (the page title names them).
                self.assertFalse([line for line in shown if ' | ' in line], shown)
                starts = set()
                for line, (job_id, seen, _) in zip(shown, view.jobs):
                    self.assertLessEqual(len(line), columns)
                    # The Work or Job name keeps the left of the row.
                    self.assertTrue(line[8:].startswith(seen['job_name'][:4]), (columns, line))
                    status = job_observation.index_status(next(record for key, _, record in view.jobs if key == job_id), seen)[0]
                    self.assertTrue(line.endswith(status), (columns, line))
                    starts.add(len(line) - len(status))
                # The status column is shared by every row.
                self.assertEqual(len(starts), 1, (columns, shown))
        self.assertEqual(self.doc, self.original)

    def test_wide_rows_spell_the_name_then_the_counts_before_the_status_and_no_project_or_team(self):
        # 098 (owner 2026-12-22): the rows drop their `project | team` cell.
        view = self.session.view
        painted, shown = self.shown_rows(200)
        counts = max(len(one.get('progress', '')) for _, one, _ in view.jobs)
        for line, (job_id, seen, record) in zip(shown, view.jobs):
            self.assertTrue(line[8:].startswith(seen['job_name']), line)
            for word in ('Alpha', 'Beta project', 'Blue team', 'Crimson reviewers', ' | '):
                self.assertNotIn(word, line)
            # 04N: the Run's counts are their own column before the manual
            # marker and the status, which stays the row's last field.
            status = job_observation.index_status(record, seen)[0]
            tail = seen.get('progress', '').ljust(counts) + '  ' + job_observation.control_indicator(record) + ' ' + status
            self.assertTrue(line.endswith(tail), (line, tail))

    def test_selection_identity_filters_search_and_nomination_are_preserved(self):
        s = self.session
        s.key('search')
        s.key('text:Work')
        s.key('open')
        self.assertEqual(len(job_tui.search_hits(s.view, 'Work')), 2)
        s.key('next')
        self.assertEqual(s.state.job_id, ('authority', 'f86a9f41-W1'))
        painted = s.frame(24, 120)
        texts = [painted.lines[row][start:end] for row, start, end in painted.highlights]
        self.assertIn('Work', texts)                      # the stored title itself
        self.assertEqual(texts.count('Work'), 2)          # 'Work' and 'Work in flight'
        s.key('next')
        self.assertEqual(s.state.job_id, ('authority', 'f86a9f41-W3'))
        # Identity, not a row number: the selection survives a reordered refresh.
        self.fed.next = dict(self.doc, works=list(reversed(self.doc['works'])))
        read(s)
        self.assertEqual(s.state.job_id, ('authority', 'f86a9f41-W3'))
        self.assertTrue(self.session.frame(24, 120).lines[
            self.session.frame(24, 120).selected][8:].startswith('Work in flight '))
        # A project filter keeps the shared columns within the filtered view.
        self.fed.next = self.doc
        read(s)
        s.key('back')                                     # clear the search
        self.assertEqual(s.state.query, '')
        s.filter('proj-a')
        self.assertEqual([one for one in s.view.ids()],
                         ['aaaa1111-0000-4000-8000-000000000001', ('authority', 'f86a9f41-W1')])
        painted, shown = self.shown_rows(120)
        self.assertFalse([line for line in shown if ' | ' in line], shown)
        s.filter(None)
        # Nomination continuation: the parked Work's admitted Job inherits the
        # selection when the link is observed.
        while s.state.job_id != ('authority', 'f86a9f41-W3'):
            s.key('down')
        after = copy.deepcopy(self.doc)
        after['jobs'].append(queued_job('pending-job'))
        self.fed.next = after
        read(s)
        self.assertEqual(s.state.job_id, 'pending-job')
        self.assertEqual(self.doc, self.original)

    def test_narrow_row_highlights_only_visible_title(self):
        s = self.session
        for columns in (60, 80):
            for term in ('very', 'column'):
                s.key('search')
                s.key('text:' + term)
                s.key('open')
                s.key('next')
                painted = s.frame(24, columns)
                line = painted.lines[painted.selected]
                self.assertTrue(line.startswith('> W2352'), line)
                spans = [(start, end) for row, start, end in painted.highlights
                         if row == painted.selected]
                if term == 'very':
                    self.assertIn(term, line)
                    self.assertEqual(spans, [(line.index(term), line.index(term) + len(term))])
                else:
                    self.assertNotIn(term, line)
                    self.assertEqual(spans, [])
                s.key('back')

    def test_terminal_entry_paints_the_rows_and_search(self):
        # Real production dispatcher and curses over an exported fixture.
        room = tempfile.TemporaryDirectory(prefix='layout-nomination-')
        self.addCleanup(room.cleanup)
        self.root = Path(room.name)
        path = stack.snapshot_path(self.root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.doc))
        LargeSnapshots.terminal(self, [], [(None, b'Work in flight'),
            (b'/Work\n', b'2 hits'), (b'\x1b', b'/ search')])


class UppercaseJobStatus(Case):
    """Cosmetic Job headlines leave the shared identities and facts untouched."""

    def test_both_screens_preserve_facts_and_format_compound_headlines(self):
        variants = [
            (running_job('progress'), 'PROGRESS', 'PROGRESS'),
            (dict(queued_job('awaiting'), design_approval=dict(epoch=1, design=dict(head='MixedCaseRevision'))), 'DECISION', 'DECISION'),
            (dict(queued_job('approved'), design_approval=dict(epoch=1, receipt=dict(epoch=1))), 'APPROVED', 'APPROVED'),
            (dict(running_job('compound'), mode='MANUAL', lifecycle='open', archived=True), 'M PROGRESS ARCHIVED', 'MANUAL OPEN   PROGRESS · ARCHIVED'),
            (dict(queued_job('closed'), mode='MANUAL', lifecycle='closed', archived=True), 'M CLOSED ARCHIVED', 'MANUAL · CLOSED · ARCHIVED'),
        ]
        for job, index_headline, expected in variants:
            with self.subTest(expected=expected):
                job['display_name'] = 'Keep Mixed Case'
                doc = document(job)
                before = copy.deepcopy(doc)
                observed = seen(doc, job['job_id'])
                session = self.session(doc)
                self.addCleanup(session.close)
                read(session)
                session.key('archive-filter')
                session.key('archive-filter')
                self.assertTrue(self.selected_line(session, columns=300).endswith(index_headline))
                self.assertIn('Keep Mixed Case', self.selected_line(session, columns=300))
                session.key('open')
                self.assertTrue(words(self.painted(session, columns=300).lines).endswith(expected))
                self.assertIn('Keep Mixed Case', words(self.painted(session, columns=300).lines))
                if observed['headline_reason']:
                    self.assertIn(observed['headline_reason'], self.text(session, columns=300))
                self.assertEqual(session.view.job(job['job_id'])[1]['labelled_headline'], observed['labelled_headline'])
                self.assertEqual(seen(doc, job['job_id']), observed)
                self.assertEqual(doc, before)

    def test_filters_and_selection_use_original_identities(self):
        jobs = [running_job('progress'), held_job('decision'), dict(held_job('archived'), archived=True)]
        for job in jobs:
            job['labels'] = ['focus']
            job['project_binding'] = dict(schema='baton.v12.job-project-view/1', state='unassigned', project_id=None)
        doc = document(*jobs)
        before = copy.deepcopy(doc)
        session = self.session(doc)
        self.addCleanup(session.close)
        read(session)
        session.filter('unassigned')
        session.key('labels')
        session.key('text:+focus')
        session.key('open')
        self.assertEqual(session.view.ids(), ['progress', 'decision'])
        self.assertEqual(session.view.job('progress')[1]['headline'], 'IN PROGRESS')
        self.assertIn('PROGRESS', self.selected_line(session, columns=300))
        session.key('next')
        self.assertEqual(session.state.job_id, 'progress')
        session.key('down')
        self.assertEqual(session.state.job_id, 'decision')
        session.key('open')
        self.assertIn('DECISION', words(self.painted(session, columns=300).lines))
        session.key('back')
        session.key('archive-filter')
        self.assertEqual(session.view.ids(), ['archived'])
        session.key('next')
        self.assertEqual(session.state.job_id, 'archived')
        self.assertTrue(self.selected_line(session, columns=300).endswith('DECISION ARCHIVED'))
        self.assertEqual(doc, before)


class DecisionStatus(Case):
    """Owner rulings 602/603: external decisions, independent of control mode."""

    def manual_wait(self):
        job = queued_job('00Z')
        job['control_mode'] = 'MANUAL'
        job['stages'][0].update(state='awaiting-answer', gates=[dict(open=False, state='manual-control')])
        job['stages'].append(dict(stage_id='00Z/review', kind='review', state='answered',
            gates=[dict(open=False, state='manual-control'), dict(open=False, state='awaiting-answer', stage_id='00Z/implementation')],
            episodes=[], attempt_id=None))
        return job

    def actions(self, job):
        observed = seen(document(job), job['job_id'])
        return observed, job_observation.decision_actions(job, observed['phases'])

    def test_00z_after_reviewer_answer_requires_next_owner_start(self):
        job = self.manual_wait()
        before = copy.deepcopy(job)
        observed, actions = self.actions(job)
        self.assertEqual(observed['headline'], 'DECISION')
        self.assertEqual(len(actions), 1)
        self.assertIn('run start-phase 00Z --instance <instance> --phase implementation', actions[0]['command'])
        session = self.session(document(job))
        read(session)
        # 0AF (owner 2026-12-24): the row ends at its status word; its reason is the indented sub-row under it.
        row, under = self.selected_rows(session, columns=160)
        self.assertTrue(row.endswith('M DECISION'), row)
        self.assertEqual(under.strip(), 'Owner Start required')
        session.key('open')
        self.assertIn('start-phase', self.text(session, columns=160))
        self.assertIn('DECISION', str(job_viewer.render_list(job_viewer.Snapshot(document(job), received_at=0), now=0, wall_now=0)))
        self.assertEqual(job, before)

    def test_reviewer_addressed_request_is_not_an_external_decision(self):
        job = self.manual_wait()
        job['control_mode'] = 'AUTOMATIC'
        job['stages'][0]['gates'] = []
        job['stages'][1].update(state='queued', gates=[])
        observed, actions = self.actions(job)
        self.assertEqual(actions, [])
        self.assertEqual(observed['headline'], 'QUEUED')
        # A routed request's state alone cannot establish an owner escalation.
        job['owner_questions'] = [dict(state='open', phase='00Z/implementation', destination='reviewer')]
        self.assertEqual(self.actions(job)[1], [])

    def test_escalation_names_exact_checkpoint_and_recorded_answer_is_not_decision(self):
        job = queued_job('question')
        job['owner_questions'] = [dict(state='open', kind='escalation', destination='owner',
            phase='question/implementation', checkpoint_id='checkpoint-123', request_id='request-123', question='Choose scope')]
        observed, actions = self.actions(job)
        self.assertEqual(observed['headline'], 'DECISION')
        self.assertIn('--phase question/implementation --checkpoint checkpoint-123 --body', actions[0]['command'])
        job['owner_questions'][0]['state'] = 'answer-recorded'
        self.assertEqual(self.actions(job)[0]['headline'], 'ANSWER RECORDED')

    def test_00w_running_keeps_progress_while_manual_review_waits(self):
        job = running_job('00W')
        job['control_mode'] = 'MANUAL'
        job['stages'].append(self.manual_wait()['stages'][1])
        self.assertEqual(self.actions(job)[0]['headline'], 'IN PROGRESS')
        session = self.session(document(job))
        read(session)
        self.assertTrue(self.selected_line(session, columns=160).endswith('M PROGRESS'))

    def test_pending_action_inventory_and_terminal_precedence(self):
        variants = [
            ('approval', dict(design_approval=dict(epoch=1, exits=[dict(label='write', command=['baton-v12', 'run', 'approval', 'j'], text='write'),
                                                                   dict(label='approve', command=['baton-v12', 'run', 'approve', 'j', '--document', 'f'], text='approve')])),
             'run approval'),
            ('recovery', dict(owner_decisions=[dict(kind='recovery', phase='j/implementation', state='held', failure_key='failure-1')]), 'recovery-decide'),
            ('publication', dict(owner_decisions=[dict(kind='publication', phase='j/implementation', state='held', episode=1, attempt_id='a')]), 'publication-decide'),
        ]
        for label, extra, command in variants:
            with self.subTest(label=label):
                job = dict(queued_job('j'), **extra)
                observed, actions = self.actions(job)
                self.assertEqual(observed['headline'], 'DECISION')
                self.assertIn(command, actions[0]['command'])
                job['successful_done'] = True
                self.assertEqual(self.actions(job)[0]['headline'], 'DONE')
                job.pop('successful_done')
                job['stages'][0]['state'] = 'exceptional'
                self.assertEqual(self.actions(job)[0]['headline'], 'FAILED')
        job = held_job('target', hold=None)
        job['stages'][0]['integration_hold'] = dict(state='blocked', attempt_id=A1_ATTEMPT,
            detail=dict(next_action='Human inspection required', publication_id='pub'))
        self.assertEqual(self.actions(job)[0]['headline'], 'DECISION')
        job['stages'][0]['integration_hold']['state'] = 'open'
        self.assertEqual(self.actions(job)[1], [])

    def test_ordinary_holds_do_not_invent_external_decisions(self):
        for state in ('queued', 'offered', 'claimed', 'starting', 'waiting', 'running', 'reviewing',
                      'integrating', 'answering', 'changes-requested', 'completed', 'exceptional', 'awaiting-answer', 'answered', 'unknown'):
            with self.subTest(state=state):
                job = queued_job('j')
                job['stages'][0]['state'] = state
                self.assertEqual(self.actions(job)[1], [])
        for state in ('owner-start-pending', 'design-approval', 'blocked', 'queued', 'DONE', None):
            job = queued_job('j')
            job['stages'][0]['gates'] = [dict(open=False, state=state)]
            self.assertEqual(self.actions(job)[1], [])
        for state in ('approved', 'denied'):
            job = dict(queued_job('j'), owner_decisions=[dict(kind='recovery', state=state)])
            self.assertEqual(self.actions(job)[1], [])
        job = self.manual_wait()
        job['stages'][0]['owner_start_pending'] = [{'phase': 'implementation'}]
        self.assertEqual(self.actions(job)[1], [])

    def test_stopped_settlement_is_current_and_clears_after_receipt(self):
        job = running_job('stopped')
        stage = job['stages'][0]
        stage['state'] = 'exceptional'
        job['cancellation'] = dict(targets=[dict(stage_id=stage['stage_id'], episode=1,
            attempt_id=stage['attempt_id'], state='ceased')])
        observed, actions = self.actions(job)
        self.assertEqual(observed['headline'], 'DECISION')
        self.assertIn('settle-attempt', actions[0]['command'])
        self.assertIn('--attempt ' + stage['attempt_id'], actions[0]['command'])
        stage['settlement'] = dict(attempt_id=stage['attempt_id'])
        self.assertEqual(self.actions(job)[1], [])
        stage.pop('settlement')
        job['cancellation']['targets'][0]['attempt_id'] = 'old-attempt'
        self.assertEqual(self.actions(job)[1], [])

    def test_target_block_never_masks_a_recorded_start_failure(self):
        job = held_job('target', hold=None)
        stage = job['stages'][0]
        stage['state'] = 'exceptional'
        # A foreign display record cannot be used as this attempt's hold.
        stage['integration_hold'] = dict(state='blocked', attempt_id='foreign', detail={})
        observed, actions = self.actions(job)
        self.assertEqual(observed['headline'], 'FAILED')
        self.assertEqual(actions, [])

    def test_indicator_and_status_columns_align_for_automatic_and_manual(self):
        auto = running_job('auto')
        manual = dict(running_job('manual'), control_mode='MANUAL')
        session = self.session(document(auto, manual))
        read(session)
        for columns in (60, 120, 220):
            frame = self.painted(session, columns=columns)
            rows = [line for line in frame.lines if line.endswith('PROGRESS')]
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0].index('PROGRESS'), rows[1].index('PROGRESS'))
            position = rows[0].index('PROGRESS') - 2
            self.assertEqual([row[position] for row in rows], [' ', 'M'])
        self.assertEqual(job_observation.control_indicator({}), ' ')
        # 058: the marker's meaning lives in the `?` help, never in the key bar.
        self.assertIn('M manual', job_tui.HELP)

    def test_key_bars_hold_only_keys_and_the_help_explains_every_row_marker(self):
        """058 (owner ruling 2026-12-16): the bottom bar is for shortcuts and
        commands only, never legends or state information; `?` explains M, the
        blank marker and every other row marker and cell."""
        import re
        for bar in (job_tui.LIST_KEYS, job_tui.DETAIL_KEYS, job_tui.WORKERS_KEYS, job_tui.PANE_KEYS % job_tui.PANE_ON_PHASES, job_tui.PANE_KEYS % job_tui.PANE_ELSEWHERE, job_tui.THREAD_KEYS, job_tui.ABSENT_KEYS, job_tui.HELP_KEYS):
            self.assertNotIn('manual', bar)
            self.assertNotIn('blank', bar)
            self.assertNotIn(';', bar)
            # Every entry is a key (or key span) followed by its action.
            for entry in [one.strip() for one in re.split(r'\s{2,}|\|', bar) if one.strip()]:
                self.assertRegex(entry, r'^(\?|:|/|[A-Za-z0-9]|↑↓|Enter|Esc|Backspace|PgUp/PgDn|Home/End|:jobs)( \S+)* ?', entry)
        for words in ('M manual', 'blank: automatic, or no Run', '> marks the selected', 'phase/attempt/round',
                      'the team and project', 'regex, whole label', 'not in the current snapshot', 'host/<phase>', '? marks a contradiction'):
            self.assertIn(words, job_tui.HELP)
        session = self.session(document(running_job('auto'), dict(running_job('manual'), control_mode='MANUAL')))
        read(session)
        frame = self.painted(session, columns=220)
        self.assertNotIn('manual', frame.lines[-1])
        self.assertEqual(frame.lines[-1].strip(), job_tui.LIST_KEYS.strip())

class AttemptCauses(Case):
    """W102482 (00A): the Job detail shows EVERY attempt's recorded cause.

    Each admitted attempt of the selected phase carries its own lines, exactly
    as `job_observation` composed them from the attempt-bound evidence the
    document already retains; the TUI adds indentation and the attempt header,
    never words of its own. An attempt no bound record explains reads the one
    explicit absence sentence.
    """

    OLD, CURRENT = "attempt-old", "attempt-new"

    def failed_twice(self, job_id="job-00a", **stage_members):
        stage = {"stage_id": job_id + "/implementation", "kind": "implementation",
                 "state": "exceptional", "attempt_id": self.CURRENT, "episode": 2, "gates": [],
                 "episodes": [{"episode": 1, "attempt_id": self.OLD,
                               "ended_state": "exceptional", "ended_at": NOW},
                              {"episode": 2, "attempt_id": self.CURRENT}],
                 "allocations": [{"episode": 1, "assignment_id": self.OLD,
                                  "worker_id": "worker-old", "participant": "participant-old",
                                  "allocation_state": "released", "release_reason": "cleanup-retained"}],
                 "allocation": {"episode": 2, "assignment_id": self.CURRENT}}
        stage.update(stage_members)
        return {"job_id": job_id, "display_name": job_id, "stages": [stage]}

    @staticmethod
    def wrapped(members):
        return {name: {"known": True, "value": value, "source": "fixture"}
                for name, value in members.items()}

    def declaration(self, attempt, **members):
        return {"schema": "baton.v12.attempt-failure-cause/1", "attempt_id": attempt,
                "worker_declaration": self.wrapped(members)}

    def report(self, attempt, outcome="command-failed", exit_status=1):
        return {"schema": "baton.verifier-observation/1", "producer_attempt": attempt,
                "attempt_id": attempt, "operation": "verify",
                "command": ["sh", "v12/python/verify-attempt-causes.sh"], "cwd": "/workspace",
                "outcome": outcome, "exit_status": exit_status, "timed_out": False,
                "command_started": True, "streams": []}

    def attempts_of(self, doc, job_id="job-00a"):
        job = next(one for one in doc["jobs"] if one["job_id"] == job_id)
        seen = job_observation.job_view(doc, job, fault_sentence=job_tui.fault_sentence)
        return seen["phases"][0]["attempts"]

    def detail(self, doc, rows=45, columns=240):
        session = self.session(doc)
        read(session)
        session.key("open")
        return session, self.text(session, rows, columns)

    def ordered(self, text, *needles):
        at = -1
        for needle in needles:
            found = text.find(needle, at + 1)
            self.assertGreater(found, at, needle + " must follow the previous marker in:\n" + text)
            at = found

    def test_every_attempt_shows_its_own_cause_not_only_the_current_one(self):
        doc = document(self.failed_twice(
            verifier_diagnostics=[self.report(self.OLD)],
            attempt_diagnostics=self.declaration(
                self.CURRENT, disposition="unable", declared_ending="provider-failed",
                failure_reason="timeout", verification_attempted=False)))
        held, current = self.attempts_of(doc)
        self.assertNotEqual(held["causes"], current["causes"])
        self.assertIn("private verifier verify: exit status 1; no failing test ID recorded",
                      held["causes"][0])
        self.assertIn("worker declaration: worker declared unable: the provider did not finish "
                      "(provider timed out)", current["causes"][0])
        _session, text = self.detail(doc)
        self.ordered(text,
                     "      attempt 1 " + self.OLD + " — ending exceptional at " + NOW,
                     "        " + held["causes"][0],
                     "      attempt 2 " + self.CURRENT + " (current)",
                     "        " + current["causes"][0])

    def test_verification_exit_1_with_no_recorded_test_id(self):
        doc = document(self.failed_twice(attempt_diagnostics=self.declaration(
            self.CURRENT, disposition="unable", declared_ending="verification-failed",
            verification_attempted=True, verification_status=1)))
        current = self.attempts_of(doc)[1]
        self.assertIn("its own verification command failed; verification ended 1; "
                      "its verification command and a failing test ID are not recorded",
                      current["causes"][0])
        _session, text = self.detail(doc)
        self.assertIn("        " + current["causes"][0], text)

    def test_a_refusal_in_a_non_verification_phase_names_its_source(self):
        doc = document(self.failed_twice(
            kind="review", exchange={"terminal": {
                "ending": "faulted", "fault_code": "agent",
                "adapter_failure": {"component": "role-adapter", "code": "role-output-missing"}}}))
        current = self.attempts_of(doc)[1]
        self.assertIn("exchange terminal: agent fault; role-output-missing", current["causes"])
        _session, text = self.detail(doc)
        self.ordered(text, "      attempt 2 " + self.CURRENT + " (current)",
                     "        exchange terminal: agent fault; role-output-missing")

    def test_detail_is_preserved_after_cleanup_when_evidence_is_retained(self):
        doc = document(self.failed_twice(
            runtime={"execution_runtime": "destroyed"},
            verifier_diagnostics=[self.report(self.CURRENT)],
            removal={"attempt_id": self.CURRENT, "reason": "settlement: 00A", "removed": True,
                     "execution_runtime": "destroyed", "cleanup": "retained",
                     "terminal": {"ending": "faulted", "fault_code": "agent",
                                  "answered": ["describe"], "disposition": None,
                                  "manifest_digest": None,
                                  "adapter_failure": {"component": "role-adapter",
                                                      "code": "role-output-missing"}}}))
        current = self.attempts_of(doc)[1]
        self.assertIn("settlement removal retained: agent fault; role-output-missing "
                      "after describe (no manifest)", current["causes"])
        _session, text = self.detail(doc)
        self.ordered(text, "      attempt 2 " + self.CURRENT + " (current)",
                     "        settlement removal retained: agent fault; role-output-missing",
                     "        private verifier verify: exit status 1")

    def fault(self, attempt, detail="adapter refused the declaration set"):
        return {"schema": "baton.worker-exchange.fault-detail/1", "session": "session-a",
                "attempt_id": attempt, "sequence_id": "sequence-" + "0" * 32,
                "command_digest": "sha256:" + "0" * 64, "operation": "work",
                "operation_id": "work:" + attempt, "fault_code": "agent",
                "exception_type": "WorkerFault", "detail": detail}

    def test_a_recorded_worker_fault_detail_reaches_the_old_attempts_block(self):
        # The OLD attempt's evidence travels in the producer-retained history
        # record, never in the current attempt's `attempt_diagnostics` slot.
        diagnostic = self.declaration(self.OLD, disposition="unable",
                                      declared_ending="provider-failed",
                                      failure_reason="api-error", verification_attempted=False)
        diagnostic["worker_fault"] = self.fault(self.OLD)
        doc = document(self.failed_twice(attempt_cause_history=[
            {"attempt_id": self.OLD, "runtime_id": None, "diagnostics": diagnostic,
             "removal": None}]))
        held = self.attempts_of(doc)[0]
        self.assertIn('Recorded worker fault at work: Baton refusal: WorkerFault: '
                      '"adapter refused the declaration set"', held["causes"])
        _session, text = self.detail(doc)
        self.ordered(text, "      attempt 1 " + self.OLD,
                     "        Recorded worker fault at work: Baton refusal: WorkerFault:",
                     "      attempt 2 " + self.CURRENT)

    def test_two_attempts_with_different_runtimes_show_their_own_faults(self):
        """P2 on the operator surface: each fault is held against ITS OWN attempt's runtime."""
        old = self.declaration(self.OLD, disposition="unable",
                               declared_ending="provider-failed",
                               failure_reason="api-error", verification_attempted=False)
        old["worker_fault"] = self.fault(self.OLD, "old attempt fault")
        old["execution"] = {"runtime_id": {"known": True, "value": "container-old",
                                           "source": "attempts"}}
        current = self.declaration(self.CURRENT)
        current["worker_fault"] = self.fault(self.CURRENT, "current attempt fault")
        current["execution"] = {"runtime_id": {"known": True, "value": "container-new",
                                               "source": "attempts"}}
        doc = document(self.failed_twice(
            runtime={"runtime_id": "container-new", "execution_runtime": "running"},
            attempt_diagnostics=current,
            attempt_cause_history=[{"attempt_id": self.OLD, "runtime_id": "container-old",
                                    "diagnostics": old, "removal": None}]))
        _session, text = self.detail(doc)
        self.ordered(text, "      attempt 1 " + self.OLD,
                     '"old attempt fault"',
                     "      attempt 2 " + self.CURRENT,
                     '"current attempt fault"')

    def test_an_unexplained_attempt_reads_the_explicit_absence(self):
        doc = document(self.failed_twice())
        held, current = self.attempts_of(doc)
        self.assertEqual(held["causes"], [job_observation.NO_RECORDED_CAUSE])
        self.assertEqual(current["causes"], [job_observation.NO_RECORDED_CAUSE])
        _session, text = self.detail(doc)
        self.ordered(text, "      attempt 1 " + self.OLD,
                     "        " + job_observation.NO_RECORDED_CAUSE,
                     "      attempt 2 " + self.CURRENT,
                     "        " + job_observation.NO_RECORDED_CAUSE)

    def test_a_running_phase_keeps_its_rows_quiet(self):
        doc = document(running_job("job-quiet"))
        session = self.session(doc)
        read(session)
        session.key("open")
        self.assertNotIn(job_observation.NO_RECORDED_CAUSE, self.text(session, 45, 240))


class CompactWorkerHeader(Case):
    def snapshot(self, count=1):
        doc = document(queued_job("visible-job"))
        doc["admission_control"] = dict(
            drain=dict(open=None), stop=dict(open=None), requests=[], creation_requests=[], recovery_requests=[],
            safety=dict(safe_to_stop=False, held_unstarted=[]), switch=dict(ready_to_switch=False),
            workers=[dict(worker_id="worker-" + str(index), classification="IDLE", closed=False,
                          allocations=[], outstanding_bindings=[], runtime_revision=1, blockers=[])
                     for index in range(count)])
        return doc

    def header(self, doc, columns=240):
        session = self.session(doc)
        read(session)
        return session, self.painted(session, rows=12, columns=columns)

    def test_one_worker_line_for_one_four_and_thirteen_workers(self):
        for count in (1, 4, 13):
            with self.subTest(count=count):
                doc = self.snapshot(count)
                original = copy.deepcopy(doc)
                session, painted = self.header(doc)
                self.assertEqual(painted.lines[4], f"Workers {count} · busy 0 · idle {count} · held 0 · unavailable 0 · bound 0 · draining 0")
                self.assertEqual(sum(line.startswith("Workers ") for line in painted.lines), 1)
                self.assertEqual(sum(NOW in line for line in painted.lines), 0)
                self.assertFalse(any(line.startswith("Safe to stop:") for line in painted.lines))
                self.assertFalse(any("worker-" in line for line in painted.lines))
                self.assertIn("visible-job", self.selected_line(session, rows=12, columns=240))
                self.assertEqual(doc, original)

    def test_busy_requires_current_runtime_bound_counts_workers_and_closure_overlaps(self):
        doc = self.snapshot(4)
        held = doc["admission_control"]
        running = running_job("running-job")
        doc["jobs"].append(running)
        workers = held["workers"]
        workers[0].update(classification="ACTIVE", allocations=[dict(assignment_id="attempt-running-job", allocation_state="reserved")],
                          outstanding_bindings=[dict(job_id="running-job", role="implementation"), dict(job_id="other", role="review")], closed=True)
        workers[1].update(classification="ACTIVE", allocations=[dict(assignment_id="not-started", allocation_state="reserved")])
        held["safety"]["held_unstarted"] = ["not-started"]
        workers[2]["outstanding_bindings"] = [dict(job_id="waiting-job", role="review")]
        # The old safety classification is UNKNOWN solely because another
        # worker is live; this idle worker has valid runtime observation.
        workers[2].update(classification="UNKNOWN", blockers=["live or uncertain runtime: attempt-running-job"])
        workers[3].update(classification="UNKNOWN", runtime_revision=None)
        _, painted = self.header(doc)
        self.assertEqual(painted.lines[4], "Workers 4 · busy 1 · idle 1 · held 1 · unavailable 1 · bound 2 · draining 1")
        self.assertIn("Safe to stop: no/unknown", painted.lines[3])
        self.assertIn("ready to switch: no/unknown", painted.lines[3])

    def test_recovery_missing_and_uncertain_observations_are_unavailable(self):
        for runtime, allocation, revision, blockers in (
                ("running", "recovery-required", 1, []),
                ("uncertain", "reserved", 1, []),
                (None, "reserved", 1, []),
                ("running", "reserved", None, []),
                ("running", "reserved", 1, ["owner evidence changed during observation"])):
            with self.subTest(runtime=runtime, allocation=allocation, revision=revision, blockers=blockers):
                doc = self.snapshot()
                job = running_job("busy")
                job["stages"][0]["runtime"]["execution_runtime"] = runtime
                doc["jobs"].append(job)
                doc["admission_control"]["workers"][0].update(
                    allocations=[dict(assignment_id="attempt-busy", allocation_state=allocation)], runtime_revision=revision, blockers=blockers)
                _, painted = self.header(doc)
                self.assertIn("busy 0 · idle 0 · held 0 · unavailable 1", painted.lines[4])
        # A runtime for a different attempt must not prove this allocation busy.
        doc["admission_control"]["workers"][0].update(
            allocations=[dict(assignment_id="another-attempt", allocation_state="reserved")], runtime_revision=1, blockers=[])
        _, painted = self.header(doc)
        self.assertIn("busy 0 · idle 0 · held 0 · unavailable 1", painted.lines[4])

    def test_safety_answers_are_preserved_and_not_inferred_from_idle_counts(self):
        for safe in (False, True):
            for ready in (False, True):
                doc = self.snapshot(0)
                held = doc["admission_control"]
                held["safety"]["safe_to_stop"] = safe
                held["switch"]["ready_to_switch"] = ready
                held["drain"]["open"] = dict(epoch=7)
                held["stop"]["open"] = dict(epoch=8)
                _, painted = self.header(doc)
                self.assertIn("Admission: drained epoch 7; Safe to stop: " + ("yes" if safe else "no/unknown"), painted.lines[3])
                self.assertIn("ready to switch: " + ("yes" if ready else "no/unknown"), painted.lines[3])
                self.assertIn("execution: stopped epoch 8; pending: 0", painted.lines[3])
                self.assertTrue(painted.lines[4].startswith("Workers 0 · busy 0 · idle 0"))

    def test_narrow_terminal_truncates_without_consuming_job_rows(self):
        doc = self.snapshot(13)
        for columns in (60, 79, 100):
            _, painted = self.header(doc, columns)
            self.assertEqual(len(painted.lines), 12)
            self.assertTrue(all(len(line) <= columns for line in painted.lines))
            self.assertEqual(sum(line.startswith("Workers ") for line in painted.lines), 1)
            self.assertIn("Safe to stop: no/unknown", painted.lines[3])
            self.assertIsNotNone(painted.selected)
        _, painted = self.header(doc, 20)
        self.assertTrue(painted.lines[0].startswith("terminal too small"))
        self.assertTrue(all(len(line) <= 20 for line in painted.lines))

    def test_project_filter_keeps_combined_workers_and_decision_count(self):
        from baton_v12.job_manager import project_views
        doc = self.snapshot(4)
        project = "11111111-1111-4111-8111-111111111111"
        doc["project_catalog"] = dict(state="available", projects=[dict(project_uuid=project, display_name="Only project")])
        job = held_job("decision-job")
        job["project_binding"] = dict(schema=project_views.SCHEMA, state="bound", project_id=project, team_id="team", project_name="Only project")
        doc["jobs"].append(job)
        session, initial = self.header(doc)
        session.filter(project)
        filtered = self.painted(session, rows=12, columns=240)
        self.assertEqual(initial.lines[4], filtered.lines[4])
        self.assertIn("1 needs a decision", initial.lines[1])
        self.assertIn("1 needs a decision", filtered.lines[1])

    def test_cli_worker_and_request_details_are_preserved(self):
        from baton_v12.job_manager.admission_drain import summary
        doc = self.snapshot(4)
        held = doc["admission_control"]
        held["requests"] = [dict(request_id="request-one", state="accepted")]
        held["creation_requests"] = [dict(request_id="creation-one", state="held", hold=dict(code="source-unavailable"))]
        held["recovery_requests"] = [dict(operation_id="recovery-one", status=dict(state="held"))]
        detail = summary(doc)
        self.assertEqual(detail[2:6], [f"worker-{index}: IDLE; outstanding bindings: 0" for index in range(4)])
        self.assertTrue(detail[1].startswith("Safe to stop:"))
        _, painted = self.header(doc)
        self.assertEqual(list(painted.lines[5:8]), detail[6:])
        self.assertIn("pending: 3", painted.lines[3])

    def test_absent_and_unavailable_admission_do_not_invent_counts(self):
        for admission in (None, dict(unavailable="simulated read failure")):
            doc = document(queued_job("visible-job"))
            if admission is not None:
                doc["admission_control"] = admission
            _, painted = self.header(doc)
            self.assertFalse(any(line.startswith("Workers ") for line in painted.lines))
            if admission is not None:
                self.assertIn("Admission control: unknown (owner evidence unavailable)", painted.lines)


def pool_facts(lane, kinds, participant, provider=None, activated_at="2026-11-26T10:00:00.000Z"):
    """03T: the published per-worker pool facts, as `worker_safety` composes them."""
    return dict(generation=1, lane=lane, participant=participant, profile_name="reference",
                profile_digest="sha256:0", eligible_kinds=list(kinds), activated_at=activated_at,
                **({"provider": provider} if provider else {}))


def workers_snapshot():
    """03T: one deterministic snapshot with a busy implementer on a displayed
    Work, an idle implementer with a recorded release, a draining bound
    reviewer, a design worker and an unavailable worker."""
    from baton_v12.job_manager import work_views
    doc = document(running_job("running-job"), queued_job("queued-job"))
    doc["works"] = [dict(authority_uuid="authority", work_id="work:running-job", display_id="03T"),
                    dict(authority_uuid="authority", work_id="work:queued-job", display_id="03U")]
    doc["work_read"] = dict(schema=work_views.SCHEMA, state="available", observed_at=NOW)
    doc["jobs"][0]["stages"][0]["work_id"] = "work:running-job"
    doc["jobs"][1]["stages"][0]["work_id"] = "work:queued-job"
    # Reserved at 11:48, recorded running from 11:50: busy time starts at the
    # running transition, never at the reservation.
    doc["admission_control"] = dict(
        drain=dict(open=None), stop=dict(open=None), requests=[], creation_requests=[], recovery_requests=[],
        safety=dict(safe_to_stop=False, held_unstarted=[]), switch=dict(ready_to_switch=False),
        workers=[
            dict(worker_id="impl-a", classification="ACTIVE", closed=False,
                 allocations=[dict(assignment_id="attempt-running-job", allocation_state="reserved",
                                   stage_id="running-job/implementation", reserved_at="2026-11-26T11:48:00.000Z",
                                   execution_runtime_since="2026-11-26T11:50:00.000Z",
                                   running_since="2026-11-26T11:50:00.000Z")],
                 outstanding_bindings=[], runtime_revision=1, blockers=[],
                 pool=pool_facts("implementation", ["implementation"], "baton.impl-a", provider="claude"),
                 last_released_at=None),
            dict(worker_id="impl-b", classification="IDLE", closed=False,
                 allocations=[], outstanding_bindings=[], runtime_revision=1, blockers=[],
                 pool=pool_facts("implementation", ["implementation"], "baton.impl-b", provider="codex"),
                 last_released_at="2026-11-26T11:00:00.000Z"),
            dict(worker_id="rev-a", classification="IDLE", closed=True,
                 allocations=[], outstanding_bindings=[dict(job_id="queued-job", role="review")],
                 runtime_revision=1, blockers=[],
                 pool=pool_facts("review", ["review", "design-review"], "baton.rev-a"),
                 last_released_at=None),
            dict(worker_id="des-a", classification="IDLE", closed=False,
                 allocations=[], outstanding_bindings=[], runtime_revision=1, blockers=[],
                 pool=pool_facts("implementation", ["design"], "baton.des-a"),
                 last_released_at=None),
            dict(worker_id="impl-c", classification="UNKNOWN", closed=False,
                 allocations=[], outstanding_bindings=[], runtime_revision=None, blockers=[],
                 pool=pool_facts("implementation", ["implementation"], "baton.impl-c"),
                 last_released_at=None)])
    return doc


class CommandMode(Case):
    """03T: the vi-style ':' command line over every screen."""

    def opened(self, first=None):
        session = self.session(first if first is not None else workers_snapshot())
        read(session)
        return session

    def typed(self, session, text):
        session.key("command")
        for character in text:
            session.key("text:" + character)
        session.key("open")
        return session

    def test_colon_opens_the_command_line_on_the_bottom_row(self):
        session = self.opened()
        session.key("command")
        for character in "work":
            session.key("text:" + character)
        painted = self.painted(session)
        self.assertEqual(painted.lines[-1], ":work")
        self.assertEqual(session.state.editing, "command")
        # The list header never shows the search or label editors for it.
        self.assertFalse(any(line.startswith("Search:") for line in painted.lines))
        session.key("erase")
        self.assertEqual(self.painted(session).lines[-1], ":wor")
        session.key("back")
        self.assertEqual(session.state.editing, "")
        self.assertEqual(self.painted(session, 24, 240).lines[-1], job_tui.LIST_KEYS)

    def test_workers_jobs_and_escape_navigate_between_the_pages(self):
        session = self.opened()
        self.typed(session, "workers")
        self.assertEqual(session.state.screen, job_tui.WORKERS)
        # 083: every view's title starts with the tab bar, its own tab marked.
        painted = self.painted(session)
        self.assertEqual(painted.lines[0], "[J Jobs][W Workers][? Help]")
        self.assertTrue(words(painted.lines).startswith("Workers"), painted.lines[:2])
        self.assertEqual(painted.lines[0][slice(*painted.tab)], "[W Workers]")
        self.typed(session, "jobs")
        self.assertEqual(session.state.screen, job_tui.LIST)
        painted = self.painted(session)
        self.assertEqual(painted.lines[0], "[J Jobs][W Workers][? Help]")
        self.assertRegex(words(painted.lines), r"^\d+ Jobs? · ")
        self.assertEqual(painted.lines[0][slice(*painted.tab)], "[J Jobs]")
        self.typed(session, "workers")
        session.key("back")
        self.assertEqual(session.state.screen, job_tui.LIST)

    def test_selection_survives_a_visit_to_the_workers_page(self):
        session = self.opened()
        session.key("down")
        chosen = session.state.job_id
        self.assertEqual(chosen, "queued-job")
        self.typed(session, "workers")
        self.typed(session, "jobs")
        self.assertEqual(session.state.job_id, chosen)
        self.assertIn("queued-job", self.selected_line(session))

    def test_an_unknown_command_is_answered_and_the_next_key_clears_it(self):
        """067: never a dead end -- the answer names where every command is
        listed, and that command works from the answer."""
        session = self.opened()
        self.typed(session, "nope")
        painted = self.painted(session)
        self.assertEqual(painted.lines[-1], "unknown command :nope — :help lists every command")
        self.assertEqual(session.state.screen, job_tui.LIST)
        session.key("down")
        self.assertEqual(self.painted(session, 24, 240).lines[-1], job_tui.LIST_KEYS)
        # Only the first word names the command; the same answer from every screen.
        for opened in ((), ("open",), ("open", "inbox")):
            session = self.opened()
            for key in opened:
                session.key(key)
            screen = session.state.screen
            self.typed(session, "wrkers now")
            self.assertEqual(session.state.message, "unknown command :wrkers — :help lists every command")
            self.assertEqual(session.state.screen, screen)
            self.typed(session, "help")
            self.assertEqual((session.state.screen, session.state.message), (job_tui.HELP_PAGE, ""))

    def test_a_blank_commit_changes_nothing(self):
        session = self.opened()
        before = session.state
        self.typed(session, "")
        self.assertEqual(session.state, before)
        self.assertEqual(self.painted(session, 24, 240).lines[-1], job_tui.LIST_KEYS)

    def test_the_command_line_opens_from_the_detail_screen(self):
        session = self.opened()
        session.key("open")
        self.assertEqual(session.state.screen, job_tui.DETAIL)
        self.typed(session, "workers")
        self.assertEqual(session.state.screen, job_tui.WORKERS)
        self.typed(session, "jobs")
        self.assertEqual(session.state.screen, job_tui.LIST)

    def test_command_keys_are_text_while_editing_and_reads_are_not_triggered(self):
        session = self.opened()
        reads = self.fed.reads
        session.key("command")
        for character in "jrq:":            # j/r/q/: are ordinary characters here
            session.key("text:" + character)
        self.assertEqual(session.state.draft, "jrq:")
        self.assertFalse(session.state.quit)
        self.assertEqual(self.fed.reads, reads)
        session.key("back")


class CommandHelp(Case):
    """067 (owner 2026-12-17): `:help` lists every command, `:help <cmd>`
    explains one, and one registry drives dispatch, help and completion."""

    opened, typed = CommandMode.opened, CommandMode.typed
    ANSWERS = ("unknown command", "usage:", "no help for")

    def body(self, session, rows=24, columns=100):
        return self.painted(session, rows, columns).lines

    def settled(self, session):
        """Complete the inbox's own background read, so read counts are exact."""
        if session._reader is not None:
            session._reader.join(5)
            self.assertTrue(session.poll())
        return session

    def test_registry_drift_no_command_exists_without_help(self):
        """Dispatch, the help page, `:help <cmd>` and completion read the ONE
        registry: whatever it holds is dispatched, listed, explained and
        completed, and an entry lacking any part of its help is refused at
        construction, so a command cannot exist without help."""
        self.assertEqual(set(job_tui.COMMANDS), {"help", "jobs", "workers"})
        self.assertEqual(job_tui.PAGES, {"jobs": job_tui.LIST, "workers": job_tui.WORKERS})
        listed = self.body(self.typed(self.opened(), "help"), 40, 100)
        for name, known in job_tui.COMMANDS.items():
            with self.subTest(command=name):
                self.assertEqual(known.name, name)
                for field in (known.purpose, known.usage, known.help):
                    self.assertTrue(field.strip())
                self.assertNotIn("\n", known.purpose)
                self.assertEqual(known.usage.split()[0], ":" + name)
                self.assertTrue(known.examples)
                self.assertIn("  " + known.usage.ljust(15) + "   " + known.purpose, listed)
                for line, said in known.examples:
                    # Every example is a command line the dispatcher takes as written.
                    self.assertTrue(line.startswith(":" + name) and said.strip(), line)
                    answered = job_tui.command(job_tui.State(), line[1:])
                    self.assertEqual(answered.message, "", line)
                self.assertEqual(job_tui.complete(name)[0].strip(), name)
        # The guard: each missing part refuses the entry by name.
        whole = dict(name="fixture", purpose="a fixture", usage=":fixture", help="It is a fixture.",
                     examples=((":fixture", "run it"),), run=lambda state, operands, *, known: state)
        job_tui.Command(**whole)
        for field, bad in (("purpose", ""), ("purpose", "  "), ("purpose", "two\nlines"), ("usage", ""), ("usage", ":other"),
                           ("help", ""), ("examples", ()), ("examples", ((":fixture", ""),)), ("examples", ((":other", "x"),)),
                           ("examples", (":fixture",)), ("run", None), ("name", ""), ("name", "Two Words")):
            with self.subTest(field=field, bad=bad), self.assertRaisesRegex(ValueError, "^command "):
                job_tui.Command(**dict(whole, **{field: bad}))
        with self.assertRaisesRegex(ValueError, "registered twice: fixture"):
            job_tui._registry(job_tui.Command(**whole), job_tui.Command(**whole))
        # A newly registered command is dispatched, listed, explained and
        # completed with no other edit: nothing keeps a second list.
        from unittest import mock
        ran = []
        fixture = job_tui.Command(**dict(whole, name="fixture-verb", usage=":fixture-verb", examples=((":fixture-verb", "run it"),),
                                         run=lambda state, operands, *, known: ran.append(known.name) or state))
        with mock.patch.dict(job_tui.COMMANDS, {"fixture-verb": fixture}):
            session = self.typed(self.opened(), "fixture-verb")
            self.assertEqual((ran, session.state.message), (["fixture-verb"], ""))
            self.assertIn("  :fixture-verb     a fixture", self.body(self.typed(session, "help"), 40, 100))
            self.assertIn("It is a fixture.", self.body(self.typed(session, "help fixture-verb")))
            self.assertEqual(job_tui.complete("f"), ("fixture-verb", ":fixture-verb — a fixture"))
            self.assertIn(":fixture-verb", self.typed(session, "help fixture").state.message)
        self.assertEqual(self.typed(self.opened(), "fixture-verb").state.message,
                         "unknown command :fixture-verb — :help lists every command")

    def test_every_registered_command_dispatches_from_every_screen(self):
        for name, known in job_tui.COMMANDS.items():
            for opened in ((), ("open",), ("open", "inbox"), ("workers",), ("help",)):
                with self.subTest(command=name, opened=opened):
                    session = self.opened()
                    for key in opened:
                        self.typed(session, key) if key in job_tui.COMMANDS else session.key(key)
                    self.settled(session)
                    reads = self.fed.reads
                    self.typed(session, name)
                    self.assertEqual(session.state.message, "")
                    self.assertEqual(session.state.screen, known.page or job_tui.HELP_PAGE)
                    self.assertEqual((session.state.editing, session.state.draft, session.state.quit), ("", "", False))
                    # Navigation only: no command asks for a read.
                    self.assertIsNone(session._reader)
                    self.assertEqual(self.fed.reads, reads)
                    self.assertFalse(any(word in line for line in self.body(session) for word in self.ANSWERS))

    def test_help_opens_a_page_of_every_command_and_the_keys_of_the_screen_it_came_from(self):
        session = self.opened()
        session.key("down")
        chosen = session.state.job_id
        self.typed(session, "help")
        self.assertEqual(session.state.screen, job_tui.HELP_PAGE)
        lines = self.body(session, 40, 100)
        self.assertEqual(lines[:2], ("[J Jobs][W Workers][? Help]", justified("", "commands and keys", 100)))
        self.assertEqual(lines[-1], job_tui.HELP_KEYS)
        self.assertEqual(lines[3:9], (
            "Commands — type : and a command; Tab completes, Enter runs, Esc cancels",
            "  :help [command]   list every command, or explain one",
            "  :jobs             open the Job list",
            "  :workers          open the workers page",
            "  :help <command> explains one command: its usage, what it does and examples.",
            ""))
        self.assertEqual(lines[9], "Keys on the Job list (where :help was opened)")
        wide = self.body(session, 40, 160)                           # no description wraps here
        for key, said in job_tui.BINDINGS[job_tui.LIST] + job_tui.EVERYWHERE:
            self.assertTrue(any(line.startswith("  " + key + "  ") and line.endswith(said) for line in wide), key)
        self.assertIn("  Enter l →           open the selected Job's Details", lines)
        self.assertIn("Keys on every screen", lines)
        self.assertNotIn("  i                   open the Job's main inbox (a Job with a Run)", lines)
        # Esc returns to the list with its selection untouched.
        session.key("back")
        self.assertEqual((session.state.screen, session.state.job_id), (job_tui.LIST, chosen))
        self.assertIn("queued-job", self.selected_line(session))
        # From a Job's Details: that screen's keys, and Esc returns to it.
        session.key("open")
        stage = session.state.stage_id
        self.typed(session, "help")
        lines = self.body(session, 40, 100)
        self.assertIn("Keys on a Job's Details (where :help was opened)", lines)
        self.assertTrue(any(line.startswith("  i  ") and line.endswith("open the Job's main inbox (a Job with a Run)") for line in lines))
        self.assertNotIn("  L                   edit the label filter (+include -exclude)", lines)
        # Asked again from the help page (or for a command and back): the origin holds.
        self.typed(session, "help jobs")
        self.typed(session, "help")
        self.assertIn("Keys on a Job's Details (where :help was opened)", self.body(session, 40, 100))
        session.key("back")
        self.assertEqual((session.state.screen, session.state.job_id, session.state.stage_id), (job_tui.DETAIL, chosen, stage))
        # From the inbox and the workers page.
        session.key("inbox")
        self.settled(session)
        self.typed(session, "help")
        self.assertIn("Keys on a Job's main inbox (where :help was opened)", self.body(session, 40, 100))
        session.key("back")
        self.assertEqual(self.settled(session).state.screen, job_tui.THREAD)
        self.typed(session, "workers")
        self.typed(session, "help")
        lines = self.body(session, 40, 100)
        self.assertIn("Keys on the workers page (where :help was opened)", lines)
        self.assertIn("  Esc h ← Backspace   return to the Job list", lines)
        session.key("back")
        self.assertEqual(session.state.screen, job_tui.WORKERS)
        self.assertEqual(session.state.job_id, chosen)

    def test_the_help_page_scrolls_to_every_line_and_fits_narrow_terminals(self):
        for rows, columns in ((8, 60), (10, 60), (12, 100), (40, 240)):
            with self.subTest(rows=rows, columns=columns):
                session = self.typed(self.opened(), "help")
                first = self.painted(session, rows, columns)
                whole = job_tui._help_lines(session.state, columns)
                height = rows - job_tui.HEADER_ROWS - 2         # 09Q: the two header rows, a blank and the key bar
                self.assertTrue(all(len(line) <= columns for line in whole))
                self.assertEqual(first.lines[:2], ("[J Jobs][W Workers][? Help]", justified("", "commands and keys", columns)))
                self.assertEqual(first.lines[-1], job_tui.HELP_KEYS)
                self.assertEqual(list(first.lines[3:-1]), (whole + [""] * height)[:height])
                self.assertIsNone(first.selected)
                limit = max(0, len(whole) - height)
                seen = list(first.lines[3:-1])
                for _ in range(limit):
                    session.key("down")
                    seen.append(self.painted(session, rows, columns).lines[-2])
                self.assertEqual(seen[:len(whole)], whole)          # every line was shown, in order
                self.assertEqual(session.state.help_line, limit)
                session.key("down")                                  # nowhere further
                self.assertEqual(session.state.help_line, limit)
                for key, expected in (("home", 0), ("up", 0), ("end", limit), ("up", max(0, limit - 1)), ("home", 0),
                                      ("pgdn", min(limit, 10)), ("pgup", 0), ("end", limit)):
                    session.key(key)                                 # two keys with no paint between them still agree
                    self.assertEqual(session.state.help_line, expected, key)
                self.assertEqual(self.painted(session, rows, columns).lines[-2], whole[-1] if limit else "")
                self.assertEqual(self.painted(session, rows, columns).lines[-1], job_tui.HELP_KEYS)
                # A reopened page starts at its top.
                self.typed(session, "help")
                self.assertEqual(session.state.help_line, 0)
        # The command line and a stale reading keep their rows on the page.
        session = self.typed(self.opened(), "help")
        session.key("command")
        self.assertEqual(self.body(session)[-1], ":")
        session.key("back")
        self.clocks.advance(60)
        lines = self.body(session)
        self.assertTrue(lines[2].startswith("!! STALE"), lines[2])
        self.assertEqual(lines[4], "Commands — type : and a command; Tab completes, Enter runs, Esc cancels")

    def test_help_for_one_command_shows_its_usage_description_and_examples(self):
        for name, known in job_tui.COMMANDS.items():
            for spelled in (name, ":" + name):
                with self.subTest(command=spelled):
                    session = self.typed(self.opened(), "help " + spelled)
                    self.assertEqual((session.state.screen, session.state.help_topic), (job_tui.HELP_PAGE, name))
                    lines = self.body(session, 40, 240)
                    self.assertEqual((lines[0], words(lines)), ("[J Jobs][W Workers][? Help]", ":" + name))
                    self.assertEqual(lines[3], ":" + name + " — " + known.purpose)
                    self.assertIn("Usage: " + known.usage, lines)
                    self.assertIn(known.help, " ".join(" ".join(lines[3:-1]).split()))
                    self.assertIn("Examples", lines)
                    for line, said in known.examples:
                        self.assertTrue(any(shown.startswith("  " + line + " ") and shown.endswith(said) for shown in lines), line)
                    self.assertIn(":help lists every command.", lines)
                    self.assertEqual(lines[-1], job_tui.HELP_KEYS)
                    # Narrow: the description wraps, losing no word.
                    narrow = " ".join(" ".join(self.body(session, 40, 60)[2:-1]).split())
                    self.assertIn(known.help, narrow)
                    session.key("back")
                    self.assertEqual(session.state.screen, job_tui.LIST)
        self.assertEqual(self.typed(self.opened(), "help jobs workers").state.message,
                         "usage: :help [command] — :help help explains it")
        self.assertEqual(self.typed(self.opened(), "jobs now").state.message, "usage: :jobs — :help jobs explains it")

    def test_help_for_an_unknown_command_names_the_closest_commands_and_help(self):
        cases = (("wrk", ":workers"), ("worker", ":workers"), ("job", ":jobs"), ("jbos", ":jobs"), ("hlep", ":help"),
                 ("jobsx", ":jobs"))
        for typed, closest in cases:
            with self.subTest(typed=typed):
                session = self.typed(self.opened(), "help " + typed)
                self.assertEqual(session.state.screen, job_tui.LIST)
                self.assertEqual(self.body(session)[-1], "no help for :" + typed + " — closest: " + closest + " — :help lists every command")
        # Nothing alike still names real commands, never nothing.
        session = self.typed(self.opened(), "help zzz")
        said = session.state.message
        self.assertTrue(said.startswith("no help for :zzz — closest: :") and said.endswith(" — :help lists every command"), said)
        named = said.split("closest: ")[1].split(" — ")[0].split()
        self.assertTrue(named and all(name[1:] in job_tui.COMMANDS for name in named), named)
        # Each named command answers `:help <cmd>`; the next key clears the answer.
        self.typed(session, "help " + named[0])
        self.assertEqual((session.state.screen, session.state.help_topic, session.state.message), (job_tui.HELP_PAGE, named[0][1:], ""))
        # On the help page the answer leaves the page and its origin as they were.
        before = session.state
        self.typed(session, "help zzz")
        self.assertEqual(dataclasses.replace(session.state, message=""), before)

    def test_tab_completes_command_names_on_the_command_line(self):
        import curses
        self.assertEqual(job_tui.key_name(9, curses), "complete")
        session = self.opened()
        self.assertEqual(session.key("complete").screen, job_tui.WORKERS)    # 09R: outside the command line Tab is the next tab
        self.assertEqual(session.key("back-tab").screen, job_tui.LIST)       # and Shift-Tab the previous one
        session.key("command")
        session.key("complete")                                      # nothing typed: every command is named
        self.assertEqual(self.body(session)[-2:], (":help  :jobs  :workers", ":"))
        session.key("text:w")
        self.assertEqual(self.body(session)[-1], ":w")               # the candidates left with the next key
        self.assertNotIn(":help  :jobs  :workers", self.body(session))
        session.key("complete")
        self.assertEqual(self.body(session)[-2:], (":workers — open the workers page", ":workers"))
        session.key("open")
        self.assertEqual((session.state.screen, session.state.message), (job_tui.WORKERS, ""))
        # `:help` takes a command name, completed the same way.
        session.key("command")
        session.key("text:h")
        session.key("complete")
        self.assertEqual(session.state.draft, "help ")
        session.key("complete")
        self.assertEqual(self.body(session)[-2:], (":help  :jobs  :workers", ":help "))
        session.key("text:j")
        session.key("complete")
        self.assertEqual(self.body(session)[-2:], (":jobs — open the Job list", ":help jobs"))
        session.key("open")
        self.assertEqual((session.state.screen, session.state.help_topic), (job_tui.HELP_PAGE, "jobs"))
        # No match, a finished line and an unknown word are answered, never silent; the draft is kept.
        for draft, said in (("x", "no command starts with :x — :help lists every command"),
                            ("help x", "no command starts with :x — :help lists every command"),
                            ("jobs ", "usage: :jobs"), ("help jobs ", "usage: :help [command]"),
                            ("nope x", "unknown command :nope — :help lists every command")):
            self.assertEqual(job_tui.complete(draft), (draft, said))
        # Several matches complete to their common prefix and are named.
        from unittest import mock
        extra = dataclasses.replace(job_tui.COMMANDS["jobs"], name="workflow", usage=":workflow", examples=((":workflow", "x"),))
        with mock.patch.dict(job_tui.COMMANDS, {"workflow": extra}):
            self.assertEqual(job_tui.complete("w"), ("work", ":workers  :workflow"))
            self.assertEqual(job_tui.complete("help w"), ("help work", ":workers  :workflow"))
        # Tab is not a completion in the search or label editors.
        session = self.opened()
        session.key("search")
        session.key("text:j")
        held = session.state
        self.assertEqual(session.key("complete"), held)

    def test_every_key_has_a_help_line_and_every_bar_key_is_listed_for_its_screen(self):
        import re

        def tokens(*tables):
            return {token for table in tables for spec, said in table if said.strip() for token in spec.split()}
        everywhere = tokens(job_tui.EVERYWHERE)
        self.assertEqual(set(job_tui.BINDINGS), set(job_tui.SCREEN_NAMES))
        self.assertEqual(set(job_tui.BINDINGS), {job_tui.LIST, job_tui.DETAIL, job_tui.THREAD, job_tui.WORKERS})
        # Every single-character key the program answers is explained somewhere.
        explained = everywhere | tokens(*job_tui.BINDINGS.values())
        for key in job_tui._NAMED:
            if key.isprintable():
                self.assertIn(key, explained)
        # Every key a bottom bar offers is listed for that bar's screen; a `:word` is a registered command.
        bars = ((job_tui.LIST, job_tui.LIST_KEYS), (job_tui.DETAIL, job_tui.DETAIL_KEYS), (job_tui.DETAIL, job_tui.PANE_KEYS % job_tui.PANE_ON_PHASES),
                (job_tui.DETAIL, job_tui.PANE_KEYS % job_tui.PANE_ELSEWHERE), (job_tui.DETAIL, job_tui.ABSENT_KEYS), (job_tui.WORKERS, job_tui.WORKERS_KEYS),
                (job_tui.THREAD, job_tui.THREAD_KEYS))
        for screen, bar in bars:
            listed = everywhere | tokens(job_tui.BINDINGS[screen])
            for entry in [one.strip() for one in re.split(r"\s{2,}|\|", bar) if one.strip()]:
                key = entry.split()[0]
                with self.subTest(screen=screen, entry=entry):
                    if key.startswith(":") and len(key) > 1:
                        self.assertIn(key[1:], job_tui.COMMANDS)
                    else:
                        self.assertIn(key, listed)
        # The help page's own bar offers only what its page answers.
        for key in ("↑↓", "PgUp/PgDn", "Home/End", "Esc"):
            self.assertIn(key, job_tui.HELP_KEYS)

    def unready(self):
        """Every state in which no Job screen can be painted, by name."""
        loading = self.session(workers_snapshot())
        failed = self.session(OSError("no such file"))
        read(failed)
        vanished = self.opened()
        vanished.state = dataclasses.replace(vanished.state, project="00000000-0000-0000-0000-00000000dead")
        return (("loading", loading, "Loading first snapshot…"), ("first read failed", failed, "no snapshot has been read"),
                ("project gone", vanished, "Project filter unavailable"))

    def test_help_and_the_command_line_work_in_every_state(self):
        """Review r1 item 2: the first snapshot still loading, a failed first
        read and a selected project that disappeared hide nothing: the command
        line, its answers, `:help` and `:help <cmd>` are painted, and Esc
        returns to what was there."""
        for index, (name, _, before) in enumerate(self.unready()):
            for rows, columns in ((24, 100), (8, 60)):
                with self.subTest(state=name, rows=rows, columns=columns):
                    session = self.unready()[index][1]
                    shown = self.text(session, rows, columns)
                    self.assertIn(before, shown)
                    session.key("command")
                    session.key("text:h")
                    self.assertEqual(self.body(session, rows, columns)[-1], ":h")
                    session.key("complete")
                    self.assertEqual(self.body(session, rows, columns)[-2:], (":help [command] — list every command, or explain one", ":help "))
                    session.key("open")
                    lines = self.body(session, rows, columns)
                    self.assertEqual((lines[0], words(lines), lines[-1]), ("[J Jobs][W Workers][? Help]", "commands and keys", job_tui.HELP_KEYS))
                    self.assertIn("  :workers          open the workers page", self.body(session, 40, columns))
                    self.body(session, rows, columns)
                    session.key("end")                              # the keys and the paint agree here too
                    self.assertEqual(self.body(session, rows, columns)[-2], job_tui._help_lines(session.state, columns)[-1])
                    self.typed(session, "help workers")
                    self.assertEqual(words(self.body(session, rows, columns)), ":workers")
                    self.assertIn("Usage: :workers", self.body(session, 40, columns))
                    session.key("back")
                    self.assertEqual(self.text(session, rows, columns), shown)
                    self.typed(session, "nope")
                    self.assertEqual(self.body(session, rows, columns)[-1], "unknown command :nope — :help lists every command")
                    self.assertIn(before, self.text(session, rows, columns))
                    session.key("help")                             # 09R: `?` opens the Help tab, its legend at the end
                    self.assertEqual(session.state.screen, job_tui.HELP_PAGE)
                    self.assertIn("marks the selected row", " ".join(job_tui._help_lines(session.state, columns)))
        # A page opened while loading stays through the first reading, and Esc opens the list it found.
        session = self.typed(self.session(workers_snapshot()), "help")
        self.assertTrue(self.body(session)[2].startswith("not read yet"))
        read(session)
        self.assertEqual(self.body(session)[:3], ("[J Jobs][W Workers][? Help]", justified("", "commands and keys", 100), ""))
        session.key("back")
        self.assertIn("running-job", self.selected_line(session))

    def test_help_works_on_a_terminal_below_the_minimum_size(self):
        for rows, columns in ((8, 59), (7, 100), (8, 40), (5, 24), (2, 30), (1, 30)):
            with self.subTest(rows=rows, columns=columns):
                session = self.opened()
                self.assertEqual(self.body(session, rows, columns)[0], job_tui._cut("terminal too small: needs 60x8", columns))
                session.key("command")
                session.key("text:help")
                self.assertEqual(self.body(session, rows, columns)[-1], ":help")
                session.key("open")
                whole = job_tui._help_lines(session.state, columns)
                self.assertTrue(all(job_tui.cells(line) <= columns for line in whole), whole)
                seen = []
                for _ in range(len(whole) + 1):
                    lines = self.body(session, rows, columns)
                    self.assertEqual(len(lines), rows)
                    seen.extend(line for line in lines if line not in seen)
                    session.key("down")
                if rows > 1:
                    self.assertEqual([line for line in whole if line not in seen], [])
                session.key("back")
                self.assertIn("terminal too small"[:columns], self.body(session, rows, columns)[0])

    def test_the_documented_limits_below_the_minimum_size_are_exact(self):
        """Review r2: JOB-VIEWER.md states how much room the pointer and the
        help page need; each stated bound holds, and one row less does not."""
        def whole(rows, columns, text, key):
            session = self.opened()
            session.key("command")
            session.key("text:" + text)
            session.key(key)
            lines = self.body(session, rows, columns)
            return job_tui.EVERY_COMMAND in " ".join(" ".join(lines[:-1] if key == "complete" else lines).split())
        for text in ("nope", "help zz", "\u754c" * 20, "x" * 900):
            for columns, needed in [(60, 1), (25, 1)] + [(one, 3) for one in range(15, 25)] + [(one, 4) for one in range(11, 15)] + [(9, 5), (10, 5)]:
                with self.subTest(text=text[:8], columns=columns):
                    tabbed = max(needed, 2)
                    self.assertTrue(all(whole(rows, columns, text, "open") for rows in range(needed, 8)))
                    self.assertTrue(all(whole(rows, columns, text, "complete") for rows in range(tabbed, 8)))
                    self.assertFalse(needed > 1 and whole(needed - 1, columns, text, "open"))
                    self.assertFalse(whole(tabbed - 1, columns, text, "complete"))
            self.assertFalse(whole(7, 8, text, "open"))
        self.assertEqual(self.body(self.typed(self.opened(), "nope"), 2, 20), ("terminal too small:…", ":help lists every"))
        session = self.typed(self.opened(), "help")
        self.assertEqual(self.body(session, 1, 30), (job_tui._cut(job_tui.HELP_KEYS, 30),))
        self.assertEqual(self.body(session, 2, 30)[0], job_tui._help_lines(session.state, 30)[0])
        pages = [dataclasses.replace(session.state, help_from=screen, help_topic=topic)
                 for screen in job_tui.BINDINGS for topic in ("", *job_tui.COMMANDS)]
        for columns, fits in ((8, True), (7, False)):
            self.assertEqual(all(job_tui.cells(line) <= columns for page in pages for line in job_tui._help_lines(page, columns)), fits)
        # Enlarged again, the answer and the page are whole.
        self.assertEqual(self.body(session, 24, 100)[:2], ("[J Jobs][W Workers][? Help]", justified("", "commands and keys", 100)))

    def test_the_details_note_holds_for_a_parked_job_with_and_without_a_run(self):
        """Review r2: PARKED also names an open Job whose Run was cancelled,
        and that Run's phases stay navigable; only a Job WITHOUT A RUN has
        none, and that is what the help page says."""
        from baton_v12.job_manager import work_views
        run = settled_run("cancelled-run")
        run["stages"].append(dict(copy.deepcopy(run["stages"][0]), stage_id="cancelled-run/review", kind="review"))
        for stage in run["stages"]:
            stage["work_id"] = "work:with-run"
        doc = document(run)
        job = dict(authority_uuid="authority", team_uuid=None, status="open", phase="parked", job_id=None, requirements="line\n" * 40)
        doc["works"] = [dict(job, work_id="work:with-run", display_id="0AA", display_name="with a Run", job_id="cancelled-run"),
                        dict(job, work_id="work:without", display_id="0BB", display_name="without a Run")]
        doc["work_read"] = dict(schema=work_views.SCHEMA, state="available", observed_at=NOW)
        session = self.opened(doc)
        details = {}
        for display in ("0AA", "0BB"):
            session.key("home")
            while not self.selected_line(session).startswith("> " + display):
                before = session.state.job_id
                session.key("down")
                self.assertNotEqual(session.state.job_id, before, display)
            self.assertIn("PARKED", self.selected_line(session))
            session.key("open")
            self.body(session, 10, 100)
            stages = []
            for key in ("home", "end"):
                session.key(key)
                stages.append(session.state.stage_id)
            details[display] = (stages, session.state.pane_at)
            page = " ".join(" ".join(self.body(self.typed(session, "help"), 80, 100)).split())
            self.assertIn("select the previous or next phase", page)
            self.assertIn(job_tui.NO_RUN_NOTE, page)
            self.assertNotIn("parked Job", page)
            session.key("back")
            session.key("back")
        self.assertEqual(details["0AA"][0], ["cancelled-run/implementation", "cancelled-run/review"])
        self.assertEqual(details["0BB"][0], [None, None])
        self.assertGreater(details["0BB"][1], (0, 0))                # End scrolled its lines

    def test_answers_are_laid_out_by_display_cells_and_never_lose_their_pointer(self):
        """Review r1 items 3 and 4: wide characters in the echoed word took
        two cells each and pushed `:help` off the screen. The echo is what is
        shortened; the closest commands and the pointer stay."""
        wide, pointer = "\u754c", ":help lists every command"

        def plain(lines):
            return " ".join(" ".join(lines).split())
        for rows, columns in ((8, 60), (8, 59), (8, 40), (8, 30), (12, 80), (24, 100)):
            for echo in ("x", wide * 12, wide * 20, wide * 400, "e\u0301" * 90, "x" * 900, "workers" + wide * 12):
                for text, fixed in ((echo, ()), ("help " + echo, (" — closest: :",))):
                    for tabbed in (False, True):
                        with self.subTest(rows=rows, columns=columns, text=text[:24], length=len(text), tabbed=tabbed):
                            session = self.opened()
                            session.key("command")
                            session.key("text:" + text)
                            if tabbed:
                                session.key("complete")
                            else:
                                session.key("open")
                            lines = self.body(session, rows, columns)
                            self.assertEqual(len(lines), rows)
                            bottom = session.state.message.lines(rows - 1, columns)
                            shown = lines[-len(bottom) - 1:-1] if tabbed else lines[-len(bottom):]
                            self.assertEqual(list(shown), bottom)
                            # The terminal's own cut by cells takes nothing from the answer.
                            for line in bottom:
                                self.assertEqual(job_tui.fit_cells(line, columns), line)
                            self.assertTrue(any(pointer in line for line in bottom), bottom)
                            if not tabbed:
                                for words in fixed:
                                    self.assertIn(words, plain(bottom))
                            if len(text) < 30 and columns >= 59:
                                self.assertNotIn("…", plain(bottom))       # a word that fits is echoed whole
                                self.assertIn(text.split()[-1], plain(bottom).replace(" ", ""))
        # The two shapes the review rendered, exactly.
        session = self.typed(self.opened(), "help workers" + wide * 12)
        self.assertEqual(self.body(session, 8, 60)[-2:], ("no help for :workers" + wide * 12 + " — closest:", "  :workers — :help lists every command"))
        session = self.typed(self.opened(), wide * 20)
        self.assertEqual(self.body(session, 8, 60)[-2:], ("unknown command :" + wide * 20 + " —", "  :help lists every command"))
        # A screen too small for the sentence gives up the sentence, not the pointer.
        self.assertEqual(session.state.message.lines(2, 20), [":help lists every", "  command"])
        self.assertEqual(session.state.message.lines(1, 30), [pointer])
        # On a terminal below the minimum the answer is painted all the same.
        self.assertEqual(self.body(session, 5, 40)[-3:], ("unknown command", "  :" + wide * 18, "  " + wide * 2 + " — :help lists every command"))
        # A command line of wide characters is cut by cells, and says it is.
        session.key("command")
        session.key("text:" + wide * 40)
        self.assertEqual(self.body(session, 8, 60)[-1], ":" + wide * 29 + "…")

    def test_the_key_tables_say_what_each_key_does_on_each_screen(self):
        """Review r1 concern: `p` is the previous hit on the Job list alone.
        Every single-character key acts exactly on the screens whose table (or
        `EVERYWHERE`) lists it, with a search committed and without."""
        doc = document(*[running_job("job-%d" % index) for index in range(5)])
        doc["works"] = [dict(authority_uuid="authority", work_id="work:%d" % index, display_id="00%d" % index, display_name="hit %d" % index) for index in range(5)]
        doc["work_read"], doc["admission_control"] = (workers_snapshot()[part] for part in ("work_read", "admission_control"))
        for index, job in enumerate(doc["jobs"]):
            job["stages"][0]["work_id"] = "work:%d" % index
        opening = {job_tui.LIST: (), job_tui.DETAIL: ("open",), job_tui.THREAD: ("open", "inbox"), job_tui.WORKERS: (":workers",)}

        def at(screen, query):
            session = self.session(copy.deepcopy(doc))
            session.thread_source = lambda job: dict(job_id=job, thread_id="main-" + job, requests=[], rulings=[], entries=[
                dict(message_id="one", author="owner", recorded_at=NOW, kind="main.note", phase=None, body="line\n" * 40)])
            read(session)
            session.key("down")
            session.key("down")
            session.state = dataclasses.replace(session.state, query=query)
            for key in opening[screen]:
                self.typed(session, key[1:]) if key.startswith(":") else session.key(key)
            self.settled(session)
            self.assertEqual(session.state.screen, screen)
            self.body(session, 8, 60)
            return session
        hit = at(job_tui.LIST, "hit")
        self.assertEqual((hit.key("filter").job_id, hit.state.project), ("job-1", None))       # p: the previous hit
        self.assertEqual((hit.key("next").job_id, hit.state.project), ("job-2", None))
        self.assertEqual(at(job_tui.LIST, "").key("filter").project, "unassigned")              # p: the next project
        self.assertEqual(at(job_tui.LIST, "hit").key("project-filter").project, "unassigned")   # P, search or not
        for screen in (job_tui.DETAIL, job_tui.THREAD, job_tui.WORKERS):
            for query in ("", "hit"):
                for key in ("filter", "project-filter"):
                    self.assertEqual(at(screen, query).key(key).project, "unassigned", (screen, query, key))
            self.assertIn(("p", "show the next project, as P does"), job_tui.BINDINGS[screen])
            page = "\n".join(self.body(self.typed(at(screen, "hit"), "help"), 60, 160))
            self.assertNotIn("hit", page.replace("hit 2", ""), screen)                          # no search wording off the list
        self.assertIn(("p", "go to the previous hit while a search is committed; otherwise show the next project, as P does"),
                      job_tui.BINDINGS[job_tui.LIST])
        self.assertFalse(any("p" in spec.split() for spec, _ in job_tui.EVERYWHERE))
        # `P` and `a` as every screen's table says them.
        for screen in opening:
            moved = at(screen, "")
            moved.key("project-filter")
            self.assertEqual(moved.state.screen, screen if "job-2" in moved.view.ids() else job_tui.LIST)
            self.assertEqual((lambda state: (state.screen, state.archive))(at(screen, "").key("archive-filter")), (job_tui.LIST, "archived"))
        # Listed keys act; a key no table lists for the screen changes nothing.
        everywhere = {token for spec, _ in job_tui.EVERYWHERE for token in spec.split()}
        for screen, table in job_tui.BINDINGS.items():
            listed = everywhere | {token for spec, _ in table for token in spec.split()}
            for character, name in job_tui._NAMED.items():
                if not character.isprintable():
                    continue
                if (screen, character) in ((job_tui.LIST, "J"), (job_tui.WORKERS, "W")):
                    continue                                    # 09R: a tab's key on its own tab has nowhere to go
                acted = False
                # 09R: on Details, also from its focused pane (Enter), with a committed pane search, and on Messages.
                firsts = ((), ("home",), ("end",)) + ((("open",), ("open", "search", "text:e", "open"), ("tab-2",))
                                                      if screen == job_tui.DETAIL else ())
                for query in ("", "hit"):
                    for first in firsts:
                        session = at(screen, query)
                        for one in first:
                            session.key(one)
                            self.body(session, 8, 60)
                        held, reads = session.state, self.fed.reads
                        session.key(name)
                        acted = acted or session.state != held or self.settled(session).state != held or self.fed.reads != reads
                with self.subTest(screen=screen, key=character):
                    if character in listed:
                        self.assertTrue(acted)
                    else:
                        self.assertFalse(acted)

    def test_help_reads_nothing_and_changes_no_filter_or_selection(self):
        session = self.opened()
        session.key("down")
        reads = self.fed.reads
        kept = ("project", "archive", "job_id", "job_at", "stage_id", "query", "labels", "quit")
        before = [getattr(session.state, field) for field in kept]
        for text in ("help", "help workers", "help nope", "nope", "help help"):
            self.typed(session, text)
            for key in ("down", "pgdn", "end", "home", "up"):
                session.key(key)
        session.key("back")
        self.assertEqual(session.state.screen, job_tui.LIST)
        self.assertEqual([getattr(session.state, field) for field in kept], before)
        self.assertEqual(self.fed.reads, reads)
        self.assertIsNone(session._reader)


class WorkersPage(Case):
    """03T: the read-only workers page over the same published snapshot."""

    def shown(self, doc=None, rows=24, columns=120):
        session = self.session(doc if doc is not None else workers_snapshot())
        read(session)
        session.key("command")
        for character in "workers":
            session.key("text:" + character)
        session.key("open")
        return session, self.painted(session, rows, columns)

    def test_the_page_and_the_list_header_carry_the_per_role_breakdown(self):
        session, painted = self.shown(columns=240)
        roles = "Roles: implementers 1/3 busy · reviewers 0/1 busy · design 0/1 busy"
        self.assertEqual(painted.lines[0], "[J Jobs][W Workers][? Help]")
        self.assertEqual(words(painted.lines), "Workers 5 · busy 1 · idle 3 · held 0 · unavailable 1 · bound 1 · draining 1")
        self.assertEqual(painted.lines[2], roles)
        session.key("back")
        listed = self.painted(session, 24, 240)
        self.assertEqual(sum(line.startswith("Workers ") for line in listed.lines), 1)
        self.assertIn(roles, listed.lines)

    def test_per_role_counts_are_not_clipped_at_practical_widths(self):
        roles = "Roles: implementers 1/3 busy · reviewers 0/1 busy · design 0/1 busy"
        for columns in (80, 100, 120):
            session, painted = self.shown(columns=columns)
            self.assertIn(roles, painted.lines, columns)
            session.key("back")
            self.assertIn(roles, self.painted(session, 24, columns).lines, columns)

    def test_each_worker_shows_id_role_provider_profile_state_and_binding(self):
        _session, painted = self.shown()
        text = "\n".join(painted.lines)
        self.assertIn("impl-a   implementer   busy for 10m00s", text)
        self.assertIn("provider claude · profile reference · baton.impl-a", text)
        self.assertIn("Job 03T · Run running-job · stage implementation", text)
        self.assertIn("impl-b   implementer   idle for 1h00m", text)
        self.assertIn("provider codex · profile reference · baton.impl-b", text)
        self.assertIn("rev-a   reviewer   idle for 2h00m · draining", text)
        self.assertIn("bound to Job 03U · Run queued-job · role review", text)
        self.assertNotIn("Job queued-job", text)
        self.assertIn("des-a   design   idle for 2h00m", text)
        self.assertIn("impl-c   implementer   unavailable for an unknown time", text)
        self.assertEqual(painted.lines[-1], job_tui.WORKERS_KEYS)

    def test_time_in_state_is_measured_between_recorded_instants_only(self):
        from tools import job_observation
        doc = workers_snapshot()
        rows = {row["worker_id"]: row for row in job_observation.worker_rows(doc)}
        self.assertEqual(rows["impl-a"]["seconds"], 600.0)       # running_since, busy
        self.assertEqual(rows["impl-a"]["basis"], "running")
        self.assertEqual(rows["impl-b"]["seconds"], 3600.0)      # last_released_at, idle
        self.assertEqual(rows["rev-a"]["seconds"], 7200.0)       # pool activated_at, never released
        self.assertIsNone(rows["impl-c"]["seconds"])             # unavailable: no recorded instant
        held = next(one for one in doc["admission_control"]["workers"] if one["worker_id"] == "rev-a")
        held["pool"]["activated_at"] = None
        self.assertIsNone(next(row for row in job_observation.worker_rows(doc)
                               if row["worker_id"] == "rev-a")["seconds"])

    def test_busy_without_a_recorded_running_instant_is_unknown_not_reservation(self):
        from tools import job_observation
        doc = workers_snapshot()
        doc["admission_control"]["workers"][0]["allocations"][0]["running_since"] = None
        row = next(one for one in job_observation.worker_rows(doc) if one["worker_id"] == "impl-a")
        self.assertIsNone(row["seconds"])
        _session, painted = self.shown(doc)
        self.assertIn("impl-a   implementer   busy for an unknown time", "\n".join(painted.lines))

    def test_held_time_starts_at_its_own_recorded_transition(self):
        from tools import job_observation
        doc = workers_snapshot()
        runtime = doc["jobs"][0]["stages"][0]["runtime"]
        # Never started: the reservation is the recorded instant it became held.
        runtime.clear()
        runtime["execution_runtime"] = "not-started"
        row = next(one for one in job_observation.worker_rows(doc) if one["worker_id"] == "impl-a")
        self.assertEqual((row["state"], row["basis"], row["seconds"]), ("held", "reservation", 720.0))
        _session, painted = self.shown(doc)
        self.assertIn("impl-a   implementer   held · since reservation 12m00s", "\n".join(painted.lines))
        # Ran, then stopped while still allocated: held from the recorded stop,
        # so the busy stretch before it is not counted as held.
        runtime["execution_runtime"] = "quiescent"
        doc["admission_control"]["workers"][0]["allocations"][0].update(
            execution_runtime_since="2026-11-26T11:55:00.000Z", running_since=None)
        row = next(one for one in job_observation.worker_rows(doc) if one["worker_id"] == "impl-a")
        self.assertEqual((row["state"], row["basis"], row["seconds"]), ("held", "runtime", 300.0))
        _session, painted = self.shown(doc)
        self.assertIn("impl-a   implementer   held for 5m00s", "\n".join(painted.lines))

    def test_scrolling_moves_through_the_rows_and_stops_at_the_edges(self):
        session, painted = self.shown(rows=8)
        first = painted.lines[5]
        session.key("down")
        moved = self.painted(session, 8, 120)
        self.assertNotEqual(moved.lines[5], first)
        session.key("home")
        self.assertEqual(self.painted(session, 8, 120).lines[5], first)
        session.key("up")
        self.assertEqual(self.painted(session, 8, 120).lines[5], first)
        session.key("end")
        ended = self.painted(session, 8, 120)
        session.key("down")
        self.assertEqual(self.painted(session, 8, 120).lines, ended.lines)

    def test_a_snapshot_without_pool_facts_renders_as_before_without_roles(self):
        doc = workers_snapshot()
        for worker in doc["admission_control"]["workers"]:
            worker.pop("pool")
            worker.pop("last_released_at")
        session, painted = self.shown(doc, columns=240)
        self.assertEqual(painted.lines[0], "[J Jobs][W Workers][? Help]")
        self.assertEqual(words(painted.lines), "Workers 5 · busy 1 · idle 3 · held 0 · unavailable 1 · bound 1 · draining 1")
        self.assertFalse(any(line.startswith("Roles:") for line in painted.lines))
        text = "\n".join(painted.lines)
        self.assertIn("impl-a   role unknown   busy for 10m00s", text)
        self.assertIn("no pool facts in this snapshot", text)
        session.key("back")
        listed = self.painted(session, 24, 240)
        line = next(line for line in listed.lines if line.startswith("Workers "))
        self.assertEqual(line, "Workers 5 · busy 1 · idle 3 · held 0 · unavailable 1 · bound 1 · draining 1")

    def test_absent_and_unavailable_admission_control_are_said_not_invented(self):
        doc = document(queued_job("visible-job"))
        _session, painted = self.shown(doc)
        self.assertEqual(painted.lines[0], "[J Jobs][W Workers][? Help]")
        self.assertIn("This snapshot publishes no worker state (no admission control).", painted.lines)
        doc = document(queued_job("visible-job"))
        doc["admission_control"] = dict(unavailable="simulated read failure")
        _session, painted = self.shown(doc)
        self.assertIn("Worker state unavailable: simulated read failure", painted.lines)

    def test_the_page_is_read_only_refresh_follows_the_snapshot(self):
        session, painted = self.shown()
        reads = self.fed.reads
        for key in ("down", "up", "pgdn", "pgup", "home", "end", "open", "inbox"):
            session.key(key)
            self.painted(session)
        self.assertEqual(self.fed.reads, reads)
        self.assertEqual(session.state.screen, job_tui.WORKERS)
        changed = workers_snapshot()
        changed["admission_control"]["workers"][0]["allocations"] = []
        changed["jobs"][0]["stages"][0]["runtime"]["execution_runtime"] = "quiescent"
        self.fed.next = changed
        read(session)
        text = "\n".join(self.painted(session, 24, 120).lines)
        self.assertIn("impl-a   implementer   idle", text)

    def test_job_list_semantics_are_unchanged_by_the_snapshot_fields(self):
        doc = workers_snapshot()
        plain = copy.deepcopy(doc)
        for worker in plain["admission_control"]["workers"]:
            worker.pop("pool")
            worker.pop("last_released_at")
        session = self.session(doc)
        read(session)
        other = self.session(plain)
        read(other)
        mine = self.painted(session, 24, 240)
        theirs = self.painted(other, 24, 240)
        # The Roles line is the only addition; blank padding absorbs it.
        self.assertEqual([line for line in mine.lines if line and not line.startswith(("Workers ", "Roles: "))],
                         [line for line in theirs.lines if line and not line.startswith("Workers ")])


def refused_recovery(number, why=None):
    """05S: one `temp_space_unstarted` row, as `temp_space_ledger.unstarted` answers it."""
    attempt = "judgment-" + ("%02d" % number) * 32
    if why is not None:
        return {"attempt_id": attempt, "bytes": 268435456, "released": False, "reason": None, "why": why}
    return {"attempt_id": attempt, "bytes": 268435456, "released": False, "reason": None,
            "why": "no retained judgment dispatch that could be identified composes this attempt, and 1 could not be identified, so "
                   "whether one of them is its own is unknown; each is listed with its own cause and is attributed to no attempt",
            "unattributed": [{"place": "/var/lib/baton/state/result-judgments/%s/subject.json" % (("%x" % number) * 64),
                              "cause": "PermissionError: [Errno 13] Permission denied (cause %d)" % number}]}


class TempSpaceNotices(Case):
    """05S round 3 (S3; review r2): the temp-space notices in the TUI take a
    BOUNDED area, never the Job list's, and no cause is cut into ambiguity."""

    def listing(self, refusals, *jobs, remainders=()):
        doc = document(*(jobs or (queued_job("job-queued"),)))
        doc["temp_space_unstarted"] = list(refusals)
        if remainders:
            doc["temp_space_remainders"] = list(remainders)
        session = self.session(doc)
        read(session)
        return session, doc

    def test_nine_refusals_at_100_by_12_leave_the_queued_job_in_sight(self):
        """THE REVIEWED REPRODUCTION: nine refused recoveries and one queued
        Job in a 100x12 terminal. Before this round each refusal took one head
        line, cut at the 100th column in the middle of its sentence, and the
        nine of them pushed the Job list off the screen."""
        refusals = [refused_recovery(number) for number in range(1, 10)]
        session, doc = self.listing(refusals)
        painted = self.painted(session, 12, 100)
        self.assertEqual(len(painted.lines), 12)
        self.assertTrue(all(len(line) <= 100 for line in painted.lines), painted.lines)
        # THE JOB LIST IS THERE: its titles, its rule, and the queued Job, selected.
        row = self.selected_line(session, 12, 100)
        self.assertIn("job-queued", row)
        self.assertIn("QUEUED", row.upper())
        # THE AREA IS BOUNDED, and says what it holds back and where it is whole.
        area = [line for line in painted.lines if line.startswith(("Temp space", "  judgment-"))]
        self.assertEqual(len(area), job_tui.TEMP_NOTICE_ROWS)
        self.assertEqual(area[0], "Temp space NOT settled (whole text :workers): 9 refused recoveries · 2 of 9 shown")
        # A BRIEF LEADS WITH ITS ATTEMPT AND ITS CAUSE, and a cut one ends in the ellipsis.
        for line, held in zip(area[1:], refusals):
            self.assertEqual(line, "  judgment-" + held["attempt_id"][9:21] + "… held; refused: no retained judgment dispatch "
                                   "that could be identified comp…")
            self.assertEqual(len(line), 100)
            self.assertTrue(line.endswith("…"), line)
        # No notice is the old cut sentence, which said nothing of its cause.
        self.assertFalse([line for line in painted.lines if "is not recorded as started" in line], painted.lines)

    def test_every_notice_is_whole_on_the_workers_page(self):
        """What the list holds back is printed WHOLE one command away: every
        refusal's complete line -- its attempt, its cause to the last word,
        that it is not released and that no command exists -- wrapped, never
        cut, on a page that scrolls."""
        refusals = [refused_recovery(number) for number in range(1, 10)]
        remainder = {"attempt_id": "attempt-" + "c" * 64, "retained": 8192, "why": "a mount was in the way",
                     "scratch": "/var/lib/baton/storage/attempt-" + "c" * 64 + "/scratch"}
        session, doc = self.listing(refusals, remainders=[remainder])
        session.key("command")
        for character in "workers":
            session.key("text:" + character)
        session.key("open")
        painted = self.painted(session, 400, 100)
        self.assertTrue(all(len(line) <= 100 for line in painted.lines), painted.lines)
        squeezed = "".join("".join(painted.lines).split())
        whole = job_observation.temp_space_unattached_lines(doc) + job_observation.temp_space_unstarted_lines(doc)
        self.assertEqual(len(whole), 10)
        for line in whole:
            self.assertIn("".join(line.split()), squeezed)
        self.assertIn("Temp space NOT settled: 10 notices", painted.lines)
        self.assertFalse([line for line in painted.lines if line.endswith("…")], "nothing on this page is cut")
        # At 12 rows the page scrolls to the last of them.
        for _ in range(200):
            session.key("down")
        self.assertIn("".join(whole[-1].split())[-60:], "".join("".join(self.painted(session, 12, 100).lines).split()))

    def test_notices_that_fit_are_printed_whole_and_a_terminal_with_no_row_to_spare_says_so_in_its_head(self):
        short = {"attempt_id": "analysis-7", "bytes": 4096, "released": True, "reason": "its Job was cancelled", "why": "the gate is held"}
        session, doc = self.listing([short])
        whole, = job_observation.temp_space_unstarted_lines(doc)
        self.assertIn("its ending is not complete", whole)
        # WIDE ENOUGH: the complete line, exactly as `job status` prints it.
        wide = self.painted(session, 12, len(whole))
        self.assertIn(whole, wide.lines)
        # NOT WIDE ENOUGH: the bounded form, which says the closure the ledger records.
        narrow = self.painted(session, 12, 100)
        self.assertIn("Temp space NOT settled (whole text :workers): 1 refused recovery · 1 of 1 shown", narrow.lines)
        self.assertIn("  analysis-7 released, ending owed; refused: the gate is held", narrow.lines)
        # THE SMALLEST TERMINAL THE TUI PAINTS (60x8): the area shrinks, the list keeps its rows.
        small = self.painted(session, 8, 100)
        self.assertIn("job-queued", self.selected_line(session, 8, 100))
        self.assertEqual(len([line for line in small.lines if line.startswith(("Temp space", "  analysis-7"))]), 1)   # 09Q: one row less beneath the two-row header
        # NO ROW TO SPARE beside one row of the list: no area, and a head line carries the marker.
        self.assertEqual(job_tui._temp_space_area(doc, 100, 0), ([], " · temp space NOT settled: 1 (:workers)"))
        self.assertEqual(len(job_tui._temp_space_area(doc, 100, 1)[0]), 1)
        # NOTHING HELD: nothing is said.
        calm, _doc = self.listing([])
        self.assertFalse([line for line in self.painted(calm, 12, 100).lines if "emp space" in line])


    def test_at_60_by_8_with_work_status_a_label_filter_and_a_search_the_marker_its_count_and_its_page_survive(self):
        """05S round 4 (review r3, concern): THE SMALLEST SUPPORTED TERMINAL,
        WITH EVERYTHING ON. 60x8, the Work read published (the title counts
        Jobs without a Run, the filter line says Work status), a label filter
        and a search committed, nine refused recoveries and a remainder.
        Before this round the marker was appended to the full title and cut
        away entirely, `:workers` with it.

        No row is to spare, so ONE HEAD LINE CARRIES THE MARKER WHOLE -- how
        many notices and the page that prints them -- and it is the
        operator's own search text that gives way, with an ellipsis. The
        title keeps every count, the label filter is whole, and the selected
        Job is still on the screen. While the search is being typed the label
        line gives way instead; with neither, the project filter line does."""
        from unittest import mock
        from baton_v12.job_manager import project_views, work_views
        refusals = [refused_recovery(number) for number in range(1, 10)]
        remainder = {"attempt_id": "attempt-" + "c" * 64, "retained": 8192, "why": "a mount was in the way",
                     "scratch": "/var/lib/baton/storage/attempt-" + "c" * 64 + "/scratch"}
        work = dict(authority_uuid="authority", work_id="W2", display_name="job-queued needle task", phase="parked", status="open",
                    gate="owner hold", labels=["focus"], project_binding=dict(schema=project_views.SCHEMA, state="unassigned", project_id=None))
        doc = dict(document(), works=[work], work_read=dict(schema=work_views.SCHEMA, state="available", observed_at=NOW),
                   temp_space_unstarted=refusals, temp_space_remainders=[remainder])
        session = self.session(doc)
        self.addCleanup(session.close)
        read(session)
        marker = " · temp space NOT settled: 10 (:workers)"
        # 09Q: the counts have header row 2 to themselves, whole at 60 columns.
        title = ("[J Jobs][W Workers][? Help]", justified("", "1 Job · 0 need a decision · 1 without a Run", 60))
        plain = self.painted(session, 8, 60)
        self.assertEqual(plain.lines[:2], title)
        for field, text in (("labels", "+focus"), ("search", "needle in a long search text that does not fit")):
            session.key(field)
            session.key("text:" + text)
            session.key("open")
        self.assertEqual((session.state.labels, session.state.query), ("+focus", "needle in a long search text that does not fit"))
        painted = self.painted(session, 8, 60)
        self.assertEqual(len(painted.lines), 8)
        self.assertTrue(all(len(line) <= 60 for line in painted.lines), painted.lines)
        # THE TITLE KEEPS ITS COUNTS; the label filter is whole.
        self.assertEqual(painted.lines[:2], title)
        self.assertIn("Labels: +focus (L edit)", painted.lines)
        self.assertTrue([line for line in painted.lines if "Work status" in line or "Jobs: visible" in line], painted.lines)
        # THE MARKER, WHOLE, on the search line, whose own text gave way.
        carrying, = [line for line in painted.lines if "NOT settled" in line]
        self.assertTrue(carrying.endswith(marker), carrying)
        self.assertEqual(carrying, "Search: needle in a…" + marker)
        self.assertEqual(len(carrying), 60)
        # THE LIST IS THERE: the selected Job's row.
        self.assertIsNotNone(painted.selected, painted.lines)
        self.assertIn("job-queued", painted.lines[painted.selected])
        self.assertTrue(painted.lines[painted.selected].endswith("PARKED"), painted.lines)
        # WHILE THE SEARCH IS TYPED the draft stays readable: the label line gives way.
        session.key("search")
        typing = self.painted(session, 8, 60)
        carrying, = [line for line in typing.lines if "NOT settled" in line]
        self.assertEqual(carrying, "Labels: +focus (L e…" + marker)
        self.assertTrue([line for line in typing.lines if line.startswith("Search: needle in a long search text")], typing.lines)
        session.key("cancel")
        # NEITHER FILTER NOR SEARCH, and still no row (SIMULATED: no room): the project filter line gives way.
        bare = self.session(doc)
        self.addCleanup(bare.close)
        read(bare)
        with mock.patch.object(job_tui, "_temp_space_area", lambda document, columns, room: ([], marker)):
            folded = self.painted(bare, 8, 60)
        self.assertEqual(folded.lines[:2], title)
        carrying, = [line for line in folded.lines if "NOT settled" in line]
        self.assertTrue(carrying.endswith("…" + marker) and len(carrying) == 60, carrying)
        self.assertNotIn(carrying, folded.lines[:2])
        # A ROW TO SPARE AT 60 COLUMNS: the summary is the longest wording that
        # fits WHOLE -- every count, and the page -- never a cut one.
        area = [line for line in self.painted(bare, 8, 60).lines if line.startswith("Temp")]
        # 09Q: the two-row header leaves the summary its row and no notice beneath it: 0 of 10 shown.
        self.assertEqual(area[:1], ["Temp NOT settled (:workers): 9 refused, 1 remainder; 0/10"])
        for refused, left, shown, total, columns, said in (
                (9, 0, 2, 9, 100, "Temp space NOT settled (whole text :workers): 9 refused recoveries · 2 of 9 shown"),
                (9, 2, 2, 11, 80, "Temp space NOT settled (:workers): 9 refused, 2 remainders; 2 of 11 shown"),
                (9, 0, 2, 9, 60, "Temp space NOT settled (:workers): 9 refused; 2 of 9 shown"),
                (9, 2, 1, 11, 60, "Temp NOT settled (:workers): 9 refused, 2 remainders; 1/11"),
                (99, 99, 1, 198, 60, "Temp NOT settled (:workers): 198 notices"),
                (99999, 99999, 2, 199998, 60, "Temp NOT settled (:workers): 199998 notices")):
            line = job_tui._temp_space_summary(refused, left, shown, total, columns)
            self.assertLessEqual(len(line), columns)
            self.assertFalse(line.endswith("…"), line)
            self.assertIn(":workers", line)
            self.assertEqual(line, said)


class MainThreadInbox(Case):
    def thread(self, job='job-a', entries=None):
        return dict(job_id=job, thread_id='main-' + job, entries=entries or [], requests=[], rulings=[])

    def entry(self, identity, body, **kw):
        return dict(message_id=identity, author='owner', recorded_at=NOW, kind='main.note', body=body, phase=None, **kw)

    def open_inbox(self, thread=None):
        session = self.session(document(queued_job('job-a'), queued_job('job-b')))
        calls = []
        self.fed.read_thread = lambda job: calls.append(job) or copy.deepcopy(thread or self.thread(job))
        session.thread_source = self.fed.read_thread
        read(session)
        self.assertEqual(calls, [])
        session.key('open')
        session.key('inbox')
        session._reader.join(5)
        self.assertTrue(session.poll())
        self.assertEqual(calls, ['job-a'])
        return session, calls

    def test_empty_thread_navigation_and_file_source_unavailable(self):
        session, calls = self.open_inbox()
        self.assertIn('No messages in main thread.', self.text(session))
        self.assertIn('Read only; no acknowledgement.', self.text(session))
        self.assertEqual(job_tui.key_name(ord('i')), 'inbox')
        session.key('back')
        self.assertEqual(session.state.screen, job_tui.DETAIL)
        session.key('back')
        session.key('inbox')
        self.assertEqual(session.state.screen, job_tui.LIST)
        session.thread_source = None
        session.key('open')
        session.key('inbox')
        session._reader.join(5)
        self.assertTrue(session.poll())
        self.assertIn('no thread reader', self.text(session))
        self.assertNotIn('No messages', self.text(session))

    def test_full_structured_body_and_long_text_reachable_at_narrow_width(self):
        body = 'first paragraph\n\n' + ('Long body words ' * 100) + '\nLAST BODY LINE'
        thread = self.thread(entries=[self.entry('message-one', dict(body=body, evidence=[{'reference': 'path', 'note': 'complete evidence'}], continuation='continue here'))])
        session, calls = self.open_inbox(thread)
        lines = job_tui._thread_lines(session.view, 60)
        self.assertIn('', lines)
        self.assertTrue(all(len(line) <= 60 for line in lines))
        self.assertEqual(''.join(lines).count('Long body words'), 100)
        visited = []
        for _ in range(len(lines)):
            painted = session.frame(8, 60)
            self.assertEqual(len(painted.lines), 8)
            self.assertTrue(all(len(line) <= 60 for line in painted.lines))
            visited.extend(painted.lines)
            session.key('down')
        self.assertIn('LAST BODY LINE', visited)
        self.assertIn('complete evidence', visited)
        session.key('home')
        self.assertEqual(session.state.thread_line, 0)
        session.key('end')
        self.assertIn('continue here', self.text(session, rows=8, columns=60))
        session.frame(8, 59)
        self.assertEqual(session.state.job_id, 'job-a')
        session.key('back')
        session.key('back')
        self.assertNotIn('Long body words', self.text(session))
        self.assertNotIn('entries', session.snapshot.document)
        self.assertEqual(set(calls), {'job-a'}, "09R: the inbox and the Details' Messages tab read only this Run's thread")

    def test_owner_decision_answered_question_links_and_ruling_history(self):
        request = dict(message_id='question', author='implementer', recorded_at=NOW,
                       kind='finding-request', phase='implementation', body={'body': 'Question?'})
        escalation = dict(message_id='escalation', author='reviewer', recorded_at=NOW,
                          kind='escalation', phase='review', body={'body': 'Owner must decide'}, reply_to='question')
        pending = dict(request, message_id='pending', body={'body': 'Reviewer question'})
        answered = dict(request, message_id='answered', body={'body': 'Answered question'})
        reply = dict(escalation, message_id='reply', kind='answer', reply_to='answered', body={'body': 'Reviewer answer'})
        old = self.entry('old', 'old rule')
        old['kind'] = 'main.ruling'
        new = dict(old, message_id='new', body='new rule', supersedes=['old'])
        thread = self.thread(entries=[self.entry('note', 'Routine'), request, escalation, pending, answered, reply, old, new])
        thread['requests'] = [dict(request_id='question', state='open'), dict(request_id='pending', state='open')]
        thread['rulings'] = [dict(old, status='superseded'), dict(new, status='active')]
        session, _ = self.open_inbox(thread)
        text = '\n'.join(job_tui._thread_lines(session.view, 160))
        self.assertEqual(text.count('OWNER DECISION REQUIRED'), 1)
        self.assertIn('Awaiting reviewer reply', text)
        self.assertIn('ANSWERED', text)
        self.assertIn('Reply to #2 question', text)
        self.assertIn('Replies: #3 escalation', text)
        self.assertIn('RULING — superseded', text)
        self.assertIn('RULING — active', text)
        self.assertIn('Supersedes: #7 old', text)
        self.assertIn('Phase: review', text)
        self.assertIn(NOW, text)
        thread['requests'][0]['state'] = 'answer-recorded'
        thread['entries'].append(dict(self.entry('decision', 'Owner answer'), kind='main.owner-answer', request_id='question'))
        session.thread_source = lambda job: thread
        read(session)
        text = '\n'.join(job_tui._thread_lines(session.view, 160))
        self.assertNotIn('OWNER DECISION REQUIRED', text)
        self.assertIn('ANSWERED — answer-recorded', text)
        self.assertIn('Reply to #2 question', text)

    def test_blocked_refresh_selection_race_failure_and_recovery(self):
        session, calls = self.open_inbox(self.thread(entries=[self.entry('first', 'first body')]))
        entered, release = threading.Event(), threading.Event()
        def blocked(job):
            calls.append(job)
            entered.set()
            if not release.wait(5):
                raise RuntimeError('test did not release thread reader')
            return self.thread(job, [self.entry('late', 'only job-a body')])
        session.thread_source = blocked
        session.key('read')
        self.assertTrue(entered.wait(5))
        try:
            self.assertFalse(session.read())
            self.assertIn('first body', self.text(session))
            session.key('back')
            session.key('back')
            session.key('down')
            session.key('open')
            session.key('inbox')
            self.assertEqual(session.state.job_id, 'job-b')
            self.assertIn('Loading main thread', self.text(session))
        finally:
            release.set()
            session._reader.join(5)
        self.assertTrue(session.poll())
        self.assertNotIn('only job-a body', self.text(session))
        self.assertTrue(session.due())
        session.thread_source = lambda job: self.thread(job, [self.entry('b', 'job-b body')])
        read(session)
        self.assertIn('job-b body', self.text(session))
        self.assertEqual(session.state.job_id, 'job-b')
        def failed(job):
            raise OSError('thread read failed')
        session.thread_source = failed
        read(session)
        self.assertIn('thread read failed', self.text(session))
        self.assertNotIn('job-b body', self.text(session))
        session.thread_source = lambda job: self.thread(job)
        read(session)
        self.assertIn('No messages', self.text(session))
        session.key('quit')
        self.assertTrue(session.state.quit)
        session.close()

    def test_open_during_status_refresh_requests_thread_after_completion(self):
        session = self.session(document(queued_job('job-a')))
        read(session)
        entered, release = threading.Event(), threading.Event()
        def source():
            entered.set()
            if not release.wait(5):
                raise RuntimeError('test did not release snapshot reader')
            return document(queued_job('job-a'))
        session.viewer._source = source
        session.thread_source = lambda job: self.thread(job)
        session.key('read')
        self.assertTrue(entered.wait(5))
        try:
            session.key('open')
            session.key('inbox')
            self.assertIn('Loading main thread', self.text(session))
        finally:
            release.set()
            session._reader.join(5)
        self.assertTrue(session.poll())
        self.assertTrue(session.due())
        read(session)
        self.assertIn('No messages', self.text(session))


class JobRunWording(Case):
    """S5 (01L, owner 2026-12-15): the list names Jobs once by stable display
    ID, a closed Job says its outcome in one word, Runs appear only in detail,
    and a selection follows its Job across Run replacement and refresh."""

    def doc(self, *runs, outcome=None, selection=None, shape=running_job):
        from baton_v12.job_manager import project_views, work_views
        unassigned = dict(schema=project_views.SCHEMA, state='unassigned', project_id=None)
        done = dict(authority_uuid='authority', work_id='0000000a-W1', display_id='00H', display_name='Ship the thing',
                    status='closed' if outcome else 'open', outcome=outcome, phase=None if outcome else 'active',
                    job_id='run-1', project_binding=dict(unassigned),
                    **({'run_selection': {'selected_job_id': selection}} if selection else {}))
        parked = dict(authority_uuid='authority', work_id='0000000a-W2', display_id='00J', display_name='Later thing',
                      status='open', phase='parked', project_binding=dict(unassigned))
        jobs = []
        for run_id, created in runs:
            job = dict(shape(run_id), created_at=created)
            job['stages'][0]['work_id'] = '0000000a-W1'
            jobs.append(job)
        return dict(document(*jobs), works=[done, parked],
                    work_read=dict(schema=work_views.SCHEMA, state='available', observed_at=NOW))

    def test_a_closed_jobs_evidence_moves_to_the_sub_row(self):
        """0AF (owner 2026-12-24, a view change): a closed Job's evidence -- an owner statement or a citation, as the
        model gives it after the word -- is the sub-row; the row keeps the word."""
        def ready(run_id):
            job = settled_run(run_id)
            job.pop('cancellation')
            job['stages'][0]['state'] = 'completed'
            return job
        for kind, reference, said in (('owner-statement', 'baton.slaw', 'owner statement (baton.slaw)'),
                                      ('citation', 'see the pilot thread, 2026-12-20', 'see the pilot thread, 2026-12-20'),
                                      ('citation', 'SEE PR #42', 'SEE PR #42')):
            for columns in (60, 100):
                with self.subTest(kind=kind, columns=columns):
                    doc = self.doc(('run-1', NOW), outcome='satisfied-elsewhere', shape=ready)
                    doc['works'][0]['delivery_evidence'] = dict(kind=kind, reference=reference)
                    session = self.session(doc)
                    self.addCleanup(session.close)
                    read(session)
                    row, under = self.selected_rows(session, columns=columns)
                    self.assertTrue(row.rstrip().endswith('  SATISFIED'), row)
                    self.assertNotIn(said[:10], row)
                    self.assertEqual(under, job_tui.fit_cells(' ' * 6 + said, columns))
        # Review r3: a Job closed with no Run says SATISFIED in the column and its upper-case evidence on the sub-row.
        doc = self.doc(outcome='satisfied-elsewhere')
        doc['works'][0]['delivery_evidence'] = dict(kind='citation', reference='SEE PR #42')
        session = self.session(doc)
        self.addCleanup(session.close)
        read(session)
        for columns in (60, 100):
            with self.subTest(runless=True, columns=columns):
                row, under = self.selected_rows(session, columns=columns)
                self.assertTrue(row.rstrip().endswith('  SATISFIED'), row)
                self.assertNotIn('SEE PR', row)
                self.assertEqual(under, job_tui.fit_cells(' ' * 6 + 'SEE PR #42', columns))

    def test_each_job_is_listed_once_and_runs_only_in_detail(self):
        session = self.session(self.doc(('run-1', NOW)))
        self.addCleanup(session.close)
        read(session)
        for columns in (60, 200):
            with self.subTest(columns=columns):
                lines = self.painted(session, columns=columns).lines
                self.assertEqual(lines[:2], ('[J Jobs][W Workers][? Help]', justified('', '2 Jobs · 0 need a decision · 1 without a Run', columns)))
                body = '\n'.join(lines[4:])
                self.assertEqual(body.count('00H'), 1, lines)
                self.assertEqual(body.count('00J'), 1, lines)
                self.assertNotIn('run-1', body)
                self.assertNotIn('Work', '\n'.join(lines).replace('[W Workers]', ''))  # 083: the Workers view's tab
        session.key('open')
        detail = self.text(session, rows=40, columns=160)
        self.assertIn('Full Job ID: 0000000a-W1', detail)
        self.assertIn('Run UUID: run-1', detail)
        self.assertIn('Run age ', detail)
        self.assertNotIn('Work', detail.replace('[W Workers]', ''))  # 09Q: Details carry the tab bar too
        self.assertNotIn('Job UUID', detail)

    CLOSED = {"satisfying": "DONE", "satisfied-elsewhere": "SATISFIED", "cancelled": "CANCELLED",
              "rejected": "REJECTED", "non-satisfying": "UNSATISFIED", "unheard-of": "CLOSED"}

    def test_a_closed_job_with_a_settled_run_is_one_word_and_its_run_wording_stays_in_detail(self):
        for outcome, word in self.CLOSED.items():
            for columns in (60, 200):
                with self.subTest(outcome=outcome, columns=columns):
                    session = self.session(self.doc(('run-1', NOW), outcome=outcome, shape=settled_run))
                    self.addCleanup(session.close)
                    read(session)
                    line = self.selected_line(session, columns=columns)
                    self.assertTrue(line.endswith('  ' + word), line)
                    session.key('open')
                    # The Run's own headline remains the detail's evidence.
                    self.assertTrue(self.painted(session, columns=200).lines[1].endswith('   CANCELLED'))

    def test_a_closed_job_whose_run_is_not_settled_never_shows_the_bare_word(self):
        # Review R1: a live, uncertain or decision-holding Run keeps its own
        # headline after the Job's word; the decision count is unchanged.
        def uncertain(run_id):
            job = settled_run(run_id)
            job['stages'] = running_job(run_id)['stages']
            job['stages'][0]['state'] = 'cancelled'
            return job
        shapes = {'running': (running_job, 'PROGRESS', 0), 'uncertain runtime': (uncertain, 'CANCELLED', 0),
                  'decision': (lambda run_id: held_job(run_id), 'DECISION', 1)}
        for outcome, word in self.CLOSED.items():
            for name, (shape, headline, waiting) in shapes.items():
                for columns in (60, 200):
                    with self.subTest(outcome=outcome, shape=name, columns=columns):
                        session = self.session(self.doc(('run-1', NOW), outcome=outcome, shape=shape))
                        self.addCleanup(session.close)
                        read(session)
                        painted = self.painted(session, columns=columns)
                        line = painted.lines[painted.selected]
                        self.assertIn(word + ' · ' + headline, line)
                        self.assertFalse(line.rstrip().endswith('  ' + word), line)
                        self.assertRegex(painted.lines[1], r'· %d needs? a decision' % waiting)  # 09Q: row 2 keeps the whole words at 60 columns

    def test_a_closed_job_row_shows_only_its_outcome_and_evidence(self):
        """05A (owner ruling 2026-12-16): 03Q's shape -- closed satisfied-elsewhere
        at a main commit, its old Run's accepted candidate declined -- reads
        `SATISFIED · <commit>` in the row and the decline only in the detail;
        an integrated Job shows the commit it was integrated at."""
        commit, landed = 'ef0e36a49' + 'a' * 31, '2357e7c3' + 'b' * 32
        candidate = dict(head_object='f2cbc535' + 'c' * 32, checkpoint_id='checkpoint-a')
        actor = dict(participant='baton.slaw')

        def declined(run_id):
            job = dict(settled_run(run_id), integration_declined=dict(job_id=run_id, candidate=candidate, reason='superseded by a host fix',
                                                                       recorded_by=actor, recorded_at=NOW))
            job['stages'][0]['state'] = 'completed'
            return job

        def integrated(run_id):
            job = dict(settled_run(run_id), integration=dict(job_id=run_id, candidate=candidate, recorded_by=actor, recorded_at=NOW,
                                                              target=dict(repository='/r', reference='refs/heads/main', revision=landed)))
            job['stages'][0]['state'] = 'completed'
            return job

        for name, outcome, shape, evidence, word in (('03Q', 'satisfied-elsewhere', declined, commit, 'SATISFIED'),
                                                     ('integrated', 'satisfying', integrated, None, 'DONE')):
            for columns in (60, 200):
                with self.subTest(name=name, columns=columns):
                    doc = self.doc(('run-1', NOW), outcome=outcome, shape=shape)
                    if evidence:
                        doc['works'][0]['delivery_evidence'] = dict(kind='main-commit', reference=evidence)
                    session = self.session(doc)
                    self.addCleanup(session.close)
                    read(session)
                    # 0AF review r2: the row says the word alone; the evidence (a commit too) is its sub-row.
                    line, under = self.selected_rows(session, columns=columns)
                    self.assertTrue(line.rstrip().endswith('  ' + word), line)
                    self.assertEqual(under, ' ' * 6 + (evidence or landed)[:8])
                    self.assertNotIn('NOT INTEGRATED', line)
                    session.key('open')
                    detail = self.text(session, rows=40, columns=200)
                    if name == '03Q':
                        self.assertIn('NOT INTEGRATED', detail)
                        self.assertIn('Owner declined to integrate accepted candidate ' + candidate['head_object'], detail)

        # 05A review: a closed Job whose Run still owes an owner decision, or
        # whose worker phase has an uncertain ending, keeps the Run's headline
        # in the row; an accepted candidate's integration decision is moot.
        def owes_recovery(run_id):
            job = settled_run(run_id)
            job['owner_decisions'] = [dict(kind='recovery', phase=run_id + '/implementation', state='held', failure_key='failure-1')]
            job.pop('cancellation')
            job['stages'][0]['state'] = 'exceptional'
            return job

        def uncertain(run_id):
            job = settled_run(run_id)
            job['stages'][0]['state'] = 'unknown'
            return job

        def ready(run_id):
            job = settled_run(run_id)
            job.pop('cancellation')
            job['stages'][0]['state'] = 'completed'
            return job

        for name, shape, settled in (('recovery', owes_recovery, False), ('uncertain', uncertain, False), ('ready', ready, True)):
            with self.subTest(name=name):
                doc = self.doc(('run-1', NOW), outcome='satisfied-elsewhere', shape=shape)
                doc['works'][0]['delivery_evidence'] = dict(kind='main-commit', reference=commit)
                session = self.session(doc)
                self.addCleanup(session.close)
                read(session)
                line, under = self.selected_rows(session, columns=200)
                line = line.rstrip()
                self.assertEqual(line.endswith('  SATISFIED'), settled, line)
                self.assertEqual(under == ' ' * 6 + commit[:8], settled, under)   # 0AF: the evidence is the sub-row
                if not settled:
                    self.assertIn('SATISFIED · ', line)

    def test_selection_and_search_follow_the_job_across_run_replacement(self):
        session = self.session(self.doc(('run-1', '2026-11-26T11:00:00.000Z')))
        self.addCleanup(session.close)
        read(session)
        self.assertEqual(session.state.job_id, 'run-1')
        session.key('open')
        # A replacement Run becomes the Job's current Run: still one row, the
        # same Job selected, the earlier Run named only in detail.
        self.fed.next = self.doc(('run-1', '2026-11-26T11:00:00.000Z'), ('run-2', NOW), selection='run-2')
        read(session)
        self.assertEqual(session.state.job_id, 'run-2')
        self.assertIn('Run UUID: run-2', self.text(session, rows=40, columns=160))
        self.assertIn('Earlier Runs: run-1', self.text(session, rows=40, columns=160))
        session.key('back')
        body = '\n'.join(self.painted(session, columns=200).lines[3:])
        self.assertEqual(body.count('00H'), 1, body)
        self.assertNotIn('run-', body)
        session.key('search')
        session.key('text:00H')
        session.key('open')
        self.assertEqual(job_tui.search_hits(session.view, '00H'), ['run-2'])
        session.key('back')
        session.key('down')
        self.assertEqual(session.state.job_id, ('authority', '0000000a-W2'))
        session.key('up')
        self.assertEqual(session.state.job_id, 'run-2')
        # Refreshing the same snapshot keeps the selection where it is.
        read(session)
        self.assertEqual(session.state.job_id, 'run-2')


class ColumnHeader(unittest.TestCase):
    """05D (owner, 2026-12-16): a header line of short column titles and a
    rule beneath it lead the Job index rows, aligned with the columns at every
    width, pinned while the rows scroll; a dropped column drops its title. The
    detail view's phase rows get the same. Meanings stay in `?` help."""

    LONG = LayoutNomination.LONG
    setUp = LayoutNomination.setUp
    shown_rows = LayoutNomination.shown_rows

    def test_the_header_and_rule_lead_the_rows_aligned_at_every_width(self):
        view = self.session.view
        for columns in (200, 120, 80, 60):
            with self.subTest(columns=columns):
                painted, shown = self.shown_rows(columns)
                header, rule = painted.lines[4], painted.lines[5]
                self.assertEqual(rule, '-' * columns)
                self.assertLessEqual(len(header), columns)
                self.assertTrue(header.startswith('  ID '), header)
                self.assertEqual(len(shown), len(view.jobs), painted.lines)
                for line, (job_id, seen, record) in zip(shown, view.jobs):
                    # The titles sit over their columns: the name, P/A/R, M
                    # and the status. 098: no `project | team` column.
                    self.assertEqual(header[8], 'J', header)
                    self.assertNotIn(' | ', header + line)
                    status = job_observation.index_status(record, seen)[0]
                    start = len(line) - len(status)
                    self.assertEqual(header.index(' STATE') + 1, start, (header, line))
                    self.assertEqual(header[start - 2], 'M', header)
                    if seen.get('progress'):
                        at = line.index(seen['progress'], 8 + len(seen['job_name'][:4]))
                        self.assertTrue(header.startswith(('P/A/R', 'PAR'), at), (header, line))
                # No explanation: the titles are short words, never sentences.
                self.assertNotIn(':', header)
                self.assertNotIn(';', header)
        self.assertEqual(self.doc, self.original)

    def test_narrow_titles_are_abbreviated_and_a_dropped_column_drops_its_title(self):
        painted, _ = self.shown_rows(200)
        # 098: no PROJECT or TEAM title (the page title names them once).
        for title in ('PROJECT', 'TEAM', ' | '):
            self.assertNotIn(title, painted.lines[4])
        self.assertIn('P/A/R', painted.lines[4])
        painted, shown = self.shown_rows(60)
        header = painted.lines[4]
        self.assertTrue(header.startswith('  ID '), header)
        self.assertNotIn(' | ', header + shown[0])
        # With no Run on any row there is no progress cell, so no P/A/R title.
        self.fed.next = dict(self.doc, jobs=[])
        read(self.session)
        self.assertFalse(any(seen.get('progress') for _, seen, _ in self.session.view.jobs))
        painted, shown = self.shown_rows(120)
        header = painted.lines[4]
        self.assertNotIn('P/A/R', header)
        self.assertNotIn('PAR', header)
        # (The selection the reading no longer has keeps its ABSENT line.)
        shown = [line for line in shown if not line.endswith(job_tui.ABSENT)]
        self.assertEqual(len(shown), 3, painted.lines)
        for line in shown:
            self.assertNotIn(' | ', header + line)

    def test_the_tier_column_shows_the_start_and_current_tier(self):
        """05C (SCH-3c): TIER after P/A/R; blank for an untiered Run, and no
        column when no Run is tiered. 083 (owner 2026-12-20): only the Job's
        tier number -- no start→current, no implementation model@level."""
        jobs = [dict(one) for one in self.doc['jobs']]
        jobs[0]['cost_tier'] = {'start': 1, 'start_reason': 'start', 'current': 3, 'catalog_version': 2, 'history': [],
                                'model': 'gpt-6.3-astra@max'}
        self.fed.next = dict(self.doc, jobs=jobs)
        read(self.session)
        painted, shown = self.shown_rows(200)
        header = painted.lines[4]
        at = header.index('TIER')
        tiered = [one for one in shown if one[at:at + 4].strip()]
        self.assertEqual([one[at:at + 6] for one in tiered], ['3     '], (header, shown))
        self.assertNotIn('gpt-6.3-astra', '\n'.join(painted.lines))
        self.assertNotIn('1→3', '\n'.join(painted.lines))
        self.assertLess(header.index('P/A/R'), header.index('TIER'))
        self.assertLess(header.index('TIER'), header.index(' M ') + 1)
        # No tiered Run: no TIER column.
        self.fed.next = self.doc
        read(self.session)
        self.assertNotIn('TIER', self.shown_rows(200)[0].lines[4])
        self.assertEqual(job_tui._title('tier', 2), 'T')
        self.assertNotIn('project', job_tui.COLUMN_TITLES)
        self.assertNotIn('team', job_tui.COLUMN_TITLES)
        self.assertIn('TIER:', job_tui.HELP)
        self.assertIn('1 everyday, 2 strong, 3 hard', job_tui.HELP)

    def test_the_index_progress_shows_the_phase_name_under_its_title_beside_tier(self):
        """Review 001 correction 2 within 05C/05D's index: the progress cell
        leads with the recorded template phase name, not the role code, and
        stays under P/A/R with the TIER column after it."""
        jobs = [copy.deepcopy(one) for one in self.doc['jobs']]
        started = [one for one in jobs if job_observation.run_progress(one)]
        self.assertTrue(started)
        target = started[0]
        for stage in target['stages']:
            stage['phase'] = {'name': 'Dependency design revision', 'origin': 'template'}
        target['cost_tier'] = {'start': 1, 'start_reason': 'start', 'current': 2, 'catalog_version': 2, 'history': []}
        self.fed.next = dict(self.doc, jobs=jobs)
        read(self.session)
        progress = job_observation.run_progress(target)
        self.assertTrue(progress.startswith('Dependency d…/'), progress)
        for columns in (200, 120):
            with self.subTest(columns=columns):
                painted, shown = self.shown_rows(columns)
                header, rule = painted.lines[4], painted.lines[5]
                self.assertEqual(rule, '-' * columns)
                line = next(one for one in shown if progress in one)
                self.assertNotIn('impl/', line)
                at = line.index(progress)
                self.assertTrue(header.startswith(('P/A/R', 'PAR'), at), (header, line))
                self.assertEqual(line[header.index('TIER'):header.index('TIER') + 4], '2   ', (header, line))
                self.assertLess(header.index('P/A/R'), header.index('TIER'))

    def test_a_long_phase_name_does_not_shrink_the_name_column(self):
        """Owner, 001: the progress cell carries at most 12 characters of a
        phase name, so a 40-character name takes no more of the row -- the
        name column keeps the width a just-over-the-bound name leaves it."""
        widths = {}
        for name in ('Thirteen char', 'L' * 40):
            jobs = [copy.deepcopy(one) for one in self.doc['jobs']]
            target = next(one for one in jobs if job_observation.run_progress(one))
            for stage in target['stages']:
                stage['phase'] = {'name': name, 'origin': 'template'}
            self.fed.next = dict(self.doc, jobs=jobs)
            read(self.session)
            self.assertLessEqual(len(job_observation.run_progress(target).split('/')[0]), 13)
            widths[name] = [job_tui._list_layout(self.session.view, columns)[2] for columns in (200, 120, 80)]
        self.assertEqual(widths['L' * 40], widths['Thirteen char'])
        painted, shown = self.shown_rows(80)
        self.assertTrue(any('L' * 12 + '…/' in line for line in shown), shown)
        self.assertFalse(any('L' * 13 in line for line in shown), shown)

    def test_the_header_and_rule_stay_pinned_while_the_rows_scroll(self):
        self.fed.next = dict(self.doc, jobs=[queued_job('scroll-%02d-0000-4000-8000-000000000000' % one) for one in range(30)])
        read(self.session)
        for _ in range(29):
            self.session.key('down')
        painted = self.session.frame(14, 100)
        self.assertTrue(painted.lines[4].startswith('  ID '), painted.lines)
        self.assertEqual(painted.lines[5], '-' * 100)
        self.assertGreater(painted.selected, 6)
        self.assertNotIn('scroll-00', painted.lines[6])
        self.assertIn('scroll-', painted.lines[painted.selected])

    def test_the_detail_phase_rows_have_their_titles_and_rule(self):
        self.session.filter('proj-b')
        while not isinstance(self.session.state.job_id, str):
            self.session.key('down')
        self.session.key('open')
        lines = self.session.frame(40, 120).lines
        # 09R: the Phases list's titles, its rows (the Job's information first), then the rule above the pane.
        at = next(index for index, line in enumerate(lines) if line.startswith('  #  PHASE '))
        rule = lines.index('-' * 120, at)
        status = lines[at].index('STATUS')
        phases = [line for line in lines[at + 2:rule] if len(line) > status]
        self.assertTrue(phases, lines)
        self.assertEqual(lines[at + 1].strip()[:1], '·', lines[at + 1])
        for line in phases:
            self.assertEqual(line[status - 1], ' ', (lines[at], line))
            self.assertNotEqual(line[status], ' ', (lines[at], line))


def host_job(job_id, work_id=None):
    """05N: a MANUAL host Run with one open host phase, as the publisher writes it."""
    phase = dict(phase="implementation", state="open", statement="fix it on the host", declared_by="baton.slaw",
                 declared_at=NOW, started_by="baton.slaw", started_at=NOW, finish=None, notes=[])
    return {"job_id": job_id, "display_name": job_id, "mode": "MANUAL", "lifecycle": "open", "stages": [],
            "host": dict(managed=True, current="implementation", closure=None, latest_note=None, run=None,
                         work_id=work_id, phases=[phase])}


def progress_work(work_id, labels=(), progress=None, name=None):
    from baton_v12.job_manager import project_views
    return dict(authority_uuid="authority", work_id=work_id, display_name=name or work_id, phase="parked",
                labels=list(labels), progress=progress,
                project_binding=dict(schema=project_views.SCHEMA, state="unassigned", project_id=None))


def with_works(doc, *works):
    from baton_v12.job_manager import work_views
    return dict(doc, works=list(works), work_read=dict(schema=work_views.SCHEMA, state="available", observed_at=NOW))


STATUS = dict(body="Implementing slice one: the verb, the truthful author and the Details line; then host rows.",
              author="baton.prompt", attested_by="baton.slaw", recorded_at="2026-11-26T11:55:00.000Z",
              seq=1, operation_id="op-1")


class FullObjectiveInDetails(Case):
    """08B (owner 2026-12-20): the published document carries a long objective's first lines
    (`work_views.summarized`); the Details of the selected Job show the FULL text, read from the
    Authority through the source's `read_objective` -- and without one, the summary with its note."""

    BRIEF = "Brief line one.\nBrief line two.\n" + "\n".join("detail %d of the team brief" % n for n in range(400))
    SUMMARY = "Brief line one.\nBrief line two.\ndetail 0 of the team brief"

    def open_row(self, session, key):
        """Opening the Details of a summarized Job starts its read at once; complete it."""
        while session.state.job_id != key:
            session.key("down")
        session.key("open")
        self.assertIsNotNone(session._reader, "opening the Details starts a read")
        session._reader.join(5)
        self.assertTrue(session.poll())

    def published(self, *jobs, phase="parked", job_id=None):
        from baton_v12.job_manager import work_views
        work = dict(progress_work("work-1"), phase=phase, job_id=job_id, objective=self.BRIEF, objective_revision=2)
        return work_views.summarized(with_works(document(*jobs), work))

    def reader(self, calls):
        return lambda work_id: calls.append(work_id) or dict(work_id=work_id, objective=self.BRIEF, objective_revision=2)

    def test_a_parked_jobs_details_read_and_show_the_full_objective(self):
        doc = self.published()
        held = doc["works"][0]
        self.assertEqual((held["objective"], held["objective_length"]),
                         (self.SUMMARY + "\n(first lines of " + str(len(self.BRIEF)) + " characters; full text: job status J)", len(self.BRIEF)))
        session, calls = self.session(doc), []
        self.fed.read_objective = self.reader(calls)
        session.objective_source = self.fed.read_objective
        read(session)
        self.assertEqual(calls, [], "the list reads no objective")
        self.open_row(session, ("authority", "work-1"))
        self.assertEqual(calls, ["work-1"])
        details = session.view.job(("authority", "work-1"))[1]["details"]
        self.assertIn("Objective: " + self.BRIEF, details)
        # A later reading on the same Details reads it again, so the text never falls back to the summary.
        read(session)
        self.assertEqual(calls, ["work-1", "work-1"])
        self.assertIn("Objective: " + self.BRIEF, session.view.job(("authority", "work-1"))[1]["details"])

    def test_a_revised_objective_drops_a_saved_search_match(self):
        # 09U: a parked Job's Details pane is identified by what it shows; a revised objective (the same section
        # count) is another content, so its saved match is no starting point; an unchanged reading keeps it.
        session, revised = self.session(self.published()), {"text": self.BRIEF}
        self.fed.read_objective = lambda work_id: dict(work_id=work_id, objective=revised["text"], objective_revision=2)
        session.objective_source = self.fed.read_objective
        read(session)
        self.open_row(session, ("authority", "work-1"))
        session.frame(14, 100)
        for key in ("search", *("text:" + char for char in "team brief"), "open", "next"):
            session.key(key)
            session.frame(14, 100)
        saved = session.state.pane_match
        self.assertIsNotNone(saved)
        identity = lambda: job_tui._pane_identity(session.state, job_tui._detail_page(
            session.state, session.view, session.view.job(("authority", "work-1")), 14, 100, []))
        self.assertEqual(identity(), saved[0])
        read(session)
        self.assertEqual(identity(), saved[0], "an unchanged reading keeps the match")
        revised["text"] = "Brief line one.\nthe team brief, revised first\n" + self.BRIEF.split("\n", 2)[2]
        read(session)
        self.assertIn("the team brief, revised first", "\n".join(session.view.job(("authority", "work-1"))[1]["details"]))
        self.assertNotEqual(identity(), saved[0], "the revised objective is another content")

    def test_a_runs_details_show_the_full_objective(self):
        job = running_job("run-1")
        job["stages"] = [dict(one, work_id="work-1") for one in job["stages"]]
        session, calls = self.session(self.published(job, phase="active", job_id="run-1")), []
        self.fed.read_objective = self.reader(calls)
        session.objective_source = self.fed.read_objective
        read(session)
        self.open_row(session, "run-1")
        self.assertEqual(calls, ["work-1"])
        lines = job_observation.job_identity_lines(session.view.document, job)
        self.assertEqual(lines[2], "Objective (revision 2): Brief line one.")
        self.assertEqual(lines[-1], "detail 399 of the team brief")

    def test_a_wide_objective_is_wrapped_by_display_cells_and_painted_whole(self):
        # Review r1 C-f: wrapped by characters and clipped by cells, half of a wide objective was lost.
        wide = "漢" * 32768
        for columns in (80, 41):
            with self.subTest(columns=columns):
                lines = job_tui._detail_lines(["Objective: " + wide + "\nnext line"], columns)
                self.assertTrue(all(job_tui.cells(line) <= columns for line in lines))
                self.assertEqual("".join(lines).count("漢"), 32768)
                self.assertEqual(lines[-1], "next line")
        job = dict(running_job("run-1"))
        job["stages"] = [dict(one, work_id="work-1") for one in job["stages"]]
        work = dict(progress_work("work-1"), phase="active", job_id="run-1", objective=wide, objective_revision=1)
        session = self.session(with_works(document(job), work))
        read(session)
        held = session.view.job("run-1")
        lines = job_tui._information(session.view, held, 80)
        self.assertTrue(all(job_tui.cells(line) <= 80 for line in lines))
        self.assertEqual("".join(lines).count("漢"), 32768)

    def test_authored_indentation_is_kept_in_both_details_views(self):
        # Review r2 C-f: wrapping by display cells dropped an indented line's leading spaces.
        brief = "Steps:\n    deploy()\n\nfinish()"
        self.assertEqual(job_tui._detail_lines(["Objective: " + brief], 80), ["Objective: Steps:", "    deploy()", "", "finish()"])
        wrapped = job_tui._detail_lines(["    " + "word " * 20], 30)
        self.assertTrue(all(line.startswith("    ") for line in wrapped), wrapped)
        job = dict(running_job("run-1"))
        job["stages"] = [dict(one, work_id="work-1") for one in job["stages"]]
        work = dict(progress_work("work-1"), phase="active", job_id="run-1", objective=brief, objective_revision=1)
        session = self.session(with_works(document(job), work))
        read(session)
        lines = job_tui._information(session.view, session.view.job("run-1"), 80)
        self.assertEqual(lines[2:6], ["  Objective (revision 1): Steps:", "      deploy()", "", "  finish()"])

    def test_without_a_reader_the_details_show_the_summary_and_where_the_full_text_is(self):
        session = self.session(self.published())
        read(session)
        while session.state.job_id != ("authority", "work-1"):
            session.key("down")
        session.key("open")
        self.assertIsNone(session._reader, "no reader: nothing to read")
        details = session.view.job(("authority", "work-1"))[1]["details"]
        self.assertIn("Objective: " + self.SUMMARY + "\n(first lines of " + str(len(self.BRIEF)) + " characters; full text: job status J)", details)


class ProgressStatusAndLabels(Case):
    """Job 05N slice 1 (owner rulings 2026-12-16): Details shows the latest
    progress status in full with author and age and the Job's live labels;
    a MANUAL host Run's index row drops its duplicate phase text; the index
    gains a capped LABELS cell after the title."""

    def open_row(self, session, key):
        while session.state.job_id != key:
            session.key("down")
        session.key("open")

    def test_a_host_row_drops_the_phase_text_and_details_show_it(self):
        session = self.session(document(host_job("host-run"), queued_job("worker-run")))
        read(session)
        host = next(line for line in self.text(session, columns=160).splitlines() if " host-run " in line)
        self.assertIn("host/impl", host)
        self.assertTrue(host.rstrip().endswith("M HOST"), host)
        self.assertNotIn("implementation (host)", host)
        # A worker Run's row is unchanged: its own reason still follows its words.
        worker = seen(session.snapshot.document, "worker-run")
        self.assertEqual(job_observation.index_reason(worker), (worker["wait_reasons"] or [""])[0][:48])
        self.open_row(session, "host-run")
        session.key("home")    # 09R: the Phases list's first row is the Job's information
        self.assertIn("Phase: implementation (host)", self.text(session, rows=40, columns=160))

    def test_a_host_row_keeps_its_note_a_finished_outcome_and_a_plan(self):
        noted = host_job("host-noted")
        noted["host"]["latest_note"] = dict(kind="note", author="baton.slaw", recorded_at=NOW, body="Halfway\nmore")
        finished = host_job("host-finished")
        finished["host"]["phases"][0].update(state="finished", finish=dict(
            outcome="success", recorded_at=NOW, actor="baton.slaw", evidence=["abc123"], note="done"))
        planned = host_job("host-planned")
        planned["host"].update(current=None)
        planned["host"]["phases"][0].update(state="planned", started_at=None, started_by=None)
        session = self.session(document(noted, finished, planned))
        read(session)
        lines = self.text(session, columns=200).splitlines()
        at = lambda key: next(index for index, line in enumerate(lines) if " " + key + " " in line)
        # 0AF (owner 2026-12-24): the row ends at its status word; the note, outcome or plan is its sub-row.
        for key, detail in (("host-noted", "Halfway"), ("host-finished", "implementation (host) finished success"),
                            ("host-planned", "planned: implementation (host)")):
            self.assertTrue(lines[at(key)].rstrip().endswith("host/impl  M HOST" if key == "host-noted" else "M HOST"), lines[at(key)])
            self.assertEqual(lines[at(key) + 1], " " * 6 + detail)

    def test_details_show_the_latest_status_wrapped_with_author_and_age_and_the_labels(self):
        work = progress_work("work-1", labels=["pushcoin", "now"], progress=STATUS)
        session = self.session(with_works(document(), work))
        read(session)
        self.open_row(session, ("authority", "work-1"))
        for columns in (60, 200):
            lines = self.painted(session, rows=40, columns=columns).lines
            self.assertLessEqual(max(map(len, lines)), columns)
            text = " ".join(" ".join(lines).split())
            self.assertIn("Progress (baton.prompt, attested by baton.slaw, 5m00s ago): " + STATUS["body"], text)
            self.assertIn("Labels: pushcoin, now", text)
        # The labels are one line, never through the progress wrapper; only a
        # terminal narrower than that line continues it, between labels.
        self.assertIn("Labels: pushcoin, now", self.painted(session, rows=40, columns=60).lines)
        many = ["release-train-2026", "pushcoin", "a-label-with-hyphens", "rc.10", "now"]
        wide = self.session(with_works(document(), progress_work("work-3", labels=many)))
        read(wide)
        self.open_row(wide, ("authority", "work-3"))
        self.assertIn("Labels: " + ", ".join(many), self.painted(wide, rows=40, columns=200).lines)
        narrow = self.painted(wide, rows=40, columns=60).lines
        self.assertLessEqual(max(map(len, narrow)), 60)
        start = next(index for index, line in enumerate(narrow) if line.startswith("Labels: "))
        joined = " ".join(line.strip() for line in narrow[start:start + 3])
        self.assertIn("Labels: " + ", ".join(many), joined)
        # Review r2: never clipped. A 55-character first label at 60 columns
        # moves whole to the next line; a label longer than a whole line is
        # hard-wrapped by character. Every character appears; no "…".
        long = "l" * 55
        huge = "release-" + "h" * 150
        clipped = self.session(with_works(document(), progress_work("work-3", labels=[long, huge, "now"])))
        read(clipped)
        self.open_row(clipped, ("authority", "work-3"))
        for columns in (60, 80, 200):
            lines = self.painted(clipped, rows=80, columns=columns).lines
            self.assertLessEqual(max(map(len, lines)), columns)
            start = next((index for index, line in enumerate(lines) if line.lstrip().startswith("Labels:")), None)
            self.assertIsNotNone(start, "\n".join(lines))
            end = next((index for index in range(start + 1, len(lines)) if not lines[index].startswith("  ")), len(lines))
            block = "".join(line.strip() for line in lines[start:end])
            self.assertIn("Labels:" + long + "," + huge + ",now", block.replace(" ", ""))
            self.assertNotIn("…", "".join(lines[start:end]))
        self.assertTrue(any(line.strip() == long + "," for line in self.painted(clipped, rows=80, columns=60).lines))
        self.assertEqual(job_tui._labels_lines(["alpha", "beta"], 6), ["Labels", "  :", "  alph", "  a,", "  beta"])
        bare = self.session(with_works(document(), progress_work("work-2")))
        read(bare)
        self.open_row(bare, ("authority", "work-2"))
        text = self.text(bare, rows=40, columns=200)
        self.assertNotIn("Progress (", text)
        self.assertNotIn("Labels:", text)

    def test_a_run_detail_shows_its_job_status_and_labels(self):
        job = running_job("run-1")
        job["stages"][0]["work_id"] = "work-9"
        session = self.session(with_works(document(job), dict(progress_work("work-9", labels=["rc.10"], progress=STATUS),
                                                             phase="active", job_id="run-1")))
        read(session)
        self.open_row(session, "run-1")
        session.key("home")    # 09R: the Phases list's first row is the Job's information
        text = " ".join(" ".join(self.painted(session, rows=60, columns=120).lines).split())
        self.assertIn("Progress (baton.prompt, attested by baton.slaw, 5m00s ago): " + STATUS["body"], text)
        self.assertIn("Labels: rc.10", text)

    def test_the_label_filter_selects_by_the_jobs_labels_whatever_row_represents_it(self):
        # 06Z: observed live -- `job list --label rc.11` gave 5 Jobs, the TUI
        # filter rc.11 only the 2 without a Run. A Job's own labels select it
        # whether its row is its open host Run, its current worker Run or the
        # Job itself; the title counts the filtered rows.
        worker = running_job("worker-run")
        worker["stages"][0]["work_id"] = "work-w"
        works = [dict(progress_work("work-h", name="Host Job", labels=["rc.11", "now"]), phase="active", job_id="host-run"),
                 dict(progress_work("work-w", name="Worker Job", labels=["rc.11"]), phase="active", job_id="worker-run"),
                 progress_work("work-p", name="Parked Job", labels=["rc.11"]),
                 progress_work("work-u", name="Unlabelled Job")]
        session = self.session(with_works(document(host_job("host-run", work_id="work-h"), worker), *works))
        read(session)
        self.assertEqual(len(session.view.jobs), 4)
        session.key("labels")
        session.key("text:rc.11")
        session.key("open")
        self.assertEqual(session.state.labels, "rc.11")
        keys = {key for key, _, _ in session.view.jobs}
        self.assertEqual(keys, {"host-run", "worker-run", ("authority", "work-p")})
        title = words(self.painted(session, 30, 160).lines)
        self.assertTrue(title.startswith("3 Jobs ·"), title)
        self.assertTrue(title.endswith("1 without a Run"), title)
        # Excluding works the same way, and a Run row's own record labels never decide.
        session.key("labels")
        for _ in "rc.11":
            session.key("erase")
        session.key("text:-now")
        session.key("open")
        self.assertEqual({key for key, _, _ in session.view.jobs}, {"worker-run", ("authority", "work-p"), ("authority", "work-u")})
        worker["labels"] = ["rc.11"]
        stale = job_tui.label_view(job_tui.View(jobs=((
            "worker-run", dict(work_labels=[]), worker),)), "rc.11")
        self.assertEqual(stale.jobs, ())

    def test_the_row_keeps_the_word_and_the_rest_moves_to_the_sub_row(self):
        """0AF (owner 2026-12-24, a view change): the text a row showed after its status word -- the model's
        `index_status` words and " · " `index_reason`, unchanged -- is ONE indented sub-row cut with `fit_cells`;
        the column keeps the word; nothing after it, no sub-row. The cursor and search move by Job."""
        note = "Halfway through the port, the verify gate is next, then the docs and a long tail of free text"
        noted = host_job("host-noted")
        noted["host"]["latest_note"] = dict(kind="note", author="baton.slaw", recorded_at=NOW, body=note + "\nsecond line")
        session = self.session(document(noted, queued_job("plain-a"), queued_job("plain-b")))
        read(session)
        for columns in (60, 100):
            with self.subTest(columns=columns):
                _, prefix, _, _, _, _ = job_tui._list_layout(session.view, columns)
                blocks, _, _ = job_tui._list_blocks(session.state, session.view, columns)
                for block, (key, seen_row, record) in zip(blocks, session.view.jobs):
                    # What the row said until now, from the model alone.
                    said = job_observation.tui_job_headline(job_observation.index_status(record, seen_row)[0])
                    reason = job_observation.index_reason(seen_row)
                    said += " · " + reason if reason else ""
                    word, rest = job_tui._row_status(record, seen_row)
                    self.assertEqual(word + (" · " + rest if rest else ""), said, "the same text, moved")
                    self.assertTrue(block[0].rstrip().endswith(" " + word), block)
                    self.assertNotIn(" · ", block[0][-len(word) - 3:])
                    self.assertEqual(block[1:], [job_tui.fit_cells(" " * (2 + prefix + 1) + rest, columns)] if rest else [])
                    self.assertEqual(bool(rest), key == "host-noted")
                host = blocks[[one[0] for one in session.view.jobs].index("host-noted")]
                self.assertNotIn("Halfway", host[0])
                self.assertIn("Halfway", host[1])
        # The cursor moves Job by Job: the selected line is always a Job's row, never its sub-row.
        order = [one[0] for one in session.view.jobs]
        start = order.index(session.state.job_id)
        for step in range(1, len(order)):
            session.key("down")
            self.assertEqual(session.state.job_id, order[min(start + step, len(order) - 1)])
            row, _ = self.selected_rows(session, columns=100)
            self.assertTrue(row.startswith("> "), row)
        # Search matches names and ids, never the sub-row's text.
        self.assertEqual(job_tui.search_hits(session.view, "verify gate"), [])

    def test_a_compound_status_stays_whole_in_the_column(self):
        """Review r3 (owner round 4): the model's headline is the column, whole -- a compound status such as
        `HOST · QA OK` included; the Run's short reason (`index_reason`) is the sub-row. Nothing is re-split."""
        noted = host_job("host-qa")
        noted["host"]["latest_note"] = dict(kind="note", author="baton.slaw", recorded_at=NOW, body="Halfway")
        session = self.session(document(noted))
        read(session)
        (key, seen_row, record), = session.view.jobs
        seen_row = dict(seen_row, headline="HOST · QA OK")
        view = dataclasses.replace(session.view, jobs=((key, seen_row, record),))
        reason = job_observation.index_reason(seen_row)
        self.assertTrue(reason)
        for columns in (60, 100):
            with self.subTest(columns=columns):
                _, prefix, _, _, _, _ = job_tui._list_layout(view, columns)
                (block,), _, _ = job_tui._list_blocks(dataclasses.replace(session.state, job_id=key), view, columns)
                self.assertTrue(block[0].rstrip().endswith(" HOST · QA OK"), block)
                self.assertEqual(block[1:], [job_tui.fit_cells(" " * (2 + prefix + 1) + reason, columns)])

    def test_a_scrolled_window_never_orphans_a_sub_row(self):
        """0AF review r1 EDGE: on an 80x11 screen, scrolling through two-line Jobs never shows a sub-row without its
        row at the top."""
        jobs = []
        for index in range(4):
            job = host_job("host-%d" % index)
            job["host"]["latest_note"] = dict(kind="note", author="baton.slaw", recorded_at=NOW, body="note of %d" % index)
            jobs.append(job)
        session = self.session(document(*jobs))
        read(session)
        for _ in range(4):
            painted = self.painted(session, 11, 80)
            body = [line for line in painted.lines[5:-1] if line.strip()]
            self.assertFalse(body[0].startswith("    "), painted.lines)
            session.key("down")

    def test_the_title_keeps_two_columns_whatever_the_row_carries(self):
        # Review r3: a long host note at 60 columns cut the title to "…".
        # The title keeps its first character and its "…" unconditionally --
        # with labels and without, on every row. 0AF (owner 2026-12-24): the
        # note is never inline: it is the row's indented sub-row, cut to the
        # width, and the title takes the width it freed.
        note = "Halfway through the port, the verify gate is next"
        for labelled in (False, True):
            noted = host_job("host-noted-run", work_id="work-h")
            noted["host"]["latest_note"] = dict(kind="note", author="baton.slaw", recorded_at=NOW, body=note)
            works = [dict(progress_work("work-h", name="Host fixed Job", labels=["rc.10", "pushcoin"] if labelled else ()),
                          phase="active", job_id="host-noted-run"),
                     progress_work("work-p", name="Parked Job", labels=["tui", "now"] if labelled else ())]
            session = self.session(with_works(document(noted, queued_job("worker-run")), *works))
            read(session)
            for columns in (40, 60, 80, 200):
                with self.subTest(labelled=labelled, columns=columns):
                    _, prefix, name, _, _, labels = job_tui._list_layout(session.view, columns)
                    self.assertGreaterEqual(name, 2)
                    self.assertEqual(bool(labels), labelled)
                    blocks, _, _ = job_tui._list_blocks(session.state, session.view, columns)
                    self.assertEqual(len(blocks), len(session.view.jobs))
                    for block, (_, seen_row, record) in zip(blocks, session.view.jobs):
                        self.assertLessEqual(max(map(len, block)), columns, block)
                        title = job_tui._row_name(seen_row, record)
                        shown = block[0][2 + prefix + 1:2 + prefix + 1 + name].rstrip()
                        self.assertTrue(shown == title or (len(shown) >= 2 and shown.endswith("…")
                                                           and title.startswith(shown[:-1])), (shown, block))
                        self.assertNotEqual(shown, "…")
                    host = next(block for block, (key, _, _) in zip(blocks, session.view.jobs) if key == "host-noted-run")
                    self.assertEqual(len(host), 2, host)
                    self.assertTrue(host[0].rstrip().endswith(" M HOST"), host)
                    self.assertNotIn("Halfway", host[0])
                    self.assertEqual(host[1], job_tui.fit_cells(" " * (2 + prefix + 1) + job_observation.index_reason(session.view.job("host-noted-run")[1]), columns))
                    joined = " ".join(" ".join(host).split())
                    if labelled:
                        self.assertTrue("rc.10 pushcoin" in joined or "rc.10 +1" in joined or "+2" in joined, joined)
            if not labelled:
                # The case the review named: at 60 columns the note no longer takes the title's room.
                self.assertGreater(job_tui._list_layout(session.view, 60)[2], len("Host fixed Job"))

    def every_frame(self, session, rows, columns, keys=("up", "down")):
        """Every line the movement keys can bring on screen: up until nothing
        changes, then down until nothing changes."""
        shown, painted = [], self.painted(session, rows, columns)
        for key in keys:
            for _ in range(400):
                shown.append(painted.lines)
                before = (session.state, painted.lines)
                session.key(key)
                painted = self.painted(session, rows, columns)
                self.assertLessEqual(max(map(len, painted.lines)), columns)
                if (session.state, painted.lines) == before:
                    break
            else:
                self.fail("the keys never came to rest")
        return shown

    def test_every_line_of_a_runs_job_information_is_reachable_at_any_size(self):
        # Review r4: on a 60x12 host Run, and on an 80x24 Run with 20 notes,
        # the progress status and the labels could not be brought on screen.
        # The Job information block scrolls on its own: up from the first
        # phase enters it, down past its end returns to the phases.
        labels = ["release-train-2026", "pushcoin", "a-label-with-hyphens", "rc.10", "now"]
        status = dict(STATUS, body="Porting the fix; " + "the verify gate is next, then the review. " * 5 + "END-OF-STATUS")
        for rows, columns, notes in ((12, 60, 0), (24, 80, 20), (8, 60, 20), (40, 200, 20)):
            with self.subTest(rows=rows, columns=columns, notes=notes):
                host = host_job("host-run", work_id="work-h")
                host["host"]["phases"][0]["notes"] = [
                    dict(kind="note", author="baton.slaw", recorded_at=NOW, body="note %d of the host phase" % index)
                    for index in range(notes)]
                if notes:
                    host["host"]["latest_note"] = host["host"]["phases"][0]["notes"][-1]
                work = dict(progress_work("work-h", name="Host fixed Job", labels=labels, progress=status),
                            phase="active", job_id="host-run", objective="Objective. " + "A long objective sentence. " * 12)
                session = self.session(with_works(document(host, queued_job("worker-run")), work))
                read(session)
                self.open_row(session, "host-run")
                first = self.painted(session, rows, columns)
                held = session.view.job("host-run")
                information = job_tui._information(session.view, held, columns)
                self.assertTrue(any("END-OF-STATUS" in line for line in information))
                self.assertTrue(any(line.lstrip().startswith("Labels:") for line in information))
                self.assertTrue(any(line.lstrip().startswith("Phase: implementation (host)") for line in information))
                # 09R: the list's first row is the Job's information; Enter reads it in the pane, line by line.
                session.key("home")
                session.key("open")
                self.assertEqual((session.state.info, session.state.focus), (True, "pane"))
                shown = self.every_frame(session, rows, columns)
                seen_lines = {line for lines in shown for line in lines}
                for line in information:
                    self.assertIn(line, seen_lines)
                # In order: the frames, scrolled line by line, bring the block on from its first line to its last
                # (at 60x8 the pane under the list is one row, so a frame may hold one line of it).
                order = [next(at for at, lines in enumerate(shown) if line in lines) for line in dict.fromkeys(information) if line.strip()]
                self.assertEqual(order, sorted(order))
                # Esc returns to the list on the same row; Down selects the first phase as it was on arrival.
                session.key("back")
                self.assertEqual((session.state.info, session.state.focus), (True, "list"))
                session.key("down")
                self.assertFalse(session.state.info)
                self.assertEqual(self.painted(session, rows, columns).selected is not None, first.selected is not None)
                if session.view.stages("host-run"):
                    self.assertEqual(session.state.stage_id, session.view.stages("host-run")[0])
                # Leaving and reopening starts over, at the pane's top.
                session.key("back"); self.open_row(session, "host-run")
                self.assertEqual((session.state.info, session.state.pane_at, session.state.focus), (False, (0, 0), "list"))

    def test_a_run_without_phases_scrolls_its_job_information(self):
        job = dict(running_job("bare-run"), stages=[])
        work = dict(progress_work("work-b", labels=["rc.10"], progress=STATUS), phase="active", job_id="bare-run")
        session = self.session(with_works(document(job), work))
        read(session)
        self.open_row(session, "bare-run")
        held = session.view.job("bare-run")
        self.assertEqual(session.view.stages("bare-run"), [])
        information = job_tui._information(session.view, held, 60)
        session.key("open")    # 09R: with no phase, the list's one row is the Job's information
        seen_lines = {line for lines in self.every_frame(session, 8, 60, keys=("down", "up", "end", "home")) for line in lines}
        for line in information:
            self.assertIn(line, seen_lines)

    def test_a_selected_phase_that_a_refresh_removes_stays_reachable_and_painted(self):
        # Review r5: at 60x8, when the last selected phase disappeared on a
        # refresh, the Job information block took the keys and the paint, and
        # the phase's ABSENT row could not be reached. The missing selected
        # phase stays a row for the keys and the paint alike.
        def held_run(stages):
            job = running_job("run-1")
            first = job["stages"][0]
            job["stages"] = [dict(first, stage_id="run-1/" + name, work_id="work-9") for name in stages]
            work = dict(progress_work("work-9", labels=["rc.10", "pushcoin"], progress=STATUS), phase="active",
                        job_id="run-1", objective="Objective. " + "A long objective sentence. " * 12)
            return with_works(document(job), work)

        for before, after in ((("implementation",), ()), (("implementation", "review"), ("implementation",))):
            with self.subTest(before=before):
                session = self.session(held_run(before))
                read(session)
                self.open_row(session, "run-1")
                session.key("end")
                gone = "run-1/" + before[-1]
                self.assertEqual(session.state.stage_id, gone)
                self.painted(session, 8, 60)
                self.fed.next = held_run(after)
                read(session)
                self.assertEqual(session.view.stages("run-1"), ["run-1/" + name for name in after])
                absent = job_tui._cut("> " + gone + job_tui.ABSENT, 60)
                painted = self.painted(session, 8, 60)
                self.assertEqual((session.state.stage_id, session.state.info), (gone, False))
                self.assertIn(absent, painted.lines)
                self.assertEqual(painted.lines[painted.selected], absent)
                if not after:
                    # Up selects the Job information row; Enter reads every line of it in the pane; Esc and
                    # Down return to the absent row.
                    session.key("up")
                    self.assertTrue(session.state.info)
                    session.key("open")
                    information = job_tui._information(session.view, session.view.job("run-1"), 60)
                    shown = self.every_frame(session, 8, 60)
                    for line in information:
                        self.assertIn(line, {one for lines in shown for one in lines})
                    session.key("back")
                    session.key("down")
                    self.assertEqual((session.state.stage_id, session.state.info), (gone, False))
                    painted = self.painted(session, 8, 60)
                    self.assertEqual(painted.lines[painted.selected], absent)
                    # Down again has nowhere to go and loses nothing.
                    session.key("down")
                    painted = self.painted(session, 8, 60)
                    self.assertEqual(painted.lines[painted.selected], absent)

    def test_parked_details_scroll_over_the_same_lines_they_paint(self):
        # Review r4: the scroll limit left out the inserted status and
        # labels, so End stopped short of the original trailing fields.
        labels = ["release-train-2026", "pushcoin", "a-label-with-hyphens", "rc.10", "now"]
        status = dict(STATUS, body="Porting the fix; " + "the verify gate is next, then the review. " * 5)
        work = dict(progress_work("work-1", labels=labels, progress=status), objective="Objective. " + "A long objective sentence. " * 12)
        session = self.session(with_works(document(), work))
        read(session)
        self.open_row(session, ("authority", "work-1"))
        for rows, columns in ((8, 60), (12, 60), (24, 80)):
            with self.subTest(rows=rows, columns=columns):
                held = session.view.job(("authority", "work-1"))
                complete = job_tui._work_details(session.view, held, columns)
                trailing = job_tui._detail_lines(held[1]["details"], columns)[-1]
                self.assertEqual(complete[-1], trailing)
                self.assertGreater(len(complete), len(job_tui._detail_lines(held[1]["details"], columns)))
                session.key("home")
                top = self.painted(session, rows, columns)
                body = len([line for line in top.lines if line in complete])
                self.assertGreater(len(complete), body, "the fixture must not fit")
                session.key("end")
                end = self.painted(session, rows, columns)
                self.assertIn(trailing, end.lines)
                self.assertEqual(session.state.pane_at, (0, len(complete) - body))
                # End is the last window exactly: one more Down changes nothing,
                # and one Up moves one line -- the keys count what is painted.
                session.key("down")
                self.assertEqual(self.painted(session, rows, columns).lines, end.lines)
                session.key("up")
                up = self.painted(session, rows, columns)
                self.assertEqual(session.state.pane_at, (0, len(complete) - body - 1))
                self.assertNotIn(trailing, up.lines)
                # Line by line from Home, every complete line is painted.
                session.key("home")
                seen_lines = {line for lines in self.every_frame(session, rows, columns, keys=("down",)) for line in lines}
                for line in complete:
                    self.assertIn(line, seen_lines)

    def test_wide_progress_text_is_wrapped_by_display_cells_and_painted_whole(self):
        # Review r4: 40 fullwidth characters are 80 cells; wrapped by code
        # points the frame held them and the window painted 29. The PAINTED
        # text is checked here, through a curses-like window, as 02Y does.
        class Terminal:
            A_NORMAL, A_REVERSE, A_BLINK, A_BOLD, A_UNDERLINE = 0, 1, 2, 4, 8
            error = RuntimeError

        class Window:
            def __init__(self, rows, columns):
                self.columns, self.rows = columns, [""] * rows

            def erase(self):
                self.rows = [""] * len(self.rows)

            def addnstr(self, row, column, text, n, attribute):
                written = text[:n]
                if job_tui.cells(written) > self.columns:
                    raise AssertionError("more cells than the window row holds: " + written)
                self.rows[row] = written

            def addstr(self, row, column, text, attribute):
                pass

            def refresh(self):
                pass

        wide = "界" * 40
        marked = "e\u0301" * 70
        for body in (wide, "Status " + wide + " end", marked, "界 " * 40 + "END"):
            status = dict(STATUS, body=body)
            job = running_job("run-1")
            job["stages"][0]["work_id"] = "work-9"
            parked = self.session(with_works(document(), progress_work("work-1", labels=["界" * 35, "now"], progress=status)))
            running = self.session(with_works(document(job), dict(progress_work("work-9", labels=["界" * 35, "now"], progress=status),
                                                                  phase="active", job_id="run-1")))
            for session, key in ((parked, ("authority", "work-1")), (running, "run-1")):
                read(session)
                self.open_row(session, key)
                session.key("home")    # 09R: a Run's information is its Phases list's first row
                for columns in (60, 61, 80):
                    with self.subTest(body=body[:8], key=key, columns=columns):
                        frame = session.frame(40, columns)
                        window = Window(40, columns)
                        job_tui.paint(window, frame, columns, Terminal)
                        # Nothing the frame holds is cut by the paint.
                        self.assertEqual(window.rows, list(frame.lines))
                        self.assertLessEqual(max(map(job_tui.cells, window.rows)), columns)
                        painted = "".join(row.strip() for row in window.rows)
                        self.assertIn("):" + body.replace(" ", ""), painted.replace(" ", ""))
                        self.assertEqual(painted.count("界"), body.count("界") + 35)
                        self.assertIn("Labels:" + "界" * 35 + ",now", painted.replace(" ", ""))

    def test_the_labels_cell(self):
        cell = job_tui._labels_cell
        self.assertEqual(cell([], 12), "")
        self.assertEqual(cell(["rc.10", "pushcoin"], 20), "rc.10 pushcoin")
        self.assertEqual(cell(["rc.10", "pushcoin", "tui", "now"], 17), "rc.10 pushcoin +2")
        self.assertEqual(cell(["rc.10", "pushcoin", "tui", "now"], 12), "rc.10 +3")
        self.assertEqual(cell(["alpha", "beta"], 6), "+2")
        self.assertEqual(cell(["alpha", "beta"], 8), "alpha +1")
        self.assertEqual(cell(["a-very-long-release-label"], 10), "a-very-lo…")
        self.assertEqual(cell(["a-very-long-release-label", "now"], 11), "+2")

    def test_index_rows_carry_the_labels_cell_after_the_title_at_every_width(self):
        works = [progress_work("work-a", name="No labels"),
                 progress_work("work-b", name="Fits", labels=["rc.10", "pushcoin"]),
                 progress_work("work-c", name="Overflows", labels=["rc.10", "pushcoin", "tui", "release-train", "now"]),
                 progress_work("work-d", name="Long one", labels=["an-extremely-long-single-release-label-name"])]
        session = self.session(with_works(document(), *works))
        read(session)
        for columns in (60, 80, 120, 200):
            with self.subTest(columns=columns):
                painted = self.painted(session, columns=columns)
                self.assertLessEqual(max(map(len, painted.lines)), columns)
                _, _, name, _, _, width = job_tui._list_layout(session.view, columns)
                self.assertGreater(width, 0)
                self.assertLessEqual(width, max(job_tui.LABELS_MIN, columns // 4))
                top = next(index for index, line in enumerate(painted.lines) if line.startswith("  ID "))
                header = painted.lines[top]
                at = 6 + name + 2
                self.assertEqual(header[at], "L", header)
                rows = dict(zip(("No labels", "Fits", "Overflows", "Long one"), painted.lines[top + 2:top + 6]))
                self.assertEqual(rows["No labels"][at:at + width].strip(), "")
                for title, work in zip(("Fits", "Overflows", "Long one"), works[1:]):
                    shown = rows[title][at:at + width].strip()
                    self.assertEqual(shown, job_tui._labels_cell(work["labels"], width), (title, rows[title]))
                    words = shown.split()
                    hidden = int(words[-1][1:]) if words and words[-1].startswith("+") else 0
                    whole = [one for one in words if not one.startswith("+") and not one.endswith("…")]
                    self.assertEqual(whole, work["labels"][:len(whole)])
                    self.assertEqual(len(words) - (1 if hidden else 0) + hidden, len(work["labels"]), shown)
        # A view with no labels anywhere has no LABELS column at all.
        plain = self.session(with_works(document(), progress_work("work-x", name="Plain")))
        read(plain)
        self.assertEqual(job_tui._list_layout(plain.view, 120)[-1], 0)
        self.assertNotIn("LABELS", self.text(plain, columns=120))


MEMINFO = "MemTotal:       67108864 kB\nMemFree:         1000000 kB\nMemAvailable:   39594230 kB\nHugePages_Total:       0\n"


class HostPart(Case):
    """098 Part A (owner 2026-12-22): every page title carries the host's load
    and memory between the page's own words and the version line, read with
    `os.getloadavg()` and /proc/meminfo on the refresh tick and fitted by the
    title's rungs; an unreadable source omits its piece and never fails the paint."""

    NUMBER = release_fixture.EXAMPLES[1]
    VERSION = "baton " + NUMBER + " (3c0dd082, dirty)"

    def test_the_full_and_short_forms_from_injected_readers(self):
        forms = job_tui.host_forms(load=lambda: (3.42, 2.1, 1.875), meminfo=lambda: MEMINFO)
        self.assertEqual(forms, ("load 3.42 2.10 1.88 · mem 41% (26/64 GB)", "load 3.42 · mem 41%"))

    def test_an_unreadable_source_omits_its_piece(self):
        def broken():
            raise OSError("no /proc here")
        load = lambda: (1.0, 2.0, 3.0)
        self.assertEqual(job_tui.host_forms(load=load, meminfo=broken), ("load 1.00 2.00 3.00", "load 1.00"))
        self.assertEqual(job_tui.host_forms(load=load, meminfo=lambda: "MemTotal: 1 kB\n"), ("load 1.00 2.00 3.00", "load 1.00"))
        self.assertEqual(job_tui.host_forms(load=load, meminfo=lambda: "garbage"), ("load 1.00 2.00 3.00", "load 1.00"))
        self.assertEqual(job_tui.host_forms(load=load, meminfo=lambda: "MemTotal: 0 kB\nMemAvailable: 0 kB\n"), ("load 1.00 2.00 3.00", "load 1.00"))
        self.assertEqual(job_tui.host_forms(load=broken, meminfo=lambda: MEMINFO), ("mem 41% (26/64 GB)", "mem 41%"))
        self.assertEqual(job_tui.host_forms(load=broken, meminfo=broken), ())

    def test_a_cut_second_row_still_ends_at_the_last_cell(self):
        """09Q review r1: `09Q ` and 34 double-width characters at 60 columns: the cut row 2 is right-justified by
        display cells, never one cell short."""
        for words in ("09Q " + "界" * 34, "09Q " + "界" * 33 + "x", "w" * 80):
            with self.subTest(words=words[:6]):
                row = job_tui._header(job_tui.State(), words, 60)[1]
                self.assertEqual(job_tui.cells(row), 60, row)
                self.assertTrue(row.endswith("…") and row.lstrip().startswith(words[:4]), row)

    def test_full_short_and_omitted_by_width_before_the_version_is_shortened(self):
        """09Q: on header row 1, right-justified after the tabs: the host shortens and goes, then the version
        shortens and goes; the tabs stay whole while they fit."""
        state = job_tui.State(version=self.VERSION, host=("load 3.42 2.10 1.88 · mem 41% (26/64 GB)", "load 3.42 · mem 41%"))
        bar = "[J Jobs][W Workers][? Help]"
        full = "load 3.42 2.10 1.88 · mem 41% (26/64 GB) | " + self.VERSION
        short = "load 3.42 · mem 41% | " + self.VERSION
        commit = "baton " + self.NUMBER + " (3c0dd082)"
        need = lambda right: len(bar) + 2 + len(right)
        for columns, right in ((need(full) + 30, full), (need(full), full), (need(full) - 1, short), (need(short), short),
                               (need(short) - 1, self.VERSION), (need(self.VERSION), self.VERSION),
                               (need(self.VERSION) - 1, commit), (need("baton " + self.NUMBER), "baton " + self.NUMBER),
                               (need("baton " + self.NUMBER) - 1, ""), (len(bar), "")):
            with self.subTest(columns=columns):
                self.assertEqual(job_tui._header(state, "3 Jobs", columns)[0], justified(bar, right, columns) if right else bar)
        # The tabs are never cut for it; only a row narrower than the tabs cuts them.
        self.assertEqual(job_tui._header(state, "3 Jobs", len(bar) + 3)[0], bar)
        self.assertEqual(job_tui._header(state, "3 Jobs", len(bar) - 1)[0], bar[:len(bar) - 2] + "…")
        # The host never moves to row 2, whatever the width.
        self.assertEqual(job_tui._header(state, "3 Jobs", 200)[1], justified("", "3 Jobs", 200))

    def test_the_session_reads_it_on_each_refresh_tick_and_paints_it_in_every_title(self):
        reads = []
        def host():
            reads.append(1)
            return job_tui.host_forms(load=lambda: (len(reads), 0.5, 0.25), meminfo=lambda: MEMINFO)
        self.fed = Fed(document(queued_job("queued-job")))
        session = job_tui.Session(self.fed, clock=lambda: 100.0, wall=lambda: EPOCH, host=host)
        self.addCleanup(session.close)
        self.assertEqual(len(reads), 1)                      # read at start, held in state like the version
        read(session)
        self.assertEqual(len(reads), 2)
        session.frame(24, 200)
        self.assertEqual(len(reads), 2)                      # a repaint reads nothing
        self.assertTrue(session.frame(24, 200).lines[0].endswith("  load 2.00 0.50 0.25 · mem 41% (26/64 GB)"))   # 09Q: right-justified on row 1
        for name in ("open", "command"):
            session.key(name)
        session.key("text:workers")
        session.key("open")
        self.assertIn("  load 2.00 0.50 0.25 · mem 41%", session.frame(24, 200).lines[0])
        session.key("help")
        self.assertIn("load", job_tui.HELP)
        self.assertIn("MemTotal - MemAvailable", job_tui.HELP)

    def test_an_unreadable_host_never_fails_the_paint(self):
        def broken():
            raise OSError("unreadable")
        session = job_tui.Session(Fed(document(queued_job("queued-job"))), clock=lambda: 100.0, wall=lambda: EPOCH,
                                  host=lambda: job_tui.host_forms(load=broken, meminfo=broken))
        self.addCleanup(session.close)
        read(session)
        line = "".join(session.frame(24, 200).lines[:2])
        self.assertNotIn("load", line)
        self.assertNotIn("mem", line)


class LabelRegex(Case):
    """098 Part B (owner 2026-12-22): each +include/-exclude label term is a
    regular expression matched against the WHOLE label (`re.fullmatch`); an
    invalid pattern filters nothing and says so on the filter line."""

    LABELS = {"work-a": ["14.5"], "work-b": ["14.4"], "work-c": ["later"], "work-d": ["pc"], "work-e": ["drift"],
              "work-f": ["14"], "work-g": ["pcx"]}

    def setUp(self):
        self.session_ = self.session(with_works(document(), *(progress_work(key, labels=value, name="Job " + key)
                                                              for key, value in self.LABELS.items())))
        read(self.session_)

    def kept(self, expression):
        view = job_tui.label_view(self.session_.view, expression)
        return sorted(job_tui.job_identity(one) for one in view.jobs)

    def test_plain_words_match_whole_labels(self):
        self.assertEqual(self.kept("later"), ["work-c"])
        self.assertEqual(self.kept("+pc"), ["work-d"])            # whole label: not pcx
        self.assertEqual(self.kept("-pc"), sorted(set(self.LABELS) - {"work-d"}))
        self.assertEqual(self.kept("14"), ["work-f"])

    def test_a_regex_include_selects_every_matching_label(self):
        self.assertEqual(self.kept("14\\..*"), ["work-a", "work-b"])
        self.assertEqual(self.kept("14.*"), ["work-a", "work-b", "work-f"])

    def test_a_regex_exclude_drops_every_matching_label(self):
        self.assertEqual(self.kept("-14.*"), ["work-c", "work-d", "work-e", "work-g"])
        self.assertEqual(self.kept("14.* -14\\.4"), ["work-a", "work-f"])

    def test_alternation_selects_either(self):
        self.assertEqual(self.kept("pc|drift"), ["work-d", "work-e"])

    def test_a_pattern_the_parser_overflows_on_filters_nothing_and_never_ends_the_session(self):
        # Review r1: `re.compile` raises OverflowError, not re.error, for this one.
        self.assertEqual(self.kept("a{4294967296}"), sorted(self.LABELS))
        session = self.session_
        session.key("labels")
        for char in "a{4294967296}":
            session.key("text:" + char)
        session.key("open")
        self.assertIn("Labels: invalid regex, filtering nothing (L edit): 'a{4294967296}'", self.text(session, columns=120))

    def test_question_mark_help_names_the_label_regex_and_the_host_at_60_and_80_columns(self):
        # Review r1: the `?` answer was cut before these at 60x24 and 80x24.
        session = self.session_
        session.key("help")
        for columns in (60, 80):
            with self.subTest(columns=columns):
                # 09R: `?` opens the Help tab; its legend is read by paging, never cut.
                session.key("home")
                pages = []
                for _ in range(100):
                    pages.extend(self.painted(session, 24, columns).lines)
                    session.key("pgdn")
                said = " ".join(line.strip() for line in pages)
                for words in ("regex, whole label", "MemTotal - MemAvailable", "team and project"):
                    self.assertIn(words, said)

    def test_an_invalid_pattern_filters_nothing_and_says_so_on_the_filter_line(self):
        self.assertEqual(self.kept("14("), sorted(self.LABELS))
        self.assertEqual(self.kept("later -[x"), sorted(self.LABELS))
        session = self.session_
        session.key("labels")
        self.assertIn("Labels (+include -exclude; regex, whole label): ", self.text(session, columns=120))
        for char in "14(":
            session.key("text:" + char)
        session.key("open")
        text = self.text(session, columns=120)
        self.assertIn("Labels: invalid regex, filtering nothing (L edit): '14(': missing ), unterminated subpattern", text)
        self.assertEqual(len(session.view.jobs), len(self.LABELS))
        # Review r1: a long malformed expression keeps the warning whole at 60 columns.
        long = "+release-14\\.[0-9]+ -drift -pc +(unterminated"
        session.key("labels")
        for _ in session.state.draft:
            session.key("erase")
        for char in long:
            session.key("text:" + char)
        session.key("open")
        self.assertEqual(session.state.labels, long)
        line = next(one for one in self.painted(session, columns=60).lines if one.startswith("Labels"))
        self.assertTrue(line.startswith("Labels: invalid regex, filtering nothing (L edit): "), line)
        self.assertEqual(len(session.view.jobs), len(self.LABELS))
        self.assertIn("regex matched against the whole label",
                      dict(job_tui.BINDINGS[job_tui.LIST])["L"])
        self.assertIn("regex, whole label", job_tui.HELP)


class TeamAndProjectHeader(Case):
    """098 Part C (owner 2026-12-22: one instance = one team = one project):
    the Job rows carry no `project | team` cell; every page title names the
    team and project once, from the instance catalog, fitted by the title's
    rungs and never cutting the page's own title."""

    def doc(self):
        from baton_v12.job_manager import project_views
        bound = dict(schema=project_views.SCHEMA, state="bound", project_id="proj-1", team_id="team-1",
                     project_name="pc-app", team_name="PushCoin")
        doc = document(dict(queued_job("aaaa1111-0000-4000-8000-000000000001"), display_name="Fix it", project_binding=bound))
        doc["project_catalog"] = dict(state="available", projects=[dict(project_uuid="proj-1", display_name="pc-app", team_uuid="team-1")],
                                      teams=[dict(team_uuid="team-1", display_name="PushCoin")])
        return doc

    def test_rows_carry_no_project_or_team_and_the_header_names_both(self):
        session = self.session(self.doc())
        read(session)
        lines = self.painted(session, columns=200).lines
        self.assertEqual(lines[1], justified("", "1 Job · 0 need a decision | PushCoin · pc-app", 200))   # 09Q: row 2, right-justified
        self.assertNotIn("PushCoin", lines[0])
        self.assertNotIn("team ", lines[1])
        self.assertNotIn("project ", lines[1])
        row = next(line for line in lines if "Fix it" in line)
        for word in ("pc-app", "PushCoin", " | "):
            self.assertNotIn(word, row)
        header = next(line for line in lines if line.startswith("  ID "))
        self.assertNotIn("PROJECT", header)
        self.assertNotIn("TEAM", header)
        self.assertEqual(job_tui.site_forms(self.doc()), ("PushCoin · pc-app",))
        # The Job keeps its own binding, and its Details still name its project.
        session.key("open")
        lines = self.painted(session, columns=200).lines
        self.assertTrue(words(lines).startswith("Fix it   ") and words(lines).endswith(" | PushCoin · pc-app"), lines[:2])
        self.assertNotIn("pc-app", words(lines).split(" | ")[0])
        session.key("home")    # 09R: the Job's information is the Phases list's first row
        self.assertIn("  Project: pc-app · Team: PushCoin", self.painted(session, columns=200).lines)
        # No readable catalog: no header part.
        self.assertEqual(job_tui.site_forms(dict(self.doc(), project_catalog=dict(state="unavailable", reason="x"))), ())
        self.assertEqual(job_tui.site_forms(None), ())
        # Review r1: a malformed teams list names no team and fails nothing; a name is one terminal-safe line.
        malformed = self.doc()
        malformed["project_catalog"]["teams"] = 1
        self.assertEqual(job_tui.site_forms(malformed), ("pc-app",))
        odd = self.doc()
        odd["project_catalog"]["teams"][0]["display_name"] = "Push\nCoin"
        self.assertEqual(job_tui.site_forms(odd), ("Push\\nCoin · pc-app",))
        odd["project_catalog"]["teams"] = 1
        self.fed.next = odd
        read(session)
        self.assertTrue(self.painted(session, columns=200).lines[1].endswith(" | pc-app"))

    def test_narrow_terminals_drop_the_header_part_before_the_page_title(self):
        """09Q: each row shortens on its own. Row 1: the host goes, then the version shortens, then goes; the tabs
        stay. Row 2: the team and project go, then the counts take their shorter form; the counts never go."""
        number = release_fixture.EXAMPLES[1]
        state = job_tui.State(version="baton " + number + " (3c0dd082)", site=("PushCoin · pc-app",),
                              host=("load 1.00 1.00 1.00 · mem 10% (6/64 GB)", "load 1.00 · mem 10%"))
        bar = "[J Jobs][W Workers][? Help]"
        counts = ("1 Job · 0 need a decision · 0 without a Run", "1 Job · 0 to decide · 0 no Run")
        widths = range(200, len(counts[1]) - 1, -1)
        tried = [job_tui._header(state, counts, columns) for columns in widths]
        self.assertEqual([len(two) for _, two in tried], list(widths))
        self.assertTrue(all(one.startswith(bar) for one, _ in tried))
        self.assertEqual(list(dict.fromkeys(one[len(bar):].strip() for one, _ in tried)),
                         ["load 1.00 1.00 1.00 · mem 10% (6/64 GB) | baton " + number + " (3c0dd082)",
                          "load 1.00 · mem 10% | baton " + number + " (3c0dd082)",
                          "baton " + number + " (3c0dd082)", "baton " + number, ""])
        self.assertEqual(list(dict.fromkeys(two.strip() for _, two in tried)),
                         [counts[0] + " | PushCoin · pc-app", counts[0], counts[1]])
        # Right-justified at every width: each row ends at the terminal's last cell.
        for columns in (200, 120, 100, 80, 60):
            one, two = job_tui._header(state, counts, columns)
            with self.subTest(columns=columns):
                self.assertEqual(len(two), columns)
                self.assertTrue(len(one) == columns or one == bar, one)
        # Row 2 narrower than even the short counts: cut, never dropped.
        self.assertEqual(job_tui._header(state, counts, 10)[1], counts[1][:9] + "…")
        session = self.session(self.doc())
        read(session)
        lines = self.painted(session, columns=60).lines
        self.assertTrue(lines[0].startswith(bar), lines[0])
        self.assertEqual(lines[1], justified("", "1 Job · 0 need a decision | PushCoin · pc-app", 60))   # row 2 has room for both


class MailColumn(Case):
    """09W (owner 2026-12-23): the Jobs list's MAIL column, `total/new` (e.g. 3/1) in the cells the
    team and project gave back (098): total every mail message of the Job, in and out; new the incoming ones no reply
    of ours answers. Blank without mail; the cell blinks while new > 0 and stops once answered. `f` lists only the
    Jobs with new mail, whatever the label filter; the header says "N for us"."""

    def doc(self, new=1):
        run = running_job("run-r")
        run["stages"][0]["work_id"] = "work-r"
        asked = dict(progress_work("work-a", labels=("later",), name="Asked"), display_id="0AA", mail=dict(total=3, new=new, waiting=0))
        quiet = dict(progress_work("work-q", labels=("later",), name="Quiet"), display_id="0QQ")
        running = dict(progress_work("work-r", labels=("14.6",), name="Running"), phase="active", job_id="run-r",
                       display_id="0RR", mail=dict(total=2, new=0, waiting=1))
        return self.composed(with_works(document(run), asked, quiet, running))

    @staticmethod
    def composed(doc, mailbox=None):
        """The snapshot as the shared status read publishes it: with its one instance `mail` member."""
        from baton_v12.job_manager import work_views
        member = work_views.mail_member(doc, mailbox)
        return dict(doc, mail=member) if member is not None else doc

    def row(self, lines, name):
        return next(line for line in lines if name in line and not line.startswith("  ID "))

    def test_the_mail_column_counts_total_and_new_and_blinks_only_while_mail_is_new(self):
        session = self.session(self.doc())
        read(session)
        painted = self.painted(session, columns=160)
        header = next(line for line in painted.lines if line.startswith("  ID "))
        at = header.index("MAIL")
        self.assertLess(header.index("JOB"), at)
        asked, quiet, running = (self.row(painted.lines, name) for name in ("Asked", "Quiet", "Running"))
        self.assertEqual(asked[at:at + 4], "3/1 ")
        self.assertEqual(running[at:at + 4], "2/0 ")
        self.assertEqual(quiet[at:at + 4], "    ")
        row = painted.lines.index(asked)
        self.assertEqual(painted.pulse, ((row, at, at + 3),))
        self.assertTrue(painted.lines[1].strip().startswith("3 Jobs · 0 need a decision · 2 without a Run · 1 for us"), painted.lines[1])
        # Answered: the same counts' cell stays, and nothing blinks or is for us.
        self.fed.next = self.doc(new=0)
        read(session)
        painted = self.painted(session, columns=160)
        self.assertIn("3/0", self.row(painted.lines, "Asked"))
        self.assertEqual(painted.pulse, ())
        self.assertNotIn("for us", painted.lines[1])
        # No Job with mail: no column.
        plain = self.doc()
        for work in plain["works"]:
            work.pop("mail", None)
        plain.pop("mail")
        self.fed.next = self.composed(plain)
        read(session)
        self.assertFalse(any("MAIL" in line for line in self.painted(session, columns=160).lines))

    def test_the_header_reads_the_one_member_and_its_unavailable_form_shows_no_count(self):
        """Review r3 C-b: the header reads the snapshot's one instance `mail` member as the shared read composed it,
        never recounting; a replayed snapshot whose member says `unavailable` renders "mail unknown", no count."""
        mailbox = dict(team="ours", waiting_intake=1, bad=0, unconfirmed=0)
        doc = self.composed(with_works(document(), dict(progress_work("work-q", name="Quiet"), display_id="0QQ")), mailbox)
        self.assertEqual(doc["mail"], dict(mailbox, for_us=0, jobs=0, waiting=0, held_unhandled=0))
        session = self.session(doc)
        read(session)
        head = self.painted(session, columns=160).lines[1]
        self.assertNotIn("for us", head)
        self.assertIn("· 1 waiting intake", head)
        unknown = self.doc()
        unknown["mail"] = dict(team="ours", unavailable="mailbox unreadable: bad configuration")
        self.fed.next = json.loads(json.dumps(unknown))
        read(session)
        head = self.painted(session, columns=160).lines[1]
        self.assertIn("mail unknown", head)
        self.assertNotIn("for us", head)
        # Review r4: `f` with mail unknown says so, never "no Jobs with new mail".
        quiet = self.doc(new=0)
        quiet["mail"] = dict(unknown["mail"])
        self.fed.next = quiet
        read(session)
        session.key("for-us")
        shown = "\n".join(self.painted(session, columns=160).lines)
        self.assertIn("mail unknown: mailbox unreadable: bad configuration (f shows every Job)", shown)
        self.assertNotIn("no Jobs with new mail", shown)
        # Review r5: nor before a snapshot is read, nor when reading it fails (an unavailable source, bytes that are
        # not JSON): the mail state is not known, and `f` says so.
        for failing in (OSError("publisher unavailable"), b"not json"):
            with self.subTest(failing=failing):
                blind = self.session(failing)
                blind.key("for-us")
                shown = "\n".join(self.painted(blind, columns=160).lines)
                self.assertIn("Loading first snapshot", shown)
                self.assertNotIn("no Jobs with new mail", shown)
                read(blind)
                shown = "\n".join(self.painted(blind, columns=160).lines)
                self.assertIn("mail unknown: no snapshot has been read: ", shown)
                self.assertNotIn("no Jobs with new mail", shown)
        # Without its member a snapshot says nothing of mail: no surface counts it again.
        unknown.pop("mail")
        self.assertEqual(job_tui.mail_words(unknown), "")

    def test_f_lists_the_jobs_with_new_mail_whatever_the_label_filter(self):
        session = self.session(self.doc())
        read(session)
        session.state = dataclasses.replace(session.state, labels="14.6")
        names = lambda: [name for name in ("Asked", "Quiet", "Running") if any(name in line for line in self.painted(session, columns=160).lines)]
        self.assertEqual(names(), ["Running"])
        session.key("for-us")
        self.assertEqual((session.state.for_us, session.state.job_id), (True, None))
        self.assertEqual(names(), ["Asked"])
        self.assertIn("Mail: only the Jobs with new mail for us, whatever the labels (f shows every Job)", self.painted(session, columns=160).lines)
        # Its Details stay open after the mail is answered; back on the list, it is gone from the filter.
        session.key("open")
        self.fed.next = self.doc(new=0)
        read(session)
        self.assertEqual(session.state.screen, job_tui.DETAIL)
        self.assertIsNotNone(session.view.job(session.state.job_id))
        session.key("back")
        shown = "\n".join(self.painted(session, columns=160).lines)
        self.assertNotIn(job_tui.ABSENT, shown, "an answered Job leaves the list; it is no vanished selection")
        self.assertIn("no Jobs with new mail for us (f shows every Job)", shown)
        self.assertIsNone(session.state.job_id)
        session.key("for-us")
        self.assertEqual(names(), ["Running"])
        self.assertEqual(job_tui.key_name(ord("f")), "for-us")
        self.assertIn("f for us", job_tui.LIST_KEYS)
        self.assertIn("MAIL total/new", job_tui.HELP)

    def test_a_run_known_only_by_its_receipt_counts_and_filters_as_status_does(self):
        """Review r1 K: the row's Job is `job_identity` (the Run's receipt, superseded, host or stage Work), the same
        Job `work_views.for_us` and so `status --for-us` select."""
        from baton_v12.job_manager import work_views
        run = queued_job("run-x")
        from baton_v12.job_manager import project_views
        run["project_binding"] = dict(schema=project_views.SCHEMA, state="unassigned", project_id=None, receipt=dict(work_id="work-x"))
        doc = self.composed(with_works(document(run), dict(progress_work("work-x", name="Receipt"), phase="active", job_id="run-x",
                                                           display_id="0XX", mail=dict(total=2, new=2, waiting=0))))
        session = self.session(doc)
        read(session)
        self.assertIn("2/2", self.row(self.painted(session, columns=160).lines, "run-x"))
        session.key("for-us")
        self.assertEqual([job_tui.job_identity(one) for one in session.view.jobs], sorted(work_views.for_us(doc)))

    def test_the_blinking_cell_is_painted_where_it_is_shown_after_wide_characters(self):
        """Review r1 C-e: a row's MAIL cell after a name of wide characters blinks at its display column."""
        doc = self.doc()
        doc["works"][0]["display_name"] = "包丁Job"
        session = self.session(doc)
        read(session)
        painted = self.painted(session, columns=80)
        (row, start, end), = painted.pulse
        self.assertEqual(painted.lines[row][start:end], "3/1")
        window = TabBar.Window(24)
        job_tui.paint(window, painted, 80, TabBar.Terminal)
        [(column, text)] = [(column, text) for one, column, text, attribute in window.overpainted
                            if one == row and attribute & TabBar.Terminal.A_BLINK]
        self.assertEqual((column, text), (job_tui.cells(painted.lines[row][:start]), "3/1"))
        self.assertEqual(column, start + 2, "two wide characters before it")

    def test_the_count_is_mail_counts_the_messages_tab_reads(self):
        from baton_v12 import mail
        from tests.tools import test_job_rounds
        asked = test_job_rounds._mail(test_job_rounds.ASKED_ID, "2026-11-26T10:17:00.000Z", "in", "Q?")
        answer = test_job_rounds._mail(test_job_rounds.ANSWER_ID, "2026-11-26T10:18:00.000Z", "out", "A.", [test_job_rounds.ASKED_ID])
        owner = dict(seq=3, thread="main", author="baton.slaw", body="a note", recorded_at="2026-11-26T10:19:00.000Z")
        self.assertEqual(mail.counts(dict(posts=[asked, owner])), dict(total=1, new=[test_job_rounds.ASKED_ID], waiting=[]))
        self.assertEqual(mail.counts(dict(posts=[asked, answer, owner])), dict(total=2, new=[], waiting=[test_job_rounds.ANSWER_ID]))
        self.assertEqual(mail.summary(dict(posts=[asked])), dict(total=1, new=1, waiting=0))
        self.assertIsNone(mail.summary(dict(posts=[owner])))
        self.assertFalse(hasattr(job_tui, "new_mail"), "0AF: the TUI counts no mail of its own; it reads the published member")
        self.assertEqual(mail.counts(None), dict(total=0, new=[], waiting=[]))
