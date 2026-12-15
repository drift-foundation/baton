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
import os
from pathlib import Path
import unittest
from unittest import mock

from tests.tools import test_broker_accounts as broker_fixtures
from tests.tools import test_connected_creation as connected
from tools import account_command, bootstrap, instance, pool, pool_apply, stack, stack_command
from tools import worker_image_install

GROUP = "4242"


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
        path.write_text(json.dumps(broker_fixtures.claude_doc(broker_fixtures.T0 + 86400)))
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

    def add(self, worker_id, *extra, request=None, role="implementation", account="claude-team"):
        return self.pool("add-worker", worker_id, "--instance", self.selector,
                         "--request-id", request or "add-" + worker_id, "--role", role, "--account", account, *extra)

    def first(self, *extra):
        return self.add("impl-1", "--images", str(self.images), "--network", self.config["network"],
                        "--workspace-group", GROUP, "--verification", "sh tests/verify.sh", *extra)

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
        self.assert_refused(self.first("--account", "codex-team"), "--model and --reported-identity")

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
        self.assertIn("account claude-team needs login", said)
        self.assertIn(" account login claude-team --instance " + self.selector, said)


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
