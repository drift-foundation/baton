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
        command = "manager start-phase --instance <instance> --job 00N --phase implementation"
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
        command = "manager start-phase --instance <instance> --job job-a --phase implementation"
        self.surfaces(doc, "job-a", "DECISION", "Owner Start required", ["Owner Start required", command])
