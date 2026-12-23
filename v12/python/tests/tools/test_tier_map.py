"""084B1a (DESIGN SCH-1c tier map; owner rulings O6, O11 and 2026-12-21): `pool set-tier`.

A minimal instance selector under this case's own disk-backed root (no store, service, engine or provider). `pool
set-tier PROVIDER TIER MODEL@LEVEL --reported-identity ID --instance I` sets or replaces one entry of the instance's
tier map (`tier_map` in config/pool.json), `PROVIDER TIER --remove` removes one, `--instance` alone prints the map.
Any model@level is passed through as stated: the model catalog gates nothing (a hint at most). A change needs the
stack stopped; the same entry again, or removing an absent one, changes nothing. Every refusal changes nothing and
names a command that parses through the installed router.
"""
import io
import json
import pathlib
import tempfile
import unittest
from unittest import mock

from baton_v12.job_manager import model_catalog
from tests.manager import disk_roots
# THE MODULE AND NOT ITS CLASSES: a module-level case class would be collected here too.
from tests.tools import test_pool_apply as pool_cases
from tools import command_errors, instance, pool, pool_apply, stack


class TierMap(unittest.TestCase):
    def setUp(self):
        self.root = pathlib.Path(tempfile.mkdtemp(prefix="tier-map-", dir=disk_roots.disk_backed_root()))
        self.addCleanup(disk_roots.remove_owned_root, str(self.root))
        destination = self.root / "instance"
        destination.mkdir()
        self.selector = instance.layout(str(destination))["instance"]
        pathlib.Path(self.selector).write_text(json.dumps(instance.emit(
            str(destination), authority_uuid="0" * 32, identity={"build": "fixture"},
            runtime={"files": 1, "digest": "sha256:" + "0" * 64})))
        self.settings = destination / "config" / pool_apply.SETTINGS

    def pool(self, *argv):
        said = io.StringIO()
        try:
            code = pool.main(["set-tier", *argv, "--instance", self.selector], stream=said)
        except SystemExit as exit:
            code = exit.code
        return code, said.getvalue()

    def held(self):
        return pool_apply.tier_map_of(self.settings.parent.parent)

    def state(self):
        return self.settings.read_bytes() if self.settings.exists() else None

    def fixes(self, said):
        """The argv of every printed `pool` command line, without the installed executable."""
        found = pool_cases.printed_commands(said)
        for argv in found:
            self.assertEqual(argv[0], command_errors.installed_argv([])[0])
        return [argv[1:] for argv in found]

    def replays(self, argv):
        """A printed command, with each placeholder filled, RUNS: it parses and succeeds (review r2: parsing alone
        misses a fix that refuses again). The settings it wrote are put back, so the refusal's own check holds."""
        filled = {"<provider>": "claude", "<tier>": "1", "<model>@<level>": "claude-sonnet-5@medium",
                  "<identity>": "claude-sonnet-5"}
        before = self.state()
        said = io.StringIO()
        code = pool.main([filled.get(word, word) for word in argv[1:]], stream=said)
        self.assertEqual(code, 0, (argv, said.getvalue()))
        if before is None:
            self.settings.unlink(missing_ok=True)
        else:
            self.settings.write_bytes(before)
    def refused(self, result, *needles):
        code, said = result
        self.assertEqual(code, 2, said)
        self.assertIn("Nothing was changed.", said)
        for needle in needles:
            self.assertIn(needle, said)
        fixes = self.fixes(said)
        self.assertTrue(fixes, said)
        for argv in fixes:
            self.replays(argv)
        return said, fixes

    def words(self, *entry):
        return ["pool", "set-tier", *entry, "--instance", self.selector]

    def test_set_replace_and_remove_one_entry_at_a_time(self):
        code, said = self.pool()
        self.assertEqual(code, 0, said)
        self.assertIn("tier map not set", said)
        self.assertEqual(self.fixes(said), [self.words("<provider>", "<tier>", "<model>@<level>",
                                                       "--reported-identity", "<identity>")])
        code, said = self.pool("claude", "1", "claude-sonnet-5@medium", "--reported-identity", "claude-sonnet-5")
        self.assertEqual(code, 0, said)
        code, said = self.pool("codex", "2", "gpt-6-astra@xhigh", "--reported-identity", "gpt-6-astra")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.held(), {
            "claude": {"1": {"model": "claude-sonnet-5", "level": "medium", "reported_identity": "claude-sonnet-5"}},
            "codex": {"2": {"model": "gpt-6-astra", "level": "xhigh", "reported_identity": "gpt-6-astra"}}})
        self.assertIn("claude tier 1  claude-sonnet-5@medium  reported claude-sonnet-5", said)
        self.assertIn("codex tier 2  gpt-6-astra@xhigh  reported gpt-6-astra", said)
        # THE ONE CAPABILITY QUESTION.
        self.assertEqual(model_catalog.tier_entry(self.held(), "codex", 2)["model"], "gpt-6-astra")
        self.assertIsNone(model_catalog.tier_entry(self.held(), "codex", 1))
        self.assertIsNone(model_catalog.tier_entry(self.held(), "gemini", 2))
        self.assertIsNone(model_catalog.tier_entry({}, "claude", 1))
        # REPLACE: the same key, another model@level and identity.
        code, said = self.pool("claude", "1", "claude-opus-5@low", "--reported-identity", "claude-opus-5")
        self.assertEqual(code, 0, said)
        self.assertEqual(model_catalog.tier_entry(self.held(), "claude", 1),
                         {"model": "claude-opus-5", "level": "low", "reported_identity": "claude-opus-5"})
        # REMOVE: the provider goes with its last entry; other settings are kept.
        self.settings.write_text(json.dumps(dict(json.loads(self.settings.read_text()), candidate_cap=209715200)))
        code, said = self.pool("claude", "1", "--remove")
        self.assertEqual(code, 0, said)
        self.assertEqual(sorted(self.held()), ["codex"])
        self.assertEqual(json.loads(self.settings.read_text())["candidate_cap"], 209715200)
        code, said = self.pool()
        self.assertEqual(code, 0, said)
        self.assertIn("codex tier 2  gpt-6-astra@xhigh", said)
        self.assertNotIn("claude tier", said)

    def test_any_model_at_level_is_passed_through_as_stated(self):
        """Owner 2026-12-21: the shipped catalog does not gate the map: an unknown model, a model the catalog
        gives another vendor, a suffix and a level the catalog never lists are kept byte for byte; a known model
        shows its vendor and family as a hint only."""
        for provider, tier, pair, identity in (("claude", "3", "claude-nova-9[1m]@ultra-max", "claude-nova-9"),
                                               ("codex", "1", "claude-sonnet-5@medium", "reported as given"),
                                               ("gemini", "0", "gemini-4-pro@high", "gemini-4-pro")):
            code, said = self.pool(provider, tier, pair, "--reported-identity", identity)
            self.assertEqual(code, 0, said)
            model, _, level = pair.rpartition("@")
            self.assertEqual(model_catalog.tier_entry(self.held(), provider, int(tier)),
                             {"model": model, "level": level, "reported_identity": identity})
        code, said = self.pool()
        self.assertIn("claude tier 3  claude-nova-9[1m]@ultra-max  reported claude-nova-9  (not in the model "
                      "catalog; passed through as stated)", said)
        known = model_catalog.hint("claude-sonnet-5", model_catalog.load())
        self.assertIsNotNone(known)
        self.assertIn("codex tier 1  claude-sonnet-5@medium  reported reported as given  (catalog: " + known + ")", said)

    def test_the_same_entry_again_or_an_absent_removal_is_unchanged_even_while_serving(self):
        self.assertEqual(self.pool("claude", "1", "claude-sonnet-5@medium", "--reported-identity", "claude-sonnet-5")[0], 0)
        before = self.state()
        with mock.patch.object(stack, "ownership", lambda record: stack.LIVE):
            code, said = self.pool("claude", "1", "claude-sonnet-5@medium", "--reported-identity", "claude-sonnet-5")
            self.assertEqual(code, 0, said)
            self.assertIn("is already claude-sonnet-5@medium (reported claude-sonnet-5); unchanged", said)
            code, said = self.pool("claude", "2", "--remove")
            self.assertEqual(code, 0, said)
            self.assertIn("has no claude tier 2; unchanged", said)
        self.assertEqual(self.state(), before)

    def test_a_change_needs_the_stack_stopped(self):
        self.assertEqual(self.pool("claude", "1", "claude-sonnet-5@medium", "--reported-identity", "claude-sonnet-5")[0], 0)
        before = self.state()
        held = instance.read(self.selector)
        lifecycle = [instance.lifecycle_argv(instance.layout(held["destination"]), verb, instance.channel(held),
                                             held.get("identity"), self.selector) for verb in ("stop", "start")]
        with mock.patch.object(stack, "ownership", lambda record: stack.LIVE):
            for entry in (("claude", "1", "claude-opus-5@high", "--reported-identity", "claude-opus-5"),
                          ("claude", "1", "--remove")):
                code, said = self.pool(*entry)
                self.assertEqual(code, 2, said)
                self.assertIn("is live, and `pool set-tier` reconfigures what it serves", said)
                # 07Z: the instance's own lifecycle commands, by its channel (`instance.lifecycle_argv`).
                self.assertEqual(pool_cases.printed_commands(said), lifecycle)
        self.assertEqual(self.state(), before)

    def test_every_refusal_names_its_runnable_fix_and_changes_nothing(self):
        self.assertEqual(self.pool("claude", "1", "claude-sonnet-5@medium", "--reported-identity", "claude-sonnet-5")[0], 0)
        before = self.state()
        # A BAD LEVEL SPELLING (06D).
        said, fixes = self.refused(self.pool("claude", "2", "claude-opus-5@High", "--reported-identity", "claude-opus-5"),
                                   "reasoning level 'High' is not lowercase")
        self.assertEqual(fixes, [self.words("claude", "2", "<model>@<level>", "--reported-identity=claude-opus-5")])
        # NO LEVEL, NO MODEL, NO REPORTED IDENTITY: the one selection check a worker's takes
        # (`next_run_bindings.choice_problem`), each kind it lacks named.
        for pair, lacking in (("claude-opus-5", "names no reasoning level"), ("@high", "names no model"),
                              (" @high", "names no model"), ("claude-opus-5@", "names no reasoning level")):
            said, fixes = self.refused(self.pool("claude", "2", pair, "--reported-identity", "claude-opus-5"), lacking)
            self.assertEqual(fixes, [self.words("claude", "2", "<model>@<level>", "--reported-identity=claude-opus-5")])
        for extra in ((), ("--reported-identity", " ")):
            said, fixes = self.refused(self.pool("claude", "2", "claude-opus-5@high", *extra),
                                       "names no reported identity")
            self.assertEqual(fixes, [self.words("claude", "2", "claude-opus-5@high", "--reported-identity", "<identity>")])
        said, fixes = self.refused(self.pool("claude", "2", "claude-opus-5"), "names no reported identity and no reasoning level")
        self.assertEqual(fixes, [self.words("claude", "2", "<model>@<level>", "--reported-identity", "<identity>")])
        # A MISSPELT LEVEL AND A MISSING IDENTITY ARE CORRECTED TOGETHER (review r2 item 8).
        said, fixes = self.refused(self.pool("claude", "2", "m@High"), "reasoning level 'High' is not lowercase",
                                   "names no reported identity")
        self.assertEqual(fixes, [self.words("claude", "2", "<model>@<level>", "--reported-identity", "<identity>")])
        # A SUPPLIED IDENTITY IS ALWAYS ATTACHED TO ITS FLAG, SO ONE STARTING WITH `-` PARSES (review r1 item 10, r2 K).
        said, fixes = self.refused(self.pool("claude", "2", "claude-opus-5@High", "--reported-identity=-alias"),
                                   "reasoning level 'High'")
        self.assertEqual(fixes, [self.words("claude", "2", "<model>@<level>", "--reported-identity=-alias")])
        self.assertEqual(pool.command_line().parse_args(fixes[0][1:4] + ["claude-opus-5@high"] + fixes[0][5:])
                         .reported_identity, "-alias")
        # A TIER THAT IS NOT A NUMBER, INCLUDING A NON-ASCII DIGIT (review r1 C-d, r2 C-d).
        for tier in ("one", "\u00b2", "\u0661"):
            said, fixes = self.refused(self.pool("claude", tier, "claude-opus-5@high", "--reported-identity", "claude-opus-5"),
                                       "TIER is a non-negative integer")
            self.assertEqual(fixes, [self.words("claude", "<tier>", "claude-opus-5@high", "--reported-identity=claude-opus-5")])
        # A NEGATIVE TIER; A PROVIDER THAT IS NOT AN ID.
        said, fixes = self.refused(self.pool("claude", "-1", "claude-opus-5@high", "--reported-identity", "claude-opus-5"),
                                   "TIER is a non-negative integer")
        self.assertEqual(fixes, [self.words("claude", "<tier>", "claude-opus-5@high", "--reported-identity=claude-opus-5")])
        said, fixes = self.refused(self.pool("Claude", "2", "--remove"), "PROVIDER is a provider id")
        self.assertEqual(fixes, [self.words("<provider>", "2", "--remove")])
        # --remove NAMES ONLY THE ENTRY; AN INCOMPLETE ENTRY NAMES BOTH FORMS.
        said, fixes = self.refused(self.pool("claude", "1", "claude-opus-5@high", "--remove"), "--remove takes only")
        self.assertEqual(fixes, [self.words("claude", "1", "--remove")])
        said, fixes = self.refused(self.pool("claude", "1"), "name one entry")
        self.assertEqual(fixes, [self.words("claude", "1", "<model>@<level>", "--reported-identity", "<identity>"),
                                 self.words("claude", "1", "--remove")])
        said, fixes = self.refused(self.pool("--reported-identity", "claude-opus-5"), "name one entry")
        self.assertEqual(fixes[0], self.words("<provider>", "<tier>", "<model>@<level>",
                                              "--reported-identity=claude-opus-5"))
        self.assertEqual(self.state(), before)

    def test_a_change_holds_the_admission_lock(self):
        """Review r1: two setters never interleave between the read and the write; one that cannot take
        `stack.admission` is refused, nothing changed, naming the rerun."""
        import contextlib
        taken = []

        @contextlib.contextmanager
        def admission(state):
            taken.append(state)
            yield

        with mock.patch.object(stack, "admission", admission):
            self.assertEqual(self.pool("claude", "1", "claude-sonnet-5@medium", "--reported-identity", "claude-sonnet-5")[0], 0)
        self.assertEqual(len(taken), 1)

        def held(state):
            raise stack.StackRefusal("the admission lock is held by another command")

        with mock.patch.object(stack, "admission", held):
            code, said = self.pool("claude", "2", "claude-fable-5@high", "--reported-identity", "claude-fable-5")
        self.assertEqual(code, 2, said)
        self.assertIn("run this same command again once it is released", said)
        self.assertIsNone(model_catalog.tier_entry(self.held(), "claude", 2))

    def test_an_unreadable_catalog_says_so_instead_of_not_listed(self):
        """Review r1: a hint never refuses, and a catalog that cannot be read is not reported as the model's absence."""
        self.assertEqual(self.pool("claude", "1", "claude-sonnet-5@medium", "--reported-identity", "claude-sonnet-5")[0], 0)
        with mock.patch.object(model_catalog, "for_instance",
                               mock.Mock(side_effect=model_catalog.CatalogRefusal("overlay broken"))):
            code, said = self.pool()
        self.assertEqual(code, 0, said)
        self.assertIn("claude-sonnet-5@medium  reported claude-sonnet-5  (no catalog hint: the model catalog is not "
                      "readable: overlay broken)", said)
        self.assertNotIn("not in the model catalog", said)


class ListedModels(unittest.TestCase):
    """097 (owner 2026-12-22): `pool models --instance I [--json]`, read-only, lists the release catalog's recommended
    model@level choices (`model_catalog.choices`) by provider, each with its `pool set-tier` (tier a placeholder) and
    the tiers the instance's tier map already runs it at. Descriptive only: an unlisted model@level is still mapped."""

    # TierMap's instance and helpers, not its cases (a subclass would collect them twice).
    setUp, pool, held, state, fixes, words = (TierMap.setUp, TierMap.pool, TierMap.held, TierMap.state, TierMap.fixes,
                                              TierMap.words)

    def models(self, *argv):
        said = io.StringIO()
        code = pool.main(["models", *argv, "--instance", self.selector], stream=said)
        return code, said.getvalue()

    def listed(self):
        return model_catalog.choices(model_catalog.load())

    def test_the_release_lists_choices_per_provider_through_the_one_loader(self):
        grouped = self.listed()
        self.assertEqual(sorted(provider for provider, _ in grouped), ["claude", "codex"])
        for provider, listed in grouped:
            self.assertTrue(listed, provider)
            for choice in listed:
                self.assertEqual(set(choice), set(model_catalog.CHOICE))
                self.assertEqual(choice["provider"], provider)
        self.assertGreaterEqual(sum(len(listed) for _, listed in grouped), 20)
        # A malformed choice is the loader's refusal (no second parser), and an overlay lists none.
        document = model_catalog.load()
        broken = self.root / "catalog.json"
        good = dict(self.listed()[0][1][0])
        # Review r1 EDGE: a provider or level `pool set-tier` would refuse is refused here too.
        for choice in ({"provider": "claude", "model": "x"}, dict(good, level="x--high"), dict(good, provider="claude-"),
                       dict(good, reported_identity=" ")):
            broken.write_text(json.dumps(dict(document, choices=[choice])))
            with self.subTest(choice=choice), self.assertRaisesRegex(model_catalog.CatalogRefusal, "malformed \"choices\""):
                model_catalog.load(str(broken))
        # 097b: a recommended start must be one of its provider's listed choices.
        for starts in ({"claude": "claude-nova-9@high"}, {"codex": "claude-fable-5-2@high"}, ["claude-fable-5-2@high"]):
            broken.write_text(json.dumps(dict(document, recommended_start=starts)))
            with self.subTest(starts=starts), self.assertRaisesRegex(model_catalog.CatalogRefusal,
                                                                     "malformed \"recommended_start\""):
                model_catalog.load(str(broken))
        overlay = self.root / "instance" / model_catalog.OVERLAY
        overlay.parent.mkdir(parents=True, exist_ok=True)
        for key in ("choices", "recommended_start"):
            overlay.write_text(json.dumps({"schema": model_catalog.SCHEMA, "models": [], key: []}))
            with self.subTest(key=key), self.assertRaisesRegex(model_catalog.CatalogRefusal, "sets \"" + key + "\""):
                model_catalog.load(overlay=str(overlay))

    def test_the_menu_is_the_owners_recommended_models_at_every_documented_level(self):
        """097b (owner 2026-12-22): per vendor the current release and the previous one where noted; no Haiku, Sonnet
        or luna and nothing older. Each listed level is one the release's level facts document, and the older models
        teams already map keep their level facts (the menu is no allow-list)."""
        five = ["low", "medium", "high", "xhigh", "max"]
        want = {"claude": {"claude-fable-5-2": five, "claude-opus-5-6": five, "claude-opus-5-5": five},
                "codex": {"gpt-6.3-astra": five + ["ultra"], "gpt-6.2-astra": five + ["ultra"], "gpt-6.2-sol": five + ["ultra"]}}
        held = {}
        for provider, listed in self.listed():
            for choice in listed:
                held.setdefault(provider, {}).setdefault(choice["model"], []).append(choice["level"])
                self.assertEqual(choice["reported_identity"], choice["model"])
                self.assertIn(choice["level"], model_catalog.capability(provider, choice["model"])["values"])
        self.assertEqual(held, want)
        # The one MODEL@LEVEL spelling (review r2 D): the model as stated, a `[...]` suffix kept.
        self.assertEqual(model_catalog.spelled({"model": "claude-fable-5-2[1m]", "level": "high"}), "claude-fable-5-2[1m]@high")
        # The recommended start is shown in both output modes (the JSON row's `recommended_start` is checked below).
        self.assertEqual(model_catalog.load()["recommended_start"], {"claude": "claude-fable-5-2@high"})
        said = self.models()[1]
        self.assertEqual([line for line in said.splitlines() if "recommended start" in line],
                         ["claude-fable-5-2@high: reported claude-fable-5-2, strength strongest, cost high; recommended start"])
        self.assertFalse([model for models in held.values() for model in models
                          if any(word in model for word in ("haiku", "sonnet", "luna"))])
        for provider, model in (("claude", "claude-opus-5-5"), ("claude", "claude-sonnet-5-5"), ("claude", "claude-haiku-5-5"),
                                ("claude", "claude-opus-5"), ("claude", "claude-fable-5"), ("codex", "gpt-6-astra")):
            with self.subTest(model=model):
                self.assertIsNotNone(model_catalog.capability(provider, model))
                self.assertIsNotNone(model_catalog.entry_of(model))
        self.assertIsNotNone(model_catalog.entry_of("gpt-6-luna"))

    def test_text_groups_by_provider_with_each_set_tier_template(self):
        code, said = self.models()
        self.assertEqual(code, 0, said)
        self.assertIn("a recommendation only", said)
        lines = said.splitlines()
        for provider, listed in self.listed():
            at = lines.index(provider + ":")
            for choice in listed:
                pair = choice["model"] + "@" + choice["level"]
                self.assertIn(pair + ": reported " + choice["reported_identity"] + ", strength " + choice["strength"]
                              + ", cost " + choice["cost"], lines[at + 1])
                self.assertEqual(self.fixes(lines[at + 2]), [self.words(provider, "<tier>", pair,
                                                                        "--reported-identity=" + choice["reported_identity"])])
                at += 2
        self.assertNotIn("mapped at tier", said)
        # Each printed template, its tier filled, RUNS (and maps the choice).
        provider, listed = self.listed()[0]
        argv = self.fixes(said)[0]
        self.assertEqual(pool.main([("1" if word == "<tier>" else word) for word in argv[1:]], stream=io.StringIO()), 0)
        self.assertEqual(model_catalog.tier_entry(self.held(), provider, 1),
                         {"model": listed[0]["model"], "level": listed[0]["level"],
                          "reported_identity": listed[0]["reported_identity"]})

    def test_json_shape_and_mapped_entries_are_marked(self):
        provider, listed = self.listed()[-1]
        first = listed[0]
        pair = first["model"] + "@" + first["level"]
        for tier in ("0", "2"):
            self.assertEqual(self.pool(provider, tier, pair, "--reported-identity", first["reported_identity"])[0], 0)
        before = self.state()
        code, said = self.models("--json")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.state(), before)  # read-only
        held = json.loads(said)
        self.assertEqual(sorted(held), ["instance", "note", "providers", "schema"])
        self.assertEqual((held["schema"], held["instance"]), (pool_apply.MODELS_SCHEMA, self.selector))
        self.assertEqual([one["provider"] for one in held["providers"]], [name for name, _ in self.listed()])
        for group, (name, choices) in zip(held["providers"], self.listed()):
            self.assertEqual(sorted(group), ["choices", "provider"])
            for row, choice in zip(group["choices"], choices, strict=True):
                self.assertEqual(sorted(row), sorted([*model_catalog.CHOICE, "pair", "recommended_start", "mapped_tiers",
                                                      "command", "fill"]))
                self.assertIs(row["recommended_start"], (name, row["pair"]) == ("claude", "claude-fable-5-2@high"))
                self.assertEqual({key: row[key] for key in model_catalog.CHOICE}, choice)
                self.assertEqual(row["pair"], choice["model"] + "@" + choice["level"])
                self.assertEqual(row["fill"], ["<tier>"])
                self.assertEqual(row["command"], command_errors.installed_argv(self.words(
                    name, "<tier>", row["pair"], "--reported-identity=" + choice["reported_identity"])))
                self.assertEqual(row["mapped_tiers"], [0, 2] if (name, row["pair"]) == (provider, pair) else [])
        code, said = self.models()
        self.assertIn(pair + ": reported " + first["reported_identity"] + ", strength " + first["strength"] + ", cost "
                      + first["cost"] + "; mapped at tier 0, 2", said)
        self.assertEqual(said.count("mapped at tier"), 1)

    def test_an_entry_with_another_reported_identity_is_not_marked(self):
        """Review r1: a mapped entry is the choice only when every member matches (model, level AND reported
        identity): replaying the listed command would change what attribution checks against."""
        provider, listed = self.listed()[0]
        first = listed[0]
        pair = first["model"] + "@" + first["level"]
        self.assertEqual(self.pool(provider, "1", pair, "--reported-identity", "team-alias")[0], 0)
        held = json.loads(self.models("--json")[1])
        row = next(one for group in held["providers"] for one in group["choices"] if one["pair"] == pair)
        self.assertEqual(row["mapped_tiers"], [])
        self.assertNotIn("mapped at tier", self.models()[1])
        self.assertEqual(self.pool(provider, "1", pair, "--reported-identity", first["reported_identity"])[0], 0)
        self.assertIn(pair + ": reported " + first["reported_identity"], self.models()[1])
        self.assertIn("; mapped at tier 1", self.models()[1])

    def test_an_unlisted_model_is_still_mapped(self):
        listed = {(one["provider"], one["model"], one["level"]) for _, choices in self.listed() for one in choices}
        self.assertNotIn(("claude", "claude-nova-9", "high"), listed)
        code, said = self.pool("claude", "1", "claude-nova-9@high", "--reported-identity", "claude-nova-9")
        self.assertEqual(code, 0, said)
        self.assertEqual(model_catalog.tier_entry(self.held(), "claude", 1),
                         {"model": "claude-nova-9", "level": "high", "reported_identity": "claude-nova-9"})
        code, said = self.models()
        self.assertEqual(code, 0, said)
        self.assertNotIn("claude-nova-9", said)
        self.assertNotIn("mapped at tier", said)


if __name__ == "__main__":
    unittest.main()
