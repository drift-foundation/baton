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
# THE MODULE AND NOT ITS CLASSES: a module-level case class would be collected here too.
from tests.tools import test_connected_startup as connected_startup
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

    def add(self, worker_id, *extra, request=None, role="implementation", account="claude-team", level="medium",
            template="implementation-review/1"):
        # 05C: every worker names a catalogued model; 06D: and its reasoning level (None: omitted).
        # 07U: and the template it is composed for (None: omitted); /1, what these cases composed before it was named.
        model = () if "--model" in extra else ("--model", "claude-sonnet-5-5", "--reported-identity", "claude-sonnet-5-5")
        named = () if "--reasoning-level" in extra or level is None else ("--reasoning-level", level)
        chosen = () if "--template" in extra or template is None else ("--template", template)
        return self.pool("add-worker", worker_id, "--instance", self.selector, "--request-id", request or "add-" + worker_id,
                         "--role", role, "--account", account, *model, *named, *chosen, *extra)

    def first(self, *extra, **named):
        return self.add("impl-1", "--images", str(self.images), "--network", self.config["network"],
                        "--workspace-group", GROUP, "--verification", "sh tests/verify.sh", *extra, **named)

    def inputs(self):
        return json.loads(Path(self.state, "install-inputs.json").read_text())

    def pair(self, review_account="claude-team", *review_extra):
        """implementation, then review: each is installed on its own by the repeat (owner 2026-12-15)."""
        self.registered()
        code, said = self.first()
        self.first_said = said
        self.assertEqual(code, 0, said)
        self.assertIn("added     impl-1 (implementation, participant worker.impl-1)", said)
        self.assertEqual([one["worker_id"] for one in self.configuration()["workers"]], ["impl-1"])
        code, said = self.add("review-1", *review_extra, role="review", account=review_account)
        self.assertEqual(code, 0, said)
        self.assertIn("added     review-1", said)
        return said

    def snapshot(self):
        return {name: Path(self.state, name).read_bytes() for name in ("install-inputs.json", "deployment.json")}

    def before_07u(self):
        """SIMULATED, AND SAID SO: `pool add-worker` as an earlier release ran it -- composing for `/1` when no
        template is named (its receipt names none) and keeping no native handoff routing -- so the pool, its
        receipts and its install document are what a pre-07U instance holds."""
        from baton_v12.job_manager import templates
        stack_ = contextlib.ExitStack()
        stack_.enter_context(mock.patch.object(pool, "named_template", lambda name: templates.version_named(name)
                                               if name else pool.TEMPLATE_VERSION))
        stack_.enter_context(mock.patch.object(pool_apply, "_routed", lambda document, amended: None))
        return stack_

    def rebuilt_by_the_guide(self):
        """INSTALL.md's "Rebuild workers for a template" block, PASTED into bash with the installed command
        recording each call; each recorded call is then run by the real `pool.main`, in order. Answers the calls."""
        import re
        import subprocess
        import tempfile
        text = (Path(__file__).resolve().parents[3] / "INSTALL.md").read_text()
        section = text.split("\n## Rebuild workers for a template\n", 1)[1].split("\n## ", 1)[0]
        [block] = re.findall(r"```sh\n(.*?)```", section, re.S)
        self.assertNotIn("just", block)
        with tempfile.TemporaryDirectory() as held:
            top = Path(held)
            (top / "baton").write_text("#!/bin/sh\npython3 -c 'import json,sys; print(json.dumps(sys.argv[1:]))' \"$@\" >> '%s/calls'\n" % top)
            (top / "baton").chmod(0o755)
            setup = 'team_dir="%s"; instance_dir="%s"; selector="%s"; baton="%s/baton"\n' % (top, self.state, self.selector, top)
            done = subprocess.run(["bash"], input=setup + block, text=True, capture_output=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            calls = [json.loads(one) for one in (top / "calls").read_text().splitlines()]
        self.assertEqual(calls[-1][:2], ["pool", "check"])
        for argv in calls[:-1]:
            code, said = self.pool(*argv[1:])
            self.assertEqual(code, 0, (argv, said))
            self.assertIn("rebuilt   " + argv[2], said)
        return calls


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

    def channel(self, name):
        held = instance.read(self.selector)
        instance.publish(self.selector, dict(held, channel=name))

    def test_07R_a_release_instance_is_told_its_installed_command_and_no_development_step(self):
        """07R (P1, P3): on the release channel add-worker prints the installed `instance start`, never the
        checkout's recipe or the BATON_V12_* exports, and the pool generation line says no action is needed."""
        self.channel("release")
        said = self.pair()
        places = instance.layout(self.state)
        from tools import cli_renames                       # in the spelling the installed runtime speaks
        start = " ".join(cli_renames.spoken_by(instance.read(self.selector).get("identity"), ["start"]))
        self.assertIn("    " + shlex.quote(places["command"]) + " " + start + " --instance " + shlex.quote(self.selector)
                      + "\n", said)
        for development in ("just --justfile", "&& just", "justfile", "export ", "BATON_V12_", "<baton-checkout>"):
            self.assertNotIn(development, said)
        self.assertIn("this is expected and needs no action", said)

    def test_07R_P5_a_never_started_instance_reads_for_upgrade_image(self):
        """07R (P5, Drift 15): the workspace group was recorded only at the manager's first start, so on a
        never-started instance `pool upgrade-image`'s durable read refused "no configured workspace group". The
        repeat that adds a worker records it now, through the one owner (`configure_workspace_group`)."""
        from baton_v12.worker_manager import ControlStore, configured_workspace_group
        from tools import job_status, runtime_upgrade
        held = instance.read(self.selector)
        with mock.patch("os.getgroups", lambda real=os.getgroups: real() + [int(GROUP)]):     # the operator holds it
            said = self.pair()
            self.assertIn("workspace     group " + GROUP + " recorded", self.first_said)
            runtime_upgrade._quiet(held, job_status.read, worker_id="impl-1")
            with ControlStore.open_readonly(held["control_store"], incarnation="07R-check", clock=stage_execution._now) as control:
                self.assertEqual(configured_workspace_group(control).gid, int(GROUP))
            # A later repeat finds it recorded and writes nothing.
            self.assertNotIn("workspace     group", said)

    def test_07R_P5_a_group_the_operator_does_not_hold_is_named_with_the_commands_that_record_it(self):
        said = self.pair()
        self.assertIn("workspace     group " + GROUP + " not recorded yet", self.first_said)
        justfile = shlex.quote(instance.layout(self.state)["justfile"])      # a dev instance: its own justfile
        self.assertIn("record it by starting the instance once: `just --justfile " + justfile + " start`", self.first_said)
        self.assertIn("then `just --justfile " + justfile + " stop`", self.first_said)
        self.channel("release")
        code, said = self.add("impl-2")
        self.assertIn("record it by starting the instance once: `" + shlex.quote(instance.layout(self.state)["command"]),
                      said)
        self.assertNotIn("just --justfile", said)
        self.assertIn("added     impl-2", said)

    def test_07R_P5_a_failed_recording_after_publication_keeps_every_file_the_worker_names(self):
        """Review r1 (data loss): a group-store failure after the configuration is published must not delete the
        task and record files the published worker references; the command succeeds and says what to run."""
        from baton_v12.worker_manager import store as control_store
        self.registered()
        with mock.patch("os.getgroups", lambda real=os.getgroups: real() + [int(GROUP)]), \
                mock.patch.object(control_store.ControlStore, "open", side_effect=OSError("disk full")):
            code, said = self.first()
        self.assertEqual(code, 0, said)
        self.assertIn("workspace     group " + GROUP + " not recorded yet (OSError: disk full)", said)
        task = self.configuration()["workers"][0]["deployment"]["task_document"]
        self.assertTrue(Path(task).is_file(), task)
        self.assertTrue(Path(self.state, "config", "pool-record", "FINDING.md").is_file())

    def test_07R_P5_the_stopped_check_and_the_recording_are_one_admission(self):
        """Review r1 (race): no start (which takes `stack.admission`) can come between add-worker's stopped check
        and its workspace group recording."""
        from contextlib import contextmanager
        events = []
        real_admission, real_stopped, real_record = stack.admission, pool_apply.Instance.stopped, bootstrap.record_workspace_group

        @contextmanager
        def admission(root, **named):
            with real_admission(root, **named):
                events.append("lock")
                yield
                events.append("unlock")

        self.registered()
        with mock.patch.object(stack, "admission", admission), \
                mock.patch.object(pool_apply.Instance, "stopped", lambda one, verb: (events.append("stopped"), real_stopped(one, verb))), \
                mock.patch.object(bootstrap, "record_workspace_group", lambda *a, **k: (events.append("record"), real_record(*a, **k))[1]):
            code, said = self.first()
        self.assertEqual(code, 0, said)
        self.assertEqual(events, ["lock", "stopped", "record", "unlock"])

    def test_07R_P5_a_direct_repeat_records_the_group_through_the_same_step(self):
        """Review r2: `instance bootstrap --inputs` run directly records the workspace group the way add-worker's
        repeat does -- one step (`bootstrap.record_after_repeat`), taking the admission itself."""
        from baton_v12.worker_manager import ControlStore, configured_workspace_group
        from contextlib import contextmanager
        self.pair()                                                   # the operator did not hold it: not recorded
        events, real_admission = [], stack.admission

        @contextmanager
        def admission(root, **named):
            with real_admission(root, **named):
                events.append("lock")
                yield
                events.append("unlock")

        said = io.StringIO()
        with mock.patch("os.getgroups", lambda real=os.getgroups: real() + [int(GROUP)]), \
                mock.patch.object(stack, "admission", admission):
            code = bootstrap.main(["--inputs", str(Path(self.state, "install-inputs.json"))], stream=said,
                                  runner=self.git(self.issued))
            self.assertEqual(code, 0, said.getvalue())
            self.assertIn("workspace     group " + GROUP + " recorded", said.getvalue())
            self.assertEqual(events, ["lock", "unlock"])
            with ControlStore.open_readonly(instance.read(self.selector)["control_store"], incarnation="07R-check",
                                            clock=stage_execution._now) as control:        # read as its holder
                self.assertEqual(configured_workspace_group(control).gid, int(GROUP))

    def test_07R_remove_worker_holds_the_admission_its_repeat_claims(self):
        """Review r3 (rule: `holds_admission=True` is a claim that the caller holds `stack.admission`):
        remove-worker, like add-worker, takes the lock around its stopped check and its repeat."""
        from contextlib import contextmanager
        self.pair()
        events = []
        real_admission, real_stopped, real_record = stack.admission, pool_apply.Instance.stopped, bootstrap.record_workspace_group

        @contextmanager
        def admission(root, **named):
            with real_admission(root, **named):
                events.append("lock")
                yield
                events.append("unlock")

        with mock.patch.object(stack, "admission", admission), \
                mock.patch.object(pool_apply.Instance, "stopped", lambda one, verb: (events.append("stopped"), real_stopped(one, verb))), \
                mock.patch.object(bootstrap, "record_workspace_group", lambda *a, **k: (events.append("record"), real_record(*a, **k))[1]):
            code, said = self.pool("remove-worker", "review-1", "--instance", self.selector, "--request-id", "rm-review-1")
        self.assertEqual(code, 0, said)
        self.assertIn("removed   review-1", said)
        self.assertEqual(events, ["lock", "stopped", "record", "unlock"])

    def test_07R_a_pool_change_whose_admission_times_out_refuses_with_nothing_changed(self):
        self.pair()
        before = self.snapshot()

        def admission(root, **named):
            raise stack.StackRefusal("another v12 stack lifecycle operation holds the lock")

        with mock.patch.object(stack, "admission", admission):
            for argv in (("add-worker", "impl-2", "--instance", self.selector, "--request-id", "add-impl-2", "--role",
                          "implementation", "--account", "claude-team", "--model", "claude-sonnet-5-5",
                          "--reported-identity", "claude-sonnet-5-5", "--reasoning-level", "medium"),
                         ("remove-worker", "review-1", "--instance", self.selector, "--request-id", "rm-review-1")):
                with self.subTest(verb=argv[0]):
                    code, said = self.pool(*argv)
                    self.assertNotEqual(code, 0, said)
                    self.assertIn("another v12 stack lifecycle operation holds the lock", said)
                    self.assertIn("Nothing was changed; run this same command again once it is released.", said)
                    self.assertEqual(self.snapshot(), before)
        # "The same command again" is accepted once the lock is free: the refusal kept no request receipt.
        code, said = self.pool("remove-worker", "review-1", "--instance", self.selector, "--request-id", "rm-review-1")
        self.assertEqual(code, 0, said)
        self.assertIn("removed   review-1", said)

    def test_07R_a_direct_repeat_that_cannot_record_says_so_with_the_commands_that_record_it(self):
        """Review r3 (rule: no path treats "could not take the lock" as success): a direct repeat whose admission
        times out, or that finds the stack not stopped, reports the deferral with start / status / stop."""
        from baton_v12.worker_manager import ControlStore, configured_workspace_group
        from tools import runtime_upgrade
        self.pair()
        justfile = shlex.quote(instance.layout(self.state)["justfile"])

        def timed_out(root, **named):
            raise stack.StackRefusal("another v12 stack lifecycle operation holds the lock")

        def serving(root):
            raise runtime_upgrade.UpgradeRefusal("the manager is LIVE")

        for name, patched in (("timeout", mock.patch.object(stack, "admission", timed_out)),
                              ("serving", mock.patch.object(runtime_upgrade, "_stopped", serving))):
            with self.subTest(name), mock.patch("os.getgroups", lambda real=os.getgroups: real() + [int(GROUP)]), patched:
                said = io.StringIO()
                code = bootstrap.main(["--inputs", str(Path(self.state, "install-inputs.json"))], stream=said,
                                      runner=self.git(self.issued))
                self.assertEqual(code, 0, said.getvalue())               # the configuration is published
                text = said.getvalue()
                self.assertIn("workspace     group " + GROUP + " not recorded yet (", text)
                self.assertIn("lock" if name == "timeout" else "LIVE", text)
                self.assertIn("record it by starting the instance once: `just --justfile " + justfile + " start`", text)
                self.assertIn("wait until `just --justfile " + justfile + " status` says it is serving", text)
                self.assertIn("then `just --justfile " + justfile + " stop`", text)
                self.assertNotIn(" recorded for this instance's workers", text)
                with ControlStore.open_readonly(instance.read(self.selector)["control_store"], incarnation="07R-check",
                                                clock=stage_execution._now) as control:
                    with self.assertRaises(Exception):
                        configured_workspace_group(control)

    def test_07R_a_release_instance_whose_admission_times_out_is_told_only_installed_commands(self):
        """Review r4 (rule: every recovery command is built through `instance.lifecycle` from the selected
        instance): with the REAL lock held elsewhere, add-worker, remove-worker and a direct repeat of a release
        instance print only its installed `baton-v12-stack` commands -- never a `just` / justfile line."""
        import fcntl
        import functools
        self.pair()
        self.channel("release")
        state = instance.read(self.selector)["state"]
        command = shlex.quote(instance.layout(self.state)["command"])
        holder = os.open(str(stack.lock_path(state)), os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        fcntl.flock(holder, fcntl.LOCK_EX)
        try:
            with mock.patch.object(stack, "admission", functools.partial(stack.admission, wait=0.05)):
                runs = {
                    "add-worker": self.add("impl-2", request="add-impl-2"),
                    "remove-worker": self.pool("remove-worker", "review-1", "--instance", self.selector,
                                               "--request-id", "rm-review-1")}
                said = io.StringIO()
                code = bootstrap.main(["--inputs", str(Path(self.state, "install-inputs.json"))], stream=said,
                                      runner=self.git(self.issued))
                runs["repeat"] = (code, said.getvalue())
        finally:
            os.close(holder)
        for name, (code, text) in runs.items():
            with self.subTest(name):
                self.assertIn("did not release it within", text)
                self.assertIn("Run `" + command + " ", text)
                for development in ("just ", "justfile", "<instance-directory>"):
                    self.assertNotIn(development, text)
                if name == "repeat":                                   # published; the recording deferred, said
                    self.assertEqual(code, 0, text)
                    self.assertIn("record it by starting the instance once: `" + command + " ", text)
                else:                                                  # refused, nothing changed
                    self.assertNotEqual(code, 0, text)

    def test_07R_a_direct_repeat_against_a_serving_stack_reads_the_journal_first(self):
        """Review r4: a group the serving manager already recorded is not reported as unrecorded."""
        from tools import runtime_upgrade
        with mock.patch("os.getgroups", lambda real=os.getgroups: real() + [int(GROUP)]):
            said = self.pair()
            self.assertIn("workspace     group " + GROUP + " recorded", self.first_said)

            def serving(root):
                raise runtime_upgrade.UpgradeRefusal("the manager is LIVE")

            with mock.patch.object(runtime_upgrade, "_stopped", serving):
                said = io.StringIO()
                code = bootstrap.main(["--inputs", str(Path(self.state, "install-inputs.json"))], stream=said,
                                      runner=self.git(self.issued))
        self.assertEqual(code, 0, said.getvalue())
        self.assertNotIn("workspace     group", said.getvalue())

    def test_07R_an_installed_dev_instance_is_told_its_own_justfile(self):
        """07R (review r1): an installed instance, dev or release, is told its own start line (`instance.lifecycle`
        decides the form); only a checkout deployment, which has no selector, is told the exports."""
        said = self.pair()
        self.assertIn("\n    just --justfile " + shlex.quote(instance.layout(self.state)["justfile"]) + " start\n", said)
        self.assertNotIn("export BATON_V12_", said)
        self.assertNotIn("Start the instance:\n\n    " + shlex.quote(instance.layout(self.state)["command"]), said)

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
        self.assertEqual((kept["selection"]["reasoning_level"], kept["selection"]["template"]),
                         ("medium", "implementation-review/1"))
        # A GENUINE OLD RECEIPT: written before --reasoning-level and --template existed, it names neither.
        kept["selection"].pop("reasoning_level")
        kept["selection"].pop("template")
        place.write_text(json.dumps(kept))
        code, said = self.add("review-1", role="review", level=None, template=None)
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
        compose = (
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
        # 07U: neither composition nor a precomposed add names no template; each refusal carries itself + the flag.
        code, said = self.pool(*compose)
        self.assertEqual(code, 2, said)
        self.assertIn("there is no default. Nothing was changed.", said)
        self.assertIn(shlex.join([*compose, "--template", "<template>"])[len("compose-worker"):], said)
        self.assertFalse(os.path.exists(into))
        code, said = self.pool(*compose, "--template", "implementation-review/1")
        self.assertEqual(code, 0, said)
        add = ("add-worker", "review-doc", "--instance", self.selector, "--request-id", "doc", "--worker", into)
        code, said = self.pool(*add)
        self.assertEqual(code, 2, said)
        self.assertIn("--worker " + into + " --template '<template>'", said)
        code, said = self.pool(*add, "--template", "implementation-review/4")
        self.assertEqual(code, 2, said)
        self.assertIn(into + " was composed for implementation-review/1, not implementation-review/4", said)
        code, said = self.pool(*add, "--template", "implementation-review/1")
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
                            "implementation --account claude-team --reasoning-level medium --template implementation-review/1 "
                            "--images " + str(self.images)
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
                "implementation", "--template", "implementation-review/1", "--images", str(self.images), "--network",
                self.config["network"], "--workspace-group", str(GROUP), "--verification", "sh tests/verify.sh"]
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
                            "--model mystery-1 --reported-identity mystery-1 --template implementation-review/1 --reasoning-level medium`")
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
        # 07U: and the in-place rebuild, the one form an existing worker id takes.
        self.assertIn("rebuild it in place for a template naming no other option but --reasoning-level", said)
        self.assertIn("Rebuild impl-1: rebuild impl-1 in place for <template>\n", said)
        self.assertIn(" pool add-worker impl-1 --instance " + self.selector + " --request-id '<new-uuid>' --template "
                      "'<template>'\n", said)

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


class TheReleaseTemplate(InstalledPoolCase):
    """07U (Drift 22+33, owner ruling 2026-12-19: the template is required, no default anywhere): `pool add-worker
    --template T` composes each worker for T through the one composition `pool compose-worker --template` uses;
    `job create` names its template and refuses, before admission, one no implementation and review worker of the
    pool was composed for, naming each worker's in-place rebuild `pool add-worker W --template T`."""

    RELEASE = "implementation-review/4"

    def release_pair(self, *review_extra):
        self.registered()
        code, said = self.first(template=self.RELEASE)
        self.assertEqual(code, 0, said)
        self.first_said = said
        code, said = self.add("review-1", *review_extra, role="review", template=self.RELEASE)
        self.assertEqual(code, 0, said)

    def test_add_worker_declares_the_named_templates_outputs_for_each_role(self):
        from baton_v12.job_manager import creation, role_contract
        from tools import creation_ports
        self.release_pair()
        self.assertIn("template  " + self.RELEASE + "\n", self.first_said)
        self.assertNotIn("default_template", self.inputs())
        self.assertNotIn("default_template", self.configuration())
        contract = role_contract.contract_for(role_contract.PROPOSAL100M_TEMPLATE)
        for worker in self.configuration()["workers"]:
            # Each role's worker declares the template's own descriptors, exactly, and is bound to that template's
            # role declaration -- what `pool compose-worker --template .../4` composes.
            self.assertEqual(worker["deployment"]["input_manifest"]["outputs"], [dict(one) for one in contract["outputs"]],
                             worker["worker_id"])
            self.assertEqual(pool._template_of(worker), role_contract.PROPOSAL100M_TEMPLATE, worker["worker_id"])
        derivation = creation_ports.DeploymentDerivation(self.state)
        self.assertEqual(creation_ports.served_templates(derivation.held()["workers"]),
                         [role_contract.PROPOSAL100M_TEMPLATE])
        derived = derivation.derived()
        self.assertEqual(sorted(derived["declarations"]), ["implementation", "review"])
        self.assertEqual(creation._declared_contract(derived, role_contract.PROPOSAL100M_TEMPLATE)["template"],
                         role_contract.PROPOSAL100M_TEMPLATE)
        # AND THE ADAPTER SERVES EACH ROLE'S TURN over these declarations: `claude_agent._selected`, where an
        # earlier release's add-worker reviewer refused its first review turn (Drift 33), accepts them now.
        import claude_agent
        for worker in self.configuration()["workers"]:
            declared = worker["deployment"]["input_manifest"]["outputs"]
            owed = claude_agent.REVIEW_OUTPUTS if worker["role"] == "review" else claude_agent.IMPLEMENTATION_OUTPUTS
            produce, _absent = claude_agent._selected(declared, owed, worker["role"])
            self.assertEqual([one["name"] for one in produce], list(owed))
        legacy = [dict(contract["outputs"][0], required=True)]
        with self.assertRaises(claude_agent.DeclarationRefusal) as caught:
            claude_agent._selected(legacy, claude_agent.REVIEW_OUTPUTS, "review")
        self.assertIn("a review turn writes findings, logs and this assignment declares no findings, logs",
                      str(caught.exception))

    def test_add_worker_naming_no_template_refuses_with_itself_and_the_flag(self):
        self.registered()
        before = self.snapshot()
        code, said = self.first(template=None)
        self.assertEqual(code, 2, said)
        self.assertIn("a worker names the job template it is composed for with --template, e.g. "
                      "implementation-review/4", said)
        self.assertIn("there is no default. Nothing was changed.", said)
        self.assertIn("--template '<template>'", said)
        self.assertEqual(self.snapshot(), before)

    def test_job_create_names_its_template_and_a_bare_one_is_told_what_the_pool_serves(self):
        """(a) through the public `job create --schedule`: no --template refuses before anything is read or retained,
        carrying the same command with each template the workers serve; the carried command creates the Job."""
        from tools import cli_renames
        self.release_pair()
        held = self.argv(task="bare")
        at = held.index("--template")
        del held[at:at + 2]
        verb = held.index("create")
        argv = cli_renames.flag_user(["job", "create", "--schedule", *held[:verb], *held[verb + 1:]])
        place = argv[argv.index("--request-file") + 1]
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            code = stack_command.cli(argv)
        self.assertEqual(code, 2, said.getvalue())
        self.assertIn("`job create --schedule` names its job template with --template; there is no default. This "
                      "instance's workers serve implementation-review/4; nothing was created or scheduled", said.getvalue())
        self.assertFalse(os.path.exists(place))
        # The carried command, run exactly as shown, creates the Job (the dispatcher hands --instance=PATH, 078).
        [line] = [one for one in said.getvalue().splitlines() if one.startswith("Run exactly as shown: ")]
        words = shlex.split(line[len("Run exactly as shown: "):])
        self.assertEqual((words[0], words[1:4], words[-2:]), (stack_command.COMMAND, argv[:3], ["--template", self.RELEASE]))
        created = io.StringIO()
        with contextlib.redirect_stdout(created), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(stack_command.cli(words[1:]), 0)
        self.assertEqual(json.loads(created.getvalue())["template"]["version"],
                         "baton.v12.job-template.implementation-review/4")

    def test_the_module_command_names_its_template_too(self):
        """Review r2 C-f: the manager module run as a program (`python3 -m tools.job_manager create`) is held as the
        public commands are -- refused naming no template, carrying itself with each template the workers serve."""
        import subprocess
        import sys
        self.release_pair()
        held = self.argv(task="module")
        at = held.index("--template")
        del held[at:at + 2]
        done = subprocess.run([sys.executable, "-B", "-m", "tools.job_manager", *held], cwd=str(Path(__file__).resolve().parents[2]),
                              capture_output=True, text=True, timeout=120,
                              env=dict(os.environ, PYTHONPATH=os.pathsep.join(["src", "."]), PYTHONDONTWRITEBYTECODE="1"))
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("`python3 -m tools.job_manager` names its job template with --template; there is no default. This "
                      "instance's workers serve implementation-review/4; nothing was created or scheduled", done.stderr)
        [line] = [one for one in done.stderr.splitlines() if one.startswith("Run exactly as shown: ")]
        self.assertEqual(shlex.split(line[len("Run exactly as shown: "):])[-2:], ["--template", self.RELEASE])
        self.assertFalse(os.path.exists(held[held.index("--request-file") + 1]))

    def run_exits(self, refusal):
        """Each command a refusal carries, run once as an operator would: its one placeholder, the request id,
        filled with a new one."""
        for one in refusal.exits:
            self.assertEqual(one["fill"], ["<new-uuid>"], one)
            self.assertEqual(one["command"][:2], [stack_command.COMMAND, "pool"])
            code, said = self.pool(*[str(uuid.uuid4()) if word == "<new-uuid>" else word for word in one["command"][2:]])
            self.assertEqual(code, 0, said)

    def test_the_fit_refusal_names_every_selected_worker_of_another_template_and_its_advice_once_serves_the_retry(self):
        """(c), review r2 G3: a mixed pool -- an implementer and a reviewer composed for `/4`, a reviewer for `/3`
        -- given a `/3` Run is refused before admission naming EVERY selected worker not serving `/3`
        (implementer and reviewer alike), each with its rebuild for `/3` as data; running each once, the same
        command succeeds. Nothing is created by the refusal."""
        from tools.fresh_attempt_ports import BindingRefusal
        self.release_pair()
        code, said = self.add("review-3", role="review", template="implementation-review/3")
        self.assertEqual(code, 0, said)
        caught, _said = self.refused(BindingRefusal, task="on-3", template="implementation-review/3")
        self.assertIn("these selected workers of this pool do not serve implementation-review/3, their declared outputs "
                      "not the result it binds (implementation: 'impl-1'; review: 'review-1')", str(caught))
        self.assertEqual([one["command"][2:4] for one in caught.exits], [["add-worker", "impl-1"], ["add-worker", "review-1"]])
        self.assertEqual({tuple(one["command"][4:]) for one in caught.exits},
                         {("--instance", self.selector, "--request-id", "<new-uuid>", "--template", "implementation-review/3")})
        store, _creation = self.rows()
        self.assertEqual(store._connection.execute("SELECT COUNT(*) FROM template_jobs").fetchone()[0], 0)
        self.run_exits(caught)
        code, said = self.created(task="on-3", template="implementation-review/3")
        self.assertEqual(code, 0, said)

    def test_forty_workers_of_another_template_keep_every_rebuild_whole(self):
        """Review r2 C-d: the diagnostic is bounded, so the refusal names a capped list and carries every rebuild
        as its own whole command."""
        from tools import creation_ports
        from tools.fresh_attempt_ports import BindingRefusal
        lanes = {"implementation": [{"worker_id": "implementation-worker-with-a-long-name-%02d" % n, "role": "implementation"}
                                    for n in range(40)],
                 "review": [{"worker_id": "review-worker-with-a-long-name", "role": "review"}]}
        with self.assertRaises(BindingRefusal) as caught:
            creation_ports.unserved(lanes, "baton.v12.job-template.implementation-review/4", "/abs/instance.json")
        self.assertLess(len(str(caught.exception)), 1024)
        self.assertIn("and 32 more; review: 'review-worker-with-a-long-name'", str(caught.exception))
        self.assertEqual(len(caught.exception.exits), 41)

    def test_workers_of_an_earlier_release_serve_no_template_and_are_told_their_rebuilds(self):
        """A genuine pre-07U pool (no template on its receipts): its provider-selecting reviewer declares only
        `proposal`, which no provider adapter's review turn writes, so it serves no template, `/1` included; a
        `/4` Run names both rebuilds."""
        from tools import creation_ports
        from tools.fresh_attempt_ports import BindingRefusal
        self.registered()
        with self.before_07u():
            self.assertEqual(self.first(template=None)[0], 0)
            self.assertEqual(self.add("review-1", role="review", template=None)[0], 0)
        workers = creation_ports.DeploymentDerivation(self.state).held()["workers"]
        self.assertEqual(creation_ports.served_templates(workers), [])
        caught, _said = self.refused(BindingRefusal, task="legacy-4", template=self.RELEASE)
        self.assertEqual([one["command"][2:4] for one in caught.exits], [["add-worker", "impl-1"], ["add-worker", "review-1"]])

    def test_the_guides_rebuild_block_keeps_every_selection_and_the_routing(self):
        """07U item 3 and the routing concern: earlier-release workers (composed for `/1`) -- one on a non-default
        network and one on an explicit image -- under an EXPLICIT native handoff routing are rebuilt by INSTALL.md's
        block, PASTED into bash with the installed command recording each call; each recorded call is then run by
        the real `pool.main`, in order. Every selection and the routing are unchanged; the template is `/4`."""
        from baton_v12.job_manager import role_contract
        self.registered()
        record = self.write_images()["providers"]["claude"]
        marker = os.path.join(self.root, "marker.json")
        Path(marker).write_text(json.dumps(record["marker"]))
        with self.before_07u():
            self.assertEqual(self.first(template=None)[0], 0)
            code, said = self.add("review-1", "--network", "team-net", role="review", template=None)
            self.assertEqual(code, 0, said)
            code, said = self.add("review-2", "--image-reference", "team/review:7", "--image-digest", "sha256:" + "7" * 64,
                                  "--cli-build", "2.1.300", "--verifier-layout", marker, role="review", template=None)
            self.assertEqual(code, 0, said)
        document = self.inputs()
        routing = {"reviewer": "worker.review-2", "decision_recipient": "team.lead"}
        document["native_handoff_routing"] = routing
        Path(self.state, "install-inputs.json").write_text(json.dumps(document))
        before = {one["worker_id"]: one for one in self.inputs()["workers"]}
        self.assertEqual({w: pool._template_of(one) for w, one in before.items()},
                         dict.fromkeys(before, "baton.v12.job-template.implementation-review/1"))
        for _paste in range(2):  # pasted again as is: the same calls
            calls = self.rebuilt_by_the_guide()
            self.assertEqual([one[:3] + one[-2:] for one in calls[:-1]],
                             [["pool", "add-worker", w, "--template", self.RELEASE] for w in ("impl-1", "review-1", "review-2")])
        after = {one["worker_id"]: one for one in self.inputs()["workers"]}
        self.assertEqual(list(after), list(before))
        contract = role_contract.contract_for(role_contract.PROPOSAL100M_TEMPLATE)
        for worker_id, worker in after.items():
            self.assertEqual(pool._template_of(worker), role_contract.PROPOSAL100M_TEMPLATE)
            self.assertEqual(worker["deployment"]["input_manifest"]["outputs"], [dict(one) for one in contract["outputs"]])
            self.assertEqual((worker["role"], worker["participant"]), (before[worker_id]["role"], before[worker_id]["participant"]))
            for member in ("credential_profile", "image_digest", "network", "workspace_group", "task_document",
                           "verifier_layout", "credential_sources"):
                self.assertEqual(worker["deployment"].get(member), before[worker_id]["deployment"].get(member), member)
            for member in ("selection",):
                self.assertEqual(worker["deployment"]["provider_contract"][member],
                                 before[worker_id]["deployment"]["provider_contract"][member])
            self.assertEqual(worker["deployment"]["provider_contract"]["runtime_profile"]["image_reference"],
                             before[worker_id]["deployment"]["provider_contract"]["runtime_profile"]["image_reference"])
        self.assertEqual(after["review-1"]["deployment"]["network"], "team-net")
        self.assertEqual(after["review-2"]["deployment"]["image_digest"], "sha256:" + "7" * 64)
        self.assertEqual(after["review-2"]["deployment"]["provider_contract"]["runtime_profile"]["image_reference"],
                         "team/review:7")
        self.assertEqual(self.inputs()["native_handoff_routing"], routing)


class _RoleOwedOutputs:
    """A scripted agent that writes only what its role owes and answers every other declaration
    `missing-optional` (a shared Job's declarations name both roles' outputs, all optional)."""

    def __init__(self, inner, owed, label=None, claims=None):
        self._inner, self._owed, self._label, self._claims = inner, owed, label, claims or {}

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def work(self, seen, declared):
        from baton_v12 import provider_policy
        answered = self._inner.work(seen, [one for one in declared if one["name"] in self._owed])
        present = [dict(one, result_metadata=dict(one["result_metadata"], **self._claims.get(one["name"], {})))
                   for one in answered["outputs"]]
        if self._label is not None:
            # THE ONE EXECUTION-CONTEXT LABEL a provider-selecting turn records (`claude_agent` writes it on its
            # result); the host recomputes it from the admitted adapter and role and compares.
            present = [dict(present[0], result_metadata=dict(present[0]["result_metadata"],
                                                             **{provider_policy.LABEL_SCHEMA: self._label}))] + present[1:]
        others = [{"name": one["name"], "status": "missing-optional", "result_metadata": {}}
                  for one in declared if one["name"] not in self._owed]
        return dict(answered, outputs=present + others)


class APoolBuiltOnlyWithAddWorkerRunsAJob(InstalledPoolCase, connected_startup.ConnectedStartupCase):
    """07U item 4: one implementer and one reviewer added ONLY with `pool add-worker --template
    implementation-review/4`, then `job create --template implementation-review/4`, served by the pool's own reconcile/sweep loop
    through an implementation turn and a review turn to an accepted, reviewed candidate.

    SIMULATED, AND SAID SO (`test_connected_startup`'s seams): the engine is `_ConcurrentEngine`, the provider is
    `scripted_agent.ScriptedAgent` inside the real `baton_worker.serve_exchange`, the checkpoint profile is
    `test_review_driver.Profile`, and version control is refused. The admission owners, stores, ending and verdict
    reader are the real ones."""

    label = None

    def producing_agent(self):
        """The producer writes the candidate and, on a handoff-capable template, declares on its `handoff` output
        that this invocation is a final submission (what `claude_agent` declares)."""
        from baton_v12 import native_handoff
        from baton_v12.job_manager import role_contract
        final = {native_handoff.HANDOFF_SCHEMA: {"schema": native_handoff.HANDOFF_SCHEMA, "kind": native_handoff.FINAL_KIND}}
        return _RoleOwedOutputs(super().producing_agent(), {role_contract.CANDIDATE_OUTPUT, role_contract.HANDOFF_OUTPUT},
                                self.label, {role_contract.HANDOFF_OUTPUT: final})

    def reviewing_agent(self, evidence, verdict="accepted"):
        from baton_v12.job_manager import review_driver
        return _RoleOwedOutputs(super().reviewing_agent(evidence, verdict),
                                {review_driver.FINDINGS_OUTPUT, review_driver.LOGS_OUTPUT}, self.label)

    def turn(self, held, role, attempt_id, job_id):
        """`test_connected_startup`'s turn, adopting the launch document a provider-selecting worker (every
        `pool add-worker` worker) is delivered: the same document with the worker's own provider delivery."""
        from baton_v12 import provider_policy
        from tools import single_worker
        worker = self.worker_of(held["composed"], role)
        selection = worker._provider_delivery(self.stage_of(held, job_id, role))
        self.assertIsNotNone(selection)
        self.label = provider_policy.context_record(selection["contract"]["adapter"], role)
        if role == "review" and self._judging is not None:
            self._judging._label = self.label
        adopt = functools.partial(single_worker.launch.adopt, provider_selection=selection)
        try:
            with mock.patch.object(single_worker.launch, "adopt", adopt):
                return super().turn(held, role, attempt_id, job_id)
        finally:
            self.label = None

    def owner_accepts_unconfirmed_attribution(self, held, attempt_id):
        """A scripted provider reports no model and no execution-context label, so a provider-selecting worker's
        ending holds on attribution; the owner's supported acceptance (02P, `model_attribution.accept_unconfirmed`)
        lets it proceed, exactly as for a real turn whose model use is unconfirmed. SAID, not hidden: this stands
        in for the attribution a real `claude_agent` turn records."""
        from baton_v12.worker_manager import model_attribution
        self.ticked(held, rounds=3)
        account = model_attribution.acceptable_hold(held["control"], attempt_id)
        self.assertIsNotNone(account, model_attribution.diagnostic_of(held["control"], attempt_id))
        model_attribution.accept_unconfirmed(held["control"], attempt_id, operation_id="accept-" + attempt_id,
                                             actor=self.inputs()["owner_participant"])

    def served(self, template, task):
        """A Job on `template`, created with the real command over this instance's pool, and the serving loop
        adopted: (held, job_id), the stores and the composition the turns run in."""
        from baton_v12.authority import Authority
        from baton_v12.job_manager import JobStore
        from baton_v12.worker_manager import ControlStore
        from tests.job_manager import fixtures
        from tests.tools import test_stage_execution as execution
        from tools import job_manager
        authority = Authority.open(self.owned["authority_store"], expected_authority_uuid=self.owned["authority_uuid"])
        try:
            authority.set_policy("canonical_target", self.BASE)
        finally:
            authority.dispose()
        jobs = JobStore.open(self.owned["job_store"], authority_uuid=self.owned["authority_uuid"],
                             incarnation="serving-1", clock=lambda: fixtures.NOW)
        self.addCleanup(jobs.close)
        control = ControlStore.open(self.owned["control_store"], incarnation="manager-serving",
                                    clock=lambda: fixtures.NOW)
        self.addCleanup(control.close)
        self.engine = execution._ConcurrentEngine()
        held = {"jobs": jobs, "control": control, "composed": None, "configured": None}
        self.addCleanup(lambda: held["composed"] and held["composed"].close())
        said = io.StringIO()
        self.assertEqual(job_manager.main(self.argv(task=task, statement="Run on the release template.",
                                                    template=template), stream=said), 0, said.getvalue())
        job_id = json.loads(said.getvalue())["job_id"]
        version, resolution = jobs._connection.execute(
            "SELECT template_version, resolution FROM template_jobs WHERE job_id = ?", (job_id,)).fetchone()
        from baton_v12.job_manager import templates
        self.assertEqual((templates.short_name(version), json.loads(resolution)["template"]["origin"]), (template, "request"))
        self.adopted(held)
        return held, job_id

    def grouped(self):
        """THE MANAGER HOLDS THE WORKSPACE GROUP for real (as the implementation-only pool case above)."""
        supplementary = [gid for gid in os.getgroups() if gid not in (0, os.getgid())]
        return (contextlib.nullcontext() if supplementary else mock.patch.object(pool_apply, "_group", int)), \
            str((supplementary or [os.getgid()])[0])

    def test_one_job_on_the_release_template_reaches_a_reviewed_candidate(self):
        from baton_v12.job_manager import review_driver
        from baton_v12.worker_manager import review_cycles
        self.registered()
        held_group, group = self.grouped()
        with held_group:
            code, said = self.add("impl-1", "--images", str(self.images), "--network", self.config["network"],
                                  "--workspace-group", group, "--verification", "true", template="implementation-review/4")
            self.assertEqual(code, 0, said)
            code, said = self.add("review-1", role="review", template="implementation-review/4")
            self.assertEqual(code, 0, said)
        held, job_id = self.served("implementation-review/4", "add-worker-run")
        control = held["control"]
        stage = self.driven(held, job_id)
        self.assertEqual(self.turn(held, "implementation", stage["attempt_id"], job_id), 0)
        self.assertEqual(len(self.produced), 1)
        self.owner_accepts_unconfirmed_attribution(held, stage["attempt_id"])
        review = self.driven(held, job_id, kind="review")
        worker = self.worker_of(held["composed"], "review")
        attachment = review_cycles.review_for_attempt(
            control, attempt_id=review["attempt_id"], generation=worker.stage.deployment.generation_of(review["attempt_id"]))
        checkpoint = review_cycles.checkpoint_of(control, attachment["checkpoint_id"])
        self._judging = self.reviewing_agent(checkpoint["evidence"])
        self.assertEqual(self.turn(held, "review", review["attempt_id"], job_id), 0)
        self._judging = None
        self.owner_accepts_unconfirmed_attribution(held, review["attempt_id"])
        self.ticked(held)
        verdict = review_driver.review_verdict_from_result(control, attachment_id=attachment["attachment_id"])
        self.assertEqual(verdict["verdict"], "accepted")
        for member in ("base", "head", "tree"):
            self.assertEqual(verdict[member], checkpoint["evidence"][member], member)
        states = self.states(held, job_id)
        self.assertEqual(states["implementation"], "completed", states)
        self.assertEqual(states["review"], "completed", states)
        participants = dict(control._connection.execute(
            "SELECT runtime_attempt_id, assignment_participant FROM attempts").fetchall())
        self.assertEqual((participants[stage["attempt_id"]], participants[review["attempt_id"]]),
                         ("worker.impl-1", "worker.review-1"))


    def test_a_pre_07u_pool_rebuilt_by_the_guide_runs_a_4_job_to_its_first_provider_turn(self):
        """Review r2 G2: a PRE-07U pool -- receipts naming no template, no native handoff routing, its workers bound
        to a repository record through an explicit checkout (a pool's workers share one record binding) -- is upgraded by INSTALL.md's rebuild loop alone. Each
        worker comes out exactly as `pool add-worker --template implementation-review/4` with its selections makes
        it, the routing `pool add-worker` gives a pool naming none included, and its record binding kept; a `/4`
        Job is then served through preparation to its first provider turn (scripted provider)."""
        import hashlib
        self.registered()
        held_group, group = self.grouped()
        record = Path(self.state, pool_apply.RECORD_DIRECTORY)  # the repository record the old workers were bound to
        record.mkdir(parents=True, exist_ok=True)
        (record / "FINDING.md").write_text("# Pool record\n")
        (record / "PLAN.md").write_text("# Plan\n")
        with held_group, self.before_07u():
            code, said = self.add("impl-1", "--images", str(self.images), "--network", self.config["network"],
                                  "--workspace-group", group, "--verification", "true", "--record", pool_apply.RECORD_DIRECTORY,
                                  "--checkout", self.state, template=None)
            self.assertEqual(code, 0, said)
            code, said = self.add("review-1", "--record", pool_apply.RECORD_DIRECTORY, "--checkout", self.state,
                                  role="review", template=None)
            self.assertEqual(code, 0, said)
        for request in ("add-impl-1", "add-review-1"):
            receipt = Path(self.state, "config", "pool-requests", hashlib.sha256(request.encode()).hexdigest() + ".json")
            self.assertNotIn("template", json.loads(receipt.read_text())["selection"])
        self.assertNotIn("native_handoff_routing", self.inputs())
        bound = {one["worker_id"]: one["deployment"]["input_manifest"]["record_binding"] for one in self.inputs()["workers"]}
        self.assertEqual({one["root"] for one in bound.values()}, {"baton-repository"})
        with held_group:
            calls = self.rebuilt_by_the_guide()
        self.assertEqual([one[2] for one in calls[:-1]], ["impl-1", "review-1"])
        self.assertEqual(self.inputs()["native_handoff_routing"],
                         {"reviewer": "worker.review-1", "decision_recipient": self.inputs()["owner_participant"]})
        for worker in self.inputs()["workers"]:
            self.assertEqual(pool.composed_for(worker), "baton.v12.job-template.implementation-review/4")
            self.assertEqual(worker["deployment"]["input_manifest"]["record_binding"], bound[worker["worker_id"]])
        held, job_id = self.served("implementation-review/4", "pre-07u-run")
        stage = self.driven(held, job_id)
        self.assertEqual(self.turn(held, "implementation", stage["attempt_id"], job_id), 0)
        self.assertEqual(len(self.produced), 1)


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


class SetVerification(InstalledPoolCase):
    """07Y (Drift P8): `pool set-verification` changes the instance's default verification for Jobs created
    afterwards; earlier Jobs keep theirs. config/pool.json names the default task document (the seed a future first
    worker shares); a change writes a new content-named document, records it as the seed first, then the bootstrap
    repeat recomposes every worker sharing the default onto it. Nothing is deleted, a repeat with nothing to do
    changes nothing, and the same command converges from any interrupted step."""

    def default(self):
        place, _raw, task, settled = pool_apply._default_task(pool_apply.Instance(self.selector))
        return place, task["verification"], settled

    def set(self, *command):
        return self.pool("set-verification", "--instance", self.selector, *command)

    def job_task(self, job_id):
        store, creation = self.rows()
        return json.loads(creation.job_task_of(store, job_id))

    def fixes(self, said):
        """The argv every printed command line runs (each rendered by the shared renderer)."""
        from tools import job_observation
        return [shlex.split(job_observation.split_command_fact(line)[1]) for line in said.splitlines()
                if job_observation.is_command_fact(line)]

    def set_argv(self, command, selector=None):
        from tools import command_errors
        return command_errors.installed_argv(["pool", "set-verification", "--instance", selector or self.selector,
                                              command])

    def ids(self, document):
        return sorted(one["worker_id"] for one in document["workers"])

    def assert_consistent(self, words, ids=("impl-1", "review-1"), job="after"):
        """Every surface agrees: show, the seed, every worker of both documents, pool check and a new Job's task."""
        place, verification, settled = self.default()
        self.assertEqual((verification, settled), (words, True))
        self.assertEqual(json.loads(Path(self.state, "config", pool_apply.SETTINGS).read_text())["task_document"],
                         str(place))
        for document in (self.inputs(), self.configuration()):
            self.assertEqual(self.ids(document), sorted(ids))
            for worker in document["workers"]:
                self.assertEqual(worker["deployment"]["task_document"], str(place), worker["worker_id"])
        code, said = self.set()
        self.assertEqual(code, 0, said)
        self.assertIn("verification " + shlex.join(words) + " (" + str(place) + ")", said)
        if ids:
            code, said = self.pool("check", "--instance", self.selector)
            self.assertEqual(code, 0, said)
            self.assertIn("pool check: " + str(len(ids)) + " workers", said)
            self.assertEqual(self.job_task(self.answered(task=job)["job_id"])["verification"], words)

    def test_a_new_job_carries_the_new_default_and_an_earlier_job_keeps_its_own(self):
        self.pair()
        first = Path(self.state, "config", "task.json")
        earlier = self.answered(task="before")["job_id"]
        self.assertEqual(self.job_task(earlier)["verification"], ["sh", "tests/verify.sh"])
        code, said = self.set("sh tests/verify.sh --strict")
        self.assertEqual(code, 0, said)
        self.assertIn("verification sh tests/verify.sh --strict is the default for Jobs created from now on", said)
        self.assertIn("generation " + str(self.inputs()["pool_generation"]) + "\n", said)
        self.assertIn(pool_apply._exits(("check", ["pool", "check", "--instance", self.selector], "x"))[0]["command"],
                      self.fixes(said))
        place, _words, _settled = self.default()
        # A NEW DOCUMENT UNDER ITS CONTENT'S NAME; the first one is kept, never edited.
        self.assertEqual(place.parent, first.parent)
        self.assertTrue(place.name.startswith("task-"))
        self.assertEqual(json.loads(first.read_text())["verification"], ["sh", "tests/verify.sh"])
        from baton_v12.contracts import digest_of_bytes
        for document in (self.inputs(), self.configuration()):
            for worker in document["workers"]:
                self.assertEqual(worker["deployment"]["input_manifest"]["human_contract"]["content_digest"],
                                 digest_of_bytes(place.read_bytes()), worker["worker_id"])
        self.assert_consistent(["sh", "tests/verify.sh", "--strict"])
        self.assertEqual(self.job_task(earlier)["verification"], ["sh", "tests/verify.sh"])
        # A WORKER ADDED LATER FOLLOWS THE DEFAULT, and a second change moves every worker again.
        code, said = self.add("impl-2")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.inputs()["workers"][-1]["deployment"]["task_document"], str(place))
        code, said = self.set("true")
        self.assertEqual(code, 0, said)
        self.assertTrue(place.exists())
        self.assert_consistent(["true"], ids=("impl-1", "review-1", "impl-2"), job="again")

    def test_the_same_command_again_is_unchanged_raises_no_generation_even_while_serving(self):
        self.pair()
        before = self.snapshot(), self.default()
        with mock.patch.object(stack, "ownership", lambda record: stack.LIVE):
            code, said = self.set("sh  tests/verify.sh")
        self.assertEqual(code, 0, said)
        self.assertIn("is already this instance's default; unchanged", said)
        self.assertEqual((self.snapshot(), self.default()), before)

    def test_removing_every_worker_keeps_the_default_as_the_seed(self):
        self.pair()
        self.assertEqual(self.set("make check")[0], 0)
        for worker_id in ("review-1", "impl-1"):
            code, said = self.pool("remove-worker", worker_id, "--instance", self.selector, "--request-id", "rm-" + worker_id)
            self.assertEqual(code, 0, said)
        self.assert_consistent(["make", "check"], ids=())
        # AN EMPTY POOL CHANGES ONLY ITS SEED: no repeat, no generation.
        generation, inputs = self.inputs()["pool_generation"], self.inputs()
        code, said = self.set("make test")
        self.assertEqual(code, 0, said)
        self.assertIn("workers   unchanged; no pool generation was raised", said)
        self.assertEqual(self.inputs(), inputs)
        self.assertEqual(self.inputs()["pool_generation"], generation)
        self.assert_consistent(["make", "test"], ids=())
        # THE NEXT FIRST WORKER SHARES THE SEED, without naming --verification.
        for worker_id, role in (("impl-3", "implementation"), ("review-3", "review")):
            code, said = self.add(worker_id, role=role)
            self.assertEqual(code, 0, said)
        self.assert_consistent(["make", "test"], ids=("impl-3", "review-3"))

    def test_a_precomposed_worker_sharing_the_task_follows_the_default(self):
        """C-b: `add-worker --worker DOC` whose task is the instance's but for its verification is recomposed onto
        the default document, never reinstalling the command it was composed with."""
        self.pair()
        composed = json.loads(json.dumps(self.inputs()["workers"][0]))
        self.assertEqual(self.pool("remove-worker", "impl-1", "--instance", self.selector, "--request-id", "rm")[0], 0)
        self.assertEqual(self.set("make check")[0], 0)
        doc = Path(self.root, "impl-1.json")
        doc.write_text(json.dumps(composed))
        code, said = self.pool("add-worker", "impl-1", "--instance", self.selector, "--request-id", "again",
                               "--worker", str(doc), "--template", "implementation-review/1")
        self.assertEqual(code, 0, said)
        self.assert_consistent(["make", "check"])

    def deployment_only(self):
        """Every worker as `compose-worker --admit` leaves it: in the deployment, not in the install document."""
        document = self.inputs()
        Path(self.state, "install-inputs.json").write_text(json.dumps(dict(document, workers=[])))

    def test_a_worker_only_in_the_deployment_is_not_settled_and_is_carried(self):
        """C-a: show, add-worker and remove-worker name the settling command; it carries both workers."""
        self.pair()
        self.deployment_only()
        self.assertEqual(self.default()[1:], (["sh", "tests/verify.sh"], False))
        for code, said in (self.set(), self.add("impl-2"),
                           self.pool("remove-worker", "impl-1", "--instance", self.selector, "--request-id", "rm")):
            self.assertEqual(code, 2, said)
            self.assertIn("have not settled", said)
            self.assertEqual(self.fixes(said), [self.set_argv("sh tests/verify.sh")])
        code, said = self.set("sh tests/verify.sh")
        self.assertEqual(code, 0, said)
        self.assert_consistent(["sh", "tests/verify.sh"])
        self.assertEqual(self.add("impl-2")[0], 0)
        self.assertEqual(self.ids(self.inputs()), ["impl-1", "impl-2", "review-1"])

    def interrupted(self, target, name, when, *, prepare=None):
        """The change to `make check`, stopped by `OSError` where `when` says."""
        original = getattr(target, name)

        def stopping(*operands, **named):
            if when(*operands):
                raise OSError("interrupted")
            return original(*operands, **named)
        self.pair()
        if prepare:
            prepare()
        with mock.patch.object(target, name, stopping):
            try:
                code, said = self.set("make check")
            except OSError:
                code, said = None, ""
        self.assertNotEqual(code, 0, said)

    def converges(self, settled):
        place, words, now = self.default()
        self.assertEqual((words, now), (["make", "check"], settled))     # the seed is recorded first
        if not settled:
            # SHOW, ADD-WORKER AND REMOVE-WORKER NAME THE SAME COMMAND THAT FINISHES IT.
            for code, said in (self.set(), self.add("impl-2"),
                               self.pool("remove-worker", "review-1", "--instance", self.selector, "--request-id", "rm")):
                self.assertEqual(code, 2, said)
                self.assertIn("have not settled", said)
                self.assertEqual(self.fixes(said), [self.set_argv("make check")])
        code, said = self.set("make check")
        self.assertEqual(code, 0, said)
        self.assert_consistent(["make", "check"])
        self.assertEqual(self.add("impl-2")[0], 0)
        self.assertEqual(self.ids(self.inputs()), ["impl-1", "impl-2", "review-1"])
        self.assert_consistent(["make", "check"], ids=("impl-1", "impl-2", "review-1"), job="later")

    def test_a_change_stopped_before_its_repeat_converges(self):
        self.interrupted(pool_apply, "_applied", lambda *operands: True)
        self.converges(settled=False)

    def test_a_change_stopped_between_the_deployment_and_the_install_document_converges(self):
        self.interrupted(bootstrap, "_publish", lambda place, *rest: Path(place).name == "install-inputs.json")
        self.converges(settled=False)

    def test_a_deployment_only_pool_stopped_after_the_deployment_converges_with_every_worker(self):
        self.interrupted(bootstrap, "_publish", lambda place, *rest: Path(place).name == "install-inputs.json",
                         prepare=self.deployment_only)
        self.assertEqual(self.inputs()["workers"], [])
        self.converges(settled=False)

    def test_a_change_stopped_at_the_recording_step_converges(self):
        self.interrupted(bootstrap, "record_after_repeat", lambda *operands: True)
        self.converges(settled=True)

    def test_every_refusal_carries_a_complete_fix_that_survives_a_spaced_selector(self):
        """Q: each refusal of set-verification prints its commands as argv, rendered by the shared renderer; with a
        selector holding a space each splits back to the exact words, and nothing changes."""
        spaced = "/srv/a b/instance.json"
        made = pool_apply.Instance.__init__

        def named(held, selector):
            made(held, selector)
            held.selector = spaced
        patched = mock.patch.object(pool_apply.Instance, "__init__", named)
        with patched:
            for command in ("true", None):
                said = self.assert_refused(self.set(*([command] if command else [])), "no default verification yet")
                fix, = self.fixes(said)
                self.assertNotIn("...", fix)
                for operand in ("--images", "--network", "--workspace-group", "--verification", "--model"):
                    self.assertIn(operand, fix)
                self.assertEqual(fix[fix.index("--instance") + 1], spaced)
        self.pair()
        before = self.snapshot(), sorted(Path(self.state, "config").iterdir())
        with patched:
            for empty in ("", "  ", "'unbalanced"):
                said = self.assert_refused(self.set(empty), "CMD names a command")
                self.assertEqual(self.fixes(said), [self.set_argv("git diff --check", spaced)])
            with mock.patch.object(stack, "ownership", lambda record: stack.LIVE):
                said = self.assert_refused(self.set("true"), "is live")
                from tools import command_errors
                self.assertEqual(self.fixes(said), [command_errors.installed_argv(["instance", verb, "--instance", spaced])
                                                    for verb in ("stop", "start")])
        # A PENDING UPGRADE (the publication guard) names its retry with every operand its intent recorded.
        destination = Path(instance.read(self.selector)["destination"])
        for name, intent, wanted in (
                ("worker-image-upgrade.json", {"selection": {"worker": "impl-1", "from_image": "sha256:" + "1" * 64,
                                                             "image": "sha256:" + "3" * 64, "cli_build": "2.1.248",
                                                             "source": "/srv/v12 src"}},
                 ["upgrade-image", "--instance", self.selector, "--worker-id", "impl-1", "--from-image",
                  "sha256:" + "1" * 64, "--image", "sha256:" + "3" * 64, "--cli-build", "2.1.248", "--source",
                  "/srv/v12 src"]),
                ("pool-policy-transition.json", {"selection": {"operation": "op-1", "expected_configuration": "e" * 64}},
                 ["transition-policy", "--instance", self.selector, "--request-id", "op-1", "--expected-configuration",
                  "e" * 64])):
            pending = destination / name
            pending.write_text(json.dumps(intent))
            said = self.assert_refused(self.set("true"), "before publishing configuration")
            fix, = self.fixes(said)
            self.assertEqual(fix[fix.index("pool") + 1:], wanted)
            pending.unlink()
        self.assertEqual((self.snapshot(), sorted(Path(self.state, "config").iterdir())), before)

    def assert_refused(self, result, *needles):
        code, said = result
        self.assertEqual(code, 2, said)
        self.assertIn("Nothing was changed.", said)
        for needle in needles:
            self.assertIn(needle, said)
        return said

    def test_add_worker_with_another_verification_names_set_verification(self):
        self.pair()
        code, said = self.add("impl-2", "--verification", "make check")
        self.assertEqual(code, 2, said)
        self.assertIn("default verification is sh tests/verify.sh", said)
        self.assertEqual(self.fixes(said), [self.set_argv("make check")])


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
        # 07U: and no template: every worker and every Run names its own.
        self.assertNotIn("default_template", document)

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
                                               "claude-sonnet-5-5", "--template", "implementation-review/1", "--images",
                                               str(self.images), "--network",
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
                "--verification", "sh tests/verify.sh", "--template", "implementation-review/1", "--", "impl-1"]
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
                               "--worker", str(Path(self.state, "worker.json")), "--reasoning-level", "high",
                               "--template", "implementation-review/1")
        self.assertNotEqual(code, 0)
        self.assertIn("--reasoning-level composes a worker, and --worker", said)
        # 05Q review r2: the one complete command is printed; the recomposition has none, and says so.
        self.assertIn("pool add-worker impl-1 --instance " + self.selector + ' --request-id "$(uuidgen)" --worker '
                      + str(Path(self.state, "worker.json")) + " --template implementation-review/1", said)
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
                      + " pool add-worker " + worker_id + replace + "'<add-request-id>' --worker '<into>' --template implementation-review/1`",
                      said)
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
