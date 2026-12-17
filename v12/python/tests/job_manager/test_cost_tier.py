"""05C-2 (DESIGN SCH-3c): cost tiers, a Run's tier, escalation and the review floor.

Over the REAL custody provider and Job store (`test_correction_hold.HoldCase`:
a real control store, line, writers, checkpoints and verdicts) with a real pool
activation and real reservations; only the checkpoint profile, the fence port
and the Authority are deterministic fakes. No live provider.
"""

import os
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

    INSTANCE = "/inst/instance.json"
    OVERLAY = "/inst/config/model-catalog.json"

    def pool(self, *workers, start_tier=1, legacy=False, version=2):
        """05Q: a generation activated now freezes its catalog facts (version,
        start tier, placed tiers, the instance's paths); `start_tier` is the
        instance's (the release's everyday tier 1 unless its overlay sets
        one). `legacy`: a generation activated before 05Q froze none."""
        tiers = sorted({one["cost_tier"] for one in workers if "cost_tier" in one} | {start_tier})
        frozen = {"version": version, "start_tier": start_tier, "tiers": tiers, "instance": self.INSTANCE,
                  "overlay": self.OVERLAY}
        activate_pool(self.jobs, {"schema": POOL_SCHEMA, "variant": "primary", "separation_class": "provider-diverse",
                                  "workers": list(workers), **({} if legacy else {"catalog": frozen})},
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

    def test_a_fresh_run_starts_at_the_everyday_tier_and_never_at_a_cheaper_tier_0(self):
        """05Q (owner 2026-12-16): Runs start at tier 1, the everyday tier; a
        tier 0 an overlay adds is used only when asked."""
        self.assertEqual(model_catalog.start_tier(), 1)
        self.pool(worker("impl-1", "implementation", 1), worker("impl-0", "implementation", 0),
                  worker("review-3", "review", 3))
        allocation, record = self.reserved("implementation")
        self.assertEqual(allocation["worker_id"], "impl-1")
        self.assertEqual((record["tier"], record["reason"], record["catalog_version"]), (1, "start", 2))
        summary = cost_tier.summary(self.jobs, "job-a")
        self.assertEqual((summary["start"], summary["current"], summary["escalated"]), (1, 1, False))
        self.assertEqual(summary["history"][0]["detail"], "the instance's start tier (model catalog v2)")

    def test_an_instance_start_tier_is_where_its_runs_start(self):
        """05Q: the instance overlay's start tier, frozen in the generation,
        is how an instance explicitly asks for a lower tier (here tier 0)."""
        self.pool(worker("impl-1", "implementation", 1), worker("impl-0", "implementation", 0),
                  worker("review-3", "review", 3), start_tier=0)
        allocation, record = self.reserved("implementation")
        self.assertEqual((allocation["worker_id"], record["tier"], record["reason"]), ("impl-0", 0, "start"))
        # A tier-0 attempt sets a review floor of 0, which a tier-3 reviewer meets.
        self.assertEqual(self.reserved("review")[0]["worker_id"], "review-3")

    def test_a_job_asking_for_a_lower_tier_gets_it(self):
        self.pool(worker("impl-1", "implementation", 1), worker("impl-0", "implementation", 0),
                  worker("review-3", "review", 3))
        stage = self.live_stage("implementation")
        eligible = [w for w in scheduler.active_pool_document(self.jobs)["workers"] if w["lane"] == "implementation"]
        # Unasked, the Run starts at the everyday tier, never the cheaper tier 0.
        self.assertEqual(cost_tier.narrow(self.jobs, stage, eligible)[1]["allowed"], {"impl-1"})
        cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=0, request_id="r-1", origin="job create")
        allocation, record = self.reserved("implementation")
        self.assertEqual((allocation["worker_id"], record["tier"], record["reason"]), ("impl-0", 0, "owner"))

    def test_without_the_runs_tier_the_nearest_higher_is_used_and_never_an_unasked_lower(self):
        self.pool(worker("impl-0", "implementation", 0), worker("impl-2", "implementation", 2),
                  worker("impl-3", "implementation", 3), worker("review-3", "review", 3))
        self.assertEqual(self.reserved("implementation")[0]["worker_id"], "impl-2")

    def test_only_lower_tiers_than_the_start_is_a_decision_naming_how_to_ask_for_one(self):
        self.pool(worker("impl-0", "implementation", 0), worker("impl-1", "implementation", 1),
                  worker("review-3", "review", 3), start_tier=2)
        stage = self.live_stage("implementation")
        with self.assertRaises(ContractRefusal) as caught:
            reserve(self.jobs, stage)
        impossible = caught.exception.impossible
        self.assertEqual((impossible["state"], impossible["filter"]), ("DECISION", "cost-tier"))
        self.assertIn("starts at cost tier 2", impossible["cause"])
        self.assertIn("tiers present: 0, 1", impossible["cause"])
        # 05Q review r1 finding 8: the fix names this instance's own files.
        self.assertIn('"start_tier": 1 in ' + self.OVERLAY, impossible["advice"])
        self.assertIn("`baton-v12-stack pool refresh --instance " + self.INSTANCE + "`", impossible["advice"])
        self.assertNotIn("<instance", impossible["advice"])
        self.assertTrue(impossible["fixes"][0].startswith("pool add-worker <worker-id>"))
        self.assertIsNone(cost_tier.summary(self.jobs, "job-a"))

    def test_an_all_untiered_pool_is_a_decision_naming_the_entries_that_place_its_pairs(self):
        """05Q review r1 finding 1: workers whose model@level the catalog
        places nowhere never start a fresh Run silently untiered."""
        self.pool(leveled("impl-haiku", "implementation", "claude-haiku-5-5", None, provider="claude"),
                  leveled("impl-luna", "implementation", "gpt-6-luna", None), worker("review-3", "review", 3))
        stage = self.live_stage("implementation")
        with self.assertRaises(ContractRefusal) as caught:
            reserve(self.jobs, stage)
        impossible = caught.exception.impossible
        self.assertEqual((impossible["state"], impossible["filter"]), ("DECISION", "cost-tier"))
        self.assertIn("claude-haiku-5-5@medium, gpt-6-luna@default", impossible["cause"])
        self.assertIn('{"pattern": "claude-haiku-5-5@medium", "vendor": "anthropic", "family": "haiku", "tier": 1, '
                      '"fitted_for": []}', impossible["advice"])
        self.assertIn(self.OVERLAY, impossible["advice"])
        self.assertIn("`baton-v12-stack pool refresh --instance " + self.INSTANCE + "`", impossible["advice"])

    def test_one_unknown_worker_among_untiered_ones_does_not_let_the_run_through(self):
        """05Q review r2: an unknown identity is excluded like an untiered
        one; a pool with no tiered worker holds DECISION, naming both."""
        self.pool(leveled("impl-haiku", "implementation", "claude-haiku-5-5", None, provider="claude"),
                  worker("impl-unknown", "implementation", None), worker("review-3", "review", 3))
        stage = self.live_stage("implementation")
        with self.assertRaises(ContractRefusal) as caught:
            reserve(self.jobs, stage)
        impossible = caught.exception.impossible
        self.assertEqual((impossible["state"], impossible["filter"]), ("DECISION", "cost-tier"))
        self.assertIn("an untiered or unknown worker is never picked", impossible["cause"])
        self.assertIn("the model catalog places claude-haiku-5-5@medium at no tier", impossible["cause"])
        self.assertIn("the catalog does not know the model of worker impl-unknown", impossible["cause"])
        self.assertIn("`baton-v12-stack pool check --instance " + self.INSTANCE + "`", impossible["advice"])
        self.assertIsNone(cost_tier.summary(self.jobs, "job-a"))

    def test_a_phase_with_no_catalogued_worker_is_journalled_and_shown_as_tier_selection_not_applied(self):
        """05Q review r3: 05C's meaning (nothing to tier by) is decided per
        eligible phase, journalled apart from a legacy Run, and visible."""
        from tools import job_observation
        self.pool(worker("impl-unknown", "implementation", None), worker("review-unknown", "review", None))
        allocation, record = self.reserved("implementation")
        self.assertEqual((allocation["worker_id"], record), ("impl-unknown", None))
        held = cost_tier.compat_records(self.jobs, "job-a")
        self.assertEqual([(one["kind"], one["stage_kind"], one["worker_id"], one["unknown"], one["catalog_version"])
                          for one in held], [("attempt.untiered", "implementation", "impl-unknown", ["impl-unknown"], 2)])
        self.assertEqual(self.reserved("review")[0]["worker_id"], "review-unknown")
        summary = cost_tier.summary(self.jobs, "job-a")
        self.assertEqual((summary["untiered"], summary["workers"], summary["phases"]),
                         ("untiered: tier selection not applied", ["impl-unknown", "review-unknown"],
                          ["implementation", "review"]))
        self.assertIn("`baton-v12-stack pool check --instance " + self.INSTANCE + "`", summary["fix"])
        self.assertIn(self.OVERLAY, summary["fix"])
        self.assertIn("`baton-v12-stack pool refresh --instance " + self.INSTANCE + "`", summary["fix"])
        self.assertEqual(job_observation.tier_cell({"cost_tier": summary}), "untiered")
        said = job_observation.tier_summary({"cost_tier": summary})
        self.assertIn("; untiered: tier selection not applied (no eligible worker of this phase runs a model the catalog "
                      "knows: impl-unknown, review-unknown); fix: run `baton-v12-stack pool check", said)
        projected = next(job for job in self.projected()["jobs"] if job["job_id"] == "job-a")
        self.assertEqual(projected["cost_tier"]["untiered"], "untiered: tier selection not applied")

    def test_once_untiered_a_later_phase_never_takes_haiku_or_an_unasked_tier_0(self):
        """05Q review r3: the Run is not legacy. Each later phase decides
        again for its own eligible workers."""
        self.pool(worker("impl-unknown", "implementation", None), worker("review-unknown", "review", None))
        self.reserved("implementation")
        # The pool gains an untiered Haiku and a tier-0 worker in both lanes.
        haiku = lambda worker_id, lane: leveled(worker_id, lane, "claude-haiku-5-5", None, provider="claude")
        self.pool(worker("impl-unknown", "implementation", None), haiku("impl-haiku", "implementation"),
                  worker("impl-0", "implementation", 0), worker("review-unknown", "review", None),
                  haiku("review-haiku", "review"), worker("review-0", "review", 0), worker("review-1", "review", 1))
        stage = self.live_stage("review")
        narrowed, tiering = cost_tier.narrow(self.jobs, stage, self.lane("review"))
        self.assertEqual([one["worker_id"] for one in narrowed], ["review-1"])
        self.assertEqual((tiering["floor"], tiering["other_scale"]), (1, {"recorded": None, "scale": 2}))
        allocation, record = self.reserved("review")
        self.assertEqual((allocation["worker_id"], record["floor"], record["floor_basis"]), ("review-1", 1, "start-tier"))
        self.rejected(self.round(1, "changes-requested"))
        # Implementation: the bound unknown worker is re-picked, and with only an untiered Haiku and an
        # unasked tier 0 beside it the phase holds DECISION rather than taking either.
        with self.assertRaises(ContractRefusal) as caught:
            reserve(self.jobs, self.live_stage("implementation"))
        self.assertEqual(caught.exception.impossible["filter"], "cost-tier")
        self.assertIn("tiers present: 0", caught.exception.impossible["cause"])
        self.pool(worker("impl-unknown", "implementation", None), haiku("impl-haiku", "implementation"),
                  worker("impl-0", "implementation", 0), worker("impl-1", "implementation", 1),
                  worker("review-1", "review", 1))
        allocation, record = self.reserved("implementation")
        self.assertEqual((allocation["worker_id"], record["tier"], record["reason"]), ("impl-1", 1, "start"))

    def test_recovery_never_recommends_or_binds_a_worker_the_next_reservation_would_drop(self):
        """05Q review r3: an untiered or reserved-tier alternate is neither
        the reassignment recovery names nor one `reassign` binds; the one it
        does bind is kept by the next reservation."""
        from baton_v12.job_manager import worker_lock
        from tests.job_manager import fixtures
        self.pool(worker("impl-1", "implementation", 1), worker("impl-0", "implementation", 0),
                  leveled("impl-haiku", "implementation", "claude-haiku-5-5", None, provider="claude"),
                  worker("impl-2", "implementation", 2), worker("review-3", "review", 3))
        self.assertEqual(self.reserved("implementation")[0]["worker_id"], "impl-1")
        self.reserved("review")
        self.rejected(self.round(1, "changes-requested"))
        stage = self.live_stage("implementation")
        self.assertEqual(worker_lock.reassign_target(self.jobs, stage, {"impl-1"}), "impl-2")
        actor = dict(participant="o", principal="p", uid=0, authority_uuid=fixtures.UUID)
        for dropped in ("impl-0", "impl-haiku"):
            with self.subTest(target=dropped), self.assertRaises(ContractRefusal) as caught:
                scheduler.reassign(self.jobs, operation_id="to-" + dropped, job_id="job-a", role="implementation",
                                   worker_id=dropped, expected_worker_id="impl-1", actor=actor)
            self.assertIn("has no cost tier this Run can use", caught.exception.message)
            self.assertIn("choose one of: impl-1, impl-2", caught.exception.message)
        self.assertEqual(scheduler.role_assignment(self.jobs, "job-a", "implementation")["worker_id"], "impl-1")
        scheduler.reassign(self.jobs, operation_id="to-impl-2", job_id="job-a", role="implementation", worker_id="impl-2",
                           expected_worker_id="impl-1", actor=actor)
        # Through the next reservation: the reassigned worker is kept.
        allocation, record = self.reserved("implementation")
        self.assertEqual((allocation["worker_id"], record["reason"]), ("impl-2", "sticky"))
        # And with no qualifying alternate, recovery names none.
        self.pool(worker("impl-2", "implementation", 2), worker("impl-0", "implementation", 0),
                  leveled("impl-haiku", "implementation", "claude-haiku-5-5", None, provider="claude"),
                  worker("review-3", "review", 3))
        self.assertIsNone(worker_lock.reassign_target(self.jobs, self.live_stage("implementation"), {"impl-2"}))

    def entered(self):
        """An untiered first round (no catalogued worker in either lane),
        then the overlay places the bound implementer BELOW the start tier 2
        and the pool gains workers at it."""
        self.pool(worker("impl-unknown", "implementation", None), worker("review-unknown", "review", None), start_tier=2)
        allocation, record = self.reserved("implementation")
        self.assertEqual((allocation["worker_id"], record), ("impl-unknown", None))
        first = live_of(self.jobs, "job-a/implementation")["attempt_id"]
        self.reserved("review")
        self.opened = self.round(1, "changes-requested")
        self.rejected(self.opened)
        self.assertEqual(scheduler.role_assignment(self.jobs, "job-a", "implementation")["worker_id"], "impl-unknown")
        self.pool(worker("impl-unknown", "implementation", 1), worker("impl-2", "implementation", 2),
                  worker("review-unknown", "review", None), worker("review-2", "review", 2), start_tier=2)
        return first

    def test_a_formerly_unknown_bound_worker_placed_below_the_start_tier_does_not_stay_sticky(self):
        """05Q review r4 (owner blocker 1): the attempt that ENTERS tiering
        is a fresh selection. The role was bound while nothing could be
        tiered; its worker, since placed at tier 1 under a start tier of 2,
        must not keep the role by stickiness."""
        self.entered()
        stage = self.live_stage("implementation")
        narrowed, tiering = cost_tier.narrow(self.jobs, stage, self.lane("implementation"))
        self.assertEqual(([one["worker_id"] for one in narrowed], tiering["sticky"], tiering["rebind"], tiering["retier"]),
                         (["impl-2"], False, True, True))
        # Recovery agrees with the reservation: only the tier it will choose.
        self.assertEqual(cost_tier.fresh_choice(self.jobs, stage, self.lane("implementation")), {"impl-2"})
        allocation, record = self.reserved("implementation")
        self.assertEqual((allocation["worker_id"], record["tier"], record["reason"], record["rebound"]),
                         ("impl-2", 2, "start", True))
        # Tiering entered once: the next round's attempt is ordinarily sticky.
        self.reserved("review")
        self.rejected(self.round(2, "changes-requested", based=self.opened["checkpoint_id"]))
        allocation, record = self.reserved("implementation")
        self.assertEqual((allocation["worker_id"], record["reason"]), ("impl-2", "sticky"))

    def test_untiered_attempts_stay_visible_once_the_run_records_tiers(self):
        """05Q review r4 (owner blocker 1): a Run whose later attempts
        recorded tiers still says which attempts tier selection was not
        applied to -- in status, the TIER cell, the detail summary and each
        such attempt's own line, through the real projection."""
        from tools import job_observation
        first = self.entered()
        self.reserved("implementation")
        summary = cost_tier.summary(self.jobs, "job-a")
        self.assertEqual((summary["current"], summary["start"], summary["untiered"], summary["phases"]),
                         (2, 2, "untiered: tier selection not applied", ["implementation", "review"]))
        self.assertEqual(summary["untiered_attempts"][0], first)
        self.assertEqual(summary["workers"], ["impl-unknown", "review-unknown"])
        self.assertIn("`baton-v12-stack pool check --instance " + self.INSTANCE + "`", summary["fix"])
        self.assertEqual(job_observation.tier_cell({"cost_tier": summary}), "2 +untiered")
        said = job_observation.tier_summary({"cost_tier": summary})
        self.assertIn("; untiered: tier selection not applied (no eligible worker of this phase runs a model the catalog "
                      "knows: impl-unknown, review-unknown) to attempt(s) " + first, said)
        self.assertIn("of phase(s) implementation, review; fix: run `baton-v12-stack pool check", said)
        self.assertIn("; cost tier 2 strong (started at 2 strong, start)", said)
        projected = next(job for job in self.projected()["jobs"] if job["job_id"] == "job-a")
        self.assertEqual((projected["cost_tier"]["current"], projected["cost_tier"]["untiered_attempts"][0]), (2, first))
        stage = next(one for one in projected["stages"] if one["stage_id"] == "job-a/implementation")
        self.assertEqual(stage["attempt_tiers"][first], {"untiered": True, "catalog_version": 2,
                                                         "basis": "no eligible worker of this phase runs a model the catalog knows"})
        self.assertEqual(job_observation.attempt_tier_text(stage["attempt_tiers"][first]),
                         "untiered: tier selection not applied (no eligible worker of this phase runs a model the catalog "
                         "knows)")
        self.assertEqual(stage["attempt_tier"]["tier"], 2)

    def test_a_pair_whose_level_the_release_does_not_know_is_placed_by_its_bare_model(self):
        """No pattern keys on "default": gpt-6-luna has no level facts."""
        self.pool(leveled("impl-luna", "implementation", "gpt-6-luna", None), worker("review-3", "review", 3))
        with self.assertRaises(ContractRefusal) as caught:
            reserve(self.jobs, self.live_stage("implementation"))
        advice = caught.exception.impossible["advice"]
        self.assertIn('{"pattern": "gpt-6-luna", "vendor": "openai", "family": "luna", "tier": 1, "fitted_for": []}', advice)
        self.assertNotIn("@default\"", advice)

    def test_tier_0_is_never_the_nearest_lower_of_a_job_that_asked_for_another_tier(self):
        """Owner 2026-12-16: tier 0 is reserved, used only when explicitly
        asked. A Job asking for tier 2 falls to tier 1, never to tier 0."""
        self.pool(worker("impl-0", "implementation", 0), worker("impl-1", "implementation", 1),
                  worker("review-3", "review", 3))
        cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=2, request_id="r-1", origin="job create")
        stage = self.live_stage("implementation")
        self.assertEqual(cost_tier.narrow(self.jobs, stage, self.lane("implementation"))[1]["allowed"], {"impl-1"})
        self.pool(worker("impl-0", "implementation", 0), worker("review-3", "review", 3))
        with self.assertRaises(ContractRefusal) as caught:
            reserve(self.jobs, stage)
        self.assertEqual(caught.exception.impossible["filter"], "cost-tier")
        self.assertIn("tiers present: 0", caught.exception.impossible["cause"])

    def test_a_bound_worker_that_lost_its_tier_is_re_picked(self):
        """05Q review r2: stickiness never keeps an untiered worker."""
        self.pool(worker("impl-1", "implementation", 1), worker("review-3", "review", 3))
        self.assertEqual(self.reserved("implementation")[0]["worker_id"], "impl-1")
        self.reserved("review")
        self.rejected(self.round(1, "changes-requested"))
        self.pool(worker("impl-1", "implementation", None), worker("impl-2", "implementation", 2),
                  worker("review-3", "review", 3))
        self.assertEqual(self.reserved("implementation")[0]["worker_id"], "impl-2")

    def lane(self, lane):
        return [one for one in scheduler.active_pool_document(self.jobs)["workers"] if one["lane"] == lane]

    def test_a_generation_from_before_05q_keeps_untiered_workers_untiered(self):
        self.pool(leveled("impl-luna", "implementation", "gpt-6-luna", None), worker("review-3", "review", 3), legacy=True)
        self.reserved("implementation")
        self.assertIsNone(cost_tier.summary(self.jobs, "job-a"))

    def test_the_owner_tier_wins_and_falls_to_the_nearest_lower_when_none_is_higher(self):
        self.pool(worker("impl-1", "implementation", 1), worker("impl-2", "implementation", 2),
                  worker("review-3", "review", 3))
        cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=3, request_id="r-1", origin="job create")
        allocation, record = self.reserved("implementation")
        self.assertEqual(allocation["worker_id"], "impl-2")
        self.assertEqual((record["tier"], record["reason"], record["run_tier"]), (2, "owner", 3))

    def test_a_worker_whose_model_has_no_tier_is_never_picked_by_tier(self):
        self.pool(worker("impl-unknown", "implementation", None), worker("impl-2", "implementation", 2),
                  worker("review-3", "review", 3))
        self.assertEqual(self.reserved("implementation")[0]["worker_id"], "impl-2")

    def test_a_pool_without_tiers_and_a_run_assigned_before_05c_stay_untiered(self):
        self.pool(worker("impl-a", "implementation", None), worker("review-a", "review", None), legacy=True)
        self.reserved("implementation")
        self.assertIsNone(cost_tier.summary(self.jobs, "job-a"))
        self.assertIsNone(cost_tier.review_floor(self.jobs, self.stages()["review"]))

    def test_owner_tier_and_fit_are_checked(self):
        with self.assertRaises(ContractRefusal) as caught:
            cost_tier.check_tier(model_catalog.top_tier() + 1)
        self.assertIn("name a tier from 0 to 3 (the model catalog places pairs at 1, 2, 3)", caught.exception.message)
        # 05Q: tier 0 is a tier, and an instance's overlay may add others.
        self.assertEqual(cost_tier.check_tier(0), 0)
        self.assertEqual(cost_tier.check_tier(5, tiers=[0, 1, 2, 3, 5]), 5)
        for bad in (-1, None, "2"):
            with self.subTest(bad=bad), self.assertRaises(ContractRefusal):
                cost_tier.check_tier(bad)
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

    def test_recovery_during_a_pending_escalation_takes_only_a_worker_of_the_tier_it_moves_to(self):
        """05Q review r4 (owner blocker 7): while an escalation is pending
        the next reservation re-tiers, so it narrows to the new tier and
        rebinds whatever the role holds. Recovery names, and `reassign`
        binds, only a worker of that tier -- through the next reservation."""
        from baton_v12.job_manager import worker_lock
        from tests.job_manager import fixtures
        self.pool(worker("impl-1", "implementation", 1), worker("impl-1b", "implementation", 1),
                  worker("impl-2", "implementation", 2), worker("impl-3", "implementation", 3),
                  worker("review-2", "review", 2), worker("review-4", "review", 4))
        self.assertEqual(self.reserved("implementation")[0]["worker_id"], "impl-1")
        self.reserved("review")
        first = self.round(1, "changes-requested")
        self.rejected(first)
        self.reserved("implementation")
        again = self.resubmitted(2, first["checkpoint_id"], identical=True)
        self.assertIsNone(correction_hold.hold_identical(self.jobs, self.control, job_id="job-a",
                                                         checkpoint_id=again["checkpoint_id"]))
        self.reserved("review")
        self.rejected(self.review_on(2, again))
        stage = self.live_stage("implementation")
        lane = [one for one in scheduler.active_pool_document(self.jobs)["workers"] if one["lane"] == "implementation"]
        pool = {one["worker_id"]: one for one in lane}
        plan = cost_tier.implementation_plan(self.jobs, stage, lane, pool)
        self.assertEqual((plan["escalated"], plan["retier"], plan["allowed"]), (True, True, {"impl-2"}))
        self.assertEqual(cost_tier.fresh_choice(self.jobs, stage, lane), {"impl-2"})
        self.assertEqual(worker_lock.reassign_target(self.jobs, stage, {"impl-1"}), "impl-2")
        actor = dict(participant="o", principal="p", uid=0, authority_uuid=fixtures.UUID)
        for off_tier in ("impl-1b", "impl-3"):
            with self.subTest(target=off_tier), self.assertRaises(ContractRefusal) as caught:
                scheduler.reassign(self.jobs, operation_id="to-" + off_tier, job_id="job-a", role="implementation",
                                   worker_id=off_tier, expected_worker_id="impl-1", actor=actor)
            self.assertIn("off the tier this Run's next attempt moves to", caught.exception.message)
            self.assertIn("choose one of: impl-2", caught.exception.message)
            self.assertNotIn("impl-3,", caught.exception.message)
        self.assertEqual(scheduler.role_assignment(self.jobs, "job-a", "implementation")["worker_id"], "impl-1")
        scheduler.reassign(self.jobs, operation_id="to-impl-2", job_id="job-a", role="implementation", worker_id="impl-2",
                           expected_worker_id="impl-1", actor=actor)
        # Through the next reservation: the reassigned worker is the one the escalation takes.
        allocation, record = self.reserved("implementation")
        self.assertEqual((allocation["worker_id"], record["tier"], record["reason"]), ("impl-2", 2, "escalation"))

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


def leveled(worker_id, lane, model, level, provider="codex"):
    """05Q: a pool worker of `model@level`, its identity, tier and level
    basis resolved by the real release catalog (as activation freezes them)."""
    one = worker(worker_id, lane, model_catalog.tier_of(model, level=level, provider=provider))
    one["identity"] = model_catalog.identity(provider, model, provider + "-a", worker_id, level=level)
    one["reasoning_level"] = {"level": model_catalog.resolved_level(provider, model, level),
                              "basis": "configured" if level else "provider-default"}
    return one


class OneModelAtTwoLevels(TierCase):
    """05Q (owner 2026-12-16): astra@medium (tier 1, everyday) and astra@max
    (tier 3, hard) are two tiers, from catalog entries, never a level rank."""

    def setUp(self):
        super().setUp()
        self.pool(leveled("impl-medium", "implementation", "gpt-6.3-astra", None),
                  leveled("impl-max", "implementation", "gpt-6.3-astra", "max"),
                  leveled("review-max", "review", "gpt-6.3-astra", "max"),
                  leveled("review-medium", "review", "gpt-6.3-astra", "medium"))

    def test_the_run_starts_on_the_default_level_and_escalates_to_max_from_its_start_tier(self):
        allocation, record = self.reserved("implementation")
        self.assertEqual((allocation["worker_id"], record["tier"], record["reason"]), ("impl-medium", 1, "start"))
        # The attempt records its frozen pair, that its level is the provider's default, and the scale.
        self.assertEqual((record["model"], record["level_basis"], record["catalog_version"]),
                         ("gpt-6.3-astra@medium", "provider-default", 2))
        summary = cost_tier.summary(self.jobs, "job-a")
        self.assertEqual((summary["model"], summary["level_basis"]), ("gpt-6.3-astra@medium", "provider-default"))
        self.reserved("review")
        first = self.round(1, "changes-requested")
        self.rejected(first)
        self.reserved("implementation")
        again = self.resubmitted(2, first["checkpoint_id"], identical=True)
        self.assertIsNone(correction_hold.hold_identical(self.jobs, self.control, job_id="job-a",
                                                         checkpoint_id=again["checkpoint_id"]))
        self.reserved("review")
        self.rejected(self.review_on(2, again))
        allocation, record = self.reserved("implementation")
        self.assertEqual((allocation["worker_id"], record["tier"], record["reason"]), ("impl-max", 3, "escalation"))
        summary = cost_tier.summary(self.jobs, "job-a")
        self.assertEqual((summary["start"], summary["current"], summary["model"], summary["level_basis"]),
                         (1, 3, "gpt-6.3-astra@max", "configured"))
        self.assertEqual(scheduler.worker_identity_of(self.jobs, allocation)["model"], "gpt-6.3-astra@max")

    def test_the_real_projection_keeps_each_attempts_scale_pair_and_level_basis(self):
        """05Q review r2: `catalog_version`, `model` and `level_basis` reach
        the status document for the current AND every earlier attempt, and
        the detail view renders both (a current attempt is never shown v1)."""
        from tools import job_observation
        first, _ = self.reserved("implementation")
        self.reserved("review")
        self.rejected(self.round(1, "changes-requested"))
        stage = self.live_stage("implementation")
        reserve(self.jobs, stage)
        projected = self.projected()
        held = next(one for job in projected["jobs"] for one in job["stages"] if one["stage_id"] == "job-a/implementation")
        expected = {"tier": 1, "reason": "start", "rebound": False, "catalog_version": 2, "model": "gpt-6.3-astra@medium",
                    "level_basis": "provider-default"}
        self.assertEqual(held["attempt_tier"], dict(expected, reason="sticky"))
        self.assertEqual(held["attempt_tiers"], {first["assignment_id"]: expected})
        said = job_observation.attempt_tier_text(held["attempt_tier"])
        self.assertEqual(said, "cost tier 1 everyday (the bound worker's tier) on gpt-6.3-astra@medium (provider default "
                               "level, requested; not confirmed by the provider)")
        attempts = {one["attempt_id"]: one for one in job_observation._attempts(held, {})["attempts"]}
        self.assertEqual(attempts[first["assignment_id"]]["tier"],
                         "cost tier 1 everyday (the Run's starting tier) on gpt-6.3-astra@medium (provider default level, "
                         "requested; not confirmed by the provider)")
        self.assertEqual(attempts[stage["attempt_id"]]["tier"], said)

    def test_the_two_levels_are_different_identities_for_review_ranking(self):
        medium = scheduler.identity_of(leveled("a", "review", "gpt-6.3-astra", None))
        maximum = scheduler.identity_of(leveled("b", "review", "gpt-6.3-astra", "max"))
        explicit = scheduler.identity_of(leveled("c", "review", "gpt-6.3-astra", "medium"))
        self.assertEqual(scheduler.identity_rank(maximum, medium), 2)  # differs first in model (model@level)
        self.assertEqual(scheduler.identity_rank(explicit, medium), 4)  # the same pair: only the worker differs


class TiersOfAnotherCatalogVersion(TierCase):
    """05Q (owner 2026-12-16): rc.9's tier numbers (catalog v1, 1 cheap ..
    4 premium) mean something else on v2; records say which they are on."""

    def test_a_run_of_a_pre_05q_generation_records_v1_and_restarts_on_the_new_scale(self):
        self.pool(worker("impl-1", "implementation", 1), worker("review-3", "review", 3), legacy=True)
        allocation, record = self.reserved("implementation")
        self.assertEqual((record["tier"], record["catalog_version"]), (1, 1))
        summary = cost_tier.summary(self.jobs, "job-a")
        self.assertEqual((summary["catalog_version"], summary["scale"]), (1, 1))
        from tools import job_observation
        self.assertEqual(job_observation.tier_cell({"cost_tier": summary}), "1 (v1)")
        self.assertIn("cost tier 1 (catalog v1)", job_observation.tier_summary({"cost_tier": summary}))
        self.assertIn("cost tier 1 (catalog v1)", job_observation.attempt_tier_text(record))
        # 05Q review r2. The instance is refreshed onto catalog v2. The
        # reviewed attempt's v1 tier is never compared with v2 tiers: its
        # review starts at the instance's start tier, so an untiered and an
        # (unasked) tier-0 reviewer are not picked for it either.
        self.refreshed()
        stage = self.live_stage("review")
        self.assertEqual(cost_tier.review_floor(self.jobs, stage), (1, {"recorded": 1, "scale": 2}))
        narrowed, tiering = cost_tier.narrow(self.jobs, stage, self.lane("review"))
        self.assertEqual([one["worker_id"] for one in narrowed], ["review-2"])
        self.assertIn("recorded under model catalog v1, which is not compared with v2 tiers, so its review starts at "
                      "the instance's start tier 1", cost_tier.empty_cause(stage, tiering, "review", "reference")[0])
        stage = self.live_stage("review")
        reserve(self.jobs, stage)
        # Review r3: the real projection keeps `floor` and `floor_basis`, and the fallback is said honestly.
        from tools import job_observation
        held = next(one for job in self.projected()["jobs"] for one in job["stages"] if one["stage_id"] == "job-a/review")
        self.assertEqual((held["attempt_tier"]["floor"], held["attempt_tier"]["floor_basis"]), (1, "start-tier"))
        self.assertEqual(job_observation.attempt_tier_text(held["attempt_tier"]),
                         "cost tier 2 strong (at least the instance's start tier 1 everyday, the fallback floor: the "
                         "reviewed attempt's tier is of another catalog version or it has none)")
        scheduler.release(self.jobs, stage["attempt_id"], "completed")
        allocation, record = {"worker_id": "review-2"}, cost_tier.attempt_record(self.jobs, stage["attempt_id"])
        self.assertEqual((allocation["worker_id"], record["floor"], record["floor_basis"]), ("review-2", 1, "start-tier"))
        # And the Run restarts at the v2 start tier.
        stage = self.live_stage("implementation")
        pool = {one["worker_id"]: one for one in scheduler.active_pool_document(self.jobs)["workers"]}
        plan = cost_tier.implementation_plan(self.jobs, stage, self.lane("implementation"), pool)
        self.assertEqual((plan["tier"], plan["chosen"], plan["reason"], plan["retier"]), (1, 1, "start", True))
        self.assertIn("model catalog v2 replaced v1, so the Run restarts here", plan["pending"][0]["detail"])

    def refreshed(self):
        """The same instance activated again by 05Q's build: catalog v2."""
        self.pool(worker("impl-1", "implementation", 1), worker("impl-3", "implementation", 3),
                  worker("review-none", "review", None), worker("review-0", "review", 0),
                  worker("review-2", "review", 2))

    def lane(self, lane):
        return [one for one in scheduler.active_pool_document(self.jobs)["workers"] if one["lane"] == lane]

    def test_an_owner_tier_of_another_catalog_version_is_an_obsolete_override(self):
        """05Q review r2: `--tier 4` on rc.9's scale (premium) names nothing
        on v2; it is ignored, never applied or compared."""
        self.pool(worker("impl-1", "implementation", 1), worker("impl-3", "implementation", 3),
                  worker("review-4", "review", 4), legacy=True)
        held = cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=4, request_id="r-1", origin="job create")
        self.assertEqual(held["catalog_version"], 1)
        self.assertEqual(cost_tier.owner_tier(self.jobs, driver.WORK_A)["tier"], 4)
        self.refreshed()
        self.assertIsNone(cost_tier.owner_tier(self.jobs, driver.WORK_A))
        allocation, record = self.reserved("implementation")
        self.assertEqual((allocation["worker_id"], record["tier"], record["reason"]), ("impl-1", 1, "start"))
        # Review r3: on every later selection too, the v1 owner start in the Run's history asks for nothing
        # (no nearest-lower fallback on its strength), though the Run's v1 record still precedes the restart.
        self.assertEqual([(one["reason"], one.get("catalog_version")) for one in cost_tier.run_records(self.jobs, "job-a")],
                         [("start", 2)])
        self.reserved("review")
        self.rejected(self.round(1, "changes-requested"))
        pool = {one["worker_id"]: one for one in scheduler.active_pool_document(self.jobs)["workers"]}
        plan = cost_tier.implementation_plan(self.jobs, self.live_stage("implementation"), self.lane("implementation"), pool)
        self.assertEqual((plan["tier"], plan["asked"]), (1, False))
        # One named on the current scale applies, and says its version.
        held = cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=3, request_id="r-2", origin="job revise")
        self.assertEqual((held["catalog_version"], cost_tier.owner_tier(self.jobs, driver.WORK_A)["tier"]), (2, 3))

    def test_a_run_started_by_a_v1_owner_tier_asks_for_nothing_after_the_restart(self):
        """Review r3: obsolete owner history in the Run's own records is
        filtered on every selection, not only at the restart."""
        self.pool(worker("impl-1", "implementation", 1), worker("impl-3", "implementation", 3),
                  worker("review-4", "review", 4), legacy=True)
        cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=3, request_id="r-1", origin="job create")
        self.assertEqual(self.reserved("implementation")[1]["reason"], "owner")
        self.refreshed()
        self.reserved("review")
        first = self.round(1, "changes-requested")
        self.rejected(first)
        self.assertEqual(self.reserved("implementation")[1]["reason"], "start")
        self.assertEqual([(one["reason"], cost_tier.version_of(one)) for one in cost_tier.run_records(self.jobs, "job-a")],
                         [("owner", 1), ("start", 2)])
        self.reserved("review")
        self.rejected(self.round(2, "changes-requested", based=first["checkpoint_id"]))
        pool = {one["worker_id"]: one for one in scheduler.active_pool_document(self.jobs)["workers"]}
        plan = cost_tier.implementation_plan(self.jobs, self.live_stage("implementation"), self.lane("implementation"), pool)
        self.assertEqual((plan["tier"], plan["asked"]), (1, False))

    def test_a_tier_is_validated_and_recorded_against_one_scale_and_a_stale_generation_refuses(self):
        """Review r3: `owner_scale` is read before the command mutates the
        Job; a generation that froze another scale refuses with its fix."""
        import json, os, tempfile
        with tempfile.TemporaryDirectory() as root:
            self.pool(worker("impl-1", "implementation", 1), worker("review-3", "review", 3), legacy=True)
            with self.assertRaises(ContractRefusal) as caught:
                cost_tier.owner_scale(self.jobs, root)
            said = caught.exception.message
            self.assertIn("--tier cannot be recorded yet: the active pool generation was activated under a build before "
                          "model catalog versions (rc.9's catalog v1)", said)
            self.assertIn("`baton-v12-stack pool refresh --instance " + os.path.join(root, "instance.json") + "`", said)
            # Review r4 (a): the one command, then the rerun; no running stack is demanded.
            self.assertIn("the stack need not be running", said)
            self.assertNotIn("restart the stack, then", said)
            self.assertEqual(cost_tier._work_records(self.jobs, cost_tier.KIND_JOB, driver.WORK_A), [])
            release = model_catalog.frozen(model_catalog.load(), root)
            activate_pool(self.jobs, {"schema": POOL_SCHEMA, "variant": "primary", "separation_class": "provider-diverse",
                                      "workers": [worker("impl-1", "implementation", 1), worker("review-3", "review", 3)],
                                      "catalog": release},
                          {"baton.impl-1": "principal:impl-1", "baton.review-3": "principal:review-3"})
            scale = cost_tier.owner_scale(self.jobs, root)
            self.assertEqual((scale["version"], scale["tiers"]), (2, [1, 2, 3]))
            held = cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=3, request_id="r", origin="job create",
                                               scale=scale)
            self.assertEqual((held["tier"], held["catalog_version"]), (3, 2))
            # The overlay moved on (tier 5 placed) and the pool was not refreshed: refused, naming both scales.
            os.makedirs(os.path.join(root, "config"))
            with open(model_catalog.overlay_path(root), "w") as overlay:
                json.dump({"schema": model_catalog.SCHEMA, "models": [
                    {"pattern": "claude-opus-5-5@max", "vendor": "anthropic", "family": "opus", "tier": 5, "fitted_for": []}]},
                    overlay)
            with self.assertRaises(ContractRefusal) as caught:
                cost_tier.owner_scale(self.jobs, root)
            self.assertIn("activated under model catalog v2 (tiers 1, 2, 3; start 1), and this instance's model catalog is "
                          "now v2 (tiers 1, 2, 3, 5; start 1)", caught.exception.message)

    def test_a_tier_named_for_a_refreshed_pool_is_accepted_and_its_dispatch_waits_for_the_activation(self):
        """05Q review r4, decision (a) (DESIGN JR-2): a stale ACTIVE
        generation is no acceptance gate. Once the configured pool was
        refreshed (here the validated answer `tools.pool.configured_scale`
        gives, SIMULATED as a callable; the real one is exercised in
        tests.tools.test_pool_apply), the tier is accepted against that
        scale and recorded with the generation it waits for; until that
        generation is active no worker is reserved, and then it applies."""
        import tempfile
        with tempfile.TemporaryDirectory() as root:
            self.pool(worker("impl-1", "implementation", 1), worker("impl-3", "implementation", 3),
                      worker("review-3", "review", 3), legacy=True)
            active = scheduler.active_generation(self.jobs)["generation"]
            release = model_catalog.frozen(model_catalog.load(), root)
            # A configured pool that is not ahead of the active one, or of another scale, is no basis.
            ahead = {"generation": active + 1, "configured": active + 1, "refreshed": True, "catalog": release}
            for pending in (None, dict(ahead, generation=active, configured=active),
                            dict(ahead, configured=active, refreshed=False),
                            dict(ahead, catalog=dict(release, tiers=[1, 2]))):
                with self.subTest(pending=pending), self.assertRaises(ContractRefusal):
                    cost_tier.owner_scale(self.jobs, root, configured=lambda: pending)
            scale = cost_tier.owner_scale(self.jobs, root, configured=lambda: ahead)
            self.assertEqual((scale["version"], scale["tiers"], scale["awaits_generation"]), (2, [1, 2, 3], active + 1))
            held = cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=3, request_id="r-1",
                                               origin="job replace-run", scale=scale)
            self.assertEqual((held["tier"], held["catalog_version"], held["awaits_generation"]), (3, 2, active + 1))
            waiting = cost_tier.awaited(self.jobs, driver.WORK_A)
            self.assertEqual((waiting["tier"], waiting["awaits_generation"], waiting["active_generation"]),
                             (3, active + 1, active))
            # DISPATCH IS DEFERRED: on the stale generation the Run reserves nothing and says why.
            with self.assertRaises(ContractRefusal) as caught:
                reserve(self.jobs, self.live_stage("implementation"))
            impossible = caught.exception.impossible
            self.assertEqual((impossible["state"], impossible["filter"]), ("DECISION", "cost-tier"))
            self.assertIn(f"the owner's --tier 3 (job replace-run) was recorded for pool generation {active + 1}",
                          impossible["cause"])
            self.assertIn(f"this store's active pool generation is {active}", impossible["cause"])
            self.assertIn("restart the stack (`just stop`, then `just start`, in this instance's directory)",
                          impossible["advice"])
            self.assertEqual(impossible["fixes"], [scheduler.CANCEL_FIX])
            self.assertEqual(cost_tier.run_records(self.jobs, "job-a"), [])
            self.assertEqual(scheduler.allocation_rows(self.jobs, "job-a/implementation"), [])
            # The next start activates the refreshed pool: the tier applies as named.
            activate_pool(self.jobs, {"schema": POOL_SCHEMA, "variant": "primary", "separation_class": "provider-diverse",
                                      "workers": [worker("impl-1", "implementation", 1), worker("impl-3", "implementation", 3),
                                                  worker("review-3", "review", 3)], "catalog": release},
                          {"baton.impl-1": "principal:impl-1", "baton.impl-3": "principal:impl-3",
                           "baton.review-3": "principal:review-3"})
            self.assertEqual(scheduler.active_generation(self.jobs)["generation"], active + 1)
            self.assertIsNone(cost_tier.awaited(self.jobs, driver.WORK_A))
            allocation, record = self.reserved("implementation")
            self.assertEqual((allocation["worker_id"], record["tier"], record["reason"]), ("impl-3", 3, "owner"))

    def test_moving_a_model_between_placed_tiers_is_another_scale_though_the_tier_list_is_the_same(self):
        """Owner ruling R2 (05Q review r5, blocker A): the scale's identity
        is the CONFIGURED POOL GENERATION, never the tier list. Sonnet moves
        from tier 1 to tier 3 and version, start tier and tier list stay
        exactly as the active generation froze them; a `--tier 3` named then
        still takes the refresh validation and the dispatch hold, through
        the real reservation and the activation. (The configured pool's
        answer is SIMULATED as a callable here; the real read is exercised
        in tests.tools.test_pool_apply.)"""
        import tempfile
        resolved = {"baton.impl-sonnet": "principal:impl-sonnet", "baton.impl-3": "principal:impl-3",
                    "baton.review-3": "principal:review-3"}
        with tempfile.TemporaryDirectory() as root:
            release = model_catalog.frozen(model_catalog.load(), root)
            pooled = lambda sonnet: {"schema": POOL_SCHEMA, "variant": "primary", "separation_class": "provider-diverse",
                                     "workers": [worker("impl-sonnet", "implementation", sonnet),
                                                 worker("impl-3", "implementation", 3), worker("review-3", "review", 3)],
                                     "catalog": release}
            activate_pool(self.jobs, pooled(1), resolved)
            active = scheduler.active_generation(self.jobs)["generation"]
            answer = {"generation": active, "configured": active, "refreshed": True, "catalog": release}
            # In step: the configured pool IS the active generation.
            self.assertNotIn("awaits_generation", cost_tier.owner_scale(self.jobs, root, configured=lambda: answer))
            # The overlay moved Sonnet to tier 3; not refreshed yet: refused with the one command.
            stale = dict(answer, generation=active + 1, refreshed=False)
            with self.assertRaises(ContractRefusal) as caught:
                cost_tier.owner_scale(self.jobs, root, configured=lambda: stale)
            self.assertIn("activated under model catalog v2 (tiers 1, 2, 3; start 1), and this instance's model catalog is "
                          "now v2 (tiers 1, 2, 3; start 1)", caught.exception.message)
            self.assertIn(f"it names pool generation {active} and this runtime and model catalog mint generation {active + 1}",
                          caught.exception.message)
            self.assertIn("`baton-v12-stack pool refresh --instance " + os.path.join(root, "instance.json") + "`",
                          caught.exception.message)
            # Refreshed: accepted for the configured generation, although every scale fact is unchanged.
            ahead = dict(answer, generation=active + 1, configured=active + 1)
            scale = cost_tier.owner_scale(self.jobs, root, configured=lambda: ahead)
            self.assertEqual(([scale[key] for key in ("version", "start_tier", "tiers")], scale["awaits_generation"]),
                             ([release[key] for key in ("version", "start_tier", "tiers")], active + 1))
            cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=3, request_id="r-1", origin="job create",
                                        scale=scale)
            # THE DISPATCH HOLD: nothing is reserved on the generation in which Sonnet is still tier 1.
            with self.assertRaises(ContractRefusal) as caught:
                reserve(self.jobs, self.live_stage("implementation"))
            impossible = caught.exception.impossible
            self.assertEqual((impossible["state"], impossible["filter"], impossible["fixes"]),
                             ("DECISION", "cost-tier", [scheduler.CANCEL_FIX]))
            self.assertIn(f"was recorded for pool generation {active + 1}", impossible["cause"])
            self.assertEqual(scheduler.allocation_rows(self.jobs, "job-a/implementation"), [])
            # Through the activation: Sonnet is a tier-3 worker of the Run the owner asked tier 3 for.
            activate_pool(self.jobs, pooled(3), resolved)
            self.assertEqual(scheduler.active_generation(self.jobs)["generation"], active + 1)
            stage = self.live_stage("implementation")
            self.assertEqual(cost_tier.narrow(self.jobs, stage, self.lane("implementation"))[1]["allowed"],
                             {"impl-sonnet", "impl-3"})
            allocation, record = self.reserved("implementation")
            self.assertEqual((record["tier"], record["reason"]), (3, "owner"))

    def test_a_bound_requests_tier_and_kind_are_journalled_in_one_act_and_found_by_their_request_id(self):
        """Owner ruling 2026-12-16 (05Q review r6): what a request id asks is
        bound by the Authority; the tier and kind records here are DERIVED
        from that binding -- written in one act with the scale facts it
        proved, replayed by a retry with nothing current consulted -- and
        the records of one request id are found whatever Job they name."""
        self.pool(worker("impl-1", "implementation", 1), worker("review-3", "review", 3))
        self.assertEqual(cost_tier.requested(self.jobs, "r-1"), {"tier": None, "fit": None})
        self.assertEqual(cost_tier.requested(None, "r-1"), {"tier": None, "fit": None})
        held = dict(work_id=driver.WORK_A, request_id="r-1", origin="job create", tier=2, fit="docs", catalog_version=2,
                    awaits_generation=7)
        tier, fit = cost_tier.record_asked(self.jobs, held)
        self.assertEqual((tier["tier"], tier["catalog_version"], tier["awaits_generation"], tier["origin"], fit["fit"]),
                         (2, 2, 7, "job create", "docs"))
        self.assertEqual(cost_tier.record_asked(self.jobs, held), (tier, fit))
        self.assertEqual(cost_tier.requested(self.jobs, "r-1"), {"tier": tier, "fit": fit})
        self.assertEqual(cost_tier.fit_of(self.jobs, driver.WORK_A), "docs")
        # One of the two alone, and neither.
        only = cost_tier.record_asked(self.jobs, dict(held, request_id="r-2", tier=None, awaits_generation=None))
        self.assertEqual((only[0], only[1]["fit"]), (None, "docs"))
        self.assertEqual(cost_tier.requested(self.jobs, "r-2")["tier"], None)
        self.assertEqual(cost_tier.record_asked(self.jobs, dict(held, request_id="r-3", tier=None, fit=None)), (None, None))
        # A build before bindings journalled a tier alone, for whatever Job.
        cost_tier.record_owner_tier(self.jobs, work_id="another-work", tier=1, request_id="r-old", origin="job revise")
        found = cost_tier.requested(self.jobs, "r-old")
        self.assertEqual((found["tier"]["work_id"], found["tier"]["origin"], found["fit"]), ("another-work", "job revise", None))

    def test_a_completed_tier_request_replays_its_record_whatever_the_catalog_says_now(self):
        """05Q review r4 (owner blocker 2): the request's own record comes
        first. A replay keeps the ORIGINAL tier and scale and consults
        nothing current; another tier under the same id refuses."""
        self.pool(worker("impl-1", "implementation", 1), worker("review-3", "review", 3))
        scale = {"version": 2, "start_tier": 1, "tiers": [1, 2, 3, 5]}
        first = cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=5, request_id="r-1",
                                            origin="job create", scale=scale)
        self.assertIsNone(cost_tier.replayed_owner_tier(self.jobs, work_id=driver.WORK_A, tier=5, request_id="r-2",
                                                        origin="job create"))
        # Today's scale no longer places tier 5: the replay does not look.
        self.assertEqual(cost_tier.replayed_owner_tier(self.jobs, work_id=driver.WORK_A, tier=5, request_id="r-1",
                                                       origin="job create"), first)
        self.assertEqual(cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=5, request_id="r-1",
                                                     origin="job create", scale={"version": 2, "start_tier": 1,
                                                                                 "tiers": [1, 2, 3]}), first)
        with self.assertRaises(ContractRefusal) as caught:
            cost_tier.record_owner_tier(self.jobs, work_id=driver.WORK_A, tier=2, request_id="r-1", origin="job create")
        self.assertIn("request id r-1 already recorded --tier 5 for this Job with job create", caught.exception.message)
        self.assertIn('use a fresh --request-id (e.g. "$(uuidgen)")', caught.exception.message)
        self.assertEqual(len(cost_tier._work_records(self.jobs, cost_tier.KIND_JOB, driver.WORK_A)), 1)

    def test_a_v1_unchanged_candidate_is_never_measured_against_a_v2_top(self):
        """05Q review r2: no-progress marks and the unchanged-candidate rule
        are of one tier scale; a v1 attempt never escalates on v2 tiers."""
        self.pool(worker("impl-1", "implementation", 1), worker("impl-3", "implementation", 3),
                  worker("review-2", "review", 2), worker("review-4", "review", 4), legacy=True)
        self.reserved("implementation")
        self.reserved("review")
        first = self.round(1, "changes-requested")
        self.rejected(first)
        self.reserved("implementation")
        again = self.resubmitted(2, first["checkpoint_id"], identical=True)
        self.assertIsNone(correction_hold.hold_identical(self.jobs, self.control, job_id="job-a",
                                                         checkpoint_id=again["checkpoint_id"]))
        marks = cost_tier._records(self.jobs, cost_tier.KIND_UNCHANGED, "job-a")
        self.assertEqual([one["catalog_version"] for one in marks], [1])
        self.assertEqual(len(cost_tier._no_progress(self.jobs, "job-a")), 1)
        self.assertEqual([one["catalog_version"] for one in cost_tier._records(self.jobs, cost_tier.KIND_ROUND, "job-a")], [1])
        self.refreshed()
        self.assertEqual(cost_tier._no_progress(self.jobs, "job-a"), {})
        self.assertIsNone(cost_tier.escalate_unchanged(self.jobs, job_id="job-a", candidate={"head": "h", "tree": "t"}))

    def test_current_tiers_are_named_and_older_ones_marked(self):
        from tools import job_observation
        self.assertEqual(job_observation.attempt_tier_text(
            {"tier": 2, "reason": "escalation", "catalog_version": 2, "model": "claude-opus-5-5@high",
             "level_basis": "configured"}),
            "cost tier 2 strong (escalated) on claude-opus-5-5@high (configured level, requested; not confirmed by "
            "the provider)")
        self.assertEqual(job_observation.attempt_tier_text({"tier": 4, "reason": "start"}),
                         "cost tier 4 (catalog v1) (the Run's starting tier)")
        self.assertEqual(job_observation.tier_cell({"cost_tier": {"start": 1, "current": 0, "catalog_version": 2}}), "1→0")


class TheDesignProposedTier(unittest.TestCase):

    def test_the_proposal_validates_its_tier_and_reason(self):
        from baton_v12.job_manager import design_approval
        assignment = {"statement": "Do it", "scope": ["v12"], "verification": "sh tests/verify.sh"}
        with unittest.mock.patch.object(design_approval.templates, "_scope"), \
                unittest.mock.patch.object(design_approval.creation, "_verification"), \
                unittest.mock.patch.object(design_approval, "continuation", return_value=None), \
                unittest.mock.patch.object(design_approval, "design", return_value={}), \
                unittest.mock.patch.object(design_approval, "rulings", return_value=[]), \
                unittest.mock.patch.object(cost_tier, "facts", return_value={
                    "version": 2, "start_tier": 1, "tiers": [1, 2, 3], "instance": None, "overlay": None}), \
                unittest.mock.patch.object(model_catalog, "_read", side_effect=AssertionError("catalog read in approval")):
            shown = design_approval.proposal(None, None, "job-a", dict(assignment, tier=3, tier_reason="scheduler change"))
            self.assertEqual(shown["assignment"]["tier"], 3)
            for bad, said in (({"tier": 9, "tier_reason": "x"}, "name a tier from 0 to 3"),
                              ({"tier": 2}, "tier_reason"), ({"tier": 2, "tier_reason": "two\nlines"}, "one nonblank line")):
                with self.subTest(bad=bad):
                    with self.assertRaises(ContractRefusal) as caught:
                        design_approval.proposal(None, None, "job-a", dict(assignment, **bad))
                    self.assertIn(said, caught.exception.message)

    def test_the_proposal_carries_an_optional_tier_with_a_one_line_reason(self):
        from baton_v12.job_manager import design_approval
        with unittest.mock.patch.object(design_approval, "continuation", return_value={
                "receipt": {"assignment": {"tier": 3, "tier_reason": "touches the scheduler"}}}):
            # 05Q review r2: a design tier approved before tiers named their
            # catalog version (rc.9, v1) is obsolete on the v2 scale: ignored.
            self.assertIsNone(cost_tier.design_tier(None, "job-a"))
        with unittest.mock.patch.object(design_approval, "continuation", return_value={
                "receipt": {"assignment": {"tier": 3, "tier_reason": "touches the scheduler"},
                            "tier_catalog_version": model_catalog.version()}}):
            self.assertEqual(cost_tier.design_tier(None, "job-a"), (3, "touches the scheduler"))
            with unittest.mock.patch.object(cost_tier, "owner_tier", return_value=None):
                self.assertEqual(cost_tier.start_of(None, "work", "job-a")["reason"], "design")
            with unittest.mock.patch.object(cost_tier, "owner_tier", return_value={"tier": 1, "origin": "job create"}):
                self.assertEqual(cost_tier.start_of(None, "work", "job-a")["reason"], "owner")


if __name__ == "__main__":
    unittest.main()
