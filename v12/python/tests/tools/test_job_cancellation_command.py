"""W383215 — the installed cancel commands over a serving composition.

One disposable installed instance (the same layout the settlement commands
recognise), one REAL composed stage deployment over the recording fake engine,
and the two commands driven against it while it serves. The command requests
and reports; the sweep carries the request out through `cancel_attempt` and
the pre-attach fence; the stores say what was ordered and what ceased.
"""
import copy
from contextlib import redirect_stdout
import io
import json
import os
import shlex
from pathlib import Path
from unittest import mock

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import JobStore, cancellation, sweep
from tests.job_manager.fixtures import admitted_submit as submit
from baton_v12.worker_manager import ControlStore, attempts, oci
from baton_v12.worker_manager.failure_cause import attempt_cessation_outcome_of
from tools import instance, job_manager, stack_command
from tools import job_cancellation as command
from tests.job_manager import fixtures
from tests.tools import test_stage_execution as composed_tests
from tests.tools.test_command_refusals import installed  # 01L S6b: old argv -> job VERB J

REASON = "the operator ends this Job before its deadline"
SOON = "2026-09-02T00:00:30.000Z"
MUCH_LATER = "2026-09-02T00:02:01.000Z"


class InstalledCancellation(composed_tests.ComposedOneJobCase):
    # A real Run identity: the installed `job cancel J --run R` checks its shape.
    RUN_UUID = "a0000000-0000-4000-8000-00000000000a"

    def setUp(self):
        super().setUp()
        self.places = instance.layout(self.root)
        Path(self.places["stores"]).mkdir()
        os.rename(self.authority_path, self.places["authority_store"])
        self.authority_path = self.places["authority_store"]
        self.config["authority_store"] = self.authority_path
        self.job_path = self.places["job_store"]
        self.control_path = self.places["control_store"]
        distro = Path(self.places["distro"])
        distro.mkdir(parents=True)
        Path(self.places["command"]).write_text("deterministic packaged fixture")
        selector = instance.emit(self.root,
                                 authority_uuid=self.config["authority_uuid"],
                                 identity={"fixture": True},
                                 runtime=instance.manifest(distro), now=1)
        instance.publish(self.places["instance"], selector)
        self.deployment_document = self.composed_document(line_declared_base=self.base)
        Path(self.places["deployment"]).write_text(json.dumps(self.deployment_document))
        self.patch_checkout = mock.patch("tools.stage_execution._checkout",
                                         return_value=self.checkout)
        self.patch_checkout.start()
        self.addCleanup(self.patch_checkout.stop)
        self.jobs, self.control, self.composed = self.serving()
        submit(self.jobs, self.submission)
        self.stage_id = self.RUN_UUID + "/implementation"

    # -- the two commands, and the serving ticks beside them -----------------

    def call(self, verb, reason=None, job_id=None, at=fixtures.NOW):
        job_id = self.RUN_UUID if job_id is None else job_id
        return command.execute(verb, self.places["instance"], job_id=job_id,
                               reason=reason, clock=lambda: at)

    def cancel(self, reason=REASON, **named):
        return self.call("cancel-job", reason=reason, **named)

    def report(self, **named):
        return self.call("cancel-status", **named)["cancellation"]

    def tick(self):
        return sweep(self.jobs, self.composed, now=fixtures.NOW)

    def state(self):
        return self.states(self.jobs, self.composed)["implementation"]

    def attempting(self, store, stage_id):
        from baton_v12.job_manager import attempting, live_of, stage_rows
        row = {one["stage_id"]: one for one in stage_rows(store)}[stage_id]
        return attempting(row, live_of(store, stage_id))

    def attempt_id(self):
        return self.attempting(self.jobs, self.stage_id)["attempt_id"]

    def claimed(self):
        """Drive to a CLAIMED stage whose launch the deployment cannot yet
        perform: an ordinary launch refusal keeps the claim level-triggered
        and no runtime exists, which is the pre-attach case."""
        held = mock.patch.object(
            type(self.composed), "launch",
            side_effect=ContractRefusal("refused", "precondition",
                                        "the workspace is not ready yet"))
        held.start()
        self.addCleanup(held.stop)
        self.drive(self.jobs, self.composed, "implementation", "claimed")
        return held

    def axes(self):
        return attempts.attempt_runtime_of(self.control, self.attempt_id())

    def journalled(self, kind):
        return self.control._connection.execute(
            "SELECT count(*) FROM operations WHERE kind = ? AND state = "
            "'committed'", (kind,)).fetchone()[0]

    def stops(self):
        return [one for one in self.engine.vectors if one[1] == "stop"]

    def restarted(self):
        """The manager restarts and Docker does not: the same engine, its containers kept."""
        engine = self.engine
        self.composed.close()
        with mock.patch.object(type(self), "quiescing", lambda _self: engine):
            self.jobs, self.control, self.composed = self.serving()

    def logical(self):
        return tuple(tuple(owner._connection.iterdump())
                     for owner in (self.jobs, self.control))

    def token_held(self):
        """I141/07W: THE ONE token-return failure fixture. A running implementation is cancelled; its custody
        commits and its capacity is released, but the workspace token's return is refused exactly once
        (INJECTED at intake's token return), so the cancellation's cleanup stays outstanding (`token`)."""
        from baton_v12.job_manager import scheduler
        from baton_v12.worker_manager import intake
        self.drive(self.jobs, self.composed, "implementation", "waiting")
        self.cancel()
        real, refused = intake._released, []

        def released(*args, **kwargs):
            if not refused:
                refused.append(True)
                raise ContractRefusal("refused", "precondition", "selected token-return refusal")
            return real(*args, **kwargs)
        with mock.patch.object(intake, "_released", released):
            self.tick()
        self.assertEqual(refused, [True])
        [record] = [one for one in attempts.runtime_recovery_inventory(self.control) if one["attempt_id"] == self.attempt_id()]
        self.assertFalse(record["token"]["returned"], record)
        self.assertEqual(scheduler.allocation_of(self.jobs, self.attempt_id())["allocation_state"], "released")


class TheRequestWhileServing(InstalledCancellation):

    def test_an_active_runtime_is_ordered_through_the_composition(self):
        self.drive(self.jobs, self.composed, "implementation", "waiting")
        starts = len(self.engine.starts)
        answer = self.cancel()
        self.assertEqual(answer["schema"], command.SCHEMA)
        self.assertEqual(answer["request"]["job_id"], self.RUN_UUID)
        self.assertEqual(answer["request"]["requested_at"], fixtures.NOW)
        # REQUESTED, NOT YET ACTED: the command placed no order itself.
        self.assertEqual(answer["cancellation"]["targets"][0]["state"],
                         "pending")
        self.assertEqual(self.stops(), [])
        self.assertEqual(self.journalled("attempt.cancel"), 0)
        report = self.tick()
        # THE ORDER, AND IN THE SAME TICK THE CLEANUP FROM DOCKER'S ANSWER (06A):
        # Docker lists the stopped container under the attempt's labels, so it is
        # removed by its id and the custody released.
        self.assertEqual([(one["effect"], one["outcome"])
                          for one in report["cancelled"]],
                         [("order-cessation", "ordered"), ("clean-up", "released")])
        self.assertEqual(self.journalled("attempt.cancel"), 1)
        self.assertEqual(len(self.stops()), 1)
        runtime_id = self.axes()["runtime_id"]
        self.assertEqual([one[-1] for one in self.engine.vectors if one[1] == "rm"], [runtime_id])
        self.assertEqual(self.axes()["execution_runtime"], "destroyed")
        status = self.report(at=SOON)
        self.assertEqual(status["targets"][0]["state"], "ceased")
        self.assertEqual(status["shutdown"], "complete")
        self.assertEqual(status["targets"][0]["orders"][0]["effect"],
                         "order-cessation")
        # THE OWNER FENCED ONCE; later ticks replay rather than re-fence,
        # nothing was started again, and nothing is asked of Docker again.
        before = len(self.engine.vectors)
        self.tick()
        self.tick()
        self.assertEqual(self.journalled("attempt.cancel"), 1)
        self.assertEqual(len(self.engine.starts), starts)
        self.assertEqual(len(cancellation.targets_of(self.jobs, self.RUN_UUID)), 1)
        self.assertEqual([one for one in self.engine.vectors[before:] if one[1] in ("stop", "rm")], [])
        self.assertEqual(self.report(at=MUCH_LATER)["shutdown"], "complete")
        self.assertEqual(self.report(at=MUCH_LATER)["requested_at"],
                         fixtures.NOW)

    def test_a_claimed_stage_is_fenced_and_never_started(self):
        unready = self.claimed()
        self.cancel()
        report = self.tick()
        self.assertEqual([one["outcome"] for one in report["started"]],
                         ["deferred"])
        self.assertEqual([(one["effect"], one["outcome"])
                          for one in report["cancelled"]],
                         [("fence-unstarted", "ordered")])
        self.assertEqual(self.engine.starts, [])
        axes = self.axes()
        self.assertIsNone(axes["runtime_id"])
        # The owner's own axis: fenced with nothing attached to stop.
        self.assertIn(axes["execution_runtime"],
                      ("not-started", "cancel-requested"))
        self.assertIsNotNone(axes["assignment"])
        self.assertEqual(self.journalled("attempt.abandon"), 1)
        status = self.report()
        self.assertEqual(status["targets"][0]["state"], "fenced-unstarted")
        # 06A r5 (H2): THE MANAGER STOPS RIGHT AFTER RECORDING THE FENCE (the
        # settlement is the next tick's). Its custody and capacity are still
        # held, so it is never done: it needs attention, with no container to
        # remove, and the printed command run as printed finishes it.
        self.restarted()
        status, exits = self.needs_attention()
        [item] = status["cleanup"]["leftovers"]
        self.assertEqual(item["attempt_id"], self.attempt_id())
        self.assertNotIn("container", item["holds"])
        self.assertIn("capacity", item["holds"])
        self.assertEqual([one["label"] for one in exits], ["clean-up"])
        self.run_printed(exits)
        done = self.report()
        self.assertEqual((done["shutdown"], done["cleanup"]), ("complete", {"state": "done"}), done)
        from baton_v12.job_manager import scheduler
        self.assertEqual(scheduler.allocation_of(self.jobs, self.attempt_id())["allocation_state"], "released")
        self.assertIn(self.axes()["cleanup"], ("retained", "complete"))
        # A LATE LAUNCH CANNOT REOPEN IT: the assignment is fenced at the
        # Authority, so the composition's own start refuses and the engine
        # is never asked to run anything.
        unready.stop()
        attempt = self.attempting(self.jobs, self.stage_id)
        from baton_v12.job_manager import job_of
        with self.assertRaises(ContractRefusal):
            self.composed.launch(attempt, job_of(self.jobs, self.RUN_UUID))
        self.assertEqual(self.engine.starts, [])
        for _ in range(2):
            self.tick()
        self.assertEqual(self.journalled("attempt.abandon"), 1)
        self.assertEqual(self.engine.starts, [])

    def test_07h_a_fenced_never_started_claim_is_terminal_and_pins_nothing_once_shutdown_completes(self):
        """07H round 3 item 1 (review r2 A4): once the cancellation owner reports shutdown `complete` for a fenced,
        never-started claim, `run_states` calls the Run terminal (CANCELLED) and no pin check counts it: removal
        (bindings and allocations), recomposition, the producer check and activation (`validate_pool`).
        integration join (06A x 07H): under 06A's final fact check `complete` waits for the pass that releases the
        claim's custody and capacity, so the reserved-but-complete state no longer exists."""
        from baton_v12.job_manager import admission_drain, scheduler
        from tools import stage_execution
        observed = admission_drain.observer(self.control)
        self.claimed()
        self.assertEqual(admission_drain.run_states(self.jobs, [self.RUN_UUID], observed)[self.RUN_UUID], (True, False, None))
        self.assertTrue(admission_drain.outstanding_bindings(self.jobs, "implementation-worker", operations=observed))
        self.cancel()
        self.tick()
        # 06A (accepted, final fact check): shutdown is `complete` only when nothing is left, so the
        # first pass still reports the fenced claim's custody and reserved capacity as leftovers ...
        first = self.report()
        self.assertEqual(first["shutdown"], "within-bound")
        [leftover] = first["cleanup"]["leftovers"]
        self.assertEqual(leftover["holds"], ["custody", "capacity"])
        self.tick()
        # ... and the next pass settles them: complete, and then terminal with nothing pinned.
        self.assertEqual(self.report()["shutdown"], "complete")
        self.assertEqual(admission_drain.run_states(self.jobs, [self.RUN_UUID], observed)[self.RUN_UUID], (False, True, "cancelled"))
        [allocation] = scheduler.allocation_rows(self.jobs)
        self.assertEqual(allocation["allocation_state"], "released")
        self.assertEqual(admission_drain.outstanding_bindings(self.jobs, "implementation-worker", operations=observed), [])
        self.assertEqual(admission_drain.live_allocations(self.jobs, "implementation-worker", operations=observed), [])
        workers = [dict(row, eligible_kinds=json.loads(row["eligible_kinds"])) for row in scheduler.pool_workers(self.jobs)]
        recomposed = [dict(one, profile_digest="sha256:" + "f" * 64) if one["worker_id"] == "implementation-worker" else one for one in workers]
        self.assertEqual(admission_drain.recomposed_pins(self.jobs, {"workers": recomposed}, observed), [])
        kept = [one for one in workers if one["worker_id"] != "implementation-worker"]
        given = {"workers": [dict(worker_id=one["worker_id"], role=one["eligible_kinds"][0]) for one in kept],
                 "job_bindings": [{"job_id": self.RUN_UUID, "source_worker_id": "implementation-worker"}]}
        self.assertEqual(stage_execution.live_unproduced(given, self.jobs, self.control), [])
        settled = admission_drain.terminal_runs(self.jobs, admission_drain.bound_runs(self.jobs), observed)
        admission_drain.validate_pool(self.jobs, {"workers": kept},
                                      {one["participant"]: one["canonical_principal"] for one in workers}, settled)

    def installed_job(self, verb, *argv):
        """(exit code, stdout, stderr) of one installed `job VERB J ... --instance I` line."""
        from contextlib import redirect_stderr
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), mock.patch("tools.job_finish._clock", return_value=lambda: fixtures.NOW):
            code = stack_command.cli(["job", verb, self.work, "--instance", self.places["instance"], *argv])
        return code, out.getvalue(), err.getvalue()

    def bare_status(self):
        """`job_manager status --control C` (no observation factory): the `_ReadOnly` reader."""
        from baton_v12.job_manager import reading
        document = reading.read_status(self.job_path, authority_uuid=self.config["authority_uuid"], incarnation="bare-status",
                                       clock=lambda: fixtures.NOW, control_store=self.control_path)
        [job] = [one for one in document["jobs"] if one["job_id"] == self.RUN_UUID]
        return job["cancellation"]

    def test_i141_a_token_not_given_back_keeps_the_cancelled_run_unfinished_on_every_reader(self):
        """I141 r2 review: a running implementation is cancelled; its custody commits and its capacity is
        released, but the workspace token's return is refused (INJECTED at intake's token return). Until the
        token comes back no reader calls the Run terminal: `job decisions` (no closure due), `job complete-run`
        (not "already terminal"), `run_states` and bare status (cleanup outstanding, `token`). Once a later
        pass gives the token back, every one of them says terminal (cancelled) / complete."""
        from baton_v12.job_manager import admission_drain
        self.token_held()
        self.assertIn(self.axes()["cleanup"], ("retained", "complete"))
        # BEFORE THE TOKEN IS BACK: incomplete on every reader.
        for status in (self.bare_status(), self.report()):
            self.assertNotEqual(status["shutdown"], "complete", status)
            [item] = status["cleanup"]["leftovers"]
            self.assertEqual(item["holds"], ["token"], status)
        observed = admission_drain.observer(self.control)
        self.assertEqual(admission_drain.run_states(self.jobs, [self.RUN_UUID], observed)[self.RUN_UUID], (False, False, None))
        code, out, err = self.installed_job("decisions")
        self.assertEqual(code, 0, err)
        run = json.loads(out)["run"]
        self.assertEqual((run["terminal"], run["disposition"]), (False, None), run)
        self.assertNotEqual(json.loads(out)["owner_action"], "closure-due", out)
        # A LATER PASS GIVES THE TOKEN BACK: terminal (cancelled) and complete on every reader.
        self.tick()
        [record] = [one for one in attempts.runtime_recovery_inventory(self.control) if one["attempt_id"] == self.attempt_id()]
        self.assertTrue(record["token"]["returned"], record)
        for status in (self.bare_status(), self.report()):
            self.assertEqual((status["shutdown"], status["cleanup"]), ("complete", {"state": "done"}), status)
        self.assertEqual(admission_drain.run_states(self.jobs, [self.RUN_UUID], observed)[self.RUN_UUID], (False, True, "cancelled"))
        code, out, err = self.installed_job("decisions")
        self.assertEqual(code, 0, err)
        decided = json.loads(out)
        self.assertEqual((decided["run"]["terminal"], decided["run"]["disposition"], decided["owner_action"]),
                         (True, "cancelled", "closure-due"), decided)

    def test_07f_the_report_and_the_run_word_are_one_snapshot_even_if_the_worker_stops_between_reads(self):
        """07F round 5 (R1): `cancel-status` takes its cancellation and control reports from THE status read
        that gives the Run's word (`job_status.read`), never a composition of its own. The claimed attempt's
        fence settles (the serving tick) after the request, just before that read; a report composed
        beside the read would still say `within-bound` while the word says `shutdown complete`."""
        from tools import job_status
        self.claimed()
        self.cancel()
        self.assertNotEqual(self.report()["shutdown"], "complete")
        real, reads = job_status.read, []

        def read(settings, **named):
            reads.append(named.get("job_ids"))
            self.tick()                                   # the worker stops between the command's reads
            return real(settings, **named)

        def composed(*args, **named):
            raise AssertionError("the cancellation command composed its own report")
        from baton_v12.job_manager import job_control
        with mock.patch.object(job_status, "read", read), mock.patch.object(cancellation, "report", composed), \
                mock.patch.object(job_control, "report", composed):
            answer = self.call("cancel-status")
        self.assertEqual(reads, [[self.RUN_UUID]])
        # One snapshot: the word says shutdown complete exactly when the report does.
        complete = answer["cancellation"]["shutdown"] == "complete"
        self.assertEqual((answer["run"]["word"] == "CANCELLED", "shutdown complete" in answer["run"]["reason"]), (complete, complete))
        from tools import job_observation
        if not hasattr(job_observation, "CLEANUP_ATTENTION"):
            # Before 06A the fenced, never-started claim settles on that tick (with 06A its leftovers keep it open: 07h).
            self.assertTrue(complete)
        self.assertEqual(answer["control"], self.call("cancel-status")["control"])

    def test_a_queued_job_is_retired_and_the_pool_reserves_nothing(self):
        self.cancel()
        for _ in range(3):
            self.tick()
        # 023: a retired, never-admitted phase of a completed cancellation
        # reads as ended (cancelled); it was never launched or reserved.
        self.assertEqual(self.state(), "cancelled")
        self.assertEqual(self.engine.starts, [])
        from baton_v12.job_manager import scheduler
        self.assertEqual(scheduler.allocation_rows(self.jobs), [])
        status = self.report()
        self.assertEqual(status["targets"][0]["state"],
                         "retired-before-admission")
        self.assertEqual(status["shutdown"], "complete")

    def test_a_direct_owner_call_and_the_pass_converge_on_one_fence(self):
        self.drive(self.jobs, self.composed, "implementation", "waiting")
        self.cancel()
        self.composed.cancel_attempt(attempt_id=self.attempt_id(),
                                     reason=REASON)
        self.assertEqual(self.journalled("attempt.cancel"), 1)
        self.tick()
        # The pass finds the owner's axis already ordered and places no
        # second order of its own; the report reads the axis, not a record.
        self.assertEqual(self.journalled("attempt.cancel"), 1)
        self.assertEqual(cancellation.targets_of(self.jobs, self.RUN_UUID), [])
        # 06A: and the same tick's cleanup removed the stopped container by its id.
        self.assertEqual(self.report()["targets"][0]["state"], "ceased")
        self.assertEqual(len(self.stops()), 1)
        self.assertEqual(len([one for one in self.engine.vectors if one[1] == "rm"]), 1)

    def test_a_request_with_no_serving_manager_stays_pending_until_one_serves(self):
        self.drive(self.jobs, self.composed, "implementation", "waiting")
        self.cancel()
        # Nothing ticks: the honest report is a pending target under the
        # bound, never cessation.
        self.assertEqual(self.report(at=SOON)["targets"][0]["state"],
                         "pending")
        self.assertEqual(self.report(at=MUCH_LATER)["shutdown"], "unresolved")
        self.assertEqual(self.stops(), [])
        # A later serving process picks the committed request up (and, 06A,
        # cleans it up from Docker's answer in the same tick).
        self.tick()
        self.assertEqual(self.report()["targets"][0]["state"], "ceased")
        self.assertEqual(self.report()["shutdown"], "complete")

    def refusing_stop(self, count=1):
        """The reviewer's counterexample: the adapter's stop refuses `count`
        times at the real boundary, then behaves."""
        original = oci.OciAdapter.stop
        remaining = [count]

        def stop(adapter, request):
            if remaining[0] > 0:
                remaining[0] -= 1
                raise ContractRefusal("refused", "precondition",
                                      "injected transient stop refusal")
            return original(adapter, request)

        held = mock.patch.object(oci.OciAdapter, "stop", stop)
        held.start()
        self.addCleanup(held.stop)

    def test_a_transient_stop_refusal_does_not_keep_the_container(self):
        """Review 2026-11-18T19-56-12Z P1, and 06A R1: the owner's stop refuses once
        and records it; Docker still lists the container, so the same tick's cleanup
        removes it by its id (`rm --force`) and the cancellation completes."""
        self.drive(self.jobs, self.composed, "implementation", "waiting")
        self.cancel()
        self.refusing_stop(1)
        first = self.tick()
        self.assertEqual([(one["effect"], one["outcome"])
                          for one in first["cancelled"]],
                         [("order-cessation", "deferred"), ("clean-up", "released")])
        # The owner's stop was refused; Docker still showed the container running,
        # so the cleanup stopped it (one stop) and removed it by its id.
        self.assertEqual(len(self.stops()), 1)
        # THE OWNER'S OWN ACCOUNT is kept: the fence crossed, its stop did not.
        recorded = attempt_cessation_outcome_of(self.control, self.attempt_id(),
                                                "cancellation")
        self.assertEqual(recorded["outcome"], "stop-failed")
        runtime_id = self.axes()["runtime_id"]
        self.assertEqual([one[-1] for one in self.engine.vectors if one[1] == "rm"], [runtime_id])
        self.assertEqual(self.axes()["execution_runtime"], "destroyed")
        status = self.report()
        self.assertEqual(status["targets"][0]["state"], "ceased")
        self.assertEqual(status["shutdown"], "complete")
        for _ in range(3):
            self.assertNotIn("cancelled", self.tick())
        self.assertEqual(len(self.stops()), 1)
        self.assertEqual(len([one for one in self.engine.vectors if one[1] == "rm"]), 1)

    def interrupted_start(self):
        """Review 2026-11-18T20-12-59Z: the adapter's start completes and
        its reply is lost before the attempt owner attaches the identity.
        Durable state: `start-requested`, no runtime attached, the
        token-bound fake container exists."""
        class Interrupted(BaseException):
            pass

        original = oci.OciAdapter.start

        def lost_reply(adapter, request, **named):
            original(adapter, request, **named)
            raise Interrupted()

        with mock.patch.object(oci.OciAdapter, "start", lost_reply):
            with self.assertRaises(Interrupted):
                self.drive(self.jobs, self.composed, "implementation",
                           "waiting")
        axes = self.axes()
        self.assertIsNone(axes["runtime_id"])
        self.assertEqual(axes["execution_runtime"], "start-requested")
        self.assertEqual(len(self.engine.starts), 1)
        return axes

    def test_an_interrupted_start_reply_is_cancelled_through_the_stop_owner(self):
        """Review 2026-11-18T20-12-59Z P1, reproduced and closed: an in-flight
        start is not `never started`; the exact-generation owner resolves the
        token-bound runtime and stops it -- and (06A) the same tick's cleanup
        removes it by its id and gives its token back."""
        self.interrupted_start()
        self.cancel()
        self.assertEqual(self.report()["targets"][0]["state"], "pending")
        report = self.tick()
        self.assertEqual([(one["effect"], one["outcome"])
                          for one in report["cancelled"]],
                         [("order-cessation", "ordered"), ("clean-up", "released")])
        self.assertEqual(len(self.stops()), 1)
        self.assertEqual(self.journalled("attempt.cancel"), 1)
        recorded = attempt_cessation_outcome_of(self.control, self.attempt_id(),
                                                "cancellation")
        self.assertEqual(recorded["outcome"], "ordered")
        self.assertEqual(recorded["runtime_id"], self.stops()[0][-1])
        status = self.report()
        self.assertEqual(status["targets"][0]["state"], "ceased")
        self.assertEqual(len(status["targets"][0]["orders"]), 1)
        self.assertEqual(status["shutdown"], "complete")
        [record] = [one for one in attempts.runtime_recovery_inventory(self.control)
                    if one["attempt_id"] == self.attempt_id()]
        self.assertTrue(record["token"]["returned"])
        for _ in range(3):
            self.assertNotIn("cancelled", self.tick())
        self.assertEqual(len(self.stops()), 1)

    def test_an_interrupted_start_is_still_cancelled_after_a_restart_and_late_attachment(self):
        self.interrupted_start()
        self.cancel()
        self.restarted()
        report = self.tick()
        self.assertEqual([(one["effect"], one["outcome"])
                          for one in report.get("cancelled", [])][:1],
                         [("order-cessation", "ordered")])
        self.assertEqual(len(self.stops()), 1)
        self.assertEqual(self.journalled("attempt.cancel"), 1)
        # 06A: whatever the first tick's cleanup could finish, Docker's answer
        # finishes it: no container, custody released, complete.
        self.cleaned_up()
        self.assertEqual(self.journalled("attempt.cancel"), 1)
        self.assertEqual(self.report()["requested_at"], fixtures.NOW)

    def test_the_failed_stop_state_survives_a_restart_and_the_container_is_still_removed(self):
        self.drive(self.jobs, self.composed, "implementation", "waiting")
        self.cancel()
        self.refusing_stop(1)
        with mock.patch.object(type(self.composed), "clean_up_cancelled", return_value=None):
            self.tick()                                   # the manager dies before its cleanup runs
        self.assertEqual(self.stops(), [])
        recorded = attempt_cessation_outcome_of(self.control, self.attempt_id(), "cancellation")
        self.assertEqual(recorded["outcome"], "stop-failed")
        self.restarted()
        self.cleaned_up()
        self.assertEqual(self.report()["requested_at"], fixtures.NOW)

    def test_a_restarted_composition_replays_the_order_rather_than_re_fencing(self):
        self.drive(self.jobs, self.composed, "implementation", "waiting")
        self.cancel()
        self.tick()
        self.assertEqual(self.journalled("attempt.cancel"), 1)
        self.composed.close()
        self.jobs, self.control, self.composed = self.serving()
        self.tick()
        self.tick()
        self.assertEqual(self.journalled("attempt.cancel"), 1)
        self.assertEqual(len(cancellation.targets_of(self.jobs, self.RUN_UUID)), 1)
        status = self.report()
        self.assertEqual(status["targets"][0]["state"], "ceased")
        self.assertEqual(status["shutdown"], "complete")
        self.assertEqual(status["requested_at"], fixtures.NOW)
        self.assertEqual(self.listed(), [])

    # -- 06A R1/R2: cleanup follows Docker's answer, never a recorded step ----

    def listed(self):
        """What Docker lists now (the fake engine's own `ps`)."""
        answer = self.engine(["docker", "ps", "--all", "--no-trunc", "--format", "{{json .}}"])
        return [line for line in answer["stdout"].splitlines() if line.strip()]

    def cleaned_up(self, ticks=8):
        """Ticks until the report says complete; then Docker lists nothing, the
        attempt's custody and its capacity are released, and a later tick acts on nothing."""
        from baton_v12.job_manager import scheduler
        for _ in range(ticks):
            self.tick()
            if self.report()["shutdown"] == "complete":
                break
        status = self.report()
        self.assertEqual(status["shutdown"], "complete", status)
        self.assertEqual(self.listed(), [])
        axes = self.axes()
        self.assertEqual(axes["execution_runtime"], "destroyed")
        self.assertIn(axes["cleanup"], ("retained", "complete"))
        [record] = [one for one in attempts.runtime_recovery_inventory(self.control)
                    if one["attempt_id"] == self.attempt_id()]
        self.assertTrue(record["token"] is None or record["token"]["returned"], record)
        self.assertEqual(scheduler.allocation_of(self.jobs, self.attempt_id())["allocation_state"], "released")
        before = len(self.engine.vectors)
        self.assertNotIn("cancelled", self.tick())
        self.assertEqual([one for one in self.engine.vectors[before:] if one[1] in ("rm", "stop")], [])
        return status

    def test_06a_an_interrupted_start_ends_with_no_container_and_its_custody_released(self):
        """Review r1 A1: the start's reply was lost; Docker's label answer names its container."""
        self.interrupted_start()
        self.cancel()
        self.cleaned_up()

    def test_06a_a_container_docker_removed_before_the_settlement_is_still_settled(self):
        """Review r1 A2: Docker removed the stopped container on its own before the settlement;
        refresh records it destroyed, and custody and capacity are still released."""
        self.drive(self.jobs, self.composed, "implementation", "waiting")
        self.cancel()
        self.tick()
        runtime_id = self.axes()["runtime_id"]
        self.engine(["docker", "rm", "--force", runtime_id])
        self.cleaned_up()

    def test_06a_a_crash_after_the_stop_before_the_target_record_still_cleans_up(self):
        """Review r1 A4: the owner recorded its cessation and the manager died before
        `record_target`; later ticks still stop, remove and release."""
        self.drive(self.jobs, self.composed, "implementation", "waiting")
        self.cancel()
        with mock.patch.object(cancellation, "record_target", side_effect=RuntimeError("selected crash")):
            with self.assertRaises(RuntimeError):
                self.tick()
        self.restarted()
        self.cleaned_up()

    # -- 06A round 4 (H2/H3): a hiccup needs attention, and the printed commands finish it ----

    def run_printed(self, exits):
        """Runs every printed command EXACTLY as status prints it, in order: Docker's on this
        case's engine (LABELLED SIMULATION, the fixture's fake Docker), Baton's `run
        settle-attempt` through the owner settlement with this case's composition (the
        installed verb's own composition is the same `operations_from`)."""
        from baton_v12.job_manager import owner_settlement
        listed = []
        for one in exits:
            argv = one["command"]
            if argv is None:
                # "remove each container id the find lists": exactly that, by id.
                for runtime_id in listed:
                    self.engine(["docker", "rm", "--force", runtime_id])
                continue
            if argv[0] == "docker":
                answer = self.engine(list(argv))
                if argv[1] == "ps":
                    listed = [json.loads(line)["ID"] for line in answer["stdout"].splitlines() if line.strip()]
                continue
            self.assertEqual(argv[:2], ["baton-v12-stack", "run"])
            self.assertEqual(argv[2], "settle-attempt")
            words = argv[1:]
            # THE INSTALLED ROUTER SERVES IT AS PRINTED (every required operand present), and
            # these are exactly its operands, request id and instance included.
            from tests.tools.test_cli_help import installed_leaves, invocation_problems
            self.assertEqual(invocation_problems(list(argv[1:]), installed_leaves()), [], argv)
            self.assertEqual(words[words.index("--instance") + 1], self.places["instance"])
            operands = {"job_id": words[2], "phase": words[words.index("--phase") + 1],
                        "attempt_id": words[words.index("--attempt") + 1],
                        "operation_id": words[words.index("--request-id") + 1]}
            owner_settlement.settle(self.jobs, self.control, self.composed, operands, {"participant": "baton.slaw"},
                                    {"runtime_digest": "sha256:" + "0" * 64})

    def needs_attention(self):
        """The Run reads CANCELLED -- cleanup needs attention, never cleaned up, with commands."""
        from tools import job_observation
        status = self.report()
        self.assertNotEqual(status["shutdown"], "complete", status)
        self.assertEqual(status["cleanup"]["state"], "needs-attention", status)
        exits = [one for item in status["cleanup"]["leftovers"] for one in item["exits"]]
        self.assertTrue(exits, status)
        job = {"cancellation": status, "stages": []}
        headline, reason = job_observation._job_headline(job, [])
        self.assertEqual(headline, "CANCELLED -- cleanup needs attention")
        facts = job_observation.cleanup_facts(job)
        for one in exits:
            if one["command"] is not None:
                self.assertIn(job_observation.COMMAND_FACT + shlex.join(one["command"]), facts)
        return status, exits

    def finished_by_the_printed_commands(self):
        from baton_v12.job_manager import scheduler
        _status, exits = self.needs_attention()
        self.run_printed(exits)
        done = self.report()
        self.assertEqual((done["shutdown"], done["cleanup"]), ("complete", {"state": "done"}), done)
        self.assertEqual(self.listed(), [])
        axes = self.axes()
        self.assertEqual(axes["execution_runtime"], "destroyed")
        self.assertIn(axes["cleanup"], ("retained", "complete"))
        [record] = [one for one in attempts.runtime_recovery_inventory(self.control)
                    if one["attempt_id"] == self.attempt_id()]
        self.assertTrue(record["token"] is None or record["token"]["returned"], record)
        self.assertEqual(scheduler.allocation_of(self.jobs, self.attempt_id())["allocation_state"], "released")

    def test_06a_the_happy_path_is_cleaned_up_in_one_tick(self):
        """H1+H2: one tick stops and removes the container found by its labels, returns
        custody and token and releases capacity; the final check reads CANCELLED, done."""
        from tools import job_observation
        self.drive(self.jobs, self.composed, "implementation", "waiting")
        self.cancel()
        self.assertEqual(self.report()["cleanup"]["state"], "pending")      # not tried yet: still a request
        self.tick()
        status = self.cleaned_up(ticks=1)
        self.assertEqual(status["cleanup"], {"state": "done"})
        self.assertEqual(job_observation._job_headline({"cancellation": status, "stages": []}, [])[0], "CANCELLED")

    def crashed_after(self, owner, name, when=lambda: True):
        """H3: the manager crashes straight AFTER one real cleanup step (INJECTED FAULT).
        Never cleaned up: the Run needs attention, and the printed commands finish it."""
        real = getattr(owner, name)
        crashed = []

        def after(*args, **kwargs):
            answer = real(*args, **kwargs)
            if not crashed and when():
                crashed.append(True)
                raise RuntimeError("selected crash after " + name)
            return answer
        self.drive(self.jobs, self.composed, "implementation", "waiting")
        self.cancel()
        with mock.patch.object(owner, name, after):
            with self.assertRaises(RuntimeError):
                self.tick()
        self.assertEqual(crashed, [True], name)
        self.restarted()
        self.finished_by_the_printed_commands()

    def test_06a_a_crash_after_the_settlement_needs_attention_and_the_commands_finish_it(self):
        from tools import single_worker
        self.crashed_after(single_worker._SingleWorker, "settle_ended_attempt")

    def test_06a_a_crash_after_the_cleanup_record_needs_attention_and_the_commands_finish_it(self):
        """Review r2 A2: crash after `record_cleaned`, before allocation reconciliation."""
        self.crashed_after(cancellation, "record_cleaned")

    def test_06a_a_crash_after_everything_was_released_reads_cleaned_up_from_the_facts(self):
        """H2 is the facts: the cleanup had released custody, token and capacity when the
        tick's later reconciliation crashed, so the final check passes and nothing is owed."""
        from baton_v12.job_manager import scheduler
        real, crashed = scheduler.reconcile_allocations, []

        def after(*args, **kwargs):
            answer = real(*args, **kwargs)
            if not crashed and cancellation.tried_of(self.jobs, self.RUN_UUID):
                crashed.append(True)
                raise RuntimeError("selected crash after the cleanup")
            return answer
        self.drive(self.jobs, self.composed, "implementation", "waiting")
        self.cancel()
        with mock.patch.object(scheduler, "reconcile_allocations", after):
            with self.assertRaises(RuntimeError):
                self.tick()
        self.restarted()
        self.assertEqual(self.report()["cleanup"], {"state": "done"})
        self.cleaned_up(ticks=1)

    def test_06a_docker_unavailable_needs_attention_and_the_docker_and_baton_commands_finish_it(self):
        """H3: Docker does not answer the label query (INJECTED at the adapter): the
        container stays; status prints the find and remove by id and `run settle-attempt`."""
        self.drive(self.jobs, self.composed, "implementation", "waiting")
        self.cancel()
        with mock.patch.object(oci.OciAdapter, "list", side_effect=OSError("Docker is not answering")):
            self.tick()
        _status, exits = self.needs_attention()
        self.assertEqual([one["label"] for one in exits], ["find", "remove", "clean-up"])
        self.assertEqual(exits[1]["command"], ["docker", "rm", "--force", self.axes()["runtime_id"]])
        self.finished_by_the_printed_commands()

    def test_06a_an_unknown_container_needs_attention_and_is_found_by_its_label(self):
        """H3: the start's reply was lost (no runtime id recorded) and Docker is not
        answering: status prints the label find and `docker rm --force <id>` for each id."""
        self.interrupted_start()
        self.cancel()
        with mock.patch.object(oci.OciAdapter, "list", side_effect=OSError("Docker is not answering")):
            self.tick()
        _status, exits = self.needs_attention()
        self.assertEqual([(one["label"], one["command"] is None) for one in exits][:2], [("find", False), ("remove", True)])
        self.finished_by_the_printed_commands()


class TheOneCleanupGuard(InstalledCancellation):
    """I141 r4 (owner ruling 2026-12-20): EVERY path that records a terminal outcome for a cancelled Run --
    `job complete-run`, `job close`, `job finish`, `job archive`, `job satisfied-elsewhere`, the owner closure
    (`close-job`), mark-done, integration record and decline -- goes through `cancellation.require_cleaned` and
    refuses, before any receipt, while the cancellation's cleanup is outstanding, naming `run settle-attempt`.
    An AUTHENTICATED owner (the installed owner_participant, with close authority) runs every command."""

    def setUp(self):
        super().setUp()
        from baton_v12.authority import Authority
        from tests.tools import test_native_handoffs as native
        self.owner = native.OWNER
        instance.publish(self.places["install_inputs"], {"owner_participant": self.owner})
        with Authority.open(self.authority_path, expected_authority_uuid=self.config["authority_uuid"]) as authority:
            authority.grant_capability(self.owner, "close", scope=authority.project_work(self.work)["scope"])
        from tools.manual_job import _owner_actor
        self.actor = _owner_actor(instance.read(self.places["instance"]), self.places["instance"])

    def stack(self, *argv):
        from contextlib import redirect_stderr
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), mock.patch("tools.job_finish._clock", return_value=lambda: fixtures.NOW), \
                mock.patch("tools.job_manager._utc_clock", return_value=lambda: fixtures.NOW):
            code = stack_command.cli(list(argv))
        return code, out.getvalue(), err.getvalue()

    def job(self, verb, *argv):
        return self.stack("job", verb, self.work, "--instance", self.places["instance"], *argv)

    def receipts(self):
        """Every terminal record a Run or its Job can carry: none may appear while the cleanup is outstanding."""
        from baton_v12.authority import Authority
        from baton_v12.job_manager import job_integration, owner_closure, successful_done
        work = Authority.open_readonly(self.authority_path, expected_authority_uuid=self.config["authority_uuid"])
        with work as authority:
            status = authority.project_work(self.work)["status"]
        return (owner_closure.receipt_in(self.jobs._connection, self.RUN_UUID), successful_done.receipt_of(self.jobs, self.RUN_UUID),
                job_integration.receipt_of(self.jobs, self.RUN_UUID), job_integration.declined_of(self.jobs, self.RUN_UUID), status)

    def assert_guard_refusal(self, said, exits=None):
        """THE ONE GUARD's refusal (07W r2): its reason and the held token, never removal advice, and the RUNNABLE
        `run settle-attempt R --phase P --attempt A` -- among `exits` (an owner's refusal, as data), or, with
        `exits` None, printed whole in `said` (an installed command's output)."""
        self.assertIn(cancellation.CLEANUP_OUTSTANDING, said)
        self.assertIn("token", said)
        self.assertNotIn("removal", said)
        settle = ["run", "settle-attempt", self.RUN_UUID, "--phase", "implementation", "--attempt", self.attempt_id()]
        if exits is None:
            self.assertIn(shlex.join(settle), said)
        else:
            self.assertTrue(any((one["command"] or [])[1:1 + len(settle)] == settle for one in exits), exits)

    def test_every_terminal_path_refuses_while_the_token_is_held_and_proceeds_once_it_is_back(self):
        from baton_v12.authority import Authority
        from baton_v12.job_manager import job_integration, successful_done
        from tools import manual_job
        self.token_held()
        before = self.receipts()
        self.assertEqual(before[:4], (None, None, None, None))
        request = "c1d2e3f4-0000-4000-8000-000000000001"
        installed = {
            "complete-run": ("--run", self.RUN_UUID, "--message", "done elsewhere", "--json"),
            "close": ("--participant", self.owner, "--request-id", request, "--outcome", "cancelled", "--rationale", "cancelled by the owner"),
            "finish": ("--json",),
            "archive": (),
            "satisfied-elsewhere": ("--participant", self.owner, "--request-id", request, "--rationale", "fixed elsewhere",
                                    "--evidence-kind", "main-commit", "--evidence-reference", "a" * 40),
        }
        for verb, argv in installed.items():
            code, out, err = self.job(verb, *argv)
            self.assertNotEqual(code, 0, verb + ": " + out + err)
            self.assert_guard_refusal(out + err)
            self.assertEqual(self.receipts(), before, verb)
        # THE OWNER CLOSURE (`close-job`), MARK-DONE, AND THE INTEGRATION RECORD AND DECLINE: the same guard in their owners.
        with self.assertRaises(ContractRefusal) as caught:
            manual_job.main(["close-job", "--instance", self.places["instance"], "--job", self.RUN_UUID,
                             "--comment", "closing it", "--request-id", request], clock=lambda: fixtures.NOW, stream=io.StringIO())
        self.assert_guard_refusal(caught.exception.message, caught.exception.exits)
        with Authority.open_readonly(self.authority_path, expected_authority_uuid=self.config["authority_uuid"]) as authority:
            for act in (lambda: successful_done.mark(self.jobs, authority, self.control, self.RUN_UUID, operation_id=request,
                                                     reason="delivered", actor=self.actor),
                        lambda: job_integration.record(self.jobs, self.RUN_UUID, candidate="b" * 40, target={"commit": "c" * 40, "tree": "d" * 40},
                                                       actor=self.actor, operations=admission_drain_observer(self.control), control=self.control),
                        lambda: job_integration.decline(self.jobs, self.RUN_UUID, candidate="b" * 40, reason="not wanted",
                                                        actor=self.actor, operations=admission_drain_observer(self.control), control=self.control)):
                with self.assertRaises(ContractRefusal) as caught:
                    act()
                self.assert_guard_refusal(caught.exception.message, caught.exception.exits)
        self.assertEqual(self.receipts(), before)
        # THE TOKEN IS GIVEN BACK BY THE NEXT PASS: complete-run reports the terminal cancellation; close and finish proceed.
        self.tick()
        self.assertEqual(self.report()["shutdown"], "complete")
        code, out, err = self.job("complete-run", "--run", self.RUN_UUID, "--message", "done elsewhere", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["result"], "already terminal (cancelled); nothing to complete")
        self.assertIsNone(self.receipts()[0])
        code, out, err = self.job("close", *installed["close"])
        self.assertEqual(code, 0, err + out)
        code, out, err = self.job("finish", "--json")
        self.assertEqual(code, 0, err + out)

    def test_07w_finish_with_an_unresolvable_commit_names_the_cleanup_not_complete_run(self):
        """07W (2): `job finish --commit C` asks the one guard before resolving C."""
        self.token_held()
        before = self.receipts()
        code, out, err = self.job("finish", "--commit", "0" * 40, "--json")
        self.assertNotEqual(code, 0, out + err)
        self.assert_guard_refusal(out + err)
        self.assertNotIn("complete-run", out + err)
        self.assertEqual(self.receipts(), before)

    def test_07w_replace_run_refuses_through_the_one_guard_with_its_exits(self):
        """07W (3): `job replace-run` has no cancellation check of its own; the one guard refuses, naming
        `run settle-attempt`, and nothing is reserved. Once the token is back the guard passes."""
        from baton_v12.job_manager import run_replacement
        from tools import replace_run
        self.token_held()
        request = "c1d2e3f4-0000-4000-8000-000000000007"
        replace = lambda: replace_run.replace(self.places["instance"], job=self.work, expect_run=self.RUN_UUID,
                                              request_id=request, reason="start over", clock=lambda: fixtures.NOW)
        with self.assertRaises(ContractRefusal) as caught:
            replace()
        self.assert_guard_refusal(caught.exception.message, caught.exception.exits)
        self.assertEqual(run_replacement.reservations(self.jobs._connection), [])
        self.tick()
        self.assertEqual(self.report()["shutdown"], "complete")
        cancellation.require_cleaned(self.jobs, self.RUN_UUID, self.control)

    def test_07w_an_admitted_replacement_supersedes_its_predecessor_only_once_the_cleanup_is_done(self):
        """07W (3): the superseded disposition is a terminal record. Through the UNCHANGED serving entry point
        (`scheduler.resume_replacements`), an admitted replacement of a Run whose cleanup is outstanding records
        nothing (no disposition, no refusal) and the first pass after the cleanup is done supersedes it; its
        owner (`run_replacement.supersede`) refuses through the one guard. SIMULATED: the reservation and its
        admission are seeded as committed records (one admitted before the guard existed); this fixture's Run
        has no Authority selection, so `job replace-run` cannot reserve it."""
        from baton_v12.authority import Authority
        from baton_v12.job_manager import run_replacement, scheduler
        from baton_v12.job_manager.store import job_signature
        self.token_held()
        operation = "c1d2e3f4-0000-4000-8000-000000000008"
        reserved = dict(operation_id=operation, predecessor=self.RUN_UUID, job_id="c1d2e3f4-0000-4000-8000-000000000009",
                        work_id=self.work, actor=dict(self.actor))
        for kind, value in ((run_replacement.RESERVE, reserved), (run_replacement.ADMITTED, dict(operation_id=operation))):
            self.jobs.transact(kind + ":" + operation, kind, job_signature(kind, value), lambda connection, value=value: value)
        with Authority.open(self.authority_path, expected_authority_uuid=self.config["authority_uuid"]) as authority:
            scheduler.resume_replacements(self.jobs, authority, self.control)
            self.assertIsNone(run_replacement.superseded_in(self.jobs._connection, self.RUN_UUID))
            self.assertEqual(run_replacement.refusals(self.jobs, operation, run_replacement.SUPERSEDE_REFUSED), [])
            with self.assertRaises(ContractRefusal) as caught:
                run_replacement.supersede(self.jobs, reserved, self.control)
            self.assert_guard_refusal(caught.exception.message, caught.exception.exits)
            self.tick()  # the token comes back
            self.assertEqual(self.report()["shutdown"], "complete")
            scheduler.resume_replacements(self.jobs, authority, self.control)
        self.assertEqual(run_replacement.superseded_in(self.jobs._connection, self.RUN_UUID)["superseded_by"], reserved["job_id"])

    def test_07w_the_authority_archive_api_refuses_through_the_one_guard(self):
        """07W (3): `Authority.change_job_archive` (job_archive.change_authorized) asks the one guard before its
        own safety check, so a held token names `run settle-attempt`, never the attempt's removal. The Job is
        closed at the Authority directly: a Job closed before the guard existed."""
        from baton_v12.authority import Authority
        from tools import project_catalog
        self.token_held()
        owner = project_catalog._authenticate(instance.read(self.places["instance"]), self.places["instance"])
        with Authority.open(self.authority_path, expected_authority_uuid=self.config["authority_uuid"]) as authority:
            authority.session(self.owner).close(dict(work_id=self.work, operation_id="close-before-the-guard",
                                                     outcome="non-satisfying", rationale="closed before the cleanup guard"))
            with self.assertRaises(ContractRefusal) as caught:
                authority.change_job_archive(owner, work=self.work, archived=True, operation_id="archive-held",
                                             store=self.jobs, operations=admission_drain_observer(self.control), control=self.control)
            self.assert_guard_refusal(caught.exception.message, caught.exception.exits)
            self.assertIsNone(authority.job_archive(self.work))


def admission_drain_observer(control):
    from baton_v12.job_manager import admission_drain
    return admission_drain.observer(control)


class TheCommandBoundary(InstalledCancellation):

    def test_exact_replay_changed_reason_and_unknown_job(self):
        self.drive(self.jobs, self.composed, "implementation", "waiting")
        first = self.cancel()
        self.assertEqual(self.cancel(at=MUCH_LATER)["request"],
                         first["request"])
        with self.assertRaises(ContractRefusal) as caught:
            self.cancel(reason="a different account")
        self.assertEqual(caught.exception.code, "operation-collision")
        with self.assertRaises(ContractRefusal):
            self.cancel(job_id="job-nobody")
        with self.assertRaises(ContractRefusal):
            self.call("cancel-status", job_id="job-nobody")
        self.assertEqual(cancellation.fence_of(self.jobs, self.RUN_UUID),
                         first["request"])

    def test_a_blank_reason_and_a_foreign_instance_refuse_before_writes(self):
        before = self.logical()
        with self.assertRaises(ContractRefusal):
            self.cancel(reason="   ")
        changed = copy.deepcopy(self.deployment_document)
        changed["authority_uuid"] = "f" * 32
        Path(self.places["deployment"]).write_text(json.dumps(changed))
        with self.assertRaises(ContractRefusal):
            self.cancel()
        Path(self.places["deployment"]).write_text(json.dumps(self.deployment_document))
        Path(self.places["command"]).write_text("replaced package")
        with self.assertRaises(instance.InstanceRefusal):
            self.cancel()
        self.assertEqual(self.logical(), before)
        self.assertIsNone(cancellation.fence_of(self.jobs, self.RUN_UUID))

    def test_07q_an_unavailable_control_store_answers_unknown_after_the_committed_request(self):
        """07Q (07F r5 concern): the control store cannot be opened (SIMULATED: its read-only open refuses). The
        request is committed and `job cancel` answers it with the UNKNOWN fallback and its reason -- the
        integration exits are read through the same one reader -- never an exception after the commit."""
        self.drive(self.jobs, self.composed, "implementation", "waiting")
        with mock.patch.object(ControlStore, "open_readonly", side_effect=ContractRefusal("refused", "precondition", "control store unavailable")):
            answer = self.cancel()
        self.assertEqual(answer["request"]["reason"], REASON)
        self.assertEqual(cancellation.fence_of(self.jobs, self.RUN_UUID), answer["request"])
        self.assertEqual((answer["cancellation"], answer["control"], answer["run"]["word"]), (None, None, "UNKNOWN"))
        self.assertIn("control store unavailable", answer["run"]["reason"])
        self.assertNotIn("waiting", answer)

    def test_07q_the_report_opens_no_store_after_its_one_status_read(self):
        """07Q r2 (07Q r1 review item 3): `waiting` comes from the same snapshot as the targets. After the one
        `job_status.read` returns, nothing reopens the Job or control store (an open then fails, SIMULATED), so
        the answer is the read's own word, never the UNKNOWN fallback a second read would produce."""
        from tools import job_status
        self.drive(self.jobs, self.composed, "implementation", "waiting")
        real, done = job_status.read, []

        def read(*given, **named):
            document = real(*given, **named)
            done.append(True)
            return document

        def guard(original):
            def opened(*given, **named):
                if done:
                    raise AssertionError("a store reopened after the status read")
                return original(*given, **named)
            return opened
        with mock.patch.object(job_status, "read", read), \
                mock.patch.object(JobStore, "open_readonly", guard(JobStore.open_readonly)), \
                mock.patch.object(ControlStore, "open_readonly", guard(ControlStore.open_readonly)):
            answer = self.cancel()
        self.assertEqual(done, [True])
        self.assertNotEqual(answer["run"]["word"], "UNKNOWN", answer["run"])
        self.assertEqual(answer["cancellation"]["targets"][0]["state"], "pending")

    def test_07q_waiting_follows_the_snapshots_integration_targets(self):
        """07Q r2: each exit is derived from the printed target itself (SYNTHETIC Job entry): a runtime the
        snapshot says is running waits for the start settlement, a stopped one for `end-integration`, and a
        not-started, cleaned-up or non-integration target waits for nothing."""
        from tools import job_cancellation

        def target(stage, runtime, cleanup="pending"):
            return {"stage_id": stage, "attempt_id": "attempt-" + stage + "-" + str(runtime), "runtime": runtime, "cleanup": cleanup}
        job = {"stages": [{"stage_id": "s-int", "kind": "integration"}, {"stage_id": "s-impl", "kind": "implementation"}],
               "cancellation": {"targets": [target("s-int", "running"), target("s-int", "quiescent"), target("s-int", "not-started"),
                                            target("s-int", None), target("s-int", "destroyed", "retained"), target("s-impl", "running")]}}
        exits = job_cancellation._owner_exits(job, {}, "/i/instance.json")
        self.assertEqual([(one["attempt_id"], one["state"]) for one in exits],
                         [("attempt-s-int-running", "start-settlement-pending"), ("attempt-s-int-quiescent", "ending-pending")])
        self.assertEqual([one["command"].split()[-4:] for one in exits],
                         [["--attempt", "attempt-s-int-running", "--instance", "/i/instance.json"],
                          ["--attempt", "attempt-s-int-quiescent", "--instance", "/i/instance.json"]])
        self.assertEqual(job_cancellation._owner_exits(job, {"integration_preparation": True}, "/i/instance.json"), [])
        self.assertEqual(job_cancellation._owner_exits({"stages": job["stages"], "cancellation": None}, {}, "/i/instance.json"), [])

    def test_cancel_status_opens_nothing_writable_and_changes_nothing(self):
        self.drive(self.jobs, self.composed, "implementation", "waiting")
        self.assertIsNone(self.report())
        self.cancel()
        before = self.logical()
        with mock.patch.object(JobStore, "open",
                               side_effect=AssertionError("writable Jobs")), \
                mock.patch.object(ControlStore, "open",
                                  side_effect=AssertionError("writable control")):
            answer = self.call("cancel-status")
        self.assertEqual(answer["request"]["reason"], REASON)
        self.assertEqual(answer["cancellation"]["targets"][0]["state"],
                         "pending")
        self.assertEqual(self.logical(), before)

    def test_the_packaged_manager_dispatch_reaches_both_verbs(self):
        output = io.StringIO()
        with mock.patch.object(job_manager, "_utc_clock",
                               return_value=lambda: fixtures.NOW), \
                mock.patch("sys.stdout", output):
            self.assertEqual(stack_command.main(installed(
                ["manager", "cancel-status", "--instance",
                 self.places["instance"], "--job", self.RUN_UUID])), 0)
            self.assertIsNone(json.loads(output.getvalue())["cancellation"])
            output.seek(0)
            output.truncate()
            self.assertEqual(stack_command.main(installed(
                ["manager", "cancel-job", "--instance",
                 self.places["instance"], "--job", self.RUN_UUID, "--reason",
                 REASON])), 0)
        answer = json.loads(output.getvalue())
        self.assertEqual(answer["request"]["reason"], REASON)
        self.assertEqual(answer["cancellation"]["targets"][0]["state"],
                         "retired-before-admission")
        with self.assertRaises(SystemExit):
            stack_command.main(installed(["manager", "cancel-job", "--instance",
                                          self.places["instance"], "--job", self.RUN_UUID]))


class ManualOperatorCommands(InstalledCancellation):
    def test_finish_phase_authenticates_installed_owner_before_writable_open(self):
        from baton_v12.authority import Authority
        from baton_v12.job_manager import manual_decision

        inputs = Path(self.places["install_inputs"])
        inputs.write_text(json.dumps({"owner_participant": "baton.slaw"}))
        with Authority.open(self.authority_path, expected_authority_uuid=self.config["authority_uuid"]) as authority:
            authority.bind_endpoint("baton.slaw", "principal:installed-owner")
        # 01L S6c: `run finish-phase R` validates R in the Run store, so the
        # MANUAL Run exists; the owner's finish itself stays mocked.
        from tests.job_manager.fixtures import admitted_manual
        admitted_manual(self.jobs, "study", {"scope": ["worker-task.txt"], "wall_seconds": 100})
        argv = ["run", "finish-phase", "study", "--instance", self.places["instance"],
                "--phase", "routing", "--outcome", "failure"]
        with mock.patch.object(manual_decision, "finish", return_value={"outcome": "failure"}) as finish:
            with redirect_stdout(io.StringIO()):
                self.assertEqual(stack_command.main(argv), 0)
            self.assertEqual(finish.call_args.args[1:], ("study", "routing", "failure"))
            self.assertEqual(finish.call_args.kwargs["actor"], {
                "authority_uuid": self.config["authority_uuid"], "participant": "baton.slaw",
                "principal": "principal:installed-owner", "uid": os.getuid()})
        with mock.patch.object(JobStore, "open") as opened:
            with mock.patch("tools.manual_job.os.getuid", return_value=os.getuid() + 1):
                with self.assertRaisesRegex(ContractRefusal, "owner"):
                    stack_command.main(argv)
            inputs.write_text("{}")
            with self.assertRaisesRegex(ContractRefusal, "no configured owner"):
                stack_command.main(argv)
            foreign = Path(self.root) / "other-inputs"
            inputs.rename(foreign)
            inputs.symlink_to(foreign)
            with self.assertRaisesRegex(ContractRefusal, "owner-controlled"):
                stack_command.main(argv)
            opened.assert_not_called()

    def test_create_append_select_and_close_over_installed_command(self):

        from uuid import uuid4
        import subprocess
        from baton_v12.authority import Authority
        from tools import project_catalog
        project, team = str(uuid4()), str(uuid4())
        source = Path(self.root) / 'manual-source'
        source.mkdir()
        for argv in (['init', '-q'], ['-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '--allow-empty', '-qm', 'fixture']):
            subprocess.run(['git', '-C', str(source), *argv], check=True, capture_output=True)
        commit = subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True).strip()
        self.deployment_document['workers'][0]['deployment']['nominated_source'] = str(source)
        Path(self.places['deployment']).write_text(json.dumps(self.deployment_document))
        Path(self.places['install_inputs']).write_text(json.dumps({'owner_participant': 'baton.slaw'}))
        with Authority.open(self.authority_path) as authority:
            authority.bind_endpoint('baton.slaw', 'principal:installed-owner')
            owner = project_catalog._authenticate(instance.read(self.places['instance']), self.places['instance'])
            authority.register_team(owner, team, 'Manual fixture', operation_id='manual-team')
            authority.register_project(owner, project, 'Manual fixture', team, str(source), operation_id='manual-project')

        def run(command, *operands):
            if command == 'create':
                request_id = str(uuid4())
                operands += ('--request-id', request_id, '--request-file', str(Path(self.root) / (request_id + '.json')),
                             '--project', project, '--source-commit', commit, '--route', fixtures.ROUTE,
                             '--template', 'baton.v12.manual-research/1')  # 080: a MANUAL Run names its template
            output = io.StringIO()
            with redirect_stdout(output), mock.patch.object(job_manager, "_utc_clock", return_value=lambda: fixtures.NOW):
                if command == "close-job":
                    # 01L S6b: a research container belongs to no Job, so it
                    # closes with the installed `run close R`.
                    job = operands[operands.index("--job") + 1]
                    rest = [one for one in operands if one not in ("--job", job)]
                    code = stack_command.main(["run", "close", job, "--instance", self.places["instance"], *rest])
                else:
                    code = stack_command.main(installed(["manager", command, "--instance", self.places["instance"], *operands]))
            self.assertEqual(code, 0, output.getvalue())
            return json.loads(output.getvalue())

        job_id = "manual-research"
        document = Path(self.root) / "request.json"
        document.write_text(json.dumps({"job_id": job_id, "scope": ["src"], "wall_seconds": 60}))
        # 080 (review r3 G1): a MANUAL Run names its template like every Run; omitted, the command is refused
        # before anything is retained, carrying itself naming it.
        request_id = str(uuid4())
        bare = installed(["manager", "create", "--instance", self.places["instance"], "--mode", "manual", "--document",
                          str(document), "--request-id", request_id, "--request-file", str(Path(self.root) / (request_id + '.json')),
                          "--project", project, "--source-commit", commit, "--route", fixtures.ROUTE])
        from tools import command_errors
        with self.assertRaises(command_errors.CommandRefusal) as caught:
            stack_command.main(bare)
        self.assertIn("names its job template with --template; a MANUAL Run's is baton.v12.manual-research/1",
                      str(caught.exception))
        [carried] = caught.exception.exits
        self.assertEqual((carried["command"][1:4], carried["command"][-2:]),
                         (["job", "create", "--schedule"], ["--template", "baton.v12.manual-research/1"]))
        self.assertFalse((Path(self.root) / (request_id + '.json')).exists())
        created = run("create", "--mode", "manual", "--document", str(document))
        self.assertEqual(created["job_id"], job_id)
        from baton_v12 import provider_policy
        from baton_v12.authority import Authority
        from baton_v12.contracts import digest
        from baton_v12.job_manager import research
        from tests.manager import provider_fixtures
        from tools import bootstrap, research_authorization, single_worker

        worker = self.worker("research", participant="baton.research")
        chosen, identities = provider_fixtures.identities()
        profile = dict(identities["runtime_profile"], image_digest=self.config["image_digest"], network=self.config["network"])
        adapter = provider_policy.adapter(chosen, network=self.config["network"], research=True)
        manifest = worker["deployment"]["input_manifest"]
        manifest.update(outputs=research.outputs(), runtime_profile_digest=digest(profile), tool_policy_digest=digest(provider_policy.POLICY))
        manifest.pop("manifest_digest")
        manifest["manifest_digest"] = digest(manifest)
        auth = Authority.open(self.authority_path, expected_authority_uuid=self.config["authority_uuid"])
        self.addCleanup(auth.dispose)
        worker["deployment"].update(schema=single_worker.PROVIDER_CONFIG_SCHEMA, provider_context=None, verifier_layout=None,
                                    profile_name=profile["name"], profile_digest=digest(profile),
                                    principal=auth.principal_of("baton.research"),
                                    adapter_name="report-only-claude", adapter_digest=digest(adapter),
                                    credential_slots=["claude"], credential_profile={"claude": {"provider": "fixture", "reference": "test-key"}},
                                    provider_home_root=str(Path(self.root)/"job-work"),
                                    provider_contract={"selection": chosen, "runtime_profile": profile, "adapter": adapter})
        self.deployment_document["workers"].append(worker)
        Path(self.places["deployment"]).write_text(json.dumps(self.deployment_document))
        phase = {"kind": "research", "scope": ["src"], "statement": "Inspect the routing code.", "depends_on": []}
        document.write_text(json.dumps(phase))
        identity = ("--job", job_id, "--phase", "routing")
        added = run("add-phase", *identity, "--document", str(document))
        self.assertEqual(added["phase"], "routing")
        deployment_path = Path(self.places["deployment"])
        deployed = deployment_path.read_bytes()
        deployment_path.write_text("{}")
        self.assertEqual(run("add-phase", *identity, "--document", str(document)), added)
        deployment_path.write_bytes(deployed)
        from baton_v12.job_manager import manual
        def phase_pins(name):
            return manual.phase_for_execution(self.jobs, manual.execution_job_id(job_id, name))["document"]
        pinned = phase_pins("routing")
        self.assertEqual(pinned["source_commit"], self.base)
        self.assertEqual(pinned["profile_digest"], worker["deployment"]["profile_digest"])
        self.assertEqual(pinned["policy_digest"], worker["deployment"]["policy_digest"])
        for member in ("profile_digest", "input_digest"):
            with self.subTest(member=member):
                document.write_text(json.dumps(dict(phase, **{member: "sha256:" + "f" * 64})))
                with self.assertRaisesRegex(ContractRefusal, "no configured research worker"):
                    run("add-phase", "--job", job_id, "--phase", "foreign", "--document", str(document))
        document.write_text(json.dumps(dict(phase, statement="Inspect the storage code.", scope=["src/storage"])))
        run("add-phase", "--job", job_id, "--phase", "storage", "--document", str(document))
        self.assertNotEqual(phase_pins("storage")["input_digest"], pinned["input_digest"])
        selected = run("start-phase", *identity)
        self.assertEqual(run("start-phase", *identity), selected)
        published = io.StringIO()
        job_manager.main(["--store", self.job_path, "--incarnation", "manual-observer",
                          "--authority-uuid", self.config["authority_uuid"], "status"],
                         stream=published, clock=lambda: fixtures.NOW)
        projection = json.loads(published.getvalue())
        self.assertEqual(projection["schema"], "baton.v12.job-status/10")
        manual_job = next(job for job in projection["jobs"] if job["job_id"] == job_id)
        self.assertEqual((manual_job["mode"], manual_job["lifecycle"]), ("MANUAL", "open"))
        by_id = {one["stage_id"]: one for one in manual_job["stages"]}
        self.assertEqual(by_id[job_id + "/routing"]["selected_at"], selected["recorded_at"])
        self.assertIsNone(by_id[job_id + "/storage"]["selected_at"])
        execution = manual.execution_job_id(job_id, "routing")
        self.assertEqual(pinned["work_origin"], "generated")
        self.assertIsNone(auth.work_creation(pinned["work_id"]))
        with self.assertRaisesRegex(ContractRefusal, "handles the configured research route"):
            research_authorization.ensure_phase_work(auth, execution, pinned, [worker])
        self.assertIsNone(auth.work_creation(pinned["work_id"]))
        auth.add_route_handler(bootstrap.ROUTES["research"], worker["deployment"]["participant"])
        grants = auth.grants_of(worker["deployment"]["participant"])
        granted = research_authorization.ensure_phase_work(auth, execution, pinned, [worker])
        receipt = auth.work_creation(pinned["work_id"])
        self.assertEqual(granted["scope"], "scope:" + execution)
        self.assertEqual(granted["route"], bootstrap.ROUTES["research"])
        self.assertEqual(research_authorization.ensure_phase_work(auth, execution, pinned, [worker]), granted)
        self.assertEqual(auth.work_creation(pinned["work_id"]), receipt)
        self.assertEqual(auth.grants_of(worker["deployment"]["participant"]), grants)
        self.assertNotEqual(pinned["work_id"], phase_pins("storage")["work_id"])
        storage = phase_pins("storage")
        auth.create_work(storage["work_id"], bootstrap.ROUTES["research"], contract="v12-assignment-1",
                         operation_id="belongs-to-another-operation")
        with self.assertRaises(ContractRefusal):
            research_authorization.ensure_phase_work(auth, manual.execution_job_id(job_id, "storage"), storage, [worker])
        self.assertEqual(auth.work_creation(storage["work_id"])["operation_id"], "belongs-to-another-operation")
        with self.assertRaisesRegex(ContractRefusal, "unsettled"):
            run("close-job", "--job", job_id)
        self.assertEqual(self.engine.starts, [])
        # The same CLI closes an empty open Job. The manager/worker acceptance
        # exercises closure after a real retained result.
        document.write_text(json.dumps({"job_id": "empty-research", "scope": ["src"], "wall_seconds": 60}))
        run("create", "--mode", "manual", "--document", str(document))
        # 01L S6b: the old spelling names `run close R` for a Run with no Job,
        # and `job close J` for a Run that has one.
        from tools import command_errors
        with self.assertRaisesRegex(command_errors.CommandRefusal, "belongs to no Job is now `run close R`; use "
                                    "`baton-v12-stack run close empty-research --instance "):
            stack_command.main(["manager", "close-job", "--instance", self.places["instance"], "--job", "empty-research"])
        with self.assertRaisesRegex(command_errors.CommandRefusal, "a Run that a Job owns closes with its Job.*use `baton-v12-stack job close [^'<]+ "
                                    "--instance .* --participant '<owner-participant>' --request-id '<new-uuid>' --outcome '<outcome>' --rationale c`"):
            stack_command.main(["manager", "close-job", "--instance", self.places["instance"], "--job", self.RUN_UUID,
                                "--comment", "c", "--request-id", "o"])
        closed = run("close-job", "--job", "empty-research")
        self.assertEqual(closed["action"], "close-job")
        self.assertEqual(run("close-job", "--job", "empty-research"), closed)
        # `run close` never closes a Run that has a Job: that is `job close J`.
        with self.assertRaisesRegex(command_errors.CommandRefusal, "Run " + self.RUN_UUID + " belongs to Job .*`baton-v12-stack job close "):
            stack_command.main(["run", "close", self.RUN_UUID, "--instance", self.places["instance"], "--comment", "c",
                                "--request-id", "o"])
