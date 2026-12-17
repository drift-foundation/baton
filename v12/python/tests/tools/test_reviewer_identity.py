"""05C-1 (DESIGN SCH-3b): reviewer choice ranked by worker identity. Deterministic; no live providers."""
import json
import os
import sys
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
        # 05Q (owner 2026-12-16): 1 everyday, 2 strong, 3 hard; Haiku and Luna untiered.
        cases = {"claude-fable-5[1m]": ("anthropic", "fable", 2, "claude"), "claude-fable-5-2": ("anthropic", "fable", 2, "claude"),
                 "gpt-6-astra": ("openai", "astra", 1, "codex"), "gpt-6.3-astra": ("openai", "astra", 1, "codex"),
                 "claude-opus-5-5": ("anthropic", "opus", 1, "claude"), "claude-sonnet-5-5": ("anthropic", "sonnet", 1, "claude"),
                 "gpt-6.2-sol": ("openai", "sol", 1, "codex"), "gpt-6.1-terra": ("openai", "terra", 1, "codex"),
                 "claude-haiku-5-5": ("anthropic", "haiku", None, "claude"), "gpt-6-luna": ("openai", "luna", None, "codex")}
        for model, (vendor, family, tier, provider) in cases.items():
            with self.subTest(model=model):
                entry = model_catalog.entry_of(model)
                # 05Q: the tier is the model's at its default level.
                self.assertEqual((entry["vendor"], entry["family"], model_catalog.tier_of(model, provider=provider)),
                                 (vendor, family, tier))
        self.assertEqual((model_catalog.version(), model_catalog.start_tier(), model_catalog.placed_tiers()), (2, 1, [1, 2, 3]))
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
                         ident("openai", "astra", "gpt-6-astra@medium", "codex-default", "w-1"))
        self.assertEqual(stage_execution.worker_identity(self.worker("claude-fable-5[1m]", ("claude-max",), "claude")),
                         ident("anthropic", "fable", "claude-fable-5@high", "claude-max", "w-1"))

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


class OneModelAtTwoLevelsAsReviewers(scheduling.PoolCase):
    """05Q: a model at another reasoning level is another identity (it
    differs in `model`, which is model@level), so it outranks another
    account of the author's own pair."""

    REVIEWERS = {}
    prepare = ReviewerChoice.prepare

    def test_the_other_level_outranks_another_account_at_the_authors_level(self):
        level = lambda name, lvl, account: ("codex", model_catalog.identity("codex", "gpt-6.3-astra", account, name, level=lvl))
        author = level("impl-a", None, "codex-a")
        reviewers = {"review-same-pair": level("review-same-pair", "medium", "codex-b"),
                     "review-max": level("review-max", "max", "codex-a")}
        self.assertEqual(author[1]["model"], "gpt-6.3-astra@medium")
        review = self.prepare(reviewers, author=author)
        allocation = scheduler.reserve(self.jobs, review)
        self.assertEqual(allocation["worker_id"], "review-max")
        self.assertEqual(scheduler.worker_identity_of(self.jobs, allocation)["model"], "gpt-6.3-astra@max")


class TheReasoningLevel(unittest.TestCase):
    """05Q (owner 2026-12-16): the level is checked against the SHIPPED
    per-family table; a pair's tier comes only from catalog entries."""

    def overlay(self, root, document):
        os.makedirs(os.path.join(root, "config"), exist_ok=True)
        with open(model_catalog.overlay_path(root), "w") as held:
            json.dump(dict({"schema": model_catalog.SCHEMA}, **document), held)
        return model_catalog.for_instance(root)

    def test_the_shipped_version_specific_levels_and_the_omitted_level_is_the_providers_default(self):
        """05Q review r1 finding 3: levels and defaults are per model version."""
        five = ["low", "medium", "high", "xhigh", "max"]
        cases = {("codex", "gpt-6.3-astra"): (five + ["ultra"], "medium"), ("codex", "gpt-6-astra"): (five + ["ultra"], "medium"),
                 ("claude", "claude-opus-5-5[1m]"): (five, "medium"), ("claude", "claude-fable-5-2"): (five, "medium"),
                 ("claude", "claude-fable-5"): (five, "high"), ("claude", "claude-opus-4-7"): (five, "xhigh"),
                 ("claude", "claude-opus-4-8"): (five, "high"), ("claude", "claude-sonnet-5"): (five, "high"),
                 ("claude", "claude-opus-4-6"): (["low", "medium", "high", "max"], "high"),
                 ("claude", "claude-sonnet-4-6"): (["low", "medium", "high", "max"], "high")}
        for (provider, model), (values, default) in cases.items():
            with self.subTest(model=model):
                fact = model_catalog.capability(provider, model)
                self.assertEqual((fact["values"], fact["default"]), (values, default))
                self.assertEqual(model_catalog.pair(provider, model), model_catalog.model_name(model) + "@" + default)
        self.assertIsNone(model_catalog.capability("codex", "gpt-6-luna"))
        self.assertEqual(model_catalog.pair("codex", "gpt-6-luna"), "gpt-6-luna@default")
        # Facts are matched on the provider too: a Claude fact never fits a Codex worker.
        self.assertIsNone(model_catalog.capability("codex", "claude-opus-5-5"))
        self.assertEqual(model_catalog.tier_of("gpt-6.3-astra", provider="codex"),
                         model_catalog.tier_of("gpt-6.3-astra", level="medium", provider="codex"))

    def test_the_same_model_at_two_levels_is_two_tiers_from_entries_not_rank(self):
        """05Q (owner 2026-12-16, round 3): the release's placements follow
        the ACTUAL level; an omitted level is the model version's default,
        looked up as model@that-level."""
        tier = lambda model, level, provider="claude": model_catalog.tier_of(model, level=level, provider=provider)
        self.assertEqual([tier("gpt-6.3-astra", one, "codex") for one in (None, "low", "medium", "high", "xhigh", "max", "ultra")],
                         [1, 1, 1, 1, 2, 3, 3])
        levels = ("low", "medium", "high", "xhigh", "max")
        for model in ("claude-opus-5-5", "claude-opus-5", "claude-opus-4-8", "claude-opus-4-7"):
            with self.subTest(model=model):
                self.assertEqual([tier(model, one) for one in levels], [1, 1, 2, 2, 3])
        self.assertEqual([tier("claude-opus-4-6", one) for one in ("low", "medium", "high", "max")], [1, 1, 2, 3])
        for model in ("claude-fable-5", "claude-fable-5-2"):
            with self.subTest(model=model):
                self.assertEqual([tier(model, one) for one in levels], [2, 2, 2, 3, 3])
        self.assertEqual([tier("claude-sonnet-5-5", one) for one in (None,) + levels], [1] * 6)
        self.assertEqual([tier(model, None, "codex") for model in ("gpt-6.2-sol", "gpt-6-terra")], [1, 1])
        self.assertEqual((tier("claude-haiku-5-5", None), tier("claude-haiku-5-5", "max"), tier("gpt-6-luna", None, "codex")),
                         (None, None, None))

    def test_an_omitted_level_is_tiered_as_the_versions_default_level(self):
        """Owner 2026-12-16: "it's strong because it runs at high". Opus 5.5
        defaults to medium (tier 1); Opus 4.6/4.8/5 default to high and Opus
        4.7 to xhigh (tier 2). No rule places "the default": naming the
        default level explicitly is the same pair at the same tier."""
        tier = lambda model, level=None: model_catalog.tier_of(model, level=level, provider="claude")
        defaults = {"claude-opus-5-5": ("medium", 1), "claude-opus-5": ("high", 2), "claude-opus-4-8": ("high", 2),
                    "claude-opus-4-6": ("high", 2), "claude-opus-4-7": ("xhigh", 2), "claude-fable-5": ("high", 2),
                    "claude-fable-5-2": ("medium", 2)}
        for model, (level, expected) in defaults.items():
            with self.subTest(model=model):
                self.assertEqual(model_catalog.actual_level("claude", model), level)
                self.assertEqual((tier(model), tier(model, level)), (expected, expected))
        self.assertEqual(model_catalog.identity("claude", "claude-opus-4-7", "a", "w"),
                         model_catalog.identity("claude", "claude-opus-4-7", "a", "w", level="xhigh"))
        # Every release pattern names a level or the bare model: none keys on "default".
        self.assertFalse([one["pattern"] for one in model_catalog.load()["models"] if one["pattern"].endswith("@default")])
        # An Opus version the release lists no levels for has an unknown default: untiered, never guessed.
        self.assertIsNone(model_catalog.actual_level("claude", "claude-opus-9"))
        self.assertIsNone(tier("claude-opus-9"))
        fix = model_catalog.unknown_pair_fix("claude", "claude-opus-9", None, "/inst")
        self.assertIn('{"pattern": "claude-opus-9", "vendor": "anthropic", "family": "opus", "tier": 1, "fitted_for": []}', fix)

    def test_no_pattern_keys_on_default_and_a_bare_pattern_places_every_level(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(model_catalog.CatalogRefusal) as refused:
                self.overlay(root, {"models": [
                    {"pattern": "claude-opus-9@default", "vendor": "anthropic", "family": "opus", "tier": 2, "fitted_for": []}]})
            self.assertIn('no pattern keys on "default"', str(refused.exception))
            self.assertIn('"claude-opus-9@medium"', str(refused.exception))
            self.assertIn('"claude-opus-9" to place the model at every level', str(refused.exception))
            catalog = self.overlay(root, {"models": [
                {"pattern": "claude-opus-9", "vendor": "anthropic", "family": "opus", "tier": 2, "fitted_for": []},
                {"pattern": "claude-haiku-5-5", "vendor": "anthropic", "family": "haiku", "tier": 1, "fitted_for": []}]})
            self.assertEqual(model_catalog.tier_of("claude-opus-9", catalog, provider="claude"), 2)
            self.assertEqual([model_catalog.tier_of("claude-haiku-5-5", catalog, level=one, provider="claude")
                              for one in (None, "low", "max")], [1, 1, 1])

    def test_an_inherited_start_tier_is_validated_against_the_merged_placements(self):
        """05Q review r2: an overlay that names no start_tier but re-places
        every pair of the release's start tier is refused, naming itself."""
        with tempfile.TemporaryDirectory() as root:
            moved = [dict(one, tier=2) for one in model_catalog.load()["models"] if one["tier"] == 1]
            with self.assertRaises(model_catalog.CatalogRefusal) as refused:
                self.overlay(root, {"models": moved})
            said = str(refused.exception)
            self.assertIn("sets start_tier 1, and with the overlay " + model_catalog.overlay_path(root)
                          + " that is not a tier the catalog places a model at (2, 3)", said)
            self.assertIn('set "start_tier" to one of them in ' + model_catalog.overlay_path(root), said)
            self.assertIn("`baton-v12-stack pool refresh --instance " + os.path.join(root, "instance.json") + "`", said)
            self.assertEqual(model_catalog.start_tier(self.overlay(root, {"start_tier": 2, "models": moved})), 2)

    def test_a_catalog_that_places_nothing_and_a_frozen_start_outside_the_placed_tiers_are_refused(self):
        """05Q review r3."""
        with tempfile.TemporaryDirectory() as root:
            unplaced = [dict(one, tier=None) for one in model_catalog.load()["models"]]
            with self.assertRaises(model_catalog.CatalogRefusal) as refused:
                self.overlay(root, {"models": unplaced})
            said = str(refused.exception)
            self.assertIn("places no model at any tier, so no Run could start", said)
            self.assertIn("`baton-v12-stack pool refresh --instance " + os.path.join(root, "instance.json") + "`", said)
        frozen = {"version": 2, "start_tier": 1, "tiers": [1, 2], "instance": None, "overlay": None}
        self.assertEqual(scheduler._frozen_catalog(frozen), frozen)
        for bad in (dict(frozen, tiers=[]), dict(frozen, start_tier=3), dict(frozen, tiers=[2, 3])):
            with self.subTest(bad=bad), self.assertRaises(ContractRefusal) as refused:
                scheduler._frozen_catalog(bad)
            self.assertIn("a start tier that is one of them", refused.exception.message)

    def test_no_selector_placeholder_and_the_installed_executable_in_refresh_commands(self):
        """05Q review r4 (suggestion on item 6): a refresh, check or
        recompose command is spelled with the installed executable (the
        running bundle's own when frozen) and never with `<instance.json>`;
        where Baton holds no instance path the text says so plainly."""
        from baton_v12.job_manager import cost_tier
        frozen = {"version": 2, "start_tier": 1, "tiers": [1, 2], "instance": "/inst/instance.json", "overlay": None}
        for bad, named in ((dict(frozen, tiers=[]), True), (dict(frozen, tiers=[], instance=None), False)):
            with self.subTest(named=named), self.assertRaises(ContractRefusal) as refused:
                scheduler._frozen_catalog(bad)
            said = refused.exception.message
            self.assertNotIn("<instance", said)
            if named:
                self.assertIn("catalog with `baton-v12-stack pool refresh --instance /inst/instance.json`", said)
            else:
                self.assertIn("`baton-v12-stack pool refresh --instance` followed by the path of this instance's "
                              "instance.json (no complete command can be printed: Baton holds no instance path here)", said)
        texts = [model_catalog.refresh_line(), model_catalog.unknown_model_fix("gpt-9"),
                 model_catalog.unknown_pair_fix("claude", "claude-haiku-5-5", None),
                 cost_tier.untiered_fix({"instance": None, "overlay": None}),
                 " ".join(cost_tier.empty_cause({"kind": "implementation"}, {"untiered": [], "unknown": ["w-1"], "catalog": {}},
                                                "implementation", "reference")),
                 " ".join(cost_tier.empty_cause({"kind": "implementation"}, {"start_floor": 2, "known": [1], "catalog": {}},
                                                "implementation", "reference"))]
        for said in texts:
            with self.subTest(said=said[:60]):
                self.assertNotIn("<instance", said)
                self.assertIn("no complete command can be printed", said)
        self.assertIn("config/model-catalog.json inside this instance's directory", texts[1])
        # Frozen: the running bundle's own executable, quoted, as `command_errors.installed_line` spells it.
        from tools import command_errors
        with mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(sys, "_MEIPASS", "/b", create=True), \
                mock.patch.object(sys, "executable", "/opt/baton v12/baton-v12-stack"):
            self.assertEqual(model_catalog.refresh_line("/inst"),
                             "`" + command_errors.installed_line(["pool", "refresh", "--instance", "/inst/instance.json"]) + "`")
            self.assertEqual(model_catalog.refresh_line("/inst"),
                             "`'/opt/baton v12/baton-v12-stack' pool refresh --instance /inst/instance.json`")
            self.assertIn("run `'/opt/baton v12/baton-v12-stack' pool check --instance /inst/instance.json`",
                          cost_tier.untiered_fix(frozen))
            whole = model_catalog.recompose_line("w-1", "gpt-6.3-astra", "medium", destination="/inst", role="review",
                                                 account="team", reported="gpt-6.3-astra")
            self.assertTrue(whole.startswith("`'/opt/baton v12/baton-v12-stack' pool remove-worker w-1 --instance "), whole)

    def test_recovery_text_prints_a_complete_command_or_says_which_operand_it_lacks(self):
        """05Q review r3: no placeholder commands."""
        whole = model_catalog.recompose_line("w-1", "gpt-6.3-astra", "medium", destination="/inst", role="review",
                                             account="codex-a", reported="gpt-6.3-astra")
        self.assertTrue(whole.startswith('`baton-v12-stack pool remove-worker w-1 --instance /inst/instance.json'))
        self.assertNotIn("<", whole)
        lacking = model_catalog.recompose_line("w-1", "gpt-6.3-astra", "medium", destination="/inst", role="review")
        self.assertIn("no complete command can be printed: this check does not hold its one account (--account), its "
                      "reported identity (--reported-identity)", lacking)
        self.assertNotIn("<", lacking)
        design = model_catalog.recompose_line("d-1", "gpt-6.3-astra", None, destination="/inst", role="design",
                                              account="codex-a", reported="gpt-6.3-astra")
        self.assertIn("`baton-v12-stack pool add-worker` composes only implementation and review workers", design)
        self.assertIn("with no --reasoning-level and --into a new file", design)
        self.assertNotIn("pool remove-worker d-1", design)
        self.assertNotIn("<", design)
        # A release entry of another vendor: no command with holes either.
        catalog = dict(model_catalog.load())
        with self.assertRaises(model_catalog.CatalogRefusal) as refused:
            model_catalog.resolve("codex", "claude-opus-5-5", catalog)
        self.assertIn('name a model of vendor "openai" with --model', str(refused.exception))
        self.assertNotIn("<", str(refused.exception))

    def test_a_legacy_workers_vendor_is_read_without_the_catalog_file(self):
        """05Q review r2: no catalog I/O inside a reservation, the vendor of
        a worker activated before 05C included."""
        from baton_v12.job_manager import scheduler
        self.assertEqual(model_catalog.LEGACY_PROVIDER_VENDORS, model_catalog.load()["providers"])
        with mock.patch.object(model_catalog, "load", side_effect=AssertionError("catalog read")), \
                mock.patch.object(model_catalog, "_read", side_effect=AssertionError("catalog read")):
            self.assertEqual(scheduler.identity_of({"worker_id": "w", "provider": "codex"})["vendor"], "openai")
            self.assertEqual(scheduler.identity_of({"worker_id": "w", "provider": "claude"})["vendor"], "anthropic")
            self.assertIsNone(scheduler.identity_of({"worker_id": "w"})["vendor"])

    def test_an_unsupported_level_is_refused_with_the_command_to_rerun(self):
        retry = lambda good: "`pool add-worker w --model M" + (" --reasoning-level " + good if good else "") + "`"
        with self.assertRaises(model_catalog.CatalogRefusal) as refused:
            model_catalog.check_level("codex", "gpt-6.3-astra", "huge", retry=retry)
        self.assertIn("supports low, medium, high, xhigh, max, ultra (default medium)", str(refused.exception))
        self.assertIn("`pool add-worker w --model M --reasoning-level medium`", str(refused.exception))
        # Opus 4.6 has no xhigh, and defaults to high (review r1 finding 3).
        with self.assertRaises(model_catalog.CatalogRefusal) as refused:
            model_catalog.check_level("claude", "claude-opus-4-6", "xhigh", retry=retry)
        self.assertIn("supports low, medium, high, max (default high)", str(refused.exception))
        for provider, model in (("codex", "gpt-6-luna"), ("claude", "mystery-model"), ("codex", "claude-opus-5-5")):
            with self.subTest(model=model), self.assertRaises(model_catalog.CatalogRefusal) as refused:
                model_catalog.check_level(provider, model, "high", retry=retry)
            self.assertIn("lists no reasoning levels for it", str(refused.exception))
            self.assertIn("omit --reasoning-level: `pool add-worker w --model M`", str(refused.exception))
            self.assertIn("no other fix exists", str(refused.exception))
        self.assertEqual(model_catalog.check_level("codex", "gpt-6.3-astra", "ultra"), "ultra")
        self.assertIsNone(model_catalog.check_level("codex", "gpt-6-luna", None))

    def test_activation_refuses_an_unlisted_level_with_the_workers_own_operands(self):
        worker = {"worker_id": "w-1", "role": "review", "deployment": {
            "provider_contract": {"selection": {"provider": "codex", "requested_model": "gpt-6.3-astra", "reasoning_level": "huge",
                                                "reported_identity": "gpt-6.3-astra"}},
            "credential_profile": {"0": {"provider": "operator-file", "reference": "codex-a"}}}}
        with self.assertRaises(model_catalog.CatalogRefusal) as refused:
            stage_execution.worker_identity(worker, None, "/inst")
        said = str(refused.exception)
        self.assertIn('`baton-v12-stack pool remove-worker w-1 --instance /inst/instance.json --request-id "$(uuidgen)"`', said)
        self.assertIn('pool add-worker w-1 --instance /inst/instance.json --request-id "$(uuidgen)" --role review --account '
                      'codex-a --model gpt-6.3-astra --reported-identity gpt-6.3-astra --reasoning-level medium`', said)

    def test_an_overlay_relabelling_a_family_cannot_grant_a_level(self):
        """05Q review r1 finding 4: capabilities come from provider/model facts."""
        with tempfile.TemporaryDirectory() as root:
            catalog = self.overlay(root, {"models": [
                {"pattern": "gpt-6-luna", "vendor": "openai", "family": "astra", "tier": 1, "fitted_for": []}]})
            with self.assertRaisesRegex(model_catalog.CatalogRefusal, "lists no reasoning levels"):
                model_catalog.check_level("codex", "gpt-6-luna", "max", catalog)
            # And a pair entry naming another vendor is refused like the model's own entry.
            catalog = self.overlay(root, {"models": [
                {"pattern": "gpt-6.3-astra@max", "vendor": "anthropic", "family": "astra", "tier": 3, "fitted_for": []}]})
            with self.assertRaisesRegex(model_catalog.CatalogRefusal, "vendor is not overridable"):
                model_catalog.resolve_pair("codex", "gpt-6.3-astra", "max", catalog)

    def test_an_unlisted_pair_is_untiered_with_the_overlay_entry_that_places_it(self):
        fix = model_catalog.unknown_pair_fix("claude", "claude-haiku-5-5", None, "/inst")
        self.assertIn("place claude-haiku-5-5@medium at a tier", fix)
        self.assertIn('{"pattern": "claude-haiku-5-5@medium", "vendor": "anthropic", "family": "haiku", "tier": 1, '
                      '"fitted_for": []}', fix)
        self.assertIn("(tiers placed: 1, 2, 3)", fix)
        self.assertIn("/inst/config/model-catalog.json", fix)
        self.assertIn("`baton-v12-stack pool refresh --instance /inst/instance.json`", fix)

    def test_the_overlay_places_pairs_interleaving_across_models_and_sets_the_start_tier(self):
        with tempfile.TemporaryDirectory() as root:
            catalog = self.overlay(root, {"start_tier": 2, "models": [
                {"pattern": "gpt-6-astra@max", "vendor": "openai", "family": "astra", "tier": 1, "fitted_for": []},
                {"pattern": "claude-opus-5-5@max", "vendor": "anthropic", "family": "opus", "tier": 5, "fitted_for": []}]})
            # gpt-6-astra at its highest level shares a tier with gpt-6.3-astra at medium.
            self.assertEqual(model_catalog.tier_of("gpt-6-astra", catalog, level="max", provider="codex"),
                             model_catalog.tier_of("gpt-6.3-astra", catalog, level="medium", provider="codex"))
            self.assertEqual(model_catalog.tier_of("gpt-6.3-astra", catalog, level="max", provider="codex"), 3)
            # An overlay tier above the release's top is kept, never clamped (review r1 finding 2).
            self.assertEqual(model_catalog.tier_of("claude-opus-5-5", catalog, level="max", provider="claude"), 5)
            self.assertEqual((model_catalog.start_tier(catalog), model_catalog.top_tier(catalog)), (2, 5))
            self.assertEqual(model_catalog.frozen(catalog, root), {
                "version": 2, "start_tier": 2, "tiers": [1, 2, 3, 5], "instance": os.path.join(root, "instance.json"),
                "overlay": model_catalog.overlay_path(root)})
            self.assertEqual(model_catalog.start_tier(), 1)

    def test_an_overlay_tier_0_works_and_is_not_the_start(self):
        """05Q (owner 2026-12-16): room for a cheaper tier 0 below everyday."""
        with tempfile.TemporaryDirectory() as root:
            catalog = self.overlay(root, {"models": [
                {"pattern": "claude-haiku-*", "vendor": "anthropic", "family": "haiku", "tier": 0, "fitted_for": []}]})
            self.assertEqual(model_catalog.tier_of("claude-haiku-5-5", catalog, provider="claude"), 0)
            self.assertEqual((model_catalog.placed_tiers(catalog), model_catalog.start_tier(catalog)), ([0, 1, 2, 3], 1))
            catalog = self.overlay(root, {"start_tier": 0, "models": [
                {"pattern": "claude-haiku-*", "vendor": "anthropic", "family": "haiku", "tier": 0, "fitted_for": []}]})
            self.assertEqual(model_catalog.start_tier(catalog), 0)

    def test_the_overlay_may_not_change_the_shipped_levels_or_version(self):
        with tempfile.TemporaryDirectory() as root:
            for key, value in (("levels", []), ("version", 3)):
                with self.subTest(key=key), self.assertRaisesRegex(
                        model_catalog.CatalogRefusal, 'remove "' + key + '" from .*pool refresh --instance '
                        + os.path.join(root, "instance.json")):
                    self.overlay(root, {key: value, "models": []})

    def test_a_malformed_pair_pattern_or_start_tier_is_refused_never_substituted(self):
        """05Q review r1 finding 2: null or unplaced start tiers refuse."""
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(model_catalog.CatalogRefusal, "not MODEL or MODEL@LEVEL"):
                self.overlay(root, {"models": [{"pattern": "gpt-6-astra@", "vendor": "openai", "family": "astra", "tier": 3}]})
        for start in (None, -1, 4, "1"):
            with self.subTest(start=start), tempfile.TemporaryDirectory() as root:
                with self.assertRaisesRegex(model_catalog.CatalogRefusal, "start_tier .* not a tier the catalog places a model "
                                            "at \\(1, 2, 3\\)"):
                    self.overlay(root, {"start_tier": start, "models": []})
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(model_catalog.CatalogRefusal, "malformed entry"):
                self.overlay(root, {"models": [{"pattern": "x", "vendor": "openai", "family": "x", "tier": -1}]})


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

    def test_status_and_detail_say_the_model_at_its_level_and_the_start_tier(self):
        """05Q: attempt detail, the status summary and the TUI cell."""
        from tools import job_observation
        configured = model_catalog.identity("codex", "gpt-6.3-astra", "codex-a", "impl-max", level="max")
        self.assertTrue(job_observation.worker_identity_text(configured).startswith(
            "Worker identity: openai/astra/gpt-6.3-astra@max · account codex-a"))
        job = {"cost_tier": {"start": 1, "start_reason": "start", "current": 3, "escalated": True, "catalog_version": 2,
                             "model": "gpt-6.3-astra@max", "level_basis": "configured", "history": []}}
        self.assertIn("cost tier 3 hard (started at 1 everyday, start) on gpt-6.3-astra@max (configured level, not "
                      "confirmed)", job_observation.tier_summary(job))
        self.assertEqual(job_observation.tier_cell(job), "1→3↑ gpt-6.3-astra@max")
        steady = {"cost_tier": {"start": 1, "start_reason": "start", "current": 1, "escalated": False, "catalog_version": 2,
                                "model": "gpt-6.3-astra@medium", "level_basis": "provider-default", "history": []}}
        self.assertEqual(job_observation.tier_cell(steady), "1 gpt-6.3-astra@medium")
        self.assertIn("(provider default level, not confirmed)", job_observation.tier_summary(steady))
        self.assertIn("1 everyday, 2 strong, 3 hard", job_observation.TIER_LEGEND)


if __name__ == "__main__":
    unittest.main()
