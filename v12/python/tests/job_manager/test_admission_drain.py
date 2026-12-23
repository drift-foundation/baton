"""Deterministic drain acceptance through the real store and scheduling owners."""
import tempfile
import unittest
from pathlib import Path

from baton_v12.authority import Authority, Refusal
from baton_v12.authority.catalog import _Owner
from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import JobStore
from baton_v12.job_manager import admission_drain as controls
from baton_v12.worker_manager import ControlStore
from tests.job_manager.fixtures import NOW, UUID


class _DrainCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="admission-drain-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.authority_path = str(self.root / "authority.sqlite3")
        self.authority = Authority.create(self.authority_path, authority_uuid=UUID)
        self.addCleanup(self.authority.dispose)
        self.jobs = JobStore.open(str(self.root / "jobs.sqlite3"), authority_uuid=UUID, incarnation="drain-test", clock=lambda: NOW)
        self.addCleanup(self.jobs.close)
        self.control = ControlStore.open(str(self.root / "control.sqlite3"), incarnation="drain-test", clock=lambda: NOW)
        self.addCleanup(self.control.close)
        self.owner = _Owner(UUID, "fixture.owner", "principal:owner", 0, (str(self.root),))
        self.instance_id = str(self.root)

    def drain(self, operation="drain"):
        return controls.drain_admissions(self.jobs, self.owner, instance_id=self.instance_id, operation_id=operation, reason="maintenance")

    def resume(self, epoch=1, operation="resume"):
        return controls.resume_admissions(self.jobs, self.owner, instance_id=self.instance_id, operation_id=operation, epoch=epoch)


class OwnerInterface(_DrainCase):
    def test_pending_stop_has_one_owner_and_survives_restart(self):
        operands = dict(operation_id="stop-request", instance_id=self.instance_id, reason="maintenance")
        receipt = controls.request_stop(self.jobs, self.owner, **operands)
        self.assertIsNone(controls.execution_state(self.jobs)["open"])
        self.assertEqual(controls.pending_stops(self.jobs), [receipt])
        with self.assertRaisesRegex(ContractRefusal, "already pending"):
            controls.request_stop(self.jobs, self.owner, **dict(operands, operation_id="other"))
        self.jobs.close()
        self.jobs = JobStore.open(str(self.root / "jobs.sqlite3"), authority_uuid=UUID, incarnation="restarted", clock=lambda: NOW)
        self.addCleanup(self.jobs.close)
        self.assertEqual(controls.request_stop(self.jobs, self.owner, **operands), receipt)
        controls.prepare_stop(self.jobs, self.owner, **operands)
        self.assertEqual(controls.pending_stops(self.jobs), [])
        self.assertEqual(controls.request_stop(self.jobs, self.owner, **operands), receipt)
        with self.assertRaisesRegex(ContractRefusal, "already open"):
            controls.request_stop(self.jobs, self.owner, **dict(operands, operation_id="third"))

    def test_control_request_replays_an_already_committed_direct_operation(self):
        args = dict(operation_id="stop-direct", instance_id=self.instance_id, reason="maintenance")
        stopped = controls.prepare_stop(self.jobs, self.owner, **args)
        self.assertEqual(controls.request_stop(self.jobs, self.owner, **args), stopped)
        resume_args = dict(operation_id="resume-direct", instance_id=self.instance_id, epoch=1)
        resumed = controls.resume_execution(self.jobs, self.owner, **resume_args)
        self.assertEqual(controls.request_resume_execution(self.jobs, self.owner, **resume_args), resumed)
        with self.assertRaises(ContractRefusal):
            controls.request_resume_execution(self.jobs, self.owner, **dict(resume_args, epoch=2))

    def test_control_replay(self):
        with self.assertRaises(ContractRefusal):
            controls.drain_admissions(self.jobs, "fixture.owner", instance_id=self.instance_id, operation_id="forged", reason="maintenance")
        with self.assertRaises(ContractRefusal):
            controls.drain_admissions(self.jobs, self.owner, instance_id=self.instance_id, operation_id="blank", reason="  ")
        first = self.drain()
        self.assertEqual(first["epoch"], 1)
        self.assertEqual(self.drain(), first)
        with self.assertRaises(ContractRefusal):
            controls.drain_admissions(self.jobs, self.owner, instance_id=self.instance_id, operation_id="drain", reason="changed")
        with self.assertRaisesRegex(ContractRefusal, "already open"):
            self.drain("another-drain")
        with self.assertRaisesRegex(ContractRefusal, "unknown"):
            self.resume(epoch=2, operation="stale")
        stop = controls.prepare_stop(self.jobs, self.owner, operation_id="stop", instance_id=self.instance_id, reason="maintenance")
        resume = self.resume()
        self.assertIsNotNone(controls.execution_state(self.jobs)["open"])
        self.assertIsNone(controls.drain_state(self.jobs)["open"])
        self.jobs.close()
        self.jobs = JobStore.open(str(self.root / "jobs.sqlite3"), authority_uuid=UUID, incarnation="reopened", clock=lambda: NOW)
        self.addCleanup(self.jobs.close)
        self.assertEqual(self.resume(), resume)
        with self.assertRaisesRegex(ContractRefusal, "closed"):
            self.resume(operation="resume-again")
        self.assertEqual(self.drain("next")["epoch"], 2)
        released = controls.resume_execution(self.jobs, self.owner, operation_id="execute", instance_id=self.instance_id, epoch=stop["epoch"])
        self.assertEqual(controls.resume_execution(self.jobs, self.owner, operation_id="execute", instance_id=self.instance_id, epoch=stop["epoch"]), released)
        self.assertIsNotNone(controls.drain_state(self.jobs)["open"])
        with self.assertRaises(ContractRefusal):
            controls.resume_execution(self.jobs, self.owner, operation_id="stale-stop", instance_id=self.instance_id, epoch=stop["epoch"])


class DocumentAcceptance(_DrainCase):
    """Unchanged multi-member documents with an explicit host association."""
    def setUp(self):
        super().setUp()
        import subprocess
        from uuid import uuid4
        from contextlib import nullcontext
        from types import SimpleNamespace
        from tools.creation_ports import ProjectAdmission
        self.project = str(uuid4())
        team = str(uuid4())
        self.source = self.root / "source"
        self.source.mkdir()
        for args in (["init", "-q"], ["-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "--allow-empty", "-qm", "fixture"]):
            subprocess.run(["git", "-C", str(self.source), *args], check=True, capture_output=True)
        self.commit = subprocess.check_output(["git", "-C", str(self.source), "rev-parse", "HEAD"], text=True).strip()
        self.owner = _Owner(UUID, "fixture.owner", "principal:owner", 0, (str(self.source),))
        self.authority.register_team(self.owner, team, "Fixture", operation_id="team")
        self.authority.register_project(self.owner, self.project, "Fixture", team, str(self.source), operation_id="project")
        # Exercise production admission/source validation with a disposable
        # authenticated owner; installed OS authentication has separate tests.
        self.port = object.__new__(ProjectAdmission)
        self.port.authority = self.authority
        self.port.owner = self.owner
        self.port.instance_id = self.instance_id
        self.port.project_uuid = self.project
        self.port.source = str(self.source)
        self.port.authorization = SimpleNamespace(_route="impl", _producers=[])
        self.ownership = SimpleNamespace(instance=lambda: dict(root=self.instance_id),
                                         held=nullcontext, invocation=lambda identity: nullcontext())
        self.request_id = str(uuid4())
        from tests.job_manager import fixtures
        self.document = fixtures.submission()

    def submit(self, **changes):
        from baton_v12.job_manager import submission
        operands = dict(request_id=self.request_id, project_uuid=self.project, source_commit=self.commit,
                        project_admission=self.port, ownership=self.ownership)
        operands.update(changes)
        return submission.submit(self.jobs, self.document, **operands)

    def test_admitted_member_conflict_is_durable_and_not_pending(self):
        from uuid import uuid4
        from baton_v12.job_manager import request_acceptance
        self.submit()
        self.request_id = str(uuid4())
        self.document = dict(self.document, submission_id="conflicting-submission")
        with self.assertRaises(ContractRefusal) as first:
            self.submit()
        self.assertTrue(first.exception.durable)
        self.assertEqual(request_acceptance.status(self.jobs, self.request_id)["state"], "refused")
        self.assertEqual(request_acceptance.pending(self.jobs), [])
        with self.assertRaises(ContractRefusal) as replay:
            self.submit()
        self.assertEqual(replay.exception.message, first.exception.message)
        self.assertEqual(len(self.authority.admission_permits(self.instance_id)), 1)

    def test_document_completes_during_drain_with_member_ids_unchanged(self):
        from baton_v12.job_manager import submission, request_acceptance
        self.drain()
        result = self.submit()
        # The 00W ruling: submission completes while drained. The member Job
        # IDs are durably stored and immediately readable, an exact retry
        # replays the same identities, and nothing dispatches.
        self.assertEqual(self.submit(), result)
        self.assertEqual([item["job_id"] for item in submission.job_rows(self.jobs)], [item["job_id"] for item in self.document["jobs"]])
        self.assertEqual(len(self.authority.admission_permits(self.instance_id)), 1)
        self.assertEqual(request_acceptance.pending(self.jobs), [])
        for job in self.document["jobs"]:
            self.assertFalse(controls.job_underway(self.jobs, job["job_id"]))
        bound = request_acceptance.document_binding(self.jobs, self.document["submission_id"])
        self.assertEqual(bound["permit"]["job_id"], self.request_id)
        self.assertNotIn(bound["binding"]["work_id"], {stage["work_id"] for job in self.document["jobs"] for stage in job["stages"]})
        self.assertEqual(submission.submit(self.jobs, self.document), result)
        self.resume()
        self.assertEqual(self.submit(), result)

    def test_bare_document_refuses_without_poisoning_its_operation(self):
        from baton_v12.job_manager import submission
        self.drain()
        with self.assertRaisesRegex(ContractRefusal, "request UUID.*project UUID.*source commit"):
            submission.submit(self.jobs, self.document)
        self.assertIsNone(self.jobs.operation_record(submission.operation_id(self.document["submission_id"])))
        self.assertEqual(len(submission.job_rows(self.jobs)), 0)
        self.submit()
        self.assertEqual([item["job_id"] for item in submission.job_rows(self.jobs)], [item["job_id"] for item in self.document["jobs"]])

    def test_changed_association_and_member_intent_refuse(self):
        from uuid import uuid4
        self.drain()
        self.submit()
        original = self.document
        changed = dict(original)
        changed["jobs"] = [dict(original["jobs"][0], test_scope=["changed"])] + original["jobs"][1:]
        self.document = changed
        # Changed operands under the same request identity refuse before effects.
        with self.assertRaises(ContractRefusal):
            self.submit()
        # Under a new identity the changed document still conflicts with the
        # recorded member identities instead of replacing them.
        with self.assertRaises(ContractRefusal):
            self.submit(request_id=str(uuid4()))
        self.assertEqual(len(self.authority.admission_permits(self.instance_id)), 1)

    def test_pre_drain_permit_finishes_after_lost_binding_reply(self):
        from unittest.mock import patch
        original = self.port.bind
        def lost(operands):
            original(operands)
            self.drain()
            raise OSError("simulated lost permit reply")
        with patch.object(self.port, "bind", lost), self.assertRaises(OSError):
            self.submit()
        result = self.submit()
        self.assertEqual(self.submit(), result)
        self.assertEqual(len(self.authority.admission_permits(self.instance_id)), 1)

    def test_restart_retains_original_acceptance_and_source(self):
        from baton_v12.job_manager import request_acceptance, submission
        self.drain()
        first = self.submit()
        self.jobs.close()
        self.jobs = JobStore.open(str(self.root / "jobs.sqlite3"), authority_uuid=UUID, incarnation="restarted", clock=lambda: NOW)
        self.addCleanup(self.jobs.close)
        # The restart while drained retains the created Jobs, the drain epoch
        # and the original acceptance; the exact retry replays one identity.
        self.assertIsNotNone(controls.drain_state(self.jobs)["open"])
        self.assertEqual([item["job_id"] for item in submission.job_rows(self.jobs)], [item["job_id"] for item in self.document["jobs"]])
        self.assertEqual(self.submit(), first)
        held = request_acceptance.status(self.jobs, self.request_id)
        self.assertEqual(held["state"], "admitted")
        self.assertEqual(held["acceptance"]["source_commit"], self.commit)


class ManualAcceptance(DocumentAcceptance):
    """MANUAL is one admitted root; explicit selections are continuations."""
    def create_manual(self):
        from baton_v12.job_manager import request_acceptance
        return request_acceptance.create_manual(self.jobs, "study", dict(scope=["docs"], wall_seconds=100),
            request_id=self.request_id, project_uuid=self.project, source_commit=self.commit,
            project_admission=self.port, ownership=self.ownership)

    def select(self, name):
        from baton_v12.job_manager import manual
        manual.add_phase(self.jobs, "study", name, dict(kind="research", statement="Inspect documentation",
            scope=["docs"], depends_on=[], work_id=manual.generated_work_id(UUID, manual.execution_job_id("study", name)),
            work_origin="generated", profile_name="researcher", profile_digest="sha256:" + "a" * 64,
            input_digest="sha256:" + "b" * 64, policy_digest="sha256:" + "c" * 64))
        return manual.start_phase(self.jobs, "study", name)

    def test_two_refused_documents_leave_valid_manual_phase_dispatchable(self):
        from uuid import uuid4
        from baton_v12.job_manager import manual_execution, request_acceptance, research
        from types import SimpleNamespace
        self.create_manual()
        phase = self.select("valid")
        for name in ("study", phase["execution_job_id"]):
            from tests.job_manager import fixtures
            self.document = fixtures.submission(submission_id="invalid-" + name,
                                                jobs=[fixtures.job(job_id=name)])
            self.request_id = str(uuid4())
            with self.assertRaises(ContractRefusal) as first:
                self.submit()
            self.assertEqual(request_acceptance.status(self.jobs, self.request_id)["state"], "refused")
            with self.assertRaises(ContractRefusal) as repeated:
                self.submit()
            self.assertEqual(str(first.exception), str(repeated.exception))
            self.assertEqual(request_acceptance.pending(self.jobs), [])
            self.assertEqual(len(self.authority.admission_permits(self.instance_id)), 1)
        from tools import job_manager
        self.assertIsNone(job_manager._answer_requests(SimpleNamespace(), self.jobs, self.control))
        operations = SimpleNamespace(prepare_research=research.prepare_submission)
        manual_execution.prepare(self.jobs, operations, NOW)
        self.assertTrue(manual_execution.submitted(self.jobs, phase["execution_job_id"]))

        # Also reach the normal Worker Manager and engine dispatch boundary:
        # a runnable row alone does not prove that a poisoned queue can dispatch.
        from tests.tools import test_stage_execution as serving
        from baton_v12.job_manager import manual
        case = serving.OwnerPacedResearchTurns('runTest')
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.provision(1, cold=True)
        selected = manual.start_phase(case.job, 'study', 'routing')
        for name in ('study', selected['execution_job_id']):
            request = str(uuid4())
            document = fixtures.submission(submission_id='invalid-' + name, jobs=[fixtures.job(name)])
            for _ in range(2):
                with self.assertRaises(ContractRefusal):
                    fixtures.admitted_submit(case.job, document, request_id=request)
            self.assertEqual(request_acceptance.status(case.job, request)['state'], 'refused')
        self.assertEqual(request_acceptance.pending(case.job), [])
        self.assertIsNone(job_manager._answer_requests(SimpleNamespace(), case.job, case.control))
        case.ticks()
        self.assertEqual(len(case.engine.starts), 1)
        identities = case.command_and_launch_identities()
        self.assertTrue(identities[0])
        case.reopen()
        case.ticks()
        self.assertEqual(len(case.engine.starts), 1)
        self.assertEqual(case.command_and_launch_identities(), identities)

    def test_manual_create_completes_during_drain_with_zero_charge(self):
        from baton_v12.job_manager import manual, request_acceptance
        self.drain()
        result = self.create_manual()
        self.assertEqual(self.create_manual(), result)
        self.assertEqual(len(self.authority.admission_permits(self.instance_id)), 1)
        self.assertEqual(request_acceptance.pending(self.jobs), [])
        self.assertEqual(manual.snapshot(self.jobs)[0]["budget"]["charged_seconds"], 0)
        self.resume()
        self.assertEqual(self.create_manual(), result)
        self.assertEqual(len(self.authority.admission_permits(self.instance_id)), 1)

    def test_manual_selected_and_new_phases_continue_during_drain(self):
        from types import SimpleNamespace
        from baton_v12.job_manager import manual, manual_execution, research
        self.create_manual()
        selected = self.select("before")
        self.drain()
        operations = SimpleNamespace(prepare_research=research.prepare_submission)
        manual_execution.prepare(self.jobs, operations, NOW)
        self.assertTrue(manual_execution.submitted(self.jobs, selected["execution_job_id"]))
        later = self.select("after")
        manual_execution.prepare(self.jobs, operations, NOW)
        self.assertTrue(manual_execution.submitted(self.jobs, later["execution_job_id"]))
        self.assertEqual(len(self.authority.admission_permits(self.instance_id)), 1)
        held = self.select("stopped")
        stop = controls.prepare_stop(self.jobs, self.owner, operation_id="stop", instance_id=self.instance_id, reason="maintenance")
        manual_execution.prepare(self.jobs, operations, NOW)
        self.assertFalse(manual_execution.submitted(self.jobs, held["execution_job_id"]))
        self.assertEqual(manual.phase_for_execution(self.jobs, held["execution_job_id"])["state"], "selected")
        controls.resume_execution(self.jobs, self.owner, operation_id="execute", instance_id=self.instance_id, epoch=stop["epoch"])
        manual_execution.prepare(self.jobs, operations, NOW)
        self.assertTrue(manual_execution.submitted(self.jobs, held["execution_job_id"]))

    def test_bare_post_cut_manual_create_cannot_bypass_admission(self):
        from baton_v12.job_manager import manual
        self.drain()
        with self.assertRaisesRegex(ContractRefusal, "request UUID.*project UUID.*source commit"):
            manual.create(self.jobs, "study", dict(scope=["docs"], wall_seconds=100))
        self.assertEqual(manual.snapshot(self.jobs), [])
        self.create_manual()
        self.assertEqual(manual.snapshot(self.jobs)[0]["job_id"], "study")


class WorkerClosure(_DrainCase):
    def configured(self):
        from tests.job_manager import test_scheduling as pools
        from baton_v12.job_manager import scheduler
        document = pools.pool()
        scheduler.activate_pool(self.jobs, document, pools.principals(document))
        return document

    def attempt(self, name, kind="implementation"):
        from tests.job_manager import fixtures
        from baton_v12.job_manager import submission, episodes
        fixtures.admitted_submit(self.jobs, fixtures.submission(submission_id="submission-" + name,
            jobs=[fixtures.job(name, stages=[fixtures.stage(kind, "work:" + name)])]))
        stage = submission.stages_of(self.jobs, name)[0]
        return episodes.attempting(stage, episodes.live_of(self.jobs, stage["stage_id"]))

    def test_bound_progress(self):
        from baton_v12.job_manager import scheduler
        from tests.job_manager import fixtures
        self.configured()
        for kind, worker in (("implementation", "impl-a"), ("review", "review-a")):
            bound = self.attempt("bound-" + kind, kind)
            self.assertEqual(scheduler.reserve(self.jobs, bound)["worker_id"], worker)
            closure = controls.close_worker(self.jobs, self.owner, operation_id="close-" + worker, worker_id=worker, reason="maintenance")
            self.assertEqual(controls.close_worker(self.jobs, self.owner, operation_id="close-" + worker, worker_id=worker, reason="maintenance"), closure)
            scheduler.release(self.jobs, bound["attempt_id"], "completed")
            correction = fixtures.successor(self.jobs, bound)
            self.assertEqual(scheduler.reserve(self.jobs, correction)["worker_id"], worker)
            fresh = self.attempt("fresh-" + kind, kind)
            self.assertNotEqual(scheduler.reserve(self.jobs, fresh)["worker_id"], worker)
            scheduler.release(self.jobs, fresh["attempt_id"], "completed")
            actor = dict(participant=self.owner.participant, principal=self.owner.principal, uid=0, authority_uuid=UUID)
            with self.assertRaisesRegex(ContractRefusal, "closed or retired"):
                scheduler.reassign(self.jobs, operation_id="reassign-" + kind, job_id=fresh["job_id"], role=kind,
                    worker_id=worker, expected_worker_id=worker.replace("-a", "-b"), actor=actor)
        self.drain()
        controls.reopen_worker(self.jobs, self.owner, operation_id="reopen", worker_id="impl-a")
        self.assertIsNotNone(controls.drain_state(self.jobs)["open"])
        self.resume()
        self.assertTrue(controls.worker_state(self.jobs, "review-a")["closed"])

    def test_publication_lane_closure_preserves_its_sticky_binding(self):
        from baton_v12.job_manager import scheduler, submission, episodes
        from tests.job_manager import test_publication_recovery_execution as publication, fixtures
        for already_bound in (False, True):
            with self.subTest(already_bound=already_bound):
                fixture = publication.PublicationExecutionCase("runTest")
                fixture.setUp()
                try:
                    fixture.approve_and_admit()
                    worker = dict(worker_id=publication.PUBLISHER_WORKER_ID, participant=publication.PUBLISHER,
                        lane="publication", eligible_kinds=["publication"], profile_name=publication.PUBLISHER_PROFILE,
                        profile_digest=publication.PUBLISHER_DIGEST)
                    pool = dict(schema=scheduler.POOL_SCHEMA, variant="publication", separation_class="provider-diverse", workers=[worker])
                    scheduler.activate_pool(fixture.jobs, pool, {publication.PUBLISHER: publication.PUBLISHER_PRINCIPAL})
                    stage = next(row for row in submission.stages_of(fixture.jobs, fixture.recovery_job_id) if row["kind"] == "publication")
                    attempt = episodes.attempting(stage, episodes.live_of(fixture.jobs, stage["stage_id"]))
                    owner = _Owner(fixture.authority.authority_uuid, "fixture.owner", "principal:owner", 0, ())
                    if already_bound:
                        self.assertEqual(scheduler.reserve(fixture.jobs, attempt)["worker_id"], worker["worker_id"])
                    controls.close_worker(fixture.jobs, owner, operation_id="close-publisher", worker_id=worker["worker_id"], reason="maintenance")
                    if already_bound:
                        scheduler.release(fixture.jobs, attempt["attempt_id"], "completed")
                        correction = fixtures.successor(fixture.jobs, attempt)
                        self.assertEqual(scheduler.reserve(fixture.jobs, correction)["worker_id"], worker["worker_id"])
                    else:
                        with self.assertRaises(ContractRefusal):
                            scheduler.reserve(fixture.jobs, attempt)
                finally:
                    fixture.doCleanups()

    def test_pool_omission(self):
        import copy
        from baton_v12.job_manager import scheduler
        from tests.job_manager import test_scheduling as pools
        document = self.configured()
        attempt = self.attempt("bound")
        scheduler.reserve(self.jobs, attempt)
        controls.close_worker(self.jobs, self.owner, operation_id="close", worker_id="impl-a", reason="maintenance")
        for change in ("omit", "profile", "identity"):
            proposed = copy.deepcopy(document)
            if change == "omit":
                proposed["workers"] = [w for w in proposed["workers"] if w["worker_id"] != "impl-a"]
            elif change == "profile":
                proposed["workers"][0]["profile_digest"] = "sha256:" + "7" * 64
            else:
                proposed["workers"][0]["participant"] = "another-participant"
            with self.assertRaisesRegex(ContractRefusal, "bound/implementation"):
                scheduler.activate_pool(self.jobs, proposed, pools.principals(proposed))
        scheduler.release(self.jobs, attempt["attempt_id"], "completed")
        scheduler.reassign(self.jobs, operation_id="move", job_id="bound", role="implementation", worker_id="impl-b",
            expected_worker_id="impl-a", actor=dict(participant=self.owner.participant, principal=self.owner.principal, uid=0, authority_uuid=UUID))
        proposed = copy.deepcopy(document)
        proposed["workers"] = [w for w in proposed["workers"] if w["worker_id"] != "impl-a"]
        scheduler.activate_pool(self.jobs, proposed, pools.principals(proposed))
        self.assertEqual(scheduler.role_assignment(self.jobs, "bound", "implementation")["worker_id"], "impl-b")


class InstanceSafety(_DrainCase):
    def stop_claim(self, operation="lossless", epoch=1, ownership=None):
        from tools.fresh_attempt_ports import InstanceOwnership
        guard = ownership or InstanceOwnership(self.control, str(self.root / "workspace"))
        return controls.lossless_stop(self.jobs, self.control, self.owner, operation_id=operation,
            instance_id=self.instance_id, epoch=epoch, ownership=guard)

    def test_lossless_requires_fence_and_fresh_evidence(self):
        with self.assertRaisesRegex(ContractRefusal, "open prepare-stop"):
            self.stop_claim()
        effect = controls.begin_effect(self.jobs, dict(attempt_id="attempt", job_id="job"), "launch")
        controls.prepare_stop(self.jobs, self.owner, operation_id="stop", instance_id=self.instance_id, reason="maintenance")
        with self.assertRaisesRegex(ContractRefusal, "unsettled dispatch") as refused:
            self.stop_claim()
        self.assertEqual(refused.exception.code, "precondition")
        self.assertIsNone(self.jobs.operation_record("lossless"))
        controls.end_effect(self.jobs, effect)
        self.assertTrue(controls.safety(self.jobs, self.control)["safe_to_stop"])
        from baton_v12.worker_manager import workspaces
        writer = workspaces.admit_preparation(self.control, "preparing", "fixture host preparation")
        with self.assertRaisesRegex(ContractRefusal, "outstanding host preparation"):
            self.stop_claim()
        workspaces.release_preparation(self.control, writer, "fixture writer returned")
        receipt = self.stop_claim()
        self.assertEqual(self.stop_claim(), receipt)
        controls.resume_execution(self.jobs, self.owner, operation_id="resume", instance_id=self.instance_id, epoch=1)
        self.assertEqual(self.stop_claim(), receipt)  # historic event, not current authorization
        self.assertGreater(controls.revision(self.jobs), receipt["job_revision"])
        with self.assertRaises(ContractRefusal):
            self.stop_claim(epoch=2)
        with self.assertRaisesRegex(ContractRefusal, "open prepare-stop"):
            self.stop_claim("later")

    def test_lossless_outstanding_offer_refuses_without_effects(self):
        from tests.manager import test_offers as offers
        from baton_v12.worker_manager import AuthorityPort, certify_profile, issue_offer
        port = AuthorityPort(offers.FakeSession(), offers.fake_claim_signature)
        certify_profile(self.control, "runtime", "reference", offers.PROFILE)
        issue_offer(self.control, port, offer_id="offer", work_id=offers.WORK,
            runtime_attempt_id="offered-attempt", input_digest="sha256:" + "1" * 64,
            policy_digest="sha256:" + "2" * 64, profile_digest=offers.PROFILE,
            profile_name="reference", mint_bearer=lambda: "fixture-bearer")
        controls.prepare_stop(self.jobs, self.owner, operation_id="stop", instance_id=self.instance_id, reason="maintenance")
        with self.assertRaisesRegex(ContractRefusal, "outstanding offer"):
            self.stop_claim()
        self.assertIsNone(self.jobs.operation_record("lossless"))

    def test_lossless_uncertain_runtime_and_incomplete_context_refuse(self):
        from tests.manager import test_provider_context as context_fixture
        from tools.fresh_attempt_ports import InstanceOwnership
        case = context_fixture.Admission("test_admission_is_replayed_after_reopen_without_another_authority_read")
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.admit()
        owner = _Owner(case.jobs.authority_uuid, "fixture.owner", "principal:owner", 0, (str(case.root),))
        controls.prepare_stop(case.jobs, owner, operation_id="stop", instance_id=str(case.root), reason="maintenance")
        observed = controls.safety(case.jobs, case.control)
        self.assertTrue(any("context retention incomplete" in reason for reason in observed["blockers"]))
        self.assertTrue(any("runtime" in reason or "resource use" in reason for reason in observed["blockers"]))
        with self.assertRaisesRegex(ContractRefusal, "context retention incomplete"):
            controls.lossless_stop(case.jobs, case.control, owner, operation_id="lossless", instance_id=str(case.root),
                epoch=1, ownership=InstanceOwnership(case.control, str(case.storage)))
        self.assertIsNone(case.jobs.operation_record("lossless"))

    def test_installed_lossless_request_hands_off_to_serving_owner(self):
        import io
        import json
        import multiprocessing
        from tests.tools import test_connected_creation
        from tools import admission_control, instance
        from tools.fresh_attempt_ports import InstanceOwnership, DeploymentBinding
        fixture = test_connected_creation.ConnectedCreationCase("setUp")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.installed()
        jobs, _ = fixture.rows()
        control = ControlStore.open(fixture.owned["control_store"], incarnation="serving", clock=lambda: NOW)
        self.addCleanup(control.close)
        selector = instance.layout(fixture.state)["instance"]
        out = io.StringIO()
        self.assertEqual(admission_control.main(["prepare-stop", "--instance", selector,
            "--request-id", "stop", "--reason", "maintenance"], stream=out), 0, out.getvalue())
        deployment = DeploymentBinding(fixture.state, identity=fixture.owned)
        ownership = InstanceOwnership.of(control, deployment.configuration(), identity=fixture.owned)
        ctx = multiprocessing.get_context("fork")
        answer = ctx.Queue()
        with ownership.held():
            child = ctx.Process(target=_installed_lossless_request, args=(selector, answer))
            child.start()
            self.addCleanup(lambda: child.kill() if child.is_alive() else None)
            code, text = answer.get(timeout=30)
            child.join(30)
            self.assertEqual(child.exitcode, 0)
            self.assertEqual(code, 0, text)
            self.assertEqual(json.loads(text)["state"], "accepted")
            self.assertIsNone(jobs.operation_record("lossless"))
            self.assertTrue(admission_control.answer_lossless_requests(jobs, control))
        self.assertIsNotNone(jobs.operation_record("lossless"))
        self.assertEqual(controls.pending_lossless_stops(jobs), [])
        # The direct installed spelling replays the same committed receipt.
        out = io.StringIO()
        self.assertEqual(admission_control.main(["lossless-stop", "--instance", selector,
            "--request-id", "lossless", "--epoch", "1"], stream=out), 0, out.getvalue())
        self.assertEqual(json.loads(out.getvalue())["schema"], "baton.v12.lossless-stop/1")
        with ownership.held():
            child = ctx.Process(target=_installed_lossless_request, args=(selector, answer, "resume-execution", "resume"))
            child.start()
            self.addCleanup(lambda: child.kill() if child.is_alive() else None)
            code, text = answer.get(timeout=30)
            child.join(30)
            self.assertEqual(child.exitcode, 0)
            self.assertEqual(code, 0, text)
            self.assertEqual(json.loads(text)["state"], "accepted")
            self.assertIsNotNone(controls.execution_state(jobs)["open"])
            admission_control.answer_lossless_requests(jobs, control, resume=True)
        self.assertIsNone(controls.execution_state(jobs)["open"])

    def test_nested_dispatch_shares_one_intent_across_stop(self):
        stage = dict(attempt_id="nested-attempt", job_id="job")
        with controls.effect(self.jobs, stage, "launch"):
            controls.prepare_stop(self.jobs, self.owner, operation_id="stop", instance_id=self.instance_id, reason="maintenance")
            self.assertFalse(controls.safety(self.jobs, self.control)["safe_to_stop"])
            with controls.effect(self.jobs, stage, "launch"):
                self.assertEqual(len(controls.pending_effects(self.jobs)), 1)
        self.assertEqual(controls.pending_effects(self.jobs), [])
        self.assertEqual(len(controls._records(self.jobs._connection, controls.EFFECT_KIND)), 1)
        with self.assertRaises(ContractRefusal):
            with controls.effect(self.jobs, stage, "launch"):
                self.fail("a later call bypassed the stop fence")

    def test_later_call_is_not_hidden_by_an_old_return_receipt(self):
        stage = dict(attempt_id="again", job_id="job")
        with controls.effect(self.jobs, stage, "launch"):
            pass
        with controls.effect(self.jobs, stage, "launch"):
            controls.prepare_stop(self.jobs, self.owner, operation_id="stop", instance_id=self.instance_id, reason="maintenance")
            self.assertEqual(len(controls.pending_effects(self.jobs)), 1)
            self.assertFalse(controls.safety(self.jobs, self.control)["safe_to_stop"])
        self.assertEqual(len(controls._records(self.jobs._connection, controls.EFFECT_KIND)), 2)
        self.assertEqual(controls.pending_effects(self.jobs), [])

    def test_deferred_admit_neither_blocks_stop_nor_strands_resume(self):
        """D-r field shape: an owner-Start admit deferred (busy worker, then the stop
        fence) left its intent pending with no runtime, offer or preparation."""
        for attempt in ("attempt-004-review", "attempt-00a-implementation"):
            with self.assertRaises(ContractRefusal):
                with controls.effect(self.jobs, dict(attempt_id=attempt, job_id="job"), "admit"):
                    raise ContractRefusal("refused", "precondition", "offer not accepted yet")
        self.assertEqual(len(controls.pending_effects(self.jobs)), 2)
        controls.prepare_stop(self.jobs, self.owner, operation_id="stop", instance_id=self.instance_id, reason="maintenance")
        safety = controls.safety(self.jobs, self.control)
        self.assertEqual([one for one in safety["blockers"] if one.startswith("unsettled dispatch")], [])
        self.assertTrue(safety["safe_to_stop"], safety["blockers"])
        # Resume refused on these intents in the field; reconciliation now closes them.
        with self.assertRaisesRegex(ContractRefusal, "dispatch effects require reconciliation"):
            controls.resume_execution(self.jobs, self.owner, operation_id="early", instance_id=self.instance_id, epoch=1)
        ended = controls.reconcile_effects(self.jobs, self.control)
        self.assertEqual(sorted(one["attempt_id"] for one in ended), ["attempt-004-review", "attempt-00a-implementation"])
        self.assertEqual(controls.pending_effects(self.jobs), [])
        controls.resume_execution(self.jobs, self.owner, operation_id="resume", instance_id=self.instance_id, epoch=1)
        self.assertIsNone(controls.execution_state(self.jobs)["open"])
        # Replay is stable and the admitted attempt may be admitted again later.
        self.assertEqual(controls.reconcile_effects(self.jobs, self.control), [])
        with controls.effect(self.jobs, dict(attempt_id="attempt-004-review", job_id="job"), "admit"):
            self.assertEqual(len(controls.pending_effects(self.jobs)), 1)
        self.assertEqual(controls.pending_effects(self.jobs), [])

    def test_unobserved_launch_still_blocks_stop_and_resume(self):
        with self.assertRaises(RuntimeError):
            with controls.effect(self.jobs, dict(attempt_id="launched", job_id="job"), "launch"):
                raise RuntimeError("adapter lost")
        controls.prepare_stop(self.jobs, self.owner, operation_id="stop", instance_id=self.instance_id, reason="maintenance")
        safety = controls.safety(self.jobs, self.control)
        self.assertFalse(safety["safe_to_stop"])
        self.assertIn("unsettled dispatch: " + controls.EFFECT_KIND + ":launch:launched", safety["blockers"])
        self.assertEqual(controls.reconcile_effects(self.jobs, self.control), [])
        with self.assertRaisesRegex(ContractRefusal, "dispatch effects require reconciliation"):
            controls.resume_execution(self.jobs, self.owner, operation_id="resume", instance_id=self.instance_id, epoch=1)

    def test_missing_effect_ack_reconciles_only_positive_runtime_settlement(self):
        from unittest.mock import patch
        from tests.manager import test_claude_context as contexts
        fixture = contexts.RestoredCorrectionBoundary("test_actual_changes_requested_review_restores_only_fresh_implementation_use")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        end = controls.end_effect
        def lost(store, intent):
            if intent["action"] != "launch":
                return end(store, intent)
        with patch.object(controls, "end_effect", side_effect=lost):
            held = fixture.implemented()
        self.assertTrue(controls.pending_effects(held.job))
        # An unobserved identity has no cessation proof and remains held.
        unknown = controls.begin_effect(held.job, dict(attempt_id="unknown", job_id="job"), "launch")
        reconciled = controls.reconcile_effects(held.job, held.control)
        self.assertTrue(any(item["attempt_id"] == held.attempt_id for item in reconciled))
        self.assertEqual(controls.pending_effects(held.job), [unknown])

    def test_lossless_resume_wins_before_commit(self):
        from contextlib import contextmanager
        controls.prepare_stop(self.jobs, self.owner, operation_id="stop", instance_id=self.instance_id, reason="maintenance")
        self.assertTrue(controls.safety(self.jobs, self.control)["safe_to_stop"])
        class ResumeFirst:
            @contextmanager
            def held(guard):
                controls.resume_execution(self.jobs, self.owner, operation_id="resume", instance_id=self.instance_id, epoch=1)
                yield
        with self.assertRaisesRegex(ContractRefusal, "open prepare-stop"):
            self.stop_claim(ownership=ResumeFirst())
        self.assertIsNone(self.jobs.operation_record("lossless"))

    def test_lossless_changed_observation_refuses(self):
        from unittest.mock import patch
        controls.prepare_stop(self.jobs, self.owner, operation_id="stop", instance_id=self.instance_id, reason="maintenance")
        read = controls.safety
        def raced(*args):
            answer = read(*args)
            controls.resume_execution(self.jobs, self.owner, operation_id="resume", instance_id=self.instance_id, epoch=1)
            return answer
        with patch.object(controls, "safety", side_effect=raced):
            with self.assertRaisesRegex(ContractRefusal, "open prepare-stop"):
                self.stop_claim()
        self.assertIsNone(self.jobs.operation_record("lossless"))

    def test_lossless_request_is_durable_and_separate_from_prepare(self):
        args = dict(operation_id="lossless", instance_id=self.instance_id, epoch=1)
        with self.assertRaisesRegex(ContractRefusal, "open prepare-stop"):
            controls.request_lossless_stop(self.jobs, self.owner, **args)
        controls.prepare_stop(self.jobs, self.owner, operation_id="stop", instance_id=self.instance_id, reason="maintenance")
        request = controls.request_lossless_stop(self.jobs, self.owner, **args)
        self.assertEqual(controls.pending_lossless_stops(self.jobs), [request])
        self.jobs.close()
        self.jobs = JobStore.open(str(self.root / "jobs.sqlite3"), authority_uuid=UUID, incarnation="restart", clock=lambda: NOW)
        self.addCleanup(self.jobs.close)
        self.assertEqual(controls.request_lossless_stop(self.jobs, self.owner, **args), request)
        self.stop_claim()
        self.assertEqual(controls.pending_lossless_stops(self.jobs), [])
        self.assertEqual(len(controls._records(self.jobs._connection, controls.LOSSLESS_KIND)), 1)

    def test_stop_races(self):
        from baton_v12.job_manager import request_acceptance
        from uuid import uuid4
        request = request_acceptance.accept(self.jobs, request_id=str(uuid4()), instance_id=self.instance_id,
            project_uuid=str(uuid4()), source=str(self.root), source_commit="a" * 40,
            workflow="fixture", scope=[], intent={"statement": "retained"})
        self.assertFalse(controls.safety(self.jobs, self.control)["safe_to_stop"])
        effect = controls.begin_effect(self.jobs, dict(attempt_id="attempt", job_id="job"), "launch")
        stopped = controls.prepare_stop(self.jobs, self.owner, operation_id="stop", instance_id=self.instance_id, reason="maintenance")
        self.assertFalse(controls.safety(self.jobs, self.control)["safe_to_stop"])
        with self.assertRaises(ContractRefusal):
            controls.begin_effect(self.jobs, dict(attempt_id="other", job_id="job"), "launch")
        with self.assertRaises(ContractRefusal):
            controls.resume_execution(self.jobs, self.owner, operation_id="early", instance_id=self.instance_id, epoch=stopped["epoch"])
        controls.end_effect(self.jobs, effect)
        self.assertTrue(controls.safety(self.jobs, self.control)["safe_to_stop"])
        self.assertEqual(request_acceptance.pending(self.jobs)[0]["acceptance"], request)
        self.assertFalse(controls.safety(self.jobs, None)["safe_to_stop"])

    def test_two_process_stop_dispatch_serialization(self):
        import multiprocessing
        ctx = multiprocessing.get_context("fork")
        for first in ("stop", "dispatch"):
            go = [ctx.Event(), ctx.Event()]
            ready = [ctx.Event(), ctx.Event()]
            results = [ctx.Queue(), ctx.Queue()]
            children = [ctx.Process(target=_race_stop, args=(self.jobs.database, self.owner, self.instance_id,
                action, first, ready[index], go[index], results[index])) for index, action in enumerate(("stop", "dispatch"))]
            for child in children:
                child.start()
                self.addCleanup(lambda p=child: p.kill() if p.is_alive() else None)
            for event in ready:
                self.assertTrue(event.wait(15))
            index = 0 if first == "stop" else 1
            go[index].set()
            committed = results[index].get(timeout=15)
            self.assertEqual(committed[0], "ok", committed)
            go[1-index].set()
            later = results[1-index].get(timeout=15)
            for child in children:
                child.join(15)
                self.assertEqual(child.exitcode, 0)
            if first == "stop":
                self.assertEqual(later[0], "held")
                self.assertTrue(controls.safety(self.jobs, self.control)["safe_to_stop"])
            else:
                self.assertEqual(later[0], "ok")
                self.assertFalse(controls.safety(self.jobs, self.control)["safe_to_stop"])
                controls.end_effect(self.jobs, committed[1])
            controls.resume_execution(self.jobs, self.owner, operation_id="resume-" + first,
                instance_id=self.instance_id, epoch=controls.execution_state(self.jobs)["open"]["epoch"])

    def test_switch_retention(self):
        from baton_v12.job_manager import scheduler, schema
        from baton_v12.authority import schema as authority_schema
        from tests.job_manager import test_scheduling as pools
        document = pools.pool()
        scheduler.activate_pool(self.jobs, document, pools.principals(document))
        controls.prepare_stop(self.jobs, self.owner, operation_id="stop", instance_id=self.instance_id, reason="maintenance")
        target = dict(instance_id=self.instance_id, job_schema=schema.SCHEMA_VERSION,
            authority_schema=authority_schema.SCHEMA_VERSION, stores=dict(jobs=self.jobs.database, control=self.control.database, authority=self.authority_path),
            pool=document, principals=pools.principals(document))
        check = lambda chosen: controls.switch_readiness(self.jobs, self.control, self.authority, self.instance_id, target=chosen, authority_store=self.authority_path)
        self.assertTrue(check(target)["ready_to_switch"])
        for changed in (dict(instance_id="another-instance"), dict(stores={}), dict(job_schema=0), dict(pool={})):
            self.assertFalse(check(dict(target, **changed))["ready_to_switch"])
        self.assertFalse(check(None)["ready_to_switch"])


class RetirementSafety(WorkerClosure):
    def test_safety_and_owner_choice(self):
        from contextlib import nullcontext
        from types import SimpleNamespace
        from baton_v12.job_manager import scheduler
        from tests.job_manager import test_scheduling as pools
        self.configured()
        attempt = self.attempt("outstanding")
        scheduler.reserve(self.jobs, attempt)
        controls.close_worker(self.jobs, self.owner, operation_id="close", worker_id="impl-a", reason="maintenance")
        controls.prepare_stop(self.jobs, self.owner, operation_id="stop", instance_id=self.instance_id, reason="maintenance")
        ownership = SimpleNamespace(held=nullcontext)
        self.assertFalse(controls.worker_safety(self.jobs, None, "impl-a")["safe_to_retire"])
        with self.assertRaisesRegex(ContractRefusal, "outstanding/implementation"):
            controls.retire_worker(self.jobs, self.control, self.owner, operation_id="retire-active", worker_id="impl-a", ownership=ownership)
        scheduler.release(self.jobs, attempt["attempt_id"], "completed")
        safe = controls.worker_safety(self.jobs, self.control, "impl-a")
        self.assertTrue(safe["safe_to_reboot"])
        self.assertFalse(safe["safe_to_retire"])
        scheduler.reassign(self.jobs, operation_id="move", job_id="outstanding", role="implementation", worker_id="impl-b",
            expected_worker_id="impl-a", actor=dict(participant=self.owner.participant, principal=self.owner.principal, uid=0, authority_uuid=UUID))
        receipt = controls.retire_worker(self.jobs, self.control, self.owner, operation_id="retire", worker_id="impl-a", ownership=ownership)
        self.assertEqual(controls.retire_worker(self.jobs, self.control, self.owner, operation_id="retire", worker_id="impl-a", ownership=ownership), receipt)
        self.assertFalse(controls.allows_first_assignment(self.jobs, "impl-a"))
        self.assertEqual(scheduler.allocation_of(self.jobs, attempt["attempt_id"])["worker_id"], "impl-a")
        self.assertTrue(Path(self.jobs.database).exists())
        proposed = pools.pool("replacement")
        with self.assertRaisesRegex(ContractRefusal, "retired worker"):
            scheduler.activate_pool(self.jobs, proposed, pools.principals(proposed))


class WorkerPoolFacts(WorkerClosure):
    """03T: the status document carries every field the workers page shows."""

    def test_published_workers_carry_pool_facts_and_release_anchor(self):
        from baton_v12.job_manager import scheduler
        self.configured()
        attempt = self.attempt("outstanding")
        scheduler.reserve(self.jobs, attempt)
        safe = controls.worker_safety(self.jobs, None, "impl-a")
        self.assertEqual(safe["pool"], dict(generation=1, lane="implementation",
                         participant="baton.impl-a", profile_name="reference",
                         profile_digest=safe["pool"]["profile_digest"],
                         eligible_kinds=["implementation", "integration"], activated_at=NOW))
        self.assertNotIn("provider", safe["pool"])
        self.assertIsNone(safe["last_released_at"])
        self.assertEqual([one["reserved_at"] for one in safe["allocations"]], [NOW])
        scheduler.release(self.jobs, attempt["attempt_id"], "completed")
        safe = controls.worker_safety(self.jobs, None, "impl-a")
        self.assertEqual(safe["last_released_at"], NOW)
        self.assertEqual(safe["allocations"], [])

    def test_a_named_provider_reaches_the_published_worker(self):
        from baton_v12.job_manager import scheduler
        from tests.job_manager import test_scheduling as pools
        document = pools.pool(workers=[dict(pools.worker("impl-a", "implementation",
                                            "baton.impl-a", ["implementation"]), provider="claude"),
                                       pools.worker("review-a", "review", "baton.review-a", ["review"])])
        scheduler.activate_pool(self.jobs, document, pools.principals(document))
        self.assertEqual(controls.worker_safety(self.jobs, None, "impl-a")["pool"]["provider"], "claude")
        self.assertNotIn("provider", controls.worker_safety(self.jobs, None, "review-a")["pool"])

    def test_the_composed_status_read_publishes_the_same_fields(self):
        import json
        from baton_v12.job_manager import reading, scheduler
        self.configured()
        attempt = self.attempt("outstanding")
        scheduler.reserve(self.jobs, attempt)
        document = reading.read_status(self.jobs.database, authority_uuid=UUID, incarnation="03T-check",
                                       clock=lambda: NOW, control_store=self.control.database,
                                       authority_store=self.authority_path, instance_id=self.instance_id)
        held = document["admission_control"]
        self.assertNotIn("unavailable", held)
        workers = {worker["worker_id"]: worker for worker in held["workers"]}
        self.assertEqual(workers["impl-a"]["pool"]["lane"], "implementation")
        self.assertEqual(workers["impl-a"]["pool"]["eligible_kinds"], ["implementation", "integration"])
        self.assertEqual(workers["impl-a"]["pool"]["activated_at"], NOW)
        self.assertEqual(workers["review-a"]["pool"]["lane"], "review")
        self.assertIsNone(workers["impl-b"]["last_released_at"])
        self.assertEqual([one["reserved_at"] for one in workers["impl-a"]["allocations"]], [NOW])
        json.dumps(document)    # the publisher document stays serializable


class RestartRetention(DocumentAcceptance):
    def test_legacy_four_replay_cases(self):
        from tests.tools import test_project_job_binding as fixtures
        case = fixtures.ProjectJobBinding('test_pre_drain_creation_replay_at_three_cut_points_keeps_request')
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.test_pre_drain_creation_replay_at_three_cut_points_keeps_request()
        # Fourth case is the maintained original unbound receipt, on fresh stores.
        legacy = fixtures.ProjectJobBinding('test_original_unbound_receipt_replays_without_historical_binding')
        legacy.setUp()
        self.addCleanup(legacy.doCleanups)
        legacy.test_original_unbound_receipt_replays_without_historical_binding()

    def test_actual_serving_loop_holds_and_wakes(self):
        from tests.tools import test_creation_while_serving as fixtures
        case = fixtures.AdmissionDrainServing('test_stopped_submission_drained_restart_and_one_first_dispatch')
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.test_stopped_submission_drained_restart_and_one_first_dispatch()

    def reopen_jobs(self):
        self.jobs.close()
        self.jobs = JobStore.open(str(self.root / "jobs.sqlite3"), authority_uuid=UUID, incarnation="reopened", clock=lambda: NOW)
        self.addCleanup(self.jobs.close)

    def test_authority_conversion_preserves_historical_work_and_receipts(self):
        import contextlib
        import sqlite3
        from tools import admission_conversion, authority_conversion
        source = self.root / "old-authority.sqlite3"
        destination = self.root / "converted-authority.sqlite3"
        with Authority.create(str(source), authority_uuid=UUID) as authority:
            receipt = authority.create_work("0000000a-W99", "impl", operation_id="original")
        with contextlib.closing(sqlite3.connect(source)) as connection, connection:
            connection.execute("DROP TABLE admission_permits")
            connection.execute("DROP TABLE work_run_state")
            connection.execute("DROP TABLE work_run_history")
            connection.execute("DROP TABLE work_objective_revision")  # Job 015: schema 11 only
            connection.execute("DROP TABLE work_progress")  # Job 05N: schema 12 only
            connection.execute("UPDATE meta SET value='7' WHERE key='schema_version'")
        before = source.read_bytes()
        result = admission_conversion.convert(source, destination, kind="authority")
        self.assertEqual(result["to_version"], 9)
        # Explicit 7 -> 9 -> 10 chain: history conversion requires the retained
        # schema-18 Run store, even when this historical Work has no Run.
        runs = self.root / "historical-runs.sqlite3"
        with JobStore.open(str(runs), authority_uuid=UUID, incarnation="conversion", clock=lambda: NOW):
            pass
        with contextlib.closing(sqlite3.connect(runs)) as connection, connection:
            connection.execute("DROP TABLE run_lineage")
            connection.execute("UPDATE meta SET value='18' WHERE key='schema_version'")
        current = self.root / "current-authority.sqlite3"
        intermediate = destination.read_bytes()
        # Job 084L (schema 20, owner 2026-12-21): the schema-18 Run store step is no longer this build's converter --
        # the upgrade is `job export` / `job load` (DEP-3a) -- so the conversion refuses before writing anything.
        from tools.job_store_conversion import ConversionRefusal
        with self.assertRaisesRegex(ConversionRefusal, "wrong converter for this build") as raised:
            authority_conversion.convert_copy(destination, current, job_store=str(runs))
        # 084L2: it names the supported move as exits: export, fresh install, load (no instance here: no export argv).
        from baton_v12 import exits
        self.assertEqual([one["label"] for one in exits.exits_of(raised.exception)], ["export", "install", "load"])
        self.assertFalse(current.exists())
        self.assertEqual(destination.read_bytes(), intermediate)
        self.assertEqual(source.read_bytes(), before)
        with self.assertRaisesRegex(ValueError, "Run stores require"):
            admission_conversion.convert(source, self.root / "wrong", kind="jobs")

    def test_pending_recovery(self):
        from unittest.mock import patch
        from baton_v12.job_manager import request_acceptance, submission
        self.drain()
        # Crash after the Authority permit commits, before the local record.
        original = self.port.bind
        def lost(operands):
            original(operands)
            raise OSError("simulated crash after Authority commit")
        with patch.object(self.port, "bind", lost), self.assertRaises(OSError):
            self.submit()
        self.reopen_jobs()
        self.assertIsNotNone(controls.drain_state(self.jobs)["open"])
        result = self.submit()
        self.assertEqual(self.submit(), result)
        self.assertEqual(len(self.authority.admission_permits(self.instance_id)), 1)
        self.assertEqual(request_acceptance.pending(self.jobs), [])
        self.assertEqual(len(submission.job_rows(self.jobs)), len(self.document["jobs"]))
        for job in self.document["jobs"]:
            self.assertFalse(controls.job_underway(self.jobs, job["job_id"]))
        # Restart between resume and a second drain; the identity still replays.
        self.reopen_jobs()
        self.assertEqual(self.submit(), result)
        self.resume()
        self.drain("second-drain")
        self.assertEqual(self.submit(), result)
        self.assertEqual(len(self.authority.admission_permits(self.instance_id)), 1)

    def test_resume_once(self):
        from baton_v12.job_manager import episodes, scheduler, submission
        from tests.job_manager import test_scheduling as pools
        pool = pools.pool()
        scheduler.activate_pool(self.jobs, pool, pools.principals(pool))
        self.drain()
        self.submit()
        stage = submission.stages_of(self.jobs, "job-b")[0]
        attempt = episodes.attempting(stage, episodes.live_of(self.jobs, stage["stage_id"]))
        with self.assertRaisesRegex(ContractRefusal, "held-drain"):
            scheduler.reserve(self.jobs, attempt)
        self.assertFalse(controls.job_underway(self.jobs, "job-b"))
        resumed = self.resume()
        # Restart after resume, before the dispatching sweep; repeat the resume.
        self.reopen_jobs()
        self.assertEqual(self.resume(), resumed)
        first = scheduler.reserve(self.jobs, attempt)
        # A concurrent exact retry converges on the one allocation.
        self.assertEqual(scheduler.reserve(self.jobs, attempt)["assignment_id"], first["assignment_id"])
        self.assertTrue(controls.job_underway(self.jobs, "job-b"))
        self.assertEqual(len(scheduler.allocation_rows(self.jobs)), 1)
        # A second drain: job-b, already underway, moves between episodes
        # while job-a (never dispatched, review blocked on its dependency)
        # stays queued and visible.
        self.drain("second-drain")
        scheduler.release(self.jobs, attempt["attempt_id"], "completed")
        correction = __import__("tests.job_manager.fixtures", fromlist=["successor"]).successor(self.jobs, attempt)
        self.assertIsNotNone(scheduler.reserve(self.jobs, correction))
        held_stage = submission.stages_of(self.jobs, "job-a")[0]
        held = episodes.attempting(held_stage, episodes.live_of(self.jobs, held_stage["stage_id"]))
        with self.assertRaisesRegex(ContractRefusal, "held-drain"):
            scheduler.reserve(self.jobs, held)
        self.assertFalse(controls.job_underway(self.jobs, "job-a"))
        self.assertIn("job-a", [row["job_id"] for row in submission.job_rows(self.jobs)])
        self.resume(epoch=2, operation="resume-second")
        self.assertIsNotNone(scheduler.reserve(self.jobs, held))
        self.assertTrue(controls.job_underway(self.jobs, "job-a"))


class RequestAcceptance(ManualAcceptance):
    def test_all_intake_surfaces(self):
        from uuid import uuid4
        from baton_v12.job_manager import submission, request_acceptance
        self.drain()
        capture = self.authority.capture_work(self.owner, project_uuid=self.project, source=str(self.source),
            display_name="Queued work", objective="Retain this objective", operation_id=str(uuid4()))
        self.assertEqual(self.authority.project_work(capture["work_id"])["phase"], "parked")
        # Every intake surface completes while drained: the assigned Job IDs
        # are durably stored and readable, exact retries replay the same
        # identities, and no first dispatch occurs.
        result = self.submit()
        self.assertEqual(self.submit(), result)
        self.assertEqual([item["job_id"] for item in submission.job_rows(self.jobs)],
                         [item["job_id"] for item in self.document["jobs"]])
        for job in self.document["jobs"]:
            self.assertFalse(controls.job_underway(self.jobs, job["job_id"]))
        self.request_id = str(uuid4())
        manual = self.create_manual()
        self.assertEqual(self.create_manual(), manual)
        self.assertEqual(request_acceptance.pending(self.jobs), [])
        self.assertEqual(len(self.authority.admission_permits(self.instance_id)), 2)
        # Invalid intent still refuses through existing validation.
        from tests.job_manager import fixtures
        self.request_id = str(uuid4())
        self.document = fixtures.submission(submission_id="conflicting", jobs=[fixtures.job("job-a")])
        with self.assertRaises(ContractRefusal):
            self.submit()
        self.assertEqual(request_acceptance.status(self.jobs, self.request_id)["state"], "refused")
        # Ordinary creation completes through its retained direct and queued
        # operation, with deterministic deployment.
        from tests.job_manager import test_creation as creation_cases
        from baton_v12.job_manager import creation_requests
        fixture = creation_cases.CreationCase("setUp")
        fixture.setUp()
        try:
            owner = _Owner(UUID, "fixture.owner", "principal:owner", 0, (fixture.root,))
            controls.drain_admissions(fixture.jobs, owner, instance_id=fixture.root, operation_id="drain", reason="maintenance")
            first = fixture.created()
            self.assertEqual(fixture.created(), first)
            self.assertEqual(creation_requests.status(fixture.jobs, first["job_id"])["state"], "created")
            self.assertEqual(creation_requests.pending(fixture.jobs), [])
            self.assertEqual([row["job_id"] for row in fixture.rows()], [first["job_id"]])
            self.assertFalse(controls.job_underway(fixture.jobs, first["job_id"]))
            with Authority.open(fixture.project_admission.path) as authority:
                self.assertEqual(len(authority.admission_permits(fixture.root)), 1)
        finally:
            fixture.doCleanups()

    def recovery_fixture(self):
        from types import SimpleNamespace
        from tests.job_manager import test_fresh_attempt as fresh
        from tools.fresh_attempt_ports import WorkAuthorization
        from baton_v12.authority import drain
        from baton_v12.job_manager import fresh_attempt
        from tests.job_manager import fixtures
        identity = dict(fresh.STAND_IN, root=self.instance_id, job_store=self.jobs.database,
                        control_store=self.control.database)
        authorization = WorkAuthorization(self.authority, route="impl", identity=identity)
        authorization.recovery_association = lambda **kw: dict(self.port.nomination_source(kw["source_commit"]),
            authority_uuid=UUID, instance_id=self.instance_id)
        def permit(**operands):
            return drain.recovery_permit(self.authority._core, owner=self.owner, instance_id=self.instance_id,
                work_creation=dict(route="impl", contract="v12-assignment-1",
                    operation_id=fresh_attempt.work_operation_id(operands["job_id"])), **operands)
        authorization.admission_permit = permit
        self.authority.create_work(fixtures.WORK_A, "impl", operation_id="root-work")
        fixtures.admitted_submit(self.jobs, fixtures.submission(submission_id="prior-sub",
            jobs=[fixtures.job("prior", stages=[fixtures.stage("implementation", fixtures.WORK_A)])]))
        operations = fixtures.FakeOperations()
        operations.frozen("prior/implementation", "unable")
        def admit(**changes):
            operands = dict(prior_job_id="prior", exclusion=fresh.FakeExclusion(identity=identity),
                authorization=authorization, binding=fresh.FakeBinding(identity=identity),
                ownership=fresh.FakeOwnership(identity=identity), project_uuid=self.project, source_commit=self.commit)
            operands.update(changes)
            return fresh_attempt.admit(self.jobs, operations, **operands)
        return admit, authorization

    def test_selected_absent_recovery_work_is_atomic_and_replayable(self):
        from baton_v12.job_manager import creation, fresh_attempt, recovery_admission
        from tests.job_manager import fixtures
        from tests.job_manager import test_fresh_attempt as fresh
        admit, authorization = self.recovery_fixture()
        self.drain()
        selected = fixtures.WORK_B
        binding = fresh.FakeBinding(work_id=selected, identity=authorization.instance())
        # Recovery admission completes during drain: the fresh Job identity,
        # the selected Work and its permit all commit, and nothing dispatches.
        answer = admit(work_id=selected, binding=binding)
        self.assertEqual(answer["work"]["disposition"], "created")
        self.assertEqual(admit(work_id=selected, binding=binding), answer)
        permits = self.authority.admission_permits(self.instance_id)
        self.assertEqual(len(permits), 1)
        self.assertEqual(permits[0]["association"]["project_uuid"], self.project)
        held = creation.project_binding_of(self.jobs, "prior-retry-2")
        self.assertEqual(held["work_id"], selected)
        self.assertEqual(self.authority.work_project(selected), held)
        self.assertEqual(self.authority.work_creation(selected)["operation_id"], fresh_attempt.work_operation_id("prior-retry-2"))
        self.assertIsNone(creation.project_binding_of(self.jobs, "prior"))
        self.assertIsNone(self.authority.work_project(fixtures.WORK_A))
        self.assertEqual(recovery_admission.pending(self.jobs), [])
        self.assertFalse(controls.job_underway(self.jobs, "prior-retry-2"))

    def test_recovery_missing_association_has_no_reservation(self):
        from baton_v12.job_manager import fresh_attempt
        admit, authorization = self.recovery_fixture()
        self.drain()
        with self.assertRaisesRegex(ContractRefusal, "explicit project UUID"):
            admit(project_uuid=None, source_commit=None)
        self.assertIsNone(self.jobs.operation_record(fresh_attempt.intent_operation_id("prior-retry-2")))
        self.assertEqual(self.authority.admission_permits(self.instance_id), [])

    def test_existing_unbound_recovery_work_is_never_backfilled(self):
        from baton_v12.job_manager import creation
        from tests.job_manager import fixtures
        admit, authorization = self.recovery_fixture()
        answer = admit()
        self.assertEqual(answer["work"]["disposition"], "reused")
        self.assertIsNone(self.authority.work_project(fixtures.WORK_A))
        self.assertEqual(creation.project_binding_of(self.jobs, "prior-retry-2")["project_uuid"], self.project)
        self.assertIsNone(creation.project_binding_of(self.jobs, "prior"))

    def test_recovery_selected_work_project_conflicts_before_reservation(self):
        from uuid import uuid4
        from baton_v12.job_manager import fresh_attempt, creation
        from tests.job_manager import fixtures
        admit, authorization = self.recovery_fixture()
        other_project, other_job = str(uuid4()), str(uuid4())
        team = self.authority.catalog_project(self.project)["team_uuid"]
        self.authority.register_project(self.owner, other_project, "Other", team, str(self.source), operation_id="other-project")
        self.authority.create_project_work(self.owner, project_uuid=other_project, source=str(self.source),
            job_id=other_job, work_id=fixtures.WORK_B, request_digest="sha256:" + "a" * 64,
            route="impl", contract="v12-assignment-1", labels=(), operation_id="foreign-work", instance_id=self.instance_id)
        with self.assertRaisesRegex(ContractRefusal, "different project"):
            admit(work_id=fixtures.WORK_B)
        self.assertIsNone(self.jobs.operation_record(fresh_attempt.intent_operation_id("prior-retry-2")))
        self.assertIsNone(creation.project_binding_of(self.jobs, "prior-retry-2"))
        self.assertEqual(len(self.authority.admission_permits(self.instance_id)), 1)

    def test_recovery_project_conflict_after_reservation_names_it(self):
        from uuid import uuid4
        from tests.job_manager import fixtures
        admit, authorization = self.recovery_fixture()
        self.drain()
        # Leave an incomplete admission behind: the reservation commits, then
        # the permit reply is lost before any local record.
        permit = authorization.admission_permit
        def lost(**operands):
            raise OSError("permit reply lost")
        authorization.admission_permit = lost
        with self.assertRaises(OSError):
            admit(work_id=fixtures.WORK_B)
        authorization.admission_permit = permit
        project, job = str(uuid4()), str(uuid4())
        self.authority.register_project(self.owner, project, "Other", self.authority.catalog_project(self.project)["team_uuid"], str(self.source), operation_id="other-project")
        self.authority.create_project_work(self.owner, project_uuid=project, source=str(self.source), job_id=job,
            work_id=fixtures.WORK_B, request_digest="sha256:" + "a" * 64, route="impl", contract="v12-assignment-1",
            labels=(), operation_id="foreign-work", instance_id=self.instance_id)
        with self.assertRaisesRegex(ContractRefusal, "incomplete.*reservation prior-retry-2"):
            admit(work_id=fixtures.WORK_B)
        self.assertEqual(len(self.authority.admission_permits(self.instance_id)), 1)

    def test_bound_root_recovery_asserts_project_equality(self):
        from uuid import uuid4
        from baton_v12.job_manager import fresh_attempt
        from tests.job_manager import test_fresh_attempt as fresh
        admit, authorization = self.recovery_fixture()
        first = admit()
        # The successor now supplies its real journalled binding to the next
        # request; no host reselection or root/Work backfill is needed.
        from tests.job_manager import fixtures
        acts = fixtures.FakeOperations()
        acts.frozen("prior-retry-2/implementation", "unable")
        identity = authorization.instance()
        kwargs = dict(prior_job_id="prior-retry-2", exclusion=fresh.FakeExclusion(identity=identity),
            authorization=authorization, binding=fresh.FakeBinding(identity=identity), ownership=fresh.FakeOwnership(identity=identity))
        with self.assertRaisesRegex(ContractRefusal, "must equal the original"):
            fresh_attempt.admit(self.jobs, acts, project_uuid=str(uuid4()), **kwargs)
        second = fresh_attempt.admit(self.jobs, acts, project_uuid=self.project, **kwargs)
        self.assertEqual(second["prior_job_id"], first["job_id"])
        self.assertEqual(fresh_attempt.admit(self.jobs, acts, **kwargs), second)

    def test_validated_publication_continuation_proceeds_during_drain(self):
        from tests.job_manager import test_publication_recovery_execution as publication
        from baton_v12.authority.catalog import _Owner
        fixture = publication.PublicationExecutionCase("runTest")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.approved()
        identity = fixture.ported()["authorization"].instance()
        owner = _Owner(fixture.jobs.authority_uuid, "fixture.owner", "principal:owner", 0, ())
        controls.drain_admissions(fixture.jobs, owner, instance_id=identity["root"], operation_id="drain", reason="maintenance")
        answer = fixture.admit()
        self.assertEqual(fixture.admit(), answer)
        [permit] = fixture.authority.admission_permits(identity["root"])
        self.assertEqual(permit["schema"], "baton.v12.continuation-permit/1")
        self.assertEqual(permit["continuation"]["root"]["job_id"], fixture.job_id)

    def test_full_recovery_successor_completes_during_drain(self):
        from tests.job_manager import test_retained_recovery_admission as recovery
        fixture = recovery.RecoveryCase("runTest")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        held = fixture.delivered()
        item = fixture.read(held["key"])
        identity = recovery.CURRENT["identity"]
        owner = _Owner(fixture.AUTHORITY, "fixture.owner", "principal:owner", 0, (identity["root"],))
        controls.drain_admissions(fixture.jobs, owner, instance_id=identity["root"], operation_id="drain", reason="maintenance")
        code, admitted = fixture.decide(held["key"], item)
        self.assertEqual(code, 0, admitted)
        self.assertTrue(admitted["admitted"])
        self.assertEqual(fixture.decide(held["key"], item)[1], admitted)
        self.assertEqual(len(fixture.authority.admission_permits(identity["root"])), 1)
        self.assertFalse(controls.job_underway(fixture.jobs, admitted["successor"]["job_id"]))

    def test_review_only_continuation_uses_existing_root_during_drain(self):
        from tests.job_manager import test_retained_recovery_admission as recovery
        fixture = recovery.ReviewOnlyRecoveryNeedsExactlyValidEvidence("runTest")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.verified()
        fixture.expired()
        identity = recovery.CURRENT["identity"]
        owner = _Owner(fixture.AUTHORITY, "fixture.owner", "principal:owner", 0, (identity["root"],))
        controls.drain_admissions(fixture.jobs, owner, instance_id=identity["root"], operation_id="drain", reason="maintenance")
        (code, answer), _ = fixture.review_only()
        self.assertEqual(code, 0, answer)
        self.assertTrue(answer["admitted"])
        permits = fixture.authority.admission_permits(identity["root"])
        self.assertEqual([row["schema"] for row in permits], ["baton.v12.job-admission-permit/1", "baton.v12.continuation-permit/1"])

    def test_nominated_same_job_recovery_uses_no_new_permit(self):
        self.nominated_recovery()

    def test_retired_successor_is_not_revived_by_pending_scan(self):
        self.nominated_recovery(recovery_cut="old-reservation")

    def nominated_recovery(self, recovery_cut=None):
        from tests.job_manager import test_retained_recovery_execution as recovery
        from baton_v12.job_manager import recovery_admission
        fixture = recovery.RetainedRecoveryReachesTheIndependentReviewer("runTest")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.drain_before_recovery = True
        fixture.connected_review(managed=True, nominated=True, recovery_cut=recovery_cut)
        with Authority.open(fixture.authority_path) as authority:
            self.assertEqual(authority.admission_permits(fixture.state), fixture.permits_before_drain)
        jobs, _ = fixture.stores("after-drain-recovery")
        self.assertEqual(recovery_admission.pending(jobs), [])

    def test_continuation_boundary(self):
        from baton_v12.job_manager import episodes, scheduler, submission
        from tests.job_manager import fixtures, test_scheduling as pools
        pool = pools.pool()
        scheduler.activate_pool(self.jobs, pool, pools.principals(pool))
        fixtures.admitted_submit(self.jobs, fixtures.submission(submission_id="underway-sub",
            jobs=[fixtures.job("underway", stages=[fixtures.stage("implementation", "work:underway")])]))
        stage = submission.stages_of(self.jobs, "underway")[0]
        attempt = episodes.attempting(stage, episodes.live_of(self.jobs, stage["stage_id"]))
        scheduler.reserve(self.jobs, attempt)
        self.drain()
        # An underway Job's next episode (a correction) dispatches during
        # drain; a newly queued Job holds exactly its first dispatch.
        scheduler.release(self.jobs, attempt["attempt_id"], "completed")
        correction = fixtures.successor(self.jobs, attempt)
        self.assertIsNotNone(scheduler.reserve(self.jobs, correction))
        fixtures.admitted_submit(self.jobs, fixtures.submission(submission_id="queued-sub",
            jobs=[fixtures.job("queued-job", stages=[fixtures.stage("implementation", "work:queued")])]))
        held_stage = submission.stages_of(self.jobs, "queued-job")[0]
        held = episodes.attempting(held_stage, episodes.live_of(self.jobs, held_stage["stage_id"]))
        with self.assertRaisesRegex(ContractRefusal, "held-drain"):
            scheduler.reserve(self.jobs, held)
        self.assertFalse(controls.job_underway(self.jobs, "queued-job"))
        self.assertIn("queued-job", [row["job_id"] for row in submission.job_rows(self.jobs)])
        # Ordinary guards still apply after resume: the stop fence holds the
        # reservation even once the drain epoch is closed.
        self.resume()
        controls.prepare_stop(self.jobs, self.owner, operation_id="stop", instance_id=self.instance_id, reason="maintenance")
        with self.assertRaisesRegex(ContractRefusal, "execution held"):
            scheduler.reserve(self.jobs, held)
        controls.resume_execution(self.jobs, self.owner, operation_id="execute", instance_id=self.instance_id, epoch=1)
        self.assertIsNotNone(scheduler.reserve(self.jobs, held))


class JobBetweenPhases(ManualAcceptance):
    def test_ordinary_review_correction_and_internal_integration_during_drain(self):
        from tests.tools import test_stage_execution as fixtures
        case = fixtures.TwoBoundJobsTraverseServingAndCorrection('test_an_accepted_job_integrates_and_hands_off_inside_a_two_job_pool')
        case.setUp()
        self.addCleanup(case.doCleanups)
        held = case.coding()
        owner = _Owner(held.job.authority_uuid, 'fixture.owner', 'fixture-owner', 0, ())
        controls.drain_admissions(held.job, owner, instance_id=str(case.root), operation_id='ordinary-drain', reason='fixture')
        case.produced(held, 'job-a', held.first, "print('first proposal')\n")
        case.drive_job(held.job, held.composed, 'job-a', 'review', 'waiting')
        reviewer = case.one_attempt_of(held.composed, 'review-worker')
        case.review_turn(held, 'job-a', reviewer, 'changes-requested')
        case.drive_job(held.job, held.composed, 'job-a', 'implementation', 'waiting')
        corrected = case.one_attempt_of(held.composed, 'implementation-worker', exclude=[held.first])
        case.produced(held, 'job-a', corrected, "print('the first job answered')\n# corrected\n")
        case.drive_job(held.job, held.composed, 'job-a', 'review', 'waiting')
        next_review = case.one_attempt_of(held.composed, 'review-worker', exclude=[reviewer])
        case.review_turn(held, 'job-a', next_review, 'accepted')
        case.drive_job(held.job, held.composed, 'job-a', 'review', 'completed')
        case.accepted(held, 'job-b', 'implementation-worker-b', 'review-worker-b', held.second,
                      "print('the second job answered')\n", edits={'feature.py': case.B_FEATURE, 'feature_check.py': case.B_CHECK})
        case.drive_job(held.job, held.composed, 'job-a', 'integration', 'integrating')
        attempt = case.attempted(held.job, 'job-a/integration')['attempt_id']
        self.assertEqual(case.integration_turn(held, attempt), 0)
        case.engine.stopped = True
        report = case.tick(held)
        ended = [one for one in report['spoken'] if one['stage_id'] == 'job-a/integration']
        self.assertEqual(ended[0]['detail']['outcome'], 'integrated', ended)
        self.assertEqual(case.drive_job(held.job, held.composed, 'job-a', 'integration', 'completed', ticks=4),
                         dict(implementation='completed', review='completed', integration='completed'))
        self.assertIsNotNone(controls.drain_state(held.job)['open'])

    def test_internal_work(self):
        self.test_manual_selected_and_new_phases_continue_during_drain()


def _race_stop(path, owner, instance_id, action, suffix, ready, go, results):
    try:
        with JobStore.open(path, authority_uuid=UUID, incarnation="race-" + action, clock=lambda: NOW) as jobs:
            ready.set()
            if not go.wait(15):
                raise RuntimeError("race barrier timed out")
            if action == "stop":
                value = controls.prepare_stop(jobs, owner, operation_id="stop-" + suffix, instance_id=instance_id, reason="maintenance")
            else:
                value = controls.begin_effect(jobs, dict(attempt_id="attempt-" + suffix, job_id="job"), "launch")
            results.put(("ok", value))
    except ContractRefusal as refusal:
        results.put(("held", str(refusal)))
    except BaseException as failure:
        results.put(("error", repr(failure)))


def _race_dispatch(path, owner, instance_id, attempt, action, suffix, ready, go, result):
    """Independent process; real SQLite arbitration, deterministic barrier."""
    try:
        with JobStore.open(path, authority_uuid=UUID, incarnation="race-" + action, clock=lambda: NOW) as jobs:
            ready.set()
            if not go.wait(15):
                raise RuntimeError("race barrier timed out")
            if action == "drain":
                answer = controls.drain_admissions(jobs, owner, instance_id=instance_id,
                                                   operation_id="drain-" + suffix, reason="maintenance")
            else:
                from baton_v12.job_manager import scheduler
                answer = scheduler.reserve(jobs, attempt)
            result.put(("ok", dict(answer)))
    except ContractRefusal as refusal:
        result.put(("held" if "held-drain" in str(refusal) else refusal.code, str(refusal)))
    except Exception as exc:
        result.put((getattr(exc, "code", type(exc).__name__), str(exc)))


class ConcurrentSubmission(DocumentAcceptance):
    def test_drain_race(self):
        import multiprocessing
        from baton_v12.job_manager import episodes, scheduler, submission
        from tests.job_manager import test_scheduling as pools
        pool = pools.pool()
        scheduler.activate_pool(self.jobs, pool, pools.principals(pool))
        self.submit()
        ctx = multiprocessing.get_context("fork")
        # Both drain/first-dispatch-reservation orders, decided by real SQLite
        # arbitration in the one owning store.
        for epoch, (first, job_name) in enumerate((("drain", "job-b"), ("dispatch", "job-a")), start=1):
            stage = submission.stages_of(self.jobs, job_name)[0]
            attempt = dict(episodes.attempting(stage, episodes.live_of(self.jobs, stage["stage_id"])))
            ready = [ctx.Event(), ctx.Event()]
            go = [ctx.Event(), ctx.Event()]
            results = [ctx.Queue(), ctx.Queue()]
            processes = [ctx.Process(target=_race_dispatch, args=(self.jobs.database, self.owner,
                self.instance_id, attempt, action, first, ready[n], go[n], results[n]))
                for n, action in enumerate(("drain", "dispatch"))]
            for process in processes:
                process.start()
                self.addCleanup(lambda p=process: p.kill() if p.is_alive() else None)
            for event in ready:
                self.assertTrue(event.wait(15))
            index = 0 if first == "drain" else 1
            go[index].set()
            initial = results[index].get(timeout=15)
            self.assertEqual(initial[0], "ok", initial)
            go[1-index].set()
            second = results[1-index].get(timeout=15)
            for process in processes:
                process.join(15)
                self.assertEqual(process.exitcode, 0)
            if first == "drain":
                # The drain committed first: the stale pre-drain read cannot
                # dispatch, and the Job stays queued until resume.
                self.assertEqual(second[0], "held", second)
                self.assertFalse(controls.job_underway(self.jobs, job_name))
                self.resume(epoch=epoch, operation="resume-race-" + str(epoch))
                reserved = scheduler.reserve(self.jobs, attempt)
                self.assertEqual(scheduler.reserve(self.jobs, attempt)["assignment_id"], reserved["assignment_id"])
            else:
                # The reservation committed first: the Job is underway and the
                # later drain cannot revoke it.
                self.assertEqual(second[0], "ok", second)
                self.assertTrue(controls.job_underway(self.jobs, job_name))
                self.assertEqual(scheduler.allocation_of(self.jobs, attempt["attempt_id"])["assignment_id"],
                                 initial[1]["assignment_id"])
        self.assertEqual(len([row for row in scheduler.allocation_rows(self.jobs)]), 2)

    def test_nomination_election_commits_during_drain(self):
        from uuid import uuid4
        self.authority.add_route_handler("impl", "fixture.worker")
        capture = self.authority.capture_work(self.owner, project_uuid=self.project, source=str(self.source),
            display_name="Nomination", objective="Finish selected work", operation_id=str(uuid4()))
        job_id = str(uuid4())
        operands = dict(capture=capture, instance_id=self.instance_id, source=str(self.source), job_id=job_id,
            request_digest="sha256:" + "a" * 64, route="impl", producers=["fixture.worker"])
        self.drain()
        # Election, activation and the permit all commit during drain; only
        # the elected Job's first dispatch waits for resume.
        selected = self.authority.reserve_work_job(self.owner, **operands)
        self.assertEqual(self.authority.reserve_work_job(self.owner, **operands), selected)
        activated = self.authority.activate_work_job(self.owner, selected)
        self.assertEqual(self.authority.activate_work_job(self.owner, selected), activated)
        with self.assertRaisesRegex(Refusal, "already selected"):
            self.authority.reserve_work_job(self.owner, **dict(operands, job_id=str(uuid4())))
        self.assertEqual(len(self.authority.admission_permits(self.instance_id)), 1)

    def test_lost_reply(self):
        from unittest.mock import patch
        from baton_v12.job_manager import request_acceptance, submission
        original = request_acceptance.accept
        def lose(*args, **kwargs):
            original(*args, **kwargs)
            raise OSError("acceptance reply lost")
        self.drain()
        with patch.object(request_acceptance, "accept", lose), self.assertRaises(OSError):
            self.submit()
        first = request_acceptance.pending(self.jobs)[0]["acceptance"]
        original_bind = self.port.bind
        def lose_permit(operands):
            original_bind(operands)
            raise OSError("permit reply lost")
        with patch.object(self.port, "bind", lose_permit), self.assertRaises(OSError):
            self.submit()
        self.jobs.close()
        self.jobs = JobStore.open(str(self.root / "jobs.sqlite3"), authority_uuid=UUID, incarnation="lost-reply", clock=lambda: NOW)
        self.addCleanup(self.jobs.close)
        # The exact retry finishes the one request, Work and permit while the
        # drain stays open, and the member Job IDs replay unchanged.
        answer = self.submit()
        self.assertEqual(self.submit(), answer)
        self.assertEqual(len(self.authority.admission_permits(self.instance_id)), 1)
        self.assertEqual(request_acceptance.status(self.jobs, self.request_id)["acceptance"], first)
        self.assertEqual([item["job_id"] for item in submission.job_rows(self.jobs)],
                         [item["job_id"] for item in self.document["jobs"]])
        self.assertIsNotNone(controls.drain_state(self.jobs)["open"])
        for job in self.document["jobs"]:
            self.assertFalse(controls.job_underway(self.jobs, job["job_id"]))


class ContextReuse(unittest.TestCase):
    def test_same_instance_resume(self):
        self.resume_context()

    def test_missing_retained_generation_holds_without_a_fresh_session(self):
        self.resume_context(damaged=True)

    def resume_context(self, damaged=False):
        import json
        from unittest.mock import patch
        from tests.manager import test_claude_context as contexts
        from tests.job_manager import fixtures
        from baton_v12.worker_manager import provider_context, attempts, launch
        # The existing fixture runs a real adapter subprocess which reads and
        # updates a private marker, with only OCI/provider behavior simulated.
        fixture = contexts.RestoredCorrectionBoundary("test_actual_changes_requested_review_restores_only_fresh_implementation_use")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        held = fixture.implemented()
        owner = _Owner(held.job.authority_uuid, "fixture.owner", "principal:owner", 0, (fixture.source,))
        identity = fixture.root
        first = provider_context.context_invocation_of(held.control, held.attempt_id)
        self.assertEqual(attempts.attempt_runtime_of(held.control, held.attempt_id)["execution_runtime"], "destroyed")
        controls.drain_admissions(held.job, owner, instance_id=identity, operation_id="drain", reason="maintenance")
        controls.prepare_stop(held.job, owner, operation_id="stop", instance_id=identity, reason="restart")
        before = len(fixture.engine.starts)
        from baton_v12.job_manager import sweep
        sweep(held.job, held.composed, now=NOW)
        self.assertEqual(len(fixture.engine.starts), before)
        job, control, composed = fixture.reopen(held.job, held.control, held.composed)
        self.assertIsNotNone(controls.drain_state(job)["open"])
        self.assertIsNotNone(controls.execution_state(job)["open"])
        controls.resume_execution(job, owner, operation_id="resume-execution", instance_id=identity, epoch=1)
        # Intake remains drained throughout the admitted correction.
        fixture.drive(job, composed, "review", "waiting")
        reviewer = fixture.only_attempt(composed, "review")
        self.assertEqual(fixture.turn(control, "review", reviewer, fixture.mounted(composed, "review", reviewer),
            edits={"review-report.json": json.dumps(dict(schema="baton.review-report/1", verdict="changes-requested", findings=fixture.FINDINGS))}), 0)
        if damaged:
            receipt = fixture.context_root / first["context_id"] / "generations" / "1" / "manifest"
            receipt.parent.chmod(0o700)  # Deliberate corruption of disposable custody.
            receipt.unlink()
            for _ in range(12):
                sweep(job, composed, now=NOW)
            self.assertEqual(len(fixture.calls.read_text().splitlines()), 1)
            self.assertEqual(provider_context.context_of(control, first["context_id"])["status"], "held")
            self.assertIsNotNone(controls.drain_state(job)["open"])
            return
        fixture.drive(job, composed, "implementation", "waiting", ticks=12)
        prepared = fixture.worker_of(composed, "implementation").stage._prepared
        [second] = [one for one in prepared if one != held.attempt_id]
        restored = provider_context.context_invocation_of(control, second)
        self.assertEqual(restored["mode"], "restore")
        for key in ("context_id", "conversation_id"):
            self.assertEqual(restored[key], first[key])
        for key in ("attempt_id", "use_id", "invocation_id", "delivery_digest"):
            self.assertNotEqual(restored[key], first[key])
        self.assertEqual(fixture.turn(control, "implementation", second, fixture.mounted(composed, "implementation", second), edits={"harness.py": "print('correction')\n"}), 0)
        fixture.drive(job, composed, "implementation", "completed")
        calls = [json.loads(line) for line in fixture.calls.read_text().splitlines()]
        self.assertEqual([call["restored"] for call in calls], [False, True])
        self.assertIn("--resume", calls[1]["argv"])
        self.assertIn(fixture.FINDINGS, calls[1]["argv"][-1])
        self.assertIsNotNone(controls.drain_state(job)["open"])


def _installed_lossless_request(selector, answer, command="lossless-stop", operation="lossless"):
    import io
    from tools import admission_control
    out = io.StringIO()
    code = admission_control.main([command, "--instance", selector,
        "--request-id", operation, "--epoch", "1"], stream=out)
    answer.put((code, out.getvalue()))
