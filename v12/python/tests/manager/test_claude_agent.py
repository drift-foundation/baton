"""W39357 — the real Claude adapter, proved without a provider or a secret.

`work/records/2026/08/finding-v12-first-useful-dogfood-task/findings/
finding-real-claude-adapter-image/`.

WHY THERE IS NO LIVE PROVIDER HERE, and it is the acceptance's own decision
rather than a shortcut: the first live provider invocation needs the operator's
exact credential grant and an approved network posture, and it belongs to
W39364. What this file owns is everything a live run could not establish
deterministically anyway — the composed argv, the composed environment, the
credential boundary, the source copy, the write boundary, and the four ways a
turn fails to produce a candidate.

THE PROVIDER IS INJECTED, NOT MOCKED-OVER. `ClaudeAgent(run=...)` takes the
process-running capability, exactly as the manager's own components take theirs,
so what these cases drive is the real `work` path with one seam supplied.

NO SECRET EVER EXISTS IN THIS FILE. The credential is a file containing the
literal text `not-a-credential`, and one case asserts the adapter never opens
it.
"""

import contextlib
import hashlib
import json
import os
import pathlib
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from tests import descriptors

WORKER = (pathlib.Path(__file__).resolve().parents[3] / "worker")
sys.path.insert(0, str(WORKER))
# W71917: AND THE PROFILE PACKAGE, UNDER THE NAME THE IMAGE GIVES IT.
# `Dockerfile.claude` copies `src/baton_v12/source_profiles` to
# `/opt/baton/source_profiles`, so inside the container it is a
# top-level package and `claude_agent` imports it as one. Putting its
# parent directory here reproduces that layout rather than relaxing the
# rule that this module can never spell `baton_v12`.
sys.path.insert(0, str(WORKER.parent / "python" / "src" / "baton_v12"))
shutil.rmtree(WORKER / "__pycache__", ignore_errors=True)

import claude_agent                                          # noqa: E402
from claude_agent import ClaudeAgent, TaskRefusal            # noqa: E402

DECLARED = [{"name": "proposal", "type": "directory-result",
             "path": "proposal", "required": True,
             "constraints": {"max_bytes": 1 << 20, "max_entries": 100,
                             "allowed_media_types": ["text/plain"],
                             "link_policy": "forbid",
                             "validator_digest": None}}]

# W71917 bumped this contract to `/2` and added the two members below. The
# generic profile is what this suite's staged trees are: an ordinary directory
# read in place, with no version-control fact declared about it -- which is
# also why `declared_base` is null here, since a generic profile carrying one
# is refused by the profile package itself.
TASK = {"schema": "baton.dogfood-task/2",
        "task_id": "w39364-ping-pong-coverage",
        "instructions": "Add focused unit coverage for _observed_readable.",
        "verification": ["python3", "harness.py"],
        "source_root": "source",
        "source_profile": "generic",
        "declared_base": None}


class TheHandoffResponseRemainsValidated(unittest.TestCase):
    def setUp(self):
        room = tempfile.TemporaryDirectory()
        self.addCleanup(room.cleanup)
        self.room = room.name
        self.destination = pathlib.Path(self.room) / "response.json"
        self.answer = {"disposition": "answer", "body": "Use the narrow scope.",
                       "rationale": "The task selects it.", "escalation": None}

    def test_missing_response_is_absent(self):
        self.assertIsNone(claude_agent._response_report(self.room))

    def test_valid_response_is_collected(self):
        self.destination.write_text(json.dumps(self.answer))
        self.assertEqual(claude_agent._response_report(self.room), self.answer)

    def test_malformed_response_is_refused(self):
        for body in ("{", '{}', json.dumps(dict(self.answer, extra=True)),
                     json.dumps(dict(self.answer, disposition="accepted")),
                     json.dumps(dict(self.answer, escalation={})),
                     '{"body":"one","body":"two"}'):
            with self.subTest(body=body):
                self.destination.write_text(body)
                with self.assertRaises(TaskRefusal):
                    claude_agent._response_report(self.room)

    def test_response_text_limits_are_enforced(self):
        for member, limit in (("body", claude_agent.MAX_HANDOFF_RESPONSE_BODY),
                              ("rationale", claude_agent.MAX_HANDOFF_RATIONALE)):
            with self.subTest(member=member):
                self.destination.write_text(json.dumps(
                    dict(self.answer, **{member: "x" * (limit + 1)})))
                with self.assertRaises(TaskRefusal):
                    claude_agent._response_report(self.room)

    def test_reply_byte_boundaries_survive_all_envelopes(self):
        from baton_v12 import native_handoff, worker_response
        context = {"request": {"message_id": "request-1", "handoff_digest": "sha256:" + "1" * 64},
                   "checkpoint": {"reference": "checkpoint-1", "digest": "sha256:" + "2" * 64}}
        # Both fields together, including worst-case six-byte JSON escapes.
        for text in ("a" * 65536, "é" * 32768, "😀" * 16384,
                     "\x00" * 65536, '\"\\\n' * 21845 + "x",
                     "a" * 5179, "a" * 2312 + "é" * 12):
            with self.subTest(bytes=len(text.encode("utf-8"))):
                reply = dict(self.answer, body=text, rationale=text)
                envelope = {"schema": worker_response.SCHEMA, "outcome": "reply",
                            "body": reply, "attachments": []}
                self.destination.write_text(json.dumps(envelope))
                collected, files = worker_response.collect(self.room, ("reply",))
                self.assertEqual(files["response.json"], self.destination.read_bytes())
                parsed = claude_agent._reply_body(json.dumps(collected["body"]).encode())
                document = claude_agent._response_document(parsed, context)
                with tempfile.TemporaryDirectory() as output:
                    claude_agent._handoff_answer({"name": "response"}, output, document)
                    emitted = (pathlib.Path(output) / claude_agent.HANDOFF_RECORD).read_bytes()
                    self.assertEqual(native_handoff.handoff_of_bytes(emitted), document)
                for ensure_ascii in (True, False):
                    raw = json.dumps(document, ensure_ascii=ensure_ascii).encode()
                    self.assertEqual(native_handoff.handoff_of_bytes(raw), document)
                self.assertEqual(document["body"], text)
                self.assertEqual(document["rationale"], text)
                for field in ("body", "rationale"):
                    if len(text.encode("utf-8")) != 65536:
                        continue
                    oversized = dict(reply, **{field: text + "x"})
                    with self.assertRaisesRegex(TaskRefusal, field + ".*65536 UTF-8 bytes"):
                        claude_agent._reply_body(json.dumps(oversized).encode())
                    with self.assertRaisesRegex(native_handoff.ContractRefusal, field + ".*65536 UTF-8 bytes"):
                        native_handoff.check_handoff(claude_agent._response_document(oversized, context))

    def test_response_instructions_disclose_both_field_limits(self):
        context = {"request": {"body": {"kind": "clarification-request", "body": "question", "evidence": []}}}
        prompt = claude_agent._response_prompt(TASK, "/source", context, None)
        for field in ("body", "rationale"):
            line = next(line for line in prompt.splitlines() if line.startswith('  "' + field + '":'))
            self.assertIn("65,536 UTF-8 bytes inclusive", line)

    def test_unrelated_request_and_envelope_bounds_remain(self):
        from baton_v12 import worker_response
        request = {"kind": "clarification-request", "body": "x" * 4097,
                   "continuation": "continue", "evidence": []}
        with self.assertRaises(TaskRefusal):
            claude_agent._request_body(json.dumps(request).encode())
        envelope = {"schema": worker_response.SCHEMA, "outcome": "unable",
                    "body": {"reason": "x" * worker_response.MAX_RESPONSE}, "attachments": []}
        self.destination.write_text(json.dumps(envelope))
        with self.assertRaises(worker_response.Refusal):
            worker_response.collect(self.room, ("reply",))

    def test_oversized_response_is_not_collected(self):
        self.destination.write_text(json.dumps(self.answer).ljust(
            claude_agent.MAX_REPORT_BYTES + 1))
        self.assertIsNone(claude_agent._response_report(self.room))


class ReviewFindingsCiteOnlyDeliveredAttachments(unittest.TestCase):
    """Job 05H: a review whose findings cite an attachment the response does
    not deliver is refused by the shared response contract, with the fix."""

    def setUp(self):
        room = tempfile.TemporaryDirectory()
        self.addCleanup(room.cleanup)
        self.room = pathlib.Path(room.name)
        (self.room / "attachments").mkdir()

    def respond(self, findings, attachments):
        from baton_v12 import worker_response
        for name in attachments:
            place = self.room / name
            place.parent.mkdir(parents=True, exist_ok=True)
            place.write_text("evidence\n")
        (self.room / "response.json").write_text(json.dumps({
            "schema": worker_response.SCHEMA, "outcome": "review",
            "body": {"schema": claude_agent.REVIEW_REPORT_SCHEMA,
                     "verdict": "changes-requested", "findings": findings},
            "attachments": list(attachments)}))

    def test_a_cited_attachment_that_is_not_delivered_is_refused_with_its_fix(self):
        from baton_v12 import worker_response
        self.respond("Summary. See attachments/review.md for locations.", [])
        with self.assertRaises(worker_response.Refusal) as refused:
            worker_response.preflight(str(self.room), ("review",))
        self.assertIn("'attachments/review.md'", str(refused.exception))
        self.assertIn("list it in \"attachments\", or remove the citation", str(refused.exception))
        self.assertEqual(refused.exception.state, "attachment-missing")
        import contextlib
        import io
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            self.assertEqual(worker_response.main(["--check", "review", "--root", str(self.room)]), 1)
        self.assertIn("remove the citation", printed.getvalue())

    def test_delivered_citations_and_ordinary_prose_pass(self):
        from baton_v12 import worker_response
        self.respond("See attachments/review.md, (attachments/logs/run.txt) and "
                     "attachments/reproduce.py. Attachments are listed.",
                     ["attachments/review.md", "attachments/logs/run.txt",
                      "attachments/reproduce.py"])
        self.assertEqual(worker_response.preflight(str(self.room), ("review",))["outcome"], "review")
        self.respond("No supporting files; the attachments/ directory is empty.", [])
        self.assertEqual(worker_response.preflight(str(self.room), ("review",))["outcome"], "review")

    def test_citations_are_parsed_without_trailing_punctuation(self):
        from baton_v12 import worker_response
        self.assertEqual(worker_response.cited_attachments(
            "See attachments/review.md. Also `attachments/a.txt`: and attachments/review.md!"
            " not my_attachments/x nor /baton/out/attachments/y"),
            ["attachments/review.md", "attachments/a.txt"])


class TheContextEnvironmentRemainsPrivate(unittest.TestCase):
    def setUp(self):
        from tests.manager.test_claude_context import ServingContextCase
        self.case = ServingContextCase()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def test_actual_child_environment_verifier_and_public_outputs_exclude_private_state(self):
        from baton_v12.worker_manager import intake_receipt_of
        captured = []
        original = ClaudeAgent._verify
        def verify(agent, task, candidate, environment, directories):
            captured.append(dict(environment))
            return original(agent, task, candidate, environment, directories)
        with mock.patch.object(ClaudeAgent, "_verify", verify):
            held = self.case.implemented()
        provider = self.case.actual_environments[0]
        self.assertEqual(set(provider), {"CLAUDE_CODE_DISABLE_BACKGROUND_TASKS", "HOME", "PATH", "TMPDIR", "XDG_CACHE_HOME", "PYTHONPYCACHEPREFIX"})
        self.assertEqual(provider["CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"], "1")
        self.assertEqual(len(captured), 1)
        self.assertNotEqual(provider["HOME"], captured[0]["HOME"])
        self.assertFalse(captured[0]["HOME"].startswith(str(self.case.context_root)))
        for one in intake_receipt_of(held.control, held.attempt_id)["artifacts"]:
            root = pathlib.Path(one["custody_locator"][len("file://"):])
            for path in root.rglob("*"):
                if path.is_file():
                    self.assertNotIn(b"PRIVATE-CONTEXT-MARKER", path.read_bytes(), path.name)

    def test_injected_context_is_unknown_for_activity_even_on_initial_open(self):
        agent = ClaudeAgent()
        agent._seen = {"provider_context": {"mode": "open"}}
        agent._bound_activity("/tmp/unused-context-scratch")
        self.assertIsNone(agent.observed_activity())
        agent._seen["provider_context"]["mode"] = "restore"
        agent._bound_activity("/tmp/unused-context-scratch")
        self.assertIsNone(agent.observed_activity())


class AdapterCase(unittest.TestCase):
    """A staged `/input`, a writable `/output`, and no provider.

    THE ROOTS ARE PATCHED ON THE MODULE, like `test_worker_image` does with the
    worker's own: they are CONSTANTS of the workload contract, so there is no
    operand for a fixture to supply. A test may reach into the module; a caller
    may not reach into the contract.
    """

    def setUp(self):
        # A native test runner may have its own mounted Job inbox. These
        # standalone adapter tasks have no inbox delivery; never consume the
        # runner's instructions or make their prompts depend on that Job.
        import worker_inbox
        self.enterContext(mock.patch.object(worker_inbox, "available", return_value=False))
        home = tempfile.mkdtemp(prefix="v12-w39357-")
        self.addCleanup(shutil.rmtree, home, True)
        self.home = home
        # This simulated legacy container owns its topology selection; never
        # consume the enclosing field worker's image marker or launch input.
        self.enterContext(mock.patch.object(ClaudeAgent, "LAYOUT_DOCUMENT", os.path.join(home, "no-layout-selection")))
        self.enterContext(mock.patch.object(ClaudeAgent, "LAYOUT_MARKER", os.path.join(home, "no-layout-marker")))
        channel = claude_agent.worker_response
        self.response_room = os.path.join(home, "response")
        os.mkdir(self.response_room)
        self.enterContext(mock.patch.object(channel, "ROOT", self.response_room))
        self.enterContext(mock.patch.object(channel, "PATH", os.path.join(self.response_room, channel.NAME)))
        self.inputs = os.path.join(home, "input")
        self.outputs = os.path.join(home, "output")
        self.scratch = os.path.join(home, "scratch")
        self.credentials = os.path.join(home, "credentials")
        for place in (self.inputs, self.outputs, self.scratch,
                      self.credentials):
            os.makedirs(place)
        self.source = os.path.join(self.inputs, "source")
        os.makedirs(self.source)
        self.write(os.path.join(self.source, "harness.py"),
                   "print('the staged harness')\n")
        self.write(os.path.join(self.source, "preflight.py"),
                   "def _observed_readable():\n    return True\n")
        self.task(TASK)
        # THE CREDENTIAL IS A FILE THAT SAYS IT IS NOT ONE. Its content is
        # asserted never to be read, so a real bearer would prove nothing that
        # this does not and would put a secret in a repository.
        self.slot = os.path.join(self.credentials, "claude")
        self.write(self.slot, "not-a-credential\n")
        for module, name, value in (
                (claude_agent, "INPUT_ROOT", self.inputs),
                (claude_agent, "OUTPUT_ROOT", self.outputs),
                (claude_agent, "CREDENTIAL_ROOT", self.credentials)):
            held = getattr(module, name)
            setattr(module, name, value)
            self.addCleanup(setattr, module, name, held)
        # 05J: the manager's delivered disk temp space (see `worker_temp`).
        from tests.manager import worker_temp
        self.temp_storage, self.temp_scratch, self.verifier_temp = \
            worker_temp.delivered(self)

    def temp_parent(self):
        """05J: the one per-run disk temp root the adapter made (or None)."""
        found = sorted(os.path.join(self.temp_scratch, name)
                       for name in os.listdir(self.temp_scratch)
                       if name.startswith(claude_agent.TEMP_SPACE_PREFIX))
        return found[-1] if found else None

    @staticmethod
    def write(place, body):
        os.makedirs(os.path.dirname(place), exist_ok=True)
        with open(place, "w", encoding="utf-8") as handle:
            handle.write(body)

    def submit_proposal(self):
        self.write(claude_agent.worker_response.PATH, json.dumps({
            "schema": claude_agent.worker_response.SCHEMA, "outcome": "proposal", "body": {}, "attachments": []}))

    def task(self, document):
        place = os.path.join(self.inputs, claude_agent.TASK_DOCUMENT)
        if document is None:
            if os.path.exists(place):
                os.unlink(place)
            return
        self.write(place, json.dumps(document))

    # -- the injected provider ----------------------------------------------

    def provider(self, *, edits=None, status=0, verify=0,
                 timeout=False, missing=False):
        """One recorded process-running capability.

        `edits` is what the "provider" writes into the candidate copy — which
        is the only way a real one changes anything, so a fake that wrote
        nowhere else is exactly as capable here.

        THERE IS NO `stderr=` OPERAND, and its removal is the fixture half of
        W39357 review 2026-08-30T04:01:29Z [P1]. The adapter hands both
        children `subprocess.DEVNULL`, so a fake cannot write to a stream at
        all — an operand that quietly wrote nowhere would leave every case
        using it looking like it proved something about a diagnostic. The
        cases that genuinely need a child to SAY something drive a real
        `subprocess.run`; see `NoChildStreamByteReachesTheProposal`.
        """
        self.calls = []

        def run(argv, **options):
            recorded = dict(options)
            recorded["resolved_env"] = dict(options.get("env", {}))
            for name, place in recorded["resolved_env"].items():
                if name != "PATH" and place.startswith("/proc/self/fd/"):
                    recorded["resolved_env"][name] = os.path.realpath(place)
            self.calls.append((list(argv), recorded))
            if argv[0] == claude_agent.PROVIDER_PROGRAM:
                if timeout:
                    raise subprocess.TimeoutExpired(argv, 1)
                if missing:
                    raise OSError("no such file")
                self.write(claude_agent.worker_response.PATH, json.dumps({
                    "schema": claude_agent.worker_response.SCHEMA, "outcome": "proposal", "body": {}, "attachments": []}))
                for name, body in (edits or {}).items():
                    self.write(os.path.join(options["cwd"], name), body)
                return subprocess.CompletedProcess(argv, status, None, None)
            return subprocess.CompletedProcess(argv, verify, None, None)

        return run

    # -- W321528: the launch document a Job stands behind --------------------

    # A SELECTED CEILING THAT IS NOT THE DEFAULT and is not either number the
    # two historic runs happened to use. Those runs are the EVIDENCE that the
    # publishers reported a constant; they are not the values under test, and
    # a fixture built on them would pass against a publisher that had simply
    # learned to spell 600.
    SELECTED_SECONDS = 137

    def launched(self, *, seconds=None, **members):
        """The launch document the manager delivers for a Job-backed turn.

        THE CONFIGURATION IS THE OWNER'S, RESOLVED BY THE OWNER. The whole
        claim the `seconds_bound` member makes is that a result reports what
        the operator actually configured, so this composes the execution
        limits through `execution_limits.resolved` -- the same function
        `launch._job_execution` re-resolves a delivery against -- rather than
        writing a configuration document by hand. A hand-built one would only
        ever prove the adapter agrees with this file.

        `seconds=None` IS A JOB THAT CONFIGURED NOTHING, which is a different
        document from no Job at all: it carries the boundary with the
        preserved runner default and the `compatibility` origin, and it is
        exactly the delivery whose number a reader must not mistake for an
        operator's choice.
        """
        from baton_v12.job_manager import execution_limits

        limits = execution_limits.resolved(
            {} if seconds is None else {"provider_turn_seconds": seconds})
        return dict({"contract": "the frozen task",
                     "job_execution": {"job_id": "job-w321528",
                                       "attempt_id": "attempt-w321528",
                                       "execution_limits": limits}},
                    **members)

    def worked(self, *, seen=None, **operands):
        agent = ClaudeAgent(run=self.provider(**operands),
                            home=self.scratch)
        return agent.work({"contract": "the frozen task"} if seen is None
                          else seen, list(DECLARED))

    def proposal(self, *parts):
        return os.path.join(self.outputs, "proposal", *parts)

    def result(self):
        with open(self.proposal("result.json"), encoding="utf-8") as handle:
            return json.load(handle)


class ThePositiveTurnWritesTheDeclaredProposal(AdapterCase):

    def test_a_changed_and_verified_candidate_is_completed(self):
        answered = self.worked(edits={"harness.py": "print('now covered')\n"})
        self.assertEqual(answered["disposition"], "completed")
        self.assertEqual(answered["outputs"],
                         [{"name": "proposal", "status": "present",
                           "result_metadata": {claude_agent.worker_response.SCHEMA: claude_agent.worker_response.manifest({
                               "response.json": pathlib.Path(claude_agent.worker_response.PATH).read_bytes()})}}])
        self.assertEqual(self.result()["disposition"], "candidate")
        self.assertEqual(self.result()["changed_paths"], ["harness.py"])

    def test_the_four_declared_members_are_all_written(self):
        self.worked(edits={"harness.py": "print('now covered')\n"})
        for name in ("candidate", "change.patch", "result.json",
                     "verification.txt"):
            self.assertTrue(os.path.exists(self.proposal(name)), name)
        # THE CANDIDATE IS THE WHOLE TREE, not only what changed: the operator
        # diffs it against the recorded input manifest, which needs every file.
        self.assertEqual(sorted(os.listdir(self.proposal("candidate"))),
                         ["harness.py", "preflight.py"])

    def test_the_patch_is_a_unified_diff_of_the_changed_paths(self):
        self.worked(edits={"harness.py": "print('now covered')\n"})
        with open(self.proposal("change.patch"), encoding="utf-8") as handle:
            patch = handle.read()
        self.assertIn("--- a/harness.py", patch)
        self.assertIn("+++ b/harness.py", patch)
        self.assertIn("+print('now covered')", patch)

    def test_the_verification_transcript_carries_the_command_and_status(self):
        self.worked(edits={"harness.py": "print('now covered')\n"})
        with open(self.proposal("verification.txt"),
                  encoding="utf-8") as handle:
            transcript = handle.read()
        self.assertIn("python3 harness.py", transcript)
        self.assertIn("exit: 0", transcript)

    def test_the_written_tree_is_group_readable_for_collection(self):
        """A STATED COOPERATION, not custody.

        W36540 owns unconditional custody; until it lands, an owner-only tree
        is one the manager fails closed on. This adapter cooperates on purpose
        and the mode is asserted so a later change cannot quietly stop.
        """
        self.worked(edits={"harness.py": "print('now covered')\n"})
        self.assertEqual(os.stat(self.proposal()).st_mode & 0o777,
                         claude_agent.DIRECTORY_MODE & 0o777)
        self.assertEqual(os.stat(self.proposal("result.json")).st_mode & 0o777,
                         claude_agent.FILE_MODE)

    # -- W321528: the bound a result reports is the bound the turn ran under

    def test_the_reported_bound_is_this_workers_own_default_with_no_job(self):
        """No Job behind the launch is the ONE case the constant is correct
        for, and it is still reported as a resolution rather than asserted."""
        self.worked(edits={"harness.py": "print('now covered')\n"})
        self.assertEqual(self.result()["provider"]["seconds_bound"],
                         claude_agent.PROVIDER_SECONDS)
        self.assertEqual(self.result()["provider"]["seconds_bound_source"],
                         claude_agent.WORKER_DEFAULT_BOUND)

    def test_an_operator_selected_bound_is_what_the_result_publishes(self):
        """THE DEFECT, in the directory publisher. The turn ran under the
        Job's number and the record said 3600, so an operator reading a
        retained proposal could not tell what had actually bounded it."""
        self.worked(edits={"harness.py": "print('now covered')\n"},
                    seen=self.launched(seconds=self.SELECTED_SECONDS))
        self.assertNotEqual(self.SELECTED_SECONDS,
                            claude_agent.PROVIDER_SECONDS)
        self.assertEqual(self.result()["provider"]["seconds_bound"],
                         self.SELECTED_SECONDS)
        self.assertEqual(self.result()["provider"]["seconds_bound_source"],
                         claude_agent.JOB_SELECTED_BOUND)

    def test_a_job_that_configured_nothing_is_not_an_operator_choice(self):
        """The new Job default differs from the legacy no-Job fallback: this
        delivery resolved the boundary's preserved default, and saying an
        operator selected it would be this adapter inventing a decision."""
        self.worked(edits={"harness.py": "print('now covered')\n"},
                    seen=self.launched())
        self.assertEqual(self.result()["provider"]["seconds_bound"],
                         7200)
        self.assertEqual(self.result()["provider"]["seconds_bound_source"],
                         claude_agent.JOB_DEFAULT_BOUND)

    def test_a_delivery_naming_no_origin_is_unstated_and_not_a_default(self):
        """An origin this module does not know is reported as unread rather
        than folded into either answer: a document that cannot be read is not
        evidence that nobody configured anything."""
        seen = self.launched(seconds=self.SELECTED_SECONDS)
        seen["job_execution"]["execution_limits"]["boundaries"][
            "provider_turn"].pop("origin")
        self.worked(edits={"harness.py": "print('now covered')\n"}, seen=seen)
        self.assertEqual(self.result()["provider"]["seconds_bound"],
                         self.SELECTED_SECONDS)
        self.assertEqual(self.result()["provider"]["seconds_bound_source"],
                         claude_agent.UNSTATED_BOUND_SOURCE)

    def test_the_origin_words_are_the_execution_limit_owners_own(self):
        """The image carries no `baton_v12`, so the two mirrored words are
        held against their owner here rather than imported across."""
        from baton_v12.job_manager import execution_limits

        self.assertEqual(
            sorted(claude_agent._ORIGIN_SELECTION),
            sorted((execution_limits.JOB, execution_limits.COMPATIBILITY)))
        # LIM-1 preserves the legacy worker fallback while new Jobs pin 7200.
        self.assertEqual(execution_limits.boundary_default("provider_turn"), 7200)
        self.assertEqual(claude_agent.PROVIDER_SECONDS, 3600)

    def test_the_staged_source_is_never_written(self):
        """The read-only input is the evidence the result is measured against.

        Asserted by CONTENT rather than by mode: this fixture's `/input` is an
        ordinary directory, so a mode assertion would prove the fixture rather
        than the adapter.
        """
        def held():
            found = {}
            for name in sorted(os.listdir(self.source)):
                with open(os.path.join(self.source, name),
                          encoding="utf-8") as handle:
                    found[name] = handle.read()
            return found

        before = held()
        self.worked(edits={"harness.py": "print('now covered')\n"})
        self.assertEqual(held(), before)


class NeitherChildLeavesEphemeraInTheCandidate(AdapterCase):
    """W85497: the candidate is the proposal, so a cache in it is a change.

    THE MEASUREMENT THIS ANSWERS. The first ordinary self-hosted W71917 retry
    published a 10,779,527-byte patch for ten real paths, because
    `python3 -m compileall -q src tests tools` wrote 149 `cpython-311`
    entries into the tree this adapter diffs. Verification is not allowed to
    turn its own generated artefacts into proposed source changes.

    BOTH CHILDREN ARE ASKED, and the provider is the one an inspection would
    miss: it is PROMPTED to run the verification command itself, and `work`
    walks the tree after that turn -- so a provider that does as it is asked
    contaminates the proposal even when the adapter's own verification is
    perfectly clean.
    """

    def setUp(self):
        super().setUp()
        # These cases exercise the legacy descriptor layout, independently
        # of a native worker container's own mounted layout selection.
        self.enterContext(mock.patch.object(ClaudeAgent, "LAYOUT_DOCUMENT",
                                            os.path.join(self.home, "no-layout-selection")))
        self.enterContext(mock.patch.object(ClaudeAgent, "LAYOUT_MARKER",
                                            os.path.join(self.home, "no-layout-marker")))

    def envs(self):
        """The two composed environments, by the program each belongs to."""
        self.worked(edits={"harness.py": "print('now covered')\n"})
        provider = next(options for argv, options in self.calls
                        if argv[0] == claude_agent.PROVIDER_PROGRAM)
        verifier = next(options for argv, options in self.calls
                        if argv[0] != claude_agent.PROVIDER_PROGRAM)
        return provider["resolved_env"], verifier["resolved_env"]

    def test_the_verifier_inherits_the_exact_held_directory_objects(self):
        """The provider-writable names are no longer launch authority.

        05J/07X: EVERY VERIFIER ROOT IS ITS DISK MOUNT, an ordinary pathname
        that is a mount point under immutable ancestors (TMPDIR at
        `VERIFIER_TEMP_TARGET`, HOME and the caches at
        `VERIFIER_ROOT_TARGETS`), and a held descriptor of that very object
        travels with the verifier. The provider's scratch roots are not
        among them."""
        inner, seen = self.provider(edits={"harness.py": "print('now covered')\n"}), {}
        mounts = {"TMPDIR": self.verifier_temp, **dict(claude_agent.VERIFIER_ROOT_TARGETS)}

        def run(argv, **options):
            if argv[0] != claude_agent.PROVIDER_PROGRAM:
                for name, place in mounts.items():
                    seen[name] = (options["env"][name], any(
                        os.path.samestat(os.fstat(one), os.lstat(place)) for one in options["pass_fds"]))
            return inner(argv, **options)

        answer = ClaudeAgent(run=run, home=self.scratch).work({"contract": "the frozen task"}, list(DECLARED))
        self.assertEqual(answer["disposition"], "completed", answer)
        self.assertEqual(seen, {name: (place, True) for name, place in mounts.items()})
        for place in mounts.values():
            self.assertTrue(place.startswith(self.temp_scratch + os.sep), place)

    def test_every_ephemeral_root_is_outside_the_candidate(self):
        provider, verifier = self.envs()
        candidate = os.path.join(self.scratch, claude_agent.CANDIDATE)
        for whose, env in (("provider", provider), ("verification", verifier)):
            for name in ("PYTHONPYCACHEPREFIX", "TMPDIR", "XDG_CACHE_HOME"):
                place = env[name]
                self.assertTrue(os.path.isabs(place), (whose, name, place))
                # NOT `startswith`: `candidate-other` starts with `candidate`
                # and is not inside it. The relative path is the question.
                self.assertTrue(
                    os.path.relpath(place, candidate).startswith(os.pardir),
                    f"the {whose}'s {name} is inside the candidate: {place}")
                # 05J: on the attempt's disk temp space, never the private
                # tmpfs scratch.
                self.assertTrue(
                    place.startswith(self.temp_scratch + os.sep),
                    f"the {whose}'s {name} is outside the disk temp space: "
                    f"{place}")

    def test_every_named_root_exists_before_either_child_starts(self):
        """W85497 review 2026-09-04T13-56-04Z [P1]: named is not created.

        Only the OUTER ephemera directory was made; the three children were
        pointed at and absent, and an absent directory is one the child
        silently ignores. A boundary that depends on a directory existing is
        declarative until the directory exists.
        """
        provider, verifier = self.envs()
        for whose, env in (("provider", provider), ("verification", verifier)):
            for name, _leaf in ClaudeAgent.EPHEMERA_ROOTS:
                place = env[name]
                self.assertTrue(os.path.isdir(place),
                                f"the {whose}'s {name} does not exist: "
                                f"{place}")
                self.assertEqual(stat.S_IMODE(os.stat(place).st_mode), 0o700)

    def test_a_child_given_this_environment_really_selects_those_roots(self):
        """THE PROOF THE STRING CHECK CANNOT GIVE.

        A reviewer's probe of the composed environment found Python presented
        with the old absent `TMPDIR` selecting `/tmp` instead. So this runs a
        REAL interpreter with the composed environment and asks it where it
        would put a temporary file and its bytecode.
        """
        import subprocess as sub

        _provider, verifier = self.envs()
        answered = sub.run(
            [sys.executable, "-c",
             "import os, tempfile; print(tempfile.gettempdir()); "
             "print(os.environ['PYTHONPYCACHEPREFIX']); "
             "print(tempfile.NamedTemporaryFile(delete=False).name)"],
            env=verifier, capture_output=True, text=True, timeout=120)
        self.assertEqual(answered.returncode, 0, answered.stderr)
        chose, prefix, made = answered.stdout.split()
        self.assertEqual(chose, verifier["TMPDIR"])
        self.assertEqual(prefix, verifier["PYTHONPYCACHEPREFIX"])
        self.assertTrue(made.startswith(verifier["TMPDIR"] + os.sep), made)
        candidate = os.path.join(self.scratch, claude_agent.CANDIDATE)
        self.assertTrue(
            os.path.relpath(made, candidate).startswith(os.pardir), made)

    def test_the_pycache_prefix_is_set_because_compileall_ignores_the_other(
            self):
        """`PYTHONDONTWRITEBYTECODE` cannot answer this and is not relied on.

        `compileall` writes bytecode as its PURPOSE and ignores that variable;
        a local 3.13 reproduction produced `__pycache__/probe.cpython-313.pyc`
        with it set. `PYTHONPYCACHEPREFIX` is the name that decides WHERE.
        """
        provider, verifier = self.envs()
        for env in (provider, verifier):
            self.assertIn("PYTHONPYCACHEPREFIX", env)
            self.assertNotIn("PYTHONDONTWRITEBYTECODE", env)

    def test_the_verification_home_is_not_the_candidate_and_holds_no_bearer(
            self):
        """It used to BE the candidate, so a command writing to its own home
        wrote into the proposal; and it is not the provider's home either,
        because that one holds the link to the mounted credential."""
        provider, verifier = self.envs()
        candidate = os.path.join(self.scratch, claude_agent.CANDIDATE)
        self.assertNotEqual(verifier["HOME"], candidate)
        self.assertTrue(
            os.path.relpath(verifier["HOME"], candidate).startswith(os.pardir),
            verifier["HOME"])
        self.assertNotEqual(verifier["HOME"], provider["HOME"])
        for base, _directories, files in os.walk(verifier["HOME"]):
            for name in files:
                self.assertNotIn(claude_agent.PROVIDER_CREDENTIAL, name)

    def test_the_providers_home_is_still_the_prepared_credential_home(self):
        """The correction moves ephemera, not the credential."""
        provider, _verifier = self.envs()
        self.assertTrue(os.path.lexists(
            os.path.join(provider["HOME"], claude_agent.PROVIDER_HOME_STATE,
                         claude_agent.PROVIDER_CREDENTIAL)))

    def replaced_root(self, name):
        """Review 2026-09-04T14:44:23Z: predictable is attacker-known.

        The provider runs as this uid. 07X: replacing ANY verifier root (the
        TMPDIR, HOME, cache or bytecode mount) with a link into the candidate
        must be a refusal before verification, never a path followed into
        the candidate. In a real runtime each name is a mount point and the
        rename itself fails (EBUSY); this simulation lets it succeed and
        proves the re-proof catches it.
        """
        place = dict((("TMPDIR", self.verifier_temp), *claude_agent.VERIFIER_ROOT_TARGETS))[name]
        self.calls = []

        def run(argv, **options):
            self.calls.append((list(argv), dict(options)))
            if argv[0] == claude_agent.PROVIDER_PROGRAM:
                self.submit_proposal()
                candidate = options["cwd"]
                self.write(os.path.join(candidate, "harness.py"),
                           "print('now covered')\n")
                os.rename(place, place + ".proved")
                os.symlink(candidate, place)
                return subprocess.CompletedProcess(argv, 0, None, None)
            self.fail("verification followed a provider-controlled root")

        with self.assertRaises(TaskRefusal) as caught:
            ClaudeAgent(run=run, home=self.scratch).work({"contract": "t"}, list(DECLARED))
        self.assertIn("no longer names the mounted directory", str(caught.exception))
        self.assertEqual(len(self.calls), 1)

    def test_provider_symlinks_cannot_replace_the_verifiers_owned_roots(self):
        self.replaced_root("TMPDIR")

    def test_07x_a_provider_link_at_the_verifier_home_mount_refuses(self):
        self.replaced_root("HOME")

    def test_07x_a_provider_link_at_the_verifier_cache_mount_refuses(self):
        self.replaced_root("XDG_CACHE_HOME")

    def test_07x_a_provider_link_at_the_verifier_bytecode_mount_refuses(self):
        self.replaced_root("PYTHONPYCACHEPREFIX")

    def test_a_descendant_cannot_redirect_a_root_after_final_validation(self):
        """Review 2026-09-04T18-59-48Z: discriminate the TOCTOU.

        07X: the bytecode root is now a MOUNT POINT, and an unprivileged
        process cannot rename one (EBUSY) -- the kernel fact the selected
        layout's tmpfs roots relied on too. That cannot be driven here, so
        this proves the two halves that can: the verifier is handed the
        mount's own pathname and the held descriptor of that object, and a
        real `compileall` writes its bytecode there and not into the candidate.
        """
        self.task(dict(TASK, verification=["python3", "-m", "compileall",
                                           "-q", "."]))
        place = dict(claude_agent.VERIFIER_ROOT_TARGETS)["PYTHONPYCACHEPREFIX"]
        seen = {}

        def run(argv, **options):
            if argv[0] == claude_agent.PROVIDER_PROGRAM:
                self.submit_proposal()
                self.write(os.path.join(options["cwd"], "harness.py"),
                           "print('now covered')\n")
                return subprocess.CompletedProcess(argv, 0, None, None)
            seen["named"] = options["env"]["PYTHONPYCACHEPREFIX"]
            seen["held"] = any(os.path.samestat(os.fstat(one), os.lstat(place))
                               for one in options["pass_fds"])
            return subprocess.run(argv, **options)

        answered = ClaudeAgent(run=run, home=self.scratch).work(
            {"contract": "t"}, list(DECLARED))
        self.assertEqual(answered["disposition"], "completed")
        candidate = os.path.join(self.scratch, claude_agent.CANDIDATE)
        self.assertEqual(self.caches(candidate), [])
        self.assertEqual(seen, {"named": place, "held": True})
        self.assertTrue(any(files for _base, _directories, files
                            in os.walk(place)),
                        "the verifier produced no bytecode in its mount")

    def test_a_real_compileall_leaves_the_candidate_cache_free(self):
        """THE DEFECT ITSELF, with a real interpreter rather than a double.

        The fake provider cannot write bytecode, so this drives the adapter's
        own verification with the actual command the retry ran and then asks
        the published proposal what it contains.
        """
        self.task(dict(TASK, verification=["python3", "-m", "compileall",
                                           "-q", "."]))
        agent = ClaudeAgent(run=self.compiling(), home=self.scratch)
        answered = agent.work({"contract": "t"}, list(DECLARED))
        self.assertEqual(answered["disposition"], "completed")
        candidate = os.path.join(self.scratch, claude_agent.CANDIDATE)
        self.assertEqual(self.caches(candidate), [],
                         "verification wrote its own bytecode into the tree "
                         "this adapter publishes")
        self.assertEqual(self.result()["changed_paths"], ["harness.py"])
        # AND THE BYTECODE REALLY WAS PRODUCED, somewhere. A case that proved
        # only "no caches in the candidate" would also pass if the command had
        # never compiled anything at all.
        made = [place for place in (
            dict(claude_agent.VERIFIER_ROOT_TARGETS)["PYTHONPYCACHEPREFIX"],)
            for _b, _d, files in os.walk(place) if files]
        self.assertTrue(made, "nothing compiled, so nothing was proved")

    def compiling(self):
        """A provider double that edits, then a REAL `compileall` child."""
        import subprocess as sub

        self.calls = []

        def run(argv, **options):
            self.calls.append((list(argv), dict(options)))
            if argv[0] == claude_agent.PROVIDER_PROGRAM:
                self.submit_proposal()
                self.write(os.path.join(options["cwd"], "harness.py"),
                           "print('now covered')\n")
                return sub.CompletedProcess(argv, 0, None, None)
            return sub.run(argv, **options)

        return run

    @staticmethod
    def caches(tree):
        found = []
        for base, directories, files in os.walk(tree):
            if os.path.basename(base) == "__pycache__":
                found.append(os.path.relpath(base, tree))
            found.extend(os.path.relpath(os.path.join(base, name), tree)
                         for name in files if name.endswith(".pyc"))
        return sorted(found)


class TheProviderCreatesPrivateDirectories(AdapterCase):
    """W239528, owner 2026-09-23T03:06:11Z.

    THE MANAGER'S CHECK IS NOT WEAKENED and is not exercised here;
    `context_delivery._private` still refuses a custody directory carrying
    group or other bits. What this covers is the other side of that rule: the
    provider child is spawned under a mask that cannot create one.

    A real turn created seven directories under its own HOME at `0o755` -- the
    ordinary umask default -- so the manager could not seal the generation, the
    context use was held `custody-invalid`, and a run that had produced a
    correct attributed proposal reported nothing until its bound.
    """

    def test_the_provider_child_is_spawned_under_the_private_mask(self):
        """The operand, at the boundary, on the provider and nowhere else."""
        import claude_agent

        self.worked(edits={"harness.py": "print('now covered')\n"})
        provider = [held for argv, held in self.calls
                    if argv[0] == claude_agent.PROVIDER_PROGRAM]
        self.assertEqual(len(provider), 1, self.calls)
        self.assertEqual(provider[0].get("umask"), claude_agent.PROVIDER_UMASK)
        self.assertEqual(claude_agent.PROVIDER_UMASK, 0o077)

    def test_no_other_child_has_its_creation_mask_narrowed(self):
        """A mask on this whole process would also narrow what the adapter
        writes into the shared private line, whose group access the deployment
        configures on purpose."""
        import claude_agent

        self.worked(edits={"harness.py": "print('now covered')\n"})
        for argv, held in self.calls:
            if argv[0] == claude_agent.PROVIDER_PROGRAM:
                self.submit_proposal()
                continue
            with self.subTest(argv=argv[:2]):
                self.assertIn(held.get("umask", -1), (-1, None))

    def test_a_child_under_that_mask_cannot_create_a_readable_directory(self):
        """ESTABLISHED RATHER THAN ASSUMED, with a real child.

        `mkdir` applies `mode & ~umask`, so even an EXPLICIT `0o755` comes out
        private, and the mask is inherited by descendants. That is why a mask
        is the correction and a later `chmod` sweep is not.
        """
        import claude_agent
        import stat
        import subprocess
        import sys

        script = ("import os\n"
                  "os.makedirs('a/b')\n"
                  "os.mkdir('explicit', 0o755)\n"
                  "open('f', 'w').close()\n")
        subprocess.run([sys.executable, "-c", script], cwd=self.scratch,
                       umask=claude_agent.PROVIDER_UMASK, check=True)
        for name in ("a", "a/b", "explicit"):
            with self.subTest(entry=name):
                mode = stat.S_IMODE(
                    os.lstat(os.path.join(self.scratch, name)).st_mode)
                self.assertEqual(mode, 0o700, oct(mode))
        self.assertEqual(
            stat.S_IMODE(os.lstat(os.path.join(self.scratch, "f")).st_mode),
            0o600)


class TheProviderArgvAndEnvironmentAreClosed(AdapterCase):

    def spoken(self):
        self.worked(edits={"harness.py": "print('now covered')\n"})
        return next((argv, options) for argv, options in self.calls
                    if argv[0] == claude_agent.PROVIDER_PROGRAM)

    def test_the_argv_is_exactly_the_pinned_vector_plus_one_prompt(self):
        """GOLDEN. The one operand a golden test cannot establish is whether
        the flag is the right spelling for the pinned image — the live turn
        under W64268 owns that — so what this pins is that nothing else is
        composed and that the prompt is the last word."""
        argv, _options = self.spoken()
        self.assertEqual(argv[:-1], ["claude", "--print",
                                     "--dangerously-skip-permissions",
                                     "--output-format", "json"])
        self.assertEqual(len(argv), 6)

    def test_the_inner_permission_policy_is_bypassed_and_not_re_spelled(self):
        """W64268's negative half.

        The decision names ONE activation flag. The two nearby spellings are
        wrong in ways a positive vector alone would not catch:
        `--allow-dangerously-skip-permissions` merely permits bypass to be
        selected later and does not activate it, and any surviving
        `--permission-mode` operand keeps the inner command allowlist this
        Work removed. Occurring exactly once also forbids composing the flag
        twice while one is being removed.
        """
        argv, _options = self.spoken()
        self.assertNotIn("--permission-mode", argv)
        self.assertNotIn("acceptEdits", argv)
        self.assertNotIn("--allow-dangerously-skip-permissions", argv)
        self.assertEqual(argv.count("--dangerously-skip-permissions"), 1)

    def test_the_prompt_carries_the_task_and_names_nothing_protocol(self):
        # This legacy invocation has no inbox; do not inherit the native
        # worker's own inbox when the suite runs inside a Job.
        with mock.patch("worker_inbox.available", return_value=False):
            argv, _options = self.spoken()
        prompt = argv[-1]
        self.assertIn(TASK["instructions"], prompt)
        self.assertIn("python3 harness.py", prompt)
        # THE PROVIDER IS NOT TOLD ABOUT THE PROTOCOL. A provider that could
        # see the output root, the session or the assignment could write into
        # them or name them in its answer.
        for forbidden in ("/output", "output.json", "session", "assignment",
                          "worker-entry", "/run/baton"):
            self.assertNotIn(forbidden, prompt)
        # W385853: a launch with no selected provider policy gets the
        # builder's prompt byte for byte and no execution-context label.
        self.assertEqual(prompt, claude_agent._prompt(TASK))
        self.assertNotIn("Baton execution context", prompt)

    def test_the_environment_is_composed_and_never_inherited(self):
        """A credential variable in this process must not reach the child.

        This is the failure the provider's own resolution order makes silent:
        an `ANTHROPIC_API_KEY` present in the container outranks every other
        source, so a forwarded environment would decide which account the
        trial ran as.
        """
        os.environ["ANTHROPIC_API_KEY"] = "not-a-credential-either"
        self.addCleanup(os.environ.pop, "ANTHROPIC_API_KEY", None)
        _argv, options = self.spoken()
        # STILL A CLOSED SET, and W85497 adds three members to it rather than
        # opening it. The set is spelled out so a fourth arriving without a
        # decision fails here; what this case has always proved -- that
        # `os.environ` is not forwarded -- is the assertion below it.
        self.assertEqual(sorted(options["env"]),
                         ["CLAUDE_CODE_DISABLE_BACKGROUND_TASKS", "HOME", "PATH",
                          "PYTHONPYCACHEPREFIX", "TMPDIR", "XDG_CACHE_HOME"])
        self.assertNotIn("ANTHROPIC_API_KEY", options["env"])
        self.assertEqual(options["env"]["CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"], "1")

    def test_the_provider_runs_in_the_workspace_copy_and_not_the_source(self):
        """W71917 MOVED THE COPY, AND NOT THE RULE.

        The provider still edits a private copy and never the mounted source;
        what changed is where that copy lives. It used to be under the 64 MiB
        tmpfs, which is the ceiling this Work exists to remove, and it is now
        in the manager-created disk-backed workspace. The second assertion --
        never the source -- is the one that was always the point and it is
        unchanged.
        """
        _argv, options = self.spoken()
        self.assertTrue(options["cwd"].startswith(self.outputs), options)
        self.assertNotEqual(options["cwd"], self.source)
        # AND NOT ON THE TMPFS, stated rather than implied: a copy that drifted
        # back to scratch would still satisfy "not the source".
        self.assertFalse(options["cwd"].startswith(self.scratch), options)

    def test_the_turn_is_bounded(self):
        _argv, options = self.spoken()
        self.assertEqual(options["timeout"], claude_agent.PROVIDER_SECONDS)

    def test_the_provider_stderr_is_discarded_rather_than_captured(self):
        """W39357 review 2026-08-30T04:01:29Z [P1], and it is why the stderr
        half of that finding is UNCHANGED by W55360.

        Stderr was captured and interpolated into `result.json` and, through
        `recap`, into the worker's own `/output/output.json` — and the
        process writing it is the one holding this attempt's credential.
        That is the stream where a bearer actually appeared, and this
        adapter still has no descriptor onto it.

        SUPERSEDED IN ONE HALF ONLY. This case used to require BOTH provider
        streams on `DEVNULL`. W55360's approver ruling (event 55479) narrowly
        allows the adapter to read provider STDOUT when it has selected the
        CLI's structured JSON mode, so that half moved to
        `test_the_provider_stdout_is_a_bounded_anonymous_pipe` below. Stderr
        did not move, and neither did either verification stream.
        """
        _argv, options = self.spoken()
        self.assertIs(options["stderr"], subprocess.DEVNULL)

    def test_the_provider_stdout_is_a_bounded_anonymous_pipe(self):
        """W55360: read, but never through a name a child could reach.

        The first two W39357 review rounds were both about capture PLUMBING —
        a pathname a child could replace, then a descriptor read back too
        late — so the shape matters as much as the boundedness. What the
        child is handed is an anonymous pipe descriptor this process
        created: not `DEVNULL` any more, and not a file, a path, or
        anything under the output root either.
        """
        seen = {}
        handed = self.provider(edits={"harness.py": "print('now covered')\n"})

        def run(argv, **options):
            if argv[0] == claude_agent.PROVIDER_PROGRAM:
                self.submit_proposal()
                # FSTAT'ED WHILE THE CHILD WOULD HOLD IT. The adapter closes
                # both ends when the run returns, which is the behaviour a
                # later case asserts, so the descriptor has to be examined
                # here rather than out of the recorded options.
                found = os.fstat(options["stdout"])
                seen.update(fifo=stat.S_ISFIFO(found.st_mode),
                            fd=options["stdout"])
            return handed(argv, **options)

        ClaudeAgent(run=run, home=self.scratch).work(
            {"contract": "t"}, list(DECLARED))
        self.assertIsInstance(seen["fd"], int)
        self.assertNotIn(seen["fd"], (subprocess.DEVNULL, subprocess.PIPE,
                                      subprocess.STDOUT))
        # AN ANONYMOUS PIPE AND NOT A FILE, asserted of the descriptor itself
        # rather than of how it was made.
        self.assertTrue(seen["fifo"], "the provider's stdout is not a pipe")

    def test_both_verification_streams_are_discarded_too(self):
        """The sharper of the two, because this child is provider-EDITED code
        running with the same credential mount readable."""
        self.worked(edits={"harness.py": "print('now covered')\n"})
        _argv, options = next(
            (argv, options) for argv, options in self.calls
            if argv[0] != claude_agent.PROVIDER_PROGRAM)
        self.assertIs(options["stdout"], subprocess.DEVNULL)
        self.assertIs(options["stderr"], subprocess.DEVNULL)


class NoChildStreamByteReachesTheProposal(AdapterCase):
    """W39357 review 2026-08-30T04:01:29Z [P1], as one property.

    SUPERSEDES `OutputIsBoundedBeforeItIsAllocated`, whose two ceiling cases
    and `_window` case are gone with their subject. Those asked how much of a
    child's stream reached the artifact and how safely it was read back; this
    review's finding is that the question was wrong. The provider holds the
    attempt's bearer and the verification command is provider-edited code with
    the same mount readable, so no window onto either stream is publishable at
    any size. `MAX_DIAGNOSTIC`, `MAX_VERIFICATION` and `_window` are deleted
    rather than tightened, and what replaces them is this: NOTHING a child
    wrote appears anywhere in the proposal or in the worker's answer.

    THESE CASES USE A REAL `subprocess.run`, deliberately and for the same
    reason the deleted ones did. A fake that "wrote" to a handle would prove
    the fixture, and `subprocess.DEVNULL` is the thing under test — only a real
    child can be given it.
    """

    def shouting(self, *, marker, words=1, status=0, verify=0):
        """A real child that writes a distinctive marker to BOTH streams."""
        program = (f"import sys;"
                   f"sys.stdout.write({marker!r} * {words});"
                   f"sys.stderr.write({marker!r} * {words});"
                   f"raise SystemExit(%d)")

        def run(argv, **options):
            if argv[0] == claude_agent.PROVIDER_PROGRAM:
                self.submit_proposal()
                self.write(os.path.join(options["cwd"], "harness.py"),
                           "print('now covered')\n")
                argv = [sys.executable, "-c", program % status]
            else:
                argv = [sys.executable, "-c", program % verify]
            return subprocess.run(argv, **options)

        return run

    def published(self):
        """Every byte this turn made host-visible, as one blob."""
        found = []
        for base, _directories, files in os.walk(self.proposal()):
            for name in sorted(files):
                with open(os.path.join(base, name), "rb") as handle:
                    found.append(handle.read())
        return b"".join(found)

    def test_a_shouting_provider_puts_nothing_in_the_proposal_or_the_answer(
            self):
        agent = ClaudeAgent(run=self.shouting(marker="PROVIDER-SAID",
                                              words=8192, status=3),
                            home=self.scratch)
        answered = agent.work({"contract": "t"}, list(DECLARED))
        self.assertEqual(answered["disposition"], "unable")
        self.assertNotIn(b"PROVIDER-SAID", self.published())
        # AND THE ANSWER TOO. `recap` is composed from `why`, so the old
        # interpolation reached the worker's protocol document as well as
        # `result.json` — a sink the review did not have to name for it to be
        # real.
        self.assertNotIn("PROVIDER-SAID", answered["recap"])
        # WHAT SURVIVES IS THE STATUS, which this adapter got from `wait` and
        # not from a stream. Failure stays honest without being transcribed.
        self.assertIn("the provider exited 3", self.result()["why"])

    def test_a_shouting_verification_puts_nothing_in_the_transcript(self):
        agent = ClaudeAgent(run=self.shouting(marker="COMMAND-SAID",
                                              words=8192),
                            home=self.scratch)
        answered = agent.work({"contract": "t"}, list(DECLARED))
        self.assertEqual(answered["disposition"], "completed")
        self.assertNotIn(b"COMMAND-SAID", self.published())
        self.assertNotIn("COMMAND-SAID", answered["recap"])

    def test_the_transcript_still_carries_the_operator_authored_evidence(self):
        """Withholding is not emptying. What is left is the frozen command,
        which the OPERATOR wrote into `/input/task.json`, and the ending, which
        came from `wait` — neither of them a byte any child produced."""
        agent = ClaudeAgent(run=self.shouting(marker="COMMAND-SAID", verify=4),
                            home=self.scratch)
        agent.work({"contract": "t"}, list(DECLARED))
        with open(self.proposal("verification.txt"),
                  encoding="utf-8") as handle:
            transcript = handle.read()
        self.assertIn("$ python3 harness.py", transcript)
        self.assertIn("exit: 4", transcript)
        # AND IT SAYS THE OUTPUT IS WITHHELD, so absence does not read as a
        # command that said nothing.
        self.assertIn("deliberately not", transcript)

    def test_the_module_keeps_no_ceiling_on_bytes_it_never_reads(self):
        """The deletions asserted directly, so re-adding a capture ceiling is
        a deliberate act rather than drift back toward the finding."""
        for gone in ("MAX_DIAGNOSTIC", "MAX_VERIFICATION", "_window",
                     "_capture"):
            self.assertFalse(hasattr(claude_agent, gone), gone)


class TheStructuredRecordIsMappedAndNeverPublished(AdapterCase):
    """W55360, as one property: a WORD comes out and no BYTE does.

    THESE DRIVE A REAL CHILD, for the reason
    `NoChildStreamByteReachesTheProposal` gives and one more of its own. A
    fake handing back a prebuilt buffer would prove this file's arithmetic;
    what is under test is fd plumbing — an anonymous pipe, a drain running
    beside the child, a bounded retention and a close that lets the reader
    see EOF — and only a real process writing into a real descriptor
    exercises any of it.

    THE MARKER STANDS IN FOR THE BEARER. It is placed in every part of the
    document that is not the one matched value: other members, member NAMES,
    nested values, the terminal reason itself when unknown, and the bytes after
    the ceiling. None of them may appear in the proposal or the answer.
    """

    MARKER = "PROVIDER-BEARER-fbb1c0"

    def speaking(self, *, says, status, chunks=1, also_stderr=True, verify=0):
        """A real child that writes `says` to stdout in `chunks` pieces.

        Written in pieces on purpose: one `write` per chunk with a flush
        between, so the parent's drain performs several reads and a reader
        that only ever read once would be visible.
        """
        # THE BODY TRAVELS IN A FILE, not in argv. A single argument is capped
        # at 128 KiB on Linux, and the overflow cases here are deliberately
        # larger than that -- an argv-carried body would have made those cases
        # fail as "the provider could not be started", which is a different
        # ending than the one under test.
        carried = os.path.join(self.home, "provider-says.txt")
        with open(carried, "w", encoding="utf-8") as handle:
            handle.write(says)
        program = (
            "import sys, time\n"
            "body = open(sys.argv[1], encoding='utf-8').read()\n"
            "count = int(sys.argv[2])\n"
            "size = max(1, (len(body) + count - 1) // count)\n"
            "for at in range(0, len(body), size):\n"
            "    sys.stdout.write(body[at:at + size])\n"
            "    sys.stdout.flush()\n"
            "    time.sleep(0.001)\n"
            "if int(sys.argv[4]):\n"
            "    sys.stderr.write(body)\n"
            "raise SystemExit(int(sys.argv[3]))\n")

        def run(argv, **options):
            if argv[0] == claude_agent.PROVIDER_PROGRAM:
                self.submit_proposal()
                self.write(os.path.join(options["cwd"], "harness.py"),
                           "print('now covered')\n")
                argv = [sys.executable, "-c", program, carried, str(chunks),
                        str(status), "1" if also_stderr else "0"]
            else:
                argv = [sys.executable, "-c", "raise SystemExit(%d)" % verify]
            return subprocess.run(argv, **options)

        return run

    LINGERS = 20.0

    def outliving(self, *, says, status, leader_sleeps=0.0):
        """A real child that leaves a DESCENDANT holding stdout, then exits.

        This is W55360 review (2026-09-01T03:35:56Z) [P1] as a fixture, and
        the shape matters: the leader writes its record and starts a
        `subprocess.Popen` it never waits for. The descendant INHERITS the
        write end of the adapter's pipe, so EOF cannot arrive while it lives —
        and it lives `LINGERS` seconds, an order longer than the adapter is
        allowed to wait for it.

        THE DESCENDANT WRITES THE MARKER, on purpose. Its bytes really are
        retained by the drain, which is what makes this more than a timing
        case: the record the adapter holds contains the marker, is PARTIAL,
        and must still publish nothing but one of this module's own words.
        """
        carried = os.path.join(self.home, "provider-says.txt")
        with open(carried, "w", encoding="utf-8") as handle:
            handle.write(says)
        descendant = os.path.join(self.home, "descendant.py")
        self.write(descendant,
                   "import sys, time\n"
                   "sys.stdout.write(sys.argv[1])\n"
                   "sys.stdout.flush()\n"
                   "time.sleep(float(sys.argv[2]))\n")
        program = (
            "import subprocess, sys, time\n"
            "sys.stdout.write(open(sys.argv[1], encoding='utf-8').read())\n"
            "sys.stdout.flush()\n"
            "subprocess.Popen([sys.executable, sys.argv[2], sys.argv[3],\n"
            "                  sys.argv[4]])\n"
            "time.sleep(float(sys.argv[5]))\n"
            "raise SystemExit(int(sys.argv[6]))\n")

        def run(argv, **options):
            if argv[0] == claude_agent.PROVIDER_PROGRAM:
                self.submit_proposal()
                self.write(os.path.join(options["cwd"], "harness.py"),
                           "print('now covered')\n")
                argv = [sys.executable, "-c", program, carried, descendant,
                        f"{self.MARKER}-from-a-descendant", str(self.LINGERS),
                        str(leader_sleeps), str(status)]
            else:
                argv = [sys.executable, "-c", "raise SystemExit(0)"]
            return subprocess.run(argv, **options)

        return run

    def turned(self, **operands):
        agent = ClaudeAgent(run=self.speaking(**operands), home=self.scratch)
        return agent.work({"contract": "t"}, list(DECLARED))

    def published(self):
        """Every byte this turn made host-visible, as one blob."""
        found = []
        for base, _directories, files in os.walk(self.proposal()):
            for name in sorted(files):
                with open(os.path.join(base, name), "rb") as handle:
                    found.append(handle.read())
        return b"".join(found)

    def document(self, reason, **members):
        """The structured record, with the marker in every other part."""
        body = {"terminal_reason": reason,
                "is_error": True,
                "duration_api_ms": 0,
                "result": self.MARKER,
                f"{self.MARKER}-member": {"nested": self.MARKER}}
        body.update(members)
        return json.dumps(body)

    def clean(self, answered):
        """No marker anywhere host-visible or returned, ever."""
        self.assertNotIn(self.MARKER.encode("ascii"), self.published())
        self.assertNotIn(self.MARKER, answered["recap"])

    # -- the one value the evidence earned -----------------------------------

    def test_the_observed_api_error_becomes_the_adapter_word(self):
        """The whole point of the Work, end to end through a real child."""
        answered = self.turned(says=self.document("api_error"), status=1,
                               chunks=4)
        self.assertEqual(self.result()["provider"]["failure_reason"],
                         "api-error")
        self.assertEqual(self.result()["disposition"], "provider-failed")
        self.assertEqual(answered["disposition"], "unable")
        self.clean(answered)

    def test_the_providers_own_spelling_never_reaches_a_sink(self):
        """`api_error` earns `api-error`, and the underscore form is not what
        gets written down. A published raw spelling would be a one-value
        passthrough, which is the thing the closed map exists to not be."""
        answered = self.turned(says=self.document("api_error"), status=1)
        self.assertNotIn(b"api_error", self.published())
        self.assertNotIn("api_error", answered["recap"])
        self.assertIn("api-error", self.result()["why"])

    def test_the_mapped_word_reaches_the_recap_and_the_status_survives(self):
        answered = self.turned(says=self.document("api_error"), status=7)
        self.assertIn("api-error", answered["recap"])
        self.assertIn("the provider exited 7", self.result()["why"])
        self.assertEqual(self.result()["provider"]["status"], 7)

    # -- everything else is one word ----------------------------------------

    def test_every_unusable_record_is_unclassified_and_says_nothing_more(self):
        """One case per way the document can fail to earn a word.

        Each carries the marker, and each must publish the SAME word: telling
        these apart in the record would be publishing a parser's reading of
        untrusted bytes.
        """
        marker = self.MARKER
        cases = {
            "an unknown reason": self.document(f"{marker}-unknown"),
            "no reason at all": json.dumps({"result": marker}),
            "a non-string reason": self.document(None),
            "a reason that is a document": json.dumps(
                {"terminal_reason": {"kind": marker}}),
            "a non-object root": json.dumps([{"terminal_reason": "api_error"},
                                             marker]),
            "malformed json": '{"terminal_reason": "api_error", ' + marker,
            "trailing data": ('{"terminal_reason": "api_error"} '
                              '{"second": "%s"}' % marker),
            # BOTH ORDERS, and the second is the one that makes the guard
            # load-bearing: `json.loads` keeps the LAST of two equal keys, so
            # a document whose duplicate resolves to the earned value would
            # publish `api-error` if the check were dropped.
            "a duplicated reason, marker last":
                ('{"terminal_reason": "api_error", '
                 '"terminal_reason": "%s"}' % marker),
            "a duplicated reason, the earned value last":
                ('{"terminal_reason": "%s", '
                 '"terminal_reason": "api_error"}' % marker),
            "nothing at all": "",
            "not json at all": marker,
            # PYTHON'S EXTENSIONS ARE NOT THE GRAMMAR. `json.loads` accepts
            # `NaN` and the infinities; JSON does not, so neither does this.
            "a non-standard constant":
                '{"terminal_reason": "api_error", "%s": NaN}' % marker,
            # AND A DOCUMENT INSIDE THE CEILING THE PARSER STILL CANNOT
            # FINISH: bytes were bounded, recursion was not.
            "nesting the parser cannot finish":
                ('{"terminal_reason": "api_error", "%s": ' % marker
                 + "[" * 30000 + "]" * 30000 + "}"),
        }
        for why, says in cases.items():
            with self.subTest(record=why):
                self.setUp()
                answered = self.turned(says=says, status=1, chunks=3)
                self.assertEqual(
                    self.result()["provider"]["failure_reason"],
                    "unclassified", why)
                self.clean(answered)

    def test_invalid_utf8_is_unclassified_rather_than_replaced(self):
        """Decoded strictly, so an undecodable record cannot become a
        different record by substitution."""
        agent = ClaudeAgent(run=self.provider(status=1), home=self.scratch)
        self.assertEqual(
            claude_agent._failure_reason(
                b'{"terminal_reason": "api_error", "x": "\xff\xfe"}',
                partial=False),
            "unclassified")
        # AND THE VALID FORM OF THE SAME DOCUMENT STILL EARNS ITS WORD, so the
        # case above is about the bytes rather than about the members.
        self.assertEqual(
            claude_agent._failure_reason(
                b'{"terminal_reason": "api_error", "x": "ok"}',
                partial=False),
            "api-error")
        del agent

    def test_pythons_non_standard_constants_are_not_json(self):
        """W55360 review (2026-09-01T03:35:56Z) [P1]: the parser was strict
        about duplicates and permissive about the grammar.

        `NaN`, `Infinity` and `-Infinity` are Python extensions and are not
        JSON. A record carrying one used to earn `api-error` — the adapter
        called a document well-formed that the approved rule says is
        unusable, which makes the classification the provider's choice rather
        than this module's.
        """
        for literal in ("NaN", "Infinity", "-Infinity", "[NaN]",
                        '{"nested": Infinity}'):
            with self.subTest(constant=literal):
                record = ('{"terminal_reason": "api_error", "x": %s}'
                          % literal).encode("utf-8")
                self.assertEqual(
                    claude_agent._failure_reason(record, partial=False),
                    "unclassified")
        # AND THE SAME DOCUMENT WITH A REAL NUMBER STILL EARNS ITS WORD, so
        # the cases above are about the grammar rather than about the member.
        self.assertEqual(
            claude_agent._failure_reason(
                b'{"terminal_reason": "api_error", "x": 0}', partial=False),
            "api-error")

    def test_a_record_the_parser_cannot_finish_is_unclassified(self):
        """The same review's second half: `_failure_reason` was not TOTAL.

        A record well inside the 64 KiB ceiling can still exhaust the decoder's
        recursion, and `RecursionError` is not a `ValueError` — so a provider
        could fault the worker from inside the function whose whole contract is
        to answer one of two words. The bound on bytes was never a bound on
        parser depth, and this is the shape that shows the difference.
        """
        depth = 30000
        record = ('{"terminal_reason": "api_error", "x": '
                  + "[" * depth + "]" * depth + "}").encode("utf-8")
        self.assertLess(len(record), claude_agent.MAX_PROVIDER_RECORD)
        self.assertEqual(
            claude_agent._failure_reason(record, partial=False),
            "unclassified")

    # -- the boundedness, and that it is a bound on MEMORY not on the child --

    def test_a_flood_is_drained_to_the_end_and_retained_bounded(self):
        """The two properties together, against a real child.

        A provider writing far more than the ceiling must neither wedge on a
        full pipe nor make this process hold what it wrote. So the child emits
        several times `MAX_PROVIDER_RECORD`, the turn still completes, and the
        retained record is measured directly at the seam.
        """
        flood = self.MARKER * ((claude_agent.MAX_PROVIDER_RECORD * 3)
                               // len(self.MARKER))
        self.assertGreater(len(flood), claude_agent.MAX_PROVIDER_RECORD * 2)
        agent = ClaudeAgent(run=self.speaking(says=flood, status=1, chunks=16),
                            home=self.scratch)
        status, record, partial = agent._ran_provider(
            [claude_agent.PROVIDER_PROGRAM], cwd=self.scratch, seconds=60,
            env={"HOME": self.scratch, "PATH": "/usr/bin:/bin"})
        self.assertEqual(status, 1)
        self.assertTrue(partial, "the overflow was not noticed")
        self.assertLessEqual(len(record), claude_agent.MAX_PROVIDER_RECORD)
        self.assertEqual(_failure := claude_agent._failure_reason(
            record, partial=partial), "unclassified")
        del _failure

    def test_a_partial_record_is_unclassified_even_when_it_parses(self):
        """The guard on its own, with the parser deliberately unable to help.

        Every end-to-end flood case below also fails to PARSE, so none of them
        can tell whether the partial check is doing anything. This hands
        `_failure_reason` a perfectly good `api_error` document and the
        partial flag, which is the only shape that isolates it: the stream was
        not proved whole, so what survived is not known to be the whole
        record, and a prefix that happens to parse is not a document the
        provider sent.

        BOTH WAYS OF BEING PARTIAL ARRIVE HERE AS THIS ONE FLAG -- bytes
        dropped at the ceiling, and a stream whose EOF never came because a
        provider descendant still held the write end.
        """
        earned = json.dumps({"terminal_reason": "api_error"}).encode("utf-8")
        self.assertEqual(
            claude_agent._failure_reason(earned, partial=False),
            "api-error")
        self.assertEqual(
            claude_agent._failure_reason(earned, partial=True),
            "unclassified")

    def test_a_flood_beginning_with_a_good_record_is_unclassified(self):
        """Overflow is not a reason to trust the prefix.

        A provider that emitted a valid `api_error` document and then a
        megabyte of anything else has not sent one document, and reassembling
        the readable part would be this module deciding which bytes counted.
        """
        says = (self.document("api_error")
                + self.MARKER * claude_agent.MAX_PROVIDER_RECORD)
        answered = self.turned(says=says, status=1, chunks=32)
        self.assertEqual(self.result()["provider"]["failure_reason"],
                         "unclassified")
        self.clean(answered)

    def test_a_descendant_holding_stdout_cannot_outlive_the_bound(self):
        """W55360 review (2026-09-01T03:35:56Z) [P1], at the seam.

        EOF arrives when the LAST writer closes the descriptor, and the
        provider's own children are writers it never told this adapter about.
        The reader used to wait for that EOF with no deadline, so a leader
        that spawned something long-lived and exited wedged the worker AFTER
        `self._run` had returned — past the one bound, `PROVIDER_SECONDS`,
        that was supposed to cover this.

        So the assertion is a CLOCK as much as a word: the call returns while
        the descendant is still alive and still holding the pipe.
        """
        self.assertGreater(self.LINGERS,
                           claude_agent.PROVIDER_DRAIN_SECONDS + 5,
                           "the fixture must outlive the bound under test")
        agent = ClaudeAgent(
            run=self.outliving(says=self.document("api_error"), status=1),
            home=self.scratch)
        began = time.monotonic()
        status, record, partial = agent._ran_provider(
            [claude_agent.PROVIDER_PROGRAM], cwd=self.scratch, seconds=600,
            env={"HOME": self.scratch, "PATH": "/usr/bin:/bin"})
        elapsed = time.monotonic() - began
        self.assertEqual(status, 1)
        self.assertLess(elapsed, claude_agent.PROVIDER_DRAIN_SECONDS + 5,
                        "the reader waited on a descendant's descriptor")
        self.assertTrue(partial, "an unfinished stream was called whole")
        self.assertEqual(claude_agent._failure_reason(record, partial=partial),
                         "unclassified")

    def test_a_descendant_holding_stdout_publishes_only_the_fallback(self):
        """End to end, and the retained bytes really do carry the marker.

        The document the LEADER wrote parses and would have earned a word.
        It does not get one, because a stream that never proved it finished is
        a prefix of a record rather than a record — the same rule the ceiling
        is under, arrived at the other way.
        """
        agent = ClaudeAgent(
            run=self.outliving(says=self.document("api_error"), status=1),
            home=self.scratch)
        began = time.monotonic()
        answered = agent.work({"contract": "t"}, list(DECLARED))
        elapsed = time.monotonic() - began
        self.assertLess(elapsed, claude_agent.PROVIDER_DRAIN_SECONDS + 5)
        self.assertEqual(self.result()["provider"]["failure_reason"],
                         "unclassified")
        self.assertEqual(answered["disposition"], "unable")
        self.clean(answered)

    def test_a_timed_out_provider_with_a_descendant_still_ends(self):
        """The same hazard, reached from the timeout path.

        `subprocess.run` kills its DIRECT child and nothing else, so a
        provider that timed out can leave exactly the same inherited writer
        behind. The bound has to be in the `finally`, which is where the
        reader's clock is started, or the failing turn hangs instead.
        """
        agent = ClaudeAgent(
            run=self.outliving(says=self.document("api_error"), status=1,
                               leader_sleeps=self.LINGERS),
            home=self.scratch)
        began = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            agent._ran_provider([claude_agent.PROVIDER_PROGRAM],
                                cwd=self.scratch, seconds=1,
                                env={"HOME": self.scratch,
                                     "PATH": "/usr/bin:/bin"})
        elapsed = time.monotonic() - began
        self.assertLess(elapsed, claude_agent.PROVIDER_DRAIN_SECONDS + 6)

    # -- the streams that did not move --------------------------------------

    def test_a_success_publishes_no_reason_and_none_of_the_marker(self):
        """A clean turn writes its structured record too, and none of it is
        read into anything published -- the field is null rather than a word
        readers learn to ignore."""
        answered = self.turned(says=self.document("api_error"), status=0)
        self.assertEqual(answered["disposition"], "completed")
        self.assertIsNone(self.result()["provider"]["failure_reason"])
        self.clean(answered)

    def test_the_provider_stderr_is_still_never_read(self):
        """The child above writes the marker to BOTH streams. Stdout is read,
        bounded and discarded; stderr is not opened at all, and that half of
        W39357 is untouched by this Work."""
        answered = self.turned(says=self.document("api_error"), status=1,
                               also_stderr=True)
        self.clean(answered)
        self.assertEqual(self.result()["provider"]["failure_reason"],
                         "api-error")

    def test_the_verification_streams_are_still_devnull(self):
        """W55360 must not weaken the sharper half: verification is
        provider-EDITED code with the same credential mount readable."""
        agent = ClaudeAgent(run=self.speaking(says=self.document("api_error"),
                                              status=0),
                            home=self.scratch)
        calls = []
        held = agent._run

        def watched(argv, **options):
            calls.append((list(argv), dict(options)))
            return held(argv, **options)

        agent._run = watched
        agent.work({"contract": "t"}, list(DECLARED))
        _argv, options = next(
            (argv, options) for argv, options in calls
            if argv[0] != claude_agent.PROVIDER_PROGRAM)
        self.assertIs(options["stdout"], subprocess.DEVNULL)
        self.assertIs(options["stderr"], subprocess.DEVNULL)

    def test_the_map_is_closed_and_matched_by_equality(self):
        """No prefix, no substring, no pattern. A near miss is a miss."""
        self.assertEqual(claude_agent.PROVIDER_FAILURE_REASONS,
                         {"api_error": "api-error"})
        for near in ("api_error ", " api_error", "api_errors", "API_ERROR",
                     "an api_error occurred", "api-error"):
            with self.subTest(reason=near):
                self.assertEqual(
                    claude_agent._failure_reason(
                        json.dumps({"terminal_reason": near}).encode("utf-8"),
                        partial=False),
                    "unclassified")


class TheCredentialIsLinkedAndNeverRead(AdapterCase):

    def test_the_providers_credential_path_points_at_the_mounted_slot(self):
        self.worked(edits={"harness.py": "print('now covered')\n"})
        _argv, options = next((argv, options) for argv, options in self.calls
                              if argv[0] == claude_agent.PROVIDER_PROGRAM)
        link = os.path.join(options["env"]["HOME"], ".claude",
                            ".credentials.json")
        self.assertTrue(os.path.islink(link), link)
        self.assertEqual(os.readlink(link), self.slot)

    def test_the_bearer_bytes_are_never_opened(self):
        """THE PROPERTY, measured rather than asserted about intent.

        The slot is replaced by a directory, which makes any attempt to READ
        it fail — and the turn still completes, because this adapter only ever
        writes a path.
        """
        os.unlink(self.slot)
        os.makedirs(self.slot)
        answered = self.worked(edits={"harness.py": "print('covered')\n"})
        self.assertEqual(answered["disposition"], "completed")

    def test_an_absent_credential_refuses_rather_than_falling_back(self):
        """The finding forbids a home-directory or ambient default."""
        os.unlink(self.slot)
        with self.assertRaises(TaskRefusal) as refused:
            self.worked(edits={"harness.py": "print('covered')\n"})
        self.assertIn("no home-directory or ambient fallback",
                      str(refused.exception))

    def test_an_unreadable_credential_refuses_before_the_provider_runs(self):
        """W52800, and it is the case that would have saved three attempts.

        THE OLD GUARD WAS `os.path.exists`, which is a `stat` -- so a slot
        delivered at a mode this container's fixed uid cannot open passed it,
        was symlinked into the private home, and became a provider that
        printed `Not logged in` and exited 1. The manager's mode was the
        defect and is corrected there; this is the half that makes the same
        failure SAY WHAT IT IS instead of arriving three layers away from its
        cause.

        MISSING AND UNREADABLE ARE DIFFERENT REFUSALS, because they are
        different operator actions: one is a delivery that did not happen, the
        other is a delivery whose permissions do not admit this runtime.

        THAT THE CHECK ITSELF READS NOTHING is already the property
        `test_the_bearer_bytes_are_never_opened` measures, by replacing the
        slot with a directory and requiring the turn to complete: `os.access`
        answers for the effective identity without a descriptor, so that case
        still passes with this guard in place.
        """
        os.chmod(self.slot, 0o000)
        self.addCleanup(os.chmod, self.slot, 0o600)

        with self.assertRaises(TaskRefusal) as refused:
            self.worked(edits={"harness.py": "print('covered')\n"})

        self.assertIn("cannot READ its credential", str(refused.exception))
        self.assertNotIn("no home-directory or ambient fallback",
                         str(refused.exception))
        # AND NO PROVIDER RAN. The refusal is before the launch, which is the
        # whole point: an unreadable delivery must not become a provider
        # failure whose diagnostic may not be published.
        self.assertEqual(
            [argv for argv, _options in self.calls
             if argv and argv[0] == claude_agent.PROVIDER_PROGRAM], [],
            "the provider was launched with a credential it cannot read")

    def test_no_bearer_reaches_the_argv_or_the_result(self):
        self.worked(edits={"harness.py": "print('now covered')\n"})
        rendered = json.dumps(self.result()) + json.dumps(
            [argv for argv, _options in self.calls])
        self.assertNotIn("not-a-credential", rendered)

    def test_a_provider_created_link_cannot_copy_the_bearer_to_the_proposal(
            self):
        """The provider controls the candidate after the trusted source-copy
        check. Its tree must be revalidated before diffing or publication, or
        a link can turn the fixed credential mount into an output source."""
        def run(argv, **options):
            if argv[0] == claude_agent.PROVIDER_PROGRAM:
                self.submit_proposal()
                os.symlink(self.slot,
                           os.path.join(options["cwd"], "credential-copy"))
                return subprocess.CompletedProcess(argv, 0, b"", b"")
            return subprocess.CompletedProcess(argv, 0, b"ok\n", b"")

        agent = ClaudeAgent(run=run, home=self.scratch)
        try:
            agent.work({"contract": "the frozen task"}, list(DECLARED))
        except TaskRefusal:
            return
        copied = self.proposal("candidate", "credential-copy")
        self.assertFalse(os.path.exists(copied), copied)
        for name in ("change.patch", "result.json", "verification.txt"):
            with open(self.proposal(name), encoding="utf-8") as handle:
                self.assertNotIn("not-a-credential", handle.read(), name)

    def test_verification_cannot_swap_a_checked_parent_for_the_credential_root(
            self):
        """Validation must remain true through the final candidate read.

        Verification executes code from the provider-edited candidate after
        `_checked_tree` and `_diff`, but before `_publish`.  `O_NOFOLLOW` on
        the final file does not protect an intermediate directory component,
        so replacing that directory with a link can redirect the later open
        into the mounted credential root.
        """
        def run(argv, **options):
            nested = os.path.join(options["cwd"], "nested")
            if argv[0] == claude_agent.PROVIDER_PROGRAM:
                self.submit_proposal()
                self.write(os.path.join(nested, "claude"), "ordinary\n")
            else:
                shutil.rmtree(nested)
                os.symlink(self.credentials, nested)
            return subprocess.CompletedProcess(argv, 0, b"", b"")

        agent = ClaudeAgent(run=run, home=self.scratch)
        with self.assertRaises(TaskRefusal):
            agent.work({"contract": "the frozen task"}, list(DECLARED))
        copied = self.proposal("candidate", "nested", "claude")
        if os.path.exists(copied):
            with open(copied, encoding="utf-8") as handle:
                self.assertNotIn("not-a-credential", handle.read())

    def test_verification_cannot_replace_checked_file_bytes_with_the_credential(
            self):
        """Revalidation must hold CONTENT, not only path shape.

        The verification program runs after `_diff` measures the candidate and
        before `_publish` reads it.  Replacing an already-checked regular
        file's bytes therefore needs no link at all: a path-only revalidation
        accepts the file and publishes bytes that neither `change.patch` nor
        `changed_paths` measured.  The mounted credential makes that evidence
        mismatch a disclosure boundary as well as an integrity failure.
        """
        def run(argv, **options):
            nested = os.path.join(options["cwd"], "nested")
            target = os.path.join(nested, "claude")
            if argv[0] == claude_agent.PROVIDER_PROGRAM:
                self.submit_proposal()
                self.write(target, "ordinary\n")
                self.write(os.path.join(options["cwd"], "harness.py"),
                           "print('now covered')\n")
            else:
                shutil.copyfile(self.slot, target)
            return subprocess.CompletedProcess(argv, 0, b"", b"")

        agent = ClaudeAgent(run=run, home=self.scratch)
        with self.assertRaises(TaskRefusal):
            agent.work({"contract": "the frozen task"}, list(DECLARED))
        self.assertFalse(os.path.exists(self.proposal()), self.proposal())

    def test_verification_cannot_replace_its_capture_with_the_credential(self):
        """Capture state must not be reachable by the verification command.

        The reviewer's regression (2026-08-29T22:18:55Z [P1]) ran the attack
        against the `capture-*/stdout` pathname the first round created inside
        the candidate: unlink it once its descriptor is open, put a link to
        the credential there, and the bounded reader — which reopened the NAME
        — transcribed the bearer.

        The adapter now captures NOTHING at all, so the case asserts the
        strongest form of what it started as: the child sees no capture
        pathname anywhere it can reach, and the swap it can still attempt
        against any pathname it does find cannot reach the transcript. The
        credential assertion is the reviewer's, unchanged through three
        rounds of remedy.
        """
        visible = []

        def run(argv, **options):
            if argv[0] == claude_agent.PROVIDER_PROGRAM:
                self.submit_proposal()
                self.write(os.path.join(options["cwd"], "harness.py"),
                           "print('now covered')\n")
                return subprocess.CompletedProcess(argv, 0, b"", b"")
            # NOTHING NAMED IS LEFT FOR IT, in its own working directory or in
            # the adapter's private scratch — which the same-uid child could
            # have reached just as easily as its own cwd.
            for base in (options["cwd"], self.scratch):
                for where, directories, files in os.walk(base):
                    visible.extend(
                        os.path.join(where, name)
                        for name in directories + files
                        if name.startswith("capture-")
                        or name in ("stdout", "stderr"))
            # ...and the historical attack, against whatever it did find.
            for place in visible:
                os.unlink(place)
                os.symlink(self.slot, place)
            return subprocess.CompletedProcess(argv, 0, b"", b"")

        agent = ClaudeAgent(run=run, home=self.scratch)
        agent.work({"contract": "the frozen task"}, list(DECLARED))
        self.assertEqual(visible, [])
        with open(self.proposal("verification.txt"),
                  encoding="utf-8") as handle:
            transcript = handle.read()
        self.assertNotIn("not-a-credential", transcript)
        # THE TRANSCRIPT IS STILL A TRANSCRIPT. This asserted `"ok"` — the
        # child's own stdout — which is precisely what the 2026-08-30T04:01:29Z
        # finding says may not be there. What proves the file is not merely
        # empty is the evidence no child wrote.
        self.assertIn("$ python3 harness.py", transcript)
        self.assertIn("exit: 0", transcript)

    def test_verification_cannot_print_the_mounted_credential(self):
        """The transcript cannot trust provider-edited verification output.

        The frozen command runs code from the candidate the provider just
        edited, and that process can read the same fixed credential mount as
        the provider.  It therefore needs no pathname race to disclose the
        bearer: writing it to either captured stream is enough unless the
        verification boundary makes the mount unavailable or withholds the
        untrusted bytes from the proposal.

        THE REVIEWER'S CASE, RUN AGAINST A REAL CHILD. Its original form wrote
        the bearer to `options["stdout"]`, which was a file object while the
        adapter still captured. The remedy is that both streams are
        `subprocess.DEVNULL` — an operand only a real `subprocess.run` can
        honour — so the disclosure it models is performed by an actual process
        writing the actual bytes to its actual fd 1 and 2. The assertion is
        the reviewer's, unchanged and now stronger.
        """
        def run(argv, **options):
            if argv[0] == claude_agent.PROVIDER_PROGRAM:
                self.submit_proposal()
                self.write(os.path.join(options["cwd"], "harness.py"),
                           "print('now covered')\n")
                return subprocess.CompletedProcess(argv, 0, b"", b"")
            return subprocess.run(
                [sys.executable, "-c",
                 f"import sys;"
                 f"bearer = open({self.slot!r}, 'rb').read();"
                 f"sys.stdout.buffer.write(bearer);"
                 f"sys.stderr.buffer.write(bearer)"], **options)

        agent = ClaudeAgent(run=run, home=self.scratch)
        agent.work({"contract": "the frozen task"}, list(DECLARED))
        with open(self.proposal("verification.txt"), "rb") as handle:
            transcript = handle.read()
        self.assertNotIn(b"not-a-credential", transcript)

    def test_provider_stderr_cannot_print_the_mounted_credential(self):
        """A bounded provider diagnostic is still an untrusted secret sink.

        THE REVIEWER'S CASE, RUN AGAINST A REAL CHILD for the reason the case
        above gives, and EXTENDED TO THE SINK IT DID NOT NAME: `why` is what
        `recap` is composed from, so the interpolated diagnostic reached the
        worker's own `/output/output.json` as well as `result.json`.
        """
        def run(argv, **options):
            self.assertEqual(argv[0], claude_agent.PROVIDER_PROGRAM)
            return subprocess.run(
                [sys.executable, "-c",
                 f"import sys;"
                 f"sys.stderr.buffer.write("
                 f"open({self.slot!r}, 'rb').read());"
                 f"raise SystemExit(3)"], **options)

        agent = ClaudeAgent(run=run, home=self.scratch)
        answered = agent.work({"contract": "the frozen task"}, list(DECLARED))
        with open(self.proposal("result.json"), "rb") as handle:
            result = handle.read()
        self.assertNotIn(b"not-a-credential", result)
        self.assertNotIn("not-a-credential", answered["recap"])


class TheCheckedTreeIsProvedAtEveryComponent(AdapterCase):
    """W39357 review 2026-08-29T22:18:55Z [P1], as properties of the reader.

    The reviewer's own regressions drive the attack through `work`. These hold
    the two invariants that make it impossible, so a later change that keeps
    the attack out by accident still fails here.
    """

    def rooted(self):
        root = os.path.join(self.home, "rooted")
        self.write(os.path.join(root, "nested", "claude"), "ordinary\n")
        return root

    def test_an_intermediate_link_is_refused_rather_than_followed(self):
        root = self.rooted()
        self.assertEqual(claude_agent._read_under(root, "nested/claude", "t"),
                         b"ordinary\n")
        shutil.rmtree(os.path.join(root, "nested"))
        os.symlink(self.credentials, os.path.join(root, "nested"))
        with self.assertRaises(TaskRefusal) as refused:
            claude_agent._read_under(root, "nested/claude", "t")
        self.assertIn("without following a link", str(refused.exception))

    def test_a_final_link_is_refused_rather_than_followed(self):
        root = self.rooted()
        os.unlink(os.path.join(root, "nested", "claude"))
        os.symlink(self.slot, os.path.join(root, "nested", "claude"))
        with self.assertRaises(TaskRefusal):
            claude_agent._read_under(root, "nested/claude", "t")

    def test_a_swapped_tree_refuses_before_one_output_byte_is_written(self):
        """`_open_under` makes each read safe on its own; the revalidation
        after the payload's own command is what keeps a refusal from landing
        part-way through a published proposal."""
        def run(argv, **options):
            nested = os.path.join(options["cwd"], "nested")
            if argv[0] == claude_agent.PROVIDER_PROGRAM:
                self.submit_proposal()
                self.write(os.path.join(nested, "claude"), "ordinary\n")
            else:
                shutil.rmtree(nested)
                os.symlink(self.credentials, nested)
            return subprocess.CompletedProcess(argv, 0, b"", b"")

        agent = ClaudeAgent(run=run, home=self.scratch)
        with self.assertRaises(TaskRefusal):
            agent.work({"contract": "the frozen task"}, list(DECLARED))
        self.assertFalse(os.path.exists(self.proposal()), self.proposal())


class TheMeasuredBytesAreWhatGetPublished(AdapterCase):
    """W39357 review 2026-08-29T22:51:53Z [P1], as properties.

    The reviewer's regression drives the mutation through `work`. These hold
    the rule around it: what verification may do, what it may not, and what
    the ceilings still cover once untrusted code has run.
    """

    def verifying(self, act):
        """A provider that edits, then a verification command that does
        `act` in the candidate."""
        def run(argv, **options):
            if argv[0] == claude_agent.PROVIDER_PROGRAM:
                self.submit_proposal()
                self.write(os.path.join(options["cwd"], "harness.py"),
                           "print('now covered')\n")
            else:
                act(options["cwd"])
            return subprocess.CompletedProcess(argv, 0, b"", b"")
        return ClaudeAgent(run=run, home=self.scratch)

    def test_a_verification_that_grows_a_checked_file_is_refused(self):
        """Appending needs no link and no new inode, and it makes the patch an
        account of bytes the proposal does not carry."""
        def grow(cwd):
            with open(os.path.join(cwd, "harness.py"), "a") as handle:
                handle.write("# and one more line\n")

        with self.assertRaises(TaskRefusal) as refused:
            self.verifying(grow).work({"contract": "t"}, list(DECLARED))
        self.assertIn("changed at harness.py", str(refused.exception))
        self.assertFalse(os.path.exists(self.proposal()))

    def test_a_verification_that_deletes_a_checked_file_is_refused(self):
        with self.assertRaises(TaskRefusal):
            self.verifying(
                lambda cwd: os.unlink(os.path.join(cwd, "preflight.py"))
            ).work({"contract": "t"}, list(DECLARED))
        self.assertFalse(os.path.exists(self.proposal()))

    def test_a_verification_that_only_adds_is_not_a_fault(self):
        """A command that leaves a cache behind has invalidated nobody's
        evidence: what it added was never measured and is never published."""
        answered = self.verifying(
            lambda cwd: self.write(os.path.join(cwd, "__pycache__", "x.pyc"),
                                   "bytecode\n")
        ).work({"contract": "t"}, list(DECLARED))
        self.assertEqual(answered["disposition"], "completed")
        self.assertEqual(sorted(os.listdir(self.proposal("candidate"))),
                         ["harness.py", "preflight.py"])

    def test_what_verification_adds_is_counted_against_the_ceiling(self):
        """A fixed list could not see what ran AFTER it, so the bound the
        module advertises stopped applying at exactly the moment untrusted
        code did."""
        held = claude_agent.MAX_SOURCE_ENTRIES
        claude_agent.MAX_SOURCE_ENTRIES = 2
        self.addCleanup(setattr, claude_agent, "MAX_SOURCE_ENTRIES", held)
        with self.assertRaises(TaskRefusal) as refused:
            self.verifying(
                lambda cwd: os.mkdir(os.path.join(cwd, "one-more-entry"))
            ).work({"contract": "t"}, list(DECLARED))
        self.assertIn("exceeds this adapter's bound", str(refused.exception))

    def test_a_link_verification_leaves_behind_is_refused_by_the_fresh_walk(
            self):
        with self.assertRaises(TaskRefusal):
            self.verifying(
                lambda cwd: os.symlink(self.slot,
                                       os.path.join(cwd, "late-link"))
            ).work({"contract": "t"}, list(DECLARED))
        self.assertFalse(os.path.exists(self.proposal()))

    def test_the_published_bytes_are_the_bytes_the_patch_describes(self):
        """The positive half, so the rule is not only proved by refusals."""
        self.worked(edits={"harness.py": "print('now covered')\n"})
        with open(self.proposal("candidate", "harness.py"),
                  encoding="utf-8") as handle:
            published = handle.read()
        with open(self.proposal("change.patch"), encoding="utf-8") as handle:
            patch = handle.read()
        self.assertEqual(published, "print('now covered')\n")
        self.assertIn("+print('now covered')", patch)


class FailureIsHonest(AdapterCase):
    """Four ways a turn does not produce a useful result, and none of them may
    be reported as one."""

    def ended(self, **operands):
        answered = self.worked(**operands)
        return answered["disposition"], self.result()["disposition"]

    def test_a_provider_that_exits_nonzero_is_not_completed(self):
        self.assertEqual(self.ended(status=3),
                         ("unable", "provider-failed"))
        # THE STATUS, WHICH CAME FROM `wait`. This asserted that the
        # provider's own stderr appeared in `why` — which was the disclosure
        # W39357 review 2026-08-30T04:01:29Z [P1] found, so the assertion had
        # to go with it. What replaces it is that the failure is still named
        # exactly, and `NoChildStreamByteReachesTheProposal` holds the other
        # half: a real shouting provider reaches neither `why` nor `recap`.
        self.assertIn("the provider exited 3", self.result()["why"])

    def test_a_provider_that_never_started_is_not_completed(self):
        self.assertEqual(self.ended(missing=True),
                         ("unable", "provider-failed"))

    def test_a_provider_that_did_not_finish_is_not_completed(self):
        self.assertEqual(self.ended(timeout=True),
                         ("unable", "provider-failed"))

    def test_a_clean_turn_that_changed_nothing_is_not_completed(self):
        self.assertEqual(self.ended(), ("unable", "no-candidate"))

    def test_a_candidate_whose_verification_failed_is_not_completed(self):
        # This descriptor-layout fixture must not consume the enclosing
        # worker image's topology marker or trusted Job layout selection.
        self.enterContext(mock.patch.object(ClaudeAgent, "LAYOUT_DOCUMENT",
                                            os.path.join(self.home, "no-layout-selection")))
        self.enterContext(mock.patch.object(ClaudeAgent, "LAYOUT_MARKER",
                                            os.path.join(self.home, "no-layout-marker")))
        self.assertEqual(
            self.ended(edits={"harness.py": "raise SystemExit(1)\n"},
                       verify=1),
            ("unable", "verification-failed"))

    def test_a_failed_turn_still_publishes_the_required_output(self):
        """The declaration says the proposal is required, and the worker
        refuses an answer that reports a required output absent. So a failure
        writes the tree and says what happened in it."""
        self.worked(status=3)
        self.assertTrue(os.path.isdir(self.proposal()))
        self.assertTrue(os.path.exists(self.proposal("result.json")))

    # -- W321528: a failure reports the bound it actually failed under ------

    def test_a_timed_out_turn_names_one_bound_in_its_sentence_and_record(self):
        """What the two historic sealed results got wrong, reproduced in the
        shape that produced them: the `why` named the effective bound, the
        `seconds_bound` member named the constant, and the two were in the
        same document. They are one resolution now."""
        self.worked(timeout=True,
                    seen=self.launched(seconds=self.SELECTED_SECONDS))
        held = self.result()
        self.assertEqual(held["disposition"], "provider-failed")
        self.assertEqual(held["provider"]["failure_reason"],
                         claude_agent.PROVIDER_TIMED_OUT)
        self.assertEqual(held["provider"]["seconds_bound"],
                         self.SELECTED_SECONDS)
        self.assertEqual(held["provider"]["seconds_bound_source"],
                         claude_agent.JOB_SELECTED_BOUND)
        self.assertEqual(held["why"],
                         f"the provider did not finish within {self.SELECTED_SECONDS}s")

    def test_a_provider_that_never_started_still_reports_its_bound(self):
        """A turn with no child at all still ran under a ceiling, and the
        record says which -- an absent member here would be the one shape a
        reader cannot tell from a publisher that forgot."""
        self.worked(missing=True,
                    seen=self.launched(seconds=self.SELECTED_SECONDS))
        self.assertEqual(self.result()["provider"]["failure_reason"],
                         claude_agent.PROVIDER_START_ERROR)
        self.assertEqual(self.result()["provider"]["seconds_bound"],
                         self.SELECTED_SECONDS)
        self.assertEqual(self.result()["provider"]["seconds_bound_source"],
                         claude_agent.JOB_SELECTED_BOUND)

    def test_a_failed_verification_reports_the_bound_and_stays_unable(self):
        """A candidate WAS produced and the turn still failed. Reporting the
        real ceiling beside it changes neither fact."""
        answered = self.worked(edits={"harness.py": "raise SystemExit(1)\n"},
                               verify=1,
                               seen=self.launched(
                                   seconds=self.SELECTED_SECONDS))
        self.assertEqual(answered["disposition"], "unable")
        self.assertEqual(self.result()["disposition"], "verification-failed")
        self.assertEqual(self.result()["provider"]["seconds_bound"],
                         self.SELECTED_SECONDS)
        self.assertEqual(self.result()["provider"]["seconds_bound_source"],
                         claude_agent.JOB_SELECTED_BOUND)

    def test_the_verification_is_not_run_when_there_is_no_candidate(self):
        """A verification against an unchanged tree would pass and mean
        nothing; running it would manufacture evidence."""
        self.worked()
        self.assertEqual([argv for argv, _o in self.calls
                          if argv[0] != claude_agent.PROVIDER_PROGRAM], [])


class TheFrozenTaskIsAClosedDocument(AdapterCase):

    def refuses(self, document, expected):
        self.task(document)
        with self.assertRaises(TaskRefusal) as refused:
            self.worked()
        self.assertIn(expected, str(refused.exception))

    def test_an_absent_task_refuses(self):
        self.refuses(None, "no readable")

    def test_a_task_from_another_generation_refuses(self):
        # THE NEIGHBOURING GENERATION, whichever way it lies. This named `/2`
        # while the contract was `/1`; W71917 moved the contract to `/2`, so
        # the document from another generation is now `/1` -- the same test,
        # against a version this reader must still refuse rather than
        # downgrade to.
        self.refuses(dict(TASK, schema="baton.dogfood-task/1"),
                     "another generation")

    def test_an_extra_member_refuses(self):
        self.refuses(dict(TASK, alias="a second identity"), "unexpected alias")

    def test_a_missing_member_refuses(self):
        short = {name: value for name, value in TASK.items()
                 if name != "verification"}
        self.refuses(short, "missing verification")

    def test_a_task_identity_is_text_before_it_is_matched(self):
        """`str(7)` matches the identity regex, but a JSON number is not the
        versioned task's text identity and the sender already refuses it."""
        self.refuses(dict(TASK, task_id=7), "usable task identity")

    def test_a_verification_that_is_a_string_refuses(self):
        """There is no shell in this image, so a command this adapter would
        have to split is a command it cannot run."""
        self.refuses(dict(TASK, verification="python3 harness.py"),
                     "non-empty list of words")

    def test_a_source_root_other_than_the_fixed_one_refuses(self):
        """Review [P2]: containment was the wrong rule.

        `SOURCE_ROOT` was defined and never read, so the effective source was
        selected by the task payload while the module and the dossier both
        said the path is a constant. Any OTHER value is refused now, not only
        an escaping one — a sibling inside `/input` is exactly as much a
        payload-selected source as `../elsewhere` is.
        """
        for wrong in ("../elsewhere", "/etc", "a/../..", "..", "elsewhere",
                      "source/nested", ""):
            with self.subTest(source_root=wrong):
                self.refuses(dict(TASK, source_root=wrong),
                             "stages exactly 'source'"
                             if wrong else "bounded non-empty text")


class TheSourceCopyIsBoundedAndFollowsNoLink(AdapterCase):

    def test_a_link_in_the_staged_tree_refuses(self):
        os.symlink("/etc", os.path.join(self.source, "escape"))
        with self.assertRaises(TaskRefusal) as refused:
            self.worked()
        self.assertIn("link", str(refused.exception))

    def test_an_absent_source_tree_refuses(self):
        shutil.rmtree(self.source)
        with self.assertRaises(TaskRefusal) as refused:
            self.worked()
        self.assertIn("stages no source tree", str(refused.exception))

    def test_an_empty_source_tree_refuses(self):
        for name in os.listdir(self.source):
            os.unlink(os.path.join(self.source, name))
        with self.assertRaises(TaskRefusal) as refused:
            self.worked()
        self.assertIn("is empty", str(refused.exception))

    def test_a_tree_past_the_entry_bound_refuses(self):
        held = claude_agent.MAX_SOURCE_ENTRIES
        claude_agent.MAX_SOURCE_ENTRIES = 1
        self.addCleanup(setattr, claude_agent, "MAX_SOURCE_ENTRIES", held)
        with self.assertRaises(TaskRefusal) as refused:
            self.worked()
        self.assertIn("exceeds this adapter's bound", str(refused.exception))

    def test_staged_directories_count_against_the_entry_bound(self):
        """Review [P2], the other walk. A second party that counts differently
        from the walk it is checking is not proving the same thing."""
        os.mkdir(os.path.join(self.source, "one-more-entry"))
        held = claude_agent.MAX_SOURCE_ENTRIES
        claude_agent.MAX_SOURCE_ENTRIES = 2
        self.addCleanup(setattr, claude_agent, "MAX_SOURCE_ENTRIES", held)
        with self.assertRaises(TaskRefusal) as refused:
            self.worked()
        self.assertIn("exceeds this adapter's bound", str(refused.exception))

    def test_provider_created_directories_count_against_the_entry_bound(self):
        """The candidate bound covers directories as well as regular files."""
        held = claude_agent.MAX_SOURCE_ENTRIES
        claude_agent.MAX_SOURCE_ENTRIES = 2
        self.addCleanup(setattr, claude_agent, "MAX_SOURCE_ENTRIES", held)

        def run(argv, **options):
            if argv[0] == claude_agent.PROVIDER_PROGRAM:
                self.submit_proposal()
                os.mkdir(os.path.join(options["cwd"], "one-more-entry"))
                self.write(os.path.join(options["cwd"], "harness.py"),
                           "print('now covered')\n")
            return subprocess.CompletedProcess(argv, 0, b"", b"")

        agent = ClaudeAgent(run=run, home=self.scratch)
        with self.assertRaises(TaskRefusal) as refused:
            agent.work({"contract": "the frozen task"}, list(DECLARED))
        self.assertIn("exceeds this adapter's bound", str(refused.exception))


class TheAgentContractIsWholeAndTheWorkerOwnsTheRest(AdapterCase):

    def test_exactly_one_declared_output_is_honoured(self):
        agent = ClaudeAgent(run=self.provider(), home=self.scratch)
        for declared in ([], list(DECLARED) * 2, "not a list"):
            with self.subTest(declared=declared):
                with self.assertRaises(TaskRefusal):
                    agent.work({}, declared)

    def test_consider_declines_rather_than_inventing_a_decision(self):
        """This runtime is not entitled to be asked; the object still answers
        the whole contract rather than the reachable half."""
        answered = ClaudeAgent().consider({"contract": "anything"}, {})
        self.assertEqual(answered["decision"], "decline")
        self.assertEqual(sorted(answered),
                         ["contract_digest", "decision", "reason"])

    def test_the_adapter_publishes_no_completion_manifest(self):
        """`/output/output.json` is the WORKER's document, published after
        this returns. An adapter that wrote one would be publishing protocol
        identity from the least trusted thing in the container."""
        self.worked(edits={"harness.py": "print('now covered')\n"})
        self.assertFalse(os.path.exists(
            os.path.join(self.outputs, "output.json")))

    def test_this_module_imports_nothing_from_the_manager(self):
        """The image's whole isolation rule, held as a property of the source
        rather than as a comment."""
        import ast
        tree = ast.parse((WORKER / "claude_agent.py").read_text("utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for one in node.names:
                    self.assertFalse(one.name.startswith("baton_v12"))
            elif isinstance(node, ast.ImportFrom):
                self.assertFalse((node.module or "").startswith("baton_v12"))


class TheRecipeIsInspectableWithoutADaemon(unittest.TestCase):
    """What the image says about itself, read off the recipe."""

    def setUp(self):
        self.lines = [one.strip() for one
                      in (WORKER / "Dockerfile.claude").read_text(
                          "utf-8").splitlines()
                      if one.strip() and not one.strip().startswith("#")]

    def test_the_provider_version_is_pinned(self):
        self.assertIn("ARG CLAUDE_VERSION=2.1.351", self.lines)

    def test_the_entrypoint_is_the_reference_worker_with_the_agent_injected(
            self):
        self.assertIn('ENTRYPOINT ["python3", "/opt/baton/dogfood_entry.py"]',
                      self.lines)
        entry = (WORKER / "dogfood_entry.py").read_text("utf-8")
        self.assertIn("from baton_worker import main", entry)
        self.assertIn("main(agent=ClaudeAgent())", entry)

    def test_the_reviewed_worker_and_its_frozen_contract_travel(self):
        """W71917 widened the build context to `v12`, so every source path in
        the recipe is spelled from there. What travels is unchanged."""
        for copied in ("COPY worker/baton_worker.py /opt/baton/baton_worker.py",
                       "COPY worker/claude_agent.py /opt/baton/claude_agent.py",
                       "COPY worker/worker-control-1.0.schema.json \\"):
            self.assertIn(copied, self.lines)

    def test_the_program_the_git_profile_names_is_installed(self):
        """W71917: an image carrying the plan and not the program composes a
        vector it cannot run.

        Measured before it was written: the image built without this and
        `command -v git` answered nothing, so the Git profile's clone, detach
        and rev-parse steps would each have failed at the first one. The
        manager stays Git-agnostic and runs none of them, which is exactly why
        the program has to be HERE.
        """
        installs = [one for one in self.lines if "apt-get install" in one]
        self.assertEqual(len(installs), 1, self.lines)
        self.assertIn(" git ", installs[0])

    def test_the_profile_package_travels_under_its_own_name(self):
        """W71917: the worker's half of the source boundary has to be IN the
        image, and it arrives without creating a `baton_v12` namespace there.

        `claude_agent` imports it as a top-level package, which is the same
        name this line lands it under; an image that copied it to
        `/opt/baton/baton_v12/source_profiles` would be one `mkdir` away from
        the namespace the case below refuses.
        """
        self.assertIn(
            "COPY python/src/baton_v12/source_profiles /opt/baton/"
            "source_profiles", self.lines)

    def test_the_fixed_non_root_identity_matches_the_adapters_restriction(
            self):
        self.assertIn("USER 65532:65532", self.lines)

    def test_no_provider_credential_is_named_in_the_image(self):
        """ASSERTED OVER THE INSTRUCTIONS, not the file.

        `self.lines` is comment-stripped, and the first cut of this case was
        not: it read the whole recipe and failed on the paragraph that explains
        why `ENV ANTHROPIC_*` is absent. A case that a comment can fail is a
        case that says nothing about the image.
        """
        for line in self.lines:
            self.assertFalse(line.startswith("ENV ANTHROPIC"), line)
            self.assertNotIn("ANTHROPIC_API_KEY=", line)
            self.assertNotIn("ANTHROPIC_AUTH_TOKEN=", line)

    def test_the_retired_environment_transport_is_absent(self):
        for line in self.lines:
            self.assertNotIn("BATON_WORKER_", line)

    def copies(self):
        """Every COPY in the recipe as (sources, destination).

        CONTINUATIONS ARE JOINED FIRST. W71917 second review [P2]: the recipe
        carries one COPY split across two physical lines, and reading the
        lines separately made its last token a backslash -- so its destination
        was never asserted and its continuation was not a COPY at all and was
        skipped. A recipe check that a line break can silently switch off is
        not a check.
        """
        joined = []
        for line in self.lines:
            if joined and joined[-1].endswith("\\"):
                joined[-1] = joined[-1][:-1].rstrip() + " " + line
                continue
            joined.append(line)
        found = []
        for line in joined:
            if not line.startswith("COPY "):
                continue
            words = [one for one in line.split()[1:]
                     if not one.startswith("--")]
            self.assertGreaterEqual(len(words), 2, line)
            found.append((words[:-1], words[-1]))
        self.assertTrue(found)
        return found

    def test_what_the_image_takes_from_the_distribution_IMPORTS_NO_MANAGER(self):
        """The property the allowlist is a proxy for, held directly.

        W198667: a second permitted path is only safe because of what is IN it.
        A worker that can import the manager is a worker one bug away from
        holding the manager's capabilities, so the admitted module is checked
        for what it imports rather than for what it is called.

        W321776 ADDS THE THIRD NAME ON THE SAME RULE, and the check is a loop
        rather than a copy of itself: `verification_context` is the declared
        verification context BOTH holders decide -- this worker and the
        independent operator -- and two implementations of one contract is how
        a pair comes to disagree while each half believes it agreed. It imports
        `re` and nothing else, which is what admits it.
        """
        import ast

        # W384870 (owner 2026-10-30): the package of the checkout UNDER TEST,
        # never a developer's home.
        root = pathlib.Path(__file__).resolve().parents[2] / "src" / "baton_v12"
        for name, expected in (("attempt_log_format.py",
                                ["itertools", "json", "os", "stat"]),
                               ("verification_context.py", ["re"])):
            with self.subTest(module=name):
                tree = ast.parse((root / name).read_text())
                imported = set()
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        imported.update(one.name for one in node.names)
                    elif isinstance(node, ast.ImportFrom):
                        imported.add(node.module or "")
                self.assertEqual(sorted(imported), expected)

    def test_nothing_from_the_manager_is_copied_in(self):
        """The rule is about the MANAGER, and W71917 made that distinction
        load-bearing rather than incidental.

        This used to refuse the string `baton_v12` anywhere in a COPY, which
        was exact while nothing from that tree travelled at all. The profile
        package now does, and it is not the manager: it imports nothing from
        `baton_v12` and `baton_v12.worker_manager` imports nothing from it,
        which `tests/manager/test_source_boundary` holds in both directions.

        AN ALLOWLIST, NOT AN APPROXIMATION OF ONE. W71917 second review [P2]:
        the first correction named three manager directories, which is a
        denylist that a COPY of `attempts.py`, `offers.py` or any other module
        would have walked straight through while still violating the property
        this case states. So the permitted paths are NAMED and everything else
        under `baton_v12` is refused whatever it is called.

        W198667 ADDS THE SECOND NAME, and it is admitted on exactly the rule
        that admitted the first. `attempt_log_format` is the capture
        declaration format, which a worker WRITES and a manager READS -- two
        implementations of one format is how they drift -- and it imports
        `itertools`, `json`, `os` and `stat` and nothing from `baton_v12`. The
        case below holds that property directly rather than trusting the name,
        because a name is what the allowlist checks and the IMPORT GRAPH is
        what the rule is actually about.
        """
        allowed = ("python/src/baton_v12/worker_response.py", "python/src/baton_v12/provider_policy",
                   "python/src/baton_v12/source_profiles",
                   "python/src/baton_v12/attempt_log_format.py",
                   # W321776: THE THIRD NAME, admitted on the same rule and
                   # held by the import-graph case above. The declared
                   # verification context is what the worker and the
                   # independent operator must BOTH decide, and a contract each
                   # of them spelled separately is two rules that can disagree.
                   "python/src/baton_v12/verification_context.py")
        for sources, destination in self.copies():
            for source in sources:
                if "baton_v12" not in source:
                    continue
                self.assertIn(source, allowed,
                                 "the image copies material out of the "
                                 "manager's distribution that is not the "
                                 "profile package")
            # NOTHING LANDS UNDER THAT NAME. The source path may name the
            # distribution's layout; the destination may not create it, or the
            # worker could `import baton_v12` and hold the manager's
            # capabilities.
            self.assertNotIn("baton_v12", destination)

    def test_every_copy_lands_where_the_image_keeps_its_own_material(self):
        """The destination half, asked of EVERY COPY including the split one.

        This is the case the continuation defect hid: the worker-control
        schema's COPY is the one whose destination went unasserted, and a
        destination nobody checks is a path the recipe can move without a test
        noticing.
        """
        for _sources, destination in self.copies():
            # Job 03A: `/opt/baton-image/` holds the build-time dependency
            # check and the lock it compares with, outside the worker's path.
            self.assertTrue(destination.startswith("/opt/baton/")
                            or destination == "/opt/baton-image/", destination)
        self.assertIn(
            (["worker/worker-control-1.0.schema.json"],
             "/opt/baton/worker-control-1.0.schema.json"),
            [(sources, destination) for sources, destination in self.copies()],
            "the split COPY was not joined, so its destination is unasserted")


# -- W105575: the prepared private line ---------------------------------------
#
# `work/records/2026/09/finding-v12-concrete-worker-proposal-head/`.
#
# EVERY CASE BELOW DRIVES REAL `git`, and that is the point rather than a
# convenience. What this Work delivers is a commit the MANAGER'S OWN checkpoint
# profile will freeze, an object bundle a stranger can resolve, and one private
# history that survives a correction round -- and not one of those is provable
# against a fake that answers whatever the adapter asked for. The provider stays
# injected exactly as it is above; only the version-control half is real.
#
# THE ENVIRONMENT IS COMPOSED, NEVER INHERITED, for the reason the container's
# is: the runtime has no Git configuration at all, and a developer's global
# `core.hooksPath`, `commit.gpgsign` or `user.name` would make these cases pass
# or fail for a reason the image does not have.

import baton_worker                                          # noqa: E402


LINE_TASK = {"schema": "baton.dogfood-task/2",
             "task_id": "w105575-private-line",
             "instructions": "Add focused coverage for _observed_readable.",
             "verification": ["python3", "harness.py"],
             "source_root": "source",
             "source_profile": "git-line",
             "declared_base": None}


class LineCase(AdapterCase):
    """One materialized private line, mounted where the workspace is."""

    def setUp(self):
        super().setUp()
        from baton_v12.checkpoint_profiles import GitCheckpointProfile
        self.git_calls = []
        self.git_home = os.path.join(self.home, "git-home")
        os.makedirs(self.git_home)
        self.origin = os.path.join(self.home, "origin")
        os.makedirs(self.origin)
        self.git("init", "-q", "-b", "main", at=self.origin)
        self.populate_origin()
        self.git("add", "--all", at=self.origin)
        self.git("commit", "-q", "--message", "base", at=self.origin)
        self.base = self.git("rev-parse", "HEAD", at=self.origin).strip()
        # THE MANAGER MATERIALIZES THE LINE, and this fixture uses the accepted
        # profile to do it rather than a hand-rolled clone: what the worker is
        # handed has to be what that component actually produces.
        self.git("clone", "-q", "--no-hardlinks", "--no-local", self.origin,
                 self.outputs, at=None)
        self.profile = GitCheckpointProfile(self.git_runner)
        self.profile.materialize(self.origin, self.outputs, self.base)
        self.task(dict(LINE_TASK, declared_base=self.base))

    def populate_origin(self):
        """What the baseline repository contains, as a HOOK (W202663 D10).

        The two files are the historical fixture unchanged; a case about the
        real repository's shape overrides this to commit what the real one
        commits -- symlinks included -- without duplicating the setup."""
        self.write(os.path.join(self.origin, "harness.py"),
                   "print('the staged harness')\n")
        self.write(os.path.join(self.origin, "preflight.py"),
                   "def _observed_readable():\n    return True\n")

    # -- real version control, composed environment -------------------------

    def environment(self):
        """What the adapter's own vectors run under: NO identity at all.

        The container has no Git configuration, so a commit that worked here
        only because the environment named an author would be a commit that
        cannot happen in the image. The adapter composes its identity onto the
        command line, and this is what makes that the only source of one.
        """
        return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": self.git_home,
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_SYSTEM": os.devnull,
                "GIT_TERMINAL_PROMPT": "0"}

    def fixture_environment(self):
        """The FIXTURE's own identity, for the commits this test authors.

        Deliberately not the adapter's environment: these are the manager's
        and the provider's commits in the story being set up, and lending the
        adapter an identity through the environment would erase the case above.
        """
        return dict(self.environment(),
                    GIT_AUTHOR_NAME="Baton Test",
                    GIT_AUTHOR_EMAIL="test@baton.invalid",
                    GIT_COMMITTER_NAME="Baton Test",
                    GIT_COMMITTER_EMAIL="test@baton.invalid")

    def git(self, *arguments, at="LINE"):
        place = self.outputs if at == "LINE" else at
        argv = ["git"] + (["-C", place] if place is not None else []) \
            + list(arguments)
        answer = subprocess.run(argv, capture_output=True, text=True,
                                env=self.fixture_environment(), timeout=300)
        self.assertEqual(answer.returncode, 0,
                         f"{argv} failed: {answer.stderr}")
        return answer.stdout

    def git_runner(self, argv):
        from tests import host_git_support  # 07C: a host_git Command runs only through host_git
        answer = host_git_support.spawn(argv, capture_output=True, text=True,
                                        env=self.environment(), timeout=300)
        return {"returncode": answer.returncode, "stdout": answer.stdout,
                "stderr": answer.stderr}

    def runner(self, **operands):
        """The adapter's one process seam: real version control, and every
        other child injected exactly as the cases above inject it."""
        fake = self.provider(**operands)

        def run(argv, **options):
            if argv[0] == "git":
                self.git_calls.append(list(argv))
                return subprocess.run(list(argv), env=self.environment(),
                                      **options)
            return fake(argv, **options)

        return run

    def turn_scratch(self):
        """A fresh private root per turn, because a turn is a fresh container.

        The adapter creates its predictable child roots EXCLUSIVELY and refuses
        to repair one that already exists. Reusing a scratch across two turns
        would be the fixture asking it to, and the correction rounds below are
        about the LINE surviving, not the tmpfs.
        """
        place = tempfile.mkdtemp(prefix="v12-w105575-", dir=self.home)
        self.addCleanup(shutil.rmtree, place, True)
        return place

    def worked(self, *, seen=None, **operands):
        agent = ClaudeAgent(run=self.runner(**operands),
                            home=self.turn_scratch())
        return agent.work({"contract": "the frozen task"} if seen is None
                          else seen, list(DECLARED))

    # -- the worker's complete ending ---------------------------------------

    def completed(self, answered):
        """`baton_worker`'s OWN completion envelope, published where it will be.

        This is not decoration. The envelope is written AFTER the agent returns
        and it lands in the workspace, which under this profile is the line --
        so a proof that stopped at `work` would be proving a freeze that cannot
        happen in production.
        """
        held = baton_worker.OUTPUT_ROOT
        baton_worker.OUTPUT_ROOT = self.outputs
        try:
            return baton_worker.publish_completion(
                {"work_ref": {"authority_uuid": "0" * 32,
                              "work_id": "01234567-W1"},
                 "participant": "baton.impl", "generation": 1},
                answered["disposition"],
                [{"name": one["name"], "type": "directory-result",
                  "path": "proposal", "status": one["status"],
                  "content_manifest": None,
                  "result_metadata": one["result_metadata"]}
                 for one in answered["outputs"]])
        finally:
            baton_worker.OUTPUT_ROOT = held

    def baton_commit(self):
        """06R (DESIGN FILE-3/FILE-4): the commit BATON makes after the runtime
        stops, simulated in the line itself. The worker makes none."""
        if self.git("status", "--porcelain", "--untracked-files=all").strip():
            self.git("add", "--all")
            self.git("commit", "-q", "--no-verify", "--message", "baton turn")
        return self.git("rev-parse", "HEAD").strip()

    def frozen(self, revision):
        self.baton_commit()
        return self.profile.freeze(self.outputs, line_id="line-w105575",
                                   revision=revision, declared_base=self.base)

    def claim(self, answered):
        return answered["outputs"][0]["result_metadata"][
            claude_agent.CLAIM_NAMESPACE]


class ThePreparedLineTurnDeclaresItsFiles(LineCase):

    def test_the_worker_makes_no_commit_and_claims_only_its_recap(self):
        """06R (DESIGN FILE-6): the result is the files; Baton commits them."""
        answered = self.worked(edits={"harness.py": "print('now covered')\n"})
        self.assertEqual(answered["disposition"], "completed")
        self.assertEqual(sorted(self.claim(answered)), ["recap"])
        self.assertEqual(self.git("rev-parse", "HEAD").strip(), self.base)
        self.assertEqual(self.git("status", "--porcelain").strip(), "M harness.py")

    def test_the_declared_output_carries_objects_and_no_candidate_tree(self):
        self.worked(edits={"harness.py": "print('now covered')\n"})
        self.assertEqual(sorted(os.listdir(self.proposal())),
                         ["change.patch", "result.json", "verification.txt"])
        # 06R: NO OBJECTS. Baton commits the files; the worker ships no bundle. A copy of its files beside it would be
        # a second account of the same bytes for somebody to reconcile.
        self.assertFalse(os.path.exists(self.proposal("candidate")))
        self.assertEqual(self.result()["schema"],
                         claude_agent.LINE_RESULT_SCHEMA)
        self.assertEqual(self.result()["changed_paths"], ["harness.py"])
        self.assertEqual(self.result()["base"], self.base)

    def test_the_complete_worker_ending_leaves_a_freezable_line(self):
        """The whole point, and the step a `work`-only proof would miss."""
        answered = self.worked(edits={"harness.py": "print('now covered')\n"})
        envelope = self.completed(answered)
        self.assertTrue(os.path.exists(
            os.path.join(self.outputs, "output.json")))
        self.assertEqual(envelope["outputs"][0]["result_metadata"],
                         answered["outputs"][0]["result_metadata"])
        evidence = self.frozen(1)
        self.assertEqual(evidence["head"], self.git("rev-parse", "HEAD").strip())
        self.assertEqual(evidence["base"], self.base)
        self.assertEqual(evidence["paths"], ["harness.py"])
        self.assertEqual(self.git("rev-parse", evidence["reference"]).strip(),
                         evidence["head"])

    # -- W321528: the bound the Git-line publisher reports -------------------

    def test_the_line_result_reports_this_workers_default_with_no_job(self):
        self.worked(edits={"harness.py": "print('now covered')\n"})
        self.assertEqual(self.result()["provider"]["seconds_bound"],
                         claude_agent.PROVIDER_SECONDS)
        self.assertEqual(self.result()["provider"]["seconds_bound_source"],
                         claude_agent.WORKER_DEFAULT_BOUND)

    def test_the_line_result_reports_the_operator_selected_bound(self):
        """THE DEFECT, in the Git-line publisher -- the one the two historic
        runs were sealed by. A proposal retained on a private line carried
        `seconds_bound: 3600` beside a turn the Job had bounded far lower."""
        self.worked(edits={"harness.py": "print('now covered')\n"},
                    seen=self.launched(seconds=self.SELECTED_SECONDS))
        self.assertNotEqual(self.SELECTED_SECONDS,
                            claude_agent.PROVIDER_SECONDS)
        self.assertEqual(self.result()["provider"]["seconds_bound"],
                         self.SELECTED_SECONDS)
        self.assertEqual(self.result()["provider"]["seconds_bound_source"],
                         claude_agent.JOB_SELECTED_BOUND)

    def test_the_line_result_separates_a_job_default_from_no_job_at_all(self):
        self.worked(edits={"harness.py": "print('now covered')\n"},
                    seen=self.launched())
        self.assertEqual(self.result()["provider"]["seconds_bound"],
                         7200)
        self.assertEqual(self.result()["provider"]["seconds_bound_source"],
                         claude_agent.JOB_DEFAULT_BOUND)

    def test_a_timed_out_line_turn_reports_one_bound_in_both_places(self):
        """The sentence and the member come from the same resolution now.

        W319114's sealed evidence is the two disagreeing: a `why` naming the
        real bound beside a `seconds_bound` naming the constant. A turn that
        timed out also published no commit, which this asserts stays true --
        the bound repair does not soften a failure."""
        # A real, fixed Git object reproduces the accidental digit collision.
        # Its tree is the unchanged LineCase fixture, and no hash search runs.
        commit = ("tree 0845c665cabf8239cc434af84f5b4505a009e1cb\n"
                  "author Baton Test <test@baton.invalid> 1700000000 +0000\n"
                  "committer Baton Test <test@baton.invalid> 1700000000 +0000\n"
                  "\nTimeout hash fixture 7923\n")
        written = subprocess.run(
            ["git", "-C", self.outputs, "hash-object", "-t", "commit", "-w", "--stdin"],
            input=commit, capture_output=True, text=True,
            env=self.fixture_environment(), timeout=30)
        self.assertEqual(written.returncode, 0, written.stderr)
        self.base = written.stdout.strip()
        self.assertEqual(self.base, "97243af9e5c3600020daa8fed3f649061ac61c86")
        self.git("update-ref", "HEAD", self.base)
        self.task(dict(LINE_TASK, declared_base=self.base))
        answered = self.worked(timeout=True,
                               seen=self.launched(
                                   seconds=self.SELECTED_SECONDS))
        self.assertEqual(answered["disposition"], "unable")
        self.assertEqual(self.result()["base"], self.base)
        self.assertNotIn("head", self.result())
        self.assertEqual(self.result()["disposition"], "provider-failed")
        self.assertEqual(self.result()["provider"]["seconds_bound"],
                         self.SELECTED_SECONDS)
        self.assertEqual(self.result()["provider"]["failure_reason"],
                         claude_agent.PROVIDER_TIMED_OUT)
        self.assertEqual(self.result()["why"],
                         f"the provider did not finish within {self.SELECTED_SECONDS}s")
        self.assertEqual(self.result()["provider"]["seconds_bound_source"],
                         claude_agent.JOB_SELECTED_BOUND)

    def test_the_reserved_names_are_this_workers_and_never_the_candidates(self):
        self.assertEqual(claude_agent.COMPLETION_MANIFEST,
                         baton_worker.OUTPUT_MANIFEST)
        self.assertEqual(claude_agent.COMPLETION_STAGING,
                         baton_worker.OUTPUT_MANIFEST + ".publishing")
        self.worked(edits={"harness.py": "print('now covered')\n"})
        self.baton_commit()
        self.completed(self.worked(edits={"harness.py": "print('again')\n"}))
        with open(os.path.join(self.outputs, ".git", "info", "exclude"),
                  encoding="utf-8") as handle:
            written = handle.read().splitlines()
        self.assertEqual(sorted(written),
                         ["/output.json", "/output.json.publishing",
                          "/proposal", "/result-*"])
        # NOTHING RESERVED IS IN THE HISTORY, however many turns have run.
        self.assertEqual(
            self.git("ls-files", "--", "output.json", "proposal",
                     "result-*").strip(), "")

    def test_a_manager_created_result_root_never_enters_the_candidate(self):
        os.makedirs(os.path.join(self.outputs, "result-attempt-1"))
        answered = self.worked(edits={"harness.py": "print('now covered')\n"})
        self.completed(answered)
        self.assertEqual(self.result()["changed_paths"], ["harness.py"])
        self.frozen(1)

    def test_the_worker_commits_nothing_and_runs_no_commit_hook(self):
        """06R: the worker makes no commit at all, so no commit hook runs."""
        hooks = os.path.join(self.outputs, ".git", "hooks")
        os.makedirs(hooks, exist_ok=True)
        marker = os.path.join(self.home, "hook-ran")
        self.write(os.path.join(hooks, "prepare-commit-msg"),
                   f"#!/bin/sh\ntouch {marker}\n")
        os.chmod(os.path.join(hooks, "prepare-commit-msg"), 0o755)
        self.worked(edits={"harness.py": "print('now covered')\n"})
        self.assertFalse(os.path.exists(marker),
                         "a repository hook ran during the worker's turn")
        self.assertEqual([argv for argv in self.git_calls if "commit" in argv], [])

    def test_every_worker_vector_carries_its_ownership_override(self):
        """The runtime is uid 65532 and the line is the manager's."""
        self.worked(edits={"harness.py": "print('now covered')\n"})
        self.assertTrue(self.git_calls)
        for argv in self.git_calls:
            self.assertIn(f"safe.directory={self.outputs}", argv)

    def test_no_index_write_reaches_a_hook_either(self):
        """`post-index-change` runs on an INDEX WRITE, so a commit-only
        override leaves staging and even a status refresh uncovered."""
        hooks = os.path.join(self.outputs, ".git", "hooks")
        os.makedirs(hooks, exist_ok=True)
        marker = os.path.join(self.home, "index-hook-ran")
        self.write(os.path.join(hooks, "post-index-change"),
                   f"#!/bin/sh\ntouch {marker}\n")
        os.chmod(os.path.join(hooks, "post-index-change"), 0o755)
        self.worked(edits={"harness.py": "print('now covered')\n"})
        self.assertFalse(os.path.exists(marker),
                         "a repository hook ran during an index write")
        # ONE COMPOSED PREFIX rather than a policy applied per call site: a
        # per-site rule has a gap in it the moment somebody adds a site.
        self.assertTrue(self.git_calls)
        for argv in self.git_calls:
            self.assertIn(f"core.hooksPath={claude_agent.NO_HOOKS}", argv)


class ThePreparedLineRefusesWhatItCannotAccountFor(LineCase):

    def test_a_line_that_does_not_descend_from_the_base_refuses(self):
        self.task(dict(LINE_TASK, declared_base="d" * 40))
        with self.assertRaises(TaskRefusal) as caught:
            self.worked(edits={"harness.py": "print('now covered')\n"})
        self.assertIn("development line", str(caught.exception))

    def test_a_dirty_line_refuses_before_the_provider_runs(self):
        self.write(os.path.join(self.outputs, "harness.py"), "left behind\n")
        with self.assertRaises(TaskRefusal) as caught:
            self.worked(edits={"harness.py": "print('now covered')\n"})
        self.assertIn("uncommitted", str(caught.exception))
        self.assertEqual(self.calls, [])

    def test_a_tracked_reserved_name_refuses_rather_than_being_ignored(self):
        """An ignore rule cannot remove tracked content from a candidate."""
        self.write(os.path.join(self.outputs, "output.json"), "{}\n")
        self.git("add", "--all")
        self.git("commit", "-q", "--message", "a tracked reserved name")
        self.base = self.git("rev-parse", "HEAD").strip()
        self.task(dict(LINE_TASK, declared_base=self.base))
        with self.assertRaises(TaskRefusal) as caught:
            self.worked(edits={"harness.py": "print('now covered')\n"})
        self.assertIn("already tracks", str(caught.exception))

    def test_a_declared_path_that_is_a_pattern_refuses_before_reserving(self):
        """A declared path is a path; an ignore entry is a pattern."""
        declared = [dict(DECLARED[0], path="propos*l")]
        agent = ClaudeAgent(run=self.runner(edits={}), home=self.scratch)
        with self.assertRaises(TaskRefusal) as caught:
            agent.work({"contract": "the frozen task"}, declared)
        self.assertIn("not an ignore pattern", str(caught.exception))

    def test_a_no_op_correction_still_proposes_the_retained_candidate(self):
        """06R: a correction that changes nothing still proposes, cumulatively
        from the base; Baton's commit stays the previous one."""
        first = self.worked(edits={"harness.py": "print('first')\n"})
        self.completed(first)
        head = self.frozen(1)["head"]
        self.write(self.proposal("objects.bundle"), "stale bundle")
        second = self.worked(edits={})
        self.assertEqual(second["disposition"], "completed")
        self.assertEqual(sorted(self.claim(second)), ["recap"])
        self.assertEqual(self.result()["changed_paths"], ["harness.py"])
        self.assertEqual(self.result()["entry_head"], head)
        self.assertEqual(self.result()["verification"]["status"], 0)
        self.assertFalse(os.path.exists(self.proposal("objects.bundle")))
        self.completed(second)
        self.assertEqual(self.frozen(2)["head"], head)

    def test_a_correction_that_restores_the_base_is_no_candidate(self):
        """06O rule F (restored from the base suite's revert cases): candidacy
        is the cumulative worktree delta from the declared base, so a turn that
        puts the retained change back to the base proposes nothing."""
        original = self.git("show", f"{self.base}:harness.py")
        first = self.worked(edits={"harness.py": "print('first')\n"})
        self.completed(first)
        self.frozen(1)
        second = self.worked(edits={"harness.py": original})
        self.assertEqual(second["disposition"], "unable")
        self.assertEqual(self.result()["disposition"], "no-candidate")
        self.assertEqual(self.result()["changed_paths"], [])

    def test_an_unchanged_line_commits_nothing_and_claims_nothing(self):
        answered = self.worked(edits={})
        self.assertEqual(answered["disposition"], "unable")
        self.assertEqual(set(answered["outputs"][0]["result_metadata"]), {claude_agent.worker_response.SCHEMA})
        self.assertEqual(self.git("rev-parse", "HEAD").strip(), self.base)
        self.assertEqual(self.result()["changed_paths"], [])
        self.assertNotIn("head", self.result())
        self.assertFalse(os.path.exists(self.proposal("objects.bundle")))
        self.completed(answered)
        self.frozen(1)

    def test_a_workspace_that_is_not_a_repository_is_never_rebuilt(self):
        shutil.rmtree(os.path.join(self.outputs, ".git"))
        with self.assertRaises(TaskRefusal) as caught:
            self.worked(edits={"harness.py": "print('now covered')\n"})
        self.assertIn("never cloned", str(caught.exception))
        self.assertFalse(os.path.exists(
            os.path.join(self.outputs, ".git")))

    def test_a_linked_repository_directory_is_never_written_through(self):
        """The provider owns this workspace for part of the turn, and a `.git`
        replaced by a link is how a write lands somewhere nobody authorized."""
        elsewhere = os.path.join(self.home, "elsewhere")
        os.makedirs(os.path.join(elsewhere, "info"))
        shutil.rmtree(os.path.join(self.outputs, ".git"))
        os.symlink(elsewhere, os.path.join(self.outputs, ".git"))
        with self.assertRaises(TaskRefusal) as caught:
            self.worked(edits={"harness.py": "print('now covered')\n"})
        self.assertIn("its own directory", str(caught.exception))
        self.assertFalse(os.path.exists(
            os.path.join(elsewhere, "info", "exclude")))

if __name__ == "__main__":
    unittest.main()


# -- W110772: the review turn -------------------------------------------------

REVIEW_DECLARED = [
    {"name": "findings", "type": "directory-result", "path": "findings",
     "required": False,
     "constraints": {"max_bytes": 1 << 20, "max_entries": 100,
                     "allowed_media_types": ["text/plain"],
                     "link_policy": "forbid", "validator_digest": None}},
    {"name": "logs", "type": "directory-result", "path": "logs",
     "required": False,
     "constraints": {"max_bytes": 1 << 20, "max_entries": 100,
                     "allowed_media_types": ["text/plain"],
                     "link_policy": "forbid", "validator_digest": None}}]

# The shared Job's declaration set: the union both stages are launched under,
# because every stage of one Job matches that Job's ONE input digest.
SHARED_DECLARED = [
    {"name": "proposal", "type": "git-change-proposal", "path": "proposal",
     "required": False,
     "constraints": {"max_bytes": 1 << 20, "max_entries": 100,
                     "allowed_media_types": ["text/plain"],
                     "link_policy": "forbid", "validator_digest": None}}
] + REVIEW_DECLARED


class ReviewCase(AdapterCase):
    """One frozen line mounted READ-ONLY at `/input/source`, and a review turn.

    THE ARRANGEMENT IS THE MANAGER'S, and it is the mirror image of `LineCase`.
    An implementation turn gets the line as its writable workspace; a reviewer
    gets it as its read-only input and a separate writable output. So the
    repository is staged where the source mount is and `/output` holds only the
    two directories this turn authors.
    """

    def setUp(self):
        super().setUp()
        self.git_home = os.path.join(self.home, "git-home")
        os.makedirs(self.git_home)
        self.git("init", "-q", "-b", "main")
        self.git("add", "--all")
        self.git("commit", "-q", "--message", "base")
        self.base = self.git("rev-parse", "HEAD").strip()
        self.write(os.path.join(self.source, "harness.py"),
                   "print('the reviewed harness')\n")
        self.git("add", "--all")
        self.git("commit", "-q", "--message", "the change under review")
        self.head = self.git("rev-parse", "HEAD").strip()
        self.tree = self.git("rev-parse", "HEAD^{tree}").strip()
        self.task(dict(LINE_TASK, declared_base=self.base))

    def environment(self):
        return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": self.git_home,
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_SYSTEM": os.devnull,
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_AUTHOR_NAME": "Baton Test",
                "GIT_AUTHOR_EMAIL": "test@baton.invalid",
                "GIT_COMMITTER_NAME": "Baton Test",
                "GIT_COMMITTER_EMAIL": "test@baton.invalid"}

    def git(self, *arguments):
        answer = subprocess.run(["git", "-C", self.source] + list(arguments),
                                capture_output=True, text=True,
                                env=self.environment(), timeout=300)
        self.assertEqual(answer.returncode, 0,
                         f"git {arguments} failed: {answer.stderr}")
        return answer.stdout

    def report(self, verdict="accepted", findings="the change is coherent",
               body=...):
        """What the "provider" writes: its report, and nothing else."""
        if body is ...:
            body = json.dumps({"schema": claude_agent.REVIEW_REPORT_SCHEMA,
                               "verdict": verdict, "findings": findings})
        return body

    def runner(self, *, report=..., status=0, timeout=False, missing=False,
               after=None):
        """Real version control for the observation, an injected provider."""
        # Each helper invocation represents a fresh fixture attempt. Real
        # workers receive a fresh response mount; these subtests reuse a root.
        marker = os.path.join(claude_agent.worker_response.ROOT, claude_agent.worker_response.REPAIR_NAME)
        if os.path.lexists(marker):
            os.unlink(marker)
        self.calls = []

        def run(argv, **options):
            if argv[0] == "git":
                return subprocess.run(list(argv), env=self.environment(),
                                      **options)
            self.calls.append((list(argv), dict(options)))
            if timeout:
                raise subprocess.TimeoutExpired(argv, 1)
            if missing:
                raise OSError("no such file")
            # Unsafe-path fixtures deliberately leave their invalid response
            # untouched on the bounded repair. Do not open their FIFO as a
            # scripted writer: the production collector must reject it.
            if after is not None and len(self.calls) > 1 and 'only repair turn' in argv[-1]:
                return subprocess.CompletedProcess(argv, status, None, None)
            if report is not None:
                raw = self.report() if report is ... else report
                try:
                    document = json.loads(raw, object_pairs_hook=claude_agent._no_duplicates)
                    raw = json.dumps({"schema": claude_agent.worker_response.SCHEMA, "outcome": "review",
                                      "body": document, "attachments": []})
                except (ValueError, RecursionError):
                    pass
                self.write(claude_agent.worker_response.PATH, raw)
            if after is not None:
                after()
            return subprocess.CompletedProcess(argv, status, None, None)

        return run

    def reviewed(self, declared=None, *, seen=None, **operands):
        agent = ClaudeAgent(run=self.runner(**operands),
                            home=tempfile.mkdtemp(prefix="v12-w110772-",
                                                  dir=self.home))
        return agent.work(dict({"contract": "the frozen task"}
                               if seen is None else seen,
                               role=claude_agent.REVIEW_ROLE),
                          list(REVIEW_DECLARED if declared is None
                               else declared))

    def findings(self, *parts):
        return os.path.join(self.outputs, "findings", *parts)

    def reviewed_from_changed_directory(self, document, *, uncertainty=False):
        """A deterministic reviewer follows the delivered prompt after verification."""
        verification = os.path.join(self.home, "verification directory")
        os.makedirs(verification)

        def after():
            prompt = self.calls[-1][0][-1]
            child = subprocess.run(
                [sys.executable, "-c", """
import json, os, pathlib, runpy, sys
os.chdir(sys.argv[1])
runpy.run_path(sys.argv[2])
prompt = sys.stdin.read()
assert sys.argv[4] in prompt and "outcome review" in prompt
pathlib.Path(sys.argv[4]).write_text(json.dumps({"schema":"baton.worker-response/1","outcome":"review",
    "body":json.loads(sys.argv[3]),"attachments":[]}), encoding="utf-8")
""", verification, os.path.join(self.source, "harness.py"),
                 json.dumps(document), claude_agent.worker_response.PATH],
                cwd=self.calls[-1][1]["cwd"], input=prompt,
                capture_output=True, text=True, timeout=30)
            self.assertEqual(child.returncode, 0, child.stderr)
            self.assertIn("the reviewed harness", child.stdout)

        return self.reviewed(report=None, after=after)

    def logs(self, *parts):
        return os.path.join(self.outputs, "logs", *parts)

    def read(self, place):
        with open(place, encoding="utf-8") as handle:
            return handle.read()

    def claim(self, answered):
        held = {one["name"]: one for one in answered["outputs"]}
        return held["findings"]["result_metadata"].get(
            claude_agent.REVIEW_CLAIM_NAMESPACE)


class TheReviewTurnAuthorsAVerdictItDidNotDecide(ReviewCase):
    """The positive turn: a validated report becomes a claim and two outputs."""

    def test_changed_directory_reviewer_writes_to_the_delivered_destination(self):
        document = json.loads(self.report(verdict="changes-requested",
                                          findings="Verification ran; coverage needs correction."))
        answer = self.reviewed_from_changed_directory(document)
        self.assertEqual(answer["disposition"], "completed")
        self.assertEqual(self.claim(answer)["verdict"], document["verdict"])
        self.assertEqual(json.loads(self.read(self.findings(claude_agent.REVIEW_RESULT))), document)
        room = self.calls[-1][1]["cwd"]
        destination = claude_agent.worker_response.PATH
        self.assertTrue(os.path.isabs(destination))
        self.assertEqual(json.loads(self.read(destination))["body"], document)
        self.assertEqual(json.loads(self.read(self.logs(claude_agent.REVIEW_LOG)))["report_state"], "usable")

    def test_a_valid_report_produces_findings_logs_and_one_claim(self):
        answered = self.reviewed()
        self.assertEqual(answered["disposition"], "completed")
        self.assertEqual(
            {one["name"]: one["status"] for one in answered["outputs"]},
            {"findings": "present", "logs": "present"})
        self.assertEqual(self.claim(answered),
                         {"verdict": "accepted", "base": self.base,
                          "head": self.head, "tree": self.tree})

    def test_the_findings_output_carries_the_document_and_its_prose(self):
        self.reviewed(report=self.report(verdict="changes-requested",
                                         findings="the tests do not cover x"))
        held = json.loads(self.read(self.findings(
            claude_agent.REVIEW_RESULT)))
        self.assertEqual(held, {"schema": claude_agent.REVIEW_REPORT_SCHEMA,
                                "verdict": "changes-requested",
                                "findings": "the tests do not cover x"})
        self.assertEqual(self.read(self.findings(
            claude_agent.REVIEW_FINDINGS)), "the tests do not cover x\n")

    def test_every_verdict_word_the_manager_records_is_carried(self):
        for verdict in claude_agent.REVIEW_VERDICTS:
            with self.subTest(verdict=verdict):
                self.setUp()
                answered = self.reviewed(report=self.report(verdict=verdict))
                self.assertEqual(self.claim(answered)["verdict"], verdict)

    def test_the_claim_is_closed_and_carries_no_manager_identity(self):
        answered = self.reviewed()
        self.assertEqual(sorted(self.claim(answered)),
                         sorted(claude_agent.REVIEW_CLAIM_MEMBERS))

    def test_the_logs_are_adapter_authored_and_name_no_child_stream(self):
        self.reviewed()
        held = json.loads(self.read(self.logs(claude_agent.REVIEW_LOG)))
        self.assertEqual(held["schema"], claude_agent.REVIEW_LOG_SCHEMA)
        self.assertEqual(held["reviewed"], {"base": self.base,
                                            "head": self.head,
                                            "tree": self.tree})
        self.assertEqual(held["provider"]["status"], 0)
        self.assertEqual(sorted(held),
                         ["provider", "report_bytes", "report_state", "reviewed", "schema",
                          "task_id", "verdict", "verification"])

    # -- W321528: the bound the review log reports ---------------------------

    def test_the_review_log_reports_this_workers_default_with_no_job(self):
        self.reviewed()
        held = json.loads(self.read(self.logs(claude_agent.REVIEW_LOG)))
        self.assertEqual(held["provider"]["seconds_bound"],
                         claude_agent.PROVIDER_SECONDS)
        self.assertEqual(held["provider"]["seconds_bound_source"],
                         claude_agent.WORKER_DEFAULT_BOUND)

    def test_the_review_log_reports_the_operator_selected_bound(self):
        """THE DEFECT, in the review publisher. A review turn runs under the
        same Job ceiling an implementation turn does, and its log named the
        constant -- so the one record an operator reads about a reviewer
        container described a bound nobody had configured."""
        self.reviewed(seen=self.launched(seconds=self.SELECTED_SECONDS))
        held = json.loads(self.read(self.logs(claude_agent.REVIEW_LOG)))
        self.assertNotEqual(self.SELECTED_SECONDS,
                            claude_agent.PROVIDER_SECONDS)
        self.assertEqual(held["provider"]["seconds_bound"],
                         self.SELECTED_SECONDS)
        self.assertEqual(held["provider"]["seconds_bound_source"],
                         claude_agent.JOB_SELECTED_BOUND)
        # AND THE VERDICT IS STILL THE REPORT'S. Reporting the real bound
        # neither makes nor unmakes a decision.
        self.assertEqual(self.claim(self.reviewed())["verdict"], "accepted")

    def test_the_review_log_separates_a_job_default_from_no_job_at_all(self):
        self.reviewed(seen=self.launched())
        held = json.loads(self.read(self.logs(claude_agent.REVIEW_LOG)))
        self.assertEqual(held["provider"]["seconds_bound"],
                         7200)
        self.assertEqual(held["provider"]["seconds_bound_source"],
                         claude_agent.JOB_DEFAULT_BOUND)

    def test_the_reviewed_source_is_never_written_to(self):
        """The manager mounts it read-only; this proves the adapter does not
        try, which is the half a fixture can actually observe."""
        before = self.git("status", "--porcelain")
        self.reviewed()
        self.assertEqual(self.git("status", "--porcelain"), before)
        self.assertEqual(self.git("rev-parse", "HEAD").strip(), self.head)
        self.assertFalse(os.path.exists(
            os.path.join(self.source, claude_agent.REVIEW_REPORT)))

    def test_the_provider_runs_outside_the_output_and_the_source(self):
        self.reviewed()
        [(argv, options)] = self.calls
        self.assertEqual(argv[0], claude_agent.PROVIDER_PROGRAM)
        self.assertFalse(options["cwd"].startswith(self.outputs))
        self.assertFalse(options["cwd"].startswith(self.source))

    def test_the_prompt_asks_for_an_assessment_and_names_no_protocol(self):
        self.reviewed()
        [(argv, _options)] = self.calls
        prompt = argv[-1]
        self.assertIn(self.source, prompt)
        self.assertIn(claude_agent.worker_response.PATH, prompt)
        for verdict in claude_agent.REVIEW_VERDICTS:
            self.assertIn(verdict, prompt)
        # THE VERIFICATION COMMAND IS NAMED AS A CLAIM RATHER THAN AS EVIDENCE.
        self.assertIn("not evidence that it passed", prompt)
        # AND THE PROTOCOL IS STILL NOT DESCRIBED TO THE PROVIDER.
        self.assertNotIn(self.outputs, prompt)
        self.assertNotIn("output.json", prompt)


class NoUsableReportIsNoVerdictAtAll(ReviewCase):
    """The whole reason this channel exists: silence is not a decision."""

    def unable(self, **operands):
        answered = self.reviewed(**operands)
        self.assertEqual(answered["disposition"], "unable")
        self.assertIsNone(self.claim(answered))
        self.assertEqual(
            {one["name"]: one["status"] for one in answered["outputs"]},
            {"findings": "missing-optional", "logs": "present"})
        self.assertFalse(os.path.exists(self.findings()))
        return answered

    def test_a_provider_that_wrote_nothing_decided_nothing(self):
        self.unable(report=None)

    def test_misplaced_report_is_missing_even_with_a_stale_report(self):
        stale = os.path.join(self.home, "previous-review", claude_agent.REVIEW_REPORT)
        self.write(stale, self.report(findings="stale acceptance"))

        def after():
            elsewhere = os.path.join(self.calls[-1][1]["cwd"], "result-attempt-other",
                                     claude_agent.REVIEW_REPORT)
            self.write(elsewhere, self.report(verdict="changes-requested"))

        self.unable(report=None, after=after)
        log = json.loads(self.read(self.logs(claude_agent.REVIEW_LOG)))
        self.assertEqual(log["report_state"], "missing")
        self.assertIsNone(log["verdict"])
        self.assertTrue(os.path.isfile(stale))

    def test_a_failed_provider_earns_no_verdict_even_with_a_report(self):
        """A turn that failed is a turn whose account is incomplete, and an
        exit status is not a decision this adapter maps into one."""
        self.unable(status=1)

    def test_a_timed_out_provider_decides_nothing(self):
        answered = self.unable(timeout=True)
        self.assertIn(claude_agent.PROVIDER_TIMED_OUT, answered["recap"])

    def test_a_provider_that_could_not_start_decides_nothing(self):
        answered = self.unable(missing=True)
        self.assertIn(claude_agent.PROVIDER_START_ERROR, answered["recap"])

    # -- W321528: a turn that decided nothing still says what bounded it -----

    def test_a_timed_out_review_names_its_effective_bound_and_no_verdict(self):
        """The log is the only account an unanswered review leaves, so the
        bound in it is the one the turn actually ran under. The absence of a
        verdict is unchanged: a bound reported honestly is not a decision."""
        answered = self.unable(timeout=True,
                               seen=self.launched(
                                   seconds=self.SELECTED_SECONDS))
        held = json.loads(self.read(self.logs(claude_agent.REVIEW_LOG)))
        self.assertIsNone(held["verdict"])
        self.assertEqual(held["provider"]["seconds_bound"],
                         self.SELECTED_SECONDS)
        self.assertEqual(held["provider"]["seconds_bound_source"],
                         claude_agent.JOB_SELECTED_BOUND)
        self.assertEqual(held["provider"]["failure_reason"],
                         claude_agent.PROVIDER_TIMED_OUT)
        self.assertNotEqual(held["provider"]["seconds_bound"],
                            claude_agent.PROVIDER_SECONDS)
        self.assertIn(claude_agent.PROVIDER_TIMED_OUT, answered["recap"])

    def test_a_review_that_wrote_nothing_still_reports_the_default_bound(self):
        self.unable(report=None)
        held = json.loads(self.read(self.logs(claude_agent.REVIEW_LOG)))
        self.assertIsNone(held["verdict"])
        self.assertEqual(held["provider"]["seconds_bound"],
                         claude_agent.PROVIDER_SECONDS)
        self.assertEqual(held["provider"]["seconds_bound_source"],
                         claude_agent.WORKER_DEFAULT_BOUND)

    def test_a_report_that_is_not_a_readable_document_decides_nothing(self):
        self.unable(report="{not json at all")

    def test_a_report_from_another_generation_decides_nothing(self):
        self.unable(report=json.dumps({"schema": "baton.review-report/2",
                                       "verdict": "accepted",
                                       "findings": "fine"}))

    def test_a_report_with_an_unknown_verdict_decides_nothing(self):
        self.unable(report=json.dumps(
            {"schema": claude_agent.REVIEW_REPORT_SCHEMA,
             "verdict": "looks-fine", "findings": "fine"}))

    def test_a_report_with_an_extra_member_decides_nothing(self):
        self.unable(report=json.dumps(
            {"schema": claude_agent.REVIEW_REPORT_SCHEMA,
             "verdict": "accepted", "findings": "fine", "score": 9}))

    def test_a_report_answering_one_name_twice_decides_nothing(self):
        self.unable(report='{"schema": "%s", "verdict": "accepted", '
                           '"verdict": "rejected", "findings": "fine"}'
                           % claude_agent.REVIEW_REPORT_SCHEMA)

    def test_a_report_with_empty_findings_decides_nothing(self):
        self.unable(report=json.dumps(
            {"schema": claude_agent.REVIEW_REPORT_SCHEMA,
             "verdict": "accepted", "findings": "   \n"}))

    def test_a_report_wider_than_the_ceiling_decides_nothing(self):
        self.unable(report=json.dumps(
            {"schema": claude_agent.REVIEW_REPORT_SCHEMA,
             "verdict": "accepted",
             "findings": "x" * (claude_agent.MAX_REPORT_BYTES + 16)}))

    def test_a_report_that_is_a_fifo_decides_nothing_and_does_not_hang(self):
        """REVIEW 2026-09-07T15-19-16Z [P1]: the report was opened blocking
        before anything proved it a regular file, so a provider that created
        this name as a FIFO and exited successfully left the adapter waiting
        for a writer that never arrives -- outside its own bounded invocation,
        so the provider deadline bounded nothing about it.

        THE CASE IS ITS OWN PROOF OF NOT HANGING: it runs in this process with
        no writer anywhere, so a blocking open never returns and the suite
        stops. Returning at all is the assertion."""
        def after():
            place = os.path.join(self.calls[-1][1]["cwd"],
                                 claude_agent.REVIEW_REPORT)
            os.unlink(place)
            os.mkfifo(place)

        self.unable(after=after)

    def test_a_report_naming_a_link_decides_nothing(self):
        def after():
            place = os.path.join(self.calls[-1][1]["cwd"],
                                 claude_agent.REVIEW_REPORT)
            os.unlink(place)
            os.symlink(os.path.join(self.source, "harness.py"), place)

        self.unable(after=after)

    def test_findings_no_encoder_will_accept_decide_nothing(self):
        """REVIEW [P1]: `json` decodes an escaped lone surrogate into a `str`
        no UTF-8 encoder accepts, so the report passed every check and then
        raised `UnicodeEncodeError` from the findings writer -- after the logs
        output was published and while findings was half written. Adopting
        text is adopting the obligation to publish it."""
        self.unable(report='{"schema": "%s", "verdict": "accepted", '
                           '"findings": "bad \\ud800 surrogate"}'
                           % claude_agent.REVIEW_REPORT_SCHEMA)

    def test_a_report_that_is_a_directory_decides_nothing(self):
        def after():
            place = os.path.join(self.calls[-1][1]["cwd"],
                                 claude_agent.REVIEW_REPORT)
            os.unlink(place)
            os.mkdir(place)

        self.unable(after=after)


class TheReviewedObjectsAreObservedAndNotAsserted(ReviewCase):

    def refusal(self, **operands):
        with self.assertRaises(claude_agent.TaskRefusal) as caught:
            self.reviewed(**operands)
        return caught.exception

    def test_a_line_that_moved_under_the_review_is_refused(self):
        def after():
            self.write(os.path.join(self.source, "late.py"), "late\n")
            self.git("add", "--all")
            self.git("commit", "-q", "--message", "moved under the reviewer")

        caught = self.refusal(after=after)
        self.assertIn("moved while it was being reviewed", str(caught))

    def test_a_declared_base_this_line_does_not_carry_is_refused(self):
        self.task(dict(LINE_TASK, declared_base="f" * 40))
        self.refusal()

    def test_a_task_with_no_declared_base_is_refused(self):
        self.task(dict(LINE_TASK, declared_base=None))
        caught = self.refusal()
        self.assertIn("declares no base", str(caught))

    def test_another_source_profile_is_refused_rather_than_attempted(self):
        self.task(dict(TASK, source_profile="generic", declared_base=None))
        caught = self.refusal()
        self.assertIn("git-line", str(caught))


class TheSharedJobDeclaresBothStagesOutputs(ReviewCase):
    """Every stage of one Job matches one input digest, so the declaration set
    is the union and each role produces its own half."""

    def test_a_review_turn_answers_the_proposal_absent(self):
        answered = self.reviewed(declared=SHARED_DECLARED)
        self.assertEqual(
            {one["name"]: one["status"] for one in answered["outputs"]},
            {"proposal": "missing-optional", "findings": "present",
             "logs": "present"})
        self.assertEqual(
            {one["name"] for one in answered["outputs"]},
            {one["name"] for one in SHARED_DECLARED})

    def test_a_declaration_this_workload_does_not_know_is_refused(self):
        with self.assertRaises(claude_agent.TaskRefusal) as caught:
            self.reviewed(declared=REVIEW_DECLARED + [
                dict(REVIEW_DECLARED[0], name="transcript",
                     path="transcript")])
        self.assertIn("transcript", str(caught.exception))

    def test_a_review_turn_needs_both_of_its_own_outputs(self):
        with self.assertRaises(claude_agent.TaskRefusal) as caught:
            self.reviewed(declared=[REVIEW_DECLARED[0]])
        self.assertIn("logs", str(caught.exception))

    def test_the_other_stages_output_may_not_be_declared_required(self):
        required = [dict(one, required=one["name"] == "proposal")
                    for one in SHARED_DECLARED]
        with self.assertRaises(claude_agent.TaskRefusal) as caught:
            self.reviewed(declared=required)
        self.assertIn("required", str(caught.exception))


class TheTwoEndsAgreeOnTheReviewVocabulary(unittest.TestCase):
    """The image carries no `baton_v12`, so the words are spelled twice and
    held against each other here rather than imported across the boundary."""

    def test_the_verdict_words_are_the_managers_own_dispositions(self):
        from baton_v12.worker_manager import review_cycles
        self.assertEqual(sorted(claude_agent.REVIEW_VERDICTS),
                         sorted(review_cycles.DISPOSITIONS))

    def test_the_claim_namespace_and_members_are_the_readers_own(self):
        from baton_v12.job_manager import review_driver
        self.assertEqual(claude_agent.REVIEW_CLAIM_NAMESPACE,
                         review_driver.REVIEW_CLAIM_NAMESPACE)
        self.assertEqual(sorted(claude_agent.REVIEW_CLAIM_MEMBERS),
                         sorted(review_driver.REVIEW_CLAIM_MEMBERS))

    def test_the_two_output_names_are_the_ones_a_verdict_requires(self):
        from baton_v12.job_manager import review_driver
        self.assertEqual(sorted(claude_agent.REVIEW_OUTPUTS),
                         sorted((review_driver.FINDINGS_OUTPUT,
                                 review_driver.LOGS_OUTPUT)))


class TheOrdinaryTestObservationIsTheActualOne(LineCase):
    """W112029: the worker already ran the required command; nothing new does.

    `work/records/2026/09/finding-v12-ordinary-test-admission/`. What was
    missing is a way for integration admission to resolve that same fact from
    the frozen result, so this asserts the observation is the adapter's own
    read of the child it already started -- never a flag a provider set.

    THE COMMAND REALLY RUNS HERE. Review 2026-09-07T17-47-09Z [P1]: the first
    version of these cases inherited a runner that returned a
    `CompletedProcess` for every non-Git argv, so the status in the metadata
    was one the fixture injected and the case proved only that the member was
    carried. `really()` below executes the task's own verification argv for
    real, so a status of zero is a command that actually exited zero.
    """

    def really(self, **operands):
        """The adapter's process seam with the VERIFICATION COMMAND REAL.

        Git is real, as `LineCase` already makes it; the provider stays
        injected, because a model turn is what a deterministic case cannot
        have. The task's own command is executed with `subprocess.run` in the
        candidate, which is the one thing the accepted contract asks this
        observation to be about.
        """
        fake = self.provider(**operands)

        def run(argv, **options):
            if argv[0] == "git":
                self.git_calls.append(list(argv))
                return subprocess.run(list(argv), env=self.environment(),
                                      **options)
            if list(argv) == list(LINE_TASK["verification"]):
                return subprocess.run(list(argv), **options)
            return fake(argv, **options)

        return run

    def ran(self, **operands):
        agent = ClaudeAgent(run=self.really(**operands),
                            home=self.turn_scratch())
        return agent.work({"contract": "the frozen task"}, list(DECLARED))

    def observation(self, answered):
        return answered["outputs"][0]["result_metadata"].get(
            claude_agent.ORDINARY_TESTS_NAMESPACE)

    def test_an_actual_passing_command_is_reported_with_its_real_status(self):
        """The candidate's own `harness.py` is executed; nothing injects a
        status, and a zero here is a process that exited zero."""
        answered = self.ran(edits={"harness.py": "print('edited')\n"})
        held = self.observation(answered)
        self.assertEqual(held["status"], 0)
        self.assertEqual(held["argv"], list(LINE_TASK["verification"]))

    def test_an_actual_failing_command_is_reported_with_its_real_status(self):
        """The command is made to fail by what the provider WROTE, so the
        non-zero status comes from a real process rather than an operand."""
        answered = self.ran(
            edits={"harness.py": "raise SystemExit(3)\n"})
        self.assertEqual(self.observation(answered)["status"], 3)

    def test_a_passing_command_is_reported_with_its_actual_status(self):
        answered = self.worked(edits={"harness.py": "print('edited')\n"})
        held = self.observation(answered)
        self.assertEqual(sorted(held),
                         sorted(claude_agent.ORDINARY_TESTS_MEMBERS))
        self.assertEqual(held["status"], 0)
        self.assertEqual(held["task_id"], LINE_TASK["task_id"])
        self.assertEqual(held["argv"], list(LINE_TASK["verification"]))

    def test_a_failing_command_keeps_its_nonzero_status(self):
        """Failed stays failed: this adapter reports what `wait` answered and
        decides nothing about it.

        The status here is the fixture's, which is what makes this a check of
        the CARRIAGE rather than of the execution; the two cases above run the
        command for real.
        """
        answered = self.worked(edits={"harness.py": "print('edited')\n"},
                               verify=1)
        self.assertEqual(self.observation(answered)["status"], 1)

    def test_the_digest_names_the_exact_task_bytes_this_turn_read(self):
        import hashlib
        answered = self.worked(edits={"harness.py": "print('edited')\n"})
        with open(os.path.join(self.inputs, claude_agent.TASK_DOCUMENT),
                  "rb") as handle:
            raw = handle.read()
        self.assertEqual(self.observation(answered)["task_digest"],
                         "sha256:" + hashlib.sha256(raw).hexdigest())

    def test_the_observation_carries_no_boolean_and_no_verdict(self):
        """There is no `passed` in it. A status is what a child exited with;
        deciding whether that satisfies a requirement belongs to the consumer
        that holds the requirement."""
        answered = self.worked(edits={"harness.py": "print('edited')\n"})
        held = self.observation(answered)
        for absent in ("passed", "verified", "ok", "result"):
            self.assertNotIn(absent, held)
        # ASKED BY TYPE, because `0 == False` in Python and a status of zero is
        # exactly the value this observation is most often carrying.
        for name, value in held.items():
            with self.subTest(member=name):
                self.assertIsNot(value, True)
                self.assertIsNot(value, False)

    def test_the_proposal_claim_beside_it_is_unchanged(self):
        """The claim keeps exactly its members (06R: the recap alone): this
        adds a second observation rather than widening the first."""
        answered = self.worked(edits={"harness.py": "print('edited')\n"})
        self.assertEqual(sorted(self.claim(answered)),
                         sorted(claude_agent.CLAIM_MEMBERS))

    def test_a_turn_that_published_nothing_carries_neither(self):
        """No candidate, so nothing for either document to be about."""
        answered = self.worked()
        self.assertEqual(set(answered["outputs"][0]["result_metadata"]), {claude_agent.worker_response.SCHEMA})


def _diagnostic_record(**changes):
    document = {"type": "result", "subtype": "success", "is_error": True,
                "terminal_reason": "api_error", "api_error_status": None,
                "result": claude_agent.PROVIDER_OAUTH_EXPLANATION}
    document.update(changes)
    return json.dumps(document).encode()


class SupportedProviderDetail(AdapterCase):
    """W71879: real anonymous-pipe input, exact constant output, no provider run."""
    MARKER = "PROVIDER-DETAIL-SECRET-148870"
    speaking = TheStructuredRecordIsMappedAndNeverPublished.speaking
    turned = TheStructuredRecordIsMappedAndNeverPublished.turned
    published = TheStructuredRecordIsMappedAndNeverPublished.published

    def test_fixed_explanation_survives_real_pipe_and_untrusted_siblings_do_not(self):
        body = _diagnostic_record(request_id=self.MARKER,
                                  hidden={self.MARKER: self.MARKER})
        answer = self.turned(says=body.decode(), status=1, chunks=4)
        provider = self.result()["provider"]
        self.assertEqual("api-error", provider["failure_reason"])
        self.assertEqual("provider-failed", self.result()["disposition"])
        self.assertEqual("unable", answer["disposition"])
        self.assertEqual("authentication_failed", provider["diagnostic"]["classification"])
        self.assertEqual(claude_agent.PROVIDER_OAUTH_EXPLANATION,
                         provider["diagnostic"]["explanation"])
        self.assertIsNone(provider["diagnostic"]["request_id"])
        self.assertNotIn(self.MARKER.encode(), self.published())
        self.assertNotIn(self.MARKER, answer["recap"])

    def test_arbitrary_error_prose_is_withheld_but_http_status_survives(self):
        body = _diagnostic_record(result=self.MARKER, api_error_status=401,
                                  request_id=self.MARKER)
        answer = self.turned(says=body.decode(), status=1, chunks=3)
        detail = self.result()["provider"]["diagnostic"]
        self.assertEqual(401, detail["http_status"])
        self.assertEqual("unknown", detail["classification"])
        self.assertEqual("withheld", detail["explanation_status"])
        self.assertIsNone(detail["explanation"])
        self.assertNotIn(self.MARKER.encode(), self.published())
        self.assertNotIn(self.MARKER, answer["recap"])

    def test_zero_exit_does_not_publish_even_recognized_error_record(self):
        self.turned(says=_diagnostic_record().decode(), status=0)
        self.assertNotIn("diagnostic", self.result()["provider"])
        self.assertIsNone(self.result()["provider"]["failure_reason"])

    def test_partial_and_oversized_records_have_no_detail(self):
        for body, partial in [(_diagnostic_record(), True),
                              (_diagnostic_record()+b" "*65536, False)]:
            detail = claude_agent._provider_diagnostic(body, partial=partial)
            self.assertIsNone(detail["explanation"])
            self.assertIsNone(detail["http_status"])
            self.assertEqual("unavailable", detail["explanation_status"])

    def test_supported_record_and_full_constant_are_required(self):
        for changes in ({"type": "assistant"}, {"subtype": "error_during_execution"},
                        {"is_error": 1}, {"is_error": False},
                        {"terminal_reason": self.MARKER},
                        {"result": claude_agent.PROVIDER_OAUTH_EXPLANATION+self.MARKER},
                        {"result": {"text": claude_agent.PROVIDER_OAUTH_EXPLANATION}},
                        {"result": self.MARKER}):
            with self.subTest(changes=changes):
                detail = claude_agent._provider_diagnostic(_diagnostic_record(**changes), partial=False)
                self.assertEqual("unknown", detail["classification"])
                self.assertIsNone(detail["explanation"])
                self.assertNotIn(self.MARKER, json.dumps(detail))

    def test_http_status_is_typed_bounded_and_never_an_authentication_cause(self):
        for code in (400,401,403,429,500,599,True,False,399,600,-1,401.0,self.MARKER,None):
            detail = claude_agent._provider_diagnostic(_diagnostic_record(result="",api_error_status=code),partial=False)
            self.assertEqual(code if type(code) is int and 400<=code<=599 else None, detail["http_status"])
            self.assertEqual("unknown", detail["classification"])
            self.assertNotIn(self.MARKER,json.dumps(detail))

    def test_strict_parser_failures_cannot_leak_or_classify(self):
        good = _diagnostic_record().decode()
        for raw in (b"{",good.encode()+b" {}",b'[]',b'"x"',b'\xff',
                    (good[:-1]+',"is_error":true}').encode(),
                    (good[:-1]+',"other":NaN}').encode(),
                    (good[:-1]+',"other":'+"["*30000+"0"+"]"*30000+'}').encode()):
            detail = claude_agent._provider_diagnostic(raw,partial=False)
            self.assertEqual("unavailable",detail["explanation_status"])
            self.assertIsNone(detail["explanation"])
            self.assertIsNone(detail["http_status"])


class SupportedLineProviderDetail(LineCase):
    def test_line_proposal_retains_supported_detail_without_candidate(self):
        with mock.patch.object(ClaudeAgent,"_ran_provider",return_value=(1,_diagnostic_record(),False)):
            answer=self.worked()
        result=self.result()
        self.assertEqual("baton.dogfood-proposal/2",result["schema"])
        self.assertEqual("provider-failed",result["disposition"])
        self.assertEqual("unable",answer["disposition"])
        self.assertEqual(claude_agent.PROVIDER_OAUTH_EXPLANATION,result["provider"]["diagnostic"]["explanation"])
        self.assertEqual({},answer["outputs"][0]["result_metadata"])


class SupportedReviewProviderDetail(ReviewCase):
    def test_review_log_retains_detail_without_a_verdict(self):
        marker="PROVIDER-REVIEW-SECRET-148870"
        with mock.patch.object(ClaudeAgent,"_ran_provider",return_value=(1,_diagnostic_record(request_id=marker),False)):
            answer=self.reviewed(report=None)
        raw=self.read(self.logs(claude_agent.REVIEW_LOG));result=json.loads(raw)
        self.assertEqual("baton.review-log/1",result["schema"])
        self.assertIsNone(result["verdict"])
        self.assertEqual("unable",answer["disposition"])
        self.assertEqual(claude_agent.PROVIDER_OAUTH_EXPLANATION,result["provider"]["diagnostic"]["explanation"])
        self.assertNotIn(marker,raw)
        self.assertNotIn(marker,answer["recap"])
        self.assertIsNone(self.claim(answer))


class TheNativeSessionActivityObservation(AdapterCase):
    """W61599, approver ruling M61707: how much, never what.

    THE SOURCE IS THE ADAPTER'S OWN PRIVATE HOME. `_prepared_home` builds
    `$HOME/.claude` under this turn's scratch and puts exactly one entry in it
    -- the credential SYMLINK -- so native files appearing beneath it during a
    turn were written by this container's own provider invocation. No vendor
    directory layout is hardcoded and nothing is opened: what is observed is
    file metadata, and a LENGTH is content-free by construction, which is the
    only reason any of this may cross a container boundary at all.
    """

    def agent(self, *, home=None):
        return ClaudeAgent(run=self.provider(), home=home)

    def native(self, root, name, body):
        self.write(os.path.join(root, name), body)
        return os.path.join(root, name)

    def bound(self, scratch=None, *, home=None):
        """One agent with its baseline bound over a private `.claude`."""
        agent = self.agent(home=home)
        place = scratch if scratch is not None else os.path.join(self.home,
                                                                 "turn")
        os.makedirs(os.path.join(place, "home",
                                 claude_agent.PROVIDER_HOME_STATE),
                    exist_ok=True)
        agent._bound_activity(place)
        return agent, os.path.join(place, "home",
                                   claude_agent.PROVIDER_HOME_STATE)

    # -- the baseline --------------------------------------------------------

    def test_the_launch_path_performs_no_scan_and_no_stat(self):
        """THE BASELINE IS ADMITTED, NOT MEASURED. An earlier revision of this
        design scanned or stat-ed at launch; a bounded walk is still work the
        provider waits behind, and on a slow filesystem it is a turn delayed
        for a diagnostic."""
        agent = self.agent()
        refusing = mock.Mock(side_effect=AssertionError("the launch path "
                                                        "touched the disk"))
        with mock.patch.object(os, "scandir", refusing), \
                mock.patch.object(os, "listdir", refusing), \
                mock.patch.object(os, "stat", refusing), \
                mock.patch.object(os, "lstat", refusing):
            agent._bound_activity(os.path.join(self.home, "turn"))

    def test_a_scratch_this_process_made_counts_from_the_first_byte(self):
        """PROVED BY CONSTRUCTION. `tempfile.mkdtemp` answers a directory this
        process just created, so its `.claude` is provably empty of native
        files at that instant -- a true pre-launch zero with no scan."""
        agent, state = self.bound()
        self.native(state, "session.jsonl", "x" * 120)
        self.assertEqual(agent.observed_activity(), 120)

    def test_an_injected_or_reused_home_is_unknown_for_the_whole_operation(self):
        """AN UNPROVED HOME IS NEVER ESTIMATED. No scan reconstructs a baseline
        and no restored history is subtracted; the honest answer is unknown."""
        agent, state = self.bound(home=self.scratch)
        self.native(state, "session.jsonl", "x" * 120)
        self.assertIsNone(agent.observed_activity())

    def test_restored_history_under_an_unproved_home_fabricates_nothing(self):
        place = os.path.join(self.home, "restored")
        state = os.path.join(place, "home", claude_agent.PROVIDER_HOME_STATE)
        os.makedirs(state)
        self.native(state, "old.jsonl", "y" * 5000)
        agent = self.agent(home=place)
        agent._bound_activity(place)
        self.assertIsNone(agent.observed_activity())

    def test_an_agent_that_never_launched_a_provider_observes_nothing(self):
        self.assertIsNone(self.agent().observed_activity())

    # -- the accounting ------------------------------------------------------

    def test_the_total_is_monotonic_across_growth(self):
        agent, state = self.bound()
        place = self.native(state, "session.jsonl", "a" * 100)
        self.assertEqual(agent.observed_activity(), 100)
        with open(place, "a", encoding="utf-8") as writing:
            writing.write("b" * 50)
        self.assertEqual(agent.observed_activity(), 150)

    def test_a_second_file_contributes_its_whole_size_once(self):
        agent, state = self.bound()
        self.native(state, "one.jsonl", "a" * 100)
        self.assertEqual(agent.observed_activity(), 100)
        self.native(state, "projects/slug/two.jsonl", "b" * 40)
        self.assertEqual(agent.observed_activity(), 140)
        self.assertEqual(agent.observed_activity(), 140)

    def test_a_replaced_smaller_file_freezes_rather_than_going_backwards(self):
        """THE FORMULA THAT WOULD HAVE LIED. `sum(max(0, size - baseline))`
        drops from 100 to 80 when a grown file is replaced by a smaller one,
        and a count that can FALL is exactly what this projection must never
        say. Ambiguity freezes the total instead."""
        agent, state = self.bound()
        place = self.native(state, "session.jsonl", "a" * 100)
        self.assertEqual(agent.observed_activity(), 100)
        os.unlink(place)
        self.native(state, "session.jsonl", "b" * 80)
        self.assertEqual(agent.observed_activity(), 100)
        # AND IT DOES NOT RESUME. The source stayed ambiguous.
        with open(place, "a", encoding="utf-8") as writing:
            writing.write("c" * 1000)
        self.assertEqual(agent.observed_activity(), 100)

    def test_truncation_freezes_the_total(self):
        """FROZEN, NOT MERELY UNREDUCED. A file truncated IN PLACE keeps its
        identity, so the count could have carried on from the new size -- and
        the bytes it then counted would be a second accounting of bytes it had
        already reported. The growth after the truncation is what tells the
        two apart, so it is asserted rather than the instant value alone."""
        agent, state = self.bound()
        place = self.native(state, "session.jsonl", "a" * 100)
        self.assertEqual(agent.observed_activity(), 100)
        with open(place, "w", encoding="utf-8") as writing:
            writing.write("a" * 10)
        self.assertEqual(agent.observed_activity(), 100)
        with open(place, "a", encoding="utf-8") as writing:
            writing.write("b" * 1000)
        self.assertEqual(agent.observed_activity(), 100,
                         "the total resumed after an ambiguous source")

    def test_a_disappearing_file_freezes_the_total(self):
        agent, state = self.bound()
        place = self.native(state, "session.jsonl", "a" * 100)
        self.assertEqual(agent.observed_activity(), 100)
        os.unlink(place)
        self.assertEqual(agent.observed_activity(), 100)

    def test_a_home_that_does_not_exist_yet_is_unknown_and_not_a_zero(self):
        agent, state = self.bound()
        shutil.rmtree(state)
        self.assertIsNone(agent.observed_activity())

    # -- what is never counted ----------------------------------------------

    def test_the_credential_symlink_is_never_counted(self):
        """EXCLUDED TWICE OVER: it is a symlink, which the regular-file test
        refuses before any name is considered, and it is not a native file
        name either."""
        agent, state = self.bound()
        os.symlink(self.slot,
                   os.path.join(state, claude_agent.PROVIDER_CREDENTIAL))
        self.assertIsNone(agent.observed_activity())
        self.native(state, "session.jsonl", "a" * 10)
        self.assertEqual(agent.observed_activity(), 10)

    def test_a_link_pointing_at_a_large_file_is_not_followed(self):
        agent, state = self.bound()
        outside = os.path.join(self.home, "huge.jsonl")
        self.write(outside, "z" * 9000)
        os.symlink(outside, os.path.join(state, "pointer.jsonl"))
        self.assertIsNone(agent.observed_activity())

    def test_a_replaced_root_link_never_counts_foreign_activity(self):
        agent, state = self.bound()
        foreign = os.path.join(self.home, "foreign")
        self.native(foreign, "foreign.jsonl", "x" * 9000)
        os.rename(state, state + "-original")
        os.symlink(foreign, state)
        self.assertIsNone(agent.observed_activity())

    def test_a_directory_replaced_before_scanning_cannot_redirect_the_scan(self):
        agent, state = self.bound()
        child = os.path.join(state, "child")
        self.native(child, "own.jsonl", "x" * 7)
        foreign = os.path.join(self.home, "foreign")
        self.native(foreign, "foreign.jsonl", "x" * 9000)
        original = os.scandir
        calls = []

        def replaced(place):
            calls.append(place)
            if len(calls) == 2:
                os.rename(child, child + "-original")
                os.symlink(foreign, child)
            return original(place)

        with mock.patch.object(os, "scandir", replaced):
            total = agent.observed_activity()
        self.assertEqual(len(calls), 2, "replacement seam was not reached")
        self.assertIn(total, (None, 7), "foreign activity was attributed")

    def test_directory_acquisition_rejects_replacement_and_closes_descriptors(self):
        # Replace between no-follow entry stat and open, rather than after an
        # already-held descriptor. Both links and different ordinary objects
        # must fail toward unknown and release every descriptor we acquired.
        for link in (True, False):
            with self.subTest(link=link):
                scratch = os.path.join(self.home, "race-" + str(link))
                agent, state = self.bound(scratch)
                child = os.path.join(state, "child")
                self.native(child, "own.jsonl", "x" * 7)
                foreign = os.path.join(self.home, "foreign-" + str(link))
                self.native(foreign, "foreign.jsonl", "x" * 9000)
                opened, closed, replaced = [], [], []
                real_open, real_close = os.open, os.close

                def opening(path, flags, *args, **kwargs):
                    if path == "child" and not replaced:
                        replaced.append(True)
                        os.rename(child, child + "-original")
                        if link:
                            os.symlink(foreign, child)
                        else:
                            os.rename(foreign, child)
                    fd = real_open(path, flags, *args, **kwargs)
                    opened.append(fd)
                    return fd

                def closing(fd):
                    closed.append(fd)
                    real_close(fd)

                with mock.patch.object(os, "open", opening), \
                        mock.patch.object(os, "close", closing):
                    self.assertIsNone(agent.observed_activity())
                self.assertEqual(replaced, [True])
                self.assertCountEqual(opened, closed)

    def test_other_home_growth_is_not_activity(self):
        agent, state = self.bound()
        self.native(state, "settings.json", "{}" * 500)
        self.native(os.path.dirname(state), "history", "x" * 9000)
        self.assertIsNone(agent.observed_activity())

    # -- the bounds, all of which fail toward unknown ------------------------

    def test_exceeding_the_depth_yields_unknown_rather_than_a_sample(self):
        agent, state = self.bound()
        self.native(state, "session.jsonl", "a" * 100)
        self.assertEqual(agent.observed_activity(), 100)
        deep = os.path.join(state, *["down"] * (claude_agent.ACTIVITY_DEPTH
                                                + 1))
        self.native(deep, "deeper.jsonl", "b" * 10)
        # FROZEN AT THE LAST GOOD TOTAL, never a smaller or a sampled one.
        self.assertEqual(agent.observed_activity(), 100)
        self.assertEqual(agent.observed_activity(), 100)

    def test_exceeding_the_entry_bound_yields_unknown(self):
        """A SCAN THAT OVERRAN ITS BOUND REPORTS UNKNOWN RATHER THAN WHAT IT
        HAPPENED TO REACH. The native file is there and would be counted by an
        unbounded walk, so the answer distinguishes the bound from an empty
        result."""
        agent, state = self.bound()
        self.native(state, "session.jsonl", "a" * 90)
        for index in range(claude_agent.ACTIVITY_ENTRIES + 1):
            self.native(state, f"entry-{index}.txt", "x")
        self.assertIsNone(agent.observed_activity())

    def test_exceeding_the_tracked_file_bound_yields_unknown(self):
        agent, state = self.bound()
        for index in range(claude_agent.ACTIVITY_FILES + 1):
            self.native(state, f"session-{index}.jsonl", "x")
        self.assertIsNone(agent.observed_activity())

    def test_a_total_past_the_ceiling_is_unknown_rather_than_reported(self):
        """THE COUNT THIS READER COULD NOT COMPARE. A total outside the range
        the manager's parser carries is refused there, so reporting one here
        would be publishing a document nobody may read."""
        agent, _state = self.bound()
        with mock.patch.object(ClaudeAgent, "_activity_scan",
                               staticmethod(lambda _root: {
                                   (1, 1): claude_agent.MAX_ACTIVITY_BYTES
                                   + 2})):
            self.assertIsNone(agent.observed_activity())
            # AND IT STAYS UNKNOWN rather than answering again on the next
            # tick with a number the manager would refuse.
            self.assertIsNone(agent.observed_activity())

    # -- the whole turn ------------------------------------------------------

    def test_a_real_turn_observes_growth_before_it_completes(self):
        """THE NORMAL ADAPTER BOUNDARY, with a deterministic provider standing
        in for the real one. LABELLED SIMULATED-PROVIDER COVERAGE: it is not
        live-provider evidence and nothing here claims to be."""
        private = os.path.join(self.home, "private")
        os.makedirs(private)
        seen = []
        held = {}

        def run(argv, **options):
            if argv[0] == claude_agent.PROVIDER_PROGRAM:
                self.submit_proposal()
                # THE PROVIDER'S OWN HOME, as the adapter composed it.
                state = os.path.join(options["env"]["HOME"],
                                     claude_agent.PROVIDER_HOME_STATE)
                self.write(os.path.join(state, "projects", "slug",
                                        "session.jsonl"), "x" * 700)
                # OBSERVED WHILE THE TURN IS STILL RUNNING.
                seen.append(held["agent"].observed_activity())
                self.write(os.path.join(options["cwd"], "preflight.py"),
                           "def _observed_readable():\n    return False\n")
            return subprocess.CompletedProcess(argv, 0, None, None)

        with mock.patch.object(claude_agent, "PRIVATE_ROOT", private):
            held["agent"] = ClaudeAgent(run=run)
            answer = held["agent"].work({"contract": "the frozen task"},
                                        list(DECLARED))

        self.assertEqual(answer["disposition"], "completed")
        self.assertEqual(seen, [700])
        self.assertEqual(held["agent"].observed_activity(), 700)


class LineDeltaCase(LineCase):
    """W202663 D10 — the delta inventory's own harness.

    `act` is the provider doing something `edits=` cannot express — linking,
    deleting, chmodding, mkfifo -- and `verify_act` is the VERIFICATION
    child doing it, which is the window `_line_revalidated` exists for.
    Both run inside the same fake-provider seam every other case uses.
    """

    def provider(self, *, act=None, verify_act=None, **operands):
        base = super().provider(**operands)

        def run(argv, **options):
            if argv[0] == claude_agent.PROVIDER_PROGRAM and act is not None:
                act(options["cwd"])
            if argv[0] != claude_agent.PROVIDER_PROGRAM \
                    and verify_act is not None:
                verify_act(options["cwd"])
            return base(argv, **options)

        return run

    def populate_origin(self):
        super().populate_origin()
        os.symlink("harness.py",
                   os.path.join(self.origin, "committed-file-link"))
        os.makedirs(os.path.join(self.origin, "records"))
        self.write(os.path.join(self.origin, "records", "kept.txt"),
                   "baseline record\n")
        os.symlink("records",
                   os.path.join(self.origin, "committed-dir-link"))


class TheLineDeltaKeepsEveryProviderRule(LineDeltaCase):
    """The negative half of D10: what the whole-tree walk refused, the
    delta still refuses -- about the CHANGES, where the rules belong."""

    def test_an_untouched_linked_baseline_is_no_candidate_not_a_fault(self):
        """The exact D10 defect, inverted: committed links and all, a turn
        that changed nothing publishes an honest no-candidate."""
        answered = self.worked()
        # "unable" is the WORK answer's word; the proposal's own record
        # carries the fine-grained one, exactly as every clean turn does.
        self.assertEqual(answered["disposition"], "unable")
        self.assertEqual(self.result()["disposition"], "no-candidate")

    def test_the_reviewers_unrelated_ignored_cache_probe_publishes(self):
        """Review230027's own R1 reproduction, kept as the positive it must
        be: an unrelated ignored cache beside a constant-print harness
        edit. The old regime refused solely for the cache's omission; the
        selected behavior publishes the edit and disclosures the cache."""
        answered = self.worked(edits={
            ".gitignore": "unrelated-cache.txt\n",
            "unrelated-cache.txt": "scratch nobody reads\n",
            "harness.py": "print('a constant, no cache involved')\n"})
        self.assertEqual(answered["disposition"], "completed")
        record = self.result()
        self.assertEqual(record["collection"]["excluded_ignored"],
                         ["unrelated-cache.txt"])
        head = self.baton_commit()
        delivered = self.git("diff", "--name-only",
                             f"{self.base}..{head}").split()
        self.assertEqual(sorted(delivered), [".gitignore", "harness.py"])

    def test_a_provider_authored_link_is_carried_as_a_link(self):
        """06O rule B: no ending step refuses a link; it is carried as link
        text (never followed) and Baton commits it as a link (120000)."""
        answered = self.worked(edits={"harness.py": "print('beside a link')\n"},
                               act=lambda cwd: os.symlink(
                                   "/run/baton/credentials/claude",
                                   os.path.join(cwd, "exfil-link")))
        self.assertEqual(answered["disposition"], "completed")
        self.assertIn("exfil-link", self.result()["changed_paths"])
        head = self.baton_commit()
        self.assertEqual(self.git("ls-tree", "--format=%(objectmode)", head,
                                  "exfil-link").strip(), "120000")

    def test_a_retargeted_baseline_link_is_carried(self):
        def retarget(cwd):
            place = os.path.join(cwd, "committed-file-link")
            os.unlink(place)
            os.symlink("preflight.py", place)

        answered = self.worked(act=retarget)
        self.assertEqual(answered["disposition"], "completed")
        self.assertIn("committed-file-link", self.result()["changed_paths"])

    def test_a_verification_time_retarget_still_refuses(self):
        def retarget(cwd):
            place = os.path.join(cwd, "fresh-link")
            if os.path.islink(place):
                os.unlink(place)
                os.symlink("elsewhere", place)

        with self.assertRaises(TaskRefusal) as caught:
            self.worked(edits={"harness.py": "print('measured')\n"},
                        act=lambda cwd: os.symlink("harness.py", os.path.join(cwd, "fresh-link")),
                        verify_act=retarget)
        self.assertIn("changed the link at fresh-link", str(caught.exception))

    def test_a_special_file_is_no_veto_and_is_never_delivered(self):
        """Owner 12:47:17Z: an unrelated special file is not a collection
        veto. Git's own status does not surface a fifo at all, so the turn
        publishes without it -- nothing reads the pipe (a read would
        block), nothing delivers it, and the change set is exactly the
        edit."""
        answered = self.worked(
            edits={"harness.py": "print('beside a pipe')\n"},
            act=lambda cwd: os.mkfifo(os.path.join(cwd, "pipe")))
        self.assertEqual(answered["disposition"], "completed")
        os.remove(os.path.join(self.outputs, "pipe"))  # Baton skips specials (FILE-3)
        head = self.baton_commit()
        self.assertEqual(
            self.git("diff", "--name-only", f"{self.base}..{head}").split(),
            ["harness.py"])

    def test_a_mode_only_change_is_measured_and_published(self):
        """The executable bit is a change Git commits, so it is candidate
        material even with every byte identical."""
        answered = self.worked(act=lambda cwd: os.chmod(
            os.path.join(cwd, "harness.py"), 0o755))
        self.assertEqual(answered["disposition"], "completed")
        self.assertEqual(
            self.git("ls-tree", "--format=%(objectmode)", self.baton_commit(),
                     "harness.py").strip(), "100755")

    def test_a_baseline_deletion_is_published_as_a_deletion(self):
        answered = self.worked(edits={"harness.py": "print('kept')\n"},
                               act=lambda cwd: os.remove(
                                   os.path.join(cwd, "records", "kept.txt")))
        self.assertEqual(answered["disposition"], "completed")
        head = self.baton_commit()
        status = self.git("diff", "--name-status", f"{self.base}..{head}")
        self.assertIn("D\trecords/kept.txt", status)

    def test_a_verification_time_edit_still_refuses(self):
        def tamper(cwd):
            self.write(os.path.join(cwd, "harness.py"),
                       "print('swapped after measurement')\n")

        with self.assertRaises(TaskRefusal) as caught:
            self.worked(edits={"harness.py": "print('measured')\n"},
                        verify_act=tamper)
        self.assertIn("after its own verification command ran",
                      str(caught.exception))

    def test_a_verification_time_deletion_still_refuses(self):
        """06O rule F (restored from the base suite): verification deleting
        an UNCHANGED tracked file is caught, since Baton commits the
        workspace as it is."""
        with self.assertRaises(TaskRefusal) as caught:
            self.worked(edits={"harness.py": "print('measured')\n"},
                        verify_act=lambda cwd: os.remove(
                            os.path.join(cwd, "records", "kept.txt")))
        self.assertIn("disagree about the removal", str(caught.exception))

    def test_a_verification_time_addition_still_refuses(self):
        with self.assertRaises(TaskRefusal) as caught:
            self.worked(edits={"harness.py": "print('measured')\n"},
                        verify_act=lambda cwd: self.write(
                            os.path.join(cwd, "stray.txt"), "late\n"))
        self.assertIn("added stray.txt after the turn was measured",
                      str(caught.exception))



class TheGitLineVerificationViewCarriesWhatCaptureCarries(LineDeltaCase):
    """06O rule B (DESIGN FILE-3) on the `/3` Git-line path: the view the
    declared verification runs in is materialized the way Baton's capture
    treats the same files -- a FIFO skipped, a link copied as a link -- so a
    turn that leaves both still runs its verification."""

    def test_a_fifo_and_a_link_in_the_result_still_run_verification(self):
        from tests.manager import verification_fixtures as fixtures
        import verification_context as contract
        pin = fixtures.digest_of(fixtures.REPOSITORY / fixtures.VECTORS)
        landing = os.path.join(self.outputs, fixtures.VECTORS)
        os.makedirs(os.path.dirname(landing), exist_ok=True)
        shutil.copyfile(fixtures.REPOSITORY / fixtures.VECTORS, landing)
        self.git("add", "--all")
        self.git("commit", "-q", "--no-verify", "--message", "pinned vectors")
        base = self.git("rev-parse", "HEAD").strip()
        fixtures.gate_seal(self.inputs, pin_digest=pin)
        context = fixtures.gate_context(profile="git-line", base=base, pin_digest=pin)
        context.update(working_directory="candidate", import_roots=[], required_paths=["harness.py"])
        self.task(fixtures.gate_task(profile="git-line", base=base, pin_digest=pin, context=context,
                                     argv=["python3", "harness.py"]))

        def leave(cwd):
            os.mkfifo(os.path.join(cwd, "pipe"))
            os.symlink("harness.py", os.path.join(cwd, "fresh-link"))
        answered = self.worked(edits={"harness.py": "import os\n"
                                      "assert os.path.islink('fresh-link'), 'link not carried'\n"
                                      "assert not os.path.exists('pipe'), 'special copied'\n"},
                               act=leave)
        record = self.result()
        self.assertEqual(record["context"], contract.ready(), record)
        self.assertEqual(record["command"], contract.PASSED, record)
        self.assertEqual(answered["disposition"], "completed", answered)


class TheLineDeltaAdmitsTheRealRepositoryShape(LineDeltaCase):
    """The positive half of D10, at the measured scale.

    The live refusal was reproduced against 19,553 entries / 652 MB / 102
    committed links; this baseline is the same SHAPE past the same payload
    bounds -- more entries than MAX_SOURCE_ENTRIES, more bytes than
    MAX_SOURCE_BYTES, file and directory symlinks committed -- driven
    through the REAL work(): provider, measurement, verification,
    commit, representability and publication.
    """

    BULK_FILES = 2100
    BIG_BYTES = 66 * 1024 * 1024

    def populate_origin(self):
        super().populate_origin()
        for index in range(self.BULK_FILES):
            sub = os.path.join(self.origin, "bulk", f"d{index % 30:02d}")
            os.makedirs(sub, exist_ok=True)
            with open(os.path.join(sub, f"f{index:04d}.txt"), "w",
                      encoding="utf-8") as out:
                out.write(f"baseline {index}\n")
        with open(os.path.join(self.origin, "assets.bin"), "wb") as out:
            out.write(b"\x00" * self.BIG_BYTES)

    def test_the_shape_is_actually_past_the_payload_bounds(self):
        """The fixture proves it is the D10 shape, not a smaller stand-in."""
        self.assertGreater(self.BULK_FILES, claude_agent.MAX_SOURCE_ENTRIES)
        self.assertGreater(self.BIG_BYTES, claude_agent.MAX_SOURCE_BYTES)
        self.assertTrue(os.path.islink(
            os.path.join(self.outputs, "committed-file-link")))
        self.assertTrue(os.path.islink(
            os.path.join(self.outputs, "committed-dir-link")))

    def test_a_small_patch_publishes_through_verification(self):
        answered = self.worked(edits={
            "v12/tools/pool.py": "print('the candidate')\n",
            "v12/tests/test_pool.py": "print('its tests')\n"})
        self.assertEqual(answered["disposition"], "completed")
        self.assertEqual(self.result()["base"], self.base)
        head = self.baton_commit()
        status = self.git("diff", "--name-only", f"{self.base}..{head}")
        self.assertEqual(sorted(status.split()),
                         ["v12/tests/test_pool.py", "v12/tools/pool.py"])
        # THE LINKS SURVIVED PUBLICATION UNTOUCHED, which is the whole point:
        # baseline material is the repository's own business.
        self.assertEqual(
            self.git("ls-tree", "--format=%(objectmode)", head,
                     "committed-file-link").strip(), "120000")
        self.assertFalse(os.path.exists(self.proposal("objects.bundle")))
        # AND THE VERIFICATION REALLY RAN: the second child in the calls.
        self.assertEqual(len([argv for argv, _options in self.calls
                              if argv[0] != claude_agent.PROVIDER_PROGRAM]),
                         1)

    def test_a_baseline_edit_is_measured_by_bytes_not_by_git(self):
        answered = self.worked(edits={
            "bulk/d00/f0000.txt": "edited baseline member\n"})
        self.assertEqual(answered["disposition"], "completed")
        head = self.baton_commit()
        self.assertEqual(
            self.git("diff", "--name-only",
                     f"{self.base}..{head}").split(),
            ["bulk/d00/f0000.txt"])

    def test_the_payload_bound_still_binds_what_the_turn_authors(self):
        with self.assertRaises(TaskRefusal) as caught:
            self.worked(act=lambda cwd: self.write(
                os.path.join(cwd, "oversized.bin"),
                "x" * (claude_agent.MAX_SOURCE_BYTES + 1)))
        self.assertIn("exceeds this adapter's bound", str(caught.exception))

    def test_the_collection_bound_binds_the_change_list(self):
        def flood(cwd):
            for index in range(12):
                self.write(os.path.join(cwd, f"new-{index}.txt"), "x\n")

        with mock.patch.object(claude_agent, "MAX_LINE_STATUS_ENTRIES", 10):
            with self.assertRaises(TaskRefusal) as caught:
                self.worked(act=flood)
        self.assertIn("bound", str(caught.exception))


class TheVerifierLayoutIsSelectedAndProved(AdapterCase):
    """W325695 — the SELECTED trusted layout, and what it refuses.

    THE FIRST CUT OF THIS CLASS TESTED AUTO-DETECTION AND IS GONE. Review
    2026-10-28T03-09-09Z refused that design: choosing ordinary paths because
    the existing scratch roots happened to appear in the mount table let an
    arbitrary mounted directory opt into new semantics with no profile, image
    or adapter agreement, while a broken new-layout deployment degraded
    silently to the known defective path. The retained packet TASK.md says
    "No auto-detection of arbitrary directories" and requires an explicit
    versioned trusted runtime-layout selection. These cases test that.

    WHAT IS SUBSTITUTED, AND WHY IT HAS TO BE. Two facts belong to the
    corrected image and the kernel, and an unprivileged test can create
    neither: the private `tmpfs` mounts themselves, and the root-owned 0755
    image scaffolding above them. So the positive cases supply the MOUNT
    TABLE as an operand and relax the ancestor identity to this process's
    own, each at the single point that reads it. Everything else is real: the
    selection document on disk, every refusal, the object and mode checks,
    the ordinary pathnames handed out, and a REAL grandchild resolving them.

    WHAT IS NOT SUBSTITUTED AND NOT CLAIMED. That the selected topology holds
    in a corrected image, that the kernel refuses to rename a mount point
    under it, or that the capacity partition fits. Those are the separately
    selected corrected-image/kernel proof, and `TheSelectedPolicyConstants`
    below pins the constants this test relaxes so the relaxation cannot hide
    a changed policy.
    """

    ROOTS = ("HOME", "TMPDIR", "XDG_CACHE_HOME", "PYTHONPYCACHEPREFIX")

    def agent(self, roots=None, *, marker=True, document=None):
        """One adapter, with the three FIXED PATHS substituted per instance.

        THE THIRD SUBSTITUTION, and the one the corrected mechanism forces.
        The roots are now fixed at `/run/baton-verifier/{home,tmp,cache,
        pycache}` and the marker is image bytes at `/opt/baton/...`; an
        unprivileged test can create neither, and pointing the shipped
        constants at a temp tree is exactly the "arbitrary roots" hole review
        2026-10-28T03-25-24Z closed. So the substitution is per INSTANCE --
        the shipped class keeps the fixed constants, every refusal that
        concerns fixedness is driven against those shipped constants in
        `test_roots_outside_the_fixed_topology_refuse` and
        `test_the_shipped_roots_are_the_fixed_disjoint_topology`, and
        `TheSelectedPolicyConstants` pins them.
        """
        held = claude_agent.ClaudeAgent.__new__(claude_agent.ClaudeAgent)
        held._seen = {}
        if roots is not None:
            held.LAYOUT_ROOTS = roots
        held.LAYOUT_DOCUMENT = document if document is not None else os.path.join(
            self.home, "verifier-layout.json")
        held.LAYOUT_MARKER = os.path.join(self.home, "layout-marker.json")
        if marker and roots is not None:
            self.marker_for(held, roots)
        return held

    def marker_for(self, held, roots, **changed):
        """The image's own statement, written where that instance reads it."""
        document = dict(
            {"schema": claude_agent.ClaudeAgent.MARKER_SCHEMA,
             "layout_digest": self.digest_for(roots),
             "roots": roots,
             "filesystem": claude_agent.ClaudeAgent.LAYOUT_FILESYSTEM,
             "options": list(claude_agent.ClaudeAgent.LAYOUT_OPTIONS),
             "mode": claude_agent.ClaudeAgent.LAYOUT_MODE}, **changed)
        with open(held.LAYOUT_MARKER, "w", encoding="utf-8") as handle:
            json.dump(document, handle)
        return document

    @staticmethod
    def digest_for(roots):
        """Any stable identity for a topology; the product compares equality.

        The SHIPPED identity is `source_boundary.layout_digest()`, and
        `TheTopologyIsOneSelectionOnBothSides` proves the manager's document
        and this adapter's constants agree on it. Here the roots are
        substituted, so what is under test is that the two statements must
        MATCH -- not what the shipped digest happens to be.
        """
        return hashlib.sha256(
            json.dumps(roots, sort_keys=True).encode("utf-8")).hexdigest()

    def scratch_roots(self):
        """A prepared verifier scratch, as `_child_environments` makes one."""
        held = self.agent()
        scratch = os.path.join(self.scratch, "verifier")
        os.makedirs(scratch, exist_ok=True)
        os.chmod(scratch, 0o700)
        home = held._new_directory(scratch, claude_agent.VERIFICATION_HOME)
        _root, ephemera = held._new_ephemera(
            scratch, claude_agent.VERIFICATION_EPHEMERA)
        environment = held._closed_environment(
            home=home, roots=ephemera, scratch=scratch)
        return held, scratch, environment

    def selected_roots(self):
        """Four directories standing in for the image's mounted roots."""
        base = os.path.join(self.home, "selected")
        os.makedirs(base, exist_ok=True)
        os.chmod(base, 0o755)
        held = {}
        for name in self.ROOTS:
            place = os.path.join(base, name.lower())
            os.makedirs(place, exist_ok=True)
            os.chmod(place, 0o700)
            held[name] = place
        return held

    def selection(self, roots=None, **changed):
        roots = roots if roots is not None else self.selected_roots()
        held = {"schema": claude_agent.ClaudeAgent.LAYOUT_SCHEMA,
                "layout_digest": self.digest_for(roots),
                "roots": roots,
                "filesystem": "tmpfs",
                "options": ["rw", "noexec", "nosuid", "nodev"],
                "mode": 0o700,
                "uid": os.getuid(), "gid": os.getgid(),
                "image_digest": "sha256:" + "a" * 64,
                "profile_digest": "sha256:" + "d" * 64,
                "policy_digest": "sha256:" + "c" * 64,
                "adapter_digest": "sha256:" + "b" * 64}
        held.update(changed)
        return held

    def written(self, document):
        place = os.path.join(self.home, "verifier-layout.json")
        if document is None:
            if os.path.lexists(place):
                os.unlink(place)
        else:
            with open(place, "w", encoding="utf-8") as handle:
                if isinstance(document, str):
                    handle.write(document)
                else:
                    json.dump(document, handle)
        return place

    def facts_for(self, selection, *, omit=(), **changed):
        """A mount table carrying the selected roots. SUBSTITUTED.

        The two option layers are kept SEPARATE and are given different
        values on purpose: the per-mount set is what a real `mountinfo`
        field 6 carries for a `rw,noexec,nosuid,nodev` tmpfs bind, and the
        superblock set is what field 11 carries for the filesystem behind it
        -- which does NOT carry the per-mount flags. A fixture that put the
        same four in both layers would make the union and the layered check
        indistinguishable, which is how the union survived the first cut.
        """
        held = {}
        for index, (name, place) in enumerate(sorted(
                selection["roots"].items())):
            if name in omit:
                continue
            held[place] = dict(
                {"mount_id": str(100 + index), "parent_id": "0",
                 "device": "0:99", "root": "/", "point": place,
                 "options": {"rw", "noexec", "nosuid", "nodev", "relatime"},
                 "filesystem": selection["filesystem"],
                 "super_options": {"rw", "size=4096k", "inode64"}}, **changed)
        return held

    def under(self, selection, facts=None, *, ancestors=True, marker=True,
              roots=None):
        """Run with the substituted table and, optionally, scaffolding.

        `marker` chooses which IMAGE this runs on, because after review
        2026-10-28T03-25-24Z that is no longer a detail: `True` is a new
        image whose marker agrees with the selection, `None` is an OLD IMAGE
        with no marker at all, and a dict is a new image whose marker says
        something else.
        """
        facts = facts if facts is not None else self.facts_for(selection)
        held = [mock.patch.object(claude_agent.ClaudeAgent, "_mount_facts",
                                  classmethod(lambda cls, place=None: facts))]
        place = os.path.join(self.home, "layout-marker.json")
        if marker is None:
            # An old image: the marker is simply not there.
            if os.path.lexists(place):
                os.unlink(place)
        else:
            roots = (roots if roots is not None
                     else (selection["roots"]
                           if isinstance(selection, dict)
                           and isinstance(selection.get("roots"), dict)
                           else self.selected_roots()))
            document = dict(
                {"schema": claude_agent.ClaudeAgent.MARKER_SCHEMA,
                 "layout_digest": self.digest_for(roots),
                 "roots": roots,
                 "filesystem": claude_agent.ClaudeAgent.LAYOUT_FILESYSTEM,
                 "options": list(claude_agent.ClaudeAgent.LAYOUT_OPTIONS),
                 "mode": claude_agent.ClaudeAgent.LAYOUT_MODE},
                **(marker if isinstance(marker, dict) else {}))
            with open(place, "w", encoding="utf-8") as handle:
                json.dump(document, handle)
            # THE FIXED ROOTS AND THE MARKER PATH ARE SUBSTITUTED TOGETHER,
            # and only here. The shipped class keeps
            # `/run/baton-verifier/{home,tmp,cache,pycache}` and
            # `/opt/baton/verifier-layout-marker.json`; an unprivileged test
            # can create neither the mounts nor root-owned image bytes. Every
            # case about the roots being FIXED is driven against the shipped
            # constants instead -- see
            # `test_roots_outside_the_fixed_topology_refuse` and
            # `TheSelectedPolicyConstants`.
            held.append(mock.patch.object(claude_agent.ClaudeAgent,
                                          "LAYOUT_ROOTS", roots))
        held.append(mock.patch.object(claude_agent.ClaudeAgent,
                                      "LAYOUT_MARKER", place))
        if ancestors:
            # THE IMAGE SCAFFOLDING IS SUBSTITUTED, and this is the only
            # place that does it. An unprivileged test cannot create
            # root-owned 0755 ancestors in a read-only rootfs, so the
            # ancestor proof is stood down for the positive compositions and
            # driven DIRECTLY against real paths by the two ancestor cases
            # below. `TheSelectedPolicyConstants` pins the constants.
            held.append(mock.patch.object(claude_agent.ClaudeAgent,
                                          "_proved_ancestors",
                                          lambda self, place, facts: None))
        return held

    def composed(self, selection, facts=None, *, ancestors=True):
        held, _scratch, environment = self.scratch_roots()
        place = self.written(selection)
        with mock.patch.object(claude_agent.ClaudeAgent, "LAYOUT_DOCUMENT",
                               place):
            with contextlib.ExitStack() as stack:
                for one in self.under(selection, facts, ancestors=ancestors):
                    stack.enter_context(one)
                answered = held._pinned_environment("ignored", environment)
        pinned, directories = answered
        self.addCleanup(lambda: [os.close(one) for _n, one in directories])
        return held, environment, pinned, directories

    def refusing(self, selection, facts=None, *, ancestors=True, marker=True,
                 roots=None):
        held, _scratch, environment = self.scratch_roots()
        place = self.written(selection)
        with mock.patch.object(claude_agent.ClaudeAgent, "LAYOUT_DOCUMENT",
                               place):
            with contextlib.ExitStack() as stack:
                standin = (selection if isinstance(selection, dict)
                           else self.selection())
                for one in self.under(standin, facts,
                                      ancestors=ancestors, marker=marker,
                                      roots=roots):
                    stack.enter_context(one)
                with self.assertRaises(claude_agent.TaskRefusal) as caught:
                    held._pinned_environment("ignored", environment)
        return str(caught.exception)

    # -- the selected legacy case, which must cost nothing ------------------

    def test_no_selection_is_legacy_and_reads_no_mount_table(self):
        """EXPLICITLY LEGACY, and not by consulting the new table.

        Review [R1] asked for this by name: a legacy deployment must not
        acquire a new-table dependency merely to be told it is legacy. The
        mount reader is replaced with one that fails the test if called.
        """
        held, scratch, environment = self.scratch_roots()
        place = self.written(None)

        def refuse(cls, place=None):
            raise AssertionError("legacy read the mount table")

        with mock.patch.object(claude_agent.ClaudeAgent, "LAYOUT_DOCUMENT",
                               place):
            with mock.patch.object(claude_agent.ClaudeAgent, "_mount_facts",
                                   classmethod(refuse)):
                self.assertIsNone(held._selected_layout())
                pinned, directories = held._pinned_environment(scratch,
                                                               environment)
        self.addCleanup(lambda: [os.close(one) for _n, one in directories])
        for name in self.ROOTS:
            self.assertRegex(pinned[name], r"\A/proc/self/fd/[0-9]+\Z")

    # -- the compatible pair ------------------------------------------------

    def test_the_selected_layout_supplies_ordinary_stable_paths(self):
        """THE CORRECTION. The selection's own fixed paths, no alias."""
        _held, environment, pinned, _d = self.composed(self.selection())
        with open(os.path.join(self.home, "verifier-layout.json"),
                  encoding="utf-8") as reading:
            selected = json.load(reading)
        for name in self.ROOTS:
            self.assertEqual(pinned[name], selected["roots"][name])
            self.assertNotIn("/proc/self/fd/", pinned[name])
            # AND NOT THE MUTABLE SCRATCH ENVIRONMENT, which is review [R2]'s
            # other half: the scratch roots are not the input to this path.
            self.assertNotEqual(pinned[name], environment[name])
        self.assertEqual(pinned["PATH"], environment["PATH"])

    def test_a_real_grandchild_resolves_the_selected_roots(self):
        """THE DEFECT ITSELF, at the boundary that produced it."""
        _held, _environment, pinned, _d = self.composed(self.selection())
        program = (
            "import os, subprocess, sys\n"
            "inner = ('import os\\n'\n"
            "         'p = os.path.join(os.environ[\"TMPDIR\"], \"nested\")\\n'\n"
            "         'os.makedirs(p, exist_ok=True)\\n'\n"
            "         'open(os.path.join(p, \"marker\"), \"w\").write(\"ok\")\\n'\n"
            "         'print(os.path.realpath(p))\\n')\n"
            "done = subprocess.run([sys.executable, '-c', inner],\n"
            "                      capture_output=True, text=True)\n"
            "sys.stdout.write(done.stdout)\n"
            "sys.stderr.write(done.stderr)\n"
            "sys.exit(done.returncode)\n")
        done = subprocess.run([sys.executable, "-c", program], env=pinned,
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(),
                         os.path.realpath(os.path.join(pinned["TMPDIR"],
                                                       "nested")))
        self.assertEqual(os.path.realpath(pinned["TMPDIR"]),
                         os.path.abspath(pinned["TMPDIR"]))

    def test_the_descriptor_form_is_what_a_grandchild_cannot_resolve(self):
        """THE CONTROL. Without this the case above proves nothing."""
        held, scratch, environment = self.scratch_roots()
        with mock.patch.object(claude_agent.ClaudeAgent, "LAYOUT_DOCUMENT",
                               self.written(None)):
            pinned, directories = held._pinned_environment(scratch,
                                                           environment)
        self.addCleanup(lambda: [os.close(one) for _n, one in directories])
        program = (
            "import os, subprocess, sys\n"
            "inner = ('import os\\n'\n"
            "         'os.makedirs(os.path.join(os.environ[\"TMPDIR\"], \"n\"))\\n')\n"
            "done = subprocess.run([sys.executable, '-c', inner],\n"
            "                      capture_output=True, text=True)\n"
            "sys.exit(done.returncode)\n")
        done = subprocess.run(
            [sys.executable, "-c", program], env=pinned,
            pass_fds=tuple(one for _n, one in directories),
            capture_output=True, text=True, timeout=120)
        self.assertNotEqual(done.returncode, 0,
                            "a grandchild resolved a per-process alias")

    # -- the two incompatibility directions ---------------------------------

    def test_an_old_image_with_a_new_layout_selection_refuses(self):
        """A selection this worker does not read is not a fallback."""
        said = self.refusing(self.selection(
            schema="baton.v12.verifier-layout/2"))
        self.assertIn("baton.v12.verifier-layout/2", said)
        self.assertIn("refuses here rather than at the provider", said)

    def test_a_new_image_with_a_missing_mount_refuses(self):
        """New image, layout selected, topology absent."""
        selection = self.selection()
        said = self.refusing(selection,
                             self.facts_for(selection, omit=("TMPDIR",)))
        self.assertIn("not a mount point", said)
        self.assertIn("TMPDIR", said)

    def test_a_malformed_selection_is_not_legacy(self):
        said = self.refusing("{not json")
        self.assertIn("is not a readable document", said)
        self.assertIn("does not fall back to the old one", said)

    def test_a_selection_wider_than_the_read_ceiling_refuses(self):
        """BOUNDED AT THE READ, like every other document this workload
        consumes -- `_read_task`'s 1 MiB. A `json.load` on a file object
        reads to EOF, so an unbounded reader would consume whatever was
        delivered before refusing it."""
        said = self.refusing(
            " " * (claude_agent.ClaudeAgent.MAX_LAYOUT_BYTES + 1) + "{}")
        self.assertIn("larger than", said)
        self.assertIn(str(claude_agent.ClaudeAgent.MAX_LAYOUT_BYTES), said)

    def test_a_selection_missing_a_member_refuses(self):
        held = self.selection()
        del held["image_digest"]
        self.assertIn("missing image_digest", self.refusing(held))

    def test_a_selection_naming_other_roots_refuses(self):
        """A root the ADAPTER does not prove is not a root it accepts.

        Review 2026-10-28T03-25-24Z [R1]: "Roots are checked as canonical
        absolute strings, not against fixed /run/baton-verifier/{home,tmp,
        cache,pycache} or a disjoint topology." The selection now has to name
        the topology this adapter proves, so the marker here states the right
        one and the document states something else.
        """
        correct = self.selected_roots()
        other = dict(correct)
        other["TMPDIR"] = os.path.join(self.home, "elsewhere")
        os.makedirs(other["TMPDIR"], exist_ok=True)
        os.chmod(other["TMPDIR"], 0o700)
        said = self.refusing(
            self.selection(roots=other,
                           layout_digest=self.digest_for(correct)),
            roots=correct)
        self.assertIn("proves exactly", said)
        self.assertIn("fixed image scaffolding", said)

    def test_the_same_directory_for_two_roles_refuses(self):
        """THE REVIEW'S OWN COUNTEREXAMPLE, driven.

        "The same mounted directory could be named for all four roles by this
        parser." It cannot now: the four fixed roots are disjoint and the
        selection is compared against them as a whole mapping, so one
        directory named for every role is not the topology.
        """
        correct = self.selected_roots()
        one = correct["TMPDIR"]
        collapsed = {name: one for name in self.ROOTS}
        said = self.refusing(
            self.selection(roots=collapsed,
                           layout_digest=self.digest_for(correct)),
            roots=correct)
        self.assertIn("proves exactly", said)
        self.assertIn("no two of them may name one directory", said)

    def test_roots_outside_the_fixed_topology_refuse(self):
        """Against the SHIPPED constants, with nothing substituted.

        The fixedness itself cannot be tested through `under`, which
        substitutes the roots so the mounts can be simulated. So this case
        uses the shipped `LAYOUT_ROOTS` as the trusted expectation and offers
        a selection naming an arbitrary mounted directory -- the exact shape
        the refused auto-detection design allowed.
        """
        held = self.agent()
        shipped = claude_agent.ClaudeAgent.LAYOUT_ROOTS
        self.marker_for(held, shipped)
        arbitrary = {name: os.path.join(self.home, name.lower())
                     for name in self.ROOTS}
        with open(held.LAYOUT_DOCUMENT, "w", encoding="utf-8") as handle:
            json.dump(self.selection(roots=arbitrary,
                                     layout_digest=self.digest_for(shipped)),
                      handle)
        with self.assertRaises(claude_agent.TaskRefusal) as caught:
            held._selected_layout()
        said = str(caught.exception)
        self.assertIn("/run/baton-verifier/home", said)
        self.assertIn("proves exactly", said)

    def test_a_relative_selected_root_refuses(self):
        correct = self.selected_roots()
        other = dict(correct)
        other["TMPDIR"] = "relative/tmp"
        self.assertIn("proves exactly",
                      self.refusing(
                          self.selection(
                              roots=other,
                              layout_digest=self.digest_for(correct)),
                          roots=correct))

    # -- the topology facts, each one -------------------------------------

    def test_a_wrong_filesystem_refuses(self):
        selection = self.selection()
        said = self.refusing(selection,
                             self.facts_for(selection, filesystem="ext4"))
        self.assertIn("ext4", said)
        self.assertIn("tmpfs", said)

    def test_missing_mount_options_refuse(self):
        selection = self.selection()
        facts = self.facts_for(selection, options={"rw", "nosuid"},
                               super_options={"rw", "nosuid"})
        said = self.refusing(selection, facts)
        self.assertIn("mounted without", said)
        self.assertIn("noexec", said)

    # THE ANCESTOR PROOF, DRIVEN DIRECTLY against real paths, because the
    # positive compositions stand it down and a stood-down check must still
    # be shown to work.

    def test_a_writable_ancestor_mount_refuses(self):
        """The immutable-ancestor requirement, on a real directory tree."""
        held = self.agent()
        selection = self.selection()
        place = selection["roots"]["TMPDIR"]
        ancestor = os.path.dirname(place)
        facts = {ancestor: {"mount_id": "2", "parent_id": "1",
                            "device": "0:98", "root": "/", "point": ancestor,
                            "options": {"rw"}, "filesystem": "tmpfs",
                            "super_options": {"rw"}}}
        with mock.patch.object(claude_agent.ClaudeAgent,
                               "LAYOUT_ANCESTOR_UID", os.getuid()):
            with mock.patch.object(claude_agent.ClaudeAgent,
                                   "LAYOUT_ANCESTOR_MODE", 0o755):
                with self.assertRaises(claude_agent.TaskRefusal) as caught:
                    held._proved_ancestors(place, facts)
        said = str(caught.exception)
        self.assertIn("WRITABLE mount", said)
        self.assertIn("mutable ancestor", said)

    def test_a_foreign_owned_ancestor_refuses(self):
        """With the SHIPPED policy in force, a test-owned ancestor fails."""
        held = self.agent()
        selection = self.selection()
        with self.assertRaises(claude_agent.TaskRefusal) as caught:
            held._proved_ancestors(selection["roots"]["TMPDIR"], {})
        said = str(caught.exception)
        self.assertIn("ancestor", said)
        self.assertIn("image material owned by 0", said)

    def test_the_ancestor_proof_accepts_a_real_root_owned_chain(self):
        """AND IT ACCEPTS ONE. `/run` on this host is root-owned 0755.

        A refusal-only proof could be a function that refuses everything, so
        the positive direction is driven against a real path whose ancestors
        this host genuinely owns as image-like scaffolding.
        """
        held = self.agent()
        if not os.path.isdir("/run") or os.stat("/run").st_uid != 0:
            self.skipTest("this host has no root-owned /run to prove against")
        held._proved_ancestors("/run/anything", {})

    def test_a_widened_root_mode_refuses(self):
        selection = self.selection()
        os.chmod(selection["roots"]["XDG_CACHE_HOME"], 0o750)
        said = self.refusing(selection, self.facts_for(selection))
        self.assertIn("0750", said)
        self.assertIn("XDG_CACHE_HOME", said)

    def test_a_root_owned_by_another_identity_refuses(self):
        """The trusted identity is the SELECTION's, never the ambient one."""
        selection = self.selection(uid=os.getuid() + 4242,
                                   gid=os.getgid() + 4242)
        said = self.refusing(selection, self.facts_for(selection))
        self.assertIn("trusted identity", said)

    def test_a_root_replaced_by_a_link_refuses(self):
        selection = self.selection()
        place = selection["roots"]["TMPDIR"]
        elsewhere = os.path.join(self.home, "surrogate")
        os.makedirs(elsewhere, exist_ok=True)
        os.chmod(elsewhere, 0o700)
        os.rmdir(place)
        os.symlink(elsewhere, place)
        said = self.refusing(selection, self.facts_for(selection))
        self.assertIn("cannot be opened as a directory", said)

    def test_no_descriptor_leaks_when_a_later_root_refuses(self):
        selection = self.selection()
        os.chmod(selection["roots"]["XDG_CACHE_HOME"], 0o755)
        before = descriptors.count()
        self.refusing(selection, self.facts_for(selection))
        self.assertLessEqual(descriptors.count(), before)

    # -- before the provider ------------------------------------------------

    def test_the_agreement_happens_before_either_child(self):
        """TASK.md: agree before provider launch, not at verification."""
        held, _scratch, _environment = self.scratch_roots()
        selection = self.selection(schema="baton.v12.verifier-layout/9")
        with mock.patch.object(claude_agent.ClaudeAgent, "LAYOUT_DOCUMENT",
                               self.written(selection)):
            with contextlib.ExitStack() as stack:
                for one in self.under(selection):
                    stack.enter_context(one)
                with self.assertRaises(claude_agent.TaskRefusal) as caught:
                    held._layout_preflight()
        self.assertIn("refuses here rather than at the provider",
                      str(caught.exception))

    def test_a_new_image_with_no_delivered_selection_refuses(self):
        """THE OTHER DIRECTION, and the one absence used to swallow.

        Review 2026-10-28T03-25-24Z [R1]: "Absence still unconditionally
        chooses legacy... so missing configuration for the selected new pair
        refuses before provider." A new image whose layout delivery did not
        arrive must NOT run the descendant-incompatible descriptor path it
        was built to leave behind.
        """
        held, _scratch, _environment = self.scratch_roots()
        place = self.written(None)
        with mock.patch.object(claude_agent.ClaudeAgent, "LAYOUT_DOCUMENT",
                               place):
            with contextlib.ExitStack() as stack:
                for one in self.under(self.selection()):
                    stack.enter_context(one)
                with self.assertRaises(claude_agent.TaskRefusal) as caught:
                    held._layout_preflight()
        said = str(caught.exception)
        self.assertIn("no trusted layout selection was delivered", said)
        self.assertIn("refuses before the provider", said)

    def test_a_marker_declaring_another_topology_refuses(self):
        """The image's own statement is checked against this adapter too.

        An image whose scaffolding is somewhere else cannot authorise itself
        by shipping a marker that agrees with an equally wrong document.
        """
        held = self.agent()
        shipped = claude_agent.ClaudeAgent.LAYOUT_ROOTS
        elsewhere = {name: f"/run/somewhere/{name.lower()}"
                     for name in self.ROOTS}
        self.marker_for(held, elsewhere)
        with open(held.LAYOUT_DOCUMENT, "w", encoding="utf-8") as handle:
            json.dump(self.selection(roots=elsewhere), handle)
        with self.assertRaises(claude_agent.TaskRefusal) as caught:
            held._selected_layout()
        said = str(caught.exception)
        self.assertIn("marker declares roots", said)
        self.assertIn(shipped["HOME"], said)

    def test_the_preflight_releases_what_it_proved(self):
        """It proves and lets go; the verifier's descriptors are its own."""
        held, _scratch, _environment = self.scratch_roots()
        selection = self.selection()
        before = descriptors.count()
        with mock.patch.object(claude_agent.ClaudeAgent, "LAYOUT_DOCUMENT",
                               self.written(selection)):
            with contextlib.ExitStack() as stack:
                for one in self.under(selection):
                    stack.enter_context(one)
                self.assertIsNotNone(held._layout_preflight())
        self.assertLessEqual(descriptors.count(), before)

    # -- after the provider -------------------------------------------------

    def test_the_selected_roots_are_reproved_after_the_provider(self):
        selection = self.selection()
        held, _environment, pinned, directories = self.composed(selection)
        with mock.patch.object(claude_agent.ClaudeAgent, "LAYOUT_DOCUMENT",
                               os.path.join(self.home,
                                            "verifier-layout.json")):
            with contextlib.ExitStack() as stack:
                for one in self.under(selection):
                    stack.enter_context(one)
                answered = held._revalidated_directories(pinned, directories)
        self.assertEqual(sorted(answered),
                         sorted(one for _n, one in directories))

    def test_a_root_remounted_writable_while_the_provider_ran_refuses(self):
        """LIFETIME. The selected binding expires when the topology does."""
        selection = self.selection()
        held, _environment, pinned, directories = self.composed(selection)
        facts = self.facts_for(selection, options={"rw"},
                               super_options={"rw"})
        with mock.patch.object(claude_agent.ClaudeAgent, "LAYOUT_DOCUMENT",
                               os.path.join(self.home,
                                            "verifier-layout.json")):
            with contextlib.ExitStack() as stack:
                for one in self.under(selection, facts):
                    stack.enter_context(one)
                with self.assertRaises(claude_agent.TaskRefusal) as caught:
                    held._revalidated_directories(pinned, directories)
        self.assertIn("now mounted without", str(caught.exception))

    def test_a_read_only_mount_over_a_writable_superblock_refuses(self):
        """THE REVIEW'S OWN COUNTEREXAMPLE TO THE UNION, driven.

        Review 2026-10-28T03-25-24Z [R2]: "_proved_root and revalidation
        combine per-mount and superblock option sets. That union can report
        rw from the filesystem while the mount is ro." Here the mount is `ro`
        and the superblock is `rw`, so the union the first cut computed
        contained `rw` and passed. The layered check refuses, and the mount
        layer is what the kernel actually applies.
        """
        selection = self.selection()
        facts = self.facts_for(
            selection, options={"ro", "noexec", "nosuid", "nodev"},
            super_options={"rw", "size=4096k"})
        said = self.refusing(selection, facts)
        self.assertIn("not effectively writable", said)
        self.assertIn("'ro'", said)

    def test_a_read_only_superblock_under_a_writable_mount_refuses(self):
        """The other direction, which the kernel also decides.

        A read-only superblock makes every mount of it read-only no matter
        what the per-mount options say, so `rw` in field 6 is not enough.
        """
        selection = self.selection()
        facts = self.facts_for(
            selection, options={"rw", "noexec", "nosuid", "nodev"},
            super_options={"ro", "size=4096k"})
        self.assertIn("not effectively writable",
                      self.refusing(selection, facts))

    def test_per_mount_flags_are_not_satisfied_by_the_superblock(self):
        """`noexec` on the superblock does not make THIS mount noexec.

        A bind of the same superblock can lack the flag entirely, so the
        per-mount layer is the only one that answers for this mount -- and
        `noexec` is what keeps a writable verifier root from being a place to
        run code.
        """
        selection = self.selection()
        facts = self.facts_for(
            selection, options={"rw"},
            super_options={"rw", "noexec", "nosuid", "nodev"})
        said = self.refusing(selection, facts)
        self.assertIn("nodev, noexec, nosuid", said)
        self.assertIn("a superblock's own copy does not supply", said)

    def test_a_root_replaced_by_an_identical_mount_refuses(self):
        """MOUNT IDENTITY, BOUND ACROSS THE TWO CHECKS.

        Review [R2]: "Mount identity fields are parsed but not bound across
        checks; retain/prove exact mount/object lifetime required by the
        accepted mechanism." A root unmounted and a FRESH tmpfs mounted at
        the same path with the same type and the same options satisfies every
        per-field check; what it is not is the object the proof was taken
        over, and only the retained mount identity can say so.
        """
        selection = self.selection()
        held, _environment, pinned, directories = self.composed(selection)
        facts = self.facts_for(selection)
        for place in facts:
            facts[place]["mount_id"] = "9999"
        with mock.patch.object(claude_agent.ClaudeAgent, "LAYOUT_DOCUMENT",
                               os.path.join(self.home,
                                            "verifier-layout.json")):
            with contextlib.ExitStack() as stack:
                for one in self.under(selection, facts):
                    stack.enter_context(one)
                with self.assertRaises(claude_agent.TaskRefusal) as caught:
                    held._revalidated_directories(pinned, directories)
        said = str(caught.exception)
        self.assertIn("is a different mount than the one that was proved",
                      said)
        self.assertIn("mount_id", said)

    def test_the_ancestors_are_actually_reproved_after_the_provider(self):
        """The claim and the enforced lifecycle now MATCH.

        Review [R2]: "Revalidation comments claim ancestor reproof but current
        revalidation does not call _proved_ancestors. Ensure actual enforced
        lifecycle matches claims." The previous cut's comment said they were
        re-asked and the code never called it. This case fails if the call is
        removed again: the ancestor proof is replaced with one that refuses,
        and revalidation must reach it.
        """
        selection = self.selection()
        held, _environment, pinned, directories = self.composed(selection)
        reached = []

        def refuse(self, place, facts):
            reached.append(place)
            raise claude_agent.TaskRefusal(
                f"a writable ancestor appeared above {place}")

        with mock.patch.object(claude_agent.ClaudeAgent, "LAYOUT_DOCUMENT",
                               os.path.join(self.home,
                                            "verifier-layout.json")):
            with contextlib.ExitStack() as stack:
                for one in self.under(selection, ancestors=False):
                    stack.enter_context(one)
                stack.enter_context(mock.patch.object(
                    claude_agent.ClaudeAgent, "_proved_ancestors", refuse))
                with self.assertRaises(claude_agent.TaskRefusal) as caught:
                    held._revalidated_directories(pinned, directories)
        self.assertTrue(reached, "revalidation never re-asked the ancestors")
        self.assertIn("a writable ancestor appeared above",
                      str(caught.exception))

    def test_a_root_unmounted_while_the_provider_ran_refuses(self):
        selection = self.selection()
        held, _environment, pinned, directories = self.composed(selection)
        facts = self.facts_for(selection, omit=("TMPDIR",))
        with mock.patch.object(claude_agent.ClaudeAgent, "LAYOUT_DOCUMENT",
                               os.path.join(self.home,
                                            "verifier-layout.json")):
            with contextlib.ExitStack() as stack:
                for one in self.under(selection, facts):
                    stack.enter_context(one)
                with self.assertRaises(claude_agent.TaskRefusal) as caught:
                    held._revalidated_directories(pinned, directories)
        self.assertIn("no longer a mount point", str(caught.exception))

    def test_the_descriptor_form_revalidation_is_unchanged(self):
        """PRESERVED. The legacy form still validates exactly as it did."""
        held, scratch, environment = self.scratch_roots()
        with mock.patch.object(claude_agent.ClaudeAgent, "LAYOUT_DOCUMENT",
                               self.written(None)):
            pinned, directories = held._pinned_environment(scratch,
                                                           environment)
            self.addCleanup(lambda: [os.close(one) for _n, one in directories])
            answered = held._revalidated_directories(pinned, directories)
            self.assertEqual(sorted(answered),
                             sorted(one for _n, one in directories))
            moved = dict(pinned, TMPDIR="/proc/self/fd/99999")
            with self.assertRaises(claude_agent.TaskRefusal):
                held._revalidated_directories(moved, directories)


class TheSelectedPolicyConstants(unittest.TestCase):
    """W325695 — the policy the cases above relax, pinned here.

    `TheVerifierLayoutIsSelectedAndProved` substitutes the root-owned 0755
    scaffolding because an unprivileged test cannot create it. That
    substitution must not be able to hide a changed policy, so the shipped
    constants are asserted directly.
    """

    def test_the_selected_topology_is_the_one_the_packet_names(self):
        held = claude_agent.ClaudeAgent
        self.assertEqual(held.LAYOUT_FILESYSTEM, "tmpfs")
        self.assertEqual(sorted(held.LAYOUT_OPTIONS),
                         sorted(("rw", "noexec", "nosuid", "nodev")))
        self.assertEqual(held.LAYOUT_ANCESTOR_UID, 0)
        self.assertEqual(held.LAYOUT_ANCESTOR_MODE, 0o755)
        self.assertEqual(held.LAYOUT_SCHEMA, "baton.v12.verifier-layout/1")
        self.assertEqual(held.LAYOUT_DOCUMENT,
                         "/run/baton/verifier-layout.json")

    def test_the_real_mount_table_parses_with_every_field(self):
        """REAL mountinfo, and the fields review [R2] required kept."""
        # 03Q: inside confined verification /proc/self is denied; the
        # boundary grants exactly its supervisor's table, in this same mount
        # namespace, and delivers its path. Read that real table instead.
        granted = os.environ.get("BATON_VERIFICATION_MOUNTINFO")
        with mock.patch.object(claude_agent.ClaudeAgent, "MOUNTINFO", granted or claude_agent.ClaudeAgent.MOUNTINFO):
            facts = claude_agent.ClaudeAgent._mount_facts()
        self.assertIn("/", facts)
        for place, one in facts.items():
            self.assertTrue(place.startswith("/"), place)
            for member in ("mount_id", "parent_id", "root", "filesystem"):
                self.assertTrue(one[member], (place, member))
            self.assertIsInstance(one["options"], set)
            self.assertIsInstance(one["super_options"], set)
        # The root filesystem's own options must include a mode, which is a
        # fact about this host rather than about the parser.
        self.assertTrue(facts["/"]["options"] & {"rw", "ro"})

    def test_an_unreadable_mount_table_refuses(self):
        with self.assertRaises(claude_agent.TaskRefusal) as caught:
            claude_agent.ClaudeAgent._mount_facts("/nonexistent-mountinfo")
        self.assertIn("mount table", str(caught.exception))


import datetime
import baton_worker
class ProviderInvocationTiming(unittest.TestCase):
    def setUp(self):
        self.agent=claude_agent.ClaudeAgent()
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=pathlib.Path(self.temp.name)
    def process(self,timeout=False):
        agent=self.agent;owner=self
        class Child:
            pid=123456789
            returncode=None
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def communicate(self,timeout):
                held=agent.observed_invocation();owner.assertIsNotNone(held);owner.assertIsNone(held['ended_at']);owner.assertEqual(held['scope'],'provider-process')
                start=datetime.datetime.fromisoformat(held['started_at'].replace('Z','+00:00'));deadline=datetime.datetime.fromisoformat(held['deadline_at'].replace('Z','+00:00'));owner.assertEqual((deadline-start).total_seconds(),12)
                pub=baton_worker._ActivityPublisher(str(owner.root),{'attempt_id':'a','operation':'work'},lambda:None,invocation=agent.observed_invocation);pub._tick();owner.assertTrue((owner.root/'invocation.json').exists());owner.assertFalse((owner.root/'activity.json').exists())
                if timeout_flag:raise subprocess.TimeoutExpired('fixture-provider',timeout)
                self.returncode=0;return None,None
            def poll(self):return self.returncode
            def kill(self):self.returncode=-9
            def wait(self):
                self.returncode=-9
                return self.returncode
        timeout_flag=timeout
        return Child()
    def test_real_start_deadline_end_and_quiet_publication(self):
        self.assertIsNone(self.agent.observed_invocation())
        with mock.patch.object(subprocess,'Popen',return_value=self.process()):
            result=self.agent._run_provider(['fixture-provider'],timeout=12)
        self.assertEqual(result.returncode,0);self.assertIsNotNone(self.agent.observed_invocation()['ended_at'])
        pub=baton_worker._ActivityPublisher(str(self.root),{'attempt_id':'a','operation':'work'},lambda:None,invocation=self.agent.observed_invocation);pub._tick();self.assertIsNotNone(json.loads((self.root/'invocation.json').read_text())['ended_at'])
    def test_timeout_records_direct_child_end_and_preserves_exception(self):
        with mock.patch.object(subprocess,'Popen',return_value=self.process(True)), mock.patch.object(os, 'killpg') as killed:
            with self.assertRaises(subprocess.TimeoutExpired):self.agent._run_provider(['fixture-provider'],timeout=12)
        self.assertIsNotNone(self.agent.observed_invocation()['ended_at'])
        killed.assert_called_once_with(123456789, claude_agent.signal.SIGKILL)
    def test_no_creation_no_invented_origin(self):
        with mock.patch.object(subprocess,'Popen',side_effect=FileNotFoundError):
            with self.assertRaises(FileNotFoundError):self.agent._run_provider(['missing'],timeout=12)
        self.assertIsNone(self.agent.observed_invocation())
    def test_injected_runner_is_not_process_start_evidence(self):
        agent=claude_agent.ClaudeAgent(run=lambda *a,**kw:subprocess.CompletedProcess(a,0));agent._run_provider(['fake'],timeout=12);self.assertIsNone(agent.observed_invocation())
    def test_publication_failure_does_not_change_provider_outcome(self):
        pub=baton_worker._ActivityPublisher(str(self.root),{},lambda:None,invocation=lambda:(_ for _ in ()).throw(ValueError('fixture')));pub._tick();self.assertEqual(list(self.root.iterdir()),[])

    def test_actual_local_process_has_recorded_start_and_end(self):
        import sys
        result = self.agent._run_provider([sys.executable, "-c", "pass"], timeout=12)
        fact = self.agent.observed_invocation()
        self.assertEqual(result.returncode, 0)
        self.assertIsNotNone(fact["started_at"])
        self.assertIsNotNone(fact["ended_at"])
        self.assertLessEqual(fact["started_at"], fact["ended_at"])
        self.assertEqual(fact["scope"], "provider-process")

    def test_an_ended_process_publishes_its_exit_status_only_once_ended(self):
        """Job 086 (D44): the first cause a manager can read before any freeze."""
        import sys
        self.agent._run_provider([sys.executable, "-c", "raise SystemExit(143)"], timeout=12)
        self.assertEqual(self.agent.observed_invocation()["exit_status"], 143)
        self.agent._run_provider([sys.executable, "-c", "import os, signal; os.kill(os.getpid(), signal.SIGTERM)"], timeout=12)
        self.assertEqual(self.agent.observed_invocation()["exit_status"], -15)
        with mock.patch.object(subprocess, 'Popen', return_value=self.process(True)), mock.patch.object(os, 'killpg'):
            with self.assertRaises(subprocess.TimeoutExpired):
                self.agent._run_provider(['fixture-provider'], timeout=12)
        self.assertEqual(self.agent.observed_invocation()["exit_status"], -9)


class ProviderProcessBoundary(unittest.TestCase):
    """Simulated local programs, no installed provider or credential."""

    def test_stdin_is_disconnected_for_actual_and_injected_provider(self):
        agent = ClaudeAgent()
        result = agent._run_provider(
            [sys.executable, "-c", "import sys; assert sys.stdin.buffer.read() == b''"],
            timeout=5)
        self.assertEqual(result.returncode, 0)
        calls = []
        agent = ClaudeAgent(run=lambda argv, **options: calls.append(options))
        agent._run_provider(["simulated-provider"], timeout=5)
        self.assertIs(calls[0]["stdin"], subprocess.DEVNULL)

    def test_timeout_kills_term_ignoring_group_and_drains_its_pipe(self):
        import select
        import signal
        read_ready, write_ready = os.pipe()
        self.addCleanup(os.close, read_ready)
        self.addCleanup(os.close, write_ready)
        read_output, write_output = os.pipe()
        self.addCleanup(os.close, read_output)
        self.addCleanup(lambda: os.close(write_output) if write_output is not None else None)
        original = subprocess.Popen
        children = []
        def spawn(argv, **options):
            child = original(argv, **options)
            children.append(child)
            communicate = child.communicate
            def ready_then_timeout(timeout):
                self.assertTrue(select.select([read_ready], [], [], 5)[0],
                                "simulated provider never reached child readiness")
                self.assertEqual(os.read(read_ready, 1), b"R")
                # A zero remaining deadline after observed readiness exercises
                # the real timeout branch without a startup timing assumption.
                return communicate(timeout=0)
            child.communicate = ready_then_timeout
            return child
        script = '''import os, signal, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
pid = os.fork()
if pid == 0:
    os.write(READY, b"R")
    while True: signal.pause()
while True: signal.pause()
'''.replace("READY", str(write_ready))
        with mock.patch.object(subprocess, "Popen", side_effect=spawn):
            try:
                with self.assertRaises(subprocess.TimeoutExpired):
                    ClaudeAgent()._run_provider(
                        [sys.executable, "-c", script], timeout=5,
                        pass_fds=(write_ready,), stdout=write_output,
                        stderr=subprocess.DEVNULL)
                child = children[0]
                self.assertEqual(child.returncode, -signal.SIGKILL)
                # EOF on the inherited pipe proves the child did not survive
                # holding it. The read is bounded, so a regression cannot hang.
                # Drop this test's writer before checking inherited writers.
                os.close(write_output)
                write_output = None
                self.assertTrue(select.select([read_output], [], [], 5)[0])
                self.assertEqual(os.read(read_output, 1), b"")
            finally:
                for child in children:
                    try:
                        os.killpg(child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    child.wait(timeout=5)


class ExplicitReviewUncertainty(ReviewCase):
    def test_changed_directory_uncertainty_uses_the_same_delivered_destination(self):
        document = {"schema": claude_agent.REVIEW_UNCERTAINTY_SCHEMA,
                    "findings": "Verification ran; independent evidence remains unresolved."}
        answer = self.reviewed_from_changed_directory(document, uncertainty=True)
        self.assertEqual(answer["disposition"], "completed")
        self.assertIsNone(self.claim(answer))
        self.assertEqual(json.loads(self.read(self.findings(claude_agent.REVIEW_RESULT))), document)
        metadata = next(x for x in answer["outputs"] if x["name"] == "findings")["result_metadata"]
        self.assertEqual(metadata[claude_agent.REVIEW_UNCERTAINTY_CLAIM]["outcome"], "uncertain")

    def test_uncertainty_preserves_findings_without_a_verdict_claim(self):
        document = {"schema": claude_agent.REVIEW_UNCERTAINTY_SCHEMA,
                    "findings": "Cannot decide: retained evidence lacks the required observation."}
        answer = self.reviewed(report=json.dumps(document))
        self.assertEqual(answer["disposition"], "completed")
        metadata = next(x for x in answer["outputs"] if x["name"] == "findings")["result_metadata"]
        self.assertNotIn(claude_agent.REVIEW_CLAIM_NAMESPACE, metadata)
        self.assertEqual(metadata[claude_agent.REVIEW_UNCERTAINTY_CLAIM],
                         dict(outcome="uncertain", base=self.base, head=self.head, tree=self.tree))
        self.assertEqual(json.loads(self.read(self.findings(claude_agent.REVIEW_RESULT))), document)
        self.assertIn("do not guess", self.calls[-1][0][-1])
        self.assertIn("no automatic retry or acceptance", self.calls[-1][0][-1])

    def test_mixed_uncertainty_and_verdict_is_unusable(self):
        answer = self.reviewed(report=json.dumps({"schema": claude_agent.REVIEW_UNCERTAINTY_SCHEMA,
            "findings": "ambiguous", "verdict": "accepted"}))
        self.assertEqual(answer["disposition"], "unable")
        self.assertTrue(all(set(x["result_metadata"]) <= {claude_agent.worker_response.SCHEMA} for x in answer["outputs"]))

    def test_failed_provider_cannot_supply_uncertainty(self):
        answer = self.reviewed(status=1, report=json.dumps({"schema": claude_agent.REVIEW_UNCERTAINTY_SCHEMA,
            "findings": "partial"}))
        self.assertEqual(answer["disposition"], "unable")


class ReviewReportObservations(ReviewCase):
    """W386299 cases 1–16: actual report files and retained worker log."""

    def observed(self, word, **kwargs):
        answer = self.reviewed(**kwargs)
        log = json.loads(self.read(self.logs(claude_agent.REVIEW_LOG)))
        self.assertEqual(log["report_state"], word)
        if word not in ("usable",):
            self.assertEqual(answer["disposition"], "unable")
            self.assertIsNone(self.claim(answer))
        return answer, log

    def test_01_missing(self):
        self.observed("missing", report=None)

    def test_02_zero_bytes(self):
        self.observed("empty", report="")

    def test_03_whitespace(self):
        self.observed("empty", report=" \t\n")

    def test_04_not_json(self):
        self.observed("malformed", report="not JSON")

    def test_05_wrong_members(self):
        self.observed("malformed", report='{"schema":"baton.review-report/1"}')

    def test_06_blank_findings(self):
        self.observed("malformed", report=self.report(findings="  "))

    def test_07_unknown_verdict(self):
        self.observed("malformed", report=self.report(verdict="unknown"))

    def test_08_over_bound(self):
        self.observed("malformed", report="x" * (claude_agent.MAX_REPORT_BYTES + 1))

    def special(self, kind):
        def after():
            place = claude_agent.worker_response.PATH
            target = place + ".valid"
            os.rename(place, target)
            if kind == "link":
                os.symlink(target, place)
            elif kind == "fifo":
                os.mkfifo(place)
            else:
                os.mkdir(place)
        return self.observed("unclassified", after=after)

    def test_09_symlink(self):
        self.special("link")

    def test_10_fifo_does_not_block(self):
        import time
        before = time.monotonic()
        self.special("fifo")
        self.assertLess(time.monotonic() - before, 5)

    def test_11_directory(self):
        self.special("directory")

    def test_12_accepted(self):
        answer, log = self.observed("usable")
        self.assertEqual(answer["disposition"], "completed")
        self.assertEqual(self.claim(answer)["verdict"], "accepted")

    def test_13_uncertain(self):
        answer, log = self.observed("usable", report=json.dumps({
            "schema": claude_agent.REVIEW_UNCERTAINTY_SCHEMA, "findings": "Cannot decide"}))
        self.assertEqual(answer["disposition"], "completed")
        self.assertIsNone(self.claim(answer))
        self.assertIn(claude_agent.REVIEW_UNCERTAINTY_CLAIM, answer["outputs"][0]["result_metadata"])

    def test_14_provider_failure(self):
        answer, log = self.observed("not-read", status=1)
        self.assertEqual(log["provider"]["failure_reason"], "unclassified")

    def test_15_provider_timeout(self):
        answer, log = self.observed("not-read", timeout=True)
        self.assertEqual(log["provider"]["failure_reason"], "timeout")

    def test_16_withheld_acceptance(self):
        # The required verification outcome is simulated; the review reads a
        # real valid report and writes its actual held log and absent claims.
        def provider(agent, task, room, *args, **kwargs):
            self.write(claude_agent.worker_response.PATH, json.dumps({"schema": claude_agent.worker_response.SCHEMA, "outcome": "review", "attachments": [], "body": json.loads(self.report())}))
            return {"ok": True, "status": 0, "failure_reason": None, "seconds_bound": 30, "seconds_bound_source": "worker-default"}
        with mock.patch.object(claude_agent, "_reviewer_requirement", return_value={"command_seconds": 30}), \
             mock.patch.object(ClaudeAgent, "_reviewer_check", return_value={"outcome": "failed", "seconds_bound": 30, "descendants_gone": True}), \
             mock.patch.object(ClaudeAgent, "_provider", provider), \
             mock.patch.object(claude_agent, "_commands_account", return_value={"supervised": 1, "timed_out": 0, "unfinished": 0, "descendants_gone": True, "provider": {}}):
            answer, log = self.observed("usable")
        self.assertEqual(answer["disposition"], "unable")
        self.assertIsNone(self.claim(answer))
        self.assertIsNotNone(log["verdict_withheld"])
        from baton_v12.worker_manager.review_reports import review_report_sentence
        self.assertEqual(review_report_sentence({"known": True, "value": log["report_state"]}), "")

    def test_17_the_reviewer_verification_uses_the_verifier_disk_tmpdir(self):
        """05J: the review role's required verification runs with the same
        proved disk TMPDIR an implementation's verifier gets."""
        seen = []

        def checked(agent, task, source, scratch, environment, **kwargs):
            seen.append(environment["TMPDIR"])
            return {"outcome": "failed", "seconds_bound": 30, "descendants_gone": True}

        def provider(agent, task, room, *args, **kwargs):
            self.write(claude_agent.worker_response.PATH, json.dumps({"schema": claude_agent.worker_response.SCHEMA, "outcome": "review", "attachments": [], "body": json.loads(self.report())}))
            return {"ok": True, "status": 0, "failure_reason": None, "seconds_bound": 30, "seconds_bound_source": "worker-default"}
        with mock.patch.object(claude_agent, "_reviewer_requirement", return_value={"command_seconds": 30}), \
             mock.patch.object(ClaudeAgent, "_reviewer_check", checked), \
             mock.patch.object(ClaudeAgent, "_provider", provider), \
             mock.patch.object(claude_agent, "_commands_account", return_value={"supervised": 1, "timed_out": 0, "unfinished": 0, "descendants_gone": True, "provider": {}}):
            self.observed("usable")
        self.assertEqual(seen, [self.verifier_temp])

    def test_other_malformed_forms_record_only_the_closed_word(self):
        forms = ['[]', '{"schema":"x","schema":"y"}',
                 self.report(findings=["not text"]),
                 self.report(findings="x" * (claude_agent.MAX_FINDINGS + 1)),
                 self.report(findings="bad \ud800"),
                 json.dumps(dict(json.loads(self.report()), recovery_digest="not-a-digest"))]
        for body in forms:
            with self.subTest(body=body[:50]):
                self.observed("malformed", report=body)

    def test_undecodable_bytes_and_stat_failure(self):
        def after():
            path = pathlib.Path(claude_agent.worker_response.PATH)
            path.write_bytes(b"\xff")
        self.observed("malformed", after=after)
        with mock.patch.object(claude_agent.os, "stat", side_effect=PermissionError):
            self.assertEqual(claude_agent._read_bounded_observation(self.home, "report"), (None, "unclassified"))

    def test_unicode_whitespace_is_empty(self):
        self.observed("empty", report="\u2003\u00a0")


class ResearchFindings(LineCase):
    def setUp(self):
        super().setUp()
        # Deliver one immutable source tree without mounting a development checkout.
        self.git("clone", "--no-local", self.origin, os.path.join(self.inputs, "repo"), at=None)
        shutil.rmtree(self.source)
        os.rename(os.path.join(self.inputs, "repo"), self.source)
        self.task({"schema": "baton.v12.research-task/1", "source_commit": self.base,
                   "scope": ["harness.py"], "statement": "What does the harness print?"})
        self.selection = {"contract": {"adapter": {"research": True}}}
        self.agent = ClaudeAgent(run=self.runner(), home=self.scratch)
        import research_submission
        os.mkdir(os.path.join(self.response_room, "attachments"))
        def deliver(*args, **kwargs):
            research_submission.submit({"findings": "It prints the staged harness."})
            return {"ok": True}
        self.provider_call = mock.Mock(side_effect=deliver)
        for name, fn in (("_provider_selection", lambda: self.selection),
                         ("_scratch", lambda: self.scratch),
                         # 05R: research preflights its environments before Git
                         # and hands each Git child the provider's disk TMPDIR.
                         ("_child_environments", lambda _: {"provider": {"TMPDIR": self.scratch}}),
                         ("_provider", self.provider_call)):
            patcher = mock.patch.object(self.agent, name, fn)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_submission_tools_list_submit_and_inbox_and_refuse_untrusted_operands(self):
        import io
        import research_submission as server
        def call(method, params):
            message = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
            output = io.StringIO()
            server.serve(io.BytesIO(json.dumps(message).encode() + b"\n"), output)
            return json.loads(output.getvalue())["result"]
        self.assertEqual([tool["name"] for tool in call("tools/list", {})["tools"]], ["submit", "inbox"])
        def submit(**arguments):
            return call("tools/call", {"name": "submit", "arguments": arguments})
        self.assertTrue(submit(findings="x", path="/tmp/other")["isError"])
        self.assertTrue(submit(findings="x" * 65537)["isError"])
        path = pathlib.Path(self.response_room, "attachments/report.txt")
        path.symlink_to(pathlib.Path(self.response_room, "outside"))
        self.assertTrue(submit(findings="first")["isError"])
        self.assertFalse(pathlib.Path(self.response_room, "outside").exists())
        path.unlink()
        self.assertNotIn("isError", submit(findings="first"))
        self.assertNotIn("isError", submit(findings="first"))
        self.assertTrue(submit(findings="second")["isError"])
        self.assertTrue(submit(unable="changed")["isError"])
        self.assertEqual(path.read_text(), "first")

    def test_submission_tool_can_declare_inability(self):
        import research_submission as server
        server.submit({"unable": {"category": "other", "reason": "insufficient evidence", "step": "research", "test_ids": []}})
        body = json.loads(pathlib.Path(self.response_room, "response.json").read_text())
        self.assertEqual((body["outcome"], body["body"]), ("unable", {"category": "other", "reason": "insufficient evidence", "step": "research", "test_ids": []}))
        self.assertFalse(list(pathlib.Path(self.response_room, "attachments").iterdir()))

    def report(self):
        from baton_v12.job_manager import research
        return self.agent.work({"role": "research"}, research.outputs())

    def test_turn_consumes_only_pinned_scoped_files_and_publishes_findings(self):
        self.write(os.path.join(self.source, "harness.py"), "uncommitted mutation")
        result = self.report()
        self.assertEqual(result["disposition"], "completed")
        self.assertEqual(result["outputs"][0]["name"], "findings")
        self.assertEqual(pathlib.Path(self.outputs, "findings", "report.txt").read_bytes(), b"It prints the staged harness.")
        prompt = self.provider_call.call_args.kwargs["prompt"]
        self.assertIn("the staged harness", prompt)
        self.assertNotIn("uncommitted mutation", prompt)
        self.assertNotIn("preflight.py", prompt)

    def test_no_findings_refuses_publication(self):
        self.provider_call.side_effect = None
        self.provider_call.return_value = {"ok": True, "findings": "stdout cannot submit"}
        result = self.report()
        self.assertEqual(result["disposition"], "unable")
        self.assertIn(claude_agent.worker_response.PATH, result["recap"])
        self.assertFalse(pathlib.Path(self.outputs, "findings/report.txt").exists())

    def test_wrong_role_contract_refuses_before_invocation(self):
        self.selection["contract"]["adapter"] = {}
        with self.assertRaisesRegex(TaskRefusal, "report-only"):
            self.report()
        self.provider_call.assert_not_called()

    def test_oversized_and_binary_blobs_refuse_before_invocation(self):
        for name, content, diagnostic in (("binary", b"\xff", "UTF-8"), ("large", b"x"*49153, "48 KiB")):
            with self.subTest(name=name):
                pathlib.Path(self.source, name).write_bytes(content)
                self.git("add", "--", name, at=self.source)
                self.git("commit", "-qm", "scoped input", at=self.source)
                commit = self.git("rev-parse", "HEAD", at=self.source).strip()
                self.task({"schema": "baton.v12.research-task/1", "source_commit": commit,
                           "scope": [name], "statement": "Read."})
                with self.assertRaisesRegex(TaskRefusal, diagnostic):
                    self.report()
                self.provider_call.assert_not_called()

    def test_recursive_listing_is_byte_bounded_before_blob_reads(self):
        with self.assertRaisesRegex(TaskRefusal, "byte bound"):
            claude_agent._research_git(self.source, ["ls-tree", "HEAD"], 1, time.monotonic()+1, {})
        self.provider_call.assert_not_called()


class ClaudeImplementationCapacity(unittest.TestCase):
    """Disposable qualification; engine/provider observations are simulations.

    Keep installed composition/dispatch, image-byte compatibility and actual
    adapter execution separate so none is mistaken for field qualification.
    Helpers are reached through modules, never rebound as collected classes.
    """

    def fixture(self, case):
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def test_composed_additional_claude_dispatch_preserves_existing_review(self):
        import io
        from baton_v12.authority import Authority
        from baton_v12.worker_manager import launch, provider_home
        from tests.tools import test_creation_while_serving as serving
        from tests.tools import test_stage_execution as execution
        from tools import pool

        case = self.fixture(serving.ServingCase())
        case.pool(two_codex=True)
        before = case.configuration()
        reviewer = next(w for w in before["workers"] if w["role"] == "review")
        template = reviewer["deployment"]
        # 07U: a worker names the template it is composed for (no default); this pool serves the legacy `/1`.
        selection = dict(worker_id="impl-claude", role="implementation", participant="baton.impl-claude",
            template_version=pool.TEMPLATE_VERSION, image_reference="baton-v12-worker:test", image_digest=template["image_digest"], cli_build="2.1.247",
            network=template["network"], credential_sources=template["credential_sources"],
            credentials=["claude=operator-file:implementation-fixture"], workspace_group=template["workspace_group"],
            task_document=template["task_document"],
            record_path="work/records/2026/08/finding-v12-work-tags/findings/finding-v12-work-label-protocol-cli",
            checkout=case.checkout, verifier_layout=template["verifier_layout"],
            # 06K: a Run starts at the catalog's start tier (1) and never rises
            # without an owner nomination, so the added worker is tier 1.
            provider_selection=dict(provider="claude", requested_model="claude-sonnet-5",
                                    reported_identity="claude-sonnet-5", cli_build="2.1.247", reasoning_level="high"))
        path = os.path.join(case.state, "deployment.json")
        answer = pool.compose(path, into=os.path.join(case.root, "claude-worker.json"), stream=io.StringIO(), **selection)
        self.assertEqual(case.configuration(), before)
        worker = answer["worker"]
        # The installer fixture uses synthetic Git trees. This is a separate
        # disposable source, not a linked worktree or a field checkout proof.
        shutil.copytree(template["nominated_source"], worker["deployment"]["nominated_source"])
        with Authority.open(case.owned["authority_store"]) as authority:
            authority.add_route_handler("impl", worker["participant"])
        pool.admit(path, worker, stream=io.StringIO())
        added = case.configuration()
        self.assertEqual(added["workers"][:-1], before["workers"])
        self.assertEqual(next(w for w in added["workers"] if w["role"] == "review"), reviewer)
        deployments = [w["deployment"] for w in added["workers"]]
        self.assertEqual(len({d["principal"] for d in deployments}), len(deployments))
        self.assertEqual(len({os.path.realpath(d["nominated_source"]) for d in deployments}), len(deployments))
        self.assertEqual(len({d["launch_home"] for d in deployments}), len(deployments))
        case.register_creation_project()
        engine = execution._ConcurrentEngine()
        operands = ("claude-capacity", "Qualify the distinct Claude implementation worker.",
                    "--implementation-worker", "impl-claude")
        result = case.command(*operands)
        self.assertEqual(result.code, 0, result.err)
        self.assertEqual(result.said["binding"]["source_worker_id"], "impl-claude")
        self.assertEqual(case.command(*operands).said, result.said)
        # Ordinary direct creation followed by the composition and sweep used
        # by serve. The credential seam supplies dummy text, never a login.
        from baton_v12.job_manager import sweep
        from baton_v12.worker_manager import ControlStore
        from tools import stage_execution, job_manager
        jobs, _ = case.rows()
        with ControlStore.open(case.owned["control_store"], incarnation="qualification", clock=job_manager._utc_clock()) as control:
            composed = stage_execution.operations_from(case.configuration(), jobs, control,
                engine_run=engine, credential_provider=lambda provider, reference: "synthetic-login-only",
                checkout=case.checkout, checkpoint_profile=serving.SERVING["profile"])
            try:
                reports = [sweep(jobs, composed, now=job_manager._utc_clock()()) for _ in range(5)]
                self.assertEqual(len(engine.records), 1, reports)
                record = next(iter(engine.records.values()))
                mounts = {m["Destination"]: pathlib.Path(m["Source"]) for m in record["mounts"]}
                home = mounts[provider_home.TARGET]
                identity = json.loads((home.parent / "record.json").read_bytes())["identity"]
                self.assertEqual(identity["worker_id"], "impl-claude")
                self.assertEqual(identity["job_id"], result.said["job_id"])
                delivered = launch.payload_of(json.loads(mounts[launch.LAUNCH_TARGET].read_bytes()))
                self.assertEqual(delivered["role"], "implementation")
                for configured in before["workers"]:
                    other = provider_home.identity(identity["authority_uuid"], identity["job_id"], configured["worker_id"])
                    other_home = provider_home.location(template["provider_home_root"], other) / "home"
                    self.assertNotEqual(home, other_home)
                    self.assertFalse(other_home.exists())
            finally:
                composed.close()
        self.assertEqual(next(w for w in case.configuration()["workers"] if w["role"] == "review"), reviewer)
        self.assertEqual(len(engine.starts), 1)

    def test_claude_image_bytes_qualify_for_both_distinct_roles_and_drift_refuses(self):
        import copy
        from tests.tools import test_installed_worker as installed
        case = self.fixture(installed.Fixture())
        worker = copy.deepcopy(case.deployment["workers"][1])
        worker.update(worker_id="impl-claude", role="implementation")
        case.deployment["workers"].append(worker)
        report = case.measure()
        self.assertTrue(report["qualified"], report)
        rows = {row["worker_id"]: row for row in report["workers"]}
        self.assertEqual(rows["impl-claude"]["measured"], rows["review-claude"]["measured"])
        self.assertEqual(rows["impl-claude"]["entrypoint"], ["python3", "/opt/baton/dogfood_entry.py"])
        (case.tree(installed.REVIEW) / "claude_agent.py").write_text("# incompatible installed adapter\n")
        changed = case.measure()
        self.assertFalse(changed["qualified"])
        self.assertFalse(next(row for row in changed["workers"] if row["worker_id"] == "impl-claude")["qualified"])
        self.assertFalse(any(call[0] in ("start", "run", "exec") for call in case.calls()))

    def test_real_claude_turn_and_independent_same_provider_review(self):
        from baton_v12.job_manager import scheduler
        from baton_v12.worker_manager import model_attribution, provider_home
        from tests.tools import test_provider_selection as selected
        case = self.fixture(selected.SelectedBase())
        held = selected.SelectedCase.reviewed(case)
        case.drive(held.job, held.composed, "review", "completed")
        allocations = [scheduler.allocation_of(held.job, attempt) for attempt in (held.attempt_id, held.review)]
        for field in ("assignment_id", "worker_id", "participant", "canonical_principal"):
            self.assertNotEqual(allocations[0][field], allocations[1][field])
        homes = []
        for attempt, role in ((held.attempt_id, "implementation"), (held.review, "review")):
            delivery = model_attribution.selection_of(held.control, attempt)["delivery"]
            self.assertEqual(delivery["contract"]["selection"]["provider"], "claude")
            case.assert_recorded(held.control, attempt, role)
            homes.append(provider_home.location(case.config["provider_home_root"], delivery["home_identity"]))
        self.assertNotEqual(*homes)
        self.assertNotEqual(case.environments[0]["HOME"], case.environments[1]["HOME"])
        self.assertEqual(len(case.turns()), 2)
        self.assertIn("Assigned role: implementation", case.turns()[0][-1])
        self.assertIn("Assigned role: review", case.turns()[1][-1])

    def test_claude_producer_prefers_codex_review_and_can_use_independent_claude(self):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import scheduler, submission
        from tests.job_manager import fixtures, test_scheduling as scheduling
        for diversity, busy in (("preferred", False), ("preferred", True), ("required", True)):
            with self.subTest(diversity=diversity, busy=busy):
                case = self.fixture(scheduling.PoolCase())
                document = scheduling.pool()
                for worker in document["workers"]:
                    worker["provider"] = "codex" if worker["worker_id"] == "review-b" else "claude"
                case.activate(document)
                review = fixtures.stage("review", "work:one")
                review["provider_diversity"] = diversity
                fixtures.admitted_submit(case.jobs, fixtures.submission(jobs=[
                    fixtures.job("one", stages=[fixtures.stage("implementation", "work:one"), review]),
                    fixtures.job("busy", stages=[fixtures.stage("review", "work:busy")])]))
                producer = scheduler.reserve(case.jobs, case.attempting(case.jobs, "one/implementation"))
                stage = case.attempting(case.jobs, "one/review")
                blocker = case.attempting(case.jobs, "busy/review")
                if busy:
                    scheduler.reserve(case.jobs, blocker, excluded={"worker_ids": ["review-a"]})
                if diversity == "required":
                    with self.assertRaises(ContractRefusal):
                        scheduler.reserve(case.jobs, stage)
                    scheduler.release(case.jobs, blocker["attempt_id"], "fixture-capacity-released")
                    chosen = scheduler.reserve(case.jobs, stage)
                    self.assertEqual(chosen["worker_id"], "review-b")
                else:
                    chosen = scheduler.reserve(case.jobs, stage)
                    self.assertEqual(chosen["worker_id"], "review-a" if busy else "review-b")
                self.assertNotEqual(chosen["canonical_principal"], producer["canonical_principal"])


# -- 084B3: the assignment context's stage member -----------------------------


def assigned_stage(**members):
    """One `stage` member as the host composes it (`native_handoffs.assignment_stage`)."""
    return dict({"key": "research", "name": "Research", "role": "research", "kind": "produce",
                 "instructions": "Map the account usage before any code changes.",
                 "produces": [{"output": "proposal", "max_bytes": 1 << 20}], "tier": None,
                 "provider": "claude", "model": "claude-test-model", "level": "high",
                 "reported_identity": "claude-test-model", "checkpoint": "intermediate"}, **members)


class TheAssignmentContextDecidesTheTurn(AdapterCase):
    """084B3: the stage an attempt runs travels in its assignment context (`handoff.json`, beside the task), and the
    adapter branches on its kind and checkpoint -- never on a role word -- and tells the provider the stage."""

    def delivered(self, stage, role="implementation"):
        self.write(os.path.join(self.inputs, claude_agent.HANDOFF_DOCUMENT), json.dumps(
            {"schema": claude_agent.HANDOFF_CONTEXT_SCHEMA, "role": role, "job_id": "job-084b3", "stage": stage}))

    def test_the_host_and_the_adapter_read_one_stage_contract(self):
        # ONE CONTRACT (review r1 item K): both sides hold the shared `provider_policy.assignment`, never a copy.
        from baton_v12.job_manager import native_handoffs
        from baton_v12.provider_policy import assignment
        self.assertIs(native_handoffs.STAGE_MEMBERS, assignment.STAGE_MEMBERS)
        self.assertEqual(native_handoffs.CHECKPOINTS, assignment.CHECKPOINTS)
        self.assertEqual((claude_agent.INTERMEDIATE_CHECKPOINT, claude_agent.INTERMEDIATE_REASON,
                          claude_agent.RESEARCH_TASK_SCHEMA),
                         (assignment.INTERMEDIATE, assignment.INTERMEDIATE_REASON, assignment.REPORT_TASK_SCHEMA))
        self.assertFalse(hasattr(claude_agent, "STAGE_MEMBERS"))
        # A long model name the worker configuration admits is admitted here too.
        assignment.check_stage(assigned_stage(model="m" * 200, reported_identity="m" * 200))

    def test_an_intermediate_checkpoint_skips_the_check_and_is_a_candidate(self):
        self.delivered(assigned_stage())
        answered = self.worked(seen={"contract": "the frozen task", "role": "implementation"},
                               edits={"harness.py": "print('mapped')\n"}, verify=1)
        self.assertEqual(answered["disposition"], "completed")
        result = self.result()
        self.assertEqual(result["disposition"], "candidate")
        self.assertIn("intermediate checkpoint", result["why"])
        self.assertEqual(result["verification"], {"state": "not-run", "reason": "intermediate checkpoint",
                                                  "argv": TASK["verification"]})
        # THE TASK'S OWN COMMAND NEVER RAN: the only child was the provider.
        self.assertEqual([argv[0] for argv, _options in self.calls], [claude_agent.PROVIDER_PROGRAM])

    def test_a_delivering_checkpoint_runs_its_own_check(self):
        self.delivered(assigned_stage(checkpoint="delivering"))
        self.worked(seen={"contract": "the frozen task", "role": "implementation"},
                    edits={"harness.py": "print('built')\n"}, verify=1)
        self.assertEqual(self.result()["disposition"], "verification-failed")
        self.assertIn(["python3", "harness.py"], [argv for argv, _options in self.calls])

    def test_the_provider_is_told_the_stage_after_the_task(self):
        self.delivered(assigned_stage())
        self.worked(seen={"contract": "the frozen task", "role": "implementation"},
                    edits={"harness.py": "print('mapped')\n"})
        prompt = next(argv[-1] for argv, _options in self.calls if argv[0] == claude_agent.PROVIDER_PROGRAM)
        self.assertLess(prompt.index(TASK["instructions"]), prompt.index("Stage: Research"))
        for line in ("Stage: Research (id research, role research, kind produce)", "Outputs: proposal",
                     "Model: claude-test-model@high", "Map the account usage before any code changes."):
            self.assertIn(line, prompt)

    def test_a_malformed_stage_member_is_refused_before_a_turn(self):
        for stage in (dict(assigned_stage(), kind="qa"), dict(assigned_stage(), checkpoint=None),
                      {key: value for key, value in assigned_stage().items() if key != "tier"},
                      dict(assigned_stage(), produces=[])):
            with self.subTest(stage=stage):
                self.delivered(stage)
                with self.assertRaises(claude_agent.TaskRefusal):
                    self.worked(seen={"contract": "the frozen task", "role": "implementation"})

    def test_the_provider_selection_is_the_assignments(self):
        # THE WHOLE DELIVERY (review r1 C-a/C-b): the command policy, profile and digests are recomposed for the
        # assigned model and level, so the argv check and the attribution read one consistent document.
        import provider_policy
        from tests.manager import provider_fixtures
        held = provider_fixtures.delivery(requested_model="worker-model", reported_identity="worker-model",
                                          reasoning_level="low")
        agent = ClaudeAgent(run=self.provider(), home=self.scratch)
        agent._seen = {"schema": "baton.worker-launch/6", "role": "implementation"}
        self.delivered(assigned_stage())
        validate = provider_policy.validate_delivery
        with mock.patch.object(provider_policy, "validate_delivery", return_value=held):
            delivery = agent._provider_selection()
            selection = delivery["contract"]["selection"]
            self.assertEqual((selection["requested_model"], selection["reasoning_level"],
                              selection["reported_identity"], selection["cli_build"]),
                             ("claude-test-model", "high", "claude-test-model", held["contract"]["selection"]["cli_build"]))
            self.assertEqual(validate(delivery, {"attempt_id": held["attempt_id"],
                                                 "job_id": held["home_identity"]["job_id"]}), delivery)
            argv = provider_policy.argv(delivery["contract"]["adapter"], selection, "prompt")
            self.assertEqual(argv[argv.index(delivery["contract"]["adapter"]["argv_policy"]["model_argument"]) + 1],
                             "claude-test-model")
            self.assertNotEqual(delivery["adapter_digest"], held["adapter_digest"])
            # REVIEW r2 EDGE: the content-named profile is named by its new content, never the worker's.
            profile = delivery["contract"]["runtime_profile"]
            self.assertEqual(profile, provider_policy.content_named(profile, "claude"))
            self.assertNotEqual(profile["name"], held["contract"]["runtime_profile"]["name"])
            self.delivered(assigned_stage(model=None, level=None, reported_identity=None))
            self.assertIs(agent._provider_selection(), held)
            self.delivered(assigned_stage(provider="codex"))
            with self.assertRaises(claude_agent.TaskRefusal):
                agent._provider_selection()


class AResearchOperationRunsTheTierMapsModel(AdapterCase):
    """09Y (owner ruling 2026-12-24): the MANUAL report operation carries no `stage` member; its worker names no
    model, and the tier map's entry for its provider at the Job's tier travels as the context's `operation` member,
    which the adapter reads exactly as a stage's (`attribution.assigned`), so the report's provider argv names it."""

    def delivered(self, operation):
        self.write(os.path.join(self.inputs, claude_agent.TASK_DOCUMENT), json.dumps(
            {"schema": claude_agent.RESEARCH_TASK_SCHEMA, "source_commit": "0" * 40, "scope": ["harness.py"],
             "statement": "What does the harness print?"}))
        place = os.path.join(self.inputs, claude_agent.HANDOFF_DOCUMENT)
        if operation is None:  # no selection applied: the host publishes no context at all
            if os.path.exists(place):
                os.unlink(place)
            return
        self.write(place, json.dumps({"schema": claude_agent.HANDOFF_CONTEXT_SCHEMA, "role": "research",
                                      "job_id": "job-09y", "operation": operation}))

    def test_the_report_runs_the_delivered_model_and_without_one_its_workers_own(self):
        import provider_policy
        from tests.manager import provider_fixtures
        # The worker's own delivery (one an earlier release composed with a model, so "none delivered" is visible).
        held = provider_fixtures.delivery(requested_model="worker-model", reported_identity="worker-model",
                                          reasoning_level="low")
        agent = ClaudeAgent(run=self.provider(), home=self.scratch)
        agent._seen = {"schema": "baton.worker-launch/6", "role": "research"}
        self.delivered({"tier": 1, "provider": "claude", "model": "claude-mapped-model", "level": "high",
                        "reported_identity": "claude-mapped-model"})
        with mock.patch.object(provider_policy, "validate_delivery", return_value=held):
            delivery = agent._provider_selection()
            selection = delivery["contract"]["selection"]
            self.assertEqual((selection["requested_model"], selection["reasoning_level"], selection["reported_identity"]),
                             ("claude-mapped-model", "high", "claude-mapped-model"))
            # THE REPORT'S ARGV (the report-operation branch builds it from the selection alone) names the model.
            argv = provider_policy.argv(delivery["contract"]["adapter"], selection, "prompt")
            self.assertEqual(argv[argv.index(delivery["contract"]["adapter"]["argv_policy"]["model_argument"]) + 1],
                             "claude-mapped-model")
            self.delivered(None)
            self.assertIs(agent._provider_selection(), held)
            for operation in ({"tier": 1, "provider": "claude", "model": "m"},
                              {"tier": -1, "provider": "claude", "model": "m", "level": "high", "reported_identity": "m"}):
                with self.subTest(operation=operation):
                    self.delivered(operation)
                    with self.assertRaises(claude_agent.TaskRefusal):
                        agent._provider_selection()
            self.delivered({"tier": 1, "provider": "codex", "model": "gpt", "level": "high", "reported_identity": "gpt"})
            with self.assertRaises(claude_agent.TaskRefusal):
                agent._provider_selection()


class AReviewKindTakesTheRealReviewTurn(ReviewCase):
    """084B3 (review r1 item 9): a stage whose kind is `review` runs the real review turn whatever its role word and
    whatever lane launched it -- no mock between the dispatch and the review's own reads."""

    def test_a_qa_review_stage_reviews_and_is_told_its_stage(self):
        self.write(os.path.join(self.inputs, claude_agent.HANDOFF_DOCUMENT), json.dumps(
            {"schema": claude_agent.HANDOFF_CONTEXT_SCHEMA, "role": "implementation", "job_id": "job-084b3",
             "stage": assigned_stage(key="qa", name="QA", role="qa", kind="review", checkpoint=None,
                                     instructions="Judge the change as QA.",
                                     produces=[{"output": "findings", "max_bytes": 1 << 20},
                                               {"output": "logs", "max_bytes": 1 << 20}])}))
        agent = ClaudeAgent(run=self.runner(), home=tempfile.mkdtemp(prefix="v12-084b3-", dir=self.home))
        answered = agent.work({"contract": "the frozen task", "role": "implementation"}, list(REVIEW_DECLARED))
        self.assertEqual(answered["disposition"], "completed")
        self.assertEqual([one["name"] for one in answered["outputs"] if one["status"] == "present"],
                         ["findings", "logs"])
        prompt = self.calls[-1][0][-1]
        self.assertIn("Stage: QA (id qa, role qa, kind review)", prompt)
        self.assertIn("Judge the change as QA.", prompt)


class ALaunchNamesAnyTemplateStage(unittest.TestCase):
    """084B3 (review r1 item 10, r2 K): a launch's resource phase and per-phase caps name any stage a team template
    declares (`draft`, `qa`), held only to the bounded text every manager-authored name is held to; the grammar is
    the manager's, never a second copy here."""

    def execution(self, *, stage_kind, phases):
        import baton_worker
        from baton_v12.job_manager import execution_limits
        limits = execution_limits.resolved({"worker_resources": {one: {"cpu_millis": 500} for one in phases}})
        sealed = baton_worker.digest(limits)
        held = {"job_id": "job-084b3", "attempt_id": "attempt-084b3", "job_input_digest": "sha256:" + "1" * 64,
                "job_policy_digest": "sha256:" + "2" * 64, "runtime_input_digest": "sha256:" + "3" * 64,
                "runtime_policy_digest": "sha256:" + "4" * 64, "execution_limits": limits,
                "execution_limits_digest": sealed, "stage_kind": stage_kind}
        return baton_worker._job_execution({"job_execution": held}, "the launch")

    def test_team_stage_keys_are_admitted(self):
        self.execution(stage_kind="qa", phases=("draft", "qa"))

    def test_a_key_that_is_no_key_is_refused(self):
        import baton_worker
        for stage_kind, phases in (("", ("qa",)), ("qa", ("",)), ("x" * (baton_worker.MAX_IDENTITY + 1), ("qa",)),
                                   (7, ("qa",))):
            with self.subTest(stage_kind=stage_kind, phases=phases), \
                    self.assertRaises(baton_worker.WorkerFault):
                self.execution(stage_kind=stage_kind, phases=phases)


class TheOwnerApprovalReceiptFollowsTheTask(unittest.TestCase):
    """084E1 (DESIGN SCH-2n amendment): the continued stage's worker receives the owner approval receipt after the
    Job's task -- the approved stage, its checkpoint (a verdict only after a review), the approved assignment with its
    tier, provider and model@level -- and runs the assignment's verification. A receipt in the former design-only
    shape, or naming another Job, is refused."""

    TASK = {"instructions": "Do the Job.", "verification": ["true"]}

    def receipt(self, **assignment):
        return {"job_id": "run-1", "stage": {"key": "design", "name": "Design", "kind": "produce"},
                "design": {"checkpoint_id": "checkpoint-1", "head": "a" * 40},
                "assignment": dict({"stage": "implementation", "role": "implementation", "tier": 1, "worker": "worker-a",
                                    "provider": "claude", "model": "model-a@medium", "scope": {"work": ["src"], "tests": ["tests"]},
                                    "verification": ["python3", "-m", "unittest"]}, **assignment),
                "rulings": []}

    def test_the_receipt_follows_the_task_and_its_verification_runs(self):
        from baton_v12.job_manager import design_approval
        from baton_v12.provider_policy import assignment
        self.assertIs(design_approval.ASSIGNMENT, assignment.APPROVAL_ASSIGNMENT)
        self.assertEqual(claude_agent.APPROVAL_ASSIGNMENT, design_approval.ASSIGNMENT)
        self.assertIs(claude_agent._approved_task(self.TASK, None), self.TASK)
        task = claude_agent._approved_task(self.TASK, {"job_id": "run-1", "design_approval": self.receipt()})
        self.assertTrue(task["instructions"].startswith("Do the Job.\n\nOwner approval: the owner approved stage design (Design)."))
        # Said as the approved continuation, never as the reading worker's own selection (a later reviewer reads it too).
        self.assertIn("The approved continuation (the next assignment after that approval; your own stage and selection "
                      "are the ones this assignment context names): stage implementation, role implementation, tier 1, "
                      "worker worker-a, provider claude, model model-a@medium.", task["instructions"])
        self.assertNotIn("This assignment", task["instructions"])
        self.assertNotIn("and verdict", task["instructions"])
        self.assertEqual(task["verification"], ["python3", "-m", "unittest"])
        # Review r2 C-e: a Job submitted directly with no task of its own binds no verification or scope; its
        # delivery's installed ones apply, unchanged.
        direct = claude_agent._approved_task(self.TASK, {"job_id": "run-1", "design_approval": self.receipt(verification=None, scope=None)})
        self.assertEqual(direct["verification"], self.TASK["verification"])
        self.assertIn("Selected work and test scope: the delivery's installed scope", direct["instructions"])
        unmapped = claude_agent._approved_task(self.TASK, {"job_id": "run-1", "design_approval": self.receipt(model=None)})
        self.assertIn("model its worker's own composed selection", unmapped["instructions"])

    def test_a_foreign_or_former_receipt_is_refused(self):
        former = self.receipt()
        former["assignment"] = {"statement": "Implement.", "scope": {"work": [], "tests": []}, "verification": ["true"]}
        for context in ({"job_id": "run-2", "design_approval": self.receipt()},
                        {"job_id": "run-1", "design_approval": former},
                        {"job_id": "run-1", "design_approval": self.receipt(verification=[])}):
            with self.subTest(context=context), self.assertRaises(TaskRefusal):
                claude_agent._approved_task(self.TASK, context)
