"""094 (owner 2026-12-22): the implementer/reviewer exchange in plain words.

One composer (`job_observation.run_rounds`) and one renderer
(`job_observation.rounds_lines`) over the recorded exchange
(`run_progress.exchange`, read by `job_status.read_rounds`): the TUI Details by
default, `d` for exactly today's diagnostics, and `job rounds J [--json]`.
The documents and recorded exchanges here are deterministic fixtures in the
shapes the status read and `run_progress.exchange` produce; the file reads of
`run_progress.findings_text` run on case-owned temporary files. No engine,
provider, network or shared resource.
"""
import contextlib
import copy
import dataclasses
import re
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from baton_v12.job_manager import run_progress
from tests.tools import test_job_tui as tui
from tools import job_observation, job_rounds, job_tui

RUN = "run-094"


def _words(count, tag):
    """A long paragraph whose every word is distinct, so a lost or reordered word is visible."""
    return " ".join("%s%04d" % (tag, index) for index in range(count))


IMPLEMENTER_ONE = "candidate: first try (3 changed path(s))"
NOTES_ONE = "Summary\n\n" + _words(400, "noteA") + "\n  indented line kept\n" + _words(30, "tailA")
IMPLEMENTER_TWO = "candidate: the candidate changed the source and its own verification passed (2 changed path(s))"
FINDINGS_ONE = "F1 " + _words(600, "findA") + "\n\nF2 " + _words(250, "findB")
FINDINGS_TWO = "Accepted. " + _words(80, "findC")
CITING = "Changes requested. See attachments/review.md for locations and corrections."
REVIEW_MD = "harness.py:1 prints the wrong text\nRequired: print 'round two'.\n" + _words(120, "attD")


def _stage(kind, attempts, state="completed"):
    return {"stage_id": RUN + "/" + kind, "state": state, "kind": kind, "attempt_id": attempts[-1],
            "episode": len(attempts), "gates": [],
            "episodes": [{"attempt_id": one, "episode": index + 1, "ended_at": None,
                          "ended_state": None if index == len(attempts) - 1 else "superseded-by-correction"}
                         for index, one in enumerate(attempts)],
            "provider_sessions": [{"attempt_id": one, "worker_id": "worker-" + one, "outcome": "fresh", "reason": "first turn",
                                   "cost_microusd": 1230000 * (index + 1), "cost_state": "measured",
                                   "elapsed_ms": 492000, "elapsed_state": "measured"} for index, one in enumerate(attempts)],
            "allocation": {"assignment_id": attempts[-1], "episode": len(attempts)},
            "served_by": {"provider": "claude", "model": "opus@high"}}


def run_job():
    """A Run with two implementation and two review rounds."""
    return {"job_id": RUN, "display_name": "rounds", "stages": [
        _stage("implementation", ["impl-1", "impl-2"]), _stage("review", ["review-1", "review-2"])]}


def _attempt(attempt, episode, opened, ended, ending, **handed):
    return dict({"attempt_id": attempt, "episode": episode, "opened_at": opened, "ended_at": ended,
                 "ending": ending, "problem": None}, **handed)


def ran(stage, started, ended):
    """09R: the stage's current attempt's attributed provider invocation (`stage_timing`'s evidence), from
    `started` to `ended` (None: still running)."""
    attempt = stage["attempt_id"]
    stage["exchange"] = {"command": {"sequence_id": "seq-" + attempt, "command_digest": "digest-" + attempt},
                         "invocation": {"attempt_id": attempt, "operation": "work", "scope": "provider-process",
                                        "sequence_id": "seq-" + attempt, "command_digest": "digest-" + attempt,
                                        "started_at": started, "deadline_at": "2026-11-26T11:59:00.000Z", "ended_at": ended}}
    return stage


def recorded(findings_two=None, opened_two="2026-11-26T10:30:00.000Z", review_opened="2026-11-26T10:09:00.000Z"):
    """The recorded exchange `run_progress.exchange` returns for `run_job()`: the review's first findings cite
    the attachment its retained response carries; the second implementation was delivered the mail at launch."""
    return {"job_id": RUN, "stages": [
        {"stage_id": RUN + "/implementation", "kind": "implementation", "review": False, "producer": True, "judges": None, "attempts": [
            _attempt("impl-1", 1, "2026-11-26T10:00:00.000Z", "2026-11-26T10:08:00.000Z", "superseded-by-correction", delivered=[],
                     report={"recap": IMPLEMENTER_ONE, "files": [{"name": "attachments/notes.md", "text": NOTES_ONE, "problem": None}],
                             "problem": None}),
            _attempt("impl-2", 2, "2026-11-26T10:20:00.000Z", None, None, delivered=[ASKED_ID],
                     report={"recap": IMPLEMENTER_TWO, "files": [], "problem": None})]},
        {"stage_id": RUN + "/review", "kind": "review", "review": True, "producer": False, "judges": "implementation", "attempts": [
            _attempt("review-1", 1, review_opened, "2026-11-26T10:15:00.000Z", None, delivered=[],
                     verdicts=[{"verdict_id": "verdict-1", "disposition": "changes-requested", "recorded_at": "2026-11-26T10:15:00.000Z",
                                "reviewed_attempt": "impl-1",
                                "findings": {"path": "/custody/review-1/findings/findings.txt", "text": FINDINGS_ONE + "\n" + CITING, "problem": None}}],
                     report={"recap": None, "problem": None, "files": [
                         {"name": "attachments/review.md", "text": REVIEW_MD, "problem": None},
                         {"name": "attachments/reproduce.py", "text": None, "problem": "retained evidence unreadable at /custody/review-1/r1 for sha256:00"}]}),
            _attempt("review-2", 2, opened_two, None, None, delivered=[],
                     verdicts=[{"verdict_id": "verdict-2", "disposition": "accepted", "recorded_at": "2026-11-26T10:35:00.000Z",
                                "reviewed_attempt": "impl-2",
                                "findings": findings_two or {"path": "/custody/review-2/findings/findings.txt", "text": FINDINGS_TWO,
                                                             "problem": None}}],
                     report={"recap": None, "files": [], "problem": None})]}]}


class Source(tui.Fed):
    """A fed status source that also reads the selected Run's recorded exchange."""

    def __init__(self, first, exchange):
        super().__init__(first)
        self.exchange = exchange
        self.asked = []

    def read_rounds(self, job_id):
        self.asked.append(job_id)
        if isinstance(self.exchange, BaseException):
            raise self.exchange
        return copy.deepcopy(self.exchange)


def _flat(lines):
    """Every word painted, in order: indentation and wrapping removed."""
    return " ".join(" ".join(lines).split())


def _expected(*texts):
    return [" ".join(text.split()) for text in texts]


class Details(tui.Case):
    def opened(self, exchange=None, columns=100):
        self.clocks = tui.Clocks()
        self.fed = Source(tui.document(run_job()), recorded() if exchange is None else exchange)
        session = job_tui.Session(self.fed, clock=lambda: self.clocks.now, wall=lambda: self.clocks.wall)
        tui.read(session)
        session.key("open")
        tui.read(session)
        return session

    def phase_lines(self, session, columns, stage=None):
        """09R: the Phases pane's lines of every step (or of one phase's steps) in list order, exactly as the pane
        lays the selected step out (`_step_blocks`)."""
        view, state = session.view, session.state
        held = view.job(state.job_id)
        steps, story = job_tui._steps(view, held)
        return [line for one in steps if stage is None or one["phase"]["stage_id"] == RUN + "/" + stage
                for block in job_tui._step_blocks(state, view, held, one, steps, columns, story) for line in block]

    def test_two_rounds_render_every_report_and_finding_whole_in_order(self):
        session = self.opened()
        self.assertEqual(self.fed.asked[-1], RUN, "Details read the selected Run's rounds")
        self.assertFalse(session.state.diagnostics, "plain words are the default")
        for columns in (60, 100, 160):
            lines = self.phase_lines(session, columns)
            self.assertTrue(all(job_tui.cells(line) <= columns for line in lines), columns)
            self.assertFalse(any(line.endswith("…") for line in lines[1:]), "nothing below the head line is cut")
            flat = _flat(lines)
            # 09R: one step per attempt, each its Asked then its Result; findings are numbered, one block each.
            numbered = ("Finding 1 F1 " + _words(600, "findA"), "Finding 2 F2 " + _words(250, "findB"))
            pieces = _expected("#1 implementation (role) · ended · round 1", IMPLEMENTER_ONE, NOTES_ONE,
                               "#2 review (role) · ended · round 1", "Judge the result of #1", "Verdict: changes requested",
                               *numbered, CITING, "attachments/review.md:", REVIEW_MD,
                               "attachments/reproduce.py not shown: retained evidence unreadable at /custody/review-1/r1",
                               "#3 implementation (role)", "round 2", "The corrections #2 review (role) requested", *numbered,
                               IMPLEMENTER_TWO, "#4 review (role)", "Verdict: accepted", FINDINGS_TWO)
            at = 0
            for piece in pieces:
                found = flat.find(piece, at)
                self.assertGreaterEqual(found, 0, (columns, piece[:60]))
                at = found + len(piece)
            self.assertIn("Implementer: 8m 12s, $1.23, replaced by a correction round", flat)
            self.assertIn("Review: 8m 12s, $2.46, accepted", flat)
        row = tui.seen(tui.document(run_job()), RUN)["phases"][0]["row_position"]
        self.assertIn("#3 implementation (role) · " + row + " · round 2 · claude opus@high", self.phase_lines(session, 160, "implementation"))
        # The review phase tells the same exchange.
        self.assertIn(_expected("Finding 1 F1 " + _words(600, "findA"))[0], _flat(self.phase_lines(session, 100, "review")))

    def test_the_painted_screen_scrolls_to_the_last_finding(self):
        """The scroll limit measures the lines the paint lays out, under the phase's own (long) label too: each
        phase of the list, read in its pane to the end, paints every finding, and the last line is reachable."""
        long = "Code implementation of the whole feature, named by its template"
        for columns, label in ((80, None), (80, long), (60, long)):
            with self.subTest(columns=columns, label=label), contextlib.ExitStack() as stack:
                if label:
                    stack.enter_context(mock.patch.object(job_tui, "_phase_label", return_value=label))
                session = self.opened()
                painted = []
                session.key("home")
                for _ in range(4):
                    session.key("down")
                    session.key("open")
                    self.assertEqual(session.state.focus, "pane")
                    last = None
                    for _ in range(3000):
                        frame = session.frame(24, columns).lines[:-1]
                        if frame == last:
                            break
                        painted.extend(frame)
                        last = frame
                        session.key("down")
                    session.key("back")
                    self.assertEqual(session.state.focus, "list")
                flat = _flat(painted)
                for piece in _expected(NOTES_ONE, FINDINGS_ONE, REVIEW_MD, FINDINGS_TWO):
                    self.assertIn(piece.split()[-1], flat)
                self.assertEqual(_flat(last).split()[-1], _expected(FINDINGS_TWO)[0].split()[-1],
                                 "the last line of the last phase is reachable")

    def test_a_review_belongs_to_the_round_of_the_attempt_it_judged(self):
        """Equal opening instants: the verdict's reviewed checkpoint, not the clock, places the review."""
        exchange = recorded(opened_two="2026-11-26T10:20:00.000Z")
        exchange["stages"][1]["attempts"][0]["opened_at"] = "2026-11-26T10:20:00.000Z"
        doc = tui.document(run_job())
        rounds = job_observation.run_rounds(doc, doc["jobs"][0], exchange)
        self.assertEqual([[one["attempt"] for one in round_["attempts"]] for round_ in rounds["exchanges"][0]["rounds"]],
                         [["impl-1", "review-1"], ["impl-2", "review-2"]])
        for one in exchange["stages"][1]["attempts"]:
            one["verdicts"][0]["reviewed_attempt"] = None
        rounds = job_observation.run_rounds(doc, doc["jobs"][0], exchange)
        self.assertEqual([[one["attempt"] for one in round_["attempts"]] for round_ in rounds["exchanges"][0]["rounds"]],
                         [["impl-1"], ["impl-2", "review-1", "review-2"]], "without one, the opening instants decide")

    def test_unmeasured_time_is_said_not_derived_from_the_opening(self):
        """A review episode opens when the phase is submitted, so its opened-to-ended span is no duration."""
        doc = tui.document(run_job())
        doc["jobs"][0]["stages"][1]["provider_sessions"] = []
        rounds = job_observation.run_rounds(doc, doc["jobs"][0], recorded())
        reviews = [one for round_ in rounds["exchanges"][0]["rounds"] for one in round_["attempts"] if one["kind"] == "review"]
        self.assertEqual([one["duration"] for one in reviews], ["time not measured"] * 2)
        self.assertEqual(reviews[0]["opened_at"], "2026-11-26T10:09:00.000Z")

    def test_d_toggles_exactly_todays_diagnostics(self):
        session = self.opened()
        plain = session.frame(200, 200).lines
        self.assertIn(" d diagnostics ", session.frame(200, 200).lines[-1])
        session.key("diagnostics")
        self.assertTrue(session.state.diagnostics)
        shown = session.frame(200, 200).lines
        view, state = session.view, session.state
        held = view.job(state.job_id)
        phase = next(one for one in held[1]["phases"] if one["stage_id"] == state.stage_id)
        # 09R: the selected phase's pane is exactly today's diagnostic block of that phase.
        block = job_tui._phase_block(phase, True, 200, label=phase["phase_label"], label_width=len(phase["phase_label"]))
        at = shown.index(block[0])
        self.assertEqual(list(shown[at:at + len(block)]), block, "the selected phase is exactly today's diagnostic block")
        self.assertNotIn(_expected(FINDINGS_ONE)[0][:40], _flat(shown))
        session.key("diagnostics")
        self.assertFalse(session.state.diagnostics)
        self.assertEqual(session.frame(200, 200).lines, plain)
        self.assertEqual(job_tui.key_name(ord("d")), "diagnostics")
        help_lines = job_tui._help_lines(job_tui.State(help_from=job_tui.DETAIL), 100)
        self.assertTrue(any(line.strip().startswith("d ") and "diagnostics" in line for line in help_lines))
        self.assertTrue(job_tui.HELP.startswith("d (in a Run's Details): show or hide every diagnostic"))
        session.key("help")    # 09R: ? opens the Help tab; its legend is reached by paging at 60x8
        small = []
        for _ in range(200):
            small.extend(session.frame(8, 60).lines[:-1])
            session.key("pgdn")
        self.assertIn("d (in a Run's Details): show or hide every", _flat(small), "the d binding is read at 60x8")

    def test_long_findings_wrap_without_loss_at_60_columns(self):
        long = "x" * 150 + " " + _words(300, "wrap") + " " + "長" * 70
        exchange = recorded({"path": "/custody/review-2/findings/findings.txt", "text": long, "problem": None})
        lines = self.phase_lines(self.opened(exchange), 60)
        self.assertTrue(all(job_tui.cells(line) <= 60 for line in lines))
        joined = "".join("".join(lines).split())
        self.assertIn("".join(long.split()), joined)

    def test_a_missing_or_unreadable_file_is_said_with_its_path(self):
        missing = {"path": "/custody/review-2/findings/findings.txt", "text": None, "problem": "the file is missing"}
        exchange = recorded(missing)
        exchange["stages"][0]["attempts"][0]["report"]["files"][0] = {"name": "attachments/notes.md", "text": None,
                                                                    "problem": "the file cannot be read (Permission denied)"}
        exchange["stages"][0]["attempts"][1]["problem"] = "refused: no checkpoint verdict"
        flat = _flat(self.phase_lines(self.opened(exchange), 100))
        self.assertIn("Findings not shown: the file is missing — /custody/review-2/findings/findings.txt", flat)
        self.assertIn("attachments/notes.md not shown: the file cannot be read (Permission denied)", flat)
        self.assertIn("Its records could not be read: refused: no checkpoint verdict", flat)
        self.assertIn(_expected("Finding 1 F1 " + _words(600, "findA"))[0], flat, "the rest of the exchange is still shown")

    def test_plain_details_keep_what_the_owner_must_do(self):
        command = "baton-v12-stack run start-phase " + RUN + " --phase review --request-id ID"
        facts = ["Full Job ID: 0123abcd-W1", "Pending action: review: Owner Start required",
                 job_observation.COMMAND_FACT + command, "attempt 2 context fresh (first turn)",
                 "No progress: 2 round(s) at cost tier 1", job_observation.COMMAND_FACT + command + " --tier 2"]
        self.assertEqual(job_observation.owner_facts(facts), facts[1:3] + facts[4:])
        session = self.opened()
        view, state = session.view, session.state
        held = view.job(state.job_id)
        phase = dict(held[1]["phases"][0], facts=facts)
        lines = job_tui._phase_notes(phase, 200, "  ")    # 09R: under the selected phase's head line in its pane
        self.assertIn("  Pending action: review: Owner Start required", lines)
        self.assertIn("  " + job_observation.COMMAND_FACT.rstrip() + " " + command, lines)
        self.assertIn("  No progress: 2 round(s) at cost tier 1", lines)
        self.assertFalse([line for line in lines if "Full Job ID" in line or "context fresh" in line], "identities and lifecycle are diagnostics")

    def test_a_reader_that_fails_never_fails_the_view(self):
        session = self.opened(OSError("the control store is gone"))
        text = "\n".join(session.frame(40, 100).lines)
        self.assertIn("Rounds not shown: the recorded rounds could not be read: OSError: the control store is gone", text)
        self.assertRegex(text, r"implementation \(role\) .* done", "the phases are still shown")

    def test_a_status_file_without_a_rounds_reader_says_how_to_get_one(self):
        session = self.session(tui.document(run_job()), diagnostics=False)
        tui.read(session)
        session.key("open")
        tui.read(session)
        self.assertIn("Rounds not shown: " + job_tui.NO_ROUNDS_SOURCE, "\n".join(session.frame(40, 120).lines))


class FindingsFile(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name, "custody dir", "findings")
        self.folder.mkdir(parents=True)
        self.locator = "file://" + str(self.folder).replace(" ", "%20")

    def test_findings_txt_is_read_whole(self):
        (self.folder / "findings.txt").write_text(FINDINGS_ONE)
        held = run_progress.findings_text(self.locator)
        self.assertEqual(held, {"path": str(self.folder / "findings.txt"), "text": FINDINGS_ONE, "problem": None})

    def test_only_report_json_gives_its_findings_member(self):
        (self.folder / "report.json").write_text(json.dumps({"schema": "baton.review-report/1", "verdict": "accepted", "findings": FINDINGS_TWO}))
        held = run_progress.findings_text(self.locator)
        self.assertEqual((held["path"], held["text"], held["problem"]), (str(self.folder / "report.json"), FINDINGS_TWO, None))

    def test_missing_and_unreadable_files_name_their_path(self):
        held = run_progress.findings_text(self.locator)
        self.assertEqual(held, {"path": str(self.folder / "findings.txt"), "text": None, "problem": "the file is missing"})
        (self.folder / "findings.txt").mkdir()
        held = run_progress.findings_text(self.locator)
        self.assertIsNone(held["text"])
        self.assertTrue(held["problem"].startswith("the file cannot be read ("), held)
        self.assertEqual(run_progress.findings_text(None)["problem"], "no findings are retained with this verdict")


class RetainedResponse(unittest.TestCase):
    """`run_progress._response`: every listed file through the one custody reader, each with its own problem."""

    def test_one_unreadable_file_hides_no_other(self):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.worker_manager import manifests, output, review_response
        from baton_v12 import worker_response

        def read(name, limit):
            if name == "attachments/a.md":
                raise ContractRefusal("refused", "precondition", "retained evidence unreadable at /custody/a for sha256:aa")
            return ("text of " + name).encode()
        claim = {worker_response.NAME: "d0", "attachments/a.md": "d1", "attachments/b.md": "d2", "attachments/c.md": "d3"}
        result = {"outputs": [{"result_metadata": {worker_response.SCHEMA: claim}}]}
        with mock.patch.object(output, "frozen_output_of", return_value={"manifest_digest": "m"}), \
                mock.patch.object(manifests, "load_manifest", return_value=result), \
                mock.patch("baton_v12.job_manager.failure_analysis.turn_recap", return_value=None), \
                mock.patch.object(review_response, "_claimed_files", return_value=(claim, read)) as claimed:
            held = run_progress._response(object(), "review-1")
        claimed.assert_called_once_with(result, "review-1", None)
        self.assertEqual(held["problem"], None)
        self.assertEqual([(one["name"], one["text"]) for one in held["files"]],
                         [("attachments/a.md", None), ("attachments/b.md", "text of attachments/b.md"), ("attachments/c.md", "text of attachments/c.md")])
        self.assertIn("/custody/a", held["files"][0]["problem"])


    def test_a_reviews_unreadable_attachment_names_the_reviews_recovery(self):
        """A review's own response is read through the same custody reader, its problem naming a new review."""
        from baton_v12.contracts import ContractRefusal
        from baton_v12.worker_manager import manifests, output, review_response
        from baton_v12 import worker_response
        with tempfile.TemporaryDirectory() as temp:
            gone = os.path.join(temp, "review.md")
            artifact = {"locator": "file://" + gone, "bytes": 3, "content_digest": "sha256:" + "0" * 64}
            with self.assertRaises(ContractRefusal) as refused:
                review_response._read(artifact, 10, review_response.refuse_review)
        message = refused.exception.message
        self.assertIn(gone, message)
        self.assertIn("--phase review", message)
        self.assertNotIn("--phase implementation", message)
        claim = {worker_response.NAME: "d0"}
        result = {"outputs": [{"result_metadata": {worker_response.SCHEMA: claim}}]}
        with mock.patch.object(output, "frozen_output_of", return_value={"manifest_digest": "m"}), \
                mock.patch.object(manifests, "load_manifest", return_value=result), \
                mock.patch("baton_v12.job_manager.failure_analysis.turn_recap", return_value=None), \
                mock.patch.object(review_response, "_claimed_files", return_value=(claim, None)) as claimed:
            run_progress._response(object(), "review-1", review=True)
        claimed.assert_called_once_with(result, "review-1", review_response.refuse_review)


class Command(unittest.TestCase):
    def rounds(self, exchange=None):
        doc = tui.document(run_job())
        return job_observation.run_rounds(doc, doc["jobs"][0], recorded() if exchange is None else exchange, work="0AB")

    def test_job_rounds_prints_the_same_story(self):
        rounds = self.rounds()
        selector = {"path": "/instances/team/instance.json"}
        pin = mock.Mock(display_id="0AB", work_id="0123abcd-W1")
        out = io.StringIO()
        with mock.patch.object(job_rounds.job_command, "current_run", return_value=RUN) as current, \
                mock.patch.object(job_rounds, "rounds_of", return_value=rounds) as read:
            self.assertEqual(job_rounds.main(pin, ["--instance", selector["path"]], authority=None, selector=selector, stream=out), 0)
        self.assertEqual(current.call_args.kwargs["verb"], ("job", "rounds"))
        read.assert_called_once_with(selector, RUN, "0AB")
        text = out.getvalue()
        row = tui.seen(tui.document(run_job()), RUN)["phases"][0]["row_position"]
        self.assertTrue(text.startswith("Job 0AB · Run " + RUN + "\nPhases\n  implementation (role): " + row + " · round 2 · claude opus@high\n"), text[:300])
        flat = " ".join(text.split())
        at = 0
        for piece in _expected("Round 1", IMPLEMENTER_ONE, NOTES_ONE, FINDINGS_ONE, "Round 2", IMPLEMENTER_TWO, FINDINGS_TWO):
            at = flat.index(piece, at) + len(piece)
        self.assertIn("\n        indented line kept\n", text, "authored lines keep their own indentation")

    def test_json_shape_is_stable(self):
        rounds = self.rounds()
        out = io.StringIO()
        with mock.patch.object(job_rounds.job_command, "current_run", return_value=RUN), \
                mock.patch.object(job_rounds, "rounds_of", return_value=rounds):
            job_rounds.main(mock.Mock(display_id="0AB", work_id="w"), ["--json"], authority=None, selector={"path": "p"}, stream=out)
        document = json.loads(out.getvalue())
        self.assertEqual(set(document), {"schema", "run", "job", "phases", "exchanges", "unavailable", "source"})
        self.assertEqual(document["schema"], "baton.job-rounds/1")
        self.assertEqual(set(document["phases"][0]), {"phase", "label", "kind", "state", "round", "elapsed", "worker", "exchange", "caps"})
        [exchange] = document["exchanges"]
        self.assertEqual(set(exchange), {"phases", "rounds"})
        self.assertEqual([one["round"] for one in exchange["rounds"]], [1, 2])
        self.assertEqual([[one["attempt"] for one in round_["attempts"]] for round_ in exchange["rounds"]],
                         [["impl-1", "review-1"], ["impl-2", "review-2"]])
        # 09R: the attempt's own worker, execution and launch delivery, and whether it handed the phase off (additive).
        # 09W: the mail published to it during its turn and handled by its catch-up (additive).
        common = {"round", "phase", "kind", "role", "attempt", "episode", "opened_at", "ended_at", "worker", "execution", "delivered", "yielded",
                  "published", "handled",
                  "duration", "cost", "outcome", "problem", "report"}
        producer, reviewer = exchange["rounds"][0]["attempts"]
        self.assertEqual(set(producer), common)
        self.assertEqual(set(producer["report"]), {"recap", "files", "problem"})
        self.assertEqual(set(producer["report"]["files"][0]), {"name", "text", "problem"})
        self.assertEqual(set(reviewer), common | {"verdicts"})
        self.assertEqual(set(reviewer["verdicts"][0]), {"verdict_id", "disposition", "recorded_at", "reviewed_attempt", "findings"})
        self.assertEqual([one["name"] for one in reviewer["report"]["files"]], ["attachments/review.md", "attachments/reproduce.py"])
        self.assertEqual(set(reviewer["verdicts"][0]["findings"]), {"path", "text", "problem"})
        self.assertEqual(reviewer["verdicts"][0]["findings"]["text"], FINDINGS_ONE + "\n" + CITING)
        self.assertIsNone(document["unavailable"])

    def test_an_unreadable_exchange_is_said_not_failed(self):
        doc = tui.document(run_job())
        rounds = job_observation.run_rounds(doc, doc["jobs"][0], None, unavailable="the recorded rounds could not be read: X")
        self.assertEqual(rounds["exchanges"], [])
        self.assertEqual(job_rounds.text_lines(rounds)[-1], "Rounds not shown: the recorded rounds could not be read: X")
        settings = {"BATON_V12_JOB_STORE": "j", "BATON_V12_CONTROL_STORE": "c", "BATON_V12_AUTHORITY_UUID": "a", "BATON_V12_STAGE_EXECUTION_CONFIG": "d"}
        with mock.patch.object(job_rounds.instance, "settings", return_value=settings), \
                mock.patch.object(job_rounds.job_status, "read", return_value=doc), \
                mock.patch.object(job_rounds.job_status, "read_rounds", side_effect=OSError("gone")):
            said = job_rounds.rounds_of({"path": "p"}, RUN, "0AB")
        self.assertEqual(said["unavailable"], "the recorded rounds could not be read: OSError: gone")
        self.assertEqual(said["job"], "0AB", "the pinned Job names the story")
        self.assertEqual([one["phase"] for one in said["phases"]], [RUN + "/implementation", RUN + "/review"])

    def test_a_job_without_a_run_refuses_naming_the_schedule_command(self):
        from tools import command_errors
        with mock.patch.object(job_rounds.job_command, "current_run", return_value=None), \
                self.assertRaises(command_errors.CommandRefusal) as refused:
            job_rounds.main(mock.Mock(display_id="0AB", work_id="w"), [], authority=None, selector={"path": "/i/instance.json"})
        self.assertIn("has no Run yet", str(refused.exception))
        self.assertIn("job schedule 0AB", str(refused.exception))



THREAD_ID = "11111111-1111-4111-8111-111111111111"
ASKED_ID = "22222222-2222-4222-8222-222222222222"
ANSWER_ID = "33333333-3333-4333-8333-333333333333"


def _mail(message_id, at, direction, body, replies=()):
    """One mail post as `mail.post_text` writes it into the Job's `mail-<thread>` thread."""
    from baton_v12 import mail
    sender, receiver = ("Drift", "Baton") if direction == "in" else ("Baton", "Drift")
    document = {"message_id": message_id, "thread_id": THREAD_ID, "in_reply_to": list(replies), "created_at": at,
                "from": {"team": sender, "job": None}, "to": {"team": receiver}, "subject": "Export path", "body": body}
    return {"seq": 0, "thread": mail.thread_name(THREAD_ID), "author": "baton.mail", "body": mail.post_text(document, direction),
            "recorded_at": at}


def conversation(answered=False, posts=(), inherited=()):
    """09R: the Run's Job's posts (an owner post during the first implementation, mail between the rounds) and its
    main thread (a ruling during the second review); answered, our reply to the mail follows it."""
    held = [dict(seq=1, thread="main", author="baton.slaw", body="Mind the export path.", recorded_at="2026-11-26T10:05:00.000Z", operation_id="op-1"),
            _mail(ASKED_ID, "2026-11-26T10:17:00.000Z", "in", "Can you also cover the export path?")]
    if answered:
        held.append(_mail(ANSWER_ID, "2026-11-26T10:18:00.000Z", "out", "Yes, in round two.", [ASKED_ID]))
    discussion = {"work_id": "work-9", "threads": [], "posts": held + list(posts), "inherited": list(inherited)}
    thread = {"job_id": RUN, "entries": [{"message_id": "main-1", "author": "baton.slaw", "recorded_at": "2026-11-26T10:31:00.000Z",
                                          "kind": "ruling", "body": "Keep the old flag."}]}
    return discussion, thread


class DetailsTabs(tui.Case):
    """09R (owner 2026-12-23): a Run's Details are two tabs: Phases (the list above, the selected phase below) and
    Messages (the Job's whole conversation in time order, each message whole, tagged with the phase it met)."""

    def opened(self, discussion, thread, exchange=None, invoked=True, shaped=None, status="open", published=None):
        job = run_job()
        job["stages"][0]["work_id"] = "work-9"
        if invoked:
            # The current attempts' attributed provider invocations: the second implementation 10:21-10:28, the
            # second review 10:30:30-10:34. The earlier attempts have no such evidence.
            ran(job["stages"][0], "2026-11-26T10:21:00.000Z", "2026-11-26T10:28:00.000Z")
            ran(job["stages"][1], "2026-11-26T10:30:30.000Z", "2026-11-26T10:34:00.000Z")
        if shaped is not None:
            shaped(job)
        # 0AF: the Job's published mail member, as the status read composes it (`mail.summary`, a closed Job owing none).
        from baton_v12 import mail
        doc = tui.with_works(tui.document(job), dict(tui.progress_work("work-9"), phase="active", job_id=RUN, status=status,
                                                     mail=mail.summary(discussion, owed=mail.owes(dict(status=status))) if published is None else published))
        self.clocks = tui.Clocks()
        self.fed = Source(doc, recorded() if exchange is None else exchange)
        session = job_tui.Session(self.fed, clock=lambda: self.clocks.now, wall=lambda: self.clocks.wall)
        session.state = dataclasses.replace(session.state, diagnostics=False)
        self.posts_of = []
        session.thread_source = lambda job_id: copy.deepcopy(thread)
        session.discussion_source = lambda work_id, job_id=None: self.posts_of.append((work_id, job_id)) or copy.deepcopy(discussion)
        tui.read(session)
        session.key("open")
        tui.read(session)
        return session

    def test_messages_tells_the_whole_conversation_in_time_order_tagged_by_phase(self):
        discussion, thread = conversation()
        session = self.opened(discussion, thread)
        self.assertEqual(self.posts_of[-1], ("work-9", RUN), "the Run's Job's posts are read, with the Run's own evidence")
        frame = session.frame(40, 120)
        tabs = frame.lines[frame.state.detail_tab and 2]
        # 0AF (owner 2026-12-24): the tab's count is the Job's MAIL cell (total/new) from its published mail member.
        self.assertEqual(tabs, "[1 Phases][2 Messages 1/1]")
        self.assertTrue(frame.pulse, "the Messages label blinks while it has new mail")
        row, start, end = frame.pulse[0]
        self.assertEqual(frame.lines[row][start:end], "2 Messages 1/1")
        session.key("tab-2")
        self.assertEqual(session.state.detail_tab, job_tui.MESSAGES)
        flat = " ".join(" ".join(session.frame(40, 120).lines).split())
        said = ["#1 2026-11-26 10:05 · baton.slaw · post · main — between phases", "Mind the export path.",
                "#2 2026-11-26 10:17 · baton.mail · mail from Drift · message " + ASKED_ID + " · thread " + THREAD_ID + " · for us — delivered to 3", "Subject: Export path",
                "Can you also cover the export path?",
                "#3 2026-11-26 10:31 · baton.slaw · ruling — during 4 · review", "Keep the old flag."]
        at = 0
        for piece in said:
            found = flat.find(piece, at)
            self.assertGreaterEqual(found, 0, piece)
            at = found + len(piece)
        # Our reply answers the mail: nothing is new, nothing blinks.
        discussion, thread = conversation(answered=True)
        session = self.opened(discussion, thread)
        frame = session.frame(40, 120)
        self.assertEqual(frame.lines[2], "[1 Phases][2 Messages 2/0]")
        self.assertEqual(frame.pulse, ())

    def test_a_message_the_run_never_handled_says_so_on_its_messages_tab(self):
        """09W: the per-message delivery the Messages tab lacked. A message carried by no launch, published to no
        attempt's turn and handled by no catch-up is the one the Run's mail hold names (`mail_delivery.unhandled`),
        and says so; the others keep their phase tags."""
        exchange = recorded()
        exchange["stages"][0]["attempts"][1]["delivered"] = []     # never carried, published or handled: unhandled
        def shaped(job):
            job["mail"] = dict(unhandled=[dict(message_id=ASKED_ID, team="Drift")], exits=[])
        session = self.opened(*conversation(), exchange=exchange, shaped=shaped)
        session.key("tab-2")
        flat = " ".join(" ".join(session.frame(40, 160).lines).split())
        self.assertIn("mail from Drift · message " + ASKED_ID + " · thread " + THREAD_ID + " · for us · not handled by this Run (holds READY) — between phases", flat)
        self.assertEqual(flat.count("not handled by this Run"), 1)
        session = self.opened(*conversation())
        session.key("tab-2")
        self.assertNotIn("not handled", " ".join(session.frame(40, 160).lines))

    def test_each_message_says_its_thread_its_turn_and_how_it_reached_each_attempt(self):
        """09W: each mail message names its thread and its turn (for us, waiting for the other team, answered; closes
        or reopens the thread, `mail.threads`), and each attempt it reached: carried at launch (delivered), published
        into its exchange during its turn (published), marked handled by its catch-up (handled)."""
        exchange = recorded()
        exchange["stages"][0]["attempts"][1].update(delivered=[], published=[ASKED_ID], handled=[ASKED_ID])
        session = self.opened(*conversation(answered=True), exchange=exchange)
        session.key("tab-2")
        flat = " ".join(" ".join(session.frame(40, 200).lines).split())
        self.assertIn("mail from Drift · message " + ASKED_ID + " · thread " + THREAD_ID + " · answered — published to 3, handled by 3", flat)
        self.assertIn("mail to Drift · message " + ANSWER_ID + " · thread " + THREAD_ID + " · waiting for Drift", flat)
        closing = _mail("44444444-4444-4444-8444-444444444444", "2026-11-26T10:19:00.000Z", "in", "Done, closing.")
        closing["body"] = closing["body"].replace('"closes":false', '"closes":true')
        reopen = _mail("55555555-5555-4555-8555-555555555555", "2026-11-26T10:40:00.000Z", "in", "One more thing.")
        from baton_v12 import mail
        self.assertIsNotNone(mail.post_record(closing["thread"], closing["body"]))
        session = self.opened(*conversation(answered=True, posts=[closing, reopen]))
        session.key("tab-2")
        flat = " ".join(" ".join(session.frame(40, 200).lines).split())
        self.assertIn("· for us · closes the thread", flat)
        self.assertIn("· for us · reopens the thread", flat)

    def test_the_count_is_the_published_mail_member(self):
        """0AF (owner 2026-12-24): the TUI has no role in mail: its Messages tab count is the Job's published mail
        member (`work_views.mail_of`), the one its Jobs list's MAIL column reads; it counts nothing of its own."""
        self.assertFalse(hasattr(job_tui, "new_mail"), "no count of the TUI's own")
        session = self.opened(*conversation())
        held = session.view.job(session.state.job_id)
        self.assertEqual(job_tui.message_counts(session.view, held), dict(total=1, new=1, waiting=0))
        self.assertEqual(job_tui.message_counts(session.view, held), job_tui._row_mail(session.view, held))
        # A snapshot whose member says otherwise is what the tab says: the posts are never counted again.
        session = self.opened(*conversation(), published=dict(total=7, new=2, waiting=1))
        self.assertEqual(session.frame(40, 120).lines[2], "[1 Phases][2 Messages 7/2]")
        # Review r2: one outstanding policy -- a closed Job owes nothing (`mail.owes`), on its Messages tab as in the
        # Jobs list and `status`; each message still names its id (what `mail send --reply-to` takes) and thread.
        session = self.opened(*conversation(), status="closed")
        held = session.view.job(session.state.job_id)
        self.assertEqual(job_tui.message_counts(session.view, held), dict(total=1, new=0, waiting=0))
        session.key("tab-2")
        flat = " ".join(" ".join(session.frame(40, 200).lines).split())
        self.assertIn("mail from Drift · message " + ASKED_ID + " · thread " + THREAD_ID + " — delivered to 3", flat)
        self.assertNotIn("for us", flat)

    def test_a_reader_that_cannot_read_posts_says_so_and_keeps_the_rest(self):
        discussion, thread = conversation()
        session = self.opened(discussion, thread)
        session.discussion_source = None
        session.key("tab-2")
        text = "\n".join(session.frame(40, 120).lines)
        self.assertIn("Posts unavailable: " + job_tui.NO_DISCUSSION_SOURCE, text)
        self.assertIn("Keep the old flag.", text, "the main thread is still told")
        # A Run of no Job has no posts, and says so rather than reading forever.
        self.fed.next = tui.document(run_job())
        session.discussion_source = lambda work_id, job_id=None: self.fail("a Run of no Job has no posts to read")
        tui.read(session)
        self.assertIn("Posts unavailable: " + job_tui.NO_JOB_POSTS, "\n".join(session.frame(40, 120).lines))

    def test_a_replacement_run_tells_the_guidance_it_inherits(self):
        old = {"message_id": "old-1", "author": "baton.slaw", "recorded_at": "2026-11-26T09:00:00.000Z", "kind": "ruling",
               "body": "Standing guidance from the first Run."}
        discussion, thread = conversation(inherited=[old])
        session = self.opened(discussion, thread)
        self.assertEqual(session.frame(40, 120).lines[2], "[1 Phases][2 Messages 1/1]")
        session.key("tab-2")
        flat = " ".join(" ".join(session.frame(60, 160).lines).split())
        self.assertIn("#1 2026-11-26 09:00 · baton.slaw · inherited from an earlier Run · ruling — between phases", flat)
        self.assertIn("Standing guidance from the first Run.", flat)

    def test_phase_facts_and_tags_come_only_from_each_attempts_own_evidence(self):
        # The review's episode opens with its phase's submission (10:00): no time of an episode, offer or acceptance
        # is a start. Only the current attempts carry an attributed invocation; earlier ones show "—".
        later = {"seq": 9, "thread": "main", "author": "baton.slaw", "body": "After the review ran.", "recorded_at": "2026-11-26T11:01:00.000Z"}
        session = self.opened(*conversation(posts=[later]), recorded(review_opened="2026-11-26T10:00:00.000Z"))
        held = session.view.job(session.state.job_id)
        cells = {one["number"]: one["cells"] for one in job_tui._steps(session.view, held)[0]}
        self.assertEqual([cells[number][2:5] for number in (1, 2, 3, 4)],
                         [["worker-impl-1", "—", "8m 12s"], ["worker-review-1", "—", "8m 12s"],
                          ["worker-impl-2", "11-26 10:21", "8m 12s"], ["worker-review-2", "11-26 10:30", "8m 12s"]])
        session.key("tab-2")
        flat = " ".join(" ".join(session.frame(60, 160).lines).split())
        self.assertIn("baton.slaw · post · main — between phases Mind the export path.", flat)
        self.assertIn("baton.slaw · post · main — between phases After the review ran.", flat, "27 minutes after the review ended")
        # Without the invocation evidence nothing is "during" and nothing started; the launch delivery still tells.
        session = self.opened(*conversation(), invoked=False)
        cells = {one["number"]: one["cells"] for one in job_tui._steps(session.view, session.view.job(session.state.job_id))[0]}
        self.assertEqual([cells[number][3] for number in (1, 2, 3, 4)], ["—"] * 4)
        session.key("tab-2")
        flat = " ".join(" ".join(session.frame(60, 160).lines).split())
        self.assertIn("mail from Drift · message " + ASKED_ID + " · thread " + THREAD_ID + " · for us — delivered to 3", flat)
        self.assertIn("ruling — between phases", flat)
        self.assertNotIn("during", flat)
        # No worker or time on record: "—"; a provider time the pane shows fills TOOK (`provider ran 3m30s`).
        session = self.opened_unmeasured(*conversation(), recorded())
        cells = {one["number"]: one["cells"] for one in job_tui._steps(session.view, session.view.job(session.state.job_id))[0]}
        self.assertEqual(cells[4][2:5], ["—", "11-26 10:30", "3m30s"])
        self.assertEqual(cells[2][2:5], ["—", "—", "—"])

    def opened_unmeasured(self, discussion, thread, exchange):
        """`opened`, with no provider-session record for the reviews: no worker and no measured time on record."""
        real = run_job
        def bare():
            job = real()
            job["stages"][1]["provider_sessions"] = []
            return job
        with mock.patch(__name__ + ".run_job", bare):
            return self.opened(discussion, thread, exchange)

    def test_outcomes_count_marked_findings_and_say_a_handoff(self):
        accepted = {"verdicts": [{"findings": {"text": "Accepted. No findings."}}]}
        self.assertIsNone(job_observation.finding_count(accepted), "prose is no count")
        self.assertEqual(job_observation.finding_blocks("Accepted. No findings."), [(None, ["Accepted. No findings."])])
        self.assertEqual(job_observation.finding_count({"verdicts": [{"findings": {"text": "1. one\n2. two"}}]}), 2)
        exchange = recorded()
        exchange["stages"][0]["attempts"][0]["yielded"] = True
        session = self.opened(*conversation(), exchange)
        steps = job_tui._steps(session.view, session.view.job(session.state.job_id))[0]
        self.assertEqual([one["outcome"] for one in steps], ["handoff", "CHANGES REQUESTED · 2 findings", "proposal · 2 files", "ACCEPTED"])

    def test_a_review_is_asked_with_the_result_it_judges_and_earlier_attempts_owe_nothing_now(self):
        session = self.opened(*conversation())
        held = session.view.job(session.state.job_id)
        steps, story = job_tui._steps(session.view, held)
        review = job_tui._step_blocks(session.state, session.view, held, steps[1], steps, 160, story)
        asked = " ".join(" ".join(review[1]).split())
        self.assertIn("Judge the result of #1 implementation (role) (round 1):", asked)
        self.assertIn("Report: " + IMPLEMENTER_ONE, asked)
        self.assertIn("Attached: attachments/notes.md", asked)
        # The phase's current reason and owner commands belong to its latest attempt only.
        phase = dict(steps[0]["phase"], reason="Pending now", facts=["Pending action: review: Owner Start required"])
        earlier = job_tui._step_blocks(session.state, session.view, held, dict(steps[0], phase=phase), steps, 160, story)
        latest = job_tui._step_blocks(session.state, session.view, held, dict(steps[2], phase=phase), steps, 160, story)
        self.assertNotIn("Pending now", " ".join(earlier[0]))
        self.assertIn("Pending now", " ".join(latest[0]))

    def test_d_on_messages_says_where_diagnostics_are(self):
        session = self.opened(*conversation())
        session.key("tab-2")
        session.key("diagnostics")
        self.assertFalse(session.state.diagnostics)
        lines = session.frame(40, 120).lines
        self.assertIn("d shows a phase's diagnostics on the Phases tab: press 1", lines[-2])
        self.assertIn("J jobs  W workers  ? help", lines[-1], "a notice never replaces the key line")

    def test_m_on_the_list_opens_the_selected_job_on_messages_and_tab_cycles(self):
        discussion, thread = conversation()
        session = self.opened(discussion, thread)
        session.key("back")
        self.assertEqual(session.state.screen, job_tui.LIST)
        session.key("messages")
        self.assertEqual((session.state.screen, session.state.detail_tab), (job_tui.DETAIL, job_tui.MESSAGES))
        session.key("tab-1")
        self.assertEqual((session.state.detail_tab, session.state.focus), (job_tui.PHASES, "list"))
        session.key("complete")
        self.assertEqual(session.state.detail_tab, job_tui.MESSAGES)
        session.key("back-tab")
        self.assertEqual(session.state.detail_tab, job_tui.PHASES)
        for key, screen in (("workers", job_tui.WORKERS), ("jobs", job_tui.LIST), ("help", job_tui.HELP_PAGE)):
            session.key("open") if session.state.screen == job_tui.LIST and key != "jobs" else None
            session.key(key)
            self.assertEqual(session.state.screen, screen, key)

    def test_the_pane_takes_vim_keys_and_searches_both_ways_round_the_ends(self):
        many = [{"seq": 10 + index, "thread": "main", "author": "baton.prompt", "recorded_at": "2026-11-26T11:%02d:00.000Z" % index,
                 "body": "note %d\nline two of note %d\nline three" % (index, index)} for index in range(30)]
        discussion, thread = conversation(posts=many)
        session = self.opened(discussion, thread)
        session.key("tab-2")
        session.frame(12, 100)
        self.assertIsNone(session.state.messages_at, "Messages open at the newest message")
        for key in ("g", "g"):
            session.key(key)
        self.assertEqual(session.state.messages_at, (0, 0), "gg: the top")
        session.key("next-section")
        self.assertEqual(session.state.messages_at, (1, 0), "]: the next message")
        session.key("half-down")
        half = session.state.messages_at
        self.assertGreater(half, (1, 0))
        session.key("half-up")
        self.assertEqual(session.state.messages_at, (1, 0))
        session.key("previous-section")
        self.assertEqual(session.state.messages_at, (0, 0))
        session.key("pgdn")
        self.assertGreater(session.state.messages_at, (0, 0))
        session.key("end")
        self.assertIsNone(session.state.messages_at, "G: the end, following new messages")
        # / searches down: from the end it wraps to the top, and says so; matches are highlighted.
        session.key("search")
        for char in "drift":
            session.key("text:" + char)
        session.key("open")
        frame = session.frame(12, 100)
        self.assertIn("search hit BOTTOM, continuing at TOP", frame.lines[-2])
        self.assertIn("J jobs  W workers  ? help", frame.lines[-1], "the wrap notice sits above the key line")
        self.assertTrue(frame.highlights, "the matches are highlighted")
        row, start, end = frame.highlights[0]
        self.assertEqual(frame.lines[row][start:end].lower(), "drift")
        found = session.state.messages_at
        session.key("next")
        self.assertNotEqual(session.state.messages_at, found, "n: the next match")
        # N goes back up; n and N go on from the last match, not the window, so every match is visited in turn
        # (one near the end, where the window cannot scroll it to the top, is passed, never repeated).
        session.key("previous")
        self.assertEqual(session.state.messages_at, found)
        session.key("search")
        for char in "line three":
            session.key("text:" + char)
        session.key("open")
        visited, wrapped = [], False
        for _ in range(31):
            visited.append(session.state.pane_match)
            session.key("next")
            wrapped = wrapped or "search hit BOTTOM" in session.state.message
        self.assertEqual(len(set(visited)), 30, "each of the 30 matches once")
        self.assertTrue(wrapped)
        # ? is Help, in a focused pane too (copilot 2026-12-23); Esc returns to the pane.
        session.key("help")
        self.assertEqual(session.state.screen, job_tui.HELP_PAGE)
        session.key("back")
        self.assertEqual((session.state.screen, session.state.detail_tab), (job_tui.DETAIL, job_tui.MESSAGES))
        session.key("search")
        for char in "zzz":
            session.key("text:" + char)
        session.key("open")
        lines = session.frame(12, 100).lines
        self.assertEqual((lines[-2], "J jobs  W workers  ? help" in lines[-1]), ("Pattern not found: zzz", True))
        # Esc leaves the Details: no list sits under the Messages pane.
        session.key("back")
        self.assertEqual(session.state.screen, job_tui.LIST)

    def test_the_instance_reader_reads_the_jobs_discussion_read_only(self):
        from tools import job_status
        asked = []
        authority = mock.Mock(work_discussion=lambda work_id: asked.append(work_id) or {"work_id": work_id, "posts": []})

        @contextlib.contextmanager
        def stores(settings, incarnation):
            asked.append(incarnation)
            yield None, authority

        with mock.patch.object(job_status, "_selected_stores", stores):
            self.assertEqual(job_status.read_discussion({"path": "p"}, "work-9"), {"work_id": "work-9", "posts": []})
        self.assertEqual(asked, ["v12-discussion-reader", "work-9"], "one fresh read-only opening, then the Work's discussion")
        # With its Run: the guidance it inherits, read from the same stores.
        from baton_v12.job_manager import worker_inbox
        with mock.patch.object(job_status, "_selected_stores", stores), \
                mock.patch.object(worker_inbox, "inherited", return_value=[{"message_id": "old"}]) as inherited:
            read = job_status.read_discussion({"path": "p"}, "work-9", RUN)
        inherited.assert_called_once_with(None, authority, RUN)
        self.assertEqual(read["inherited"], [{"message_id": "old"}])

    def test_only_the_shown_messages_are_laid_out_and_each_once(self):
        from baton_v12 import mail
        many = [_mail("%08d-0000-4000-8000-%012d" % (index, index), "2026-11-26T11:%02d:%02d.000Z" % (index // 60, index % 60), "in", "post %d" % index)
                for index in range(200)]
        discussion, thread = conversation(posts=many)
        session = self.opened(discussion, thread)
        session.key("tab-2")
        with mock.patch.object(mail, "post_parts", wraps=mail.post_parts) as split, \
                mock.patch.object(job_tui, "_message_tag", wraps=job_tui._message_tag) as tagged:
            frame = session.frame(24, 100)
        shown = len([line for line in frame.lines if line.startswith("#")])
        self.assertLessEqual(split.call_count, len(discussion["posts"]), "each post is split once per reading")
        self.assertLessEqual(tagged.call_count, shown + 1, "only the messages in the window are laid out")
        with mock.patch.object(mail, "post_parts", wraps=mail.post_parts) as split, \
                mock.patch.object(mail, "post_record", wraps=mail.post_record) as classified, \
                mock.patch.object(job_tui, "_message_tag", wraps=job_tui._message_tag) as tagged, \
                mock.patch.object(job_tui, "_authored", wraps=job_tui._authored) as formatted:
            again = session.frame(24, 100)
        self.assertEqual(again.lines, frame.lines)
        self.assertEqual((split.call_count, classified.call_count, tagged.call_count, formatted.call_count), (0, 0, 0, 0),
                         "a later frame of the same reading formats nothing again")
        # An unchanged refresh (new objects, the same content) formats nothing again either.
        before = session.view.discussion
        with mock.patch.object(mail, "post_parts", wraps=mail.post_parts) as split, \
                mock.patch.object(mail, "post_record", wraps=mail.post_record) as classified, \
                mock.patch.object(job_tui, "_message_tag", wraps=job_tui._message_tag) as tagged, \
                mock.patch.object(job_tui, "_authored", wraps=job_tui._authored) as formatted, \
                mock.patch.object(job_tui, "_message_items_of", wraps=job_tui._message_items_of) as listed:
            tui.read(session)
            refreshed = session.frame(24, 100)
        self.assertIsNot(session.view.discussion, before, "a new reading")
        self.assertEqual(listed.call_count, 1, "the new reading's messages are listed once")
        self.assertEqual(refreshed.lines, frame.lines)
        self.assertEqual((split.call_count, classified.call_count, tagged.call_count, formatted.call_count), (0, 0, 0, 0))

    def test_an_execution_ends_at_its_invocation_end_or_else_its_terminal_record(self):
        later = {"seq": 9, "thread": "main", "author": "baton.slaw", "body": "Long after.", "recorded_at": "2026-11-26T11:01:00.000Z"}

        def tag(state, ended=None, terminal=None, runtime=None):
            def shaped(job):
                ran(job["stages"][1], "2026-11-26T10:30:30.000Z", None)
                job["stages"][1]["state"] = state
                if terminal is not None:
                    job["stages"][1]["exchange"]["terminal"] = terminal
                if runtime is not None:
                    job["stages"][1]["runtime"] = {"execution_runtime": runtime}
            exchange = recorded()
            exchange["stages"][1]["attempts"][1]["ended_at"] = ended
            session = self.opened(*conversation(posts=[later]), exchange, shaped=shaped)
            session.key("tab-2")
            flat = " ".join(" ".join(session.frame(60, 160).lines).split())
            return flat[flat.index("baton.slaw · post · main — ", flat.index("Keep the old flag.")):flat.index("Long after.")]
        # No invocation end: a completed or cancelled review is over; only one with no terminal record still runs.
        self.assertEqual(tag("completed"), "baton.slaw · post · main — between phases ")
        self.assertEqual(tag("cancelled"), "baton.slaw · post · main — between phases ")
        self.assertEqual(tag("running"), "baton.slaw · post · main — during 4 · review ")
        # The attempt's terminal record ends it at its recorded instant.
        self.assertEqual(tag("running", ended="2026-11-26T11:00:00.000Z"), "baton.slaw · post · main — between phases ")
        self.assertEqual(tag("running", ended="2026-11-26T11:02:00.000Z"), "baton.slaw · post · main — during 4 · review ")
        # 09U: the exchange's terminal record ends it too: answering, its terminal answered with disposition
        # completed, its runtime destroyed, and no invocation end -- each record alone, and all together.
        answered = {"ending": "answered", "answered": ["describe", "work"], "disposition": "completed", "fault_code": None}
        self.assertEqual(tag("answering"), "baton.slaw · post · main — during 4 · review ", "no terminal record yet")
        self.assertEqual(tag("answering", terminal=answered), "baton.slaw · post · main — between phases ")
        self.assertEqual(tag("answering", terminal={"ending": "faulted", "fault_code": "agent"}), "baton.slaw · post · main — between phases ")
        self.assertEqual(tag("answering", runtime="destroyed"), "baton.slaw · post · main — between phases ")
        self.assertEqual(tag("answering", terminal=answered, runtime="destroyed"), "baton.slaw · post · main — between phases ")
        self.assertEqual(tag("answering", runtime="running"), "baton.slaw · post · main — during 4 · review ")

    def test_every_attempt_kind_ends_by_the_one_attempt_ended_at(self):
        # 09U: one reading for a producer's and a review's attempt alike: the invocation's end, else the terminal record.
        ended = job_observation.attempt_ended_at
        for kind in ("implementation", "review"):
            stage = _stage(kind, [kind + "-1", kind + "-2"], state="answering")
            earlier, current = {"attempt_id": kind + "-1", "ended_at": None, "ending": None}, {"attempt_id": kind + "-2", "ended_at": None, "ending": None}
            self.assertEqual(ended(stage, current, {"ended_at": "2026-11-26T10:40:00.000Z"}), (True, "2026-11-26T10:40:00.000Z"))
            self.assertEqual(ended(stage, dict(current, ended_at="2026-11-26T10:41:00.000Z"), {}), (True, "2026-11-26T10:41:00.000Z"))
            self.assertEqual(ended(stage, current, {}), (False, None))
            self.assertEqual(ended(dict(stage, exchange={"terminal": {"ending": "answered", "disposition": "completed"}}), current, {}), (True, None))
            self.assertEqual(ended(dict(stage, runtime={"execution_runtime": "destroyed"}), current, {}), (True, None))
            self.assertEqual(ended(dict(stage, state="completed"), current, {}), (True, None))
            # Another attempt's terminal record never ends this one; its own recorded ending does.
            self.assertEqual(ended(dict(stage, exchange={"terminal": {"ending": "answered"}}), earlier, {}), (False, None))
            self.assertEqual(ended(stage, dict(earlier, ending="superseded-by-correction"), {}), (True, None))

    def test_a_search_starts_again_from_the_view_after_any_other_key(self):
        # `/result Enter Esc j k Enter n` lands on the first match, as the search itself did.
        session = self.opened(*conversation())
        session.frame(30, 120)
        for key in ("search", *("text:" + char for char in "Report"), "open"):
            session.key(key)
            session.frame(30, 120)
        first = session.state.pane_at
        self.assertIsNotNone(session.state.pane_match)
        for key in ("back", "down", "up", "open", "next"):
            session.key(key)
            session.frame(30, 120)
        self.assertEqual(session.state.pane_at, first, "the first match again, not the one after the stale match")

    def test_a_notice_never_hides_the_match(self):
        # The last line of the review's attachment, searched at 12x100: `n` wraps round to it with a notice, and
        # the matched line and its highlight are still shown above the notice and the key line.
        session = self.opened(*conversation())
        session.state = dataclasses.replace(session.state, stage_id=RUN + "/review#review-1", info=False)
        session.frame(12, 100)
        for key in ("open", "search", *("text:" + char for char in "attD0119"), "open", "next"):
            session.key(key)
            frame = session.frame(12, 100)
        self.assertEqual(frame.lines[-2], "search hit BOTTOM, continuing at TOP")
        self.assertIn("J jobs  W workers  ? help", frame.lines[-1])
        self.assertEqual([frame.lines[row][start:end] for row, start, end in frame.highlights], ["attD0119"])

    def test_delivered_mail_is_read_from_the_attempts_launch_delivery(self):
        from baton_v12.job_manager import mail_delivery
        from baton_v12.provider_policy import conversation as delivered
        record = {"attempt_id": "impl-2", "document": {"conversation": {"threads": "as delivered"}}}
        control = mock.Mock(operation_record=lambda operation: {"state": "committed", "result": json.dumps(record)})
        with mock.patch.object(delivered, "message_ids", return_value=[ASKED_ID]) as ids:
            self.assertEqual(mail_delivery.launch_delivered(control, "impl-2"), [ASKED_ID])
        ids.assert_called_once_with({"threads": "as delivered"})
        self.assertEqual(mail_delivery.launch_delivered(mock.Mock(operation_record=lambda operation: None), "impl-1"), [])

    def test_a_saved_match_belongs_to_the_pane_it_was_found_in(self):
        # Matches in messages 3 and 9; then the Phases pane, whose content is another: N starts from its own view.
        posts = [{"seq": 10 + index, "thread": "main", "author": "baton.prompt", "recorded_at": "2026-11-26T11:%02d:00.000Z" % index,
                  "body": "needle %d" % index if index in (1, 7) else "hay %d" % index} for index in range(8)]
        session = self.opened(*conversation(posts=posts))
        session.frame(14, 100)
        for key in ("tab-2", "g", "g", "search", *("text:" + char for char in "needle"), "open", "next", "tab-1", "open", "previous"):
            session.key(key)
            session.frame(14, 100)
        self.assertEqual((session.state.detail_tab, session.state.focus), (job_tui.PHASES, "pane"))
        match = session.state.pane_match
        self.assertTrue(match is None or match[0][0] == job_tui.PHASES, match)
        # A saved match of another content is never a starting point, even if it is still held.
        session.state = dataclasses.replace(session.state, pane_match=((job_tui.MESSAGES, None, False), (7, 0)))
        session.key("next")
        session.frame(14, 100)

    def test_a_row_is_made_again_only_when_a_shown_string_changes(self):
        # 09U (copilot 2026-12-24): TOOK of a running attempt is shown to the minute, STARTED to the minute; a second
        # inside either changes no shown string, so no summary is made again.
        def shaped(elapsed, started):
            def shape(job):
                ran(job["stages"][1], started, None)
                job["stages"][1]["state"] = "running"
                job["stages"][1]["provider_sessions"][1]["elapsed_ms"] = elapsed
            return shape
        session = self.opened(*conversation(), shaped=shaped(60000, "2026-11-26T10:30:30.000Z"))
        row = lambda: next(line for line in session.frame(30, 160).lines if re.match(r"[> ] 4 ", line))
        self.assertRegex(row(), r"10:30  1m  ")
        for elapsed, started in ((65000, "2026-11-26T10:30:30.000Z"), (65000, "2026-11-26T10:30:31.000Z")):
            doc = copy.deepcopy(self.fed.next)
            shaped(elapsed, started)(doc["jobs"][0])
            self.fed.next = doc
            with mock.patch.object(job_tui, "_summary", wraps=job_tui._summary) as summaries:
                tui.read(session)
                self.assertRegex(row(), r"10:30  1m  ")
            self.assertEqual(summaries.call_count, 0, (elapsed, started))
        doc = copy.deepcopy(self.fed.next)
        shaped(125000, "2026-11-26T10:30:31.000Z")(doc["jobs"][0])
        self.fed.next = doc
        with mock.patch.object(job_tui, "_summary", wraps=job_tui._summary) as summaries:
            tui.read(session)
            self.assertRegex(row(), r"10:30  2m  ")
        self.assertEqual([call.args[0]["number"] for call in summaries.call_args_list], [4], "only that row")
        self.assertEqual(job_tui._took({"duration": "45s", "execution": {"running": True}}), "<1m")
        self.assertEqual(job_tui._took({"duration": "1m05s", "execution": {"running": False}}), "1m05s", "an ended attempt keeps its seconds")

    def test_a_phase_panes_match_survives_a_change_it_does_not_show(self):
        # 09U: the second implementation's pane (its Asked: the first review's findings; its Result: its report) shows
        # nothing of the second review, so that review's invocation ending keeps the saved match.
        session = self.opened(*conversation())
        session.state = dataclasses.replace(session.state, stage_id=RUN + "/implementation", info=False)
        session.frame(14, 100)
        for key in ("open", "search", *("text:" + char for char in "e"), "open", "next"):
            session.key(key)
            session.frame(14, 100)
        saved = session.state.pane_match
        self.assertIsNotNone(saved)
        identity = lambda: job_tui._pane_identity(session.state, job_tui._detail_page(session.state, session.view, session.view.job(session.state.job_id), 14, 100, []))
        self.assertEqual(identity(), saved[0])
        doc = copy.deepcopy(self.fed.next)
        doc["jobs"][0]["stages"][1]["exchange"]["invocation"]["ended_at"] = "2026-11-26T10:39:00.000Z"
        self.fed.next = doc
        tui.read(session)
        session.frame(14, 100)
        self.assertEqual(identity(), saved[0], "nothing the pane shows changed")
        session.key("next")
        self.assertNotEqual(session.state.pane_match[1], saved[1])
        session.key("previous")
        self.assertEqual(session.state.pane_match, saved, "n and N went on from the saved match")
        # Its own report is shown: a change to it is another content.
        self.fed.exchange["stages"][0]["attempts"][1]["report"]["recap"] = "Another recap."
        tui.read(session)
        self.assertNotEqual(identity(), saved[0])

    def test_a_saved_messages_match_is_tied_to_the_messages_rendered_content(self):
        # 09U: the delivery tags change and the message count does not: the saved match is no starting point.
        posts = [{"seq": 10 + index, "thread": "main", "author": "baton.prompt", "recorded_at": "2026-11-26T11:%02d:00.000Z" % index,
                  "body": "needle %d" % index if index in (1, 4, 7) else "hay %d" % index} for index in range(8)]
        session = self.opened(*conversation(posts=posts))
        session.frame(14, 100)
        for key in ("tab-2", "g", "g", "search", *("text:" + char for char in "needle"), "open", "next"):
            session.key(key)
            session.frame(14, 100)
        saved = session.state.pane_match
        self.assertIsNotNone(saved)
        # The saved match records (tab, phase, d, the pane's rendered content, its section count).
        held = lambda: session.view.job(session.state.job_id)
        content = lambda: job_tui._detail_page(session.state, session.view, held(), 14, 100, [])["pane content"]
        tags = lambda: [job_tui._message_tag(mark) for mark in job_tui._message_marks(job_tui._message_items(session.view, held())[0], job_tui._steps(session.view, held())[0])[0]]
        self.assertEqual(content(), saved[0][3])
        shown, count = tags(), len(tags())
        self.assertIn("delivered to 3", shown)
        tui.read(session)                                # an unchanged refresh: n and N still go on from it
        session.frame(14, 100)
        self.assertEqual(content(), saved[0][3])
        # The review's invocation ends later, after no message: every tag reads the same, so the match is kept
        # and n goes on from it.
        self.fed.next = copy.deepcopy(self.fed.next)
        self.fed.next["jobs"][0]["stages"][1]["exchange"]["invocation"]["ended_at"] = "2026-11-26T10:40:00.000Z"
        tui.read(session)
        session.frame(14, 100)
        self.assertEqual((tags(), content()), (shown, saved[0][3]), "nothing shown changed")
        session.key("next")
        self.assertGreater(session.state.pane_match[1], saved[1], "n went on to the next match")
        session.key("previous")
        self.assertEqual(session.state.pane_match, saved)
        self.fed.exchange["stages"][0]["attempts"][1]["delivered"] = []     # the mail is no longer "delivered to 3"
        tui.read(session)
        session.frame(14, 100)
        self.assertEqual((len(tags()), "delivered to 3" in tags()), (count, False), "the same messages, another tag")
        self.assertNotEqual(content(), saved[0][3], "the rendered content changed; the count did not")
        session.key("next")
        self.assertEqual(session.state.pane_match[0][3], content(), "n found its match in the content shown now")


def many_rounds(count):
    """A Run of `count` implementation and `count` review rounds, each review asking for changes but the last."""
    import datetime
    start = datetime.datetime(2026, 11, 26, 10, 0, tzinfo=datetime.timezone.utc)
    when = lambda minutes: (start + datetime.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    implementations = ["impl-%d" % index for index in range(1, count + 1)]
    reviews = ["review-%d" % index for index in range(1, count + 1)]
    job = {"job_id": RUN, "display_name": "rounds", "stages": [_stage("implementation", implementations), _stage("review", reviews)]}
    exchange = {"job_id": RUN, "stages": [
        {"stage_id": RUN + "/implementation", "kind": "implementation", "review": False, "producer": True, "judges": None, "attempts": [
            _attempt(name, index + 1, when(20 * index), when(20 * index + 8), None if index == count - 1 else "superseded-by-correction",
                     report={"recap": "candidate %d" % (index + 1), "files": [], "problem": None}) for index, name in enumerate(implementations)]},
        {"stage_id": RUN + "/review", "kind": "review", "review": True, "producer": False, "judges": "implementation", "attempts": [
            _attempt(name, index + 1, when(20 * index + 9), when(20 * index + 15), None,
                     verdicts=[{"verdict_id": "verdict-%d" % index, "recorded_at": when(20 * index + 15), "reviewed_attempt": implementations[index],
                                "disposition": "accepted" if index == count - 1 else "changes-requested",
                                "findings": {"path": "/custody/%s/findings.txt" % name, "text": "F1 fix %d" % index, "problem": None}}],
                     report={"recap": None, "files": [], "problem": None}) for index, name in enumerate(reviews)]}]}
    return job, exchange


class OnlyTheShownPhase(tui.Case):
    def test_details_of_a_run_with_many_rounds_lay_out_only_the_selected_phase(self):
        job, exchange = many_rounds(40)
        self.clocks = tui.Clocks()
        fed = Source(tui.document(job), exchange)
        session = job_tui.Session(fed, clock=lambda: self.clocks.now, wall=lambda: self.clocks.wall)
        session.state = dataclasses.replace(session.state, diagnostics=False)
        tui.read(session)
        session.key("open")
        tui.read(session)
        held = session.view.job(session.state.job_id)
        self.assertEqual(len(job_tui._steps(session.view, held)[0]), 80, "one list row per attempt")

        def counted():
            with mock.patch.object(job_tui, "_step_blocks", wraps=job_tui._step_blocks) as blocks, \
                    mock.patch.object(job_observation, "attempt_sections", wraps=job_observation.attempt_sections) as sections, \
                    mock.patch.object(job_observation, "finding_blocks", wraps=job_observation.finding_blocks) as parsed, \
                    mock.patch.object(job_tui, "_step_line", wraps=job_tui._step_line) as formatted, \
                    mock.patch.object(job_tui, "_story", wraps=job_tui._story) as composed:
                frame = session.frame(30, 120)
            return frame, blocks, sections, parsed, formatted, composed
        for moves in (0, 1, 5):
            for _ in range(moves):
                session.key("up")
            frame, blocks, sections, parsed, formatted, composed = counted()
            self.assertEqual(composed.call_count, 0, "the rounds are composed once per reading, not per frame")
            listed = len([line for line in frame.lines if re.match(r"[> ] (·|\d+) ", line)])
            self.assertLessEqual(formatted.call_count, listed + 1, "only the list's shown rows and its titles are formatted")
            self.assertLessEqual(parsed.call_count, 2, "only the selected row's findings (and its Asked) are parsed")
            self.assertEqual([call.args[3]["key"] for call in blocks.call_args_list], [session.state.stage_id] * len(blocks.call_args_list))
            self.assertLessEqual(blocks.call_count, 1)
            chosen = next(one for one in job_tui._steps(session.view, held)[0] if one["key"] == session.state.stage_id)
            # Only the selected attempt's own Result, and for a review the result it judges (its Asked).
            judged = {chosen["attempt"]["attempt"].replace("review", "impl")} if "verdicts" in chosen["attempt"] else set()
            self.assertLessEqual({call.args[0]["attempt"] for call in sections.call_args_list}, {chosen["attempt"]["attempt"]} | judged)
            self.assertLessEqual(sections.call_count, 2)
            self.assertIn("#%d " % chosen["number"], "\n".join(frame.lines))
            # The next frame of the same reading lays out nothing again.
            again, blocks, sections, parsed, formatted, composed = counted()
            self.assertEqual(again.lines, frame.lines)
            self.assertEqual([one.call_count for one in (blocks, sections, parsed, formatted, composed)], [0] * 5)
        # An unchanged refresh (a new reading of the same content) makes no summary, finding or pane again.
        before = session.view.document
        with mock.patch.object(job_tui, "_step_outcome", wraps=job_tui._step_outcome) as outcomes, \
                mock.patch.object(job_tui, "_step_cells", wraps=job_tui._step_cells) as summaries, \
                mock.patch.object(job_tui, "_steps_of", wraps=job_tui._steps_of) as recomposed, \
                mock.patch.object(job_observation, "finding_blocks", wraps=job_observation.finding_blocks) as reparsed:
            tui.read(session)
            refreshed, blocks, sections, parsed, formatted, composed = counted()
        self.assertIsNot(session.view.document, before, "a new reading")
        self.assertEqual(refreshed.lines, again.lines)
        self.assertEqual(recomposed.call_count, 1, "the new reading's steps are composed once")
        self.assertEqual(reparsed.call_count, 0, "no finding is parsed again")
        self.assertEqual([one.call_count for one in (outcomes, summaries, blocks, sections, parsed, formatted)], [0] * 6)

    def test_advancing_only_the_observation_clock_recomputes_no_summary(self):
        # 09U: a summary is kept by its rendered cells; `timing.observed_at` (and the Run's age) alone changes no cell.
        import datetime
        job, exchange = many_rounds(40)
        job["created_at"] = "2026-11-26T09:00:00.000Z"      # so `timing.job_age` ticks with the clock
        self.clocks = tui.Clocks()
        fed = Source(tui.document(job), exchange)
        session = job_tui.Session(fed, clock=lambda: self.clocks.now, wall=lambda: self.clocks.wall)
        session.state = dataclasses.replace(session.state, diagnostics=False)
        tui.read(session)
        session.key("open")
        tui.read(session)
        first = session.frame(30, 120)
        held = session.view.job(session.state.job_id)
        self.assertEqual(len(job_tui._steps(session.view, held)[0]), 80)
        later = datetime.datetime.strptime(tui.NOW, "%Y-%m-%dT%H:%M:%S.%fZ") + datetime.timedelta(seconds=5)
        fed.next = tui.document(job, observed_at=later.strftime("%Y-%m-%dT%H:%M:%S.000Z"))
        self.clocks.advance(5)
        with mock.patch.object(job_tui, "_summary", wraps=job_tui._summary) as summaries, \
                mock.patch.object(job_tui, "_step_outcome", wraps=job_tui._step_outcome) as outcomes, \
                mock.patch.object(job_tui, "_step_cells", wraps=job_tui._step_cells) as cells, \
                mock.patch.object(job_observation, "finding_count", wraps=job_observation.finding_count) as counted, \
                mock.patch.object(job_observation, "finding_blocks", wraps=job_observation.finding_blocks) as parsed:
            tui.read(session)
            moved = session.frame(30, 120)
        held = session.view.job(session.state.job_id)
        self.assertEqual({str(phase["timing"].get("observed_at")) for phase in held[1]["phases"]}, {fed.next["observed_at"]}, "only the clock moved")
        self.assertEqual([one.call_count for one in (summaries, outcomes, cells, counted)], [0] * 4, "no summary is made again")
        self.assertEqual([line for line in moved.lines if re.match(r"[> ] \d+ ", line)], [line for line in first.lines if re.match(r"[> ] \d+ ", line)])
        self.assertLessEqual(parsed.call_count, 2, "at most the shown pane's findings")
        # A time the row does not show (a verdict's) makes no summary again.
        exchange["stages"][1]["attempts"][3]["verdicts"][0]["recorded_at"] = "2026-11-26T11:16:30.000Z"
        fed.exchange = exchange
        with mock.patch.object(job_tui, "_summary", wraps=job_tui._summary) as summaries:
            tui.read(session)
            session.frame(30, 120)
        self.assertEqual(summaries.call_count, 0)
        # With d, a tick of the Run's age keeps the diagnostic block's key: it shows no clock.
        session.state = dataclasses.replace(session.state, diagnostics=True)
        held = session.view.job(session.state.job_id)
        key = lambda: job_tui._detail_page(session.state, session.view, session.view.job(session.state.job_id), 30, 120, [])["pane content"]
        before = key()
        later = later + datetime.timedelta(minutes=7)
        fed.next = tui.document(job, observed_at=later.strftime("%Y-%m-%dT%H:%M:%S.000Z"))
        self.clocks.advance(420)
        tui.read(session)
        self.assertNotEqual(session.view.job(session.state.job_id)[1]["phases"][0]["timing"]["job_age"], held[1]["phases"][0]["timing"]["job_age"])
        self.assertEqual(key(), before)
        session.state = dataclasses.replace(session.state, diagnostics=False)
        # A changed cell makes that summary again, and only it.
        job["stages"][1]["provider_sessions"][0]["worker_id"] = "worker-other"
        fed.next = tui.document(job, observed_at=later.strftime("%Y-%m-%dT%H:%M:%S.000Z"))
        with mock.patch.object(job_tui, "_summary", wraps=job_tui._summary) as summaries:
            tui.read(session)
            session.frame(30, 120)
        self.assertEqual([call.args[0]["attempt"]["attempt"] for call in summaries.call_args_list], ["review-1"])


if __name__ == "__main__":
    unittest.main()
