"""Wait-state fixtures: real stores/scheduler/publication, simulated provider boundary."""
import copy
import json
import subprocess
from pathlib import Path

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import projection, scheduler, status
from baton_v12.job_manager import manager, read_snapshot
from tests.job_manager import fixtures, test_scheduling as scheduling
from tests.tools import test_job_tui as tui, test_native_handoffs as native
from tools import job_observation, job_tui, job_viewer, stack


class WaitStates(scheduling.PoolCase, tui.Case):
    def publish(self, doc):
        settings = {"BATON_V12_JOB_STORE": self.job_path,
                    "BATON_V12_CONTROL_STORE": self.control_path,
                    "BATON_V12_AUTHORITY_UUID": fixtures.UUID}
        def manager_status(argv, **kwargs):
            self.assertIn("status", argv)
            return subprocess.CompletedProcess(argv, 0, json.dumps(doc), "")
        self.assertTrue(stack.publish_once(self.root, settings, runner=manager_status))
        published = json.loads(stack.snapshot_path(self.root).read_bytes())
        self.assertEqual(published["jobs"], doc["jobs"])
        return published

    def surfaces(self, doc, job_id, headline, reason, detail):
        published = self.publish(doc)
        before = copy.deepcopy(published)
        session = tui.Case.session(self, published)
        self.addCleanup(session.close)
        tui.read(session)
        while session.state.job_id != job_id:
            session.key("down")
        index = self.selected_line(session, columns=180)
        self.assertIn(headline, index)
        self.assertIn(reason, index)
        # The reason must also fit the ordinary index width.
        self.assertIn(reason, self.selected_line(session, columns=100))
        session.key("open")
        detail_text = self.text(session, rows=160, columns=220)
        for word in detail:
            self.assertIn(word, detail_text)
        snapshot = job_viewer.Snapshot(published, received_at=0)
        text = "\n".join(job_viewer.render_list(snapshot, now=0, wall_now=tui.EPOCH))
        job_line = next(line for line in text.splitlines() if line.startswith("JOB ") and job_id in line)
        self.assertIn(headline, job_line)
        self.assertIn(reason, job_line)
        for word in detail:
            self.assertIn(word, text)
        self.assertEqual(published, before)
        return published

    def capacity_fixture(self):
        self.activate(scheduling.pool(workers=[scheduling.worker("one", "review", "baton.review", ["review"])]))
        first, second = self.attempts([
            fixtures.job("busy", stages=[fixtures.stage("review", "work:busy")]),
            fixtures.job("waiting", stages=[fixtures.stage("review", "work:waiting")])])
        scheduler.reserve(self.jobs, first)
        return first, second

    def test_capacity_wait_in_status_publisher_and_tui_then_release(self):
        first, second = self.capacity_fixture()
        # An actual failed reservation supplies the live deferral, not a text classifier.
        with self.assertRaises(ContractRefusal) as caught:
            scheduler.reserve(self.jobs, second)
        manager._defer(self.jobs, dict(second, act="admit"), dict(category=caught.exception.category,
            code=caught.exception.code, message=caught.exception.message))
        before = self.jobs._connection.total_changes
        doc = status(self.jobs, fixtures.FakeOperations(), observed_at=tui.NOW)
        stage = doc["jobs"][1]["stages"][0]
        self.assertEqual(stage["state"], "queued")
        self.assertEqual(stage["capacity_wait"]["state"], "WAITING")
        self.assertTrue(stage["deferral"][0]["outstanding"])
        self.surfaces(doc, "waiting", "WAITING", "admit:", ["WAITING", "Deferral: admit:", caught.exception.message])
        scoped = status(self.jobs, fixtures.FakeOperations(), observed_at=tui.NOW, job_ids=["waiting"])
        self.assertEqual(scoped["jobs"][0]["stages"][0]["capacity_wait"], stage["capacity_wait"])
        self.assertEqual(self.jobs._connection.total_changes, before)
        # Fixture settlement: changing the actual allocation, without clearing the
        # old deferral, proves diagnostic text cannot keep the WAITING state alive.
        self.jobs._connection.execute("UPDATE stage_allocations SET allocation_state='released', release_reason='fixture-settled', released_at=? WHERE assignment_id=?", (fixtures.NOW, first["attempt_id"]))
        fresh = status(self.jobs, fixtures.FakeOperations(), observed_at=tui.NOW)
        job = next(job for job in fresh["jobs"] if job["job_id"] == "waiting")
        self.assertIsNone(job["stages"][0]["capacity_wait"])
        self.assertEqual(job_observation.job_view(fresh, job)["headline"], "QUEUED")

    def test_capacity_eligibility_and_recovery_are_not_guessed_from_prose(self):
        first, second = self.capacity_fixture()
        for source in (self.jobs, read_snapshot.load(self.jobs, ["waiting"])):
            self.assertEqual(scheduler.capacity_wait(source, second)["state"], "WAITING")
        self.jobs._connection.execute("UPDATE stage_allocations SET allocation_state='recovery-required', recovery_required_at=? WHERE assignment_id=?", (fixtures.NOW, first["attempt_id"],))
        self.assertIsNone(scheduler.capacity_wait(read_snapshot.load(self.jobs), second))
        self.assertIsNone(scheduler.capacity_wait(self.jobs, dict(second, profile_digest="sha256:" + "f" * 64)))
        doc = tui.document(tui.queued_job("plain"))
        doc["jobs"][0]["stages"][0]["deferral"] = [dict(outstanding=True, act="admit", message="every capacity is reserved", attempt_id="other", episode=0)]
        self.assertEqual(tui.seen(doc, "plain")["headline"], "QUEUED")

    def test_live_deferral_in_all_surfaces_and_settled_history_not_on_index(self):
        doc = tui.document(tui.running_job("live"))
        stage = doc["jobs"][0]["stages"][0]
        stage["deferral"] = [dict(outstanding=True, act="exchange", message="provider acknowledgement pending",
                                  attempt_id=stage["attempt_id"], episode=1),
                             dict(outstanding=False, act="admit", message="old capacity refusal", attempt_id="old", episode=0)]
        self.surfaces(doc, "live", "PROGRESS", "exchange: provider acknowledgement pending",
                      ["Deferral: exchange: provider acknowledgement pending"])
        view = tui.seen(doc, "live")
        self.assertNotIn("old capacity refusal", json.dumps(view))
        stage["deferral"][0]["outstanding"] = False
        self.assertEqual(job_observation.index_reason(tui.seen(doc, "live")), "")
        stage["deferral"] = [dict(outstanding=True, act="conclude", message="prior ending needs settlement", attempt_id="older", episode=0)]
        self.assertIn("older", "\n".join(tui.seen(doc, "live")["phases"][0]["facts"]))

    def test_answered_manual_request_names_owner_start_and_command(self):
        # Current implementation was admitted before takeover: its old gate is
        # open, but the next invocation is not authorized by that old admission.
        implementation = dict(stage=dict(job_id="00N"), state="awaiting-answer", manual_takeover={"operation_id": "take"},
                              handoff={"message_id": "finding-request"}, continuation=None)
        review = dict(stage=dict(job_id="00N"), state="answered", answer={"request_id": "finding-request", "disposition": "answer"})
        entries = {"implementation": implementation, "review": review}
        self.assertTrue(projection._owner_start_after_answer(implementation, entries))
        job = tui.queued_job("00N")
        job["control_mode"] = "MANUAL"
        job["stages"][0].update(state="awaiting-answer", owner_start_required=projection._owner_start_after_answer(implementation, entries))
        job["stages"].append(dict(stage_id="00N/review", kind="review", state="answered", gates=[], episodes=[]))
        command = "run start-phase 00N --instance <instance> --phase implementation"
        self.surfaces(tui.document(job), "00N", "DECISION", "Owner Start required", ["Owner Start required", command])
        for changed in (dict(review, answer=dict(request_id="another", disposition="answer")),
                        dict(review, answer=dict(request_id="finding-request", disposition="escalate"))):
            self.assertFalse(projection._owner_start_after_answer(implementation, dict(entries, review=changed)))
        for changed in (dict(implementation, manual_takeover=None), dict(implementation, owner_start_pending=[{}]),
                        dict(implementation, continuation={"message_id": "continued"})):
            self.assertFalse(projection._owner_start_after_answer(changed, dict(entries, implementation=changed)))
        job["stages"][0]["owner_start_pending"] = [{}]
        self.assertEqual(job_observation.decision_actions(job, tui.seen(tui.document(job), "00N")["phases"]), [])


class AnsweredManualJob(native.HandoffJobCase, tui.Case):
    publish = WaitStates.publish
    surfaces = WaitStates.surfaces

    def test_real_finding_answer_waits_for_owner_start_in_all_surfaces(self):
        import os
        from baton_v12 import native_handoff
        from baton_v12.job_manager import manual_takeover, sweep
        held = self.answered(self.yielded(native_handoff.FINDING_KIND))
        authority = self.authority()
        authority.grant_capability(native.OWNER, "start-phase", scope=authority.project_work(self.work)["scope"])
        manual_takeover.take(held.job, authority, "job-a", operation_id="manual-after-answer", actor=dict(
            authority_uuid=authority.authority_uuid, participant=native.OWNER,
            principal=authority.principal_of(native.OWNER), uid=os.getuid()))
        for _ in range(8):
            sweep(held.job, held.composed, now=fixtures.NOW)
        doc = status(held.job, held.composed, observed_at=tui.NOW)
        self.assertEqual(doc["jobs"][0]["control_mode"], "MANUAL")
        request, answer = self.messages()
        self.assertEqual(request["kind"], native_handoff.FINDING_KIND)
        self.assertEqual(answer["reply_to"], request["message_id"])
        command = "run start-phase job-a --instance <instance> --phase implementation"
        self.surfaces(doc, "job-a", "DECISION", "Owner Start required", ["Owner Start required", command])


class ImpossibleAdmission(scheduling.PoolCase, tui.Case):
    """05B (owner 2026-12-16): QUEUED means waiting for a resource that can
    become available. A ready phase the frozen filters leave no worker for is
    an owner DECISION naming the filter and the exits, in every surface."""
    publish = WaitStates.publish
    surfaces = WaitStates.surfaces

    def pool_of(self, reviewers):
        workers = [dict(scheduling.worker("impl-claude", "implementation", "baton.impl-claude", ["implementation"]),
                        provider="claude", profile_name="implementation-claude")]
        for worker_id, provider in reviewers:
            workers.append(dict(scheduling.worker(worker_id, "review", "baton." + worker_id, ["review"]),
                                provider=provider, profile_name="review-" + provider))
        return scheduling.pool(workers=workers)

    def shape(self, review_profiles=("review-claude",), reviewers=(("review-claude", "claude"), ("review-codex-1", "codex"),
                                                                   ("review-codex-2", "codex")), job_id="04D", extra=()):
        """The 04D shape: implementation done on Claude, review frozen to a Claude
        profile with required provider diversity, codex reviewers in the pool."""
        self.activate(self.pool_of(reviewers))
        review = fixtures.stage("review", "work:" + job_id, profile_name=review_profiles[0])
        review["eligible_profiles"] = [dict(profile_name=name, profile_digest=review["profile_digest"]) for name in review_profiles]
        review["provider_diversity"] = "required"
        jobs = [fixtures.job(job_id, stages=[fixtures.stage("implementation", "work:" + job_id, profile_name="implementation-claude"), review]),
                *extra]
        fixtures.admitted_submit(self.jobs, fixtures.submission(jobs=jobs))
        implementation = self.attempting(self.jobs, job_id + "/implementation")
        done = scheduler.reserve(self.jobs, implementation)
        self.assertEqual(done["worker_id"], "impl-claude")
        scheduler.release(self.jobs, implementation["attempt_id"], "completed")
        return self.attempting(self.jobs, job_id + "/review")

    def stage_of(self, doc, job_id, kind="review"):
        job = next(one for one in doc["jobs"] if one["job_id"] == job_id)
        return next(stage for stage in job["stages"] if stage["kind"] == kind)

    def test_stored_04d_shape_is_a_decision_with_cause_and_fix_in_every_surface(self):
        review = self.shape()
        # The deferral 04D carries from before this build, verbatim: the
        # classification is derived on read, not from this prose.
        manager._defer(self.jobs, dict(review, act="admit"), dict(category="refused", code="precondition",
                       message="bound worker or required independent provider unavailable"))
        doc = status(self.jobs, fixtures.FakeOperations(), observed_at=tui.NOW)
        stage = self.stage_of(doc, "04D")
        self.assertEqual(stage["state"], "queued")
        self.assertIsNone(stage["capacity_wait"])
        impossible = stage["admission_impossible"]
        self.assertEqual((impossible["state"], impossible["filter"]), ("DECISION", "provider-diversity"))
        self.assertIn("implementer runs vendor anthropic", impossible["cause"])
        self.assertIn("(review-claude) runs vendor anthropic", impossible["cause"])
        view = tui.seen(doc, "04D")
        self.assertEqual(view["headline"], "DECISION")
        self.assertIn("Cannot be admitted as frozen: provider diversity is required", view["headline_reason"])
        self.assertNotIn("QUEUED", json.dumps(view))
        phase = next(one for one in view["phases"] if one["kind"] == "review")
        self.assertEqual(phase["row_position"], "DECISION; cannot be admitted as frozen")
        self.assertNotIn("admission unknown", phase["position"])
        row = job_observation.shared_job_view(doc, dict(job_word="ACTIVE", acting_run=doc["jobs"][0], observation_state="available"))
        self.assertEqual(row["run_word"], "DECISION")
        commands = [action["command"] for action in row["next_actions"]]
        self.assertTrue(any(command.startswith("job cancel work:04D --reason <reason>")
                            and "; job create --project <project>" in command and "--review-profile <profile-of-another-provider> --schedule" in command
                            for command in commands), commands)
        self.assertIn("--provider-diversity preferred in place of --review-profile", view["headline_reason"])
        self.assertIn("replace-run reuses this Run's frozen selection", view["headline_reason"])
        self.surfaces(doc, "04D", "DECISION", "never admitted: no other-provider worker",
                      ["Cannot be admitted as frozen", "implementer runs vendor anthropic", "job cancel work:04D", "job create --project <project>", "--review-profile"])
        # The scheduler's own refusal now says the same, not the conflated text.
        with self.assertRaises(ContractRefusal) as caught:
            scheduler.reserve(self.jobs, review)
        self.assertIn("can never be admitted as frozen", caught.exception.message)
        self.assertFalse(caught.exception.durable)

    def test_transient_busy_reviewer_waits_and_then_is_queued(self):
        busy = [fixtures.job(name, stages=[fixtures.stage("review", "work:" + name, profile_name="review-codex")]) for name in ("busy-1", "busy-2")]
        review = self.shape(review_profiles=("review-codex",), extra=busy)
        held = [scheduler.reserve(self.jobs, self.attempting(self.jobs, name + "/review")) for name in ("busy-1", "busy-2")]
        self.assertEqual({one["worker_id"] for one in held}, {"review-codex-1", "review-codex-2"})
        # Eligible codex reviewers exist and are only busy: a wait, never a decision.
        self.assertIsNone(scheduler.admission_impossible(self.jobs, review))
        with self.assertRaises(ContractRefusal) as caught:
            scheduler.reserve(self.jobs, review)
        self.assertIn("every effective worker/principal capacity is reserved", caught.exception.message)
        doc = status(self.jobs, fixtures.FakeOperations(), observed_at=tui.NOW)
        stage = self.stage_of(doc, "04D")
        self.assertEqual(stage["capacity_wait"]["state"], "WAITING")
        self.assertNotIn("admission_impossible", stage)
        self.assertEqual(tui.seen(doc, "04D")["headline"], "WAITING")
        run = next(one for one in doc["jobs"] if one["job_id"] == "04D")
        # The Run word no longer falls through to QUEUED for a capacity wait.
        self.assertEqual(job_observation.shared_job_view(doc, dict(job_word="ACTIVE", acting_run=run, observation_state="available"))["run_word"], "WAITING")
        scheduler.release(self.jobs, held[0]["assignment_id"], "completed")
        fresh = status(self.jobs, fixtures.FakeOperations(), observed_at=tui.NOW)
        self.assertNotIn("admission_impossible", self.stage_of(fresh, "04D"))
        self.assertEqual(tui.seen(fresh, "04D")["headline"], "QUEUED")

    def test_mixed_provider_profiles_admit_the_other_provider(self):
        review = self.shape(review_profiles=("review-claude", "review-codex"))
        self.assertIsNone(scheduler.admission_impossible(self.jobs, review))
        self.assertIn(scheduler.reserve(self.jobs, review)["worker_id"], ("review-codex-1", "review-codex-2"))

    def test_only_eligible_reviewer_removed_from_the_pool_is_a_decision(self):
        # Its account cannot be removed while a worker delivers it, so removal
        # means `pool remove-worker` first: a new generation without it. No
        # worker exists that could free up, so this is not QUEUED.
        review = self.shape(review_profiles=("review-codex",), reviewers=(("review-claude", "claude"), ("review-codex-1", "codex")))
        self.activate(self.pool_of((("review-claude", "claude"),)))
        impossible = scheduler.admission_impossible(self.jobs, review)
        self.assertEqual(impossible["filter"], "profile")
        self.assertIn("no review worker in the active pool carries its frozen profile (review-codex)", impossible["cause"])
        self.assertTrue(impossible["fixes"][0].startswith("pool add-worker"))
        doc = status(self.jobs, fixtures.FakeOperations(), observed_at=tui.NOW)
        self.assertEqual(tui.seen(doc, "04D")["headline"], "DECISION")

    def test_only_eligible_reviewer_closed_or_retired_is_a_decision(self):
        from baton_v12.authority.catalog import _Owner
        from baton_v12.job_manager import admission_drain
        from unittest import mock
        review = self.shape(review_profiles=("review-codex",), reviewers=(("review-claude", "claude"), ("review-codex-1", "codex")))
        owner = _Owner(fixtures.UUID, "fixture.owner", "principal:owner", 0, (str(self.root),))
        admission_drain.close_worker(self.jobs, owner, operation_id="close", worker_id="review-codex-1", reason="maintenance")
        impossible = scheduler.admission_impossible(self.jobs, review)
        self.assertEqual(impossible["filter"], "closed-workers")
        self.assertTrue(impossible["fixes"][0].startswith("pool reopen-worker review-codex-1 --instance <instance>"))
        doc = status(self.jobs, fixtures.FakeOperations(), observed_at=tui.NOW)
        self.assertEqual(tui.seen(doc, "04D")["headline"], "DECISION")
        # Retirement is permanent (it needs closure first): no reopen is offered.
        state = admission_drain.worker_state
        with mock.patch.object(admission_drain, "worker_state", lambda store, worker: dict(state(store, worker), retired=True)):
            retired = scheduler.admission_impossible(self.jobs, review)
        self.assertEqual(retired["filter"], "retired-workers")
        self.assertFalse(any("reopen" in fix for fix in retired["fixes"]))

    def test_every_named_fix_parses_through_the_installed_parsers(self):
        """05B review: each command a decision or the creation refusal names
        is one the installed router and the leaf's own parser accept as
        written (required options, values, choices, J/R placement)."""
        from tests.tools import test_cli_help as cli
        from tools.creation_ports import DeploymentDerivation
        review = self.shape()
        impossible = scheduler.admission_impossible(self.jobs, review)
        doc = status(self.jobs, fixtures.FakeOperations(), observed_at=tui.NOW)
        shown = job_observation.impossible_commands(impossible, next(one for one in doc["jobs"] if one["job_id"] == "04D"))
        commands = [*scheduler.fix_spellings(), *impossible["fixes"], *shown.split("; "),
                    " ".join(DeploymentDerivation.add_reviewer_words())]
        self.assertGreaterEqual(len(commands), 10)
        leaves = cli.installed_leaves()
        run = "86cf0964-0dca-4b5a-89ff-3c91729a3464"
        for command in commands:
            with self.subTest(command=command):
                concrete = command.replace("<job>", "04D").replace("work:04D", "04D").replace("<run>", run)
                argv = cli.doc_argv(cli.placeholders_whole("baton-v12-stack " + concrete))
                self.assertEqual(argv[0:1], [concrete.split()[0]])
                self.assertEqual(cli.invocation_problems(argv, leaves), [], concrete)
