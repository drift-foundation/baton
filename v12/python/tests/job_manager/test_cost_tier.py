"""05C-2 (DESIGN SCH-3c): cost tiers, a Run's tier, escalation and the review floor.

Over the REAL custody provider and Job store (`test_correction_hold.HoldCase`:
a real control store, line, writers, checkpoints and verdicts) with a real pool
activation and real reservations; only the checkpoint profile, the fence port
and the Authority are deterministic fakes. No live provider.
"""

import unittest
import unittest.mock

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import (activate_pool, attempting, correction_hold, cost_tier, episodes, live_of,
                                   model_catalog, reserve, scheduler)
from baton_v12.job_manager.scheduler import POOL_SCHEMA

from tests.job_manager import test_correction_hold as holds
from tests.job_manager import test_review_driver as driver


def worker(worker_id, lane, tier):
    one = {"worker_id": worker_id, "lane": lane, "participant": "baton." + worker_id, "profile_name": "reference",
           "profile_digest": driver.PROFILE, "eligible_kinds": [lane]}
    if tier is not None:
        one["cost_tier"] = tier
    return one


class TierCase(holds.HoldCase):

    def pool(self, *workers):
        activate_pool(self.jobs, {"schema": POOL_SCHEMA, "variant": "primary", "separation_class": "provider-diverse",
                                  "workers": list(workers)},
                      {one["participant"]: "principal:" + one["worker_id"] for one in workers})

    def reserved(self, kind):
        """Reserve the live episode of one stage, then release it as completed."""
        stage = self.live_stage(kind)
        allocation = reserve(self.jobs, stage)
        scheduler.release(self.jobs, stage["attempt_id"], "completed")
        return allocation, cost_tier.attempt_record(self.jobs, stage["attempt_id"])

    def live_stage(self, kind):
        """The stage as the sweep plans it: its live attempt, and a review's predecessor attempt."""
        held = self.stages()[kind]
        stage = attempting(held, live_of(self.jobs, held["stage_id"]))
        if kind == "review":
            stage[scheduler.PREDECESSOR_ATTEMPTS] = {
                "job-a/implementation": live_of(self.jobs, "job-a/implementation")["attempt_id"]}
        return stage

    def review_on(self, number, checkpoint):
        """An independent verdict on an existing checkpoint (an unchanged candidate)."""
        from baton_v12.job_manager import review_driver
        from baton_v12.worker_manager import record_verdict
        review_attempt = self.attempt(f"review-attempt-{number}", number, driver.REVIEWER, f"review-principal-{number}")
        attached = review_driver.prepare_review(
            self.control, checkpoint_id=checkpoint["checkpoint_id"], attempt_id=review_attempt, generation=number,
            reviewer_worker_id=f"review-worker-{number}", profile=self.profile)
        self.completed(review_attempt, review=True)
        verdict = record_verdict(self.control, attachment_id=attached["attachment_id"],
                                 disposition="changes-requested", profile=self.profile, port=self.port(driver.REVIEWER))
        return {"checkpoint_id": checkpoint["checkpoint_id"], "verdict_id": verdict["verdict_id"]}

    def rejected(self, round_):
        """The changes-requested verdict's round: noted for escalation, then corrected."""
        cost_tier.note_verdict(self.jobs, self.control, job_id="job-a", verdict_id=round_["verdict_id"])
        return self.correct(round_)


class TheImplementationTier(TierCase):

    def test_a_fresh_run_starts_at_tier_1_and_records_why(self):
        self.pool(worker("impl-3", "implementation", 3), worker("impl-1", "implementation", 1),
                  worker("review-4", "review", 4))
        allocation, record = self.reserved("implementation")
        self.assertEqual(allocation["worker_id"], "impl-1")
        self.assertEqual((record["tier"], record["reason"]), (1, "start"))
        summary = cost_tier.summary(self.jobs, "job-a")
        self.assertEqual((summary["start"], summary["current"], summary["escalated"]), (1, 1, False))

    def test_without_the_runs_tier_the_nearest_higher_then_the_nearest_lower_is_used(self):
        self.pool(worker("impl-2", "implementation", 2), worker("impl-4", "implementation", 4),
                  worker("review-4", "review", 4))
        self.assertEqual(self.reserved("implementation")[0]["worker_id"], "impl-2")

    def test_the_owner_tier_wins_and_falls_to_the_nearest_lower_when_none_is_higher(self):
        self.pool(worker("impl-1", "implementation", 1), worker("impl-2", "implementation", 2),
                  worker("review-4", "review", 4))
        cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=4, request_id="r-1", origin="job create")
        allocation, record = self.reserved("implementation")
        self.assertEqual(allocation["worker_id"], "impl-2")
        self.assertEqual((record["tier"], record["reason"], record["run_tier"]), (2, "owner", 4))

    def test_a_worker_whose_model_has_no_tier_is_never_picked_by_tier(self):
        self.pool(worker("impl-unknown", "implementation", None), worker("impl-2", "implementation", 2),
                  worker("review-4", "review", 4))
        self.assertEqual(self.reserved("implementation")[0]["worker_id"], "impl-2")

    def test_a_pool_without_tiers_and_a_run_assigned_before_05c_stay_untiered(self):
        self.pool(worker("impl-a", "implementation", None), worker("review-a", "review", None))
        self.reserved("implementation")
        self.assertIsNone(cost_tier.summary(self.jobs, "job-a"))
        self.assertIsNone(cost_tier.review_floor(self.jobs, self.stages()["review"]))

    def test_owner_tier_and_fit_are_checked(self):
        with self.assertRaises(ContractRefusal) as caught:
            cost_tier.check_tier(model_catalog.top_tier() + 1)
        self.assertIn("name a tier from 1 to 4", caught.exception.message)
        self.assertEqual(cost_tier.check_fit("tui-column"), "tui-column")
        with self.assertRaises(ContractRefusal) as caught:
            cost_tier.check_fit("Not A Slug")
        self.assertIn("--fit tui-column", caught.exception.message)
        with unittest.mock.patch.object(model_catalog, "kinds", return_value=["docs", "tui"]):
            with self.assertRaises(ContractRefusal) as caught:
                cost_tier.check_fit("tui-column")
            self.assertIn("docs, tui", caught.exception.message)
        cost_tier.record_fit(self.jobs, work_id=driver.WORK_A, fit="tui-column", request_id="f-1", origin="job create")
        self.assertEqual(cost_tier.fit_of(self.jobs, driver.WORK_A), "tui-column")


class TheReviewFloor(TierCase):

    def test_a_reviewer_of_at_least_the_attempts_tier_is_chosen(self):
        self.pool(worker("impl-3", "implementation", 3), worker("review-2", "review", 2), worker("review-4", "review", 4))
        cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=3, request_id="r-1", origin="job create")
        self.reserved("implementation")
        allocation, record = self.reserved("review")
        self.assertEqual(allocation["worker_id"], "review-4")
        self.assertEqual((record["tier"], record["reason"], record["floor"]), (4, "review-floor", 3))

    def test_no_reviewer_at_that_tier_in_the_pool_is_a_decision_with_its_fix(self):
        self.pool(worker("impl-3", "implementation", 3), worker("review-2", "review", 2))
        cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=3, request_id="r-1", origin="job create")
        self.reserved("implementation")
        stage = self.live_stage("review")
        with self.assertRaises(ContractRefusal) as caught:
            reserve(self.jobs, stage)
        impossible = caught.exception.impossible
        self.assertEqual((impossible["state"], impossible["filter"]), ("DECISION", "cost-tier"))
        self.assertIn("ran at cost tier 3", impossible["cause"])
        self.assertIn("tiers present: 2", impossible["cause"])
        self.assertTrue(impossible["fixes"][0].startswith("pool add-worker <worker-id>"))
        self.assertEqual(scheduler.admission_impossible(self.jobs, stage)["filter"], "cost-tier")

    def test_a_busy_reviewer_at_that_tier_is_a_wait(self):
        self.pool(worker("impl-3", "implementation", 3), worker("impl-1", "implementation", 1),
                  worker("review-2", "review", 2), worker("review-4", "review", 4))
        cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=3, request_id="r-1", origin="job create")
        self.reserved("implementation")
        stage = self.live_stage("review")
        # Another allocation occupies review-4 (a live reservation, as a running review would).
        self.jobs._connection.execute(
            "INSERT INTO stage_allocations (assignment_id, stage_id, episode, generation, worker_id, lane, participant, "
            "canonical_principal, preferred_worker_id, selection_outcome, allocation_state, reserved_at) "
            "SELECT 'other-attempt', 'job-a/review', 1, generation, 'review-4', 'review', 'baton.review-4', "
            "'principal:review-4', NULL, 'initial', 'reserved', reserved_at FROM stage_allocations LIMIT 1")
        with self.assertRaises(ContractRefusal) as caught:
            reserve(self.jobs, stage)
        self.assertIsNone(getattr(caught.exception, "impossible", None))
        self.assertIsNone(scheduler.admission_impossible(self.jobs, stage))


class Escalation(TierCase):

    def setUp(self):
        super().setUp()
        self.pool(worker("impl-1", "implementation", 1), worker("impl-3", "implementation", 3),
                  worker("review-2", "review", 2), worker("review-4", "review", 4))

    def test_two_rounds_repeating_their_findings_escalate_the_next_attempt_one_tier_up(self):
        allocation, _ = self.reserved("implementation")
        self.assertEqual(allocation["worker_id"], "impl-1")
        self.assertEqual(self.reserved("review")[0]["worker_id"], "review-2")
        first = self.round(1, "changes-requested")
        self.rejected(first)
        # Round 2: the findings repeat round 1's (one no-progress round): sticky.
        self.assertEqual(self.reserved("implementation")[0]["worker_id"], "impl-1")
        self.reserved("review")
        second = self.round(2, "changes-requested", based=first["checkpoint_id"])
        self.rejected(second)
        self.assertEqual(self.reserved("implementation")[0]["worker_id"], "impl-1")
        self.reserved("review")
        third = self.round(3, "changes-requested", based=second["checkpoint_id"])
        self.rejected(third)
        # Two consecutive no-progress rounds: the next fresh attempt is at tier 3.
        allocation, record = self.reserved("implementation")
        self.assertEqual(allocation["worker_id"], "impl-3")
        self.assertEqual((record["tier"], record["reason"], record["rebound"]), (3, "escalation", True))
        self.assertEqual(scheduler.role_assignment(self.jobs, "job-a", "implementation")["worker_id"], "impl-3")
        summary = cost_tier.summary(self.jobs, "job-a")
        self.assertEqual((summary["start"], summary["current"], summary["escalated"]), (1, 3, True))
        self.assertIn("2 consecutive no-progress rounds", summary["history"][-1]["detail"])
        # The bound reviewer is below the new tier: re-picked, and recorded.
        allocation, record = self.reserved("review")
        self.assertEqual(allocation["worker_id"], "review-4")
        self.assertEqual((record["reason"], record["rebound"], record["floor"]), ("re-picked", True, 3))

    def test_an_unchanged_candidate_below_the_top_escalates_instead_of_holding(self):
        self.reserved("implementation")
        self.reserved("review")
        first = self.round(1, "changes-requested")
        self.rejected(first)
        self.reserved("implementation")
        again = self.resubmitted(2, first["checkpoint_id"], identical=True)
        self.assertIsNone(correction_hold.hold_identical(self.jobs, self.control, job_id="job-a",
                                                         checkpoint_id=again["checkpoint_id"]))
        self.assertIsNone(correction_hold.current(self.jobs, "job-a"))
        # It gets one review; that review's correction round starts the next attempt one tier up.
        self.reserved("review")
        self.rejected(self.review_on(2, again))
        allocation, record = self.reserved("implementation")
        self.assertEqual((allocation["worker_id"], record["reason"]), ("impl-3", "escalation"))
        self.assertIn("an unchanged candidate", cost_tier.summary(self.jobs, "job-a")["history"][-1]["detail"])

    def test_at_the_top_tier_an_unchanged_candidate_takes_the_054_hold(self):
        cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=3, request_id="r-1", origin="job create")
        self.reserved("implementation")
        self.reserved("review")
        first = self.round(1, "changes-requested")
        self.rejected(first)
        self.reserved("implementation")
        again = self.resubmitted(2, first["checkpoint_id"], identical=True)
        held = correction_hold.hold_identical(self.jobs, self.control, job_id="job-a",
                                              checkpoint_id=again["checkpoint_id"])
        self.assertEqual(held["reason"], correction_hold.IDENTICAL)

    def test_an_unchanged_candidate_holds_when_the_higher_tier_is_hard_excluded(self):
        """05C-2 review 1: "below the top" is over the eligible set the plan
        uses. A tier-3 implementer excluded by a hard rule (here required
        diversity) is unreachable, so the 054 hold applies at tier 1."""
        self.reserved("implementation")
        self.reserved("review")
        first = self.round(1, "changes-requested")
        self.rejected(first)
        self.reserved("implementation")
        again = self.resubmitted(2, first["checkpoint_id"], identical=True)
        real = scheduler.provider_ranking

        def excluding(store, stage, workers):
            ranks, hard = real(store, stage, workers)
            return ranks, set(hard) | ({"impl-3"} if stage["kind"] == "implementation" else set())
        with unittest.mock.patch.object(scheduler, "provider_ranking", excluding):
            held = correction_hold.hold_identical(self.jobs, self.control, job_id="job-a",
                                                  checkpoint_id=again["checkpoint_id"])
        self.assertEqual(held["reason"], correction_hold.IDENTICAL)

    def test_rounds_with_empty_findings_never_count_as_repeats(self):
        """05C-2 review 1: an empty findings output cannot repeat."""
        completed = self.completed

        def emptied(attempt_id, review=False):
            completed(attempt_id, review=review)
            if review:
                self.control._connection.execute(
                    "UPDATE output_artifacts SET bytes = 0 WHERE runtime_attempt_id = ? AND output_name = 'findings'",
                    (attempt_id,))
        self.completed = emptied
        self.reserved("implementation")
        self.reserved("review")
        based = None
        for number in (1, 2, 3):
            one = self.round(number, "changes-requested", based=based)
            self.rejected(one)
            based = one["checkpoint_id"]
            self.assertEqual(self.reserved("implementation")[0]["worker_id"], "impl-1")
            self.reserved("review")
        records = cost_tier._records(self.jobs, cost_tier.KIND_ROUND, "job-a")
        self.assertEqual([(one["findings_digest"], one["repeats"]) for one in records], [(None, False)] * 3)
        self.assertFalse(cost_tier.summary(self.jobs, "job-a")["escalated"])

    def test_an_untiered_run_keeps_the_054_hold(self):
        self.assertIsNone(cost_tier.escalate_unchanged(self.jobs, job_id="job-a", candidate={}))


class TheDesignProposedTier(unittest.TestCase):

    def test_the_proposal_validates_its_tier_and_reason(self):
        from baton_v12.job_manager import design_approval
        assignment = {"statement": "Do it", "scope": ["v12"], "verification": "sh tests/verify.sh"}
        with unittest.mock.patch.object(design_approval.templates, "_scope"), \
                unittest.mock.patch.object(design_approval.creation, "_verification"), \
                unittest.mock.patch.object(design_approval, "continuation", return_value=None), \
                unittest.mock.patch.object(design_approval, "design", return_value={}), \
                unittest.mock.patch.object(design_approval, "rulings", return_value=[]):
            shown = design_approval.proposal(None, None, "job-a", dict(assignment, tier=3, tier_reason="scheduler change"))
            self.assertEqual(shown["assignment"]["tier"], 3)
            for bad, said in (({"tier": 9, "tier_reason": "x"}, "name a tier from 1 to 4"),
                              ({"tier": 2}, "tier_reason"), ({"tier": 2, "tier_reason": "two\nlines"}, "one nonblank line")):
                with self.subTest(bad=bad):
                    with self.assertRaises(ContractRefusal) as caught:
                        design_approval.proposal(None, None, "job-a", dict(assignment, **bad))
                    self.assertIn(said, caught.exception.message)

    def test_the_proposal_carries_an_optional_tier_with_a_one_line_reason(self):
        from baton_v12.job_manager import design_approval
        with unittest.mock.patch.object(design_approval, "continuation", return_value={
                "receipt": {"assignment": {"tier": 3, "tier_reason": "touches the scheduler"}}}):
            self.assertEqual(cost_tier.design_tier(None, "job-a"), (3, "touches the scheduler"))
            with unittest.mock.patch.object(cost_tier, "owner_tier", return_value=None):
                self.assertEqual(cost_tier.start_of(None, "work", "job-a")["reason"], "design")
            with unittest.mock.patch.object(cost_tier, "owner_tier", return_value={"tier": 1, "origin": "job create"}):
                self.assertEqual(cost_tier.start_of(None, "work", "job-a")["reason"], "owner")


if __name__ == "__main__":
    unittest.main()
