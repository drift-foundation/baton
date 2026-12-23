"""Job 054 -- every implementation-review Run's correction rounds are finite.

The 04R incident (Run e34175e3, 2026-12-15): 25 consecutive changes-requested
rounds, each followed by a re-dispatched implementer that resubmitted the
identical candidate, because a Run admitted under no control profile had no
correction-round allowance. These cases prove the bound and the hold over the
REAL custody provider (`test_review_driver.DriverCase`: a real control store,
line, writers, checkpoints and verdicts) and the real Job store; only the
checkpoint profile, the fence port and the Authority are deterministic fakes.
"""

import threading
import unittest

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import (JobStore, Unobserved, correction_hold,
                                   episodes, job_control, owed_acts, status)

from tests.job_manager import test_review_driver as driver
from .fixtures import NOW, UUID, WORK_A, WORK_B, JobManagerCase, admitted_submit, job, stage, submission


def _gates(answered):
    return {one["kind"]: [gate["state"] for gate in one["gates"]]
            for one in answered["jobs"][0]["stages"]}


class _Repeating(driver.Profile):
    """A checkpoint profile whose NEXT freeze repeats the previous commit."""

    repeat = False

    def freeze(self, repository, *, line_id, revision, declared_base):
        if not self.repeat:
            return super().freeze(repository, line_id=line_id,
                                  revision=revision,
                                  declared_base=declared_base)
        previous = self.held[revision - 1]
        evidence = dict(previous,
                        reference=f"checkpoint/{line_id}/{revision}")
        self.by_reference[evidence["reference"]] = evidence
        self.current_revision = revision - 1
        return dict(evidence)


class HoldCase(driver.DriverCase):

    def setUp(self):
        super().setUp()
        self.profile = _Repeating()

    def rejected(self, rounds, *, configured=None):
        """`rounds` corrected changes-requested rounds, then one more verdict."""
        based = None
        for number in range(1, rounds + 1):
            held = self.round(number, "changes-requested", based=based)
            self.correct(held, configured=configured)
            based = held["checkpoint_id"]
        return self.round(rounds + 1, "changes-requested", based=based)

    def answered(self, round_):
        return {"outcome": "correction", "line_id": self.line["line_id"],
                "checkpoint_id": round_["checkpoint_id"],
                "verdict_id": round_["verdict_id"]}

    def resubmitted(self, number, based, *, identical):
        """One implementation attempt after a verdict: writer and checkpoint."""
        from baton_v12.job_manager import review_driver
        from baton_v12.worker_manager import freeze_checkpoint
        writer_attempt = self.attempt(f"writer-attempt-{number}", number,
                                      driver.WRITER,
                                      f"writer-principal-{number}")
        writer = review_driver.prepare_implementation(
            self.control, line_id=self.line["line_id"],
            attempt_id=writer_attempt, generation=number,
            worker_id=f"impl-worker-{number}", profile=self.profile,
            based_checkpoint_id=based)
        self.completed(writer_attempt)
        self.profile.repeat = identical
        try:
            return freeze_checkpoint(
                self.control, writer_id=writer["writer_id"],
                generation=number, profile=self.profile,
                port=self.port(driver.WRITER))
        finally:
            self.profile.repeat = False

    def projected(self):
        return status(self.jobs, Unobserved(), observed_at=NOW)

    def owed(self):
        return [one for one in owed_acts(self.jobs, Unobserved())
                if one["job_id"] == "job-a"]


class TheAllowanceIsExhaustedAndTheRunHolds(HoldCase):

    def test_the_default_is_five_and_the_sixth_verdict_holds_with_nothing_redispatched(self):
        self.assertEqual(job_control.DEFAULT_CORRECTION_ROUNDS, 5)
        sixth = self.rejected(5)
        self.assertEqual(job_control.rounds_used_in(self.jobs._connection,
                                                    "job-a"), 5)
        held = correction_hold.hold_exhausted(
            self.jobs, self.control, job_id="job-a",
            answered=self.answered(sixth))
        self.assertEqual(held["reason"], correction_hold.EXHAUSTED)
        self.assertEqual(held["bound"]["implementation"]["stage_id"], "job-a/implementation")
        self.assertEqual((held["used"], held["allowance"], held["origin"]),
                         (5, 5, "default"))
        self.assertEqual(held["verdict"]["verdict_id"], sixth["verdict_id"])
        self.assertEqual(held["verdict"]["findings"]["locator"],
                         "custody/review-attempt-6/findings")
        # THE ROUND IS REFUSED, AND NOTHING MOVED.
        before = episodes.live_of(self.jobs, "job-a/implementation")
        caught = self.refusal(self.correct, sixth)
        self.assertIn("permits 5 correction round(s) and 5 were used",
                      caught.message)
        self.assertEqual(episodes.live_of(self.jobs, "job-a/implementation"),
                         before)
        # NOTHING IS OWED: every stage is closed by the hold.
        self.assertEqual(self.owed(), [])
        answered = self.projected()
        for kind, gates in _gates(answered).items():
            self.assertIn(correction_hold.GATE_STATE, gates, kind)
        job = answered["jobs"][0]
        self.assertEqual(job["correction_hold"]["operation_id"],
                         held["operation_id"])
        text = job["correction_hold"]["message"]
        for needle in ("HOLDS for the owner", "used 5 of 5 (default; rounds count this Run and its "
                       "predecessor Runs in the replacement lineage)",
                       sixth["verdict_id"], "custody/review-attempt-6/findings",
                       # 08W: rendered from its argv (`correction_hold.exits`), placeholders quoted.
                       "baton-v12-stack run start-phase job-a --instance "
                       "'<instance>' --phase implementation --request-id "
                       "'<fresh-uuid>'",
                       "baton-v12-stack run thread ruling job-a",
                       "baton-v12-stack job cancel "):
            self.assertIn(needle, text)
        self.assertEqual([one["action"] for one in job["correction_hold"]["commands"]],
                         ["continue one more round",
                          "revise the direction (then continue as above)",
                          "cancel"])
        # AN EXACT RETRY REPLAYS THE SAME HOLD.
        self.assertEqual(correction_hold.hold_exhausted(
            self.jobs, self.control, job_id="job-a",
            answered=self.answered(sixth)), held)

    def test_a_round_inside_the_allowance_opens_and_records_no_hold(self):
        fifth = self.rejected(4)
        self.assertIsNone(correction_hold.hold_exhausted(
            self.jobs, self.control, job_id="job-a",
            answered=self.answered(fifth)))
        self.correct(fifth)
        self.assertIsNone(correction_hold.current(self.jobs, "job-a"))

    def test_the_deployment_configures_the_allowance(self):
        second = self.rejected(1, configured=1)
        held = correction_hold.hold_exhausted(
            self.jobs, self.control, job_id="job-a",
            answered=self.answered(second), configured=1)
        self.assertEqual((held["used"], held["allowance"], held["origin"]),
                         (1, 1, "deployment correction_rounds"))
        with self.assertRaises(ContractRefusal) as caught:
            job_control.configured_rounds(-1)
        self.assertIn("correction_rounds", caught.exception.message)
        for value in (True, "5", 101, None):
            with self.assertRaises(ContractRefusal):
                job_control.configured_rounds(value)


class AnIdenticalResubmissionHolds(HoldCase):

    def test_the_same_commit_after_changes_requested_holds_before_any_review(self):
        first = self.round(1, "changes-requested")
        self.correct(first)
        again = self.resubmitted(2, first["checkpoint_id"], identical=True)
        self.assertEqual(again["evidence"]["head"],
                         first["checkpoint"]["evidence"]["head"])
        held = correction_hold.hold_identical(
            self.jobs, self.control, job_id="job-a",
            checkpoint_id=again["checkpoint_id"])
        self.assertEqual(held["reason"], correction_hold.IDENTICAL)
        self.assertEqual(held["verdict"]["verdict_id"], first["verdict_id"])
        self.assertTrue(held["candidate"]["same_commit"])
        self.assertEqual((held["used"], held["allowance"]), (1, 5))
        # THE REVIEW IS NEVER ADMISSIBLE ON IT.
        self.assertEqual(self.owed(), [])
        gates = _gates(self.projected())
        self.assertIn(correction_hold.GATE_STATE, gates["review"])
        text = self.projected()["jobs"][0]["correction_hold"]["message"]
        self.assertIn("resubmitted the same commit", text)
        self.assertIn("used 1 of 5", text)
        # 07H (A1, review r1): the hold is neither live (no worker executes, nothing is owed) nor
        # terminal, so the owner's `job complete-run` accepts this Run and every gate names it.
        from baton_v12.job_manager import admission_drain
        self.assertEqual(admission_drain.run_states(self.jobs, ["job-a"], admission_drain.observer(self.control)),
                         {"job-a": (False, False, None)})

    def test_a_changed_resubmission_continues_normally(self):
        first = self.round(1, "changes-requested")
        self.correct(first)
        again = self.resubmitted(2, first["checkpoint_id"], identical=False)
        self.assertNotEqual(again["evidence"]["head"],
                            first["checkpoint"]["evidence"]["head"])
        self.assertIsNone(correction_hold.hold_identical(
            self.jobs, self.control, job_id="job-a",
            checkpoint_id=again["checkpoint_id"]))
        self.assertIsNone(correction_hold.current(self.jobs, "job-a"))
        for kind, gates in _gates(self.projected()).items():
            self.assertNotIn(correction_hold.GATE_STATE, gates, kind)
        self.assertIn("admit", [one["act"] for one in self.owed()])
        # 07H: a review is owed, so the Run is live (cancel it; never complete it).
        from baton_v12.job_manager import admission_drain
        self.assertEqual(admission_drain.run_states(self.jobs, ["job-a"], admission_drain.observer(self.control)),
                         {"job-a": (True, False, None)})

    def test_a_first_implementation_is_never_an_identical_resubmission(self):
        held = self.round(1, "accepted")
        self.assertIsNone(correction_hold.hold_identical(
            self.jobs, self.control, job_id="job-a",
            checkpoint_id=held["checkpoint_id"]))


class TheOwnerContinueReadmitsExactlyOneRound(HoldCase):
    """`run start-phase R --phase implementation` is the owner's continue: it
    opens fresh implementation and review episodes (the job-store half of
    `owner_phase_start.admit`, performed here exactly as it writes them) and
    spends no automatic round, so the next changes-requested holds again."""

    def owner_start(self):
        opened = {}
        for kind in ("implementation", "review"):
            stage_id = f"job-a/{kind}"
            prior = episodes.live_of(self.jobs, stage_id)
            number = prior["episode"] + 1
            offer, attempt = episodes.identities(self.jobs.authority_uuid,
                                                 stage_id, number)
            connection = self.jobs._connection
            connection.execute(
                "UPDATE episodes SET ended_state='owner-started', "
                "ended_revision=?, ended_at=? WHERE stage_id=? AND episode=?",
                (number, NOW, stage_id, prior["episode"]))
            connection.execute(
                "INSERT INTO episodes(stage_id,episode,offer_id,attempt_id,"
                "opened_at,incarnation) VALUES(?,?,?,?,?,?)",
                (stage_id, number, offer, attempt, NOW, "owner"))
            opened[kind] = number
        return opened

    def test_one_owner_round_then_the_next_verdict_holds_again(self):
        second = self.rejected(1, configured=1)
        first_hold = correction_hold.hold_exhausted(
            self.jobs, self.control, job_id="job-a",
            answered=self.answered(second), configured=1)
        self.assertIsNotNone(correction_hold.current(self.jobs, "job-a"))
        self.owner_start()
        # THE HOLD IS HISTORY, AND THE RUN IS ADMISSIBLE FOR ONE ROUND.
        self.assertIsNone(correction_hold.current(self.jobs, "job-a"))
        self.assertIn("admit", [one["act"] for one in self.owed()])
        self.assertNotIn("correction_hold", self.projected()["jobs"][0])
        # The owner's round runs and is rejected again: no automatic round.
        third = self.round(3, "changes-requested",
                           based=second["checkpoint_id"])
        again = correction_hold.hold_exhausted(
            self.jobs, self.control, job_id="job-a",
            answered=self.answered(third), configured=1)
        self.assertIsNotNone(again)
        self.assertNotEqual(again["operation_id"], first_hold["operation_id"])
        self.assertEqual((again["used"], again["allowance"]), (1, 1))
        self.assertEqual(job_control.rounds_used_in(self.jobs._connection,
                                                    "job-a"), 1)
        self.assertEqual(self.owed(), [])
        self.assertEqual(
            [one["operation_id"] for one in correction_hold.holds_of(self.jobs, "job-a")],
            [first_hold["operation_id"], again["operation_id"]])


class OneVerdictHasExactlyOneOutcome(HoldCase):

    def test_a_committed_round_refuses_the_hold(self):
        second = self.rejected(1)
        self.correct(second)
        caught = self.refusal(
            correction_hold.record, self.jobs, self.control, job_id="job-a",
            reason=correction_hold.EXHAUSTED,
            verdict_id=second["verdict_id"],
            checkpoint_id=second["checkpoint_id"], allowance=5, used=2,
            origin="default")
        self.assertIn("already opened", caught.message)
        self.assertEqual(correction_hold.holds_of(self.jobs, "job-a"), [])

    def test_a_round_already_opened_replays_rather_than_holds(self):
        """A manager that opened the round and stopped before settling the
        review ending re-enters with that round counted: it is not held."""
        second = self.rejected(1, configured=2)
        opened = self.correct(second, configured=2)
        self.assertIsNone(correction_hold.hold_exhausted(
            self.jobs, self.control, job_id="job-a",
            answered=self.answered(second), configured=2))
        self.assertEqual(self.correct(second, configured=2), opened)
        self.assertEqual(correction_hold.holds_of(self.jobs, "job-a"), [])

    def test_a_committed_hold_refuses_the_round(self):
        second = self.rejected(1)
        correction_hold.record(
            self.jobs, self.control, job_id="job-a",
            reason=correction_hold.EXHAUSTED,
            verdict_id=second["verdict_id"],
            checkpoint_id=second["checkpoint_id"], allowance=5, used=1,
            origin="default")
        before = episodes.live_of(self.jobs, "job-a/implementation")
        caught = self.refusal(self.correct, second)
        self.assertIn("HOLDS for the owner", caught.message)
        self.assertEqual(episodes.live_of(self.jobs, "job-a/implementation"),
                         before)

    def test_a_verdict_racing_the_hold_record_gives_exactly_one_outcome(self):
        """Two managers, each with its own handles on the one Job store and
        the one control store: one opens the round from the verdict while the
        other records the hold on it. Both pass their preflights before
        either writes; the Job store's write lock decides."""
        import os
        from baton_v12.worker_manager import ControlStore
        second = self.rejected(1)
        barrier = threading.Barrier(2, timeout=60)
        outcomes = {}

        def handles(name):
            jobs = JobStore.open(os.path.join(self.root, "jobs.sqlite3"),
                                 authority_uuid=UUID, incarnation=name,
                                 clock=self.clock)
            control = ControlStore.open(
                os.path.join(self.root, "control.sqlite3"),
                incarnation=name, clock=self.clock)
            return jobs, control

        def racing(name, act):
            jobs, control = handles(name)
            try:
                # BOTH PREFLIGHTS FIRST: the transaction is entered only
                # after the other racer has also read everything it needs.
                original = jobs.transact

                def transact(*operands):
                    barrier.wait()
                    return original(*operands)

                jobs.transact = transact
                outcomes[name] = act(jobs, control)
            except ContractRefusal as refusal:
                outcomes[name] = refusal
            finally:
                jobs.close()
                control.close()

        threads = [
            threading.Thread(target=racing, args=("round", lambda jobs, control: episodes.advance_correction(
                jobs, control, job_id="job-a", line_id=self.line["line_id"],
                checkpoint_id=second["checkpoint_id"],
                verdict_id=second["verdict_id"]))),
            threading.Thread(target=racing, args=("hold", lambda jobs, control: correction_hold.record(
                jobs, control, job_id="job-a",
                reason=correction_hold.EXHAUSTED,
                verdict_id=second["verdict_id"],
                checkpoint_id=second["checkpoint_id"], allowance=5, used=1,
                origin="default")))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(120)
        self.assertEqual(sorted(outcomes), ["hold", "round"], outcomes)
        won = [name for name, value in outcomes.items()
               if not isinstance(value, ContractRefusal)]
        self.assertEqual(len(won), 1, outcomes)
        rows = self.jobs._connection.execute(
            "SELECT kind FROM operations WHERE state = 'committed' AND kind "
            "IN (?, ?) AND operation_id LIKE ?",
            (episodes.CORRECT_KIND, correction_hold.KIND,
             f"%{second['checkpoint_id']}")).fetchall()
        self.assertEqual([row["kind"] for row in rows],
                         [{"round": episodes.CORRECT_KIND,
                           "hold": correction_hold.KIND}[won[0]]])


class TheContinueNamesTheHeldProducerStage(unittest.TestCase):
    """084C2: no phase is special. The continue starts the held pair's producer stage, the key its bound stage
    identity names -- also for a hold journalled before 084C2 on design-code/2's design pair."""

    def continue_line(self, producer):
        held = {"job_id": "job-a", "work_id": "W1",
                "bound": {"implementation": {"stage_id": f"job-a/{producer}"}, "review": {"stage_id": "job-a/x"}}}
        return dict(correction_hold.exits(held))["continue one more round"]

    def test_the_bound_producer_stage_is_the_phase(self):
        # 08W: the continue is an argv (`exits`), its printed line rendered from it.
        for producer in ("implementation", "design", "draft"):
            words = self.continue_line(producer)
            self.assertEqual(words[words.index("--phase") + 1], producer)


class TheHoldBindsThePairTheRejectingReviewJudges(JobManagerCase):
    """084C2 (design-code/2's keys, frozen with no approval): in a template with two review pairs and no approval,
    a rejection by the EARLIER review binds the earlier pair -- `episodes._stored_pair` by the verdict's review
    attempt, the one resolver, with its same-Work check -- never the delivery pair."""

    RECORDS = tuple({"key": key, "name": key, "role": key, "kind": kind, "depends_on": tuple(after), "workers": "w"}
                    for key, kind, after in (("design", "produce", ()), ("design-review", "review", ("design",)),
                                             ("implementation", "produce", ("design-review",)),
                                             ("review", "review", ("implementation",))))

    def admit(self, design_review_work=WORK_A):
        self.jobs = self.store()
        self.addCleanup(self.jobs.close)
        after = lambda key: [{"job_id": "job-a", "kind": key}]  # noqa: E731
        admitted_submit(self.jobs, submission(jobs=[job("job-a", stages=[
            stage("design"), stage("design-review", design_review_work, depends_on=after("design")),
            stage("implementation", depends_on=after("design-review")),
            stage("review", depends_on=after("implementation"))])]))

    def pair(self, attempt):
        from unittest import mock
        from baton_v12.job_manager import stage_roles
        with mock.patch.object(stage_roles, "job_stages", return_value=self.RECORDS):
            found = episodes._stored_pair(self.jobs, "job-a", attempt_id=attempt)
        return {slot: row["stage_id"] for slot, row in found.items()}

    def attempt(self, key):
        return episodes.live_of(self.jobs, f"job-a/{key}")["attempt_id"]

    def test_each_review_binds_its_own_pair(self):
        self.admit()
        self.assertEqual(self.pair(self.attempt("design-review")),
                         {"implementation": "job-a/design", "review": "job-a/design-review"})
        self.assertEqual(self.pair(self.attempt("review")),
                         {"implementation": "job-a/implementation", "review": "job-a/review"})

    def test_an_attempt_no_review_ran_reads_the_pair_a_round_advances(self):
        self.admit()
        self.assertEqual(self.pair("custody-only-attempt"),
                         {"implementation": "job-a/implementation", "review": "job-a/review"})

    def test_a_pair_of_two_works_is_refused(self):
        self.admit(design_review_work=WORK_B)
        with self.assertRaises(ContractRefusal) as caught:
            self.pair(self.attempt("design-review"))
        self.assertIn("one development line carries one Work", caught.exception.message)


class ExistingRunsLoad(HoldCase):
    """A Run admitted before Job 054 carries no allowance field and no hold
    record: it reads the default, and its status has no hold member."""

    def test_a_run_without_the_field_gets_the_default(self):
        self.assertIsNone(job_control.control_of(self.jobs, "job-a"))
        self.assertEqual(job_control.correction_allowance_in(
            self.jobs._connection, "job-a"),
            {"allowance": 5, "origin": "default"})
        self.assertEqual(correction_hold.holds_of(self.jobs, "job-a"), [])
        job = self.projected()["jobs"][0]
        self.assertNotIn("correction_hold", job)
        self.assertIn("admit", [one["act"] for one in self.owed()])

    def test_a_profile_run_keeps_its_admitted_allowance(self):
        from unittest import mock
        with mock.patch.object(job_control, "control_in", return_value={
                "profile": "documentation/1",
                "resolved": job_control.resolved("documentation/1")}):
            self.assertEqual(job_control.correction_allowance_in(
                self.jobs._connection, "job-a", 9),
                {"allowance": 0, "origin": "control profile documentation/1"})
