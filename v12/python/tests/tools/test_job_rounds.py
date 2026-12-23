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
            "provider_sessions": [{"attempt_id": one, "outcome": "fresh", "reason": "first turn",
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


def recorded(findings_two=None, opened_two="2026-11-26T10:30:00.000Z"):
    """The recorded exchange `run_progress.exchange` returns for `run_job()`: the review's first findings cite
    the attachment its retained response carries."""
    return {"job_id": RUN, "stages": [
        {"stage_id": RUN + "/implementation", "kind": "implementation", "review": False, "producer": True, "judges": None, "attempts": [
            _attempt("impl-1", 1, "2026-11-26T10:00:00.000Z", "2026-11-26T10:08:00.000Z", "superseded-by-correction",
                     report={"recap": IMPLEMENTER_ONE, "files": [{"name": "attachments/notes.md", "text": NOTES_ONE, "problem": None}],
                             "problem": None}),
            _attempt("impl-2", 2, "2026-11-26T10:20:00.000Z", None, None,
                     report={"recap": IMPLEMENTER_TWO, "files": [], "problem": None})]},
        {"stage_id": RUN + "/review", "kind": "review", "review": True, "producer": False, "judges": "implementation", "attempts": [
            _attempt("review-1", 1, "2026-11-26T10:09:00.000Z", "2026-11-26T10:15:00.000Z", None,
                     verdicts=[{"verdict_id": "verdict-1", "disposition": "changes-requested", "recorded_at": "2026-11-26T10:15:00.000Z",
                                "reviewed_attempt": "impl-1",
                                "findings": {"path": "/custody/review-1/findings/findings.txt", "text": FINDINGS_ONE + "\n" + CITING, "problem": None}}],
                     report={"recap": None, "problem": None, "files": [
                         {"name": "attachments/review.md", "text": REVIEW_MD, "problem": None},
                         {"name": "attachments/reproduce.py", "text": None, "problem": "retained evidence unreadable at /custody/review-1/r1 for sha256:00"}]}),
            _attempt("review-2", 2, opened_two, None, None,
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

    def phase_lines(self, session, columns, stage="implementation"):
        """The selected phase's complete lines, as the paint lays them out (the keys read the same list)."""
        view, state = session.view, session.state
        held = view.job(state.job_id)
        phase = next(one for one in held[1]["phases"] if one["stage_id"] == RUN + "/" + stage)
        return job_tui._details_block(state, view, held, phase, True, columns, label=phase["phase_label"])

    def test_two_rounds_render_every_report_and_finding_whole_in_order(self):
        session = self.opened()
        self.assertEqual(self.fed.asked[-1], RUN, "Details read the selected Run's rounds")
        self.assertFalse(session.state.diagnostics, "plain words are the default")
        for columns in (60, 100, 160):
            lines = self.phase_lines(session, columns)
            self.assertTrue(all(job_tui.cells(line) <= columns for line in lines), columns)
            self.assertFalse(any(line.endswith("…") for line in lines[1:]), "nothing below the head line is cut")
            flat = _flat(lines)
            pieces = _expected("Round 1", IMPLEMENTER_ONE, NOTES_ONE, "Verdict: changes requested", FINDINGS_ONE, CITING,
                               "attachments/review.md:", REVIEW_MD,
                               "attachments/reproduce.py not shown: retained evidence unreadable at /custody/review-1/r1",
                               "Round 2", IMPLEMENTER_TWO, "Verdict: accepted", FINDINGS_TWO)
            at = 0
            for piece in pieces:
                found = flat.find(piece, at)
                self.assertGreaterEqual(found, 0, (columns, piece[:60]))
                at = found + len(piece)
            self.assertIn("Implementer: 8m 12s, $1.23, replaced by a correction round", flat)
            self.assertIn("Review: 8m 12s, $2.46, accepted", flat)
        head = self.phase_lines(session, 160)[0]
        row = tui.seen(tui.document(run_job()), RUN)["phases"][0]["row_position"]
        self.assertEqual(head, "> implementation (role) " + row + " · round 2 · claude opus@high")
        # The review phase tells the same exchange.
        self.assertIn(_expected(FINDINGS_ONE)[0], _flat(self.phase_lines(session, 100, "review")))

    def test_the_painted_screen_scrolls_to_the_last_finding(self):
        """The scroll limit measures the lines the paint lays out, under the phase's own (long) label too."""
        long = "Code implementation of the whole feature, named by its template"
        for columns, label in ((80, None), (80, long), (60, long)):
            with self.subTest(columns=columns, label=label), contextlib.ExitStack() as stack:
                if label:
                    stack.enter_context(mock.patch.object(job_tui, "_phase_label", return_value=label))
                session = self.opened()
                painted = []
                for _ in range(3000):
                    frame = session.frame(24, columns)
                    painted.extend(frame.lines[:-1])
                    if ", 0 below)" in frame.lines[-1] or session.state.stage_id != RUN + "/implementation":
                        break
                    session.key("down")
                flat = _flat(painted)
                for piece in _expected(NOTES_ONE, FINDINGS_ONE, REVIEW_MD, FINDINGS_TWO):
                    self.assertIn(piece.split()[-1], flat)
                self.assertEqual(_flat(session.frame(24, columns).lines[:-1]).split()[-1], _expected(FINDINGS_TWO)[0].split()[-1],
                                 "the last line of the phase is reachable")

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
        plain = session.frame(200, 100).lines
        self.assertIn(" d diagnostics ", session.frame(200, 100).lines[-1])
        session.key("diagnostics")
        self.assertTrue(session.state.diagnostics)
        shown = session.frame(200, 100).lines
        view, state = session.view, session.state
        held = view.job(state.job_id)
        phases = held[1]["phases"]
        width = max(15, *(len(one["phase_label"]) for one in phases))
        for phase in phases:
            block = job_tui._phase_block(phase, phase["stage_id"] == state.stage_id, 100, label=phase["phase_label"], label_width=width)
            at = shown.index(block[0])
            self.assertEqual(list(shown[at:at + len(block)]), block, "each phase is exactly today's diagnostic block")
        self.assertNotIn(_expected(FINDINGS_ONE)[0][:40], _flat(shown))
        session.key("diagnostics")
        self.assertFalse(session.state.diagnostics)
        self.assertEqual(session.frame(200, 100).lines, plain)
        self.assertEqual(job_tui.key_name(ord("d")), "diagnostics")
        help_lines = job_tui._help_lines(job_tui.State(help_from=job_tui.DETAIL), 100)
        self.assertTrue(any(line.strip().startswith("d ") and "diagnostics" in line for line in help_lines))
        self.assertTrue(job_tui.HELP.startswith("d (in a Run's Details): show or hide every diagnostic"))
        session.key("help")
        small = session.frame(8, 60).lines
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
        self.assertIn(_expected(FINDINGS_ONE)[0], flat, "the rest of the exchange is still shown")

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
        lines = job_tui._details_block(state, view, held, phase, True, 200, label=phase["phase_label"])
        self.assertIn("      Pending action: review: Owner Start required", lines)
        self.assertIn("      " + job_observation.COMMAND_FACT.rstrip() + " " + command, lines)
        self.assertIn("      No progress: 2 round(s) at cost tier 1", lines)
        self.assertFalse([line for line in lines if "Full Job ID" in line or "context fresh" in line], "identities and lifecycle are diagnostics")

    def test_a_reader_that_fails_never_fails_the_view(self):
        session = self.opened(OSError("the control store is gone"))
        text = "\n".join(session.frame(40, 100).lines)
        self.assertIn("Rounds not shown: the recorded rounds could not be read: OSError: the control store is gone", text)
        self.assertIn("implementation (role) done", text, "the phases are still shown")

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
        self.assertEqual(set(document), {"schema", "run", "job", "phases", "exchanges", "unavailable"})
        self.assertEqual(document["schema"], "baton.job-rounds/1")
        self.assertEqual(set(document["phases"][0]), {"phase", "label", "kind", "state", "round", "elapsed", "worker", "exchange", "caps"})
        [exchange] = document["exchanges"]
        self.assertEqual(set(exchange), {"phases", "rounds"})
        self.assertEqual([one["round"] for one in exchange["rounds"]], [1, 2])
        self.assertEqual([[one["attempt"] for one in round_["attempts"]] for round_ in exchange["rounds"]],
                         [["impl-1", "review-1"], ["impl-2", "review-2"]])
        common = {"round", "phase", "kind", "role", "attempt", "episode", "opened_at", "ended_at", "duration", "cost", "outcome", "problem", "report"}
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


if __name__ == "__main__":
    unittest.main()
