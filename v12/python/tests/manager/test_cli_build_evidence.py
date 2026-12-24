"""Job 068: what the retained help of the newest worker CLI builds evidences.

The fixtures are host `--help` captures (provenance.json beside each): no model
call, no login, no worker image. They evidence option names only. Frame shapes
and the `modelUsage` key a model reports are NOT evidenced here; the owner
checks new images with an ordinary Run after `pool install-images`. The
reasoning level a provider SERVED is not evidenced here either: no output of
either CLI reports it. The IMAGE's own help is checked by nothing: these are the
host's captures.
"""
import hashlib
import json
from pathlib import Path
import re
import sys
import unittest

WORKER = Path(__file__).resolve().parents[3] / "worker"
sys.path.insert(0, str(WORKER))
sys.path.insert(0, str(WORKER.parent / "python" / "src" / "baton_v12"))
import claude_agent
import codex_agent

from baton_v12 import provider_policy as policy
from baton_v12.job_manager import model_catalog
from baton_v12.provider_policy import attribution, codex
from tests.manager import codex_fixtures, provider_fixtures

FIXTURES = Path(__file__).parent / "fixtures"
CODEX = FIXTURES / ("codex-" + codex.CLI_BUILD)
CLAUDE = FIXTURES / ("claude-" + policy.CLAUDE_CLI_BUILD)


def options(text):
    """Every `--long-option` a help text declares at the start of an option line."""
    return set(re.findall(r"(?m)^\s+(?:-\w, )?(--[a-z][a-z-]+)", text)) | set(
        re.findall(r"(?m)^\s+--[A-Za-z-]+, (--[a-z][a-z-]+)", text))


def claude_options(document):
    """The options one composed Claude argv policy passes, operands excluded."""
    return {one for one in document["argv_policy"]["fixed"] + [document["argv_policy"]["model_argument"]]
            if one.startswith("--")}


class TheRetainedCapturesAreWhatTheyClaim(unittest.TestCase):
    def test_each_capture_matches_its_provenance_and_names_no_turn(self):
        for root, build in ((CODEX, "0.178.0"), (CLAUDE, "2.1.351")):
            with self.subTest(root=root.name):
                provenance = json.loads((root / "provenance.json").read_text())
                self.assertEqual(provenance["cli_build"], build)
                self.assertIs(provenance["model_called"], False)
                self.assertIs(provenance["login_or_credential_read"], False)
                self.assertTrue(provenance["source"].endswith("The owner checks new images with an ordinary Run after pool install-images"))
                self.assertEqual(sorted(provenance["files"]), sorted(provenance["commands"]))
                for name, member in provenance["files"].items():
                    self.assertEqual(hashlib.sha256((root / name).read_bytes()).hexdigest(), member["sha256"])

    def test_no_capture_claims_to_be_evidence_of_the_image(self):
        """A claim matches its evidence: the captures are the host's help and nothing checks the image's own."""
        for capture in (CODEX, CLAUDE):
            with self.subTest(root=capture.name):
                provenance = json.loads((capture / "provenance.json").read_text())
                self.assertIn("not a worker-image observation", provenance["kind"])
                self.assertIn("This is the host's help, not the image's: nothing checks the image's own help output.", provenance["source"])
                self.assertTrue(provenance["does_not_evidence"].startswith("the worker image's own help output; "))
                self.assertNotIn("probe", json.dumps(provenance))

    def test_the_documented_bundled_levels_are_the_retained_projections(self):
        """P5: PROVIDER-SELECTION says which bundled model lists `persistent`; the retained projection decides it."""
        held = {one["slug"]: one["supported_reasoning_levels"] for one in json.loads((CODEX / "bundled-models.projection.json").read_text())["models"]}
        common = ["low", "medium", "high", "xhigh", "max", "ultra"]
        self.assertEqual(held, {"gpt-6.3-astra": [*common, "persistent"], "gpt-6-astra": common})
        said = " ".join((Path(__file__).resolve().parents[3] / "docs" / "PROVIDER-SELECTION.md").read_text().split())
        self.assertIn("lists `low`, `medium`, `high`, `xhigh`, `max` and `ultra` for gpt-6.3-astra and gpt-6-astra, each with default "
                      "`low`, and one more level, `persistent`, for gpt-6.3-astra only", said)
        self.assertNotIn("(and `persistent`) for gpt-6.3-astra and gpt-6-astra", said)
        # Baton's own catalog lists it for neither, so no release tier places it; 06D: it is passed, never refused.
        for model in held:
            self.assertNotIn("persistent", model_catalog.capability("codex", model)["values"])
        # 084T: and no release tier places any pair at all (the instance's tier map names each tier's model@level).
        self.assertFalse([one for one in model_catalog.load()["models"] if "tier" in one])
        # The decided rule is stated as a rule, with no default level: the tier map, not the worker, names both
        # (owner rulings 2026-12-20/21 and 2026-12-24 superseding 2026-12-18's worker-named model and level).
        self.assertIn("Every assignment runs a model at a reasoning level, both from the instance's tier map", said)
        self.assertIn("A worker names no model and no level: the tier map (`pool set-tier`) names the model@level each "
                      "assignment runs", said)
        self.assertIn("There is no default.", said)
        self.assertNotIn("Every provider worker names both its model and its reasoning level", said)
        self.assertIn("Baton passes any of them, and no release tier places `persistent`", said)
        self.assertNotIn("default for Astra", said)
        self.assertNotIn("open owner decision", said)

    def test_the_recipes_pin_the_builds_the_policy_names_newest(self):
        self.assertEqual((codex.CLI_BUILD, policy.CLAUDE_CLI_BUILD), ("0.178.0", "2.1.351"))
        self.assertIn('RUN npm install -g "@openai/codex@' + codex.CLI_BUILD + '" \\',
                      (WORKER / "Dockerfile.codex").read_text().splitlines())
        self.assertIn("ARG CLAUDE_VERSION=" + policy.CLAUDE_CLI_BUILD,
                      (WORKER / "Dockerfile.claude").read_text().splitlines())

    def test_the_version_probes_decode_the_captured_version_lines(self):
        self.assertEqual(codex_agent.CodexAgent().decode_provider_version((CODEX / "version.txt").read_bytes()), codex.CLI_BUILD)
        self.assertEqual(claude_agent.ClaudeAgent().decode_provider_version((CLAUDE / "version.txt").read_bytes()),
                         policy.CLAUDE_CLI_BUILD)


class Codex0178Help(unittest.TestCase):
    def setUp(self):
        self.help = (CODEX / "exec-help.txt").read_text()

    def test_every_option_the_adapter_passes_is_still_declared(self):
        declared = options(self.help)
        for option in (*codex_agent.ARGUMENTS[1:], "--model"):
            self.assertIn(option, declared)
        realization = policy.REALIZATIONS["codex"]
        for option in (*realization["interaction"]["after_permissions"], *realization["tool_permission"],
                       realization["model_substitution"]["selector_argument"]):
            self.assertIn(option, declared)
        self.assertRegex(self.help, r"(?m)^Usage: codex exec \[OPTIONS\] \[PROMPT\]$")

    def test_the_inbox_continuation_argv_is_still_declared_by_exec_resume(self):
        resume = (CODEX / "exec-resume-help.txt").read_text()
        self.assertRegex(resume, r"(?m)^Usage: codex exec resume \[OPTIONS\] \[SESSION_ID\] \[PROMPT\]$")
        declared = options(resume)
        selected = dict(codex_fixtures.SELECTED, cli_build=codex.CLI_BUILD, reasoning_level="high")
        prefix = policy.argv(policy.adapter(selected, network="bridge"), selected, "")[:-1]
        for one in prefix[2:]:
            if one.startswith("--"):
                self.assertIn(one, declared)
        self.assertIn("-c", prefix)
        self.assertIn("  -c, --config <key=value>\n          Deprecated. Override a legacy configuration key.", resume)

    def test_the_exec_subcommand_words_the_prompt_guard_refuses_are_the_whole_list(self):
        block = self.help.split("\nCommands:\n", 1)[1].split("\n\n", 1)[0]
        self.assertEqual({line.split()[0] for line in block.splitlines()}, set(codex_agent.EXEC_COMMANDS))

    def test_the_config_override_is_kept_but_marked_deprecated(self):
        # What the reasoning level and the service tier are passed through.
        self.assertIn("  -c, --config <key=value>\n          Deprecated. Override a legacy configuration key.", self.help)
        self.assertIn("Values are parsed as TOML", self.help)
        older = (FIXTURES / "codex-0.169.0" / "exec-help.txt").read_text()
        self.assertNotIn("Deprecated", older)

    def test_the_help_names_the_reasoning_key_and_not_the_service_tier_key(self):
        self.assertIn("-c model_reasoning_effort", self.help)
        self.assertEqual(policy.reasoning_level_arguments("codex", "ultra"), ["-c", 'model_reasoning_effort="ultra"'])
        self.assertNotIn("service_tier", self.help)
        # No dedicated exec flag exists to move to.
        self.assertFalse({one for one in options(self.help) if "effort" in one or "tier" in one or "reasoning" in one})


class Claude21351Help(unittest.TestCase):
    def setUp(self):
        self.help = (CLAUDE / "help.txt").read_text()
        self.declared = options(self.help)

    def selected(self, **more):
        return dict(provider_fixtures.SELECTED, cli_build=policy.CLAUDE_CLI_BUILD, **more)

    def test_every_option_each_claude_adapter_passes_is_declared(self):
        for name, document in (("worker", policy.adapter(self.selected(), network="bridge")),
                               ("research", policy.adapter(self.selected(), network="bridge", research=True)),
                               ("design", policy.adapter(self.selected(), network="bridge", design=True))):
            with self.subTest(adapter=name):
                self.assertLessEqual(claude_options(document), self.declared)
        # The context-reuse turn's session options and the version probe.
        for option in ("--resume", "--session-id", "--version"):
            self.assertIn(option, self.declared)

    def test_the_effort_flag_lists_exactly_the_catalogs_levels_for_the_newest_fable(self):
        found = re.search(r"--effort <level>\s+Effort level for the current session\s+\(([a-z, ]+)\)", self.help)
        self.assertIsNotNone(found)
        listed = found.group(1).split(", ")
        self.assertEqual(listed, ["low", "medium", "high", "xhigh", "max"])
        self.assertEqual(model_catalog.capability("claude", "claude-fable-5-2")["values"], listed)
        self.assertEqual(policy.reasoning_level_arguments("claude", "max"), ["--effort", "max"])
        self.assertIn("--effort", self.declared)


class TheCatalogCoversTheOwnersPairs(unittest.TestCase):
    """Levels only (item 4). Tiers are the owner's tier map's (084T), not this Job's."""

    def test_the_levels_of_the_two_models_are_complete(self):
        self.assertEqual(model_catalog.capability("claude", "claude-fable-5-2")["values"],
                         ["low", "medium", "high", "xhigh", "max"])
        self.assertEqual(model_catalog.capability("codex", "gpt-6.3-astra")["values"],
                         ["low", "medium", "high", "xhigh", "max", "ultra"])

    def test_the_codex_levels_are_ones_the_shipped_cli_lists(self):
        # The CLI's bundled catalog gives default `low` where the release catalog says
        # `medium` (DESIGN SCH-3c). Decided (owner 2026-12-17): every worker names its
        # level and Baton's Astra default stays medium, so the two defaults never meet.
        # It also lists `persistent`, for gpt-6.3-astra only, which no tier places.
        held = {one["slug"]: one for one in json.loads((CODEX / "bundled-models.projection.json").read_text())["models"]}
        for model in ("gpt-6.3-astra", "gpt-6-astra"):
            with self.subTest(model=model):
                self.assertLessEqual(set(model_catalog.capability("codex", model)["values"]), set(held[model]["supported_reasoning_levels"]))

    def test_every_pair_of_the_owners_tier_map_is_a_supported_level(self):
        for provider, model, levels in (("claude", "claude-fable-5-2", ("medium", "high", "max")),
                                        ("claude", "claude-opus-5-5", ("medium",)),
                                        ("codex", "gpt-6.3-astra", ("medium", "high", "ultra"))):
            for level in levels:
                with self.subTest(pair=model + "@" + level):
                    self.assertIn(level, model_catalog.capability(provider, model)["values"])
                    # 084T: the tier map passes any pair as stated; the catalog gives it its identity.
                    self.assertIsNotNone(model_catalog.entry_of(model))
        self.assertNotIn("ultra", model_catalog.capability("claude", "claude-fable-5-2")["values"])


class OlderBuildsStayReadable(unittest.TestCase):
    def test_every_claude_build_keeps_its_participation_source_and_older_adapters_their_bytes(self):
        self.assertEqual(policy.CLAUDE_BUILDS, ("2.1.247", "2.1.339", "2.1.351"))
        source = [{"field": "modelUsage", "kind": "keys"}]
        for build in policy.CLAUDE_BUILDS:
            with self.subTest(build=build):
                selected = dict(provider_fixtures.SELECTED, cli_build=build)
                document = policy.adapter(selected, network="bridge")
                self.assertEqual(document["participation_sources"], source)
                value = provider_fixtures.delivery(**selected)
                record = attribution.record(value, phase="implementation", evidenced_build=build,
                                            raw=provider_fixtures.terminal("fixture-reported"))
                self.assertEqual((record["outcome"], record["selected_cli_build"]), ("matched", build))
                # A research adapter needs evidenced participation: all three builds have it.
                self.assertIs(policy.adapter(selected, network="bridge", research=True)["research"], True)
        # The build is not a member of the adapter: an older selection's adapter digest did not move.
        self.assertEqual(*(policy.digest(policy.adapter(dict(provider_fixtures.SELECTED, cli_build=build), network="bridge"))
                           for build in ("2.1.247", "2.1.351")))
        unknown = policy.adapter(dict(provider_fixtures.SELECTED, cli_build="2.1.352"), network="bridge")
        self.assertEqual(unknown["participation_sources"], [])

    def test_every_codex_build_keeps_its_tier_surface_and_an_unknown_one_has_none(self):
        self.assertEqual(codex.SUPPORTED_BUILDS, frozenset(("0.169.0", "0.174.0", "0.178.0")))
        for build in sorted(codex.SUPPORTED_BUILDS):
            with self.subTest(build=build):
                self.assertEqual(policy.service_tier_arguments("codex", build, "fast"), ["-c", 'service_tier="fast"'])
                selected = dict(codex_fixtures.SELECTED, cli_build=build, service_tier="fast", reasoning_level="ultra")
                self.assertEqual(policy.argv(policy.adapter(selected, network="bridge"), selected, "work")[-7:],
                                 ["--model", "fixture-selector", "-c", 'model_reasoning_effort="ultra"',
                                  "-c", 'service_tier="fast"', "work"])
        with self.assertRaises(policy.PolicyRefusal):
            policy.service_tier_arguments("codex", "0.179.0", "fast")

    def test_a_configured_codex_record_names_its_own_build_as_the_qualified_surface(self):
        retained = (FIXTURES / "codex-0.169.0" / "turn-success.sanitized.jsonl").read_bytes()
        self.assertEqual(codex.stream_outcome(retained), "complete")
        for build in sorted(codex.SUPPORTED_BUILDS) + ["0.179.0"]:
            with self.subTest(build=build):
                selected = dict(codex_fixtures.SELECTED, cli_build=build)
                value = provider_fixtures.delivery(**selected)
                record = attribution.record(value, phase="implementation", evidenced_build=build, raw=retained)
                said = attribution.diagnostic(record)
                if build in codex.SUPPORTED_BUILDS:
                    self.assertIn("surface: Codex " + build + " exec --json stdout", said)
                    self.assertNotEqual(record["outcome"], "unqualified-build")
                else:
                    self.assertIn("surface: unqualified or unknown CLI build", said)
                    self.assertEqual(record["outcome"], "unqualified-build")


if __name__ == "__main__":
    unittest.main()
