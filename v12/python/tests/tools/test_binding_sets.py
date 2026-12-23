"""084T (DESIGN SCH-3c; owner rulings 2026-12-20/21): tier and provider per assignment, feasible binding sets.

A worker is a provider account in an image and carries no tier; the instance's TIER MAP (provider -> tier ->
model@level), frozen in the pool generation, names what each assignment runs. A stage runs exactly its own tier, else
the Job's default (the owner's --tier, else the instance's start tier): no review floor, no nearest-lower fallback, no
design-proposed tier. The Run's first dispatch binds one worker per kind and provider it uses, chosen only among the
sets that can run every stage; the delivery review runs on a provider other than every producer's when the Run
requires provider diversity, and is preferred there otherwise (owner Round 13, 084L2).

The pure feasibility function (`cost_tier.binding_sets`, `cost_tier.infeasible`) is what the up-front checks call;
the reservation cases run over a real Job store, a real pool activation and real reservations (`scheduler.reserve`).
No provider, no Docker: the selection is what the reservation journals and the assignment context delivers.
"""

import unittest
from unittest import mock

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import POOL_SCHEMA, activate_pool, cost_tier, model_catalog, reserve, scheduler
from baton_v12.job_manager.scheduler import admission_impossible, release, role_assignment

from tests.job_manager.fixtures import PROFILE, UUID, WORK_A, JobManagerCase, admitted_submit, job, planned, submission
# THE MODULE AND NOT ITS CLASS: a module-level case class would be collected here too.
from tests.tools import test_stage_execution as stage_cases
from tools import stage_execution

# The owner's map: Claude serves tiers 1 and 2 with two models, Codex tier 1 (proposal Part 4, EDGE).
FABLE = {"model": "claude-fable-5-2", "level": "high", "reported_identity": "claude-fable-5-2"}
SONNET = {"model": "claude-sonnet-5-5", "level": "medium", "reported_identity": "claude-sonnet-5-5"}
ASTRA = {"model": "gpt-6.3-astra", "level": "high", "reported_identity": "gpt-6.3-astra"}
MAP = {"claude": {"1": SONNET, "2": FABLE}, "codex": {"1": ASTRA}}
GEMINI = {"model": "gemini-4-pro", "level": "high", "reported_identity": "gemini-4-pro"}


def record(key, kind, depends_on=(), **facts):
    """One frozen stage record (`stage_roles.STAGE_FACTS` plus the optional `tier` / `provider`)."""
    return {"key": key, "name": facts.pop("name", key.title()), "role": facts.pop("role", key), "kind": kind,
            "depends_on": list(depends_on), **facts}


# Drift's flow as Drift asked (proposal Part 1, `drift-staged/1`): Research and Design, producers at tier 2,
# Implementation at the Job's default tier and the delivery review. The key `research` is a template stage here, never
# the MANUAL operation of that name.
DRIFT = [record("research", "produce", name="Research", role="research", tier=2),
         record("design", "produce", ["research"], name="Design", role="design", tier=2),
         record("implementation", "produce", ["design"], name="Implementation", role="implementation"),
         record("review", "review", ["implementation"], name="Review", role="review")]
# The infeasible pair: the producer and its delivery review both at tier 2, which Codex does not serve.
PAIR = [record("implementation", "produce", tier=2), record("review", "review", ["implementation"], tier=2)]


def pool_worker(worker_id, lane, provider):
    return {"worker_id": worker_id, "lane": lane, "provider": provider, "participant": "baton." + worker_id,
            "canonical_principal": "principal:" + worker_id}


CLAUDE, CODEX = pool_worker("claude-1", "implementation", "claude"), pool_worker("codex-1", "review", "codex")
START = {"tier": 1, "reason": "start", "detail": "the instance's start tier"}


class TheFeasibilityFunction(unittest.TestCase):
    """`binding_sets` / `infeasible`: the one function the reservation and the up-front checks share (2.7)."""

    def ids(self, sets):
        return [{key: worker["worker_id"] for key, worker in one.items()} for one in sets]

    def test_drift_binds_one_claude_producer_for_two_tiers_and_the_codex_review(self):
        sets = cost_tier.binding_sets(DRIFT, [CLAUDE, CODEX], MAP, START)
        self.assertEqual(self.ids(sets), [{"implementation": "claude-1", "review": "codex-1"}])
        self.assertIsNone(cost_tier.infeasible(DRIFT, [CLAUDE, CODEX], MAP, START))
        # Each stage's selection is the map's entry for its worker's provider at the stage's own tier.
        self.assertEqual(model_catalog.tier_selection(MAP, "claude", cost_tier.stage_tier(DRIFT[0], START)[0]),
                         {"provider": "claude", "tier": 2, "requested_model": FABLE["model"],
                          "reasoning_level": "high", "reported_identity": FABLE["reported_identity"]})
        self.assertEqual(cost_tier.stage_tier(DRIFT[2], START), (1, "start"))

    def test_identity_distance_outranks_a_configured_lane_as_in_reserve(self):
        # 084L2 (review r1 item 2): ONE ORDER (`scheduler.preference`) for the sets and `reserve`. Behind an Opus
        # producer, a Sonnet worker composed for implementation reviews ahead of an Opus worker composed for review:
        # a family difference outranks the lane, which is a preference only (owner Round 12).
        def worker(worker_id, lane, family, model):
            one = pool_worker(worker_id, lane, "claude")
            one["identity"] = {"vendor": "anthropic", "family": family, "model": model, "account": "max-1",
                               "worker": worker_id}
            return one
        opus = worker("a-opus", "implementation", "opus", "claude-opus-5-5")
        reviewer = worker("b-opus-review", "review", "opus", "claude-opus-5-5")
        sonnet = worker("c-sonnet", "implementation", "sonnet", "claude-sonnet-5-5")
        stages = [record("implementation", "produce"), record("review", "review", ["implementation"])]
        sets = cost_tier.binding_sets(stages, [opus, reviewer, sonnet], None, START, fixed={"implementation": "a-opus"})
        self.assertEqual(self.ids(sets), [{"implementation": "a-opus", "review": "c-sonnet"},
                                          {"implementation": "a-opus", "review": "b-opus-review"}])
        self.assertLess(scheduler.preference(1, 1), scheduler.preference(3, 0))

    def test_the_infeasible_pair_has_no_binding_set_and_names_why(self):
        claude_review = pool_worker("claude-r", "review", "claude")
        workers = [CLAUDE, CODEX, claude_review]
        # Owner Round 13: Claude may review at tier 2 -- another vendor is preferred, and required only under required
        # provider diversity, where the delivery review must run on a provider other than the producer's.
        self.assertEqual(self.ids(cost_tier.binding_sets(PAIR, workers, MAP, START)),
                         [{"implementation": "claude-1", "review": "claude-r"},
                          {"implementation": "claude-r", "review": "claude-1"}])
        self.assertEqual(cost_tier.binding_sets(PAIR, workers, MAP, START, diverse=True), [])
        self.assertIn("the delivery review review must run on a provider other than every producer's (required "
                      "provider diversity)", cost_tier.infeasible(PAIR, workers, MAP, START, diverse=True))
        # Without the Claude reviewer one Claude worker would review its own production (084L3: Codex may produce
        # or review, whatever its configured role, but serves neither stage at tier 2).
        said = cost_tier.infeasible(PAIR, [CLAUDE, CODEX], MAP, START)
        self.assertIn("a review's worker must not be a producer's", said)

    def test_a_stage_naming_a_provider_binds_a_worker_of_it(self):
        named = [record("implementation", "produce", provider="codex"), record("review", "review", ["implementation"])]
        workers = [CLAUDE, pool_worker("codex-i", "implementation", "codex"), CODEX,
                   pool_worker("claude-r", "review", "claude")]
        sets = self.ids(cost_tier.binding_sets(named, workers, MAP, START))
        self.assertEqual(sets[0], {"implementation@codex": "codex-i", "review": "claude-r"})
        # 084L3: either Codex worker may produce, whatever its configured role; its own lane's ranks first.
        self.assertTrue(all(one["implementation@codex"] in ("codex-i", "codex-1") for one in sets))
        # Owner Round 13: a Codex reviewer of the Codex production ranks after every other-vendor one, and only
        # required diversity excludes it.
        vendors = [one["review"].startswith("codex") for one in sets]
        self.assertEqual(vendors, sorted(vendors))
        self.assertTrue(all(not one["review"].startswith("codex")
                            for one in self.ids(cost_tier.binding_sets(named, workers, MAP, START, diverse=True))))
        self.assertEqual(cost_tier.slot(named[0]), "implementation@codex")

    def test_no_review_floor_a_review_runs_below_its_producer(self):
        below = [record("implementation", "produce", tier=2), record("review", "review", ["implementation"], tier=1)]
        self.assertEqual(self.ids(cost_tier.binding_sets(below, [CLAUDE, CODEX], MAP, START)),
                         [{"implementation": "claude-1", "review": "codex-1"}])

    def test_no_nearest_lower_tier_stands_in_for_an_unmapped_one(self):
        three = [record("implementation", "produce", tier=3), record("review", "review", ["implementation"])]
        self.assertEqual(cost_tier.binding_sets(three, [CLAUDE, CODEX], MAP, START), [])
        self.assertIn("runs at tier 3", cost_tier.infeasible(three, [CLAUDE, CODEX], MAP, START))

    def test_the_owner_tier_is_the_default_of_every_stage_naming_none(self):
        owner = {"tier": 2, "reason": "owner", "detail": "owner --tier"}
        # The review has no tier of its own, so it runs at 2, which Codex does not serve.
        self.assertEqual(cost_tier.binding_sets(DRIFT, [CLAUDE, CODEX], MAP, owner), [])
        self.assertEqual(cost_tier.stage_tier(DRIFT[3], owner), (2, "owner"))


class Store(JobManagerCase):
    """A real Job store with a Drift-shaped Job and a real pool activation."""

    def setUp(self):
        super().setUp()
        self.jobs = self.store()

    def submit(self, records, **extra):
        """EXTRA: per stage key, more members of its submitted stage (e.g. `eligible_profiles`)."""
        stages = [{"kind": one["key"], "work_id": WORK_A, "profile_name": "reference", "profile_digest": PROFILE,
                   "depends_on": [{"job_id": "job-a", "kind": gate} for gate in one["depends_on"]], "stage": one,
                   **extra.get(one["key"].replace("-", "_"), {})}
                  for one in records]
        admitted_submit(self.jobs, submission(jobs=[job("job-a", stages=stages)]))

    def activate(self, workers, tier_map=MAP, start_tier=1):
        frozen = model_catalog.frozen(dict(model_catalog.load(), start_tier=start_tier), None, tier_map)
        document = {"schema": POOL_SCHEMA, "variant": "primary", "separation_class": "provider-diverse",
                    "workers": [{"worker_id": one["worker_id"], "lane": one["lane"], "provider": one["provider"],
                                 "participant": one["participant"], "profile_name": "reference",
                                 "profile_digest": one.get("profile_digest", PROFILE), "eligible_kinds": [one["lane"]]}
                                for one in workers],
                    "catalog": frozen}
        activate_pool(self.jobs, document, {one["participant"]: one["canonical_principal"] for one in workers})

    def dispatch(self, key):
        """Reserve the live attempt of one stage, then release it as completed."""
        stage = planned(self.jobs, self.attempting(self.jobs, "job-a/" + key))
        allocation = reserve(self.jobs, stage)
        release(self.jobs, stage["attempt_id"], "completed")
        return allocation, cost_tier.attempt_record(self.jobs, stage["attempt_id"])


class TheReservation(Store):

    def test_drift_research_at_tier_2_and_implementation_at_tier_1_on_one_claude_worker_review_on_codex(self):
        self.submit(DRIFT)
        self.activate([CLAUDE, CODEX])
        research, said = self.dispatch("research")
        self.assertEqual(research["worker_id"], "claude-1")
        self.assertEqual((said["tier"], said["reason"], said["model"]), (2, "stage", "claude-fable-5-2@high"))
        self.assertEqual(said["selection"], cost_tier.assigned_selection(self.jobs, research["assignment_id"]))
        # THE FIRST DISPATCH BOUND THE WHOLE SET: the review slot is bound before the review runs.
        self.assertEqual(role_assignment(self.jobs, "job-a", "review")["worker_id"], "codex-1")
        self.assertEqual(cost_tier._records(self.jobs, cost_tier.KIND_SET, "job-a")[0]["set"],
                         {"implementation": "claude-1", "review": "codex-1"})
        designed, said = self.dispatch("design")
        self.assertEqual((designed["worker_id"], said["tier"], said["model"]), ("claude-1", 2, "claude-fable-5-2@high"))
        built, said = self.dispatch("implementation")
        # One worker, another model: a tier change never needs another worker. Implementation is another stage,
        # so its first attempt starts a fresh context (`session_continuity.decide`: only the same stage resumes).
        self.assertEqual(built["worker_id"], "claude-1")
        self.assertEqual((said["tier"], said["reason"], said["model"]), (1, "start", "claude-sonnet-5-5@medium"))
        reviewed, said = self.dispatch("review")
        self.assertEqual(reviewed["worker_id"], "codex-1")
        self.assertEqual((said["tier"], said["selection"]["provider"], said["model"]), (1, "codex", "gpt-6.3-astra@high"))
        self.assertEqual(cost_tier.summary(self.jobs, "job-a")["start"], 1)

    def test_the_infeasible_pair_dispatches_nothing_and_names_the_fix(self):
        self.submit(PAIR)
        self.activate([CLAUDE, CODEX])
        stage = planned(self.jobs, self.attempting(self.jobs, "job-a/implementation"))
        decision = admission_impossible(self.jobs, stage)
        self.assertEqual((decision["state"], decision["filter"]), ("DECISION", "cost-tier"))
        # 084L3: Codex may produce or review, whatever its role, but serves neither at tier 2; one Claude worker cannot
        # do both.
        self.assertIn("a review's worker must not be a producer's", decision["cause"])
        self.assertIn(scheduler.SET_TIER_FIX, decision["fixes"])
        with self.assertRaisesRegex(ContractRefusal, "no binding set"):
            reserve(self.jobs, stage)
        self.assertIsNone(scheduler.allocation_of(self.jobs, stage["attempt_id"]))
        self.assertIsNone(role_assignment(self.jobs, "job-a", "implementation"))

    def test_a_stage_naming_a_provider_binds_a_worker_of_that_provider(self):
        named = [record("implementation", "produce", provider="codex"), record("review", "review", ["implementation"])]
        self.submit(named)
        self.activate([CLAUDE, pool_worker("codex-i", "implementation", "codex"), CODEX,
                       pool_worker("claude-r", "review", "claude")])
        built, said = self.dispatch("implementation")
        self.assertEqual((built["worker_id"], said["slot"], said["selection"]["provider"]),
                         ("codex-i", "implementation@codex", "codex"))
        self.assertEqual(role_assignment(self.jobs, "job-a", "review")["worker_id"], "claude-r")
        reviewed, said = self.dispatch("review")
        self.assertEqual((reviewed["worker_id"], said["selection"]["provider"]), ("claude-r", "claude"))

    def test_without_a_tier_map_a_template_naming_a_tier_or_provider_dispatches_nothing(self):
        """Review r1 10: a stage naming its tier or provider never runs without the map that applies it (Drift's
        Research would otherwise run on whatever model its worker was composed with)."""
        self.submit(DRIFT)
        self.activate([CLAUDE, CODEX], tier_map=None)
        # Implementation names neither, yet no stage of the Run dispatches while two of its stages name a tier.
        stage = planned(self.jobs, self.attempting(self.jobs, "job-a/implementation"))
        decision = admission_impossible(self.jobs, stage)
        self.assertEqual((decision["state"], decision["filter"]), ("DECISION", "cost-tier"))
        self.assertIn("stage research (Research) names tier 2", decision["cause"])
        self.assertIn("froze no tier map", decision["cause"])
        self.assertIn(scheduler.SET_TIER_FIX, decision["fixes"])
        self.assertIsNone(scheduler.allocation_of(self.jobs, stage["attempt_id"]))

    def test_without_a_tier_map_a_template_naming_neither_applies_no_selection(self):
        # Until 084B1b makes the map mandatory, such a generation runs each worker's own composed selection.
        self.submit([record("implementation", "produce"), record("review", "review", ["implementation"])])
        self.activate([CLAUDE, CODEX], tier_map=None)
        built, said = self.dispatch("implementation")
        self.assertIsNone(said)
        self.assertIsNone(cost_tier.assigned_selection(self.jobs, built["assignment_id"]))

    def test_a_named_review_slot_never_masks_the_default_review_slot(self):
        """Review r1 7: the default `review` slot is read literally, never as the stage keyed `review` that names
        codex. The design review runs at tier 2, which only Claude serves."""
        flow = [record("design", "produce"), record("design-review", "review", ["design"], tier=2),
                record("implementation", "produce", ["design-review"]),
                record("review", "review", ["implementation"], provider="codex")]
        self.submit(flow)
        claude_review = pool_worker("claude-r", "review", "claude")
        self.activate([CLAUDE, claude_review, CODEX, pool_worker("claude-r2", "review", "claude")])
        self.dispatch("design")
        self.assertEqual((scheduler.slot_assignment(self.jobs, "job-a", "review")["worker_id"],
                          scheduler.slot_assignment(self.jobs, "job-a", "review@codex")["worker_id"]),
                         ("claude-r", "codex-1"))
        # Review r2 7: a reassignment of the default slot reads it literally too -- the expected worker is its own.
        actor = dict(participant="owner", principal="owner-principal", uid=0, authority_uuid=UUID)
        scheduler.reassign(self.jobs, operation_id="move", job_id="job-a", role="design-review", worker_id="claude-r2",
                           expected_worker_id="claude-r", actor=actor)
        with self.assertRaisesRegex(ContractRefusal, "does not match the current bound worker"):
            scheduler.reassign(self.jobs, operation_id="wrong", job_id="job-a", role="design-review",
                               worker_id="claude-r", expected_worker_id="codex-1", actor=actor)
        self.assertEqual(scheduler.slot_assignment(self.jobs, "job-a", "review@codex")["worker_id"], "codex-1")
        reviewed, said = self.dispatch("design-review")
        self.assertEqual((reviewed["worker_id"], said["tier"], said["model"]), ("claude-r2", 2, "claude-fable-5-2@high"))
        self.dispatch("implementation")
        reviewed, said = self.dispatch("review")
        self.assertEqual((reviewed["worker_id"], said["slot"]), ("codex-1", "review@codex"))

    def test_the_set_binds_no_future_reviewer_its_own_stage_could_not_take(self):
        """Review r1 8: a reviewer of another profile (ineligible for the review stage) or one closed to new
        assignments is never bound by the first dispatch, though it sorts first."""
        for case, workers, patch in (
                ("profile", [CLAUDE, dict(pool_worker("codex-0", "review", "codex"), profile_digest="sha256:" + "9" * 64),
                             CODEX], None),
                ("closed", [CLAUDE, pool_worker("codex-0", "review", "codex"), CODEX],
                 lambda store, worker_id: worker_id != "codex-0")):
            with self.subTest(case=case):
                self.setUp()
                self.submit([record("implementation", "produce"), record("review", "review", ["implementation"])])
                self.activate(workers)
                with mock.patch("baton_v12.job_manager.admission_drain.allows_first_assignment",
                                patch or (lambda store, worker_id: True)):
                    self.dispatch("implementation")
                    self.assertEqual(role_assignment(self.jobs, "job-a", "review")["worker_id"], "codex-1")
                    reviewed, _ = self.dispatch("review")
                self.assertEqual(reviewed["worker_id"], "codex-1")

    def test_a_slot_binds_a_worker_every_one_of_its_stages_can_take(self):
        """Review r2 8: Design accepts two profiles and Implementation only one; the producer slot is bound to the
        worker that serves both, though the other sorts first."""
        other = "sha256:" + "8" * 64
        both = [{"profile_name": "reference", "profile_digest": PROFILE}, {"profile_name": "reference", "profile_digest": other}]
        self.submit([record("design", "produce"), record("implementation", "produce", ["design"]),
                     record("review", "review", ["implementation"])],
                    design={"eligible_profiles": both},
                    implementation={"eligible_profiles": [{"profile_name": "reference", "profile_digest": other}]})
        self.activate([dict(pool_worker("claude-a", "implementation", "claude")),
                       dict(pool_worker("claude-b", "implementation", "claude"), profile_digest=other), CODEX])
        designed, _ = self.dispatch("design")
        built, said = self.dispatch("implementation")
        self.assertEqual((designed["worker_id"], built["worker_id"], said["reason"]), ("claude-b", "claude-b", "start"))

    def test_the_delivery_review_stays_off_every_provider_that_already_produced(self):
        """Review r1 9: after the producer moves from Claude to Gemini, a Claude reviewer is still a producer's."""
        both = dict(MAP, gemini={"1": GEMINI})
        gemini, claude_review = pool_worker("gemini-1", "implementation", "gemini"), pool_worker("claude-r", "review", "claude")
        pair = [record("implementation", "produce"), record("review", "review", ["implementation"])]
        # Required diversity: the delivery review runs on Gemini (084L3: the Claude worker may produce instead).
        self.assertEqual({one["review"]["worker_id"] for one in cost_tier.binding_sets(
            pair, [gemini, claude_review], both, START, produced={"claude"}, diverse=True)}, {"gemini-1"})
        # Owner Round 13: preferred diversity keeps the Claude reviewer, after any other-vendor one.
        self.assertTrue(cost_tier.binding_sets(pair, [gemini, claude_review], both, START, produced={"claude"}))
        self.assertTrue(cost_tier.binding_sets(pair, [gemini, claude_review], both, START))
        self.submit(pair)
        self.activate([CLAUDE, gemini, CODEX, claude_review], tier_map=both)
        self.dispatch("implementation")
        self.assertEqual(cost_tier._produced(self.jobs, "job-a"), {"claude"})

    def test_a_producer_reserved_without_a_selection_still_counts_by_its_generations_provider(self):
        """Review r2 9: an attempt reserved before the map was activated journalled no selection."""
        self.submit([record("implementation", "produce"), record("review", "review", ["implementation"])])
        self.activate([CLAUDE, CODEX], tier_map=None)
        built, said = self.dispatch("implementation")
        self.assertIsNone(said)
        self.activate([CLAUDE, CODEX])
        self.assertEqual(cost_tier._produced(self.jobs, "job-a"), {"claude"})

    def test_without_a_tier_map_the_owners_tier_dispatches_nothing(self):
        """Review r2 10: an owner `--tier` is a selection only a map applies."""
        self.submit([record("implementation", "produce"), record("review", "review", ["implementation"])])
        self.activate([CLAUDE, CODEX], tier_map=None)
        cost_tier.record_owner_tier(self.jobs, work_id=WORK_A, tier=2, request_id="request-1", origin="job create")
        stage = planned(self.jobs, self.attempting(self.jobs, "job-a/implementation"))
        decision = admission_impossible(self.jobs, stage)
        self.assertIn("the owner's tier 2 (named with job create --tier), and the active pool generation froze no tier map",
                      decision["cause"])
        self.assertIn(scheduler.SET_TIER_FIX, decision["fixes"])

    def test_an_addressed_answer_review_keeps_the_stages_provider_and_map(self):
        """Review r2 C-b and its concern: an answer addressed to a worker of another provider than the stage names is
        an admission DECISION, not a reservation that refuses every time."""
        both = dict(MAP, gemini={"1": GEMINI})
        self.submit([record("implementation", "produce"), record("review", "review", ["implementation"], provider="codex")])
        self.activate([CLAUDE, CODEX, pool_worker("gemini-r", "review", "gemini")], tier_map=both)
        self.dispatch("implementation")
        stage = planned(self.jobs, self.attempting(self.jobs, "job-a/review"))
        with mock.patch("baton_v12.job_manager.native_handoffs.pending_answer_destination",
                        lambda store, stage: "baton.gemini-r" if stage["kind"] == "review" else None):
            decision = admission_impossible(self.jobs, stage)
            with self.assertRaisesRegex(ContractRefusal, "names provider codex"):
                reserve(self.jobs, stage)
        self.assertEqual((decision["state"], decision["filter"]), ("DECISION", "cost-tier"))
        self.assertIn("its addressed worker runs gemini, and stage review names provider codex", decision["cause"])

    def test_a_running_run_keeps_its_recorded_default_when_a_generation_moves_the_start_tier(self):
        """Review r1 C-c: the Run's default is the start tier its first reservation recorded."""
        self.submit([record("implementation", "produce"), record("review", "review", ["implementation"])])
        self.activate([CLAUDE, CODEX])
        self.dispatch("implementation")
        self.activate([CLAUDE, CODEX], start_tier=2)
        reviewed, said = self.dispatch("review")
        self.assertEqual((reviewed["worker_id"], said["tier"], said["run_tier"]), ("codex-1", 1, 1))

    def test_an_addressed_answer_review_runs_the_maps_selection(self):
        """Review r1 C-b: an answer review binds nothing but runs the map's model, not the worker's own."""
        self.submit([record("implementation", "produce"), record("review", "review", ["implementation"])])
        self.activate([CLAUDE, CODEX])
        self.dispatch("implementation")
        with mock.patch("baton_v12.job_manager.native_handoffs.pending_answer_destination",
                        lambda store, stage: "baton.codex-1" if stage["kind"] == "review" else None):
            reviewed, said = self.dispatch("review")
        self.assertEqual((reviewed["worker_id"], said["model"], said["selection"]["provider"]),
                         ("codex-1", "gpt-6.3-astra@high", "codex"))

    def test_a_model_change_within_a_stage_starts_fresh_and_the_identity_is_the_maps(self):
        """Review r1 C-d and the status concern: an attempt whose model differs from the stage's previous one may not
        resume it; an allocation's identity names the model it ran."""
        self.submit(DRIFT)
        self.activate([CLAUDE, CODEX])
        research, _ = self.dispatch("research")
        designed, _ = self.dispatch("design")
        built, _ = self.dispatch("implementation")
        self.assertIsNone(cost_tier.model_change(self.jobs, designed["assignment_id"], [research["assignment_id"]]))
        self.assertIn("claude claude-fable-5-2@high -> claude claude-sonnet-5-5@medium",
                      cost_tier.model_change(self.jobs, built["assignment_id"], [designed["assignment_id"]]))
        self.assertEqual(scheduler.worker_identity_of(self.jobs, research)["model"], "claude-fable-5-2@high")
        self.assertEqual(scheduler.worker_identity_of(self.jobs, built)["model"], "claude-sonnet-5-5@medium")

    def test_the_frozen_tier_map_is_validated_with_its_tiers(self):
        frozen = model_catalog.frozen(model_catalog.load(), None, MAP)
        self.assertEqual(frozen["tiers"], [1, 2])
        with self.assertRaisesRegex(ContractRefusal, "the tiers its tier map serves"):
            scheduler._frozen_catalog(dict(frozen, tiers=[1]))
        with self.assertRaisesRegex(ContractRefusal, "pool set-tier"):
            scheduler._frozen_catalog(dict(frozen, tier_map={"claude": {"x": SONNET}}))


if __name__ == "__main__":
    unittest.main()


class TheManagerServesDriftsResearch(stage_cases.StageCase):
    """Review r1 4: the manager's own selector (`servable_workers`, which `_job_workers` calls with the Job's frozen
    record) serves Drift's `research` producer from the producing workers; only a `research` key with no template
    stage is the MANUAL operation."""

    def served(self, key, record=None, carried=None):
        given = self.document()
        held = next(one["deployment"] for one in given["workers"] if one["role"] == "implementation")
        binding = {"job_id": "job-a", "job_work_id": held["input_manifest"]["work_ref"]["work_id"],
                   "review_work_id": given["review_work_id"], "source_worker_id": "implementation-worker",
                   "canonical_target_id": given["canonical_target_id"], "line_declared_base": given["line_declared_base"]}
        stage = {"stage_id": "job-a/" + key, "job_id": "job-a", "kind": key,
                 "work_id": held["input_manifest"]["work_ref"]["work_id"], "profile_name": held["profile_name"],
                 "profile_digest": held["profile_digest"], **({"stage": carried} if carried else {})}
        job_row = {"input_digest": stage_execution.job_input_identity(held["input_manifest"], what="a configured worker's input"),
                   "policy_digest": held["policy_digest"]}
        return [one["worker_id"] for one in stage_execution.servable_workers(given, binding, stage, job_row, record=record)]

    def test_drifts_research_and_design_producers_are_served_by_the_producing_worker(self):
        self.assertEqual(self.served("research", DRIFT[0]), ["implementation-worker"])
        self.assertEqual(self.served("design", DRIFT[1]), ["implementation-worker"])
        self.assertEqual(self.served("review", DRIFT[3]), ["review-worker"])
        # Review r2 4: creation's check asks with the record its submitted stage carries, and gets the same answer.
        self.assertEqual(self.served("research", carried=DRIFT[0]), ["implementation-worker"])

    def test_a_research_key_without_a_template_stage_is_the_manual_operation(self):
        self.assertTrue(scheduler.stage_roles.is_research_operation("research"))
        self.assertFalse(scheduler.stage_roles.is_research_operation("research", DRIFT[0]))
        with self.assertRaises(ContractRefusal):
            self.served("research")
        import inspect
        self.assertIn("record=record", inspect.getsource(stage_execution._job_workers))
