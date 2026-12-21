"""Retained timeout proposal cancellation over disposable stores and synthetic runtime I/O."""
from contextlib import contextmanager
import copy
import json
import os
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from baton_v12.job_manager import sweep
from baton_v12.worker_manager import model_attribution
from tests.job_manager import fixtures
from tests.tools import test_provider_selection as providers


class RetainedProposalCancellation(unittest.TestCase):
    def test_field_timeout_cancellation_and_restart(self):
        case = providers.CodexToClaude()
        self.addCleanup(case.doCleanups)
        case.setUp()
        scenario(case)

    def test_shallow_timeout_proposal_cancellation_and_restart(self):
        case = providers.CodexToClaude()
        self.addCleanup(case.doCleanups)
        vcs = case.vcs
        def with_parent(*args):
            answer = vcs(*args)
            if args[0] == 'commit':
                vcs('commit', '--allow-empty', '--quiet', '-m', 'Declared base above historical root')
            return answer
        with mock.patch.object(case, 'vcs', side_effect=with_parent):
            case.setUp()
        scenario(case, shallow=True)

    def test_safety_refusals_preserve_ownership_until_remedy(self):
        case = providers.CodexToClaude()
        self.addCleanup(case.doCleanups)
        case.setUp()
        scenario(case, safety=True)



class HeldUnableWriterOwnership(unittest.TestCase):
    """Work 03U round 3: a writer is left to the held-unable cancellation ONLY
    when that owner's precondition holds (`cancellation.held_unable_selected`)."""

    def test_a_fence_selected_held_unable_writer_is_left_to_retire_held_unable(self):
        # (a) The shared scenario runs the serving tick (with 03U's retirement)
        # after cancellation and asserts the writer stays `active` until
        # `retire_held_unable` -> `retire_settled_unable_writer` revokes it.
        case = providers.CodexToClaude()
        self.addCleanup(case.doCleanups)
        case.setUp()
        scenario(case, owner_settled=True)

    def test_an_unable_writer_the_fence_did_not_select_is_retired_by_the_tick(self):
        """(b) The same ceased, owner-settled unable attempt, but the fence does
        not select it (SIMULATED: `cancellation.selected_attempt` answers False,
        the shape of 023's superseded attempt 2). No existing owner will retire
        it, so the tick does, and the barrier's custody hold clears."""
        from baton_v12.job_manager import admission_drain, cancellation
        from baton_v12.worker_manager import review_cycles

        class Done(Exception):
            pass
        seen = {}

        def unselected(case, job, control, composed):
            attempts = [row[0] for row in control._connection.execute("SELECT runtime_attempt_id FROM line_writers WHERE state='active'")]
            self.assertEqual(len(attempts), 1)
            with mock.patch.object(cancellation, 'selected_attempt', return_value=False):
                report = admission_drain.retire_ceased_writers(job, composed, control)
            seen['report'] = report
            writer = control._connection.execute("SELECT state, revocation_reason FROM line_writers WHERE runtime_attempt_id=?", (attempts[0],)).fetchone()
            seen['writer'] = (writer['state'], writer['revocation_reason'])
            seen['active'] = control._connection.execute("SELECT COUNT(*) FROM line_writers WHERE state='active'").fetchone()[0]
            raise Done()

        case = providers.CodexToClaude()
        self.addCleanup(case.doCleanups)
        case.setUp()
        with self.assertRaises(Done):
            scenario(case, owner_settled=True, after_settlement=unselected)
        self.assertEqual(seen['report']['refused'], [])
        self.assertEqual(len(seen['report']['retired']), 1)
        self.assertEqual(seen['writer'], ('revoked', 'released'))
        self.assertEqual(seen['active'], 0)


class ProviderTimeoutConclusion(unittest.TestCase):
    """Work 03V, the live shape of Run 252c022a: the provider turn is CUT at its
    7200 s bound (deterministic fake provider), the ending holds on attribution,
    and the runtime is then reclaimed. Real owners otherwise."""

    def timed_out(self):
        case = providers.CodexToClaude()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case, scenario(case, after_destroyed=lambda case, job, control, composed, attempt: (job, control, composed, attempt))

    def test_a_timed_out_turn_is_a_provider_failure_offering_its_retry(self):
        from baton_v12.job_manager import status
        from baton_v12.worker_manager import attempts, model_attribution, review_cycles
        from tools import job_observation
        case, (job, control, composed, attempt) = self.timed_out()
        self.assertEqual(model_attribution.provider_failure(control, attempt),
                         {"kind": "timeout", "detail": "provider timed out at 7200s"})
        writer = case.worker_of(composed, "implementation").stage._prepared[attempt]["writer_id"]
        for _ in range(3):
            report = sweep(job, composed, now=fixtures.NOW)
            # The resumed-ending refusals of the live loop are gone.
            self.assertNotIn("still holds writer", str(report))
            self.assertNotIn("no committed ordinary cleanup", str(report))
        # Nothing pre-empted the owner: the writer still holds the line at its
        # checkpoint and the workspace is kept for the retry's custody.
        self.assertEqual(review_cycles.writer_of(control, writer)["state"], "active")
        self.assertEqual(attempts.attempt_runtime_of(control, attempt)["cleanup"], "pending")
        document = status(job, composed, observed_at=fixtures.NOW)
        view = document["jobs"][0]
        actions = job_observation.decision_actions(view, job_observation.job_view(document, view)["phases"])
        retry = [one for one in actions if one["command"].startswith("run start-phase")]
        self.assertEqual(len(retry), 1, actions)
        self.assertIn("timeout", retry[0]["reason"])
        # And no attribution acceptance is offered for a provider failure.
        self.assertEqual(model_attribution.hold_refusal(control, attempt),
                         "provider failure: timeout is not acceptable work; retry the phase")

    def test_a_held_ending_with_a_committed_cleanup_still_takes_the_resume_proofs(self):
        """Negative: the repeated hold is answered only while the ending never
        got past it; a committed cleanup sends the call to the resume."""
        from baton_v12.job_manager import review_driver
        case, (job, control, composed, attempt) = self.timed_out()
        from baton_v12.contracts import ContractRefusal
        from baton_v12.worker_manager import intake, tokens
        worker = case.worker_of(composed, "implementation")
        held = worker.stage._prepared[attempt]
        policy = case.config["retention_policy_digest"]
        self.assertIsNotNone(policy)
        self.assertIsNotNone(review_driver._held_before_ending(control, attempt, writer_id=held["writer_id"], retention_policy_digest=policy))
        # The real cleanup owner refuses a committed cleanup while this
        # assignment is live ("still authorized to execute"), so that state is
        # only reachable after the ending; its reader is simulated here.
        with self.assertRaisesRegex(ContractRefusal, "still the live assignment"):
            intake.authorize_cleanup(control, worker.port, worker._adapter(held["boundary"]["roots"], None, None, None, stage={"job_id": "job-a", "stage_id": "job-a/implementation", "kind": "implementation"}, attempt_id=attempt),
                                     attempt_id=attempt, retention_policy_digest=policy, govern=tokens.workspace_governance())
        with mock.patch.object(review_driver, "cleanup_of", return_value={"cleanup": "retained"}):
            self.assertIsNone(review_driver._held_before_ending(control, attempt, writer_id=held["writer_id"], retention_policy_digest=policy))


def scenario(self, *, safety=False, shallow=False, owner_settled=False, interrupted_settlement=False, after_settlement=None, after_destroyed=None):
    from baton_v12.job_manager import cancellation, ending, scheduler, status, JobStore
    from baton_v12.worker_manager import frozen_output_of, intake, review_cycles, attempts, tokens, ControlStore
    from tools import stage_execution

    # Pin the field provider deadline in the admitted Job, then assert the
    # actual invocation receives it; a TimeoutExpired label alone is not proof.
    self.submission["schema"] = "baton.v12.job-submission/2"
    self.submission["jobs"][0]["execution_limits"] = {"provider_turn_seconds": 7200}
    # A second Job is deliberately dependency-blocked throughout this scenario.
    from baton_v12.job_manager import submission
    self.submission["jobs"].append(fixtures.job("job-b", stages=[fixtures.stage(work_id=fixtures.WORK_C,
        depends_on=[{"job_id": "job-a", "kind": "integration"}])]))
    held = providers.SelectedCase.reviewed(self, "changes-requested")
    job, control, composed = held.job, held.control, held.composed
    self.drive(job, composed, "implementation", "waiting", ticks=12)
    attempt, = [a for a in self.worker_of(composed, "implementation").stage._prepared if a != held.attempt_id]
    prior = model_attribution._read(control, "provider.attribution-ending", held.review)
    verdict = review_cycles.verdict_of(control, prior["verdict_id"])
    self.assertEqual(verdict["disposition"], "changes-requested")
    if shallow:
        line = review_cycles.line_of(control, verdict["line_id"])
        Path(line["line_path"], ".git", "shallow").write_text(self.base + "\n")
    uncertain = True
    base_engine = type(self.engine).__call__
    def inspect_engine(engine, argv, **kwargs):
        if argv[1] == "ps" and (argv[-1].startswith("name=") or argv[-1] == "{{.ID}}"):
            return engine.answer(status=1, stderr="fixture inventory unavailable") if uncertain and argv[-1] == "{{.ID}}" else engine.answer(stdout="")
        return base_engine(engine, argv, **kwargs)
    self.enterContext(mock.patch.object(type(self.engine), "__call__", inspect_engine))
    original = self.provider

    def failing_provider(**kwargs):
        run = original(**kwargs)
        def invoke(argv, **opts):
            if argv[:2] == ["codex", "exec"]:
                self.assertEqual(opts["timeout"], 7200)
                self.invocations.append(list(argv))
                self.write(os.path.join(opts["cwd"], "harness.py"), "print('partial timeout edit')\n")
                os.write(opts["stderr"], b"timeout (synthetic)\n")
                raise subprocess.TimeoutExpired(argv, 7200)
            return run(argv, **opts)
        return invoke

    with mock.patch.object(self, "provider", failing_provider):
        self.turn(control, "implementation", attempt, self.mounted(composed, "implementation", attempt))
    sweep(job, composed, now=fixtures.NOW)
    selected = model_attribution.selection_of(control, attempt)
    diagnostic = Path(selected["logs_root"], attempt, "provider.stderr.log")
    failure = diagnostic.read_bytes()
    self.assertIn(b"timeout (synthetic)", failure)
    self.assertEqual(Path(selected["logs_root"], attempt, "provider.stdout.log").read_bytes(), b"")
    account = model_attribution.assessment_of(control, attempt)
    self.assertEqual(account["cause"], "model-attribution-invalid")
    frozen = frozen_output_of(control, attempt)
    self.assertEqual(frozen["disposition"], "unable")
    receipt = intake.intake_receipt_of(control, attempt)
    job_id = self.submission["jobs"][0]["job_id"]
    def cancel_status():
        return cancellation.report(job, job_id, now=fixtures.NOW,
            observed_of=lambda entry: cancellation.observed_from(control, entry["attempt"]["attempt_id"]))

    other_before = (submission.job_of(job, "job-b"), submission.stages_of(job, "job-b"))
    from baton_v12.worker_manager import manifests
    manifest = manifests.load_manifest(control, frozen["manifest_digest"], "resultManifest")
    proposal = next(o for o in manifest["outputs"] if o["type"] == "git-change-proposal")
    # 06R (FILE-6): the timed-out turn's files are Baton's commit, which is not
    # the reviewed checkpoint's head.
    from baton_v12.job_manager.failure_analysis import baton_line_repository
    baton_head = self.vcs("-C", baton_line_repository(control, attempt)[1], "rev-parse", "HEAD").strip()
    self.assertNotEqual(baton_head, review_cycles.checkpoint_of(control, verdict["checkpoint_id"])["head_object"])
    artifact_bytes = {a["custody_locator"]: {str(p.relative_to(a["custody_locator"][7:])): p.read_bytes()
        for p in Path(a["custody_locator"][7:]).rglob("*") if p.is_file()} for a in receipt["artifacts"]}
    result = json.loads((Path(proposal["artifact"]["locator"][7:]) / "result.json").read_bytes())
    self.assertIn("timeout", str(result))
    self.assertIn("provider-failed", str(result))
    self.assertEqual(account["outcome"], "held")
    runtime = attempts.attempt_runtime_of(control, attempt)["runtime_id"]
    # Simulate external removal at the engine boundary. The real runtime owner observes it.
    self.engine.__dict__.setdefault("gone", set()).add(runtime)
    self.worker_of(composed, "implementation").refresh_runtime(dict(self.stage_for(attempt), attempt_id=attempt))
    self.assertEqual(attempts.attempt_runtime_of(control, attempt)["execution_runtime"], "destroyed")
    self.assertEqual(attempts.attempt_runtime_of(control, attempt)["cleanup"], "pending")
    if after_destroyed is not None:
        # Work 03V: the live shape stops here (timeout, held, runtime reclaimed);
        # the caller drives the ordinary conclusion instead of a cancellation.
        return after_destroyed(self, job, control, composed, attempt)
    starts, turns = list(self.engine.starts), list(self.invocations)
    cancellation.request(job, job_id=job_id, reason="retire failed correction")
    alloc = scheduler.allocation_of(job, attempt)
    row = attempts._require_attempt(control, attempt)
    domain = tokens.domain_of("workspace", tokens.workspace_identity(row))
    gen = tokens.generation_of(control, domain, execution=attempt, operation=attempts._start_operation_id(row))
    writer = self.worker_of(composed, "implementation").stage._prepared[attempt]["writer_id"]
    def restart():
        nonlocal job, control, composed
        composed.close()
        job.close()
        control.close()
        job = JobStore.open(self.job_path, authority_uuid=self.config["authority_uuid"], incarnation="retire-restart", clock=lambda: fixtures.NOW)
        control = ControlStore.open(self.control_path, incarnation="retire-restart", clock=lambda: fixtures.NOW)
        self.addCleanup(job.close)
        self.addCleanup(control.close)
        self.image_test_control = control
        composed = stage_execution.operations_from(self.composed_document(line_declared_base=self.base), job, control,
            engine_run=self.engine, credential_provider=lambda *args: self.fail("unexpected new credential request"),
            clock=lambda: fixtures.NOW, checkout=self.checkout)
        self.addCleanup(composed.close)
    if owner_settled:
        # D-l: the owner has already settled absence/custody and returned the
        # token before cancellation is resumed. The failed writer is still
        # active and its retained head must never become a publication.
        from baton_v12.job_manager import owner_settlement
        uncertain = False
        operands = dict(job_id=job_id, phase="implementation", attempt_id=attempt, operation_id="field-settlement")
        def settle_owner():
            return owner_settlement.settle(job, control, composed, operands,
                {"participant": "fixture-owner", "authority_uuid": self.config["authority_uuid"]}, {"fixture": "D-l"})
        if interrupted_settlement:
            from baton_v12.contracts import ContractRefusal
            with mock.patch.object(composed, "release_settled_assignment", side_effect=ContractRefusal("unavailable", "transport", "settlement interrupted after retained custody")):
                with self.assertRaisesRegex(ContractRefusal, "settlement interrupted"):
                    settle_owner()
            self.assertEqual(scheduler.allocation_of(job, attempt)["allocation_state"], "reserved")
        else:
            settled_owner = settle_owner()
            self.assertEqual(settled_owner["allocation"]["allocation_state"], "released")
        self.assertEqual(attempts.attempt_runtime_of(control, attempt)["cleanup"], "retained")
        self.assertEqual(review_cycles.writer_of(control, writer)["state"], "active")
        if after_settlement is not None:
            after_settlement(self, job, control, composed)
        restart()
        from baton_v12.worker_manager import answered_recovery
        original_token = answered_recovery.unable_workspace_token
        for changes in ({"returned": False}, {"container": "foreign-runtime"}, {"activating": True}):
            with mock.patch.object(answered_recovery, "unable_workspace_token", side_effect=lambda control, identity: dict(original_token(control, identity), **changes)):
                report = sweep(job, composed, now=fixtures.NOW)
            self.assertIn("settled unable retirement requires exact returned custody", str(report["spoken"]))
            self.assertEqual(review_cycles.writer_of(control, writer)["state"], "active")
            self.assertIsNone(ending.settlement_of(job, alloc["stage_id"], alloc["episode"]))
        # A lost reply after the writer retirement commits must replay without
        # recancelling an already-ended Authority assignment.
        retire = review_cycles.retire_settled_unable_writer
        from baton_v12.contracts import ContractRefusal
        def lost_reply(*args, **kwargs):
            retire(*args, **kwargs)
            raise ContractRefusal("unavailable", "transport", "lost settled retirement reply")
        with mock.patch.object(review_cycles, "retire_settled_unable_writer", side_effect=lost_reply):
            report = sweep(job, composed, now=fixtures.NOW)
        self.assertIn("lost settled retirement reply", str(report["spoken"]))
        self.assertEqual(review_cycles.writer_of(control, writer)["state"], "revoked")
        restart()
        for _ in range(3):
            report = sweep(job, composed, now=fixtures.NOW)
        self.assertIsNotNone(ending.settlement_of(job, alloc["stage_id"], alloc["episode"]), report)
        self.assertEqual(cancel_status()["shutdown"], "complete")
        self.assertEqual(review_cycles.writer_of(control, writer)["state"], "revoked")
        self.assertEqual(scheduler.allocation_of(job, attempt)["allocation_state"], "released")
        line = review_cycles.line_of(control, verdict["line_id"])
        self.assertEqual(line["current_checkpoint_id"], verdict["checkpoint_id"])
        self.assertEqual(self.worker_of(composed, "implementation").stage.deployment.profile.head_of(line["line_path"]), baton_head)
        from baton_v12.integration import driver
        self.assertIsNone(driver.publication_for_attempt(control, attempt_id=attempt))
        from tools import job_observation
        view = status(job, composed, observed_at=fixtures.NOW)["jobs"][0]
        self.assertEqual(job_observation.job_view({'observed_at': fixtures.NOW}, view)["headline"], "CANCELLED")
        self.assertEqual(model_attribution.assessment_of(control, attempt), account)
        self.assertEqual(intake.intake_receipt_of(control, attempt), receipt)
        self.assertEqual(frozen_output_of(control, attempt), frozen)
        self.assertEqual(review_cycles.verdict_of(control, prior["verdict_id"]), verdict)
        # Retirement must not manufacture the successful integration that the
        # dependent Job requires, including after owner settlement released capacity.
        self.assertEqual((submission.job_of(job, "job-b"), submission.stages_of(job, "job-b")), other_before)
        self.assertEqual({a["custody_locator"]: {str(p.relative_to(a["custody_locator"][7:])): p.read_bytes()
            for p in Path(a["custody_locator"][7:]).rglob("*") if p.is_file()} for a in receipt["artifacts"]}, artifact_bytes)
        original_settlement = ending.settlement_of(job, alloc["stage_id"], alloc["episode"])
        restart()
        sweep(job, composed, now=fixtures.NOW)
        self.assertEqual(ending.settlement_of(job, alloc["stage_id"], alloc["episode"]), original_settlement)
        self.assertEqual(self.engine.starts, starts)
        self.assertEqual(self.invocations, turns)
        return
    restart()
    for _ in range(2):
        report = sweep(job, composed, now=fixtures.NOW)
        self.assertIn("inventory unavailable", str(report["spoken"]))
        self.assertEqual(review_cycles.writer_of(control, writer)["state"], "active")
        self.assertFalse(tokens.token_of(control, domain, gen)["returned"])
        self.assertEqual(scheduler.allocation_of(job, attempt)["allocation_state"], "reserved")
        self.assertEqual(cancel_status()["targets"][0]["state"], "ending-in-progress")
        restart()
    uncertain = False
    if safety:
        from baton_v12.job_manager import review_driver
        from baton_v12.worker_manager import answered_recovery
        from baton_v12.worker_manager.oci import OciAdapter
        from tests.tools.test_stage_execution import InventoryEngine
        line = review_cycles.line_of(control, verdict["line_id"])
        root = Path(line["line_path"])

        def refused(words):
            for _ in range(2):
                report = sweep(job, composed, now=fixtures.NOW)
                self.assertIn(words, str(report["spoken"]))
                self.assertEqual(review_cycles.writer_of(control, writer)["state"], "active")
                self.assertFalse(tokens.token_of(control, domain, gen)["returned"])
                self.assertEqual(scheduler.allocation_of(job, attempt)["allocation_state"], "reserved")
                self.assertIsNone(ending.settlement_of(job, alloc["stage_id"], alloc["episode"]))

        for runtime_state in ("running", "uncertain", "quiescent"):
            with self.subTest(runtime=runtime_state), mock.patch.object(OciAdapter, "observe", return_value={"state": runtime_state, "why": "synthetic contradictory observation"}):
                refused("runtime is not positively stopped")
        impl_stage = self.worker_of(composed, "implementation").stage
        actual_end, allocation_of = impl_stage.end, scheduler.allocation_of
        def wrong_allocation(*args, **kw):
            def allocated(store, identity):
                value = allocation_of(store, identity)
                return dict(value, episode=999) if identity == attempt else value
            with mock.patch.object(scheduler, "allocation_of", side_effect=allocated):
                return actual_end(*args, **kw)
        with mock.patch.object(impl_stage, "end", side_effect=wrong_allocation):
            refused("requires its original reserved allocation")
        for mount in ({"Type": "bind", "Source": str(root), "RW": True},
                      {"Type": "bind", "Source": str(root), "RW": None}):
            with self.subTest(mount=mount):
                engine = InventoryEngine(self.engine, {"a" * 64: [mount]})
                actual = OciAdapter.prove_no_writable_mount
                def inventory(adapter, path):
                    with mock.patch.object(adapter, "run", engine):
                        return actual(adapter, path)
                with mock.patch.object(OciAdapter, "prove_no_writable_mount", inventory):
                    refused("writable mount" if mount["RW"] else "unknown container mount access")
        with mock.patch.object(OciAdapter, "surviving_helpers", return_value=None):
            refused("cannot exclude surviving custody writers")
        original_verified = answered_recovery.verified_unable_writer
        original_token = tokens.token_of
        @contextmanager
        def foreign_reservation(*args, **kwargs):
            def foreign(store, token_domain, generation):
                value = original_token(store, token_domain, generation)
                return dict(value, container="foreign-runtime") if token_domain == domain and generation == gen else value
            with mock.patch.object(tokens, "token_of", side_effect=foreign):
                with original_verified(*args, **kwargs):
                    yield
        with mock.patch.object(answered_recovery, "verified_unable_writer", foreign_reservation):
            refused("verified launch on its original reservation")
        actual_token = answered_recovery.unable_workspace_token
        def wrong_token(store, target):
            return dict(actual_token(store, target), revoked=True)
        with mock.patch.object(answered_recovery, "unable_workspace_token", side_effect=wrong_token):
            refused("no longer holds its workspace reservation")
        actual_retire = review_driver.retire_held_unable
        def wrong_identity(*args, **kw):
            return actual_retire(*args, **dict(kw, writer_id="wrong-writer"))
        with mock.patch.object(review_driver, "retire_held_unable", side_effect=wrong_identity):
            refused("does not own this implementation writer")
        # Same bytes through a foreign locator are not this receipt's custody.
        original_receipt = intake.intake_receipt_of
        def wrong_custody(store, target):
            value = copy.deepcopy(original_receipt(store, target))
            if target == attempt:
                value["artifacts"][0]["custody_locator"] += "-foreign"
            return value
        with mock.patch.object(review_driver, "intake_receipt_of", side_effect=wrong_custody):
            refused("custody receipt does not identify")
        envelope = root / "output.json"
        original_envelope = envelope.read_bytes()
        envelope.write_bytes(b"{}")
        refused("schema")
        envelope.write_bytes(original_envelope)
        # Change the format claim at the read boundary; the independently retained seal refuses it.
        original_load = review_driver.load_manifest
        # 06R: the claim's legacy base/head/transport are never read, so only
        # an undeclared member is refused.
        for changes, message in (({"extra": "unowned"}, "also carries extra"),):
            altered = copy.deepcopy(manifest)
            next(o for o in altered["outputs"] if o["type"] == "git-change-proposal")["result_metadata"]["baton.git-proposal/1"].update(changes)
            def altered_load(store, key, kind):
                return altered if key == frozen["manifest_digest"] else original_load(store, key, kind)
            with self.subTest(claim=changes), mock.patch.object(review_driver, "load_manifest", side_effect=altered_load):
                refused(message)
        restart()
    from baton_v12.contracts import ContractRefusal
    interrupted = ContractRefusal("unavailable", "transport", "simulated interruption before token return")
    if safety:
        before_cleanup = ContractRefusal("unavailable", "transport", "simulated interruption before cleanup")
        with mock.patch.object(intake, "finish_removed_cleanup", side_effect=before_cleanup):
            report = sweep(job, composed, now=fixtures.NOW)
        self.assertIn("simulated interruption before cleanup", str(report["spoken"]))
        self.assertEqual(review_cycles.writer_of(control, writer)["state"], "revoked")
        self.assertFalse(tokens.token_of(control, domain, gen)["returned"])
        self.assertIsNone(intake.cleanup_of(control, attempt_id=attempt, retention_policy_digest=self.config["retention_policy_digest"]))
        restart()
    with mock.patch.object(intake, "_released", side_effect=interrupted):
        report = sweep(job, composed, now=fixtures.NOW)
    self.assertIn("simulated interruption", str(report["spoken"]))
    self.assertIsNotNone(intake.cleanup_of(control, attempt_id=attempt, retention_policy_digest=self.config["retention_policy_digest"]))
    self.assertFalse(tokens.token_of(control, domain, gen)["returned"])
    self.assertEqual(scheduler.allocation_of(job, attempt)["allocation_state"], "reserved")
    self.assertIsNone(ending.settlement_of(job, alloc["stage_id"], alloc["episode"]))
    restart()
    for _ in range(2):
        report = sweep(job, composed, now=fixtures.NOW)
    settled = ending.settlement_of(job, alloc["stage_id"], alloc["episode"])
    self.assertIsNotNone(settled, report)
    cleanup = intake.cleanup_of(control, attempt_id=attempt, retention_policy_digest=self.config["retention_policy_digest"])
    self.assertIsNotNone(cleanup)
    self.assertTrue(tokens.token_of(control, domain, gen)["returned"])
    self.assertEqual(scheduler.allocation_of(job, attempt)["allocation_state"], "released")
    returned = control.operation_record(tokens._returned_id(domain, gen))
    self.assertEqual(returned["kind"], tokens.RETURNED_KIND)
    self.assertEqual(sum(v[1:3] == ["rm", "--volumes"] and v[-1] == row["runtime_id"] for v in self.engine.vectors), 0)
    self.assertFalse(any(v[1:3] == ["rm", "--force"] and v[-1] == row["runtime_id"] for v in self.engine.vectors))
    before = list(self.engine.vectors)
    restart()
    cancellation.request(job, job_id=job_id, reason="retire failed correction")
    sweep(job, composed, now=fixtures.NOW)
    self.assertFalse(any(v[1] in ("start", "rm") for v in self.engine.vectors[len(before):]))
    self.assertEqual(ending.settlement_of(job, alloc["stage_id"], alloc["episode"]), settled)
    self.assertEqual(intake.cleanup_of(control, attempt_id=attempt, retention_policy_digest=self.config["retention_policy_digest"]), cleanup)
    self.assertEqual(review_cycles.verdict_of(control, prior["verdict_id"]), verdict)
    self.assertEqual(diagnostic.read_bytes(), failure)
    self.assertEqual(control.operation_record(tokens._returned_id(domain, gen)), returned)
    self.assertEqual(review_cycles.line_of(control, verdict["line_id"])["current_checkpoint_id"], verdict["checkpoint_id"])
    snapshot = status(job, composed, observed_at=fixtures.NOW)["jobs"][0]["cancellation"]
    self.assertEqual(snapshot["shutdown"], "complete", snapshot["targets"])
    self.assertEqual(cancel_status(), snapshot)
    self.assertEqual(model_attribution.assessment_of(control, attempt), account)
    self.assertEqual(intake.intake_receipt_of(control, attempt), receipt)
    self.assertEqual(frozen_output_of(control, attempt), frozen)

    self.assertEqual((submission.job_of(job, "job-b"), submission.stages_of(job, "job-b")), other_before)
    self.assertEqual(self.engine.starts, starts)
    self.assertEqual(self.invocations, turns)
    self.assertEqual(review_cycles.writer_of(control, writer)["state"], "revoked")
    self.assertEqual({a["custody_locator"]: {str(p.relative_to(a["custody_locator"][7:])): p.read_bytes()
        for p in Path(a["custody_locator"][7:]).rglob("*") if p.is_file()} for a in receipt["artifacts"]}, artifact_bytes)
    from baton_v12.integration import driver
    self.assertIsNone(driver.publication_for_attempt(control, attempt_id=attempt))


def _admitted(control, attempt):
    """How many preparation windows this attempt has ever been admitted (ordinals)."""
    from baton_v12.worker_manager import workspaces
    count = 0
    while control.operation_record(workspaces._preparing_id(attempt, count + 1)) is not None:
        count += 1
    return count


def _signal_ended_claude(test):
    """Job 086 (D44): a fresh implementation whose fake Claude provider exits 143
    (SIGTERM) after a partial edit, on the owner-start fixture. Real owners; the
    provider and engine are this suite's simulations, never a live run."""
    from tests.tools import test_owner_phase_start as owner_tests
    base = providers.SelectedBase

    class Fixture(owner_tests.OwnerPhaseStart, base):
        turn = base.turn
        worker = base.worker

        def provider(self, **operands):
            run = base.provider(self, **operands)

            def invoke(argv, **opts):
                answer = run(argv, **opts)
                if argv[0] == "claude" and argv != ["claude", "--version"]:
                    return subprocess.CompletedProcess(argv, 143)
                return answer
            return invoke

        def bootstrap_document(self):
            for stage in self.submission['jobs'][0]['stages']:
                stage['profile_digest'] = self.config['profile_digest']
            return super().bootstrap_document()

    case = Fixture('test_standalone_implementation_settlement')
    test.addCleanup(case.doCleanups)
    case.setUp()
    case.reported = None
    real_engine = type(case.engine).__call__

    def filtered(engine, argv, **kwargs):
        if argv[1] == 'ps' and any(str(word).startswith('name=') for word in argv):
            return engine.answer(stdout='')
        return real_engine(engine, argv, **kwargs)
    case.enterContext(mock.patch.object(type(case.engine), '__call__', filtered))
    case.reconnect()
    case.drive(case.job, case.ops, 'implementation', 'waiting')
    attempt = case.only_attempt(case.ops, 'implementation')
    case.turn(case.control, 'implementation', attempt, case.mounted(case.ops, 'implementation', attempt),
              edits={'harness.py': "print('partial work')\n"})
    return case, attempt


class ProviderSignalConclusion(unittest.TestCase):
    """Job 086 (D44, Drift Job 003): a provider killed mid-turn (exit 143,
    SIGTERM), its `unable` ending, and the conclude that followed it."""

    def conclude_reason(self, report):
        return [one["detail"]["message"] for one in report["spoken"] if one["act"] == "conclude"]

    def test_a_refused_conclude_spends_no_preparation_per_tick(self):
        """(2) The ending's window over a COMPLETED preparation was minted anew on
        every re-entry, so a conclude refused after its roots were mounted spent one
        ordinal per tick until the 64-preparation bound. SIMULATED refusal at the
        credential step, right after the mount: the ending's first re-entry opens
        one window and every later tick reuses it; a restarted manager opens at
        most one more, so the bound is never reached on this path."""
        from baton_v12.contracts import ContractRefusal
        from tools import single_worker
        case, attempt = _signal_ended_claude(self)
        launched = _admitted(case.control, attempt)
        self.assertEqual(launched, 1)

        def refused(*_args, **_named):
            raise ContractRefusal("refused", "precondition", "simulated refusal after the ending mounted its roots")
        counts = []
        with mock.patch.object(single_worker._SingleWorker, "_credential", refused):
            for tick in range(8):
                if tick == 4:
                    case.ops.close()
                    case.reconnect()
                report = sweep(case.job, case.ops, now=fixtures.NOW)
                self.assertEqual(self.conclude_reason(report), ["simulated refusal after the ending mounted its roots"])
                counts.append(_admitted(case.control, attempt))
        self.assertEqual(counts[:4], [launched + 1] * 4)
        self.assertEqual(len(set(counts[4:])), 1)
        self.assertLessEqual(counts[4], counts[3] + 1)
        # The ending then proceeds exactly as before, without another window.
        sweep(case.job, case.ops, now=fixtures.NOW)
        self.assertEqual(_admitted(case.control, attempt), counts[-1])
        self.assertEqual(model_attribution.assessment_of(case.control, attempt)["cause"], "model-attribution-missing")

    def test_only_the_holders_own_completed_window_is_reused(self):
        """Negative: reuse is not a bypass. Every exclusion is still asked of the
        holder, and a caller presenting no capability (a capability cannot be
        composed) is minted a new window, as before."""
        from baton_v12.contracts import ContractRefusal
        from baton_v12.worker_manager import workspaces
        case, attempt = _signal_ended_claude(self)
        what = "preparing attempt " + attempt + "'s roots"
        held = workspaces.admit_preparation(case.control, attempt, what, attempt)
        self.assertEqual(_admitted(case.control, attempt), 2)
        self.assertIs(workspaces.admit_preparation(case.control, attempt, what, attempt, holding=held), held)
        self.assertEqual(_admitted(case.control, attempt), 2)
        refusal = ContractRefusal("refused", "precondition", "simulated offered material")
        with mock.patch.object(workspaces, "_offered_material_refusal", return_value=refusal):
            with self.assertRaisesRegex(ContractRefusal, "simulated offered material"):
                workspaces.admit_preparation(case.control, attempt, what, attempt, holding=held)
        fresh = workspaces.admit_preparation(case.control, attempt, what, attempt)
        self.assertIsNot(fresh, held)
        self.assertEqual(_admitted(case.control, attempt), 3)

    def test_a_signal_ended_provider_is_named_by_its_exit_and_its_work_is_located(self):
        """(3) and (4): status names `provider exited 143 (SIGTERM)` as the cause,
        never the bound beside it, offers the retry, and says where the unable
        turn's work is kept."""
        from baton_v12.job_manager import status
        from tools import job_observation
        case, attempt = _signal_ended_claude(self)
        for _ in range(3):
            sweep(case.job, case.ops, now=fixtures.NOW)
        self.assertEqual(model_attribution.provider_failure(case.control, attempt),
                         {"kind": "provider exited 143 (SIGTERM)", "detail": "provider exited 143 (SIGTERM)"})
        self.assertEqual(model_attribution.hold_refusal(case.control, attempt),
                         "provider failure: provider exited 143 (SIGTERM) is not acceptable work; retry the phase")
        document = status(case.job, case.ops, observed_at=fixtures.NOW)
        job = document["jobs"][0]
        stage = job["stages"][0]
        self.assertEqual(stage["runtime"]["provider_failure"], "provider exited 143 (SIGTERM)")
        kept = stage["runtime"]["kept_work"]
        self.assertTrue(os.path.isdir(kept["repository"]), kept)
        # (4) the COLLECTED patch, by its own path in the attempt's custody.
        self.assertTrue(kept["patch"].endswith("/proposal/change.patch"), kept)
        self.assertIn("harness.py", Path(kept["patch"]).read_text())
        self.assertIn("partial work kept: collected patch " + kept["patch"], job_observation._ordinary_reason(stage, stage["state"]))
        view = job_observation.job_view(document, job)
        self.assertIn("conclude: provider failure: provider exited 143 (SIGTERM)", view["wait_reasons"])
        self.assertNotIn("bound", " ".join(view["wait_reasons"]))
        declared = job_observation._declared_ending(stage)
        self.assertIn("provider exited 143 (SIGTERM)", declared)
        self.assertLess(declared.index("provider exited 143"), declared.index("provider bound"))
        actions = job_observation.decision_actions(job, view["phases"])
        self.assertEqual([one["command"].split()[:2] for one in actions], [["run", "start-phase"]], actions)
        self.assertIn("provider exited 143 (SIGTERM)", actions[0]["reason"])

    def test_a_cancel_ends_an_unable_ending_that_froze_nothing(self):
        """(1) The field shape (Drift Job 003): the worker answered unable, its
        runtime was gone before the ending froze anything (simulated at the
        engine), and the owner's `job cancel` then retired it -- after which every
        tick refused "has no retained frozen result" for hours. Before the cancel
        the refusal names its exits and spends no preparation per tick; after it
        the ending is answered held once and is no longer owed."""
        from baton_v12.job_manager import cancellation, ending
        from baton_v12.worker_manager import attempts, frozen_output_of
        case, attempt = _signal_ended_claude(self)
        case.engine.__dict__.setdefault("gone", set()).add(attempts.attempt_runtime_of(case.control, attempt)["runtime_id"])
        counts = []
        for _ in range(3):
            said = self.conclude_reason(sweep(case.job, case.ops, now=fixtures.NOW))
            self.assertEqual(len(said), 1, said)
            for exit_ in ("still holds writer", "run settle-attempt", "job cancel", "job replace-run"):
                self.assertIn(exit_, said[0])
            counts.append(_admitted(case.control, attempt))
        self.assertLessEqual(counts[0], 2)
        self.assertEqual(set(counts), {counts[0]})
        cancellation.request(case.job, job_id=case.submission["jobs"][0]["job_id"], reason="D44")
        spoken = []
        for _ in range(6):
            spoken.append(self.conclude_reason(sweep(case.job, case.ops, now=fixtures.NOW)))
        held = [one for one in spoken if one and "froze anything" in one[0]]
        self.assertEqual(len(held), 1, spoken)
        self.assertEqual(spoken[-2:], [[], []], spoken)
        self.assertNotIn("no retained frozen result", str(spoken))
        self.assertEqual(ending.pending_endings(case.job), [])
        self.assertEqual(_admitted(case.control, attempt), counts[0])
        self.assertIsNone(frozen_output_of(case.control, attempt))
        place = held[0][0].split("files are kept at ", 1)[1]
        self.assertEqual(Path(place, "harness.py").read_text(), "print('partial work')\n")
