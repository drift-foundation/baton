"""Simulated engine/provider; real admission, worker, freeze and ending owners."""
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest import mock

from baton_v12 import provider_policy as policy
from baton_v12.contracts import digest
from baton_v12.contracts.manifest import job_input_identity
from baton_v12.job_manager import sweep
from tests.job_manager.fixtures import admitted_submit as submit
from baton_v12.worker_manager import launch, model_attribution, provider_home
from tests.job_manager import fixtures
from tests.manager import provider_fixtures as fake
from tests.tools import test_native_handoffs as handoffs
from tests.tools import test_stage_execution as existing
from tools import single_worker


def assert_provider_failure_views(case, control, attempt, document, kind):
    """The frozen attribution assessment is history, not a second failure."""
    from tests.tools import test_job_observation as observations
    before = model_attribution.assessment_of(control, attempt)
    diagnostic = model_attribution.diagnostic_of(control, attempt)
    case.assertIn("Provider failure: " + kind, diagnostic)
    case.assertIn("Requested: ", diagnostic)
    for text in (diagnostic, *observations.views(document)):
        case.assertIn("provider failure: " + kind, text.lower())
        for misleading in ("model attribution held", "model-attribution-missing", "host acceptance: held",
                           "attribution: missing", "accept-unconfirmed-attribution", "configured model accepted"):
            case.assertNotIn(misleading, text.lower())
    case.assertEqual(model_attribution.assessment_of(control, attempt), before)


class SelectedBase(existing.ComposedOneJobCase):
    """Selected-provider composition and helpers; no test of its own."""
    def setUp(self):
        super().setUp()
        # The native worker running this suite may itself have a mounted inbox.
        # Unit fixtures must not consume that ambient Job or append its prompt.
        import worker_inbox
        inbox = mock.patch.object(worker_inbox, "available", return_value=False)
        inbox.start()
        self.addCleanup(inbox.stop)
        selected, value = fake.identities()
        profile = dict(value["runtime_profile"], image_digest=self.config["image_digest"], network=self.config["network"])
        adapter = policy.adapter(selected, network=self.config["network"])
        self.config["credential_slots"] = ["claude"]
        self.config["credential_profile"] = {"claude": self.config["credential_profile"]["api"]}
        self.config.update(schema=single_worker.PROVIDER_CONFIG_SCHEMA, provider_context=None, verifier_layout=None,
            provider_contract={"selection": selected, "runtime_profile": profile, "adapter": adapter},
            provider_home_root=os.path.join(os.path.dirname(self.config["workspace_storage"]), "job-work"),
            profile_digest=digest(profile), adapter_digest=digest(adapter))
        manifest = copy.deepcopy(self.config["input_manifest"])
        manifest.update(runtime_profile_digest=digest(profile), tool_policy_digest=digest(policy.POLICY))
        manifest.pop("manifest_digest"); manifest["manifest_digest"] = digest(manifest)
        self.config["input_manifest"] = self.manifest = manifest
        self.submission["jobs"][0]["input_digest"] = job_input_identity(manifest)
        for stage in self.submission["jobs"][0]["stages"]:
            stage["profile_digest"] = self.config["profile_digest"]
        self.reported = ["fixture-reported", "fixture-additional"]
        self.measured_build = "2.1.247"
        self.invocations = []
        self.environments = []
        self.instructions_at_start = []
        self.keep_marker = b"simulated-session-only"

    def worker(self, role, **members):
        value = super().worker(role, **members)
        if role == "integration" and "provider_contract" in value["deployment"]:
            # This lane invokes no provider, but shares the Job tool policy.
            deployment = value["deployment"]
            deployment["schema"] = single_worker.LAYOUT_CONFIG_SCHEMA
            deployment.pop("provider_contract"); deployment.pop("provider_home_root")
        return value

    def provider_delivery_for(self, role, attempt):
        worker = self.worker_of(self.composed_for(role), role)
        return worker._provider_delivery({"attempt_id": attempt, **self.stage_for(attempt)})

    def stage_for(self, attempt):
        from baton_v12.job_manager import scheduler, submission
        jobs = self.worker_of(self._composed, "implementation").stage.deployment.jobs
        allocation = scheduler.allocation_of(jobs, attempt)
        return next(one for one in submission.stage_rows(jobs) if one["stage_id"] == allocation["stage_id"])

    def provider(self, **operands):
        original = super().provider(**operands)
        def run(argv, **options):
            if argv[0] != "claude":
                return original(argv, **options)
            self.invocations.append(list(argv))
            self.assertEqual(options["stdin"], subprocess.DEVNULL)
            if argv == ["claude", "--version"]:
                os.write(options["stdout"], (self.measured_build + " (Claude Code)\n").encode())
                return subprocess.CompletedProcess(argv, 0)
            self.assertEqual(argv[argv.index("--model"):argv.index("--model") + 2], ["--model", "fixture-selector"])
            self.assertNotIn("ANTHROPIC_API_KEY", options["env"])
            # W385853: what the provider child was actually given, recorded
            # before the simulated provider writes anything of its own.
            self.environments.append(dict(options["env"]))
            placed = Path(options["env"]["HOME"], ".claude/CLAUDE.md")
            self.instructions_at_start.append(placed.read_bytes() if placed.is_file() else None)
            Path(options["env"]["HOME"], "session-marker").write_bytes(self.keep_marker)
            answer = original(argv, **options)
            if self.reported is not None:
                os.write(options["stdout"], fake.terminal(*self.reported, **getattr(self, "terminal_changes", {})))
            return answer
        return run

    def turn(self, control, role, attempt_id, roots, **operands):
        import provider_policy.home as home
        delivered = self.provider_delivery_for(role, attempt_id)
        mounted = str(provider_home.location(self.config["provider_home_root"], delivered["home_identity"]) / "home")
        actual_check, actual_prepare = home.checked_home, home.prepare
        def simulated_prepare(path, **kw):
            translated = translate(path)
            if kw["mode"] == "mounted-readonly":
                # Simulate the two binds with a hardlink and a mount table.
                # This is NOT engine enforcement evidence.
                source = self.credential_source_for(attempt_id)
                Path(kw["delivered"]).write_bytes(source.read_bytes())
                target = Path(translated, kw["credential_path"])
                target.unlink(missing_ok=True)
                os.link(kw["delivered"], target)
                facts = {translated: {"rw"}, str(target.parent): {"rw"},
                         str(target): {"ro"}, kw["delivered"]: {"ro"}}
                with mock.patch.object(home, "_mount_options", return_value=facts):
                    return actual_prepare(translated, **kw)
            return actual_prepare(translated, **kw)
        def translate(path):
            self.assertEqual(path, policy.HOME)
            return mounted
        # Only mount translation is simulated. Real no-follow home checks,
        # credential preparation and the manager's real typed mount still run.
        with mock.patch.object(home, "checked_home", side_effect=lambda path: actual_check(translate(path))), \
             mock.patch.object(home, "prepare", side_effect=simulated_prepare), \
             mock.patch.dict(os.environ, {"BATON_ATTEMPT_LOG_ROOM": os.path.join(self.config["launch_home"], launch.LOG_DIRECTORY, attempt_id)}):
            return super().turn(control, role, attempt_id, roots, **operands)

    def credential_source_for(self, attempt):
        for argv in self.engine.starts:
            if any("attempt_id=" + attempt in part for part in argv):
                for part in argv:
                    if "target=/run/baton/credentials/claude," in part:
                        return Path(dict(item.split("=", 1) for item in part.split(","))["source"])
        self.fail("no production credential mount for attempt")

    def started(self):
        job, control, composed = self.serving()
        submit(job, self.submission)
        self.drive(job, composed, "implementation", "waiting")
        attempt = self.only_attempt(composed, "implementation")
        return job, control, composed, attempt

    def turns(self):
        return [argv for argv in self.invocations if argv != ["claude", "--version"]]

    def built_prompts(self):
        """Record what the unchanged prompt builders return."""
        import claude_agent
        built = []
        patches = []
        for name in ("_prompt", "_handoff_prompt", "_review_prompt", "_response_prompt"):
            actual = getattr(claude_agent, name)
            def recording(*args, _actual=actual, _name=name, **kwargs):
                value = _actual(*args, **kwargs)
                built.append((_name, value))
                return value
            patches.append(mock.patch.object(claude_agent, name, side_effect=recording))
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        return built

    def assert_labelled(self, argv, role, built, builder=None):
        adapter = self.config["provider_contract"]["adapter"]
        label = policy.context_label(adapter, role).decode()
        prompt = argv[-1]
        self.assertTrue(prompt.startswith(label + "\n"), prompt[:200])
        original = prompt[len(label) + 1:]
        self.assertIn(original, [value for _name, value in built])
        if builder is not None:
            # The named builder really ran and produced exactly this suffix.
            self.assertIn((builder, original), built)
        self.assertNotIn("Baton execution context", original)
        self.assertEqual(argv, policy.argv(adapter, self.config["provider_contract"]["selection"], prompt))
        other = "review" if role == "implementation" else "implementation"
        self.assertNotIn("Assigned role: " + other, prompt)
        return label

    def fixed_slot(self, home):
        # Each attempt now receives its current delivery at the consumer path.
        from contextlib import nullcontext
        return nullcontext()

    def assert_recorded(self, control, attempt, role):
        account = model_attribution.assessment_of(control, attempt)
        selected = model_attribution.selection_of(control, attempt)
        self.assertEqual(selected["phase"], role)
        self.assertEqual((account["outcome"], account["cause"]), ("matched", None))
        self.assertEqual(account["context_label"], policy.context_record(selected["delivery"]["contract"]["adapter"], role))
        self.assertIn("label reported: yes", model_attribution.diagnostic_of(control, attempt))
        return account


class SelectedCase(SelectedBase):
    def test_08A_before_any_assessment_the_attribution_is_pending_not_missing(self):
        """08A (PushCoin D50, review r1): a Claude attempt with no frozen assessment reads the producer's pending
        text for its record (a running Run: read when it hands in its result), and none of `attribution: missing`,
        `no evidence`, a reported-contributor verdict or a claim that no turn reported. The real started attempt;
        the status document carries the same text in the attribution line and the worker identity."""
        from baton_v12.job_manager import status
        job, control, composed, attempt = self.started()
        self.assertIsNone(model_attribution.assessment_of(control, attempt))
        text = model_attribution.diagnostic_of(control, attempt)
        waiting = model_attribution.AWAITING["running"][1]
        self.assertTrue(text.startswith("Model attribution " + waiting + ". Requested: "), text)
        for misleading in ("attribution: missing", "no evidence", "Reported contributors", "no turn"):
            self.assertNotIn(misleading, text)
        self.assertIn("label reported: " + waiting, text)
        snapshot = json.dumps(status(job, composed, observed_at=fixtures.NOW))
        self.assertIn(json.dumps({"confirmation": "pending", "text": waiting})[1:-1], snapshot)

    def test_both_claude_turns_need_selected_model_participation(self):
        from baton_v12.provider_policy import attribution
        selected, binding = fake.identities()
        delivery = {'contract': self.config['provider_contract'], 'attempt_id': 'attempt', 'home_identity': {'job_id': 'job'}}
        good = fake.terminal(selected['reported_identity'])
        wrong = fake.terminal('another-model')
        for raw, expected in ((good + good, 'matched'), (good + wrong, 'conflicting'),
                              (wrong + good, 'conflicting'), (good + b'{}', 'missing'),
                              (good + good + good, 'matched'), (good * 5, 'missing')):
            with self.subTest(raw=raw):
                record = attribution.record(delivery, phase='review', evidenced_build=selected['cli_build'], raw=raw)
                self.assertEqual(record['outcome'], expected)

    def test_response_repair_preserves_selected_claude_attribution(self):
        original = self.write_provider_response
        calls = []
        def missing_once(cwd, edits):
            original(cwd, edits)
            if 'review-report.json' in (edits or {}):
                calls.append(cwd)
                if len(calls) == 1:
                    import claude_agent
                    Path(claude_agent.worker_response.ROOT, 'response.json').unlink()
        with mock.patch.object(self, 'write_provider_response', side_effect=missing_once):
            held = self.reviewed()
        self.drive(held.job, held.composed, 'review', 'completed')
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(set(calls)), 1)
        self.assertEqual(model_attribution.assessment_of(held.control, held.review)['outcome'], 'matched')
        self.assertIn('response file is missing', self.turns()[-1][-1])
        self.assertGreaterEqual(len(self.environments), 3)  # implementation, review, repair
        for environment in self.environments:
            self.assertEqual(environment["CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"], "1")
        self.assertEqual(self.config["provider_contract"]["adapter"]["environment_policy"]["CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"], "1")
        self.assertNotIn("CLAUDE_CODE_DISABLE_BACKGROUND_TASKS", policy.REALIZATIONS["codex"]["environment"])

    def test_rotated_current_credential_on_same_job_home_and_review_launch(self):
        """Production composition with simulated engine/provider, no engine proof."""
        held = self.reviewed("changes-requested")
        first = model_attribution.selection_of(held.control, held.attempt_id)["delivery"]
        home = provider_home.location(self.config["provider_home_root"], first["home_identity"]) / "home"
        credential = home / ".claude/.credentials.json"
        self.assertEqual(credential.read_bytes(), self.secret.encode())
        # Emulate the stale regular leaf left by the older image, without
        # writing through the harness's simulated mount hardlink.
        credential.unlink()
        credential.write_bytes(b"stale dummy login from previous attempt")
        (home / ".claude/session").write_bytes(b"retained session")
        self.secret = "rotated-dummy-credential"
        self.drive(held.job, held.composed, "implementation", "waiting", ticks=12)
        worker = self.worker_of(held.composed, "implementation")
        second = next(one for one in worker.stage._prepared if one != held.attempt_id)
        self.assertEqual(credential.read_bytes(), b"")
        self.assertEqual(self.turn(held.control, "implementation", second,
                                  self.mounted(held.composed, "implementation", second),
                                  edits={"harness.py": "print('corrected')\n"}), 0)
        later = model_attribution.selection_of(held.control, second)["delivery"]
        self.assertEqual(later["home_identity"], first["home_identity"])
        self.assertEqual(credential.read_bytes(), b"rotated-dummy-credential")
        self.assertEqual((home / ".claude/session").read_bytes(), b"retained session")
        (home / ".claude/adjacent").write_bytes(b"writable state")
        for attempt in (held.attempt_id, held.review, second):
            vector = next(argv for argv in self.engine.starts if any("attempt_id=" + attempt in word for word in argv))
            mounts = [dict(item.split("=", 1) for item in word.split(",")) for word in vector if word.startswith("type=bind,")]
            by_target = {one["target"]: one for one in mounts}
            slot = by_target["/run/baton/credentials/claude"]
            consumer = by_target[policy.HOME + "/.claude/.credentials.json"]
            self.assertEqual(consumer["source"], slot["source"])
            self.assertEqual((slot["readonly"], consumer["readonly"]), ("true", "true"))
            self.assertEqual(by_target[policy.HOME + "/.claude"]["readonly"], "false")
        self.assertNotEqual(self.credential_source_for(held.attempt_id), self.credential_source_for(second))

    def test_unproved_consumer_mount_refuses_before_provider_start(self):
        import provider_policy.home as home
        from provider_policy import PolicyRefusal
        job, control, composed, attempt = self.started()
        with mock.patch.object(home, "validate_readonly_mount", side_effect=PolicyRefusal("missing read-only consumer mount")):
            self.turn(control, "implementation", attempt, self.mounted(composed, "implementation", attempt))
        self.assertEqual(self.invocations, [])

    def test_13_positive_implementation_binds_frozen_result_and_checkpoint(self):
        held = self.implemented()
        account = model_attribution.assessment_of(held.control, held.attempt_id)
        self.assertEqual(account["outcome"], "matched")
        self.assertEqual(account["attribution"]["contributors"], self.reported[::-1])
        binding = model_attribution._read(held.control, "provider.attribution-ending", held.attempt_id)
        self.assertIsNotNone(binding["checkpoint_id"])
        self.assertEqual(binding["manifest_digest"], account["manifest_digest"])
        selected = model_attribution.selection_of(held.control, held.attempt_id)
        home = provider_home.location(self.config["provider_home_root"], selected["delivery"]["home_identity"]) / "home"
        self.assertEqual((home / "session-marker").read_bytes(), self.keep_marker)
        self.assertEqual(len(self.invocations), 2)

    def test_14_17_missing_output_holds_without_publication_or_retry(self):
        self.reported = None
        job, control, composed, attempt = self.started()
        self.assertEqual(self.turn(control, "implementation", attempt, self.mounted(composed, "implementation", attempt), edits={"harness.py": "print('changed')\n"}), 0)
        for _ in range(4):
            sweep(job, composed, now=fixtures.NOW)
        account = model_attribution.assessment_of(control, attempt)
        self.assertEqual(account["cause"], "model-attribution-missing")
        self.assertNotEqual(self.states(job, composed)["implementation"], "completed")
        self.assertNotEqual(self.states(job, composed)["review"], "waiting")
        self.assertIsNone(model_attribution._read(control, "provider.attribution-ending", attempt))
        self.assertEqual(len(self.invocations), 2)

    def reviewed(self, verdict="accepted"):
        held = self.implemented()
        self.drive(held.job, held.composed, "review", "waiting")
        attempt = self.only_attempt(held.composed, "review")
        self.assertEqual(self.turn(held.control, "review", attempt, self.mounted(held.composed, "review", attempt),
            edits={"review-report.json": json.dumps({"schema": "baton.review-report/1", "verdict": verdict, "findings": "simulated reviewer"})}), 0)
        held.review = attempt
        return held

    def test_13_review_binds_its_own_evidence_to_verdict(self):
        held = self.reviewed()
        self.drive(held.job, held.composed, "review", "completed")
        binding = model_attribution._read(held.control, "provider.attribution-ending", held.review)
        self.assertIsNotNone(binding["verdict_id"])
        self.assertNotEqual(binding["attempt_id"], held.attempt_id)
        self.assertEqual(model_attribution.assessment_of(held.control, held.review)["outcome"], "matched")
        producer_home = model_attribution.selection_of(held.control, held.attempt_id)["delivery"]["home_identity"]
        reviewer_home = model_attribution.selection_of(held.control, held.review)["delivery"]["home_identity"]
        self.assertNotEqual(provider_home.location(self.config["provider_home_root"], producer_home),
                            provider_home.location(self.config["provider_home_root"], reviewer_home))

    def test_14_conflicting_build_holds_before_checkpoint(self):
        self.measured_build = "2.1.999"
        job, control, composed, attempt = self.started()
        self.turn(control, "implementation", attempt, self.mounted(composed, "implementation", attempt), edits={"harness.py": "print('changed')\n"})
        for _ in range(4):
            sweep(job, composed, now=fixtures.NOW)
        self.assertEqual(model_attribution.assessment_of(control, attempt)["cause"], "model-attribution-conflicting")
        self.assertIsNone(model_attribution._read(control, "provider.attribution-ending", attempt))
        self.assertEqual(len(self.invocations), 2)

    def test_32_38_correction_reuses_home_after_positive_runtime_cessation(self):
        from baton_v12.worker_manager import attempts
        held = self.reviewed("changes-requested")
        first = model_attribution.selection_of(held.control, held.attempt_id)["delivery"]
        home = provider_home.location(self.config["provider_home_root"], first["home_identity"]) / "home"
        marker = (home / "session-marker").read_bytes()
        # The runtime reader supplies unknown on these ticks; no forced owner
        # action or failed-preparation terminal is permitted in response.
        with mock.patch.object(attempts, "provider_home_cessation_of", return_value=None):
            for _ in range(12):
                sweep(held.job, held.composed, now=fixtures.NOW)
            self.assertEqual(self.states(held.job, held.composed)["implementation"], "claimed")
            self.assertEqual(json.loads((home.parent / "record.json").read_text())["holder"], held.attempt_id)
        self.drive(held.job, held.composed, "implementation", "waiting", ticks=12)
        worker = self.worker_of(held.composed, "implementation")
        second = next(one for one in worker.stage._prepared if one != held.attempt_id)
        self.assertEqual(json.loads((home.parent / "record.json").read_text())["holder"], second)
        self.assertEqual((home / "session-marker").read_bytes(), marker)
        self.assertEqual(attempts.provider_home_cessation_of(held.control, held.attempt_id)["runtime"], "destroyed")

    def test_16_frozen_evidence_survives_store_reopen_and_detects_log_tampering(self):
        from baton_v12.worker_manager import ControlStore
        held = self.implemented()
        account = model_attribution.assessment_of(held.control, held.attempt_id)
        # A fresh reader over the same durable stores computes exactly the
        # same decision; no process, candidate or verdict effect is repeated.
        with ControlStore.open(held.control.database, incarnation="attribution-restart", clock=lambda: fixtures.NOW) as reopened:
            self.assertEqual(model_attribution.assess(reopened, held.attempt_id), account)
            selected = model_attribution.selection_of(reopened, held.attempt_id)
            log = Path(selected["logs_root"], held.attempt_id, "provider.stdout.log")
            log.write_bytes(fake.terminal("other"))
            from baton_v12.contracts import ContractRefusal
            with self.assertRaises(ContractRefusal):
                model_attribution.assess(reopened, held.attempt_id)
        self.assertEqual(len(self.invocations), 2)

    def test_14_review_without_requested_contributor_records_no_verdict(self):
        held = self.implemented()
        self.drive(held.job, held.composed, "review", "waiting")
        attempt = self.only_attempt(held.composed, "review")
        self.reported = ["different-model"]
        self.turn(held.control, "review", attempt, self.mounted(held.composed, "review", attempt),
            edits={"review-report.json": json.dumps({"schema": "baton.review-report/1", "verdict": "accepted", "findings": "simulated"})})
        for _ in range(4):
            sweep(held.job, held.composed, now=fixtures.NOW)
        self.assertEqual(model_attribution.assessment_of(held.control, attempt)["cause"], "model-attribution-conflicting")
        self.assertIsNone(model_attribution._read(held.control, "provider.attribution-ending", attempt))
        self.assertEqual(self.states(held.job, held.composed)["integration"], "blocked")

    def test_15_foreign_attempt_in_real_frozen_result_is_held(self):
        import claude_agent
        original = claude_agent.ClaudeAgent.work
        def foreign(agent, seen, declared):
            answer = original(agent, seen, declared)
            for output in answer["outputs"]:
                claim = output.get("result_metadata", {}).get("baton.model-attribution/1")
                if claim is not None:
                    claim["attempt_id"] = "another-attempt"
            return answer
        job, control, composed, attempt = self.started()
        with mock.patch.object(claude_agent.ClaudeAgent, "work", foreign):
            self.turn(control, "implementation", attempt, self.mounted(composed, "implementation", attempt), edits={"harness.py": "print('changed')\n"})
        for _ in range(4):
            sweep(job, composed, now=fixtures.NOW)
        self.assertEqual(model_attribution.assessment_of(control, attempt)["cause"], "model-attribution-invalid")
        self.assertIsNone(model_attribution._read(control, "provider.attribution-ending", attempt))

    def test_18_35_40_47_home_and_credentials_are_not_output_or_session_resume(self):
        from baton_v12.worker_manager import intake_receipt_of, load_manifest, frozen_output_of
        held = self.implemented()
        selected = model_attribution.selection_of(held.control, held.attempt_id)
        home = provider_home.location(self.config["provider_home_root"], selected["delivery"]["home_identity"]) / "home"
        self.assertFalse((home / ".claude/.credentials.json").is_symlink())
        self.assertEqual((home / ".claude/.credentials.json").stat().st_ino, Path(self.root, "credential-" + held.attempt_id[:12], "claude").stat().st_ino)
        for artifact in intake_receipt_of(held.control, held.attempt_id)["artifacts"]:
            root = Path(artifact["custody_locator"].removeprefix("file://"))
            for path in root.rglob("*"):
                if path.is_file():
                    self.assertNotIn(self.keep_marker, path.read_bytes())
                    self.assertNotIn(b"not-a-credential", path.read_bytes())
        frozen = frozen_output_of(held.control, held.attempt_id)
        self.assertNotIn(str(home), json.dumps(load_manifest(held.control, frozen["manifest_digest"], "resultManifest")))
        diagnostic = model_attribution.diagnostic_of(held.control, held.attempt_id)
        self.assertIn("retained (fresh invocation)", diagnostic)
        self.assertIn("worker: implementation-worker", diagnostic)
        self.assertIn("holder: " + held.attempt_id, diagnostic)
        self.assertNotIn("resumed", diagnostic)
        for argv in self.invocations:
            self.assertNotIn("--resume", argv)
            self.assertNotIn("--session-id", argv)
        from tools import job_observation
        from baton_v12.job_manager import status
        snapshot = status(held.job, held.composed, observed_at=fixtures.NOW)
        stage = next(one for one in snapshot["jobs"][0]["stages"] if one["kind"] == "implementation")
        self.assertEqual(job_observation._stage_line(stage, fixtures.NOW)["model_attribution"], diagnostic, repr(stage))

    def test_20_separation_is_composed_from_selected_providers_and_models(self):
        from tools.stage_execution import provider_separation
        workers = self.composed_document()["workers"]
        self.assertEqual(provider_separation(workers), "same-provider/same-model-fresh-context")
        workers[1]["deployment"]["provider_contract"]["selection"]["requested_model"] = "different"
        self.assertEqual(provider_separation(workers), "same-provider/different-model")
        workers[1]["deployment"]["provider_contract"]["selection"]["provider"] = "simulated-other"
        self.assertEqual(provider_separation(workers), "provider-diverse")

    def test_34_cross_worker_context_and_checkout_overlap_refuse_preflight(self):
        from tools import stage_execution
        from baton_v12.contracts import ContractRefusal
        document = self.composed_document(line_declared_base=self.base)
        home = self.config["provider_home_root"]
        with self.assertRaises(ContractRefusal):
            stage_execution.held_configuration(document, checkout=home)
        document["workers"][1]["deployment"]["credential_home"] = home
        with self.assertRaises(ContractRefusal):
            stage_execution.held_configuration(document, checkout=self.checkout)

    # -- W385853 instruction delivery. The provider is simulated: these prove
    # what Baton composed, placed, passed and bound, not that a vendor CLI
    # loaded a file or that a model understood the label.

    def test_d2_d3_implementation_turn_carries_role_label_and_exact_worker_instructions(self):
        built = self.built_prompts()
        held = self.implemented()
        (argv,) = self.turns()
        label = self.assert_labelled(argv, "implementation", built)
        canonical = (Path(__file__).resolve().parents[4] / "docs/V12-WORKER-INSTRUCTIONS.md").read_bytes()
        entry = self.config["provider_contract"]["adapter"]["managed_entries"][0]
        self.assertEqual(self.instructions_at_start, [canonical])
        self.assertEqual(entry["sha256"], "sha256:" + __import__("hashlib").sha256(canonical).hexdigest())
        self.assertIn(entry["sha256"].removeprefix("sha256:"), label)
        self.assertIn(policy.HOME + "/.claude/CLAUDE.md", label)
        for required in ("You are running as a Baton native v12 worker.", "Assigned role: implementation.",
                         "Does not apply to you:", "It grants no permission"):
            self.assertIn(required, label)
        # Bound by record, not by printing protocol identity to the model.
        selected = model_attribution.selection_of(held.control, held.attempt_id)
        for private in (held.attempt_id, selected["delivery"]["home_identity"]["job_id"],
                        selected["delivery"]["home_identity"]["worker_id"], "/output", "resum"):
            self.assertNotIn(private, label)
        account = model_attribution.assessment_of(held.control, held.attempt_id)
        self.assertEqual(account["outcome"], "matched")
        self.assertEqual(account["context_label"], policy.context_record(selected["delivery"]["contract"]["adapter"], "implementation"))
        self.assertEqual(account["context_label"]["context_label_digest"], "sha256:" + __import__("hashlib").sha256(label.encode()).hexdigest())
        diagnostic = model_attribution.diagnostic_of(held.control, held.attempt_id)
        for shown in ("Native worker role: implementation", account["context_label"]["context_label_digest"],
                      "worker instructions: " + entry["sha256"], "label reported: yes"):
            self.assertIn(shown, diagnostic)
        # Host-only instruction content reaches no composed channel. The NAME
        # AGENTS.md does appear, in the label, to say it does not apply.
        host = (Path(__file__).resolve().parents[4] / "AGENTS.md").read_text().splitlines()
        host_lines = [line for line in host if len(line) > 40]
        composed = "\n".join([*argv, *(value for env in self.environments for value in env.values())])
        for line in host_lines:
            self.assertNotIn(line, composed)
        self.assertNotIn(host_lines[0].encode(), canonical)

    def test_d2_d3_review_turn_carries_its_own_role_label_in_its_own_home(self):
        built = self.built_prompts()
        held = self.reviewed()
        producer, reviewer = self.turns()
        self.assert_labelled(producer, "implementation", built)
        self.assert_labelled(reviewer, "review", built)
        self.assertEqual(self.instructions_at_start[0], self.instructions_at_start[1])
        self.assertIsNotNone(self.instructions_at_start[1])
        self.assertNotEqual(self.environments[0]["HOME"], self.environments[1]["HOME"])
        self.drive(held.job, held.composed, "review", "completed")
        account = model_attribution.assessment_of(held.control, held.review)
        self.assertEqual(account["context_label"]["role"], "review")
        self.assertNotEqual(account["context_label"]["context_label_digest"],
                            model_attribution.assessment_of(held.control, held.attempt_id)["context_label"]["context_label_digest"])

    def test_d4_correction_replaces_entry_keeps_provider_state_and_is_a_fresh_invocation(self):
        built = self.built_prompts()
        held = self.reviewed("changes-requested")
        first = model_attribution.selection_of(held.control, held.attempt_id)["delivery"]
        home = provider_home.location(self.config["provider_home_root"], first["home_identity"]) / "home"
        self.drive(held.job, held.composed, "implementation", "waiting", ticks=12)
        worker = self.worker_of(held.composed, "implementation")
        second = next(one for one in worker.stage._prepared if one != held.attempt_id)
        # A provider or model altered the managed file and left its own state.
        (home / ".claude/CLAUDE.md").write_bytes(b"simulated provider rewrite")
        (home / ".claude/provider-own").write_bytes(b"simulated provider state")
        with self.fixed_slot(home):
            self.assertEqual(self.turn(held.control, "implementation", second, self.mounted(held.composed, "implementation", second),
                                       edits={"harness.py": "print('corrected')\n"}), 0)
        correction = self.turns()[-1]
        self.assert_labelled(correction, "implementation", built)
        self.assertEqual(self.instructions_at_start[-1], self.instructions_at_start[0])
        self.assertEqual((home / ".claude/provider-own").read_bytes(), b"simulated provider state")
        self.assertEqual((home / "session-marker").read_bytes(), self.keep_marker)
        for argv in self.invocations:
            self.assertNotIn("--resume", argv)
            self.assertNotIn("--session-id", argv)
        self.assertNotIn("resumed", model_attribution.diagnostic_of(held.control, second))

    def test_d4_delivery_is_in_no_candidate_frozen_output_or_custody(self):
        from baton_v12.worker_manager import intake_receipt_of, load_manifest, frozen_output_of
        held = self.implemented()
        canonical = (Path(__file__).resolve().parents[4] / "docs/V12-WORKER-INSTRUCTIONS.md").read_bytes()
        seen = 0
        for artifact in intake_receipt_of(held.control, held.attempt_id)["artifacts"]:
            for path in Path(artifact["custody_locator"].removeprefix("file://")).rglob("*"):
                if path.is_file():
                    seen += 1
                    self.assertNotIn(b"Baton execution context", path.read_bytes())
                    self.assertNotIn(canonical[:200], path.read_bytes())
                    self.assertNotEqual(path.name, "CLAUDE.md")
        self.assertGreater(seen, 0)
        frozen = load_manifest(held.control, frozen_output_of(held.control, held.attempt_id)["manifest_digest"], "resultManifest")
        self.assertNotIn("Baton execution context", json.dumps(frozen))
        selected = model_attribution.selection_of(held.control, held.attempt_id)
        home = provider_home.location(self.config["provider_home_root"], selected["delivery"]["home_identity"]) / "home"
        self.assertEqual(sorted(str(one.relative_to(home)) for one in home.rglob("*") if not one.is_dir()),
                         [".claude/.credentials.json", ".claude/CLAUDE.md", "session-marker"])

    def refused_turn(self):
        job, control, composed, attempt = self.started()
        try:
            status = self.turn(control, "implementation", attempt, self.mounted(composed, "implementation", attempt),
                               edits={"harness.py": "print('changed')\n"})
        except Exception as failure:  # a refusal before the worker loop is still a refusal
            status = failure
        self.assertEqual(status, 1)
        self.assertEqual(self.invocations, [])
        self.assertEqual(self.instructions_at_start, [])
        return job, control, composed, attempt

    def test_d5_changed_template_refuses_before_any_provider(self):
        import provider_policy as worker_policy
        with mock.patch.object(worker_policy, "LABEL_TEMPLATE", worker_policy.LABEL_TEMPLATE + "one more line\n"):
            self.refused_turn()

    def test_d5_absent_packaged_instructions_refuse_before_any_provider(self):
        import provider_policy as worker_policy
        with mock.patch.object(worker_policy, "INSTRUCTIONS_FILE", "absent.md"):
            self.refused_turn()

    def test_d5_changed_packaged_instructions_refuse_before_any_provider(self):
        import provider_policy as worker_policy
        with mock.patch.object(worker_policy, "worker_instructions", return_value=b"changed bytes"):
            self.refused_turn()

    def test_d5_role_outside_the_label_vocabulary_refuses_before_any_provider(self):
        import provider_policy as worker_policy
        actual = worker_policy.context_label
        def narrowed(document, role):
            # The adapter still equals this build's; only the role is not served.
            return actual(dict(document, context_label=dict(document["context_label"])), "integration" if role == "implementation" else role)
        with mock.patch.object(worker_policy, "context_label", side_effect=narrowed):
            self.refused_turn()

    def held_label(self, alter, cause):
        import claude_agent
        original = claude_agent.ClaudeAgent.work
        def reported(agent, seen, declared):
            answer = original(agent, seen, declared)
            for output in answer["outputs"]:
                alter(output.get("result_metadata", {}))
            return answer
        job, control, composed, attempt = self.started()
        with mock.patch.object(claude_agent.ClaudeAgent, "work", reported):
            self.turn(control, "implementation", attempt, self.mounted(composed, "implementation", attempt), edits={"harness.py": "print('changed')\n"})
        for _ in range(6):
            sweep(job, composed, now=fixtures.NOW)
        account = model_attribution.assessment_of(control, attempt)
        self.assertEqual((account["outcome"], account["cause"], account["context_label"]), ("held", cause, None))
        self.assertIsNone(model_attribution._read(control, "provider.attribution-ending", attempt))
        self.assertNotEqual(self.states(job, composed)["implementation"], "completed")
        self.assertNotEqual(self.states(job, composed)["review"], "waiting")
        self.assertEqual(len(self.turns()), 1)
        from baton_v12.worker_manager import ControlStore
        with ControlStore.open(control.database, incarnation="label-restart", clock=lambda: fixtures.NOW) as reopened:
            self.assertEqual(model_attribution.assess(reopened, attempt), account)
        from tools import job_observation
        from baton_v12.job_manager import status
        stage = next(one for one in status(job, composed, observed_at=fixtures.NOW)["jobs"][0]["stages"] if one["kind"] == "implementation")
        self.assertEqual(job_observation._reason(stage, stage.get("state")), "held: " + cause + "; owner action needed")
        self.assertIn("label reported: no", model_attribution.diagnostic_of(control, attempt))

    def held_missing(self):
        self.reported = []
        job, control, composed, attempt = self.started()
        self.turn(control, "implementation", attempt, self.mounted(composed, "implementation", attempt), edits={"harness.py": "print('changed')\n"})
        for _ in range(4):
            sweep(job, composed, now=fixtures.NOW)
        self.assertEqual(model_attribution.assessment_of(control, attempt)["cause"], "model-attribution-missing")
        return job, control, composed, attempt

    def assert_no_accept_offer(self, job, composed):
        from baton_v12.job_manager import status
        from tools import job_observation
        stage = next(one for one in status(job, composed, observed_at=fixtures.NOW)["jobs"][0]["stages"] if one["kind"] == "implementation")
        self.assertNotIn("accept-unconfirmed", job_observation._reason(stage, stage.get("state")))
        self.assertNotIn("accept-unconfirmed", CodexToClaude.decisions(self, job, composed))

    def test_02p_plain_settlement_then_accept_is_refused(self):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import owner_settlement
        job, control, composed, attempt = self.held_missing()
        real_engine = type(self.engine).__call__
        def filtered(engine, argv, **kwargs):
            if argv[1] == "ps" and any(str(word).startswith("name=") for word in argv):
                return engine.answer(stdout="")
            return real_engine(engine, argv, **kwargs)
        operands = {"job_id": self.submission["jobs"][0]["job_id"], "phase": "implementation", "attempt_id": attempt}
        binding = {"runtime_digest": "sha256:" + "0" * 64}
        with mock.patch.object(type(self.engine), "__call__", filtered):
            settled = owner_settlement.settle(job, control, composed, dict(operands, operation_id="plain-settle"), {"participant": "baton.slaw"}, binding)
        self.assertEqual(settled["allocation"]["allocation_state"], "released")
        with self.assertRaisesRegex(ContractRefusal, "attribution acceptance"):
            owner_settlement.settle(job, control, composed, dict(operands, operation_id="late-accept", accept_attribution="unconfirmed"),
                                    {"participant": "baton.slaw"}, binding)
        self.assertIsNone(model_attribution.acceptance_of(control, attempt))
        self.assertEqual(model_attribution.assessment_of(control, attempt)["outcome"], "held")
        self.assert_no_accept_offer(job, composed)

    def test_02p_replaced_attempt_then_accept_is_refused(self):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import episodes, owner_settlement
        job, control, composed, attempt = self.held_missing()
        actual = episodes.episodes_of
        def replaced(store, stage_id):
            # SIMULATED replacement: a newer episode with another attempt is the stage's current one.
            rows = actual(store, stage_id)
            if rows and rows[-1]["attempt_id"] == attempt:
                rows = rows + [dict(rows[-1], episode=rows[-1]["episode"] + 1, attempt_id="attempt-" + "f" * 64)]
            return rows
        operands = {"job_id": self.submission["jobs"][0]["job_id"], "phase": "implementation", "attempt_id": attempt,
                    "operation_id": "accept-replaced", "accept_attribution": "unconfirmed"}
        with mock.patch.object(episodes, "episodes_of", side_effect=replaced):
            with self.assertRaisesRegex(ContractRefusal, "current live attempt"):
                owner_settlement.settle(job, control, composed, operands, {"participant": "baton.slaw"}, {"runtime_digest": "sha256:" + "0" * 64})
            self.assert_no_accept_offer(job, composed)
        self.assertIsNone(model_attribution.acceptance_of(control, attempt))

    def test_02p_cancelled_job_then_accept_is_refused_and_not_offered(self):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import cancellation, owner_settlement
        job, control, composed, attempt = self.held_missing()
        job_id = self.submission["jobs"][0]["job_id"]
        self.assertIn("--accept-unconfirmed-attribution", CodexToClaude.decisions(self, job, composed))
        cancellation.request(job, job_id=job_id, reason="owner cancels before accepting")
        self.assertNotIn("--accept-unconfirmed-attribution", CodexToClaude.decisions(self, job, composed))
        from baton_v12.job_manager import status
        from tools import job_observation
        stage = next(one for one in status(job, composed, observed_at=fixtures.NOW)["jobs"][0]["stages"] if one["kind"] == "implementation")
        self.assertNotIn("model_attribution_acceptance", stage["runtime"])
        reason = job_observation._reason(stage, stage.get("state"))
        for refused in ("accept-unconfirmed", "accepts this result", "cancel-job"):
            self.assertNotIn(refused, reason)
        operands = {"job_id": job_id, "phase": "implementation", "attempt_id": attempt,
                    "operation_id": "accept-cancelled", "accept_attribution": "unconfirmed"}
        with self.assertRaisesRegex(ContractRefusal, "the Job is cancelled"):
            owner_settlement.settle(job, control, composed, operands, {"participant": "baton.slaw"}, {"runtime_digest": "sha256:" + "0" * 64})
        self.assertIsNone(model_attribution.acceptance_of(control, attempt))

    def test_02p_provider_authentication_failure_is_shown_and_not_acceptable(self):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import owner_settlement, status
        from tools import job_observation
        self.reported = []
        self.terminal_changes = {"is_error": True, "result": "Failed to authenticate: OAuth token revoked"}
        job, control, composed, attempt = self.started()
        self.turn(control, "implementation", attempt, self.mounted(composed, "implementation", attempt), edits={"harness.py": "print('changed')\n"})
        for _ in range(4):
            sweep(job, composed, now=fixtures.NOW)
        account = model_attribution.assessment_of(control, attempt)
        self.assertEqual(account["outcome"], "held")
        stage = next(one for one in status(job, composed, observed_at=fixtures.NOW)["jobs"][0]["stages"] if one["kind"] == "implementation")
        reason = job_observation._reason(stage, stage.get("state"))
        self.assertTrue(reason.startswith("held: provider failure: credential"), reason)
        self.assertEqual(model_attribution.provider_failure(control, attempt)["kind"], "credential")
        self.assertNotIn("model-attribution", reason)
        self.assertNotIn("accept-unconfirmed", reason)
        self.assertTrue(model_attribution.diagnostic_of(control, attempt).startswith("Provider failure: credential"))
        assert_provider_failure_views(self, control, attempt, status(job, composed, observed_at=fixtures.NOW), "credential")
        operands = {"job_id": self.submission["jobs"][0]["job_id"], "phase": "implementation", "attempt_id": attempt,
                    "operation_id": "accept-auth-failure", "accept_attribution": "unconfirmed"}
        with self.assertRaisesRegex(ContractRefusal, "provider failure: credential"):
            owner_settlement.settle(job, control, composed, operands, {"participant": "baton.slaw"}, {"runtime_digest": "sha256:" + "0" * 64})
        self.assertIsNone(model_attribution.acceptance_of(control, attempt))
        self.assertIsNone(model_attribution._read(control, "provider.attribution-ending", attempt))

    def test_02p_missing_attribution_offers_owner_acceptance_then_proceeds_to_review(self):
        from baton_v12.contracts import ContractRefusal
        self.reported = []  # the provider ran and succeeded but reported no model use
        job, control, composed, attempt = self.started()
        self.assertEqual(self.turn(control, "implementation", attempt, self.mounted(composed, "implementation", attempt), edits={"harness.py": "print('changed')\n"}), 0)
        for _ in range(4):
            sweep(job, composed, now=fixtures.NOW)
        self.assertEqual(model_attribution.assessment_of(control, attempt)["cause"], "model-attribution-missing")
        decisions = CodexToClaude.decisions(self, job, composed)
        self.assertIn("model-attribution-missing; owner settle-attempt --accept-unconfirmed-attribution", decisions)
        from baton_v12.worker_manager import frozen_output_of, private_verifier
        frozen = frozen_output_of(control, attempt)
        def managed_failure():
            # Only the settled-command check is simulated; the attribution gate is real.
            with mock.patch.object(private_verifier, "completed_failure", return_value=True), \
                 mock.patch.object(private_verifier, "result", side_effect=lambda value: value):
                return private_verifier.bind_failure(control, attempt, {"frozen": {"result_id": frozen["result_id"],
                    "manifest_digest": frozen["manifest_digest"], "disposition": "completed"}, "pending": {}},
                    {"request": "simulated"}, {"result": "simulated"})
        with self.assertRaisesRegex(ContractRefusal, "requires original producer attribution"):
            managed_failure()
        self.assertNotEqual(self.states(job, composed)["review"], "waiting")
        receipt = CodexToClaude.accept(self, job, control, composed, attempt)
        self.assertEqual(CodexToClaude.accept(self, job, control, composed, attempt), receipt)
        accepted = receipt["attribution_acceptance"]
        selected = model_attribution.selection_of(control, attempt)["delivery"]
        self.assertEqual({key: accepted[key] for key in ("requested_model", "basis", "actual_model", "decision", "provider", "participant", "held_cause", "operation_id")},
                         {"requested_model": selected["contract"]["selection"]["requested_model"], "basis": "configured-model",
                          "actual_model": "unconfirmed", "decision": "owner-accepted", "provider": "claude",
                          "participant": selected["home_identity"]["worker_id"],
                          "held_cause": "model-attribution-missing", "operation_id": receipt["operation_id"]})
        bound = managed_failure()
        self.assertEqual(bound["attribution"]["owner_acceptance"]["operation_id"], receipt["operation_id"])
        foreign = dict(model_attribution.assessment_of(control, attempt))
        foreign["owner_acceptance"] = dict(foreign["owner_acceptance"], participant="another-worker")
        self.assertFalse(model_attribution.accepted_producer(control, attempt, foreign))
        self.drive(job, composed, "review", "waiting")
        self.assertEqual(model_attribution._read(control, "provider.attribution-ending", attempt)["owner_acceptance"], receipt["operation_id"])
        self.assertEqual(model_attribution.assessment_of(control, attempt)["outcome"], "owner-accepted-unconfirmed")
        self.assertIn("owner-accepted unconfirmed", model_attribution.diagnostic_of(control, attempt))
        self.assertIn("actual model: unconfirmed", CodexToClaude.decisions(self, job, composed) + json.dumps(
            model_attribution.diagnostic_of(control, attempt)))
        self.assertNotIn("--accept-unconfirmed-attribution", CodexToClaude.decisions(self, job, composed))
        with self.assertRaises(ContractRefusal):
            model_attribution.accept_unconfirmed(control, attempt, operation_id="another", actor={"participant": "baton.slaw"})

    def test_d5_result_without_label_record_is_held_as_missing(self):
        self.held_label(lambda metadata: metadata.pop(policy.LABEL_SCHEMA, None), "context-label-missing")

    def test_d5_result_with_another_label_digest_is_held_as_mismatch(self):
        def alter(metadata):
            if policy.LABEL_SCHEMA in metadata:
                metadata[policy.LABEL_SCHEMA]["context_label_digest"] = policy.context_record(
                    self.config["provider_contract"]["adapter"], "review")["context_label_digest"]
        self.held_label(alter, "context-label-mismatch")

    def test_25_simulated_codex_and_claude_share_policy_and_admit_distinct_lanes(self):
        # This table row is a simulation, not Codex flags or qualification.
        synthetic = copy.deepcopy(policy.REALIZATIONS["claude"])
        synthetic["interaction"]["program"] = "simulated-codex"
        synthetic["credentials"] = {"mode": "seeded-retained", "path": "fixture/credential"}
        original = self.worker
        def worker(role, **members):
            value = original(role, **members)
            if role == "implementation":
                given = value["deployment"]
                selected = dict(given["provider_contract"]["selection"], provider="codex")
                profile = dict(given["provider_contract"]["runtime_profile"], provider="codex")
                adapter = policy.adapter(selected, network=given["network"])
                given.update(provider_contract={"selection": selected, "runtime_profile": profile, "adapter": adapter},
                    credential_slots=["codex"], credential_profile={"codex": given["credential_profile"]["claude"]},
                    profile_digest=digest(profile), profile_name="simulated-codex-profile", adapter_digest=digest(adapter))
                self.submission["jobs"][0]["stages"][0]["profile_name"] = "simulated-codex-profile"
                manifest = copy.deepcopy(given["input_manifest"])
                manifest["runtime_profile_digest"] = digest(profile)
                manifest.pop("manifest_digest"); manifest["manifest_digest"] = digest(manifest)
                given["input_manifest"] = manifest
                self.submission["jobs"][0]["stages"][0]["profile_digest"] = digest(profile)
            return value
        # W385853: a realization is composable only with its instruction
        # delivery tables; the simulated row declares simulated ones.
        with mock.patch.dict(policy.REALIZATIONS, {"codex": synthetic}), mock.patch.dict(policy.MANAGED, {"codex": {"path": "fixture/instructions.md", "kind": policy.INSTRUCTIONS_KIND}}), \
                mock.patch.object(self, "worker", side_effect=worker):
            job, control, composed = self.serving()
            submit(job, self.submission)
            producer, reviewer = (self.worker_of(composed, role).given for role in ("implementation", "review"))
            self.assertEqual(producer["input_manifest"]["tool_policy_digest"], reviewer["input_manifest"]["tool_policy_digest"])
            self.assertNotEqual(producer["adapter_digest"], reviewer["adapter_digest"])
            self.assertEqual(self.states(job, composed)["implementation"], "queued")
            self.assertEqual(self.states(job, composed)["review"], "blocked")
            self.assertEqual(producer["provider_contract"]["adapter"]["participation_sources"], [])

    def test_41_42_43_seeded_provider_refresh_survives_correction_without_export(self):
        import provider_policy as worker_policy
        sentinel = b"SIMULATED-PRIVATE-CREDENTIAL-NOT-A-SECRET"
        realization = copy.deepcopy(policy.REALIZATIONS["claude"])
        realization["credentials"]["mode"] = "seeded-retained"
        self.config["credential_slots"] = ["claude"]
        self.config["credential_profile"] = {"claude": self.config["credential_profile"]["claude"]}
        seen_credentials = []
        original_provider = self.provider
        def factory(**operands):
            runner = original_provider(**operands)
            def run(argv, **options):
                if argv[0] == "claude" and "--version" not in argv:
                    credential = Path(options["env"]["HOME"], ".claude/.credentials.json")
                    seen_credentials.append((credential, credential.read_bytes()))
                    credential.write_bytes(sentinel)
                return runner(argv, **options)
            return run
        with mock.patch.dict(policy.REALIZATIONS, {"claude": realization}), \
             mock.patch.dict(worker_policy.REALIZATIONS, {"claude": realization}), \
             mock.patch.object(self, "provider", side_effect=factory):
            adapter = policy.adapter(self.config["provider_contract"]["selection"], network=self.config["network"])
            self.config["provider_contract"]["adapter"] = adapter
            self.config["adapter_digest"] = digest(adapter)
            held = self.reviewed("changes-requested")
            self.drive(held.job, held.composed, "implementation", "waiting", ticks=12)
            second = next(one for one in self.worker_of(held.composed, "implementation").stage._prepared if one != held.attempt_id)
            self.turn(held.control, "implementation", second, self.mounted(held.composed, "implementation", second), edits={"harness.py": "print('second')\n"})
            self.drive(held.job, held.composed, "implementation", "completed")
            self.assertEqual(seen_credentials[0][1], self.secret.encode())
            self.assertEqual(seen_credentials[-1][0], seen_credentials[0][0])
            self.assertEqual(seen_credentials[-1][1], sentinel)
            self.assertEqual(seen_credentials[0][0].stat().st_mode & 0o777, 0o600)
            for path in Path(self.root).rglob("*"):
                if not path.is_file() or path.is_symlink():
                    continue
                if path in {one[0] for one in seen_credentials}:
                    continue
                self.assertNotIn(sentinel, path.read_bytes(), str(path))
            self.assertEqual(len([one for one in self.invocations if "--version" not in one]), 3)

    def test_seeded_restart_reopens_manager_without_original_source(self):
        self.seeded_restart()

    def test_seeded_missing_credential_refuses_before_source_or_new_runtime(self):
        self.seeded_restart(missing=True)

    def seeded_restart(self, *, missing=False):
        from baton_v12.job_manager import JobStore
        from baton_v12.worker_manager import ControlStore
        from tools import stage_execution
        import provider_policy as worker_policy
        realization = copy.deepcopy(policy.REALIZATIONS["claude"])
        realization["credentials"]["mode"] = "seeded-retained"
        self.config["credential_slots"] = ["claude"]
        self.config["credential_profile"] = {"claude": self.config["credential_profile"]["claude"]}
        with mock.patch.dict(policy.REALIZATIONS, {"claude": realization}), mock.patch.dict(worker_policy.REALIZATIONS, {"claude": realization}):
            adapter = policy.adapter(self.config["provider_contract"]["selection"], network=self.config["network"])
            self.config["provider_contract"]["adapter"] = adapter
            self.config["adapter_digest"] = digest(adapter)
            held = self.reviewed("changes-requested")
            sweep(held.job, held.composed, now=fixtures.NOW)
            selected = model_attribution.selection_of(held.control, held.attempt_id)["delivery"]
            home = provider_home.location(self.config["provider_home_root"], selected["home_identity"]) / "home"
            credential = home / ".claude/.credentials.json"
            credential.write_bytes(b"simulated refreshed credential")
            held.composed.close(); held.job.close(); held.control.close()
            job = JobStore.open(self.job_path, authority_uuid=self.config["authority_uuid"], incarnation="seed-restart", clock=lambda: fixtures.NOW)
            control = ControlStore.open(self.control_path, incarnation="seed-restart", clock=lambda: fixtures.NOW)
            self.addCleanup(job.close); self.addCleanup(control.close)
            from tools.user_credentials import UserCredentialSources
            from baton_v12.worker_manager.credentials import MAX_BEARER
            source = mock.Mock(wraps=UserCredentialSources(str(Path(self.root) / "absent-synthetic-registry.json"), max_bearer=MAX_BEARER))
            composed = stage_execution.operations_from(self.composed_document(line_declared_base=self.base), job, control,
                engine_run=self.engine, credential_provider=source, clock=lambda: fixtures.NOW, checkout=self.checkout)
            self.addCleanup(composed.close); self._composed = composed
            if missing:
                credential.unlink()
                before = len(self.invocations)
                self.drive(job, composed, "implementation", "exceptional", ticks=12)
                source.assert_not_called()
                self.assertEqual(len(self.invocations), before)
                self.assertFalse(credential.exists())
                from baton_v12.worker_manager.attempts import attempt_preparation_failure_of
                # The failure is retained by the actual attempt owner.
                holder = json.loads((home.parent / "record.json").read_text())["holder"]
                failure = attempt_preparation_failure_of(control, holder)
                self.assertIn("credential recovery required", str(failure))
                return
            self.drive(job, composed, "implementation", "waiting", ticks=12)
            second = next(one for one in self.worker_of(composed, "implementation").stage._prepared if one != held.attempt_id)
            self.assertEqual(credential.read_bytes(), b"simulated refreshed credential")
            self.assertEqual(self.turn(control, "implementation", second, self.mounted(composed, "implementation", second), edits={"harness.py": "print('after restart')\n"}), 0)
            self.drive(job, composed, "implementation", "completed")
            source.assert_not_called()
            self.assertEqual(credential.read_bytes(), b"simulated refreshed credential")

    def test_32_restart_after_review_reuses_retained_home(self):
        from baton_v12.job_manager import JobStore
        from baton_v12.worker_manager import ControlStore
        from tools import stage_execution
        held = self.reviewed("changes-requested")
        # Conclude the review without starting a second producer in that sweep.
        sweep(held.job, held.composed, now=fixtures.NOW)
        first = model_attribution.selection_of(held.control, held.attempt_id)["delivery"]
        home = provider_home.location(self.config["provider_home_root"], first["home_identity"]) / "home"
        before = (home / "session-marker").read_bytes()
        held.composed.close()
        held.job.close(); held.control.close()
        job = JobStore.open(self.job_path, authority_uuid=self.config["authority_uuid"], incarnation="home-restart", clock=lambda: fixtures.NOW)
        control = ControlStore.open(self.control_path, incarnation="home-restart", clock=lambda: fixtures.NOW)
        self.addCleanup(job.close); self.addCleanup(control.close)
        composed = stage_execution.operations_from(self.composed_document(line_declared_base=self.base), job, control,
            engine_run=self.engine, credential_provider=lambda provider, reference: self.secret,
            clock=lambda: fixtures.NOW, checkout=self.checkout)
        self.addCleanup(composed.close); self._composed = composed
        self.drive(job, composed, "implementation", "waiting", ticks=12)
        worker = self.worker_of(composed, "implementation")
        second = next(one for one in worker.stage._prepared if one != held.attempt_id)
        self.assertEqual(json.loads((home.parent / "record.json").read_text())["holder"], second)
        self.assertEqual((home / "session-marker").read_bytes(), before)
        selected = model_attribution.selection_of(control, second)
        self.assertEqual(selected["delivery"]["home_identity"], first["home_identity"])

    def test_d3_d4_restart_then_next_provider_turn_replaces_entry_and_binds_label(self):
        # Review M386040 R2: the restart proof continues THROUGH the next
        # provider turn and its ending, over freshly opened stores.
        from baton_v12.job_manager import JobStore
        from baton_v12.worker_manager import ControlStore
        from tools import stage_execution
        built = self.built_prompts()
        held = self.reviewed("changes-requested")
        sweep(held.job, held.composed, now=fixtures.NOW)
        first = model_attribution.selection_of(held.control, held.attempt_id)["delivery"]
        home = provider_home.location(self.config["provider_home_root"], first["home_identity"]) / "home"
        held.composed.close()
        held.job.close(); held.control.close()
        job = JobStore.open(self.job_path, authority_uuid=self.config["authority_uuid"], incarnation="label-restart", clock=lambda: fixtures.NOW)
        control = ControlStore.open(self.control_path, incarnation="label-restart", clock=lambda: fixtures.NOW)
        self.addCleanup(job.close); self.addCleanup(control.close)
        composed = stage_execution.operations_from(self.composed_document(line_declared_base=self.base), job, control,
            engine_run=self.engine, credential_provider=lambda provider, reference: self.secret,
            clock=lambda: fixtures.NOW, checkout=self.checkout)
        self.addCleanup(composed.close); self._composed = composed
        self.drive(job, composed, "implementation", "waiting", ticks=12)
        second = next(one for one in self.worker_of(composed, "implementation").stage._prepared if one != held.attempt_id)
        self.assertEqual(model_attribution.selection_of(control, second)["delivery"]["home_identity"], first["home_identity"])
        (home / ".claude/CLAUDE.md").write_bytes(b"simulated provider rewrite before restart")
        (home / ".claude/provider-own").write_bytes(b"simulated provider state")
        before = len(self.turns())
        with self.fixed_slot(home):
            self.assertEqual(self.turn(control, "implementation", second, self.mounted(composed, "implementation", second),
                                       edits={"harness.py": "print('after restart')\n"}), 0)
        self.assertEqual(len(self.turns()), before + 1)
        self.assert_labelled(self.turns()[-1], "implementation", built, builder="_prompt")
        canonical = (Path(__file__).resolve().parents[4] / "docs/V12-WORKER-INSTRUCTIONS.md").read_bytes()
        self.assertEqual(self.instructions_at_start[-1], canonical)
        self.assertEqual((home / ".claude/CLAUDE.md").read_bytes(), canonical)
        self.assertEqual((home / ".claude/provider-own").read_bytes(), b"simulated provider state")
        self.assertEqual((home / "session-marker").read_bytes(), self.keep_marker)
        self.assertEqual(self.environments[-1]["HOME"], self.environments[0]["HOME"])
        for _ in range(6):
            sweep(job, composed, now=fixtures.NOW)
        self.assert_recorded(control, second, "implementation")
        self.assertIsNotNone(model_attribution._read(control, "provider.attribution-ending", second)["checkpoint_id"])
        for argv in self.invocations:
            self.assertNotIn("--resume", argv)
            self.assertNotIn("--session-id", argv)

    def caller_prompt_turn(self, role):
        """One `invoke_provider` call as the proved launch, optionally with
        another launch role, and nothing after it: an invocation prepares its
        private child roots exactly once, so this probe ends the turn there."""
        import claude_agent
        room = os.path.realpath(os.path.join(self.root, "caller-room"))
        os.makedirs(room)
        seen_by = {}
        def calling(agent, seen, declared):
            seen_by["launch_role"] = seen["role"]
            try:
                seen_by["answer"] = agent.invoke_provider(prompt="caller prompt, verbatim", room=room,
                                                          seen=seen if role is None else dict(seen, role=role))
            except claude_agent.TaskRefusal as refusal:
                seen_by["refusal"] = refusal
            raise claude_agent.TaskRefusal("the caller-prompt probe ends this turn")
        job, control, composed, attempt = self.started()
        with mock.patch.object(claude_agent.ClaudeAgent, "work", calling):
            self.assertEqual(self.turn(control, "implementation", attempt, self.mounted(composed, "implementation", attempt)), 1)
        self.assertEqual(seen_by["launch_role"], "implementation")
        return seen_by

    def test_d3_caller_prompt_turn_carries_the_label_of_the_proved_launch_role(self):
        # Review M386040 R2, the `invoke_provider` row: under a selected
        # provider policy a caller-supplied prompt is labelled with the role
        # of the launch the caller proved, and is otherwise passed verbatim.
        seen_by = self.caller_prompt_turn(None)
        self.assertTrue(seen_by["answer"]["ok"], seen_by)
        adapter = self.config["provider_contract"]["adapter"]
        (caller,) = self.turns()
        self.assertEqual(caller[-1], policy.context_label(adapter, "implementation").decode() + "\n" + "caller prompt, verbatim")
        self.assertEqual(caller, policy.argv(adapter, self.config["provider_contract"]["selection"], caller[-1]))
        # NOT ASSERTED, AND REPORTED: `invoke_provider` prepares the child
        # home before it binds the caller's launch, so this entry point does
        # not place the managed entry. No production caller launches under a
        # labelled role (see the refusal proof below), so that is unreachable
        # today; this test proves the label and argv of the row only.

    def test_d3_caller_prompt_turn_refuses_the_integration_role_before_any_provider(self):
        # The one production caller of `invoke_provider` is the integration
        # workload, and `integration` is not a role the label vocabulary
        # serves. Such a turn under a selected provider policy refuses before
        # any provider process. This proves that refusal; it is NOT coverage
        # of an integration delivery, which this slice does not provide.
        import claude_agent
        # 084B3 (and the role-free rule, owner Round 12: integration stays an
        # operation, never a worker-served role): every template-stage attempt
        # now carries its assignment context, composed for the launch's role,
        # so the integration turn is refused by that guard, still before any
        # provider and before the label would be composed.
        seen_by = self.caller_prompt_turn("integration")
        self.assertNotIn("answer", seen_by)
        self.assertEqual(str(seen_by["refusal"]), "the native handoff context was composed for the "
                         "'implementation' role and this is a integration turn")
        self.assertEqual(self.invocations, [])
        self.assertEqual(self.instructions_at_start, [])
        worker = Path(claude_agent.__file__).parent
        callers = sorted(path.name for path in worker.glob("*.py") if "invoke_provider(" in path.read_text() and path.name != "claude_agent.py")
        # The Codex override delegates only after its R1 operand guard;
        # it adds no integration-role support and has no native realization.
        self.assertEqual(callers, ["codex_agent.py", "integration_workload.py"])
        self.assertEqual(self.config["provider_contract"]["adapter"]["context_label"]["roles"], ["implementation", "review"])

    def test_26_actual_argv_or_environment_drift_refuses_before_provider(self):
        import claude_agent
        job, control, composed, attempt = self.started()
        roots = self.mounted(composed, "implementation", attempt)
        with mock.patch.object(claude_agent.ClaudeAgent, "provider_arguments", ("--invented-drift",)):
            self.assertNotEqual(self.turn(control, "implementation", attempt, roots), 0)
        self.assertEqual(self.invocations, [])

    def test_27_28_changed_tool_policy_refuses_before_any_runtime(self):
        from baton_v12.contracts import ContractRefusal
        from tools import stage_execution
        document = self.composed_document(line_declared_base=self.base)
        manifest = document["workers"][1]["deployment"]["input_manifest"]
        manifest["tool_policy_digest"] = "sha256:" + "f" * 64
        manifest.pop("manifest_digest"); manifest["manifest_digest"] = digest(manifest)
        with self.assertRaises(ContractRefusal):
            stage_execution.held_configuration(document, checkout=self.checkout)

    def test_44_simulated_authentication_failure_has_no_key_or_fallback(self):
        import claude_agent
        old = self.provider
        def factory(**operands):
            runner = old(**dict(operands, status=1))
            def run(argv, **options):
                self.assertFalse(any("API_KEY" in key for key in options.get("env", {})))
                answer = runner(argv, **options)
                return answer
            return run
        job, control, composed, attempt = self.started()
        self.reported = None
        with mock.patch.object(self, "provider", side_effect=factory):
            self.turn(control, "implementation", attempt, self.mounted(composed, "implementation", attempt))
        self.assertEqual(len(self.invocations), 2)  # build probe and one provider; no retry
        # Existing provider-terminal owns the typed authentication/API failure.
        terminal = claude_agent.ClaudeAgent().provider_terminal(1,
            b'{"type":"result","subtype":"error_during_execution","is_error":true,"errors":["authentication failed"]}', partial=False)
        self.assertFalse(terminal["ok"])
        self.assertIsNotNone(terminal["failure_reason"])

    def test_26_environment_drift_refuses_before_build_probe(self):
        import claude_agent
        original = claude_agent.ClaudeAgent._revalidated_environment
        def changed(agent, scratch, environment):
            return dict(original(agent, scratch, environment), ANTHROPIC_API_KEY="synthetic-disallowed")
        job, control, composed, attempt = self.started()
        with mock.patch.object(claude_agent.ClaudeAgent, "_revalidated_environment", changed):
            self.assertNotEqual(self.turn(control, "implementation", attempt, self.mounted(composed, "implementation", attempt)), 0)
        self.assertEqual(self.invocations, [])

    def test_17_legacy_result_without_attribution_is_held_under_new_selection(self):
        import claude_agent
        original = claude_agent.ClaudeAgent.work
        def pre_change(agent, seen, declared):
            answer = original(agent, seen, declared)
            for output in answer["outputs"]:
                output.get("result_metadata", {}).pop("baton.model-attribution/1", None)
            return answer
        job, control, composed, attempt = self.started()
        with mock.patch.object(claude_agent.ClaudeAgent, "work", pre_change):
            self.assertEqual(self.turn(control, "implementation", attempt, self.mounted(composed, "implementation", attempt), edits={"harness.py": "print('changed')\n"}), 0)
        for _ in range(4):
            sweep(job, composed, now=fixtures.NOW)
        self.assertEqual(model_attribution.assessment_of(control, attempt)["cause"], "model-attribution-missing")
        self.assertIsNone(model_attribution._read(control, "provider.attribution-ending", attempt))
        self.assertNotEqual(self.states(job, composed)["review"], "waiting")
        self.assertEqual(len(self.invocations), 2)

    def test_16_restart_between_result_and_ending_uses_original_evidence(self):
        from baton_v12.job_manager import JobStore
        from baton_v12.worker_manager import ControlStore
        from tools import stage_execution
        job, control, composed, attempt = self.started()
        self.assertEqual(self.turn(control, "implementation", attempt, self.mounted(composed, "implementation", attempt), edits={"harness.py": "print('changed')\n"}), 0)
        self.assertIsNone(model_attribution.assessment_of(control, attempt))
        selected = model_attribution.selection_of(control, attempt)
        composed.close(); job.close(); control.close()
        job = JobStore.open(self.job_path, authority_uuid=self.config["authority_uuid"], incarnation="before-ending", clock=lambda: fixtures.NOW)
        control = ControlStore.open(self.control_path, incarnation="before-ending", clock=lambda: fixtures.NOW)
        self.addCleanup(job.close); self.addCleanup(control.close)
        composed = stage_execution.operations_from(self.composed_document(line_declared_base=self.base), job, control,
            engine_run=self.engine, credential_provider=lambda provider, reference: self.secret,
            clock=lambda: fixtures.NOW, checkout=self.checkout)
        self.addCleanup(composed.close); self._composed = composed
        self.drive(job, composed, "implementation", "completed")
        self.assertEqual(model_attribution.selection_of(control, attempt), selected)
        self.assertEqual(model_attribution.assessment_of(control, attempt)["outcome"], "matched")
        self.assertIsNotNone(model_attribution._read(control, "provider.attribution-ending", attempt)["checkpoint_id"])
        self.assertEqual(len(self.invocations), 2)

    def test_30_a_legacy_reviewer_with_another_tool_policy_serves_the_selected_job(self):
        """02O (owner ruling 2026-12-12): tool policy is WORKER-LOCAL. A
        legacy-layout reviewer whose tool policy differs from the selected
        implementer's is held to the SAME Job input identity and is admitted
        by the worker's own Job check on the Job's real, well-formed review
        stage row; before 02O this refused as "another bootstrap input"."""
        from baton_v12.worker_manager import provider_context as context
        from baton_v12.job_manager.submission import job_of, stages_of
        from tools import stage_execution
        document = self.composed_document(line_declared_base=self.base)
        legacy = document["workers"][1]["deployment"]
        legacy["schema"] = single_worker.LAYOUT_CONFIG_SCHEMA
        legacy.pop("provider_contract"); legacy.pop("provider_home_root")
        manifest = legacy["input_manifest"]
        manifest["tool_policy_digest"] = digest({"schema": "baton.worker-tool-policy/1",
            "argv_policy": dict(context.ARGV_POLICY), "environment_policy": dict(context.ENVIRONMENT_POLICY)})
        manifest.pop("manifest_digest"); manifest["manifest_digest"] = digest(manifest)
        selected = document["workers"][0]["deployment"]["input_manifest"]
        self.assertNotEqual(selected["tool_policy_digest"], manifest["tool_policy_digest"])
        job, control, composed = self.serving(workers=document["workers"])
        submit(job, self.submission)
        job_id = self.submission["jobs"][0]["job_id"]
        stage = next(one for one in stages_of(job, job_id) if one["kind"] == "review")
        self.assertEqual(stage["job_id"], job_id)
        worker = self.worker_of(composed, "review")
        worker._matches(stage, job_of(job, job_id))
        self.assertEqual(self.invocations, [])

    def test_31_override_home_location_refuses_before_runtime(self):
        from baton_v12.contracts import ContractRefusal
        from tools import stage_execution
        document = self.composed_document(line_declared_base=self.base)
        document["workers"][0]["deployment"]["provider_home_root"] = os.path.join(self.root, "override-home")
        with self.assertRaises(ContractRefusal):
            stage_execution.held_configuration(document, checkout=self.checkout)
        self.assertEqual(self.invocations, [])

    def test_46_managed_credential_collision_refuses_composition(self):
        from baton_v12.contracts import ContractRefusal
        from tools import stage_execution
        document = self.composed_document(line_declared_base=self.base)
        deployment = document["workers"][0]["deployment"]
        adapter = deployment["provider_contract"]["adapter"]
        adapter["managed_entries"] = [{"path": adapter["credential"]["path"], "content": "simulated"}]
        deployment["adapter_digest"] = digest(adapter)
        with self.assertRaises(ContractRefusal):
            stage_execution.held_configuration(document, checkout=self.checkout)
        self.assertEqual(self.invocations, [])

    def test_45_same_seed_reference_allows_two_workers_and_two_jobs(self):
        realization = copy.deepcopy(policy.REALIZATIONS["claude"])
        realization["credentials"]["mode"] = "seeded-retained"
        self.config["credential_slots"] = ["claude"]
        self.config["credential_profile"] = {"claude": self.config["credential_profile"]["claude"]}
        with mock.patch.dict(policy.REALIZATIONS, {"claude": realization}):
            adapter = policy.adapter(self.config["provider_contract"]["selection"], network=self.config["network"])
            self.config["provider_contract"]["adapter"] = adapter
            self.config["adapter_digest"] = digest(adapter)
            second = copy.deepcopy(self.submission["jobs"][0])
            second["job_id"] = "job-b"
            for stage in second["stages"]:
                for edge in stage["depends_on"]:
                    edge["job_id"] = "job-b"
            self.submission["jobs"].append(second)
            job, control, composed = self.serving()
            producer, reviewer = (self.worker_of(composed, role).given for role in ("implementation", "review"))
            self.assertEqual(producer["credential_profile"], reviewer["credential_profile"])
            self.assertEqual(producer["provider_contract"]["adapter"]["credential"]["mode"], "seeded-retained")
            submit(job, self.submission)
            from baton_v12.job_manager import status
            snapshot = status(job, composed, observed_at=fixtures.NOW)
            self.assertEqual({one["job_id"] for one in snapshot["jobs"]}, {"job-a", "job-b"})
            self.assertEqual(self.invocations, [])

    def test_R1_prestart_failure_releases_home_to_successor_and_fences_old_start(self):
        from baton_v12.worker_manager import attempts
        from baton_v12.job_manager import submission
        from baton_v12.contracts import ContractRefusal
        job, control, composed = self.serving()
        submit(job, self.submission)
        with mock.patch.object(launch, "materialize", side_effect=ContractRefusal("refused", "precondition", "simulated pre-start delivery failure")):
            for _ in range(12):
                sweep(job, composed, now=fixtures.NOW)
        self.assertEqual(self.states(job, composed)["implementation"], "exceptional")
        worker = self.worker_of(composed, "implementation")
        record_path, = Path(self.config["provider_home_root"]).glob("*/*/record.json")
        record = json.loads(record_path.read_text()); previous = record["holder"]
        self.assertEqual(attempts.provider_home_cessation_of(control, previous)["ended_before_start"], True)
        self.assertEqual(self.invocations, [])
        engine = mock.Mock()
        with self.assertRaisesRegex(ContractRefusal, "preparation already ended"):
            attempts.request_runtime_start(control, engine, attempt_id=previous)
        engine.start.assert_not_called()
        # Explicit successor at the runtime owner boundary, not an automatic
        # Job retry policy. The normal home acquisition and typed mount run.
        successor = "simulated-successor-after-prestart-failure"
        attempts.record_attempt(control, attempt_id=successor, adapter_name="docker",
            adapter_digest=self.config["adapter_digest"], profile_digest=self.config["profile_digest"])
        stage = dict(next(one for one in submission.stage_rows(job) if one["kind"] == "implementation"), attempt_id=successor)
        worker._hold_provider_home(stage)
        selected = model_attribution.selection_of(control, successor)["delivery"]
        mount = provider_home.HomeMount(self.config["provider_home_root"], **selected["home_identity"], attempt_id=successor)
        self.assertEqual(mount.boundary()[0], str(record_path.parent / "home"))
        self.assertEqual(json.loads(record_path.read_text())["holder"], successor)
        self.assertEqual(self.invocations, [])

    def test_R1a_failed_home_creation_releases_preparing_holder_to_successor(self):
        from baton_v12.worker_manager import attempts
        from baton_v12.job_manager import submission
        job, control, composed = self.serving()
        submit(job, self.submission)
        root = os.path.realpath(self.config["provider_home_root"])
        original = os.mkdir
        hits = []
        def full(path, *args, **kwargs):
            if path == "home" and kwargs.get("dir_fd") is not None and os.readlink("/proc/self/fd/" + str(kwargs["dir_fd"])).startswith(root + os.sep):
                hits.append(path)
                raise OSError(28, "simulated disk full during final home creation")
            return original(path, *args, **kwargs)
        with mock.patch.object(os, "mkdir", side_effect=full):
            for _ in range(12):
                sweep(job, composed, now=fixtures.NOW)
        self.assertTrue(hits)
        self.assertEqual(self.states(job, composed)["implementation"], "exceptional")
        record_path, = Path(root).glob("*/*/record.json")
        record = json.loads(record_path.read_text())
        previous = record["holder"]
        self.assertEqual(record["state"], "preparing")
        self.assertFalse((record_path.parent / "home").exists())
        evidence = attempts.provider_home_cessation_of(control, previous)
        self.assertTrue(evidence["ended_before_start"])
        self.assertTrue(provider_home.ceased(evidence, previous))
        # An explicitly supplied successor, not an automatic Job retry.
        successor = "simulated-successor-after-home-creation-failure"
        attempts.record_attempt(control, attempt_id=successor, adapter_name="docker",
            adapter_digest=self.config["adapter_digest"], profile_digest=self.config["profile_digest"])
        stage = dict(next(one for one in submission.stage_rows(job) if one["kind"] == "implementation"), attempt_id=successor)
        worker = self.worker_of(composed, "implementation")
        worker._hold_provider_home(stage)
        selected = model_attribution.selection_of(control, successor)["delivery"]
        mount = provider_home.HomeMount(root, **selected["home_identity"], attempt_id=successor)
        self.assertEqual(mount.boundary()[0], str(record_path.parent / "home"))
        updated = json.loads(record_path.read_text())
        self.assertEqual(updated, dict(record, holder=successor, state="ready"))
        worker._hold_provider_home(stage)
        self.assertEqual(json.loads(record_path.read_text()), updated)
        self.assertEqual(self.invocations, [])

    def test_R1_requested_start_without_cessation_keeps_home_pending(self):
        from baton_v12.worker_manager import attempts, oci
        job, control, composed = self.serving()
        submit(job, self.submission)
        # Interrupt the actual adapter call AFTER the durable start intent.
        with mock.patch.object(oci.OciAdapter, "start", side_effect=KeyboardInterrupt("simulated lost start caller")):
            with self.assertRaises(KeyboardInterrupt):
                for _ in range(12):
                    sweep(job, composed, now=fixtures.NOW)
        record_path, = Path(self.config["provider_home_root"]).glob("*/*/record.json")
        record = json.loads(record_path.read_text()); previous = record["holder"]
        evidence = attempts.provider_home_cessation_of(control, previous)
        self.assertEqual(evidence["runtime"], "start-requested")
        self.assertFalse(provider_home.ceased(evidence, previous))
        with self.assertRaises(provider_home.HomePending):
            provider_home.acquire(self.config["provider_home_root"], **record["identity"], attempt_id="simulated-successor",
                previous_runtime=lambda holder: attempts.provider_home_cessation_of(control, holder))
        self.assertEqual(json.loads(record_path.read_text()), record)
        self.assertEqual(self.invocations, [])

    def test_R3_held_cause_and_owner_action_survive_passes_and_restart(self):
        from baton_v12.job_manager import status, JobStore
        from baton_v12.worker_manager import ControlStore
        from tools import stage_execution, job_observation
        self.reported = None
        job, control, composed, attempt = self.started()
        self.turn(control, "implementation", attempt, self.mounted(composed, "implementation", attempt), edits={"harness.py": "print('changed')\n"})
        def check():
            for _ in range(5):
                sweep(job, composed, now=fixtures.NOW)
            snapshot = status(job, composed, observed_at=fixtures.NOW)
            stage = next(one for one in snapshot["jobs"][0]["stages"] if one["kind"] == "implementation")
            self.assertEqual(stage["runtime"]["model_attribution_hold"], "model-attribution-missing")
            # 02P: a frozen, non-failed result held as missing names the owner's explicit acceptance.
            self.assertEqual(job_observation.stage_view(stage, fixtures.NOW)["reason"], "held: model-attribution-missing; owner settle-attempt --accept-unconfirmed-attribution accepts this result with the requested model recorded and the actual model unconfirmed")
            self.assertEqual(len(self.invocations), 2)
            self.assertNotEqual(self.states(job, composed)["review"], "waiting")
        check()
        composed.close(); job.close(); control.close()
        job = JobStore.open(self.job_path, authority_uuid=self.config["authority_uuid"], incarnation="held-restart", clock=lambda: fixtures.NOW)
        control = ControlStore.open(self.control_path, incarnation="held-restart", clock=lambda: fixtures.NOW)
        self.addCleanup(job.close); self.addCleanup(control.close)
        composed = stage_execution.operations_from(self.composed_document(line_declared_base=self.base), job, control,
            engine_run=self.engine, credential_provider=lambda provider, reference: self.secret,
            clock=lambda: fixtures.NOW, checkout=self.checkout)
        self.addCleanup(composed.close); self._composed = composed
        check()


class SelectedHandoffCase(SelectedBase, handoffs.HandoffJobCase):
    """Review M386040 R2: the native handoff rows under a selected provider
    policy. Real composed owners and worker; the provider is the same
    simulated seam. `HandoffJobCase` supplies the `/3` template Job and the
    bootstrap-composed routing; `SelectedBase` supplies the selection."""
    started = handoffs.HandoffJobCase.started

    def test_d3_continuation_and_response_turns_carry_role_label_entry_and_record(self):
        built = self.built_prompts()
        canonical = (Path(__file__).resolve().parents[4] / "docs/V12-WORKER-INSTRUCTIONS.md").read_bytes()
        held = self.yielded()                      # implementation stops at a clarification
        self.assertEqual(len(self.turns()), 1)
        self.assert_labelled(self.turns()[0], "implementation", built, builder="_handoff_prompt")
        home = provider_home.location(self.config["provider_home_root"],
            model_attribution.selection_of(held.control, held.attempt_id)["delivery"]["home_identity"]) / "home"
        held = self.answered(held)                 # the reviewer's clarification response
        self.assertEqual(len(self.turns()), 2)
        self.assert_labelled(self.turns()[1], "review", built, builder="_response_prompt")
        held = self.resumed(held)                  # the continuation attempt on the retained checkpoint
        (home / ".claude/CLAUDE.md").write_bytes(b"simulated provider rewrite")
        (home / ".claude/provider-own").write_bytes(b"simulated provider state")
        with self.fixed_slot(home):
            self.assertEqual(self.turn(held.control, "implementation", held.resumed, held.resumed_roots,
                                       edits={"harness.py": "print('the finished harness')\n"}), 0)
        self.assertEqual(len(self.turns()), 3)
        continuation = self.turns()[2]
        self.assert_labelled(continuation, "implementation", built, builder="_handoff_prompt")
        self.assertIn(handoffs.ANSWER["body"], continuation[-1])
        # Every turn started with the exact entry in place; the continuation
        # reused the first attempt's home and kept provider-owned state.
        self.assertEqual(self.instructions_at_start, [canonical] * 3)
        self.assertEqual(self.environments[2]["HOME"], self.environments[0]["HOME"])
        self.assertNotEqual(self.environments[1]["HOME"], self.environments[0]["HOME"])
        self.assertEqual((home / ".claude/provider-own").read_bytes(), b"simulated provider state")
        for _ in range(8):
            sweep(held.job, held.composed, now=fixtures.NOW)
        self.assert_recorded(held.control, held.attempt_id, "implementation")
        self.assert_recorded(held.control, held.review, "review")
        self.assert_recorded(held.control, held.resumed, "implementation")
        labels = {attempt: model_attribution.assessment_of(held.control, attempt)["context_label"]["context_label_digest"]
                  for attempt in (held.attempt_id, held.review, held.resumed)}
        self.assertEqual(labels[held.attempt_id], labels[held.resumed])
        self.assertNotEqual(labels[held.attempt_id], labels[held.review])
        for argv in self.invocations:
            self.assertNotIn("--resume", argv)
            self.assertNotIn("--session-id", argv)


class QualificationCredentialPreparation(unittest.TestCase):
    """Synthetic credentials only; no engine, model, or real user registry."""
    def setUp(self):
        import tempfile
        from tests.manager.disk_roots import disk_backed_root
        self.temp = tempfile.TemporaryDirectory(dir=disk_backed_root())
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.run = self.root / "run"
        self.run.mkdir(mode=0o700)
        self.source = self.root / "synthetic-source"
        self.source.write_bytes(b"synthetic qualification seed")
        self.source.chmod(0o600)
        self.config = self.root / "synthetic-source.json"
        self.config.write_text(json.dumps({"reference": "synthetic", "path": str(self.source)}))
        self.config.chmod(0o600)
        self.selection = dict(execution_root=str(self.run), uid=os.getuid(), gid=os.getgid(),
            authorization_credential_copy="synthetic-only", credential_source_reference="synthetic",
            credential_path_evidence="synthetic", credential_storage_mode_evidence="synthetic",
            private_retention_and_cleanup_owner="synthetic", refresh_copy_disposition="retain synthetic",
            codex_home_relative_to_home="synthetic-codex", credential_relative_path="synthetic-auth",
            instruction_relative_to_home="synthetic-codex/instructions.md")

    def prepare(self, **changes):
        from tools.qualification_credentials import prepare_selected
        return prepare_selected(dict(self.selection, **changes), str(self.config))

    def test_automated_copy_and_restart_without_config_or_source(self):
        self.assertEqual(self.prepare()["credential_lifecycle"], "ready")
        credential = self.run / "live/home/synthetic-codex/synthetic-auth"
        self.assertEqual(credential.read_bytes(), b"synthetic qualification seed")
        self.assertEqual(credential.stat().st_mode & 0o777, 0o600)
        self.assertNotEqual(credential.stat().st_ino, self.source.stat().st_ino)
        credential.write_bytes(b"synthetic refreshed qualification seed")
        self.source.unlink(); self.config.unlink()
        self.assertEqual(self.prepare()["credential_lifecycle"], "ready")
        self.assertEqual(credential.read_bytes(), b"synthetic refreshed qualification seed")

    def test_missing_credential_or_lifecycle_never_reseeds(self):
        from baton_v12.provider_policy import PolicyRefusal
        self.prepare()
        credential = self.run / "live/home/synthetic-codex/synthetic-auth"
        credential.unlink()
        with self.assertRaisesRegex(PolicyRefusal, "credential recovery required"):
            self.prepare()
        self.assertFalse(credential.exists())
        (self.run / "live/credential-state/credential.json").unlink()
        with self.assertRaisesRegex(provider_home.HomeRefusal, "credential recovery required"):
            self.prepare()
        self.assertFalse(credential.exists())

    def test_unselected_copy_refuses_before_source_access_or_writes(self):
        self.config.unlink(); self.source.unlink()
        with self.assertRaisesRegex(ValueError, "selection is incomplete"):
            self.prepare(authorization_credential_copy=None)
        self.assertEqual(list(self.run.iterdir()), [])

    def test_source_reference_mismatch_is_recovery_without_copy(self):
        with self.assertRaisesRegex(ValueError, "source reference disagrees"):
            self.prepare(credential_source_reference="other")
        self.assertFalse((self.run / "live/home/synthetic-codex/synthetic-auth").exists())
        with self.assertRaisesRegex(provider_home.HomeRefusal, "credential recovery required"):
            self.prepare()

    def test_subscription_byte_bounds_and_exact_copy(self):
        from baton_v12.provider_policy.home import MAX_SUBSCRIPTION_BYTES
        for size in (0, MAX_SUBSCRIPTION_BYTES - 1, MAX_SUBSCRIPTION_BYTES, MAX_SUBSCRIPTION_BYTES + 1):
            with self.subTest(size=size):
                run = self.root / ("bound-" + str(size)); run.mkdir(mode=0o700)
                raw = b"\xc3\xa9" * (size // 2) + (b"\xff" if size % 2 else b"")
                self.source.write_bytes(raw)
                if not 0 < size <= MAX_SUBSCRIPTION_BYTES:
                    with self.assertRaises(ValueError) as raised: self.prepare(execution_root=str(run))
                    self.assertNotIn("é", str(raised.exception))
                else:
                    self.prepare(execution_root=str(run))
                    target = run / "live/home/synthetic-codex/synthetic-auth"
                    self.assertEqual(target.read_bytes(), raw)
                    target.write_bytes(b"x" * (MAX_SUBSCRIPTION_BYTES+1))
                    from baton_v12.provider_policy import PolicyRefusal
                    with self.assertRaises(PolicyRefusal): self.prepare(execution_root=str(run))


class CodexToClaude(SelectedBase):
    """Synthetic providers at normal invocation boundary; real pipeline owners."""
    def setUp(self):
        super().setUp()
        import provider_policy as worker_policy
        from tests.manager import codex_fixtures
        self.codex_selected = dict(codex_fixtures.SELECTED)
        adapter = policy.adapter(self.codex_selected, network=self.config["network"])
        profile = dict(self.config["provider_contract"]["runtime_profile"], provider="codex", cli_build="0.169.0")
        self.codex_contract = dict(selection=self.codex_selected, adapter=adapter, runtime_profile=profile)
        self.codex_profile = digest(profile)
        self.submission["jobs"][0]["stages"][0]["profile_name"] = "synthetic-codex"
        self.submission["jobs"][0]["stages"][0]["profile_digest"] = self.codex_profile
        # The CURRENT value of the assigned fixture subscription; a test
        # rotates it between attempts. Never a real credential.
        self.subscription_value = b"SYNTHETIC SUBSCRIPTION FILE\n"
        self.review_subscription_value = b"SYNTHETIC INDEPENDENT REVIEW FILE\n"
        self.subscription_requests = []

    def serving(self, **members):
        from tools import stage_execution
        original = stage_execution.operations_from
        case = self
        class SyntheticSources:
            def __call__(self, *args): return case.secret
            def resolve_file(self, provider, reference):
                case.subscription_requests.append((provider, reference))
                if reference == "independent-review-subscription":
                    return case.review_subscription_value
                case.assertEqual((provider, reference), ("fixture", "fixture/one"))
                return case.subscription_value
        def compose(*args, **kwargs):
            kwargs["credential_provider"] = SyntheticSources()
            return original(*args, **kwargs)
        with mock.patch.object(stage_execution, "operations_from", side_effect=compose):
            answer = super().serving(**members)
        self.image_test_control = answer[1]
        return answer

    def quiescing(self):
        engine = super().quiescing()
        original = type(engine).__call__
        def observed(engine, argv, **options):
            if hasattr(self, "image_test_control"):
                self.assertFalse(self.image_test_control._connection.in_transaction)
            answer = original(engine, argv, **options)
            if argv[1:4] == ["inspect", "--type", "container"] and answer["status"] == 0:
                document = json.loads(answer["stdout"])
                document["Image"] = engine.image
                document["Config"] = {"Labels": engine.labels}
                document["State"]["StartedAt"] = "2026-11-25T00:00:00Z"
                if getattr(self, "omit_image_evidence", False):
                    document.pop("Image")
                answer = dict(answer, stdout=json.dumps(document))
            return answer
        self.enterContext(mock.patch.object(type(engine), "__call__", observed))
        return engine

    def worker(self, role, **members):
        value = super().worker(role, **members)
        if role == "implementation":
            deployment = value["deployment"]
            deployment.update(provider_contract=copy.deepcopy(self.codex_contract),
                profile_digest=self.codex_profile, adapter_digest=digest(self.codex_contract["adapter"]),
                profile_name="synthetic-codex", credential_slots=["codex"], credential_profile={"codex": deployment["credential_profile"]["claude"]})
            manifest = deployment["input_manifest"]
            manifest["runtime_profile_digest"] = self.codex_profile
            manifest.pop("manifest_digest"); manifest["manifest_digest"] = digest(manifest)
        return value

    def provider(self, **operands):
        original = super().provider(**operands)
        def run(argv, **options):
            if argv[0] != "codex": return original(argv, **options)
            if argv == ["codex", "--version"]:
                os.write(options["stdout"], b"codex-cli 0.169.0\n")
            else:
                self.invocations.append(list(argv))
                self.assertEqual(options["env"]["CODEX_HOME"], options["env"]["HOME"] + "/codex")
                self.assertEqual(Path(options["env"]["HOME"], "instructions/WORKER.md").read_bytes(), policy.worker_instructions())
                self.assertTrue(Path(options["env"]["CODEX_HOME"], "auth.json").read_bytes() == self.expected_subscription_value, "provider received the wrong fixture credential (masked)")
                self.write_provider_response(options["cwd"], operands.get("edits"))
                raw = (Path(__file__).parents[1]/"manager/fixtures/codex-0.169.0/turn-success.sanitized.jsonl").read_bytes()
                os.write(options["stdout"], getattr(self, "codex_stdout", lambda raw: raw)(raw))
            return subprocess.CompletedProcess(argv, 0)
        return run

    def turn(self, control, role, attempt_id, roots, **operands):
        if role != "implementation": return super().turn(control, role, attempt_id, roots, **operands)
        import claude_agent, codex_agent
        credentials = Path(self.root, "credential-" + attempt_id[:12]); credentials.mkdir(exist_ok=True)
        # The fixture slot carries this attempt's delivered subscription value,
        # as the mounted volatile slot does in the real container.
        self.expected_subscription_value = self.subscription_value
        (credentials/"codex").write_bytes(self.subscription_value)
        with mock.patch.object(claude_agent, "ClaudeAgent", codex_agent.CodexAgent):
            return super().turn(control, role, attempt_id, roots, **operands)

    def test_00h_second_attempt_on_retained_home_receives_rotated_subscription_credential(self):
        """Work 00H: fixture-credential rotation across two attempts on one retained home.

        FIXTURE values only; nothing here reads, copies or rotates any real
        credential. The host rotates the assigned subscription's current value
        between the attempts; the second attempt must receive the rotated
        value at the provider's consumer path while conversation and workspace
        state in the retained home survive, and neither fixture value reaches
        any file outside the credential deliveries themselves.
        """
        original, rotated = self.subscription_value, b"SYNTHETIC ROTATED SUBSCRIPTION FILE\n"
        held = SelectedCase.reviewed(self, "changes-requested")
        first = model_attribution.selection_of(held.control, held.attempt_id)["delivery"]
        home = provider_home.location(self.config["provider_home_root"], first["home_identity"]) / "home"
        auth = home / "codex/auth.json"
        self.assertTrue(auth.read_bytes() == original, "first fixture credential mismatch (masked)")
        conversation = home / "codex/sessions/rollout-fixture.jsonl"
        conversation.parent.mkdir(parents=True)
        conversation.write_bytes(b"SYNTHETIC CONVERSATION STATE\n")
        (home / "workspace-note").write_bytes(b"SYNTHETIC WORKSPACE STATE\n")
        reviewer_home = None
        if isinstance(self, NativeCodexReview):
            review = model_attribution.selection_of(held.control, held.review)["delivery"]
            reviewer_home = provider_home.location(self.config["provider_home_root"], review["home_identity"]) / "home"
            self.assertNotEqual(home, reviewer_home)
            self.assertTrue((reviewer_home / "codex/auth.json").read_bytes() == self.review_subscription_value, "review fixture credential mismatch (masked)")
        self.subscription_value = rotated
        self.drive(held.job, held.composed, "implementation", "waiting", ticks=12)
        second = next(one for one in self.worker_of(held.composed, "implementation").stage._prepared if one != held.attempt_id)
        later = model_attribution.selection_of(held.control, second)["delivery"]
        self.assertEqual(later["home_identity"], first["home_identity"])
        # The manager delivered the CURRENT subscription value before launch,
        # replacing only the credential leaf of the retained home.
        self.assertTrue(auth.read_bytes() == rotated, "rotated fixture credential mismatch (masked)")
        self.assertEqual(auth.stat().st_mode & 0o777, 0o600)
        # The new delivery must arm the production durable-secret guard before
        # launch. Exercise refusal and diagnostic masking without emitting bytes.
        from baton_v12.contracts import ContractRefusal, check_no_durable_secret
        with self.assertRaises(ContractRefusal) as refused:
            check_no_durable_secret({"fixture_diagnostic": rotated})
        self.assertTrue(rotated not in str(refused.exception).encode(), "secret refusal leaked fixture bytes (masked)")
        with self.assertRaises(ContractRefusal) as diagnostic:
            raise ContractRefusal("refused", "precondition", "fixture: " + rotated.decode())
        self.assertTrue(rotated not in str(diagnostic.exception).encode(), "diagnostic leaked fixture bytes (masked)")
        self.assertEqual(conversation.read_bytes(), b"SYNTHETIC CONVERSATION STATE\n")
        self.assertEqual((home / "workspace-note").read_bytes(), b"SYNTHETIC WORKSPACE STATE\n")
        self.assertEqual(self.turn(held.control, "implementation", second,
                                   self.mounted(held.composed, "implementation", second),
                                   edits={"harness.py": "print('rotated')\n"}), 0)
        self.drive(held.job, held.composed, "implementation", "completed")
        self.assertTrue(auth.read_bytes() == rotated, "rotated fixture credential mismatch (masked)")
        if reviewer_home is not None:
            self.assertTrue((reviewer_home / "codex/auth.json").read_bytes() == self.review_subscription_value, "refresh changed another subscription (masked)")
            self.assertEqual(self.subscription_requests.count(("fixture", "independent-review-subscription")), 1)
        self.assertEqual(self.subscription_requests.count(("fixture", "fixture/one")), 2)
        # Each attempt mounted its OWN fresh volatile slot read-only at the
        # fixed container root; the retained home itself stays writable.
        sources = {}
        for attempt in (held.attempt_id, second):
            vector = next(argv for argv in self.engine.starts if any("attempt_id=" + attempt in word for word in argv))
            mounts = [dict(item.split("=", 1) for item in word.split(",")) for word in vector if word.startswith("type=bind,")]
            slot = next(one for one in mounts if one["target"] == "/run/baton/credentials/codex")
            self.assertEqual(slot["readonly"], "true")
            sources[attempt] = slot["source"]
        self.assertNotEqual(sources[held.attempt_id], sources[second])
        allowed_credentials = {auth, *(Path(source) for source in sources.values())}
        for attempt in (held.attempt_id, second, held.review):
            allowed_credentials.add(Path(self.root, "credential-" + attempt[:12], "codex"))
        if reviewer_home is not None:
            allowed_credentials.add(reviewer_home / "codex/auth.json")
        # Masking: no fixture subscription value appears in any file of
        # the disposable instance outside the credential deliveries (the home
        # leaf and the per-attempt slot files) — not in stores, logs,
        # journals, records or evidence.
        for path in Path(self.root).rglob("*"):
            if not path.is_file() or path.is_symlink():
                continue
            if path in allowed_credentials:
                continue
            raw = path.read_bytes()
            for value in (original, rotated, self.review_subscription_value):
                self.assertTrue(value not in raw, "fixture credential leaked (masked): " + str(path))

    def test_cancellation_of_frozen_authentication_failure(self):
        self.cancel_authentication_failure(expire_first=False)

    def test_cancellation_after_expiry_return(self):
        self.cancel_authentication_failure(expire_first=True)

    def cancel_authentication_failure(self, *, expire_first):
        from baton_v12.job_manager import cancellation, ending, scheduler, status, JobStore
        from baton_v12.worker_manager import frozen_output_of, intake, review_cycles, attempts, tokens, ControlStore
        from tools import stage_execution

        held = SelectedCase.reviewed(self, "changes-requested")
        job, control, composed = held.job, held.control, held.composed
        self.drive(job, composed, "implementation", "waiting", ticks=12)
        attempt, = [a for a in self.worker_of(composed, "implementation").stage._prepared if a != held.attempt_id]
        prior = model_attribution._read(control, "provider.attribution-ending", held.review)
        verdict = review_cycles.verdict_of(control, prior["verdict_id"])
        self.assertEqual(verdict["disposition"], "changes-requested")
        uncertain = True
        base_engine = type(self.engine).__call__
        def inspect_engine(engine, argv, **kwargs):
            if argv[1] == "ps" and (argv[-1].startswith("name=") or argv[-1] == "{{.ID}}"):
                return engine.answer(status=1, stderr="fixture inventory unavailable") if uncertain and argv[-1] == "{{.ID}}" else engine.answer(stdout="")
            return base_engine(engine, argv, **kwargs)
        self.enterContext(mock.patch.object(type(self.engine), "__call__", inspect_engine))
        original = self.provider

        def failing_provider(**kwargs):
            run = original(**kwargs)
            def invoke(argv, **opts):
                if argv[:2] == ["codex", "exec"]:
                    os.write(opts["stderr"], b"authentication failed (synthetic)\n")
                    return subprocess.CompletedProcess(argv, 1)
                return run(argv, **opts)
            return invoke

        with mock.patch.object(self, "provider", failing_provider):
            self.turn(control, "implementation", attempt, self.mounted(composed, "implementation", attempt))
        sweep(job, composed, now=fixtures.NOW)
        selected = model_attribution.selection_of(control, attempt)
        diagnostic = Path(selected["logs_root"], attempt, "provider.stderr.log")
        failure = diagnostic.read_bytes()
        self.assertIn(b"authentication failed (synthetic)", failure)
        account = model_attribution.assessment_of(control, attempt)
        self.assertEqual(account["cause"], "model-attribution-faulted")
        frozen = frozen_output_of(control, attempt)
        self.assertEqual(frozen["disposition"], "unable")
        receipt = intake.intake_receipt_of(control, attempt)
        job_id = self.submission["jobs"][0]["job_id"]
        def cancel_status():
            return cancellation.report(job, job_id, now=fixtures.NOW,
                observed_of=lambda entry: cancellation.observed_from(control, entry["attempt"]["attempt_id"]))

        cancellation.request(job, job_id=job_id, reason="retire failed correction")
        alloc = scheduler.allocation_of(job, attempt)
        row = attempts._require_attempt(control, attempt)
        domain = tokens.domain_of("workspace", tokens.workspace_identity(row))
        gen = tokens.generation_of(control, domain, execution=attempt, operation=attempts._start_operation_id(row))
        writer = self.worker_of(composed, "implementation").stage._prepared[attempt]["writer_id"]
        def restart():
            nonlocal job, control, composed
            composed.close()
            job.close()
            control.close()
            job = JobStore.open(self.job_path, authority_uuid=self.config["authority_uuid"], incarnation="retire-restart", clock=lambda: fixtures.NOW)
            control = ControlStore.open(self.control_path, incarnation="retire-restart", clock=lambda: fixtures.NOW)
            self.addCleanup(job.close)
            self.addCleanup(control.close)
            self.image_test_control = control
            composed = stage_execution.operations_from(self.composed_document(line_declared_base=self.base), job, control,
                engine_run=self.engine, credential_provider=lambda *args: self.fail("unexpected new credential request"),
                clock=lambda: fixtures.NOW, checkout=self.checkout)
            self.addCleanup(composed.close)
        if expire_first:
            from datetime import datetime, timedelta
            from tools.job_manager import _ReclaimAdapter

            runtime = attempts.attempt_runtime_of(control, attempt)["runtime_id"]
            self.engine.__dict__.setdefault("gone", set()).add(runtime)
            self.worker_of(composed, "implementation").refresh_runtime(dict(self.stage_for(attempt), attempt_id=attempt))
            later = datetime.fromisoformat(fixtures.NOW.replace("Z", "+00:00")) + timedelta(seconds=tokens.LIFETIME_SECONDS + 60)
            self.enterContext(mock.patch.object(fixtures, "NOW", later.isoformat(timespec="milliseconds").replace("+00:00", "Z")))
            adapter = _ReclaimAdapter("docker", self.engine, custodian_image_digest="sha256:" + "c"*64)
            with mock.patch.object(control, "_clock", return_value=fixtures.NOW):
                intake.reclaim_expired_resource(control, adapter, attempt_id=attempt, govern=tokens.workspace_governance())
                settled = intake.settle_revoked_resource(control, adapter, attempt_id=attempt, govern=tokens.workspace_governance())
            self.assertEqual(settled["settled"], "returned", settled)
            original_return = control.operation_record(tokens._returned_id(domain, gen))
        cancellation_vectors = len(self.engine.vectors)
        restart()
        for _ in range(2):
            report = sweep(job, composed, now=fixtures.NOW)
            self.assertIn("inventory unavailable", str(report["spoken"]))
            self.assertEqual(review_cycles.writer_of(control, writer)["state"], "active")
            self.assertEqual(tokens.token_of(control, domain, gen)["returned"], expire_first)
            self.assertEqual(scheduler.allocation_of(job, attempt)["allocation_state"], "reserved")
            self.assertEqual(cancel_status()["targets"][0]["state"], "ending-in-progress")
            restart()
        uncertain = False
        if expire_first:
            token = tokens.token_of(control, domain, gen)
            for changed in ({"launch": "foreign-launch"}, {"container": "foreign-runtime"}, {"owner": "foreign-owner"}):
                with self.subTest(changed=changed):
                    self.assertFalse(tokens.expiry_return_matches(control, dict(token, **changed)))
            with mock.patch.object(tokens, "outstanding", return_value=[{"generation": gen + 1}]):
                report = sweep(job, composed, now=fixtures.NOW)
                self.assertIn("no longer holds its workspace reservation", str(report["spoken"]))
                self.assertEqual(review_cycles.writer_of(control, writer)["state"], "active")
                self.assertEqual(scheduler.allocation_of(job, attempt)["allocation_state"], "reserved")
                self.assertEqual(control.operation_record(tokens._returned_id(domain, gen)), original_return)
        from baton_v12.contracts import ContractRefusal
        interrupted = ContractRefusal("unavailable", "transport", "simulated interruption before token return")
        with mock.patch.object(intake, "_released", side_effect=interrupted):
            report = sweep(job, composed, now=fixtures.NOW)
        self.assertIn("simulated interruption", str(report["spoken"]))
        self.assertIsNotNone(intake.cleanup_of(control, attempt_id=attempt, retention_policy_digest=self.config["retention_policy_digest"]))
        self.assertEqual(tokens.token_of(control, domain, gen)["returned"], expire_first)
        self.assertEqual(scheduler.allocation_of(job, attempt)["allocation_state"], "reserved")
        self.assertIsNone(ending.settlement_of(job, alloc["stage_id"], alloc["episode"]))
        restart()
        for _ in range(2):
            report = sweep(job, composed, now=fixtures.NOW)
        settled = ending.settlement_of(job, alloc["stage_id"], alloc["episode"])
        self.assertIsNotNone(settled, report)
        cleanup = intake.cleanup_of(control, attempt_id=attempt, retention_policy_digest=self.config["retention_policy_digest"])
        self.assertIsNotNone(cleanup)
        self.assertTrue(tokens.token_of(control, domain, gen)["returned"])
        self.assertEqual(scheduler.allocation_of(job, attempt)["allocation_state"], "released")
        returned = control.operation_record(tokens._returned_id(domain, gen))
        self.assertEqual(returned["kind"], tokens.RETURNED_KIND)
        if expire_first:
            self.assertEqual(returned, original_return)
        self.assertEqual(sum(v[1:3] == ["rm", "--volumes"] and v[-1] == row["runtime_id"] for v in self.engine.vectors[cancellation_vectors:]), 0 if expire_first else 1)
        self.assertFalse(any(v[1:3] == ["rm", "--force"] and v[-1] == row["runtime_id"] for v in self.engine.vectors[cancellation_vectors:]))
        before = list(self.engine.vectors)
        restart()
        cancellation.request(job, job_id=job_id, reason="retire failed correction")
        sweep(job, composed, now=fixtures.NOW)
        self.assertFalse(any(v[1] in ("start", "rm") for v in self.engine.vectors[len(before):]))
        self.assertEqual(ending.settlement_of(job, alloc["stage_id"], alloc["episode"]), settled)
        self.assertEqual(intake.cleanup_of(control, attempt_id=attempt, retention_policy_digest=self.config["retention_policy_digest"]), cleanup)
        self.assertEqual(review_cycles.verdict_of(control, prior["verdict_id"]), verdict)
        self.assertEqual(diagnostic.read_bytes(), failure)
        self.assertEqual(control.operation_record(tokens._returned_id(domain, gen)), returned)
        self.assertEqual(review_cycles.line_of(control, verdict["line_id"])["current_checkpoint_id"], verdict["checkpoint_id"])
        snapshot = status(job, composed, observed_at=fixtures.NOW)["jobs"][0]["cancellation"]
        self.assertEqual(snapshot["shutdown"], "complete", snapshot["targets"])
        self.assertEqual(cancel_status(), snapshot)
        self.assertEqual(model_attribution.assessment_of(control, attempt), account)
        self.assertEqual(intake.intake_receipt_of(control, attempt), receipt)
        self.assertEqual(frozen_output_of(control, attempt), frozen)

    def shared_attribution_text(self, job, composed, attempt):
        import io
        from baton_v12.job_manager import status
        from tools import stack
        from tools.job_observation import job_view

        snapshot = status(job, composed, observed_at=fixtures.NOW)
        view = job_view(snapshot, snapshot["jobs"][0])
        phase, = [one for one in view["phases"] if one["attempt_id"] == attempt]
        stream = io.StringIO()
        stack._print_job_outcomes({"document": snapshot, "state": "fresh", "canonical": True}, stream)
        self.assertIn(phase["model_attribution"], stream.getvalue())
        return phase["model_attribution"]

    def test_refused_image_shows_hold_before_assessment(self):
        from baton_v12.worker_manager import image_receipts
        job, control, composed, attempt = self.started()
        model_attribution._write(control, image_receipts.KIND + "-refused", attempt, {"refused": True})
        self.assertIsNone(model_attribution.assessment_of(control, attempt))
        text = self.shared_attribution_text(job, composed, attempt)
        self.assertTrue(text.startswith("Model attribution held: launched-image-refused."), text)

    def test_missing_image_stays_pending_and_invalid_receipt_shows_hold_before_assessment(self):
        from baton_v12.worker_manager import image_receipts
        self.omit_image_evidence = True
        job, control, composed, attempt = self.started()
        selection = model_attribution.selection_of(control, attempt)
        self.assertEqual(image_receipts.evidence(control, attempt, selection), (None, "launched-image-missing"))
        self.assertTrue(self.shared_attribution_text(job, composed, attempt).startswith(
            "Model attribution " + model_attribution.AWAITING["running"][1] + ". "))
        model_attribution._write(control, image_receipts.KIND, attempt, {"observation": None})
        self.assertIsNone(model_attribution.assessment_of(control, attempt))
        text = self.shared_attribution_text(job, composed, attempt)
        self.assertTrue(text.startswith("Model attribution held: launched-image-invalid."), text)

    def check_launch_readers(self, receipt_state):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.worker_manager import frozen_output_of, load_manifest
        job, control, composed, attempt = self.started()
        self.assertIsNone(model_attribution.assessment_of(control, attempt))
        pending = self.shared_attribution_text(job, composed, attempt)
        self.assertTrue(pending.startswith("Model attribution " + model_attribution.AWAITING["running"][1] + ". "), pending)
        self.assertNotIn("accepted", pending)
        self.assertNotIn("host-validated", pending)
        self.assertEqual(self.turn(control, "implementation", attempt,
            self.mounted(composed, "implementation", attempt), edits={"harness.py": "print('changed')\n"}), 0)
        selected = model_attribution.selection_of(control, attempt)
        room = Path(selected["logs_root"], attempt)
        receipt_path = room / "provider.invocation.log"
        receipt = json.loads(receipt_path.read_bytes())
        self.assertEqual((receipt["schema"], receipt["attempt_id"]), ("baton.codex-launch/1", attempt))
        (room / "provider.stdout.log").unlink()
        if receipt_state == "missing":
            receipt_path.unlink()
        elif receipt_state == "tampered":
            receipt_path.write_text(json.dumps(dict(receipt, attempt_id="foreign")))
        # 08A (review r1 items 4, 9): after a successful provider response, before the result is handed in, status
        # says the report is read at hand-in -- never that no turn reported.
        self.assertIsNone(model_attribution.assessment_of(control, attempt))
        responded = self.shared_attribution_text(job, composed, attempt)
        self.assertTrue(responded.startswith("Model attribution " + model_attribution.AWAITING["running"][1] + ". "), responded)
        self.assertNotIn("has not started", responded)
        for _ in range(4):
            sweep(job, composed, now=fixtures.NOW)
        # The result is handed in (output frozen): read without the assessment the sweep froze, status says it
        # awaits assessment, in the producer's words.
        with mock.patch.object(model_attribution, "assessment_of", return_value=None):
            handed = self.shared_attribution_text(job, composed, attempt)
        self.assertTrue(handed.startswith("Model attribution " + model_attribution.AWAITING["handed-in"][1] + ". "), handed)
        account = model_attribution.assess(control, attempt)
        evaluated = self.shared_attribution_text(job, composed, attempt)
        self.assertNotIn("Model attribution pending", evaluated)
        frozen = frozen_output_of(control, attempt)
        manifest = load_manifest(control, frozen["manifest_digest"], "resultManifest")
        claim, = [meta["baton.model-attribution/2"] for output in manifest["outputs"]
                  if "baton.model-attribution/2" in (meta := output.get("result_metadata", {}))]
        self.assertEqual(claim["invocation"], receipt)
        recovery = dict(candidate="fixture-candidate", tree_digest=digest("fixture-tree"),
                        result_digest=frozen["manifest_digest"], claim=claim)
        if receipt_state == "intact":
            self.assertEqual(account["outcome"], "matched")
            self.assertIn("Configured model accepted", evaluated)
            self.assertIn("actual participation unknown", evaluated)
            bound = model_attribution.recovery_evidence(control, attempt, **recovery)
            self.assertEqual(bound["attempt_id"], attempt)
            self.assertEqual(bound["attribution"], account["attribution"])
            self.assertEqual(bound["attribution"]["contributors"], [])
            self.assertEqual(bound["attribution"]["actual_participation"], "unknown")
        else:
            expected = "missing" if receipt_state == "missing" else "invalid"
            self.assertEqual((account["outcome"], account["cause"]), ("held", "model-attribution-" + expected))
            self.assertIn(f"Model attribution held: {account['cause']}.", evaluated)
            self.assertNotIn("Configured model accepted", evaluated)
            with self.assertRaisesRegex(ContractRefusal, "model-attribution-invalid"):
                model_attribution.recovery_evidence(control, attempt, **recovery)

    def test_launch_readers_accept_without_diagnostic_stdout(self):
        self.check_launch_readers("intact")

    def test_launch_readers_hold_absent_attempt_receipt(self):
        self.check_launch_readers("missing")

    def test_launch_readers_hold_foreign_attempt_receipt(self):
        self.check_launch_readers("tampered")

    def image_upgrade_instance(self):
        from tools import instance
        original_worker = self.worker
        def distinct_images(role, **members):
            value = original_worker(role, **members)
            if role == "review":
                deployment = value["deployment"]
                profile = deployment["provider_contract"]["runtime_profile"]
                deployment["image_digest"] = profile["image_digest"] = "sha256:" + "4" * 64
                deployment["profile_name"] = profile["name"] = "initial-fixture-review"
                deployment["profile_digest"] = digest(profile)
                manifest = deployment["input_manifest"]
                manifest.update(runtime_profile_digest=digest(profile), worker_image_digest=profile["image_digest"])
                del manifest["manifest_digest"]
                manifest["manifest_digest"] = digest(manifest)
            if role != "implementation" and value["deployment"].get("verifier_layout") is not None:
                # As in the field: each worker delivers its own layout from its own launch home.
                value["deployment"]["launch_home"] = value["deployment"]["launch_home"] + "-" + role
            return value
        self.enterContext(mock.patch.object(self, "worker", side_effect=distinct_images))
        review = self.worker("review")["deployment"]
        for stage in self.submission["jobs"][0]["stages"]:
            if stage["kind"] == "review":
                stage.update(profile_name=review["profile_name"], profile_digest=review["profile_digest"])
        places = instance.layout(self.root)
        Path(places["stores"]).mkdir(mode=0o700)
        os.rename(self.authority_path, places["authority_store"])
        self.authority_path = self.config["authority_store"] = places["authority_store"]
        self.job_path, self.control_path = places["job_store"], places["control_store"]
        Path(places["distro"]).mkdir()
        Path(places["command"]).write_text("disposable packaged runtime")
        selector = instance.emit(self.root, authority_uuid=self.config["authority_uuid"],
                                 identity={"fixture": True}, runtime=instance.manifest(places["distro"]), now=1)
        instance.publish(places["instance"], selector)
        document = self.composed_document(line_declared_base=self.base)
        instance.publish(places["deployment"], document)
        inputs = {"workers": [dict(one, participant=one["deployment"]["participant"]) for one in document["workers"]],
                  "pool_generation": 1}
        instance.publish(places["install_inputs"], inputs)
        return places, selector, document

    def test_upgrading_workers_with_one_profile_preserves_both_choices(self):
        from tools import worker_image_upgrade as upgrade
        from tools import stage_execution
        places, _, document = self.image_upgrade_instance()
        inputs = json.loads(Path(places["install_inputs"]).read_bytes())
        original, = [w for w in document["workers"] if w["role"] == "implementation"]
        document["schema"] = stage_execution.MULTI_CONFIG_SCHEMA
        binding = {k: document[k] for k in ("job_work_id", "review_work_id", "line_declared_base", "canonical_target_id")}
        document["job_bindings"] = [dict(binding, job_id="example", source_worker_id=original["worker_id"])]
        second = copy.deepcopy(original)
        second["worker_id"] += "-second"
        held = second["deployment"]
        held["participant"] += "-second"
        held["principal"] = "principal:" + held["participant"]
        document["workers"].append(second)
        inputs["workers"].append(dict(second, participant=held["participant"]))
        # 084B1c: annotated as `upgrade_stages` annotates a stage row: its Job's frozen record, ungated.
        from baton_v12.job_manager import stage_roles
        stage = dict(stage_id="example/implementation", kind="implementation",
                     profile_name=held["profile_name"], profile_digest=held["profile_digest"],
                     frozen=stage_roles.key_stage("implementation"), approval_gated=False)
        ids = sorted([original["worker_id"], second["worker_id"]])
        for worker_id in ids:
            selected = dict(worker=worker_id, from_image=held["image_digest"], image="sha256:" + "8" * 64, cli_build="0.169.0")
            inputs, document = upgrade.prepare(document, inputs, [stage], selected)
            mapping = document["stage_image_upgrades"]
            self.assertEqual(mapping[stage["stage_id"]]["worker_ids"], ids)
            self.assertEqual(mapping, inputs["stage_image_upgrades"])

    def image_upgrade_engine(self, places, document, provider="claude", version_output=None):
        from tests.tools import test_installed_worker as images
        from tools import worker_image_upgrade
        layouts = images.Fixture()
        layouts.setUp()
        self.addCleanup(layouts.doCleanups)
        (layouts.engine / "images.json").write_text(json.dumps(layouts.images))
        if provider == "claude":
            target, build, role = images.REVIEW, "2.1.248", "review"
            version = build + " (Claude Code)"
        else:
            self.assertEqual(provider, "codex")
            target, build, role = images.IMPL, "0.169.0", "implementation"
            version = "codex-cli " + build
        worker, = [one for one in document["workers"] if one["role"] == role]
        argv = ["upgrade-image", "--instance", places["instance"], "--worker-id", worker["worker_id"],
                "--from-image", worker["deployment"]["image_digest"], "--image", target, "--cli-build", build, "--source", str(images.V12)]
        docker = worker_image_upgrade.installed_worker._docker
        def scripted(program, *args):
            if args[0] == "run":
                self.assertEqual(args[-4:], ("--entrypoint", provider, target, "--version"))
                self.assertIn("--network=none", args)
                self.assertEqual(args.count("--init"), 1, args)  # Job 063
                return (version if version_output is None else version_output).encode()
            return docker(str(layouts.docker), *args)

        return argv, scripted, target, build

    def assert_upgrade_refused(self, places, argv, engine, *expected):
        import io
        from tools import pool, worker_image_upgrade
        files = [Path(places[key]) for key in ("install_inputs", "deployment")]
        before = [path.read_bytes() for path in files]
        stream = io.StringIO()
        with mock.patch.object(worker_image_upgrade.installed_worker, "_docker", side_effect=engine):
            code = pool.main(argv, stream=stream)
        self.assertEqual(code, 2, stream.getvalue())
        for fragment in expected:
            self.assertIn(fragment, stream.getvalue())
        self.assertEqual([path.read_bytes() for path in files], before)
        self.assertFalse((Path(self.root) / worker_image_upgrade.INTENT).exists())
        self.assertEqual(list(Path(self.root).glob("worker-image-*.json")), [])

    def check_allocated_upgrade(self, recovery):
        from baton_v12.job_manager import episodes, scheduler, submission
        from tools import stage_execution
        places, _, document = self.image_upgrade_instance()
        held = self.implemented()
        stage, = [one for one in submission.stage_rows(held.job) if one["kind"] == "review"]
        live = episodes.live_of(held.job, stage["stage_id"])
        attempt = live["attempt_id"]
        from tests.job_manager.fixtures import planned
        reserved = scheduler.reserve(held.job, planned(held.job, episodes.attempting(stage, live)))
        state = "reserved"
        if recovery:
            scheduler.require_recovery(held.job, attempt)
            state = "recovery-required"
        held.composed.close()
        argv, scripted, _, _ = self.image_upgrade_engine(places, document)
        engine = mock.Mock(side_effect=scripted)
        self.assert_upgrade_refused(places, argv, engine, reserved["worker_id"], state, stage["stage_id"], attempt)
        engine.assert_not_called()
        self.assertEqual(scheduler.allocation_of(held.job, attempt)["allocation_state"], state)
        if not recovery:
            saved = json.loads(Path(places["deployment"]).read_bytes())
            serving = stage_execution.operations_from(saved, held.job, held.control, engine_run=self.engine,
                credential_provider=lambda *_: self.secret, clock=lambda: fixtures.NOW, checkout=self.checkout)
            self.addCleanup(serving.close)
            self.drive(held.job, serving, "review", "waiting")
            self.assertEqual(self.only_attempt(serving, "review"), attempt)
            self.assertEqual(scheduler.allocation_of(held.job, attempt), reserved)
            worker, = [one for one in document["workers"] if one["worker_id"] == reserved["worker_id"]]
            self.assertEqual(self.engine.image, worker["deployment"]["image_digest"])

    def test_reserved_before_offer_refuses_upgrade_and_original_attempt_launches(self):
        self.check_allocated_upgrade(recovery=False)

    def test_recovery_required_allocation_refuses_upgrade(self):
        self.check_allocated_upgrade(recovery=True)

    # W386447 M386505: a worker's delivered verifier layout names its image, profile and adapter, and the manager
    # adopts an existing one only byte-for-byte. Delivered layouts, stop, both switches, then the start composition.
    def delivered_layout_instance(self):
        from baton_v12.worker_manager import source_boundary
        self.config["verifier_layout"] = source_boundary.image_layout_marker()
        places, selector, document = self.image_upgrade_instance()
        held = self.implemented()
        layouts = {one["worker_id"]: Path(os.path.realpath(one["deployment"]["launch_home"])) / "verifier-layout" / "verifier-layout.json"
                   for one in document["workers"]}
        self.assertEqual(len(set(layouts.values())), len(document["workers"]), layouts)
        for one in document["workers"]:
            self.assertEqual(json.loads(layouts[one["worker_id"]].read_bytes())["image_digest"], one["deployment"]["image_digest"])
        prior = self.assert_recorded(held.control, held.attempt_id, "implementation")
        allocation = __import__("baton_v12.job_manager.scheduler", fromlist=["x"]).allocation_of(held.job, held.attempt_id)
        held.composed.close()
        return places, document, held, layouts, prior, allocation

    def switch(self, places, provider, **patches):
        import io
        from tools import pool, worker_image_upgrade
        current = json.loads(Path(places["deployment"]).read_bytes())
        argv, scripted, target, _ = self.image_upgrade_engine(places, current, provider)
        stream = io.StringIO()
        with mock.patch.object(worker_image_upgrade.installed_worker, "_docker", side_effect=scripted):
            code = pool.main(argv, stream=stream)
        return code, stream.getvalue(), argv, scripted, target

    def serve(self, held, places):
        from tools import stage_execution
        deployed = json.loads(Path(places["deployment"]).read_bytes())
        serving = stage_execution.operations_from(deployed, held.job, held.control, engine_run=self.engine,
            credential_provider=lambda *_: self.secret, clock=lambda: fixtures.NOW, checkout=self.checkout)
        self.addCleanup(serving.close)
        return deployed

    def assert_new_layouts_and_prior_evidence(self, held, places, layouts, prior, allocation):
        from baton_v12.job_manager import scheduler
        deployed = self.serve(held, places)
        for one in deployed["workers"]:
            delivered = json.loads(layouts[one["worker_id"]].read_bytes())
            self.assertEqual([delivered[k] for k in ("image_digest", "profile_digest", "adapter_digest")],
                             [one["deployment"][k] for k in ("image_digest", "profile_digest", "adapter_digest")])
        self.assertEqual(model_attribution.assessment_of(held.control, held.attempt_id), prior)
        self.assertEqual(scheduler.allocation_of(held.job, held.attempt_id), allocation)

    def test_both_switched_workers_start_with_their_new_verifier_layouts(self):
        from tools import worker_image_upgrade
        places, document, held, layouts, prior, allocation = self.delivered_layout_instance()
        old = {one["worker_id"]: layouts[one["worker_id"]].read_bytes() for one in document["workers"]}
        for provider in ("claude", "codex"):
            code, output, *_ = self.switch(places, provider)
            self.assertEqual(code, 0, output)
            self.assertIn("retired    the verifier layout delivered for", output)
        self.assertEqual(layouts["integration-worker"].read_bytes(), old.pop("integration-worker"))  # not switched
        for worker_id, raw in old.items():
            self.assertFalse(layouts[worker_id].exists())
            kept = layouts[worker_id].parent.parent / worker_image_upgrade.LAYOUT_RETIRED / (hashlib.sha256(raw).hexdigest() + ".json")
            self.assertEqual(kept.read_bytes(), raw)
        self.assertEqual(len(list(Path(self.root).glob("worker-image-*.json"))), 2)
        self.assert_new_layouts_and_prior_evidence(held, places, layouts, prior, allocation)

    def test_completed_switches_with_stale_layouts_recover_by_retrying_the_same_command(self):
        from baton_v12.contracts import ContractRefusal
        from tools import worker_image_upgrade
        places, document, held, layouts, prior, allocation = self.delivered_layout_instance()
        argvs = {}
        # The M386505 field state: both switches completed by code that left the delivered layouts in place.
        with mock.patch.object(worker_image_upgrade, "retire_stale_layout", return_value=None):
            for provider in ("claude", "codex"):
                code, output, argv, scripted, _ = self.switch(places, provider)
                self.assertEqual(code, 0, output)
                argvs[provider] = (argv, scripted)
        receipts = {path.name: path.read_bytes() for path in Path(self.root).glob("worker-image-*.json")}
        self.assertEqual(len(receipts), 2)
        # Work 03E: serving this field state no longer refuses when its attempts are proven inert (asserted in
        # test_serving_retires_stale_layouts_when_proven_idle); the supported command recovery is exercised here.
        import io
        from tools import pool
        def recover(provider, expected, **patches):
            argv, scripted = argvs[provider]
            stream = io.StringIO()
            with mock.patch.object(worker_image_upgrade.installed_worker, "_docker", side_effect=AssertionError("no engine in recovery")):
                code = pool.main(argv, stream=stream)
            self.assertEqual(code, expected, stream.getvalue())
            return stream.getvalue()
        # An interrupted recovery changes nothing and is retried by the same command.
        stale = layouts["review-worker"].read_bytes()
        with mock.patch.object(worker_image_upgrade.os, "rename", side_effect=OSError("cut before the retirement")):
            self.assertIn("cut before the retirement", recover("claude", 2))
        self.assertEqual(layouts["review-worker"].read_bytes(), stale)
        self.assertIn("recovered  review-worker", recover("claude", 0))
        self.assertIn("unchanged", recover("claude", 0))
        self.assertIn("recovered  ", recover("codex", 0))
        self.assertEqual({path.name: path.read_bytes() for path in Path(self.root).glob("worker-image-*.json")}, receipts)
        self.assertFalse((Path(self.root) / worker_image_upgrade.INTENT).exists())
        self.assert_new_layouts_and_prior_evidence(held, places, layouts, prior, allocation)

    def test_serving_retires_stale_layouts_when_proven_idle(self):
        """Work 03E: the M386505 field state, served while every attempt is proven inert, proceeds: the
        preflight retires each stale layout (recorded) and delivers the configured one."""
        from baton_v12.worker_manager import source_boundary
        from tools import worker_image_upgrade
        places, document, held, layouts, prior, allocation = self.delivered_layout_instance()
        with mock.patch.object(worker_image_upgrade, "retire_stale_layout", return_value=None):
            for provider in ("claude", "codex"):
                code, output, *_ = self.switch(places, provider)
                self.assertEqual(code, 0, output)
        stale = {worker_id: layouts[worker_id].read_bytes() for worker_id in ("review-worker",)}
        self.assert_new_layouts_and_prior_evidence(held, places, layouts, prior, allocation)
        for worker_id, raw in stale.items():
            retired = layouts[worker_id].parent.parent / source_boundary.LAYOUT_RETIRED
            self.assertEqual((retired / (hashlib.sha256(raw).hexdigest() + ".json")).read_bytes(), raw)
            record = json.loads((retired / source_boundary.RETIREMENT_JOURNAL).read_text().splitlines()[-1])
            self.assertIn("sha256:" + hashlib.sha256(raw).hexdigest(), [one["sha256"] for one in record["replaced"]])
            self.assertEqual(record["state"], "intended")

    def test_wrong_cli_version_refuses_before_publication_for_each_provider(self):
        import io
        from tools import pool, worker_image_upgrade
        places, _, document = self.image_upgrade_instance()
        self.implemented().composed.close()
        for provider, wrong in (("claude", "2.1.247 (Claude Code)"), ("codex", "codex-cli 0.168.0")):
            with self.subTest(provider=provider):
                argv, engine, _, build = self.image_upgrade_engine(places, document, provider, wrong)
                self.assert_upgrade_refused(places, argv, engine, f"{provider} in the selected image did not report CLI build {build}")
        # A blanket refusal of the Codex output format must also fail this regression.
        argv, engine, _, _ = self.image_upgrade_engine(places, document, "codex")
        stream = io.StringIO()
        with mock.patch.object(worker_image_upgrade.installed_worker, "_docker", side_effect=engine):
            self.assertEqual(pool.main(argv, stream=stream), 0, stream.getvalue())

    def interrupted_image_upgrade(self, places, selector, document, argv, scripted):
        import io
        from tools import instance, pool, stack, worker_image_upgrade
        publish = instance.publish
        def interrupt(path, data):
            if Path(path) == Path(places["deployment"]):
                raise OSError("cut between install inputs and active configuration")
            return publish(path, data)
        stream = io.StringIO()
        with mock.patch.object(worker_image_upgrade.installed_worker, "_docker", side_effect=scripted):
            with mock.patch.object(instance, "publish", side_effect=interrupt):
                self.assertEqual(pool.main(argv, stream=stream), 2, stream.getvalue())
                self.assertIn("cut between", stream.getvalue())
            self.assertEqual(json.loads(Path(places["deployment"]).read_bytes()), document)
            self.assertTrue((Path(self.root) / worker_image_upgrade.INTENT).exists())
            with self.assertRaisesRegex(stack.StackRefusal, "pending pool upgrade-image"):
                stack.start(Path(selector["state"]), instance.settings(selector), stream=stream)
            conflict = list(argv)
            conflict[conflict.index("--cli-build") + 1] = "2.1.249"
            self.assertEqual(pool.main(conflict, stream=stream), 2)
            self.assertIn("another image upgrade is pending", stream.getvalue())
            unlink = Path.unlink
            def cut_after_receipt(path, *args, **kwargs):
                if path.name == worker_image_upgrade.INTENT:
                    raise OSError("cut after receipt")
                return unlink(path, *args, **kwargs)
            with mock.patch.object(Path, "unlink", cut_after_receipt):
                self.assertEqual(pool.main(argv, stream=stream), 2)
                self.assertIn("cut after receipt", stream.getvalue())
            receipt_path, = Path(self.root).glob("worker-image-[0-9a-f]*.json")
            committed = receipt_path.read_bytes()
            self.assertEqual(pool.main(argv, stream=stream), 0, stream.getvalue())
            self.assertEqual(pool.main(argv, stream=stream), 0, stream.getvalue())
            self.assertEqual(receipt_path.read_bytes(), committed)
        self.assertEqual(len(list(Path(self.root).glob("worker-image-*.json"))), 1)
        self.assertFalse((Path(self.root) / worker_image_upgrade.INTENT).exists())
        updated = json.loads(Path(places["deployment"]).read_bytes())
        self.assertEqual(updated["workers"][0], document["workers"][0])
        self.assertEqual(updated["pool_generation"], 2)
        self.assertEqual(updated["workers"][1]["deployment"]["input_manifest"],
                         json.loads(Path(places["install_inputs"]).read_bytes())["workers"][1]["deployment"]["input_manifest"])
        return updated

    def test_stopped_image_upgrade_replays_and_launches_only_the_new_claude_image(self):
        from baton_v12.job_manager import scheduler
        from tools import stage_execution

        places, selector, document = self.image_upgrade_instance()
        held = self.implemented()
        prior = self.assert_recorded(held.control, held.attempt_id, "implementation")
        prior_image_receipt = prior["launched_image"]
        old_allocation = scheduler.allocation_of(held.job, held.attempt_id)
        old_image = self.engine.image
        self.assertNotEqual(old_image, document["workers"][1]["deployment"]["image_digest"])
        held.composed.close()

        argv, scripted, target, build = self.image_upgrade_engine(places, document)
        updated = self.interrupted_image_upgrade(places, selector, document, argv, scripted)
        serving = stage_execution.operations_from(updated, held.job, held.control, engine_run=self.engine,
            credential_provider=lambda *_: self.secret, clock=lambda: fixtures.NOW, checkout=self.checkout)
        self.addCleanup(serving.close)
        self._composed = serving
        self.drive(held.job, serving, "review", "waiting")
        attempt = self.only_attempt(serving, "review")
        self.assertEqual(self.engine.image, target)
        delivered = self.provider_delivery_for("review", attempt)
        self.assertEqual(delivered["contract"]["selection"]["cli_build"], build)
        # The fixture's binary version belongs to the actually launched image.
        self.measured_build = {target: build, old_image: "2.1.247"}[self.engine.image]
        self.assertEqual(self.turn(held.control, "review", attempt, self.mounted(serving, "review", attempt),
            edits={"review-report.json": json.dumps({"schema":"baton.review-report/1", "verdict":"accepted", "findings":"simulated"})}), 0)
        self.assertIn(["claude", "--version"], self.invocations)
        for _ in range(5):
            sweep(held.job, serving, now=fixtures.NOW)
        reviewer = model_attribution.assessment_of(held.control, attempt)
        self.assertEqual(reviewer["attribution"]["selected_cli_build"], build)
        self.assertEqual(reviewer["attribution"]["evidenced_cli_build"], build)
        self.assertEqual(reviewer["outcome"], "held")  # synthetic new CLI has no qualified contribution source
        old_delivery = model_attribution.selection_of(held.control, held.attempt_id)["delivery"]
        self.assertEqual(old_delivery["contract"]["runtime_profile"]["image_digest"], old_image)
        self.assertEqual(model_attribution.assessment_of(held.control, held.attempt_id)["launched_image"], prior_image_receipt)
        self.assertEqual(scheduler.allocation_of(held.job, held.attempt_id), old_allocation)
        self.assertEqual(model_attribution.assessment_of(held.control, held.attempt_id), prior)
        self.assertEqual(prior["attribution"]["invocation"]["evidenced_cli_build"], "0.169.0")

    def test_previous_claude_attempt_keeps_its_original_profile_image_and_cli_evidence(self):
        import io
        from baton_v12.job_manager import scheduler, status
        from tools import pool, stage_execution, worker_image_upgrade

        places, _selector, document = self.image_upgrade_instance()
        held = self.implemented()
        self.drive(held.job, held.composed, "review", "waiting")
        attempt = self.only_attempt(held.composed, "review")
        self.assertEqual(self.turn(held.control, "review", attempt, self.mounted(held.composed, "review", attempt),
            edits={"review-report.json": json.dumps({"schema": "baton.review-report/1", "verdict": "accepted",
                                                     "findings": "simulated"})}), 0)
        self.drive(held.job, held.composed, "review", "completed")
        prior = self.assert_recorded(held.control, attempt, "review")
        selected = model_attribution.selection_of(held.control, attempt)
        allocation = scheduler.allocation_of(held.job, attempt)
        self.assertEqual(prior["attribution"]["evidenced_cli_build"], "2.1.247")
        self.assertEqual(selected["delivery"]["contract"]["runtime_profile"]["image_digest"], self.engine.image)
        held.composed.close()
        argv, scripted, target, _build = self.image_upgrade_engine(places, document)
        stream = io.StringIO()
        with mock.patch.object(worker_image_upgrade.installed_worker, "_docker", side_effect=scripted):
            self.assertEqual(pool.main(argv, stream=stream), 0, stream.getvalue())
        updated = json.loads(Path(places["deployment"]).read_bytes())
        serving = stage_execution.operations_from(updated, held.job, held.control, engine_run=self.engine,
            credential_provider=lambda *_: self.secret, clock=lambda: fixtures.NOW, checkout=self.checkout)
        self.addCleanup(serving.close)
        phases = status(held.job, serving, observed_at=fixtures.NOW)["jobs"][0]["stages"]
        review, = [one for one in phases if one["kind"] == "review"]
        self.assertEqual(review["profile_digest"], allocation["worker_profile_digest"])
        self.assertEqual(model_attribution.assessment_of(held.control, attempt), prior)
        self.assertEqual(model_attribution.selection_of(held.control, attempt), selected)
        self.assertNotEqual(selected["delivery"]["contract"]["runtime_profile"]["image_digest"], target)
        self.assertEqual(scheduler.allocation_of(held.job, attempt), allocation)

    def test_configured_implementation_and_stronger_Claude_review(self):
        held = self.implemented()
        producer = self.assert_recorded(held.control, held.attempt_id, "implementation")
        self.assertEqual(producer["attribution"]["basis"], "configured-model")
        self.assertEqual(producer["attribution"]["contributors"], [])
        self.drive(held.job, held.composed, "review", "waiting")
        attempt = self.only_attempt(held.composed, "review")
        self.assertEqual(self.turn(held.control, "review", attempt, self.mounted(held.composed, "review", attempt),
            edits={"review-report.json": json.dumps({"schema":"baton.review-report/1", "verdict":"accepted", "findings":"simulated"})}), 0)
        self.drive(held.job, held.composed, "review", "completed")
        reviewer = self.assert_recorded(held.control, attempt, "review")
        self.assertEqual(reviewer["attribution"]["contributors"], sorted(self.reported))
        self.assertEqual(model_attribution.assessment_of(held.control, held.attempt_id), producer)
        self.assertIsNotNone(model_attribution._read(held.control, "provider.attribution-ending", attempt)["verdict_id"])

    def test_configured_implementation_cannot_rescue_missing_Claude_contributor(self):
        held = self.implemented()
        self.drive(held.job, held.composed, "review", "waiting")
        attempt = self.only_attempt(held.composed, "review")
        self.reported = ["other-model"]
        self.turn(held.control, "review", attempt, self.mounted(held.composed, "review", attempt),
            edits={"review-report.json": json.dumps({"schema":"baton.review-report/1", "verdict":"accepted", "findings":"simulated"})})
        for _ in range(4): sweep(held.job, held.composed, now=fixtures.NOW)
        self.assertEqual(model_attribution.assessment_of(held.control, attempt)["cause"], "model-attribution-conflicting")
        self.assertIsNone(model_attribution._read(held.control, "provider.attribution-ending", attempt))


    def test_missing_image_holds_frozen_codex_without_holding_cessation(self):
        from baton_v12.worker_manager import attempts
        self.omit_image_evidence = True
        job, control, composed, attempt = self.started()
        self.assertEqual(self.turn(control, "implementation", attempt,
            self.mounted(composed, "implementation", attempt), edits={"harness.py": "print('changed')\n"}), 0)
        for _ in range(4): sweep(job, composed, now=fixtures.NOW)
        account = model_attribution.assessment_of(control, attempt)
        self.assertEqual(account["cause"], "launched-image-missing")
        self.assertIsNone(account["launched_image"])
        self.assertEqual(account["outcome"], "held")
        self.assertEqual(account["attribution"]["actual_participation"], "unknown")
        self.assertIn(attempts.attempt_runtime_of(control, attempt)["execution_runtime"], ("quiescent", "destroyed"))
        self.assertIsNone(model_attribution._read(control, "provider.attribution-ending", attempt))
        self.assertNotEqual(self.states(job, composed)["review"], "waiting")
        self.assertIn("host acceptance: held", model_attribution.diagnostic_of(control, attempt))

    def test_frozen_receipt_and_ending_refuse_later_conflicting_engine_evidence(self):
        from baton_v12.worker_manager import image_receipts
        from baton_v12.contracts import ContractRefusal
        held = self.implemented()
        account = model_attribution.assessment_of(held.control, held.attempt_id)
        receipt = account["launched_image"]
        self.assertEqual(receipt["observation"]["image_id"], self.config["image_digest"])
        changed = dict(receipt["observation"], image_id="sha256:" + "f" * 64)
        image_receipts.retain(held.control, held.attempt_id, changed["runtime_id"], changed)
        self.assertEqual(model_attribution.assessment_of(held.control, held.attempt_id), account)
        self.assertIn("host acceptance: held", model_attribution.diagnostic_of(held.control, held.attempt_id))
        with self.assertRaises(ContractRefusal): model_attribution.assess(held.control, held.attempt_id)
        with self.assertRaises(ContractRefusal): model_attribution.bind_ending(held.control, held.attempt_id, {})


    def held_codex_attribution(self):
        """02P: the provider ran and committed, but its stream never closed its turn."""
        self.codex_stdout = lambda raw: b"\n".join(line for line in raw.split(b"\n") if b'"turn.completed"' not in line)
        job, control, composed, attempt = self.started()
        self.assertEqual(self.turn(control, "implementation", attempt,
            self.mounted(composed, "implementation", attempt), edits={"harness.py": "print('changed')\n"}), 0)
        for _ in range(4): sweep(job, composed, now=fixtures.NOW)
        account = model_attribution.assessment_of(control, attempt)
        self.assertEqual((account["outcome"], account["cause"]), ("held", "model-attribution-incomplete"))
        return job, control, composed, attempt

    def decisions(self, job, composed):
        from baton_v12.job_manager import status
        from tools import job_observation
        snapshot = status(job, composed, observed_at=fixtures.NOW)
        view = job_observation.job_view(snapshot, snapshot["jobs"][0])
        return json.dumps(job_observation.decision_actions(snapshot["jobs"][0], view["phases"]))

    def accept(self, job, control, composed, attempt, operation="accept-unconfirmed"):
        from baton_v12.job_manager import owner_settlement
        operands = {"job_id": self.submission["jobs"][0]["job_id"], "phase": "implementation", "attempt_id": attempt,
                    "operation_id": operation, "accept_attribution": "unconfirmed"}
        return owner_settlement.settle(job, control, composed, operands, {"participant": "baton.slaw"},
                                       {"runtime_digest": "sha256:" + "0" * 64})

    def test_02p_incomplete_codex_observation_frozen_unable_is_not_offered_acceptance(self):
        # The adapter itself declares an incomplete observation `unable`: no review would follow.
        from baton_v12.contracts import ContractRefusal
        job, control, composed, attempt = self.held_codex_attribution()
        self.assertNotIn("--accept-unconfirmed-attribution", self.decisions(job, composed))
        with self.assertRaisesRegex(ContractRefusal, "no held unconfirmed model attribution"):
            self.accept(job, control, composed, attempt)
        self.assertIsNone(model_attribution.acceptance_of(control, attempt))

    def test_02p_complete_codex_usage_with_repeated_item_member_is_not_held(self):
        # Codex 0.174.0 shape seen in the field: a web_search item repeating `id`.
        frame = b'{"type":"item.completed","item":{"id":"item_14","type":"web_search","id":"exec-1","query":"q","action":{"type":"search","query":"q"}}}'
        self.codex_stdout = lambda raw: raw.replace(b'{"type":"turn.completed"', frame + b'\n{"type":"turn.completed"')
        held = self.implemented()
        account = self.assert_recorded(held.control, held.attempt_id, "implementation")
        self.assertEqual(account["attribution"]["outcome"], "configured-model-accepted")

    def test_02p_repeated_judged_item_member_stays_unclassified(self):
        from baton_v12.provider_policy import codex
        raw = (Path(__file__).parents[1]/"manager/fixtures/codex-0.169.0/turn-success.sanitized.jsonl").read_bytes()
        hidden = b'{"type":"item.completed","item":{"id":"x","type":"error","type":"agent_message","message":"m"}}'
        self.assertEqual(codex.stream_outcome(raw), "complete")
        self.assertEqual(codex.stream_outcome(raw.replace(b'{"type":"turn.completed"', hidden + b'\n{"type":"turn.completed"')), "unclassified")


class NativeCodexReview(CodexToClaude):
    """Real pool/worker/checkpoint/verdict, synthetic engine and provider only.

    Claude capacity is reserved through the scheduler for another Job. No live
    account, image qualification or provider behavior is claimed by these tests.
    """

    def setUp(self):
        super().setUp()
        self.review_contract = copy.deepcopy(self.codex_contract)
        self.review_contract["runtime_profile"]["name"] = "codex-fresh-review"
        self.review_profile = digest(self.review_contract["runtime_profile"])
        review = self.submission["jobs"][0]["stages"][1]
        review.update(profile_name="codex-fresh-review", profile_digest=self.review_profile)
        import worker_inbox
        self.enterContext(mock.patch.object(worker_inbox, "available", return_value=False))

    def worker(self, role, **members):
        value = super().worker(role, **members)
        if role == "review":
            deployment = value["deployment"]
            deployment.update(provider_contract=copy.deepcopy(self.review_contract),
                profile_digest=self.review_profile, profile_name="codex-fresh-review",
                adapter_digest=digest(self.review_contract["adapter"]), credential_slots=["codex"],
                credential_profile={"codex": {"provider": "fixture", "reference": "independent-review-subscription"}})
            manifest = deployment["input_manifest"]
            manifest["runtime_profile_digest"] = self.review_profile
            manifest.pop("manifest_digest"); manifest["manifest_digest"] = digest(manifest)
        return value

    def composed_document(self, **members):
        from baton_v12.authority import Authority
        with Authority.open(self.authority_path, expected_authority_uuid=self.config["authority_uuid"]) as authority:
            participant = "baton.second-reviewer"
            principal = authority.principal_of(participant)
            authority.add_route_handler("rview", participant)
        claude = SelectedBase.worker(self, "review", participant=participant,
            principal=principal, review_route=self.INTEGRATION_ROUTE)
        claude["worker_id"] = "claude-review-capacity"
        document = super().composed_document(**members)
        document["workers"].insert(1, claude)
        from tools import stage_execution
        document["schema"] = stage_execution.MULTI_CONFIG_SCHEMA
        document["job_bindings"] = [{"job_id": "job-a", "job_work_id": self.work,
            "review_work_id": self.work, "line_declared_base": self.base,
            "canonical_target_id": document["canonical_target_id"], "source_worker_id": "implementation-worker"}]
        return document

    def serving(self, **members):
        from baton_v12.job_manager import scheduler
        answer = super().serving(**members)
        job, control, composed = answer
        # Capacity reservation via its owner, not a forged worker/engine fact.
        submit(job, fixtures.submission("occupied-submission", jobs=[fixtures.job("occupied-claude", stages=[
            fixtures.stage("review", fixtures.WORK_B, profile_name=self.config["profile_name"],
                           profile_digest=self.config["profile_digest"])])]))
        row = fixtures.JobManagerCase.attempting(self, job, "occupied-claude/review")
        self.occupied = scheduler.reserve(job, row)
        self.assertEqual(self.occupied["worker_id"], "claude-review-capacity")
        return answer

    def turn(self, control, role, attempt_id, roots, **operands):
        if role != "review":
            return super().turn(control, role, attempt_id, roots, **operands)
        import claude_agent, codex_agent
        credentials = Path(self.root, "credential-" + attempt_id[:12]); credentials.mkdir(exist_ok=True)
        self.expected_subscription_value = self.review_subscription_value
        (credentials / "codex").write_bytes(self.review_subscription_value)
        with mock.patch.object(claude_agent, "ClaudeAgent", codex_agent.CodexAgent):
            return SelectedBase.turn(self, control, role, attempt_id, roots, **operands)

    def states(self, job, composed):
        from baton_v12.job_manager import status
        projected = status(job, composed, observed_at=fixtures.NOW)
        selected = next(one for one in projected["jobs"] if one["job_id"] == "job-a")
        return {one["kind"]: one["state"] for one in selected["stages"]}

    def response_repair_review(self, fail):
        original = self.write_provider_response
        calls = []
        def missing_once(cwd, edits):
            original(cwd, edits)
            if 'review-report.json' in (edits or {}):
                calls.append(cwd)
                import claude_agent
                path = Path(claude_agent.worker_response.ROOT, 'response.json')
                if len(calls) == 1:
                    path.unlink()
                elif fail:
                    document = json.loads(path.read_text())
                    document['body'] = {'invalid': True}
                    path.write_text(json.dumps(document))
        with mock.patch.object(self, 'write_provider_response', side_effect=missing_once):
            held = SelectedCase.reviewed(self)
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(set(calls)), 1)
        self.assertIn('response file is missing', self.invocations[-1][-1])
        invocations = len(self.invocations)
        # Replay the real worker entry before settlement: its command receipt
        # must not turn the repair allowance into another provider invocation.
        self.assertEqual(self.turn(held.control, 'review', held.review,
            self.mounted(held.composed, 'review', held.review),
            edits={'review-report.json': json.dumps({'schema': 'baton.review-report/1',
                'verdict': 'accepted', 'findings': 'replayed input'})}), 0)
        self.assertEqual(len(self.invocations), invocations)
        if not fail:
            self.drive(held.job, held.composed, 'review', 'completed')
            self.assertEqual(model_attribution.assessment_of(held.control, held.review)['outcome'], 'matched')
        else:
            for _ in range(24):
                sweep(held.job, held.composed, now=fixtures.NOW)
            from baton_v12.job_manager import status
            from tools.job_observation import job_view
            snapshot = status(held.job, held.composed, observed_at=fixtures.NOW)
            view = job_view(snapshot, next(one for one in snapshot['jobs'] if one['job_id'] == 'job-a'))
            # 02K: the held ending is an owner decision with its reason and
            # the settle-attempt action, no longer a silent BLOCKED.
            self.assertEqual(view['headline'], 'DECISION', repr(view))
            self.assertIn('ending held (', view['headline_reason'])
            self.assertIn('settle-attempt', view['headline_reason'])
            self.assertIn('invalid review body', json.dumps(view))
        self.assertEqual(len(calls), 2)

    def test_00w_codex_missing_review_response_is_repaired(self):
        self.response_repair_review(False)

    def test_00w_codex_repeat_failure_is_blocked_with_final_error(self):
        self.response_repair_review(True)

    def test_01h_refresh_keeps_the_independent_review_subscription_isolated(self):
        CodexToClaude.test_00h_second_attempt_on_retained_home_receives_rotated_subscription_credential(self)

    def test_codex_review_records_exact_checkpoint_without_waiting_for_claude(self):
        from baton_v12.job_manager import scheduler
        from baton_v12.worker_manager import review_cycles
        held = SelectedCase.reviewed(self)
        self.drive(held.job, held.composed, "review", "completed")
        producer = model_attribution.selection_of(held.control, held.attempt_id)["delivery"]
        reviewer = model_attribution.selection_of(held.control, held.review)["delivery"]
        allocations = [scheduler.allocation_of(held.job, attempt) for attempt in (held.attempt_id, held.review)]
        for field in ("assignment_id", "worker_id", "participant", "canonical_principal"):
            self.assertNotEqual(allocations[0][field], allocations[1][field])
        self.assertEqual(allocations[1]["worker_id"], "review-worker")
        self.assertEqual(producer["home_identity"]["job_id"], reviewer["home_identity"]["job_id"])
        self.assertNotEqual(producer["profile_digest"], reviewer["profile_digest"])
        self.assertNotEqual(producer["home_identity"], reviewer["home_identity"])
        self.assertNotEqual(provider_home.location(self.config["provider_home_root"], producer["home_identity"]),
                            provider_home.location(self.config["provider_home_root"], reviewer["home_identity"]))
        workers = {one["worker_id"]: one["deployment"] for one in held.composed.deployment.given["workers"]}
        self.assertNotEqual(workers["implementation-worker"]["credential_profile"]["codex"],
                            workers["review-worker"]["credential_profile"]["codex"])
        self.assertEqual(reviewer["contract"]["selection"]["provider"], "codex")
        account = self.assert_recorded(held.control, held.review, "review")
        self.assertEqual(account["attribution"]["basis"], "configured-model")
        self.assertEqual(account["attribution"]["contributors"], [])
        binding = model_attribution._read(held.control, "provider.attribution-ending", held.review)
        verdict = review_cycles.verdict_of(held.control, binding["verdict_id"])
        checkpoint = model_attribution._read(held.control, "provider.attribution-ending", held.attempt_id)["checkpoint_id"]
        self.assertEqual(verdict["checkpoint_id"], checkpoint)
        self.assertEqual(verdict["disposition"], "accepted")
        self.assertEqual(len(self.invocations), 2)
        self.assertEqual(len(self.engine.starts), 2)
        self.assertIn("Assigned role: implementation", self.invocations[0][-1])
        self.assertIn("Assigned role: review", self.invocations[1][-1])
        self.assertEqual(scheduler.allocation_of(held.job, self.occupied["assignment_id"])["allocation_state"], "reserved")

    def test_frozen_claude_review_profile_waits_despite_free_codex_subscription(self):
        review = self.submission["jobs"][0]["stages"][1]
        review.update(profile_name=self.config["profile_name"], profile_digest=self.config["profile_digest"])
        held = self.implemented()
        for _ in range(5):
            sweep(held.job, held.composed, now=fixtures.NOW)
        self.assertEqual(self.states(held.job, held.composed)["review"], "queued")
        self.assertEqual(len(self.invocations), 1)
        self.assertEqual(self.worker_of(held.composed, "review").stage._prepared, {})

    def test_producer_participant_or_principal_cannot_be_a_codex_reviewer(self):
        from baton_v12.contracts import ContractRefusal
        from tools import stage_execution
        original = self.composed_document(line_declared_base=self.base)
        for field in ("participant", "principal"):
            document = copy.deepcopy(original)
            producer = next(one for one in document["workers"] if one["role"] == "implementation")
            reviewer = next(one for one in document["workers"] if one["worker_id"] == "review-worker")
            reviewer["deployment"][field] = producer["deployment"][field]
            with self.subTest(field=field), self.assertRaises(ContractRefusal):
                stage_execution.held_configuration(document, checkout=self.checkout)
        self.assertEqual(self.invocations, [])


# Reuse the fixture implementation, never collect the parent's unrelated cases.
for _name in dir(CodexToClaude):
    if _name.startswith("test_"):
        setattr(NativeCodexReview, _name, None)
del _name


class FencedSelectedCase(SelectedBase):
    """Full selected mount owner, deterministic Linux/daemon observations."""
    def setUp(self):
        super().setUp()
        from baton_v12.worker_manager import writer_trust
        self.config.update(schema=single_worker.WRITER_CONFIG_SCHEMA, writer_trust='/fixture/writer-trust.json', writer_instance='fixture')
        socket = self.simulated_socket = Path(self.root, 'simulated-socket'); socket.touch()
        configuration = dict(schema=writer_trust.SCHEMA, endpoints=[dict(socket=str(socket), engine_id='simulated-engine')], trusted_uids=[0], managed_roots={'fixture': [self.root]})
        self.enterContext(mock.patch.object(writer_trust, 'load', return_value=configuration))
        self.enterContext(mock.patch.object(writer_trust.LinuxMetadata, 'observe', return_value=dict(configuration='simulated-linux', sockets=[])))
        self.enterContext(mock.patch.object(writer_trust.LinuxMetadata, 'path', return_value=None))

    def quiescing(self):
        engine = super().quiescing()
        socket = self.simulated_socket
        original = type(engine).__call__
        def engine_run(engine, argv, **kwargs):
            if argv[1] == '--host':
                argv = [argv[0], *argv[3:]]
            if argv[1] == 'context':
                return engine.answer(stdout=json.dumps('unix://' + str(socket)))
            if argv[1] == 'info':
                value = [] if argv[-1] == '{{json .SecurityOptions}}' else 'simulated-engine' if argv[-1] == '{{json .ID}}' else str(Path(self.root, 'engine-root'))
                return engine.answer(stdout=json.dumps(value))
            if argv[1] == 'ps' and argv[-1] == '{{.ID}}':
                # This acceptance launches only after the preceding fixture
                # runtime has been removed; foreign inventory is tested below
                # the same adapter in test_stopped_settlement.
                live = [runtime for runtime in engine.__dict__.get('minted', []) if runtime not in engine.__dict__.get('gone', set())]
                if live:
                    raise AssertionError('fresh proof must not omit a retained fixture runtime')
                return engine.answer(stdout='')
            return original(engine, argv, **kwargs)
        self.enterContext(mock.patch.object(type(engine), '__call__', engine_run))

        return engine

    def worker(self, role, **members):
        value = super().worker(role, **members)
        if role == 'integration':
            value['deployment']['schema'] = single_worker.WRITER_LAYOUT_CONFIG_SCHEMA
        return value

    def test_lost_create_reply_reconciles_original_attempt_without_reuse_proof(self):
        from baton_v12.job_manager import JobStore
        from baton_v12.worker_manager import ControlStore, attempts
        from tools import stage_execution
        job, control, composed = self.serving()
        submit(job, self.submission)
        original = type(self.engine).__call__
        def lost(engine, argv, **kwargs):
            answer = original(engine, argv, **kwargs)
            verb = argv[3] if argv[1] == '--host' else argv[1]
            if verb == 'create':
                raise KeyboardInterrupt('simulated lost create reply')
            return answer
        with mock.patch.object(type(self.engine), '__call__', lost), self.assertRaises(KeyboardInterrupt):
            for _ in range(12):
                sweep(job, composed, now=fixtures.NOW)
        self.assertEqual(len(self.engine.starts), 1)
        record_path, = Path(self.config['provider_home_root']).glob('*/*/record.json')
        attempt = json.loads(record_path.read_text())['holder']
        self.assertEqual(attempts.attempt_runtime_of(control, attempt)['execution_runtime'], 'start-requested')
        composed.close(); job.close(); control.close()
        job = JobStore.open(self.job_path, authority_uuid=self.config['authority_uuid'], incarnation='proof-restart', clock=lambda: fixtures.NOW)
        control = ControlStore.open(self.control_path, incarnation='proof-restart', clock=lambda: fixtures.NOW)
        self.addCleanup(job.close); self.addCleanup(control.close)
        composed = stage_execution.operations_from(self.composed_document(line_declared_base=self.base), job, control,
            engine_run=self.engine, credential_provider=lambda *_: self.secret, clock=lambda: fixtures.NOW, checkout=self.checkout)
        self.addCleanup(composed.close); self._composed = composed
        for _ in range(4):
            sweep(job, composed, now=fixtures.NOW)
        self.assertEqual(len(self.engine.starts), 1)
        failure = attempts.attempt_preparation_failure_of(control, attempt)
        self.assertNotIn('writer proof', json.dumps(failure))
        self.assertEqual(self.invocations, [])

    def reviewed(self, verdict="accepted"):
        return SelectedCase.reviewed(self, verdict)

    def test_surviving_alias_after_release_holds_inherited_home_reuse(self):
        from baton_v12.worker_manager import attempts
        from baton_v12.job_manager import scheduler, episodes
        held = self.reviewed("changes-requested")
        first = model_attribution.selection_of(held.control, held.attempt_id)['delivery']
        home = provider_home.location(self.config['provider_home_root'], first['home_identity']) / 'home'
        alias = Path(self.root, 'surviving-home-alias')
        alias.symlink_to(home, target_is_directory=True)
        original = type(self.engine).__call__
        foreign = 'f' * 64
        def inventory(engine, argv, **kwargs):
            if argv[1] == '--host':
                verb = argv[3]
                if verb == 'ps' and '--all' in argv and '--filter' not in argv:
                    return engine.answer(stdout=foreign + '\n')
                if verb == 'inspect' and foreign in argv:
                    value = {} if argv[-1] == '{{json .Config.Labels}}' else [dict(Type='bind', Source=str(alias), RW=True)]
                    return engine.answer(stdout=json.dumps(value))
            return original(engine, argv, **kwargs)
        launches, invocations = len(self.engine.starts), len(self.invocations)
        with mock.patch.object(type(self.engine), '__call__', inventory):
            for _ in range(12):
                sweep(held.job, held.composed, now=fixtures.NOW)
        self.assertEqual(scheduler.allocation_of(held.job, held.attempt_id)['allocation_state'], 'released')
        fresh = episodes.live_of(held.job, 'job-a/implementation')['attempt_id']
        self.assertNotEqual(fresh, held.attempt_id)
        failure = attempts.attempt_preparation_failure_of(held.control, fresh)
        self.assertIn('writer-present', json.dumps(failure))
        self.assertEqual(len(self.engine.starts), launches)
        self.assertEqual(len(self.invocations), invocations)

    def test_actual_launch_domains_and_refreshed_claude_delivery(self):
        from baton_v12.worker_manager import mount_reservations
        SelectedCase.test_rotated_current_credential_on_same_job_home_and_review_launch(self)
        records = mount_reservations.records(self.worker_of(self._composed, "implementation").control)
        launch_records = [row for row in records if row['phase'] == 'launch']
        self.assertGreaterEqual(len(launch_records), 3)
        for record in launch_records:
            mounts = {mount['target']: mount for mount in record['mounts']}
            self.assertTrue(mounts[policy.HOME]['writable'])
            self.assertTrue(mounts[policy.HOME + '/.claude']['writable'])
            self.assertFalse(mounts[policy.HOME + '/.claude/.credentials.json']['writable'])


class OwnerStartRefreshedCredential(unittest.TestCase):
    def test_separate_owner_start_delivers_refreshed_claude_file_without_home_copy(self):
        from tests.tools import test_owner_phase_start as owner_tests
        from baton_v12.job_manager import episodes, scheduler
        class Fixture(owner_tests.OwnerPhaseStart, SelectedBase):
            turn = SelectedBase.turn
            provider = SelectedBase.provider
            worker = SelectedBase.worker

            def bootstrap_document(self):
                for stage in self.submission['jobs'][0]['stages']:
                    stage['profile_digest'] = self.config['profile_digest']
                return super().bootstrap_document()

        case = Fixture('test_standalone_implementation_settlement')
        self.addCleanup(case.doCleanups)
        case.setUp()
        attempt = case.stopped_field()
        old = episodes.live_of(case.job, 'job-a/review')
        receipt = case.settle_exact(attempt)
        self.assertEqual(scheduler.allocation_of(case.job, attempt)['allocation_state'], 'released')
        launches = len(case.engine.starts)
        self.assertEqual(episodes.live_of(case.job, 'job-a/review'), old)
        case.secret = 'synthetic-refreshed-owner-start'
        selected = case.select('review', 'refreshed-credential-start')
        self.assertEqual(len(case.engine.starts), launches)
        case.reconnect()
        case.drive(case.job, case.ops, 'review', 'waiting')
        fresh = selected['attempt_id']
        self.assertNotEqual(fresh, attempt)
        selected_delivery = model_attribution.selection_of(case.control, fresh)['delivery']
        home = provider_home.location(case.config['provider_home_root'], selected_delivery['home_identity']) / 'home'
        leaf = home / '.claude/.credentials.json'
        self.assertEqual(leaf.read_bytes(), b'')  # mountpoint, never a credential copy
        current_source = case.credential_source_for(fresh)
        self.assertEqual(current_source.read_bytes(), case.secret.encode())
        calls = len(case.invocations)
        self.assertEqual(case.turn(case.control, 'review', fresh, case.mounted(case.ops, 'review', fresh)), 0)
        self.assertGreater(len(case.invocations), calls)
        self.assertEqual(leaf.stat().st_ino, Path(case.root, 'credential-' + fresh[:12], 'claude').stat().st_ino)  # simulated read-only bind
        vector = next(argv for argv in case.engine.starts if any('attempt_id=' + fresh in word for word in argv))
        from baton_v12.worker_manager.mount_reservations import vector_mounts
        consumer = next(mount for mount in vector_mounts(vector) if mount['target'] == policy.HOME + '/.claude/.credentials.json')
        self.assertFalse(consumer['writable'])
        self.assertEqual(consumer['source'], str(current_source))
        self.assertEqual(case.settle_exact(attempt), receipt)
        self.assertEqual(case.select('review', 'refreshed-credential-start'), selected)
        self.assertEqual(len(case.engine.starts), launches + 1)


class SelectedInboxCatchup(unittest.TestCase):
    def exercise(self, case_type):
        from baton_v12.job_manager import main_thread
        from baton_v12.authority import Authority
        import worker_inbox as inbox
        import claude_agent
        case = case_type()
        case.setUp()
        self.addCleanup(case.doCleanups)
        jobs, control, composed, attempt = case.started()
        original = case.write_provider_response
        calls = []
        def respond(cwd, edits):
            original(cwd, edits)
            calls.append(cwd)
            if len(calls) == 1:
                with Authority.open_readonly(case.authority_path, expected_authority_uuid=case.config['authority_uuid']) as authority:
                    actor = dict(authority_uuid=authority.authority_uuid, participant='baton.slaw',
                                 principal=authority.principal_of('baton.slaw'), uid=os.getuid())
                    main_thread.note(jobs, authority, 'job-a', 'apply this late note', actor=actor, operation_id='late-selected')
                composed._inbox_tick()
            else:
                page = inbox.fetch(0)
                self.assertEqual(inbox.fetch(page['last_sequence'])['entries'], [])
                root = Path(claude_agent.worker_response.ROOT)
                report = dict(last_sequence_read=page['last_sequence'], last_ruling_sequence_read=0,
                    entries=[dict(sequence=entry['sequence'], disposition='applied', reason='candidate incorporates the note') for entry in page['entries']])
                (root / 'attachments').mkdir(exist_ok=True)
                (root / inbox.CATCHUP_ATTACHMENT).write_text(json.dumps(report))
                response = json.loads((root / 'response.json').read_text())
                if inbox.CATCHUP_ATTACHMENT not in response['attachments']:
                    response['attachments'].append(inbox.CATCHUP_ATTACHMENT)
                (root / 'response.json').write_text(json.dumps(response))
        terminal = fake.terminal
        with mock.patch.object(inbox, 'available', side_effect=lambda: Path(inbox.roots()[0], '.inbox.json').is_file()), \
             mock.patch.object(case, 'write_provider_response', side_effect=respond), \
             mock.patch.object(fake, 'terminal', side_effect=lambda *args, **kw: terminal(*args, session_id='session-1', **kw)):
            self.assertEqual(case.turn(control, 'implementation', attempt, case.mounted(composed, 'implementation', attempt),
                edits={'harness.py': "print('catch-up candidate')\n"}), 0)
        self.assertEqual(len(calls), 2)
        case.drive(jobs, composed, 'implementation', 'completed')
        account = model_attribution.assessment_of(control, attempt)
        self.assertEqual(account['outcome'], 'matched', account)
        self.assertIn('resume', ' '.join(case.invocations[-1][:-1]))
        # Host revalidation consumes the retained actual invocation chain.
        selected = model_attribution.selection_of(control, attempt)
        self.assertEqual(selected['phase'], 'implementation')

    def test_selected_claude_catchup_survives_real_intake_and_attribution(self):
        self.exercise(SelectedCase)

    def test_selected_codex_catchup_survives_real_intake_and_attribution(self):
        self.exercise(CodexToClaude)


class ProviderFailureRetry(unittest.TestCase):
    """Work 033: after a provider failure that produced no acceptable work,
    ONE online owner command (`run start-phase`) retries the phase. Real
    owners; the provider and engine are this module's simulations."""

    def held_failure(self, result):
        from tests.tools import test_owner_phase_start as owner_tests
        from baton_v12.worker_manager import attempts
        class Fixture(owner_tests.OwnerPhaseStart, SelectedBase):
            turn = SelectedBase.turn
            provider = SelectedBase.provider
            worker = SelectedBase.worker

            def bootstrap_document(self):
                for stage in self.submission['jobs'][0]['stages']:
                    stage['profile_digest'] = self.config['profile_digest']
                return super().bootstrap_document()

        case = Fixture('test_standalone_implementation_settlement')
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.reported = []
        case.terminal_changes = {"is_error": True, "result": result}
        real_engine = type(case.engine).__call__
        def filtered(engine, argv, **kwargs):
            # The fixture runs no custody-helper containers; honor Docker's name filter.
            if argv[1] == 'ps' and any(str(word).startswith('name=') for word in argv):
                return engine.answer(stdout='')
            return real_engine(engine, argv, **kwargs)
        case.enterContext(mock.patch.object(type(case.engine), '__call__', filtered))
        case.reconnect()
        case.drive(case.job, case.ops, 'implementation', 'waiting')
        attempt = case.only_attempt(case.ops, 'implementation')
        # Work 037: while the turn is executing, the attempt is not inert.
        self.executing = (attempts.attempt_runtime_of(case.control, attempt)['execution_runtime'],
                          attempts.execution_inert(case.control, attempt))
        self.assertEqual(case.turn(case.control, 'implementation', attempt, case.mounted(case.ops, 'implementation', attempt),
                                   edits={'harness.py': "print('not work')\n"}), 0)
        for _ in range(4):
            sweep(case.job, case.ops, now=fixtures.NOW)
        self.assertEqual(model_attribution.assessment_of(case.control, attempt)['outcome'], 'held')
        self.assertIsNotNone(model_attribution.provider_failure(case.control, attempt))
        case.engine.stopped = True
        case.worker_of(case.ops, 'implementation').refresh_runtime(dict(episodes_live(case.job), job_id='job-a', stage_id='job-a/implementation', kind='implementation'))
        self.assertEqual(attempts.attempt_runtime_of(case.control, attempt)['execution_runtime'], 'quiescent')
        case.ops.close()
        return case, attempt

    def decided(self, case):
        from baton_v12.job_manager import status
        from tools import job_observation
        case.reconnect()
        document = status(case.job, case.ops, observed_at=fixtures.NOW)
        attempt = episodes_live(case.job)['attempt_id']
        failure = model_attribution.provider_failure(case.control, attempt)
        if failure is not None:
            assert_provider_failure_views(self, case.control, attempt, document, failure['kind'])
        job = document['jobs'][0]
        view = job_observation.job_view(document, job)
        actions = [one for one in job_observation.decision_actions(job, view['phases']) if one['phase'] == 'job-a/implementation']
        case.ops.close()
        return actions

    def retried(self, result, kind):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import episodes, scheduler
        from baton_v12.worker_manager import attempts
        case, attempt = self.held_failure(result)
        self.assertEqual(model_attribution.provider_failure(case.control, attempt)['kind'], kind)
        actions = self.decided(case)
        self.assertEqual([one['command'] for one in actions],
                         ['run start-phase job-a --instance <instance> --phase implementation --request-id <stable-operation-id>'])
        self.assertIn('provider failure: ' + kind, actions[0]['reason'])
        launches = len(case.engine.starts)
        # Online: no stack stop, no settlement-remove; the one named command.
        try:
            selected = case.select('implementation', 'retry-after-provider-failure')
        except ContractRefusal as refused:
            self.fail('start-phase after a provider failure was refused: ' + refused.message)
        self.assertNotEqual(selected['attempt_id'], attempt)
        # No stack stop: no stop epoch was ever opened and execution stays admitted.
        from baton_v12.job_manager import admission_drain
        self.assertEqual(admission_drain.execution_state(case.job)['history'], [])
        runtime = attempts.attempt_runtime_of(case.control, attempt)
        self.assertEqual(runtime['execution_runtime'], 'destroyed')
        self.assertEqual(scheduler.allocation_of(case.job, attempt)['allocation_state'], 'released')
        self.assertIsNone(model_attribution.acceptance_of(case.control, attempt))
        # Idempotent replay: the same request answers the same receipt.
        self.assertEqual(case.select('implementation', 'retry-after-provider-failure'), selected)
        case.reconnect()
        case.drive(case.job, case.ops, 'implementation', 'waiting')
        self.assertEqual(episodes.live_of(case.job, 'job-a/implementation')['attempt_id'], selected['attempt_id'])
        self.assertEqual(len(case.engine.starts), launches + 1)
        self.assertEqual(self.decided(case), [])

    def test_held_quiescent_failure_is_proven_inert_for_the_upgrade(self):
        """Work 037 (b): 02T's shape. The held implementation is `answering`
        with a stopped (`quiescent`) runtime and its own reserved allocation;
        the Worker Manager proves it inert, so a runtime upgrade is not refused.
        While its runtime was still running the same phase refuses."""
        from baton_v12.job_manager import status, scheduler
        from baton_v12.worker_manager import attempts
        from tools import runtime_upgrade
        case, attempt = self.held_failure("Failed to authenticate: OAuth token revoked")
        inert = lambda one: attempts.execution_inert(case.control, one['attempt_id'])
        case.reconnect()
        document = status(case.job, case.ops, observed_at=fixtures.NOW)
        case.ops.close()
        self.assertIs(document['canonical'], True)
        stage = next(one for one in document['jobs'][0]['stages'] if one['kind'] == 'implementation')
        self.assertEqual((stage['state'], stage['runtime']['execution_runtime']), ('answering', 'quiescent'))
        self.assertEqual(scheduler.allocation_of(case.job, attempt)['allocation_state'], 'reserved')
        self.assertTrue(inert(stage))
        self.assertEqual(self.executing, ('running', False))
        self.assertEqual(runtime_upgrade.unresolved(document), ['job-a/implementation is answering'])
        self.assertEqual(runtime_upgrade.unresolved(document, inert=inert), [])

    def test_03V_reclaimed_provider_failure_retries_with_start_phase(self):
        """Work 03V: the reclaimed shape. After the provider failure is held and
        stopped, the runtime is removed (engine boundary simulation) and the
        manager observes it `destroyed` with cleanup pending; ticks re-answer
        the hold. The status-offered start-phase must admit attempt 2 through
        the real owners, with the old token returned and writer custody moved."""
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import episodes, scheduler
        from baton_v12.worker_manager import attempts, review_cycles
        case, attempt = self.held_failure("Failed to authenticate: OAuth token revoked")
        case.reconnect()
        from datetime import datetime, timedelta
        from tools import job_manager as jm
        from baton_v12.worker_manager import intake, tokens
        runtime_id = attempts.attempt_runtime_of(case.control, attempt)['runtime_id']
        case.engine.__dict__.setdefault('gone', set()).add(runtime_id)
        later = (datetime.fromisoformat(fixtures.NOW.replace('Z', '+00:00')) + timedelta(seconds=tokens.LIFETIME_SECONDS + 60)).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
        adapter = jm._ReclaimAdapter('docker', case.engine, custodian_image_digest='sha256:' + 'c' * 64)
        with mock.patch.object(case.control, '_clock', return_value=later):
            intake.reclaim_expired_resource(case.control, adapter, attempt_id=attempt, govern=tokens.workspace_governance())
            intake.settle_revoked_resource(case.control, adapter, attempt_id=attempt, govern=tokens.workspace_governance())
            for _ in range(3):
                report = sweep(case.job, case.ops, now=later)
                self.assertNotIn('still holds writer', str(report))
        self.assertEqual(attempts.attempt_runtime_of(case.control, attempt)['execution_runtime'], 'destroyed')
        self.assertNotIn(attempts.attempt_runtime_of(case.control, attempt)['cleanup'], ('complete', 'retained'))
        self.assertEqual(model_attribution.assessment_of(case.control, attempt)['outcome'], 'held')
        self.enterContext(mock.patch.object(fixtures, 'NOW', later))
        case.ops.close()
        old_writer = case.control._connection.execute("SELECT writer_id FROM line_writers WHERE runtime_attempt_id=?", (attempt,)).fetchone()[0]
        actions = self.decided(case)
        # Status offers settle-attempt and start-phase; start-phase alone must
        # finish the settlement (no dead end behind the re-answered hold).
        self.assertIn('run start-phase job-a --instance <instance> --phase implementation --request-id <stable-operation-id>',
                      [one['command'] for one in actions])
        try:
            selected = case.select('implementation', 'retry-after-reclaimed-failure')
        except ContractRefusal as refused:
            self.fail('start-phase from the reclaimed shape was refused: ' + refused.message)
        self.assertNotEqual(selected['attempt_id'], attempt)
        token = next(one['token'] for one in attempts.runtime_recovery_inventory(case.control) if one['attempt_id'] == attempt)
        self.assertTrue(token and token['returned'])
        self.assertEqual(scheduler.allocation_of(case.job, attempt)['allocation_state'], 'released')
        self.assertEqual(review_cycles.writer_of(case.control, old_writer)['state'], 'revoked')
        case.reconnect()
        case.drive(case.job, case.ops, 'implementation', 'waiting')
        live = episodes.live_of(case.job, 'job-a/implementation')['attempt_id']
        self.assertEqual(live, selected['attempt_id'])
        new_writer = case.control._connection.execute("SELECT state FROM line_writers WHERE runtime_attempt_id=?", (live,)).fetchone()
        self.assertEqual(new_writer['state'], 'active')

    def test_047b_an_ended_attempts_diagnostics_are_derived_once_per_control_change(self):
        """SIMULATION (this module's provider/engine). An ENDED runtime's
        provider failure and failure cause are derived once per control-store
        change; a new control event is seen on the next read; a live runtime
        is always derived fresh (its logs move without a store write)."""
        from baton_v12.worker_manager import attempts, failure_cause
        case, attempt = self.held_failure("Failed to authenticate: OAuth token revoked")
        case.reconnect()
        self.addCleanup(case.ops.close)
        control = case.control
        def touch():
            control._connection.execute("UPDATE attempts SET cleanup = cleanup WHERE runtime_attempt_id = ?", (attempt,))
            control._connection.commit()
        touch()  # whatever the fixture's own reads memoized is now stale
        derived = []
        cause, failure = failure_cause._attempt_failure_cause_of, model_attribution._provider_failure
        with mock.patch.object(failure_cause, '_attempt_failure_cause_of', side_effect=lambda *a: derived.append('cause') or cause(*a)), \
             mock.patch.object(model_attribution, '_provider_failure', side_effect=lambda *a: derived.append('failure') or failure(*a)):
            first = [attempts.attempt_runtime_of(control, attempt) for _ in range(5)]
            failure_cause.attempt_failure_cause_of(control, attempt)
            self.assertEqual(sorted(derived), ['cause', 'failure'])  # once each
            settled = len(derived)
            for _ in range(20):
                self.assertEqual(attempts.attempt_runtime_of(control, attempt), first[0])
                failure_cause.attempt_failure_cause_of(control, attempt)
            self.assertEqual(len(derived), settled)  # nothing re-derived on an unchanged store
            # A NEW EVENT on the control store is seen on the very next read.
            touch()
            attempts.attempt_runtime_of(control, attempt)
            self.assertGreater(len(derived), settled)
            # An answer is the caller's own copy.
            mine = failure_cause.attempt_failure_cause_of(control, attempt)
            mine.clear()
            self.assertTrue(failure_cause.attempt_failure_cause_of(control, attempt))
            # A LIVE runtime is never memoized.
            live = dict(attempts.runtime_axes_of(control, attempt), execution_runtime='running')
            with mock.patch.object(attempts, 'runtime_axes_of', return_value=live):
                before = len(derived)
                model_attribution.provider_failure(control, attempt)
                model_attribution.provider_failure(control, attempt)
                self.assertEqual(derived[before:].count('failure'), 2)

    def test_047b_a_log_finished_after_quiescence_is_seen_without_a_store_write(self):
        """SIMULATION (this module's provider/engine). QUIESCENT IS NOT FINAL
        LOGS: the runtime is ended and read while `provider.stdout` has no
        `finished` declaration (no failure shown); the declaration then lands
        with NO control-store write, and the very next read shows the provider
        failure. The same for the composed failure cause's raw-log account."""
        import os
        from baton_v12.worker_manager import attempts, failure_cause
        case, attempt = self.held_failure("Failed to authenticate: OAuth token revoked")
        case.reconnect()
        self.addCleanup(case.ops.close)
        control = case.control
        self.assertIn(attempts.runtime_axes_of(control, attempt)['execution_runtime'], attempts.ENDED_RUNTIMES)
        room = os.path.join(model_attribution.selection_of(control, attempt)['logs_root'], attempt)
        declared = os.path.join(room, 'provider.stdout.status.json')
        from pathlib import Path
        finished = Path(declared).read_bytes()
        os.rename(declared, declared + '.aside')
        mark = (control._connection.execute("PRAGMA data_version").fetchone()[0], control._connection.total_changes)

        def raw_logs():
            return failure_cause.attempt_failure_cause_of(control, attempt)['worker_declaration']['raw_logs']['value']

        # Read after quiescence, before the declaration: no failure yet.
        self.assertIsNone(model_attribution.provider_failure(control, attempt))
        self.assertIsNone(model_attribution.provider_failure(control, attempt))
        before = raw_logs()
        self.assertEqual(raw_logs(), before)
        self.assertIn('worker.stdout: absent', before)
        # The writer's `finished` declaration lands and a late stream file
        # appears; the store does not move.
        os.rename(declared + '.aside', declared)
        self.assertEqual(Path(declared).read_bytes(), finished)
        Path(room, 'worker.stdout.log').write_bytes(b'')
        self.assertEqual(model_attribution.provider_failure(control, attempt)['kind'], 'credential')
        self.assertNotEqual(raw_logs(), before)
        self.assertNotIn('worker.stdout: absent', raw_logs())
        self.assertEqual((control._connection.execute("PRAGMA data_version").fetchone()[0], control._connection.total_changes), mark)

    def test_047b_idle_cost_is_flat_as_settled_attempts_grow(self):
        """SIMULATION (this module's provider/engine). 50 and then 500 settled
        attempts (copies of one ended attempt row): an unchanged control store
        re-derives NO diagnostic or failure cause on a later tick, and the
        serving inbox tick names no attempt to visit; one new control event is
        seen on the very next tick."""
        from baton_v12.worker_manager import attempts, failure_cause
        case, attempt = self.held_failure("Failed to authenticate: OAuth token revoked")
        case.reconnect()
        self.addCleanup(case.ops.close)
        control = case.control
        connection = control._connection
        self.assertIn(attempts.runtime_axes_of(control, attempt)['execution_runtime'], attempts.ENDED_RUNTIMES)
        columns = [row[1] for row in connection.execute("PRAGMA table_info(attempts)")]
        picked = ", ".join("?" if name == "runtime_attempt_id" else name for name in columns)
        derived = []
        cause, failure = failure_cause._attempt_failure_cause_of, model_attribution._provider_failure

        def tick(ids):
            for one in ids:
                attempts.attempt_runtime_of(control, one)
                failure_cause.attempt_failure_cause_of(control, one)
                model_attribution.provider_failure(control, one)
            return attempts.inbox_readable_attempts(control)

        settled = [attempt]
        with mock.patch.object(failure_cause, '_attempt_failure_cause_of', side_effect=lambda *a: derived.append(a[1]) or cause(*a)), \
             mock.patch.object(model_attribution, '_provider_failure', side_effect=lambda *a: derived.append(a[1]) or failure(*a)):
            for count in (50, 500):
                for index in range(len(settled), count):
                    connection.execute(f"INSERT INTO attempts ({', '.join(columns)}) SELECT {picked} FROM attempts WHERE runtime_attempt_id = ?",
                                       (f"{attempt}-copy-{index}", attempt))
                    settled.append(f"{attempt}-copy-{index}")
                connection.commit()
                with self.subTest(settled=count):
                    tick(settled)  # the store moved: derived once
                    del derived[:]
                    self.assertEqual(tick(settled), set())  # nothing to deliver to
                    self.assertEqual(derived, [])  # an idle tick re-derives nothing
                    connection.execute("UPDATE attempts SET cleanup = cleanup WHERE runtime_attempt_id = ?", (settled[-1],))
                    connection.commit()
                    tick(settled[-1:])
                    self.assertIn(settled[-1], derived)  # a new event is seen on the next tick
                    del derived[:]

    def test_authentication_failure_retries_with_start_phase(self):
        self.retried("Failed to authenticate: OAuth token revoked", 'credential')

    def test_limit_failure_retries_with_start_phase(self):
        self.retried("Claude usage limit reached; your limit will reset at 5pm", 'limit')


def episodes_live(job):
    from baton_v12.job_manager import episodes
    return episodes.live_of(job, 'job-a/implementation')


class CodexCredentialFaultRetry(unittest.TestCase):
    """Work 038: a Codex login rejected mid-turn (revoked refresh token) is a
    CREDENTIAL fault. The owner's one recovery command, `start-phase`, settles
    the stopped runtime as non-work and launches a new attempt whose
    preparation re-seeds ONLY the retained home's credential leaf from the
    CURRENT configured source (00H). Real owners; FIXTURE credentials, the
    provider and the engine are this module's simulations."""

    REVOKED = (b'{"type":"thread.started","thread_id":"fixture"}\n'
               b'{"type":"turn.started"}\n'
               b'{"type":"turn.failed","error":{"message":"Your access token could not be refreshed because your '
               b'refresh token was revoked. Please log out and sign in again."}}\n')

    def held_fault(self, sweeps=4):
        from tests.tools import test_owner_phase_start as owner_tests
        from baton_v12.worker_manager import attempts
        class Fixture(owner_tests.OwnerPhaseStart, CodexToClaude):
            turn = CodexToClaude.turn
            provider = CodexToClaude.provider
            worker = CodexToClaude.worker

            def bootstrap_document(self):
                stages = self.submission['jobs'][0]['stages']
                for stage in stages:
                    stage['profile_digest'] = self.config['profile_digest']
                stages[0].update(profile_name='synthetic-codex', profile_digest=self.codex_profile)
                return super().bootstrap_document()

        case = Fixture('test_standalone_implementation_settlement')
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.codex_stdout = lambda raw: self.REVOKED
        from tools import stage_execution
        original = stage_execution.operations_from
        class SyntheticSources:
            # The CURRENT configured source of the fixture subscription.
            def __call__(self, *args): return case.secret
            def resolve_file(self, provider, reference): return case.subscription_value
        def compose(*args, **kwargs):
            kwargs['credential_provider'] = SyntheticSources()
            return original(*args, **kwargs)
        case.enterContext(mock.patch.object(stage_execution, 'operations_from', side_effect=compose))
        real_engine = type(case.engine).__call__
        def filtered(engine, argv, **kwargs):
            if argv[1] == 'ps' and any(str(word).startswith('name=') for word in argv):
                return engine.answer(stdout='')
            return real_engine(engine, argv, **kwargs)
        case.enterContext(mock.patch.object(type(case.engine), '__call__', filtered))
        case.reconnect()
        case.drive(case.job, case.ops, 'implementation', 'waiting')
        attempt = case.only_attempt(case.ops, 'implementation')
        case.turn(case.control, 'implementation', attempt, case.mounted(case.ops, 'implementation', attempt),
                  edits={'harness.py': "print('not work')\n"})
        for _ in range(sweeps):
            sweep(case.job, case.ops, now=fixtures.NOW)
        if sweeps:
            self.assertEqual(model_attribution.assessment_of(case.control, attempt)['outcome'], 'held')
        return case, attempt

    def stop(self, case, attempt):
        from baton_v12.worker_manager import attempts
        case.engine.stopped = True
        case.worker_of(case.ops, 'implementation').refresh_runtime(dict(episodes_live(case.job), job_id='job-a', stage_id='job-a/implementation', kind='implementation'))
        self.assertEqual(attempts.attempt_runtime_of(case.control, attempt)['execution_runtime'], 'quiescent')
        case.ops.close()

    def test_revoked_refresh_is_a_credential_fault_with_its_cause_and_recovery(self):
        case, attempt = self.held_fault()
        failure = model_attribution.provider_failure(case.control, attempt)
        self.assertIsNotNone(failure, 'a Codex turn.failed login rejection must not be an attribution question')
        self.assertEqual(failure['kind'], 'credential')
        self.assertIn('refresh token was revoked', failure['detail'])
        self.assertIn('Provider failure: credential', model_attribution.diagnostic_of(case.control, attempt))
        self.stop(case, attempt)
        actions = ProviderFailureRetry.decided(self, case)
        self.assertEqual([one['command'] for one in actions],
                         ['run start-phase job-a --instance <instance> --phase implementation --request-id <stable-operation-id>'])
        self.assertIn('provider failure: credential', actions[0]['reason'])
        self.assertIn('re-seeds the retained provider credential from the current source and retries the phase', actions[0]['reason'])

    def test_start_is_refused_while_the_faulted_runtime_might_execute(self):
        from baton_v12.contracts import ContractRefusal
        case, attempt = self.held_fault(sweeps=0)
        self.assertEqual((model_attribution.provider_failure(case.control, attempt) or {}).get('kind'), 'credential')
        case.ops.close()
        from baton_v12.worker_manager import attempts
        launches = len(case.engine.starts)
        self.assertEqual(attempts.attempt_runtime_of(case.control, attempt)['execution_runtime'], 'running')
        with self.assertRaises(ContractRefusal) as refused:
            case.select('implementation', 'reseed-while-running')
        self.assertIn("runtime is 'running'", refused.exception.message)
        self.assertEqual(len(case.engine.starts), launches)
        self.assertEqual(len(case.engine.starts), launches)

    def test_retry_reseeds_only_the_credential_keeps_context_and_replays(self):
        from baton_v12.contracts import ContractRefusal
        case, attempt = self.held_fault()
        first = model_attribution.selection_of(case.control, attempt)['delivery']
        home = provider_home.location(case.config['provider_home_root'], first['home_identity']) / 'home'
        auth = home / 'codex/auth.json'
        self.assertTrue(auth.read_bytes() == case.subscription_value, 'first fixture credential mismatch (masked)')
        conversation = home / 'codex/sessions/rollout-fixture.jsonl'
        conversation.parent.mkdir(parents=True, exist_ok=True)
        conversation.write_bytes(b'SYNTHETIC CONVERSATION STATE\n')
        self.stop(case, attempt)
        # The owner re-logged: the configured source now holds a new value.
        rotated = b'SYNTHETIC RE-LOGGED SUBSCRIPTION FILE\n'
        case.subscription_value = rotated
        launches = len(case.engine.starts)
        try:
            selected = case.select('implementation', 'reseed-after-credential-fault')
        except ContractRefusal as refused:
            self.fail('start-phase after a credential fault was refused: ' + refused.message)
        self.assertNotEqual(selected['attempt_id'], attempt)
        self.assertEqual(case.select('implementation', 'reseed-after-credential-fault'), selected)
        case.reconnect()
        case.drive(case.job, case.ops, 'implementation', 'waiting')
        self.assertEqual(len(case.engine.starts), launches + 1)
        fresh = selected['attempt_id']
        later = model_attribution.selection_of(case.control, fresh)['delivery']
        self.assertEqual(later['home_identity'], first['home_identity'])
        case.codex_stdout = lambda raw: raw
        calls = len(case.invocations)
        # The provider fixture asserts the launch received the re-logged value.
        self.assertEqual(case.turn(case.control, 'implementation', fresh, case.mounted(case.ops, 'implementation', fresh),
                                   edits={'harness.py': "print('retried')\n"}), 0)
        self.assertGreater(len(case.invocations), calls)
        self.assertTrue(auth.read_bytes() == rotated, 're-seeded fixture credential mismatch (masked)')
        self.assertEqual(auth.stat().st_mode & 0o777, 0o600)
        self.assertEqual(conversation.read_bytes(), b'SYNTHETIC CONVERSATION STATE\n')
        self.assertIsNone(model_attribution.provider_failure(case.control, fresh))
