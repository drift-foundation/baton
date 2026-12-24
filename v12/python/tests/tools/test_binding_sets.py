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

import shlex
import unittest
from unittest import mock

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import POOL_SCHEMA, activate_pool, cost_tier, model_catalog, reserve, scheduler
from baton_v12.job_manager.scheduler import admission_impossible, release, role_assignment

from tests.job_manager.fixtures import PROFILE, UUID, WORK_A, WORK_B, WORK_C, JobManagerCase, admitted_submit, job, planned, submission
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

    def submit(self, records, runs=(("job-a", WORK_A),), **extra):
        """EXTRA: per stage key, more members of its submitted stage (e.g. `eligible_profiles`). RUNS: each Run's
        id and Work, every one with these stages."""
        admitted_submit(self.jobs, submission(jobs=[job(job_id, stages=[
            {"kind": one["key"], "work_id": work_id, "profile_name": "reference", "profile_digest": PROFILE,
             "depends_on": [{"job_id": job_id, "kind": gate} for gate in one["depends_on"]], "stage": one,
             **extra.get(one["key"].replace("-", "_"), {})}
            for one in records]) for job_id, work_id in runs]))

    def activate(self, workers, tier_map=MAP, start_tier=1, root=None):
        """ROOT: the instance directory the generation freezes (its printed commands name it), else none."""
        frozen = model_catalog.frozen(dict(model_catalog.load(), start_tier=start_tier), root, tier_map)
        document = {"schema": POOL_SCHEMA, "variant": "primary", "separation_class": "provider-diverse",
                    "workers": [{"worker_id": one["worker_id"], "lane": one["lane"], "provider": one["provider"],
                                 "participant": one["participant"], "profile_name": "reference",
                                 "profile_digest": one.get("profile_digest", PROFILE), "eligible_kinds": [one["lane"]]}
                                for one in workers],
                    "catalog": frozen}
        activate_pool(self.jobs, document, {one["participant"]: one["canonical_principal"] for one in workers})

    def dispatch(self, key, run="job-a", hold=False):
        """Reserve the live attempt of one stage of RUN, then release it as completed (unless HOLD)."""
        stage = planned(self.jobs, self.attempting(self.jobs, run + "/" + key))
        allocation = reserve(self.jobs, stage)
        if not hold:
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


PAIR_1 = [record("implementation", "produce"), record("review", "review", ["implementation"])]
OTHER = "sha256:" + "0" * 64  # a profile no stage of these Runs froze


def set_tier_words(exits):
    """The `pool set-tier` setter exits' words after the installed executable, in order."""
    return [one["command"][1:] for one in exits if one["label"] == "set-tier" and one["command"]]


def setter(provider, tier, instance="<instance>"):
    return ["pool", "set-tier", provider, str(tier), "<model>@<level>", "--reported-identity", "<identity>",
            "--instance", instance]


class AFirstBindingSpreadsByLoad(Store):
    """Owner ruling 2026-12-24 (a team's four review workers took all 26 review attempts on one of them while three
    Jobs waited for it): among otherwise-equal binding sets, a Run's FIRST binding takes the workers busy with fewer
    other Runs (`scheduler.worker_load`: the live reservations and bindings of Runs that are not terminal), then
    worker id. Every stage stays sticky afterwards, reviews included."""

    PAIR = [record("implementation", "produce"), record("review", "review", ["implementation"])]
    RUNS = (("job-a", WORK_A), ("job-b", WORK_B), ("job-c", WORK_C))
    WORKERS = [CLAUDE, pool_worker("claude-2", "implementation", "claude"), CODEX,
               pool_worker("codex-2", "review", "codex")]

    def setUp(self):
        super().setUp()
        self.submit(self.PAIR, runs=self.RUNS)
        self.activate(self.WORKERS)

    def load(self, ids, besides=None):
        return scheduler.worker_load(self.jobs, ids, scheduler.load_settled(self.jobs, self.stage("job-c")),
                                     besides=besides)

    def stage(self, run):
        return planned(self.jobs, self.attempting(self.jobs, run + "/implementation"))

    def bound(self, run):
        return {key: role_assignment(self.jobs, run, key)["worker_id"] for key in ("implementation", "review")}

    def test_two_runs_needing_a_review_at_once_bind_different_idle_reviewers(self):
        self.dispatch("implementation", "job-a")
        self.assertEqual(self.bound("job-a"), {"implementation": "claude-1", "review": "codex-1"})
        # Run A's workers are idle but bound to a Run still admitting work: Run B's first binding takes the others.
        self.assertEqual(self.load(["claude-1", "claude-2", "codex-1", "codex-2"], besides="job-b"),
                         {"claude-1": 1, "claude-2": 0, "codex-1": 1, "codex-2": 0})
        self.dispatch("implementation", "job-b")
        self.assertEqual(self.bound("job-b"), {"implementation": "claude-2", "review": "codex-2"})
        # Both reviews are needed at once, and both run at once: neither Run waits for the other's reviewer.
        first, _ = self.dispatch("review", "job-a", hold=True)
        second, _ = self.dispatch("review", "job-b", hold=True)
        self.assertEqual((first["worker_id"], second["worker_id"]), ("codex-1", "codex-2"))
        # A Run's own binding is not load against itself; a live reservation is, whoever binds it.
        self.assertEqual(self.load(["codex-1"], besides="job-a"), {"codex-1": 0})
        self.assertEqual(self.load(["codex-1"], besides="job-c"), {"codex-1": 1})

    def test_a_bound_stage_still_waits_for_its_own_worker(self):
        self.dispatch("implementation", "job-a")
        self.dispatch("implementation", "job-b")
        # Equal load again (one Run each): worker id decides Run C's first binding.
        self.dispatch("implementation", "job-c")
        self.assertEqual(self.bound("job-c"), {"implementation": "claude-1", "review": "codex-1"})
        held, _ = self.dispatch("review", "job-a", hold=True)
        self.assertEqual(held["worker_id"], "codex-1")
        # codex-2 is idle, yet Run C's review is bound to codex-1: it waits, never taking a fresh context elsewhere.
        stage = planned(self.jobs, self.attempting(self.jobs, "job-c/review"))
        with self.assertRaisesRegex(ContractRefusal, "bound worker unavailable"):
            reserve(self.jobs, stage)
        self.assertIsNone(scheduler.allocation_of(self.jobs, stage["attempt_id"]))
        release(self.jobs, held["assignment_id"], "completed")
        self.assertEqual(reserve(self.jobs, stage)["worker_id"], "codex-1")

    def test_a_terminal_run_loads_no_worker(self):
        """Review r1: a Run `admission_drain.run_states` calls terminal (integrated, closed, cancelled...) binds no
        load, whatever its deadline; the reservation reads that set before its transaction (`load_settled`)."""
        self.dispatch("implementation", "job-a")
        with mock.patch("baton_v12.job_manager.admission_drain.terminal_runs", lambda store, job_ids, *a: {"job-a"}):
            self.assertEqual(self.load(["claude-1", "codex-1"]), {"claude-1": 0, "codex-1": 0})
            self.dispatch("implementation", "job-b")
        self.assertEqual(self.bound("job-b"), {"implementation": "claude-1", "review": "codex-1"})
        # A Run whose every slot is bound binds nothing afresh: no load is read for it.
        self.assertIsNone(scheduler.load_settled(self.jobs, self.stage("job-b")))


class AnUnmappedSelectionIsRefusedAtReservation(Store):
    """Owner ruling 2026-12-24: a stage whose worker's provider has no tier map entry at its tier is refused before any
    reservation with one structured refusal: the stack's stop, that provider's own `pool set-tier PROVIDER TIER
    <model>@<level> --reported-identity <id>` (the stack stopped), then the start."""

    def test_a_template_stage_at_an_unmapped_tier_names_each_providers_setter(self):
        self.submit([record("implementation", "produce"), record("review", "review", ["implementation"], tier=3)])
        self.activate([CLAUDE, CODEX], root="/inst")
        stage = planned(self.jobs, self.attempting(self.jobs, "job-a/implementation"))
        decision = admission_impossible(self.jobs, stage)
        self.assertEqual((decision["state"], decision["filter"]), ("DECISION", "cost-tier"))
        # Review r2: the ONE smallest sufficient mapping -- Claude at tier 3 alone admits the Run (Claude reviews,
        # Codex produces at tier 1), so Codex's tier 3 is not asked for too.
        self.assertEqual(set_tier_words(decision["exits"]), [setter("claude", 3, "/inst/instance.json")])
        self.assertEqual([one.get("fill") for one in decision["exits"] if one["label"] == "set-tier"],
                         [["<model>@<level>", "<identity>"]])
        # `pool set-tier` changes the map only with the stack stopped: the stop first, the start last.
        self.assertEqual([one["label"] for one in decision["exits"]], ["stop", "set-tier", "add-worker", "start"])
        self.assertEqual(decision["advice"], cost_tier.UNTIERED_SET_ADVICE)
        with self.assertRaises(ContractRefusal) as caught:
            reserve(self.jobs, stage)
        from baton_v12 import exits
        self.assertEqual(set_tier_words(exits.carried(caught.exception)), set_tier_words(decision["exits"]))
        self.assertIsNone(scheduler.allocation_of(self.jobs, stage["attempt_id"]))

    def test_an_addressed_answer_review_on_an_unmapped_provider_names_its_setter(self):
        """Review r1 EDGE: an answer addressed to a worker whose provider has no entry at the stage's tier is the same
        structured refusal, its exits naming that provider's setter."""
        self.submit([record("implementation", "produce"), record("review", "review", ["implementation"])])
        self.activate([CLAUDE, CODEX, pool_worker("gemini-r", "review", "gemini")], root="/inst")
        self.dispatch("implementation")
        stage = planned(self.jobs, self.attempting(self.jobs, "job-a/review"))
        with mock.patch("baton_v12.job_manager.native_handoffs.pending_answer_destination",
                        lambda store, stage: "baton.gemini-r" if stage["kind"] == "review" else None):
            decision = admission_impossible(self.jobs, stage)
            with self.assertRaises(ContractRefusal) as caught:
                reserve(self.jobs, stage)
        self.assertIn("no tier map entry serves tier 1 for it", decision["cause"])
        self.assertEqual(set_tier_words(decision["exits"]), [setter("gemini", 1, "/inst/instance.json")])
        from baton_v12 import exits
        self.assertEqual(set_tier_words(exits.carried(caught.exception)), set_tier_words(decision["exits"]))


class AFrozenProfileThePoolCannotRun(Store):
    """09L (Drift 00D): a Run whose frozen profiles hold it off every binding set. When a worker
    carrying a frozen profile COULD run the stage (its provider lacks only the tier map entry), the decision keeps
    `pool set-tier` / `pool add-worker`; when NO pool change can admit it (`cost_tier.frozen_never`), it offers neither
    and carries, as argv exits, the draft candidate, this Run's cancellation and -- when a fresh binding runs it --
    `job replace-run`."""

    INSTANCE = "/i/instance.json"

    def installed(self):
        from baton_v12.job_manager import worker_lock
        return mock.patch.object(worker_lock, "selector_of", lambda store: self.INSTANCE)

    def parse(self, exits):
        """Every exit is an argv the installed parser takes once its `fill` words are filled."""
        from baton_v12 import command_line
        from tests.tools import test_cli_help as cli
        filled = {"<text>": "why", "<file>": "/tmp/c.diff", "<new-uuid>": "00000000-0000-4000-8000-000000000001"}
        for one in exits:
            self.assertEqual(one["command"][0], command_line.COMMAND, one)
            self.assertEqual(sorted(one.get("fill", [])), sorted(w for w in one["command"] if command_line.placeholder(w)))
            words = [filled.get(word, word) for word in one["command"][1:]]
            self.assertEqual(cli.invocation_problems(words, cli.installed_leaves()), [], one)

    def shown(self, acts=None):
        """What the owner SEES: the decision's status facts and its verbatim actions (`tools.job_observation`), over
        ACTS' observations (default: nothing observed)."""
        from baton_v12.job_manager import Unobserved, status
        from tests.job_manager.fixtures import NOW
        from tools import job_observation
        document = status(self.jobs, acts or Unobserved(), observed_at=NOW)
        row = next(one for one in document["jobs"] if one["job_id"] == "job-a")
        view = job_observation.job_view(document, row)
        facts = [fact for phase in view["phases"] for fact in phase["facts"]]
        return facts, job_observation.decision_actions(row, view["phases"])

    def through(self, stage, *, diverse=None, acts=None):
        """COPILOT RULE (round 3): THE SAME STRUCTURED EXITS at every point -- the refusal admission really raises
        (`reserve`), the manager's one report of a refusal (`manager._reason`), the status document's decision
        (`job status`'s snapshot) and the rendered text (`job_observation`: each exit its own action and fact, a
        template under its template label). Answers the exits."""
        import shlex
        from baton_v12 import command_line, exits as carried
        from baton_v12.job_manager import manager
        from tools import job_observation
        patch = (mock.patch.object(scheduler, "run_diversity", lambda store, job_id: diverse) if diverse
                 else mock.patch.object(scheduler, "run_diversity", scheduler.run_diversity))
        with patch, self.installed():
            with self.assertRaises(ContractRefusal) as caught:
                reserve(self.jobs, stage)
            facts, actions = self.shown(acts)
            from baton_v12.job_manager import Unobserved, status
            from tests.job_manager.fixtures import NOW
            document = status(self.jobs, acts or Unobserved(), observed_at=NOW)
        raised = carried.carried(caught.exception)
        self.assertTrue(raised)
        self.assertEqual(manager._reason(caught.exception)["exits"], raised)
        held = next(one for job in document["jobs"] if job["job_id"] == "job-a" for one in job["stages"]
                    if one.get("admission_impossible"))["admission_impossible"]
        self.assertEqual(held["exits"], raised)
        for one in raised:
            if one["command"] is None:
                continue
            self.assertEqual(one.get("fill", []), command_line.fill_of(one["command"]))
            line = shlex.join(one["command"])
            label = command_line.template_label(one["fill"]) if one.get("fill") else job_observation.COMMAND_FACT
            self.assertIn(label + line, facts)
            self.assertIn({"command": line, "fill": one["fill"]} if one.get("fill") else {"command": line},
                          [{key: action[key] for key in ("command", "fill") if key in action} for action in actions
                           if action.get("verbatim")])
            if one.get("fill"):
                self.assertNotIn(job_observation.COMMAND_FACT + line, facts)
        return raised

    def test_drift_00d_review_admission_keeps_set_tier_when_the_frozen_reviewers_provider_lacks_only_the_tier(self):
        # The Run bound Claude to produce and Codex (the review's frozen profile) to review; then the activated map
        # lost Codex. A Claude reviewer of another profile is in the pool: the Run may not take it.
        self.submit(PAIR_1)
        self.activate([CLAUDE, CODEX])
        self.dispatch("implementation")
        self.activate([CLAUDE, CODEX, dict(pool_worker("claude-r", "review", "claude"), profile_digest=OTHER)],
                      tier_map={"claude": MAP["claude"]})
        stage = planned(self.jobs, self.attempting(self.jobs, "job-a/review"))
        decision = admission_impossible(self.jobs, stage)
        self.assertEqual((decision["state"], decision["filter"]), ("DECISION", "cost-tier"))
        self.assertIn("stage review (Review) runs at tier 1, and no tier map entry serves it for codex, the provider "
                      "of every review worker this Run may bind (codex-1)", decision["cause"])
        # A worker carrying the frozen profile CAN run it once Codex maps the tier: the remedy stays.
        self.assertEqual(decision["fixes"], [scheduler.SET_TIER_FIX, scheduler._add_worker_fix("review"),
                                             scheduler.CANCEL_FIX])
        # Owner ruling 2026-12-24: the stack's stop first, then the setter (the map changes only with it stopped).
        self.assertEqual([one["label"] for one in decision["exits"]][:3], ["stop", "set-tier", "add-worker"])
        # And it works: the map entry back, the frozen reviewer is admitted.
        self.activate([CLAUDE, CODEX], tier_map=MAP)
        reviewed, said = self.dispatch("review")
        self.assertEqual((reviewed["worker_id"], said["selection"]["provider"]), ("codex-1", "codex"))

    def test_a_tier_2_run_whose_frozen_codex_reviewer_lacks_the_tier_keeps_the_pool_remedies_end_to_end(self):
        """The possible case through every layer: the Run starts at tier 2, Codex (the review's frozen profile, as
        Claude's) maps only tier 1, and a Claude reviewer of another profile is in the pool. Mapping Codex at tier 2
        admits it, so the raised refusal carries the set-tier / add-worker exits, unchanged at every point."""
        self.submit(PAIR_1)
        self.activate([CLAUDE, CODEX, dict(pool_worker("claude-r", "review", "claude"), profile_digest=OTHER)],
                      start_tier=2, root="/i")
        stage = planned(self.jobs, self.attempting(self.jobs, "job-a/implementation"))
        decision = admission_impossible(self.jobs, stage)
        self.assertEqual(decision["fixes"], [scheduler.SET_TIER_FIX, scheduler._add_worker_fix("implementation"),
                                             scheduler.CANCEL_FIX])
        raised = self.through(stage)
        self.assertEqual([one["label"] for one in raised], ["stop", "set-tier", "add-worker", "start"])
        self.assertEqual(raised[1]["command"][1:5], ["pool", "set-tier", "codex", "2"])
        self.assertEqual(raised[1]["command"][-2:], ["--instance", self.INSTANCE])
        self.activate([CLAUDE, CODEX], tier_map=dict(MAP, codex={"1": ASTRA, "2": ASTRA}), start_tier=2)
        built, said = self.dispatch("implementation")
        self.assertEqual(role_assignment(self.jobs, "job-a", "review")["worker_id"], "codex-1")

    def test_the_two_worker_00d_pool_names_the_missing_codex_tier_not_independence(self):
        """Review r1: the pool-wide diagnosis (one Claude worker cannot both produce and review) never masks the
        Run's own cause: its bound Codex reviewer has no tier 2 entry."""
        self.submit(PAIR_1)
        self.activate([CLAUDE, CODEX])
        self.dispatch("implementation")
        self.activate([CLAUDE, CODEX], tier_map={"claude": MAP["claude"]})
        decision = admission_impossible(self.jobs, planned(self.jobs, self.attempting(self.jobs, "job-a/review")))
        self.assertIn("no tier map entry serves it for codex", decision["cause"])
        self.assertNotIn("a review's worker must not be a producer's", decision["cause"])

    def test_no_pool_change_admits_it_so_no_set_tier_or_add_worker_is_offered(self):
        # Required diversity; every worker carrying the review's frozen profile runs Claude, as the producer does.
        # The pool's Codex reviewer carries another profile: neither a tier map entry nor another worker helps.
        self.submit(PAIR_1)
        self.activate([CLAUDE, pool_worker("claude-2", "review", "claude"),
                       dict(pool_worker("codex-r", "review", "codex"), profile_digest=OTHER)])
        stage = planned(self.jobs, self.attempting(self.jobs, "job-a/implementation"))
        with mock.patch.object(scheduler, "run_diversity", lambda store, job_id: "required"), self.installed():
            decision = admission_impossible(self.jobs, stage)
        self.assertEqual((decision["state"], decision["filter"], decision["fixes"]), ("DECISION", "cost-tier", []))
        self.assertIn("frozen profiles", decision["cause"])
        self.assertIn("must run on a provider other than every producer's (required provider diversity)", decision["cause"])
        self.assertIn("job replace-run keeps these frozen profiles and would hold the same way", decision["advice"])
        # Nothing produced yet, so no candidate to export; a successor keeps the same profiles, so no replace-run:
        # the cancellation pinned to this Run, a template naming its <text>.
        raised = self.through(stage, diverse="required")
        self.assertEqual([(one["label"], one["command"][1:], one["fill"]) for one in raised],
                         [("cancel", ["job", "cancel", WORK_A, "--run", "job-a", "--instance", self.INSTANCE, "--reason",
                                      "<text>"], ["<text>"])])
        self.assertEqual(raised, decision["exits"])
        self.parse(raised)
        self.assertIsNone(scheduler.allocation_of(self.jobs, stage["attempt_id"]))
        for line in [shlex.join(one["command"]) for one in raised]:
            self.assertIn(line, decision["message"].replace("`", ""))

    def test_at_review_admission_all_three_exits_reach_the_owner_end_to_end(self):
        """Review r3 item 10 (owner round 4): the impossible case with ALL THREE exits, real. Two Claude workers bind
        and production completes; Codex joins as an eligible PRODUCER (its profile is one only implementation froze);
        the Run requires provider diversity. The review's only frozen-profile workers run Claude, as the bound producer
        does: no pool change admits it, a candidate exists, and a successor -- Codex producing, Claude reviewing --
        binds afresh at tier 1. Draft, Run-pinned cancel and replace travel identically through the raised refusal,
        the manager report, the status document and the rendering."""
        both = [{"profile_name": "reference", "profile_digest": PROFILE},
                {"profile_name": "reference", "profile_digest": OTHER}]
        self.submit(PAIR_1, implementation={"eligible_profiles": both})
        claude_2 = pool_worker("claude-2", "review", "claude")
        self.activate([CLAUDE, claude_2], root="/i")
        self.dispatch("implementation")
        self.activate([CLAUDE, claude_2, dict(pool_worker("codex-i", "implementation", "codex"), profile_digest=OTHER)],
                      root="/i")
        from tests.job_manager.fixtures import FakeOperations
        acts = FakeOperations()
        acts.frozen("job-a/implementation", "completed")
        stage = planned(self.jobs, self.attempting(self.jobs, "job-a/review"))
        raised = self.through(stage, diverse="required", acts=acts)
        self.assertEqual([(one["label"], one["command"][1:], one["fill"]) for one in raised], [
            ("draft", ["job", "candidate", WORK_A, "--instance", self.INSTANCE, "--diff", "<file>", "--draft"],
             ["<file>"]),
            ("cancel", ["job", "cancel", WORK_A, "--run", "job-a", "--instance", self.INSTANCE, "--reason", "<text>"],
             ["<text>"]),
            ("replace", ["job", "replace-run", WORK_A, "--instance", self.INSTANCE, "--expect-run", "job-a",
                         "--request-id", "<new-uuid>", "--reason", "<text>", "--tier", "1"], ["<new-uuid>", "<text>"])])
        with mock.patch.object(scheduler, "run_diversity", lambda store, job_id: "required"), self.installed():
            decision = admission_impossible(self.jobs, stage)
        self.assertEqual((decision["filter"], decision["fixes"], decision["exits"]), ("cost-tier", [], raised))
        self.assertTrue(decision["advice"].startswith("export the candidate as a draft for owner review and a host fix"))
        self.parse(raised)

    def test_frozen_never_answers_only_when_no_tier_entry_and_no_added_worker_helps(self):
        claude_2 = pool_worker("claude-2", "review", "claude")
        workers = [CLAUDE, CODEX, claude_2]
        only_claude = {"implementation": {"claude-1"}, "review": {"claude-2"}}
        # A missing tier entry or a shared principal: a pool change helps.
        self.assertFalse(cost_tier.frozen_never(PAIR, workers, MAP, START, candidates={"review": {"codex-1"}}))
        self.assertFalse(cost_tier.frozen_never(PAIR_1, [CLAUDE, dict(claude_2, canonical_principal="principal:claude-1")],
                                                MAP, START, candidates=only_claude))
        # Required diversity with only Claude carrying either frozen profile: none does.
        self.assertTrue(cost_tier.frozen_never(PAIR_1, workers, MAP, START, candidates=only_claude, diverse=True))
        # A slot whose frozen profiles no pool worker with a provider carries is not judged (adding one may help).
        self.assertFalse(cost_tier.frozen_never(PAIR_1, workers, MAP, START, candidates={"review": set()}, diverse=True))
        # A bound producer of the reviewer's only provider: no pool change; a successor binds afresh.
        held = {"implementation": {"claude-1", "codex-i"}, "review": {"claude-2"}}
        pooled = workers + [pool_worker("codex-i", "implementation", "codex")]
        self.assertTrue(cost_tier.frozen_never(PAIR_1, pooled, MAP, START, candidates={"review": {"claude-2"}},
                                               fixed={"implementation": "claude-1"}, diverse=True))
        self.assertEqual(cost_tier.replace_tiers(PAIR_1, pooled, MAP, candidates=held, diverse=True), [1])
        with self.installed():
            exits = cost_tier.never_exits(self.jobs, {"work_id": WORK_A, "job_id": "job-a"},
                                          {"candidate": True, "replace": [1]})
        self.assertEqual([one["label"] for one in exits], ["draft", "cancel", "replace"])
        self.assertEqual(exits[2]["command"][-2:], ["--tier", "1"])
        self.assertEqual([one["fill"] for one in exits], [["<file>"], ["<text>"], ["<new-uuid>", "<text>"]])
        self.parse(exits)
        # The draft is the review-admission exit (end to end in
        # `test_at_review_admission_all_three_exits_reach_the_owner_end_to_end`). Rendered as a template:
        from tools import job_observation
        from baton_v12 import command_line
        self.assertEqual(job_observation.exit_facts(job_observation.shown_exits(exits))[1],
                         command_line.template_label(["<file>"]) + shlex.join(exits[0]["command"]))
        self.assertEqual(exits[0]["command"][1:], ["job", "candidate", WORK_A, "--instance", self.INSTANCE, "--diff",
                                                   "<file>", "--draft"])
        # No instance names the store: one exit saying why, no command.
        self.assertEqual([one["command"] for one in cost_tier.never_exits(
            self.jobs, {"work_id": WORK_A, "job_id": "job-a"}, {"candidate": False, "replace": []})], [None])

    def test_a_frozen_profile_no_present_worker_carries_is_not_judged_never(self):
        """Review r1 EDGE: the review froze two profiles; the one Codex carried left with Codex. Re-adding it
        admits the Run, so the remedy to add a worker stays."""
        self.submit(PAIR_1, review={"eligible_profiles": [{"profile_name": "reference", "profile_digest": PROFILE},
                                                          {"profile_name": "reference", "profile_digest": OTHER}]})
        self.activate([CLAUDE, pool_worker("claude-2", "review", "claude"),
                       dict(pool_worker("codex-r", "review", "codex"), profile_digest=OTHER)])
        self.activate([CLAUDE, pool_worker("claude-2", "review", "claude")])
        with mock.patch.object(scheduler, "run_diversity", lambda store, job_id: "required"):
            decision = admission_impossible(self.jobs, planned(self.jobs, self.attempting(self.jobs, "job-a/implementation")))
        self.assertEqual(decision["filter"], "cost-tier")
        self.assertIn(scheduler.SET_TIER_FIX, decision["fixes"])
        self.assertTrue([fix for fix in decision["fixes"] if fix.startswith("pool add-worker ")])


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
