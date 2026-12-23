"""W81857 — the level-triggered exchange pass, and the status that stopped lying.

`work/records/2026/09/finding-v12-production-runtime-conversation/`.

TWO DEFECTS, ONE FILE. W76207's control plane stopped at the launch: nothing
commanded a started container, and the projection reported a stage as `running`
on the strength of a runtime identity the start had attached. The live W71917
submission reached a healthy container whose only process was an idle PID 1,
and the board said work was in progress for as long as anybody cared to look.

WHY THE COMMAND IS NOT INSIDE `launch()`. Every reason `_launch` is not inside
`claim()` applies one layer down: a crash between the engine's answer and
anything recording it leaves the next incarnation observing an attached runtime
without calling `launch` again, so a command folded into that call would be
skipped once, permanently, on the path nobody watches. The cases below drive
that exact restart.
"""

import unittest

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import (Unobserved, reconcile, status, submit,
                                   sweep)

if __package__:
    from .fixtures import (NOW, SOON, UUID, FakeOperations, JobManagerCase,
                           job, stage, submission)
else:
    from fixtures import (NOW, SOON, UUID, FakeOperations, JobManagerCase,
                          job, stage, submission)

from baton_v12.job_manager.episodes import identities

from tests.job_manager.fixtures import admitted_submit as submit

STAGE = "job-a/implementation"


class ExchangeCase(JobManagerCase):

    def setUp(self):
        super().setUp()
        self.jobs = self.store()
        submit(self.jobs, submission(jobs=[job("job-a")]))
        self.acts = FakeOperations()
        self.acts.starts(STAGE, attaches=True)

    def started(self):
        """Two ticks: admit, then claim-launch-and-command.

        The second tick does three things because every pass after the claim
        reacquires canonical state: the claim commits, the launch sees a
        claimed stage with no runtime, and the exchange pass sees the runtime
        the launch just attached. That is what level-triggered buys -- a fresh
        container does not wait a whole tick for something to do.
        """
        sweep(self.jobs, self.acts, now=NOW)
        return sweep(self.jobs, self.acts, now=SOON)

    def state(self, stage_id=STAGE):
        return self.projected()[stage_id]

    def projected(self, store=None, acts=None):
        return {one["stage_id"]: one for job_status in
                status(store if store is not None else self.jobs,
                       acts if acts is not None else self.acts,
                       observed_at=SOON)["jobs"]
                for one in job_status["stages"]}

    def spoke(self):
        return [one for one in self.acts.calls
                if one[0] in ("dispatch", "conclude")]

    def answered(self):
        """A started, commanded stage whose worker has answered."""
        self.acts.commands[STAGE] = {"published": True}
        self.started()
        self.acts.commanded(STAGE, state="answered")


class AStartedContainerIsNotWorkInProgress(ExchangeCase):
    """The defect, stated as the property that now holds.

    A runtime identity says a container exists. It does not say a command
    reached it, that a provider was spawned, or that anything is being written
    -- and elapsed time and process health cannot tell the difference either,
    which is why the projection had no way to be wrong loudly.
    """

    def test_a_started_container_nobody_commanded_is_not_running(self):
        self.started()
        held = self.state()
        self.assertEqual(held["state"], "starting")
        self.assertIsNone(held["exchange"])
        self.assertEqual(held["runtime"]["runtime_id"], f"runtime-{STAGE}")

    def test_a_deployment_with_no_exchange_read_says_nobody_looked(self):
        self.started()
        # `starting` AND `exchange: null` ARE ONE ANSWER, and it is honest:
        # this control plane holds no exchange read at all, which is not the
        # same claim as an exchange that has been read and is empty.
        self.assertIsNone(self.state()["exchange"])
        self.assertEqual(self.state()["state"], "starting")

    def test_a_commanded_but_unaccepted_worker_is_waiting(self):
        self.started()
        self.acts.commanded(STAGE)
        held = self.state()
        self.assertEqual(held["state"], "waiting")
        self.assertEqual(held["exchange"]["state"], "waiting")

    def test_the_active_word_is_earned_by_the_workers_receipt(self):
        self.started()
        self.acts.commanded(STAGE, state="working")
        self.assertEqual(self.state()["state"], "running")

    def test_each_kind_names_its_own_active_word_only_once_working(self):
        submit(self.jobs, submission(submission_id="sub-kinds", jobs=[
            job("job-k", stages=[stage("implementation"), stage("review"),
                                 stage("integration")])]))
        for stage_id, expected in (("job-k/implementation", "running"),
                                   ("job-k/review", "reviewing"),
                                   ("job-k/integration", "integrating")):
            with self.subTest(stage=stage_id):
                self.acts.observed(
                    stage_id, claimed_by=True,
                    runtime={"attempt_id": f"attempt:{stage_id}",
                             "runtime_id": "runtime-1",
                             "execution_runtime": "running",
                             "cleanup": None, "assignment": None})
                self.acts.commanded(stage_id, state="working")
                self.assertEqual(self.state(stage_id)["state"], expected)

    def test_an_answered_worker_is_ending_rather_than_completed(self):
        self.started()
        self.acts.commanded(STAGE, state="answered")
        # NOT `completed`. Nothing has frozen the output, taken custody of it
        # or handed the Work on, and reporting a result nobody holds is the
        # same class of claim this Work exists to remove.
        self.assertEqual(self.state()["state"], "answering")

    def test_a_faulted_or_lost_exchange_is_exceptional_and_contained(self):
        self.started()
        for held in ("faulted", "lost", "unreadable"):
            with self.subTest(state=held):
                self.acts.commanded(STAGE, state=held)
                self.assertEqual(self.state()["state"], "exceptional")

    def test_a_receipted_turn_whose_runtime_stopped_is_not_working(self):
        """W81857 review 2026-09-04T03-43-45Z [P1], and the whole cross-product.

        A receipt is durable and a process is not. `working` says the worker
        published its pre-dispatch receipt; it cannot say the worker is still
        there. Only `uncertain` used to be treated as exceptional and every
        other axis value was handed to the exchange mapping alone, so a
        container that died mid-turn kept reporting the active word -- silence
        read as progress, which is the original defect one layer down.
        """
        self.started()
        for axis in ("not-started", "start-requested", "cancel-requested",
                     "stopping", "quiescent", "uncertain", "destroyed"):
            with self.subTest(execution_runtime=axis):
                self.acts.observations[STAGE]["runtime"][
                    "execution_runtime"] = axis
                self.acts.commanded(STAGE, state="working")
                self.assertEqual(self.state()["state"], "exceptional")

    def test_only_an_actually_running_runtime_earns_the_active_word(self):
        self.started()
        self.acts.observations[STAGE]["runtime"]["execution_runtime"] = \
            "running"
        self.acts.commanded(STAGE, state="working")
        self.assertEqual(self.state()["state"], "running")

    def test_a_pre_command_stage_whose_runtime_stopped_is_not_starting(self):
        """The same rule before the command, where it is equally true.

        A container that is not running cannot be commanded and cannot accept
        one, so reporting it as a stage that is about to be given work would be
        the same false patience in an earlier state.
        """
        self.started()
        for state in ("not-requested", "waiting"):
            for axis in ("quiescent", "destroyed", "uncertain"):
                with self.subTest(exchange=state, execution_runtime=axis):
                    self.acts.observations[STAGE]["runtime"][
                        "execution_runtime"] = axis
                    self.acts.commanded(STAGE, state=state)
                    self.assertEqual(self.state()["state"], "exceptional")

    def test_an_answered_terminal_does_not_need_a_live_runtime(self):
        """The one state whose correctness does not depend on the container.

        The ending quiesces the runtime on purpose, so requiring `running`
        here would make a correct mid-ending stage look broken and stop the
        very acts that finish it.
        """
        self.acts.commands[STAGE] = {"published": True}
        self.started()
        self.acts.commanded(STAGE, state="answered")
        for axis in ("running", "stopping", "quiescent", "destroyed"):
            with self.subTest(execution_runtime=axis):
                self.acts.observations[STAGE]["runtime"][
                    "execution_runtime"] = axis
                self.assertEqual(self.state()["state"], "answering")

    def test_a_stopped_runtime_authorizes_no_replay_of_the_turn(self):
        """Reported and contained, never re-commanded.

        Turning an incomplete turn into an ending needs positive evidence and
        a named recovery act; this control plane has neither, so what it does
        is say so and stop asking rather than send a second command.
        """
        self.started()
        self.acts.observations[STAGE]["runtime"]["execution_runtime"] = \
            "quiescent"
        self.acts.commanded(STAGE, state="working")
        before = len(self.spoke())
        sweep(self.jobs, self.acts, now=SOON)
        self.assertEqual(len(self.spoke()), before)
        self.assertEqual(self.state()["state"], "exceptional")

    def test_an_exchange_state_this_build_cannot_name_is_not_the_calmest(self):
        self.started()
        self.acts.commanded(STAGE, state="probably-fine")
        self.assertEqual(self.state()["state"], "exceptional")

    def test_the_status_schema_says_the_vocabulary_moved(self):
        self.assertEqual(status(self.jobs, self.acts,
                                observed_at=NOW)["schema"],
                         "baton.v12.job-status/9")


class AReaderWithNoExchangeStillTellsTheTruth(ExchangeCase):
    """W81857 review 2026-09-04T07-00-54Z [P1]: the read-only surface.

    `job_manager status` is given no deployment factory, so it holds no
    exchange read and honestly answers `exchange: null`. That used to mean it
    skipped the ending-owed rule entirely -- and a stage whose output was
    frozen and whose cleanup had not settled read back `completed` there while
    a serving manager called it `answering`. Same durable state, two answers,
    and the reassuring one belonged to the reader that could see less.

    `exchange: null` reports that nobody looked. It does not make a false
    terminal state truthful, and a dependent gate must not open on one.
    """

    def blind(self):
        """The same store, read through a surface with no exchange reader."""
        acts = FakeOperations()
        acts.observations = {stage_id: dict(held, exchange=None)
                             for stage_id, held
                             in self.acts.observations.items()}
        return acts

    def test_a_frozen_output_with_an_unsettled_cleanup_is_not_completed(self):
        self.answered()
        for cleanup in (None, "pending", "blocked-on-intake"):
            with self.subTest(cleanup=cleanup):
                self.acts.frozen(STAGE, "completed",
                                 execution_runtime="quiescent",
                                 cleanup=cleanup)
                self.assertEqual(self.state()["state"], "answering")
                # AND THE SAME ANSWER WITH THE EXCHANGE TAKEN AWAY. The
                # evidence the reader still has -- the manager's own frozen
                # output and its own cleanup axis -- is enough, which is the
                # whole correction.
                blind = self.blind()
                held = self.projected(acts=blind)[STAGE]
                self.assertEqual(held["state"], "answering")
                self.assertIsNone(held["exchange"])

    def test_a_settled_cleanup_still_projects_the_frozen_disposition(self):
        self.answered()
        for cleanup in ("complete", "retained", "failed"):
            with self.subTest(cleanup=cleanup):
                self.acts.frozen(STAGE, "completed",
                                 execution_runtime="destroyed",
                                 cleanup=cleanup)
                self.assertEqual(self.state()["state"], "completed")
                self.assertEqual(
                    self.projected(acts=self.blind())[STAGE]["state"],
                    "completed")

    def test_no_exchange_read_before_any_answer_is_still_starting(self):
        """The positive control the correction must not break.

        A container that is up and has answered nothing has no frozen output
        either, so the new rule has nothing to fire on and the honest answer
        is unchanged: the container is up and this reader cannot see a turn.
        """
        self.started()
        held = self.projected(acts=self.blind())[STAGE]
        self.assertEqual(held["state"], "starting")
        self.assertIsNone(held["exchange"])

    def test_an_unfinished_ending_opens_no_dependent_gate(self):
        """The consequence that matters most, asserted as its own fact.

        Gates open on `completed` and nothing else, so a stage that is only
        `answering` must leave its successor blocked -- and the reader with no
        exchange must agree, or a dependent stage starts on the strength of a
        result nobody has taken custody of.
        """
        submit(self.jobs, submission(submission_id="sub-gate", jobs=[
            job("job-g", stages=[
                stage("implementation"),
                stage("review", depends_on=[{"job_id": "job-g",
                                             "kind": "implementation"}])])]))
        first, second = "job-g/implementation", "job-g/review"
        self.acts.observed(first, claimed_by=True,
                           runtime={"attempt_id": f"attempt:{first}",
                                    "runtime_id": "runtime-1",
                                    "execution_runtime": "quiescent",
                                    "cleanup": None, "assignment": None})
        self.acts.commanded(first, state="answered")
        self.acts.frozen(first, "completed", execution_runtime="quiescent",
                         cleanup="pending")
        for acts in (self.acts, self.blind()):
            held = self.projected(acts=acts)
            self.assertEqual(held[first]["state"], "answering")
            self.assertEqual(held[second]["state"], "blocked")
            self.assertEqual([one["open"] for one in held[second]["gates"]],
                             [False])
        # AND IT OPENS ONCE THE ENDING ACTUALLY FINISHES.
        self.acts.frozen(first, "completed", execution_runtime="destroyed",
                         cleanup="complete")
        held = self.projected()
        self.assertEqual(held[first]["state"], "completed")
        self.assertEqual(held[second]["state"], "queued")


class TheCommandIsLevelTriggered(ExchangeCase):

    def test_a_started_stage_is_commanded_and_reported(self):
        self.acts.commands[STAGE] = {"published": True}
        report = self.started()
        self.assertEqual([(one["stage_id"], one["outcome"])
                          for one in report["started"]],
                         [(STAGE, "started")])
        self.assertEqual([(one["stage_id"], one["act"], one["outcome"])
                          for one in report["spoken"]],
                         [(STAGE, "dispatch", "performed")])

    def test_the_command_and_the_launch_happen_in_one_tick(self):
        """The stage this tick started is the stage this tick commands.

        The exchange pass reacquires canonical state after the launch, so a
        container that came up a millisecond ago does not wait a whole tick
        for the sequence that gives it something to do.
        """
        self.acts.commands[STAGE] = {"published": True}
        report = self.started()
        self.assertEqual([one[0] for one in self.acts.calls
                          if one[0] in ("launch", "dispatch")],
                         ["launch", "dispatch"])
        self.assertEqual(len(report["spoken"]), 1)

    def test_an_unstarted_stage_is_never_commanded(self):
        """Eligibility is canonical state, not a hopeful attempt.

        Before the launch the stage is queued, then offered, then claimed, and
        none of those has a container to command.
        """
        self.acts.launches.pop(STAGE, None)
        self.acts.commands[STAGE] = {"published": True}
        sweep(self.jobs, self.acts, now=NOW)
        sweep(self.jobs, self.acts, now=NOW)
        self.assertEqual(self.spoke(), [])

    def test_a_commanded_stage_is_not_commanded_again(self):
        self.acts.commands[STAGE] = {"published": True}
        self.started()
        before = len(self.spoke())
        sweep(self.jobs, self.acts, now=SOON)
        self.assertEqual(len(self.spoke()), before)

    def test_a_working_worker_is_never_interrupted(self):
        self.acts.commands[STAGE] = {"published": True}
        self.started()
        self.acts.commanded(STAGE, state="working")
        before = len(self.spoke())
        sweep(self.jobs, self.acts, now=SOON)
        self.assertEqual(len(self.spoke()), before)

    def test_a_restart_before_the_command_publishes_it_once(self):
        """The crash window this pass exists for, driven from both sides.

        A manager that died between the engine's answer and anything recording
        it leaves an attached runtime and no command. The next incarnation
        derives the same act from the same canonical state -- which is what
        level-triggered means -- and the publisher's own derived name is what
        makes a duplicate an adoption rather than a second sequence.
        """
        self.acts.commands[STAGE] = {"published": True}
        self.started()
        resumed = reconcile(self.jobs, self.acts, now=SOON)
        self.assertEqual(resumed["spoken"], [])
        self.assertEqual(len([one for one in self.spoke()
                              if one[0] == "dispatch"]), 1)

    def test_a_deployment_with_no_dispatch_defers_rather_than_pretending(self):
        report = self.started()
        self.assertEqual([(one["act"], one["outcome"])
                          for one in report["spoken"]],
                         [("dispatch", "deferred")])
        self.assertEqual(report["spoken"][0]["detail"]["code"], "capability")

    def test_a_refused_command_leaves_the_next_tick_asking_again(self):
        self.acts.commands[STAGE] = ContractRefusal(
            "refused", "precondition", "the delivery is not ready")
        self.started()
        report = sweep(self.jobs, self.acts, now=SOON)
        self.assertEqual(report["spoken"][0]["outcome"], "deferred")
        self.assertEqual(len([one for one in self.spoke()
                              if one[0] == "dispatch"]), 2)


class TheEndingIsLevelTriggeredToo(ExchangeCase):

    def test_an_answered_stage_is_concluded_and_reported(self):
        self.answered()
        self.acts.endings[STAGE] = {"disposition": "completed"}
        report = sweep(self.jobs, self.acts, now=SOON)
        self.assertEqual([(one["act"], one["outcome"])
                          for one in report["spoken"]],
                         [("conclude", "performed")])

    def test_a_crash_after_the_freeze_still_owes_the_rest_of_the_ending(self):
        """W81857 review 2026-09-04T03-43-45Z [P1], and the case it replaces.

        `test_a_frozen_output_ends_the_asking` asserted the unsafe inverse: it
        required the control plane to STOP asking as soon as an output was
        frozen. The freeze is the third of seven steps, so a process death
        after it left intake, retention, the exact-generation Authority pass
        and cleanup owed forever while every later sweep reported the Work
        `completed` -- finished, on a board, with its assignment still live and
        its result never handed to review.

        This is the same durable state and the opposite expectation.
        """
        self.answered()
        self.acts.endings[STAGE] = {"disposition": "completed"}
        # EXACTLY WHAT `request_freeze` COMMITTED AND NOTHING AFTER IT: the
        # cleanup axis is the last step's own, and it has not moved.
        self.acts.frozen(STAGE, "completed", execution_runtime="quiescent",
                         cleanup="pending")
        before = len(self.spoke())
        report = sweep(self.jobs, self.acts, now=SOON)
        self.assertEqual(self.state()["state"], "answering")
        self.assertEqual([(one["act"], one["outcome"])
                          for one in report["spoken"]],
                         [("conclude", "performed")])
        self.assertEqual(len(self.spoke()), before + 1)

    def test_every_unsettled_cleanup_state_keeps_the_ending_owed(self):
        """Each boundary a crash can land on, between the freeze and the end.

        `blocked-on-intake` is the manager's own answer when cleanup was asked
        for and intake had not happened, and `pending` is where it starts.
        Neither is an ending, so both keep the act owed -- which is what makes
        the whole composition replayable rather than only its first half.
        """
        self.answered()
        self.acts.endings[STAGE] = {"disposition": "completed"}
        for cleanup in (None, "pending", "blocked-on-intake"):
            with self.subTest(cleanup=cleanup):
                self.acts.frozen(STAGE, "completed",
                                 execution_runtime="quiescent",
                                 cleanup=cleanup)
                before = len(self.spoke())
                sweep(self.jobs, self.acts, now=SOON)
                self.assertEqual(self.state()["state"], "answering")
                self.assertEqual(len(self.spoke()), before + 1)

    def test_a_settled_cleanup_is_what_ends_the_asking(self):
        """And only then does the frozen disposition decide the stage.

        `complete`, `retained` and `failed` are the cleanup axis's terminal
        values -- the last substep reached its own ending -- so there is
        nothing left to replay and the stage is what its frozen result says.
        """
        self.answered()
        self.acts.endings[STAGE] = {"disposition": "completed"}
        for cleanup in ("complete", "retained", "failed"):
            with self.subTest(cleanup=cleanup):
                self.acts.frozen(STAGE, "completed",
                                 execution_runtime="destroyed",
                                 cleanup=cleanup)
                before = len(self.spoke())
                sweep(self.jobs, self.acts, now=SOON)
                self.assertEqual(self.state()["state"], "completed")
                self.assertEqual(len(self.spoke()), before)

    def test_a_restart_in_the_middle_of_the_ending_replays_it(self):
        """The window from the other side: a resumed manager, not a next tick.

        Nothing is carried across the restart. The act is derived from the
        same canonical state -- an answered exchange whose cleanup axis has not
        settled -- so `reconcile` owes exactly what a running manager would.
        """
        self.answered()
        self.acts.endings[STAGE] = {"disposition": "completed"}
        self.acts.frozen(STAGE, "completed", execution_runtime="quiescent",
                         cleanup="blocked-on-intake")
        mark = len(self.spoke())
        resumed = reconcile(self.jobs, self.acts, now=SOON)
        self.assertEqual([one["act"] for one in resumed["spoken"]],
                         ["conclude"])
        self.assertEqual([one[0] for one in self.spoke()[mark:]], ["conclude"])

    def test_an_unfinished_ending_is_never_reported_completed(self):
        """The projection half, stated on its own.

        A frozen output no longer outranks an owed ending, whatever its
        disposition says, because the disposition describes the worker's
        answer and not what became of it.
        """
        self.answered()
        for disposition in ("completed", "unable", "cancelled"):
            with self.subTest(disposition=disposition):
                self.acts.frozen(STAGE, disposition,
                                 execution_runtime="quiescent",
                                 cleanup="pending")
                self.assertEqual(self.state()["state"], "answering")

    def test_a_restart_after_the_answer_resumes_only_the_owed_ending(self):
        """No second command, ever, on the path a restart takes.

        The command is already on disk and the worker has already answered it;
        what a resumed manager owes is the ending, and asking for a turn again
        would be a second provider invocation on the one path nobody watches.
        """
        self.answered()
        self.acts.endings[STAGE] = {"disposition": "completed"}
        mark = len(self.spoke())
        reconcile(self.jobs, self.acts, now=SOON)
        self.assertEqual([one[0] for one in self.spoke()[mark:]],
                         ["conclude"])

    def test_a_refused_ending_is_contained_and_asked_again(self):
        self.answered()
        self.acts.endings[STAGE] = ContractRefusal(
            "refused", "precondition", "the runtime is not quiescent")
        report = sweep(self.jobs, self.acts, now=SOON)
        self.assertEqual(report["spoken"][0]["outcome"], "deferred")
        self.assertEqual(self.state()["state"], "answering")

    def test_one_stages_refusal_leaves_another_stage_observable(self):
        submit(self.jobs, submission(submission_id="sub-two",
                                     jobs=[job("job-c"), job("job-d")]))
        for stage_id in ("job-c/implementation", "job-d/implementation"):
            self.acts.observed(
                stage_id, claimed_by=True,
                runtime={"attempt_id": f"attempt:{stage_id}",
                         "runtime_id": "runtime-1",
                         "execution_runtime": "running",
                         "cleanup": None, "assignment": None})
            self.acts.commanded(stage_id, state="answered")
        self.acts.endings["job-c/implementation"] = ContractRefusal(
            "refused", "precondition", "not quiescent")
        self.acts.endings["job-d/implementation"] = {"disposition": "completed"}
        report = sweep(self.jobs, self.acts, now=SOON)
        spoken = {one["stage_id"]: one["outcome"] for one in report["spoken"]}
        self.assertEqual(spoken["job-c/implementation"], "deferred")
        self.assertEqual(spoken["job-d/implementation"], "performed")
        self.assertEqual(self.projected()["job-d/implementation"]["state"],
                         "answering")

    def test_a_read_only_status_surface_never_commands_or_concludes(self):
        self.answered()
        before = len(self.spoke())
        status(self.jobs, self.acts, observed_at=SOON)
        status(self.jobs, Unobserved(), observed_at=SOON)
        self.assertEqual(len(self.spoke()), before,
                         "status is a read; it asks nobody to do anything")


class ACHECKPOINTPROFILESOwnRefusalDoesNotEndTheLoop(ExchangeCase):
    """W197661 c200000 measured this against the installed deployment.

    `checkpoint_profiles.freeze` refused a dirty private line, and
    `source_profiles.checkout.ProfileRefusal` is an `Exception` rather than a
    `ContractRefusal` -- so it propagated out of `sweep` and ENDED `serve` with
    a traceback. One unfreezable checkpoint stopped every Job that manager
    served, and the deferral machinery that exists for exactly this cut point
    never saw it.

    INJECTED BY TYPE, not by reaching into a real profile: what is at issue is
    which exception this loop treats as a condition.
    """

    def refusal(self):
        from baton_v12.source_profiles.checkout import ProfileRefusal

        return ProfileRefusal("a checkpoint freezes a clean committed "
                              "candidate; the private line still has tracked "
                              "or untracked worktree changes")

    def test_the_sweep_SURVIVES_it(self):
        self.answered()
        self.acts.endings[STAGE] = self.refusal()
        report = sweep(self.jobs, self.acts, now=SOON)
        self.assertEqual([(one["act"], one["outcome"])
                          for one in report["spoken"]],
                         [("conclude", "deferred")])

    def test_the_REASON_is_durable_and_names_the_type(self):
        """An operator meets this in the projection, not in a log nobody
        kept."""
        self.answered()
        self.acts.endings[STAGE] = self.refusal()
        sweep(self.jobs, self.acts, now=SOON)
        found = self.state()
        held = found.get("deferral") or []
        self.assertTrue(held, found)
        self.assertEqual(held[0]["act"], "conclude")
        self.assertIn("ProfileRefusal", held[0]["message"])
        self.assertIn("clean committed candidate", held[0]["message"])

    def test_it_is_ASKED_AGAIN_and_succeeds_once_the_line_is_clean(self):
        """Level-triggered: the refusal is a condition, so the ending is still
        owed."""
        self.answered()
        self.acts.endings[STAGE] = self.refusal()
        sweep(self.jobs, self.acts, now=SOON)
        self.acts.endings[STAGE] = {"disposition": "completed"}
        report = sweep(self.jobs, self.acts, now=SOON)
        self.assertEqual([(one["act"], one["outcome"])
                          for one in report["spoken"]],
                         [("conclude", "performed")])

    def test_a_PROGRAMMING_ERROR_still_escapes(self):
        """Not a catch-all. There is no record proving a programming error was
        contained, and burying one as a transient per-stage condition is how it
        never gets fixed."""
        self.answered()
        self.acts.endings[STAGE] = TypeError("this is a defect, not a "
                                             "condition")
        with self.assertRaises(TypeError):
            sweep(self.jobs, self.acts, now=SOON)

    def test_an_ORDINARY_refusal_keeps_its_own_category_and_code(self):
        """Only the foreign type is translated; a ContractRefusal already says
        what it is, and rewriting it would lose the reason."""
        from baton_v12.contracts import ContractRefusal

        self.answered()
        self.acts.endings[STAGE] = ContractRefusal(
            "refused", "capability", "this deployment has no such capability")
        sweep(self.jobs, self.acts, now=SOON)
        held = (self.state().get("deferral") or [])[0]
        self.assertEqual(held["code"], "capability")

    def test_a_refused_conclude_publishes_its_exits_as_data_once(self):
        """09A review r1 item 4: a refused conclude's exits (a line over its
        ceiling names cancel and replace) reach the projected deferral and the
        status reader, journalled once; a repeat tick writes nothing new."""
        from baton_v12 import exits
        from baton_v12.contracts import ContractRefusal
        from tools import job_observation

        self.answered()
        carried = [exits.exit("cancel", ["baton-v12-stack", "job", "cancel", "<job>"], "cancel it", ["<job>"])]
        self.acts.endings[STAGE] = exits.attach(ContractRefusal("integrity", "limit", "over the ceiling"), carried)
        sweep(self.jobs, self.acts, now=SOON)
        held = (self.state().get("deferral") or [])[0]
        self.assertEqual((held["act"], held["exits"]), ("conclude", carried))
        operation = held["operation_id"]
        sweep(self.jobs, self.acts, now=SOON)
        self.assertEqual((self.state().get("deferral") or [])[0]["operation_id"], operation)
        stage = dict(self.state(), attempt_id=held["attempt_id"])
        self.assertEqual([one["label"] for one in job_observation.refresh_exits(stage)], ["cancel"])


class AnIntegrationStageOwesConcludeAndNeverDispatch(ExchangeCase):
    """W126558: what the sweep asks for, which is the point of the state.

    `EXCHANGE_OWED` maps `starting` to `dispatch` and `answering` to
    `conclude`. An integration stage with no observation projected `starting`,
    so every ordinary tick asked for a worker exchange dispatch -- an act
    nothing on this path can perform, against a stage that had no exchange to
    dispatch into. With its own observation it owes `conclude`, and the driver
    decides from there.
    """

    STAGE_ID = "job-i/integration"
    ASSIGNMENT = {"work_ref": {"authority_uuid": UUID,
                               "work_id": "0000000a-W1"},
                  "participant": "baton.integrator", "generation": 5}

    def setUp(self):
        super().setUp()
        # ITS OWN STORE AND ITS OWN SUBMISSION IDENTITY. `ExchangeCase` submits
        # an implementation Job into the store it opens, and recording a
        # different document under that submission's id is an operation
        # collision rather than a second submission.
        self.jobs = self.store()
        submit(self.jobs, submission(submission_id="sub-integration",
                                     jobs=[job("job-i", stages=[
                                         stage("integration")])]))
        self.acts = FakeOperations()

    def observing(self, state, execution_runtime="destroyed"):
        import copy

        offer_id, attempt_id = identities(UUID, self.STAGE_ID, 1)[:2]
        self.acts.observed(
            self.STAGE_ID, claimed_by=True,
            runtime={"attempt_id": attempt_id, "runtime_id": "runtime-1",
                     "execution_runtime": execution_runtime,
                     "assignment": copy.deepcopy(self.ASSIGNMENT)},
            integration={
                "schema": "baton.v12.integration-stage-observation/1",
                "stage_id": self.STAGE_ID, "episode": 1,
                "attempt_id": attempt_id, "offer_id": offer_id,
                "assignment": copy.deepcopy(self.ASSIGNMENT),
                "state": state, "completion": None})

    def owed(self):
        from baton_v12.job_manager.projection import (owed_exchange,
                                                      stage_states)

        held = stage_states(self.jobs, self.acts)
        return [act for act, _attempt in owed_exchange(held)]

    def test_an_answered_integration_owes_conclude(self):
        self.observing("answered")
        self.assertEqual(self.owed(), ["conclude"])

    def test_a_quiet_pending_integration_owes_conclude(self):
        self.observing("pending", execution_runtime="quiescent")
        self.assertEqual(self.owed(), ["conclude"])

    def test_a_running_integration_owes_nothing(self):
        self.observing("pending", execution_runtime="running")
        self.assertEqual(self.owed(), [])

    def test_a_completed_or_held_integration_owes_nothing(self):
        """`completed` and `exceptional` are both outside `EXCHANGE_OWED`, so
        neither asks for anything more."""
        for state in ("completed", "held"):
            with self.subTest(state=state):
                self.setUp()
                self.observing(state)
                if state == "completed":
                    held = self.acts.observations[self.STAGE_ID]
                    # PRE-EXISTING (W197661 claim199391): this account omitted
                    # `source_proposal_id` and `result_id`, which
                    # `delegation.INTEGRATION_COMPLETION_MEMBERS` requires.
                    # `result_id` is NULL because a reconciliation result id
                    # means a reconciled import, which starts no runtime.
                    held["integration"]["completion"] = {
                        "proposal_id": "proposal-1",
                        "source_proposal_id": "proposal-0",
                        "result_id": None,
                        "integration_receipt_id": "receipt-1",
                        "entry_id": "entry-1", "lease_id": "lease-1",
                        "fence": 2,
                        "handoff_operation_id": "pass:attempt-1",
                        "to_route": "rview", "runtime_id": "runtime-1",
                        "execution_runtime": "destroyed"}
                self.assertEqual(self.owed(), [])

    def test_the_sweep_calls_conclude_and_never_dispatch(self):
        self.observing("answered")
        sweep(self.jobs, self.acts, now=SOON)
        self.assertEqual([one[0] for one in self.spoke()], ["conclude"])


class ASettledRemovalIsOverAndNeverRedispatched(ExchangeCase):
    """W386766 (owner ruling 2026-11-28): a settlement removal ends the episode.

    `settlement-remove` destroys the runtime, settles cleanup and takes the exchange with it, leaving the episode
    open. M386700 then projected `starting`, which owes `dispatch`, and every sweep asked for a refused dispatch.
    """

    def removed(self, terminal=None):
        self.started()
        held = self.acts.observations[STAGE]
        held["runtime"] = dict(held["runtime"], execution_runtime="destroyed", cleanup="retained")
        held["exchange"] = None
        held["removal"] = {"attempt_id": held["runtime"]["attempt_id"], "reason": "settlement", "removed": True,
                           "execution_runtime": "destroyed", "cleanup": "retained", "terminal": terminal}

    def dispatches(self):
        return [one for one in self.acts.calls if one[0] == "dispatch"]

    def test_a_settled_removal_is_exceptional_and_owes_nothing_across_a_restart(self):
        self.removed()
        before = len(self.dispatches())
        self.assertEqual(self.state()["state"], "exceptional")
        sweep(self.jobs, self.acts, now=SOON)
        self.jobs.close()
        self.jobs = self.store(incarnation="jobs-2")
        for _ in range(3):
            sweep(self.jobs, self.acts, now=SOON)
        self.assertEqual(len(self.dispatches()), before)
        held = self.state()
        self.assertEqual(held["state"], "exceptional")
        self.assertEqual(held["removal"]["reason"], "settlement")

    def test_a_genuinely_starting_attempt_still_starts_and_is_dispatched(self):
        self.started()
        for axis, cleanup in (("running", None), ("starting", None), ("destroyed", None), ("destroyed", "pending")):
            with self.subTest(execution_runtime=axis, cleanup=cleanup):
                held = self.acts.observations[STAGE]
                held["runtime"] = dict(held["runtime"], execution_runtime=axis, cleanup=cleanup)
                held["exchange"] = None
                self.assertEqual(self.state()["state"], "exceptional" if axis == "destroyed" else "starting")
                self.assertNotIn("removal", self.state())

    def test_a_completed_attempt_keeps_completed(self):
        self.answered()
        self.acts.frozen(STAGE, "completed", execution_runtime="destroyed", cleanup="retained")
        self.acts.observations[STAGE]["exchange"] = None
        self.assertEqual(self.state()["state"], "completed")


    def historical_profile_fixture(self):
        """Deterministic field shape: released review episodes 4/5, old dispatch refusal."""
        import copy
        from baton_v12.job_manager import activate_pool, episodes, scheduler, submission as submitted
        from baton_v12.job_manager import delegation, manager
        from . import test_final_allocation_release as pool_fixture
        stage_id = "c340039e/review"
        old_profile = "sha256:" + "7b2f1f49" * 8
        new_profile = "sha256:" + "b3817e0f" * 8
        submit(self.jobs, submission(submission_id="historical-review", jobs=[
            job("c340039e", stages=[stage("review", profile_digest=old_profile)])]))
        for _ in range(3):
            live = episodes.live_of(self.jobs, stage_id)
            episodes.end_episode(self.jobs, live, "cancelled", 2)
            episodes.open_next(self.jobs, stage_id, episodes.episode_of(self.jobs, stage_id, live["episode"]))
        pool = pool_fixture.one_each()
        pool["workers"][1]["profile_digest"] = old_profile
        activate_pool(self.jobs, pool, pool_fixture.principals(pool))
        old = self.attempting(self.jobs, stage_id)
        scheduler.reserve(self.jobs, old)
        self.assertEqual(manager._defer(self.jobs, manager._owed_of(old, "dispatch"),
                         dict(category="refused", code="precondition", message="runtime cannot dispatch")),
                         {"recorded": True})
        scheduler.release(self.jobs, old["attempt_id"], "cleanup-retained")
        episodes.end_episode(self.jobs, episodes.live_of(self.jobs, stage_id), "cancelled", 2)
        episodes.open_next(self.jobs, stage_id, episodes.episode_of(self.jobs, stage_id, 4))
        pool = copy.deepcopy(pool)
        pool["workers"][1]["profile_digest"] = new_profile
        pool["stage_image_upgrades"] = {stage_id: dict(worker_id="review", kind="review",
                                                       original_name="reference", original_digest=old_profile)}
        activate_pool(self.jobs, pool, pool_fixture.principals(pool))
        current = scheduler.effective_stage(self.attempting(self.jobs, stage_id), pool)
        scheduler.reserve(self.jobs, current)
        scheduler.release(self.jobs, current["attempt_id"], "cleanup-retained")
        observations = {}
        for attempt in (old, current):
            self.acts.committed("admit", attempt["offer_id"], intent=delegation.stage_intent(
                attempt, submitted.job_of(self.jobs, "c340039e")))
            self.acts.observed(stage_id, claimed_by=attempt["offer_id"], runtime=dict(
                attempt_id=attempt["attempt_id"], runtime_id="runtime-" + str(attempt["episode"]),
                execution_runtime="destroyed", cleanup="retained", assignment=None),
                output=dict(attempt_id=attempt["attempt_id"], result_id="result-" + str(attempt["episode"]),
                            disposition="completed", artifacts=[]))
            observations[attempt["attempt_id"]] = copy.deepcopy(self.acts.observations[stage_id])
        original_observe = self.acts.observe
        self.acts.observe = lambda attempt: observations.get(attempt["attempt_id"], original_observe(attempt))
        return stage_id, old, current, observations

    def test_released_history_uses_its_own_profile_on_status_and_upgrade_read(self):
        import copy
        import json
        from pathlib import Path
        from unittest import mock
        from types import SimpleNamespace
        from baton_v12.job_manager import delegation, scheduler
        from tools import instance, job_status, runtime_upgrade
        stage_id, old, current, observations = self.historical_profile_fixture()
        # Canonical offer records are real; runtime observations simulate the stopped field attempts.
        before = list(self.jobs._connection.iterdump())
        calls = copy.deepcopy(self.acts.calls)
        control = self.control()
        for record in self.acts.journal.values():
            control.transact(record["operation_id"], "offer.issue", record["signature"],
                             lambda _, r=record: json.loads(r["result"]))
        control_before = list(control._connection.iterdump())
        config = Path(self.root) / "deployment.json"
        config.write_text(json.dumps({"authority_store": None}))
        document = dict(job_store=self.job_path, control_store=self.control_path,
                        authority_uuid=UUID, deployment=str(config))
        with mock.patch.object(delegation.ManagerOperations, "observe", side_effect=self.acts.observe), \
                mock.patch("tools.stage_execution.observation_from", return_value=SimpleNamespace(observe_exchange=lambda _: None)):
            readers = {"fixture": lambda: status(self.jobs, self.acts, observed_at=SOON),
                       "status": lambda: job_status.read(instance.settings(document)),
                       "upgrade": lambda: runtime_upgrade._quiet(document, job_status.read)}
            for name, read in readers.items():
                with self.subTest(reader=name):
                    result = read()
                    review = next(s for j in result["jobs"] for s in j["stages"] if s["stage_id"] == stage_id)
                    self.assertEqual((review["episode"], review["attempt_id"], review["profile_digest"], review["state"]),
                                     (5, current["attempt_id"], current["profile_digest"], "completed"))
                    self.assertFalse(review["deferral"][0]["outstanding"])
                    self.assertEqual(review["deferral"][0]["attempt_id"], old["attempt_id"])
                    self.assertEqual(review["runtime"]["runtime_id"], observations[current["attempt_id"]]["runtime"]["runtime_id"])
                    self.assertEqual(review["runtime"]["execution_runtime"], "destroyed")
        self.assertEqual(list(self.jobs._connection.iterdump()), before)
        self.assertEqual(list(control._connection.iterdump()), control_before)
        self.assertEqual(self.acts.calls, calls)
        self.assertTrue(all(a["allocation_state"] == "released" for a in scheduler.allocation_rows(self.jobs, stage_id)))

    def test_historical_profile_does_not_hide_conflicting_offer_or_claim(self):
        import json
        stage_id, old, current, observations = self.historical_profile_fixture()
        operation = self.acts.canonical_operation("admit", old["offer_id"])
        record = self.acts.journal[operation]
        original = record["signature"]
        for member in ("profile_digest", "work_id", "runtime_attempt_id", "input_digest", "policy_digest", "offer_id"):
            with self.subTest(member=member):
                changed = json.loads(original)
                changed["operands"][member] = "foreign"
                record["signature"] = json.dumps(changed)
                with self.assertRaises(ContractRefusal) as raised:
                    self.state(stage_id)
                self.assertEqual(raised.exception.code, "operation-collision")
        record["signature"] = original
        observations[old["attempt_id"]]["claimed_by"] = "foreign-offer"
        with self.assertRaises(ContractRefusal) as raised:
            self.state(stage_id)
        self.assertEqual(raised.exception.code, "operation-collision")

        observations[old["attempt_id"]]["claimed_by"] = old["offer_id"]
        record["signature"] = "unreadable"
        with self.assertRaises(ContractRefusal) as raised:
            self.state(stage_id)
        self.assertEqual(raised.exception.code, "schema")
        record["signature"] = original
        operation = self.acts.canonical_operation("admit", current["offer_id"])
        changed = json.loads(self.acts.journal[operation]["signature"])
        changed["operands"]["profile_digest"] = old["profile_digest"]
        self.acts.journal[operation]["signature"] = json.dumps(changed)
        with self.assertRaises(ContractRefusal) as raised:
            self.state(stage_id)
        self.assertEqual(raised.exception.code, "operation-collision")

    def test_historical_uncertain_runtime_or_cleanup_keeps_refusal_outstanding(self):
        stage_id, old, current, observations = self.historical_profile_fixture()
        runtime = observations[old["attempt_id"]]["runtime"]
        for axis, cleanup in (("destroyed", "pending"), ("uncertain", "retained"), ("running", "retained")):
            with self.subTest(axis=axis, cleanup=cleanup):
                runtime.update(execution_runtime=axis, cleanup=cleanup)
                self.assertTrue(self.state(stage_id)["deferral"][0]["outstanding"])


class EndedAttemptDispatchFence(ExchangeCase):
    def test_stopped_pending_cleanup_never_dispatches_on_sweep_or_restart(self):
        self.started()
        held = self.acts.observations[STAGE]
        before = len(self.spoke())
        for axis in ("quiescent", "destroyed", "absent"):
            for exchange in (None, {"state": "not-requested"}):
                with self.subTest(axis=axis, exchange=exchange):
                    held["runtime"].update(execution_runtime=axis, cleanup="pending")
                    held["exchange"] = exchange
                    self.assertEqual(self.state()["state"], "exceptional")
                    sweep(self.jobs, self.acts, now=SOON)
                    self.jobs.close()
                    self.jobs = self.store(incarnation="restarted")
                    reconcile(self.jobs, self.acts, now=SOON)
                    self.assertEqual(len(self.spoke()), before)

    def test_committed_intent_fences_before_axis_update_and_requires_both_identities(self):
        self.started()
        held = self.acts.observations[STAGE]
        runtime = held["runtime"]
        held["exchange"] = None
        held["removal"] = dict(attempt_id=runtime["attempt_id"], runtime_id=runtime["runtime_id"],
                               reason="settlement", removed=False)
        before = len(self.spoke())
        self.assertEqual(self.state()["state"], "exceptional")
        reconcile(self.jobs, self.acts, now=SOON)
        self.assertEqual(len(self.spoke()), before)
        for member in ("attempt_id", "runtime_id"):
            original = held["removal"][member]
            held["removal"][member] = "some-other-identity"
            self.assertEqual(self.state()["state"], "starting")
            held["removal"][member] = original
        held["runtime"]["attempt_id"] = "some-other-attempt"
        held["runtime"]["execution_runtime"] = "destroyed"
        self.assertEqual(self.state()["state"], "starting")

    def test_missing_exchange_and_uncertainty_keep_existing_behavior(self):
        self.started()
        held = self.acts.observations[STAGE]
        held["exchange"] = None
        for axis, expected in (("running", "starting"), ("starting", "starting"), ("uncertain", "exceptional")):
            held["runtime"]["execution_runtime"] = axis
            self.assertEqual(self.state()["state"], expected)


    def test_refusal_becomes_historical_only_after_cleanup_and_release_including_old_episode(self):
        from baton_v12.job_manager import activate_pool, episodes, scheduler
        from . import test_final_allocation_release as pool_fixture
        self.acts.commands[STAGE] = ContractRefusal("refused", "precondition", "runtime cannot dispatch")
        self.started()
        attempt = self.attempting(self.jobs)
        pool = pool_fixture.one_each()
        activate_pool(self.jobs, pool, pool_fixture.principals(pool))
        scheduler.reserve(self.jobs, attempt)
        held = self.acts.observations[STAGE]
        held["runtime"].update(execution_runtime="destroyed", cleanup="pending")
        held["exchange"] = None
        before = len(self.spoke())
        sweep(self.jobs, self.acts, now=SOON)
        self.assertEqual(scheduler.allocation_of(self.jobs, attempt["attempt_id"])["allocation_state"], "reserved")
        self.assertTrue(self.state()["deferral"][0]["outstanding"])
        held["runtime"]["cleanup"] = "retained"
        self.assertTrue(self.state()["deferral"][0]["outstanding"])
        sweep(self.jobs, self.acts, now=SOON)
        self.assertEqual(scheduler.allocation_of(self.jobs, attempt["attempt_id"])["allocation_state"], "released")
        self.assertFalse(self.state()["deferral"][0]["outstanding"])
        self.assertEqual(len(self.spoke()), before)
        original = self.state()["deferral"][0]
        episodes.end_episode(self.jobs, episodes.live_of(self.jobs, STAGE), "cancelled", 2)
        self.jobs.close()
        self.jobs = self.store(incarnation="historical")
        historical = self.state()["deferral"][0]
        self.assertFalse(historical["outstanding"])
        for key in ("message", "since", "observed", "attempt_id", "operation_id"):
            self.assertEqual(historical[key], original[key])
        # Even a released allocation cannot conceal unfinished cleanup.
        held["runtime"]["cleanup"] = "pending"
        self.assertTrue(self.state()["deferral"][0]["outstanding"])


class SettlementIntentObservation(JobManagerCase):
    def test_committed_intent_survives_restart_before_runtime_update(self):
        from tests.manager import test_attempts as fixture
        from baton_v12.worker_manager import ControlStore, request_runtime_start
        from baton_v12.worker_manager import intake
        from baton_v12.worker_manager.store import manager_signature
        case = fixture.TheRuntimeIsStartedOnceAndReconciled()
        self.addCleanup(case.doCleanups)
        case.setUp()
        attempt = case.activated()
        request_runtime_start(case.store, fixture.Adapter(), attempt_id=attempt)
        operations = self.operations(control=case.store)
        self.assertIsNone(operations._removal(attempt))
        kind = "runtime.owner-start-retained.intent"
        operands = dict(attempt_id=attempt, runtime_id="runtime-1", assignment=case.expect())
        # Simulate the committed cut in settle_ended_attempt, with the old axis still running.
        case.store.transact("runtime.owner-start-retained:" + attempt + ":intent", kind,
                            manager_signature(kind, operands), lambda _: operands)
        for restart in (False, True):
            if restart:
                case.store.close()
                case.store = ControlStore.open(case.path, incarnation="restarted", clock=lambda: NOW)
                self.addCleanup(case.store.close)
                operations = self.operations(control=case.store)
            found = operations._removal(attempt)
            self.assertEqual(found["runtime_id"], "runtime-1")
            self.assertEqual(found["attempt_id"], attempt)
            self.assertEqual(found["execution_runtime"], "running")
            self.assertFalse(found["removed"])
            self.assertEqual(intake.settlement_intent_of(case.store, attempt_id=attempt)["reason"], "settlement")
