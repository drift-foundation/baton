"""W385331 — one native handoff, end to end, over the composed stage deployment.

WHAT THESE CASES PROVE, and each is one of the slice's named proofs: an
implementer stops at a clarification or an in-scope finding, its exact
checkpoint is retained and nothing is published; the configured reviewer is
delivered the question and answers it in its own invocation; the SAME admitted
task resumes on the retained checkpoint with the answer delivered to it, with
ZERO human acts; the resumed turn's final submission then goes through the
ordinary independent technical review; a genuine ambiguity escalates ONCE to
the configured decision recipient and the execution stays held; and a restart
at the cuts between those steps duplicates no message and no attempt.

WHAT IS REAL HERE is `tests.tools.test_stage_execution.ComposedOneJobCase`'s
whole arrangement: the serving factory, real local Authority, Job, Control and
Integration stores, a real version-controlled line materialized by the accepted
checkpoint profile, the actual `claude_agent` workload entered through
`baton_worker.serve_exchange` over the namespaces the deployment mounted, and
`review_driver`'s endings. The engine is the fixture's daemonless callable and
the PROVIDER is a scripted process seam that writes files where a model would
-- there is no daemon, no container, no image, no network, no live model and no
live credential anywhere in this file.

THE ONLY ROW THIS SUITE WRITES BY HAND is the creation record naming the
handoff-capable `/3` template, exactly as `tests.job_manager.test_native_handoffs`
writes it: what is under test is what the deployment does with an admitted
template version, and composing a whole creation through its four deployment
ports would be proving the creation operation instead.

THE ROUTING AND THE REVIEWER'S GRANT ARE INSTALLED BY THE CONFIGURATION OWNER
(review 2026-11-20T19-39-15Z R4): `tools.bootstrap` composes them from a
`native_handoff_routing` selection in its own input document, exactly as it
composes the receipt grants, and nothing here sets a policy or a grant by hand.
"""

import copy
import io
import json
import os
import re
import unittest
from types import SimpleNamespace
from unittest import mock

from baton_v12 import native_handoff
from baton_v12.authority import Authority
from baton_v12.authority import messages as work_messages
from baton_v12.contracts import digest, job_input_identity
from baton_v12.job_manager import (documents, episodes, job_control,
                                   native_handoffs, role_contract)
from baton_v12.worker_manager import review_cycles

from tools import bootstrap, stage_execution

from tests.job_manager import fixtures
from tests.tools import test_stage_execution as composed

OWNER = "baton.slaw"
REVIEWER = "baton.reviewer"
# R144: the files this project's producers edit (`harness.py`, and a design's DESIGN.md), the scope its Jobs admit.
# 084D1: also the two field failures `test_manual_takeover.ManualDirection.modelled` models (reply_size.py,
# headline.py), whose failed producers are recovered only within this scope (R144).
PROJECT_SCOPE = {"work": ["harness.py", "DESIGN.md", "reply_size.py", "headline.py"], "tests": []}
HANDOFF_OUTPUTS = composed.SHARED_OUTPUTS + (
    (role_contract.HANDOFF_OUTPUT, "directory-result"),
    (role_contract.RESPONSE_OUTPUT, "directory-result"))

REQUEST = {"kind": native_handoff.CLARIFICATION_KIND,
           "body": "Is the narrower harness the one in scope, or the wider?",
           "evidence": [{"reference": "harness.py",
                         "note": "the partial edit this question is about"}],
           "continuation": "finish the harness once the base is settled"}
ANSWER = {"disposition": "answer",
          "body": "the narrower harness is the admitted one",
          "rationale": "the task's requirements name one harness and no "
                       "other", "escalation": None}
ESCALATION = {"disposition": "escalate",
              "body": "both readings are admitted by the requirements",
              "rationale": "nothing in the accepted scope selects one",
              "escalation": {"ambiguity": "two incompatible harnesses are "
                                          "admitted",
                             "options": ["narrower", "wider"],
                             "recommendation": "narrower"}}


class HandoffJobCase(composed.ComposedOneJobCase):
    """One composed Job under the `/3` template and the native-handoff
    profile, with the routing and the answer capability configured THROUGH
    THE BOOTSTRAP HELPER's own composition."""

    # THE OPERATOR'S SELECTION, as the bootstrap input spells it. `None` is
    # a deployment that selected no routing at all.
    JOB_ID = "job-a"
    ROUTING = {"reviewer": REVIEWER, "decision_recipient": OWNER}

    def bootstrap_document(self):
        """The bootstrap input this deployment would have been composed from:
        the same two stage workers, the same receipt actors, this Job bound to
        this Work at this base, and the routing selection."""
        given = {
            "schema": bootstrap.SCHEMA, "state_root": self.state_root,
            "checkpoint_profile": "git",
            "integration_profile": {
                "profile_kind": "git", "profile_version": 1,
                "integrator_participant": "baton.integrator",
                "instructions_digest": "sha256:" + "e" * 64},
            "retention_policy_digest": "sha256:" + "5" * 64,
            "retention_disposition": "retain",
            "pool_generation": 1, "policy_generation": 1,
            "workers": [
                {"worker_id": "impl-a", "role": "implementation",
                 "participant": self.config["participant"],
                 "deployment": {"adapter_name": "fixture"}},
                {"worker_id": "review-a", "role": "review",
                 "participant": REVIEWER,
                 "deployment": {"adapter_name": "fixture"}}],
            "receipt_participants": dict(
                verification="baton.verifier", review="baton.approver-review",
                approval="baton.approver"),
            "jobs": [{"job_id": self.JOB_ID, "work_id": self.work,
                      "line_declared_base": self.base,
                      "canonical_target_id": self.base,
                      "source_worker_id": "impl-a"}]}
        if self.ROUTING is not None:
            given["native_handoff_routing"] = dict(self.ROUTING)
        return given

    def setUp(self):
        super().setUp()
        # THE `/3` UNION OF DECLARED OUTPUTS, composed exactly as the parent
        # composes the shared three: each role writes its own half and answers
        # the rest `missing-optional`, and none is required.
        manifest = copy.deepcopy(self.config["input_manifest"])
        # THE `/3` CONTRACT'S OWN DESCRIPTORS, verbatim (review
        # 2026-11-20T23-15-20Z C1/C2): a `/3` Job is admitted and dispatched
        # only to lanes whose declarations ARE the selected contract's, so the
        # fixture declares exactly what `pool compose-worker --template …/3`
        # composes -- never a clone of the stage fixture's proposal specimen.
        manifest["outputs"] = copy.deepcopy(
            role_contract.contract_for(role_contract.HANDOFF_TEMPLATE)
            ["outputs"])
        assert [one["name"] for one in manifest["outputs"]] == \
            [name for name, _kind in HANDOFF_OUTPUTS]
        manifest.pop("manifest_digest")
        manifest["manifest_digest"] = digest(manifest)
        self.config["input_manifest"] = manifest
        self.manifest = manifest
        job = fixtures.job(
            self.JOB_ID, input_digest=job_input_identity(manifest),
            policy_digest=fixtures.POLICY_DIGEST,
            stages=[
                fixtures.stage("implementation", self.work),
                fixtures.stage("review", self.work,
                               depends_on=[{"job_id": self.JOB_ID,
                                            "kind": "implementation"}]),
                fixtures.stage("integration", self.work,
                               depends_on=[{"job_id": self.JOB_ID,
                                            "kind": "review"}])])
        job["control"] = {"profile": job_control.NATIVE_HANDOFF_PROFILE}
        # This fixture selects the historical one-hour profile explicitly;
        # current deployment defaults are independently versioned.
        job['execution_limits'] = {'provider_turn_seconds': 3600}
        self.submission = dict(fixtures.submission(jobs=[job]),
                               schema=documents.SUBMISSION_CONTROL_SCHEMA)
        # THE CONFIGURED ROUTING AND THE EXPLICIT GRANT, composed by the
        # bootstrap helper from its own validated input (R4). Existing
        # `review` membership grants nothing here; the reviewer answers under
        # its own `answer-handoff` capability in the Work's effective scope,
        # and the decision recipient is the human owner and never the
        # reviewer. `held` is the accepted validator; `_compose` is the one
        # step of `prepare` that composes routes, Works, grants and policy --
        # the rest of `prepare` lays out a state root this fixture already has.
        document = bootstrap.held(self.bootstrap_document())
        authority = Authority.open(
            self.authority_path,
            expected_authority_uuid=self.config["authority_uuid"])
        try:
            self.bootstrap_report = io.StringIO()
            bootstrap._compose(authority, document,
                               stream=self.bootstrap_report)
        finally:
            authority.dispose()
        self.prompts = []

    # -- the one hand-written row ---------------------------------------------

    def template_job(self, job, version=role_contract.HANDOFF_TEMPLATE):
        # 084B3: through the one creation-record writer, whose retained
        # resolution is a real one: the assignment context reads the Job's
        # frozen stage records from it.
        # R144: its admitted scope is the project's files its producers edit (a failed producer's recovery is
        # checked against it).
        resolution = fixtures.template_resolution(version, self.JOB_ID, self.work, scope=PROJECT_SCOPE)
        fixtures.template_row(job, self.JOB_ID, version, resolution, work_id=self.work,
                              submission_id=self.submission["submission_id"])
        job._connection.commit()

    # -- the provider seam, recording what it was asked ----------------------

    def provider(self, edits=None, status=0, response=None):
        import claude_agent

        edits = dict(edits or {})
        if response is not None:
            edits["response.json"] = json.dumps(response)
        run = super().provider(edits, status)

        def recording(argv, **options):
            if argv[0] == claude_agent.PROVIDER_PROGRAM:
                self.prompts.append(argv[-1])
                if response is not None:
                    # Follow the delivered instruction, with no fallback to
                    # cwd or the declared output root. These differ in a real
                    # review invocation, which made a bare filename ambiguous.
                    self.assertIn(claude_agent.worker_response.INSTRUCTION, argv[-1])
                    self.assertIn("relative to /baton/out/", argv[-1])
                    self.assertIn('"attachments": ["attachments/notes.md"]', argv[-1])
            return run(argv, **options)

        return recording

    # -- the reads this suite makes, through public owners -------------------

    def authority(self):
        held = Authority.open(
            self.authority_path,
            expected_authority_uuid=self.config["authority_uuid"])
        self.addCleanup(held.dispose)
        return held

    def messages(self):
        return self.authority().work_messages(self.work)

    def attempts_of(self, held, role):
        return sorted(self.worker_of(held.composed, role).stage._prepared)

    def operations(self, job, kind):
        return job._connection.execute(
            "SELECT count(*) FROM operations WHERE kind = ?",
            (kind,)).fetchone()[0]

    def line(self, held):
        deployment = self.deployment_of(held)
        return review_cycles.line_of(deployment.control,
                                     deployment.line()["line_id"])

    # -- the composed rounds -------------------------------------------------

    def started(self):
        from tests.job_manager.fixtures import admitted_submit as submit_jobs

        job, control, serving = self.serving()
        submit_jobs(job, self.submission)
        self.template_job(job)
        self.assertTrue(native_handoffs.handoff_capable(job, "job-a"))
        self.drive(job, serving, "implementation", "waiting")
        attempt_id = self.only_attempt(serving, "implementation")
        return SimpleNamespace(job=job, control=control, composed=serving,
                               attempt_id=attempt_id,
                               roots=self.mounted(serving, "implementation",
                                                  attempt_id))

    def yielded(self, kind=native_handoff.CLARIFICATION_KIND):
        """One implementation turn that stops at a question, driven to the
        host's own `awaiting-answer` state by ordinary ticks."""
        held = self.started()
        request = dict(REQUEST, kind=kind)
        self.assertEqual(
            self.turn(held.control, "implementation", held.attempt_id,
                      held.roots,
                      edits={"harness.py": "print('the partial harness')\n",
                             "handoff/request.json": json.dumps(request)}),
            0)
        self.drive(held.job, held.composed, "implementation",
                   native_handoffs.AWAITING_STATE)
        held.request = request
        return held

    def answered(self, held, response=ANSWER):
        """The configured reviewer's own invocation over the yielded
        checkpoint, answering the delivered question."""
        self.drive(held.job, held.composed, "review", "waiting")
        attempt = self.only_attempt_of(held.composed, "review",
                                       exclude=getattr(held, "review", None))
        self.assertEqual(
            self.turn(held.control, "review", attempt,
                      self.mounted(held.composed, "review", attempt),
                      response=response), 0)
        held.review = attempt
        return held

    def resumed(self, held):
        """The continuation: the SAME line, the retained checkpoint, a fresh
        attempt, and the reply delivered to it."""
        self.drive(held.job, held.composed, "implementation", "waiting",
                   ticks=12)
        attempt = self.only_attempt_of(held.composed, "implementation",
                                       exclude=held.attempt_id)
        held.resumed = attempt
        held.resumed_roots = self.mounted(held.composed, "implementation",
                                          attempt)
        return held

    def submitted(self, held):
        """The resumed turn's FINAL submission and the ordinary review."""
        self.assertEqual(
            self.turn(held.control, "implementation", held.resumed,
                      held.resumed_roots,
                      edits={"harness.py": "print('the finished harness')\n"}),
            0)
        self.drive(held.job, held.composed, "implementation", "completed",
                   ticks=12)
        self.drive(held.job, held.composed, "review", "waiting", ticks=12)
        reviewer = self.only_attempt_of(held.composed, "review",
                                        exclude=held.review)
        report = copy.deepcopy(
            composed.TheComposedJobTraversesReviewAndAcceptance.REPORT)
        self.assertEqual(
            self.turn(held.control, "review", reviewer,
                      self.mounted(held.composed, "review", reviewer),
                      edits={"review-report.json": json.dumps(report)}), 0)
        held.final_review = reviewer
        return held

    def reconnected(self, held):
        """A FRESH serving object over the same stores: the restart cut.

        Nothing is carried over but the stores and the engine; every
        preparation, every delivery and every ending is re-derived from
        committed records, which is what a restart is.
        """
        serving = stage_execution.operations_from(
            self.composed_document(line_declared_base=self.base), held.job,
            held.control, engine_run=self.engine,
            credential_provider=lambda *_: self.secret,
            clock=lambda: fixtures.NOW, checkout=self.checkout)
        self.addCleanup(serving.close)
        self._composed = serving
        held.composed = serving
        return held

    def only_attempt_of(self, held_composed, role, *, exclude):
        found = sorted(one for one in
                       self.worker_of(held_composed, role).stage._prepared
                       if one != exclude)
        self.assertEqual(len(found), 1, found)
        return found[0]

    deployment_of = staticmethod(
        composed.TheComposedJobTraversesReviewAndAcceptance.deployment_of)
    projected = composed.TheComposedJobTraversesReviewAndAcceptance.projected


class AClarificationResumesTheSameTaskWithNoHumanAct(HandoffJobCase):

    def test_the_yield_is_retained_and_publishes_nothing(self):
        held = self.yielded()
        self.assertEqual(self.states(held.job, held.composed)["implementation"],
                         native_handoffs.AWAITING_STATE)
        # ONE DURABLE ATTRIBUTED REQUEST, authored by the assignment and not
        # by the worker, addressed to the configured reviewer.
        [request] = self.messages()
        self.assertEqual(request["kind"], native_handoff.CLARIFICATION_KIND)
        self.assertEqual(request["author"], self.config["participant"])
        self.assertEqual(request["destination"], REVIEWER)
        self.assertEqual(request["body"]["body"], REQUEST["body"])
        self.assertEqual(request["body"]["evidence"][0]["reference"],
                         "harness.py")
        # THE EXACT PARTIAL CHECKPOINT IS FROZEN, and the message names it.
        line = self.line(held)
        checkpoint = review_cycles.checkpoint_of(
            self.deployment_of(held).control, line["current_checkpoint_id"])
        self.assertEqual(checkpoint["state"], "frozen")
        # THE MESSAGE NAMES THE RETAINED HEAD OBJECT, which is what both the
        # worker's own claim and the frozen evidence spell, and the yield
        # record names the manager's checkpoint identity that froze it.
        self.assertEqual(request["checkpoint_ref"],
                         checkpoint["evidence"]["head"])
        self.assertEqual(request["body"]["checkpoint"]["reference"],
                         checkpoint["evidence"]["head"])
        # NOTHING IS PUBLISHED AND NOTHING IS ELIGIBLE: no proposal rides the
        # line and no integration checkpoint exists.
        deployment = self.deployment_of(held)
        self.assertIsNone(review_cycles.integration_checkpoint(
            deployment.control, line["line_id"]))
        self.assertEqual(deployment.control._connection.execute(
            "SELECT count(*) FROM checkpoint_verdicts").fetchone()[0], 0)
        # AND THE YIELD RECORD IS THE HOST'S OWN JOURNALLED FACT.
        live = episodes.live_of(held.job, "job-a/implementation")
        recorded = native_handoffs.yield_of(held.job, "job-a/implementation",
                                            live["episode"])
        self.assertEqual(recorded["message_id"], request["message_id"])
        self.assertEqual(recorded["checkpoint_id"],
                         checkpoint["checkpoint_id"])
        self.assertEqual(recorded["template_version"],
                         role_contract.HANDOFF_TEMPLATE)

    def test_the_reviewer_answers_and_the_same_task_resumes(self):
        held = self.answered(self.yielded())
        self.resumed(held)
        # TWO MESSAGES: the request and ONE reply, bound to it by identity and
        # digest, with the effect recorded separately and never a receipt.
        request, reply = self.messages()
        self.assertEqual(reply["reply_to"], request["message_id"])
        self.assertEqual(reply["body"]["request"]["digest"],
                         request["handoff_digest"])
        self.assertEqual(reply["author"], REVIEWER)
        self.assertEqual(reply["task_digest"], request["task_digest"])
        transition = self.authority().work_message_transition(
            reply["message_id"])
        self.assertEqual(transition["effect"],
                         work_messages.CONTINUATION_EFFECT)
        # THE CONTINUATION SPENT ITS OWN ALLOWANCE AND NO CORRECTION ROUND.
        self.assertEqual(job_control.continuations_used_in(
            held.job._connection, "job-a"), 1)
        self.assertEqual(job_control.rounds_used_in(
            held.job._connection, "job-a"), 0)
        self.assertEqual(self.operations(held.job,
                                         native_handoffs.CONTINUE_KIND), 1)
        continued = native_handoffs.continuation_of(
            held.job, "job-a/implementation", 1)
        self.assertEqual(continued["message_id"], reply["message_id"])
        # THE RESUMED WRITER IS BASED ON THE EXACT RETAINED CHECKPOINT.
        deployment = self.deployment_of(held)
        writer = review_cycles.writer_for_attempt(
            deployment.control, attempt_id=held.resumed,
            generation=deployment.generation_of(held.resumed))
        self.assertEqual(writer["based_checkpoint_id"],
                         continued["checkpoint_id"])
        self.assertEqual(self.line(held)["current_checkpoint_id"],
                         continued["checkpoint_id"])
        # AND THE REPLY REACHED THE RESUMED TURN: the worker is delivered
        # the exact correspondence beside its task, and the provider is told
        # the answer. Read from the delivered root, not from this fixture.
        with open(os.path.join(held.resumed_roots["inputs"], "handoff.json"),
                  "rb") as reading:
            delivered = json.loads(reading.read())
        self.assertEqual(delivered["schema"], native_handoffs.CONTEXT_SCHEMA)
        self.assertEqual(delivered["continuation"]["reply"]["message_id"],
                         reply["message_id"])
        self.assertEqual(delivered["continuation"]["request"]["message_id"],
                         request["message_id"])

    def test_the_resumed_provider_is_given_the_exact_retained_continuation(self):
        """Review 2026-11-20T19-39-15Z R1, observed at the actual provider
        boundary through the real adapter: the continuation the yielding turn
        wrote is in the resumed working copy, read-only, byte for byte, and
        its text is in the prompt -- and the yield record journalled it."""
        held = self.resumed(self.answered(self.yielded()))
        expected = REQUEST["continuation"] + "\n"
        recorded = native_handoffs.yield_of(held.job, "job-a/implementation",
                                            1)
        self.assertEqual(recorded["continuation"], expected)
        seen = {}
        original = self.provider

        def instrumented(edits=None, status=0):
            import claude_agent

            run = original(edits, status)

            def capture(argv, **options):
                if argv[0] == claude_agent.PROVIDER_PROGRAM:
                    place = os.path.join(options["cwd"], "handoff",
                                         claude_agent.HANDOFF_CONTINUATION)
                    seen["exists"] = os.path.isfile(place)
                    if seen["exists"]:
                        with open(place, "rb") as reading:
                            seen["bytes"] = reading.read()
                        seen["mode"] = os.stat(place).st_mode & 0o777
                    seen["prompt"] = argv[-1]
                return run(argv, **options)

            return capture

        self.provider = instrumented
        self.assertEqual(
            self.turn(held.control, "implementation", held.resumed,
                      held.resumed_roots,
                      edits={"harness.py": "print('the finished harness')\n"}),
            0)
        self.assertTrue(seen["exists"])
        self.assertEqual(seen["bytes"], expected.encode("utf-8"))
        self.assertEqual(seen["mode"] & 0o222, 0)
        self.assertIn(REQUEST["continuation"], seen["prompt"])
        self.assertIn("handoff/continuation.txt", seen["prompt"])
        # AND THE FINAL SUBMISSION PUBLISHES ITS OWN RECORD AND NOTHING
        # DELIVERED: the resumed turn's frozen handoff output carries the
        # final-submission record alone.
        from baton_v12.worker_manager import frozen_output_of, load_manifest

        self.drive(held.job, held.composed, "implementation", "completed",
                   ticks=12)
        control = self.deployment_of(held).control
        frozen = frozen_output_of(control, held.resumed)
        result = load_manifest(control, frozen["manifest_digest"],
                               "resultManifest")
        [output] = [one for one in result["outputs"]
                    if one["name"] == role_contract.HANDOFF_OUTPUT]
        self.assertEqual(
            [one["path"] for one in output["content_manifest"]["entries"]],
            ["handoff.json"])

    def test_an_exact_retry_of_the_continuation_is_the_committed_receipt(self):
        """Review 2026-11-20T19-39-15Z R2, through the deployment's own
        serving surface and through the act: a retry after the continuation
        committed is answered with the same receipt, declined by nothing and
        spending nothing."""
        held = self.resumed(self.answered(self.yielded()))
        deployment = self.deployment_of(held)
        committed = native_handoffs.continuation_of(
            held.job, "job-a/implementation", 1)
        again = native_handoffs.advance_continuation(
            held.job, deployment.control, deployment.authority,
            job_id="job-a")
        self.assertEqual(again, committed)
        request, reply = self.messages()
        routed = deployment.routed(
            {"job_id": "job-a", "stage_id": "job-a/review", "kind": "review"},
            {"outcome": native_handoffs.ANSWERED_OUTCOME,
             "reply": {"message": reply, "request": request}})
        self.assertEqual(routed["continuation"], committed)
        self.assertNotIn("continuation_declined", routed)
        self.assertEqual(self.operations(held.job,
                                         native_handoffs.CONTINUE_KIND), 1)
        self.assertEqual(job_control.continuations_used_in(
            held.job._connection, "job-a"), 1)
        self.assertEqual(len(self.attempts_of(held, "implementation")), 2)

    def test_a_fault_between_the_continuation_and_the_settlement_duplicates_nothing(self):
        """The interior restart cut (R2): the response ending commits the
        reply, the continuation opens the successor episodes, and the
        process dies before the ending is settled. The re-entry replays the
        answer and the continuation, settles once, and the resumed attempt
        opens exactly once."""
        from baton_v12.job_manager import ending as endings
        from baton_v12.job_manager import sweep as tick

        held = self.answered(self.yielded())
        real = endings.settle_ending
        faults = []

        def dying(jobs, stage, **named):
            if stage["stage_id"] == "job-a/review" and not faults:
                faults.append(stage["stage_id"])
                raise RuntimeError("the manager died before settling")
            return real(jobs, stage, **named)

        with mock.patch.object(endings, "settle_ending", dying):
            for _ in range(12):
                try:
                    tick(held.job, held.composed, now=fixtures.NOW)
                except RuntimeError:
                    break
            else:
                self.fail("the review ending never reached its settlement")
        self.assertEqual(faults, ["job-a/review"])
        # THE CUT LEFT: the reply committed, the continuation committed, the
        # ending unsettled. Nothing is undone and nothing is doubled.
        self.assertEqual(len(self.messages()), 2)
        self.assertEqual(self.operations(held.job,
                                         native_handoffs.CONTINUE_KIND), 1)
        # THE RE-ENTRY, over a FRESH serving object (the restart itself).
        self.reconnected(held)
        self.resumed(held)
        self.assertEqual(len(self.messages()), 2)
        self.assertEqual(self.operations(held.job,
                                         native_handoffs.CONTINUE_KIND), 1)
        self.assertEqual(self.operations(held.job,
                                         native_handoffs.ANSWER_KIND), 1)
        self.assertEqual(job_control.continuations_used_in(
            held.job._connection, "job-a"), 1)
        # COUNTED FROM DURABLE STATE, because the fresh serving object
        # prepared only the resumed attempt: two implementation episodes and
        # two review episodes exist, each stage's first ended once and its
        # second live; two writers ever on the line and one active.
        for kind in ("implementation", "review"):
            first = episodes.episode_of(held.job, f"job-a/{kind}", 1)
            self.assertEqual(first["ended_state"], episodes.CORRECTION_ENDING)
            self.assertEqual(episodes.live_of(
                held.job, f"job-a/{kind}")["episode"], 2)
            self.assertIsNone(episodes.episode_of(held.job, f"job-a/{kind}",
                                                  3))
        deployment = self.deployment_of(held)
        writers = deployment.control._connection.execute(
            "SELECT state FROM line_writers").fetchall()
        self.assertEqual(len(writers), 2)
        self.assertEqual(sum(one["state"] == "active" for one in writers), 1)
        self.assertEqual(len(self.attempts_of(held, "implementation")), 1)
        # AND THE WHOLE PATH STILL FINISHES.
        self.submitted(held)
        states = self.drive(held.job, held.composed, "integration", "claimed",
                            ticks=12)
        self.assertEqual(states["review"], "completed")

    def test_the_configured_routing_is_the_bootstraps_and_the_grant_is_its(self):
        """R4, end to end: the selection in the bootstrap input is the policy
        the Authority holds, the recipient the implementer is told, the
        destination the request is committed to, and the grant the reply is
        authorized under. Nothing here was set by hand."""
        report = self.bootstrap_report.getvalue()
        self.assertIn("routing", report)
        self.assertIn(bootstrap.ANSWER_GRANT, report)
        authority = self.authority()
        self.assertEqual(authority.native_routing(), {
            "schema": work_messages.ROUTING_SCHEMA,
            "reviewer": REVIEWER, "decision_recipient": OWNER})
        self.assertTrue(authority.holds_capability(
            REVIEWER, work_messages.ANSWER_CAPABILITY, scope=self.scope))
        self.assertFalse(authority.holds_capability(
            OWNER, work_messages.ANSWER_CAPABILITY, scope=self.scope))
        self.assertFalse(authority.holds_capability(
            REVIEWER, "review", scope=self.scope))
        held = self.answered(self.yielded())
        with open(os.path.join(held.roots["inputs"], "handoff.json"),
                  "rb") as reading:
            delivered = json.loads(reading.read())
        self.assertEqual(delivered["recipient"], REVIEWER)
        [request] = self.messages()
        self.assertEqual(request["destination"], REVIEWER)
        self.resumed(held)
        _request, reply = self.messages()
        self.assertEqual(reply["author"], REVIEWER)
        decision = authority.work_message_transition(reply["message_id"])
        self.assertEqual(decision["effect"], work_messages.CONTINUATION_EFFECT)

    def test_zero_human_acts_to_the_ordinary_final_review(self):
        held = self.submitted(self.resumed(self.answered(self.yielded())))
        # THE RESUMED PROVIDER WAS TOLD THE ANSWER, verbatim.
        self.assertIn(ANSWER["body"], self.prompts[-2])
        self.assertIn(REQUEST["body"], self.prompts[-2])
        states = self.drive(held.job, held.composed, "integration", "claimed",
                            ticks=12)
        self.assertEqual(states["implementation"], "completed")
        self.assertEqual(states["review"], "completed")
        # EXACTLY TWO IMPLEMENTATION ATTEMPTS AND TWO REVIEW ATTEMPTS, on ONE
        # line, and still two messages: the final review is a verdict and
        # mints no third one.
        self.assertEqual(len(self.attempts_of(held, "implementation")), 2)
        self.assertEqual(len(self.attempts_of(held, "review")), 2)
        self.assertEqual(len(self.messages()), 2)
        self.assertEqual(self.authority().pending_handoff_requests(self.work),
                         [])
        deployment = self.deployment_of(held)
        line = self.line(held)
        accepted = review_cycles.integration_checkpoint(deployment.control,
                                                        line["line_id"])
        self.assertIsNotNone(accepted)
        checkpoint = review_cycles.checkpoint_of(deployment.control,
                                                 accepted["checkpoint_id"])
        writer = review_cycles.writer_of(deployment.control,
                                         checkpoint["writer_id"])
        self.assertEqual(writer["runtime_attempt_id"], held.resumed)
        self.assertEqual(self.projected()["route"], self.INTEGRATION_ROUTE)
        self.assertEqual(job_control.continuations_used_in(
            held.job._connection, "job-a"), 1)
        self.assertEqual(job_control.rounds_used_in(
            held.job._connection, "job-a"), 0)


class ANativeHandoffCorrectionIsToldTheFindings(HandoffJobCase):
    """Job 053: the 04R Run's template. A changes-requested review opens a
    correction round whose fresh turn is composed with the handoff addendum;
    that prompt carries the review's findings as well as the request option."""

    FINDINGS = "Job rows must prefer the Job's own name over the Run's"

    def setUp(self):
        super().setUp()
        # Every native-handoff control profile admits zero correction rounds;
        # the 04R Job ran the handoff template with no control profile, which
        # is what opens a round here too.
        self.submission["jobs"][0].pop("control")

    def test_the_correction_prompt_carries_the_findings_and_the_addendum(self):
        import claude_agent

        held = self.started()
        self.assertEqual(
            self.turn(held.control, "implementation", held.attempt_id,
                      held.roots,
                      edits={"harness.py": "print('the first harness')\n"}),
            0)
        self.drive(held.job, held.composed, "review", "waiting", ticks=12)
        reviewer = self.only_attempt(held.composed, "review")
        report = dict(composed.TheComposedJobTraversesReviewAndAcceptance.REPORT,
                      verdict="changes-requested", findings=self.FINDINGS)
        self.assertEqual(
            self.turn(held.control, "review", reviewer,
                      self.mounted(held.composed, "review", reviewer),
                      edits={"review-report.json": json.dumps(report)}), 0)
        self.drive(held.job, held.composed, "implementation", "waiting",
                   ticks=12)
        second = self.only_attempt_of(held.composed, "implementation",
                                      exclude=held.attempt_id)
        self.assertEqual(
            self.turn(held.control, "implementation", second,
                      self.mounted(held.composed, "implementation", second),
                      edits={"harness.py": "print('round two')\n"}), 0)
        marker = "THE REVIEW'S FINDINGS:\n" + self.FINDINGS
        self.assertNotIn(marker, self.prompts[0])
        self.assertIn(marker, self.prompts[-1])
        self.assertIn(claude_agent.worker_response.instruction("proposal", "request"),
                      self.prompts[-1])
        self.assertIn("outcome request", self.prompts[-1])


class AZeroEditYieldContinuesTheSameWay(HandoffJobCase):
    """The reviewer's own composed probe, retained: a question asked with no
    edits at all yields, is answered and resumes on the retained checkpoint,
    which is the admitted base."""

    def test_a_question_with_no_edits_yields_and_resumes(self):
        held = self.started()
        self.assertEqual(
            self.turn(held.control, "implementation", held.attempt_id,
                      held.roots,
                      edits={"handoff/request.json": json.dumps(REQUEST)}), 0)
        self.drive(held.job, held.composed, "implementation",
                   native_handoffs.AWAITING_STATE)
        [request] = self.messages()
        self.assertEqual(request["checkpoint_ref"], self.base)
        self.resumed(self.answered(held))
        self.assertEqual(len(self.messages()), 2)
        self.assertEqual(native_handoffs.yield_of(
            held.job, "job-a/implementation", 1)["continuation"],
            REQUEST["continuation"] + "\n")


class AFindingContinuesTheSameWay(HandoffJobCase):

    def test_an_in_scope_finding_is_classified_and_the_task_resumes(self):
        held = self.yielded(kind=native_handoff.FINDING_KIND)
        [request] = self.messages()
        self.assertEqual(request["kind"], native_handoff.FINDING_KIND)
        self.resumed(self.answered(held))
        self.assertEqual(self.states(held.job, held.composed)["implementation"],
                         "waiting")
        self.assertEqual(job_control.continuations_used_in(
            held.job._connection, "job-a"), 1)


class AGenuineAmbiguityEscalatesOnceAndStaysHeld(HandoffJobCase):

    def test_one_escalation_to_the_owner_and_nothing_scheduled(self):
        held = self.answered(self.yielded(), response=ESCALATION)
        self.drive(held.job, held.composed, "review",
                   native_handoffs.ANSWERED_STATE, ticks=12)
        # THE EXECUTION STAYS HELD: the implementation stage owes no admission
        # and no claim, the review stage is ANSWERED and not completed -- so
        # the integration's gate stays shut on a question -- the line admits
        # no writer, and no continuation was spent.
        states = self.states(held.job, held.composed)
        self.assertEqual(states["implementation"],
                         native_handoffs.AWAITING_STATE)
        self.assertEqual(states["review"], native_handoffs.ANSWERED_STATE)
        self.assertEqual(states["integration"], "blocked")
        answer = native_handoffs.answer_of(
            held.job, "job-a/review",
            episodes.live_of(held.job, "job-a/review")["episode"])
        self.assertEqual(answer["disposition"],
                         native_handoff.ESCALATE_DISPOSITION)
        self.assertEqual(self.line(held)["state"], "review-ready")
        self.assertEqual(job_control.continuations_used_in(
            held.job._connection, "job-a"), 0)
        # ONE ESCALATION, ADDRESSED TO THE OWNER AND NOT TO THE REVIEWER.
        request, escalation = self.messages()
        self.assertEqual(escalation["kind"], work_messages.ESCALATION_KIND)
        self.assertEqual(escalation["destination"], OWNER)
        self.assertEqual(escalation["body"]["escalation"]["options"],
                         ["narrower", "wider"])
        self.assertEqual(
            len(self.authority().handoff_escalations(self.work)), 1)
        self.assertEqual(self.authority().work_message_transition(
            escalation["message_id"])["effect"], work_messages.HELD_EFFECT)
        live = episodes.live_of(held.job, "job-a/implementation")
        hold = native_handoffs.hold_of(held.job, "job-a/implementation",
                                       live["episode"])
        self.assertEqual(hold["destination"], OWNER)
        self.assertEqual(hold["request_id"], request["message_id"])
        # AND RE-ENTRY REREADS IT RATHER THAN RAISING IT AGAIN: five more
        # ordinary ticks mint no message, no attempt, no hold and no episode.
        from baton_v12.job_manager import sweep as tick

        before = (len(self.messages()), self.attempts_of(held, "implementation"),
                  self.attempts_of(held, "review"),
                  self.operations(held.job, native_handoffs.HOLD_KIND),
                  live["episode"])
        for _ in range(5):
            tick(held.job, held.composed, now=fixtures.NOW)
        after = (len(self.messages()), self.attempts_of(held, "implementation"),
                 self.attempts_of(held, "review"),
                 self.operations(held.job, native_handoffs.HOLD_KIND),
                 episodes.live_of(held.job, "job-a/implementation")["episode"])
        self.assertEqual(after, before)
        self.assertEqual(self.states(held.job, held.composed)["implementation"],
                         native_handoffs.AWAITING_STATE)
        self.assertIsNone(self.projected()["handler"])


class AnEscalationSurvivesServingRestart(HandoffJobCase):
    """Reconnect after the owner hold; ordinary ticks cannot approve it."""

    def test_restarted_serving_preserves_the_exact_escalation_and_hold(self):
        from baton_v12.job_manager import sweep as tick

        held = self.answered(self.yielded(), response=ESCALATION)
        self.drive(held.job, held.composed, "review",
                   native_handoffs.ANSWERED_STATE, ticks=12)
        before = self.messages()
        episode = episodes.live_of(held.job, "job-a/implementation")["episode"]
        hold = native_handoffs.hold_of(held.job, "job-a/implementation", episode)
        self.reconnected(held)
        for _ in range(5):
            tick(held.job, held.composed, now=fixtures.NOW)
        self.assertEqual(self.messages(), before)
        self.assertEqual(len(before), 2)
        self.assertEqual(before[1]["author"], REVIEWER)
        self.assertEqual(before[1]["destination"], OWNER)
        self.assertEqual(native_handoffs.hold_of(
            held.job, "job-a/implementation", episode), hold)
        self.assertEqual(episodes.live_of(
            held.job, "job-a/implementation")["episode"], episode)
        self.assertEqual(self.operations(held.job, native_handoffs.HOLD_KIND), 1)
        self.assertEqual(self.operations(held.job, native_handoffs.CONTINUE_KIND), 0)
        self.assertEqual(self.attempts_of(held, "implementation"), [])
        self.assertEqual(self.attempts_of(held, "review"), [])
        states = self.states(held.job, held.composed)
        self.assertEqual(states["implementation"], native_handoffs.AWAITING_STATE)
        self.assertEqual(states["review"], native_handoffs.ANSWERED_STATE)
        self.assertEqual(states["integration"], "blocked")
        self.assertIsNone(review_cycles.integration_checkpoint(
            self.deployment_of(held).control, self.line(held)["line_id"]))
        self.assertIsNone(self.projected()["handler"])


class AnUnsolicitedResponseAnswersNothing(HandoffJobCase):

    def test_a_final_review_that_answers_a_question_nobody_asked_commits_no_reply(self):
        """R3 at the composed boundary. The ordinary final review after the
        resumed submission was delivered no question; a provider that writes
        a reply anyway produces no bound response (the adapter binds a reply
        only against a delivered request) and no report, so the review turn
        is `unable`, no message is committed, and the integration gate stays
        shut. The host-side refusal of a response that does arrive is
        `tests.job_manager.test_native_handoffs.
        AReplyIsBoundToTheRequestItWasDelivered`."""
        held = self.resumed(self.answered(self.yielded()))
        self.assertEqual(
            self.turn(held.control, "implementation", held.resumed,
                      held.resumed_roots,
                      edits={"harness.py": "print('the finished harness')\n"}),
            0)
        self.drive(held.job, held.composed, "implementation", "completed",
                   ticks=12)
        self.drive(held.job, held.composed, "review", "waiting", ticks=12)
        reviewer = self.only_attempt_of(held.composed, "review",
                                        exclude=held.review)
        # 084B3: ITS ASSIGNMENT CONTEXT CARRIES ITS STAGE AND NO QUESTION.
        with open(os.path.join(self.mounted(held.composed, "review", reviewer)["inputs"],
                               "handoff.json"), "rb") as delivered:
            context = json.loads(delivered.read())
        self.assertNotIn("request", context)
        self.assertEqual((context["stage"]["kind"], context["stage"]["checkpoint"]), ("review", None))
        self.turn(held.control, "review", reviewer,
                  self.mounted(held.composed, "review", reviewer),
                  edits={"response.json": json.dumps(ANSWER)})
        from baton_v12.job_manager import sweep as tick

        for _ in range(8):
            tick(held.job, held.composed, now=fixtures.NOW)
        self.assertEqual(len(self.messages()), 2)
        self.assertEqual(self.authority().pending_handoff_requests(self.work),
                         [])
        states = self.states(held.job, held.composed)
        self.assertNotEqual(states["review"], "completed")
        self.assertNotEqual(states["integration"], "claimed")
        self.assertEqual(self.operations(held.job,
                                         native_handoffs.ANSWER_KIND), 1)


class AnUnconfiguredDeploymentRefusesBeforeATurnIsSpent(HandoffJobCase):
    """R4, fail-closed: a handoff-capable Job in a deployment whose bootstrap
    selected no routing is refused at preparation -- no attempt is started,
    no provider turn is spent, no message exists to be misrouted."""

    ROUTING = None

    def test_the_preparation_refuses_and_no_runtime_starts(self):
        from tests.job_manager.fixtures import admitted_submit as submit_jobs
        from baton_v12.job_manager import sweep as tick
        from baton_v12.worker_manager import attempt_runtime_of, attempts

        self.assertIsNone(self.authority().native_routing())
        job, control, serving = self.serving()
        submit_jobs(job, self.submission)
        self.template_job(job)
        for _ in range(6):
            tick(job, serving, now=fixtures.NOW)
        [attempt] = sorted(
            self.worker_of(serving, "implementation").stage._prepared)
        self.assertEqual(attempt_runtime_of(control, attempt)
                         ["execution_runtime"], "not-started")
        failure = attempts.attempt_preparation_failure_of(control, attempt)
        self.assertIn("no native handoff routing", failure["failure"]["message"])
        self.assertEqual(self.states(job, serving)["implementation"],
                         "exceptional")
        self.assertEqual(self.messages(), [])
        self.assertEqual(self.prompts, [])


class AMalformedRequestIsRefusedNotPublished(HandoffJobCase):

    def test_a_request_the_adapter_cannot_bind_ends_the_turn_unable(self):
        """"Undeclared, mixed, missing or foreign output holds." A provider
        that wrote a request this adapter cannot bind -- here, one citing a
        path that is not in the tree -- produced no question anybody can
        answer: the turn ends `unable`, no claim is published, no message is
        committed, and the stage is honestly exceptional rather than silently
        a final submission."""
        held = self.started()
        request = dict(REQUEST, evidence=[{"reference": "nowhere.py",
                                           "note": "not in this tree"}])
        # THE WORKER'S OWN REFUSAL ENDS THE TURN: `serve_exchange` reports it
        # rather than publishing a claim, so the status is the worker's and
        # what matters is what the host then does with the ending.
        self.turn(held.control, "implementation", held.attempt_id, held.roots,
                  edits={"harness.py": "print('the partial harness')\n",
                         "handoff/request.json": json.dumps(request)})
        self.drive(held.job, held.composed, "implementation", "exceptional",
                   ticks=12)
        self.assertEqual(self.messages(), [])
        self.assertIsNone(native_handoffs.yield_of(
            held.job, "job-a/implementation", 1))


class ARestartBetweenTheCutsDuplicatesNothing(HandoffJobCase):

    def test_a_fresh_serving_object_rereads_the_yield_and_the_answer(self):
        held = self.yielded()
        self.reconnected(held)
        # RESTART AFTER THE YIELD: the message, the attempt and the state are
        # reread, not re-made.
        self.drive(held.job, held.composed, "review", "waiting", ticks=12)
        self.assertEqual(len(self.messages()), 1)
        self.assertEqual(self.states(held.job, held.composed)["implementation"],
                         native_handoffs.AWAITING_STATE)
        self.answered(held)
        self.reconnected(held)
        # RESTART AFTER THE ANSWER: one continuation, one reply, and the
        # resumed attempt opens exactly once.
        self.resumed(held)
        self.assertEqual(len(self.messages()), 2)
        self.assertEqual(self.operations(held.job,
                                         native_handoffs.CONTINUE_KIND), 1)
        self.assertEqual(job_control.continuations_used_in(
            held.job._connection, "job-a"), 1)
        from baton_v12.job_manager import sweep as tick

        for _ in range(3):
            tick(held.job, held.composed, now=fixtures.NOW)
        self.assertEqual(self.operations(held.job,
                                         native_handoffs.CONTINUE_KIND), 1)
        self.assertEqual(len(self.messages()), 2)
        self.assertEqual(episodes.live_of(
            held.job, "job-a/implementation")["episode"], 2)
        # AND ONLY ONE WRITER IS EVER ACTIVE ON THE LINE.
        deployment = self.deployment_of(held)
        active = deployment.control._connection.execute(
            "SELECT count(*) FROM line_writers WHERE state = 'active'"
        ).fetchone()[0]
        self.assertEqual(active, 1)


class TwoReviewersCase(HandoffJobCase):
    """02J (D-ah), the field shape: a POOL of review workers, and the native
    handoff routing names ONE of them. Live, the answer review was reserved
    on whichever pooled reviewer ranked first, was delivered the question,
    answered it -- and `commit_answer` then refused the reply because the
    request is addressed to the routing reviewer. That refusal is an
    evidence hold, so cleanup was never authorized, the review phase never
    ended and the implementation waited for an answer forever.

    `review-worker` ranks first on ties; the routing reviewer is
    `review-worker-b`, so the old selection picks the wrong participant.
    """

    SECOND = "baton.reviewer-2"
    ROUTING = {"reviewer": "baton.reviewer-2", "decision_recipient": OWNER}

    def setUp(self):
        Authority_ = Authority
        # The second reviewer's principal and route are the Authority's own
        # mapping, exactly as `test_sticky_worker_assignment.Correction`.
        self._second = None
        super().setUp()
        held = Authority_.open(self.authority_path,
                               expected_authority_uuid=self.config["authority_uuid"])
        try:
            held.add_route_handler("rview", self.SECOND)
        finally:
            held.dispose()

    def bootstrap_document(self):
        given = super().bootstrap_document()
        given["workers"].append(
            {"worker_id": "review-b", "role": "review",
             "participant": self.SECOND,
             "deployment": {"adapter_name": "fixture"}})
        return given

    def composed_document(self, **members):
        given = super().composed_document(**members)
        if self._second is None:
            held = Authority.open(self.authority_path,
                                  expected_authority_uuid=self.config["authority_uuid"])
            try:
                self._second = held.principal_of(self.SECOND)
            finally:
                held.dispose()
        given["schema"] = stage_execution.MULTI_CONFIG_SCHEMA
        given["job_bindings"] = [dict(
            job_id=self.JOB_ID, job_work_id=self.work,
            review_work_id=self.work,
            line_declared_base=given["line_declared_base"],
            canonical_target_id=given["canonical_target_id"],
            source_worker_id="implementation-worker")]
        second = self.worker("review", participant=self.SECOND,
                             principal=self._second,
                             review_route=self.INTEGRATION_ROUTE)
        second["worker_id"] = "review-worker-b"
        given["workers"].append(second)
        return given

    def turn(self, control, role, attempt_id, roots, **operands):
        # `mounted_view` asks `worker_of(role)`; name the attempt it means.
        self._turning = attempt_id
        try:
            return super().turn(control, role, attempt_id, roots, **operands)
        finally:
            self._turning = None

    def worker_of(self, composed, role, attempt_id=None):
        """The worker holding this attempt, or the role's default worker."""
        workers = [one["operations"]._worker for one in composed.workers
                   if one["role"] == role]
        attempt_id = attempt_id or getattr(self, "_turning", None)
        if attempt_id is not None:
            for one in workers:
                if attempt_id in one.stage._prepared:
                    return one
        return workers[0]

    def mounted(self, composed, role, attempt_id):
        held = self.worker_of(composed, role, attempt_id).stage._prepared[attempt_id]
        return held["boundary"]["roots"]

    def attempts_of(self, held, role):
        return sorted(one for worker in held.composed.workers
                      if worker["role"] == role
                      for one in worker["operations"]._worker.stage._prepared)

    def only_attempt_of(self, held_composed, role, *, exclude):
        found = sorted(one for worker in held_composed.workers
                       if worker["role"] == role
                       for one in worker["operations"]._worker.stage._prepared
                       if one != exclude)
        self.assertEqual(len(found), 1, found)
        return found[0]

    def deployment_of(self, held):
        return held.composed.workers[0]["operations"]._worker.stage.deployment

    def allocation(self, held, attempt_id):
        from baton_v12.job_manager import scheduler

        return scheduler.allocation_of(held.job, attempt_id)


class AnAnswerRunsAsTheAddressedReviewer(TwoReviewersCase):

    def test_the_answer_reaches_the_thread_and_the_task_resumes_to_review(self):
        held = self.answered(self.yielded())
        # THE ANSWER REVIEW IS RESERVED ON THE ADDRESSED PARTICIPANT, and it
        # neither follows nor sets the Job's technical review binding.
        from baton_v12.job_manager import scheduler

        self.assertEqual(self.allocation(held, held.review)["participant"],
                         self.SECOND)
        self.assertEqual(self.allocation(held, held.review)["worker_id"],
                         "review-worker-b")
        self.assertEqual(self.allocation(held, held.review)["selection_outcome"],
                         "initial")
        self.assertIsNone(scheduler.role_assignment(held.job, "job-a",
                                                    "review"))
        self.resumed(held)
        request, reply = self.messages()
        self.assertEqual(request["destination"], self.SECOND)
        self.assertEqual(reply["reply_to"], request["message_id"])
        self.assertEqual(reply["author"], self.SECOND)
        self.assertEqual(self.operations(held.job,
                                         native_handoffs.CONTINUE_KIND), 1)
        self.assertEqual(self.authority().pending_handoff_requests(self.work),
                         [])
        # THE ANSWER PHASE ENDED: its allocation was released after cleanup.
        self.assertEqual(self.allocation(held, held.review)["allocation_state"],
                         "released")
        # AND THE RESUMED SUBMISSION GOES THROUGH THE ORDINARY FINAL REVIEW.
        self.submitted(held)
        states = self.drive(held.job, held.composed, "integration", "claimed",
                            ticks=12)
        self.assertEqual(states["review"], "completed")
        self.assertEqual(len(self.messages()), 2)
        self.assertEqual(len(self.attempts_of(held, "review")), 2)
        # THE ANSWER IS NOT THE JOB'S REVIEW BINDING. The final review is an
        # ordinary first selection: the default-ranked reviewer (not the
        # answer's), outcome `initial`, bound through `bind_role`.
        final = self.allocation(held, held.final_review)
        self.assertEqual(final["selection_outcome"], "initial")
        self.assertIsNone(final["preferred_worker_id"])
        self.assertEqual(final["worker_id"], "review-worker")
        self.assertTrue(scheduler.answer_allocation(held.job, held.review))
        self.assertFalse(scheduler.answer_allocation(held.job,
                                                     held.final_review))
        rows = [dict(one) for one in held.job._connection.execute(
            "SELECT worker_id, participant FROM role_assignments "
            "WHERE job_id = 'job-a' AND role = 'review'")]
        self.assertEqual(rows, [{"worker_id": "review-worker",
                                 "participant": REVIEWER}])
        self.assertEqual(scheduler.role_assignment(held.job, "job-a",
                                                   "review")["worker_id"],
                         "review-worker")

    def test_a_restart_between_the_answer_and_its_conclusion_duplicates_nothing(self):
        held = self.answered(self.yielded())
        self.reconnected(held)
        self.resumed(held)
        self.assertEqual(len(self.messages()), 2)
        self.assertEqual(self.operations(held.job,
                                         native_handoffs.CONTINUE_KIND), 1)
        from baton_v12.job_manager import sweep as tick

        for _ in range(3):
            tick(held.job, held.composed, now=fixtures.NOW)
        self.assertEqual(len(self.messages()), 2)
        self.assertEqual(self.operations(held.job,
                                         native_handoffs.CONTINUE_KIND), 1)
        self.assertEqual(self.operations(held.job,
                                         native_handoffs.ANSWER_KIND), 1)

    def test_a_reply_deferred_at_the_authority_concludes_once_on_retry(self):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import sweep as tick

        held = self.answered(self.yielded())
        with mock.patch.object(
                native_handoffs.HandoffPort, "answer",
                side_effect=ContractRefusal(
                    "unavailable", "transport",
                    "simulated: the Authority did not answer")):
            tick(held.job, held.composed, now=fixtures.NOW)
        self.assertEqual(len(self.messages()), 1)
        self.resumed(held)
        self.assertEqual(len(self.messages()), 2)
        self.assertEqual(self.operations(held.job,
                                         native_handoffs.CONTINUE_KIND), 1)


class AnAnswerUnderManualControl(TwoReviewersCase):
    """The field workaround's shape: the owner takes MANUAL control while the
    answer review is in flight. The in-flight answer still concludes and is
    posted exactly once; nothing new is scheduled without an owner start."""

    def take_manual_control(self, held):
        from baton_v12.job_manager import manual_takeover

        authority = self.authority()
        scope = authority.project_work(self.work)["scope"]
        authority.grant_capability(OWNER, "start-phase", scope=scope)
        actor = {"authority_uuid": self.config["authority_uuid"],
                 "participant": OWNER,
                 "principal": authority.principal_of(OWNER), "uid": 1000}
        return manual_takeover.take(held.job, authority, self.JOB_ID,
                                    operation_id="take-02j", actor=actor)

    def test_the_in_flight_answer_is_posted_once_and_nothing_else_starts(self):
        from baton_v12.job_manager import sweep as tick

        held = self.answered(self.yielded())
        receipt = self.take_manual_control(held)
        self.assertIn(held.review,
                      [one["attempt_id"] for one in receipt["in_flight"]])
        for _ in range(6):
            tick(held.job, held.composed, now=fixtures.NOW)
        request, reply = self.messages()
        self.assertEqual(reply["reply_to"], request["message_id"])
        self.assertEqual(reply["author"], self.SECOND)
        self.assertEqual(self.allocation(held, held.review)["allocation_state"],
                         "released")
        self.assertEqual(self.operations(held.job,
                                         native_handoffs.ANSWER_KIND), 1)
        # MANUAL control: the continuation waits for an explicit owner start
        # and no second answer is ever made.
        for _ in range(3):
            tick(held.job, held.composed, now=fixtures.NOW)
        self.assertEqual(len(self.messages()), 2)
        self.assertEqual(self.operations(held.job,
                                         native_handoffs.ANSWER_KIND), 1)


class AnExcludedAnswerReviewerIsNamedAsExcluded(TwoReviewersCase):
    """02J review item 2: the addressed reviewer IS in the pool but an
    exclusion removed it; the refusal says so instead of asking for it to be
    configured."""

    def test_the_refusal_names_the_exclusion_not_the_configuration(self):
        from baton_v12.job_manager import scheduler, episodes as eps

        held = self.yielded()
        stage = dict(next(one for one in __import__(
            "baton_v12.job_manager.submission", fromlist=["stages_of"]
        ).stages_of(held.job, "job-a") if one["kind"] == "review"))
        live = eps.live_of(held.job, stage["stage_id"])
        stage = eps.attempting(stage, live)
        with self.assertRaises(Exception) as caught:
            scheduler._eligible_workers(
                held.job, stage, excluded={"participants": [self.SECOND]})
        self.assertIn("excluded by the independence rules", str(caught.exception))
        self.assertNotIn("configure", str(caught.exception))


class AnUnroutableAnswerIsRefusedBeforeATurn(HandoffJobCase):
    """02J negative: the routing reviewer is configured, but no worker in
    this deployment's review pool serves that participant -- the field
    instance's configuration. Before the fix the only review worker was
    dispatched, answered, and the ending was held forever with nothing
    posted. Now no reviewer is reserved, no provider turn is spent, and the
    refusal names the addressed participant."""

    ROUTING = {"reviewer": "baton.reviewer-2", "decision_recipient": OWNER}

    def bootstrap_document(self):
        given = super().bootstrap_document()
        given["workers"].append(
            {"worker_id": "review-b", "role": "review",
             "participant": "baton.reviewer-2",
             "deployment": {"adapter_name": "fixture"}})
        return given

    def test_no_reviewer_is_dispatched_and_the_refusal_is_visible(self):
        from baton_v12.job_manager import scheduler, sweep as tick

        held = self.yielded()
        for _ in range(4):
            tick(held.job, held.composed, now=fixtures.NOW)
        self.assertEqual(self.attempts_of(held, "review"), [])
        self.assertEqual(
            [one for one in scheduler.allocation_rows(held.job)
             if one["stage_id"] == "job-a/review"], [])
        self.assertEqual(len(self.messages()), 1)
        self.assertEqual(self.states(held.job, held.composed)["implementation"],
                         native_handoffs.AWAITING_STATE)
        refused = [row[0] for row in held.job._connection.execute(
            "SELECT message FROM deferrals")]
        self.assertTrue(any("baton.reviewer-2" in one
                            and "no review worker in the active pool" in one
                            for one in refused), refused)


class TheAssignmentContextIsPerAttemptAndJournalled(HandoffJobCase):
    """084B3 at the composed boundary (proposal 2.3; review r4 C-b): every attempt of one Run is delivered its own
    assignment context beside the one shared task, and a replay of a delivery reads the journalled bytes."""

    def published(self, held, role, attempt_id):
        with open(os.path.join(self.mounted(held.composed, role, attempt_id)["inputs"], "handoff.json"),
                  "rb") as delivered:
            return delivered.read()

    def test_producer_and_reviewer_carry_their_own_stage_over_one_job_input(self):
        from baton_v12.worker_manager import attempts
        held = self.yielded()
        self.drive(held.job, held.composed, "review", "waiting")
        reviewer = self.only_attempt_of(held.composed, "review", exclude=None)
        producer_context = native_handoffs.delivered_of(held.control, held.attempt_id)
        reviewer_context = native_handoffs.delivered_of(held.control, reviewer)
        self.assertEqual((producer_context["stage"]["kind"], producer_context["stage"]["checkpoint"]),
                         ("produce", "delivering"))
        self.assertEqual((reviewer_context["stage"]["kind"], reviewer_context["stage"]["checkpoint"]),
                         ("review", None))
        # WHAT WAS PUBLISHED IS WHAT WAS JOURNALLED, and the two differ.
        self.assertEqual(self.published(held, "implementation", held.attempt_id),
                         native_handoffs.context_bytes(producer_context))
        self.assertEqual(self.published(held, "review", reviewer), native_handoffs.context_bytes(reviewer_context))
        self.assertNotEqual(producer_context["stage"], reviewer_context["stage"])
        # AND BOTH ASSIGNMENTS RUN ONE JOB INPUT: the task and the manifest are the Job's, not the stage's.
        self.assertIsNotNone(attempts.recorded_input_of(held.control, held.attempt_id))
        self.assertEqual(attempts.recorded_input_of(held.control, held.attempt_id),
                         attempts.recorded_input_of(held.control, reviewer))
        with open(os.path.join(self.mounted(held.composed, "implementation", held.attempt_id)["inputs"],
                               "task.json"), "rb") as producer_task, \
                open(os.path.join(self.mounted(held.composed, "review", reviewer)["inputs"], "task.json"),
                     "rb") as reviewer_task:
            self.assertEqual(producer_task.read(), reviewer_task.read())

    def test_a_replayed_delivery_reads_the_journalled_context_byte_for_byte(self):
        held = self.started()
        published = self.published(held, "implementation", held.attempt_id)
        composition = self.worker_of(held.composed, "implementation").stage
        stage = {"job_id": "job-a", "stage_id": "job-a/implementation", "kind": "implementation",
                 "attempt_id": held.attempt_id, "episode": 1}
        # NOTHING IS RECOMPOSED: a composer that would answer differently is never asked.
        with mock.patch.object(native_handoffs, "assignment_context",
                               side_effect=AssertionError("a replay recomposed the delivery")):
            self.assertEqual(composition.handoff_document_for(stage, outputs=[]), published)
        self.assertEqual(published,
                         native_handoffs.context_bytes(native_handoffs.delivered_of(held.control, held.attempt_id)))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()


class AHeldAnswerEndingIsRecordedShownAndStaysDecision(HandoffJobCase):
    """02K (owner decision 2026-12-11), the answer half. The addressed
    reviewer answers, and the Authority REFUSES the reply (simulated at the
    handoff port, the field shape of 02B/00N): `end_response_from_result`
    returns `held` with cleanup not authorized. Before 02K the reason was only
    returned, never recorded; status said "this stage has not ended" and every
    tick replayed the same hold, and the owner's settlement released the
    runtime but left the ending owed forever.

    Now the reason is durable on the deferral axis (category `held`, the
    refusal's own category/code, its detail and the exact attempt), status
    names it as the stage's blocker with the owner's actions, it survives a
    manager restart, and an owner settlement (replay-safe) does not close,
    fail or relabel it: the Job stays DECISION until the owner re-runs the
    phase or closes the Job."""

    REFUSAL = "simulated: the Authority refused this reply"

    def refused(self):
        from baton_v12.contracts import ContractRefusal

        return mock.patch.object(
            native_handoffs.HandoffPort, "answer",
            side_effect=ContractRefusal("refused", "precondition",
                                        self.REFUSAL))

    def held_rows(self, job):
        return [dict(one) for one in job._connection.execute(
            "SELECT stage_id, episode, act, attempt_id, category, code, "
            "message FROM deferrals WHERE stage_id = 'job-a/review'")]

    def view(self, held):
        from baton_v12.job_manager import status
        from tools import job_observation

        document = status(held.job, held.composed, observed_at=fixtures.NOW)
        [job] = document["jobs"]
        stage = next(one for one in job["stages"]
                     if one["stage_id"] == "job-a/review")
        return stage, job_observation.job_view(
            {"observed_at": fixtures.NOW}, job)

    def test_the_hold_is_recorded_survives_restart_and_settlement_and_stays_decision(self):
        from baton_v12.job_manager import ending, owner_settlement
        from baton_v12.job_manager import sweep as tick
        from tools import job_observation

        held = self.answered(self.yielded())
        with self.refused():
            for _ in range(4):
                tick(held.job, held.composed, now=fixtures.NOW)
        # (1) DURABLE: category, code, detail and the exact attempt.
        [row] = self.held_rows(held.job)
        self.assertEqual((row["act"], row["attempt_id"], row["category"],
                          row["code"]),
                         ("conclude", held.review, "held",
                          "refused/precondition"))
        self.assertIn(self.REFUSAL, row["message"])
        self.assertEqual(len(self.messages()), 1)
        # AND SHOWN as the stage's blocker, in one line, with the action.
        stage, view = self.view(held)
        self.assertTrue(job_observation.held_ending(stage).startswith(
            "ending held (refused/precondition): "), stage.get("deferral"))
        text = json.dumps(view)
        self.assertIn("ending held (refused/precondition)", text)
        self.assertNotIn("has not ended", text)
        self.assertIn("settle-attempt", view["headline_reason"])
        # A MANAGER RESTART: a fresh serving object over the same stores
        # still holds, still records the same reason, and posts nothing.
        self.reconnected(held)
        with self.refused():
            for _ in range(3):
                tick(held.job, held.composed, now=fixtures.NOW)
        self.assertEqual(self.held_rows(held.job), [row])
        self.assertEqual(len(self.messages()), 1)
        registered = ending.ending_of(held.job, "job-a/review",
                                      row["episode"])
        self.assertIsNone(registered["settlement"])
        # (2) THE OWNER CLOSES IT, visibly and replay-safely. The fixture
        # engine runs no custody-helper containers; honor Docker's name
        # filter instead of listing the execution as a helper, exactly as
        # `test_owner_phase_start.stopped_field` does.
        real_engine = type(self.engine).__call__

        def filtered(engine, argv, **kwargs):
            if argv[1] == "ps" and any(str(word).startswith("name=")
                                       for word in argv):
                return engine.answer(stdout="")
            return real_engine(engine, argv, **kwargs)
        self.enterContext(mock.patch.object(type(self.engine), "__call__",
                                            filtered))
        operands = {"job_id": "job-a", "phase": "review",
                    "attempt_id": held.review,
                    "operation_id": "close-held-answer"}
        actor = {"participant": OWNER}
        binding = {"runtime_digest": "sha256:" + "0" * 64}
        settled = owner_settlement.settle(held.job, held.control,
                                          held.composed, operands, actor,
                                          binding)
        self.assertEqual(owner_settlement.settle(
            held.job, held.control, held.composed, operands, actor, binding),
            settled)
        self.assertEqual(settled["allocation"]["allocation_state"],
                         "released")
        # (2) SETTLEMENT DOES NOT REMOVE THIS BLOCKER, so nothing is closed,
        # failed or relabelled: the ending stays owed, the reason stays
        # recorded and the Job stays DECISION for the owner's explicit choice.
        with self.refused():
            for _ in range(3):
                tick(held.job, held.composed, now=fixtures.NOW)
        self.assertIsNone(ending.ending_of(held.job, "job-a/review",
                                           row["episode"])["settlement"])
        self.assertEqual([(one["attempt_id"], one["code"])
                          for one in self.held_rows(held.job)],
                         [(held.review, "refused/precondition")])
        self.assertEqual(len(self.messages()), 1)
        self.assertEqual(self.operations(held.job,
                                         native_handoffs.ANSWER_KIND), 0)
        states = self.states(held.job, held.composed)
        self.assertNotEqual(states["review"], "exceptional")
        stage, view = self.view(held)
        self.assertEqual(view["headline"], "DECISION")
        self.assertIn("ending held (refused/precondition)",
                      view["headline_reason"])
        self.assertIn("start-phase", view["headline_reason"])
        self.assertIn("cancel-job", view["headline_reason"])


class ResponseCustody(unittest.TestCase):
    def test_attachment_bytes_are_checked_again_at_freeze(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from baton_v12 import worker_response
        from baton_v12.contracts import ContractRefusal
        from baton_v12.worker_manager import sealing

        with TemporaryDirectory() as directory:
            root = Path(directory)
            channel = root / "out"
            attachments = channel / "attachments"
            attachments.mkdir(parents=True)
            binary = attachments / "proof.bin"
            binary.write_bytes(bytes(range(256)))
            raw = json.dumps({"schema": worker_response.SCHEMA, "outcome": "reply",
                              "body": {}, "attachments": ["attachments/proof.bin"]}).encode()
            (channel / worker_response.NAME).write_bytes(raw)
            _, files = worker_response.collect(channel, ("reply",))
            metadata = {"reply": {worker_response.SCHEMA: worker_response.manifest(files)}}
            custody = root / "custody" / "attempt-test"
            retained = sealing._response_evidence(channel, custody, "attempt-test", metadata)
            self.assertEqual([Path(one["artifact"]["locator"].removeprefix("file://")).read_bytes()
                              for one in retained], [bytes(range(256)), raw])
            binary.write_bytes(b"replaced")
            with self.assertRaisesRegex(ContractRefusal, "changed before freeze"):
                sealing._response_evidence(channel, custody, "attempt-test", metadata)

    def test_malformed_response_bytes_survive_sealing(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from baton_v12 import worker_response
        from baton_v12.worker_manager import sealing

        with TemporaryDirectory() as directory:
            room = Path(directory)
            raw = b"broken JSON"
            (room / "response.json").write_bytes(raw)
            with self.assertRaises(worker_response.Refusal) as error:
                worker_response.collect(room, ("review",))
            metadata = {"logs": {worker_response.SCHEMA: worker_response.manifest(error.exception.files)}}
            evidence = sealing._response_evidence(room, room / "custody", "review-attempt", metadata)
            self.assertEqual(Path(evidence[0]["artifact"]["locator"].removeprefix("file://")).read_bytes(), raw)

    def test_misplaced_response_and_unsafe_attachments_are_refused(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from baton_v12 import worker_response

        with TemporaryDirectory() as directory:
            root = Path(directory)
            response = {"schema": worker_response.SCHEMA, "outcome": "proposal",
                        "body": {}, "attachments": []}
            (root / "other.json").write_text(json.dumps(response))
            with self.assertRaisesRegex(worker_response.Refusal, "response.json"):
                worker_response.collect(root, ("proposal",))
            attachments = root / "attachments"
            attachments.mkdir()
            (attachments / "link").symlink_to(root / "other.json")
            for name in ["attachments/../other.json", "attachments/link", "/other.json", "attachments//x"]:
                with self.subTest(path=name):
                    (root / "response.json").write_text(json.dumps(dict(response, attachments=[name])))
                    with self.assertRaises(worker_response.Refusal):
                        worker_response.collect(root, ("proposal",))


class ResponsePreflight(unittest.TestCase):
    """Portable offline checks of the production response and phase validators."""

    def test_cli_diagnostics_and_clean_phases(self):
        import contextlib
        import pathlib
        import tempfile
        import claude_agent
        channel = claude_agent.worker_response
        with tempfile.TemporaryDirectory() as root:
            root = pathlib.Path(root)
            (root / 'attachments').mkdir()
            (root / 'attachments/depth-smoke.log').write_text('smoke passed\n')
            response = {'schema': channel.SCHEMA, 'outcome': 'review',
                        'body': composed.TheComposedJobTraversesReviewAndAcceptance.REPORT,
                        'attachments': ['depth-smoke.log']}
            def check(expected, *words, phase='review'):
                (root / channel.NAME).write_text(json.dumps(response))
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    status = channel.main(['--check', phase, '--root', str(root)])
                self.assertEqual(status, expected, output.getvalue())
                for word in words:
                    self.assertIn(word, output.getvalue())
                print(output.getvalue().strip())
            check(1, 'attachments[0]', 'depth-smoke.log', 'attachments/depth-smoke.log')
            response['attachments'] = ['attachments/depth-smoke.log']
            check(0, 'VALID')
            # Exercise the actual image entrypoint in a separate interpreter.
            import subprocess
            import sys
            result = subprocess.run([sys.executable, channel.__file__, '--check', 'review', '--root', str(root)],
                                    env=dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path)),
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('VALID: review', result.stdout)

            response['attachments'] = ['attachments/missing.log']
            check(1, 'attachments[0]', 'missing.log', 'write it')
            response.update(outcome='reply', body=dict(ANSWER, body={'answer': 'narrower'}), attachments=[])
            check(1, 'body.body', 'dict', 'nonempty text', 'JSON string', phase='reply')
            response['body'] = ANSWER
            check(0, 'VALID', phase='reply')
            check(1, 'unsupported schema or outcome', phase='review')
            # Both fields at their UTF-8 limit, with JSON escapes expanding the envelope.
            response['body'] = dict(ANSWER, body='\x00' * 65536, rationale='é' * 32768)
            check(0, 'VALID', phase='reply')
            response['body']['rationale'] += 'x'
            check(1, 'body.rationale', '65536 UTF-8 bytes', phase='reply')
            for phase, body in [('proposal', {}), ('request', REQUEST),
                                ('review', {'schema': claude_agent.REVIEW_UNCERTAINTY_SCHEMA, 'findings': 'uncertain'}),
                                ('unable', {'category': 'other', 'reason': 'cannot finish', 'step': 'fixture', 'test_ids': []})]:
                response.update(outcome=phase, body=body)
                check(0, 'VALID', phase='proposal' if phase == 'unable' else phase)
            response.update(outcome='proposal', body={'extra': True})
            check(1, 'requires {}', phase='proposal')
            (root / channel.NAME).unlink()
            with self.assertRaisesRegex(channel.Refusal, 'missing'):
                channel.preflight(root, ('proposal',))

    def test_research_and_integration_use_production_body_validators(self):
        import pathlib
        import tempfile
        import claude_agent
        channel = claude_agent.worker_response
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            (root / 'attachments').mkdir()
            report = root / 'attachments/report.txt'
            report.write_text('findings')
            response = {'schema': channel.SCHEMA, 'outcome': 'research', 'body': {},
                        'attachments': ['attachments/report.txt']}
            path = root / channel.NAME
            path.write_text(json.dumps(response))
            channel.preflight(root, ('research',))
            report.write_bytes(b'\xff')
            with self.assertRaisesRegex(channel.Refusal, 'UTF-8'):
                channel.preflight(root, ('research',))
            response.update(outcome='integration', attachments=[], body={
                'schema': 'baton.integration-report/1', 'assignment_digest': 'sha256:' + 'a' * 64,
                'bundle_digest': 'sha256:' + 'b' * 64, 'outcome': 'imported', 'phase': 'verification',
                'paths': ['harness.py'], 'verification': {'argv': ['true'], 'status': 0}, 'code': None})
            path.write_text(json.dumps(response))
            before = path.read_bytes()
            channel.preflight(root, ('integration',))
            self.assertEqual(path.read_bytes(), before)
            response['body']['verification']['status'] = 'zero'
            path.write_text(json.dumps(response))
            with self.assertRaisesRegex(channel.Refusal, 'status'):
                channel.preflight(root, ('integration',))

    def test_delivered_instruction_is_shared_and_phase_specific(self):
        import claude_agent
        channel = claude_agent.worker_response
        for phases in [('proposal',), ('proposal', 'request'), ('review',), ('reply',), ('integration',)]:
            prompt = channel.instruction(*phases)
            self.assertEqual(prompt.count('Before ending the turn'), 1)
            self.assertIn('python3 /opt/baton/worker_response.py --check ' + ' '.join(phases), prompt)
        self.assertIn('mcp__baton__submit', channel.instruction('research'))
        self.assertNotIn('--check', channel.instruction('research'))

    def test_all_phase_contracts_repair_once_and_replay_never_dispatches(self):
        import worker_inbox
        # These standalone phase fixtures have no delivered Job inbox.
        self.enterContext(mock.patch.object(worker_inbox, "available", return_value=False))
        import contextlib
        import pathlib
        import tempfile
        import claude_agent
        import codex_agent
        channel = claude_agent.worker_response
        bodies = {'proposal': {}, 'request': REQUEST, 'reply': ANSWER,
                  'review': composed.TheComposedJobTraversesReviewAndAcceptance.REPORT,
                  'research': {}, 'integration': {
                      'schema': 'baton.integration-report/1', 'assignment_digest': 'sha256:' + 'a' * 64,
                      'bundle_digest': 'sha256:' + 'b' * 64, 'outcome': 'imported', 'phase': 'verification',
                      'paths': ['harness.py'], 'verification': {'argv': ['true'], 'status': 0}, 'code': None}}
        codex_record = (pathlib.Path(__file__).parents[1] / 'manager/fixtures/codex-0.169.0/turn-success.sanitized.jsonl').read_bytes()
        for adapter in (claude_agent.ClaudeAgent, codex_agent.CodexAgent):
            phases = bodies if adapter is claude_agent.ClaudeAgent else ('proposal', 'request', 'review', 'reply')
            for phase in phases:
                for initial in ('missing', 'malformed', 'valid', 'unable'):
                    with self.subTest(provider=adapter.provider_program, phase=phase, initial=initial), tempfile.TemporaryDirectory() as directory, contextlib.ExitStack() as stack:
                        root = pathlib.Path(directory)
                        stack.enter_context(mock.patch.object(channel, 'ROOT', directory))
                        agent = adapter()
                        agent._seen = None
                        for name, value in (('_context_bound', None), ('_provider_selection', None),
                                            ('_bound_activity', None), ('_revalidated_environment', {}),
                                            ('_resolved_bound', {'seconds_bound': 60})):
                            stack.enter_context(mock.patch.object(agent, name, return_value=value))
                        stack.enter_context(mock.patch.object(agent, 'provider_argv', side_effect=lambda prompt: [agent.provider_program, prompt]))
                        calls = []
                        def provider(argv, **options):
                            calls.append((argv, options))
                            response = {'schema': channel.SCHEMA, 'outcome': phase,
                                        'body': bodies[phase], 'attachments': []}
                            if phase == 'research':
                                (root / 'attachments').mkdir(exist_ok=True)
                                (root / 'attachments/report.txt').write_text('findings')
                                response['attachments'] = ['attachments/report.txt']
                            if initial == 'unable':
                                response.update(outcome='unable', body={'category': 'other', 'reason': 'cannot finish', 'step': 'fixture', 'test_ids': []}, attachments=[])
                            path = root / channel.NAME
                            if len(calls) == 1 and initial == 'missing':
                                pass  # progress-only provider turn, no response
                            elif len(calls) == 1 and initial == 'malformed':
                                path.write_text('{')
                            else:
                                path.write_text(json.dumps(response))
                            return 0, codex_record if agent.provider_program == 'codex' else b'', False
                        stack.enter_context(mock.patch.object(agent, '_ran_provider', side_effect=provider))
                        options = dict(prompt=channel.instruction(phase), outcomes=(phase,))
                        result = agent._provider(None, directory, directory, {}, **options)
                        self.assertTrue(result['ok'], result)
                        channel.preflight(directory, (phase,))
                        expected = 1 if initial in ('valid', 'unable') else 2
                        self.assertEqual(len(calls), expected)
                        if expected == 2:
                            self.assertIn('only repair turn', calls[1][0][-1])
                            self.assertEqual(calls[0][1]['cwd'], calls[1][1]['cwd'])
                            self.assertEqual(calls[0][1]['env'], calls[1][1]['env'])
                            self.assertLessEqual(calls[1][1]['seconds'], calls[0][1]['seconds'])
                            (root / channel.NAME).write_text('{')
                            # A new object sees the same persisted attempt latch.
                            other = adapter()
                            with mock.patch.object(other, '_ran_provider') as dispatch:
                                replay = other._provider(None, directory, directory, {}, **options)
                            self.assertFalse(replay['ok'])
                            self.assertIn('expected bounded UTF-8 JSON', replay['why'])
                            dispatch.assert_not_called()


    def test_repair_keeps_original_deadline_and_accounts_its_supervisor(self):
        import contextlib
        import pathlib
        import tempfile
        import claude_agent
        import worker_inbox
        channel = claude_agent.worker_response
        for supervised in (False, True):
            for elapsed in (2, 61):
                with self.subTest(supervised=supervised, elapsed=elapsed), tempfile.TemporaryDirectory() as root, contextlib.ExitStack() as stack:
                    stack.enter_context(mock.patch.object(channel, 'ROOT', root))
                    # 03Q: a fixture never consults the live worker exchange;
                    # an empty bound channel reads as "no phase-start inbox"
                    # on hosts and inside confined worker verification alike.
                    stack.enter_context(worker_inbox.channel(root, root))
                    clock = stack.enter_context(mock.patch.object(claude_agent.time, 'monotonic', return_value=0))
                    agent = claude_agent.ClaudeAgent()
                    agent._seen = None
                    for name, value in (('_context_bound', None), ('_provider_selection', None),
                                        ('_bound_activity', None), ('_revalidated_environment', {}),
                                        ('_resolved_bound', {'seconds_bound': 60})):
                        stack.enter_context(mock.patch.object(agent, name, return_value=value))
                    stack.enter_context(mock.patch.object(claude_agent, '_supervisor_ready'))
                    account = stack.enter_context(mock.patch.object(claude_agent, '_commands_account',
                        return_value={'provider': {'outcome': 'passed'}, 'repair': {'outcome': 'passed'}}))
                    calls = []
                    def provider(argv, **options):
                        calls.append((argv, options))
                        if len(calls) == 1:
                            clock.return_value = elapsed
                        else:
                            pathlib.Path(root, channel.NAME).write_text(json.dumps({
                                'schema': channel.SCHEMA, 'outcome': 'proposal', 'body': {}, 'attachments': []}))
                        return 0, b'', False
                    stack.enter_context(mock.patch.object(agent, '_ran_provider', side_effect=provider))
                    result = agent._provider(None, root, root, {}, prompt=channel.instruction('proposal'), outcomes=('proposal',),
                        supervised={'deadline': 60, 'seconds': 10, 'ledger': root} if supervised else None)
                    if elapsed > 60:
                        self.assertFalse(result['ok'])
                        self.assertEqual(len(calls), 1)
                    else:
                        self.assertTrue(result['ok'])
                        self.assertEqual(len(calls), 2)
                        self.assertLess(calls[1][1]['seconds'], calls[0][1]['seconds'])
                        if supervised:
                            argv = calls[1][0]
                            self.assertEqual(argv[argv.index('--label') + 1], 'repair')
                            self.assertEqual(argv[argv.index('--deadline') + 1], calls[0][0][calls[0][0].index('--deadline') + 1])
                            self.assertEqual(account.call_count, 2)



class ResponsePreflightDuringTurn(HandoffJobCase):
    """Deterministic providers; real worker exchange, custody and settlement."""

    def write_provider_response(self, cwd, edits):
        super().write_provider_response(cwd, edits)
        import pathlib
        import claude_agent
        channel = claude_agent.worker_response
        path = pathlib.Path(channel.ROOT, channel.NAME)
        response = json.loads(path.read_text())
        if response['outcome'] != getattr(self, 'checking_phase', None):
            return
        self.checked_calls += 1
        mode = getattr(self, 'repair_mode', None)
        if mode is not None:
            self.repair_candidates.append(cwd)
            if self.checked_calls == 1:
                if mode.startswith('missing'):
                    path.unlink()  # 00W: a progress message, no final response.
                else:
                    response['body'] = {'invalid': True}
                    path.write_text(json.dumps(response))
            elif mode.endswith('failed'):
                response['attachments'] = ['missing.log']
                path.write_text(json.dumps(response))
            return
        phase = self.checking_phase
        if phase == 'review':
            attachment = pathlib.Path(channel.ROOT, 'attachments/depth-smoke.log')
            attachment.parent.mkdir(exist_ok=True)
            attachment.write_text('deterministic depth smoke evidence\n')
            response['attachments'] = ['depth-smoke.log']
            expected = 'attachments\\[0\\].*depth-smoke.log.*attachments/depth-smoke.log'
        else:
            response['body']['body'] = {'answer': ANSWER['body']}
            expected = 'body.body.*dict.*nonempty text.*JSON string'
        path.write_text(json.dumps(response))
        with self.assertRaisesRegex(channel.Refusal, expected):
            channel.preflight(channel.ROOT, (phase,))
        if phase == 'review':
            response['attachments'] = ['attachments/depth-smoke.log']
        else:
            response['body']['body'] = ANSWER['body']
        path.write_text(json.dumps(response))
        channel.preflight(channel.ROOT, (phase,))
        if getattr(self, 'invalidate_after_check', False):
            response['attachments'] = ['depth-smoke.log']
            path.write_text(json.dumps(response))

    def test_reply_corrected_in_one_provider_attempt_settles_one_answer(self):
        self.checking_phase, self.checked_calls = 'reply', 0
        held = self.answered(self.yielded())
        self.resumed(held)
        self.assertEqual(self.checked_calls, 1)
        self.assertEqual(len(self.attempts_of(held, 'review')), 1)
        request, reply = self.messages()
        self.assertEqual(reply['body']['body'], ANSWER['body'])
        self.assertEqual(reply['reply_to'], request['message_id'])
        self.assertEqual(self.operations(held.job, native_handoffs.CONTINUE_KIND), 1)
        self.assertIn('--check reply', self.prompts[-1])

    def review_turn(self):
        held = self.started()
        self.assertEqual(self.turn(held.control, 'implementation', held.attempt_id, held.roots,
                                   edits={'harness.py': "print('finished')\n"}), 0)
        self.drive(held.job, held.composed, 'implementation', 'completed', ticks=12)
        self.drive(held.job, held.composed, 'review', 'waiting')
        attempt = self.only_attempt(held.composed, 'review')
        report = composed.TheComposedJobTraversesReviewAndAcceptance.REPORT
        self.assertEqual(self.turn(held.control, 'review', attempt,
                                   self.mounted(held.composed, 'review', attempt),
                                   edits={'review-report.json': json.dumps(report)}), 0)
        return held

    def test_attachment_corrected_in_one_provider_attempt_settles_one_verdict(self):
        self.checking_phase, self.checked_calls = 'review', 0
        held = self.review_turn()
        self.drive(held.job, held.composed, 'integration', 'claimed', ticks=12)
        self.assertEqual(self.checked_calls, 1)
        self.assertEqual(len(self.attempts_of(held, 'review')), 1)
        deployment = self.deployment_of(held)
        self.assertIsNotNone(review_cycles.integration_checkpoint(deployment.control, self.line(held)['line_id']))
        self.assertEqual(deployment.control._connection.execute('SELECT count(*) FROM checkpoint_verdicts').fetchone()[0], 1)
        self.assertIn('--check review', self.prompts[-1])

    def test_final_invalid_bytes_are_rejected_despite_successful_preflight(self):
        self.checking_phase, self.checked_calls = 'review', 0
        self.invalidate_after_check = True
        held = self.review_turn()
        for _ in range(12):
            from baton_v12.job_manager import sweep
            sweep(held.job, held.composed, now=fixtures.NOW)
        self.assertEqual(self.checked_calls, 2)
        self.assertEqual(len(self.attempts_of(held, 'review')), 1)
        deployment = self.deployment_of(held)
        self.assertIsNone(review_cycles.integration_checkpoint(deployment.control, self.line(held)['line_id']))
        self.assertEqual(deployment.control._connection.execute('SELECT count(*) FROM checkpoint_verdicts').fetchone()[0], 0)

    def test_00w_missing_review_response_gets_one_repair_and_one_verdict(self):
        self.checking_phase, self.checked_calls = 'review', 0
        self.repair_mode, self.repair_candidates = 'missing-success', []
        held = self.review_turn()
        self.drive(held.job, held.composed, 'integration', 'claimed', ticks=12)
        self.assertEqual(self.checked_calls, 2)
        self.assertEqual(len(set(self.repair_candidates)), 1)
        self.assertIn('response file is missing', self.prompts[-1])
        self.assertIn('only repair turn', self.prompts[-1])
        self.assertEqual(len(self.attempts_of(held, 'review')), 1)
        deployment = self.deployment_of(held)
        self.assertEqual(deployment.control._connection.execute('SELECT count(*) FROM checkpoint_verdicts').fetchone()[0], 1)

    def test_00w_failed_repair_retains_final_error_without_another_turn(self):
        self.checking_phase, self.checked_calls = 'review', 0
        self.repair_mode, self.repair_candidates = 'missing-failed', []
        held = self.review_turn()
        for _ in range(24):
            from baton_v12.job_manager import sweep
            sweep(held.job, held.composed, now=fixtures.NOW)
        self.assertEqual(self.checked_calls, 2)
        self.assertEqual(len(set(self.repair_candidates)), 1)
        self.assertEqual(len(self.attempts_of(held, 'review')), 1)
        deployment = self.deployment_of(held)
        self.assertEqual(deployment.control._connection.execute('SELECT count(*) FROM checkpoint_verdicts').fetchone()[0], 0)
        # Retained worker recap contains the final error, not the initial
        # missing-response error. The monitor consumes this same detail.
        attempt = self.only_attempt(held.composed, 'review')
        roots = self.mounted(held.composed, 'review', attempt)
        import pathlib
        reports = list(pathlib.Path(roots['workspace']).rglob('*.json'))
        retained = '\n'.join(path.read_text() for path in reports)
        self.assertIn('missing.log', retained)

    def test_invalid_reply_is_repaired_on_the_same_attempt(self):
        self.checking_phase, self.checked_calls = 'reply', 0
        self.repair_mode, self.repair_candidates = 'invalid-success', []
        held = self.answered(self.yielded())
        self.resumed(held)
        self.assertEqual(self.checked_calls, 2)
        self.assertEqual(len(set(self.repair_candidates)), 1)
        self.assertEqual(len(self.attempts_of(held, 'review')), 1)
        self.assertIn('only repair turn', self.prompts[-1])

    def test_implementation_repair_keeps_the_same_candidate(self):
        self.checking_phase, self.checked_calls = 'proposal', 0
        self.repair_mode, self.repair_candidates = 'missing-success', []
        held = self.started()
        self.assertEqual(self.turn(held.control, 'implementation', held.attempt_id, held.roots,
                                   edits={'harness.py': "print('retained candidate')\n"}), 0)
        self.drive(held.job, held.composed, 'review', 'waiting', ticks=12)
        self.assertEqual(self.checked_calls, 2)
        self.assertEqual(len(set(self.repair_candidates)), 1)
        self.assertEqual(len(self.attempts_of(held, 'implementation')), 1)

    def test_request_repair_yields_one_request(self):
        self.checking_phase, self.checked_calls = 'request', 0
        self.repair_mode, self.repair_candidates = 'invalid-success', []
        held = self.yielded()
        self.assertEqual(self.checked_calls, 2)
        self.assertEqual(len(set(self.repair_candidates)), 1)
        self.assertEqual(len(self.messages()), 1)
        self.assertEqual(len(self.attempts_of(held, 'implementation')), 1)


class PreManifestFaultSettlement(HandoffJobCase):
    """Provider/engine simulation; actual worker, settlement, stores and detail."""

    def test_manager_delivers_only_this_attempts_slot_names(self):
        from pathlib import Path
        self.config.update(credential_slots=['api'], credential_profile={
            'api': {'provider': 'fixture', 'reference': 'test-key'}})
        held = self.started()
        path = Path(self.config['launch_home'], held.attempt_id, 'command', '.fault-slots.json')
        self.assertEqual(json.loads(path.read_bytes()), {'attempt_id': held.attempt_id, 'slots': ['api']})

    def check_fault(self, failure, code):
        import baton_worker
        from pathlib import Path
        held = self.started()
        with mock.patch.object(baton_worker, 'publish_completion', side_effect=failure) as publish:
            self.assertEqual(self.turn(held.control, 'implementation', held.attempt_id, held.roots,
                                       edits={'harness.py': "print('finished')\n"}), 1)
        publish.assert_called_once()
        response = Path(self.config['launch_home'], 'responses', held.attempt_id, 'response.json')
        self.assertEqual(json.loads(response.read_text())['outcome'], 'proposal')
        self.check_settlement(held, code, failure.args[0] if code == 'output' else 'publication failed token=[redacted]')

    def provider_fault(self, *, commit):
        import subprocess
        from contextlib import redirect_stderr
        from pathlib import Path

        held = self.started()
        write = self.write_provider_response
        def respond(cwd, edits):
            write(cwd, edits)
            if commit:
                subprocess.run(['git', 'checkout', '--orphan', 'rewritten'], cwd=cwd, env=self.environment(), check=True)
                subprocess.run(['git', 'add', 'harness.py'], cwd=cwd, env=self.environment(), check=True)
                subprocess.run(['git', '-c', 'user.name=simulated provider', '-c', 'user.email=provider@example.invalid',
                                'commit', '-qm', 'provider edit'], cwd=cwd, env=self.environment(), check=True)

        if commit:
            edits = {'harness.py': "print('provider edit')\n"}
            reason, raw_message = 'entry-not-ancestor', "the private line's HEAD does not descend from the admitted entry"
        else:
            # A valid request envelope cites a file that does not exist. The
            # adapter must refuse when binding the response to actual evidence.
            request = dict(REQUEST, evidence=[{'reference': 'absent-private-value', 'note': 'missing'}])
            edits = {'handoff/request.json': json.dumps(request)}
            reason, raw_message = 'invalid-provider-response', 'absent-private-value'

        import baton_worker
        from baton_v12 import attempt_log_format
        log_room = Path(self.root, 'fault-log')
        log_room.mkdir()
        with mock.patch.object(self, 'write_provider_response', respond), redirect_stderr(io.StringIO()) as capture, \
                mock.patch.object(baton_worker, '_log_format', return_value=attempt_log_format), baton_worker._WorkerCapture(log_room):
            self.assertEqual(self.turn(held.control, 'implementation', held.attempt_id, held.roots, edits=edits), 1)
        self.assertEqual((log_room / 'worker.stderr.log').read_text(), capture.getvalue())
        self.assertIn('Traceback (most recent call last)', capture.getvalue())
        self.assertIn('TaskRefusal:', capture.getvalue())
        self.assertIn(raw_message, capture.getvalue())
        self.assertTrue(Path(self.config['launch_home'], 'responses', held.attempt_id, 'response.json').is_file())
        full_message = capture.getvalue().split('TaskRefusal: ')[-1].splitlines()[0]
        self.check_settlement(held, 'agent', reason, raw_message=full_message)

    def test_agent_commits_are_never_reported_as_a_range(self):
        """06R/06O (DESIGN FILE-3/FILE-6): an agent that commits in its
        workspace declares no entry, provider or head; its `.git` is opaque
        evidence. Diagnostics and the viewer report no worker-claimed range.
        (Replaces `test_request_with_agent_commit_reaches_owner_with_range`.)"""
        import subprocess
        from baton_v12.job_manager import status
        from tools import attempt_diagnostics, job_viewer
        write = self.write_provider_response
        def committing(cwd, edits):
            write(cwd, edits)
            def git(*args):
                return subprocess.check_output(["git", "-C", cwd, *args], env=self.environment(), text=True).strip()
            git("add", "harness.py")
            git("-c", "user.name=Agent", "-c", "user.email=agent@example.invalid",
                "commit", "-qm", "partial checkpoint")
        with mock.patch.object(self, "write_provider_response", committing):
            held = self.yielded()
        observed = status(held.job, held.composed, observed_at=fixtures.NOW)
        stage = next(s for s in observed["jobs"][0]["stages"] if s["kind"] == "implementation")
        self.assertNotIn("git_range", stage["attempt_diagnostics"]["worker_declaration"])
        report = attempt_diagnostics.report(json.dumps(observed).encode())
        self.assertEqual([row["git_range"] for row in report["rows"] if "git_range" in row], [])
        snapshot = job_viewer.read_snapshot(json.dumps(observed).encode(), received_at=0)
        self.assertNotIn("Agent commits", "\n".join(job_viewer.render_detail(snapshot, "job-a", now=0)))

    def test_rewritten_history_refusal_survives_cleanup(self):
        self.provider_fault(commit=True)

    def test_invalid_provider_response_refusal_survives_cleanup(self):
        self.provider_fault(commit=False)

    def check_settlement(self, held, code, expected, raw_message=None):
        from pathlib import Path
        from baton_v12.job_manager import status, sweep
        from baton_v12.worker_manager import failure_cause, frozen_output_of
        from tools import attempt_diagnostics, job_viewer, job_tui
        self.assertFalse(Path(held.roots['workspace'], 'output.json').exists())
        self.engine.stopped = True
        self.drive(held.job, held.composed, 'implementation', 'exceptional')
        before = status(held.job, held.composed, observed_at=fixtures.NOW)
        stage = before['jobs'][0]['stages'][0]
        self.assertEqual(stage['exchange']['terminal']['fault_code'], code)
        detail = stage['exchange']['fault_detail']
        self.assertIsNone(stage['exchange']['terminal']['manifest_digest'])
        self.assertIsNone(stage['exchange']['terminal']['disposition'])
        if raw_message:
            self.assertEqual(detail['exception_type'], 'TaskRefusal')
            self.assertEqual(detail['reason_code'], expected)
            self.assertEqual(detail["detail"], raw_message)
            self.assertNotIn("Traceback (most recent call last)", json.dumps(before))
        else:
            self.assertEqual(detail['detail'], expected)
        real_engine = type(self.engine).__call__
        def inventory(engine, argv, **kwargs):
            if argv[1] == 'ps' and any(str(word).startswith('name=') for word in argv):
                return engine.answer(stdout='')  # no helper containers
            if argv[1] == 'ps' and argv[-1] == '{{.ID}}':
                return engine.answer(stdout=(engine.runtime_id + '\n') if engine.runtime_id else '')
            return real_engine(engine, argv, **kwargs)
        self.enterContext(mock.patch.object(type(self.engine), '__call__', inventory))
        # The normal composed settlement invokes the same terminal retention
        # hook before destroying the exact runtime and its exchange.
        settled = held.composed.settle_ended_attempt(stage=stage, retire_stopped=True)
        self.assertIsNotNone(settled)
        for _ in range(3):
            sweep(held.job, held.composed, now=fixtures.NOW)
        document = status(held.job, held.composed, observed_at=fixtures.NOW)
        stage = document['jobs'][0]['stages'][0]
        self.assertEqual(stage['runtime']['execution_runtime'], 'destroyed')
        self.assertIsNone(frozen_output_of(held.control, held.attempt_id))
        self.assertEqual(failure_cause.worker_fault_of(held.control, held.attempt_id), detail)
        self.assertEqual(stage['attempt_diagnostics']['worker_fault'], detail)
        if raw_message:
            self.assertNotIn("Traceback (most recent call last)", json.dumps(document))
            self.assertNotIn("Traceback (most recent call last)", json.dumps(attempt_diagnostics.report(json.dumps(document).encode())))
        row = attempt_diagnostics.report(json.dumps(document).encode())['rows'][0]
        self.assertEqual(row['worker_fault'], {name: detail[name] for name in row['worker_fault']})
        snapshot = job_viewer.read_snapshot(json.dumps(document).encode(), received_at=0)
        rendered = '\n'.join(job_viewer.render_detail(snapshot, 'job-a', now=0))
        self.assertIn('Recorded worker fault at work:', rendered)
        self.assertIn(expected, ' '.join(rendered.split()))
        if raw_message:
            self.assertIn('Baton refusal: TaskRefusal', ' '.join(rendered.split()))
            self.assertIn(raw_message, ' '.join(rendered.split()))
            self.assertNotIn("Traceback (most recent call last)", rendered)
        # 094: a recorded worker fault is a phase diagnostic, shown with `d` exactly as before.
        state = job_tui.State(screen=job_tui.DETAIL, job_id='job-a', stage_id=stage['stage_id'], diagnostics=True)
        rendered = '\n'.join(job_tui.frame(state, snapshot, 0, 0, 220, 80).lines)
        self.assertIn('Recorded worker fault at work:', rendered)
        self.assertIn(expected, ' '.join(rendered.split()))
        if raw_message:
            self.assertIn('Baton refusal: TaskRefusal', ' '.join(rendered.split()))
            self.assertIn(raw_message, ' '.join(rendered.split()))
            self.assertNotIn("Traceback (most recent call last)", rendered)
        return document

    def test_unexpected_after_provider_return_survives_settlement_and_detail(self):
        self.check_fault(RuntimeError('publication failed token=private-value'), 'agent')

    def test_typed_after_provider_return_survives_settlement_and_detail(self):
        import baton_worker
        self.check_fault(baton_worker.WorkerFault('output', 'publication failed for the report file'), 'output')



class ARecomposedServingConcludesADeferredReply(HandoffJobCase):
    """D-ah, observed live on Jobs 00N and 013: a reply review whose first
    `conclude` deferred AFTER intake sealed its output, re-entered after the
    serving loop recomposed its operations in the same process (the
    adopted-created-Job path in `tools/job_manager._serve`), was refused every
    tick by its OWN outstanding `runtime.start` workspace token:

        adopting this attempt's workspace roots is refused: ... held by token
        generation 1 ... which has not been returned

    The sealed output makes the ending re-entry skip `admit_preparation`, so
    it cannot present this attempt's preparation capability, and the fresh
    composition's empty mount cache made it ADOPT the roots again. The
    transient fault is SIMULATED at the reviewer's reply seam with the
    `unavailable` category the response ending deliberately lets escape for
    retry; everything else is the real composed serving path.
    """

    def deferrals(self, job):
        return [tuple(one) for one in job._connection.execute(
            "SELECT act, category, code, message FROM deferrals")]

    def recomposed(self, held):
        """What `_serve` does on an adopted created Job: release the
        operations and compose them again over the SAME open stores. The new
        compositions' mount caches are empty."""
        previous = held.composed
        previous.close()
        serving = stage_execution.operations_from(
            self.composed_document(line_declared_base=self.base), held.job,
            held.control, engine_run=self.engine,
            credential_provider=lambda *_: self.secret,
            clock=lambda: fixtures.NOW, checkout=self.checkout)
        self.addCleanup(serving.close)
        self._composed = serving
        held.composed = serving
        return held

    def deferred_reply(self):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import sweep as tick

        held = self.answered(self.yielded())
        with mock.patch.object(
                native_handoffs.HandoffPort, "answer",
                side_effect=ContractRefusal(
                    "unavailable", "transport",
                    "simulated: the Authority did not answer")):
            tick(held.job, held.composed, now=fixtures.NOW)
        return held

    def test_without_the_proof_the_reentry_is_refused_by_its_own_token(self):
        """The live defect as it was, reproduced by disabling ONLY the
        journal proof (`workspaces._quiesced_generation`): the re-entry is
        refused every tick by its own outstanding generation."""
        from baton_v12.job_manager import sweep as tick
        from baton_v12.worker_manager import workspaces

        held = self.recomposed(self.deferred_reply())
        with mock.patch.object(workspaces, "_quiesced_generation",
                               lambda *_: False):
            for _ in range(3):
                tick(held.job, held.composed, now=fixtures.NOW)
        self.assertEqual(self.states(held.job, held.composed)["review"],
                         "answering")
        refused = [one for one in self.deferrals(held.job)
                   if "has not been returned" in one[3]]
        self.assertEqual(len(refused), 1, self.deferrals(held.job))
        self.assertEqual(refused[0][:3], ("conclude", "refused",
                                          "precondition"))
        self.assertIn(held.review[:32], refused[0][3])

    def test_the_reply_concludes_after_an_in_process_recomposition(self):
        held = self.deferred_reply()
        # THE FIRST CONCLUDE GOT AS FAR AS THE SEAL AND DEFERRED THERE.
        self.assertEqual(self.states(held.job, held.composed)["review"],
                         "answering")
        self.assertEqual(held.control._connection.execute(
            "SELECT output FROM attempts WHERE runtime_attempt_id = ?",
            (held.review,)).fetchone()[0], "sealed")
        self.assertEqual([one[:2] for one in self.deferrals(held.job)],
                         [("conclude", "unavailable")])
        self.recomposed(held)
        self.resumed(held)
        refused = [one for one in self.deferrals(held.job)
                   if "has not been returned" in one[3]]
        self.assertEqual(refused, [])
        request, reply = self.messages()
        self.assertEqual(reply["reply_to"], request["message_id"])
        self.assertEqual(self.operations(held.job,
                                         native_handoffs.CONTINUE_KIND), 1)

    def restarted(self, held):
        """A TRUE restart: the first process's operations and store handles
        close, and NEW handles open the same stores. The clock does not
        move, so the dead execution's token is outstanding and NOT overdue --
        the expiry reclaim has nothing to do."""
        from baton_v12.job_manager import JobStore
        from baton_v12.worker_manager import ControlStore

        from .test_single_worker import AUTHORITY_UUID

        held.composed.close()
        job = JobStore.open(self.job_path, authority_uuid=AUTHORITY_UUID,
                            incarnation="restarted", clock=lambda: fixtures.NOW)
        control = ControlStore.open(self.control_path,
                                    incarnation="restarted",
                                    clock=lambda: fixtures.NOW)
        self.addCleanup(job.close)
        self.addCleanup(control.close)
        self.assertIsNot(control, held.control)
        serving = stage_execution.operations_from(
            self.composed_document(line_declared_base=self.base), job,
            control, engine_run=self.engine,
            credential_provider=lambda *_: self.secret,
            clock=lambda: fixtures.NOW, checkout=self.checkout)
        self.addCleanup(serving.close)
        self._composed = serving
        held.job, held.control, held.composed = job, control, serving
        return held

    def start_token(self, held):
        from baton_v12.worker_manager import attempts, tokens

        row = dict(attempts._attempt_row(held.control, held.review))
        domain = tokens.domain_of("workspace", tokens.workspace_identity(row))
        return domain, tokens.outstanding(held.control, domain)

    def test_a_true_restart_concludes_the_deferred_reply(self):
        held = self.restarted(self.deferred_reply())
        _domain, outstanding = self.start_token(held)
        self.assertEqual(len(outstanding), 1)
        self.resumed(held)
        refused = [one for one in self.deferrals(held.job)
                   if "has not been returned" in one[3]]
        self.assertEqual(refused, [])
        _domain, outstanding = self.start_token(held)
        self.assertEqual(outstanding, [])
        request, reply = self.messages()
        self.assertEqual(reply["reply_to"], request["message_id"])
        self.assertEqual(self.operations(held.job,
                                         native_handoffs.CONTINUE_KIND), 1)

    def refusal_with(self, held, attempt=None, token=None):
        """The adoption's own guard, asked over the real stuck stores with
        ONE committed fact simulated differently."""
        from baton_v12.worker_manager import attempts, tokens, workspaces

        real_attempt, real_outstanding = (attempts._require_attempt,
                                          tokens.outstanding)
        with mock.patch.object(
                attempts, "_require_attempt",
                lambda store, one: dict(real_attempt(store, one),
                                        **(attempt or {}))), \
                mock.patch.object(
                    tokens, "outstanding",
                    lambda store, domain: [dict(one, **(token or {}))
                                           for one in real_outstanding(
                                               store, domain)]):
            return workspaces._task_token_refusal(
                held.control, held.review, "probe", quiesced=True)

    def test_the_proof_admits_only_the_sealed_quiescent_own_generation(self):
        held = self.restarted(self.deferred_reply())
        self.assertIsNone(self.refusal_with(held))
        # (b) A RUNTIME NOT POSITIVELY QUIESCENT still owns its roots.
        for state in ("running", "uncertain"):
            with self.subTest(execution_runtime=state):
                refusal = self.refusal_with(
                    held, attempt={"execution_runtime": state})
                self.assertIn("has not been returned", str(refusal))
        # (c) ANOTHER ATTEMPT'S GENERATION is never this attempt's to pass.
        refusal = self.refusal_with(held, token={"attempt": "attempt-other"})
        self.assertIn("has not been returned", str(refusal))
        # AND THE OTHER FACTS THE PROOF NAMES.
        for change in ({"output": "frozen"}, {"runtime_id": "runtime-other"}):
            with self.subTest(change=change):
                self.assertIn("has not been returned",
                              str(self.refusal_with(held, attempt=change)))



class ACancelledHeldAnswerEndingRetiresItsRuntime(AHeldAnswerEndingIsRecordedShownAndStaysDecision):
    """02S round 3: the RESPONSE ending (`end_response_from_result`) of a
    review that answered a question holds because the Authority refuses the
    reply. After the owner's cancel-job the cancellation orders the stop, the
    held response ending retires the runtime (`review_driver._cancel_retiring`),
    the reservation is released, the hold is superseded rather than retried,
    and its reason stays as history; the stage reads `cancelled`."""

    test_the_hold_is_recorded_survives_restart_and_settlement_and_stays_decision = None

    def test_cancel_job_retires_a_held_response_ending(self):
        from baton_v12.job_manager import cancellation, ending, scheduler
        from baton_v12.job_manager import sweep as tick
        from baton_v12.worker_manager import attempts

        self.enterContext(self.refused())
        held = self.answered(self.yielded())
        real_engine = type(self.engine).__call__

        def filtered(engine, argv, **kwargs):
            if argv[1] == "ps" and any(str(word).startswith("name=") for word in argv):
                return engine.answer(stdout="")
            return real_engine(engine, argv, **kwargs)
        self.enterContext(mock.patch.object(type(self.engine), "__call__", filtered))
        for _ in range(3):
            tick(held.job, held.composed, now=fixtures.NOW)
        [row] = self.held_rows(held.job)
        self.assertEqual((row["attempt_id"], row["category"]), (held.review, "held"))
        intent = ending.ending_of(held.job, "job-a/review", row["episode"])["intent"]
        cancellation.request(held.job, job_id="job-a", reason="cancel a held answer")

        def report():
            return cancellation.report(held.job, "job-a", now=fixtures.NOW, observed_of=lambda entry:
                cancellation.observed_from(held.control, entry["attempt"]["attempt_id"]))

        def settled():
            shown = report()
            self.assertEqual(shown["shutdown"], "complete", shown)
            target = next(one for one in shown["targets"] if one["stage_id"] == "job-a/review")
            self.assertEqual((target["state"], target["runtime"]), ("ceased", "destroyed"))
            self.assertIn(target["cleanup"], ("retained", "complete"))
            self.assertEqual(scheduler.allocation_of(held.job, held.review)["allocation_state"], "released")
            self.assertEqual(attempts.attempt_runtime_of(held.control, held.review)["execution_runtime"], "destroyed")
            self.assertEqual(self.held_rows(held.job), [row])
            recorded = ending.ending_of(held.job, "job-a/review", row["episode"])
            self.assertEqual(recorded["intent"], intent)
            self.assertIsNone(recorded["settlement"])
            self.assertNotIn(("job-a/review", row["episode"]),
                             [(one["stage_id"], one["episode"]) for one in ending.pending_endings(held.job)])
            stage, _ = self.view(held)
            self.assertEqual(stage["state"], "cancelled")
            self.assertEqual(self.operations(held.job, native_handoffs.ANSWER_KIND), 0)
            return shown
        for _ in range(4):
            tick(held.job, held.composed, now=fixtures.NOW)
        before = settled()
        for _ in range(2):
            spoken = tick(held.job, held.composed, now=fixtures.NOW)["spoken"]
            self.assertNotIn(held.review, [one.get("attempt_id") for one in spoken])
        self.reconnected(held)
        for _ in range(2):
            spoken = tick(held.job, held.composed, now=fixtures.NOW)["spoken"]
            self.assertNotIn(held.review, [one.get("attempt_id") for one in spoken])
        self.assertEqual(settled(), before)
