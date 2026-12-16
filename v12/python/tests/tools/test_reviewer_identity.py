"""05C-1 (DESIGN SCH-3b): reviewer choice ranked by worker identity. Deterministic; no live providers."""
import json
import os
import tempfile
import unittest
from unittest import mock

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import model_catalog, scheduler
from tests.job_manager import fixtures, test_scheduling as scheduling
from tests.job_manager.fixtures import admitted_submit
from tools import stage_execution


def ident(vendor, family, model, account, worker):
    return {"vendor": vendor, "family": family, "model": model, "account": account, "worker": worker}


class TheModelCatalog(unittest.TestCase):
    def test_the_initial_catalog_matches_globs_on_the_model_without_its_suffix(self):
        cases = {"claude-fable-5[1m]": ("anthropic", "fable", 4), "claude-fable-5-2": ("anthropic", "fable", 4),
                 "gpt-6-astra": ("openai", "astra", 4), "gpt-6.3-astra": ("openai", "astra", 4),
                 "claude-opus-5-5": ("anthropic", "opus", 3), "claude-sonnet-5-5": ("anthropic", "sonnet", 2),
                 "gpt-6.2-sol": ("openai", "sol", 2), "gpt-6.1-terra": ("openai", "terra", 2),
                 "claude-haiku-5-5": ("anthropic", "haiku", 1), "gpt-6-luna": ("openai", "luna", 1)}
        for model, (vendor, family, tier) in cases.items():
            with self.subTest(model=model):
                entry = model_catalog.entry_of(model)
                self.assertEqual((entry["vendor"], entry["family"], entry["tier"]), (vendor, family, tier))
        self.assertIsNone(model_catalog.entry_of("mystery-model"))
        self.assertEqual(model_catalog.model_name("claude-fable-5[1m]"), "claude-fable-5")

    def test_the_first_matching_entry_wins_and_an_unknown_model_keeps_only_the_providers_vendor(self):
        catalog = {"schema": model_catalog.SCHEMA, "providers": {"codex": "openai"}, "models": [
            {"pattern": "gpt-*", "vendor": "openai", "family": "first", "tier": 1, "fitted_for": []},
            {"pattern": "gpt-6*", "vendor": "openai", "family": "second", "tier": 2, "fitted_for": []}]}
        self.assertEqual(model_catalog.entry_of("gpt-6-astra", catalog)["family"], "first")
        self.assertEqual(model_catalog.identity("codex", "mystery", "acct", "w", catalog),
                         ident("openai", None, None, "acct", "w"))

    def test_a_malformed_catalog_is_a_refusal_naming_the_file(self):
        with tempfile.TemporaryDirectory() as root:
            place = os.path.join(root, "catalog.json")
            with open(place, "w") as held:
                json.dump({"schema": model_catalog.SCHEMA, "models": [{"pattern": "x", "tier": 0}]}, held)
            with self.assertRaisesRegex(model_catalog.CatalogRefusal, "catalog.json has a malformed entry"):
                model_catalog.load(place)


class TheActivatedIdentity(unittest.TestCase):
    def worker(self, model, references=("codex-default",), provider="codex"):
        return {"worker_id": "w-1", "role": "review", "deployment": {
            "provider_contract": {"selection": {"provider": provider, "requested_model": model}},
            "credential_profile": {str(index): {"provider": "operator-file", "reference": one} for index, one in enumerate(references)}}}

    def test_identity_comes_from_the_catalog_and_the_account_from_the_credential_source(self):
        self.assertEqual(stage_execution.worker_identity(self.worker("gpt-6-astra")),
                         ident("openai", "astra", "gpt-6-astra", "codex-default", "w-1"))
        self.assertEqual(stage_execution.worker_identity(self.worker("claude-fable-5[1m]", ("claude-max",), "claude")),
                         ident("anthropic", "fable", "claude-fable-5", "claude-max", "w-1"))

    def test_an_unknown_model_has_an_unknown_family_and_model(self):
        self.assertEqual(stage_execution.worker_identity(self.worker("mystery")),
                         ident("openai", None, None, "codex-default", "w-1"))

    def test_the_pool_document_freezes_the_identity_and_refuses_a_borrowed_one(self):
        document = scheduling.pool()
        document["workers"][0]["identity"] = ident("openai", "astra", "gpt-6-astra", "a", "impl-a")
        self.assertEqual(scheduler.own_pool(document)["workers"][0]["identity"]["family"], "astra")
        document["workers"][0]["identity"] = ident("openai", "astra", "gpt-6-astra", "a", "someone-else")
        with self.assertRaisesRegex(ContractRefusal, "carries the identity of worker"):
            scheduler.own_pool(document)


class IdentityRank(unittest.TestCase):
    def test_the_first_differing_attribute_ranks_vendor_family_model_account_worker(self):
        author = ident("anthropic", "fable", "claude-fable-5", "max-1", "impl")
        self.assertEqual(scheduler.identity_rank(ident("openai", "astra", "gpt-6-astra", "c", "r"), author), 0)
        self.assertEqual(scheduler.identity_rank(ident("anthropic", "opus", "claude-opus-5-5", "max-1", "r"), author), 1)
        self.assertEqual(scheduler.identity_rank(ident("anthropic", "fable", "claude-fable-5-2", "max-1", "r"), author), 2)
        self.assertEqual(scheduler.identity_rank(ident("anthropic", "fable", "claude-fable-5", "max-2", "r"), author), 3)
        self.assertEqual(scheduler.identity_rank(ident("anthropic", "fable", "claude-fable-5", "max-1", "r"), author), 4)

    def test_an_unknown_model_counts_as_the_same_as_any_author_past_a_known_vendor(self):
        author = ident("anthropic", "fable", "claude-fable-5", "max-1", "impl")
        self.assertEqual(scheduler.identity_rank(ident("anthropic", None, None, "max-2", "r"), author), scheduler.LOWEST_RANK)
        self.assertEqual(scheduler.identity_rank(ident("openai", None, None, "c", "r"), author), 0)
        self.assertEqual(scheduler.identity_rank(ident(None, None, None, None, "r"), author), scheduler.LOWEST_RANK)
        self.assertFalse(scheduler.vendor_differs(ident(None, None, None, None, "r"), author))


class ReviewerChoice(scheduling.PoolCase):
    """The picker over a real store: SCH-3b ranks, SCH-3a breaks ties."""

    REVIEWERS = {"review-codex": ("codex", ident("openai", "astra", "gpt-6-astra", "codex-a", "review-codex")),
                 "review-opus": ("claude", ident("anthropic", "opus", "claude-opus-5-5", "max-2", "review-opus")),
                 "review-fable": ("claude", ident("anthropic", "fable", "claude-fable-5", "max-2", "review-fable"))}

    def prepare(self, reviewers, author=("claude", ident("anthropic", "fable", "claude-fable-5", "max-1", "impl-a")),
                diversity=None):
        workers = [scheduling.worker("impl-a", "implementation", "baton.impl-a", ["implementation"])]
        workers[0]["provider"], workers[0]["identity"] = author
        for worker_id in reviewers:
            one = scheduling.worker(worker_id, "review", "baton." + worker_id, ["review"])
            one["provider"], one["identity"] = self.REVIEWERS[worker_id] if worker_id in self.REVIEWERS else reviewers[worker_id]
            workers.append(one)
        self.activate(scheduling.pool(workers=workers))
        jobs = []
        for name in ("one", "two", "three", "four"):
            review = fixtures.stage("review", "work:" + name)
            if diversity:
                review["provider_diversity"] = diversity
            jobs.append(fixtures.job(name, stages=[fixtures.stage("implementation", "work:" + name), review]))
        admitted_submit(self.jobs, fixtures.submission(jobs=jobs))
        impl = self.attempting(self.jobs, "one/implementation")
        self.assertEqual(scheduler.reserve(self.jobs, impl)["worker_id"], "impl-a")
        scheduler.release(self.jobs, impl["attempt_id"], "completed")
        return self.attempting(self.jobs, "one/review")

    def hold(self, *worker_ids):
        """Occupy reviewers with another Job's review so the picker must fall back."""
        for index, worker_id in enumerate(worker_ids):
            name = ("two", "three", "four")[index]
            impl = self.attempting(self.jobs, name + "/implementation")
            scheduler.reserve(self.jobs, impl)
            scheduler.release(self.jobs, impl["attempt_id"], "completed")
            blocker = self.attempting(self.jobs, name + "/review")
            others = [w for w in ("review-codex", "review-opus", "review-fable") if w != worker_id]
            self.assertEqual(scheduler.reserve(self.jobs, blocker, excluded={"worker_ids": others})["worker_id"], worker_id)

    def test_a_fable_author_gets_codex_first_then_claude_non_fable_then_fable(self):
        review = self.prepare(self.REVIEWERS)
        self.assertEqual(scheduler.reserve(self.jobs, review)["worker_id"], "review-codex")

    def test_with_codex_busy_a_claude_non_fable_outranks_another_fable_account(self):
        review = self.prepare(self.REVIEWERS)
        self.hold("review-codex")
        self.assertEqual(scheduler.reserve(self.jobs, review)["worker_id"], "review-opus")

    def test_a_same_vendor_reviewer_is_the_fallback_when_the_run_permits_it(self):
        review = self.prepare(self.REVIEWERS, diversity="preferred")
        self.hold("review-codex", "review-opus")
        self.assertEqual(scheduler.reserve(self.jobs, review)["worker_id"], "review-fable")

    def test_required_diversity_is_never_met_by_two_codex_subscriptions(self):
        author = ("codex", ident("openai", "astra", "gpt-6-astra", "codex-a", "impl-a"))
        reviewers = {"review-other-account": ("codex", ident("openai", "astra", "gpt-6-astra", "codex-b", "review-other-account")),
                     "review-sol": ("codex", ident("openai", "sol", "gpt-6.2-sol", "codex-b", "review-sol"))}
        review = self.prepare(reviewers, author=author, diversity="required")
        with self.assertRaises(ContractRefusal) as refused:
            scheduler.reserve(self.jobs, review)
        impossible = refused.exception.impossible
        self.assertEqual(impossible["filter"], "provider-diversity")
        self.assertIn("implementer runs vendor openai", impossible["cause"])

    def test_required_diversity_waits_for_a_busy_other_vendor_reviewer_rather_than_taking_claude(self):
        review = self.prepare(self.REVIEWERS, diversity="required")
        self.hold("review-codex")
        with self.assertRaises(ContractRefusal) as refused:
            scheduler.reserve(self.jobs, review)
        self.assertIsNone(getattr(refused.exception, "impossible", None))
        self.assertIsNone(scheduler.admission_impossible(self.jobs, review))

    def test_a_reviewer_with_an_unknown_model_ranks_below_every_known_difference(self):
        reviewers = {"review-unknown": ("claude", ident("anthropic", None, None, "max-9", "review-unknown")),
                     "review-fable": self.REVIEWERS["review-fable"]}
        review = self.prepare(reviewers)
        self.assertEqual(scheduler.reserve(self.jobs, review)["worker_id"], "review-fable")

    def test_a_pool_activated_before_05c_keeps_its_provider_preference(self):
        workers = [scheduling.worker("impl-a", "implementation", "baton.impl-a", ["implementation"]),
                   scheduling.worker("review-a", "review", "baton.review-a", ["review"]),
                   scheduling.worker("review-b", "review", "baton.review-b", ["review"])]
        for one, provider in zip(workers, ("claude", "claude", "codex")):
            one["provider"] = provider
        self.activate(scheduling.pool(workers=workers))
        review_stage = fixtures.stage("review", "work:one")
        review_stage["provider_diversity"] = "required"
        admitted_submit(self.jobs, fixtures.submission(jobs=[fixtures.job("one", stages=[
            fixtures.stage("implementation", "work:one"), review_stage])]))
        scheduler.reserve(self.jobs, self.attempting(self.jobs, "one/implementation"))
        self.assertEqual(scheduler.reserve(self.jobs, self.attempting(self.jobs, "one/review"))["worker_id"], "review-b")

    def test_the_allocated_workers_configured_identity_is_recorded_with_its_generation(self):
        review = self.prepare(self.REVIEWERS)
        allocation = scheduler.reserve(self.jobs, review)
        self.assertEqual(scheduler.worker_identity_of(self.jobs, allocation), self.REVIEWERS["review-codex"][1])
        self.assertIsNone(scheduler.worker_identity_of(self.jobs, None))


class AttemptIdentity(unittest.TestCase):
    def test_a_matched_provider_report_is_recorded_otherwise_unconfirmed(self):
        from baton_v12.worker_manager import model_attribution
        matched = {"outcome": "matched", "attribution": {"contributors": ["gpt-6-astra"]}}
        self.assertEqual(model_attribution.reported_identity(matched), {"confirmation": "reported", "reported": ["gpt-6-astra"]})
        for account in (None, {"outcome": "held", "attribution": {"contributors": ["gpt-6-astra"]}},
                        {"outcome": "matched", "attribution": {"contributors": []}}):
            self.assertEqual(model_attribution.reported_identity(account), {"confirmation": "unconfirmed"})

    def test_the_status_member_and_its_detail_line(self):
        from baton_v12.job_manager import projection
        from tools import job_observation
        configured = ident("openai", "astra", "gpt-6-astra", "codex-a", "review-codex")
        held = projection._worker_identity(configured, {"model_identity": {"confirmation": "reported", "reported": ["gpt-6-astra"]}})
        self.assertEqual(job_observation.worker_identity_text(held),
                         "Worker identity: openai/astra/gpt-6-astra · account codex-a · worker review-codex · reported gpt-6-astra")
        self.assertTrue(job_observation.worker_identity_text(projection._worker_identity(configured, {})).endswith("· unconfirmed"))
        self.assertTrue(job_observation.worker_identity_text(ident("anthropic", None, None, None, "w")).startswith(
            "Worker identity: anthropic/unknown/unknown · account unknown"))
        self.assertIsNone(job_observation.worker_identity_text(None))


if __name__ == "__main__":
    unittest.main()
