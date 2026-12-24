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
        # 084T (owner 2026-12-21): the catalog gives identity only; it places no model at any tier.
        cases = {"claude-fable-5[1m]": ("anthropic", "fable"), "claude-fable-5-2": ("anthropic", "fable"),
                 "gpt-6-astra": ("openai", "astra"), "gpt-6.3-astra": ("openai", "astra"),
                 "claude-opus-5-5": ("anthropic", "opus"), "claude-sonnet-5-5": ("anthropic", "sonnet"),
                 "gpt-6.2-sol": ("openai", "sol"), "gpt-6.1-terra": ("openai", "terra"),
                 "claude-haiku-5-5": ("anthropic", "haiku"), "gpt-6-luna": ("openai", "luna")}
        for model, (vendor, family) in cases.items():
            with self.subTest(model=model):
                entry = model_catalog.entry_of(model)
                self.assertEqual((entry["vendor"], entry["family"]), (vendor, family))
        self.assertEqual((model_catalog.version(), model_catalog.start_tier()), (2, 1))
        self.assertFalse([one for one in model_catalog.load()["models"] if "tier" in one])
        for gone in ("tier_of", "placed_tiers", "top_tier", "pair_entry", "unknown_pair_fix"):
            self.assertFalse(hasattr(model_catalog, gone), gone)
        self.assertIsNone(model_catalog.entry_of("mystery-model"))
        self.assertEqual(model_catalog.model_name("claude-fable-5[1m]"), "claude-fable-5")

    def test_the_first_matching_entry_wins_and_an_unknown_model_keeps_only_the_providers_vendor(self):
        catalog = {"schema": model_catalog.SCHEMA, "providers": {"codex": "openai"}, "models": [
            {"pattern": "gpt-*", "vendor": "openai", "family": "first", "tier": 1, "fitted_for": []},
            {"pattern": "gpt-6*", "vendor": "openai", "family": "second", "tier": 2, "fitted_for": []}]}
        self.assertEqual(model_catalog.entry_of("gpt-6-astra", catalog)["family"], "first")
        # 06D: an unknown model keeps its model@level as configured; only its family is unknown.
        self.assertEqual(model_catalog.identity("codex", "mystery", "acct", "w", catalog, level="high"),
                         ident("openai", None, "mystery@high", "acct", "w"))

    def test_a_malformed_catalog_is_a_refusal_naming_the_file(self):
        with tempfile.TemporaryDirectory() as root:
            place = os.path.join(root, "catalog.json")
            with open(place, "w") as held:
                json.dump({"schema": model_catalog.SCHEMA, "models": [{"pattern": "x", "tier": 0}]}, held)
            with self.assertRaisesRegex(model_catalog.CatalogRefusal, "catalog.json has a malformed entry"):
                model_catalog.load(place)


class TheActivatedIdentity(unittest.TestCase):
    def worker(self, model, references=("codex-default",), provider="codex", level=None):
        return {"worker_id": "w-1", "role": "review", "deployment": {
            "provider_contract": {"selection": dict({"provider": provider, "requested_model": model},
                                                    **({"reasoning_level": level} if level else {}))},
            "credential_profile": {str(index): {"provider": "operator-file", "reference": one} for index, one in enumerate(references)}}}

    def test_identity_comes_from_the_catalog_and_the_account_from_the_credential_source(self):
        self.assertEqual(stage_execution.worker_identity(self.worker("gpt-6-astra", level="medium")),
                         ident("openai", "astra", "gpt-6-astra@medium", "codex-default", "w-1"))
        self.assertEqual(stage_execution.worker_identity(self.worker("claude-fable-5[1m]", ("claude-max",), "claude", "high")),
                         ident("anthropic", "fable", "claude-fable-5@high", "claude-max", "w-1"))
        # 06D: a worker naming no level is model@unknown, never a catalog default.
        self.assertEqual(stage_execution.worker_identity(self.worker("gpt-6-astra"))["model"], "gpt-6-astra@unknown")

    def test_an_unknown_model_has_an_unknown_family_and_model(self):
        self.assertEqual(stage_execution.worker_identity(self.worker("mystery", level="high")),
                         ident("openai", None, "mystery@high", "codex-default", "w-1"))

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

    def test_an_other_vendor_implementer_outranks_a_same_vendor_reviewer(self):
        """084L3 review r2 item 9 (owner Round 13): with no tier map, another
        vendor is preferred over the configured lane (`scheduler.home_lane`
        ranks after SCH-3b), so an available Codex implementation worker
        reviews a Claude author's work before a Claude review worker does."""
        author = scheduling.worker("impl-a", "implementation", "baton.impl-a", ["implementation"])
        author["provider"], author["identity"] = ("claude", ident("anthropic", "fable", "claude-fable-5", "max-1", "impl-a"))
        codex = scheduling.worker("impl-codex", "implementation", "baton.impl-codex", ["implementation"])
        codex["provider"], codex["identity"] = ("codex", ident("openai", "astra", "gpt-6-astra", "codex-a", "impl-codex"))
        fable = scheduling.worker("review-fable", "review", "baton.review-fable", ["review"])
        fable["provider"], fable["identity"] = self.REVIEWERS["review-fable"]
        self.activate(scheduling.pool(workers=[author, codex, fable]))
        admitted_submit(self.jobs, fixtures.submission(jobs=[fixtures.job("one", stages=[
            fixtures.stage("implementation", "work:one"), fixtures.stage("review", "work:one")])]))
        impl = self.attempting(self.jobs, "one/implementation")
        self.assertEqual(scheduler.reserve(self.jobs, impl, excluded={"worker_ids": ["impl-codex"]})["worker_id"], "impl-a")
        scheduler.release(self.jobs, impl["attempt_id"], "completed")
        self.assertEqual(scheduler.reserve(self.jobs, self.attempting(self.jobs, "one/review"))["worker_id"], "impl-codex")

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
        # 083: with the worker's provider, so a phase's detail names it.
        self.assertEqual(scheduler.worker_identity_of(self.jobs, allocation), dict(self.REVIEWERS["review-codex"][1], provider="codex"))
        self.assertIsNone(scheduler.worker_identity_of(self.jobs, None))


class OneModelAtTwoLevelsAsReviewers(scheduling.PoolCase):
    """05Q: a model at another reasoning level is another identity (it
    differs in `model`, which is model@level), so it outranks another
    account of the author's own pair."""

    REVIEWERS = {}
    prepare = ReviewerChoice.prepare

    def test_the_other_level_outranks_another_account_at_the_authors_level(self):
        level = lambda name, lvl, account: ("codex", model_catalog.identity("codex", "gpt-6.3-astra", account, name, level=lvl))
        author = level("impl-a", "medium", "codex-a")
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

    def test_the_shipped_version_specific_level_facts_and_an_omitted_level_is_unknown(self):
        """05Q review r1 finding 3: level facts are per model version; 06D:
        they are evidence only, and a pair without a level is model@unknown."""
        five = ["low", "medium", "high", "xhigh", "max"]
        cases = {("codex", "gpt-6.3-astra"): (five + ["ultra"], "medium"), ("codex", "gpt-6-astra"): (five + ["ultra"], "medium"),
                 ("claude", "claude-opus-5-5[1m]"): (five, "medium"),
                 ("claude", "claude-opus-5-6"): (five, "medium"), ("codex", "gpt-6.2-astra"): (five + ["ultra"], "medium"),
                 ("codex", "gpt-6.2-sol"): (five + ["ultra"], "low"), ("claude", "claude-fable-5-2"): (five, "medium"),
                 ("claude", "claude-fable-5"): (five, "high"), ("claude", "claude-opus-4-7"): (five, "xhigh"),
                 ("claude", "claude-opus-4-8"): (five, "high"), ("claude", "claude-sonnet-5"): (five, "high"),
                 ("claude", "claude-opus-4-6"): (["low", "medium", "high", "max"], "high"),
                 ("claude", "claude-sonnet-4-6"): (["low", "medium", "high", "max"], "high")}
        for (provider, model), (values, default) in cases.items():
            with self.subTest(model=model):
                fact = model_catalog.capability(provider, model)
                self.assertEqual((fact["values"], fact["default"]), (values, default))
                self.assertEqual(model_catalog.pair(provider, model), model_catalog.model_name(model) + "@unknown")
        self.assertIsNone(model_catalog.capability("codex", "gpt-6-luna"))
        self.assertEqual(model_catalog.pair("codex", "gpt-6-luna"), "gpt-6-luna@unknown")
        # Facts are matched on the provider too: a Claude fact never fits a Codex worker.
        self.assertIsNone(model_catalog.capability("codex", "claude-opus-5-5"))

    def test_the_tier_map_not_the_catalog_names_each_tiers_model_at_its_level(self):
        """084T (owner 2026-12-21): any model@level in the tier map is passed through as stated; one model at two
        levels is two entries, chosen by the map and never by a level's rank. 084B2b (owner Round 13 decision 2): a
        stage's tier is a floor -- an unmapped tier runs the nearest mapped one above it, and none above is None."""
        held = {"codex": {"1": {"model": "gpt-6.3-astra", "level": "medium", "reported_identity": "gpt-6.3-astra"},
                          "3": {"model": "gpt-6.3-astra", "level": "ultra", "reported_identity": "gpt-6.3-astra"}},
                "gemini": {"0": {"model": "gemini-9", "level": "fast", "reported_identity": "gemini-9"}}}
        self.assertEqual(model_catalog.owned_tier_map(held), held)
        self.assertEqual(model_catalog.map_tiers(held), [0, 1, 3])
        self.assertEqual([(one or {}).get("reasoning_level") for one in
                          (model_catalog.tier_selection(held, "codex", tier) for tier in (0, 1, 2, 3, 4))],
                         ["medium", "medium", "ultra", "ultra", None])
        # A third provider needs only its adapter: nothing here lists providers, and tier 0 is a tier.
        self.assertEqual(model_catalog.tier_selection(held, "gemini", 0)["requested_model"], "gemini-9")
        for bad in ({"Codex": held["codex"]}, {"codex": {"one": held["codex"]["1"]}}, {"codex": {"1": {"model": "x"}}},
                    {"codex": {}}, {"codex": {"01": held["codex"]["1"]}}):
            with self.subTest(bad=bad), self.assertRaisesRegex(model_catalog.CatalogRefusal, "pool set-tier <provider>"):
                model_catalog.owned_tier_map(bad)

    def test_an_omitted_level_is_unknown_whatever_the_level_facts_say(self):
        """06D (owner 2026-12-18): no catalog default is substituted for a level a worker does not name."""
        for model in ("claude-opus-5-5", "claude-opus-5", "claude-opus-4-7", "claude-fable-5-2"):
            with self.subTest(model=model):
                self.assertEqual(model_catalog.identity("claude", model, "a", "w")["model"], model + "@unknown")
        # No release pattern keys on "default".
        self.assertFalse([one["pattern"] for one in model_catalog.load()["models"] if one["pattern"].endswith("@default")])

    def test_no_pattern_keys_on_default_and_an_overlay_entrys_tier_is_no_longer_read(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(model_catalog.CatalogRefusal) as refused:
                self.overlay(root, {"models": [
                    {"pattern": "claude-opus-9@default", "vendor": "anthropic", "family": "opus", "tier": 2, "fitted_for": []}]})
            self.assertIn('no pattern keys on "default"', str(refused.exception))
            self.assertIn('"claude-opus-9@medium"', str(refused.exception))
            self.assertIn('"claude-opus-9" for every level', str(refused.exception))
            catalog = self.overlay(root, {"models": [
                {"pattern": "claude-opus-9", "vendor": "anthropic", "family": "opus", "tier": 2, "fitted_for": []},
                {"pattern": "claude-mini-*", "vendor": "anthropic", "family": "mini", "fitted_for": []}]})
            self.assertEqual(model_catalog.entry_of("claude-opus-9", catalog)["family"], "opus")
            self.assertEqual(model_catalog.entry_of("claude-mini-1", catalog)["family"], "mini")
            self.assertEqual(model_catalog.frozen(catalog, root)["tiers"], [])

    def test_a_start_tier_need_not_be_a_tier_any_map_serves(self):
        """Owner 2026-12-21: readiness asks only whether the installed templates run; the start tier is the Job
        default, any non-negative integer, also when no map serves it (the up-front checks say so)."""
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(model_catalog.start_tier(self.overlay(root, {"start_tier": 4, "models": []})), 4)
            unplaced = [dict(one, tier=None) for one in model_catalog.load()["models"]]
            self.assertEqual(model_catalog.start_tier(self.overlay(root, {"models": unplaced})), 1)
        frozen = {"version": 2, "start_tier": 3, "tiers": [], "instance": None, "overlay": None}
        self.assertEqual(scheduler._frozen_catalog(frozen), frozen)
        held = {"claude": {"1": {"model": "m", "level": "high", "reported_identity": "m"}}}
        mapped = dict(frozen, tiers=[1], tier_map=held)
        self.assertEqual(scheduler._frozen_catalog(mapped), mapped)
        for bad in (dict(mapped, tiers=[]), dict(mapped, tiers=[1, 2]), dict(frozen, start_tier=-1)):
            with self.subTest(bad=bad), self.assertRaises(ContractRefusal) as refused:
                scheduler._frozen_catalog(bad)
            self.assertIn("the tiers its tier map serves", refused.exception.message)

    def test_no_selector_placeholder_and_the_installed_executable_in_refresh_commands(self):
        """05Q review r4 (suggestion on item 6): a refresh, check or
        recompose command is spelled with the installed executable (the
        running bundle's own when frozen) and never with `<instance.json>`;
        where Baton holds no instance path the text says so plainly."""
        from baton_v12.job_manager import cost_tier
        held = {"claude": {"1": {"model": "m", "level": "high", "reported_identity": "m"}}}
        frozen = {"version": 2, "start_tier": 1, "tiers": [1], "instance": "/inst/instance.json", "overlay": None,
                  "tier_map": held}
        for bad, named in ((dict(frozen, tiers=[]), True), (dict(frozen, tiers=[], instance=None), False)):
            with self.subTest(named=named), self.assertRaises(ContractRefusal) as refused:
                scheduler._frozen_catalog(bad)
            said = refused.exception.message
            self.assertNotIn("<instance", said)
            if named:
                self.assertIn("tier map with `baton-v12-stack pool refresh --instance /inst/instance.json`", said)
            else:
                self.assertIn("`baton-v12-stack pool refresh --instance` followed by the path of this instance's "
                              "instance.json (no complete command can be printed: Baton holds no instance path here)", said)
        # R144 (review r2 #9): `empty_cause` is prose only; its commands travel as the DECISION's exits
        # (`empty_exits`), each of which, with no instance path, says so plainly in place of a command.
        tiering = {"infeasible": "stage x", "catalog": {}}
        prose = " ".join(cost_tier.empty_cause({"kind": "implementation"}, tiering, "implementation", "reference"))
        self.assertNotIn("<instance", prose)
        self.assertNotIn("`", prose)
        commandless = [one["text"] for one in cost_tier.empty_exits(tiering) if one["command"] is None
                       and "pool add-worker" not in one["text"]]
        self.assertEqual(len(commandless), 3, commandless)
        texts = [model_catalog.refresh_line(), model_catalog.unknown_model_fix("gpt-9"),
                 cost_tier.untiered_fix({"instance": None, "overlay": None}), *commandless]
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
            self.assertIn("(`'/opt/baton v12/baton-v12-stack' pool set-tier --instance /inst/instance.json` prints",
                          cost_tier.untiered_fix(frozen))

    def test_a_release_entry_of_another_vendor_is_refused_without_a_command_with_holes(self):
        """05Q review r3: no placeholder commands."""
        catalog = dict(model_catalog.load())
        with self.assertRaises(model_catalog.CatalogRefusal) as refused:
            model_catalog.resolve("codex", "claude-opus-5-5", catalog)
        # 09Y: a worker names no model, so the fix is no `--model`: compose it again without the recorded one.
        self.assertIn("compose this worker again without its recorded model", str(refused.exception))
        self.assertNotIn("--model", str(refused.exception))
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

    def test_no_level_is_validated_against_the_catalog(self):
        """06D (owner 2026-12-18): the provider CLI is the level's authority;
        activation and identity accept any level, listed or not, for a
        known or unknown model, and the identity names the pair as given."""
        self.assertFalse(hasattr(model_catalog, "check_level"))
        for provider, model, level in (("codex", "gpt-6.3-astra", "huge"), ("codex", "gpt-6.3-astra", "persistent"),
                                       ("claude", "claude-opus-4-6", "xhigh"), ("codex", "gpt-6-luna", "max")):
            with self.subTest(model=model, level=level):
                worker = {"worker_id": "w-1", "role": "review", "deployment": {
                    "provider_contract": {"selection": {"provider": provider, "requested_model": model,
                                                        "reasoning_level": level, "reported_identity": model}},
                    "credential_profile": {"0": {"provider": "operator-file", "reference": provider + "-a"}}}}
                held = stage_execution.worker_identity(worker, None, "/inst")
                self.assertIn(held["model"], (model + "@" + level, None))

    def test_a_pair_entry_naming_another_vendor_is_refused(self):
        """05Q review r1 finding 4: the entry tiering a pair is vendor-checked like the model's own entry."""
        with tempfile.TemporaryDirectory() as root:
            catalog = self.overlay(root, {"models": [
                {"pattern": "gpt-6.3-astra@max", "vendor": "anthropic", "family": "astra", "tier": 3, "fitted_for": []}]})
            with self.assertRaisesRegex(model_catalog.CatalogRefusal, "vendor is not overridable"):
                model_catalog.resolve_pair("codex", "gpt-6.3-astra", "max", catalog)

    def test_the_overlay_sets_the_start_tier_and_the_pool_freezes_the_tier_map_with_it(self):
        held = {"claude": {"2": {"model": "claude-opus-5-5", "level": "max", "reported_identity": "claude-opus-5-5"}},
                "codex": {"5": {"model": "gpt-6-astra", "level": "max", "reported_identity": "gpt-6-astra"}}}
        with tempfile.TemporaryDirectory() as root:
            catalog = self.overlay(root, {"start_tier": 2, "models": []})
            self.assertEqual(model_catalog.frozen(catalog, root, held), {
                "version": 2, "start_tier": 2, "tiers": [2, 5], "instance": os.path.join(root, "instance.json"),
                "overlay": model_catalog.overlay_path(root), "tier_map": held})
            # An empty map freezes none: such a generation applies no selection.
            self.assertNotIn("tier_map", model_catalog.frozen(catalog, root, {}))
            self.assertEqual(model_catalog.start_tier(), 1)

    def test_the_overlay_may_not_change_the_shipped_levels_or_version(self):
        with tempfile.TemporaryDirectory() as root:
            for key, value in (("levels", []), ("version", 3)):
                with self.subTest(key=key), self.assertRaisesRegex(
                        model_catalog.CatalogRefusal, 'remove "' + key + '" from .*pool refresh --instance '
                        + os.path.join(root, "instance.json")):
                    self.overlay(root, {key: value, "models": []})

    def test_a_malformed_pair_pattern_or_start_tier_is_refused_never_substituted(self):
        """05Q review r1 finding 2: a start tier that is no tier refuses; 084T: any non-negative integer is one."""
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(model_catalog.CatalogRefusal, "not MODEL or MODEL@LEVEL"):
                self.overlay(root, {"models": [{"pattern": "gpt-6-astra@", "vendor": "openai", "family": "astra", "tier": 3}]})
        for start in (None, -1, "1"):
            with self.subTest(start=start), tempfile.TemporaryDirectory() as root:
                with self.assertRaisesRegex(model_catalog.CatalogRefusal, "start_tier .*, which is not a tier"):
                    self.overlay(root, {"start_tier": start, "models": []})
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(model_catalog.CatalogRefusal, "malformed entry"):
                self.overlay(root, {"models": [{"pattern": "x", "vendor": "openai", "family": "x", "tier": -1}]})


class AttemptIdentity(unittest.TestCase):
    def test_a_matched_provider_report_is_recorded_otherwise_unconfirmed(self):
        from baton_v12.worker_manager import model_attribution
        matched = {"outcome": "matched", "attribution": {"contributors": ["gpt-6-astra"]}}
        self.assertEqual(model_attribution.reported_identity(matched), {"confirmation": "reported", "reported": ["gpt-6-astra"]})
        for account in ({"outcome": "held", "attribution": {"contributors": ["gpt-6-astra"]}},
                        {"outcome": "matched", "attribution": {"contributors": []}}):
            self.assertEqual(model_attribution.reported_identity(account), {"confirmation": "unconfirmed"})
        # 08A (PushCoin D50, review r1): no frozen assessment yet is the producer's pending text for the attempt's
        # record, not unconfirmed; an attempt that started with no provider selection is unconfirmed.
        cases = [(None, "not-started"), ({"execution_runtime": "start-requested", "output": "open"}, "not-started"),
                 ({"execution_runtime": "running", "output": "open"}, "running"),
                 ({"execution_runtime": "running", "output": "frozen"}, "handed-in"),
                 ({"execution_runtime": "destroyed", "output": "sealed"}, "handed-in"),
                 ({"execution_runtime": "destroyed", "output": "open"}, "ended"),
                 ({"execution_runtime": "uncertain", "output": "discarded"}, "ended")]
        for row, state in cases:
            confirmation, text = model_attribution.AWAITING[state]
            self.assertEqual(model_attribution.reported_identity(None, row), {"confirmation": confirmation, "text": text}, row)
        self.assertEqual(model_attribution.AWAITING["ended"][0], "unconfirmed")
        self.assertEqual(model_attribution.reported_identity(None, {"execution_runtime": "running", "output": "open"},
                                                             selected=False), {"confirmation": "unconfirmed"})
        self.assertEqual(model_attribution.reported_identity(None, None, selected=False)["confirmation"], "pending")

    def test_08A_the_identity_line_prints_the_producers_pending_text_carried_in_the_document(self):
        """08A (D50, review r1 items 5, 7): an allocated worker with no attempt runtime yet is pending (the provider
        has not started), not unconfirmed; the reader prints the `text` the document carries and spells none."""
        from baton_v12.job_manager import projection
        from baton_v12.worker_manager import model_attribution
        from tools import job_observation
        configured = ident("openai", "astra", "gpt-6-astra", "codex-a", "review-codex")
        for runtime in ({}, None):
            line = job_observation.worker_identity_text(projection._worker_identity(configured, runtime))
            self.assertTrue(line.endswith("· " + model_attribution.AWAITING["not-started"][1]), line)
        started = projection._worker_identity(configured, {"execution_runtime": "running"})   # ran with no selection
        self.assertTrue(job_observation.worker_identity_text(started).endswith("· unconfirmed"))
        waiting = projection._worker_identity(configured, {"execution_runtime": "start-requested"})
        self.assertTrue(job_observation.worker_identity_text(waiting).endswith("· " + model_attribution.AWAITING["not-started"][1]))
        carried = projection._worker_identity(configured, {"model_identity": {"confirmation": "pending", "text": "pending: X"}})
        self.assertTrue(job_observation.worker_identity_text(carried).endswith("· pending: X"))
        from pathlib import Path
        source = Path(job_observation.__file__).read_text()
        self.assertEqual([text for _, text in model_attribution.AWAITING.values() if text in source], [])

    def test_the_status_member_and_its_detail_line(self):
        from baton_v12.job_manager import projection
        from tools import job_observation
        configured = ident("openai", "astra", "gpt-6-astra", "codex-a", "review-codex")
        held = projection._worker_identity(configured, {"model_identity": {"confirmation": "reported", "reported": ["gpt-6-astra"]}})
        self.assertEqual(job_observation.worker_identity_text(held),
                         "Worker identity: openai/astra/gpt-6-astra · account codex-a · worker review-codex · reported gpt-6-astra")
        self.assertTrue(job_observation.worker_identity_text(dict(configured, confirmation="unconfirmed")).endswith("· unconfirmed"))
        self.assertTrue(job_observation.worker_identity_text(ident("anthropic", None, None, None, "w")).startswith(
            "Worker identity: anthropic/unknown/unknown · account unknown"))
        self.assertIsNone(job_observation.worker_identity_text(None))

    def test_status_and_detail_say_the_model_at_its_level_and_the_start_tier(self):
        """05Q: attempt detail, the status summary and the TUI cell."""
        from tools import job_observation
        configured = model_catalog.identity("codex", "gpt-6.3-astra", "codex-a", "impl-max", level="max")
        self.assertTrue(job_observation.worker_identity_text(configured).startswith(
            "Worker identity: openai/astra/gpt-6.3-astra@max · account codex-a"))
        job = {"cost_tier": {"start": 1, "start_reason": "start", "current": 3, "catalog_version": 2,
                             "model": "gpt-6.3-astra@max", "level_basis": "configured", "history": []}}
        # 083 (owner 2026-12-20): the Job's tier, never beside one phase's model.
        self.assertIn("; cost tier 3 hard (started at 1 everyday, start)", job_observation.tier_summary(job))
        self.assertNotIn("gpt-6.3-astra", job_observation.tier_summary(job))
        self.assertEqual(job_observation.tier_cell(job), "3")
        steady = {"cost_tier": {"start": 1, "start_reason": "start", "current": 1, "catalog_version": 2,
                                "model": "gpt-6.3-astra@medium", "level_basis": "provider-default", "history": []}}
        self.assertEqual(job_observation.tier_cell(steady), "1")
        self.assertIn("1 everyday, 2 strong, 3 hard", job_observation.TIER_LEGEND)
        self.assertNotIn("model@level of its latest implementation", job_observation.TIER_LEGEND)

    def test_the_detail_names_each_phases_worker_provider_and_model_at_level(self):
        """083 (owner 2026-12-20): per phase, under its shared label, the worker that last served it."""
        from tools import job_observation
        opus = dict(model_catalog.identity("claude", "claude-opus-5-5", "max-1", "impl-a", level="medium"), provider="claude")
        astra = dict(model_catalog.identity("codex", "gpt-6.3-astra", "codex-a", "review-a", level="medium"), provider="codex")
        self.assertEqual(job_observation.phase_worker_text({"served_by": opus}), "claude claude-opus-5-5@medium")
        # The worker that last served the phase is kept after its attempt ended (no current worker_identity).
        self.assertEqual(job_observation.phase_worker_text({"served_by": astra, "worker_identity": None}),
                         "codex gpt-6.3-astra@medium")
        # A worker whose generation names no provider is named by its vendor.
        self.assertEqual(job_observation.phase_worker_text({"served_by": {"vendor": "openai", "model": None}}),
                         "openai unknown model")
        self.assertIsNone(job_observation.phase_worker_text({}))
        # Review r1 K: two named MANUAL phases of one role stay apart: the label is the phase view's own.
        phases = [{"phase_label": "Draft · research", "served_by": "claude claude-opus-5-5@medium"},
                  {"phase_label": "Survey · research", "served_by": "codex gpt-6.3-astra@medium"},
                  {"phase_label": "review (role)"}]
        self.assertEqual(job_observation.phase_workers(phases),
                         "Workers: Draft · research claude claude-opus-5-5@medium; Survey · research codex gpt-6.3-astra@medium")
        self.assertIsNone(job_observation.phase_workers([{"phase_label": "review (role)"}]))

if __name__ == "__main__":
    unittest.main()
