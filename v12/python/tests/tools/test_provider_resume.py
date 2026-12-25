"""Job 05K: best-effort provider session resume (owner ruling 2026-12-16,
design K: one container per attempt; a resume is an ordinary attempt IN PLACE
on the Job's line, and a failed one ends as an abandoned correction whose
line the existing restore puts back before one fresh successor runs).

SIMULATED PROVIDERS ONLY. The end-to-end cases run the real composed
deployment (`test_provider_selection.SelectedBase` and its Codex variant):
real Job, Control and Authority stores, `single_worker` input composition,
the line's workspace and provider HOMEs, the real Claude and Codex adapters entered
through `baton_worker`, their production argv, `_ran_provider` capture and
terminal observation, and the host's attribution, settlement, ending and
status readers. Only the provider process is a deterministic script at the
adapter's process seam (`_run_provider`), which writes a transcript where the
CLI would and answers a resume as scripted; the engine is the harness's
recording fake, so "one container" is one recorded start. No model, image,
engine or credential is live; nothing here is live coverage.
"""
import errno
import fcntl
import hashlib
import json
import os
import re
import runpy
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid
from contextlib import ExitStack
from pathlib import Path
from unittest import TestCase, mock

WORKER = Path(__file__).resolve().parents[3] / "worker"
for _place in (str(WORKER), str(WORKER.parent / "python" / "src" / "baton_v12")):
    if _place not in sys.path:
        sys.path.append(_place)

from baton_v12 import provider_policy as policy
from baton_v12.contracts import ContractRefusal, digest
from baton_v12.provider_policy import attribution
from baton_v12.worker_manager import (ControlStore, intake, model_attribution, provider_home, review_cycles,
                                      session_continuity)
from tests.manager import provider_fixtures, codex_fixtures
from tests.manager.disk_roots import disk_backed_root
from tests.tools import test_provider_selection as selection
from tests.tools import test_stage_execution as composed
from tests.tools import test_owner_phase_start as owner
from tests.tools import test_design_approval as design

SESSION = "11111111-2222-4333-8444-555555555555"
OTHER = "99999999-2222-4333-8444-555555555555"
# Owner ruling 2026-12-24: captured real transcripts, sanitized (`sanitize.py` beside them).
TRANSCRIPTS = Path(__file__).resolve().parents[1] / "fixtures" / "transcripts"
CLAUDE_REAL = "11111111-2222-4333-8444-555555555555"
CODEX_REAL = "66666666-7777-4888-8999-aaaaaaaaaaaa"
ATTACHED = composed.TheComposedJobTraversesReviewAndAcceptance.ATTACHED
CITING = composed.TheComposedJobTraversesReviewAndAcceptance.CITING
FINDINGS = "THE REVIEW'S FINDINGS:\n"
JUNK = "attachments/probe-junk.md"
STAGE = "job-a/implementation"
ADMITTED = "print('the corrected harness')\n"


def claude_record(session=SESSION, text="a turn", kind="user"):
    """One conversation record in the shape the Claude CLI's transcript has."""
    return json.dumps({"type": kind, "sessionId": session, "uuid": str(uuid.uuid4()),
                       "message": {"role": kind, "content": text}}).encode() + b"\n"


LINE = claude_record()


def _digest(raw):
    return "sha256:" + hashlib.sha256(raw).hexdigest()


class ResumeScript:
    """The scripted provider's resume behaviour, shared by both adapters.

    `behaviour` answers a resume vector: `accept` continues the requested
    session; `refuse` fails the turn (exit 1); `error` exits 0 with an error
    result in the requested session; `other` succeeds in another session;
    `timeout` never finishes; `damage` destroys the workspace it was given
    and then fails. Every resume that is not accepted first does work a real
    one could -- edits the candidate, adds a file and writes a response
    attachment -- all of it on the Job's line, where the attempt runs."""

    behaviour = "accept"
    line = None  # the Job line's own checkout, once the case knows it

    def script_setup(self):
        self.turn_log = []     # (resumed session or None, prompt)
        self.fresh_sees = []   # what the workspace held when each fresh vector started
        self.probe_sees = []   # where each resume ran, and what the LINE held meanwhile
        self.bounds = []       # (resumed session or None, the invocation's own timeout)

    def line_now(self):
        line = Path(self.line) if self.line else None
        return {"harness": (line / "harness.py").read_text() if line and (line / "harness.py").exists() else None,
                "junk": bool(line) and (line / "probe-junk.txt").exists(),
                "git": bool(line) and (line / ".git").exists()}

    def junk(self, cwd):
        import claude_agent
        Path(cwd, "harness.py").write_text("print('probe junk')\n")
        Path(cwd, "probe-junk.txt").write_text("junk\n")
        place = Path(claude_agent.worker_response.ROOT, JUNK)
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text("probe junk\n")
        if self.behaviour == "damage":
            self.damage(cwd)
            shutil.rmtree(Path(cwd, ".git"))
            for name in os.listdir(cwd):
                if name not in ("probe-junk.txt", "proposal", "handoff", "blocking-fifo"):
                    target = Path(cwd, name)
                    shutil.rmtree(target) if target.is_dir() else target.unlink()

    def damage(self, cwd):
        """Hostile leftovers: a FIFO where each declared member would be
        written (reading one blocks forever), and a response of another id."""
        import claude_agent
        for name in ("proposal", "handoff"):
            shutil.rmtree(Path(cwd, name), ignore_errors=True)
            os.mkfifo(Path(cwd, name))
        os.mkfifo(Path(cwd, "blocking-fifo"))
        self.fifos = [str(Path(cwd, name)) for name in ("proposal", "handoff", "blocking-fifo")]

    def observed_workspace(self, cwd):
        import claude_agent
        return {"cwd": cwd, "probe_file": Path(cwd, "probe-junk.txt").exists(),
                "harness": Path(cwd, "harness.py").read_text() if Path(cwd, "harness.py").exists() else None,
                "response_junk": Path(claude_agent.worker_response.ROOT, JUNK).exists()}


class ClaudeScript(ResumeScript):
    """The scripted Claude CLI: a transcript under HOME per session, a
    terminal naming its session and cost, and the scripted resume answer."""

    def setUp(self):
        super().setUp()
        self.script_setup()

    def provider(self, **operands):
        inner = super().provider(**operands)

        def run(argv, **options):
            if argv[0] != "claude" or argv == ["claude", "--version"]:
                return inner(argv, **options)
            resumed = argv[argv.index("--resume") + 1] if "--resume" in argv else None
            self.turn_log.append((resumed, argv[-1]))
            self.bounds.append((resumed, options.get("timeout")))
            if resumed is not None:
                # `candidate`: a review prompt's candidate tree's harness.py, as the resumed turn saw it.
                named = re.search(r"Assess whether the change at (\S+) meets them", argv[-1])
                held = Path(named.group(1), "harness.py") if named else None
                self.probe_sees.append(dict(self.line_now(), cwd=options["cwd"],
                                            candidate=held.read_text() if held and held.is_file() else None))
            if resumed is not None and self.behaviour != "accept":
                self.invocations.append(list(argv))
                self.junk(options["cwd"])
                if self.behaviour == "timeout":
                    raise subprocess.TimeoutExpired(argv, options.get("timeout") or 1)
                if self.behaviour in ("refuse", "error", "damage"):
                    # `error`: exit 0 and the REQUESTED session, but an error
                    # result -- never a successful resume (review r2 F7).
                    os.write(options["stdout"], provider_fixtures.terminal(
                        *self.reported, subtype="error_during_execution", is_error=True, session_id=resumed))
                    return subprocess.CompletedProcess(argv, 0 if self.behaviour == "error" else 1)
                # `other` (review r4 F7, the wrong-id response): the provider
                # does everything a good turn does -- the edits and a complete,
                # valid response -- and exits 0, in ANOTHER session.
                self.terminal_changes = {"session_id": OTHER, "total_cost_usd": 0.5, "num_turns": 1,
                                         "usage": {"input_tokens": 3, "output_tokens": 1}}
                return inner(argv, **options)
            if resumed is None and len(self.turn_log) > 1:
                self.fresh_sees.append(self.observed_workspace(options["cwd"]))
            session = resumed or str(uuid.uuid4())
            # Every attempt's workspace is mounted at one in-container path
            # (`/output`), so the CLI keys every transcript of a line alike.
            place = Path(options["env"]["HOME"], ".claude/projects", "-output")
            place.mkdir(parents=True, exist_ok=True)
            with open(place / (session + ".jsonl"), "ab") as transcript:
                transcript.write(claude_record(session, "turn %d" % len(self.turn_log)))
            self.terminal_changes = {"session_id": session, "total_cost_usd": 0.25, "num_turns": 2,
                                     "usage": {"input_tokens": 10, "output_tokens": 4, "cache_read_input_tokens": 100}}
            return inner(argv, **options)
        return run

    def correction_prompts(self):
        return [prompt for resumed, prompt in self.turn_log if FINDINGS in prompt]


class ClaudeResumeCase(ClaudeScript, selection.SelectedBase):
    """A Claude implementation corrected after a changes-requested review
    whose findings cite attachments (05H)."""

    def tick(self, held):
        from baton_v12.job_manager import sweep
        from tests.job_manager import fixtures
        return sweep(held.job, held.composed, now=fixtures.NOW)

    def implementations(self, held):
        return list(self.worker_of(held.composed, "implementation").stage._prepared)

    def rejected(self):
        """An implementation and a changes-requested review citing
        attachments; the Job line's checkout is `self.line` from here on."""
        held = self.implemented()
        self.line = held.roots["workspace"]
        self.assertEqual(os.path.basename(self.line), "checkout")
        self.reject(held)
        return held

    def reject(self, held, known=()):
        self.drive(held.job, held.composed, "review", "waiting")
        [review] = [one for one in self.worker_of(held.composed, "review").stage._prepared if one not in known]
        report = {"schema": "baton.review-report/1", "verdict": "changes-requested", "findings": CITING}
        self.assertEqual(self.turn(held.control, "review", review, self.mounted(held.composed, "review", review),
                                   edits={"review-report.json": json.dumps(report), **ATTACHED}), 0)
        held.review = review
        return review

    def next_attempt(self, held, known, ticks=16):
        """Ordinary ticks until the stage has prepared ONE new attempt."""
        for _ in range(ticks):
            self.tick(held)
            fresh = [one for one in self.implementations(held) if one not in known]
            if fresh and self.states(held.job, held.composed).get("implementation") == "waiting":
                self.assertEqual(len(fresh), 1, fresh)
                return fresh[0], self.mounted(held.composed, "implementation", fresh[0])
        self.fail(f"no new implementation attempt was prepared: {self.states(held.job, held.composed)}; "
                  f"the last tick answered {self.tick(held)!r}")

    def corrected(self, edits=None):
        """`rejected`, then the correction attempt's turn and its ending;
        answers `(held, second, roots)`."""
        held = self.rejected()
        second, roots = self.next_attempt(held, [held.attempt_id])
        self.assertEqual(self.turn(held.control, "implementation", second, roots,
                                   edits=edits or {"harness.py": "print('round two')\n"}), 0)
        self.drive(held.job, held.composed, "implementation", "completed")
        return held, second, roots

    def tree(self, place):
        listed = subprocess.run(["git", "-C", place, "ls-files"], capture_output=True, text=True,
                                env=self.environment()).stdout.split()
        return {name: Path(place, name).read_text() for name in listed}

    def line_row(self, held):
        from baton_v12.job_manager import episodes
        line = self.worker_of(held.composed, "implementation").stage.deployment.line_for("job-a")
        return review_cycles.line_of(held.control, line["line_id"])

    def endings(self, held):
        from baton_v12.job_manager import episodes
        return [(one["attempt_id"], one["ended_state"]) for one in episodes.episodes_of(held.job, STAGE)]

    def starts_of(self, attempt):
        return [argv for argv in self.engine.starts if any("attempt_id=" + attempt in part for part in argv)]

    def assert_one_container_over(self, attempt, mounted, never=()):
        """Exactly one container was started for the attempt, its workspace
        bind names `mounted`, and no bind names any of `never`."""
        [argv] = self.starts_of(attempt)
        sources = [dict(item.split("=", 1) for item in part.split(",") if "=" in item).get("source")
                   for part in argv if "source=" in part]
        self.assertIn(mounted, sources)
        for place in never:
            self.assertNotIn(place, sources)
            self.assertFalse([one for one in sources if one and one.startswith(place + os.sep)], sources)

    def assert_correction_inputs(self, held, second, roots, prompt):
        """The task, the correction findings and every 05H attachment are
        delivered beside the task and named in the prompt, byte for byte."""
        from baton_v12.contracts import digest_of_bytes
        from baton_v12.worker_manager import provider_context
        self.assertIn(FINDINGS + CITING, prompt)
        inputs = roots["inputs"]
        delivered = json.loads(Path(inputs, provider_context.CORRECTION_ATTACHMENTS_DOCUMENT).read_text())
        self.assertEqual(delivered["attempt_id"], second)
        for index, entry in enumerate(delivered["attachments"]):
            raw = Path(inputs, provider_context.CORRECTION_ATTACHMENT_FILE.format(index)).read_bytes()
            if entry["name"] in ATTACHED:
                self.assertEqual(raw, ATTACHED[entry["name"]].encode())
            self.assertEqual(entry["digest"], digest_of_bytes(raw))
            self.assertIn(f"  {entry['name']}: {entry['path']} ", prompt)
        task = json.loads(Path(inputs, "task.json").read_text())
        self.assertIn(task["instructions"], prompt)
        correction = json.loads(Path(inputs, provider_context.CORRECTION_DOCUMENT).read_text())
        self.assertEqual(correction["findings"], CITING)


class ClaudeCorrectionResumes(ClaudeResumeCase):
    """THE RESUME IN PLACE. The correction attempt resumes the first
    attempt's session on the Job's own line, in its own container; it is an
    ordinary attempt and ends as one."""

    def test_the_correction_resumes_in_place_on_the_line(self):
        from baton_v12.worker_manager.attempts import attempt_runtime_of
        held = self.rejected()
        guarded, honest = [], provider_home.start_guard

        def guard(*args, **kwargs):
            from contextlib import contextmanager

            @contextmanager
            def watched():
                with honest(*args, **kwargs) as locked:
                    live = [one for one in self.implementations(held) if one != held.attempt_id]
                    before = [attempt_runtime_of(held.control, one)["execution_runtime"] for one in live]
                    yield locked
                    guarded.append((locked, before, [attempt_runtime_of(held.control, one)["execution_runtime"]
                                                     for one in live]))
            return watched()
        with mock.patch.object(provider_home, "start_guard", side_effect=guard):
            second, roots = self.next_attempt(held, [held.attempt_id])
        # Review r3 F4: this attempt's `start-requested` transition committed
        # INSIDE its provider HOME's lock.
        self.assertIn((True, ["not-started"], ["start-requested"]), guarded)
        first = session_continuity.settled_of(held.control, held.attempt_id)
        self.assertEqual((first["outcome"], first["reason"]), ("fresh", "first attempt"))
        decision = session_continuity.decision_of(held.control, second)
        self.assertEqual((decision["mode"], decision["session_id"], decision["from_attempt"], decision["carry"]),
                         ("resume", first["session_id"], held.attempt_id, False))
        # DESIGN K: the attempt's workspace IS the line; nothing is copied
        # and no other folder exists beside the checkout for it.
        self.assertEqual(roots["workspace"], self.line)
        self.assert_one_container_over(second, self.line)
        self.assertEqual(self.turn(held.control, "implementation", second, roots,
                                   edits={"harness.py": "print('round two')\n"}), 0)
        [seen] = self.probe_sees
        self.assertEqual(seen["cwd"], self.line)
        self.drive(held.job, held.composed, "implementation", "completed")
        self.assertEqual(self.line_row(held)["line_path"], self.line)
        self.assertEqual(self.tree(self.line).get("harness.py"), "print('round two')\n")
        self.assertIsNone(session_continuity.abandoned_of(held.control, second))
        self.assertIsNone(intake.abandoned_gate_discharge_of(held.control, second))
        home = provider_home.location(self.config["provider_home_root"],
                                      model_attribution.selection_of(held.control, second)["delivery"]["home_identity"]) / "home"
        [transcript] = list(home.glob(".claude/projects/*/" + first["session_id"] + ".jsonl"))
        # The digest the decision carried is of the transcript as the first
        # attempt left it (the resumed turn appended to it afterwards).
        self.assertEqual(decision["transcript_digest"], _digest(transcript.read_bytes().splitlines(True)[0]))
        # ONE invocation: the resume vector, carrying exactly the fresh prompt.
        corrections = [(resumed, prompt) for resumed, prompt in self.turn_log if FINDINGS in prompt]
        self.assertEqual([resumed for resumed, _ in corrections], [first["session_id"]])
        self.assert_correction_inputs(held, second, roots, corrections[0][1])
        settled = session_continuity.settled_of(held.control, second)
        self.assertEqual((settled["outcome"], settled["session_id"], settled["requested"], settled["reason"]),
                         ("resumed", first["session_id"], first["session_id"], None))
        self.assertEqual([one["kind"] for one in settled["invocations"]], ["probe"])
        self.assertEqual((settled["cost_microusd"], settled["cost_state"], settled["usage_state"], settled["turns"]),
                         (250000, "measured", "measured", 2))
        self.assertEqual(settled["elapsed_state"], "measured")
        # Attribution binds the resume to the manager's decision and matches.
        assessed = model_attribution.assessment_of(held.control, second)
        self.assertEqual((assessed["outcome"], assessed["attribution"]["resume"]), ("matched", {"outcome": "resumed"}))
        # Owner ruling 2026-12-24: the review resumes like any stage; its first round has nothing to resume.
        review = session_continuity.label_of(held.control, held.review)
        self.assertEqual((review["outcome"], review["reason"]), ("fresh", "first attempt"))
        # One attempt per round, nothing replaced.
        self.assertEqual(self.endings(held), [(held.attempt_id, "superseded-by-correction"), (second, None)])
        # F1: the reservation made before the resume is released by its
        # ordinary ending (a resume that worked consumed no extra attempt).
        from baton_v12.job_manager import job_control
        reserved = job_control.resume_reservation_in(held.job._connection, second)
        self.assertIn(None if reserved is None else reserved["outcome"], (None, "released"))
        from tools import job_observation
        text = job_observation.provider_session_text(session_continuity.label_of(held.control, second))
        self.assertTrue(text.startswith("context resumed session " + first["session_id"][:12]), text)
        self.assertIn("$0.25", text)

    def test_a_second_correction_resumes_again_on_the_same_line(self):
        held, second, roots = self.corrected()
        self.reject(held, known=[held.review])
        third, later = self.next_attempt(held, [held.attempt_id, second])
        decision = session_continuity.decision_of(held.control, third)
        first = session_continuity.settled_of(held.control, held.attempt_id)
        self.assertEqual((decision["mode"], decision["session_id"], decision["from_attempt"]),
                         ("resume", first["session_id"], second))
        self.assertEqual(later["workspace"], self.line)
        self.assert_one_container_over(third, self.line)
        self.assertEqual(self.turn(held.control, "implementation", third, later,
                                   edits={"harness.py": "print('round three')\n"}), 0)
        self.drive(held.job, held.composed, "implementation", "completed")
        self.assertEqual(self.line_row(held)["line_path"], self.line)
        self.assertEqual(self.tree(self.line).get("harness.py"), "print('round three')\n")
        self.assertEqual(session_continuity.settled_of(held.control, third)["outcome"], "resumed")


class ClaudeReviewResumes(ClaudeResumeCase):
    """Owner ruling 2026-12-24: EVERY stage is sticky, a review exactly like a
    coder. The review's next round, on the same worker, resumes the review's
    OWN session -- never the implementation's -- and its prompt carries the
    new candidate as the next message of that conversation. A review writes
    no line, so its failed resume is abandoned with nothing to restore and one
    fresh successor reviews the same checkpoint."""

    def reviews(self, held):
        return list(self.worker_of(held.composed, "review").stage._prepared)

    def next_review(self, held, known, ticks=16):
        for _ in range(ticks):
            self.tick(held)
            fresh = [one for one in self.reviews(held) if one not in known]
            if fresh and self.states(held.job, held.composed).get("review") == "waiting":
                self.assertEqual(len(fresh), 1, fresh)
                return fresh[0]
        self.fail(f"no new review attempt was prepared: {self.states(held.job, held.composed)}")

    def review_endings(self, held):
        from baton_v12.job_manager import episodes
        return [(one["attempt_id"], one["ended_state"]) for one in episodes.episodes_of(held.job, "job-a/review")]

    def test_a_reviews_second_round_resumes_its_own_session_on_the_same_worker(self):
        held, second, roots = self.corrected()
        first_review = held.review
        reviewed = session_continuity.settled_of(held.control, first_review)
        coded = session_continuity.settled_of(held.control, second)
        self.assertNotEqual(reviewed["session_id"], coded["session_id"])
        later = self.reject(held, known=[first_review])
        for _ in range(8):
            if session_continuity.settled_of(held.control, later) is not None:
                break
            self.tick(held)
        decision = session_continuity.decision_of(held.control, later)
        self.assertEqual((decision["mode"], decision["session_id"], decision["from_attempt"], decision["carry"]),
                         ("resume", reviewed["session_id"], first_review, False))
        # The resumed review turn is the review's own conversation, given the round-2 prompt over the NEW
        # candidate: it names this round's mounted tree, which holds the correction when the turn runs.
        resumed = [(session, prompt) for session, prompt in self.turn_log if session == reviewed["session_id"]]
        self.assertEqual(len(resumed), 1, self.turn_log)
        # The implementation's correction resumed first; the review's turn is the last resumed one.
        self.assertEqual(len(self.probe_sees), 2, self.probe_sees)
        self.assertEqual(self.probe_sees[-1]["candidate"], "print('round two')\n", self.probe_sees)
        settled = session_continuity.settled_of(held.control, later)
        self.assertEqual((settled["outcome"], settled["session_id"], settled["phase"]), ("resumed", reviewed["session_id"], "review"))
        # The implementation's session is resumed only by the implementation.
        self.assertEqual(session_continuity.decision_of(held.control, second)["session_id"],
                         session_continuity.settled_of(held.control, held.attempt_id)["session_id"])

    def test_a_failed_review_resume_is_abandoned_and_one_fresh_review_follows(self):
        held, second, roots = self.corrected()
        first_review = held.review
        self.drive(held.job, held.composed, "review", "waiting")
        [later] = [one for one in self.reviews(held) if one != first_review]
        self.assertEqual(session_continuity.decision_of(held.control, later)["mode"], "resume")
        self.behaviour = "refuse"
        report = {"schema": "baton.review-report/1", "verdict": "accepted", "findings": "never published"}
        self.assertEqual(self.turn(held.control, "review", later, self.mounted(held.composed, "review", later),
                                   edits={"review-report.json": json.dumps(report)}), 0)
        self.behaviour = "accept"
        successor = self.next_review(held, [first_review, later])
        record = session_continuity.abandoned_of(held.control, later)
        self.assertEqual(record["declaration"], "resume discarded: " + record["reason"])
        self.assertIsNotNone(intake.abandoned_gate_discharge_of(held.control, later))
        endings = self.review_endings(held)
        self.assertEqual(endings[-2:], [(later, "resume-discarded"), (successor, None)])
        # Nothing of the discarded turn was recorded as a verdict.
        self.assertEqual(review_cycles.verdicts_for_attempt(held.control, later), [])
        decision = session_continuity.decision_of(held.control, successor)
        self.assertEqual((decision["mode"], decision["from_attempt"], decision["reason"]),
                         ("fresh", later, record["declaration"]))
        self.assertEqual(session_continuity.settled_of(held.control, later)["outcome"], "discarded")
        from baton_v12.job_manager import job_control
        reserved = job_control.resume_reservation_in(held.job._connection, later)
        self.assertIn(None if reserved is None else reserved["outcome"], (None, "consumed"))
        # The fresh successor reviews the same checkpoint and its verdict is the review's.
        accepted = {"schema": "baton.review-report/1", "verdict": "accepted", "findings": "fine"}
        self.assertEqual(self.turn(held.control, "review", successor, self.mounted(held.composed, "review", successor),
                                   edits={"review-report.json": json.dumps(accepted)}), 0)
        self.drive(held.job, held.composed, "review", "completed")
        self.assertEqual([one["disposition"] for one in review_cycles.verdicts_for_attempt(held.control, successor)], ["accepted"])


class ClaudeRefusedResumeIsDiscarded(ClaudeResumeCase):
    """THE DISCARD (design K). A resume that does not end in a proved turn
    is ended by the manager as an ABANDONED CORRECTION, declared "resume
    discarded: <reason>"; the existing `restore_abandoned_correction` puts
    the line back at the correction's base checkpoint; the stage then opens
    exactly ONE fresh successor attempt of the same correction round over
    the restored line. The successor is not a correction round and not a
    no-progress attempt, and each attempt had the full bound."""

    behaviour = "refuse"
    reason = r"^the resume ended without a complete successful result in the requested session$"
    reads = []           # what the worker of the failed resume read of what the turn left
    kinds = ["probe"]    # the invocations its ledger settled

    def discarded(self):
        from baton_v12.job_manager import job_control
        held = self.rejected()
        second, place = self.next_attempt(held, [held.attempt_id])
        self.assertEqual(place["workspace"], self.line)
        self.rounds = job_control.rounds_used_in(held.job._connection, "job-a")
        self.streak = self.streak_of(held)
        self.reviewed = self.line_row(held)["current_checkpoint_id"]
        # Review r4 F7: the worker of a failed resume reads NOTHING the turn
        # left -- no response preflight or collection, no inbox catch-up.
        import claude_agent
        import worker_inbox
        self.worker_read = []
        spies = [mock.patch.object(module, name, side_effect=lambda *a, _name=name, _real=getattr(module, name), **k: (
            self.worker_read.append(_name), _real(*a, **k))[1])
                 for module, name in ((claude_agent.worker_response, "preflight"), (claude_agent.worker_response, "collect"),
                                      (worker_inbox, "catchup_state"))]
        for spy in spies:
            spy.start()
        try:
            self.assertEqual(self.turn(held.control, "implementation", second, place,
                                       edits={"harness.py": "print('never published')\n"}), 0)
        finally:
            for spy in spies:
                spy.stop()
        self.assertEqual(self.worker_read, self.reads)
        third, roots = self.next_attempt(held, [held.attempt_id, second])
        return held, second, third, roots

    def streak_of(self, held):
        from baton_v12.job_manager import cost_tier
        return cost_tier.streak(held.job, {"job_id": "job-a", "stage_id": STAGE}, 1)

    def generation_of(self, held, attempt):
        from baton_v12.worker_manager.attempts import assignment_of
        return assignment_of(held.control, attempt)["generation"]

    def assert_discarded(self, held, second, third, roots):
        from baton_v12.job_manager import job_control
        first = session_continuity.settled_of(held.control, held.attempt_id)
        deployment = self.worker_of(held.composed, "implementation").stage.deployment
        # The resume ran IN PLACE: its one container mounted the line.
        self.assertEqual([seen["cwd"] for seen in self.probe_sees], [self.line])
        self.assert_one_container_over(second, self.line)
        # THE MANAGER-MADE ABANDONMENT RECORD, and behind it the existing
        # abandoned-attempt ending: the declaration, its cleanup and the
        # discharge of the gate its fence installed.
        record = session_continuity.abandoned_of(held.control, second)
        self.assertEqual((record["attempt_id"], record["requested"], record["declaration"]),
                         (second, first["session_id"], "resume discarded: " + record["reason"]))
        self.assertRegex(record["reason"], self.reason)
        cleanup = intake.abandonment_cleanup_of(held.control, attempt_id=second,
                                                retention_policy_digest=deployment.retention_policy_digest)
        self.assertIsNotNone(cleanup)
        self.assertIsNotNone(intake.abandoned_gate_discharge_of(held.control, second))
        # THE EXISTING RESTORE, unchanged: completed once for this attempt
        # and generation, at the correction's base checkpoint.
        restored = review_cycles.abandoned_correction_of(held.control, attempt_id=second,
                                                         generation=self.generation_of(held, second))
        self.assertEqual(restored["checkpoint_id"], self.reviewed)
        # Exactly one successor, in the same round, over the restored line.
        self.assertEqual(self.endings(held), [(held.attempt_id, "superseded-by-correction"),
                                              (second, "resume-discarded"), (third, None)])
        self.assertEqual(roots["workspace"], self.line)
        self.assert_one_container_over(third, self.line)
        row = self.line_row(held)
        self.assertEqual((row["line_path"], row["current_checkpoint_id"]), (self.line, self.reviewed))
        self.assertEqual(self.tree(self.line).get("harness.py"), ADMITTED)
        self.assertNotIn("probe-junk.txt", os.listdir(self.line))
        # Review r4 F1: a reservation made before the resume is consumed by
        # the discard, exactly once.
        reserved = job_control.resume_reservation_in(held.job._connection, second)
        self.assertIn(None if reserved is None else reserved["outcome"], (None, "consumed"))
        self.assertIsNone(job_control.resume_reservation_in(held.job._connection, third))
        # NOT a correction round, NOT a no-progress attempt.
        self.assertEqual(job_control.rounds_used_in(held.job._connection, "job-a"), self.rounds)
        self.assertEqual(self.streak_of(held), self.streak)
        # The successor is decided fresh, for that reason, and is delivered
        # the same correction.
        decision = session_continuity.decision_of(held.control, third)
        self.assertEqual((decision["mode"], decision["from_attempt"], decision["reason"]),
                         ("fresh", second, record["declaration"]))
        settled = session_continuity.settled_of(held.control, second)
        self.assertEqual((settled["outcome"], settled["session_id"], settled["requested"]),
                         ("discarded", None, first["session_id"]))
        self.assertRegex(settled["reason"], self.reason)
        self.assertEqual([one["kind"] for one in settled["invocations"]], self.kinds)
        # Never a hold.
        from baton_v12.job_manager import correction_hold
        self.assertIsNone(correction_hold.current(held.job, "job-a"))

    def finish(self, held, second, third, roots):
        self.assertEqual(self.turn(held.control, "implementation", third, roots,
                                   edits={"harness.py": "print('round two')\n"}), 0)
        self.drive(held.job, held.composed, "implementation", "completed")
        first = session_continuity.settled_of(held.control, held.attempt_id)
        corrections = [(resumed, prompt) for resumed, prompt in self.turn_log if FINDINGS in prompt]
        self.assertEqual([resumed for resumed, _ in corrections], [first["session_id"], None])
        self.assert_correction_inputs(held, third, roots, corrections[1][1])
        # The fresh vector started from exactly the restored workspace.
        self.assertEqual(self.fresh_sees[-1], {"cwd": self.line, "probe_file": False, "harness": ADMITTED,
                                               "response_junk": False})
        # Each attempt had the FULL bound: no time was shared.
        resume_bound, fresh_bound = [bound for resumed, bound in self.bounds[-2:]]
        self.assertIsNotNone(resume_bound)
        self.assertEqual(resume_bound, fresh_bound)
        # The published candidate is the fresh attempt's alone, on the line.
        self.assertEqual(self.line_row(held)["line_path"], self.line)
        published = self.tree(self.line)
        self.assertEqual(published.get("harness.py"), "print('round two')\n")
        self.assertNotIn("probe-junk.txt", published)
        fresh = session_continuity.settled_of(held.control, third)
        self.assertEqual(fresh["outcome"], "fresh")
        self.assertTrue(fresh["reason"].startswith("resume discarded: "))
        self.assertEqual(model_attribution.assessment_of(held.control, third)["outcome"], "matched")
        # Review r4 F1: the successor's own ending neither grows nor resets
        # the no-progress streak.
        self.assertEqual(self.streak_of(held), self.streak)
        # Still exactly one successor; later ticks open nothing and restore
        # nothing again.
        for _ in range(3):
            self.tick(held)
        self.assertEqual([state for _, state in self.endings(held)][:2], ["superseded-by-correction", "resume-discarded"])
        self.assertEqual(len(self.endings(held)), 3)
        self.assertEqual(self.tree(self.line).get("harness.py"), "print('round two')\n")
        # TWO ROWS: status and the TUI read one label per attempt.
        from tools import job_observation
        labels = session_continuity.labels_of(held.control, {"episodes": [
            {"attempt_id": attempt} for attempt, _ in self.endings(held)]})
        self.assertEqual([one["outcome"] for one in labels], ["fresh", "discarded", "fresh"])
        text = job_observation.provider_session_text(labels[1])
        self.assertTrue(text.startswith("resume discarded: "), text)
        self.assertTrue(job_observation.provider_session_text(labels[2]).startswith("context fresh (resume discarded: "))

    def test_a_failed_resume_ends_as_an_abandoned_correction_and_one_fresh_successor_runs_over_the_restored_line(self):
        held, second, third, roots = self.discarded()
        self.assert_discarded(held, second, third, roots)
        self.finish(held, second, third, roots)


class ClaudeOtherSessionIsDiscarded(ClaudeRefusedResumeIsDiscarded):
    behaviour = "other"


class ClaudeErrorResultIsDiscarded(ClaudeRefusedResumeIsDiscarded):
    behaviour = "error"


class ClaudeTimedOutResumeIsDiscarded(ClaudeRefusedResumeIsDiscarded):
    behaviour = "timeout"
    reason = r"^the resume did not complete: the provider did not finish within [0-9]+s$"


class HeldRestore(ClaudeRefusedResumeIsDiscarded):
    """A failed resume whose line cannot be restored YET. The attempt is
    ended as abandoned, its episode is NOT ended and no successor is opened
    over a line nothing proves restored; every tick says so and names the
    owner's exit."""

    SELECTOR = "/instances/one/instance.json"
    test_a_failed_resume_ends_as_an_abandoned_correction_and_one_fresh_successor_runs_over_the_restored_line = None

    def held_restore(self):
        from tools import account_identities
        # This fixture's stores are not inside an installed instance, so the
        # shared exit composer is given the selector an instance would name.
        honest = account_identities.cancel_exit
        self.enterContext(mock.patch.object(account_identities, "cancel_exit", side_effect=lambda jobs, selector, **named: (
            honest(jobs, self.SELECTOR, **named))))
        held = self.rejected()
        second, place = self.next_attempt(held, [held.attempt_id])
        self.reviewed = self.line_row(held)["current_checkpoint_id"]
        self.assertEqual(self.turn(held.control, "implementation", second, place,
                                   edits={"harness.py": "print('never published')\n"}), 0)
        spoken = []
        for _ in range(4):
            spoken = [one for one in self.tick(held)["spoken"] if one["attempt_id"] == second]
        [said] = spoken
        self.assertEqual((said["act"], said["outcome"]), ("conclude", "deferred"))
        message = said["detail"]["message"]
        self.assertTrue(message.startswith("resume discarded: "), message)
        self.assertIn("so no fresh attempt is started", message)
        # THE EXITS, STRUCTURED: each complete command its own member, shown
        # verbatim as its own fact by status and the TUI.
        from baton_v12.job_manager import reading, status
        from tests.job_manager import fixtures
        from tools import job_observation
        projected = status(held.job, reading._ReadOnly(held.control), observed_at=fixtures.NOW)
        stage = next(one for one in projected["jobs"][0]["stages"] if one["kind"] == "implementation")
        [label] = [one for one in stage["provider_sessions"] if one["attempt_id"] == second]
        # Round 11: in the one shape every refusal's exits have (05L-D), each
        # command an ARGV; a reader prints it joined by the shell's own rule.
        self.assertEqual([(one["label"], type(one["command"]), sorted(one)) for one in label["exits"]],
                         [("cancel", list, ["command", "label", "text"]), ("re-run", list, ["command", "label", "text"])])
        cancel, rerun = [shlex.join(one["command"]) for one in label["exits"]]
        self.assertRegex(cancel, r"^\S*baton-v12-stack job cancel \S+ --run job-a --instance " + self.SELECTOR + " --reason ")
        self.assertRegex(rerun, r"^\S*baton-v12-stack job replace-run \S+ --instance " + self.SELECTOR
                         + r" --expect-run job-a --request-id [0-9a-f-]{36} --reason ")
        facts = job_observation.resume_held_facts(stage)
        self.assertEqual([one for one in facts if job_observation.is_command_fact(one)],
                         [job_observation.COMMAND_FACT + cancel, job_observation.COMMAND_FACT + rerun])
        # The sentence repeats each command it can; one too long to repeat
        # (a long instance selector) is NAMED there and the exits carry it
        # whole (rc.11 batch D review, CORNER-LATER). Either way it is bounded.
        from baton_v12.contracts.errors import MESSAGE_LIMIT, _SAID_LIMIT
        self.assertLessEqual(len(message), MESSAGE_LIMIT)
        for label, command in (("cancel", cancel), ("re-run", rerun)):
            if len(command) <= _SAID_LIMIT:
                self.assertIn(command, message)
            else:
                self.assertNotIn(command, message)
                self.assertIn(f"the command this refusal carries as its `{label}` exit (too long to print in this sentence)", message)
        self.held_message = message
        self.assertIsNotNone(session_continuity.abandoned_of(held.control, second))
        self.assertIsNotNone(intake.abandoned_gate_discharge_of(held.control, second))
        self.assertIsNone(review_cycles.abandoned_correction_of(held.control, attempt_id=second,
                                                                generation=self.generation_of(held, second)))
        self.assertEqual(self.endings(held), [(held.attempt_id, "superseded-by-correction"), (second, None)])
        self.assertEqual(self.implementations(held), [held.attempt_id, second])
        self.assertEqual(self.line_row(held)["state"], "writing", "the line is handed to nobody")
        return held, second


class ClaudeDamagingResumeIsHeld(ClaudeRefusedResumeIsDiscarded):
    """The resume destroys the workspace it was given -- its `.git`
    included -- and fails. Batch D (06O merged with 05K): the retained
    checkpoint is in Baton's own line repository (DESIGN FILE-1), which is
    never mounted, so it did not go with the workspace. The failed resume is
    discarded like any other: the line is refilled from Baton's checkpoint and
    one fresh successor runs. (Before 06O the checkpoint lived in the
    workspace's own repository and this restore refused for good; the
    owner's cancel exit on a held restore is covered by
    `ClaudeUnreadableLeftoverIsRestoredOnceRemovable`.)"""

    behaviour = "damage"


class ClaudeUnreadableLeftoverIsRestoredOnceRemovable(HeldRestore):
    """Review r5 blocker 5 (rule G3). The failed resume leaves a directory
    with no permissions at all on the line. The restore cannot remove it and
    holds; once it can, the SAME recovery settles the execution that failed,
    restores and opens the one fresh successor."""

    def junk(self, cwd):
        super().junk(cwd)
        locked = Path(cwd, "locked")
        (locked / "inner").mkdir(parents=True)
        (locked / "inner" / "file").write_text("left by the failed resume\n")
        os.chmod(locked / "inner", 0)
        os.chmod(locked, 0)
        self.locked = [locked, locked / "inner"]
        self.addCleanup(lambda: [os.chmod(one, 0o700) for one in self.locked if os.path.lexists(one)])

    def test_a_held_restore_is_retried_until_it_completes_and_then_opens_one_successor(self):
        from baton_v12.job_manager import job_control
        self.rounds = self.streak = None
        held, second = self.held_restore()
        for one in self.locked:
            os.chmod(one, 0o700)
        self.rounds = job_control.rounds_used_in(held.job._connection, "job-a")
        self.streak = self.streak_of(held)
        third, roots = self.next_attempt(held, [held.attempt_id, second])
        self.assertFalse(os.path.lexists(self.locked[0]))
        self.assertFalse([one for one in session_continuity.labels_of(held.control, {"episodes": [
            dict(attempt_id=attempt, ended_state=ended) for attempt, ended in self.endings(held)]}) if "exits" in one],
            "a restored line has no hold left to leave")
        self.assert_discarded(held, second, third, roots)
        self.finish(held, second, third, roots)

    def test_a_held_restore_holds_with_working_exits_and_opens_no_successor(self):
        """The owner's exit from a held restore works (moved here from
        `ClaudeDamagingResumeIsHeld` in batch D: under 06O that line is
        restorable): the cancellation ends the Run, with no successor and no
        restore behind it."""
        from baton_v12.job_manager import cancellation
        from tests.job_manager import fixtures
        held, second = self.held_restore()
        cancellation.request(held.job, job_id="job-a", reason="the line of a discarded resume could not be restored")
        for _ in range(6):
            last = self.tick(held)
        report = cancellation.report(held.job, "job-a", now=fixtures.NOW, observed_of=lambda entry: (
            cancellation.observed_from(held.control, entry["attempt"]["attempt_id"])))
        self.assertEqual(report["shutdown"], "complete", (report, last))
        self.assertEqual(self.implementations(held), [held.attempt_id, second])

    def test_a_retried_capture_archives_the_workers_git_once(self):
        """Batch D review r1 item K: every held tick asks the capture of the
        discarded turn again; its worker `.git` evidence is archived ONCE for
        the attempt and every retry reuses it."""
        from baton_v12.checkpoint_profiles import WORKER_GIT_EVIDENCE, line_repository
        held, second = self.held_restore()
        evidence = os.path.join(os.path.dirname(line_repository(self.line)), WORKER_GIT_EVIDENCE)
        archived = sorted(os.listdir(evidence))
        for _ in range(4):
            self.tick(held)
        self.assertEqual(sorted(os.listdir(evidence)), archived)
        self.assertEqual([name for name in os.listdir(evidence) if second in name or name.endswith(".partial")],
                         ["turn-" + second + ".tar"])


class ClaudeDeeplyNestedLeftoverHoldsWithABoundedCause(HeldRestore):
    """Batch D review r1 item 4. The failed resume leaves a directory chain
    nested so deep that its copy into Baton's repository names a path longer
    than any refusal may be (ENAMETOOLONG). The hold quotes that cause
    SHORTENED, stays within the refusal bound and keeps its structured
    exits, and the owner's cancel exit still ends the Run."""

    def junk(self, cwd):
        super().junk(cwd)
        handle = os.open(cwd, os.O_RDONLY | os.O_DIRECTORY)
        try:
            for depth in range(17):
                name = f"{depth:02d}-" + "n" * 240
                os.mkdir(name, dir_fd=handle)
                inner = os.open(name, os.O_RDONLY | os.O_DIRECTORY, dir_fd=handle)
                os.close(handle)
                handle = inner
        finally:
            os.close(handle)

    def test_a_long_cause_is_shortened_and_the_exits_still_work(self):
        from baton_v12.contracts.errors import MESSAGE_LIMIT
        from baton_v12.job_manager import cancellation
        from tests.job_manager import fixtures
        held, second = self.held_restore()
        [said] = [one for one in self.tick(held)["spoken"] if one["attempt_id"] == second]
        message = said["detail"]["message"]
        self.assertLessEqual(len(message), MESSAGE_LIMIT)
        self.assertIn("characters ...]", message)
        self.assertIn("so no fresh attempt is started", message)
        cancellation.request(held.job, job_id="job-a", reason="the line of a discarded resume could not be restored")
        for _ in range(6):
            last = self.tick(held)
        report = cancellation.report(held.job, "job-a", now=fixtures.NOW, observed_of=lambda entry: (
            cancellation.observed_from(held.control, entry["attempt"]["attempt_id"])))
        self.assertEqual(report["shutdown"], "complete", (report, last))
        self.assertEqual(self.implementations(held), [held.attempt_id, second])


class ClaudeLongSelectorAndCauseHoldWithinTheRefusalBound(ClaudeDeeplyNestedLeftoverHoldsWithABoundedCause):
    """rc.11 batch D review (CORNER-LATER). A long workspace path (the
    shortened ENAMETOOLONG cause) AND a long instance selector (about 1,700
    characters, in both exit commands): the sentence once repeated both
    commands, reached about 4,554 characters and an AssertionError escaped
    instead of the refusal. It now names the commands it cannot repeat, stays
    within MESSAGE_LIMIT, and the structured exits keep each command whole
    (`held_restore` asserts both), so the owner's cancel exit still works."""

    SELECTOR = "/" + "/".join(f"{index:02d}-" + "s" * 200 for index in range(8)) + "/instance.json"

    def test_a_long_cause_is_shortened_and_the_exits_still_work(self):
        self.assertGreater(len(self.SELECTOR), 1600)
        super().test_a_long_cause_is_shortened_and_the_exits_still_work()
        self.assertIn("exit (too long to print in this sentence)", self.held_message)
        self.assertNotIn(self.SELECTOR, self.held_message)


class ClaudeResumeWhoseRepairDiesIsDiscarded(ClaudeRefusedResumeIsDiscarded):
    """Review r5 blocker 4 (rule G3): no repair preflight after a failure.
    The resume itself is proved, its response is not valid, and the response
    repair -- a second invocation in the same session -- never finishes. The
    resume is discarded at once: the response the failed turn left is not
    preflighted a second time and nothing of the turn is collected."""

    reason = r"^the resumed turn's response repair did not succeed in the requested session$"
    reads = ["preflight", "collect"]  # ONE check of the proved turn's response (it collects once), no more
    kinds = ["probe", "repair"]

    def provider(self, **operands):
        import claude_agent
        scripted = super().provider(**operands)

        def run(argv, **options):
            if argv[0] != "claude" or "--resume" not in argv:
                return scripted(argv, **options)
            if getattr(self, "resumed_once", False):
                # The repair of the resumed turn: it never returns.
                raise subprocess.TimeoutExpired(argv, options.get("timeout") or 1)
            self.resumed_once, self.behaviour = True, "accept"
            try:
                done = scripted(argv, **options)
            finally:
                self.behaviour = "refuse"
            # A good turn in the requested session -- that left no response.
            Path(claude_agent.worker_response.ROOT, claude_agent.worker_response.NAME).unlink()
            return done
        return run


class ClaudeLostLedgerIsDiscarded(ClaudeRefusedResumeIsDiscarded):
    """Review r6 blocker 4. A resumed turn COMPLETES -- its worker wrote
    `output.json` onto the line and answered `completed` -- and the ledger
    that alone proves a resume is then lost. Nothing proves the resume, so
    the manager ends it as an abandoned correction like any other failed
    resume: nothing of what the turn wrote is published, the line is
    restored and the fresh successor runs."""

    behaviour = "accept"
    lost = r"."

    def lose(self, ledger):
        ledger.unlink()

    def test_a_failed_resume_ends_as_an_abandoned_correction_and_one_fresh_successor_runs_over_the_restored_line(self):
        from baton_v12.worker_manager import attempt_logs
        held = self.rejected()
        second, place = self.next_attempt(held, [held.attempt_id])
        self.reviewed = self.line_row(held)["current_checkpoint_id"]
        self.assertEqual(self.turn(held.control, "implementation", second, place,
                                   edits={"harness.py": "print('never published')\n"}), 0)
        self.assertTrue(Path(self.line, "output.json").is_file(), "the completed turn left its envelope")
        selected = model_attribution.selection_of(held.control, second)
        self.lose(Path(attempt_logs.AttemptLogs(root=selected["logs_root"], attempt_id=second).place(session_continuity.LEDGER)))
        third, roots = self.next_attempt(held, [held.attempt_id, second])
        self.assertEqual(self.endings(held), [(held.attempt_id, "superseded-by-correction"),
                                              (second, "resume-discarded"), (third, None)])
        record = session_continuity.abandoned_of(held.control, second)
        self.assertTrue(record["declaration"].startswith("resume discarded: "), record)
        self.assertRegex(record["reason"], self.lost)
        restored = review_cycles.abandoned_correction_of(held.control, attempt_id=second,
                                                         generation=self.generation_of(held, second))
        self.assertEqual(restored["checkpoint_id"], self.reviewed)
        self.assertEqual((roots["workspace"], self.tree(self.line).get("harness.py")), (self.line, ADMITTED))
        self.assertFalse(Path(self.line, "output.json").exists())
        decision = session_continuity.decision_of(held.control, third)
        self.assertEqual((decision["mode"], decision["from_attempt"], decision["reason"]),
                         ("fresh", second, record["declaration"]))


class ClaudeInterruptedLedgerIsDiscarded(ClaudeLostLedgerIsDiscarded):
    """The stopgap until Job 05T: a ledger that ends at the resumed turn's
    start takes the same one ending. Job 0AE: an unanswered start proves no
    restart (a worker can return without logging an invocation), so it is
    never called one."""

    lost = r"^the worker reported no resume outcome$"

    def lose(self, ledger):
        raw = ledger.read_bytes().splitlines(True)
        [at] = [index for index, line in enumerate(raw) if json.loads(line).get("event") == "start"]
        ledger.write_bytes(b"".join(raw[:at + 1]))


class Dying:
    """Inject one manager death at a named point, then keep ticking."""

    def die_once(self, target, name, when=lambda *a, **k: True, after=False):
        honest, fired = getattr(target, name), []

        def dying(*args, **kwargs):
            if not fired and when(*args, **kwargs):
                fired.append(True)
                if after:
                    honest(*args, **kwargs)
                raise RuntimeError("the manager process died here")
            return honest(*args, **kwargs)
        patch = mock.patch.object(target, name, side_effect=dying)
        patch.start()
        self.addCleanup(patch.stop)
        return fired

    def ticks(self, held, count=16):
        """Ordinary ticks; an injected death ends its tick and no more."""
        died = 0
        for _ in range(count):
            try:
                self.tick(held)
            except RuntimeError as failure:
                self.assertEqual(str(failure), "the manager process died here")
                died += 1
        return died

    def second_attempt(self, held):
        for _ in range(16):
            try:
                self.tick(held)
            except RuntimeError as failure:
                self.assertEqual(str(failure), "the manager process died here")
            fresh = [one for one in self.implementations(held) if one != held.attempt_id]
            if fresh and self.states(held.job, held.composed).get("implementation") == "waiting":
                return fresh[0], self.mounted(held.composed, "implementation", fresh[0])
        self.fail(f"the correction attempt was never prepared: {self.states(held.job, held.composed)}")



class CrashBoundaries(Dying, ClaudeRefusedResumeIsDiscarded):
    """A manager process that dies at each boundary of a failed resume's
    ending. Each case injects the death once, at the named point, then lets
    ordinary ticks continue: the attempt is abandoned once, the line is
    restored once, and exactly one fresh successor is opened."""

    def failed(self):
        from baton_v12.job_manager import job_control
        held = self.rejected()
        second, place = self.next_attempt(held, [held.attempt_id])
        self.rounds = job_control.rounds_used_in(held.job._connection, "job-a")
        self.streak = self.streak_of(held)
        self.reviewed = self.line_row(held)["current_checkpoint_id"]
        self.assertEqual(self.turn(held.control, "implementation", second, place,
                                   edits={"harness.py": "print('never published')\n"}), 0)
        return held, second

    def profile_of(self, held):
        return self.worker_of(held.composed, "implementation").stage.deployment.profile

    def restores(self, held):
        return held.control._connection.execute(
            "SELECT COUNT(*) FROM operations WHERE kind = ? AND state = 'committed'",
            (review_cycles.RESTORE_KIND,)).fetchone()[0]

    def one_outcome(self, held, second, fired, deaths=1):
        died = self.ticks(held, 6)
        self.assertEqual((fired, died), ([True], deaths))
        third, roots = self.next_attempt(held, [held.attempt_id, second])
        self.assertEqual(self.restores(held), 1)
        self.assert_discarded(held, second, third, roots)
        self.finish(held, second, third, roots)
        self.assertEqual(self.restores(held), 1)

    test_a_failed_resume_ends_as_an_abandoned_correction_and_one_fresh_successor_runs_over_the_restored_line = None

    def test_a_death_after_the_abandonment_record(self):
        held, second = self.failed()
        self.one_outcome(held, second, self.die_once(session_continuity, "abandon", after=True))

    def test_a_death_before_the_declaration(self):
        held, second = self.failed()
        self.one_outcome(held, second, self.die_once(intake, "abandon_attempt"))

    def test_a_death_after_the_declaration_and_before_its_gate_is_discharged(self):
        held, second = self.failed()
        self.one_outcome(held, second, self.die_once(intake, "abandon_attempt", after=True))

    def test_a_death_after_the_discharge_and_before_the_restore(self):
        held, second = self.failed()
        self.one_outcome(held, second, self.die_once(intake, "discharge_abandoned_quiescence_gate", after=True))

    def test_a_death_inside_the_restore_before_its_first_command(self):
        """The restore's execution is claimed and nothing ran: the existing
        settlement accounts for it and the restore takes the next episode."""
        held, second = self.failed()
        self.one_outcome(held, second, self.die_once(self.profile_of(held), "restore_checkpoint"))

    def test_a_death_inside_the_restore_after_the_checkout_was_reset(self):
        held, second = self.failed()
        self.one_outcome(held, second, self.die_once(self.profile_of(held), "restore_checkpoint", after=True))

    def test_a_death_after_the_restore_completed(self):
        held, second = self.failed()
        self.one_outcome(held, second, self.die_once(review_cycles, "restore_abandoned_correction", after=True))

    def test_a_death_after_the_episode_ended(self):
        from baton_v12.job_manager import episodes
        held, second = self.failed()
        self.one_outcome(held, second, self.die_once(episodes, "discard_resumed", after=True))

    def test_a_death_after_the_reservation_was_reconciled(self):
        """The whole ending committed; the manager dies before its tick is
        over, so the fresh successor is opened by a later one."""
        from baton_v12.job_manager import job_control
        held, second = self.failed()
        fired = self.die_once(job_control, "reconcile_resume", after=True,
                              when=lambda jobs, attempt, outcome: outcome == job_control.RESUME_CONSUMED)
        self.one_outcome(held, second, fired)

    def restarted(self, held):
        held.composed.close()
        held.job.close()
        held.control.close()
        engine, honest_stores = self.engine, self.stores
        with mock.patch.object(self, "stores", side_effect=lambda unused: honest_stores("resume-restarted")), \
                mock.patch.object(self, "quiescing", return_value=engine):
            held.job, held.control, held.composed = self.serving()

    def test_a_manager_restarted_before_a_failed_resume_was_ended_ends_it_once(self):
        held, second = self.failed()
        self.restarted(held)
        third, roots = self.next_attempt(held, [held.attempt_id, second])
        self.assertEqual(self.restores(held), 1)
        self.assert_discarded(held, second, third, roots)
        self.finish(held, second, third, roots)

    def test_a_manager_restarted_while_the_resume_runs_keeps_it(self):
        """The container outlives the manager: the decision is not made
        again, nothing is abandoned and the resumed attempt ends as itself."""
        self.behaviour = "accept"
        held = self.rejected()
        second, place = self.next_attempt(held, [held.attempt_id])
        decision = session_continuity.decision_of(held.control, second)
        # The container holds its launch; the fixture reads it from the manager
        # that prepared it, so it is taken before that manager is gone.
        launch = self.job_execution_for("implementation", second)
        self.restarted(held)
        with mock.patch.object(self, "job_execution_for", return_value=launch):
            self.assertEqual(self.turn(held.control, "implementation", second, place,
                                       edits={"harness.py": "print('round two')\n"}), 0)
        self.drive(held.job, held.composed, "implementation", "completed")
        self.assertEqual(session_continuity.decision_of(held.control, second), decision)
        self.assertEqual(session_continuity.settled_of(held.control, second)["outcome"], "resumed")
        self.assertIsNone(session_continuity.abandoned_of(held.control, second))
        self.assertEqual(self.restores(held), 0)
        self.assertEqual(self.endings(held), [(held.attempt_id, "superseded-by-correction"), (second, None)])
        self.assertEqual(self.tree(self.line).get("harness.py"), "print('round two')\n")

    def test_a_new_manager_process_finishes_a_restore_its_predecessor_died_in(self):
        """A REAL restart: the stores and the composition are closed and
        reopened, so the restore's claimed execution belongs to another
        manager incarnation and only its settlement lets the new one retry."""
        held, second = self.failed()
        fired = self.die_once(self.profile_of(held), "restore_checkpoint")
        self.assertEqual(self.ticks(held, 2), 1)
        self.assertEqual(fired, [True])
        self.restarted(held)
        third, roots = self.next_attempt(held, [held.attempt_id, second])
        self.assertEqual(self.restores(held), 1)
        self.assertEqual(self.endings(held), [(held.attempt_id, "superseded-by-correction"),
                                              (second, "resume-discarded"), (third, None)])
        self.assertEqual((roots["workspace"], self.tree(self.line).get("harness.py")), (self.line, ADMITTED))
        self.assertNotIn("probe-junk.txt", os.listdir(self.line))
        decision = session_continuity.decision_of(held.control, third)
        self.assertEqual((decision["mode"], decision["from_attempt"]), ("fresh", second))

    def test_a_restore_interrupted_mid_refill_is_finished_only_behind_its_settlement(self):
        """Batch D review r1 item 10 (06O x 05K). The manager dies inside the
        restoration's refill: Baton's repository is back on the checkpoint, the
        workspace is half emptied and the refill marker stands. While the
        settlement cannot prove the earlier execution stopped (SIMULATED: it
        refuses as for a still-running launch), every tick holds and NOTHING
        empties or rewrites the workspace -- not the replayed abandonment's
        capture, not the restore. Once the settlement can answer, the restore
        finishes and one fresh successor runs."""
        from baton_v12.checkpoint_profiles import REFILLING, line_repository
        held, second = self.failed()
        profile = self.profile_of(held)
        fired = self.die_once(profile, "_run", when=lambda argv, what, **named: what == "fresh workspace commit")
        still_running = ContractRefusal("refused", "precondition", "a recorded restoration launch is still running")
        settling = mock.patch.object(review_cycles, "settle_restoration_execution", side_effect=still_running)
        settling.start()
        self.addCleanup(settling.stop)
        for _ in range(8):
            if self.ticks(held, 1):
                break
        self.assertEqual((fired, self.restores(held)), ([True], 0))
        marker = os.path.join(os.path.dirname(line_repository(self.line)), REFILLING)
        self.assertTrue(os.path.lexists(marker))

        def snapshot():
            found = {}
            for root, directories, files in os.walk(self.line):
                for name in directories + files:
                    place = os.path.join(root, name)
                    status = os.lstat(place)
                    found[os.path.relpath(place, self.line)] = (status.st_ino, status.st_mtime_ns, status.st_size)
            return found

        before = snapshot()
        for _ in range(4):
            self.tick(held)
        self.assertEqual(snapshot(), before)
        settling.stop()
        self.assertTrue(os.path.lexists(marker))
        self.assertEqual(self.restores(held), 0)
        third, roots = self.next_attempt(held, [held.attempt_id, second])
        self.assertFalse(os.path.lexists(marker))
        self.assertEqual(self.restores(held), 1)
        self.assert_discarded(held, second, third, roots)
        self.finish(held, second, third, roots)


class ManagerProcessDeath(CrashBoundaries):
    """Round 9 (review r8 items 4 and C-f; owner ruling 2026-12-16, split):
    until Job 05T an interrupted resume found after a restart is ENDED and
    the next attempt runs FRESH. Each case forks a real manager process over
    the same persisted stores and kills it without unwinding (`os._exit`),
    then reopens every store in this process, as a restart does."""

    for _name in [one for one in dir(CrashBoundaries) if one.startswith("test_")]:
        locals()[_name] = None
    del _name

    def paused_before_preparation(self, held):
        """Ordinary ticks until the correction attempt is recorded and about
        to be prepared; everything before that happened in this process."""
        from tools import single_worker
        honest = single_worker._SingleWorker._prepared

        def pausing(worker, stage, row, attempt_id):
            if stage["stage_id"] == STAGE and attempt_id != held.attempt_id:
                raise RuntimeError("the manager process died here")
            return honest(worker, stage, row, attempt_id)
        with mock.patch.object(single_worker._SingleWorker, "_prepared", pausing):
            self.assertEqual(self.ticks(held, 16) > 0, True)

    def closed(self, held):
        """This process stops being the manager: its stores are closed and
        its instance guard is given up by every holder, so the forked
        process ACQUIRES the instance as a started manager does."""
        from baton_v12.worker_manager import workspaces
        held.composed.close()
        held.job.close()
        held.control.close()
        for guard in list(workspaces._HELD_GUARDS.values()):
            while workspaces._HELD_GUARDS.get(guard.place) is guard:
                guard.release()

    def reopened(self, held, name):
        engine, honest_stores = self.engine, self.stores
        with mock.patch.object(self, "stores", side_effect=lambda unused: honest_stores(name)), \
                mock.patch.object(self, "quiescing", return_value=engine):
            held.job, held.control, held.composed = self.serving()

    def killed(self, held, arm, ticks=16):
        """Fork a manager over the same stores; `arm(die)` installs the
        death, which reports `reached` and leaves with no unwinding."""
        self.closed(held)
        read, write = os.pipe()
        child = os.fork()
        if child == 0:                                   # pragma: no cover
            code = 3
            try:
                os.close(read)
                self.reopened(held, "resume-child")

                def die(*unused):
                    os.write(write, b"reached")
                    os._exit(9)
                arm(die)
                for _ in range(ticks):
                    self.tick(held)
            except BaseException:
                import traceback
                traceback.print_exc()
                code = 4
            os._exit(code)
        os.close(write)
        signalled = os.read(read, 16)
        os.close(read)
        _pid, status = os.waitpid(child, 0)
        self.assertEqual(signalled, b"reached", "the child manager never reached the cut")
        self.assertEqual((os.WIFEXITED(status), os.WEXITSTATUS(status)), (True, 9))
        self.reopened(held, "resume-restarted")

    def decided_then_killed(self, cut="decision"):
        """A correction attempt whose RESUME IS DECIDED by a forked manager
        that is then killed: right after the decision is journalled, or
        (`cut="input"`) after the whole input root was composed and frozen
        and before the preparation's completion is recorded."""
        from baton_v12.job_manager import episodes, job_control
        held = self.rejected()
        self.reviewed = self.line_row(held)["current_checkpoint_id"]
        self.paused_before_preparation(held)
        self.rounds = job_control.rounds_used_in(held.job._connection, "job-a")

        def arm(die):
            from tools import single_worker
            honest, composed = session_continuity.decide, single_worker._SingleWorker._input

            def deciding(*args, **kwargs):
                answer = honest(*args, **kwargs)
                if answer["mode"] == "resume" and cut == "decision":
                    die()
                return answer

            def composing(worker, roots, assignment, boundary, stage=None):
                answer = composed(worker, roots, assignment, boundary, stage)
                if stage is not None and stage["stage_id"] == STAGE:
                    die()
                return answer
            session_continuity.decide = deciding
            if cut == "input":
                single_worker._SingleWorker._input = composing
        self.killed(held, arm)
        [second] = [one["attempt_id"] for one in episodes.episodes_of(held.job, STAGE) if one["attempt_id"] != held.attempt_id]
        return held, second

    def assert_left_by_the_death(self, held, second):
        from baton_v12.worker_manager import workspaces
        from baton_v12.worker_manager.attempts import attempt_runtime_of
        self.assertEqual(session_continuity.decision_of(held.control, second)["mode"], "resume")
        [(ordinal, window)] = workspaces.standing_preparation(held.control, second)
        self.assertEqual(json.loads(window["result"])["incarnation"], "resume-child")
        self.assertIsNone(workspaces.preparation_completed(held.control, second))
        writer = session_continuity.preparer_of(held.control, second, ordinal)
        self.assertNotEqual(writer["pid"], os.getpid())
        self.assertEqual(composed.stage_execution.manager_cessation(writer), "ended")
        runtime = attempt_runtime_of(held.control, second)
        self.assertEqual((runtime["execution_runtime"], runtime["runtime_id"]), ("not-started", None))
        self.assertIsNone(session_continuity.abandoned_of(held.control, second))
        return ordinal

    def assert_ended_and_one_fresh_successor(self, held, second, third, roots):
        from baton_v12.job_manager import correction_hold, job_control
        from baton_v12.worker_manager import workspaces
        from baton_v12.worker_manager.attempts import attempt_runtime_of
        first = session_continuity.settled_of(held.control, held.attempt_id)
        record = session_continuity.abandoned_of(held.control, second)
        self.assertEqual((record["requested"], record["reason"], record["declaration"]),
                         (first["session_id"], "interrupted by restart", "resume discarded: interrupted by restart"))
        # THE SETTLEMENT: the attempt never started, is ended at the Authority
        # and its owner, and no container was ever started for it.
        self.assertEqual(self.starts_of(second), [])
        runtime = attempt_runtime_of(held.control, second)
        self.assertEqual((runtime["execution_runtime"], runtime["cleanup"], runtime["runtime_id"]), ("destroyed", "complete", None))
        settled = intake.unstarted_settlement_of(held.control, attempt_id=second)
        self.assertEqual((settled["ended_before_start"], [one["state"] for one in settled["lines"]]), (True, ["correction-ready"]))
        self.assertEqual(settled["lines"][0]["checkpoint_id"], self.reviewed)
        # The dead writer's window is closed (never completed, never adopted)
        # and holds nothing of the instance any more.
        self.assertEqual(workspaces.standing_preparation(held.control, second), [])
        self.assertIsNone(workspaces.preparation_completed(held.control, second))
        self.assertNotIn(second, [one["attempt_id"] for one in workspaces.outstanding_preparations(held.control)])
        # No restore was needed or made: nothing ever ran over the line.
        self.assertEqual(self.restores(held), 0)
        # EXACTLY ONE successor, of the same round, decided FRESH for that
        # reason, in one container over the untouched line.
        self.assertEqual(self.endings(held), [(held.attempt_id, "superseded-by-correction"),
                                              (second, "resume-discarded"), (third, None)])
        decision = session_continuity.decision_of(held.control, third)
        self.assertEqual((decision["mode"], decision["from_attempt"], decision["reason"]),
                         ("fresh", second, "resume discarded: interrupted by restart"))
        self.assertEqual(roots["workspace"], self.line)
        self.assert_one_container_over(third, self.line)
        row = self.line_row(held)
        self.assertEqual((row["line_path"], row["current_checkpoint_id"]), (self.line, self.reviewed))
        self.assertEqual(self.tree(self.line).get("harness.py"), ADMITTED)
        label = session_continuity.label_of(held.control, second)
        self.assertEqual((label["outcome"], label["reason"]), ("discarded", "interrupted by restart"))
        reserved = job_control.resume_reservation_in(held.job._connection, second)
        self.assertIn(None if reserved is None else reserved["outcome"], (None, "consumed"))
        self.assertEqual(job_control.rounds_used_in(held.job._connection, "job-a"), self.rounds)
        self.assertIsNone(correction_hold.current(held.job, "job-a"))
        # The fresh attempt does the correction and is published; nothing
        # else is ever opened.
        self.assertEqual(self.turn(held.control, "implementation", third, roots,
                                   edits={"harness.py": "print('round two')\n"}), 0)
        self.drive(held.job, held.composed, "implementation", "completed")
        corrections = [(resumed, prompt) for resumed, prompt in self.turn_log if FINDINGS in prompt]
        self.assertEqual([resumed for resumed, _ in corrections], [None])
        self.assertEqual(self.tree(self.line).get("harness.py"), "print('round two')\n")
        self.assertEqual(session_continuity.settled_of(held.control, third)["outcome"], "fresh")
        self.assertEqual(self.implementations(held), [third])
        self.assertEqual(len(self.endings(held)), 3)

    def test_a_manager_killed_right_after_the_resume_decision_is_ended_and_one_fresh_successor_runs(self):
        held, second = self.decided_then_killed()
        self.assert_left_by_the_death(held, second)
        # The input root is partial: the decision was the last thing written.
        storage = self.worker_of(held.composed, "implementation").given["workspace_storage"]
        inputs = os.path.join(storage, second, "inputs")
        self.assertTrue(os.path.isfile(os.path.join(inputs, "task.json")))
        self.assertFalse(os.path.lexists(os.path.join(inputs, session_continuity.DOCUMENT)))
        self.assertFalse(os.path.lexists(os.path.join(inputs, "input.json")))
        third, roots = self.next_attempt(held, [held.attempt_id, second])
        self.assert_ended_and_one_fresh_successor(held, second, third, roots)

    def test_a_manager_killed_after_the_input_root_was_frozen_is_ended_the_same_way(self):
        held, second = self.decided_then_killed(cut="input")
        self.assert_left_by_the_death(held, second)
        third, roots = self.next_attempt(held, [held.attempt_id, second])
        self.assert_ended_and_one_fresh_successor(held, second, third, roots)

    def ending_cut(self, target, name):
        """The restarted manager itself dies inside the ending, right after
        the named act committed; the ending re-enters from its records."""
        held, second = self.decided_then_killed()
        fired = self.die_once(target, name, after=True)
        self.assertEqual((self.ticks(held, 4), fired), (1, [True]))
        third, roots = self.next_attempt(held, [held.attempt_id, second])
        self.assert_ended_and_one_fresh_successor(held, second, third, roots)

    def test_a_death_after_the_interrupted_abandonment_record(self):
        self.ending_cut(session_continuity, "abandon_interrupted")

    def test_a_death_after_the_pre_attach_fence(self):
        from tools import single_worker
        self.ending_cut(single_worker, "fence_pre_attach_abandonment")

    def test_a_death_after_the_never_started_settlement(self):
        self.ending_cut(intake, "settle_fenced_unstarted")

    def test_a_death_after_the_dead_writers_window_was_closed(self):
        from baton_v12.worker_manager import workspaces
        self.ending_cut(workspaces, "release_ceased_preparation")

    def test_a_death_after_the_interrupted_episode_ended(self):
        from baton_v12.job_manager import episodes
        self.ending_cut(episodes, "discard_resumed")

    def test_a_preparing_manager_that_is_not_proved_ended_is_left_alone(self):
        """The negative half: without the proof nothing is ended. A recorded
        writer the kernel still shows running, a window with no recorded
        writer, a writer of another PID namespace, or a manager that does not
        hold the instance guard: the window stands, as before round 9, and
        (round 10, B2) the answer is the hold with its exits."""
        from baton_v12.worker_manager import workspaces
        held, second = self.decided_then_killed()
        ordinal = self.assert_left_by_the_death(held, second)
        worker = self.worker_of(held.composed, "implementation")
        asked = []

        def captured(composition, serving, stage):
            asked.append((serving, dict(stage)))
            raise RuntimeError("the manager process died here")
        # 084L3: every template worker composes per lane; each lane's composition is a `StageComposition`.
        from tools import stage_execution
        with mock.patch.object(stage_execution.StageComposition, "resume_interrupted", captured):
            self.assertEqual(self.ticks(held, 1), 1)
        [(serving, stage)] = asked
        self.assertEqual(stage["attempt_id"], second)
        alive = composed.stage_execution.manager_process()
        self.assertEqual(composed.stage_execution.manager_cessation(alive), "running")
        self.assertEqual(composed.stage_execution.manager_cessation(dict(alive, started=alive["started"] + 1)), "ended")
        self.assertEqual(composed.stage_execution.manager_cessation(dict(alive, boot="an-earlier-boot")), "ended")
        self.assertEqual(composed.stage_execution.manager_cessation(dict(alive, pid_namespace="4:1")), "unknown")
        self.assertEqual(composed.stage_execution.manager_cessation(None), "unknown")
        for patched in (mock.patch.object(session_continuity, "preparer_of", return_value=alive),
                        mock.patch.object(session_continuity, "preparer_of", return_value=None),
                        mock.patch.object(session_continuity, "preparer_of", return_value=dict(alive, pid_namespace="4:1")),
                        mock.patch.object(workspaces, "held_manager_instance", return_value=None)):
            with patched:
                # Round 10 (B2): the answer is the HOLD, never an ending.
                answer = serving.stage.resume_interrupted(serving, stage)
            self.assertEqual((answer["attempt_id"], answer["held"]), (second, True))
            self.assertIn("is not proved ended, so the attempt is held", answer["said"])
            self.assertIsNone(session_continuity.abandoned_of(held.control, second))
            self.assertEqual([one for one, _ in workspaces.standing_preparation(held.control, second)], [ordinal])
        # An attempt decided FRESH is never this ending's, whatever died.
        with mock.patch.object(session_continuity, "decision_of", return_value={"mode": "fresh"}):
            self.assertIsNone(serving.stage.resume_interrupted(serving, stage))
        # The window's owner refuses the release itself without the guard.
        with mock.patch.object(workspaces, "held_manager_instance", return_value=None):
            with self.assertRaises(ContractRefusal):
                workspaces.release_ceased_preparation(held.control, serving.given["workspace_storage"], second, "unproved")
        self.assertEqual([one for one, _ in workspaces.standing_preparation(held.control, second)], [ordinal])
        # With the writer shown RUNNING an ordinary tick keeps the pre-round-9
        # behaviour: the start refuses on the standing window, nothing is ended.
        with mock.patch.object(session_continuity, "preparer_of", return_value=alive):
            self.tick(held)
        self.assertIsNone(session_continuity.abandoned_of(held.control, second))
        self.assertEqual(self.endings(held), [(held.attempt_id, "superseded-by-correction"), (second, None)])
        self.assertEqual(self.starts_of(second), [])

    def test_a_manager_killed_between_a_restore_launch_intent_and_its_group_is_settled_and_one_fresh_successor_runs(self):
        """Review r8 C-f. The failed resume's restore is running its first
        Git command when the manager is killed: the launch INTENT is
        journalled, the child is held at its gate, and the group record never
        lands. The restarted manager's settlement accounts for that launch
        (the gate never opened, and it holds the restoration's exclusion),
        the restore runs again, and exactly one fresh successor follows."""
        held, second = self.failed()
        # Everything before the restore happens in this process (the fake
        # engine lives in it): the abandonment, the runtime's removal, the
        # gate's discharge. The forked manager then replays those from the
        # journal and reaches the restore's first Git command.
        paused = self.die_once(review_cycles, "restore_abandoned_correction")
        self.assertTrue(any(self.ticks(held, 1) for _ in range(8)))
        self.assertEqual((paused, self.restores(held)), ([True], 0))

        def arm(die):
            honest = composed.stage_execution.restoration_launcher

            def launcher(record):
                def recording(kind, value):
                    if kind == "group":
                        die()
                    return record(kind, value)
                return honest(recording)
            composed.stage_execution.restoration_launcher = launcher
        self.killed(held, arm)
        launches = [json.loads(row[0]) for row in held.control._connection.execute(
            "SELECT result FROM operations WHERE kind = ? AND state = 'committed'", (review_cycles.RESTORE_LAUNCH_KIND,))]
        self.assertEqual([(one["part"], one["observed"]) for one in launches], [("intent", {"gate": review_cycles.GATED_LAUNCH})])
        self.assertEqual(self.restores(held), 0)
        third, roots = self.next_attempt(held, [held.attempt_id, second])
        settlements = held.control._connection.execute(
            "SELECT COUNT(*) FROM operations WHERE kind = ? AND state = 'committed'",
            (review_cycles.RESTORE_SETTLED_KIND,)).fetchone()[0]
        self.assertEqual(settlements, 1)
        self.assertEqual(self.restores(held), 1)
        self.assert_discarded(held, second, third, roots)
        self.finish(held, second, third, roots)
        self.assertEqual(self.restores(held), 1)


    def other_namespace_hold(self):
        """Review r9 B2 (owner decision A). A forked manager decides the
        resume and is killed; ITS JOURNALLED WRITER RECORD NAMES ANOTHER PID
        NAMESPACE (the one simulation here: the child records the namespace a
        manager inside another container would), so after the restart the
        kernel can prove nothing about it. Answers `(held, second, ordinal)`
        with nothing patched: every later read is of the persisted records."""
        from baton_v12.job_manager import episodes, job_control
        from baton_v12.worker_manager import workspaces
        from tools import account_identities
        # This fixture's stores are not inside an installed instance, so the
        # shared exit composer is given the selector an instance would name
        # (as `HeldRestore` does). The installed CLI runs these commands in
        # `UnprovedWriterExitsRunThroughTheInstalledCommand` below.
        honest_exit = account_identities.cancel_exit
        self.enterContext(mock.patch.object(account_identities, "cancel_exit", side_effect=lambda jobs, selector, **named: (
            honest_exit(jobs, HeldRestore.SELECTOR, **named))))
        held = self.rejected()
        self.reviewed = self.line_row(held)["current_checkpoint_id"]
        self.paused_before_preparation(held)
        self.rounds = job_control.rounds_used_in(held.job._connection, "job-a")

        def arm(die):
            honest, process = session_continuity.decide, composed.stage_execution.manager_process

            def deciding(*args, **kwargs):
                answer = honest(*args, **kwargs)
                if answer["mode"] == "resume":
                    die()
                return answer
            session_continuity.decide = deciding
            composed.stage_execution.manager_process = lambda: dict(process(), pid_namespace="4026539999:another")
        self.killed(held, arm)
        [second] = [one["attempt_id"] for one in episodes.episodes_of(held.job, STAGE) if one["attempt_id"] != held.attempt_id]
        self.assertEqual(session_continuity.decision_of(held.control, second)["mode"], "resume")
        [(ordinal, _window)] = workspaces.standing_preparation(held.control, second)
        writer = session_continuity.preparer_of(held.control, second, ordinal)
        self.assertNotEqual(writer["pid_namespace"], composed.stage_execution.manager_process()["pid_namespace"])
        self.assertEqual(composed.stage_execution.manager_cessation(writer), "unknown")
        return held, second, ordinal

    def assert_held_with_exits(self, held, second, ordinal):
        """THE HOLD, read from status alone: nothing ended, nothing taken
        over, and the two complete Run-pinned commands, each its own member,
        fact and decision action. Answers `(cancel, rerun)`."""
        from baton_v12.job_manager import reading, status
        from baton_v12.worker_manager import workspaces
        from tests.job_manager import fixtures
        from tools import job_observation
        self.assertIsNone(session_continuity.abandoned_of(held.control, second))
        self.assertEqual(self.endings(held), [(held.attempt_id, "superseded-by-correction"), (second, None)])
        self.assertEqual([one for one, _ in workspaces.standing_preparation(held.control, second)], [ordinal])
        self.assertEqual(self.starts_of(second), [])
        self.assertEqual(self.states(held.job, held.composed)["implementation"], "exceptional")
        projected = status(held.job, reading._ReadOnly(held.control), observed_at=fixtures.NOW)
        stage = next(one for one in projected["jobs"][0]["stages"] if one["kind"] == "implementation")
        [label] = [one for one in stage["provider_sessions"] if one["attempt_id"] == second]
        self.assertEqual((label["outcome"], label["hold"]), ("requested", "writer-unproved"))
        self.assertEqual([(one["label"], type(one["command"]), sorted(one)) for one in label["exits"]],
                         [("cancel", list, ["command", "label", "text"]), ("re-run", list, ["command", "label", "text"])])
        cancel, rerun = [shlex.join(one["command"]) for one in label["exits"]]
        self.assertRegex(cancel, r"^\S*baton-v12-stack job cancel \S+ --run job-a --instance " + HeldRestore.SELECTOR + " --reason ")
        self.assertRegex(rerun, r"^\S*baton-v12-stack job replace-run \S+ --instance " + HeldRestore.SELECTOR
                         + r" --expect-run job-a --request-id [0-9a-f-]{36} --reason ")
        for line in (cancel, rerun):
            self.assertFalse([word for word in line.split() if "<" in word], "complete: no placeholder left to fill in")
        facts = job_observation.resume_held_facts(stage)
        self.assertTrue(facts[0].startswith("Resume held: the manager process that was preparing this attempt is not proved ended"))
        self.assertEqual([one for one in facts if job_observation.is_command_fact(one)],
                         [job_observation.COMMAND_FACT + cancel, job_observation.COMMAND_FACT + rerun])
        # The owner's DECISION names exactly those two commands, verbatim and
        # in order, and no placeholder command beside them.
        job = projected["jobs"][0]
        actions = [one for one in job_observation.decision_actions(job, job_observation.job_view(projected, job)["phases"])
                   if one["phase"] == STAGE]
        self.assertEqual([(one["command"], one.get("verbatim")) for one in actions], [(cancel, True), (rerun, True)])
        self.assertTrue(all(one["reason"].startswith("Resume held: ") for one in actions), actions)
        return cancel, rerun

    def test_a_resume_prepared_in_another_pid_namespace_stays_held_with_run_pinned_exits_through_restart_and_status(self):
        from baton_v12.job_manager import cancellation
        from tests.job_manager import fixtures
        held, second, ordinal = self.other_namespace_hold()
        # THE RESTART (the reopened manager's first tick): the kernel proof is
        # kept -- nothing is ended and the window's owner refuses the start --
        # and the refusal itself names both exits.
        [started] = [one for one in self.tick(held)["started"] if one["attempt_id"] == second]
        self.assertEqual(started["outcome"], "refused")
        message = started["detail"]["message"]
        self.assertIn("whether that writer has stopped is UNKNOWN", message)
        self.assertIn("decided by a manager process that is not proved ended", message)
        cancel, rerun = self.assert_held_with_exits(held, second, ordinal)
        self.assertIn("cancel this Run with `" + cancel + "` and, once it has ended, re-run the Job with `" + rerun + "`", message)
        # Later ticks, and A SECOND RESTART, change nothing: the same hold and
        # the same two commands (the re-run's request id replays).
        self.ticks(held, 3)
        self.assertEqual(self.assert_held_with_exits(held, second, ordinal), (cancel, rerun))
        self.closed(held)
        self.reopened(held, "resume-restarted-again")
        self.ticks(held, 3)
        self.assertEqual(self.assert_held_with_exits(held, second, ordinal), (cancel, rerun))
        self.assertEqual(self.implementations(held), [])
        # THE EXIT WORKS on this held Run: the cancellation the printed
        # command requests ends it, with no successor attempt and no resume.
        cancellation.request(held.job, job_id="job-a", reason="the manager that was preparing this resume is not proved ended")
        self.ticks(held, 6)
        report = cancellation.report(held.job, "job-a", now=fixtures.NOW, observed_of=lambda entry: (
            cancellation.observed_from(held.control, entry["attempt"]["attempt_id"])))
        self.assertEqual(report["shutdown"], "complete", report)
        [target] = [one for one in report["targets"] if one["attempt_id"] == second]
        self.assertEqual((target["state"], target["cleanup"]), ("ceased", "complete"))
        self.assertEqual(len(self.endings(held)), 2)
        self.assertEqual(self.starts_of(second), [])
        self.assertIsNone(session_continuity.abandoned_of(held.control, second))

class UnprovedWriterExitsRunThroughTheInstalledCommand(TestCase):
    """Review r9 B2 (owner decision A): THE TWO COMMANDS THE HOLD PRINTS ARE
    RUN, verbatim, through the installed command (`stack_command.cli`) of a
    really installed instance: `job cancel J --run R` to a complete
    cancellation, then `job replace-run J --expect-run R` to a successor Run
    that is admitted, launched and acts.

    REAL: the installed instance and its selector, the Authority, Job and
    Control stores, the serving loop, the hold itself (`resume_interrupted`,
    the window's owner's refusal, the journalled exits), status, and both
    owner commands end to end. SIMULATED, and labelled: this fixture's
    workers run the scripted agent and select no provider, so the correction
    attempt's resume decision and its preparing manager's record (of another
    PID namespace) are journalled by the test inside that attempt's real
    preparation window, where the manager writes them, and that manager's
    death is an exception that skips the window's release. The real decision
    and a really killed manager process are `ManagerProcessDeath`'s."""

    def test_the_printed_cancel_and_re_run_reach_a_cancelled_run_and_an_acting_successor(self):
        import contextlib
        import io
        import shlex
        from baton_v12.job_manager import cancellation
        from baton_v12.worker_manager import workspaces
        from tests.tools.test_connected_startup import fixtures, reconcile, sweep
        from tests.tools.test_parked_work_nomination import JoinedNomination
        from tools import job_observation, single_worker, stack_command
        case = JoinedNomination("runTest")
        self.addCleanup(case.doCleanups)
        case.setUp()
        held = case.deployment()
        case.capture_pair()
        first = case.start()
        case.adopted(held)
        old = case.driven(held, case.job)
        self.assertEqual(case.turn(held, "implementation", old["attempt_id"], case.job), 0)
        review = case.driven(held, case.job, kind="review")
        reviewer = case.worker_of(held["composed"], "review")
        attachment = review_cycles.review_for_attempt(held["control"], attempt_id=review["attempt_id"],
                                                      generation=reviewer.stage.deployment.generation_of(review["attempt_id"]))
        checkpoint = review_cycles.checkpoint_of(held["control"], attachment["checkpoint_id"])
        case._judging = case.reviewing_agent(checkpoint["evidence"], verdict="changes-requested")
        self.assertEqual(case.turn(held, "review", review["attempt_id"], case.job), 0)
        case._judging = None
        stage_id, starts = case.job + "/implementation", len(case.engine.starts)
        # THE SIMULATED PART (see the class): inside the correction attempt's
        # standing preparation window its manager names itself -- in another
        # PID namespace -- decides a resume, and dies without unwinding.
        far = dict(composed.stage_execution.manager_process(), pid_namespace="4026539999:another")
        died = []

        def dying(worker, roots, assignment, boundary, stage=None):
            if stage is None or stage["stage_id"] != stage_id or stage["attempt_id"] == old["attempt_id"]:
                return honest(worker, roots, assignment, boundary, stage)
            attempt = stage["attempt_id"]
            [(ordinal, _window)] = workspaces.standing_preparation(held["control"], attempt)
            session_continuity.record_preparer(held["control"], attempt, ordinal, far)
            session_continuity._write(held["control"], session_continuity.DECISION_KIND, attempt, dict(
                dict.fromkeys(session_continuity.MEMBERS), schema=session_continuity.SCHEMA, attempt_id=attempt, mode="resume",
                session_id=SESSION, from_attempt=old["attempt_id"], from_worker="implementation-worker", carry=False,
                transcript_digest=_digest(claude_record())))
            died.append((attempt, ordinal))
            raise RuntimeError("the manager process died here")
        honest = single_worker._SingleWorker._input
        with mock.patch.object(single_worker._SingleWorker, "_input", dying), \
                mock.patch.object(single_worker._SingleWorker, "_released", lambda worker: None):
            for _ in range(14):
                try:
                    reconcile(held["jobs"], held["composed"], now=fixtures.NOW)
                    sweep(held["jobs"], held["composed"], now=fixtures.NOW)
                except RuntimeError as failure:
                    self.assertEqual(str(failure), "the manager process died here")
                    break
        [(second, ordinal)] = died
        self.assertEqual([one for one, _ in workspaces.standing_preparation(held["control"], second)], [ordinal])
        # THE RESTART: a new composition over the same stores, as `just start`
        # makes. The kernel can prove nothing about a writer of another PID
        # namespace, so the attempt is held and the refusal names both exits.
        case.adopted(held)
        worker = case.worker_of(held["composed"], "implementation")
        self.assertIsNotNone(workspaces.held_manager_instance(worker.given["workspace_storage"]))
        self.assertEqual(composed.stage_execution.manager_cessation(session_continuity.preparer_of(held["control"], second, ordinal)), "unknown")
        reports = []
        for _ in range(14):
            reports.append(reconcile(held["jobs"], held["composed"], now=fixtures.NOW))
            reports.append(sweep(held["jobs"], held["composed"], now=fixtures.NOW))
            if case.states(held, case.job).get("implementation") == "exceptional":
                break
        self.assertEqual(case.states(held, case.job)["implementation"], "exceptional", reports[-1])
        self.assertEqual(len(case.engine.starts), starts)
        self.assertIsNone(session_continuity.abandoned_of(held["control"], second))
        self.assertEqual([one for one, _ in workspaces.standing_preparation(held["control"], second)], [ordinal])
        # THE COMMANDS ARE TAKEN FROM STATUS, each its own structured member.
        from baton_v12.job_manager import reading, status
        projected = status(held["jobs"], reading._ReadOnly(held["control"]), observed_at=fixtures.NOW)
        job = next(one for one in projected["jobs"] if one["job_id"] == case.job)
        stage = next(one for one in job["stages"] if one["kind"] == "implementation")
        [label] = [one for one in stage["provider_sessions"] if one["attempt_id"] == second]
        self.assertEqual((label["hold"], [one["label"] for one in label["exits"]]), ("writer-unproved", ["cancel", "re-run"]))
        # Round 11: each command is published as an ARGV (data), never parsed out of a sentence.
        cancel_argv, rerun_argv = [one["command"] for one in label["exits"]]
        cancel, rerun = shlex.join(cancel_argv), shlex.join(rerun_argv)
        work = first["work_id"]
        self.assertEqual(cancel_argv[1:9], ["job", "cancel", work, "--run", case.job, "--instance", case.selector, "--reason"])
        self.assertEqual(rerun_argv[1:8], ["job", "replace-run", work, "--instance", case.selector, "--expect-run", case.job])
        self.assertEqual([one for one in job_observation.resume_held_facts(stage) if job_observation.is_command_fact(one)],
                         [job_observation.COMMAND_FACT + cancel, job_observation.COMMAND_FACT + rerun])
        said = json.dumps(reports, default=str)
        self.assertIn(json.dumps("cancel this Run with `" + cancel + "` and, once it has ended, re-run the Job with `" + rerun + "`")[1:-1], said)

        def run_printed(argv):
            # VERBATIM: every word the hold published after the executable.
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = stack_command.cli(list(argv[1:]))
            self.assertEqual(code, 0, err.getvalue() + out.getvalue())
            return out.getvalue()
        # `job cancel J --run R`, to a complete cancellation of the held Run.
        run_printed(cancel_argv)
        case.ticked(held, rounds=3)
        report = cancellation.report(held["jobs"], case.job, now="2099-01-01T00:00:00.000Z", observed_of=lambda entry: (
            cancellation.observed_from(held["control"], entry["attempt"]["attempt_id"])))
        self.assertEqual(report["shutdown"], "complete", report["targets"])
        [target] = [one for one in report["targets"] if one["attempt_id"] == second]
        self.assertEqual((target["state"], target["cleanup"]), ("ceased", "complete"))
        self.assertEqual(len(case.engine.starts), starts)
        # `job replace-run J --expect-run R`: a successor Run, admitted,
        # launched once and acting; the held attempt was never started.
        answer = json.loads(run_printed(rerun_argv))
        successor = answer["run_id"]
        self.assertEqual((answer["predecessor"], successor != case.job), (case.job, True))
        new = case.driven(held, successor)
        self.assertEqual(held["composed"].authority.job_runs(first["work_id"])["acting_job_id"], successor)
        self.assertEqual(len(case.engine.starts), starts + 1)
        self.assertNotIn(new["attempt_id"], (old["attempt_id"], second))
        self.assertIsNone(session_continuity.decision_of(held["control"], new["attempt_id"]), "a replacement Run never resumes")
        self.assertEqual(case.turn(held, "implementation", new["attempt_id"], successor), 0)
        # The printed re-run replays rather than repeats.
        self.assertEqual(json.loads(run_printed(rerun_argv))["run_id"], successor)
        self.assertIsNone(session_continuity.abandoned_of(held["control"], second))

class RejectedAttributionOfAResume(ClaudeRefusedResumeIsDiscarded):
    """Model attribution of a resumed turn (design K: a resume is an ordinary
    attempt). A turn the WORKER does not accept is a failed resume like any
    other and ends as an abandoned correction. So does a turn the worker
    completed and the ledger proves, whose attribution the HOST rejects
    (round 9): the host judges it before the answer is recorded. Only a
    FRESH attempt's host-rejected attribution is held."""

    behaviour = "accept"
    reason = r"^the resumed turn's model attribution "

    def rejected_turn(self, held, attempt, roots, edit, judge):
        """One implementation turn whose model attribution is not accepted:
        by the HOST alone (the worker answers `completed` with a claim that
        names another attempt), or already by the worker."""
        import claude_agent
        original, honest = claude_agent.ClaudeAgent.work, self.reported

        def foreign(agent, seen, declared):
            answer = original(agent, seen, declared)
            for output in answer["outputs"]:
                claim = output.get("result_metadata", {}).get("baton.model-attribution/1")
                if claim is not None:
                    claim["attempt_id"] = "another-attempt"
            return answer
        if judge == "host":
            with mock.patch.object(claude_agent.ClaudeAgent, "work", foreign):
                status = self.turn(held.control, "implementation", attempt, roots, edits={"harness.py": edit})
        else:
            self.reported = ["different-model"]
            status = self.turn(held.control, "implementation", attempt, roots, edits={"harness.py": edit})
            self.reported = honest
        self.assertEqual(status, 0)

    def test_a_failed_resume_ends_as_an_abandoned_correction_and_one_fresh_successor_runs_over_the_restored_line(self):
        """The WORKER rejects the resumed turn's attribution."""
        from baton_v12.job_manager import job_control
        held = self.rejected()
        second, place = self.next_attempt(held, [held.attempt_id])
        self.rounds = job_control.rounds_used_in(held.job._connection, "job-a")
        self.streak = self.streak_of(held)
        self.reviewed = self.line_row(held)["current_checkpoint_id"]
        self.rejected_turn(held, second, place, "print('never published')\n", "worker")
        third, roots = self.next_attempt(held, [held.attempt_id, second])
        self.assert_discarded(held, second, third, roots)
        self.finish(held, second, third, roots)

    def test_a_proved_resume_whose_attribution_the_host_rejects_is_discarded_and_one_fresh_successor_runs(self):
        """Round 9 (review r8 item 9; owner ruling 2026-12-16). Until round 9
        this test asserted the HOLD; the ruling is that a resume never holds
        a Run, so the host judges the turn before its answer is recorded and
        the rejected resume ends as an abandoned correction."""
        self.host_discarded()

    def host_discarded(self):
        from baton_v12.job_manager import correction_hold, job_control
        held = self.rejected()
        second, place = self.next_attempt(held, [held.attempt_id])
        rounds = job_control.rounds_used_in(held.job._connection, "job-a")
        reviewed = self.line_row(held)["current_checkpoint_id"]
        first = session_continuity.settled_of(held.control, held.attempt_id)
        self.rejected_turn(held, second, place, "print('never published')\n", "host")
        third, roots = self.next_attempt(held, [held.attempt_id, second])
        # The worker proved its resumed turn; the HOST's judgement discarded it.
        settled = session_continuity.settled_of(held.control, second)
        self.assertEqual((settled["outcome"], settled["requested"]), ("resumed", first["session_id"]))
        record = session_continuity.abandoned_of(held.control, second)
        self.assertEqual(record["reason"], "the resumed turn's model attribution was not accepted by the host (model-attribution-invalid)")
        self.assertEqual((record["requested"], record["declaration"], record["session_record_digest"]),
                         (first["session_id"], "resume discarded: " + record["reason"], digest(settled)))
        # Nothing of its answer was recorded: no frozen result, no assessment.
        self.assertIsNone(model_attribution.assessment_of(held.control, second))
        label = session_continuity.label_of(held.control, second)
        self.assertEqual((label["outcome"], label["reason"], label["session_id"]), ("discarded", record["reason"], None))
        # The existing abandoned ending and restore, then ONE fresh successor.
        restored = review_cycles.abandoned_correction_of(held.control, attempt_id=second, generation=self.generation_of(held, second))
        self.assertEqual(restored["checkpoint_id"], reviewed)
        self.assertEqual(CrashBoundaries.restores(self, held), 1)
        self.assertEqual(self.endings(held), [(held.attempt_id, "superseded-by-correction"),
                                              (second, "resume-discarded"), (third, None)])
        self.assertEqual((roots["workspace"], self.tree(self.line).get("harness.py")), (self.line, ADMITTED))
        decision = session_continuity.decision_of(held.control, third)
        self.assertEqual((decision["mode"], decision["from_attempt"], decision["reason"]), ("fresh", second, record["declaration"]))
        self.assertEqual(job_control.rounds_used_in(held.job._connection, "job-a"), rounds)
        self.assertIsNone(correction_hold.current(held.job, "job-a"))
        for _ in range(4):
            self.tick(held)
        self.assertEqual(self.implementations(held), [held.attempt_id, second, third])
        return held, second, third, roots

    def test_the_fresh_successor_whose_attribution_the_host_rejects_is_held(self):
        """The other half of the ruling: a FRESH attempt's host-rejected
        attribution is a genuine hold, never a discard or another attempt."""
        held, second, third, roots = self.host_discarded()
        self.rejected_turn(held, third, roots, "print('never published either')\n", "host")
        for _ in range(6):
            self.tick(held)
        assessed = model_attribution.assessment_of(held.control, third)
        self.assertEqual((assessed["outcome"], assessed["cause"]), ("held", "model-attribution-invalid"))
        self.assertIsNotNone(model_attribution.held(assessed))
        self.assertIsNone(session_continuity.abandoned_of(held.control, third))
        # A fresh attempt has no judgement made before its answer: the frozen
        # assessment is its one judgement, and its hold stays a hold.
        self.assertIsNone(model_attribution.judgment_of(held.control, third))
        self.assertEqual(session_continuity.settled_of(held.control, third)["outcome"], "fresh")
        self.assertEqual(self.endings(held), [(held.attempt_id, "superseded-by-correction"),
                                              (second, "resume-discarded"), (third, None)])
        self.assertEqual(self.implementations(held), [held.attempt_id, second, third])
        states = self.states(held.job, held.composed)
        self.assertNotEqual(states["implementation"], "completed", "nothing of a held attempt is published")
        self.assertEqual(states["review"], "blocked")


    def test_a_second_read_of_the_providers_output_cannot_turn_an_accepted_resume_into_a_hold(self):
        """Review r9 B4 (owner decision B). The reviewer's probe: the resumed
        turn's attribution passes the judgement made before its answer is
        observed, and the provider's output then cannot be read again
        (SIMULATED: every read of it after the first answers what an
        unreadable log does). Round 9 judged a second time for the recorded
        outcome and held the Run `model-attribution-missing`; now the ONE
        committed judgement is the recorded outcome."""
        from baton_v12.contracts import digest_of_bytes
        from baton_v12.worker_manager import attempt_logs, frozen_output_of, load_manifest
        held = self.rejected()
        second, roots = self.next_attempt(held, [held.attempt_id])
        first = session_continuity.settled_of(held.control, held.attempt_id)
        self.assertEqual(self.turn(held.control, "implementation", second, roots, edits={"harness.py": "print('round two')\n"}), 0)
        self.assertIsNone(model_attribution.judgment_of(held.control, second))
        honest, reads = model_attribution._source, []

        def once(selected, attempt, claim):
            reads.append(attempt)
            return honest(selected, attempt, claim) if reads.count(attempt) == 1 else (False, None)
        with mock.patch.object(model_attribution, "_source", once):
            self.drive(held.job, held.composed, "implementation", "completed")
            # THE JUDGEMENT: committed once, accepted, and bound to the evidence it read.
            self.assertEqual(reads.count(second), 1, "the provider's output is read for ONE judgement")
            judgment = model_attribution.judgment_of(held.control, second)
            self.assertEqual((judgment["schema"], judgment["attempt_id"], judgment["label_cause"], judgment["cause"]),
                             ("baton.attribution-judgment/1", second, None, None))
            self.assertIsNone(model_attribution.rejection_of(held.control, second))
            selected = model_attribution.selection_of(held.control, second)
            stdout = attempt_logs.complete_record(attempt_logs.AttemptLogs(root=selected["logs_root"], attempt_id=second),
                                                  "provider.stdout", limit=attribution.MAX_OUTPUT)
            frozen = frozen_output_of(held.control, second)
            outputs = load_manifest(held.control, frozen["manifest_digest"], "resultManifest")["outputs"]
            self.assertEqual(judgment["evidence"], {
                "outputs": model_attribution._outputs_binding(outputs), "stdout": digest_of_bytes(stdout), "invocation": None,
                "requested": first["session_id"], "ledger": digest(session_continuity.attribution_binding(held.control, second))})
            self.assertEqual(judgment["selection_digest"], digest(selected["delivery"]))
            # THE RECORDED OUTCOME IS THAT JUDGEMENT, not a second one.
            assessed = model_attribution.assessment_of(held.control, second)
            self.assertEqual((assessed["outcome"], assessed["cause"]), ("matched", None))
            self.assertEqual((assessed["attribution"], assessed["context_label"]), (judgment["attribution"], judgment["expected_label"]))
            self.assertIsNotNone(assessed["attribution"])
            # The simulation is real: a judgement made NOW would be the hold round 9 recorded.
            self.assertEqual(model_attribution._judged(held.control, second, selected, outputs)[3], "model-attribution-missing")
            # Replayed, never remade: a later call answers the record whatever it is shown.
            self.assertEqual(model_attribution.prejudge(held.control, second, []), judgment)
            # EVIDENCE-BOUND: it is used only for a result carrying exactly the
            # judged claims and labels under the judged selection.
            # Round 11: any other result is REFUSED, never judged a second time.
            self.assertEqual(model_attribution._committed_judgment(held.control, second, selected, outputs), judgment)
            other = dict(selected, delivery=dict(selected["delivery"], attempt_id="another-attempt"))
            for changed in ((selected, []), (other, outputs)):
                with self.assertRaisesRegex(ContractRefusal, "is of another selection or of other claims and labels"):
                    model_attribution._committed_judgment(held.control, second, *changed)
        # The resume is an ordinary published attempt: nothing was discarded or held.
        self.assertIsNone(session_continuity.abandoned_of(held.control, second))
        self.assertEqual(session_continuity.settled_of(held.control, second)["outcome"], "resumed")
        self.assertEqual(self.tree(self.line).get("harness.py"), "print('round two')\n")
        self.assertEqual(self.implementations(held), [held.attempt_id, second])

    def test_the_committed_judgement_decides_the_discard_and_is_never_made_twice(self):
        """Review r9 B4: the judgement is COMMITTED BEFORE the answer is
        observed and REPLAYED. The manager dies right after committing a
        rejecting judgement (before its abandonment record); the next tick
        discards the resume from that record alone, reading neither the
        envelope nor the provider's output again."""
        from baton_v12.worker_manager import frozen_output_of
        held = self.rejected()
        second, place = self.next_attempt(held, [held.attempt_id])
        reviewed = self.line_row(held)["current_checkpoint_id"]
        self.rejected_turn(held, second, place, "print('never published')\n", "host")
        honest, fired = model_attribution.prejudge, []

        def dying(control, attempt, outputs):
            answer = honest(control, attempt, outputs)
            if attempt == second and not fired:
                fired.append(True)
                raise RuntimeError("the manager process died here")
            return answer
        with mock.patch.object(model_attribution, "prejudge", dying):
            died = 0
            for _ in range(8):
                try:
                    self.tick(held)
                except RuntimeError as failure:
                    self.assertEqual(str(failure), "the manager process died here")
                    died += 1
                    break
        self.assertEqual((died, fired), (1, [True]))
        judgment = model_attribution.judgment_of(held.control, second)
        self.assertEqual((model_attribution.rejection_of(held.control, second), judgment["attribution"]), ("model-attribution-invalid", None))
        # Committed BEFORE anything of the answer: no abandonment yet, nothing frozen, nothing assessed.
        self.assertIsNone(session_continuity.abandoned_of(held.control, second))
        self.assertIsNone(frozen_output_of(held.control, second))
        self.assertIsNone(model_attribution.assessment_of(held.control, second))
        unread = AssertionError("the committed judgement decides; no evidence is read again")
        with mock.patch.object(session_continuity, "_envelope_outputs", side_effect=unread), \
                mock.patch.object(model_attribution, "_judged", side_effect=unread):
            third, roots = self.next_attempt(held, [held.attempt_id, second])
        record = session_continuity.abandoned_of(held.control, second)
        self.assertEqual(record["reason"], "the resumed turn's model attribution was not accepted by the host (model-attribution-invalid)")
        self.assertEqual(model_attribution.judgment_of(held.control, second), judgment)
        self.assertIsNone(model_attribution.assessment_of(held.control, second))
        self.assertEqual(self.endings(held), [(held.attempt_id, "superseded-by-correction"),
                                              (second, "resume-discarded"), (third, None)])
        self.assertEqual(session_continuity.decision_of(held.control, third)["mode"], "fresh")
        self.assertEqual((roots["workspace"], self.tree(self.line).get("harness.py"), self.line_row(held)["current_checkpoint_id"]),
                         (self.line, ADMITTED, reviewed))

    def test_a_launched_image_hold_on_a_proved_resume_stays_a_hold(self):
        """Owner decision B (RULINGS 2026-12-17). The committed judgement
        accepts the resumed turn; the launched-image receipt, which is about
        the container and is read with the frozen result, is not accepted
        (SIMULATED at its owner's reader). That is a hold, as it is for any
        attempt: the resume is neither discarded nor replaced."""
        from baton_v12.worker_manager import image_receipts
        held = self.rejected()
        second, roots = self.next_attempt(held, [held.attempt_id])
        self.assertEqual(self.turn(held.control, "implementation", second, roots, edits={"harness.py": "print('round two')\n"}), 0)
        honest = image_receipts.evidence
        with mock.patch.object(image_receipts, "evidence", side_effect=lambda control, attempt, selected: (
                (None, "launched-image-missing") if attempt == second else honest(control, attempt, selected))):
            for _ in range(6):
                self.tick(held)
        self.assertIsNotNone(model_attribution.judgment_of(held.control, second))
        self.assertIsNone(model_attribution.rejection_of(held.control, second))
        assessed = model_attribution.assessment_of(held.control, second)
        self.assertEqual((assessed["outcome"], assessed["cause"]), ("held", "launched-image-missing"))
        self.assertIsNotNone(assessed["attribution"], "the turn's own attribution is the accepted judgement")
        self.assertIsNone(session_continuity.abandoned_of(held.control, second))
        self.assertEqual(session_continuity.settled_of(held.control, second)["outcome"], "resumed")
        self.assertEqual(self.endings(held), [(held.attempt_id, "superseded-by-correction"), (second, None)])
        self.assertEqual(self.implementations(held), [held.attempt_id, second])
        self.assertNotEqual(self.states(held.job, held.composed)["implementation"], "completed")

    def clock_refuses_the_judgement_once(self, held):
        """The reviewer's cut (review r10 item 9), SIMULATED at the journal's
        own clock: inside the real transaction that commits the judgement,
        the clock the row is stamped with refuses, once. The transaction
        rolls back and its refusal is raised. Answers the cut's counter."""
        store, cut = type(held.control), {"armed": False, "fired": 0}
        honest_record, honest_now = store._record, store._now

        def recording(control, operation_id, kind, signature, state, result, refusal):
            cut["armed"] = kind == model_attribution.JUDGMENT_KIND and not cut["fired"]
            try:
                return honest_record(control, operation_id, kind, signature, state, result, refusal)
            finally:
                cut["armed"] = False

        def now(control):
            if cut["armed"]:
                cut["fired"] += 1
                raise ContractRefusal("refused", "precondition", "the journal clock refused")
            return honest_now(control)
        self.enterContext(mock.patch.object(store, "_record", recording))
        self.enterContext(mock.patch.object(store, "_now", now))
        return cut

    def test_a_judgement_that_cannot_be_committed_fails_the_step_before_anything_is_observed(self):
        """Review r10 item 9 (B4, owner decision B). Round 10 swallowed a
        failure to COMMIT the judgement: the ending went on, observed the
        worker's disposition with no judgement, judged the unchanged invalid
        attribution a second time over the frozen result and HELD the Run.
        The commit is the step: when it fails nothing is observed, nothing
        is read a second time, and the next tick retries from that boundary
        -- here to the discard the judgement decides."""
        from baton_v12.worker_manager import frozen_output_of
        from baton_v12.worker_manager import attempts
        held = self.rejected()
        second, place = self.next_attempt(held, [held.attempt_id])
        reviewed = self.line_row(held)["current_checkpoint_id"]
        self.rejected_turn(held, second, place, "print('never published')\n", "host")
        before = attempts._require_attempt(held.control, second)["worker_disposition"]
        honest, judged = model_attribution._judged, []

        def judging(control, attempt, selected, outputs, evidence=None):
            judged.append((attempt, evidence is not None))
            return honest(control, attempt, selected, outputs, evidence)
        self.enterContext(mock.patch.object(model_attribution, "_judged", judging))
        cut = self.clock_refuses_the_judgement_once(held)
        spoken = []
        for _ in range(8):
            spoken = [one for one in self.tick(held)["spoken"] if one["attempt_id"] == second]
            if cut["fired"]:
                break
        self.assertEqual(cut["fired"], 1)
        # THE STEP FAILED, and says why. Nothing was committed, observed, frozen or assessed.
        [said] = spoken
        self.assertEqual(said["act"], "conclude")
        self.assertNotEqual(said["outcome"], "concluded")
        self.assertIn("the journal clock refused", json.dumps(said))
        self.assertIsNone(model_attribution.judgment_of(held.control, second))
        self.assertEqual(attempts._require_attempt(held.control, second)["worker_disposition"], before)
        self.assertIsNone(session_continuity.abandoned_of(held.control, second))
        self.assertIsNone(frozen_output_of(held.control, second))
        self.assertIsNone(model_attribution.assessment_of(held.control, second))
        self.assertEqual(judged, [(second, True)], "judged once, to commit; never a second time in the failed step")
        # RETRIED FROM THAT BOUNDARY: the next tick commits the judgement and
        # the rejected resume is discarded, as if the cut had not happened.
        third, roots = self.next_attempt(held, [held.attempt_id, second])
        self.assertEqual(model_attribution.rejection_of(held.control, second), "model-attribution-invalid")
        record = session_continuity.abandoned_of(held.control, second)
        self.assertEqual(record["reason"], "the resumed turn's model attribution was not accepted by the host (model-attribution-invalid)")
        self.assertIsNone(model_attribution.assessment_of(held.control, second))
        self.assertEqual([one for one in judged if one[0] == second], [(second, True), (second, True)])
        self.assertFalse([one for one in session_continuity.labels_of(held.control, {"episodes": [
            dict(attempt_id=attempt, ended_state=ended) for attempt, ended in self.endings(held)]}) if "exits" in one],
            "the step that failed once holds nothing once it has passed")
        self.assertEqual(self.endings(held), [(held.attempt_id, "superseded-by-correction"),
                                              (second, "resume-discarded"), (third, None)])
        self.assertEqual((roots["workspace"], self.tree(self.line).get("harness.py"), self.line_row(held)["current_checkpoint_id"]),
                         (self.line, ADMITTED, reviewed))

    def committed_then_died(self, held, second):
        """The ending commits its judgement of `second` and the manager dies
        right after (before the abandonment record or any observation)."""
        honest, fired = model_attribution.prejudge, []

        def dying(control, attempt, outputs):
            answer = honest(control, attempt, outputs)
            if attempt == second and not fired:
                fired.append(True)
                raise RuntimeError("the manager process died here")
            return answer
        with mock.patch.object(model_attribution, "prejudge", dying):
            for _ in range(8):
                try:
                    self.tick(held)
                except RuntimeError as failure:
                    self.assertEqual(str(failure), "the manager process died here")
                    break
        self.assertEqual(fired, [True])

    def assert_refused_and_never_matched(self, held, second, before, wording):
        """Every tick refuses the ending for `wording`; nothing of the answer
        is observed, frozen, assessed, discarded or published, and the
        refusal and status carry the two Run-pinned commands every resume
        hold has (cancel this Run, then re-run its Job)."""
        from tools import account_identities
        honest_exit = account_identities.cancel_exit
        self.enterContext(mock.patch.object(account_identities, "cancel_exit", side_effect=lambda jobs, selector, **named: (
            honest_exit(jobs, HeldRestore.SELECTOR, **named))))
        from baton_v12.job_manager import reading, status
        from baton_v12.worker_manager import attempts, frozen_output_of
        from tests.job_manager import fixtures
        from tools import job_observation
        for _ in range(3):
            [said] = [one for one in self.tick(held)["spoken"] if one["attempt_id"] == second]
            self.assertEqual((said["act"], said["outcome"]), ("conclude", "deferred"))
            self.assertIn(wording, said["detail"]["message"])
        with self.assertRaisesRegex(ContractRefusal, wording):
            model_attribution.judgment_of(held.control, second)
        with self.assertRaisesRegex(ContractRefusal, wording):
            model_attribution.rejection_of(held.control, second)
        self.assertEqual(attempts._require_attempt(held.control, second)["worker_disposition"], before)
        self.assertIsNone(frozen_output_of(held.control, second))
        self.assertIsNone(model_attribution.assessment_of(held.control, second))
        self.assertIsNone(session_continuity.abandoned_of(held.control, second))
        self.assertEqual(self.endings(held), [(held.attempt_id, "superseded-by-correction"), (second, None)])
        self.assertEqual(self.implementations(held), [held.attempt_id, second])
        self.assertNotEqual(self.states(held.job, held.composed)["implementation"], "completed")
        # HELD WITH THE ORDINARY EXITS: status names the refusal and the
        # owner's settle and start commands for this attempt.
        projected = status(held.job, reading._ReadOnly(held.control), observed_at=fixtures.NOW)
        job = projected["jobs"][0]
        stage = next(one for one in job["stages"] if one["kind"] == "implementation")
        self.assertIn(wording, " ".join(job_observation.outstanding_refusals(stage)))
        [label] = [one for one in stage["provider_sessions"] if one["attempt_id"] == second]
        self.assertEqual((label["hold"], [(one["label"], type(one["command"])) for one in label["exits"]]),
                         ("judgement-refused", [("cancel", list), ("re-run", list)]))
        cancel, rerun = [shlex.join(one["command"]) for one in label["exits"]]
        self.assertRegex(cancel, r"^\S*baton-v12-stack job cancel \S+ --run job-a --instance " + HeldRestore.SELECTOR + " --reason ")
        self.assertRegex(rerun, r"^\S*baton-v12-stack job replace-run \S+ --instance " + HeldRestore.SELECTOR
                         + r" --expect-run job-a --request-id [0-9a-f-]{36} --reason ")
        self.assertIn("cancel this Run with `" + cancel + "` and, once it has ended, re-run the Job with `" + rerun + "`", said["detail"]["message"])
        facts = job_observation.resume_held_facts(stage)
        self.assertTrue(facts[0].startswith("Resume held: this attempt's ending is refused at its model attribution judgement, so nothing of its result is accepted"))
        self.assertEqual([one for one in facts if job_observation.is_command_fact(one)],
                         [job_observation.COMMAND_FACT + cancel, job_observation.COMMAND_FACT + rerun])
        actions = [one for one in job_observation.decision_actions(job, job_observation.job_view(projected, job)["phases"])
                   if one["phase"] == STAGE]
        self.assertEqual([(one["command"], one.get("verbatim")) for one in actions], [(cancel, True), (rerun, True)])

    def test_a_judgement_record_changed_in_place_is_refused_and_never_becomes_matched(self):
        """Review r10 security follow-up, the reviewer's inconsistent record.
        A committed REJECTING judgement has its journalled result changed in
        place (SIMULATED tampering) to reject nothing, with its null
        attribution; its signature still names what was signed. Round 10
        read the result and recorded `matched`. The record is now verified
        against its signed operands on every read and refused."""
        from baton_v12.worker_manager import attempts
        held = self.rejected()
        second, place = self.next_attempt(held, [held.attempt_id])
        self.rejected_turn(held, second, place, "print('never published')\n", "host")
        before = attempts._require_attempt(held.control, second)["worker_disposition"]
        self.committed_then_died(held, second)
        self.assertEqual(model_attribution.rejection_of(held.control, second), "model-attribution-invalid")
        operation = model_attribution._id(model_attribution.JUDGMENT_KIND, second)
        recorded = json.loads(held.control.operation_record(operation)["result"])
        self.assertEqual((recorded["cause"], recorded["attribution"]), ("model-attribution-invalid", None))
        with held.control._connection as connection:
            connection.execute("UPDATE operations SET result = ? WHERE operation_id = ?",
                               (json.dumps(dict(recorded, cause=None), sort_keys=True), operation))
        self.assert_refused_and_never_matched(held, second, before, "records a result that differs from its signed operands")

    def test_a_judgement_record_that_disagrees_with_itself_is_refused_and_never_becomes_matched(self):
        """The same record, forged WITH its signature (SIMULATED): result and
        signed operands agree with each other, and say the turn is accepted
        with no attribution. A judgement that rejects nothing carries the
        attribution it accepted; this one is refused."""
        from baton_v12.worker_manager import attempts
        from baton_v12.worker_manager.store import manager_signature
        held = self.rejected()
        second, place = self.next_attempt(held, [held.attempt_id])
        self.rejected_turn(held, second, place, "print('never published')\n", "host")
        before = attempts._require_attempt(held.control, second)["worker_disposition"]
        self.committed_then_died(held, second)
        operation = model_attribution._id(model_attribution.JUDGMENT_KIND, second)
        forged = dict(json.loads(held.control.operation_record(operation)["result"]), cause=None)
        with held.control._connection as connection:
            connection.execute("UPDATE operations SET result = ?, signature = ? WHERE operation_id = ?",
                               (json.dumps(forged, sort_keys=True), manager_signature(model_attribution.JUDGMENT_KIND, forged), operation))
        self.assert_refused_and_never_matched(held, second, before, "judgement record disagrees with itself")

    def nulled(self, held, second, signature=False):
        """SIMULATED tampering (review r11 item 9): the committed judgement's
        journalled result is changed in place to JSON `null`; with
        `signature`, its signature is forged to sign `null` too. The row
        still exists: a present record whose value is `null`."""
        from baton_v12.worker_manager.store import manager_signature
        operation = model_attribution._id(model_attribution.JUDGMENT_KIND, second)
        self.assertIsInstance(json.loads(held.control.operation_record(operation)["result"]), dict)
        with held.control._connection as connection:
            connection.execute("UPDATE operations SET result = 'null' WHERE operation_id = ?", (operation,))
            if signature:
                connection.execute("UPDATE operations SET signature = ? WHERE operation_id = ?",
                                   (manager_signature(model_attribution.JUDGMENT_KIND, None), operation))
        self.assertIsNone(json.loads(held.control.operation_record(operation)["result"]))

    def null_refused_before_the_ordinary_observation(self, forged, wording):
        from baton_v12.worker_manager import attempts
        held = self.rejected()
        second, place = self.next_attempt(held, [held.attempt_id])
        self.rejected_turn(held, second, place, "print('never published')\n", "host")
        before = attempts._require_attempt(held.control, second)["worker_disposition"]
        self.committed_then_died(held, second)
        self.nulled(held, second, signature=forged)
        self.assert_refused_and_never_matched(held, second, before, wording)

    def test_a_null_judgement_record_is_refused_before_the_ordinary_observation(self):
        """Review r11 item 9. A PRESENT judgement whose result is `null` was
        read as "no judgement": the step before the observation made none
        (the commit replayed the null), answered nothing, and the worker's
        disposition was observed and its output frozen with no judgement.
        Existence is now read apart from the value, every present record is
        verified against its signed operands, and this one is refused before
        anything of the answer is observed."""
        self.null_refused_before_the_ordinary_observation(False, "records a result that differs from its signed operands")

    def test_a_null_judgement_record_signed_as_null_is_refused_before_the_ordinary_observation(self):
        """The same record with its signature forged to sign `null` too
        (SIMULATED): result and signed operands agree, and are no judgement."""
        self.null_refused_before_the_ordinary_observation(True, "model attribution judgement record disagrees")

    def test_a_null_judgement_record_never_becomes_matched_under_answered_recovery(self):
        """Review r11 item 9, the reviewer's reproduction. An ACCEPTED proved
        resume's committed judgement is nulled in place, the answer is
        observed and frozen (SIMULATED: the ending runs without its step
        before the observation, as the owner's answered recovery does), and
        a SIMULATED owner recovery selection is journalled. Round 11 read
        the null as "genuinely absent", judged the frozen result under the
        recovery exemption and recorded `matched`. A present record is
        verified, null included: refused, with or without the selection."""
        from baton_v12.worker_manager import answered_recovery, frozen_output_of
        from baton_v12.worker_manager.store import manager_signature
        held = self.rejected()
        second, roots = self.next_attempt(held, [held.attempt_id])
        self.assertEqual(self.turn(held.control, "implementation", second, roots, edits={"harness.py": "print('round two')\n"}), 0)
        self.committed_then_died(held, second)
        self.assertIsNone(model_attribution.rejection_of(held.control, second), "the committed judgement accepts this turn")
        self.nulled(held, second)
        wording = "records a result that differs from its signed operands"
        with mock.patch.object(session_continuity, "abandon_rejected", return_value=None):
            for _ in range(3):
                [said] = [one for one in self.tick(held)["spoken"] if one["attempt_id"] == second]
                self.assertEqual((said["act"], said["outcome"]), ("conclude", "deferred"))
                self.assertIn(wording, said["detail"]["message"])
                self.assertNotIn("is observed", said["detail"]["message"], "found after the observation: says nothing about it")
        frozen = frozen_output_of(held.control, second)
        self.assertIsNotNone(frozen, "this refusal is found after the observation and the freeze")
        request = {"attempt": second, "simulated": "owner recovery selection"}
        held.control.transact(answered_recovery.KIND + ":" + second, answered_recovery.KIND,
                              manager_signature(answered_recovery.KIND, request), lambda connection: request)
        self.assertEqual(answered_recovery.selection(held.control, second), request)
        unread = AssertionError("a present judgement record is verified; the frozen result is not judged in its place")
        with mock.patch.object(model_attribution, "_judged", side_effect=unread):
            for _ in range(2):
                with self.assertRaisesRegex(ContractRefusal, wording):
                    model_attribution.assess(held.control, second, frozen)
        self.assertIsNone(model_attribution.assessment_of(held.control, second))
        self.assertNotEqual(self.states(held.job, held.composed)["implementation"], "completed")

    def test_a_judgement_missing_after_its_commit_is_refused_before_the_ordinary_observation(self):
        """Review r11 item 9: "refuse missing judgments before ordinary
        observation". SIMULATED: the commit of the judgement answers and
        journals nothing. Round 11 took the missing judgement for "nothing to
        judge" and went on to observe and freeze. The step now requires the
        committed judgement it just made: the ending is refused before the
        observation, and once the journal takes the commit the same step
        passes -- here to the discard the judgement decides."""
        from baton_v12.worker_manager import attempts, frozen_output_of
        held = self.rejected()
        second, place = self.next_attempt(held, [held.attempt_id])
        reviewed = self.line_row(held)["current_checkpoint_id"]
        self.rejected_turn(held, second, place, "print('never published')\n", "host")
        before = attempts._require_attempt(held.control, second)["worker_disposition"]
        honest, lost = model_attribution._write, []

        def losing(control, kind, attempt, value):
            if kind != model_attribution.JUDGMENT_KIND:
                return honest(control, kind, attempt, value)
            lost.append(attempt)
            return value
        with mock.patch.object(model_attribution, "_write", losing):
            for _ in range(3):
                [said] = [one for one in self.tick(held)["spoken"] if one["attempt_id"] == second]
                self.assertEqual((said["act"], said["outcome"]), ("conclude", "deferred"))
                self.assertIn("is not in the journal after its commit", said["detail"]["message"])
        self.assertEqual(lost, [second] * 3)
        self.assertIsNone(model_attribution.judgment_of(held.control, second))
        self.assertEqual(attempts._require_attempt(held.control, second)["worker_disposition"], before)
        self.assertIsNone(frozen_output_of(held.control, second))
        self.assertIsNone(model_attribution.assessment_of(held.control, second))
        self.assertIsNone(session_continuity.abandoned_of(held.control, second))
        with self.assertRaisesRegex(ContractRefusal, "no committed judgement"):
            model_attribution.rejection_of(held.control, second)
        third, roots = self.next_attempt(held, [held.attempt_id, second])
        self.assertEqual(model_attribution.rejection_of(held.control, second), "model-attribution-invalid")
        self.assertEqual(self.endings(held), [(held.attempt_id, "superseded-by-correction"),
                                              (second, "resume-discarded"), (third, None)])
        self.assertEqual((roots["workspace"], self.tree(self.line).get("harness.py"), self.line_row(held)["current_checkpoint_id"]),
                         (self.line, ADMITTED, reviewed))

    def test_a_proved_resume_is_never_assessed_without_its_committed_judgement(self):
        """Review r10 item 9: "require the committed judgment for proved
        resumes". SIMULATED: the step before the observation answers nothing
        and commits nothing (what round 10 did when its commit failed), so
        the answer is observed and frozen with no judgement. The recorded
        outcome is then REFUSED: the turn is not judged a second time and
        nothing becomes `matched` or an attribution hold."""
        from baton_v12.worker_manager import frozen_output_of
        held = self.rejected()
        second, roots = self.next_attempt(held, [held.attempt_id])
        self.assertEqual(self.turn(held.control, "implementation", second, roots, edits={"harness.py": "print('round two')\n"}), 0)
        honest, judged = model_attribution._judged, []

        def judging(control, attempt, selected, outputs, evidence=None):
            judged.append(attempt)
            return honest(control, attempt, selected, outputs, evidence)
        with mock.patch.object(session_continuity, "abandon_rejected", return_value=None), \
                mock.patch.object(model_attribution, "_judged", judging):
            for _ in range(4):
                [said] = [one for one in self.tick(held)["spoken"] if one["attempt_id"] == second]
                self.assertEqual((said["act"], said["outcome"]), ("conclude", "deferred"))
                self.assertIn("has no committed judgement and is not judged a second time", said["detail"]["message"])
        self.assertEqual(judged, [])
        self.assertIsNotNone(frozen_output_of(held.control, second))
        self.assertIsNone(model_attribution.judgment_of(held.control, second))
        self.assertIsNone(model_attribution.assessment_of(held.control, second))
        self.assertIsNone(session_continuity.abandoned_of(held.control, second))
        self.assertEqual(self.endings(held), [(held.attempt_id, "superseded-by-correction"), (second, None)])
        self.assertNotEqual(self.states(held.job, held.composed)["implementation"], "completed")
        [label] = [one for one in session_continuity.labels_of(held.control, {"episodes": [
            dict(attempt_id=attempt, ended_state=ended) for attempt, ended in self.endings(held)]}) if "exits" in one]
        self.assertEqual((label["attempt_id"], label["hold"], [one["label"] for one in label["exits"]]),
                         (second, "judgement-refused", ["cancel", "re-run"]))
        # The owner's answered recovery is the one ending with no step before
        # the observation. SIMULATED selection record: with it the frozen
        # result is judged, once, as for every attempt that step does not judge.
        from baton_v12.worker_manager import answered_recovery
        from baton_v12.worker_manager.store import manager_signature
        request = {"attempt": second, "simulated": "owner recovery selection"}
        held.control.transact(answered_recovery.KIND + ":" + second, answered_recovery.KIND,
                              manager_signature(answered_recovery.KIND, request), lambda connection: request)
        with mock.patch.object(model_attribution, "_judged", judging):
            account = model_attribution.assess(held.control, second)
        self.assertEqual(judged, [second])
        self.assertEqual(account, model_attribution.assessment_of(held.control, second))
        self.assertIsNone(model_attribution.judgment_of(held.control, second))


class FrozenPreparationStaysFresh(ClaudeResumeCase):
    """Review r2 F10: an input root frozen by a preparation composed before
    Job 05K is reopened by a NEW manager process. Its restart proof replays
    the root exactly -- no new resume decision, unchanged input bytes,
    unchanged preparation evidence -- and the attempt runs fresh, labelled."""

    def test_a_reopened_pre_05k_preparation_is_proved_unchanged_and_runs_fresh(self):
        from baton_v12.job_manager import sweep
        from baton_v12.worker_manager import workspaces
        from tests.job_manager import fixtures
        from tests.tools.test_single_worker import EveryHOSTPREPARATIONPHASEIsRecoveredOrHeld
        from tools import stage_execution
        identity_of = EveryHOSTPREPARATIONPHASEIsRecoveredOrHeld.identity_of

        held = self.implemented()
        self.drive(held.job, held.composed, "review", "waiting")
        review = self.only_attempt(held.composed, "review")
        report = {"schema": "baton.review-report/1", "verdict": "changes-requested", "findings": CITING}
        self.assertEqual(self.turn(held.control, "review", review, self.mounted(held.composed, "review", review),
                                   edits={"review-report.json": json.dumps(report), **ATTACHED}), 0)
        frozen = []
        worker = self.worker_of(held.composed, "implementation")

        def checkpointed(point):
            if point == "prepared":
                [attempt] = [one for one in worker.stage._prepared if one != held.attempt_id]
                inputs = worker.stage._prepared[attempt]["boundary"]["roots"]["inputs"]
                frozen.append((attempt, inputs, identity_of(inputs),
                               workspaces.preparation_completed(held.control, attempt)))
                raise RuntimeError("stop after a pre-05K preparation")
        worker.checkpoint = checkpointed
        # The composition as it was before Job 05K: no resume decision at all.
        with mock.patch.object(stage_execution.StageComposition, "resume_document_for", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "stop after a pre-05K preparation"):
                for _ in range(12):
                    sweep(held.job, held.composed, now=fixtures.NOW)
        [(second, inputs, before, account)] = frozen
        self.assertIsNotNone(account)
        self.assertIsNone(session_continuity.decision_of(held.control, second))
        self.assertFalse(os.path.exists(os.path.join(inputs, session_continuity.DOCUMENT)))
        # A new manager process, the 05K composition live.
        held.composed.close()
        held.job.close()
        held.control.close()
        engine, honest_stores = self.engine, self.stores
        with mock.patch.object(self, "stores", side_effect=lambda unused: honest_stores("resume-frozen-reopened")), \
                mock.patch.object(self, "quiescing", return_value=engine):
            held.job, held.control, held.composed = self.serving()
        self.assertEqual(self.worker_of(held.composed, "implementation").stage._prepared, {})
        self.drive(held.job, held.composed, "implementation", "waiting", ticks=12)
        self.assertIsNone(session_continuity.decision_of(held.control, second), "never re-decided")
        self.assertEqual(identity_of(inputs), before, "the frozen input bytes are proved, not recomposed")
        self.assertEqual(workspaces.preparation_completed(held.control, second), account)
        roots = self.mounted(held.composed, "implementation", second)
        self.assertEqual(roots["inputs"], inputs)
        self.assertEqual(self.turn(held.control, "implementation", second, roots,
                                   edits={"harness.py": "print('round two')\n"}), 0)
        self.drive(held.job, held.composed, "implementation", "completed")
        corrections = [(resumed, prompt) for resumed, prompt in self.turn_log if FINDINGS in prompt]
        self.assertEqual([resumed for resumed, _ in corrections], [None])
        settled = session_continuity.settled_of(held.control, second)
        self.assertEqual((settled["outcome"], settled["reason"]),
                         ("fresh", "no resume decision (started before Job 05K or under a provider context)"))


class OwnerContinueRunsFresh(ClaudeScript, owner.OwnerPhaseStart, selection.SelectedHandoffCase):
    """Job 056 under design K. The owner's continue after a correction hold
    starts a new phase on the reviewed checkpoint: that checkpoint's verdict
    is no longer the current scheduler of a correction, so the existing
    restore could not put the line back if a resume failed there -- and a
    resume that cannot be undone is not offered. The attempt runs fresh and
    says why."""

    def test_an_owner_continue_after_a_hold_runs_fresh_because_its_line_could_not_be_restored(self):
        from baton_v12.job_manager import correction_hold, episodes, sweep
        from tests.job_manager import fixtures
        self.completed_review("changes-requested", CITING, ATTACHED)
        self.assertEqual(correction_hold.current(self.job, "job-a")["reason"], correction_hold.EXHAUSTED)
        held = episodes.episodes_of(self.job, "job-a/implementation")[0]["attempt_id"]
        self.continued("continue-1", "Address the review findings.", {"harness.py": "print('continued')\n"})
        selected = episodes.live_of(self.job, "job-a/implementation")["attempt_id"]
        self.assertNotEqual(selected, held)
        for _ in range(4):
            sweep(self.job, self.ops, now=fixtures.NOW)
        decision = session_continuity.decision_of(self.control, selected)
        self.assertEqual((decision["mode"], decision["session_id"], decision["from_attempt"], decision["reason"]),
                         ("fresh", None, held, "no reviewed checkpoint to restore the line to"))
        resumed, prompt = self.turn_log[-1]
        self.assertIsNone(resumed)
        roots = self.mounted(self.ops, "implementation", selected)
        ClaudeResumeCase.assert_correction_inputs(self, None, selected, roots, prompt)
        settled = session_continuity.settled_of(self.control, selected)
        self.assertEqual((settled["outcome"], settled["reason"]), ("fresh", "no reviewed checkpoint to restore the line to"))


for _name in dir(selection.SelectedHandoffCase) + dir(owner.OwnerPhaseStart):
    if _name.startswith("test") and _name not in OwnerContinueRunsFresh.__dict__:
        setattr(OwnerContinueRunsFresh, _name, None)


class DesignResumes(ClaudeScript, design.NineWorkerCase):
    """A design correction (this pool's Claude designer, reviewed by Codex)
    resumes the first design's session."""

    def test_a_design_correction_resumes_the_first_designs_thread(self):
        held = self.started_design()
        rejected = {"review-report.json": json.dumps(dict(schema="baton.review-report/1", verdict="changes-requested",
                                                          findings="Correct the design."))}

        def finish(kind, role, edits):
            self.drive(held.job, held.composed, kind, "waiting", ticks=16)
            pending = [a for a in self.worker_of(held.composed, role).stage._prepared
                       if a not in {c["attempt_id"] for c in self.calls}]
            self.assertEqual(len(pending), 1)
            self.assertEqual(self.turn(held.control, role, pending[0], self.mounted(held.composed, role, pending[0]),
                                       edits=edits), 0)
            return pending[0]
        first = finish("design", "design", {"DESIGN.md": "First design.\n", "harness.py": "print('design')\n"})
        finish("design-review", "review", rejected)
        second = finish("design", "design", {"DESIGN.md": "Corrected design.\n"})
        self.drive(held.job, held.composed, "design-review", "waiting", ticks=16)
        origin = session_continuity.settled_of(held.control, first)
        decision = session_continuity.decision_of(held.control, second)
        self.assertEqual((decision["mode"], decision["session_id"]), ("resume", origin["session_id"]))
        resumed, prompt = self.turn_log[-1]
        self.assertEqual(resumed, origin["session_id"])
        # The resumed vector carries the task and handoff a fresh design turn
        # gets. (This composition delivers no review findings to a design
        # correction -- base behaviour, outside Job 05K.)
        inputs = self.mounted(held.composed, "design", second)["inputs"]
        task = json.loads(Path(inputs, "task.json").read_text())
        self.assertIn(task["instructions"], prompt)
        # 084L3 (owner Round 12: a configured role restricts nothing): the
        # Job's source pin makes its implementation worker the designer, so the
        # handoff and the settled phase name that worker's launch role; the
        # handoff carries the design stage.
        handoff = json.loads(Path(inputs, "handoff.json").read_text())
        self.assertEqual((handoff["role"], handoff["stage"]["key"]), ("implementation", "design"))
        settled = session_continuity.settled_of(held.control, second)
        self.assertEqual((settled["phase"], settled["outcome"]), ("implementation", "resumed"))
        self.assertEqual(model_attribution.assessment_of(held.control, second)["outcome"], "matched")


    def test_a_failed_design_resume_ends_the_same_way(self):
        from baton_v12.job_manager import episodes
        from baton_v12.worker_manager.attempts import assignment_of
        self.behaviour = "refuse"
        held = self.started_design()
        rejected = {"review-report.json": json.dumps(dict(schema="baton.review-report/1", verdict="changes-requested",
                                                          findings="Correct the design."))}

        def prepared(kind, role):
            self.drive(held.job, held.composed, kind, "waiting", ticks=16)
            [attempt] = [a for a in self.worker_of(held.composed, role).stage._prepared
                         if a not in {c["attempt_id"] for c in self.calls} and a not in spent]
            spent.append(attempt)
            return attempt, self.mounted(held.composed, role, attempt)

        def finish(kind, role, edits):
            attempt, roots = prepared(kind, role)
            self.assertEqual(self.turn(held.control, role, attempt, roots, edits=edits), 0)
            return attempt, roots
        spent = []
        first, roots = finish("design", "design", {"DESIGN.md": "First design.\n", "harness.py": "print('design')\n"})
        self.line = roots["workspace"]
        finish("design-review", "review", rejected)
        second, _ = finish("design", "design", {"DESIGN.md": "Never published.\n"})
        for _ in range(8):
            self.drive(held.job, held.composed, "design", "waiting", ticks=16)
            if [a for a in self.worker_of(held.composed, "design").stage._prepared if a not in spent]:
                break
        third, roots = prepared("design", "design")
        self.assertEqual((roots["workspace"], Path(self.line, "DESIGN.md").read_text()), (self.line, "First design.\n"))
        self.assertFalse(Path(self.line, "probe-junk.txt").exists())
        stage = next(one["stage_id"] for one in held.job._connection.execute(
            "SELECT stage_id FROM episodes WHERE attempt_id = ?", (second,)))
        self.assertEqual([(one["attempt_id"], one["ended_state"]) for one in episodes.episodes_of(held.job, stage)][1:],
                         [(second, "resume-discarded"), (third, None)])
        self.assertIsNotNone(review_cycles.abandoned_correction_of(
            held.control, attempt_id=second, generation=assignment_of(held.control, second)["generation"]))
        decision = session_continuity.decision_of(held.control, third)
        self.assertEqual((decision["mode"], decision["reason"]),
                         ("fresh", session_continuity.abandoned_of(held.control, second)["declaration"]))


for _name in dir(design.NineWorkerCase):
    if _name.startswith("test") and _name not in DesignResumes.__dict__:
        setattr(DesignResumes, _name, None)


class CodexResumeCase(ResumeScript, selection.CodexToClaude):
    """A Codex implementation corrected after a Claude review."""

    def setUp(self):
        super().setUp()
        self.script_setup()

    def provider(self, **operands):
        inner = super().provider(**operands)
        fixture = (Path(selection.__file__).parents[1] / "manager/fixtures/codex-0.169.0/turn-success.sanitized.jsonl").read_bytes()

        def run(argv, **options):
            if argv[0] != "codex" or argv == ["codex", "--version"]:
                return inner(argv, **options)
            resumed = argv[-2] if argv[1:3] == ["exec", "resume"] else None
            self.turn_log.append((resumed, argv[-1]))
            self.bounds.append((resumed, options.get("timeout")))
            if resumed is not None:
                self.probe_sees.append(dict(self.line_now(), cwd=options["cwd"]))
            if resumed is not None and self.behaviour != "accept":
                self.invocations.append(list(argv))
                self.junk(options["cwd"])
                if self.behaviour == "timeout":
                    raise subprocess.TimeoutExpired(argv, options.get("timeout") or 1)
                if self.behaviour == "refuse":
                    os.write(options["stdout"], b'{"type":"turn.failed","error":{"message":"no rollout found"}}\n')
                    return subprocess.CompletedProcess(argv, 1)
                os.write(options["stdout"], fixture.replace(b"sanitized-thread", OTHER.encode()))
                return subprocess.CompletedProcess(argv, 0)
            if resumed is None and len(self.turn_log) > 1:
                self.fresh_sees.append(self.observed_workspace(options["cwd"]))
            session = resumed or str(uuid.uuid4())
            place = Path(options["env"]["CODEX_HOME"], "sessions/2026/12/16")
            place.mkdir(parents=True, exist_ok=True)
            name = "rollout-2026-12-16T00-00-00-" + session + ".jsonl"
            with open(place / name, "a") as rollout:
                if (place / name).stat().st_size == 0:
                    rollout.write(json.dumps({"type": "session_meta", "payload": {"id": session}}) + "\n")
                rollout.write(json.dumps({"type": "response_item", "payload": {"turn": len(self.turn_log)}}) + "\n")
            self.codex_stdout = lambda raw: raw.replace(b"sanitized-thread", session.encode())
            return inner(argv, **options)
        return run

    def corrected(self):
        held = selection.SelectedCase.reviewed(self, "changes-requested")
        self.drive(held.job, held.composed, "implementation", "waiting", ticks=12)
        second = next(one for one in self.worker_of(held.composed, "implementation").stage._prepared
                      if one != held.attempt_id)
        roots = self.mounted(held.composed, "implementation", second)
        self.assertEqual(self.turn(held.control, "implementation", second, roots,
                                   edits={"harness.py": "print('round two')\n"}), 0)
        self.drive(held.job, held.composed, "implementation", "completed")
        return held, second, roots

    def receipt(self, held, attempt):
        from baton_v12.worker_manager import attempt_logs
        selected = model_attribution.selection_of(held.control, attempt)
        raw = attempt_logs.complete_record(attempt_logs.AttemptLogs(root=selected["logs_root"], attempt_id=attempt),
                                           "provider.invocation", limit=attribution.MAX_OUTPUT)
        return json.loads(raw)


# The Codex harness carries its own suite; these classes run only their own.
for _name in dir(selection.CodexToClaude):
    if _name.startswith("test"):
        setattr(CodexResumeCase, _name, None)


class CodexCorrectionResumes(CodexResumeCase):
    def test_the_codex_correction_resumes_its_thread_in_the_same_home(self):
        held, second, roots = self.corrected()
        first = session_continuity.settled_of(held.control, held.attempt_id)
        decision = session_continuity.decision_of(held.control, second)
        self.assertEqual((decision["mode"], decision["session_id"]), ("resume", first["session_id"]))
        corrections = [(resumed, prompt) for resumed, prompt in self.turn_log if "simulated reviewer" in prompt]
        self.assertEqual([resumed for resumed, _ in corrections], [first["session_id"]])
        self.assertIn(FINDINGS + "simulated reviewer", corrections[0][1])
        settled = session_continuity.settled_of(held.control, second)
        self.assertEqual((settled["outcome"], settled["session_id"]), ("resumed", first["session_id"]))
        self.assertEqual((settled["cost_microusd"], settled["cost_state"]), (None, "unavailable"))
        self.assertEqual((settled["usage_state"], settled["elapsed_state"]), ("measured", "measured"))
        self.assertTrue(settled["usage"])
        receipt = self.receipt(held, second)
        self.assertEqual(receipt["resumed_session"], first["session_id"])
        self.assertEqual(receipt["argv_prefix"][1:3], ["exec", "resume"])
        self.assertEqual(model_attribution.assessment_of(held.control, second)["outcome"], "matched")


class CodexRefusedResumeIsDiscarded(CodexResumeCase):
    """The Codex resume is refused: its attempt ends as an abandoned
    correction, the line is restored, and one fresh successor attempt runs."""

    behaviour = "refuse"

    def test_a_refused_codex_resume_is_discarded_and_a_fresh_successor_runs(self):
        from baton_v12.job_manager import episodes, sweep
        from baton_v12.worker_manager.attempts import assignment_of
        from tests.job_manager import fixtures
        held = selection.SelectedCase.reviewed(self, "changes-requested")
        self.line = held.roots["workspace"]
        worker = self.worker_of(held.composed, "implementation")

        def next_attempt(known):
            for _ in range(16):
                sweep(held.job, held.composed, now=fixtures.NOW)
                fresh = [one for one in worker.stage._prepared if one not in known]
                if fresh and self.states(held.job, held.composed).get("implementation") == "waiting":
                    return fresh[0], self.mounted(held.composed, "implementation", fresh[0])
            self.fail("no new implementation attempt was prepared")
        second, place = next_attempt([held.attempt_id])
        self.assertEqual(place["workspace"], self.line)
        admitted = Path(self.line, "harness.py").read_text()
        self.assertEqual(self.turn(held.control, "implementation", second, place,
                                   edits={"harness.py": "print('never published')\n"}), 0)
        third, roots = next_attempt([held.attempt_id, second])
        self.assertEqual(roots["workspace"], self.line)
        self.assertEqual([one["ended_state"] for one in episodes.episodes_of(held.job, "job-a/implementation")],
                         ["superseded-by-correction", "resume-discarded", None])
        self.assertEqual([seen["cwd"] for seen in self.probe_sees], [self.line])
        record = session_continuity.abandoned_of(held.control, second)
        self.assertTrue(record["declaration"].startswith("resume discarded: "), record)
        self.assertIsNotNone(review_cycles.abandoned_correction_of(
            held.control, attempt_id=second, generation=assignment_of(held.control, second)["generation"]))
        self.assertEqual(self.turn(held.control, "implementation", third, roots,
                                   edits={"harness.py": "print('round two')\n"}), 0)
        self.drive(held.job, held.composed, "implementation", "completed")
        first = session_continuity.settled_of(held.control, held.attempt_id)
        corrections = [(resumed, prompt) for resumed, prompt in self.turn_log if "simulated reviewer" in prompt]
        self.assertEqual([resumed for resumed, _ in corrections], [first["session_id"], None])
        self.assertEqual(self.fresh_sees[-1], {"cwd": self.line, "probe_file": False, "harness": admitted,
                                               "response_junk": False})
        resume_bound, fresh_bound = [bound for resumed, bound in self.bounds[-2:]]
        self.assertIsNotNone(resume_bound)
        self.assertEqual(resume_bound, fresh_bound)
        settled = session_continuity.settled_of(held.control, second)
        self.assertEqual((settled["outcome"], settled["session_id"]), ("discarded", None))
        self.assertEqual([one["kind"] for one in settled["invocations"]], ["probe"])
        receipt = self.receipt(held, third)
        self.assertNotIn("resumed_session", receipt)
        self.assertNotIn("probe", receipt)
        self.assertEqual(receipt["argv_prefix"][1:3], ["exec", "--dangerously-bypass-approvals-and-sandbox"])
        self.assertEqual(model_attribution.assessment_of(held.control, third)["outcome"], "matched")
        self.assertEqual(session_continuity.settled_of(held.control, third)["outcome"], "fresh")


class ResumeEvidence(TestCase):
    """The host binds every resume claim to the manager's decision AND to the
    worker's durable ledger (reviews r2 F9, r3 F9). One container per attempt:
    the retained stream holds one attempt's invocations, so there is no
    fallback member, no probe prefix and no byte boundary to bind."""

    RESUMED = {"outcome": "resumed", "complete": True, "probe": {"status": 0}}
    NOT_ATTEMPTED = {"outcome": "fresh", "complete": True, "probe": None}
    DISCARDED = {"outcome": "discarded", "complete": True, "probe": {"status": 1}}
    # Job 0AE: an older worker image claims nothing and writes no outcome line; the host reads its ledger.
    UNREPORTED = {"outcome": "fresh", "reported": False, "complete": True, "probe": None}

    def test_claude_resume_members_are_bound_to_the_decided_session_and_ledger(self):
        delivery = provider_fixtures.delivery()
        good = lambda session: provider_fixtures.terminal("fixture-reported", session_id=session)

        def checked(raw, resume, requested, ledger, phase="implementation"):
            claim = attribution.record(delivery, phase=phase, evidenced_build="2.1.247", raw=raw, resume=resume)
            return attribution.validate(claim, delivery, phase=phase, raw=raw, resume=requested, ledger=ledger)["outcome"]
        self.assertEqual(checked(good(SESSION), {"outcome": "resumed"}, SESSION, self.RESUMED), "matched")
        self.assertEqual(checked(good(OTHER), {"outcome": "not-attempted"}, SESSION, self.NOT_ATTEMPTED), "matched")
        self.assertEqual(checked(good(OTHER), None, None, None), "matched")
        # Owner ruling 2026-12-24: a review resumes like any stage, bound the same way.
        self.assertEqual(checked(good(SESSION), {"outcome": "resumed"}, SESSION, self.RESUMED, "review"), "matched")
        self.assertEqual(checked(good(OTHER), {"outcome": "not-attempted"}, SESSION, self.NOT_ATTEMPTED, "review"), "matched")
        # Job 0AE: an older image's unclaimed fresh turn, as the host read its ledger, any stage.
        self.assertEqual(checked(good(OTHER), None, SESSION, self.UNREPORTED, "review"), "matched")
        self.assertEqual(checked(good(OTHER), None, SESSION, self.UNREPORTED), "matched")
        for raw, resume, requested, ledger, phase in (
                (good(OTHER), {"outcome": "resumed"}, SESSION, self.RESUMED, "implementation"),      # not the requested session
                (good(SESSION), {"outcome": "resumed"}, OTHER, self.RESUMED, "implementation"),      # another decision
                (good(SESSION), {"outcome": "resumed"}, SESSION, self.DISCARDED, "implementation"),  # the ledger discarded it
                (good(SESSION), {"outcome": "resumed"}, SESSION, self.NOT_ATTEMPTED, "implementation"),
                (good(SESSION), {"outcome": "resumed"}, SESSION, None, "implementation"),            # no ledger to bind to
                (good(OTHER), {"outcome": "not-attempted"}, SESSION, self.RESUMED, "implementation"),  # a resume the claim hides
                (good(OTHER), {"outcome": "not-attempted"}, SESSION,
                 dict(self.NOT_ATTEMPTED, probe={"status": 1}), "implementation"),                   # a probe the claim hides
                (good(SESSION), {"outcome": "not-attempted"}, SESSION, self.NOT_ATTEMPTED, "implementation"),  # "fresh" in the old session
                (good(OTHER), None, SESSION, self.NOT_ATTEMPTED, "implementation"),                  # decided but unclaimed
                (good(OTHER), None, SESSION, dict(self.UNREPORTED, outcome="discarded"), "implementation"),
                (good(OTHER), None, SESSION, dict(self.UNREPORTED, probe={"status": 0}), "review"),  # a probe it hides
                (good(SESSION), None, SESSION, self.UNREPORTED, "review"),                           # "fresh" in the old session
                (good(SESSION), {"outcome": "resumed"}, None, None, "implementation"),               # never decided
                (good(OTHER), {"outcome": "resumed"}, SESSION, self.RESUMED, "review"),              # a review, not the requested session
                # The retired in-container fallback is no longer a claim at all.
                (good(OTHER), {"outcome": "fallback", "probe_bytes": 0}, SESSION, self.NOT_ATTEMPTED, "implementation"),
                (good(OTHER), {"outcome": "resumed", "probe_bytes": 0}, SESSION, self.RESUMED, "implementation")):
            with self.subTest(resume=resume, requested=requested, ledger=ledger, phase=phase):
                with self.assertRaises((policy.PolicyRefusal, ValueError)):
                    checked(raw, resume, requested, ledger, phase)

    def test_codex_launch_records_are_bound_to_the_decided_session_and_ledger(self):
        with codex_fixtures.simulated(policy):
            delivery, invocation = codex_fixtures.configured(policy)
            fresh = dict(invocation, schema="baton.codex-launch/1", attempt_id=delivery["attempt_id"], observation="complete")
            prefix = fresh["argv_prefix"]
            form = prefix[:2] + ["resume"] + prefix[2:] + [SESSION]
            resumed = dict(fresh, argv_prefix=form, resumed_session=SESSION)
            probe = dict(fresh, probe={"argv_prefix": form, "status": 1, "observation": "faulted", "session_id": None})

            def outcome(receipt, requested, ledger, phase="implementation"):
                receipt = dict(receipt, phase=phase)
                claim = attribution.record(delivery, phase=phase, evidenced_build="0.169.0", raw=None, invocation=receipt)
                return attribution.validate(claim, delivery, phase=phase, raw=None, ledger=ledger,
                                            invocation_raw=json.dumps(receipt).encode(), resume=requested)["outcome"]
            self.assertEqual(outcome(fresh, None, None), "configured-model-accepted")
            self.assertEqual(outcome(fresh, SESSION, self.NOT_ATTEMPTED), "configured-model-accepted")
            self.assertEqual(outcome(fresh, SESSION, self.UNREPORTED), "configured-model-accepted")  # Job 0AE
            self.assertEqual(outcome(resumed, SESSION, self.RESUMED), "configured-model-accepted")
            # Owner ruling 2026-12-24: a review resumes like any stage.
            reviewing = dict(resumed, context_label=policy.context_record(delivery["contract"]["adapter"], "review"))
            self.assertEqual(outcome(reviewing, SESSION, self.RESUMED, "review"), "configured-model-accepted")
            for receipt, requested, ledger, phase in (
                    (resumed, OTHER, self.RESUMED, "implementation"), (resumed, None, None, "implementation"),
                    (resumed, OTHER, self.RESUMED, "review"),
                    (resumed, SESSION, self.DISCARDED, "implementation"),              # the ledger discarded it
                    (resumed, SESSION, None, "implementation"),
                    (fresh, SESSION, self.RESUMED, "implementation"),                  # a resume the receipt hides
                    (fresh, SESSION, dict(self.NOT_ATTEMPTED, probe={"status": 1}), "implementation"),
                    (probe, SESSION, self.NOT_ATTEMPTED, "implementation"),            # the retired probe member
                    (probe, None, None, "implementation")):
                with self.subTest(requested=requested, ledger=ledger, phase=phase):
                    with self.assertRaises((policy.PolicyRefusal, ValueError, KeyError)):
                        outcome(receipt, requested, ledger, phase)
            # Catch-up within a review's own fresh thread is unaffected.
            turn = dict({key: fresh[key] for key in ("selection_digest", "evidenced_cli_build",
                                                     "environment_policy", "environment_validated")},
                        phase="review", context_label=policy.context_record(delivery["contract"]["adapter"], "review"),
                        argv_prefix=prefix[:2] + ["resume"] + prefix[2:] + [OTHER], prompt_digest="sha256:" + "a" * 64,
                        argv_digest="sha256:" + "b" * 64, prompt_bytes=4, status=0, observation="complete")
            review = dict(fresh, context_label=turn["context_label"], session_id=OTHER, continuations=[turn])
            self.assertEqual(outcome(review, None, None, "review"), "configured-model-accepted")


class ManagerRecords(TestCase):
    """A real control store, real log rooms and real per-Job HOMEs."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=disk_backed_root())
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.control = ControlStore.open(str(self.root / "control.sqlite3"), incarnation="i-1",
                                         clock=lambda: "2026-12-16T00:00:00.000Z")
        self.addCleanup(self.control.close)
        self.logs = str(self.root / "logs")
        self.homes = str(self.root / "homes")
        self.done = set()
        self.started = set()
        patches = (mock.patch("baton_v12.worker_manager.attempts.attempt_runtime_of",
                              side_effect=lambda store, attempt: {"execution_runtime": (
                                  "destroyed" if attempt in self.done else
                                  "start-requested" if attempt in self.started else "not-started")}),
                   mock.patch("baton_v12.worker_manager.attempts.provider_home_cessation_of",
                              side_effect=lambda store, attempt: {"attempt_id": attempt, "runtime": "destroyed", "cleanup": "complete",
                                                                  "observed_at": "2026-12-16T00:00:01Z",
                                                                  "last_activity_at": "2026-12-16T00:00:00Z"} if attempt in self.done else None))
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def decide(self, control, **given):
        return session_continuity.decide(control, **given)

    def attempt(self, attempt, *, worker="worker-a", provider="claude", phase="implementation", events=(),
                transcript=None, ended=True):
        extra = {} if provider == "claude" else dict(provider="codex", cli_build="0.169.0")
        delivery = provider_fixtures.delivery(attempt=attempt, worker=worker, **extra)
        model_attribution.select(self.control, delivery, phase=phase, logs_root=self.logs, home_root=self.homes)
        if ended:
            # An attempt still to launch has not taken its HOME yet: the
            # decision is made before acquisition, as `single_worker` does.
            self.hold(delivery)
        self.ledger(attempt, events)
        if transcript is not None:
            home = provider_home.location(self.homes, delivery["home_identity"]) / "home"
            place = home / (".claude/projects/-output" if provider == "claude" else "codex/sessions/2026/12/16")
            place.mkdir(parents=True, mode=0o700, exist_ok=True)
            name = transcript[0] + ".jsonl" if provider == "claude" else "rollout-x-" + transcript[0] + ".jsonl"
            (place / name).write_bytes(transcript[1])
        if ended:
            self.done.add(attempt)
        return delivery

    def ledger(self, attempt, events):
        room = Path(self.logs, attempt)
        room.mkdir(parents=True, mode=0o750, exist_ok=True)
        (room / "provider.session.log").write_bytes(b"".join(
            json.dumps(dict(schema=session_continuity.EVENT_SCHEMA, attempt_id=attempt, **one)).encode() + b"\n"
            for one in events))

    def hold(self, delivery):
        provider_home.acquire(self.homes, **delivery["home_identity"], attempt_id=delivery["attempt_id"],
                              previous_runtime=self.ceased)

    def resuming(self, name, events, *, worker=None):
        """`<name>1` settled a session; `<name>2` is decided to resume it,
        its ledger `events`, ended."""
        worker = worker or "worker-" + name
        self.attempt(name + "1", worker=worker, events=[self.turn(SESSION)], transcript=(SESSION, LINE))
        target = self.attempt(name + "2", worker=worker, ended=False)
        decided = self.decide(self.control, delivery=target, phase="implementation",
                                            names=[name + "1"], home_root=self.homes)
        self.assertEqual(decided["mode"], "resume", decided)
        self.ledger(name + "2", events)
        self.done.add(name + "2")
        return target

    @staticmethod
    def turn(session, kind="turn", ok=True, cost=250000, usage=None, **more):
        return {"event": "invocation", "kind": kind, "completed": True, "ok": ok, "status": 0 if ok else 1,
                "session_id": session, "elapsed_ms": 61000, "usage": usage or {"input_tokens": 10, "output_tokens": 2},
                "usage_state": "measured", "cost_microusd": cost,
                "cost_state": "measured" if cost is not None else "unavailable", "turns": 2, **more}

    @staticmethod
    def start(kind="turn"):
        return {"event": "start", "kind": kind}

    @staticmethod
    def ceased(holder):
        return {"attempt_id": holder, "runtime": "destroyed", "cleanup": "complete",
                "observed_at": "2026-12-16T00:00:01Z", "last_activity_at": "2026-12-16T00:00:00Z"}

    @staticmethod
    def outcome(outcome, requested=None, reason=None):
        return {"event": "outcome", "outcome": outcome, "requested": requested, "reason": reason}

    def captured(self):
        """Mark every ledger captured the way the manager's capture state reads it."""
        from baton_v12.worker_manager import attempt_logs
        return mock.patch.object(attempt_logs, "capture_state", return_value={"state": "captured", "file": "present"})

    def test_only_the_immediately_preceding_attempt_is_a_source(self):
        claude = (SESSION, LINE)
        with self.captured():
            self.attempt("a1", events=[self.outcome("fresh", reason="first attempt"), self.turn(SESSION)], transcript=claude)
            same = self.decide(self.control, delivery=self.attempt("a2", ended=False), phase="implementation",
                                             names=["a1"], home_root=self.homes)
            self.assertEqual((same["mode"], same["session_id"], same["carry"], same["transcript_digest"]),
                             ("resume", SESSION, False, _digest(claude[1])))
            # An intervening Codex attempt: the older Claude session is never reached for.
            self.attempt("b1", worker="worker-b", events=[self.turn(SESSION)], transcript=claude)
            self.attempt("b2", provider="codex", worker="worker-b", events=[self.turn(OTHER)])
            vendor = self.decide(self.control, delivery=self.attempt("b3", worker="worker-b", ended=False),
                                               phase="implementation", names=["b1", "b2"], home_root=self.homes)
            self.assertEqual((vendor["mode"], vendor["reason"]), ("fresh", "different vendor (codex to claude)"))
            # An intervening attempt with no settled session is fresh too.
            self.attempt("c1", worker="worker-c", events=[self.turn(SESSION)], transcript=claude)
            self.attempt("c2", worker="worker-c", events=[self.outcome("fresh"), self.turn(None, ok=False)])
            gap = self.decide(self.control, delivery=self.attempt("c3", worker="worker-c", ended=False),
                                            phase="implementation", names=["c1", "c2"], home_root=self.homes)
            self.assertEqual((gap["mode"], gap["reason"]), ("fresh", "previous attempt settled no provider session"))
            # A source still running has not settled.
            self.attempt("d1", worker="worker-d", events=[self.turn(SESSION)], transcript=claude, ended=False)
            running = self.decide(self.control, delivery=self.attempt("d2", worker="worker-d", ended=False),
                                                phase="implementation", names=["d1"], home_root=self.homes)
            self.assertEqual((running["mode"], running["reason"]), ("fresh", "previous attempt has not settled"))
            # Owner ruling 2026-12-24: a review decides exactly like any stage -- no lane is special.
            self.attempt("r1", worker="worker-r", phase="review", events=[self.turn(SESSION)], transcript=claude)
            review = self.decide(self.control, delivery=self.attempt("r2", worker="worker-r", phase="review", ended=False),
                                 phase="review", names=["r1"], home_root=self.homes)
            self.assertEqual((review["mode"], review["session_id"]), ("resume", SESSION))
            # An intervening attempt on ANOTHER worker: a session is never copied, so the next one is fresh.
            self.attempt("g1", worker="worker-g", events=[self.turn(SESSION)], transcript=claude)
            self.attempt("g2", worker="worker-gx", events=[self.turn(OTHER)], transcript=(OTHER, claude_record(OTHER)))
            moved = self.decide(self.control, delivery=self.attempt("g3", worker="worker-g", ended=False),
                                phase="implementation", names=["g1", "g2"], home_root=self.homes)
            self.assertEqual((moved["mode"], moved["reason"]), ("fresh", "worker changed (worker-gx to worker-g)"))

    def test_the_successor_of_a_discarded_resume_is_fresh(self):
        """Never a second try, and never a conversation whose work was reset
        with the line: after a discarded resume the next attempt of the
        stage is decided fresh, with the reason -- the manager's own
        declaration once it abandoned the attempt."""
        refused = "the resume ended without a complete successful result in the requested session"
        with self.captured():
            self.resuming("e", [self.start("probe"), self.turn(SESSION, kind="probe", ok=False),
                                self.outcome("discarded", SESSION, refused)])
            after = self.decide(self.control, delivery=self.attempt("e3", worker="worker-e", ended=False),
                                              phase="implementation", names=["e1", "e2"], home_root=self.homes)
            self.assertEqual((after["mode"], after["from_attempt"], after["reason"]),
                             ("fresh", "e2", "resume discarded: " + refused))
            self.resuming("f", [self.start("probe"), self.turn(SESSION, kind="probe", ok=False),
                                self.outcome("discarded", SESSION, refused)])
            record = session_continuity.abandon(self.control, "f2")
            after = self.decide(self.control, delivery=self.attempt("f3", worker="worker-f", ended=False),
                                              phase="implementation", names=["f1", "f2"], home_root=self.homes)
            self.assertEqual((after["mode"], after["reason"]), ("fresh", record["declaration"]))

    def test_a_resume_is_offered_only_when_its_failure_could_be_undone_and_paid_for(self):
        """Design K and review r4 F1. `frozen` is the composition's reason
        this attempt may not resume (its line could not be restored; its
        Run's allowances predate the resume allowance). `reserve` reserves
        the Run's allowance for the fresh successor: asked once, last, only
        for a decision that would otherwise resume."""
        with self.captured():
            for name, operands, reason in (
                    ("fa", dict(frozen="no reviewed checkpoint to restore the line to"),
                     "no reviewed checkpoint to restore the line to"),
                    ("fb", dict(reserve=lambda: False), "allowance frozen before 05K")):
                self.attempt(name + "1", worker="worker-" + name, events=[self.turn(SESSION)], transcript=(SESSION, LINE))
                decided = self.decide(
                    self.control, delivery=self.attempt(name + "2", worker="worker-" + name, ended=False),
                    phase="implementation", names=[name + "1"], home_root=self.homes, **operands)
                self.assertEqual((decided["mode"], decided["session_id"], decided["reason"]), ("fresh", None, reason))
                self.assertIsNone(session_continuity.resume_verdict(self.control, name + "2"))
            asked = []
            reserve = lambda: (asked.append(True), True)[1]
            self.attempt("fc1", worker="worker-fc", events=[self.turn(SESSION)], transcript=(SESSION, LINE))
            target = self.attempt("fc2", worker="worker-fc", ended=False)
            decided = self.decide(self.control, delivery=target, phase="implementation", names=["fc1"],
                                                home_root=self.homes, reserve=reserve)
            self.assertEqual((decided["mode"], asked), ("resume", [True]))
            self.assertEqual(self.decide(self.control, delivery=target, phase="implementation",
                                                       names=["fc1"], home_root=self.homes, reserve=reserve), decided)
            self.assertEqual(asked, [True], "a replay reserves nothing again")
            # Fresh for its own reason: nothing is reserved.
            self.attempt("fd1", worker="worker-fd", events=[self.turn(SESSION)])
            decided = self.decide(
                self.control, delivery=self.attempt("fd2", worker="worker-fd", ended=False), phase="implementation",
                names=["fd1"], home_root=self.homes, reserve=reserve)
            self.assertTrue(decided["reason"].startswith("transcript unproved"), decided)
            self.attempt("fe1", worker="worker-fe", provider="codex", events=[self.turn(OTHER)])
            decided = self.decide(
                self.control, delivery=self.attempt("fe2", worker="worker-fe", ended=False), phase="implementation",
                names=["fe1"], home_root=self.homes, reserve=reserve)
            self.assertEqual(decided["reason"], "different vendor (codex to claude)")
            self.assertEqual(asked, [True])

    def test_missing_proof_is_fresh(self):
        with self.captured():
            typed = lambda **value: json.dumps(value).encode() + b"\n"
            meta = typed(type="session_meta", payload={"id": SESSION})
            for name, provider, transcript in (
                    ("e", "claude", None),                                                       # no transcript
                    ("f", "claude", LINE + claude_record(OTHER)),                                # another session's record
                    ("g", "claude", b"not json\n"),                                              # not a transcript
                    ("k", "claude", LINE + typed(type="user", sessionId=OTHER, uuid="u",
                                                 message={"role": "user", "content": "x"})),      # conflicting identities
                    # A repeated member name, at the top and nested: the last
                    # value would otherwise hide the first.
                    ("w", "claude", LINE + b'{"type":"user","sessionId":"' + OTHER.encode() + b'","sessionId":"'
                     + SESSION.encode() + b'","uuid":"u","message":{"role":"user","content":"x"}}\n'),
                    ("x", "claude", LINE + b'{"type":"summary","summary":{"a":1,"a":2}}\n'),
                    # A string foreign id AT a current-conversation position (provider_home.IDENTITY_POSITIONS).
                    ("n", "codex", meta + typed(type="session_meta", payload={"id": OTHER})),     # a second identity
                    ("o", "codex", typed(type="session_meta", payload={"id": OTHER}) + meta)):    # another first

                self.attempt(name + "1", worker="worker-" + name, provider=provider, events=[self.turn(SESSION)],
                             transcript=None if transcript is None else (SESSION, transcript))
                decided = self.decide(
                    self.control, delivery=self.attempt(name + "2", worker="worker-" + name, provider=provider, ended=False),
                    phase="implementation", names=[name + "1"], home_root=self.homes)
                self.assertEqual(decided["mode"], "fresh", name)
                # Owner ruling 2026-12-24: the reason names the one check that failed.
                self.assertTrue(decided["reason"].startswith("transcript unproved: transcript location (" if name == "e"
                                                             else "transcript unproved: transcript ("), decided)
            # Owner ruling 2026-12-24: these were refused until the record-type
            # and member-name allowlists were dropped. An unknown record type,
            # an unknown member, a record with no payload, an item kind that is
            # not a word, this session's own id on any record and a rollout
            # whose session_meta is not first name no other session and hold
            # no credential: they are resumed.
            for name, provider, transcript in (
                    # Owner ruling 2026-12-24: no content scanning and no
                    # record-shape checks -- a credential-named member, a turn of no
                    # session, a typeless record and a turn in the other role were
                    # refused until then; they name no other session and are resumed.
                    ("i", "claude", LINE + typed(type="user", sessionId=SESSION, uuid="u",
                                                 message={"role": "user", "content": "x", "apiKey": "sk-not-real"})),
                    ("j", "claude", LINE + typed(type="assistant", uuid="u", message={"role": "assistant", "content": []})),
                    ("l", "claude", LINE + typed(sessionId=SESSION)),
                    ("m", "claude", LINE + typed(type="summary", accessToken="not-real")),
                    ("r", "claude", LINE + typed(type="user", sessionId=SESSION, uuid="u", message={"role": "assistant",
                                                                                                    "content": "x"})),
                    ("s", "claude", LINE + typed(type="user", sessionId=SESSION, uuid="u")),
                    ("t", "claude", LINE + typed(type="assistant", sessionId=SESSION, uuid="u", message={
                        "role": "assistant", "content": [{"type": "tool_use", "input": {"env": {"Authorization": "x"}}}]})),
                    ("v", "claude", LINE + typed(type="summary", summary={"nested": [[{"refresh" + "_token": "x"}]]})),
                    ("zc", "codex", meta + typed(type="response_item", payload={"a": [{"b": {"api_key": "x"}}]})),
                    ("zi", "codex", meta + typed(type="event_msg", payload={"type": "token_count", "token": "sk-live"})),
                    ("zj", "codex", meta + typed(type="response_item", payload={"output": {"auth": {"id_token": "e30.e30.x"}}})),
                    ("zk", "codex", meta + typed(type="event_msg", payload={"a": [[{"chatgpt_access_token": "x"}]]})),
                    ("zl", "codex", meta + typed(type="turn_context", payload={"env": {"OPENAI_API_KEY": ["x"]}})),
                    ("zm", "codex", meta + typed(type="event_msg", payload={"token": {"value": "x"}})),
                    ("q", "claude", LINE + typed(type="made-up-record", sessionId=SESSION)),
                    ("y", "codex", typed(type="response_item", payload={}) + meta),
                    ("z", "codex", meta + typed(type="response_item", payload={}, extra=1)),
                    ("za", "codex", meta + typed(type="response_item")),
                    ("zb", "codex", meta + typed(type="made_up", payload={})),
                    ("zn", "codex", meta + typed(type="turn_context", payload={"id": SESSION})),
                    ("zo", "codex", meta + typed(type="response_item", payload={"type": {"nested": "message"}})),
                    # Owner ruling 2026-12-24: a member named like a session id below the conversation-identity
                    # positions is the conversation's CONTENT, never its identity, and a non-string one names none.
                    ("u", "claude", LINE + typed(type="progress", sessionId=SESSION,
                                                 data={"items": [{"deep": {"sessionId": OTHER}}]})),
                    ("ze", "codex", meta + typed(type="response_item", payload={"type": "message", "content": [
                        {"meta": {"threadId": OTHER}}]})),
                    ("zq", "codex", meta + typed(type="event_msg", payload={"info": {"conversation_id": OTHER}})),
                    ("zh", "codex", meta + typed(type="event_msg", payload={"thread_id": None})),
                    ("zr", "claude", LINE + typed(type="user", sessionId=SESSION, session_id=7, uuid="u")),
                    # Claude names its conversation only by the record-level `sessionId`.
                    ("zs", "claude", LINE + typed(type="user", sessionId=SESSION, session_id=OTHER, uuid="u")),
                    # Owner ruling 2026-12-24 (refused until then): identity is matched by POSITION, never by
                    # member name. Another session, thread or conversation id anywhere but session_meta's
                    # payload.id is content: a fork naming its PARENT, an event's thread, a record-level id.
                    ("zt", "codex", meta + typed(type="event_msg", payload={"session_id": OTHER})),
                    ("zd", "codex", meta + typed(type="event_msg", payload={"type": "task_started", "thread_id": OTHER})),
                    ("zf", "codex", meta + typed(type="event_msg", conversation_id=OTHER, payload={})),
                    ("zg", "codex", meta + typed(type="turn_context", payload={"forked_from_id": OTHER})),
                    ("zu", "codex", typed(type="session_meta", payload={"id": SESSION, "forked_from_id": OTHER,
                                                                         "thread_id": OTHER}))):
                self.attempt(name + "1", worker="worker-" + name, provider=provider, events=[self.turn(SESSION)],
                             transcript=(SESSION, transcript))
                decided = self.decide(
                    self.control, delivery=self.attempt(name + "2", worker="worker-" + name, provider=provider, ended=False),
                    phase="implementation", names=[name + "1"], home_root=self.homes)
                self.assertEqual((decided["mode"], decided["transcript_digest"]), ("resume", _digest(transcript)), name)
            # The known records without a session (a summary, a file snapshot)
            # beside the session's own are a valid transcript, and so is a
            # Codex rollout of known items.
            self.attempt("p1", worker="worker-p", events=[self.turn(SESSION)], transcript=(SESSION, LINE + typed(
                type="summary", summary="earlier work") + typed(type="file-history-snapshot", messageId="m-1")
                + claude_record(SESSION, [{"type": "text", "text": "done"}], kind="assistant")))
            decided = self.decide(self.control, delivery=self.attempt("p2", worker="worker-p", ended=False),
                                                phase="implementation", names=["p1"], home_root=self.homes)
            self.assertEqual(decided["mode"], "resume")
            self.attempt("pc1", worker="worker-pc", provider="codex", events=[self.turn(SESSION)], transcript=(
                SESSION, meta + typed(timestamp="2026-12-16T00:00:00Z", type="response_item", payload={
                    "type": "message", "id": "msg_1", "thread_id": SESSION})
                # Token COUNTS are numbers and stay; so does this session's own id.
                + typed(type="event_msg", payload={"type": "token_count", "info": {
                    "total_token_usage": {"input_tokens": 1, "output_tokens": 2}, "conversation_id": SESSION}})
                + typed(type="turn_context", payload={"cwd": "/output", "model": "gpt-5.3-codex"})))
            decided = self.decide(
                self.control, delivery=self.attempt("pc2", worker="worker-pc", provider="codex", ended=False),
                phase="implementation", names=["pc1"], home_root=self.homes)
            self.assertEqual(decided["mode"], "resume")
            # Unproved cessation is fresh.
            self.attempt("h1", worker="worker-h", events=[self.turn(SESSION)],
                         transcript=(SESSION, LINE))
            with mock.patch("baton_v12.worker_manager.attempts.provider_home_cessation_of", return_value=None):
                decided = self.decide(self.control, delivery=self.attempt("h2", worker="worker-h", ended=False),
                                                    phase="implementation", names=["h1"], home_root=self.homes)
            self.assertEqual(decided["mode"], "fresh")
            self.assertEqual(decided["reason"], "transcript unproved: holder cessation (provider home holder's runtime cessation is unproved)")

    @staticmethod
    def seen_under(place):
        """Every entry of a HOME's place: its kind, size, inode and times."""
        found = {}
        for base, folders, files in os.walk(place):
            for name in folders + files:
                entry = os.path.join(base, name)
                info = os.lstat(entry)
                found[os.path.relpath(entry, place)] = (info.st_mode, info.st_size, info.st_ino, info.st_mtime_ns)
        return found

    def test_every_attempt_has_one_full_bound_and_no_more(self):
        """Option C: a resumed attempt dispatches one turn with the full
        bound, exactly like a fresh one, so its supervision lifetime is the
        ordinary one whether or not a resume was decided (review r3 F1)."""
        from baton_v12.job_manager import execution_limits
        from tools import stage_execution
        limits = execution_limits.resolved({"provider_turn_seconds": 3600, "verification_command_seconds": 900})
        one = execution_limits.task_token_seconds(limits)
        with self.assertRaises(TypeError):
            execution_limits.task_token_seconds(limits, provider_turns=2)
        select = stage_execution.native_lifetime_policy({})
        with self.captured():
            self.attempt("y1", events=[self.turn(SESSION)], transcript=(SESSION, LINE))
            for attempt, names in (("y2", ["y1"]), ("z2", [])):
                target = self.attempt(attempt, ended=False)
                self.decide(self.control, delivery=target, phase="implementation", names=names,
                                          home_root=self.homes)
        stage = lambda attempt: {"job_id": "job-one", "attempt_id": attempt}
        context = lambda attempt: {"job_id": "job-one", "attempt_id": attempt, "execution_limits": limits}
        self.assertEqual(session_continuity.decision_of(self.control, "y2")["mode"], "resume")
        self.assertEqual(select(self.control, stage("y2"), context("y2")), one)
        self.assertEqual(select(self.control, stage("z2"), context("z2")), one)

    def test_a_linked_or_aliased_transcript_is_never_resumed(self):
        raw = LINE
        for alias in ("symlink", "hardlink"):
            with self.subTest(alias=alias), self.captured():
                source = self.attempt("l1-" + alias, worker="ws-" + alias, events=[self.turn(SESSION)],
                                      transcript=(SESSION, raw))
                place = provider_home.location(self.homes, source["home_identity"]) / "home/.claude/projects/-output"
                outside = Path(self.temp.name, "credential-" + alias)
                outside.write_bytes(raw)
                (place / (SESSION + ".jsonl")).unlink()
                (os.symlink if alias == "symlink" else os.link)(outside, place / (SESSION + ".jsonl"))
                decided = self.decide(
                    self.control, delivery=self.attempt("l2-" + alias, worker="ws-" + alias, ended=False),
                    phase="implementation", names=["l1-" + alias], home_root=self.homes)
                self.assertEqual(decided["mode"], "fresh")

    @staticmethod
    def numbered(number, text=b'"x"', deep=False):
        """A Claude transcript whose second record carries `number` (a token
        count, `deep` inside the usage) and `text` (a content string) verbatim."""
        usage = b'{"cache_creation":{"ephemeral_5m_input_tokens":' + number + b'}}' if deep else b'{"input_tokens":' + number + b'}'
        return LINE + (b'{"type":"assistant","sessionId":"' + SESSION.encode() + b'","uuid":"u","message":{"role":"assistant",'
                       b'"content":[{"type":"text","text":' + text + b'}],"usage":' + usage + b'}}\n')

    CONTROLS = ((b"1.5e3", False), (b"-1", False), (b"1", True))

    def malformed(self):
        """Round 9 (review r8 item 3): bytes Python's lenient JSON reader
        takes and a transcript may not hold. Strict means UTF-8 only, no
        byte-order mark, no NaN/Infinity/-Infinity constant at any depth,
        and one JSON value per line."""
        text = self.numbered(b"1").decode()
        return (("nan", self.numbered(b"NaN")),
                ("infinity", self.numbered(b"Infinity")),
                ("negative-infinity", self.numbered(b"-Infinity")),
                ("nested-nan", self.numbered(b"NaN", deep=True)),
                ("utf-16", text.encode("utf-16")),
                ("utf-16-le", text.encode("utf-16-le")),
                ("utf-16-be", text.encode("utf-16-be")),
                ("utf-32", text.encode("utf-32")),
                ("utf-8-bom", b"\xef\xbb\xbf" + self.numbered(b"1")),
                ("bom-on-a-later-record", LINE + b"\xef\xbb\xbf" + claude_record()),
                ("invalid-utf-8", self.numbered(b"1", b'"\xff\xfe"')),
                ("truncated-utf-8", self.numbered(b"1", b'"\xc3"')),
                ("lone-surrogate-bytes", self.numbered(b"1", b'"\xed\xa0\x80"')),
                ("form-feed-line", self.numbered(b"1") + b"\x0c\n"),
                ("two-values-on-a-line", LINE[:-1] + LINE),
                # Review r9 B1: every physical line is exactly one JSON object.
                ("trailing-blank-line", self.numbered(b"1") + b"\n"),
                ("blank-line-between-records", LINE + b"\n" + claude_record()),
                ("leading-blank-line", b"\n" + self.numbered(b"1")),
                ("whitespace-only-line", self.numbered(b"1") + b" \t\r\n"),
                ("spaces-only-last-line", self.numbered(b"1") + b"   "),
                ("padding-before-the-object", LINE + b" " + claude_record()),
                ("padding-after-the-object", LINE[:-1] + b" \n" + claude_record()),
                ("carriage-return-line-ending", LINE[:-1] + b"\r\n" + claude_record()),
                ("array-line", LINE + b"[]\n"),
                ("string-line", LINE + b'"x"\n'),
                ("number-line", LINE + b"1\n"),
                ("null-line", LINE + b"null\n"))

    def test_strict_parsing_is_what_the_digest_reads_through(self):
        """`_transcript_verdict` is the one reader of the digest a decision
        admits (`_transcript_digest`). It answers no digest for every
        malformed transcript and the digest for the well-formed control."""
        def answered(raw):
            place = Path(self.temp.name, "probe.jsonl")
            place.write_bytes(raw)
            reader = os.open(place, os.O_RDONLY)
            try:
                return provider_home._transcript_verdict(reader, "claude", SESSION)[0]
            finally:
                os.close(reader)
        for number, deep in self.CONTROLS:
            control = self.numbered(number, deep=deep)
            self.assertEqual(answered(control), _digest(control))
            # A last record with no line feed is still one object on its line.
            self.assertEqual(answered(control[:-1]), _digest(control[:-1]))
            # Review r9 B1 (until round 10 this asserted the opposite): blank
            # and whitespace-only lines are refused, not skipped.
            for blank in (b"\n", b" \n", b" \t\r\n\n", b"\t", b"\r\n"):
                self.assertIsNone(answered(control + blank))
                self.assertIsNone(answered(blank + control))
        accented = self.numbered(b"1", '"z\u00fc\u4e2d"'.encode("utf-8"))
        self.assertEqual(answered(accented), _digest(accented))
        for name, raw in self.malformed():
            with self.subTest(name):
                self.assertIsNone(answered(raw))
        for line in (b'{"n":NaN}', b'{"n":Infinity}', b'{"n":-Infinity}', b'\xef\xbb\xbf{}', b'{"n":"\xff"}', "{}".encode("utf-16"), "{}",
                     b"", b"\n", b" \n", b" {}\n", b"{} \n", b"{}\r\n", b"{}\n\n", b"[]\n", b"1\n", b'"{}"\n', b"null\n", b"{}{}\n"):
            with self.subTest(line=line), self.assertRaises(ValueError):
                provider_home._record_of(line)
        self.assertEqual(provider_home._record_of(b'{"n":-1.5E+3,"m":[true,false,null]}'), {"n": -1500.0, "m": [True, False, None]})

    def test_a_malformed_transcript_present_before_the_decision_is_refused_and_the_attempt_runs_fresh(self):
        """Round 9 (review r8 item 3). The malformed bytes are in the HOME
        BEFORE the decision is made: the decision is fresh, carries no
        digest, and the HOME keeps its bytes untouched."""
        with self.captured():
            control = self.numbered(b"1.5e3")
            self.attempt("ok1", worker="wa-ok", events=[self.turn(SESSION)], transcript=(SESSION, control))
            proved = self.decide(self.control, delivery=self.attempt("ok2", worker="wa-ok", ended=False),
                                               phase="implementation", names=["ok1"], home_root=self.homes)
            self.assertEqual((proved["mode"], proved["transcript_digest"]), ("resume", _digest(control)))
            for index, (name, raw) in enumerate(self.malformed()):
                with self.subTest(name):
                    tag = "m%d" % index
                    source = self.attempt(tag + "1", worker="wa-" + tag, events=[self.turn(SESSION)], transcript=(SESSION, raw))
                    held = provider_home.location(self.homes, source["home_identity"])
                    before = self.seen_under(held)
                    target = self.attempt(tag + "2", worker="wa-" + tag, ended=False)
                    decided = self.decide(self.control, delivery=target, phase="implementation",
                                          names=[tag + "1"], home_root=self.homes)
                    self.assertEqual((decided["mode"], decided["session_id"], decided["transcript_digest"], decided["carry"]),
                                     ("fresh", None, None, False))
                    self.assertTrue(decided["reason"].startswith("transcript unproved: transcript (line "), decided["reason"])
                    self.assertEqual(self.seen_under(held), before, "the HOME was touched")
                    [transcript] = list((held / "home").glob(".claude/projects/*/" + SESSION + ".jsonl"))
                    self.assertEqual(transcript.read_bytes(), raw)

    def test_a_completed_turn_without_an_outcome_is_a_kept_fresh_attempt(self):
        """Job 0AE (live 2026-12-24): a worker whose image predates the
        runtime ran its decided resume as one complete fresh turn and wrote no
        outcome line. Nothing proves a restart: the attempt settles fresh with
        that reason, its results are kept (no abandonment, no rerun), status
        shows the WARNING, and the next attempt may resume the new session.
        One rule for every stage: the phase plays no part."""
        from tools import job_observation
        with self.captured():
            for name, events in (("n", [self.start("turn"), self.turn(OTHER)]),
                                 ("nf", [self.start("turn"), self.turn(OTHER, ok=False)])):
                with self.subTest(name):
                    self.resuming(name, events)
                    settled = session_continuity.settle(self.control, name + "2")
                    self.assertEqual((settled["outcome"], settled["reason"], settled["requested"]),
                                     ("fresh", session_continuity.NO_OUTCOME, SESSION))
                    self.assertNotIn("restart", settled["reason"])
                    self.assertEqual(session_continuity.resume_verdict(self.control, name + "2"), ("keep",))
                    self.assertIsNone(session_continuity.abandon(self.control, name + "2"))
                    self.assertIsNone(session_continuity.abandoned_of(self.control, name + "2"))
                    self.assertEqual(session_continuity.attribution_binding(self.control, name + "2"),
                                     {"outcome": "fresh", "reported": False, "complete": True, "probe": None})
                    label = session_continuity.label_of(self.control, name + "2")
                    self.assertEqual((label["outcome"], label["warning"]), ("fresh", session_continuity.NOT_RESUMED))
                    self.assertTrue(job_observation.provider_session_text(label).startswith(
                        "WARNING: context not resumed: the worker reported no resume outcome; its image may predate"))
            settled = session_continuity.settled_of(self.control, "n2")
            self.assertEqual((settled["session_id"], settled["usage_state"], settled["cost_state"]),
                             (OTHER, "measured", "measured"))
            # Its completed fresh conversation is the next attempt's source.
            following = self.attempt("n3", worker="worker-n", ended=False)
            decided = self.decide(self.control, delivery=following, phase="review", names=["n1", "n2"], home_root=self.homes)
            self.assertTrue(decided["reason"].startswith(session_continuity.TRANSCRIPT_UNPROVED), decided)
            # Review r1: neither an unanswered start nor a probe start answered by a turn line is a
            # fresh turn -- and neither is called a restart.
            for name, events in (("nd", [self.start("turn"), self.turn(OTHER), self.start("repair")]),
                                 ("np", [self.start("probe"), self.turn(OTHER)])):
                self.resuming(name, events)
                self.assertEqual(session_continuity.resume_verdict(self.control, name + "2"),
                                 ("discard", session_continuity.UNREPORTED), name)

    def test_a_resume_that_left_only_its_start_is_labelled_and_its_successor_is_fresh(self):
        """The stopgap (owner ruling on review r4 findings 4 and 5; Job 05T
        builds the reconciliation): a resumed attempt whose ledger ends at its
        start is labelled, and the next attempt is fresh. Design K adds no
        special case for it. Job 0AE: the ledger proves no restart, so the
        label says only what it proves."""
        with self.captured():
            self.resuming("r", [self.start("probe")])       # dispatched; no outcome was ever written
            self.assertEqual(session_continuity.resume_verdict(self.control, "r2"),
                             ("discard", "the worker reported no resume outcome"))
            self.assertEqual(session_continuity.label_of(self.control, "r2")["outcome"], "discarded")
            following = self.attempt("r3", worker="worker-r", ended=False)
            decided = self.decide(self.control, delivery=following, phase="implementation",
                                                names=["r1", "r2"], home_root=self.homes)
            self.assertEqual((decided["mode"], decided["reason"]), ("fresh", "resume discarded: the worker reported no resume outcome"))
            # A LIVE resume (its runtime not gone) owes nothing yet.
            self.resuming("v", [self.start("probe")])
            self.done.discard("v2")
            self.started.add("v2")
            self.assertIsNone(session_continuity.resume_verdict(self.control, "v2"))
            self.assertIsNone(session_continuity.abandon(self.control, "v2"))
            self.assertIsNone(session_continuity.abandoned_of(self.control, "v2"))

    def test_baton_filters_no_secrets_and_holds_every_identity_to_this_session(self):
        """Owner ruling 2026-12-24 (supersedes the earlier credential-name rule
        and member allowlist): Baton does NOT scan a transcript for secrets -- a
        filter any encoding or field name defeats is a false promise. A
        transcript holds whatever the session saw and is resumed only in the
        HOME of the worker and stage that made it
        (test_a_session_is_never_copied_to_another_worker_or_stage).
        Every member named like a token, key, secret or password, at any
        depth, and every member name this build has never seen, is resumed;
        another conversation at a current-conversation position (provider_home.IDENTITY_POSITIONS)
        is still refused. Every value here is a fake."""
        typed = lambda **value: json.dumps(value).encode() + b"\n"
        meta = typed(type="session_meta", payload={"id": SESSION})
        said = lambda content, **more: typed(type="assistant", sessionId=SESSION, uuid="u",
                                             message={"role": "assistant", "content": content}, **more)
        with self.captured():
            for name, provider, transcript in (
                    ("ci", "claude", LINE + typed(type="attachment", sessionId=OTHER)),
                    ("cj", "claude", LINE + typed(type="summary", sessionId=OTHER, conversation_id=SESSION)),
                    ("xh", "codex", meta + typed(type="session_meta", payload={"id": OTHER}))):
                self.attempt(name + "1", worker="worker-" + name, provider=provider, events=[self.turn(SESSION)],
                             transcript=(SESSION, transcript))
                decided = self.decide(
                    self.control, delivery=self.attempt(name + "2", worker="worker-" + name, provider=provider, ended=False),
                    phase="implementation", names=[name + "1"], home_root=self.homes)
                self.assertEqual((decided["mode"], decided["session_id"]), ("fresh", None), name)
                self.assertTrue(decided["reason"].startswith("transcript unproved: transcript (a record names another session"), decided)
                self.assertIsNone(session_continuity.requested_of(self.control, name + "2"), name)
            # Each of these was refused by the credential rule or the allowlist
            # the owner ruling of 2026-12-24.
            for name, provider, transcript in (
                    ("ca", "claude", LINE + typed(type="user", sessionId=SESSION, uuid="u", token="not-real",
                                                  message={"role": "user", "content": "x"})),
                    ("cc", "claude", LINE + said([{"type": "tool_use", "input": {"env": {"GITHUB_TOKEN": "not-real"}}}])),
                    ("cd", "claude", LINE + typed(type="summary", summary={"deep": [[{"token": {"value": "not-real"}}]]})),
                    ("ce", "claude", LINE + said([], toolUseResult={"auth": "not-real"})),
                    ("cf", "claude", LINE + typed(type="progress", sessionId=SESSION, data={"NPM_TOKEN": ["not-real"]})),
                    ("cg", "claude", LINE + said([{"type": "tool_result", "content": {"aws_secret_access_key": "not-real"}}])),
                    ("ta", "claude", LINE + said([{"type": "tool_use", "input": {"data": [{"AZURE_STORAGE_KEY": "not-real"}]}}])),
                    ("tg", "claude", LINE + typed(type="file-history-snapshot", messageId="m", snapshot={
                        "trackedFileBackups": {"AZURE_STORAGE_KEY": "not-real"}})),
                    ("ti", "claude", LINE + typed(type="api-request-route", provider="x", credential="sk-not-real", sessionId=SESSION)),
                    ("td", "claude", LINE + said([{"type": "text", "text": "x", "futureMember": "harmless"}])),
                    ("xa", "codex", meta + typed(type="turn_context", payload={"env": {"GITHUB_TOKEN": "not-real"}})),
                    ("xc", "codex", meta + typed(type="event_msg", payload={"ssh_key": "not-real"})),
                    ("xd", "codex", meta + typed(type="event_msg", payload={"a": {"db.password": "not-real"}})),
                    ("xf", "codex", meta + typed(type="response_item", payload={"tools": [{"parameters": {"properties": {
                        "max_tokens": "not-real"}}}]})),
                    ("xe", "codex", meta + typed(type="event_msg", payload={"futureMember": "harmless"})),
                    # Owner ruling 2026-12-24 (refused until then): a member named like a conversation id BELOW the
                    # conversation-identity positions -- an attachment's, a summary's, a tool schema's property.
                    ("ck", "claude", LINE + typed(type="attachment", sessionId=SESSION, attachment={"threadId": OTHER})),
                    ("cl", "claude", LINE + typed(type="summary", summary={"conversation_id": OTHER})),
                    ("xi", "codex", meta + typed(type="response_item", payload={"tools": [{"parameters": {"properties": {
                        "thread_id": {}}}}]})),
                    # Claude's one conversation-identity position is the record-level `sessionId`: another member
                    # named like a conversation id beside it is content.
                    ("cm", "claude", LINE + typed(type="attachment", sessionId=SESSION, threadId=OTHER)),
                    ("cn", "claude", LINE + typed(type="summary", conversation_id=OTHER)),
                    # Only a STRING id names a conversation: a non-string session_meta id refuses nothing.
                    ("xj", "codex", meta + typed(type="session_meta", payload={"id": 7}))):
                self.attempt(name + "1", worker="worker-" + name, provider=provider, events=[self.turn(SESSION)],
                             transcript=(SESSION, transcript))
                decided = self.decide(
                    self.control, delivery=self.attempt(name + "2", worker="worker-" + name, provider=provider, ended=False),
                    phase="implementation", names=[name + "1"], home_root=self.homes)
                self.assertEqual((decided["mode"], decided["transcript_digest"]), ("resume", _digest(transcript)), name)
        self.assertEqual(provider_home._record_refusal({"type": "x"}, "another-provider", SESSION), "a transcript of an unknown provider")

    def test_the_member_and_nesting_bounds_are_exact(self):
        """Owner ruling 2026-12-24: TRANSCRIPT_MEMBERS counts every
        object member and every array item of a record exactly once --
        containers are not members. A record of exactly the bound is valid
        and one more member is not, however the members are arranged; the
        nesting bound likewise."""
        bound, refuse = provider_home.TRANSCRIPT_MEMBERS, provider_home._record_refusal
        over = "a record holds more members than the bounds"
        for width in (bound, bound + 1):
            # `type` and `m` are two members; the rest are m's.
            for shaped in ({"type": "x", "m": dict.fromkeys(map(str, range(width - 2)), 0)},
                           {"type": "x", "m": [0] * (width - 2)},
                           {"type": "x", "m": [{} for _ in range(width - 2)]},
                           {"type": "x", "m": [{"k": 0} for _ in range((width - 2) // 2)] + [0] * ((width - 2) % 2)}):
                with self.subTest(over=width - bound, shape=json.dumps(shaped["m"][:1] if type(shaped["m"]) is list else "object")):
                    self.assertEqual(refuse(shaped, "claude", SESSION), None if width == bound else over)
        deep = {"type": "x"}
        for _ in range(provider_home.TRANSCRIPT_NESTING):
            deep = {"d": deep}
        self.assertIsNone(refuse(deep, "claude", SESSION))
        self.assertEqual(refuse({"d": deep}, "claude", SESSION), "a record nested beyond the bounds")

    # Owner ruling 2026-12-24: the shape of a real Codex `world_state` record (sanitized: every value but the
    # structure replaced), whose `command_sessions` name INTEGER shell sessions under `session_id`. They are no
    # conversation: a rollout holding it resumes.
    WORLD_STATE = {"timestamp": "xxxxxxxxxxxx", "ordinal": 0, "type": "world_state", "payload": {"full": False, "state": {
        "command_sessions": {"sessions": {"1": {"session_id": 1, "command": "xxxxxxxxxxxx", "status": "running"},
                                          "2": {"session_id": 2, "command": "xxxxxxxxxxxx", "status": "exited"}}}}}}

    def test_captured_real_transcripts_resume_in_place(self):
        """Owner ruling 2026-12-24: the proof reads provider output, so it is
        tested against captured REAL output (tests/fixtures/transcripts,
        sanitized by its `sanitize.py`), used exactly as supplied. Each
        provider's real transcript is resumed on the same worker; the same
        file with one record naming another session at a conversation-identity
        position is refused, and status shows that refusal as a WARNING naming
        the failed check. Round 3: the same file with a credential-named member
        injected is resumed -- Baton filters no secrets. A Codex `world_state`
        record's integer command session ids are no conversation and resume;
        a string foreign conversation id at a conversation position refuses."""
        real = {"claude": (CLAUDE_REAL, (TRANSCRIPTS / (CLAUDE_REAL + ".jsonl")).read_bytes()),
                "codex": (CODEX_REAL, (TRANSCRIPTS / ("rollout-2026-12-24T00-00-00-" + CODEX_REAL + ".jsonl")).read_bytes())}
        view = __import__("tools.job_observation", fromlist=["x"])
        world = (json.dumps(self.WORLD_STATE, separators=(",", ":")) + "\n").encode()
        with self.captured():
            for provider, (session, raw) in real.items():
                tag = provider[:2]
                lines = raw.splitlines(keepends=True)
                injected = json.loads(lines[-1])
                injected["GITHUB_TOKEN"] = "not-real"
                secret = b"".join(lines[:-1]) + json.dumps(injected).encode() + b"\n"
                accepted = [("s", raw), ("cr", secret)]
                if provider == "codex":
                    accepted.append(("ws", raw + world))
                for kind, body in accepted:
                    with self.subTest(provider, kind=kind):
                        name = tag + kind
                        self.attempt(name + "1", worker="wa-" + name, provider=provider, events=[self.turn(session)],
                                     transcript=(session, body))
                        decided = self.decide(self.control, delivery=self.attempt(name + "2", worker="wa-" + name, provider=provider,
                                                                                  ended=False),
                                              phase="implementation", names=[name + "1"], home_root=self.homes)
                        self.assertEqual((decided["mode"], decided["session_id"], decided["transcript_digest"], decided["carry"]),
                                         ("resume", session, _digest(body), False))
                # The last record holding the session at a current-conversation position: it names another.
                at = max(index for index, line in enumerate(lines)
                         if session in provider_home._identities(json.loads(line), provider))
                other = lines[:at] + [lines[at].replace(session.encode(), OTHER.encode())] + lines[at + 1:]
                refused = [("ot", b"".join(other), "a record names another session at line " + str(at + 1))]
                if provider == "codex":
                    # A forked rollout naming its parent, and a world_state naming other threads, still resume.
                    forked = raw + (json.dumps(dict(self.WORLD_STATE, payload=dict(
                        self.WORLD_STATE["payload"], thread_id=OTHER, forked_from_id=OTHER))) + "\n").encode()
                    self.attempt(tag + "fk1", worker="wa-" + tag + "fk", provider=provider, events=[self.turn(session)],
                                 transcript=(session, forked))
                    decided = self.decide(self.control, delivery=self.attempt(tag + "fk2", worker="wa-" + tag + "fk",
                                                                              provider=provider, ended=False),
                                          phase="implementation", names=[tag + "fk1"], home_root=self.homes)
                    self.assertEqual((decided["mode"], decided["transcript_digest"]), ("resume", _digest(forked)))
                    foreign = {"timestamp": "x", "type": "session_meta", "payload": {"id": OTHER}}
                    refused.append(("wf", raw + (json.dumps(foreign) + "\n").encode(),
                                    "a record names another session at line " + str(len(lines) + 1)))
                for kind, broken, why in refused:
                    with self.subTest(provider, kind=kind):
                        name = tag + kind
                        self.attempt(name + "1", worker="wa-" + name, provider=provider, events=[self.turn(session)],
                                     transcript=(session, broken))
                        decided = self.decide(
                            self.control, delivery=self.attempt(name + "2", worker="wa-" + name, provider=provider, ended=False),
                            phase="implementation", names=[name + "1"], home_root=self.homes)
                        self.assertEqual((decided["mode"], decided["transcript_digest"]), ("fresh", None))
                        self.assertEqual(decided["reason"], "transcript unproved: transcript (" + why + ")")
                        label = session_continuity.label_of(self.control, name + "2")
                        self.assertEqual(label["warning"], "context not resumed")
                        self.assertEqual(view.provider_session_text(label).split("; ")[0],
                                         "WARNING: context not resumed: transcript unproved: transcript (" + why + ")")
            # A routine fresh start is no warning.
            self.decide(self.control, delivery=self.attempt("rf1b", worker="wa-rf", ended=False),
                                      phase="implementation", names=[], home_root=self.homes)
            routine = session_continuity.label_of(self.control, "rf1b")
            self.assertNotIn("warning", routine)
            self.assertTrue(view.provider_session_text(routine).startswith("context fresh (first attempt)"))
        self.assertIsNone(provider_home._record_refusal(self.WORLD_STATE, "codex", CODEX_REAL))

    def test_a_session_is_never_copied_to_another_worker_or_stage(self):
        """Owner ruling 2026-12-24: a session belongs to one worker in one
        stage of a Job. When the stage's previous attempt ran on another
        worker (a reassignment, a tier nomination) the attempt starts fresh
        with the reason, before either HOME is opened, and nothing is placed
        in its HOME -- whatever the account."""
        raw = (TRANSCRIPTS / (CLAUDE_REAL + ".jsonl")).read_bytes()
        view = __import__("tools.job_observation", fromlist=["x"])
        with self.captured():
            for phase in ("implementation", "review"):
                with self.subTest(phase):
                    name = phase[:3]
                    self.attempt(name + "1", worker="wa-" + name, phase=phase, events=[self.turn(CLAUDE_REAL)],
                                 transcript=(CLAUDE_REAL, raw))
                    target = self.attempt(name + "2", worker="wb-" + name, phase=phase, ended=False)
                    opened, honest = [], provider_home._transcript_digest
                    with mock.patch.object(provider_home, "_transcript_digest",
                                           side_effect=lambda *a, **k: opened.append(1) or honest(*a, **k)):
                        decided = self.decide(self.control, delivery=target, phase=phase, names=[name + "1"],
                                              home_root=self.homes)
                    self.assertEqual((decided["mode"], decided["carry"], decided["reason"]),
                                     ("fresh", False, "worker changed (wa-" + name + " to wb-" + name + ")"))
                    self.assertEqual(opened, [], "no HOME is opened for another worker's session")
                    session_continuity.acquire_home(self.control, target, home_root=self.homes, previous_runtime=self.ceased)
                    place = provider_home.location(self.homes, target["home_identity"])
                    self.assertEqual(list((place / "home").rglob("*.jsonl")), [], "nothing was copied")
                    label = session_continuity.label_of(self.control, name + "2")
                    self.assertNotIn("warning", label)
                    self.assertTrue(view.provider_session_text(label).startswith(
                        "context fresh (worker changed (wa-" + name + " to wb-" + name + "))"), label)

    def test_an_attempt_whose_failed_resume_nothing_undoes_is_never_offered_one(self):
        """Owner ruling 2026-12-24: a MANUAL operation's stage takes the one decision path, with no
        special case. An attempt that holds neither a line writer nor a review attachment
        has no restore and no attachment ending to undo a failed resume, so it starts fresh and says why."""
        self.assertEqual(session_continuity.unrestorable(self.control, "m1", 1), session_continuity.UNDOABLE)
        self.assertFalse(session_continuity.reads_only(self.control, "m1", 1))

    def test_every_stage_resumes_only_its_own_session(self):
        """Owner ruling 2026-12-24: every stage is sticky, a review exactly
        like a producer. A review's round 2 on the same worker resumes its own
        session; the implementation and the review of one Job, on two workers,
        keep separate sessions; one worker serving design and implementation
        keeps two separate sessions, each stage resuming only its own."""
        design_session, code_session, review_session = SESSION, OTHER, "77777777-2222-4333-8444-555555555555"
        with self.captured():
            # One worker, two stages: design and implementation share the worker's HOME, never a session.
            self.attempt("d1", worker="worker-dual", phase="design", events=[self.turn(design_session)],
                         transcript=(design_session, claude_record(design_session)))
            target = self.attempt("d2", worker="worker-dual", phase="design", ended=False)
            design = self.decide(self.control, delivery=target, phase="design", names=["d1"], home_root=self.homes)
            self.assertEqual((design["mode"], design["session_id"], design["from_attempt"]), ("resume", design_session, "d1"))
            self.ended(target, [self.outcome("resumed", design_session), self.start("probe"),
                                self.turn(design_session, kind="probe")])
            # The implementation's first attempt is FRESH although its worker's HOME holds the design's session.
            target = self.attempt("i1", worker="worker-dual", ended=False)
            first = self.decide(self.control, delivery=target, phase="implementation", names=[], home_root=self.homes)
            self.assertEqual((first["mode"], first["reason"]), ("fresh", "first attempt"))
            self.ended(target, [self.outcome("fresh", reason="first attempt"), self.turn(code_session)])
            home = provider_home.location(self.homes, target["home_identity"]) / "home/.claude/projects/-output"
            (home / (code_session + ".jsonl")).write_bytes(claude_record(code_session))
            code = self.decide(self.control, delivery=self.attempt("i2", worker="worker-dual", ended=False),
                               phase="implementation", names=["i1"], home_root=self.homes)
            self.assertEqual((code["mode"], code["session_id"], code["from_attempt"]), ("resume", code_session, "i1"))
            self.assertEqual(sorted(one.name for one in home.iterdir()), sorted([design_session + ".jsonl", code_session + ".jsonl"]))
            # The review of the same Job, on its own worker: its own session, never the implementation's.
            self.attempt("r1", worker="worker-review", phase="review", events=[self.turn(review_session)],
                         transcript=(review_session, claude_record(review_session)))
            review = self.decide(self.control, delivery=self.attempt("r2", worker="worker-review", phase="review", ended=False),
                                 phase="review", names=["r1"], home_root=self.homes)
            self.assertEqual((review["mode"], review["session_id"], review["from_attempt"], review["carry"]),
                             ("resume", review_session, "r1", False))
            # A review whose bound worker changed starts fresh, with the reason.
            moved = self.decide(self.control, delivery=self.attempt("r3", worker="worker-other", phase="review", ended=False),
                                phase="review", names=["r1", "r2"], home_root=self.homes)
            self.assertEqual((moved["mode"], moved["reason"]), ("fresh", "worker changed (worker-review to worker-other)"))
            self.assertEqual({one: session_continuity.label_of(self.control, one)["phase"] for one in ("i2", "d2", "r2")},
                             {"i2": "implementation", "d2": "design", "r2": "review"})

    def ended(self, delivery, events):
        """An attempt decided above takes its HOME, runs with ledger `events` and ends."""
        self.hold(delivery)
        self.ledger(delivery["attempt_id"], events)
        self.done.add(delivery["attempt_id"])

    def test_settled_records_say_what_the_ledger_proves(self):
        probe = lambda session=SESSION, **more: self.turn(session, kind="probe", **more)
        with self.captured():
            target = self.resuming("s", [])
            self.done.discard("s2")
            self.assertEqual(session_continuity.label_of(self.control, "s2")["outcome"], "requested")
            self.assertIsNone(session_continuity.settle(self.control, "s2"), "a running attempt does not settle")
            # A resumed turn that reported its session but whose worker
            # settled no outcome is never displayed as resumed -- nor as a
            # restart, which nothing proves (Job 0AE).
            self.ledger("s2", [self.start("probe"), probe()])
            self.done.add("s2")
            settled = session_continuity.settle(self.control, "s2")
            self.assertEqual((settled["outcome"], settled["reason"], settled["session_id"]),
                             ("discarded", session_continuity.UNREPORTED, None))
            self.assertEqual((settled["usage_state"], settled["cost_state"], settled["elapsed_state"]),
                             ("incomplete", "incomplete", "incomplete"))
            self.assertEqual(session_continuity.resume_verdict(self.control, "s2"),
                             ("discard", session_continuity.UNREPORTED))
            # A proved resume.
            self.resuming("r", [self.start("probe"), probe(), self.outcome("resumed", SESSION)])
            settled = session_continuity.settle(self.control, "r2")
            self.assertEqual((settled["outcome"], settled["session_id"], settled["cost_microusd"], settled["cost_state"]),
                             ("resumed", SESSION, 250000, "measured"))
            self.assertEqual(session_continuity.resume_verdict(self.control, "r2"), ("keep",))
            self.assertEqual(session_continuity.attribution_binding(self.control, "r2")["outcome"], "resumed")
            # A claim of resumed without a completed turn in the requested
            # session is not one.
            self.resuming("t", [self.start("probe"), probe(OTHER), self.outcome("resumed", SESSION)])
            settled = session_continuity.settle(self.control, "t2")
            self.assertEqual((settled["outcome"], settled["reason"]),
                             ("discarded", "resume claimed without a completed turn returning the requested session"))
            # Review r3 F7: the repair of a resumed turn is part of it, and
            # must itself have succeeded in the requested session.
            for name, repair in (("ra", self.turn(SESSION, kind="repair", ok=False)), ("rb", self.turn(OTHER, kind="repair"))):
                self.resuming(name, [self.start("probe"), probe(), self.start("repair"), repair,
                                     self.outcome("resumed", SESSION)])
                self.assertEqual(session_continuity.settle(self.control, name + "2")["outcome"], "discarded", name)
                self.assertEqual(session_continuity.resume_verdict(self.control, name + "2")[0], "discard")
            self.resuming("rc", [self.start("probe"), probe(), self.start("repair"), self.turn(SESSION, kind="repair"),
                                 self.outcome("resumed", SESSION)])
            settled = session_continuity.settle(self.control, "rc2")
            self.assertEqual((settled["outcome"], settled["cost_microusd"]), ("resumed", 500000))
            # The worker's own discard, with its reason; an unpriced failed
            # resume has no price at all.
            self.resuming("w", [self.start("probe"), probe(ok=False, cost=None),
                                self.outcome("discarded", SESSION, "the resume ended without a complete successful result "
                                                                   "in the requested session")])
            settled = session_continuity.settle(self.control, "w2")
            self.assertEqual((settled["outcome"], settled["cost_microusd"], settled["cost_state"], settled["session_id"]),
                             ("discarded", None, "unavailable", None))
            self.assertEqual(session_continuity.resume_verdict(self.control, "w2"),
                             ("discard", "the resume ended without a complete successful result in the requested session"))
            # No resume was dispatched (the HOME did not hold the decided
            # transcript): the fresh vector ran on the line like any
            # attempt's, and the line is kept as it left it.
            self.resuming("x", [self.outcome("fresh", SESSION, "transcript is not the recorded bytes"),
                                self.start("turn"), self.turn(OTHER)])
            settled = session_continuity.settle(self.control, "x2")
            self.assertEqual((settled["outcome"], settled["reason"], settled["session_id"]),
                             ("fresh", "transcript is not the recorded bytes", OTHER))
            self.assertEqual(session_continuity.resume_verdict(self.control, "x2"), ("keep",))
            # Owner ruling 2026-12-24: a resume was decided and the worker's own
            # check ran it fresh -- a WARNING, never a routine fresh start.
            label = session_continuity.label_of(self.control, "x2")
            self.assertEqual(label["warning"], "context not resumed")
            self.assertTrue(__import__("tools.job_observation", fromlist=["x"]).provider_session_text(label).startswith(
                "WARNING: context not resumed: transcript is not the recorded bytes"))
            # ...but never when a resume WAS dispatched beside that claim.
            self.resuming("xa", [self.outcome("fresh", SESSION, "transcript is not the recorded bytes"),
                                 self.start("probe"), probe()])
            self.assertEqual(session_continuity.settle(self.control, "xa2")["outcome"], "discarded")
            # A fresh attempt's session is the last successful invocation's,
            # a response repair included; Codex has no price.
            self.attempt("u1", provider="codex", events=[
                self.outcome("fresh", None, "first attempt"), self.start("turn"),
                self.turn(None, cost=None, usage={"input_tokens": 5}), self.start("repair"),
                self.turn(OTHER, kind="repair", cost=None, usage={"input_tokens": 7, "output_tokens": 1})])
            settled = session_continuity.settle(self.control, "u1")
            self.assertEqual((settled["usage"], settled["cost_microusd"], settled["elapsed_ms"], settled["session_id"]),
                             ({"input_tokens": 12, "output_tokens": 1}, None, 122000, OTHER))
            self.assertEqual((settled["cost_state"], settled["usage_state"]), ("unavailable", "measured"))
            # Owner ruling 2026-12-24: no stage is fresh by its phase. A review with no resume decision (one composed
            # before this build) says so, exactly as any stage's attempt does.
            self.attempt("v1", phase="review", events=[self.turn(OTHER)])
            self.assertEqual(session_continuity.settle(self.control, "v1")["reason"],
                             "no resume decision (started before Job 05K or under a provider context)")
            # Exact replay: the record is written once.
            self.assertEqual(session_continuity.settle(self.control, "v1"), session_continuity.settled_of(self.control, "v1"))

    def test_a_started_invocation_that_never_reported_is_unmeasured(self):
        """Review r3 F8. Every invocation's start is persisted before it is
        dispatched. A start no invocation line answers (the process died in
        it) makes every total incomplete, with the known subtotal kept."""
        with self.captured():
            self.attempt("g1", worker="worker-g1", events=[
                self.outcome("fresh", None, "first attempt"), self.start("turn"), self.turn(OTHER)])
            whole = session_continuity.settle(self.control, "g1")
            self.assertEqual((whole["cost_microusd"], whole["cost_state"], whole["usage_state"], whole["elapsed_state"]),
                             (250000, "measured", "measured", "measured"))
            self.attempt("g2", worker="worker-g2", events=[
                self.outcome("fresh", None, "first attempt"), self.start("turn"), self.turn(OTHER), self.start("repair")])
            torn = session_continuity.settle(self.control, "g2")
            self.assertEqual((torn["cost_microusd"], torn["usage"]), (250000, {"input_tokens": 10, "output_tokens": 2}))
            self.assertEqual((torn["cost_state"], torn["usage_state"], torn["elapsed_state"]),
                             ("incomplete", "incomplete", "incomplete"))
            # A fresh-only attempt that died in its one turn measured nothing.
            self.attempt("g3", worker="worker-g3", events=[self.outcome("fresh", None, "first attempt"), self.start("turn")])
            none = session_continuity.settle(self.control, "g3")
            self.assertEqual((none["cost_microusd"], none["cost_state"], none["usage_state"]),
                             (None, "incomplete", "incomplete"))
            # A resumed turn that died: discarded, and unmeasured.
            self.resuming("g4", [self.start("probe")])
            died = session_continuity.settle(self.control, "g42")
            self.assertEqual((died["outcome"], died["cost_state"], died["usage_state"]),
                             ("discarded", "incomplete", "incomplete"))
            text = __import__("tools.job_observation", fromlist=["x"]).provider_session_text(
                session_continuity.label_of(self.control, "g2"))
            self.assertIn("at least $0.25 (incomplete)", text)

    def test_the_manager_abandons_only_a_resume_its_ledger_does_not_prove(self):
        """Design K: THE MANAGER-MADE ABANDONMENT RECORD. It is journalled
        once, from the settled ledger alone, for a resume that was dispatched
        and is not proved -- and for nothing else. Its `declaration` is the
        reason the abandoned ending is then declared with."""
        from baton_v12.contracts import digest
        with self.captured():
            probe = self.turn(SESSION, kind="probe")
            self.resuming("h", [self.start("probe"), dict(probe, ok=False, status=1),
                                self.outcome("discarded", SESSION, "the provider refused")])
            record = session_continuity.abandon(self.control, "h2")
            self.assertEqual(record, {
                "schema": session_continuity.ABANDON_SCHEMA, "attempt_id": "h2", "requested": SESSION,
                "reason": "the provider refused", "declaration": "resume discarded: the provider refused",
                "session_record_digest": digest(session_continuity.settled_of(self.control, "h2"))})
            self.assertEqual(set(record), set(session_continuity.ABANDON_MEMBERS))
            self.assertEqual(session_continuity.abandon(self.control, "h2"), record, "a replay answers the first record")
            self.assertEqual(session_continuity.abandoned_of(self.control, "h2"), record)
            self.assertEqual(session_continuity.resume_verdict(self.control, "h2"), ("discard", "the provider refused"))
            # A resume the ledger proves is never abandoned by this manager.
            self.resuming("i", [self.start("probe"), probe, self.outcome("resumed", SESSION)])
            self.assertEqual(session_continuity.resume_verdict(self.control, "i2"), ("keep",))
            self.assertIsNone(session_continuity.abandon(self.control, "i2"))
            self.assertIsNone(session_continuity.abandoned_of(self.control, "i2"))
            # Nor is a turn that dispatched no resume, or an attempt decided
            # fresh: both are ordinary attempts.
            self.resuming("j", [self.outcome("fresh", SESSION, "transcript is not the recorded bytes"),
                                self.start("turn"), self.turn(OTHER)])
            self.assertEqual(session_continuity.resume_verdict(self.control, "j2"), ("keep",))
            self.assertIsNone(session_continuity.abandon(self.control, "j2"))
            self.attempt("k9", worker="worker-k9", events=[self.turn(OTHER)])
            self.assertIsNone(session_continuity.resume_verdict(self.control, "k9"))
            self.assertIsNone(session_continuity.abandon(self.control, "k9"))
            # A record that is not this manager's whole document refuses.
            session_continuity._write(self.control, session_continuity.ABANDON_KIND, "zz", dict(
                record, attempt_id="zz", declaration="something else"))
            with self.assertRaises(ContractRefusal):
                session_continuity.abandoned_of(self.control, "zz")
        # The host's attribution has no resume outcome of its own: a resumed
        # attempt it rejects is held exactly as any attempt is.
        self.assertFalse(hasattr(model_attribution, "RESUME_DISCARDED"))
        self.assertIsNotNone(model_attribution.held({"outcome": "held", "cause": "model-attribution-missing",
                                                     "attempt_id": "a", "result_id": "r", "manifest_digest": "m"}))


class WorkerTurn(TestCase):
    """The adapter's side of a resumed attempt, through its own code on a real
    log room: ONE vector per attempt, the resume judged whole before it
    counts, every start persisted before its dispatch, and a restarted worker
    process never dispatching a second turn."""

    def setUp(self):
        import claude_agent
        self.ca = claude_agent
        temp = tempfile.TemporaryDirectory(dir=disk_backed_root())
        self.addCleanup(temp.cleanup)
        self.room = Path(temp.name, "room")
        self.room.mkdir(mode=0o750)
        self.transcript = "sha256:" + "a" * 64
        for patch in (mock.patch.dict(os.environ, {claude_agent.ROOM_VARIABLE: str(self.room)}),
                      mock.patch.object(claude_agent, "_transcript_digest_at", side_effect=lambda *unused: self.transcript)):
            patch.start()
            self.addCleanup(patch.stop)
        self.document = {"schema": claude_agent.RESUME_SCHEMA, "attempt_id": "a-1", "mode": "resume",
                         "session_id": SESSION, "from_attempt": "a-0", "from_worker": "w", "carry": False,
                         "transcript_digest": "sha256:" + "a" * 64, "reason": None}

    def agent(self):
        """One worker process of attempt a-1."""
        agent = self.ca.ClaudeAgent()
        agent._seen = {"role": "implementation", "job_execution": {"attempt_id": "a-1"}}
        agent._resume_planned, agent._session_lines, agent._resume_turn = False, 0, None
        agent._resume_document = lambda: self.document
        agent._retained_home = lambda: "/run/baton/provider-home"
        return agent

    def plan(self, agent):
        return agent._resume_plan(None, None, "/output", ("proposal",))

    def events(self):
        place = self.room / "provider.session.log"
        return [json.loads(line) for line in place.read_text().splitlines()] if place.exists() else []

    def judged(self, turn, answer=None, failure=None):
        """`_provider` over a provider turn that set `_resume_turn` to `turn`
        and answered `answer` (or died with `failure`)."""
        agent = self.agent()

        def inner(*unused, **ignored):
            agent._resume_turn = turn
            if failure is not None:
                raise failure
            return answer
        agent._provider_turn = inner
        before = len(self.events())
        try:
            return agent._provider("task", "/output", "/scratch", {}), self.events()[before:]
        except BaseException as raised:
            return raised, self.events()[before:]

    GOOD = {"ok": True, "status": 0, "seconds_bound": 600,
            "attribution": {"schema": attribution.SCHEMA, "outcome": "matched"}}

    def test_one_resume_decision_per_attempt_and_only_over_the_decided_transcript(self):
        first = self.agent()
        self.assertEqual(self.plan(first), {"requested": SESSION, "probe": True, "member": True, "reason": None})
        self.assertIsNone(self.plan(first), "a later turn of the same process is not a second resume")
        # The HOME does not hold exactly the decided bytes: no resume vector.
        self.transcript = "sha256:" + "b" * 64
        plan = self.plan(self.agent())
        self.assertEqual((plan["probe"], plan["member"], plan["reason"]), (False, True, "transcript is not the recorded bytes"))
        self.transcript = None
        self.assertEqual(self.plan(self.agent())["reason"], "transcript missing or not the recorded bytes")
        # Owner ruling 2026-12-24: every stage resumes -- a review and a supervised (required-check) review turn
        # plan exactly as a producer does; only a turn with no outcome contract has no resume decision.
        self.transcript = "sha256:" + "a" * 64
        for role, outcomes, supervised in (("review", ("review",), None), ("review", ("review",), {"ledger": "x"}),
                                           ("research", ("research",), None)):
            agent = self.agent()
            agent._seen["role"] = role
            self.assertEqual(agent._resume_plan(None, supervised, "/output", outcomes),
                             {"requested": SESSION, "probe": True, "member": True, "reason": None}, role)
        agent = self.agent()
        self.assertIsNone(agent._resume_plan(None, None, "/output", None))
        self.document = dict(self.document, mode="fresh", session_id=None, transcript_digest=None, reason="first attempt")
        self.assertEqual(self.plan(self.agent()), {"requested": None, "probe": False, "member": False, "reason": "first attempt"})
        self.document = "unreadable"
        self.assertEqual(self.plan(self.agent())["reason"], "resume document unreadable")
        self.assertEqual(self.events(), [], "planning writes nothing")

    def test_a_resumed_turn_counts_only_when_every_part_of_it_is_proved(self):
        turn = lambda **more: dict({"requested": SESSION, "first": True}, **more)
        answer, events = self.judged(turn(), dict(self.GOOD))
        self.assertEqual(answer, self.GOOD)
        self.assertEqual([(one["event"], one["outcome"], one["requested"], one["reason"]) for one in events],
                         [("outcome", "resumed", SESSION, None)])
        answer, events = self.judged(turn(repair=True), dict(self.GOOD))
        self.assertEqual((answer["ok"], events[-1]["outcome"]), (True, "resumed"))
        for name, held, given, reason in (
                ("the resume failed", turn(first=False), dict(self.GOOD),
                 "the resume ended without a complete successful result in the requested session"),
                ("the resume never returned", {"requested": SESSION},
                 {"ok": False, "status": None, "failure_reason": self.ca.PROVIDER_TIMED_OUT,
                  "why": "the provider did not finish within 600s"},
                 "the resume did not complete: the provider did not finish within 600s"),
                # Review r3 F7: the repair and the response are part of it.
                ("its repair failed", turn(repair=False), dict(self.GOOD),
                 "the resumed turn's response repair did not succeed in the requested session"),
                ("its response is invalid", turn(), dict(self.GOOD, response_error="no response"),
                 "the resumed turn did not end in a valid response"),
                ("its turn failed later", turn(), {"ok": False, "status": 0, "failure_reason": self.ca.UNCLASSIFIED,
                                                   "why": "inbox continuation did not complete"},
                 "the resumed turn did not end in a valid response"),
                # Review r3 F9: an attribution that is not accepted discards
                # the resume; it never holds the result.
                ("its attribution mismatched", turn(),
                 dict(self.GOOD, attribution={"schema": attribution.SCHEMA, "outcome": "mismatch"}),
                 "the resumed turn's model attribution is mismatch"),
                ("a restarted worker", {"requested": SESSION, "reason": "interrupted by restart"},
                 {"ok": False, "status": None, "failure_reason": self.ca.UNCLASSIFIED, "why": "already dispatched"},
                 "interrupted by restart")):
            with self.subTest(name):
                agent_answer, events = self.judged(held, given)
                self.assertEqual([(one["event"], one["outcome"], one["requested"], one["reason"]) for one in events],
                                 [("outcome", "discarded", SESSION, reason)])
                # A FAILED turn, with the reason, and nothing it could publish.
                self.assertIs(agent_answer["ok"], False)
                self.assertTrue(agent_answer["why"].startswith("resume discarded: " + reason), agent_answer)
                self.assertNotIn("attribution", agent_answer)
                self.assertNotIn("response_error", agent_answer)
                self.assertTrue(agent_answer["failure_reason"])
        # The worker process dying inside the turn still leaves the outcome.
        raised, events = self.judged({"requested": SESSION}, failure=SystemExit("died"))
        self.assertIsInstance(raised, SystemExit)
        self.assertEqual([(one["outcome"], one["reason"]) for one in events],
                         [("discarded", "the resumed turn did not complete")])
        # A turn with no resume is answered untouched and settles nothing here.
        answer, events = self.judged(None, {"ok": False, "why": "an ordinary failure"})
        self.assertEqual((answer, events), ({"ok": False, "why": "an ordinary failure"}, []))

    def test_a_restarted_worker_never_dispatches_a_second_turn(self):
        """A worker process that dies inside the resume leaves its persisted
        start. The process that replaces it finds the start, dispatches
        NOTHING -- neither the resume again nor a fresh vector over what the
        first one wrote -- and answers the discard."""
        first = self.agent()
        self.assertTrue(self.plan(first)["probe"])
        first._session_event("start", kind="probe")           # what `_provider_turn` persists before the dispatch
        self.assertEqual([(one["event"], one["kind"]) for one in self.events()], [("start", "probe")])
        second = self.agent()
        self.assertTrue(second._session_started())
        plan = self.plan(second)
        self.assertEqual((plan["probe"], plan["reason"]), (False, "interrupted by restart"))
        self.assertEqual(second._resume_turn, {"requested": SESSION,
                                               "reason": "interrupted by restart"})
        answer = second._resume_interrupted(plan, {"seconds_bound": 600})
        self.assertEqual((answer["ok"], answer["status"], answer["seconds_bound"]), (False, None, 600))
        self.assertIn("already dispatched by an earlier worker process", answer["why"])
        # ...and `_provider` turns that into the discard, dispatching nothing.
        third = self.agent()
        third._ran_provider = lambda *unused, **ignored: self.fail("a second turn was dispatched")
        third._provider_turn = lambda *unused, **ignored: third._resume_interrupted(self.plan(third), {"seconds_bound": 600})
        judged = third._provider("task", "/output", "/scratch", {})
        self.assertIs(judged["ok"], False)
        self.assertTrue(judged["why"].startswith("resume discarded: interrupted by restart"), judged)
        self.assertEqual([(one["event"], one.get("outcome")) for one in self.events()],
                         [("start", None), ("outcome", "discarded")])
        # A resume that is dispatched, or was never decided, is not interrupted.
        self.assertIsNone(first._resume_interrupted({"probe": True}, {}))
        self.assertIsNone(self.agent()._resume_interrupted(None, {}))
        # The same process's own later events never read as a restart.
        third = self.agent()
        third._session_lines = 1
        self.assertTrue(self.plan(third)["probe"])

    def test_the_in_tree_aside_is_gone(self):
        """Owner ruling 2026-12-16: no in-tree backup, no marker inside a
        provider-writable mount, no Git exclude, no in-container fallback."""
        import worker_response
        for name in ("RESUME_ADMITTED", "_resume_hold", "_resume_recover", "_resume_return", "_resume_discard",
                     "_resume_copy", "_resume_clone", "_resume_drop", "_ResumeUnavailable", "_line_kept", "_copy_kept"):
            self.assertFalse(hasattr(self.ca, name), name)
        for name in ("_resumed", "_dispatch_fresh", "_resume_roots", "_resume_recover", "_resume_attribution",
                     "_retained_stdout"):
            self.assertFalse(hasattr(self.ca.ClaudeAgent, name), name)
        for name in ("resume_state", "reserve_resume", "RESUME_HELD", "RESUME_STATES", "RESUME_MARKERS"):
            self.assertFalse(hasattr(worker_response, name), name)
        source = Path(self.ca.__file__).read_text()
        for word in (".baton-resume-admitted", "fresh_argv", "probe_bytes"):
            self.assertNotIn(word, source)


class StatusWords(TestCase):
    def test_every_attempt_is_labelled_with_its_measured_cost(self):
        from tools import job_observation as view
        resumed = {"attempt_id": "a2", "outcome": "resumed", "session_id": SESSION, "requested": SESSION,
                   "carried_from": "worker-a", "cost_microusd": 1250000, "cost_state": "measured",
                   "elapsed_ms": 125000, "elapsed_state": "measured", "turns": 12,
                   "usage": {"input_tokens": 100, "cache_read_input_tokens": 9000}, "usage_state": "measured"}
        self.assertEqual(view.provider_session_text(resumed),
                         "context resumed session 11111111-222 (carried from worker worker-a); $1.25; 2m 5s; 12 turns; "
                         "tokens in 100, cache read 9,000")
        partial = {"outcome": "fresh", "reason": "resume discarded: the provider refused",
                   "cost_microusd": 10, "cost_state": "incomplete", "elapsed_ms": None, "elapsed_state": "unavailable",
                   "usage": {}, "usage_state": "incomplete"}
        self.assertEqual(view.provider_session_text(partial),
                         "context fresh (resume discarded: the provider refused); at least $0.00 (incomplete); "
                         "time unavailable; tokens incomplete")
        discarded = {"attempt_id": "a3", "outcome": "discarded", "reason": "the provider refused", "requested": SESSION,
                     "session_id": None, "cost_microusd": 500000, "cost_state": "measured", "elapsed_ms": 61000,
                     "elapsed_state": "measured", "turns": 1, "usage": {"input_tokens": 3}, "usage_state": "measured"}
        self.assertEqual(view.provider_session_text(discarded),
                         "resume discarded: the provider refused (session 11111111-222); $0.50; 1m 1s; 1 turns; "
                         "tokens in 3")
        self.assertEqual(view.provider_session_text({"outcome": "requested", "requested": SESSION}),
                         "context resume requested (session 11111111-222)")
        self.assertIsNone(view.provider_session_text(None))
        # TWO ROWS: the discarded resume and its fresh successor are separate
        # attempts, each with its own label.
        successor = dict(partial, attempt_id="a4")
        stage = {"attempt_id": "a4", "episode": 4,
                 "provider_sessions": [resumed, dict(partial, attempt_id="a1", reason="first attempt"), discarded, successor],
                 "episodes": [{"episode": 1, "attempt_id": "a1"}, {"episode": 2, "attempt_id": "a2"},
                              {"episode": 3, "attempt_id": "a3", "ended_state": "resume-discarded"},
                              {"episode": 4, "attempt_id": "a4"}]}
        attempts = view._attempts(stage, {})["attempts"]
        self.assertEqual(len(attempts), 4)
        self.assertEqual(attempts[1].get("context"), view.provider_session_text(resumed))
        self.assertTrue(attempts[0]["context"].startswith("context fresh (first attempt)"))
        self.assertTrue(attempts[2]["context"].startswith("resume discarded: the provider refused"))
        self.assertEqual(attempts[2]["ending"], "resume-discarded")
        self.assertTrue(attempts[3]["context"].startswith("context fresh (resume discarded: the provider refused)"))
        self.assertEqual(view._live_session_text(stage), view.provider_session_text(successor))
