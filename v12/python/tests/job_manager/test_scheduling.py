"""W71877 -- durable pooled implementation and review scheduling."""

import json
import threading
import unittest
from types import SimpleNamespace

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import (POOL_SCHEMA, JobStore, PooledManagerOperations,
                                   activate_pool, allocation_of,
                                   allocation_rows, check_binding, job_of,
                                   pool_workers, reserve, status, submit, sweep)
from baton_v12.job_manager import episodes, scheduler
from baton_v12.job_manager.store import job_signature
from baton_v12.worker_manager import AuthorityPort, accept_offer

from .fixtures import (NOW, PROFILE, UUID, FakeSession, JobManagerCase,
                       _unobserved, fake_claim_signature, job, stage,
                       submission)

from tests.job_manager.fixtures import admitted_submit as submit


def worker(worker_id, lane, participant, kinds):
    return {"worker_id": worker_id, "lane": lane,
            "participant": participant, "profile_name": "reference",
            "profile_digest": PROFILE, "eligible_kinds": kinds}


def pool(variant="primary", workers=None):
    return {"schema": POOL_SCHEMA, "variant": variant,
            "separation_class": "provider-diverse",
            "workers": workers if workers is not None else [
                worker("impl-a", "implementation", "baton.impl-a",
                       ["implementation", "integration"]),
                worker("impl-b", "implementation", "baton.impl-b",
                       ["implementation"]),
                worker("review-a", "review", "baton.review-a", ["review"]),
                worker("review-b", "review", "baton.review-b", ["review"])]}


def principals(document, aliases=None):
    aliases = aliases or {}
    return {entry["participant"]: aliases.get(
        entry["participant"], "principal:" + entry["worker_id"])
        for entry in document["workers"]}


class PoolCase(JobManagerCase):

    def setUp(self):
        super().setUp()
        self.jobs = self.store()

    def activate(self, document=None, resolved=None):
        document = document or pool()
        return activate_pool(self.jobs, document,
                             resolved if resolved is not None
                             else principals(document))

    def activate_legacy(self, document, resolved):
        # Reconstruct a pre-drain generation for the existing recovery tests.
        # The current writer must refuse this omission before we seed history.
        from unittest.mock import patch
        from baton_v12.job_manager import admission_drain
        with self.assertRaisesRegex(ContractRefusal, "pool would strand worker"):
            self.activate(document, resolved)
        with patch.object(admission_drain, "validate_pool", lambda *args: None):
            return self.activate(document, resolved)

    def attempts(self, jobs):
        submit(self.jobs, submission(jobs=jobs))
        return [self.attempting(self.jobs, one["job_id"] + "/" +
                                one["stages"][0]["kind"])
                for one in jobs]


class PoolDocuments(PoolCase):

    def test_activation_persists_the_complete_normalized_generation(self):
        answer = self.activate()
        self.assertEqual(answer["generation"], 1)
        self.assertEqual(answer["variant"], "primary")
        self.assertEqual(len(pool_workers(self.jobs)), 4)
        self.assertEqual({row["canonical_principal"]
                          for row in pool_workers(self.jobs)},
                         {"principal:impl-a", "principal:impl-b",
                          "principal:review-a", "principal:review-b"})

    def test_reattachment_revalidates_principals_and_does_not_rewrite(self):
        document = pool()
        first = self.activate(document)
        self.assertEqual(self.activate(document), first)
        changed = principals(document)
        changed["baton.impl-a"] = "principal:changed"
        with self.assertRaises(ContractRefusal):
            self.activate(document, changed)
        self.assertEqual(len(pool_workers(self.jobs)), 4)

    def test_a_new_variant_is_a_new_generation(self):
        self.activate()
        second = pool("fallback")
        self.assertEqual(self.activate(second)["generation"], 2)
        self.assertEqual(len(pool_workers(self.jobs, 1)), 4)
        self.assertEqual(len(pool_workers(self.jobs, 2)), 4)

    def test_shared_image_upgrade_reserves_only_an_original_worker_and_replays_its_profile(self):
        attempt, = self.attempts([job("shared", stages=[stage("implementation", "work:shared")])])
        document = pool()
        other = worker("a-foreign", "implementation", "baton.foreign", ["implementation"])
        document["workers"].append(other)
        upgraded = "sha256:" + "6" * 64
        other["profile_digest"] = document["workers"][0]["profile_digest"] = upgraded
        document["stage_image_upgrades"] = {attempt["stage_id"]: dict(kind="implementation",
            original_name="reference", original_digest=PROFILE, worker_ids=["impl-a", "impl-b"])}
        self.activate(document)
        reservation = reserve(self.jobs, attempt)
        self.assertEqual((reservation["worker_id"], reservation["worker_profile_digest"]), ("impl-a", upgraded))
        document["workers"][0]["profile_digest"] = "sha256:" + "7" * 64
        self.activate(document)
        self.assertEqual(reserve(self.jobs, attempt), reservation)
        self.assertEqual(scheduler.effective_stage(attempt, document, reservation)["profile_digest"], upgraded)

    def _successor_of_upgraded_predecessor(self, *, admitted=True):
        # 03K: the predecessor Run's stage was upgraded to the workers' new image;
        # its replacement carries the predecessor's frozen (original) profile.
        attempt, = self.attempts([job("succ", stages=[stage("implementation", "work:succ")])])
        document = pool()
        upgraded = "sha256:" + "6" * 64
        for one in document["workers"]:
            one["profile_digest"] = upgraded
        document["stage_image_upgrades"] = {"pred/implementation": dict(kind="implementation",
            original_name="reference", original_digest=PROFILE, worker_ids=["impl-a", "impl-b"])}
        self.activate(document)
        if admitted:
            binding = {"operation_id": "op-03k", "job_id": "succ", "predecessor": "pred", "work_id": "work:succ"}
            self.jobs.transact("run-replacement.admitted:op-03k", "run-replacement.admitted", job_signature("run-replacement.admitted", binding), lambda connection: binding)
        return attempt, document, upgraded

    def test_replacement_successor_inherits_its_predecessors_stage_image_upgrade(self):
        attempt, document, upgraded = self._successor_of_upgraded_predecessor()
        reservation = reserve(self.jobs, attempt)
        self.assertIn(reservation["worker_id"], ("impl-a", "impl-b"))
        self.assertEqual(reservation["worker_profile_digest"], upgraded)
        inherited = scheduler.active_pool_document(self.jobs)["stage_image_upgrades"]
        self.assertEqual(inherited["succ/implementation"], inherited["pred/implementation"])
        self.assertEqual(scheduler.effective_stage(attempt, scheduler.active_pool_document(self.jobs), reservation)["profile_digest"], upgraded)

    def test_an_unrelated_job_does_not_inherit_another_runs_stage_image_upgrade(self):
        attempt, document, upgraded = self._successor_of_upgraded_predecessor(admitted=False)
        self.assertNotIn("succ/implementation", scheduler.active_pool_document(self.jobs)["stage_image_upgrades"])
        with self.assertRaises(ContractRefusal):
            reserve(self.jobs, attempt)

    def test_upgraded_design_phase_preserves_attempts_and_limits_reassignment(self):
        from .fixtures import planned, successor
        kinds = ["design", "design-review", "implementation", "review"]
        document = pool()
        for w in document["workers"]:
            if w["lane"] == "review":
                w["eligible_kinds"].append("design-review")
        # 084L (owner Round 11): ONE SHARED PRODUCER. design and implementation share the Run's producer binding, so
        # the designer is a stage worker (no lane), which serves both.
        document["workers"].append(worker("designer", None, "baton.designer", None))
        self.activate(document)
        # 084C1: the Job's stages are design-code/2's chain, so the frozen stage lookup pairs each review with the
        # producer it depends on (a raw Job with no dependencies has no pair to reassign within).
        submit(self.jobs, submission(jobs=[job("one", stages=[
            stage(k, "work:one", depends_on=[{"job_id": "one", "kind": before} for before in kinds[:at][-1:]])
            for at, k in enumerate(kinds)])]))
        design = self.attempting(self.jobs, "one/design")
        review = self.attempting(self.jobs, "one/design-review")
        attempts = [(design, ["designer"]), (review, ["review-a", "review-b"])]
        receipts = []
        new_profile = "sha256:" + "6" * 64
        updates = {}
        for attempt, members in attempts:
            receipts.append(reserve(self.jobs, planned(self.jobs, attempt)))
            updates[attempt["stage_id"]] = dict(kind=attempt["kind"], original_name="reference",
                                                original_digest=PROFILE, worker_ids=members)
        updates["one/review"] = dict(kind="review", original_name="reference",
                                    original_digest=PROFILE, worker_ids=["review-a", "review-b"])
        # 084L: the designer holds the Run's one producer binding, so its new image covers the implementation stage too
        # (without it the activation would strand the binding, as `validate_pool` refuses).
        updates["one/implementation"] = dict(kind="implementation", original_name="reference",
                                            original_digest=PROFILE, worker_ids=["designer"])
        for w in document["workers"]:
            if w["worker_id"] in ("designer", "review-a", "review-b"):
                w["profile_digest"] = new_profile
        foreign = worker("foreign", "review", "baton.foreign", ["design-review", "review"])
        foreign["profile_digest"] = new_profile
        document["workers"].append(foreign)
        document["stage_image_upgrades"] = updates
        self.activate(document)
        for (attempt, _), receipt in zip(attempts, receipts):
            self.assertEqual(reserve(self.jobs, planned(self.jobs, attempt)), receipt)
            self.assertEqual(scheduler.effective_stage(attempt, document, receipt)["profile_digest"], PROFILE)
            scheduler.release(self.jobs, attempt["attempt_id"], "completed")
            current = successor(self.jobs, attempt)
            reservation = reserve(self.jobs, planned(self.jobs, current))
            self.assertEqual((reservation["worker_id"], reservation["worker_profile_digest"]), (receipt["worker_id"], new_profile))
            scheduler.release(self.jobs, current["attempt_id"], "completed")
        actor = dict(participant="owner", principal="owner-principal", uid=0, authority_uuid=UUID)
        request = dict(job_id="one", role="review", expected_worker_id="review-a", actor=actor)
        with self.assertRaisesRegex(ContractRefusal, "eligibility"):
            scheduler.reassign(self.jobs, operation_id="foreign", worker_id="foreign", **request)
        scheduler.reassign(self.jobs, operation_id="move", worker_id="review-b", **request)
        self.assertEqual(reserve(self.jobs, planned(self.jobs, successor(self.jobs, review)))["worker_id"], "review-b")
        # 084C1 review r1: the operand `_reassign_fix` prints for a design review (its stage key) is accepted, and
        # moves the one review binding both reviews share.
        scheduler.release(self.jobs, self.attempting(self.jobs, "one/design-review")["attempt_id"], "completed")
        scheduler.reassign(self.jobs, operation_id="back", worker_id="review-a",
                           **dict(request, role="design-review", expected_worker_id="review-b"))
        self.assertEqual(scheduler.role_assignment(self.jobs, "one", "review")["worker_id"], "review-a")

    def test_a_stage_image_upgrade_kind_that_is_no_text_is_refused(self):
        """084C1 review r1: a list or object kind is the same controlled refusal, never a TypeError."""
        for kind in (["review"], {"kind": "review"}):
            document = pool()
            document["stage_image_upgrades"] = {"one/review": dict(kind=kind, original_name="reference",
                                                                   original_digest=PROFILE, worker_id="review-a")}
            with self.assertRaisesRegex(ContractRefusal, "does not name a worker for this role"):
                scheduler.own_pool(document)

    def test_cross_lane_eligibility_is_refused(self):
        document = pool(workers=[worker("wrong", "review", "baton.wrong",
                                                 ["implementation"])])
        with self.assertRaises(ContractRefusal):
            self.activate(document)

    def test_upgrade_mapping_must_cover_future_shared_review_role(self):
        from baton_v12.job_manager import submission as submissions, profile_choices
        document = pool()
        for entry in document["workers"]:
            if entry["lane"] == "review":
                entry["eligible_kinds"].append("design-review")
        document["workers"].append(worker("designer", "implementation", "baton.designer", ["design"]))
        self.activate(document)
        submit(self.jobs, submission(jobs=[job("one", stages=[stage(kind, "work:one") for kind in ("design", "design-review", "implementation", "review")])]))
        review = self.attempting(self.jobs, "one/design-review")
        allocation = reserve(self.jobs, review)
        old_rows = pool_workers(self.jobs)
        for entry in document["workers"]:
            if entry["lane"] == "review":
                entry["profile_digest"] = "sha256:" + "6" * 64
        document["stage_image_upgrades"] = {"one/design-review": dict(kind="design-review",
            original_name="reference", original_digest=PROFILE, worker_ids=["review-a", "review-b"])}
        future = next(s for s in submissions.stages_of(self.jobs, "one") if s["kind"] == "review")
        self.assertIsNotNone(episodes.live_of(self.jobs, future["stage_id"]))
        self.assertEqual(allocation_rows(self.jobs, future["stage_id"]), [])
        proposed_worker = next(w for w in document["workers"] if w["worker_id"] == allocation["worker_id"])
        self.assertFalse(profile_choices.matches(scheduler.effective_stage(future, document), proposed_worker["profile_name"], proposed_worker["profile_digest"]))
        with self.assertRaisesRegex(ContractRefusal, "review-a bound to one/review"):
            self.activate(document)
        self.assertEqual(pool_workers(self.jobs), old_rows)
        document["stage_image_upgrades"][future["stage_id"]] = dict(kind="review",
            original_name="reference", original_digest=PROFILE, worker_ids=["review-a", "review-b"])
        self.activate(document)
        self.assertEqual(allocation_of(self.jobs, review["attempt_id"]), allocation)
        self.assertTrue(profile_choices.matches(scheduler.effective_stage(future, document), proposed_worker["profile_name"], proposed_worker["profile_digest"]))


class Eligibility(unittest.TestCase):
    """084L (owner Round 12, 2026-12-22: "workers can fulfil any role, sticky context matters only"): THE ONE WORKER
    ELIGIBILITY, `scheduler.eligible(worker, job, stage)`, decided from the whole Run -- one row per case, pool x pin x
    stage, each the exact set of workers the function admits. A configured role restricts nothing (084L3): what decides
    is review independence, a named provider, the tier map, required diversity and the Run's pins. Pure: no store, no
    fixture."""

    @staticmethod
    def worker(worker_id, role, provider=None, participant=None):
        return scheduler.worker_shape({"worker_id": worker_id, "role": role, "provider": provider,
                                       "participant": participant or "baton." + worker_id})

    POOLS = {"impl+review": [("I", "implementation"), ("R", "review")],
             "design+review": [("D", "design"), ("R", "review")],
             "role-less": [("S", None), ("R", "review")],
             "two-stage": [("S1", None), ("S2", None)],
             "mixed": [("D", "design"), ("I", "implementation"), ("S", None), ("R", "review")],
             "review-only": [("R1", "review"), ("R2", "review")],
             "lone": [("S", None)]}

    def records(self, *keys, provider=None):
        from baton_v12.job_manager import stage_roles
        return [dict(stage_roles.key_stage(key), provider=provider) if key == "design" and provider
                else dict(stage_roles.key_stage(key)) for key in keys]

    def admitted(self, pool, records, key, pin=None, providers=None, diversity=None):
        from baton_v12.job_manager import cost_tier
        workers = [self.worker(*one, (providers or {}).get(one[0])) for one in self.POOLS[pool]]
        record = next(one for one in records if one["key"] == key)
        bound = {} if pin is None else {cost_tier.slot(next(one for one in records if one["key"] == "implementation")): pin}
        job = {"stages": records, "workers": workers, "bound": bound, "diversity": diversity}
        return sorted(one["worker_id"] for one in workers if scheduler.eligible(one, job, record)[0])

    # (pool, pin of the producer binding, stage) -> admitted workers, design-code/2 (design and implementation share
    # the producer binding, design-review and review the review binding). The table: work/scratch/084L-eligibility-cases.md.
    CASES = [("impl+review", None, (("I", "R"),) * 4), ("impl+review", "I", ("I", "R", "I", "R")),
             ("impl+review", "R", ("R", "I", "R", "I")),
             ("design+review", None, (("D", "R"),) * 4), ("design+review", "D", ("D", "R", "D", "R")),
             ("design+review", "R", ("R", "D", "R", "D")),
             ("role-less", None, (("R", "S"),) * 4), ("role-less", "S", ("S", "R", "S", "R")),
             ("two-stage", None, (("S1", "S2"),) * 4), ("two-stage", "S1", ("S1", "S2", "S1", "S2")),
             ("two-stage", "S2", ("S2", "S1", "S2", "S1")),
             ("mixed", None, (("D", "I", "R", "S"),) * 4),
             ("mixed", "D", ("D", ("I", "R", "S"), "D", ("I", "R", "S"))),
             ("mixed", "I", ("I", ("D", "R", "S"), "I", ("D", "R", "S"))),
             ("mixed", "S", ("S", ("D", "I", "R"), "S", ("D", "I", "R"))),
             ("mixed", "R", ("R", ("D", "I", "S"), "R", ("D", "I", "S"))),
             ("review-only", None, (("R1", "R2"),) * 4), ("review-only", "R1", ("R1", "R2", "R1", "R2")),
             ("lone", None, ((), (), (), ())), ("lone", "S", ((), (), (), ()))]

    def test_design_code_two_cases(self):
        records = self.records("design", "design-review", "implementation", "review")
        for pool, pin, row in self.CASES:
            for key, expected in zip(("design", "design-review", "implementation", "review"), row):
                with self.subTest(pool=pool, pin=pin, stage=key):
                    self.assertEqual(self.admitted(pool, records, key, pin),
                                     [expected] if type(expected) is str else list(expected))

    def test_ordinary_template_cases(self):
        records = self.records("implementation", "review")
        for pool, pin, key, expected in [("impl+review", None, "implementation", ["I", "R"]),
                                         ("impl+review", None, "review", ["I", "R"]),
                                         ("impl+review", "R", "review", ["I"]),
                                         ("design+review", None, "implementation", ["D", "R"]),
                                         ("two-stage", None, "implementation", ["S1", "S2"]),
                                         ("two-stage", "S2", "review", ["S1"]),
                                         ("review-only", None, "implementation", ["R1", "R2"]),
                                         ("lone", None, "implementation", [])]:
            with self.subTest(pool=pool, pin=pin, stage=key):
                self.assertEqual(self.admitted(pool, records, key, pin), expected)

    def test_any_worker_serves_research_design_and_implementation(self):
        # Drift's flow: Research, Design and Implementation share one producer binding, which any worker may hold --
        # an implementation-role, a design-role or a review-role one -- while another reviews.
        records = self.records("research", "design", "implementation", "review")
        records[0] = dict(records[0], kind="produce", role="research")
        for pool, both, pin, reviewer in (("impl+review", ["I", "R"], "R", ["I"]), ("design+review", ["D", "R"], "R", ["D"])):
            for key in ("research", "design", "implementation"):
                with self.subTest(pool=pool, stage=key):
                    self.assertEqual(self.admitted(pool, records, key), both)
                    self.assertEqual(self.admitted(pool, records, key, pin), [pin])
            self.assertEqual(self.admitted(pool, records, "review", pin), reviewer)

    def test_a_worker_never_reviews_its_own_production(self):
        records = self.records("implementation", "review")
        for pin, reviewer in (("S1", ["S2"]), ("S2", ["S1"])):
            with self.subTest(pin=pin):
                self.assertEqual(self.admitted("two-stage", records, "review", pin), reviewer)
        workers = [self.worker("I", "implementation"), self.worker("R", "review", participant="baton.I")]
        job = {"stages": records, "workers": workers, "bound": {}, "diversity": None}
        self.assertFalse(scheduler.eligible(workers[1], job, records[1])[0])

    def test_a_review_worker_produces_and_an_implementation_worker_reviews(self):
        # 084L3 (review r1 item 7): the configured role restricts nothing -- routes and composition serve every lane
        # (`bootstrap.lanes_of`, `stage_execution.StageWorkerComposition`).
        records = self.records("implementation", "review")
        reviewer, implementer = self.worker("R", "review"), self.worker("I", "implementation")
        job = {"stages": records, "workers": [reviewer, implementer], "bound": {"implementation": "R"}, "diversity": None}
        self.assertEqual(scheduler.eligible(reviewer, job, records[0]), (True, None))
        self.assertEqual(scheduler.eligible(implementer, job, records[1]), (True, None))
        self.assertIn("binding holds worker 'R'", scheduler.eligible(implementer, job, records[0])[1])
        self.assertIn("no binding set runs every stage", scheduler.eligible(reviewer, job, records[1])[1])

    def test_a_design_with_its_own_binding(self):
        # The design names a provider, so it runs under its own slot (`cost_tier.slot`, `implementation@claude`).
        records = self.records("design", "design-review", "implementation", "review", provider="claude")
        claude = {"D": "claude", "S": "claude"}
        self.assertEqual(self.admitted("mixed", records, "design", providers=claude), ["D", "S"])
        self.assertEqual(self.admitted("mixed", records, "implementation", providers=claude), ["D", "I", "R", "S"])

    def test_a_worker_without_the_named_provider_is_never_admitted_for_its_slot(self):
        # Review r4 10: the named provider holds -- through `cost_tier.binding_sets` -- so no worker that runs no
        # provider, or another one, takes a Claude-specific slot.
        records = self.records("design", "design-review", "implementation", "review", provider="claude")
        self.assertEqual(self.admitted("mixed", records, "design"), [])
        self.assertEqual(self.admitted("mixed", records, "design", providers={"D": "codex", "S": "codex"}), [])
        self.assertEqual(self.admitted("mixed", records, "design", providers={"S": "claude"}), ["S"])

    def test_a_tier_map_holds_each_stage_to_its_tier(self):
        records = self.records("implementation", "review")
        workers = [self.worker("I", "implementation", "claude"), self.worker("R", "review", "codex")]
        held_map = {"claude": {"1": {"model": "m", "level": "l"}}, "codex": {"1": {"model": "n", "level": "l"}}}
        for tier, admitted in ((1, ["I", "R"]), (2, [])):
            job = {"stages": records, "workers": workers, "bound": {}, "diversity": None,
                   "tier_map": held_map, "default": {"tier": tier, "reason": "test"}}
            with self.subTest(tier=tier):
                self.assertEqual([one["worker_id"] for one in workers if scheduler.eligible(one, job, records[0])[0]],
                                 admitted)

    def test_required_diversity_picks_the_other_vendor(self):
        records = self.records("implementation", "review")
        providers = {"I": "anthropic", "J": "anthropic", "R": "openai", "Q": "anthropic"}
        pool = [("I", "implementation"), ("J", "implementation"), ("R", "review"), ("Q", "review")]
        workers = [self.worker(one, role, providers[one]) for one, role in pool]
        # Owner Round 13: the delivery review on another vendor is preferred, and required only under required diversity.
        for diversity, admitted in ((None, ["J", "R", "Q"]), ("required", ["R"])):
            job = {"stages": records, "workers": workers, "bound": {"implementation": "I"}, "diversity": diversity}
            with self.subTest(diversity=diversity):
                self.assertEqual([one["worker_id"] for one in workers if scheduler.eligible(one, job, records[1])[0]],
                                 admitted)
        same = [self.worker("I", "implementation", "anthropic"), self.worker("R", "review", "anthropic")]
        job = {"stages": records, "workers": same, "bound": {}, "diversity": "required"}
        self.assertEqual([one["worker_id"] for one in same if scheduler.eligible(one, job, records[0])[0]], [])

    def test_an_addressed_reviewer_sharing_the_producers_provider_is_served_by_the_answer_rules(self):
        # Review r4 7 (02J): reviewer A holds the technical review; a handoff addresses B, of the producer's provider.
        # A's binding stays, and B is judged by the answer rules (`cost_tier.answer_cause`), not substituted into it --
        # where the delivery review's other-provider rule would refuse it.
        records = self.records("implementation", "review")
        held_map = {"claude": {"1": {"model": "m", "level": "l"}}, "codex": {"1": {"model": "n", "level": "l"}}}
        workers = [self.worker("I", "implementation", "claude"), self.worker("A", "review", "codex"),
                   self.worker("B", "review", "claude"), self.worker("C", "review", "claude")]
        job = {"stages": records, "workers": workers, "bound": {"implementation": "I", "review": "A"},
               "diversity": None, "tier_map": held_map, "default": {"tier": 1, "reason": "test"}}
        admitted = lambda held: [one["worker_id"] for one in workers if scheduler.eligible(one, held, records[1])[0]]
        self.assertEqual(admitted(job), ["A"])
        self.assertIn("binding holds worker 'A'", scheduler.eligible(workers[2], job, records[1])[1])
        self.assertEqual(admitted(dict(job, addressed="baton.B")), ["A", "B"])
        self.assertEqual(job["bound"], {"implementation": "I", "review": "A"})
        # The answer rules still hold: a tier the provider has no entry for, and the producer itself, are refused.
        self.assertIn("no tier map entry serves tier 2", scheduler.eligible(
            workers[2], dict(job, addressed="baton.B", default={"tier": 2, "reason": "test"}), records[1])[1])
        self.assertIn("its own production", scheduler.eligible(
            dict(workers[2], participant="baton.I"), dict(job, addressed="baton.I"), records[1])[1])

    def test_each_refusal_names_its_reason(self):
        from baton_v12.job_manager import stage_roles
        records = self.records("design", "design-review", "implementation", "review")
        workers = [self.worker(*one) for one in self.POOLS["mixed"]]
        job = {"stages": records, "workers": workers, "bound": {}, "diversity": None}
        self.assertIn("is an operation, not a template stage",
                      scheduler.eligible(workers[2], job, stage_roles.key_stage("integration"))[1])
        self.assertEqual(scheduler.eligible(workers[3], job, records[0]), (True, None))
        pinned = dict(job, bound={"implementation": "I"})
        self.assertIn("binding holds worker 'I'", scheduler.eligible(workers[2], pinned, records[0])[1])
        alone = dict(job, workers=[self.worker("S", None)])
        self.assertIn("once it takes 'design', no binding set runs every stage of the Run",
                      scheduler.eligible(alone["workers"][0], alone, records[0])[1])


class StageWorkers(PoolCase):
    """084L (DESIGN SCH-1c storage, schema 20): a pool worker without a stage lane serves every template stage, each
    allocation keeping its stage's lane; so does a lane-bearing worker (084L3, owner Round 12: a configured role
    restricts nothing), its lane only a preference (`scheduler.home_lane`)."""

    def chain(self, job_id):
        from .fixtures import planned
        submit(self.jobs, submission("sub-" + job_id, jobs=[job(job_id, stages=[
            stage("implementation", "work:" + job_id),
            stage("review", "work:" + job_id, depends_on=[{"job_id": job_id, "kind": "implementation"}])])]))
        return lambda kind: planned(self.jobs, self.attempting(self.jobs, job_id + "/" + kind))

    def test_a_stage_worker_is_stored_without_a_lane_and_allocations_keep_their_stage_lane(self):
        self.activate(pool(workers=[worker("any-a", None, "baton.any-a", None),
                                    worker("any-b", None, "baton.any-b", None)]))
        self.assertEqual(self.jobs.schema_version, 20)
        self.assertEqual({(row["worker_id"], row["lane"], row["eligible_kinds"]) for row in pool_workers(self.jobs)},
                         {("any-a", None, None), ("any-b", None, None)})
        one = self.chain("one")
        produced = reserve(self.jobs, one("implementation"))
        self.assertEqual(produced["lane"], "implementation")
        scheduler.release(self.jobs, produced["assignment_id"], "completed")
        reviewed = reserve(self.jobs, one("review"))
        # Independence is the Run's: the reviewer is the other stage worker, in the review lane.
        self.assertEqual(reviewed["lane"], "review")
        self.assertNotEqual(reviewed["worker_id"], produced["worker_id"])
        scheduler.release(self.jobs, reviewed["assignment_id"], "completed")
        # The same worker later holds a producer allocation of another Run (one live allocation per worker).
        two = self.chain("two")
        later = reserve(self.jobs, two("implementation"))
        self.assertEqual(later["lane"], "implementation")
        self.assertIn(later["worker_id"], ("any-a", "any-b"))

    def test_a_stage_worker_names_neither_a_lane_nor_kinds_and_serves_no_operation(self):
        from baton_v12.job_manager import stage_roles
        for lane, kinds in (("implementation", None), (None, ["implementation"])):
            with self.assertRaisesRegex(ContractRefusal, "lane and eligible stage kinds together"):
                scheduler.own_pool(pool(workers=[worker("odd", lane, "baton.odd", kinds)]))
        older = dict(pool(workers=[worker("any", None, "baton.any", None)]), schema=scheduler.ORDINARY_POOL_SCHEMA)
        with self.assertRaisesRegex(ContractRefusal, "a stage worker is " + POOL_SCHEMA):
            scheduler.own_pool(older)
        held = scheduler.own_pool(pool(workers=[worker("any", None, "baton.any", None)]))["workers"][0]
        self.assertEqual((held["lane"], held["eligible_kinds"]), (None, None))
        for key in ("design", "implementation", "design-review", "review"):
            self.assertTrue(scheduler.worker_serves(held, stage_roles.key_stage(key)), key)
        for key in ("integration", "publication", "research"):
            self.assertFalse(scheduler.worker_serves(held, stage_roles.key_stage(key)), key)

    def test_a_worker_changing_its_role_strands_nothing_and_an_operation_only_one_does(self):
        # 084L3 (owner Round 12): a pin is stranded only when the worker no longer serves a stage it holds -- its
        # configured lane and kinds restrict nothing; a worker configured for operations only takes no template stage.
        one = self.chain("one")
        document = pool(workers=[worker("impl", "implementation", "baton.impl", ["implementation"]),
                                 worker("review-a", "review", "baton.review-a", ["review"])])
        self.activate(document)
        produced = reserve(self.jobs, one("implementation"))
        swap = lambda **facts: pool(workers=[dict(entry, **facts) if entry["worker_id"] == produced["worker_id"]
                                             else entry for entry in document["workers"]])
        self.assertEqual(self.activate(swap(lane=None, eligible_kinds=None))["generation"], 2)
        self.assertEqual(self.activate(swap(eligible_kinds=["design"]))["generation"], 3)
        self.assertEqual(self.activate(swap(lane="review", eligible_kinds=["review"]))["generation"], 4)
        with self.assertRaisesRegex(ContractRefusal, "pool would strand worker " + produced["worker_id"]):
            self.activate(swap(eligible_kinds=["integration"]))

    def test_one_producer_binding_runs_design_and_implementation_whatever_its_kinds(self):
        """084L (owner Round 12; was 084X review r1's binding conflict): a producer configured for design holds the
        Run's one producer binding through implementation -- its configured kinds restrict nothing in its lane."""
        from .fixtures import planned
        document = pool()
        document["workers"].append(worker("designer", "implementation", "baton.designer", ["design"]))
        self.activate(document)
        kinds = ["design", "implementation"]
        submit(self.jobs, submission(jobs=[job("one", stages=[
            stage(k, "work:one", depends_on=[{"job_id": "one", "kind": before} for before in kinds[:at][-1:]])
            for at, k in enumerate(kinds)])]))
        design = reserve(self.jobs, planned(self.jobs, self.attempting(self.jobs, "one/design")))
        scheduler.release(self.jobs, design["assignment_id"], "completed")
        built = reserve(self.jobs, planned(self.jobs, self.attempting(self.jobs, "one/implementation")))
        self.assertEqual(built["worker_id"], design["worker_id"])


class Capacity(PoolCase):

    def test_a_second_admission_to_one_live_worker_is_refused(self):
        self.activate(pool(workers=[worker("only-worker", "implementation", "baton.only", ["implementation"])]))
        first, second = self.attempts([
            job("first", stages=[stage("implementation", "work:first")]),
            job("second", stages=[stage("implementation", "work:second")])])
        admitted = reserve(self.jobs, first)
        with self.assertRaises(ContractRefusal) as caught:
            reserve(self.jobs, second)
        self.assertEqual(caught.exception.code, "precondition")
        rows = allocation_rows(self.jobs)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["worker_id"], "only-worker")
        self.assertEqual(rows[0]["assignment_id"], first["attempt_id"])

    def test_two_implementation_and_two_review_capacities_are_live_together(self):
        self.activate()
        jobs = [job("impl-1", stages=[stage("implementation", "work:i1")]),
                job("impl-2", stages=[stage("implementation", "work:i2")]),
                job("review-1", stages=[stage("review", "work:r1")]),
                job("review-2", stages=[stage("review", "work:r2")])]
        allocated = [reserve(self.jobs, attempt)
                     for attempt in self.attempts(jobs)]
        self.assertEqual([one["allocation_state"] for one in allocated],
                         ["reserved"] * 4)
        self.assertEqual(len({one["canonical_principal"]
                              for one in allocated}), 4)

    def test_participant_aliases_contribute_one_effective_capacity(self):
        document = pool(workers=[
            worker("impl-a", "implementation", "baton.alias-a",
                   ["implementation"]),
            worker("impl-b", "implementation", "baton.alias-b",
                   ["implementation"])])
        self.activate(document, principals(document, {
            "baton.alias-a": "principal:one",
            "baton.alias-b": "principal:one"}))
        first, second = self.attempts([
            job("one", stages=[stage("implementation", "work:one")]),
            job("two", stages=[stage("implementation", "work:two")])])
        reserve(self.jobs, first)
        with self.assertRaises(ContractRefusal) as caught:
            reserve(self.jobs, second)
        self.assertEqual(caught.exception.code, "precondition")
        self.assertEqual(len(allocation_rows(self.jobs)), 1)

    def test_capacity_miss_does_not_hide_an_unrelated_review_slot(self):
        # 084L3 (owner Round 12): the implementation workers busy, a free review worker produces (its lane is only a
        # preference); the last free worker still takes the review, and only then is capacity missed.
        self.activate()
        attempts = self.attempts([
            job("impl-1", stages=[stage("implementation", "work:i1")]),
            job("impl-2", stages=[stage("implementation", "work:i2")]),
            job("impl-3", stages=[stage("implementation", "work:i3")]),
            job("review-1", stages=[stage("review", "work:r1")]),
            job("impl-4", stages=[stage("implementation", "work:i4")])])
        self.assertEqual({reserve(self.jobs, one)["worker_id"] for one in attempts[:2]}, {"impl-a", "impl-b"})
        third = reserve(self.jobs, attempts[2])
        self.assertEqual((third["lane"], third["worker_id"][:7]), ("implementation", "review-"))
        self.assertEqual(reserve(self.jobs, attempts[3])["lane"], "review")
        with self.assertRaisesRegex(ContractRefusal, "reserved or recovery-required"):
            reserve(self.jobs, attempts[4])

    def test_one_stage_episode_wins_a_two_connection_reservation_race(self):
        self.activate()
        attempt = self.attempts([
            job("race", stages=[stage("implementation", "work:race")])])[0]
        barrier = threading.Barrier(2)
        answers = []

        def compete(incarnation):
            store = JobStore.open(self.job_path, authority_uuid=UUID,
                                  incarnation=incarnation, clock=self.clock)
            try:
                local = self.attempting(store, "race/implementation")
                barrier.wait()
                answers.append(reserve(store, local)["assignment_id"])
            finally:
                store.close()

        threads = [threading.Thread(target=compete, args=(f"jobs-{n}",))
                   for n in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(answers, [attempt["attempt_id"]] * 2)
        self.assertEqual(len(allocation_rows(self.jobs)), 1)


class SelectionAndSettlement(PoolCase):

    def test_distinct_jobs_on_one_work_have_independent_first_assignments(self):
        self.activate()
        first, second, third = self.attempts([
            job("first", stages=[stage("implementation", "work:line")]),
            job("second", stages=[stage("implementation", "work:line")]),
            job("third", stages=[stage("implementation", "work:line")])])
        original = reserve(self.jobs, first)
        scheduler.release(self.jobs, first["attempt_id"], "completed")
        occupied = reserve(self.jobs, second)
        self.assertNotEqual(occupied["worker_id"], original["worker_id"])
        selected = reserve(self.jobs, third)
        self.assertEqual(selected["selection_outcome"], "initial")
        self.assertIsNone(selected["preferred_worker_id"])
        self.assertEqual(scheduler.role_assignment(self.jobs, "first", "implementation")["worker_id"], original["worker_id"])

    def test_an_abandoned_offer_releases_only_its_allocation(self):
        self.activate()
        first, second = self.attempts([
            job("one", stages=[stage("implementation", "work:one")]),
            job("two", stages=[stage("implementation", "work:two")])])
        reserve(self.jobs, first)
        reserve(self.jobs, second)
        ended = episodes.end_episode(
            self.jobs, episodes.live_of(self.jobs, first["stage_id"]),
            "abandoned-after-restart", 1)
        self.assertEqual(ended["ended_state"], "abandoned-after-restart")
        scheduler.reconcile_allocations(self.jobs)
        self.assertEqual(allocation_of(
            self.jobs, first["attempt_id"])["allocation_state"], "released")
        self.assertEqual(allocation_of(
            self.jobs, second["attempt_id"])["allocation_state"], "reserved")

    def test_every_no_assignment_ending_releases_capacity(self):
        self.activate()
        for ordinal, ending in enumerate(sorted(scheduler.RELEASE_ENDINGS)):
            with self.subTest(ending=ending):
                job_id = f"ending-{ordinal}"
                submit(self.jobs, submission(f"sub-ending-{ordinal}", jobs=[
                    job(job_id, stages=[stage(
                        "implementation", f"work:{job_id}")])]))
                attempt = self.attempting(
                    self.jobs, f"{job_id}/implementation")
                reserve(self.jobs, attempt)
                episodes.end_episode(
                    self.jobs, episodes.live_of(
                        self.jobs, attempt["stage_id"]), ending, ordinal + 1)
                scheduler.reconcile_allocations(self.jobs)
                self.assertEqual(allocation_of(
                    self.jobs, attempt["attempt_id"])["allocation_state"],
                    "released")

    def test_uncertain_runtime_quarantines_one_allocation(self):
        self.activate()
        attempt = self.attempts([
            job("one", stages=[stage("implementation", "work:one")])])[0]
        reserve(self.jobs, attempt)
        held = {attempt["stage_id"]: {
            "attempt": attempt,
            "observed": {"runtime": {"execution_runtime": "uncertain",
                                       "cleanup": None},
                         "start_failure": None,
                         "preparation_failure": None}}}
        scheduler.reconcile_allocations(self.jobs, held)
        self.assertEqual(allocation_of(
            self.jobs, attempt["attempt_id"])["allocation_state"],
                         "recovery-required")

    def test_completed_cleanup_releases_capacity(self):
        self.activate()
        attempt = self.attempts([
            job("one", stages=[stage("implementation", "work:one")])])[0]
        reserve(self.jobs, attempt)
        held = {attempt["stage_id"]: {
            "attempt": attempt,
            "observed": {"runtime": {"execution_runtime": "destroyed",
                                       "cleanup": "retained"},
                         "start_failure": None,
                         "preparation_failure": None}}}
        scheduler.reconcile_allocations(self.jobs, held)
        self.assertEqual(allocation_of(
            self.jobs, attempt["attempt_id"])["allocation_state"], "released")

    def test_no_static_eligible_worker_is_exceptional_not_forever_deferred(self):
        # 084L3: a worker configured for an operation only takes no template stage.
        document = pool(workers=[
            worker("integrator", "implementation", "baton.integrator", ["integration"])])
        self.activate(document)
        attempt = self.attempts([
            job("one", stages=[stage("implementation", "work:one")])])[0]
        with self.assertRaises(ContractRefusal) as caught:
            reserve(self.jobs, attempt)
        self.assertTrue(caught.exception.durable)
        from baton_v12.job_manager import Unobserved
        projected = status(self.jobs, Unobserved(), observed_at=NOW)
        self.assertEqual(projected["jobs"][0]["stages"][0]["state"],
                         "exceptional")

    def test_review_excludes_the_producers_canonical_principal(self):
        document = pool(workers=[
            worker("impl", "implementation", "baton.impl",
                   ["implementation"]),
            worker("review", "review", "baton.review", ["review"])])
        self.activate(document, {"baton.impl": "principal:shared",
                                 "baton.review": "principal:shared"})
        submit(self.jobs, submission(jobs=[
            job("line", stages=[stage("implementation", "work:impl"),
                                stage("review", "work:review")])]))
        implementation = self.attempting(self.jobs, "line/implementation")
        review = self.attempting(self.jobs, "line/review")
        # 084L4 (review r4 item 2): worker-level feasibility holds without a tier map too, so a Run whose review no
        # worker independent of the producer could take is refused before it produces, not after.
        for held in (implementation, review):
            with self.assertRaises(ContractRefusal) as caught:
                reserve(self.jobs, held)
            self.assertIn("a review's worker must not be a producer's", caught.exception.message)
            self.assertIsNotNone(scheduler.admission_impossible(self.jobs, held))
        self.assertEqual(allocation_rows(self.jobs), [])

    def test_external_opinion_exclusions_compare_all_three_identities(self):
        document = pool(workers=[
            worker("review-a", "review", "baton.review-a", ["review"]),
            worker("review-b", "review", "baton.review-b", ["review"]),
            worker("review-c", "review", "baton.review-c", ["review"]),
            worker("review-d", "review", "baton.review-d", ["review"])])
        resolved = principals(document)
        self.activate(document, resolved)
        attempt = self.attempts([
            job("opinion", stages=[stage("review", "work:opinion")])])[0]
        selected = reserve(self.jobs, attempt, excluded={
            "worker_ids": {"review-a"},
            "participants": {"baton.review-b"},
            "principals": {resolved["baton.review-c"]}})
        self.assertEqual(selected["worker_id"], "review-d")

    def test_status_exposes_all_three_scheduler_identities(self):
        self.activate()
        attempt = self.attempts([
            job("one", stages=[stage("implementation", "work:one")])])[0]
        allocation = reserve(self.jobs, attempt)
        from baton_v12.job_manager import Unobserved
        found = status(self.jobs, Unobserved(), observed_at=NOW)
        stage_status = found["jobs"][0]["stages"][0]
        self.assertEqual(stage_status["attempt_id"], allocation["assignment_id"])
        self.assertEqual(stage_status["allocation"]["worker_id"],
                         allocation["worker_id"])
        self.assertEqual(stage_status["allocation"]["canonical_principal"],
                         allocation["canonical_principal"])
        self.assertEqual(stage_status["allocation"]["variant"], "primary")
        self.assertEqual(stage_status["allocation"]["separation_class"],
                         "provider-diverse")


class _ClaimingStub:

    def __init__(self, participant, principal):
        self.port = SimpleNamespace(participant=participant)
        self.principal = principal

    def claim(self, stage):
        return {"decision": {"principal": self.principal}}

    def canonical_operation(self, act, offer_id):
        return f"offer.{'issue' if act == 'admit' else 'settle'}:{offer_id}"

    def receipt_of(self, operation_id):
        return None

    def observe(self, stage):
        return _unobserved()


class ClaimBinding(PoolCase):

    def test_claim_principal_mismatch_quarantines_the_allocation(self):
        document = pool(workers=[
            worker("impl", "implementation", "baton.impl",
                   ["implementation"])])
        self.activate(document, {"baton.impl": "principal:wanted"})
        attempt = self.attempts([
            job("one", stages=[stage("implementation", "work:one")])])[0]
        reserve(self.jobs, attempt)
        pooled = PooledManagerOperations(
            self.jobs, {(1, "impl"): _ClaimingStub(
                "baton.impl", "principal:wrong")},
            resolved_principals={"baton.impl": "principal:wanted"})
        with self.assertRaises(ContractRefusal) as caught:
            pooled.claim(attempt)
        self.assertEqual(caught.exception.code, "identity-mismatch")
        self.assertEqual(allocation_of(
            self.jobs, attempt["attempt_id"])["allocation_state"],
                         "recovery-required")

    def test_claim_adopts_the_exact_reserved_principal(self):
        document = pool(workers=[
            worker("impl", "implementation", "baton.impl",
                   ["implementation"])])
        self.activate(document, {"baton.impl": "principal:wanted"})
        attempt = self.attempts([
            job("one", stages=[stage("implementation", "work:one")])])[0]
        reserve(self.jobs, attempt)
        pooled = PooledManagerOperations(
            self.jobs, {(1, "impl"): _ClaimingStub(
                "baton.impl", "principal:wanted")},
            resolved_principals={"baton.impl": "principal:wanted"})
        answer = pooled.claim(attempt)
        self.assertEqual(answer["decision"]["principal"], "principal:wanted")
        self.assertEqual(allocation_of(
            self.jobs, attempt["attempt_id"])["allocation_state"], "reserved")


class TheReviewedSchedulerGaps(PoolCase):
    """One regression per corrected W71877 review finding.

    Each drives the exact shape the reviewer's retained reproduction drove, so
    a later change that restores the behaviour fails here rather than in the
    next review.
    """

    def one_worker_pool(self, variant="primary", worker_id="impl",
                        participant="baton.impl"):
        return pool(variant, workers=[worker(
            worker_id, "implementation", participant, ["implementation"])])

    # -- [P1] restart revalidates live prior generations ---------------------

    def test_attachment_refuses_a_live_old_generation_that_now_resolves_elsewhere(
            self):
        """The gap: only the generation whose document was handed to
        `activate_pool` was revalidated.

        A live allocation from an older generation keeps that generation's
        worker attached, and nothing asked whether its participant still means
        the same principal. Here the old generation stays live while the
        deployment resolves its participant to somebody else, and attachment
        must refuse before any stage operation -- the later claim-answer
        comparison cannot protect a claim that was taken before the restart.
        """
        old = self.one_worker_pool("primary", "old", "baton.old")
        self.activate(old, {"baton.old": "principal:old"})
        attempt = self.attempts([
            job("old", stages=[stage("implementation", "work:old")])])[0]
        reserve(self.jobs, attempt)
        new = self.one_worker_pool("replacement", "new", "baton.new")
        self.activate_legacy(new, {"baton.new": "principal:new"})
        operations = {(1, "old"): _ClaimingStub("baton.old", "principal:old"),
                      (2, "new"): _ClaimingStub("baton.new", "principal:new")}
        # THE ACTIVE GENERATION IS UNCHANGED and only the live prior one moved.
        with self.assertRaises(ContractRefusal) as caught:
            PooledManagerOperations(
                self.jobs, operations,
                resolved_principals={"baton.old": "principal:moved",
                                     "baton.new": "principal:new"})
        self.assertIn("attachment refuses", caught.exception.message)
        # AND THE HONEST RESOLUTION STILL ATTACHES, so the refusal above is
        # about the mismatch rather than about prior generations at all.
        PooledManagerOperations(
            self.jobs, operations,
            resolved_principals={"baton.old": "principal:old",
                                 "baton.new": "principal:new"})

    # -- W202663 D9: the composer provides live prior pairs ------------------

    def test_a_live_prior_pair_attaches_the_same_named_worker(self):
        """D9 (claim219702), measured installed: attachment REQUIRES live
        prior generations' pairs, and `operations_from` attached only the
        active generation's -- so a deployment holding a `reserved`
        allocation from a retired generation refused at start, and the pool
        could never advance over exactly the held episodes report-and-hold
        exists to retain. The composer's map now comes from the scheduler's
        own required set: the live prior pair carries the SAME-NAMED
        worker's operations (its own launch home, role and manifest context
        read its history; workers are not interchangeable)."""
        from tools.stage_execution import _attached_workers

        self.activate(self.one_worker_pool("primary", "impl", "baton.impl"),
                      {"baton.impl": "principal:impl"})
        attempt = self.attempts([
            job("job-old", stages=[stage("implementation", "work:old")])])[0]
        reserve(self.jobs, attempt)
        self.activate(
            pool("advanced", workers=[
                worker("impl", "implementation", "baton.impl",
                       ["implementation"]),
                worker("extra", "implementation", "baton.extra",
                       ["implementation"])]),
            {"baton.impl": "principal:impl",
             "baton.extra": "principal:extra"})
        impl_operations, extra_operations = object(), object()
        attached = _attached_workers(self.jobs, 2, [
            {"worker_id": "impl", "operations": impl_operations},
            {"worker_id": "extra", "operations": extra_operations}])
        self.assertEqual(attached, {(2, "impl"): impl_operations,
                                    (2, "extra"): extra_operations,
                                    (1, "impl"): impl_operations})

    def test_a_live_prior_worker_no_longer_composed_refuses_by_name(self):
        """The fail-closed half of D9: a live allocation whose worker this
        deployment no longer composes has nobody who can truthfully answer
        for it, and attachment refuses before any stage operation rather
        than serving its history with another worker's context."""
        from tools.stage_execution import _attached_workers

        self.activate(self.one_worker_pool("primary", "impl", "baton.impl"),
                      {"baton.impl": "principal:impl"})
        attempt = self.attempts([
            job("job-old", stages=[stage("implementation", "work:old")])])[0]
        reserve(self.jobs, attempt)
        self.activate_legacy(self.one_worker_pool("advanced", "other",
                                           "baton.other"),
                      {"baton.other": "principal:other"})
        with self.assertRaises(ContractRefusal) as caught:
            _attached_workers(self.jobs, 2, [
                {"worker_id": "other", "operations": object()}])
        self.assertIn("no longer composes", caught.exception.message)

    # -- [P1] no allocation is a refusal, not the first worker ---------------

    def test_a_stage_with_no_allocation_reaches_no_worker(self):
        """The gap: `_worker` fell back to whichever worker sorted first.

        The 3 -> 4 migration creates EMPTY scheduler relations, so an already
        admitted schema-3 stage arrives with an offer and no allocation. Every
        acting operation must refuse it by name.
        """
        document = pool(workers=[
            worker("impl-a", "implementation", "baton.impl-a",
                   ["implementation"]),
            worker("impl-b", "implementation", "baton.impl-b",
                   ["implementation"])])
        resolved = principals(document)
        self.activate(document, resolved)
        attempt = self.attempts([
            job("one", stages=[stage("implementation", "work:one")])])[0]
        pooled = PooledManagerOperations(
            self.jobs,
            {(1, "impl-a"): _ClaimingStub("baton.impl-a", "principal:impl-a"),
             (1, "impl-b"): _ClaimingStub("baton.impl-b", "principal:impl-b")},
            resolved_principals=resolved)
        for act in ("launch", "dispatch", "conclude"):
            with self.subTest(act=act):
                with self.assertRaises(ContractRefusal) as caught:
                    getattr(pooled, act)(attempt, job_of(self.jobs, "one"))
                self.assertIn("no scheduler allocation",
                              caught.exception.message)
        self.assertIsNone(allocation_of(self.jobs, attempt["attempt_id"]))

    def test_an_unadmitted_stage_is_still_observable(self):
        """The other half, and the reason `_worker` and `_reader` differ.

        One tick observes every live stage, including one that has not been
        admitted yet -- which is how the manager learns it owes an `admit`. A
        stage with no offer has no runtime for any worker to hold, so that read
        must not refuse.
        """
        document = self.one_worker_pool()
        self.activate(document, principals(document))
        attempt = self.attempts([
            job("one", stages=[stage("implementation", "work:one")])])[0]
        pooled = PooledManagerOperations(
            self.jobs, {(1, "impl"): _ClaimingStub("baton.impl",
                                                   "principal:impl")},
            resolved_principals=principals(document))
        self.assertIsNotNone(pooled.observe(attempt))

    # -- [P1] a durable admission refusal does not release blindly ----------

    def test_a_durable_refusal_after_the_offer_exists_retains_capacity(self):
        """The gap: ANY durable refusal released the allocation.

        `ManagerOperations.admit` commits `issue_offer` before it invokes the
        injected bearer delivery, so a durable delivery refusal arrives with
        the canonical offer already there. Releasing then lets unrelated work
        reserve the same logical worker and principal while that offer may
        still be accepted, which is exactly what the settlement table forbids
        without evidence that no assignment exists.
        """
        from baton_v12.job_manager import ManagerOperations

        document = self.one_worker_pool()
        resolved = principals(document)
        self.activate(document, resolved)
        submit(self.jobs, submission(jobs=[
            job("one", stages=[stage("implementation", "work:one")])]))
        attempt = self.attempting(self.jobs, "one/implementation")
        session = FakeSession("baton.impl", principal="principal:impl")
        session.open_work("work:one")

        def refusing(issued):
            raise ContractRefusal("refused", "precondition",
                                  "the bearer could not be delivered",
                                  durable=True)

        control = self.control()
        operations = ManagerOperations(
            control, AuthorityPort(session, fake_claim_signature),
            mint_bearer=self.mint, deliver_bearer=refusing)
        pooled = PooledManagerOperations(
            self.jobs, {(1, "impl"): operations},
            resolved_principals=resolved)
        with self.assertRaises(ContractRefusal):
            pooled.admit(attempt, job_of(self.jobs, "one"))
        allocation = allocation_of(self.jobs, attempt["attempt_id"])
        self.assertEqual(allocation["allocation_state"], "recovery-required")
        # AND THE CAPACITY IS STILL OUT OF CIRCULATION, which is the point: a
        # second stage may not take this worker while that offer might yet be
        # accepted.
        submit(self.jobs, submission("sub-2", jobs=[
            job("two", stages=[stage("implementation", "work:two")])]))
        second = self.attempting(self.jobs, "two/implementation")
        with self.assertRaises(ContractRefusal):
            reserve(self.jobs, second)

    # -- [P2] a historical variant activates again --------------------------

    def test_returning_to_a_historical_variant_is_a_new_generation(self):
        primary = self.one_worker_pool("primary")
        fallback = self.one_worker_pool("fallback")
        resolved = principals(primary)
        self.assertEqual(self.activate(primary, resolved)["generation"], 1)
        self.assertEqual(self.activate(fallback, resolved)["generation"], 2)
        returned = self.activate(primary, resolved)
        self.assertEqual(returned["generation"], 3)
        self.assertEqual(returned["variant"], "primary")
        self.assertEqual(scheduler.active_generation(
            self.jobs)["generation"], 3)
        # AN EXACT RETRY OF THE LIVE ACTIVATION IS STILL ONE ACT.
        self.assertEqual(self.activate(primary, resolved), returned)
        self.assertEqual(scheduler.active_generation(
            self.jobs)["generation"], 3)

    def test_the_active_generation_survives_a_reopen(self):
        primary = self.one_worker_pool("primary")
        fallback = self.one_worker_pool("fallback")
        resolved = principals(primary)
        self.activate(primary, resolved)
        self.activate(fallback, resolved)
        self.activate(primary, resolved)
        self.jobs.close()
        reopened = JobStore.open(self.job_path, authority_uuid=UUID,
                                 incarnation="jobs-reopened",
                                 clock=self.clock)
        self.addCleanup(reopened.close)
        self.assertEqual(scheduler.active_generation(
            reopened)["generation"], 3)
        self.assertEqual(scheduler.active_generation(
            reopened)["variant"], "primary")

    # -- [P2] a settled allocation still checks its operands -----------------

    def test_a_second_release_with_another_reason_refuses(self):
        document = self.one_worker_pool()
        self.activate(document, principals(document))
        attempt = self.attempts([
            job("one", stages=[stage("implementation", "work:one")])])[0]
        reserve(self.jobs, attempt)
        first = scheduler.release(self.jobs, attempt["attempt_id"], "cleanup-complete")
        self.assertEqual(first["allocation_state"], "released")
        # THE EXACT REPEAT REPLAYS.
        self.assertEqual(
            scheduler.release(self.jobs, attempt["attempt_id"],
                              "cleanup-complete"), first)
        # A CHANGED OPERAND UNDER THE SAME DERIVED IDENTITY REFUSES.
        with self.assertRaises(ContractRefusal) as caught:
            scheduler.release(self.jobs, attempt["attempt_id"],
                              "cleanup-retained")
        self.assertEqual(caught.exception.code, "operation-collision")
        self.assertEqual(allocation_of(
            self.jobs, attempt["attempt_id"])["release_reason"],
                         "cleanup-complete")

    def test_the_two_settlement_orderings_end_differently(self):
        """Recovery-then-release settles; release-then-recovery refuses.

        The two are not symmetric and the asymmetry is the contract: a
        quarantined allocation may still be released once its evidence
        arrives, while a released one has already put its capacity back in
        circulation and quarantining it again would be quarantining whatever
        took it.

        A REPEATED recovery is a third thing and is neither: it is an exact
        replay of an act that did happen, so it answers what was recorded.
        """
        document = self.one_worker_pool()
        self.activate(document, principals(document))
        first, second, third = self.attempts([
            job("one", stages=[stage("implementation", "work:one")]),
            job("two", stages=[stage("implementation", "work:two")]),
            job("three", stages=[stage("implementation", "work:three")])])
        reserve(self.jobs, first)
        quarantined = scheduler.require_recovery(self.jobs,
                                                 first["attempt_id"])
        self.assertEqual(quarantined["allocation_state"], "recovery-required")
        released = scheduler.release(self.jobs, first["attempt_id"],
                                     "cleanup-complete")
        self.assertEqual(released["allocation_state"], "released")
        # THE REPLAY OF THE RECOVERY THAT DID HAPPEN answers what it recorded,
        # rather than re-deciding it against the later state.
        self.assertEqual(
            scheduler.require_recovery(self.jobs, first["attempt_id"]),
            quarantined)
        # THE OTHER ORDERING, on an allocation that was never quarantined.
        reserve(self.jobs, second)
        scheduler.release(self.jobs, second["attempt_id"], "cleanup-retained")
        with self.assertRaises(ContractRefusal) as caught:
            scheduler.require_recovery(self.jobs, second["attempt_id"])
        self.assertIn("released", caught.exception.message)
        # The freed capacity really is usable, which is what "released" meant.
        self.assertEqual(reserve(self.jobs, third)["worker_id"], "impl")


class FourEffectiveClaimsAreLiveTogether(PoolCase):
    """W71877 review acceptance gap: the four-capacity proof stopped at
    `reserve`.

    Reservations are the SCHEDULER's answer about capacity. The accepted claim
    is Authority's, and `fixtures.FakeSession.claim_slots` exists to mimic its
    one-live-claim-per-principal rule -- but nothing constructed a session with
    that map, so four simultaneous EFFECTIVE claims, the alias collapse at that
    boundary, the returned-principal binding and the routed run were all
    unproved.

    Everything here therefore goes through the real `ManagerOperations` of four
    participants sharing ONE claim-slot map, which is what makes the four
    claims a capacity statement rather than four independent fakes agreeing.
    """

    WORK = ("work:i1", "work:i2", "work:r1", "work:r2")

    def jobs_document(self):
        return [job("impl-1", stages=[stage("implementation", "work:i1")]),
                job("impl-2", stages=[stage("implementation", "work:i2")]),
                job("review-1", stages=[stage("review", "work:r1")]),
                job("review-2", stages=[stage("review", "work:r2")])]

    def pooled(self, document, resolved, slots):
        """One pooled surface over four real participant-bound operations.

        ONE CONTROL STORE AND ONE CLAIM-SLOT MAP, because both are what the
        four workers actually share in a deployment: the manager's own store,
        and Authority's per-principal claim slot. Four private copies of either
        would let this case pass while the property it is about was false.
        """
        control = self.control()
        self.sessions = {}
        self.started = {}
        operations = {}
        for entry in document["workers"]:
            session = FakeSession(entry["participant"],
                                  principal=resolved[entry["participant"]],
                                  claim_slots=slots)
            for work_id in self.WORK:
                session.open_work(work_id)
            self.sessions[entry["worker_id"]] = session
            # ONE RECORDING RUNTIME START PER WORKER, which is what makes the
            # launch pass a statement about ROUTING. A single shared recorder
            # would say four stages started and nothing about which endpoint
            # started each.
            operations[(1, entry["worker_id"])] = self.operations(
                control=control,
                port=AuthorityPort(session, fake_claim_signature),
                start_runtime=self.starting(entry["worker_id"]))
        self.control_store = control
        return PooledManagerOperations(self.jobs, operations,
                                       resolved_principals=resolved)

    def starting(self, worker_id):
        def start(stage, job):
            self.started.setdefault(worker_id, []).append(stage["stage_id"])
            return {"runtime_id": f"runtime-{worker_id}-{stage['stage_id']}"}
        return start

    def accept_every_offer(self, pooled):
        """Accept each issued offer as its own worker, by its own bearer.

        The offers are issued by `admit` during the first tick; a claim is
        owed only once the offer this manager delivered has been accepted, so
        without this step every claim defers forever and the case would prove
        that deferral rather than the claim boundary.
        """
        for issued in list(self.delivered):
            attempt = [row for row in allocation_rows(self.jobs)
                       if row["assignment_id"] == issued["runtime_attempt_id"]]
            self.assertEqual(len(attempt), 1, issued)
            worker = pooled.workers[(attempt[0]["generation"],
                                     attempt[0]["worker_id"])]
            accept_offer(self.control_store, worker.port,
                         offer_id=issued["offer_id"], decision="accept",
                         bearer=issued["bearer"], now=NOW,
                         runtime_attempt_id=issued["runtime_attempt_id"],
                         work_ref={"authority_uuid": UUID,
                                   "work_id": issued["work_id"]})

    def test_four_distinct_principals_hold_four_live_claims(self):
        document = pool()
        resolved = principals(document)
        self.activate(document, resolved)
        submit(self.jobs, submission(jobs=self.jobs_document()))
        slots = {}
        pooled = self.pooled(document, resolved, slots)
        sweep(self.jobs, pooled, now=NOW)
        self.accept_every_offer(pooled)
        report = sweep(self.jobs, pooled, now=NOW)
        self.assertEqual(sorted(act["outcome"] for act in report["acts"]),
                         ["performed"] * 4)
        # FOUR EFFECTIVE CLAIMS, held at the Authority-like boundary itself:
        # the slot map is what refuses a second live claim per principal, and
        # it now holds one work per principal rather than one per participant.
        self.assertEqual(len(slots), 4)
        self.assertEqual(sorted(slots), sorted(
            resolved[entry["participant"]] for entry in document["workers"]))
        self.assertEqual(sorted(slots.values()), sorted(self.WORK))
        # AND EACH CLAIM WENT THROUGH ITS RESERVED WORKER. The allocation says
        # which participant owns the stage; the session that recorded the claim
        # says which one actually acted.
        for row in allocation_rows(self.jobs):
            with self.subTest(stage=row["stage_id"]):
                session = self.sessions[row["worker_id"]]
                claimed = [call for call in session.calls
                           if call[0] == "claim"]
                self.assertEqual(len(claimed), 1)
                self.assertEqual(claimed[0][1]["work_id"],
                                 self.work_of(row["stage_id"]))
                self.assertEqual(row["allocation_state"], "reserved")
        # AND EACH CLAIMED STAGE RAN THROUGH THAT SAME WORKER. The claim proves
        # the capacity; the launch is what proves the routing survives to the
        # act, which is the boundary the previous review asked for and the one
        # a fixture that stops at `claim` cannot reach.
        #
        # THE SAME TICK, because the launch pass is last and reacquires state
        # first: a stage this tick claimed is a stage this tick starts. Asking
        # for another sweep would start each one a second time and prove only
        # that a started stage starts again.
        self.assertEqual(sorted(one["outcome"] for one in report["started"]),
                         ["started"] * 4)
        for row in allocation_rows(self.jobs):
            with self.subTest(launched=row["stage_id"]):
                self.assertEqual(self.started.get(row["worker_id"]),
                                 [row["stage_id"]])
        self.assertEqual(sum(len(one) for one in self.started.values()), 4)

    def work_of(self, stage_id):
        """This suite's own stage-to-Work mapping, written once."""
        job_id = stage_id.split("/")[0]
        return {"impl-1": "work:i1", "impl-2": "work:i2",
                "review-1": "work:r1", "review-2": "work:r2"}[job_id]

    def test_two_participants_on_one_principal_collapse_at_the_seam(self):
        """The alias collapse driven through the scheduler, in the shape that
        makes it a question.

        SUPERSEDED SHAPE: my first version called two `FakeSession.claim`
        methods directly. That proves the fake refuses and says nothing about
        this Work -- the scheduler was never in the path, so its claim that it
        cannot tell the aliases apart was not exercised at all.

        AND THE PREMISE OF THAT CLAIM TURNS OUT TO BE FALSE, which is the more
        useful result. Driving the intended two-generation shape shows the
        scheduler's live-principal uniqueness is CROSS-GENERATION: the second
        alias is refused at `reserve`, before any offer or claim exists, so
        two participants that Authority maps to one principal never become two
        capacities in the first place. That is the collapse, and it happens
        one layer earlier than the previous framing assumed.

        The Authority slot is still the backstop for what the scheduler cannot
        see -- a principal that changes under a live allocation -- and
        `ClaimBinding.test_claim_principal_mismatch_quarantines_the_allocation`
        is where that is proved.
        """
        first_pool = pool("primary", workers=[worker(
            "alias-a", "implementation", "baton.alias-a", ["implementation"])])
        second_pool = pool("fallback", workers=[worker(
            "alias-b", "implementation", "baton.alias-b", ["implementation"])])
        self.activate(first_pool, {"baton.alias-a": "principal:one"})
        submit(self.jobs, submission(jobs=[
            job("one", stages=[stage("implementation", "work:i1")])]))
        held = self.attempting(self.jobs, "one/implementation")
        reserve(self.jobs, held)
        self.activate_legacy(second_pool, {"baton.alias-b": "principal:one"})
        submit(self.jobs, submission("sub-2", jobs=[
            job("two", stages=[stage("implementation", "work:i2")])]))
        other = self.attempting(self.jobs, "two/implementation")
        with self.assertRaises(ContractRefusal) as caught:
            reserve(self.jobs, other)
        self.assertEqual(caught.exception.code, "precondition")
        # ONE ALLOCATION, ACROSS TWO GENERATIONS, for one canonical principal.
        rows = allocation_rows(self.jobs)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["canonical_principal"], "principal:one")
        self.assertEqual(rows[0]["generation"], 1)
        # AND THE UNRESERVED ALIAS CANNOT REACH A WORKER THROUGH THE SEAM
        # EITHER. There is no second capacity, so there is no second endpoint:
        # the pooled surface refuses the stage by name rather than routing it
        # to the alias that happens to be in the active generation.
        control = self.control()
        attached = {}
        for generation, worker_id, participant in (
                (1, "alias-a", "baton.alias-a"),
                (2, "alias-b", "baton.alias-b")):
            session = FakeSession(participant, principal="principal:one")
            for work_id in self.WORK:
                session.open_work(work_id)
            attached[(generation, worker_id)] = self.operations(
                control=control,
                port=AuthorityPort(session, fake_claim_signature))
        pooled = PooledManagerOperations(
            self.jobs, attached,
            resolved_principals={"baton.alias-a": "principal:one",
                                 "baton.alias-b": "principal:one"})
        with self.assertRaises(ContractRefusal) as refused:
            pooled.claim(other)
        self.assertIn("no scheduler allocation", refused.exception.message)

    def test_one_worker_failing_to_claim_settles_only_its_own_slot(self):
        """Failure isolation AND the settlement the scheduler owes for it.

        SUPERSEDED SHAPE: my first version asserted that three claims performed
        and that their allocations were still reserved. It would have passed
        while the fourth capacity leaked, which is the state the settlement
        table exists to prevent -- so the refused slot is advanced through
        canonical observation and its exact end state is asserted.

        WHAT THAT STATE ACTUALLY IS: retained. A durable claim refusal is not
        an ending. The offer stays live, the episode owes its claim, the sweep
        defers it every tick, and the allocation stays `reserved` -- so the
        capacity is held rather than released, which is what the settlement
        table asks for when nothing has proved that no assignment exists. The
        assertion below is that it is held and NOT reusable, because "released"
        and "leaked" look identical from a row and differ entirely from the
        next stage's point of view.
        """
        document = pool()
        resolved = principals(document)
        self.activate(document, resolved)
        submit(self.jobs, submission(jobs=self.jobs_document()))
        pooled = self.pooled(document, resolved, {})
        sweep(self.jobs, pooled, now=NOW)
        self.accept_every_offer(pooled)
        broken = self.sessions["review-b"]
        broken.claim_answer = ContractRefusal(
            "refused", "precondition", "this participant cannot claim",
            durable=True)
        report = sweep(self.jobs, pooled, now=NOW)
        outcomes = sorted(act["outcome"] for act in report["acts"])
        self.assertEqual(outcomes.count("performed"), 3)
        self.assertEqual(outcomes.count("deferred"), 1)
        # THE OTHER THREE ARE UNTOUCHED, and each of them launched through its
        # own reserved worker.
        live = {row["worker_id"]: row["allocation_state"]
                for row in allocation_rows(self.jobs)}
        for worker_id in ("impl-a", "impl-b", "review-a"):
            with self.subTest(worker=worker_id):
                self.assertEqual(live[worker_id], "reserved")
                self.assertEqual(len(self.started.get(worker_id, [])), 1)
        self.assertNotIn("review-b", self.started)
        # THE FAILED SLOT IS ADVANCED THROUGH CANONICAL OBSERVATION rather than
        # settled from the refusal itself, which is the rule the settlement
        # table states: further ticks observe, reconcile and re-derive.
        for _ in range(3):
            again = sweep(self.jobs, pooled, now=NOW)
            self.assertEqual([act["outcome"] for act in again["acts"]],
                             ["deferred"])
        self.assertIsNotNone(episodes.live_of(self.jobs, "review-2/review"))
        self.assertEqual(live["review-b"], "reserved")
        self.assertEqual(
            {row["worker_id"]: row["allocation_state"]
             for row in allocation_rows(self.jobs)}["review-b"], "reserved")
        # AND RETAINED IS NOT LEAKED: nothing else may take that capacity while
        # its offer may still be claimed.
        submit(self.jobs, submission("sub-2", jobs=[
            job("review-3", stages=[stage("review", "work:r3")])]))
        third = self.attempting(self.jobs, "review-3/review")
        with self.assertRaises(ContractRefusal) as caught:
            reserve(self.jobs, third)
        self.assertEqual(caught.exception.code, "precondition")


class PoolComposition(PoolCase):

    def test_sweep_reserves_before_issuing_each_offer(self):
        document = pool(workers=[
            worker("impl-a", "implementation", "baton.impl-a",
                   ["implementation"]),
            worker("impl-b", "implementation", "baton.impl-b",
                   ["implementation"])])
        resolved = principals(document)
        self.activate(document, resolved)
        submit(self.jobs, submission(jobs=[
            job("one", stages=[stage("implementation", "work:one")]),
            job("two", stages=[stage("implementation", "work:two")])]))
        control = self.control()
        operations = {}
        for entry in document["workers"]:
            session = FakeSession(entry["participant"],
                                  principal=resolved[entry["participant"]])
            session.open_work("work:one")
            session.open_work("work:two")
            operations[(1, entry["worker_id"])] = self.operations(
                control=control,
                port=AuthorityPort(session, fake_claim_signature))
        pooled = PooledManagerOperations(self.jobs, operations,
                                         resolved_principals=resolved)
        json.dumps(pooled.recover(now=NOW))
        report = sweep(self.jobs, pooled, now=NOW)
        self.assertEqual([act["outcome"] for act in report["acts"]],
                         ["performed", "performed"])
        allocations = allocation_rows(self.jobs)
        self.assertEqual(len(allocations), 2)
        self.assertEqual({one["participant"] for one in allocations},
                         {"baton.impl-a", "baton.impl-b"})

    def test_live_allocation_keeps_its_generation_after_pool_change(self):
        original = pool(workers=[worker(
            "old", "implementation", "baton.old", ["implementation"])])
        self.activate(original, {"baton.old": "principal:old"})
        old_attempt = self.attempts([
            job("old", stages=[stage("implementation", "work:old")])])[0]
        reserve(self.jobs, old_attempt)
        replacement = pool("replacement", workers=[worker(
            "new", "implementation", "baton.new", ["implementation"])])
        self.activate_legacy(replacement, {"baton.new": "principal:new"})
        submit(self.jobs, submission("sub-2", jobs=[
            job("new", stages=[stage("implementation", "work:new")])]))
        new_attempt = self.attempting(self.jobs, "new/implementation")
        reserve(self.jobs, new_attempt)
        pooled = PooledManagerOperations(
            self.jobs,
            {(1, "old"): _ClaimingStub("baton.old", "principal:old"),
             (2, "new"): _ClaimingStub("baton.new", "principal:new")},
            resolved_principals={"baton.old": "principal:old",
                                 "baton.new": "principal:new"})
        self.assertEqual(pooled.claim(old_attempt)["decision"]["principal"],
                         "principal:old")
        self.assertEqual(pooled.claim(new_attempt)["decision"]["principal"],
                         "principal:new")

    def test_adoption_refuses_an_offer_signed_by_another_participant(self):
        document = pool(workers=[worker(
            "impl", "implementation", "baton.impl", ["implementation"])])
        self.activate(document, {"baton.impl": "principal:impl"})
        submit(self.jobs, submission(jobs=[
            job("one", stages=[stage("implementation", "work:one")])]))
        attempt = self.attempting(self.jobs, "one/implementation")
        reserve(self.jobs, attempt)
        control = self.control()
        wrong_session = FakeSession("baton.other", principal="principal:other")
        wrong_session.open_work("work:one")
        wrong = self.operations(
            control=control,
            port=AuthorityPort(wrong_session, fake_claim_signature))
        wrong.admit(attempt, job_of(self.jobs, "one"))
        right_session = FakeSession("baton.impl", principal="principal:impl")
        right_session.open_work("work:one")
        pooled = PooledManagerOperations(
            self.jobs,
            {(1, "impl"): self.operations(
                control=control,
                port=AuthorityPort(right_session, fake_claim_signature))},
            resolved_principals={"baton.impl": "principal:impl"})
        with self.assertRaises(ContractRefusal) as caught:
            check_binding(pooled, attempt, job_of(self.jobs, "one"))
        self.assertEqual(caught.exception.code, "operation-collision")


if __name__ == "__main__":
    import unittest
    unittest.main()


class CapacityReturnsWhenAnIntegrationCompletes(PoolCase):
    """W131187: the one ending that owed its capacity back and never gave it.

    THE LIMITATION THIS ANSWERS. `reconcile_allocations` returns capacity on an
    episode that ended in one of the release endings, or on a runtime whose
    cleanup axis is terminal. An integration attempt reaches NEITHER: an
    integrator's runtime produces no frozen worker result, so no intake
    receipt, so no `authorize_cleanup`, so its cleanup stays `pending`
    forever. A deployment's one integration worker was therefore held by the
    first Job that used it for the whole life of that deployment, and every
    later Job's integration stage stayed queued behind an attempt that was
    already over.

    WHAT IS RETURNED IS LOGICAL CAPACITY AND NOTHING ELSE. These cases pin
    that the cleanup axis is untouched: the release reason is its own word,
    and a reader is never told the container, credential or workspace was
    destroyed.
    """

    RUNTIME = "runtime-integration-1"

    def integrating(self, job_id="one"):
        """One reserved integration attempt, through the ordinary owners."""
        self.activate()
        submit(self.jobs, submission(f"sub-{job_id}", jobs=[
            job(job_id, stages=[stage("integration", f"work:{job_id}")])]))
        attempt = self.attempting(self.jobs, f"{job_id}/integration")
        return attempt, reserve(self.jobs, attempt)

    def observation(self, attempt, allocation, **members):
        """The validated completed integration document, as projection binds
        it.

        `delegation.observation_of` has already held this shape and bound it to
        the stage, episode, attempt, claimed offer and the runtime's own fixed
        assignment. What these cases vary is the one thing that layer cannot
        decide: whether the account belongs to the allocation being settled.
        """
        held = {"schema": "baton.v12.integration-observation/1",
                "stage_id": attempt["stage_id"],
                "episode": attempt["episode"],
                "attempt_id": attempt["attempt_id"],
                "offer_id": attempt["offer_id"],
                "assignment": {"work_ref": {"authority_uuid": UUID,
                                            "work_id": attempt["work_id"]},
                               "participant": allocation["participant"],
                               "generation": 4},
                "state": "completed",
                "completion": {"proposal_id": "proposal-1",
                               "integration_receipt_id": "receipt-1",
                               "entry_id": "entry-1", "lease_id": "lease-1",
                               "fence": 1,
                               "handoff_operation_id": "integration-pass:x",
                               "to_route": "integ",
                               "runtime_id": self.RUNTIME,
                               "execution_runtime": "quiescent"}}
        held.update(members)
        return held

    def projected(self, attempt, allocation, *, kind="integration",
                  state="completed", runtime_id=None, **members):
        """One stage's projection entry, exactly as `stage_states` builds it."""
        return {attempt["stage_id"]: {
            "stage": {"stage_id": attempt["stage_id"], "kind": kind},
            "state": state, "attempt": attempt,
            "observed": {"runtime": {"execution_runtime": "quiescent",
                                     "cleanup": "pending",
                                     "runtime_id": runtime_id or self.RUNTIME},
                         "integration": self.observation(
                             attempt, allocation, state=state, **members),
                         "start_failure": None,
                         "preparation_failure": None}}}

    def settled(self, attempt):
        return allocation_of(self.jobs, attempt["attempt_id"])

    # -- the positive --------------------------------------------------------

    def test_a_completed_integration_returns_its_exact_allocation(self):
        attempt, allocation = self.integrating()
        self.assertEqual(allocation["allocation_state"], "reserved")
        scheduler.reconcile_allocations(
            self.jobs, self.projected(attempt, allocation))
        held = self.settled(attempt)
        self.assertEqual(held["allocation_state"], "released")
        self.assertEqual(held["release_reason"],
                         scheduler.INTEGRATION_COMPLETED)

    def test_the_release_claims_nothing_about_cleanup(self):
        """LOGICAL CAPACITY, and the reason says so. A `cleanup-complete` here
        would tell a reader the container, credential and workspace were
        destroyed; the cleanup axis is still exactly where it was."""
        attempt, allocation = self.integrating()
        entry = self.projected(attempt, allocation)
        scheduler.reconcile_allocations(self.jobs, entry)
        self.assertNotIn(
            "cleanup", self.settled(attempt)["release_reason"])
        self.assertEqual(
            entry[attempt["stage_id"]]["observed"]["runtime"]["cleanup"],
            "pending")

    def test_the_freed_worker_is_reservable_again(self):
        """The whole point of returning it: the same worker serves the next
        stage, which it could not while the finished attempt held it."""
        attempt, allocation = self.integrating("one")
        submit(self.jobs, submission("sub-two", jobs=[
            job("two", stages=[stage("integration", "work:two")])]))
        second = self.attempting(self.jobs, "two/integration")
        scheduler.reconcile_allocations(
            self.jobs, self.projected(attempt, allocation))
        taken = reserve(self.jobs, second)
        self.assertEqual(taken["worker_id"], allocation["worker_id"])
        self.assertEqual(taken["participant"], allocation["participant"])

    def test_repeated_reconciliation_settles_it_once(self):
        attempt, allocation = self.integrating()
        entry = self.projected(attempt, allocation)
        first = scheduler.reconcile_allocations(self.jobs, entry)
        again = scheduler.reconcile_allocations(self.jobs, entry)
        self.assertEqual(len(first), 1)
        self.assertEqual(again, [])
        self.assertEqual(self.settled(attempt)["allocation_state"], "released")

    # -- the negatives -------------------------------------------------------

    def keeps_capacity(self, job_id, **members):
        """One reserved integration whose account does not settle it.

        ONE STORE PER CASE, deliberately. The default pool configures exactly
        one integration-eligible worker, so a case that reserved twice would
        exhaust that capacity and prove the wrong refusal.
        """
        attempt, allocation = self.integrating(job_id)
        scheduler.reconcile_allocations(
            self.jobs, self.projected(attempt, allocation, **members))
        self.assertEqual(self.settled(attempt)["allocation_state"], "reserved")

    def test_an_unstarted_integration_keeps_its_capacity(self):
        self.keeps_capacity("unstarted", state="unstarted", completion=None)

    def test_a_pending_integration_keeps_its_capacity(self):
        self.keeps_capacity("pending", state="pending", completion=None)

    def test_an_answered_integration_keeps_its_capacity(self):
        """An integrated entry nobody has handed off is not a completion."""
        self.keeps_capacity("answered", state="answered", completion=None)

    def test_a_held_integration_keeps_its_capacity(self):
        """A held integration is the operator's to look at, and its worker is
        not somebody else's to take."""
        self.keeps_capacity("held", state="held", completion=None)

    def test_a_completed_state_with_no_account_keeps_its_capacity(self):
        self.keeps_capacity("accountless", completion=None)

    def test_a_projected_state_that_is_not_completed_keeps_its_capacity(self):
        """Projection puts durable refusal, preparation and start failure ahead
        of a completed integration, so this pass takes its answer from the
        projected state and not from the document alone."""
        attempt, allocation = self.integrating("preceded")
        entry = self.projected(attempt, allocation)
        entry[attempt["stage_id"]]["state"] = "exceptional"
        scheduler.reconcile_allocations(self.jobs, entry)
        self.assertEqual(self.settled(attempt)["allocation_state"], "reserved")

    def test_another_episodes_completion_releases_nothing_here(self):
        """A new episode's completion must never settle an older allocation
        that happens to share its stage id."""
        self.keeps_capacity("episode", episode=9)

    def test_another_attempts_completion_releases_nothing_here(self):
        self.keeps_capacity("attempt", attempt_id="attempt-somebody-else")

    def test_another_participants_completion_releases_nothing_here(self):
        attempt, allocation = self.integrating("participant")
        scheduler.reconcile_allocations(self.jobs, self.projected(
            attempt, allocation,
            assignment={"work_ref": {"authority_uuid": UUID,
                                     "work_id": attempt["work_id"]},
                        "participant": "baton.somebody-else",
                        "generation": 4}))
        self.assertEqual(self.settled(attempt)["allocation_state"], "reserved")

    def test_a_completion_naming_another_runtime_releases_nothing(self):
        """The completion reports the runtime it proved excluded; an account
        naming a runtime this attempt does not hold is about another one."""
        self.keeps_capacity("runtime", runtime_id="runtime-somebody-else")

    def test_an_ordinary_completed_stage_still_waits_for_its_cleanup(self):
        """`completed` is NOT added to the release endings. An implementation
        or review attempt still owes its intake and its cleanup, and that debt
        is what the cleanup branch settles -- so a completed account on a stage
        of another kind releases nothing."""
        self.keeps_capacity("ordinary", kind="implementation")
        self.assertNotIn("completed", scheduler.RELEASE_ENDINGS)

    def test_an_uncertain_runtime_without_completion_still_quarantines(self):
        """The existing guard is untouched for everything that is not a proved
        completion."""
        attempt, _allocation = self.integrating()
        scheduler.reconcile_allocations(self.jobs, {attempt["stage_id"]: {
            "stage": {"stage_id": attempt["stage_id"], "kind": "integration"},
            "state": "pending", "attempt": attempt,
            "observed": {"runtime": {"execution_runtime": "uncertain",
                                     "cleanup": None},
                         "integration": None,
                         "start_failure": None,
                         "preparation_failure": None}}})
        self.assertEqual(self.settled(attempt)["allocation_state"],
                         "recovery-required")


class TheReaderSurvivesARetiredGenerationsSettledAllocation(PoolCase):
    """W202663 D7: a released allocation from a retired pool generation is
    HISTORY, and reading it must not kill the manager.

    Measured on an installed instance whose pool had advanced: attachment
    deliberately requires only the active generation and live prior
    generations (`_required_workers` counts `reserved` and
    `recovery-required`), so a `released` generation-1 allocation had no
    attached key once generation 2 was active -- and `_reader`'s
    unconditional lookup raised a raw KeyError that unwound the whole serve
    loop on the first tick after restart. An instance whose pool ever grows
    could not restart once any prior generation's work had been cleaned up,
    which is exactly the membership change this Work's recorded first
    development task performs. Reading such a stage decides nothing: it is
    answered like the no-allocation branch, from any attached store, and the
    durable allocation row is untouched.
    """

    class _ReadingStub:

        def __init__(self, participant):
            self.port = SimpleNamespace(participant=participant)
            self.observed = []
            self.settled = []

        def settle_offer(self, stage, *, now):
            self.settled.append((stage["attempt_id"], now))
            return {"state": "accepted"}

        def observe(self, stage):
            self.observed.append(stage["attempt_id"])
            return _unobserved()

        def refresh_runtime(self, stage):
            return {"refreshed": stage["attempt_id"]}

        def canonical_operation(self, act, offer_id):
            return f"offer.{'issue' if act == 'admit' else 'settle'}:{offer_id}"

        def receipt_of(self, operation_id):
            return None

    def _advanced_pool(self):
        """Generation 1 with a RELEASED allocation, then generation 2 active."""
        self.activate()
        attempt = self.attempts([
            job("one", stages=[stage("implementation", "work:one")])])[0]
        reserve(self.jobs, attempt)
        scheduler.release(self.jobs, attempt["attempt_id"], "cleanup-retained")
        second = pool("fallback")
        self.activate(second)
        stubs = {(2, row["worker_id"]):
                 self._ReadingStub(row["participant"])
                 for row in pool_workers(self.jobs, 2)}
        pooled = PooledManagerOperations(
            self.jobs, stubs, resolved_principals=principals(second))
        return attempt, pooled

    def test_settlement_skips_released_history_without_calling_any_worker(self):
        attempt, pooled = self._advanced_pool()
        before = allocation_of(self.jobs, attempt["attempt_id"])
        self.assertIsNone(pooled.settle_offer(attempt, now=NOW))
        self.assertTrue(all(stub.settled == [] for stub in pooled.workers.values()))
        self.assertEqual(allocation_of(self.jobs, attempt["attempt_id"]), before)

    def test_settlement_keeps_live_prior_generation_routing(self):
        document = pool()
        self.activate(document)
        attempt = self.attempts([job("one", stages=[stage("implementation", "work:one")])])[0]
        old = reserve(self.jobs, attempt)
        second = pool("fallback")
        self.activate(second)
        stubs = {(generation, row["worker_id"]): self._ReadingStub(row["participant"])
                 for generation in (1, 2) for row in pool_workers(self.jobs, generation)
                 if generation == 2 or row["worker_id"] == old["worker_id"]}
        pooled = PooledManagerOperations(self.jobs, stubs, resolved_principals=principals(second))
        self.assertEqual(pooled.settle_offer(attempt, now=NOW), {"state": "accepted"})
        self.assertEqual(stubs[(1, old["worker_id"])].settled, [(attempt["attempt_id"], NOW)])
        self.assertTrue(all(stub.settled == [] for key, stub in stubs.items() if key != (1, old["worker_id"])))
        self.assertEqual(allocation_of(self.jobs, attempt["attempt_id"]), old)

    def test_settlement_missing_live_binding_refuses_without_successor_effects(self):
        from unittest import mock
        attempt, pooled = self._advanced_pool()
        original = allocation_of(self.jobs, attempt["attempt_id"])
        for state in ("reserved", "recovery-required"):
            with self.subTest(state=state), mock.patch.object(scheduler, "allocation_of", return_value=dict(original, allocation_state=state)):
                with self.assertRaises(ContractRefusal) as caught:
                    pooled.settle_offer(attempt, now=NOW)
                self.assertIn("which this attachment does not hold", caught.exception.message)
        self.assertTrue(all(stub.settled == [] for stub in pooled.workers.values()))

    def test_observe_answers_over_settled_history_instead_of_raising(self):
        attempt, pooled = self._advanced_pool()
        held = allocation_of(self.jobs, attempt["attempt_id"])
        self.assertEqual((held["generation"], held["allocation_state"]),
                         (1, "released"))
        self.assertEqual(pooled.observe(attempt), _unobserved())
        self.assertEqual(pooled.refresh_runtime(attempt),
                         {"refreshed": attempt["attempt_id"]})
        after = allocation_of(self.jobs, attempt["attempt_id"])
        self.assertEqual(after, held)

    def test_the_live_allocation_path_is_unchanged(self):
        """A reserved allocation in the ATTACHED set is still routed to its
        own worker, not to `_any()` -- the correction narrows nothing."""
        document = pool()
        self.activate(document)
        attempt = self.attempts([
            job("one", stages=[stage("implementation", "work:one")])])[0]
        held = reserve(self.jobs, attempt)
        stubs = {(1, row["worker_id"]): self._ReadingStub(row["participant"])
                 for row in pool_workers(self.jobs, 1)}
        pooled = PooledManagerOperations(
            self.jobs, stubs, resolved_principals=principals(document))
        pooled.observe(attempt)
        self.assertEqual(stubs[(1, held["worker_id"])].observed,
                         [attempt["attempt_id"]])

    def test_a_live_allocation_on_an_unattached_key_refuses_by_name(self):
        """The defence-in-depth branch, with an INJECTED answer: the public
        operations cannot manufacture this state (releasing is terminal --
        `require_recovery` refuses a released allocation, measured at the
        composition level), so the guard is proved against a crafted
        allocation rather than left as unreachable dead prose."""
        from unittest import mock

        attempt, pooled = self._advanced_pool()
        crafted = dict(allocation_of(self.jobs, attempt["attempt_id"]),
                       allocation_state="reserved")
        with mock.patch.object(scheduler, "allocation_of",
                               return_value=crafted):
            with self.assertRaises(ContractRefusal) as caught:
                pooled.observe(attempt)
        self.assertIn("which this attachment does not hold",
                      caught.exception.message)

    def test_history_is_answered_by_the_same_worker_in_its_newest_generation(self):
        """Review209188 [R1]: observation adopts worker-specific context, so
        the settled stage is routed to the SAME worker id in its newest
        attached generation -- never an arbitrary worker -- whenever the pool
        still names it."""
        attempt, pooled = self._advanced_pool()
        held = allocation_of(self.jobs, attempt["attempt_id"])
        pooled.observe(attempt)
        same = {key: stub for key, stub in pooled.workers.items()
                if key[1] == held["worker_id"]}
        self.assertEqual(len(same), 1)
        [(key, stub)] = same.items()
        self.assertEqual(key[0], 2)
        self.assertEqual(stub.observed, [attempt["attempt_id"]])
        for other_key, other in pooled.workers.items():
            if other_key != key:
                self.assertEqual(other.observed, [])


class AFreshJobComposesBesideAReservedAllocation(PoolCase):
    """W202663 (owner 227095) — the Job2 disposition question, deterministic.

    The live deployment holds exactly this state: an implementation
    allocation RESERVED (its exchange faulted, its episode unended) on a
    worker of the active generation. Before any fresh Job is proposed
    beside it, the supported path has to be established from the product's
    own closed sets rather than assumed from Job1's RELEASED precedent:

      * activating the widened pool document is a NEW generation and the
        reserved row stays bound to its old one (`activate_pool`'s own
        contract: "live allocations remain bound to their old rows");
      * the manager still counts the reserved worker among its required
        workers, from the historical generation's own immutable rows — so
        a deployment that dropped the faulted Job's workers would refuse,
        and the composer must keep them;
      * a fresh stage under fresh identities reserves on the NEW worker,
        because reservation excludes exactly the occupied worker ids and
        canonical principals — and nothing releases, retries or repairs
        the reserved row on the way.

    The refusal half proves the exclusion is real: a successor pool whose
    only implementation capacity SHARES the reserved principal cannot
    reserve, by name.
    """

    def _reserved_then_widened(self):
        first = pool(workers=[
            worker("coder-2", "implementation", "baton.coder-2",
                   ["implementation"]),
            worker("reviewer-2", "review", "baton.reviewer-2", ["review"])])
        self.activate(first)
        submit(self.jobs, submission("sub-job2", jobs=[
            job("job-2", stages=[stage("implementation", "0000000a-W1")])]))
        attempt = self.attempting(self.jobs, "job-2/implementation")
        held = reserve(self.jobs, attempt)
        self.assertEqual(held["allocation_state"], "reserved")
        self.assertEqual(held["generation"], 1)
        self.assertEqual(held["worker_id"], "coder-2")
        widened = pool(workers=first["workers"] + [
            worker("coder-3", "implementation", "baton.coder-3",
                   ["implementation"]),
            worker("reviewer-3", "review", "baton.reviewer-3", ["review"])])
        return held, widened

    def test_the_widened_pool_is_a_new_generation_and_the_row_is_untouched(
            self):
        held, widened = self._reserved_then_widened()
        answer = self.activate(widened)
        self.assertEqual(answer["generation"], 2)
        after = allocation_of(self.jobs, held["assignment_id"])
        self.assertEqual(after["allocation_state"], "reserved")
        self.assertEqual(after["generation"], 1)
        self.assertEqual(after["worker_id"], "coder-2")
        self.assertIsNone(after["released_at"])

    def test_the_reserved_worker_stays_required_from_its_own_generation(self):
        held, widened = self._reserved_then_widened()
        self.activate(widened)
        required = {(row["generation"], row["worker_id"])
                    for row in scheduler._required_workers(self.jobs)}
        self.assertIn((1, "coder-2"), required)
        self.assertIn((2, "coder-3"), required)

    def test_a_fresh_stage_reserves_on_the_fresh_worker(self):
        held, widened = self._reserved_then_widened()
        self.activate(widened)
        submit(self.jobs, submission("sub-job3", jobs=[
            job("job-3", stages=[stage("implementation", "0000000a-W3")])]))
        attempt = self.attempting(self.jobs, "job-3/implementation")
        fresh = reserve(self.jobs, attempt)
        self.assertEqual(fresh["allocation_state"], "reserved")
        self.assertEqual(fresh["generation"], 2)
        self.assertEqual(fresh["worker_id"], "coder-3")
        again = allocation_of(self.jobs, held["assignment_id"])
        self.assertEqual((again["allocation_state"], again["generation"]),
                         ("reserved", 1))

    def test_a_successor_sharing_the_reserved_principal_cannot_reserve(self):
        held, widened = self._reserved_then_widened()
        shared = pool(workers=[
            worker("coder-2", "implementation", "baton.coder-2",
                   ["implementation"]),
            worker("reviewer-2", "review", "baton.reviewer-2", ["review"]),
            worker("coder-3", "implementation", "baton.coder-3",
                   ["implementation"])])
        # 084L3: every free worker may produce, so the reviewer shares the reserved principal too.
        self.activate(shared, resolved=dict(
            principals(shared), **{"baton.coder-3": "principal:coder-2", "baton.reviewer-2": "principal:coder-2"}))
        submit(self.jobs, submission("sub-job3", jobs=[
            job("job-3", stages=[stage("implementation", "0000000a-W3")])]))
        attempt = self.attempting(self.jobs, "job-3/implementation")
        with self.assertRaises(ContractRefusal) as caught:
            reserve(self.jobs, attempt)
        self.assertIn("reserved or recovery-required", caught.exception.message)
