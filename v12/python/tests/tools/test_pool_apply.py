"""04S S3/S4: `pool add-worker`, `pool remove-worker` and `pool check --instance` on a really installed instance.

The instance is installed by the real installer (`test_connected_creation`'s reusable-instance fixture, its
repositories prepared through a recorded stand-in `git`); the account is registered by the real `account add`
over a fixture broker root; the worker-image record is the `pool install-images` state document with
SIMULATED image digests (no engine is reached). Every pool command is the real `pool.main`, and the bootstrap
repeat it applies is the real one. No credential value, provider, engine or network is reached.
"""
import contextlib
import functools
import io
import json
import shlex
import os
from pathlib import Path
import unittest
import uuid
from unittest import mock

from baton_v12.job_manager import model_catalog
from tests.tools import test_broker_accounts as broker_fixtures
from tests.tools import test_connected_creation as connected
from tools import account_command, bootstrap, instance, next_run_bindings, pool, pool_apply, stack, stack_command, stage_execution
from tools import worker_image_install

GROUP = "4242"


from tests.tools import assert_provider_cli_guarded, install_provider_cli_guard as setUpModule  # noqa: E402,F401  06Q


class NoLiveProviderCli(unittest.TestCase):
    def test_every_test_here_runs_behind_refusing_provider_cli_stand_ins(self):
        """06Q: no test in this module can reach a real `claude` or `codex` login."""
        assert_provider_cli_guarded(self)


class InstalledPoolCase(connected.ConnectedCreationCase):
    BASE = connected.TheReusableInstanceServesDefinedJobs.BASE
    SOURCE = connected.TheReusableInstanceServesDefinedJobs.SOURCE
    git = connected.TheReusableInstanceServesDefinedJobs.git
    installed_with_repositories = connected.TheReusableInstanceServesDefinedJobs.installed_with_repositories

    def setUp(self):
        super().setUp()
        self.issued = []
        self.installed_with_repositories(self.issued)
        self.selector = instance.layout(self.state)["instance"]
        self.broker = Path(self.root, "broker")
        self.broker.mkdir(mode=0o700)
        environment = mock.patch.dict(os.environ, {"BATON_BROKER_ROOT": str(self.broker),
                                                   "BATON_INSTANCES_ROOT": str(Path(self.state).parent)})
        environment.start()
        self.addCleanup(environment.stop)
        self.images = Path(self.root, "image-state")
        self.images.mkdir()
        self.write_images()

    # -- fixtures ----------------------------------------------------------------

    def write_images(self, context="c" * 64, **override):
        from baton_v12.worker_manager import source_boundary

        record = {"schema": worker_image_install.SCHEMA, "context_sha256": context, "requests": {},
                  "providers": {provider: {"reference": worker_image_install.reference(provider, context),
                                           "digest": "sha256:" + digit * 64, "cli_build": "2.1.247",
                                           "marker": source_boundary.image_layout_marker()}
                                for provider, digit in (("claude", "1"), ("codex", "2"))}}
        record["providers"].update(override)
        (self.images / worker_image_install.RECORD).write_text(json.dumps(record))
        return record

    def broker_account(self, name):
        directory = self.broker / name
        directory.mkdir(mode=0o700)
        from tools import broker_accounts
        path = directory / broker_accounts.PROVIDERS[name.split("-")[0]]["file"]
        # 06Q: each provider's own shape, so the broker's login decision finds a saved login.
        path.write_text(json.dumps(broker_fixtures.claude_doc(broker_fixtures.T0 + 86400) if name.startswith("claude-")
                                   else broker_fixtures.codex_doc(broker_fixtures.T0 + 864000, broker_fixtures.T0 - 60)))
        path.chmod(0o600)

    def registered(self, name="claude-team"):
        self.broker_account(name)
        said = io.StringIO()
        code = account_command.main(["add", name, "--instance", self.selector, "--request-id", "reg-" + name],
                                    stream=said, clock=lambda: float(broker_fixtures.T0))
        self.assertEqual(code, 0, said.getvalue())

    def pool(self, *argv):
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            try:
                code = pool.main(list(argv), stream=said, runner=self.git(self.issued))
            except SystemExit as exit:
                code = exit.code
        return code, said.getvalue()

    def add(self, worker_id, *extra, request=None, role="implementation", account="claude-team", level="medium"):
        # 05C: every worker names a catalogued model; 06D: and its reasoning level (None: omitted).
        model = () if "--model" in extra else ("--model", "claude-sonnet-5-5", "--reported-identity", "claude-sonnet-5-5")
        named = () if "--reasoning-level" in extra or level is None else ("--reasoning-level", level)
        return self.pool("add-worker", worker_id, "--instance", self.selector, "--request-id", request or "add-" + worker_id,
                         "--role", role, "--account", account, *model, *named, *extra)

    def first(self, *extra, **named):
        return self.add("impl-1", "--images", str(self.images), "--network", self.config["network"],
                        "--workspace-group", GROUP, "--verification", "sh tests/verify.sh", *extra, **named)

    def inputs(self):
        return json.loads(Path(self.state, "install-inputs.json").read_text())

    def pair(self, review_account="claude-team", *review_extra):
        """implementation, then review: each is installed on its own by the repeat (owner 2026-12-15)."""
        self.registered()
        code, said = self.first()
        self.assertEqual(code, 0, said)
        self.assertIn("added     impl-1 (implementation, participant worker.impl-1)", said)
        self.assertEqual([one["worker_id"] for one in self.configuration()["workers"]], ["impl-1"])
        code, said = self.add("review-1", *review_extra, role="review", account=review_account)
        self.assertEqual(code, 0, said)
        self.assertIn("added     review-1", said)
        return said

    def snapshot(self):
        return {name: Path(self.state, name).read_bytes() for name in ("install-inputs.json", "deployment.json")}


class AddWorker(InstalledPoolCase):
    def test_the_first_workers_are_composed_from_the_release_defaults_and_applied_by_the_repeat(self):
        said = self.pair()
        document = self.inputs()
        # THE GENERATION IS THE ONE THE REPEAT DERIVED (a never-activated pool mints 1), as printed.
        self.assertIn("generation " + str(document["pool_generation"]) + ";", said)
        worker, review = document["workers"]
        self.assertEqual((worker["worker_id"], worker["role"], worker["participant"]),
                         ("impl-1", "implementation", "worker.impl-1"))
        deployment = worker["deployment"]
        # THE INSTALLATION'S RECORD, not a value typed by the operator.
        self.assertEqual(deployment["image_digest"], "sha256:" + "1" * 64)
        self.assertEqual(deployment["verifier_layout"]["layout_digest"],
                         self.write_images()["providers"]["claude"]["marker"]["layout_digest"])
        self.assertEqual(deployment["credential_profile"],
                         {"claude": {"provider": "operator-file", "reference": "claude-team"}})
        self.assertEqual(deployment["credential_sources"], str(Path(self.state, "config", "credential-sources.json")))
        self.assertEqual(deployment["workspace_group"], int(GROUP))
        self.assertEqual(deployment["network"], self.config["network"])
        # THE INSTANCE'S OWN TASK DOCUMENT AND RECORD, written once and shared.
        task = json.loads(Path(self.state, "config", "task.json").read_text())
        self.assertEqual(deployment["task_document"], str(Path(self.state, "config", "task.json")))
        self.assertEqual(review["deployment"]["task_document"], deployment["task_document"])
        self.assertEqual(review["deployment"]["network"], self.config["network"])
        self.assertEqual(task["verification"], ["sh", "tests/verify.sh"])
        self.assertEqual(task["declared_base"], self.BASE)
        binding = deployment["input_manifest"]["record_binding"]
        self.assertEqual((binding["root"], binding["path"]), ("baton-instance", "config/pool-record"))
        self.assertEqual(review["deployment"]["input_manifest"]["record_binding"], binding)
        self.assertTrue(Path(self.state, "config", "pool-record", "FINDING.md").is_file())
        # APPLIED BY THE REPEAT: configured, route handlers added and sources cloned from the target.
        self.assertEqual([one["worker_id"] for one in self.configuration()["workers"]], ["impl-1", "review-1"])
        self.assertIn("-> worker.review-1", said)
        cloned = [one[-1] for one in self.issued if one[1] == "clone"]
        for worker_id in ("impl-1", "review-1"):
            self.assertIn(os.path.join(self.state, "repo", "source-" + worker_id), cloned)
        self.assertIn(stack_command.COMMAND + " pool check --instance " + self.selector, said)
        remembered = json.loads(Path(self.state, "config", pool_apply.SETTINGS).read_text())
        self.assertEqual((remembered["images"], remembered["network"], remembered["workspace_group"]),
                         (str(self.images), self.config["network"], int(GROUP)))
        code, said = self.pool("check", "--instance", self.selector)
        self.assertEqual(code, 0, said)
        self.assertIn("pool check: 2 workers", said)
        self.assertIn("ready to schedule", said)
        # 05C (SCH-3b): each worker's catalog identity.
        self.assertEqual(said.count("  anthropic/sonnet/claude-sonnet-5-5"), 2, said)

    def test_a_third_worker_is_applied_at_once(self):
        self.pair()
        code, said = self.add("impl-2")
        self.assertEqual(code, 0, said)
        self.assertIn("added     impl-2", said)
        self.assertEqual(len(self.configuration()["workers"]), 3)

    def test_the_same_request_replays_and_another_selection_under_it_refuses(self):
        self.pair()
        before = self.snapshot()
        code, said = self.add("review-1", role="review")
        self.assertEqual(code, 0, said)
        self.assertIn("replayed request add-review-1; nothing was changed", said)
        self.assertEqual(self.snapshot(), before)
        code, said = self.add("review-1", "--network", "other", role="review")
        self.assertEqual(code, 2)
        self.assertIn("request 'add-review-1' already names `pool ", said)
        self.assertIn("use a fresh --request-id", said)
        self.assertEqual(self.snapshot(), before)

    def test_a_receipt_from_before_the_reasoning_level_still_replays(self):
        """05Q review r1 finding 6: an unset --reasoning-level is no operand,
        so a pre-upgrade receipt (whose selection never named it) replays,
        and the same request id naming a level is another request. 06D: the
        receipt is replayed before the level rule refuses anything."""
        import hashlib
        self.pair()
        before = self.snapshot()
        place = Path(self.state, "config", "pool-requests", hashlib.sha256(b"add-review-1").hexdigest() + ".json")
        kept = json.loads(place.read_text())
        self.assertEqual(kept["selection"]["reasoning_level"], "medium")
        kept["selection"].pop("reasoning_level")
        place.write_text(json.dumps(kept))
        code, said = self.add("review-1", role="review", level=None)
        self.assertEqual(code, 0, said)
        self.assertIn("replayed request add-review-1; nothing was changed", said)
        code, said = self.add("review-1", "--reasoning-level", "high", role="review")
        self.assertEqual(code, 2, said)
        self.assertIn("request 'add-review-1' already names `pool ", said)
        self.assertEqual(self.snapshot(), before)

    def test_a_precomposed_document_is_added_through_the_same_path(self):
        self.registered()
        self.assertEqual(self.first()[0], 0)
        into = os.path.join(self.root, "composed-review.json")
        record = self.write_images()["providers"]["claude"]
        marker = os.path.join(self.root, "marker.json")
        Path(marker).write_text(json.dumps(record["marker"]))
        code, said = self.pool(
            "compose-worker", "--deployment", os.path.join(self.state, "deployment.json"), "--worker-id",
            "review-doc", "--role", "review", "--participant", "worker.review-doc", "--image-reference",
            record["reference"], "--image-digest", record["digest"], "--cli-build", record["cli_build"],
            "--provider", "claude", "--requested-model", "claude-sonnet-5-5", "--reported-identity", "claude-sonnet-5-5",
            "--reasoning-level", "medium",
            "--network", self.config["network"], "--credential-sources",
            os.path.join(self.state, "config", "credential-sources.json"), "--credential",
            "claude=operator-file:claude-team", "--workspace-group", GROUP, "--task-document",
            os.path.join(self.state, "config", "task.json"), "--record", "config/pool-record", "--checkout",
            self.state, "--verifier-layout", marker, "--into", into)
        self.assertEqual(code, 0, said)
        code, said = self.pool("add-worker", "review-doc", "--instance", self.selector, "--request-id", "doc",
                               "--worker", into)
        self.assertEqual(code, 0, said)
        self.assertEqual([one["worker_id"] for one in self.configuration()["workers"]], ["impl-1", "review-doc"])


class AddWorkerRefusals(InstalledPoolCase):
    def assert_refused(self, result, *needles):
        code, said = result
        self.assertEqual(code, 2, said)
        self.assertIn("refused: ", said)
        for needle in needles:
            self.assertIn(needle, said)
        self.assertEqual(self.inputs()["workers"], [])
        self.assertFalse(Path(self.state, "config", "task.json").exists())
        self.assertFalse(Path(self.state, "config", "pool-requests").exists()
                         and any(Path(self.state, "config", "pool-requests").iterdir()))

    def test_an_unregistered_account_names_account_add(self):
        self.assert_refused(self.first(), "claude-team is not registered with this instance",
                            " account add claude-team --instance " + self.selector)

    def test_a_serving_instance_names_instance_stop(self):
        self.registered()
        with mock.patch.object(stack, "ownership", lambda record: stack.LIVE):
            self.assert_refused(self.first(), "is live", " instance stop --instance " + self.selector)

    def test_the_first_worker_names_verification_network_and_images(self):
        self.registered()
        self.assert_refused(self.add("impl-1", "--images", str(self.images), "--network", "n",
                                     "--workspace-group", GROUP), "--verification")
        self.assert_refused(self.add("impl-1", "--images", str(self.images), "--verification", "true"),
                            "--network", "--workspace-group")
        self.assert_refused(self.add("impl-1", "--network", "n", "--workspace-group", GROUP, "--verification",
                                     "true"), " pool install-images --request-id <new-uuid> --state <dir>", "--images")

    def test_an_image_record_of_another_release_refuses(self):
        self.registered()
        shipped = Path(self.state, "distro", worker_image_install.RECORD)
        shipped.write_text(json.dumps(worker_image_install.released(self.write_images(context="d" * 64))))
        self.write_images()
        self.assert_refused(self.first(), "this instance's runtime was released with dddddddddddddddd",
                            " pool install-images --request-id <new-uuid>")

    def test_a_missing_or_unbuilt_record_names_install_images(self):
        self.registered()
        (self.images / worker_image_install.RECORD).unlink()
        self.assert_refused(self.first(), "there is no worker-image record at",
                            " pool install-images --request-id <new-uuid> --state " + str(self.images))

    def test_a_codex_worker_needs_a_selected_model(self):
        self.registered("codex-team")
        self.assert_refused(self.first("--account", "codex-team", "--model", ""), "and no model")

    def test_every_worker_names_its_model_and_the_refusal_names_the_operands(self):
        """05C: --model is required for any provider; 06D: the fix is the
        same command with the missing flag, a template exit naming <model>."""
        self.registered()
        self.assert_refused(self.first("--model", ""), "this one names no identity and no model",
                            "Template, not runnable as shown; first replace <identity> and <model>: ",
                            " pool add-worker impl-1 --instance " + self.selector + " --request-id add-impl-1 --role "
                            "implementation --account claude-team --reasoning-level medium --images " + str(self.images)
                            + " --network " + self.config["network"] + " --workspace-group " + str(GROUP) + " --verification "
                            "'sh tests/verify.sh' --model '' --reported-identity '<identity>' --model '<model>'\n")
        self.assert_refused(self.add("impl-1", "--model", "claude-sonnet-5-5"),
                            "this one names no identity", "Template, not runnable as shown; first replace "
                            "<identity>: ", "--model claude-sonnet-5-5 --reported-identity '<identity>'\n")
        # 06DS r5: a blank or whitespace-only model names no model.
        self.assert_refused(self.first("--model", "   ", "--reported-identity", "claude-sonnet-5-5"),
                            "this one names no model", "first replace <model>: ")

    def test_a_command_naming_no_provider_selection_prints_every_missing_flag_and_runs_filled(self):
        """06DS r5 A1: through the installed dispatcher, add-worker naming no
        account, identity, model or level is refused with one template naming
        all four (computed from the shared check), and filled it adds the worker."""
        self.registered()
        argv = ["pool", "add-worker", "impl-1", "--instance", self.selector, "--request-id", "add-impl-1", "--role",
                "implementation", "--images", str(self.images), "--network", self.config["network"],
                "--workspace-group", str(GROUP), "--verification", "sh tests/verify.sh"]
        said = io.StringIO()
        with mock.patch.object(pool, "main", functools.partial(pool.main, runner=self.git(self.issued))), \
                contextlib.redirect_stderr(said), contextlib.redirect_stdout(said):
            self.assertEqual(stack_command.cli(argv), 2, said.getvalue())
            self.assertIn("this one names no provider and no identity and no model and no level", said.getvalue())
            template = said.getvalue().split("first replace <account> and <identity> and <model> and <level>: ")[1]
            template = template.splitlines()[0]
            # (the dispatcher hands pool its one resolved --instance=PATH, 078)
            self.assertEqual(shlex.split(template)[:3], [stack_command.COMMAND, *argv[:2]])
            self.assertTrue(template.endswith(" --verification 'sh tests/verify.sh' " + shlex.join([
                "--account", "<account>", "--reported-identity", "<identity>", "--model", "<model>", "--reasoning-level",
                "<level>"])), template)
            filled = {"<account>": "claude-team", "<identity>": "claude-sonnet-5-5", "<model>": "claude-sonnet-5-5",
                      "<level>": "high"}
            self.assertEqual(stack_command.cli([filled.get(word, word) for word in shlex.split(template)[1:]]), 0,
                             said.getvalue())
        self.assertEqual([one["worker_id"] for one in self.configuration()["workers"]], ["impl-1"])

    def test_a_model_the_catalog_does_not_know_is_refused_naming_the_catalog_fix(self):
        """05C (SCH-3c): an unknown model has no vendor, family or tier."""
        from baton_v12.job_manager import model_catalog
        self.registered()
        overlay = Path(self.state, "config", "model-catalog.json")
        self.assert_refused(self.first("--model", "mystery-1", "--reported-identity", "mystery-1"),
                            "model 'mystery-1' is not in the model catalog",
                            "add an entry for 'mystery-1' to this instance's model catalog overlay " + str(overlay),
                            # 05Q review r2: the complete command, not "rerun this command".
                            "then run `", "pool add-worker impl-1 --instance " + self.selector + ' --request-id "$(uuidgen)" '
                            "--role implementation --account claude-team",
                            "--model mystery-1 --reported-identity mystery-1 --reasoning-level medium`")
        self.assertEqual(self.inputs().get("workers") or [], [])
        self.assertNotIn(str(Path(self.state, "distro")), model_catalog.overlay_path(self.state))

    def test_the_named_overlay_fix_admits_the_model_on_an_installed_instance(self):
        """05C review R2: the fix the refusal names works, and distro/ is untouched."""
        from baton_v12.job_manager import model_catalog
        self.registered()
        code, said = self.first("--model", "mystery-1", "--reported-identity", "mystery-1")
        self.assertEqual(code, 2, said)
        overlay = Path(model_catalog.overlay_path(self.state))
        overlay.parent.mkdir(parents=True, exist_ok=True)
        overlay.write_text(json.dumps({"schema": model_catalog.SCHEMA, "models": [
            {"pattern": "mystery-*", "vendor": "anthropic", "family": "mystery", "tier": 2, "fitted_for": []}]}))
        code, said = self.first("--model", "mystery-1", "--reported-identity", "mystery-1")
        self.assertEqual(code, 0, said)
        self.assertEqual([one["worker_id"] for one in self.configuration()["workers"]], ["impl-1"])
        code, said = self.pool("check", "--instance", self.selector)
        self.assertIn("anthropic/mystery/mystery-1", said)
        # A malformed overlay is refused when read, naming the file.
        overlay.write_text(json.dumps({"models": "no"}))
        code, said = self.add("impl-2", "--model", "mystery-2", "--reported-identity", "mystery-2")
        self.assertEqual(code, 2, said)
        self.assertIn(str(overlay), said)

    def test_another_role_names_compose_worker(self):
        self.registered()
        self.assert_refused(self.add("pub-1", role="publication"), " pool compose-worker --help", "--worker DOC")
        self.assert_refused(self.pool("add-worker", "impl-1", "--instance", self.selector, "--request-id", "r",
                                      "--account", "claude-team"), "--role implementation or --role review")

    def test_a_primary_or_root_workspace_group_names_groupadd(self):
        self.registered()
        self.assert_refused(self.add("impl-1", "--images", str(self.images), "--network", "n", "--workspace-group",
                                     str(os.getgid()), "--verification", "true"), "groupadd")

    def test_an_existing_worker_id_names_remove_worker(self):
        self.registered()
        self.assertEqual(self.first()[0], 0)
        code, said = self.add("impl-1", request="again")
        self.assertEqual(code, 2)
        self.assertIn("is already configured", said)
        self.assertIn(" pool remove-worker impl-1 --instance " + self.selector, said)

    def test_the_former_deployment_spelling_names_the_new_one(self):
        code, said = self.pool("add-worker", "--deployment", "/x/deployment.json", "--worker", "/x/w.json")
        self.assertEqual(code, 2)
        self.assertIn("pool add-worker W --instance I --request-id ID --worker DOC", said)


class OneRolePools(InstalledPoolCase):
    """Owner 2026-12-15: no role is required of a pool, and none of a subscription."""

    def test_an_implementation_only_pool_is_installed_reported_and_refuses_a_job_by_role(self):
        from tools.fresh_attempt_ports import BindingRefusal

        self.registered()
        code, said = self.first()
        self.assertEqual(code, 0, said)
        self.assertIn("-> worker.impl-1", said)
        self.assertEqual([one["worker_id"] for one in self.configuration()["workers"]], ["impl-1"])
        code, said = self.pool("check", "--instance", self.selector)
        self.assertEqual(code, 1, said)
        self.assertIn("NOT READY no review worker: Runs cannot complete review; add one with", said)
        self.assertIn("--role review", said)
        self.assertNotIn("no implementation worker", said)
        # A Job that owes review is refused before any effect, naming the role and the command that adds one.
        caught, _said = self.refused(expected=BindingRefusal)
        self.assertIn("configures no 'review' worker", str(caught))
        self.assertIn(" pool add-worker <worker-id> --instance <instance.json> --request-id <new-uuid> --role review",
                      str(caught))

    def test_the_manager_composes_an_implementation_only_pool_and_serves_idle(self):
        from baton_v12.job_manager import JobStore, status, sweep
        from baton_v12.worker_manager import ControlStore
        from tests.job_manager import fixtures
        from tests.tools.test_single_worker import Engine
        from tools import stage_execution

        # THE MANAGER HOLDS THE WORKSPACE GROUP for real here: a supplementary group of this account when it has
        # one, else its primary group with the add-time "not your primary group" rule stood aside for this call.
        held = [gid for gid in os.getgroups() if gid not in (0, os.getgid())]
        self.registered()
        extra = ["--images", str(self.images), "--network", self.config["network"], "--verification", "true"]
        if held:
            code, said = self.add("impl-1", "--workspace-group", str(held[0]), *extra)
        else:
            with mock.patch.object(pool_apply, "_group", lambda value: int(value)):
                code, said = self.add("impl-1", "--workspace-group", str(os.getgid()), *extra)
        self.assertEqual(code, 0, said)
        engine = Engine()
        job_store = JobStore.open(self.owned["job_store"], authority_uuid=self.owned["authority_uuid"],
                                  incarnation="one-role", clock=lambda: fixtures.NOW)
        self.addCleanup(job_store.close)
        control = ControlStore.open(self.owned["control_store"], incarnation="one-role", clock=lambda: fixtures.NOW)
        self.addCleanup(control.close)
        composed = stage_execution.operations_from(
            self.configuration(), job_store, control, engine_run=engine,
            credential_provider=lambda provider, reference: "a-secret", clock=lambda: fixtures.NOW,
            checkout=self.checkout, checkpoint_profile=self.profile_seam)
        self.addCleanup(composed.close)
        self.assertEqual(sweep(job_store, composed, now=fixtures.NOW).get("acts", []), [])
        self.assertEqual(status(job_store, composed, observed_at=fixtures.NOW)["jobs"], [])
        self.assertEqual(engine.vectors, [])

    def test_implementer_and_reviewer_on_different_accounts(self):
        self.registered("claude-other")
        self.pair("claude-other")
        impl, review = self.configuration()["workers"]
        self.assertEqual(impl["deployment"]["credential_profile"]["claude"]["reference"], "claude-team")
        self.assertEqual(review["deployment"]["credential_profile"]["claude"]["reference"], "claude-other")
        code, said = self.pool("check", "--instance", self.selector)
        self.assertEqual(code, 0, said)

    def test_a_review_only_pool_is_valid_and_reports_the_missing_implementer(self):
        self.registered()
        code, said = self.add("review-1", "--images", str(self.images), "--network", self.config["network"],
                              "--workspace-group", GROUP, "--verification", "true", role="review")
        self.assertEqual(code, 0, said)
        code, said = self.pool("check", "--instance", self.selector)
        self.assertEqual(code, 1, said)
        self.assertIn("NOT READY no implementation worker: Runs cannot complete implementation", said)


class RemoveAndCheck(InstalledPoolCase):
    def test_remove_worker_applies_even_when_it_leaves_a_role_unserved(self):
        self.pair()
        code, said = self.pool("remove-worker", "review-1", "--instance", self.selector, "--request-id", "rm-1")
        self.assertEqual(code, 0, said)
        self.assertEqual([one["worker_id"] for one in self.configuration()["workers"]], ["impl-1"])
        code, said = self.pool("check", "--instance", self.selector)
        self.assertEqual(code, 1, said)
        self.assertIn("NOT READY no review worker", said)
        code, said = self.pool("remove-worker", "review-1", "--instance", self.selector, "--request-id", "rm-2")
        self.assertEqual(code, 0, said)
        self.assertIn("is not configured in this instance; nothing changed", said)

    def test_check_names_an_account_that_needs_login(self):
        self.pair()
        from tools import broker_accounts
        account = broker_accounts.Account(self.broker / "claude-team")
        Path(account.relogin).write_text("")
        code, said = self.pool("check", "--instance", self.selector)
        self.assertEqual(code, 1, said)
        self.assertIn("account claude-team: LOGIN REQUIRED (refresh refused with invalid_grant); fix: `", said)
        self.assertIn(" account login claude-team --instance " + shlex.quote(self.selector) + " --broker-root "
                      + shlex.quote(str(self.broker)) + "`", said)


class TheOwnerRefusalNamesItsFix(InstalledPoolCase):
    def test_an_instance_without_owner_participant_names_the_install_document_and_the_repeat(self):
        from baton_v12.contracts import ContractRefusal
        from tools import manual_job

        place = Path(self.state, "install-inputs.json")
        document = json.loads(place.read_text())
        document.pop("owner_participant", None)
        place.write_text(json.dumps(document))
        with self.assertRaises(ContractRefusal) as caught:
            manual_job._owner_actor(instance.read(self.selector), self.selector)
        said = str(caught.exception)
        self.assertIn("has no configured owner_participant; add \"owner_participant\"", said)
        self.assertIn(str(place), said)
        self.assertIn(" instance bootstrap --inputs <that copy>", said)


class TheStartingRevisionRefusalNamesItsFix(InstalledPoolCase):
    def test_an_instance_without_a_declared_base_names_both_members_and_the_repeat(self):
        from tools import creation_ports
        from tools.fresh_attempt_ports import BindingRefusal

        place = Path(self.state, "install-inputs.json")
        document = json.loads(place.read_text())
        for member in ("line_declared_base", "canonical_target_id"):
            document.pop(member, None)
        place.write_text(json.dumps(document))
        binding = creation_ports.NewJobBinding.__new__(creation_ports.NewJobBinding)
        binding._root = Path(self.state)
        with self.assertRaises(BindingRefusal) as caught:
            binding.source_binding("p", "installed")
        said = str(caught.exception)
        self.assertIn(str(place) + " names no line_declared_base", said)
        self.assertIn("\"canonical_target_id\"", said)
        self.assertIn(" instance bootstrap --inputs <that copy>", said)


class TheDeclaredBaseIsDerived(unittest.TestCase):
    """Owner 2026-12-15: omitted, the instance's starting revision is the repository source's HEAD."""

    HEAD = "b" * 40

    def runner(self, issued):
        def run(argv, **named):
            issued.append(list(argv))
            return mock.Mock(returncode=0, stdout=self.HEAD + "\n", stderr="")
        return run

    def test_omitted_members_are_the_source_head_and_printed(self):
        issued, said = [], io.StringIO()
        document = bootstrap.declared_base({"schema": "x"}, "/src/project", runner=self.runner(issued), stream=said)
        self.assertEqual((document["line_declared_base"], document["canonical_target_id"]), (self.HEAD, self.HEAD))
        self.assertEqual(issued, [["git", "-C", "/src/project", "rev-parse", "--verify", "HEAD^{commit}"]])
        self.assertIn("base          " + self.HEAD, said.getvalue())

    def test_an_explicit_value_wins(self):
        issued = []
        named = {"line_declared_base": "c" * 40, "canonical_target_id": "d" * 40}
        self.assertEqual(bootstrap.declared_base(dict(named), "/src", runner=self.runner(issued),
                                                 stream=io.StringIO()), named)
        one = bootstrap.declared_base({"line_declared_base": "c" * 40}, "/src", runner=self.runner(issued),
                                      stream=io.StringIO())
        self.assertEqual(one["canonical_target_id"], "c" * 40)
        self.assertEqual(issued, [])

    def test_no_source_or_bound_jobs_derive_nothing_and_a_headless_source_says_so(self):
        self.assertEqual(bootstrap.declared_base({}, None, runner=self.runner([])), {})
        issued = []
        jobs = {"jobs": [{"job_id": "j", "line_declared_base": "e" * 40}]}
        self.assertEqual(bootstrap.declared_base(dict(jobs), "/src", runner=self.runner(issued)), jobs)
        self.assertEqual(issued, [])
        empty = lambda argv, **named: mock.Mock(returncode=0, stdout="", stderr="")
        said = io.StringIO()
        self.assertEqual(bootstrap.declared_base({}, "/src", runner=empty, stream=said), {})
        self.assertIn("base          not derived", said.getvalue())
        self.assertIn("\"line_declared_base\" and \"canonical_target_id\"", said.getvalue())


class ExampleInputsAndFrozenRepeat(unittest.TestCase):
    def test_example_inputs_prints_the_minimal_document_bootstrap_accepts(self):
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            self.assertEqual(stack_command.cli(["instance", "bootstrap", "--example-inputs"]), 0)
        document = json.loads(said.getvalue())
        self.assertEqual(document["schema"], bootstrap.SCHEMA)
        self.assertEqual(document["pool_generation"], 1)
        self.assertNotIn("workers", document)
        # Catalog registration and owner decisions authenticate as the owner it names.
        self.assertEqual(document["owner_participant"], "baton.owner")

    def test_a_frozen_repeat_clones_new_sources_from_the_instances_own_target(self):
        import tempfile
        root = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, root, True)
        places = instance.layout(root)
        with mock.patch.object(stack_command, "frozen", lambda: True):
            self.assertIsNone(bootstrap.repeat_source(None, False, places))
            os.makedirs(os.path.join(places["repository"], "target.git"))
            self.assertEqual(bootstrap.repeat_source(None, False, places),
                             os.path.join(places["repository"], "target.git"))
            self.assertIsNone(bootstrap.repeat_source(None, True, places))


if __name__ == "__main__":
    unittest.main()


class ANewRuntimeOrCatalogReMintsThePoolGeneration(InstalledPoolCase):
    """05C review R1: a worker's identity is frozen in its pool generation, so
    a pool activated by an older runtime (no identity) or before a catalog
    overlay edit is a different pool document. The configured generation is
    re-derived (`pool.rederive`, run by `instance upgrade-runtime`, and `pool
    refresh`), start activates it, and start's refusal names the fix."""

    def setUp(self):
        super().setUp()
        self.pair()

    def job_store(self):
        from baton_v12.job_manager import JobStore
        from tests.job_manager import fixtures
        store = JobStore.open(instance.layout(self.state)["job_store"], authority_uuid=self.configuration()["authority_uuid"],
                              incarnation="pool-case", clock=lambda: fixtures.NOW)
        self.addCleanup(store.close)
        return store

    def activate(self, store, document):
        from baton_v12.job_manager import scheduler
        scheduler.activate_pool(store, document, {one["deployment"]["participant"]: one["deployment"]["principal"]
                                                  for one in self.configuration()["workers"]})
        return scheduler.active_generation(store)["generation"]

    def starts(self, store):
        """What start does: the configured generation is the one it activates."""
        configured = stage_execution.held_configuration(self.configuration())
        return self.activate(store, stage_execution._pool_generation(store, configured, None))

    def refused_start(self, store):
        from baton_v12.contracts import ContractRefusal
        with self.assertRaises(ContractRefusal) as raised:
            stage_execution._pool_generation(store, stage_execution.held_configuration(self.configuration()), None)
        return raised.exception.message

    def test_a_generation_activated_without_identity_upgrades_starts_and_serves(self):
        from baton_v12.job_manager import scheduler
        store = self.job_store()
        configured = self.configuration()["pool_generation"]
        older = stage_execution._pool(stage_execution.held_configuration(self.configuration()), None)
        for one in older["workers"]:
            self.assertIn("identity", one)
            one.pop("identity")
        self.assertEqual(self.activate(store, older), configured)
        said = self.refused_start(store)
        self.assertIn("would answer generation %d" % (configured + 1), said)
        self.assertIn("baton-v12-stack pool refresh --instance <instance.json>", said)
        code, checked = self.pool("check", "--instance", self.selector)
        self.assertIn("start would refuse; fix: ", checked)
        self.assertIn("pool refresh --instance " + self.selector, checked)
        # The fix start names, through the installed command.
        code, out = self.pool("refresh", "--instance", self.selector)
        self.assertEqual(code, 0, out)
        self.assertIn("generation %d -> %d" % (configured, configured + 1), out)
        self.assertEqual(json.loads(Path(self.state, "install-inputs.json").read_text())["pool_generation"], configured + 1)
        self.assertEqual(self.starts(store), configured + 1)
        self.assertTrue(scheduler.pool_workers(store, configured + 1))
        self.assertTrue(all("identity" in one for one in scheduler.active_pool_document(store)["workers"]))
        # Idempotent: a rerun (or an interrupted upgrade finished) re-derives nothing.
        code, out = self.pool("refresh", "--instance", self.selector)
        self.assertEqual(code, 0, out)
        self.assertIn("unchanged", out)
        self.assertIsNone(pool.rederive(self.state, stream=io.StringIO()))
        self.assertEqual(self.starts(store), configured + 1)

    def test_a_catalog_overlay_edit_is_picked_up_the_same_way(self):
        from baton_v12.job_manager import model_catalog, scheduler
        store = self.job_store()
        configured = self.configuration()["pool_generation"]
        self.assertEqual(self.starts(store), configured)
        overlay = Path(model_catalog.overlay_path(self.state))
        overlay.parent.mkdir(parents=True, exist_ok=True)
        overlay.write_text(json.dumps({"schema": model_catalog.SCHEMA, "models": [
            {"pattern": "claude-sonnet-*", "vendor": "anthropic", "family": "retuned", "tier": 3, "fitted_for": []}]}))
        self.assertIn("would answer generation %d" % (configured + 1), self.refused_start(store))
        code, out = self.pool("refresh", "--instance", self.selector)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.starts(store), configured + 1)
        identity = next(one for one in scheduler.active_pool_document(store)["workers"]
                        if one["worker_id"] == "review-1")["identity"]
        self.assertEqual(identity["family"], "retuned")

    def test_moving_sonnet_from_tier_1_to_3_keeps_the_tier_list_and_still_takes_refresh_and_the_hold(self):
        """Owner ruling R2 (05Q review r5, blocker A): the active tier scale
        is the CONFIGURED POOL GENERATION's, never the tier list alone. An
        overlay moves Sonnet from tier 1 to tier 3: version, start tier and
        the placed tiers (1, 2, 3) are what the active generation froze, yet
        a `--tier` is refused until `pool refresh`, then accepted for the
        refreshed generation and held from dispatch until the next start
        activates it -- the real configured pool, through the activation."""
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import cost_tier, model_catalog, scheduler
        store = self.job_store()
        configured = self.configuration()["pool_generation"]
        self.assertEqual(self.starts(store), configured)
        read = lambda: pool.configured_scale(self.state, store=store)
        frozen = dict(scheduler.active_pool_document(store)["catalog"])
        tier_of = lambda: {one["worker_id"]: one.get("cost_tier") for one in scheduler.active_pool_document(store)["workers"]}
        self.assertEqual((frozen["tiers"], tier_of()["impl-1"]), ([1, 2, 3], 1))
        overlay = Path(model_catalog.overlay_path(self.state))
        overlay.parent.mkdir(parents=True, exist_ok=True)
        overlay.write_text(json.dumps({"schema": model_catalog.SCHEMA, "models": [
            {"pattern": "claude-sonnet-*", "vendor": "anthropic", "family": "sonnet", "tier": 3, "fitted_for": []}]}))
        # THE TIER LIST DID NOT CHANGE: every scale fact of the instance's catalog is the active generation's.
        now = model_catalog.frozen(model_catalog.for_instance(self.state), self.state)
        self.assertEqual([now[key] for key in ("version", "start_tier", "tiers")],
                         [frozen[key] for key in ("version", "start_tier", "tiers")])
        with self.assertRaises(ContractRefusal) as refused:
            cost_tier.owner_scale(store, self.state, configured=read)
        self.assertIn("the configured pool has not been re-derived for it (it names pool generation %d and this runtime "
                      "and model catalog mint generation %d" % (configured, configured + 1), refused.exception.message)
        self.assertIn("`baton-v12-stack pool refresh --instance " + self.selector + "`", refused.exception.message)
        code, out = self.pool("refresh", "--instance", self.selector)
        self.assertEqual(code, 0, out)
        scale = cost_tier.owner_scale(store, self.state, configured=read)
        self.assertEqual((scale["tiers"], scale["awaits_generation"], scale["active_generation"]),
                         ([1, 2, 3], configured + 1, configured))
        cost_tier.record_owner_tier(store, work_id="work-1", tier=3, request_id="request-1", origin="job create", scale=scale)
        # THE DISPATCH HOLD on the stale generation, where Sonnet is still a tier-1 worker.
        stage = {"job_id": "job-1", "work_id": "work-1", "kind": "implementation", "stage_id": "job-1/implementation",
                 "attempt_id": "attempt-1", "episode": 1}
        plan = lambda: cost_tier.implementation_plan(
            store, stage, [{"worker_id": "impl-1"}],
            {one["worker_id"]: one for one in scheduler.active_pool_document(store)["workers"]})
        held = plan()
        self.assertEqual((held["chosen"], held["allowed"], held["awaits"]["awaits_generation"], tier_of()["impl-1"]),
                         (None, set(), configured + 1, 1))
        self.assertIn("restart the stack", cost_tier.empty_cause(stage, dict(held, catalog=frozen), "implementation",
                                                                 "reference")[1])
        # Through the activation: the refreshed generation is active, Sonnet is tier 3 and the tier applies.
        self.assertEqual(self.starts(store), configured + 1)
        self.assertIsNone(cost_tier.awaited(store, "work-1"))
        chosen = plan()
        self.assertEqual((tier_of()["impl-1"], chosen["tier"], chosen["chosen"], chosen["allowed"], chosen["reason"]),
                         (3, 3, 3, {"impl-1"}, "owner"))
        # In step again: the active scale, no hold.
        self.assertNotIn("awaits_generation", cost_tier.owner_scale(store, self.state, configured=read))

    def test_an_owner_tier_is_accepted_against_the_refreshed_configured_pool_before_it_is_activated(self):
        """05Q review r4, decision (a) (DESIGN JR-2): with the stack stopped
        after an overlay edit, `pool refresh` re-derives the CONFIGURED
        pool; `pool.configured_scale` validates it as start would, writing
        nothing, and `cost_tier.owner_scale` accepts a `--tier` against it
        while the stale generation is still the active one. The tier waits
        for the activation and applies after the next start."""
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import cost_tier, model_catalog, scheduler
        store = self.job_store()
        configured = self.configuration()["pool_generation"]
        self.assertEqual(self.starts(store), configured)
        read = lambda: pool.configured_scale(self.state, store=store)
        # In step: the active generation froze the instance's scale.
        self.assertEqual(read()["generation"], configured)
        self.assertNotIn("awaits_generation", cost_tier.owner_scale(store, self.state, configured=read))
        overlay = Path(model_catalog.overlay_path(self.state))
        overlay.parent.mkdir(parents=True, exist_ok=True)
        overlay.write_text(json.dumps({"schema": model_catalog.SCHEMA, "models": [
            {"pattern": "claude-sonnet-*", "vendor": "anthropic", "family": "sonnet", "tier": 5, "fitted_for": []}]}))
        # Edited, not refreshed: no scale to record under; the one command, no restart demanded.
        self.assertEqual((read()["refreshed"], read()["configured"], read()["generation"]),
                         (False, configured, configured + 1))
        with self.assertRaises(ContractRefusal) as refused:
            cost_tier.owner_scale(store, self.state, configured=read)
        self.assertIn("`baton-v12-stack pool refresh --instance " + self.selector + "`", refused.exception.message)
        self.assertIn("the stack need not be running", refused.exception.message)
        before = (Path(self.state, "install-inputs.json").read_text(), scheduler.active_generation(store))
        code, out = self.pool("refresh", "--instance", self.selector)
        self.assertEqual(code, 0, out)
        pending = read()
        self.assertEqual((pending["generation"], pending["catalog"]["tiers"]), (configured + 1, [1, 2, 3, 5]))
        # Reading it activated nothing.
        self.assertEqual(scheduler.active_generation(store), before[1])
        scale = cost_tier.owner_scale(store, self.state, configured=read)
        self.assertEqual((scale["tiers"], scale["awaits_generation"], scale["active_generation"]),
                         ([1, 2, 3, 5], configured + 1, configured))
        held = cost_tier.record_owner_tier(store, work_id="work-1", tier=cost_tier.check_tier(5, tiers=scale["tiers"]),
                                           request_id="request-1", origin="job replace-run", scale=scale)
        self.assertEqual(held["awaits_generation"], configured + 1)
        self.assertEqual(cost_tier.awaited(store, "work-1")["awaits_generation"], configured + 1)
        # The next start activates the refreshed pool; the tier is the Job's owner tier on it.
        self.assertEqual(self.starts(store), configured + 1)
        self.assertIsNone(cost_tier.awaited(store, "work-1"))
        self.assertEqual(cost_tier.owner_tier(store, "work-1")["tier"], 5)
        # A configured pool that does not validate refuses, naming its own fault.
        overlay.write_text(json.dumps({"schema": model_catalog.SCHEMA, "models": [
            {"pattern": "claude-sonnet-*", "vendor": "openai", "family": "sonnet", "tier": 5, "fitted_for": []}]}))
        with self.assertRaises(ContractRefusal) as refused:
            read()
        self.assertIn("does not validate, so no tier scale can be read from it", refused.exception.message)



class PoolCheckSaysTheTiers(InstalledPoolCase):
    """05C (SCH-3c, clarification 9), 05Q: `pool check` shows each worker's
    tier and judges readiness against the instance's start tier."""

    def overlay(self, document):
        place = Path(model_catalog.overlay_path(self.state))
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text(json.dumps(dict({"schema": model_catalog.SCHEMA}, **document)))

    def test_a_pool_only_above_the_start_tier_is_not_ready(self):
        """06K (owner ruling 2026-12-17): a higher tier runs only by the
        owner's nomination, so a pool with no worker at the start tier is
        not ready; the fault names the worker to add or the start tier to set."""
        self.registered()
        code, said = self.first("--model", "claude-fable-5[1m]", "--reported-identity", "claude-fable-5")
        self.assertEqual(code, 0, said)
        code, said = self.add("review-1", "--model", "claude-fable-5[1m]", "--reported-identity", "claude-fable-5",
                              role="review")
        self.assertEqual(code, 0, said)
        code, said = self.pool("check", "--instance", self.selector)
        self.assertIn("anthropic/fable/claude-fable-5@medium tier 2", said)
        self.assertNotEqual(code, 0, said)
        self.assertIn("no implementation worker is at the start tier 1 (tiers present: 2); a higher tier is used only "
                      "when the owner nominates it", said)
        self.assertIn('set "start_tier": 2 in ' + model_catalog.overlay_path(self.state), said)
        self.assertNotIn("ready to schedule", said)

    def test_an_everyday_pool_is_ready_without_a_note(self):
        self.pair()
        code, said = self.pool("check", "--instance", self.selector)
        self.assertIn("anthropic/sonnet/claude-sonnet-5-5@medium tier 1", said)
        self.assertNotIn("provider default", said)
        self.assertNotIn("NOTE", said)
        self.assertIn("ready to schedule", said)

    def test_a_pool_below_the_instance_start_tier_is_not_ready(self):
        """05Q review r1 finding 8: readiness reflects the start tier."""
        self.pair()
        self.overlay({"start_tier": 2, "models": []})
        code, said = self.pool("check", "--instance", self.selector)
        self.assertNotEqual(code, 0, said)
        self.assertIn("no implementation worker is at the start tier 2 (tiers present: 1)", said)
        self.assertIn('set "start_tier": 1 in ' + model_catalog.overlay_path(self.state), said)
        self.assertIn("pool refresh --instance " + self.selector, said)
        self.assertNotIn("ready to schedule", said)

    def test_an_all_untiered_pool_is_not_ready_and_an_overlay_tier_0_places_it(self):
        """05Q: Haiku is untiered in the release; an overlay may place it at
        tier 0, below the everyday start tier (used only when asked)."""
        self.registered()
        code, said = self.first("--model", "claude-haiku-5-5", "--reported-identity", "claude-haiku-5-5")
        self.assertEqual(code, 0, said)
        self.assertIn("note      claude-haiku-5-5@medium is untiered", said)
        code, said = self.add("review-1", "--model", "claude-sonnet-5-5", "--reported-identity", "claude-sonnet-5-5",
                              role="review")
        self.assertEqual(code, 0, said)
        code, said = self.pool("check", "--instance", self.selector)
        self.assertNotEqual(code, 0, said)
        self.assertIn("no implementation worker has a cost tier (untiered model@level: impl-1; model unknown to the "
                      "catalog: none), and an untiered or unknown worker is never picked", said)
        # 05Q review r2: the fault itself names the entry and the command, complete.
        self.assertIn('add {"pattern": "claude-haiku-5-5@medium", "vendor": "anthropic", "family": "haiku", "tier": 1, '
                      '"fitted_for": []} to "models" in ' + model_catalog.overlay_path(self.state), said)
        self.assertIn("pool refresh --instance " + self.selector, said)
        self.overlay({"models": [{"pattern": "claude-haiku-*", "vendor": "anthropic", "family": "haiku", "tier": 0,
                                  "fitted_for": []}]})
        code, said = self.pool("check", "--instance", self.selector)
        self.assertIn("anthropic/haiku/claude-haiku-5-5@medium tier 0", said)
        self.assertIn("no implementation worker is at the start tier 1 (tiers present: 0)", said)
        self.overlay({"start_tier": 0, "models": [{"pattern": "claude-haiku-*", "vendor": "anthropic", "family": "haiku",
                                                   "tier": 0, "fitted_for": []}]})
        code, said = self.pool("check", "--instance", self.selector)
        self.assertNotIn("start tier", said)
        self.assertIn("ready to schedule", said)


class AWorkerNamesItsReasoningLevel(InstalledPoolCase):
    """06D (owner ruling 2026-12-18; supersedes 05Q's optional level): every
    provider worker names BOTH its model and its reasoning level, with no
    default anywhere; Baton passes the level verbatim and never validates it
    against its catalog (the CLI is the authority); `pool check` shows each
    worker as the model@level it names, at that pair's tier, and reports a
    worker composed before the rule, with no level, as NOT READY."""

    def selection(self, worker_id):
        worker = next(one for one in self.inputs()["workers"] if one["worker_id"] == worker_id)
        return worker["deployment"]["provider_contract"]["selection"]

    def test_the_level_is_carried_verbatim_and_shown_as_named(self):
        self.registered()
        code, said = self.first("--model", "claude-opus-5-5", "--reported-identity", "claude-opus-5-5")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.selection("impl-1")["reasoning_level"], "medium")
        code, said = self.add("review-1", "--model", "claude-opus-5-5", "--reported-identity", "claude-opus-5-5",
                              "--reasoning-level", "max", role="review")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.selection("review-1")["reasoning_level"], "max")
        code, said = self.add("review-2", "--model", "claude-haiku-5-5", "--reported-identity", "claude-haiku-5-5",
                              "--reasoning-level", "low", role="review")
        self.assertEqual(code, 0, said)
        # A pair the catalog places nowhere is accepted untiered, with the overlay entry that places it.
        self.assertIn("note      claude-haiku-5-5@low is untiered", said)
        self.assertIn('{"pattern": "claude-haiku-5-5@low", "vendor": "anthropic", "family": "haiku", "tier": 1', said)
        # The tier follows the named level, whatever the model version's default (high for Opus 4.8).
        code, said = self.add("review-3", "--model", "claude-opus-4-8", "--reported-identity", "claude-opus-4-8",
                              "--reasoning-level", "low", role="review")
        self.assertEqual(code, 0, said)
        code, said = self.pool("check", "--instance", self.selector)
        self.assertIn("anthropic/opus/claude-opus-5-5@medium tier 1", said)
        self.assertIn("anthropic/opus/claude-opus-5-5@max tier 3", said)
        self.assertIn("anthropic/opus/claude-opus-4-8@low tier 1", said)
        self.assertIn("anthropic/haiku/claude-haiku-5-5@low untiered", said)
        self.assertIn("review-2's claude-haiku-5-5@low is untiered", said)
        self.assertNotIn("provider default", said)

    def test_a_level_the_catalog_does_not_list_is_passed_verbatim(self):
        """06D: the CLI is the level's authority; Baton's catalog refuses none."""
        self.registered()
        code, said = self.first("--model", "claude-opus-5-5", "--reported-identity", "claude-opus-5-5",
                                "--reasoning-level", "ultra")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.selection("impl-1")["reasoning_level"], "ultra")
        self.assertIn("note      claude-opus-5-5@ultra is untiered", said)

    def test_a_worker_without_a_level_is_refused_with_the_command_and_the_flag_as_a_template(self):
        """06D A1: the refusal carries the same command plus the missing
        flag as a template exit; completed, it adds the worker."""
        self.registered()
        code, said = self.first(level=None)
        self.assertEqual(code, 2, said)
        self.assertIn("refused: every implementation worker names its provider, reported identity, model and reasoning "
                      "level, and this one names no level", said)
        self.assertIn("Nothing was changed.", said)
        template = said.split("Template, not runnable as shown; first replace <level>: ")[1].splitlines()[0]
        self.assertEqual(template, shlex.join([stack_command.COMMAND, "pool", "add-worker", "impl-1", "--instance", self.selector,
                                               "--request-id", "add-impl-1", "--role", "implementation", "--account",
                                               "claude-team", "--model", "claude-sonnet-5-5", "--reported-identity",
                                               "claude-sonnet-5-5", "--images", str(self.images), "--network",
                                               self.config["network"], "--workspace-group", GROUP, "--verification",
                                               "sh tests/verify.sh", "--reasoning-level", "<level>"]))
        self.assertEqual(self.inputs().get("workers") or [], [])
        self.assertFalse(Path(self.state, "config", "task.json").exists())
        # The template, its one placeholder replaced, is the command that adds the worker.
        words = shlex.split(template.replace("'<level>'", "high"))
        code, said = self.pool(*words[2:])
        self.assertEqual(code, 0, said)
        self.assertEqual(self.selection("impl-1")["reasoning_level"], "high")

    def test_the_template_inserts_the_missing_flag_before_the_end_of_options(self):
        """06D R1: the one template builder puts the missing flag before the
        owner's `--`, so the completed command still parses and adds the worker."""
        self.registered()
        argv = ["add-worker", "--instance", self.selector, "--request-id", "add-impl-1", "--role", "implementation",
                "--account", "claude-team", "--model", "claude-sonnet-5-5", "--reported-identity", "claude-sonnet-5-5",
                "--images", str(self.images), "--network", self.config["network"], "--workspace-group", GROUP,
                "--verification", "sh tests/verify.sh", "--", "impl-1"]
        code, said = self.pool(*argv)
        self.assertEqual(code, 2, said)
        template = said.split("first replace <level>: ")[1].splitlines()[0]
        self.assertEqual(template, shlex.join([stack_command.COMMAND, "pool", *argv[:-2], "--reasoning-level", "<level>",
                                               "--", "impl-1"]))
        code, said = self.pool(*shlex.split(template.replace("'<level>'", "high"))[2:])
        self.assertEqual(code, 0, said)

    def test_a_level_is_one_token_so_argv_display_and_trailer_agree(self):
        """06D R3: compose accepts only lowercase words joined by single
        hyphens, the spelling the trailer keeps byte for byte."""
        self.registered()
        for bad in ("high-", "High", "x--high", "high level"):
            with self.subTest(level=bad):
                code, said = self.first(level=bad)
                self.assertEqual(code, 2, said)
                self.assertIn("reasoning level " + repr(bad) + " is not lowercase letters and digits", said)
        self.assertEqual(self.first(level="x-high")[0], 0)

    def test_a_worker_missing_both_names_both_placeholders(self):
        self.registered()
        code, said = self.first("--model", "", level=None)
        self.assertEqual(code, 2, said)
        self.assertIn("this one names no identity and no model and no level", said)
        self.assertIn("Template, not runnable as shown; first replace <identity> and <model> and <level>: ", said)
        self.assertIn("--reported-identity '<identity>' --model '<model>' --reasoning-level '<level>'\n", said)

    def test_a_precomposed_worker_takes_no_reasoning_level(self):
        self.registered()
        code, said = self.pool("add-worker", "impl-1", "--instance", self.selector, "--request-id", str(uuid.uuid4()),
                               "--worker", str(Path(self.state, "worker.json")), "--reasoning-level", "high")
        self.assertNotEqual(code, 0)
        self.assertIn("--reasoning-level composes a worker, and --worker", said)
        # 05Q review r2: the one complete command is printed; the recomposition has none, and says so.
        self.assertIn("pool add-worker impl-1 --instance " + self.selector + ' --request-id "$(uuidgen)" --worker '
                      + str(Path(self.state, "worker.json")), said)
        self.assertIn("no complete command can be printed here: the document does not record the `baton-v12-stack pool "
                      "compose-worker` operands that wrote it", said)
        self.assertIn("with --reasoning-level high and --into a new file", said)
        self.assertNotIn("same operands", said)
        self.assertEqual(self.inputs().get("workers") or [], [])

    def recompose_template(self, worker_id, said):
        """06D: the one recomposition template, as printed: each operand the
        document records, the level and the unrecorded ones as placeholders."""
        worker = next(one for one in self.inputs()["workers"] if one["worker_id"] == worker_id)
        replace = " --instance " + self.selector + " --request-id "
        self.assertIn("recompose: compose it again naming its level, then replace it: `" + stack_command.COMMAND
                      + " pool remove-worker " + worker_id + replace + "'<remove-request-id>'` and `" + stack_command.COMMAND
                      + " pool add-worker " + worker_id + replace + "'<add-request-id>' --worker '<into>'`", said)
        line = said.split("first replace <image-reference> and <checkout> and <into> and <verifier-layout> and <level>: ")[1].splitlines()[0]
        words = shlex.split(line)
        self.assertEqual(words[:3], [stack_command.COMMAND, "pool", "compose-worker"])
        named = dict(zip(words[3::2], words[4::2]))
        self.assertEqual((named["--deployment"], named["--worker-id"], named["--role"], named["--image-digest"],
                          named["--requested-model"], named["--reasoning-level"], named["--credential"],
                          named["--cpu-millis"], named["--job"], named["--record"]),
                         (os.path.join(self.state, "deployment.json"), worker_id, worker["role"],
                          worker["deployment"]["image_digest"], "claude-sonnet-5-5", "<level>",
                          "claude=operator-file:claude-team", "2000",
                          worker["deployment"]["input_manifest"]["work_ref"]["work_id"],
                          worker["deployment"]["input_manifest"]["record_binding"]["path"]))
        return words

    def test_a_precomposed_worker_without_a_level_is_refused(self):
        """06D A1: a document naming no level (composed before the rule;
        here, a composed one with its level taken out) is refused by the
        same check, with the one recomposition template."""
        self.registered()
        self.assertEqual(self.first()[0], 0)
        worker = dict(self.inputs()["workers"][0], worker_id="review-doc")
        worker["deployment"]["provider_contract"]["selection"].pop("reasoning_level")
        into = Path(self.root, "level-less.json")
        into.write_text(json.dumps(worker))
        before = self.snapshot()
        code, said = self.pool("add-worker", "review-doc", "--instance", self.selector, "--request-id", "doc",
                               "--worker", str(into))
        self.assertEqual(code, 2, said)
        self.assertIn("this one names no level", said)
        self.assertIn("first replace <image-reference> and <checkout> and <into> and <verifier-layout> and <level>: ", said)
        self.assertIn("--worker-id review-doc ", said)
        self.assertEqual(self.snapshot(), before)

    def test_an_existing_worker_without_a_level_is_not_ready_and_nothing_changes(self):
        """06D A4: a worker composed before the rule (simulated: the check
        switched off for its add) is NOT READY with the one recomposition
        template, reads as model@unknown and untiered; pool check stops and
        rewrites nothing."""
        self.registered()
        with mock.patch.object(next_run_bindings, "provider_choice"):
            code, said = self.first(level=None)
        self.assertEqual(code, 0, said)
        self.assertNotIn("reasoning_level", self.selection("impl-1"))
        code, said = self.add("review-1", role="review")
        self.assertEqual(code, 0, said)
        before = self.snapshot()
        code, said = self.pool("check", "--instance", self.selector)
        self.assertEqual(code, 1, said)
        self.assertIn("NOT READY worker impl-1 names no reasoning level\nrecompose: ", said)
        self.assertNotIn("NOTE", said)
        self.assertIn("anthropic/sonnet/claude-sonnet-5-5@unknown untiered", said)
        self.assertNotIn("provider default", said)
        self.recompose_template("impl-1", said)
        self.assertNotIn("worker review-1:", said)
        self.assertEqual(self.snapshot(), before)

    def test_a_worker_with_no_selection_is_not_ready_with_the_same_template(self):
        """06D A4: any role, with no selection at all, takes the same one
        template (placeholders for what its document does not record)."""
        self.registered()
        self.assertEqual(self.first()[0], 0)
        document = self.inputs()
        document["workers"][0]["deployment"].pop("provider_contract")
        faults = []
        pool_apply._identity_text(document["workers"][0], [], pool_apply.Instance(self.selector), model_catalog.load(), faults)
        self.assertEqual(len(faults), 1)
        self.assertIn("worker impl-1 names no provider and no reported identity and no model and no reasoning level\n", faults[0])
        self.assertIn("first replace <image-reference> and <cli-build> and <provider> and <requested-model> and "
                      "<reported-identity> and <checkout> and <into> and <verifier-layout> and <level>: ", faults[0])

    def test_the_inputs_preflight_checks_vendors_and_never_a_level(self):
        """05Q review r2: `pool check --inputs` (and every pool change's
        preflight) validates each configured worker against the catalog;
        06D: its vendors only -- a level the catalog does not list is the
        CLI's to judge."""
        self.pair()
        # Review r3: the install-inputs document, whose state_root is the instance destination itself.
        document = self.inputs()
        self.assertEqual(document["state_root"], str(self.state))
        self.assertEqual(pool.catalog_faults(document), [])
        document["workers"][0]["deployment"]["provider_contract"]["selection"]["reasoning_level"] = "ultra"
        self.assertEqual(pool.catalog_faults(document), [])


class TheOverlayCannotChangeAVendor(InstalledPoolCase):
    """05C review round 2 (owner-pinned): vendor decides required reviewer
    diversity, so no overlay entry, catch-all or `providers` map can move a
    worker across vendors. Each shape is refused at add-worker, pool check,
    activation and creation, naming the overlay entry or key to correct."""

    def setUp(self):
        super().setUp()
        self.pair()

    job_store = ANewRuntimeOrCatalogReMintsThePoolGeneration.job_store
    activate = ANewRuntimeOrCatalogReMintsThePoolGeneration.activate
    starts = ANewRuntimeOrCatalogReMintsThePoolGeneration.starts

    def overlay(self, document):
        from baton_v12.job_manager import model_catalog
        place = Path(model_catalog.overlay_path(self.state))
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text(json.dumps(dict({"schema": model_catalog.SCHEMA, "models": []}, **document)))
        return str(place)

    def refused_everywhere(self, *said):
        from baton_v12.contracts import ContractRefusal
        from tools import creation_ports
        code, out = self.add("impl-2")
        self.assertEqual(code, 2, out)
        for text in said:
            self.assertIn(text, " ".join(out.split()))
        code, out = self.pool("check", "--instance", self.selector)
        self.assertEqual(code, 1, out)
        self.assertIn("NOT READY", out)
        for text in said:
            self.assertIn(text, " ".join(out.split()))
        with self.assertRaises(ContractRefusal) as raised:
            stage_execution._pool(stage_execution.held_configuration(self.configuration()), None)
        for text in said:
            self.assertIn(text, raised.exception.message)
        derivation = creation_ports.DeploymentDerivation(self.state)
        with self.assertRaises(creation_ports.BindingRefusal) as raised:
            derivation._provider_of(self.configuration()["workers"][0])
        for text in said:
            self.assertIn(text, str(raised.exception))
        # 05Q review r2: ordinary creation checks every selected worker,
        # whatever its diversity policy (here none is named at all).
        with self.assertRaises(creation_ports.BindingRefusal) as raised:
            derivation.derived()
        for text in said + ("nothing was created",):
            self.assertIn(text, str(raised.exception))
        for text in said:
            self.assertIn(text, " ".join(pool.catalog_faults(self.inputs())))
        # Review r3: compose-worker checks the model and pair vendors against this instance's catalog
        # before it writes its document.
        into = Path(self.state, "never-written.json")
        with self.assertRaises(pool.PoolRefusal) as raised:
            pool.compose(os.path.join(self.state, "deployment.json"), into=str(into), provider_selection=dict(
                provider="claude", requested_model="claude-sonnet-5-5", reported_identity="claude-sonnet-5-5", cli_build="x",
                reasoning_level="medium"))
        for text in said + ("Nothing was changed.",):
            self.assertIn(text, str(raised.exception))
        self.assertFalse(into.exists())

    def test_a_relabelled_entry_is_refused_naming_it(self):
        place = self.overlay({"models": [
            {"pattern": "claude-sonnet-*", "vendor": "openai", "family": "sonnet", "tier": 2, "fitted_for": []}]})
        self.refused_everywhere(place, "vendor is not overridable", "correct that entry's vendor to \"anthropic\"",
                                "pool refresh")

    def test_a_pair_entry_naming_another_vendor_is_refused_even_at_creation(self):
        """05Q review r1 finding 4: the entry tiering the worker's model@level
        is vendor-checked too, though its identity entry is correct."""
        place = self.overlay({"models": [
            {"pattern": "claude-sonnet-5-5", "vendor": "anthropic", "family": "sonnet", "tier": None, "fitted_for": []},
            {"pattern": "claude-sonnet-*@medium", "vendor": "openai", "family": "sonnet", "tier": 1, "fitted_for": []}]})
        self.refused_everywhere(place, "vendor is not overridable", "claude-sonnet-*@medium")

    def test_a_providers_map_is_refused_naming_the_overlay(self):
        place = self.overlay({"providers": {"claude": "openai", "codex": "anthropic"}})
        self.refused_everywhere(place, "sets \"providers\"", "remove \"providers\" from " + place)

    def test_a_catch_all_cannot_change_any_vendor(self):
        from baton_v12.job_manager import model_catalog
        store = self.job_store()
        place = self.overlay({"models": [{"pattern": "*", "vendor": "anthropic", "family": "any", "tier": 1, "fitted_for": []}]})
        catalog = model_catalog.load(overlay=place)
        # It re-tiers this pool's (anthropic) workers and keeps their vendor ...
        code, out = self.pool("refresh", "--instance", self.selector)
        self.assertEqual(code, 0, out)
        self.starts(store)
        from baton_v12.job_manager import scheduler
        self.assertEqual({one["identity"]["vendor"] for one in scheduler.active_pool_document(store)["workers"]}, {"anthropic"})
        # ... but it cannot make a Codex worker anthropic: that is refused.
        for model in ("gpt-6-astra", "gpt-6-luna-mini", "something-else"):
            with self.subTest(model=model):
                with self.assertRaisesRegex(model_catalog.CatalogRefusal, "vendor is not overridable"):
                    model_catalog.identity("codex", model, None, "w", catalog)
                self.assertEqual(model_catalog.release_vendor("codex", model, catalog), "openai")
        # And an openai catch-all cannot relabel the anthropic workers.
        place = self.overlay({"models": [{"pattern": "*", "vendor": "openai", "family": "any", "tier": 1, "fitted_for": []}]})
        self.refused_everywhere(place, "vendor is not overridable")
