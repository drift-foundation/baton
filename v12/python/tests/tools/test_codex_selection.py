"""N4a host guards with patch-only synthetic paths, never a qualified Codex row."""
import copy
import io
from pathlib import Path
import unittest
from baton_v12 import provider_policy as policy
from baton_v12.contracts import ContractRefusal
from tests.manager import codex_fixtures as fixture
from tests.tools import test_pool as existing
from tools import next_run_bindings, pool, single_worker


class CodexComposition(unittest.TestCase):
    def setUp(self):
        self.fixture = existing.ComposingCase(methodName="runTest")
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)

    def compose(self, **changes):
        values = dict(provider_selection=SELECTED, cli_build="0.169.0",
                      credentials=["codex=operator-file:synthetic-only"])
        values.update(changes)
        # 06D: the composer takes no worker without its level.
        values["provider_selection"] = dict({"reasoning_level": "medium"}, **values["provider_selection"])
        return self.fixture.composing(**values)["worker"]

    def test_production_realization_can_be_composed_without_activation(self):
        worker = self.compose()
        adapter = pool.admitted(self.fixture.held, worker, "fixture-principal")["deployment"]["provider_contract"]["adapter"]
        self.assertEqual(adapter["credential"], {"mode": "seeded-refreshed", "path": "codex/auth.json"})
        self.assertEqual(adapter["environment_policy"]["CODEX_HOME"], policy.HOME + "/codex")

    def test_independent_review_composes_through_the_ordinary_pool(self):
        producer = self.compose()
        reviewer = self.compose(role="review", worker_id="independent-codex",
            participant="baton.independent-codex",
            credentials=["codex=operator-file:independent-subscription"])
        given = pool.admitted(self.fixture.held, reviewer, "independent-principal")["deployment"]
        Path(given["nominated_source"]).mkdir(parents=True)
        checked = single_worker._held(given, roles=("implementation", "review"))
        self.assertEqual(checked["launch_role"], "review")
        self.assertEqual(checked["review_route"], pool.REVIEW_ROUTES["review"])
        self.assertNotEqual(checked["profile_digest"], producer["deployment"]["profile_digest"])
        self.assertEqual(checked["credential_profile"]["codex"]["reference"], "independent-subscription")
        adapter = checked["provider_contract"]["adapter"]
        policy.validate_execution(adapter, "review")
        self.assertIn(b"Assigned role: review", policy.context_label(adapter, "review"))
        with self.assertRaises(policy.PolicyRefusal):
            policy.validate_execution(adapter, "review", {})

    def test_composition_binds_codex_slot_entry_and_role(self):
        with fixture.simulated(policy):
            worker = self.compose()
            given = pool.admitted(self.fixture.held, worker, "fixture-principal")["deployment"]
            Path(given["nominated_source"]).mkdir(parents=True)
            checked = single_worker._held(given)
            self.assertEqual(checked["credential_slots"], ["codex"])
            self.assertEqual(set(checked["credential_profile"]), {"codex"})
            adapter = checked["provider_contract"]["adapter"]
            self.assertEqual(adapter["entrypoint"], policy.ENTRYPOINTS["codex"])
            self.assertEqual(adapter["context_label"]["roles"], ["implementation", "review"])
            self.assertEqual(adapter["participation_sources"], [])

    def test_composer_refuses_wrong_roles_and_slot_names(self):
        with fixture.simulated(policy):
            for role in ("integration", "publication"):
                with self.subTest(role=role), self.assertRaises(pool.PoolRefusal):
                    self.compose(role=role)
            for credentials in (["claude=operator-file:synthetic-only"],
                    ["codex=operator-file:synthetic-only", "extra=operator-file:other"]):
                with self.subTest(credentials=credentials), self.assertRaises(pool.PoolRefusal):
                    self.compose(credentials=credentials)

    def test_revalidation_refuses_changed_role_slot_and_context(self):
        with fixture.simulated(policy):
            worker = self.compose()
            original = pool.admitted(self.fixture.held, worker, "fixture-principal")["deployment"]
            for changes in ({"launch_role": "integration"},
                            {"credential_slots": ["claude"]},
                            {"credential_profile": {"claude": original["credential_profile"]["codex"]}},
                            {"provider_context": {}}):
                given = dict(copy.deepcopy(original), **changes)
                with self.subTest(changes=changes), self.assertRaises(ContractRefusal):
                    single_worker._held(given, roles=("implementation", "review", "integration"))


# The policy-level baseline names no level (a selection may omit it); every composed worker names one (06D).
SELECTED = {key: value for key, value in fixture.SELECTED.items() if key != "reasoning_level"}
TIERED = dict(SELECTED, service_tier="fast")


class CodexServiceTier(unittest.TestCase):
    """Optional service tier: synthetic realization, never a qualified row."""

    def setUp(self):
        self.fixture = existing.ComposingCase(methodName="runTest")
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)

    def compose(self, selected):
        # 06D: the composer takes no worker without its level.
        return self.fixture.composing(provider_selection=dict({"reasoning_level": "medium"}, **selected), cli_build="0.169.0",
                                      credentials=["codex=operator-file:synthetic-only"])["worker"]

    def test_selection_accepts_only_a_realized_tier(self):
        with fixture.simulated(policy):
            self.assertEqual(policy.selection(TIERED), TIERED)
            self.assertEqual(policy.selection(SELECTED), SELECTED)
            for tier in (None, "", "flex", "FAST", "fast ", 1, True, ["fast"]):
                with self.subTest(tier=tier), self.assertRaises(policy.PolicyRefusal):
                    policy.selection(dict(SELECTED, service_tier=tier))
            with self.assertRaises(policy.PolicyRefusal):
                policy.selection(dict(TIERED, cli_build="0.170.0"))
            with self.assertRaises(policy.PolicyRefusal):
                policy.selection(dict(TIERED, extra="member"))
        claude = dict(provider="claude", requested_model="fixture-selector",
                      reported_identity="fixture-reported", cli_build="2.1.247")
        policy.selection(claude)
        with self.assertRaises(policy.PolicyRefusal):
            policy.selection(dict(claude, service_tier="fast"))
        self.assertEqual(policy.selection(TIERED), TIERED)  # Capability, not execution selection.

    def test_unset_keeps_every_identity_and_fast_is_a_different_one(self):
        with fixture.simulated(policy):
            plain = policy.adapter(SELECTED, network="bridge")
            tiered = policy.adapter(TIERED, network="bridge")
            self.assertNotIn("service_tier", plain["argv_policy"])
            self.assertEqual(tiered["argv_policy"]["service_tier"],
                             {"requested": "fast", "arguments": ["-c", 'service_tier="fast"']})
            self.assertEqual(dict(tiered, argv_policy=plain["argv_policy"]), plain)
            self.assertNotEqual(policy.digest(tiered), policy.digest(plain))
            self.assertEqual(policy.argv(plain, SELECTED, "work")[-3:], ["--model", "fixture-selector", "work"])
            self.assertEqual(policy.argv(tiered, TIERED, "work")[-5:],
                             ["--model", "fixture-selector", "-c", 'service_tier="fast"', "work"])
            # A tiered adapter under an untiered selection, and the reverse, disagree.
            for document, selected in ((tiered, SELECTED), (plain, TIERED)):
                with self.assertRaises(policy.PolicyRefusal):
                    policy.argv(document, selected, "work")
                with self.assertRaises(policy.PolicyRefusal):
                    policy.validate_adapter(document, selected, adapter_digest=policy.digest(document),
                                            tool_policy_digest=policy.digest(policy.POLICY))
            self.assertEqual(fixture.delivered(policy)["contract"]["adapter"], policy.adapter(fixture.SELECTED, network="bridge"))

    def test_delivery_binds_the_tier_into_profile_and_contract(self):
        with fixture.simulated(policy):
            adapter = policy.adapter(TIERED, network="bridge")
            profile = {"schema": "baton.single-implementation-runtime-profile/2", "provider": "codex",
                       "model": TIERED["requested_model"], "reported_identity": TIERED["reported_identity"],
                       "cli_build": TIERED["cli_build"], "service_tier": "fast"}
            def deliver(selected, adapter, profile):
                return policy.delivery({"selection": selected, "adapter": adapter, "runtime_profile": profile},
                    adapter_digest=policy.digest(adapter), profile_digest=policy.digest(profile),
                    tool_policy_digest=policy.digest(policy.POLICY), authority_uuid="fixture-authority",
                    job_id="fixture-job", worker_id="fixture-worker", attempt_id="fixture-attempt")
            bound = deliver(TIERED, adapter, profile)
            self.assertEqual(bound["contract"]["selection"]["service_tier"], "fast")
            self.assertEqual(policy.validate_delivery(bound, {"attempt_id": "fixture-attempt", "job_id": "fixture-job"}), bound)
            untiered = {key: value for key, value in profile.items() if key != "service_tier"}
            plain = policy.adapter(SELECTED, network="bridge")
            for selected, document, held in ((TIERED, adapter, untiered), (TIERED, adapter, dict(profile, service_tier="flex")),
                                             (SELECTED, plain, profile)):
                with self.subTest(selected=selected, held=held), self.assertRaises(policy.PolicyRefusal):
                    deliver(selected, document, held)

    def test_configuration_composes_and_revalidates_the_tier(self):
        with fixture.simulated(policy):
            plain = self.compose(SELECTED)["deployment"]
            self.assertNotIn("service_tier", plain["provider_contract"]["selection"])
            self.assertNotIn("service_tier", plain["provider_contract"]["runtime_profile"])
            worker = self.compose(TIERED)
            given = pool.admitted(self.fixture.held, worker, "fixture-principal")["deployment"]
            contract = given["provider_contract"]
            self.assertEqual(contract["selection"]["service_tier"], "fast")
            self.assertEqual(contract["runtime_profile"]["service_tier"], "fast")
            self.assertEqual(contract["adapter"]["argv_policy"]["service_tier"]["arguments"], ["-c", 'service_tier="fast"'])
            for name in ("adapter_digest", "profile_digest"):
                self.assertNotEqual(given[name], plain[name])
            Path(given["nominated_source"]).mkdir(parents=True)
            self.assertEqual(single_worker._held(given)["provider_contract"], contract)
            # Dropping or changing the tier anywhere after composition is refused.
            for change in ("selection", "runtime_profile"):
                broken = copy.deepcopy(given)
                del broken["provider_contract"][change]["service_tier"]
                # Re-seal the profile so only the tier comparison can refuse.
                broken["profile_digest"] = policy.digest(broken["provider_contract"]["runtime_profile"])
                with self.subTest(change=change), self.assertRaises(ContractRefusal):
                    single_worker._held(broken)
            for tier in ("flex", None):
                with self.subTest(tier=tier), self.assertRaises(pool.PoolRefusal):
                    self.compose(dict(SELECTED, service_tier=tier))

    def test_requested_tier_is_never_reported_as_observed(self):
        from baton_v12.provider_policy import attribution
        with fixture.simulated(policy):
            adapter = policy.adapter(TIERED, network="bridge")
            delivered = {"contract": {"selection": TIERED, "adapter": adapter}, "attempt_id": "fixture-attempt",
                         "home_identity": {"job_id": "fixture-job"}}
            # Simulated output that merely echoes configuration and argv.
            raw = b'{"type":"result","subtype":"success","is_error":false,"service_tier":"fast","config":{"service_tier":"fast"}}'
            record = attribution.record(delivered, phase="implementation", evidenced_build="0.169.0", raw=raw)
            self.assertEqual(record["service_tier"], {"requested": "fast", "observed": None, "outcome": "missing"})
            self.assertEqual(attribution.validate(record, delivered, phase="implementation", raw=raw), record)
            self.assertTrue(attribution.diagnostic(record).endswith("; Service tier requested: fast; observed: no evidence"))
            with self.assertRaises(policy.PolicyRefusal):
                attribution.validate(dict(record, service_tier=dict(record["service_tier"], observed="fast", outcome="matched")),
                                     delivered, phase="implementation", raw=raw)
            plain = dict(delivered, contract={"selection": SELECTED, "adapter": policy.adapter(SELECTED, network="bridge")})
            untiered = attribution.record(plain, phase="implementation", evidenced_build="0.169.0", raw=raw)
            self.assertNotIn("service_tier", untiered)
            self.assertNotIn("Service tier", attribution.diagnostic(untiered))

    def test_compose_worker_operand_is_optional_and_forwarded(self):
        from unittest import mock
        base = ["compose-worker", "--deployment", "/synthetic/deployment.json", "--into", "/synthetic/worker.json",
                "--worker-id", "w", "--role", "implementation", "--participant", "p",
                "--image-reference", "i", "--image-digest", "sha256:" + "0" * 64, "--cli-build", "0.169.0",
                "--network", "n", "--credential-sources", "/synthetic/registry", "--credential", "codex=operator-file:synthetic-only",
                "--provider", "codex", "--requested-model", "fixture-selector", "--reported-identity", "fixture-reported",
                "--workspace-group", "1", "--task-document", "/synthetic/task.md", "--record", "/synthetic/record",
                "--legacy-verifier-layout", "--reasoning-level", "medium"]
        for extra, expected in (([], dict(SELECTED, reasoning_level="medium")),
                                (["--service-tier", "fast"], dict(TIERED, reasoning_level="medium"))):
            with self.subTest(extra=extra), mock.patch.object(pool, "compose") as compose:
                try:
                    pool.main(base + extra)
                except SystemExit as stop:
                    self.fail("compose-worker operands were refused: " + str(stop))
                self.assertEqual(compose.call_args.kwargs["provider_selection"], expected)


LEVELED = dict(SELECTED, reasoning_level="max")


class ReasoningLevel(unittest.TestCase):
    """05Q, 06D: a worker's reasoning level (required), spelled per provider after
    the model argument; synthetic realization, never a qualified row."""

    setUp = CodexServiceTier.setUp
    compose = CodexServiceTier.compose
    CLAUDE = dict(provider="claude", requested_model="fixture-selector", reported_identity="fixture-reported",
                  cli_build="2.1.247")

    def test_the_one_level_rule_is_the_composers_and_the_policy_only_takes_text(self):
        with fixture.simulated(policy):
            self.assertEqual(policy.selection(LEVELED), LEVELED)
            for level in ("2-high", "a" * 33):
                self.assertEqual(policy.selection(dict(SELECTED, reasoning_level=level))["reasoning_level"], level)
            for level in (None, 1, ["max"]):
                with self.subTest(level=level), self.assertRaises(policy.PolicyRefusal):
                    policy.selection(dict(SELECTED, reasoning_level=level))
        whole = dict(provider="codex", reported_identity="r", requested_model="m")
        for level in ("2-high", "a" * 33):
            next_run_bindings.provider_choice("implementation", dict(whole, reasoning_level=level))
        for level in ("MAX", "max ", "-c", 'x"y', "a--b"):
            with self.subTest(level=level), self.assertRaises(next_run_bindings.BindingRefusal):
                next_run_bindings.provider_choice("implementation", dict(whole, reasoning_level=level))
        self.assertEqual(policy.selection(dict(self.CLAUDE, reasoning_level="high"))["reasoning_level"], "high")

    def test_argv_names_the_level_after_the_model_for_each_provider(self):
        with fixture.simulated(policy):
            plain = policy.adapter(SELECTED, network="bridge")
            leveled = policy.adapter(LEVELED, network="bridge")
            self.assertNotIn("reasoning_level", plain["argv_policy"])
            self.assertEqual(leveled["argv_policy"]["reasoning_level"],
                             {"requested": "max", "arguments": ["-c", 'model_reasoning_effort="max"']})
            self.assertNotEqual(policy.digest(leveled), policy.digest(plain))
            self.assertEqual(policy.argv(leveled, LEVELED, "work")[-5:],
                             ["--model", "fixture-selector", "-c", 'model_reasoning_effort="max"', "work"])
            both = dict(LEVELED, service_tier="fast")
            self.assertEqual(policy.argv(policy.adapter(both, network="bridge"), both, "work")[-7:],
                             ["--model", "fixture-selector", "-c", 'model_reasoning_effort="max"', "-c", 'service_tier="fast"', "work"])
            for document, selected in ((leveled, SELECTED), (plain, LEVELED)):
                with self.assertRaises(policy.PolicyRefusal):
                    policy.argv(document, selected, "work")
        claude = dict(self.CLAUDE, reasoning_level="high")
        self.assertEqual(policy.argv(policy.adapter(claude, network="bridge"), claude, "work")[-5:],
                         ["--model", "fixture-selector", "--effort", "high", "work"])

    def test_configuration_composes_binds_and_revalidates_the_level(self):
        with fixture.simulated(policy):
            plain = self.compose(SELECTED)["deployment"]
            self.assertEqual(plain["provider_contract"]["runtime_profile"]["reasoning_level"], "medium")
            worker = self.compose(LEVELED)
            given = pool.admitted(self.fixture.held, worker, "fixture-principal")["deployment"]
            contract = given["provider_contract"]
            self.assertEqual((contract["selection"]["reasoning_level"], contract["runtime_profile"]["reasoning_level"]), ("max", "max"))
            Path(given["nominated_source"]).mkdir(parents=True)
            self.assertEqual(single_worker._held(given)["provider_contract"], contract)
            broken = copy.deepcopy(given)
            del broken["provider_contract"]["selection"]["reasoning_level"]
            with self.assertRaises(ContractRefusal):
                single_worker._held(broken)
            profile = {"schema": "baton.single-implementation-runtime-profile/2", "provider": "codex",
                       "model": LEVELED["requested_model"], "reported_identity": LEVELED["reported_identity"],
                       "cli_build": LEVELED["cli_build"]}
            adapter = policy.adapter(LEVELED, network="bridge")
            for held in (profile, dict(profile, reasoning_level="low")):
                with self.subTest(held=held), self.assertRaises(policy.PolicyRefusal):
                    policy.delivery({"selection": LEVELED, "adapter": adapter, "runtime_profile": held},
                                    adapter_digest=policy.digest(adapter), profile_digest=policy.digest(held),
                                    tool_policy_digest=policy.digest(policy.POLICY), authority_uuid="a", job_id="j",
                                    worker_id="w", attempt_id="t")

    def test_compose_worker_operand_is_optional_and_forwarded(self):
        from unittest import mock
        base = ["compose-worker", "--deployment", "/synthetic/deployment.json", "--into", "/synthetic/worker.json",
                "--worker-id", "w", "--role", "implementation", "--participant", "p",
                "--image-reference", "i", "--image-digest", "sha256:" + "0" * 64, "--cli-build", "0.169.0",
                "--network", "n", "--credential-sources", "/synthetic/registry", "--credential", "codex=operator-file:synthetic-only",
                "--provider", "codex", "--requested-model", "fixture-selector", "--reported-identity", "fixture-reported",
                "--workspace-group", "1", "--task-document", "/synthetic/task.md", "--record", "/synthetic/record",
                "--legacy-verifier-layout", "--reasoning-level", "max"]
        with mock.patch.object(pool, "compose") as compose:
            pool.main(base)
            self.assertEqual(compose.call_args.kwargs["provider_selection"], LEVELED)


    def test_compose_worker_passes_a_level_the_catalog_does_not_list(self):
        """06D (owner 2026-12-18): Baton never validates a level against its
        catalog; Codex 0.178.0's bundled `persistent` is passed verbatim."""
        from unittest import mock
        argv = ["compose-worker", "--deployment", "/synthetic/deployment.json", "--into", "/synthetic/worker.json",
                "--worker-id", "w", "--role", "implementation", "--participant", "p",
                "--image-reference", "i", "--image-digest", "sha256:" + "0" * 64, "--cli-build", "0.169.0",
                "--network", "n", "--credential-sources", "/synthetic/registry", "--credential", "codex=operator-file:synthetic-only",
                "--provider", "codex", "--requested-model", "gpt-6.3-astra", "--reported-identity", "fixture-reported",
                "--workspace-group", "1", "--task-document", "/synthetic/task.md", "--record", "/synthetic/record",
                "--legacy-verifier-layout", "--reasoning-level", "persistent"]
        with mock.patch.object(pool, "compose") as compose:
            self.assertEqual(pool.main(argv, stream=io.StringIO()), 0)
        self.assertEqual(compose.call_args.kwargs["provider_selection"]["reasoning_level"], "persistent")
        with fixture.simulated(policy):
            selected = dict(SELECTED, requested_model="gpt-6.3-astra", reasoning_level="persistent")
            self.assertEqual(policy.argv(policy.adapter(selected, network="bridge"), selected, "work")[-5:],
                             ["--model", "gpt-6.3-astra", "-c", 'model_reasoning_effort="persistent"', "work"])


class CodexMissingAttribution(unittest.TestCase):
    def test_host_holds_evidenced_terminal_success_and_refuses_ending(self):
        import json
        from unittest import mock
        from baton_v12.provider_policy import attribution
        from baton_v12 import worker_manager as manager
        from baton_v12.worker_manager import model_attribution as host
        raw=(Path(__file__).parents[1]/"manager/fixtures/codex-0.169.0/turn-success.sanitized.jsonl").read_bytes()
        with fixture.simulated(policy):
            delivered=fixture.delivered(policy)
        attempt=delivered["attempt_id"]
        selected=dict(delivery=delivered,phase="implementation",logs_root="/synthetic-only")
        claim=attribution.record(delivered,phase="implementation",evidenced_build="0.169.0",raw=raw)
        label=policy.context_record(delivered["contract"]["adapter"],"implementation")
        result=dict(outputs=[dict(status="present",result_metadata={claim["schema"]:claim,policy.LABEL_SCHEMA:label})])
        frozen=dict(result_id="synthetic-result",manifest_digest="sha256:"+"1"*64)
        with mock.patch.object(host,"selection_of",return_value=selected), \
                mock.patch.object(host,"assessment_of",return_value=None), \
                mock.patch.object(manager,"load_manifest",return_value=result), \
                mock.patch.object(host.attempt_logs,"complete_record",return_value=raw), \
                mock.patch.object(host,"_read",return_value=None), \
                mock.patch.object(host,"_present",return_value=False), \
                mock.patch.object(host,"_settle_session"), \
                mock.patch.object(host,"_requested",return_value=None), \
                mock.patch.object(host,"_binding",return_value=None), \
                mock.patch.object(host,"_write",side_effect=lambda c,k,a,v:v):
            # Job 05K: the synthetic store has no journal for the session record.
            account=host.assess(object(),attempt,frozen)
        self.assertEqual(account["outcome"],"held")
        self.assertEqual(account["cause"],"model-attribution-missing")
        self.assertEqual(account["attribution"]["contributors"],[])
        held=host.held(account)
        for key in ("published","checkpoint_id","verdict_id"):
            self.assertIsNone(held[key])
        with mock.patch.object(host,"selection_of",return_value=selected), \
                mock.patch.object(host,"assessment_of",return_value=account), \
                mock.patch.object(host,"_write") as write:
            with self.assertRaises(ContractRefusal):
                host.bind_ending(object(),attempt,{"checkpoint_id":"must-not-publish"})
            write.assert_not_called()
        self.assertNotIn(json.dumps("gpt-6-astra"),json.dumps(account))

    def test_codex_does_not_reinterpret_claude_participation_or_tier(self):
        import json
        from baton_v12.provider_policy import attribution
        with fixture.simulated(policy):
            delivered=fixture.delivered(policy)
        # A deliberately invalid external claim must not turn the Claude family
        # into Codex evidence; ordinary admission also rejects this adapter.
        delivered["contract"]["adapter"]["participation_sources"]=[{"field":"modelUsage","kind":"keys"}]
        delivered["contract"]["selection"]["service_tier"]="fast"
        raw=json.dumps(dict(type="result",subtype="success",is_error=False,
                            modelUsage={"fixture-reported":{}},service_tier="fast")).encode()
        claim=attribution.record(delivered,phase="implementation",evidenced_build="0.169.0",raw=raw)
        self.assertEqual(claim["outcome"],"missing")
        self.assertEqual(claim["contributors"],[])
        self.assertEqual(claim["service_tier"],dict(requested="fast",observed=None,outcome="missing"))
