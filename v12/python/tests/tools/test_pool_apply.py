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
import re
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


def filled_template(case, hint, values):
    """080 (review r2 C-e): a printed template command, with ONLY the words its label names replaced by `values`,
    parses under the installed router (no argparse exit 2) and its Job word resolves (`item_selector.job`)."""
    from types import SimpleNamespace
    from tests.tools import test_terminal_job_archive
    from tools import item_selector, job_observation
    start = hint.index(job_observation.TEMPLATE_FACT)
    label, command = job_observation.split_command_fact(hint[start:])
    named = label[len(job_observation.TEMPLATE_FACT):-1].split(" and ")
    argv = [values[word] if word in named else word for word in shlex.split(command[1:command.index("`", 1)])]
    case.assertEqual([word for word in argv if word.startswith("<")], [], hint)
    test_terminal_job_archive.RefusalCommandsParse("test_every_named_command_parses_through_the_release_router").parses(shlex.join(argv))
    held = SimpleNamespace(authority_uuid="0" * 32, resolve_work=lambda value: value, work_display_id=lambda work: work,
                           job_runs=lambda work: {"revision": 1, "selected_job_id": None, "acting_job_id": None})
    item_selector.job(held, argv[argv.index("schedule") + 1])
    return argv


class NoLiveProviderCli(unittest.TestCase):
    def test_every_test_here_runs_behind_refusing_provider_cli_stand_ins(self):
        """06Q: no test in this module can reach a real `claude` or `codex` login."""
        assert_provider_cli_guarded(self)


def printed_commands(said):
    """The argv every printed command line runs (each rendered by the shared renderer); `test_tier_map` reads it too."""
    from tools import job_observation
    return [shlex.split(job_observation.split_command_fact(line)[1]) for line in said.splitlines()
            if job_observation.is_command_fact(line)]


def fresh_ids(text):
    """07Z: `text` with every request id a printed retry generated (a fresh UUID) as `<fresh>`."""
    return re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", "<fresh>", text)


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

    def fixes(self, said):
        return printed_commands(said)

    def run_printed(self, argv):
        """07Z (review r1, C-b): EXECUTE a printed `pool` retry exactly as printed (its installed executable aside)."""
        from tools import command_errors
        self.assertEqual(argv[0], command_errors.installed_argv([])[0])
        self.assertEqual(argv[1], "pool")
        return self.pool(*argv[2:])

    def compose_review_doc(self, into):
        """The `pool compose-worker` operands (no --template) writing review worker `review-doc` to `into`, for this
        instance once its first worker is added."""
        record = self.write_images()["providers"]["claude"]
        marker = os.path.join(self.root, "marker.json")
        Path(marker).write_text(json.dumps(record["marker"]))
        return (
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

    def know_mystery(self):
        """Writes this instance's model catalog overlay, which knows the `mystery-*` models; returns its path."""
        from baton_v12.job_manager import model_catalog
        overlay = Path(model_catalog.overlay_path(self.state))
        overlay.parent.mkdir(parents=True, exist_ok=True)
        overlay.write_text(json.dumps({"schema": model_catalog.SCHEMA, "models": [
            {"pattern": "mystery-*", "vendor": "anthropic", "family": "mystery", "tier": 2, "fitted_for": []}]}))
        return overlay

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
        template is named (its receipt names none), keeping no native handoff routing and printing no `template`
        line (080, review r3 G4: a genuine 07R receipt holds none, `old_lines`) -- so the pool, its receipts and its
        install document are what a pre-07U instance holds."""
        from baton_v12.job_manager import templates
        stack_ = contextlib.ExitStack()
        stack_.enter_context(mock.patch.object(pool, "named_template", lambda name: templates.version_named(name)
                                               if name else pool.TEMPLATE_VERSION))
        stack_.enter_context(mock.patch.object(pool_apply, "_routed", lambda document, amended: None))
        stack_.enter_context(mock.patch.object(account_command._Tee, "lines",
                                               lambda tee, real=account_command._Tee.lines: old_lines(real(tee))))
        return stack_

    def rebuilt_by_the_guide(self, checkout=None):
        """INSTALL.md's "Rebuild workers for a template" block, PASTED into bash with the installed command
        recording each call; each recorded call is then run by the real `pool.main`, in order. Answers the calls.
        080: `checkout` is the one the guide says to set for workers bound to a repository record."""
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
            setup += 'checkout="%s"\n' % checkout if checkout else ""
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
        self.registered()
        with self.before_07u():  # 080 (review r1 item 10): the historical fixture, as an earlier release wrote it
            self.assertEqual(self.first(template=None)[0], 0)
            code, said = self.add("review-1", role="review", template=None)
            self.assertEqual(code, 0, said)
        before = self.snapshot()
        place = Path(self.state, "config", "pool-requests", hashlib.sha256(b"add-review-1").hexdigest() + ".json")
        kept = json.loads(place.read_text())
        # A GENUINE OLD RECEIPT (40c61001d): written before --reasoning-level and --template existed, it names
        # neither; its own lines are the four that release printed, after the repeat's -- no template, no routing.
        self.assertEqual(kept["selection"].pop("reasoning_level"), "medium")
        self.assertNotIn("template", kept["selection"])
        self.assertEqual(set(kept), {"schema", "request_id", "selection", "code", "lines"})
        self.assertEqual((kept["request_id"], kept["code"]), ("add-review-1", 0))
        at = next(index for index, one in enumerate(kept["lines"]) if one.startswith("added     "))
        self.assertEqual([one.split()[0] for one in kept["lines"][at:]], ["added", "image", "task", "generation"])
        self.assertEqual(kept["lines"][at], "added     review-1 (review, participant worker.review-1)")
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
        compose = self.compose_review_doc(into)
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
            self.assertIn(needle, fresh_ids(said))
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
            # 07Z (07R review r5): the instance's own lifecycle commands, by its channel (this one is dev).
            held = instance.read(self.selector)
            for verb in ("stop", "start"):
                self.assert_refused(self.first(), "is live", instance.lifecycle(
                    instance.layout(held["destination"]), verb, instance.channel(held), held.get("identity"),
                    self.selector))

    def test_the_first_worker_names_verification_network_and_images(self):
        self.registered()
        self.assert_refused(self.add("impl-1", "--images", str(self.images), "--network", "n",
                                     "--workspace-group", GROUP), "--verification")
        self.assert_refused(self.add("impl-1", "--images", str(self.images), "--verification", "true"),
                            "--network", "--workspace-group")
        self.assert_refused(self.add("impl-1", "--network", "n", "--workspace-group", GROUP, "--verification",
                                     "true"), " pool install-images --request-id <fresh> --state '<dir>'", "--images")

    def test_an_image_record_of_another_release_refuses(self):
        self.registered()
        shipped = Path(self.state, "distro", worker_image_install.RECORD)
        shipped.write_text(json.dumps(worker_image_install.released(self.write_images(context="d" * 64))))
        self.write_images()
        self.assert_refused(self.first(), "this instance's runtime was released with dddddddddddddddd",
                            " pool install-images --request-id <fresh>")

    def test_a_missing_or_unbuilt_record_names_install_images(self):
        self.registered()
        (self.images / worker_image_install.RECORD).unlink()
        self.assert_refused(self.first(), "there is no worker-image record at",
                            " pool install-images --request-id <fresh> --state " + str(self.images))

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
        printed = []
        for _ in range(2):
            code, said = self.first("--model", "mystery-1", "--reported-identity", "mystery-1")
            self.assert_refused((code, said), "model 'mystery-1' is not in the model catalog",
                                "add an entry for 'mystery-1' to this instance's model catalog overlay " + str(overlay),
                                # 05Q review r2: the complete command, not "rerun this command"; 07Z: as an exit.
                                "then run the command below", "again: add the worker once the catalog knows its model")
            printed += self.fixes(said)
        self.assertEqual(self.inputs().get("workers") or [], [])
        self.assertNotIn(str(Path(self.state, "distro")), model_catalog.overlay_path(self.state))
        # 07Z (review r1, C-a/C-b): each printed retry carries its OWN fresh request id, an ordinary word, and runs
        # as printed once the catalog knows the model.
        ids = [one[one.index("--request-id") + 1] for one in printed]
        self.assertEqual(len(set(ids)), 2, ids)
        for one in ids:
            self.assertEqual(str(uuid.UUID(one)), one)
        self.assertEqual(printed[0][printed[0].index("--model"):], ["--model", "mystery-1", "--reported-identity", "mystery-1",
                                                                     "--template", "implementation-review/1",
                                                                     "--reasoning-level", "medium"])
        self.assertEqual(self.know_mystery(), overlay)
        code, said = self.run_printed(printed[0])
        self.assertEqual(code, 0, said)
        self.assertEqual([one["worker_id"] for one in self.configuration()["workers"]], ["impl-1"])

    def test_a_placeholder_is_never_a_request_id(self):
        """07Z (review r1, C-a): the literal `<new-uuid>` of a template is refused before any receipt, naming a fresh id."""
        self.registered()
        code, said = self.first(request="<new-uuid>")
        self.assertEqual(code, 2, said)
        self.assertIn("<new-uuid> is a placeholder, not a request id; use a fresh UUID", said)
        self.assertFalse(Path(self.state, "config", "pool-requests").exists())

    def test_the_named_overlay_fix_admits_the_model_on_an_installed_instance(self):
        """05C review R2: the fix the refusal names works, and distro/ is untouched."""
        self.registered()
        code, said = self.first("--model", "mystery-1", "--reported-identity", "mystery-1")
        self.assertEqual(code, 2, said)
        overlay = self.know_mystery()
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
        self.assert_refused(self.add("pub-1", role="publication"), " pool compose-worker --help", "--worker '<document>' --template '<template>'")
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
        self.assertIn(" pool add-worker impl-1 --instance " + self.selector + " --request-id <fresh> --template "
                      "'<template>'\n", fresh_ids(said))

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
        # A Job that owes review is refused before any effect, naming why and the command that adds an independent
        # worker (084L3, owner Round 12: the lone worker could take either stage, never both).
        caught, _said = self.refused(expected=BindingRefusal)
        self.assertIn("no configured worker can take the implementation stage", str(caught))
        self.assertIn(" pool add-worker '<worker-id>' --instance '<instance.json>' --request-id <fresh> --role review",
                      fresh_ids(str(caught)))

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
        """Each command a refusal carries, run once as an operator would -- 07Z: exactly as printed, its request id
        a fresh one of its own (no placeholder to fill)."""
        for one in refusal.exits:
            self.assertNotIn("fill", one)
            code, said = self.run_printed(one["command"])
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
        # 080 (review r3 C-b): a template is advised only when EVERY worker of each role serves it -- admission may
        # select any of them -- so this mixed pool is advised none.
        from tools import creation_ports
        self.assertEqual(creation_ports.served_templates(creation_ports.DeploymentDerivation(self.state).held()["workers"]),
                         [])
        caught, _said = self.refused(BindingRefusal, task="on-3", template="implementation-review/3")
        self.assertIn("these selected workers of this pool do not serve implementation-review/3, their declared outputs "
                      "not the result it binds (implementation: 'impl-1'; review: 'review-1')", str(caught))
        self.assertEqual([one["command"][2:4] for one in caught.exits], [["add-worker", "impl-1"], ["add-worker", "review-1"]])
        self.assertEqual({tuple(fresh_ids(word) for word in one["command"][4:]) for one in caught.exits},
                         {("--instance", self.selector, "--request-id", "<fresh>", "--template", "implementation-review/3")})
        self.assertEqual(len({one["command"][one["command"].index("--request-id") + 1] for one in caught.exits}), 2)
        store, _creation = self.rows()
        self.assertEqual(store._connection.execute("SELECT COUNT(*) FROM template_jobs").fetchone()[0], 0)
        self.run_exits(caught)
        code, said = self.created(task="on-3", template="implementation-review/3")
        self.assertEqual(code, 0, said)

    def test_080_every_add_worker_command_is_built_once(self):
        """Review r3 K: the scheduler's fix form and every pool command adding a worker come from one builder
        (`templates.add_worker_words`), the reasoning level included."""
        from baton_v12.job_manager import scheduler, templates
        for lane in ("implementation", "review"):
            self.assertEqual(scheduler._add_worker_fix(lane), " ".join(templates.add_worker_words(lane, "<instance>")))
            self.assertIn("--model <model> --reasoning-level <level>", scheduler._add_worker_fix(lane))
        words = pool.add_worker_words(None, "/i.json", "baton.v12.job-template.implementation-review/4", worker_id="w",
                                      document="/w.json")
        self.assertEqual([words[:6], words[7:]], [["pool", "add-worker", "w", "--instance", "/i.json", "--request-id"],
                                                  ["--worker", "/w.json", "--template", "implementation-review/4"]])
        self.assertIn("--template <template>", scheduler.CREATE_FIX)

    def test_080_every_printed_job_schedule_hint_names_its_template(self):
        """Review r3 C-e / 07Z r2 EDGE: `job schedule` refuses without --template, so every hint naming it names
        the flag; `account add`'s hint names the account label template the validator expects."""
        from baton_v12.authority import objective_revision
        from tools import job_capture_command, job_command
        # 14.2 assembly: 081 (review r2 P) made work_views.PARKED_HINT a state explanation with no command, so it is
        # not a scheduling hint here.
        for hint in (job_capture_command._schedule("0AB", "/a b/it's.json"), objective_revision.step("schedule", job="0AB"),
                     job_command._schedule_line("<job>", "<instance.json>")):
            # 080 (review r1 K/C-e): the one argv, rendered by the one renderer, every word quoted (tools prose:
            # labelled, `command_errors.shown`; src prose: `command_line.text`).
            self.assertIn(" job schedule ", hint)
            self.assertIn(" --template '<template>' ", hint)
        self.assertIn("--instance '/a b/it'\"'\"'s.json'", job_capture_command._schedule("0AB", "/a b/it's.json"))
        # 080 (review r2 C-e): the help's parked-Job hint names <job> among its words to replace, and filling only those resolves.
        help_out = io.StringIO()
        with contextlib.redirect_stdout(help_out):
            stack_command.cli(["job", "create", "--help"])
        hint = next(line for line in help_out.getvalue().splitlines() if line.startswith("Parked Job (no --schedule"))
        self.assertIn("first replace <job> and ", hint)
        filled_template(self, hint, {"<job>": "0AB", "<instance.json>": "INSTANCE", "<task>": "t", "<criterion>": "c",
                                     "<path>": "p", "<commit>": "0" * 40, "<template>": "implementation-review/4", "<new-file>": "/r.json"})
        code, out, err = self.account_check()
        self.assertNotEqual(code, 0)
        self.assertIn("Template, not runnable as shown; first replace claude-<label>: ", out + err)
        self.assertIn("account add 'claude-<label>' --instance", out + err)

    def account_check(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = stack_command.cli(["account", "check", "--instance", self.selector])
            except SystemExit as exit:
                code = exit.code
        return code, out.getvalue(), err.getvalue()

    def test_080_a_4_only_pool_refuses_a_1_run_naming_every_worker(self):
        """Review r3 G3: declared outputs are compared for EVERY template -- a baseline one's is `proposal` alone --
        so a pool composed for `/4` given a `/1` Run is refused before admission, naming both workers with their
        rebuilds, and nothing is created."""
        from tools.fresh_attempt_ports import BindingRefusal
        self.release_pair()
        caught, _said = self.refused(BindingRefusal, task="on-1", template="implementation-review/1")
        self.assertIn("these selected workers of this pool do not serve implementation-review/1, their declared outputs "
                      "not the result it binds (implementation: 'impl-1'; review: 'review-1')", str(caught))
        self.assertEqual([one["command"][-2:] for one in caught.exits], [["--template", "implementation-review/1"]] * 2)
        store, _creation = self.rows()
        self.assertEqual(store._connection.execute("SELECT COUNT(*) FROM template_jobs").fetchone()[0], 0)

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
            receipt = json.loads(Path(self.state, "config", "pool-requests", hashlib.sha256(request.encode()).hexdigest()
                                      + ".json").read_text())
            self.assertNotIn("template", receipt["selection"])
            self.assertEqual([one for one in receipt["lines"] if one.startswith("template")], [], receipt["lines"])
        self.assertNotIn("native_handoff_routing", self.inputs())
        bound = {one["worker_id"]: one["deployment"]["input_manifest"]["record_binding"] for one in self.inputs()["workers"]}
        self.assertEqual({one["root"] for one in bound.values()}, {"baton-repository"})
        with held_group:
            calls = self.rebuilt_by_the_guide(checkout=self.state)  # 080: the guide's checkout for a repository record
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


    def test_080_a_rebuild_reads_its_record_again(self):
        """Review r3 G2: a rebuilt worker's record binding is READ AGAIN, never its old digests copied -- so after
        the record changes it equals what a fresh add composes. A repository record is read from the checkout the
        rebuild names: without --checkout the rebuild is refused, carrying itself naming the flag, and nothing
        changes; run as printed (the checkout filled in) it succeeds."""
        import hashlib
        self.registered()
        held_group, group = self.grouped()
        record = Path(self.state, pool_apply.RECORD_DIRECTORY)
        record.mkdir(parents=True, exist_ok=True)
        (record / "FINDING.md").write_text("# Pool record\n")
        (record / "PLAN.md").write_text("# Plan\n")
        with held_group:
            code, said = self.add("impl-1", "--images", str(self.images), "--network", self.config["network"],
                                  "--workspace-group", group, "--verification", "true", "--record",
                                  pool_apply.RECORD_DIRECTORY, "--checkout", self.state)
            self.assertEqual(code, 0, said)
            (record / "PLAN.md").write_text("# Plan, revised\n")
            before = self.snapshot()
            code, said = self.pool("add-worker", "impl-1", "--instance", self.selector, "--request-id", "rebuild-1",
                                   "--template", "implementation-review/4")
            self.assertEqual(code, 2, said)
            self.assertIn("is a repository's, read again from the checkout its rebuild names: add --checkout", said)
            self.assertEqual(self.snapshot(), before)
            [argv] = self.fixes(said)
            self.assertEqual(argv[-2:], ["--checkout", "<checkout>"])
            code, said = self.run_printed([*argv[:-1], self.state])
            self.assertEqual(code, 0, said)
        [worker] = self.inputs()["workers"]
        self.assertEqual(pool.composed_for(worker), "baton.v12.job-template.implementation-review/4")
        self.assertEqual(worker["deployment"]["input_manifest"]["record_binding"]["plan_digest"],
                         "sha256:" + hashlib.sha256(b"# Plan, revised\n").hexdigest())


def old_lines(lines):
    """080 (review r3 G4): the lines a pre-07U `pool add-worker` printed, which named no template."""
    return [one for one in lines if not one.startswith("template  ")]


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


    def test_07T_check_names_each_recorded_image_switch_not_applied(self):
        """07T (Drift 21): `pool check` said ready while every team-image switch was refused. A switch plan under
        config/image-switches/ whose worker still runs its from-image, and a pending selection, are NOT READY,
        each naming its exact `pool upgrade-image`; a worker already on the plan's image, or on another (a later
        plan), and a removed worker are not."""
        from tools import worker_image_upgrade
        self.pair()
        code, said = self.pool("check", "--instance", self.selector)
        self.assertEqual(code, 0, said)
        destination = pool_apply.Instance(self.selector).destination
        current = {one["worker_id"]: one["deployment"]["image_digest"] for one in self.configuration()["workers"]}
        new, other = "sha256:" + "e" * 64, "sha256:" + "f" * 64
        source = str(Path(self.root) / "release dir" / "worker-context")
        plans = destination / worker_image_upgrade.SWITCHES
        plans.mkdir(parents=True)
        (plans / "claude-1.plan").write_text("impl-1 %s %s 2.1.0 %s\nreview-1 %s %s 2.1.0 %s\ngone-1 %s %s 2.1.0 %s\n" % (
            current["impl-1"], new, source, other, new, source, current["impl-1"], new, source))
        code, said = self.pool("check", "--instance", self.selector)
        self.assertEqual(code, 1, said)
        found = [line for line in said.splitlines() if line.startswith("NOT READY")]
        self.assertEqual(len(found), 1, said)
        fix = (" pool upgrade-image --instance " + shlex.quote(self.selector) + " --worker-id impl-1 --from-image "
               + current["impl-1"] + " --image " + new + " --cli-build 2.1.0 --source " + shlex.quote(source) + "`")
        self.assertIn("NOT READY worker impl-1 still runs " + current["impl-1"] + ": team-image switch plan "
                      + str(plans / "claude-1.plan") + " switches it to " + new + " and is not applied; fix, with the "
                      "instance stopped: `", said)
        self.assertTrue(found[0].endswith(fix), said)
        # A selection left pending, recorded as `upgrade-image` records it, is named once with its own operands;
        # every other unapplied switch names it as the prerequisite (its own switch refuses until then).
        (plans / "claude-1.plan").write_text("impl-1 %s %s 2.1.0 %s\nreview-1 %s %s 2.1.0 %s\n" % (
            current["impl-1"], new, source, current["review-1"], new, source))
        pending = dict(worker="impl-1", from_image=current["impl-1"], image=new, cli_build="2.1.0", source=source)
        intent = dict(selection=pending, qualification={}, before=["0" * 64, "1" * 64], after=[{}, {}])
        intent["content_digest"] = worker_image_upgrade.file_identity(intent)
        (destination / worker_image_upgrade.INTENT).write_text(json.dumps(intent))
        code, said = self.pool("check", "--instance", self.selector)
        found = [line for line in said.splitlines() if line.startswith("NOT READY")]
        self.assertEqual(len(found), 2, said)
        self.assertTrue(found[0].startswith("NOT READY an image switch of worker impl-1 to " + new + " is pending"), said)
        self.assertTrue(found[0].endswith(fix), said)
        self.assertIn("worker review-1 still runs " + current["review-1"], found[1])
        self.assertIn("; fix, after the pending switch of worker impl-1 finishes, with the instance stopped: `", found[1])
        self.assertTrue(found[1].endswith(" --worker-id review-1 --from-image " + current["review-1"] + " --image " + new
                                          + " --cli-build 2.1.0 --source " + shlex.quote(source) + "`"), said)
        (destination / worker_image_upgrade.INTENT).unlink()
        # Review r1 item 1: switched A -> B and back B -> A, the worker runs A again. `upgrade-image` marks each plan
        # line recording exactly its switch, so neither plan asks to switch it back.
        (plans / "claude-2.plan").write_text("impl-1 %s %s 2.1.0 %s\n" % (new, current["impl-1"], source))
        worker_image_upgrade.mark_plans(destination, dict(pending, worker="impl-1"))
        worker_image_upgrade.mark_plans(destination, dict(pending, worker="review-1", from_image=current["review-1"]))
        worker_image_upgrade.mark_plans(destination, dict(pending, from_image=new, image=current["impl-1"]))
        self.assertEqual(sorted(path.name for path in plans.glob("*.done")),
                         ["claude-1.plan.impl-1.done", "claude-1.plan.review-1.done", "claude-2.plan.impl-1.done"])
        code, said = self.pool("check", "--instance", self.selector)
        self.assertEqual(code, 0, said)
        # Review r2 item 1: a third tag switches it A -> B again with the same build. Completion is the plan's own,
        # so the earlier plan's marker never hides the new plan's unapplied line.
        (plans / "claude-3.plan").write_text("impl-1 %s %s 2.1.0 %s\n" % (current["impl-1"], new, source))
        code, said = self.pool("check", "--instance", self.selector)
        found = [line for line in said.splitlines() if line.startswith("NOT READY")]
        self.assertEqual(len(found), 1, said)
        self.assertIn("team-image switch plan " + str(plans / "claude-3.plan"), found[0])
        self.assertTrue(found[0].endswith(fix), said)
        (plans / "claude-3.plan").unlink()
        # Applied (the worker runs the plan's image): ready. A torn line is named, never skipped.
        (plans / "claude-2.plan").unlink()
        (plans / "claude-1.plan").write_text("impl-1 %s %s 2.1.0 %s\n" % (other, current["impl-1"], source))
        code, said = self.pool("check", "--instance", self.selector)
        self.assertEqual(code, 0, said)
        (plans / "claude-1.plan").write_text("impl-1 %s\n" % current["impl-1"])
        code, said = self.pool("check", "--instance", self.selector)
        self.assertEqual(code, 1, said)
        self.assertIn("claude-1.plan line 1 is not `worker from-image image cli-build source`", said)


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

    def test_the_first_worker_fix_filled_adds_the_first_worker(self):
        """07Z (review r2, item 7): every placeholder of the first-worker fix filled, it runs and adds the worker."""
        self.registered()
        said = self.assert_refused(self.set("true"), "no default verification yet")
        fix, = self.fixes(said)
        filled = {"<worker-id>": "impl-1", "<account>": "claude-team", "<model>": "claude-sonnet-5-5",
                  "<identity>": "claude-sonnet-5-5", "<level>": "medium", "<dir>": str(self.images),
                  "<network>": self.config["network"], "<group>": str(GROUP), "<template>": "implementation-review/1"}
        self.assertEqual({word for word in fix if word.startswith("<")}, set(filled))
        code, said = self.run_printed([filled.get(word, word) for word in fix])
        self.assertEqual(code, 0, said)
        self.assertEqual([one["worker_id"] for one in self.configuration()["workers"]], ["impl-1"])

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
            for empty in ("", "  ", "'unbalanced", "''", "sh ''"):
                said = self.assert_refused(self.set(empty), "CMD names a command")
                self.assertEqual(self.fixes(said), [self.set_argv("git diff --check", spaced)])
            with mock.patch.object(stack, "ownership", lambda record: stack.LIVE):
                said = self.assert_refused(self.set("true"), "is live")
                # 07Z (07R review r5): through `instance.lifecycle_argv`, by the instance's channel, the selector as given.
                held = instance.read(self.selector)
                self.assertEqual(self.fixes(said), [instance.lifecycle_argv(instance.layout(held["destination"]), verb,
                                                                            instance.channel(held), held.get("identity"), spaced)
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


class SetCandidateCap(InstalledPoolCase):
    """07V (owner ruling 2026-12-19): `pool set-candidate-cap SIZE` makes the implementer's candidate (`proposal`)
    cap one instance setting (`candidate_cap` in config/pool.json). A Job is created with it where it is larger than
    its template's own and keeps it -- its replacement Runs inherit it with its frozen manifest -- and the manifest
    served for the Job declares it, so the worker, the manager's seal and the freeze enforce it. Workers are not
    recomposed: they keep their template's exact declarations and serve every Job, whatever cap it was created with.
    Shaped like set-verification: a stopped instance, no SIZE prints the setting, the same SIZE again is unchanged,
    and every refusal carries its runnable fix."""

    RELEASE = TheReleaseTemplate.RELEASE
    release_pair = TheReleaseTemplate.release_pair
    RAISED = 200 * 1024 ** 2
    fixes = SetVerification.fixes
    assert_refused = SetVerification.assert_refused

    def cap(self, *size):
        return self.pool("set-candidate-cap", "--instance", self.selector, *[str(one) for one in size])

    def cap_argv(self, size):
        from tools import command_errors
        return command_errors.installed_argv(["pool", "set-candidate-cap", "--instance", self.selector, str(size)])

    def candidate(self, manifest):
        from baton_v12.job_manager import role_contract
        return next(one for one in manifest["outputs"] if one["name"] == role_contract.CANDIDATE_OUTPUT)

    def job_manifest(self, job_id):
        """The manifest the Job's creation froze (and its replacements inherit)."""
        store, creation = self.rows()
        return creation._snapshot_derived(store, job_id)["input_manifest"]

    def serving(self, job_id, template, cap):
        """Which workers the real admission selector (`fresh_attempt_ports.DeploymentBinding.serving`, asked by a
        fresh attempt, a retained recovery and a creation) finds for each stage of the Job, asked with `cap`."""
        from baton_v12.job_manager import submission
        from tools import fresh_attempt_ports
        store, creation = self.rows()
        binding = fresh_attempt_ports.DeploymentBinding(self.state)
        job = submission.job_of(store, job_id)
        return {stage["kind"]: binding.serving(job_id, stage=stage, job=job, task=creation.job_task_of(store, job_id),
                                               template=template, cap=cap)
                for stage in submission.stages_of(store, job_id)}

    def assert_workers_unchanged(self, version):
        from baton_v12.job_manager import role_contract
        contract = role_contract.contract_for(version)
        for document in (self.inputs(), self.configuration()):
            for worker in document["workers"]:
                self.assertEqual(worker["deployment"]["input_manifest"]["outputs"], contract["outputs"],
                                 worker["worker_id"])

    def checked(self, declaration, size):
        """The manager's freeze check of one present candidate of `size` bytes against `declaration`."""
        from baton_v12.worker_manager import output
        media = declaration["constraints"]["allowed_media_types"][0]
        output._check_limits(declaration["name"], declaration, {
            "status": "present", "content_manifest": {"total_bytes": size, "entry_count": 1},
            "artifact": {"bytes": size, "media_type": media}})

    def test_a_raised_cap_admits_a_candidate_above_the_old_one_and_every_job_stays_served(self):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import creation, role_contract
        self.release_pair()
        old, full = role_contract.MAX_PROPOSAL_BYTES, role_contract.PROPOSAL100M_TEMPLATE
        code, said = self.cap()
        self.assertEqual(code, 0, said)
        self.assertIn("candidate-cap not set: each Job takes its template's own (", said)
        self.assertIn("implementation-review/4 " + str(old), said)
        earlier = self.answered(task="earlier", template=self.RELEASE)["job_id"]
        before = self.snapshot()
        code, said = self.cap(self.RAISED)
        self.assertEqual(code, 0, said)
        self.assertIn("candidate-cap " + str(self.RAISED) + " bytes for Jobs on ", said)
        self.assertIn("A Job takes the cap in force when it is first scheduled (a parked Job when it is scheduled) "
                      "and keeps it, for each of its replacement Runs too", said)
        self.assertEqual(json.loads(Path(self.state, "config", pool_apply.SETTINGS).read_text())["candidate_cap"],
                         self.RAISED)
        # NOTHING ELSE CHANGES: no worker is recomposed, no generation is raised.
        self.assertEqual(self.snapshot(), before)
        self.assert_workers_unchanged(full)
        code, said = self.cap()
        self.assertEqual(code, 0, said)
        self.assertIn("candidate-cap " + str(self.RAISED) + " bytes for Jobs on ", said)
        later = self.answered(task="later", template=self.RELEASE)["job_id"]
        store, _creation = self.rows()
        self.assertEqual(creation.job_candidate_cap_of(store, later), self.RAISED)
        self.assertIsNone(creation.job_candidate_cap_of(store, earlier))
        # THE CHECK THE MANAGER ENFORCES, over each Job's own declaration: above the old cap and below the new one
        # is accepted for the later Job and refused for the earlier one; above the new one is refused.
        raised, kept = self.candidate(self.job_manifest(later)), self.candidate(self.job_manifest(earlier))
        self.assertEqual((raised["constraints"]["max_bytes"], kept["constraints"]["max_bytes"]), (self.RAISED, old))
        self.checked(raised, old + 1)
        self.checked(raised, self.RAISED)
        for declaration, size in ((raised, self.RAISED + 1), (kept, old + 1)):
            with self.assertRaises(ContractRefusal) as caught:
                self.checked(declaration, size)
            self.assertIn("declares at most " + str(declaration["constraints"]["max_bytes"]) + " bytes",
                          str(caught.exception))
        # BOTH JOBS STAY SERVED BY THE CURRENT WORKERS, each under its own cap -- the question a replacement or a
        # fresh attempt asks before admission (`creation.job_candidate_cap_of` beside its task).
        for job_id in (earlier, later):
            answered = self.serving(job_id, full, creation.job_candidate_cap_of(store, job_id))
            self.assertEqual(answered, {"implementation": ["impl-1", "review-1"], "review": ["impl-1", "review-1"]}, job_id)
        # Asked without the later Job's cap, no worker would serve it: the cap must travel, and it does.
        self.assertEqual(self.serving(later, full, None), {"implementation": [], "review": []})
        # AND THE POOL WORKER'S SERVING COMPOSITION (`single_worker.given_for_job`) delivers each Job its own cap,
        # under the very input identity the Job recorded.
        from baton_v12.contracts import job_input_identity
        from baton_v12.job_manager import submission
        from tools import single_worker
        reader = single_worker.job_task_reader(store)
        for worker in stage_execution.held_configuration(self.configuration())["workers"]:
            for job_id, cap in ((earlier, old), (later, self.RAISED)):
                # 084L3: a stage names its kind, which selects the lane its worker serves it in (`lane_given`).
                served = single_worker.given_for_job(worker["deployment"], reader, {"job_id": job_id, "kind": worker["role"]})
                self.assertEqual(self.candidate(served["input_manifest"])["constraints"]["max_bytes"], cap)
                self.assertEqual(job_input_identity(served["input_manifest"]),
                                 submission.job_of(store, job_id)["input_digest"], (worker["worker_id"], job_id))
        # A WORKER ADDED LATER is composed as always and serves both.
        code, said = self.add("impl-2", template=self.RELEASE)
        self.assertEqual(code, 0, said)
        self.assert_workers_unchanged(full)

    def test_a_setting_made_before_workers_exist_applies_per_template_only_where_larger(self):
        """2 MiB before any worker: a `/3` Job takes it (its own is 1 MiB) and is served; a `/4` pool's Job keeps
        its template's 100 MiB -- a setting never makes a template's workers unable to serve it."""
        from baton_v12.job_manager import creation, role_contract
        two = 2 * 1024 ** 2
        code, said = self.cap(two)
        self.assertEqual(code, 0, said)
        self.assertIn("candidate-cap " + str(two) + " bytes for Jobs on ", said)
        self.assertIn("implementation-review/3; ", said)
        self.assertIn("implementation-review/4 " + str(role_contract.MAX_PROPOSAL_BYTES) + " bytes keep their own",
                      self.cap()[1])
        self.release_pair()
        job_id = self.answered(task="on-4", template=self.RELEASE)["job_id"]
        store, _creation = self.rows()
        self.assertIsNone(creation.job_candidate_cap_of(store, job_id))
        self.assertEqual(self.candidate(self.job_manifest(job_id))["constraints"]["max_bytes"],
                         role_contract.MAX_PROPOSAL_BYTES)

    def test_a_3_pool_raised_to_the_4_size_still_serves_3(self):
        from baton_v12.job_manager import creation, role_contract
        self.registered()
        self.assertEqual(self.first(template="implementation-review/3")[0], 0)
        self.assertEqual(self.add("review-1", role="review", template="implementation-review/3")[0], 0)
        self.assertEqual(self.cap(role_contract.MAX_PROPOSAL_BYTES)[0], 0)
        job_id = self.answered(task="on-3", template="implementation-review/3")["job_id"]
        store, _creation = self.rows()
        self.assertEqual(creation.job_candidate_cap_of(store, job_id), role_contract.MAX_PROPOSAL_BYTES)
        self.assertEqual(self.serving(job_id, role_contract.HANDOFF_TEMPLATE,
                                      creation.job_candidate_cap_of(store, job_id)),
                         {"implementation": ["impl-1", "review-1"], "review": ["impl-1", "review-1"]})
        self.assert_workers_unchanged(role_contract.HANDOFF_TEMPLATE)

    def test_the_same_size_again_is_unchanged_even_while_serving(self):
        self.release_pair()
        self.assertEqual(self.cap(self.RAISED)[0], 0)
        before = self.snapshot(), Path(self.state, "config", pool_apply.SETTINGS).read_bytes()
        with mock.patch.object(stack, "ownership", lambda record: stack.LIVE):
            code, said = self.cap(self.RAISED)
        self.assertEqual(code, 0, said)
        self.assertIn("is already this instance's; unchanged", said)
        self.assertEqual((self.snapshot(), Path(self.state, "config", pool_apply.SETTINGS).read_bytes()), before)

    def test_every_refusal_names_its_runnable_fix_and_changes_nothing(self):
        from baton_v12.job_manager import role_contract
        from baton_v12.worker_manager import workspaces
        self.release_pair()
        before = self.snapshot(), Path(self.state, "config", pool_apply.SETTINGS).read_bytes()
        said = self.assert_refused(self.cap(role_contract.MAX_OUTPUT_BYTES - 1),
                                   "from " + str(role_contract.MAX_OUTPUT_BYTES))
        self.assertEqual(self.fixes(said), [self.cap_argv(role_contract.MAX_OUTPUT_BYTES)])
        # NO MORE THAN MANAGER CUSTODY COPIES OF ONE OUTPUT.
        said = self.assert_refused(self.cap(workspaces.MAX_BYTES + 1), "up to " + str(workspaces.MAX_BYTES))
        self.assertEqual(self.fixes(said), [self.cap_argv(workspaces.MAX_BYTES)])
        with mock.patch.object(stack, "ownership", lambda record: stack.LIVE):
            said = self.assert_refused(self.cap(self.RAISED), "is live")
        # 07Z: through `instance.lifecycle_argv`, by the instance's channel, the selector as given.
        held = instance.read(self.selector)
        self.assertEqual(self.fixes(said), [instance.lifecycle_argv(instance.layout(held["destination"]), verb,
                                                                    instance.channel(held), held.get("identity"), self.selector)
                                            for verb in ("stop", "start")])
        self.assertEqual((self.snapshot(), Path(self.state, "config", pool_apply.SETTINGS).read_bytes()), before)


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
        self.assertIn(" instance bootstrap --inputs '<that copy>'", said)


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
        self.assertIn(" instance bootstrap --inputs '<that copy>'", said)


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

    def test_a_tier_map_entry_re_mints_the_configured_pool_and_an_owner_tier_awaits_its_activation(self):
        """084T (owner ruling 2026-12-21, tier map): the active tier scale is
        the CONFIGURED POOL GENERATION's, which freezes the tier map. `pool
        set-tier` re-derives the configured pool itself; a `--tier` is then
        accepted against it, held from dispatch while the stale generation is
        active, and applies once the next start activates it."""
        from baton_v12.job_manager import cost_tier, scheduler
        store = self.job_store()
        configured = self.configuration()["pool_generation"]
        self.assertEqual(self.starts(store), configured)
        read = lambda: pool.configured_scale(self.state, store=store)
        frozen = dict(scheduler.active_pool_document(store)["catalog"])
        self.assertEqual((frozen["tiers"], "tier_map" in frozen), ([], False))
        # No per-worker tier is frozen any more: the tier map is the one place a tier names a model.
        self.assertTrue(all("cost_tier" not in one for one in scheduler.active_pool_document(store)["workers"]))
        code, out = self.pool("set-tier", "claude", "2", "claude-opus-5-5@high", "--reported-identity", "claude-opus-5-5",
                              "--instance", self.selector)
        self.assertEqual(code, 0, out)
        self.assertIn("generation %d -> %d" % (configured, configured + 1), out)
        scale = cost_tier.owner_scale(store, self.state, configured=read)
        self.assertEqual((scale["tiers"], scale["awaits_generation"], scale["active_generation"]),
                         ([2], configured + 1, configured))
        cost_tier.record_owner_tier(store, work_id="work-1", tier=cost_tier.check_tier(2, tiers=scale["tiers"]),
                                    request_id="request-1", origin="job create", scale=scale)
        self.assertEqual(cost_tier.awaited(store, "work-1")["awaits_generation"], configured + 1)
        self.assertEqual(self.starts(store), configured + 1)
        self.assertIsNone(cost_tier.awaited(store, "work-1"))
        active = scheduler.active_pool_document(store)["catalog"]
        self.assertEqual((active["tiers"], active["tier_map"]["claude"]["2"]["model"]), ([2], "claude-opus-5-5"))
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
            {"pattern": "claude-sonnet-*", "vendor": "anthropic", "family": "retuned", "fitted_for": []}]}))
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
        # 084T: the catalog places no tier; with no tier map set, any tier is accepted (none is served yet).
        self.assertEqual((pending["generation"], pending["catalog"]["tiers"]), (configured + 1, []))
        # Reading it activated nothing.
        self.assertEqual(scheduler.active_generation(store), before[1])
        scale = cost_tier.owner_scale(store, self.state, configured=read)
        self.assertEqual((scale["tiers"], scale["awaits_generation"], scale["active_generation"]),
                         ([], configured + 1, configured))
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
            {"pattern": "claude-sonnet-*", "vendor": "openai", "family": "sonnet", "fitted_for": []}]}))
        with self.assertRaises(ContractRefusal) as refused:
            read()
        self.assertIn("does not validate, so no tier scale can be read from it", refused.exception.message)



class PoolCheckSaysNoTier(InstalledPoolCase):
    """084T (owner ruling 2026-12-21): readiness means the installed
    templates are runnable; the catalog places no tier, so `pool check`
    shows each worker's identity without one and judges no start tier."""

    def test_an_everyday_pool_is_ready_without_a_note_and_a_start_tier_changes_nothing(self):
        self.pair()
        code, said = self.pool("check", "--instance", self.selector)
        self.assertIn("anthropic/sonnet/claude-sonnet-5-5@medium\n", said)
        self.assertNotIn("tier", said)
        self.assertIn("ready to schedule", said)
        place = Path(model_catalog.overlay_path(self.state))
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text(json.dumps({"schema": model_catalog.SCHEMA, "start_tier": 2, "models": []}))
        code, said = self.pool("check", "--instance", self.selector)
        self.assertNotIn("start tier", said)
        self.assertNotIn("NOT READY", said)


class AWorkerNamesItsReasoningLevel(InstalledPoolCase):
    """06D (owner ruling 2026-12-18; supersedes 05Q's optional level): every
    provider worker names BOTH its model and its reasoning level, with no
    default anywhere; Baton passes the level verbatim and never validates it
    against its catalog (the CLI is the authority); `pool check` shows each
    worker as the model@level it names, and reports a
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
        self.assertNotIn("untiered", said)
        code, said = self.add("review-3", "--model", "claude-opus-4-8", "--reported-identity", "claude-opus-4-8",
                              "--reasoning-level", "low", role="review")
        self.assertEqual(code, 0, said)
        code, said = self.pool("check", "--instance", self.selector)
        # 084T: each worker shows as the model@level it names; the tier map, not the worker, places a tier.
        for shown in ("anthropic/opus/claude-opus-5-5@medium\n", "anthropic/opus/claude-opus-5-5@max\n",
                      "anthropic/opus/claude-opus-4-8@low\n", "anthropic/haiku/claude-haiku-5-5@low\n"):
            self.assertIn(shown, said)
        self.assertNotIn("tier", said)
        self.assertNotIn("provider default", said)

    def test_a_level_the_catalog_does_not_list_is_passed_verbatim(self):
        """06D: the CLI is the level's authority; Baton's catalog refuses none."""
        self.registered()
        code, said = self.first("--model", "claude-opus-5-5", "--reported-identity", "claude-opus-5-5",
                                "--reasoning-level", "ultra")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.selection("impl-1")["reasoning_level"], "ultra")
        self.assertNotIn("untiered", said)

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
        self.assertEqual(self.first()[0], 0)
        into = os.path.join(self.root, "composed-review.json")
        code, said = self.pool(*self.compose_review_doc(into), "--template", "implementation-review/1")
        self.assertEqual(code, 0, said)
        add = ("add-worker", "review-doc", "--instance", self.selector, "--worker", into, "--reasoning-level", "high",
               "--template", "implementation-review/1")
        code, said = self.pool(*add[:4], "--request-id", str(uuid.uuid4()), *add[4:])
        self.assertNotEqual(code, 0)
        self.assertIn("--reasoning-level composes a worker, and --worker", said)
        # 05Q review r2: the one complete command is printed (07Z: as an exit, with a fresh request id, and it runs as
        # printed); the recomposition has none, and says so.
        again, = self.fixes(said)
        self.assertEqual(again[again.index("--worker"):], ["--worker", into, "--template", "implementation-review/1"])
        self.assertIn("no complete command can be printed here: the document does not record the `baton-v12-stack pool "
                      "compose-worker` operands that wrote it", said)
        self.assertIn("with --reasoning-level high and --into a new file", said)
        self.assertNotIn("same operands", said)
        code, again_said = self.pool(*add[:4], "--request-id", str(uuid.uuid4()), *add[4:])
        second, = self.fixes(again_said)
        self.assertNotEqual(again[again.index("--request-id") + 1], second[second.index("--request-id") + 1])
        self.assertEqual([one["worker_id"] for one in self.inputs()["workers"]], ["impl-1"])
        # 07Z (review r2, C-b): the printed retry runs as printed.
        code, said = self.run_printed(again)
        self.assertEqual(code, 0, said)
        self.assertEqual([one["worker_id"] for one in self.configuration()["workers"]], ["impl-1", "review-doc"])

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
        template, reads as model@unknown; pool check stops and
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
        self.assertIn("anthropic/sonnet/claude-sonnet-5-5@unknown\n", said)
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


class WorkerCaps(InstalledPoolCase):
    """099 (Drift 2026-12-22, owner: a team sets its own worker caps): `pool add-worker --cpus N --memory SIZE`,
    `pool set-resources W` on a stopped instance, and `pool check` printing each worker's caps."""

    GIB = 1024**3

    def setUp(self):
        super().setUp()
        # The operator holds the workspace group, so the repeat records it and the durable status read
        # `set-resources` takes (as `upgrade-image` does) reads this never-started instance (07R P5).
        held = mock.patch("os.getgroups", lambda real=os.getgroups: real() + [int(GROUP)])
        held.start()
        self.addCleanup(held.stop)

    def bounds(self, document, worker_id):
        worker = next(one for one in document["workers"] if one["worker_id"] == worker_id)["deployment"]
        self.assertEqual(worker["resource_bounds"], worker["provider_contract"]["runtime_profile"]["resource_bounds"])
        return worker["resource_bounds"], worker["profile_digest"]

    def test_add_worker_takes_cpus_and_memory_and_pool_check_prints_every_workers_caps(self):
        self.registered()
        code, said = self.first("--cpus", "8", "--memory", "16G")
        self.assertEqual(code, 0, said)
        code, said = self.add("review-1", role="review")
        self.assertEqual(code, 0, said)
        for document in (self.inputs(), self.configuration()):
            self.assertEqual(self.bounds(document, "impl-1")[0], {"cpu_millis": 8000, "memory_bytes": 16 * self.GIB})
            # OMITTED, TODAY'S DEFAULTS (owner: the defaults stay 2 CPUs / 4 GiB).
            self.assertEqual(self.bounds(document, "review-1")[0], {"cpu_millis": 2000, "memory_bytes": 4 * self.GIB})
        code, said = self.pool("check", "--instance", self.selector)
        self.assertEqual(code, 0, said)
        [impl] = [line for line in said.splitlines() if line.startswith("worker    impl-1 ")]
        [review] = [line for line in said.splitlines() if line.startswith("worker    review-1 ")]
        self.assertIn(" worker.impl-1  caps 8 CPUs, 16 GiB  anthropic/", impl)
        self.assertIn(" worker.review-1  caps 2 CPUs, 4 GiB  anthropic/", review)
        # ONE PARSER: a fractional CPU count is exact, a finer one or a malformed size refuses with nothing changed.
        before = self.snapshot()
        for flags, needle in ((("--cpus", "1.0005"), "at most three decimals"), (("--memory", "lots"), "--memory is a size"),
                              (("--memory", "1M"), "memory_bytes must be a positive bounded integer")):
            with self.subTest(flags=flags):
                code, said = self.add("impl-2", *flags, request="bad-" + flags[1])
                self.assertEqual(code, 2, said)
                self.assertIn(needle, said)
                self.assertIn("Nothing was changed.", said)
                self.assertEqual(self.snapshot(), before)
        code, said = self.add("impl-2", "--cpus", "1.5", "--memory", "3072M")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.bounds(self.inputs(), "impl-2")[0], {"cpu_millis": 1500, "memory_bytes": 3 * self.GIB})

    def test_set_resources_changes_one_stopped_worker_in_place_and_mints_a_generation(self):
        self.pair()
        before_inputs = self.inputs()
        caps, digest = self.bounds(before_inputs, "impl-1")
        review = self.bounds(before_inputs, "review-1")
        code, said = self.pool("set-resources", "impl-1", "--cpus", "6", "--memory", "12G", "--instance", self.selector)
        self.assertEqual(code, 0, said)
        self.assertIn("resources impl-1 2 CPUs, 4 GiB -> 6 CPUs, 12 GiB; every other selection it was composed with is "
                      "kept; attempts already admitted keep the caps they were admitted with", said)
        after = self.inputs()
        # THE GENERATION THE NEXT ACTIVATION MINTS for the changed pool (`pool.minted_generation`: this pool was never
        # activated, so 1), recorded and printed, so start activates the new caps (a stale one would refuse).
        self.assertIn("generation " + str(after["pool_generation"]) + ";", said)
        self.assertIsNone(pool.stale_generation(os.path.join(self.state, "deployment.json")))
        for document in (after, self.configuration()):
            new, changed = self.bounds(document, "impl-1")
            self.assertEqual(new, {"cpu_millis": 6000, "memory_bytes": 12 * self.GIB})
            # A NEW RUNTIME PROFILE, the other worker untouched.
            self.assertNotEqual(changed, digest)
            self.assertEqual(self.bounds(document, "review-1"), review)
        old = next(one for one in before_inputs["workers"] if one["worker_id"] == "impl-1")
        new = next(one for one in after["workers"] if one["worker_id"] == "impl-1")
        for member in ("participant", "role"):
            self.assertEqual(new[member], old[member])
        for member in ("image_digest", "network", "credential_profile", "task_document", "workspace_group"):
            self.assertEqual(new["deployment"][member], old["deployment"][member])
        self.assertEqual(new["deployment"]["provider_contract"]["selection"], old["deployment"]["provider_contract"]["selection"])
        # ONE MEMBER NAMED KEEPS THE OTHER; THE SAME CAPS AGAIN CHANGE NOTHING.
        code, said = self.pool("set-resources", "impl-1", "--memory", "8G", "--instance", self.selector)
        self.assertEqual(code, 0, said)
        self.assertEqual(self.bounds(self.inputs(), "impl-1")[0], {"cpu_millis": 6000, "memory_bytes": 8 * self.GIB})
        settled = self.snapshot()
        code, said = self.pool("set-resources", "impl-1", "--cpus", "6", "--memory", "8G", "--instance", self.selector)
        self.assertEqual(code, 0, said)
        self.assertIn("unchanged worker impl-1 already has 6 CPUs, 8 GiB", said)
        self.assertEqual(self.snapshot(), settled)
        code, said = self.pool("check", "--instance", self.selector)
        self.assertIn("caps 6 CPUs, 8 GiB", said)

    def test_every_set_resources_refusal_names_its_runnable_fix_and_changes_nothing(self):
        self.pair()
        before = self.snapshot()
        # NAMING NO CAP, AN UNKNOWN WORKER, A BAD SIZE.
        for argv, needle, fix in (
                (("impl-1",), "name the caps to change", ["pool", "set-resources", "impl-1", "--cpus", "<cpus>"]),
                (("nobody", "--cpus", "4"), "worker 'nobody' is not configured", ["pool", "check", "--instance"]),
                (("impl-1", "--memory", "4X"), "--memory is a size", None)):
            with self.subTest(argv=argv):
                code, said = self.pool("set-resources", *argv, "--instance", self.selector)
                self.assertEqual(code, 2, said)
                self.assertIn(needle, said)
                self.assertIn("Nothing was changed.", said)
                if fix:
                    self.assertTrue(any(one[1:1 + len(fix)] == fix for one in self.fixes(said)), said)
                self.assertEqual(self.snapshot(), before)
        # A CONFIGURED WORKER'S CAPS ARE NOT ADD-WORKER'S: the refusal names set-resources, which runs as printed.
        code, said = self.add("impl-1", "--cpus", "4", request="again")
        self.assertEqual(code, 2, said)
        [fix] = [one for one in self.fixes(said) if one[1:3] == ["pool", "set-resources"]]
        self.assertEqual(fix[3:], ["impl-1", "--cpus", "4", "--memory", "<size>", "--instance", self.selector])
        self.assertEqual(self.snapshot(), before)
        code, said = self.run_printed([*fix[:fix.index("--memory")], *fix[fix.index("--instance"):]])
        self.assertEqual(code, 0, said)
        self.assertEqual(self.bounds(self.inputs(), "impl-1")[0], {"cpu_millis": 4000, "memory_bytes": 4 * self.GIB})

    def test_a_serving_instance_refuses_naming_its_stop_command(self):
        self.pair()
        before = self.snapshot()
        held = instance.read(self.selector)
        with mock.patch.object(stack, "ownership", lambda record: stack.LIVE):
            code, said = self.pool("set-resources", "impl-1", "--cpus", "8", "--instance", self.selector)
        self.assertEqual(code, 2, said)
        self.assertIn("`pool set-resources` reconfigures what it serves: stop it, rerun this command", said)
        for verb in ("stop", "start"):
            self.assertIn(instance.lifecycle(instance.layout(held["destination"]), verb, instance.channel(held),
                                             held.get("identity"), self.selector), said)
        self.assertEqual(self.snapshot(), before)

    def test_a_live_stage_on_the_old_profile_is_remapped_onto_the_new_one(self):
        """The worker's runtime profile changes, so a live stage its old profile serves is recorded in
        `stage_image_upgrades` (the remap `pool upgrade-image` records, `worker_image_upgrade.remap_stages`) and the
        change strands no pin; the stage's Job keeps the caps it was admitted with (`test_worker_resource_caps`)."""
        from baton_v12.job_manager import stage_roles
        from tools import worker_image_upgrade
        self.pair()
        _caps, digest = self.bounds(self.inputs(), "impl-1")
        old = next(one for one in self.inputs()["workers"] if one["worker_id"] == "impl-1")["deployment"]
        stage = {"stage_id": "job-1/implementation", "kind": "implementation", "profile_name": old["profile_name"],
                 "profile_digest": digest, "approval_gated": False,
                 "frozen": dict(stage_roles.key_stage("implementation"))}
        # THE REAL PREFLIGHT AND REPEAT (review r1): only the Jobs' stages are fed.
        with mock.patch.object(worker_image_upgrade, "upgrade_stages", lambda selector, status: [stage]):
            code, said = self.pool("set-resources", "impl-1", "--cpus", "4", "--instance", self.selector)
        self.assertEqual(code, 0, said)
        for amended in (self.inputs(), self.configuration()):
            new = next(one for one in amended["workers"] if one["worker_id"] == "impl-1")["deployment"]
            self.assertNotEqual(new["profile_digest"], digest)
            # Both workers' old profile serves the stage (one image and model), so its recorded membership is kept.
            self.assertEqual(amended["stage_image_upgrades"], {"job-1/implementation": {
                "worker_ids": ["impl-1", "review-1"], "kind": "implementation", "original_name": old["profile_name"],
                "original_digest": digest}})

    def test_a_host_only_run_pins_nothing_and_is_not_read(self):
        """Review r1: a Run with no submitted stage (a host-only Run) has no submission to read stages from."""
        from tools import worker_image_upgrade
        self.assertEqual(worker_image_upgrade.upgrade_stages({}, {"jobs": [{"job_id": "host-run", "stages": []}]}), [])

    def test_a_pending_image_upgrade_refuses_naming_its_retry(self):
        """Review r1: a resize is a publication; during an interrupted `pool upgrade-image` it refuses, naming that
        command's retry, so the upgrade's recorded configuration stays the one its retry compares."""
        from tools import worker_image_upgrade
        self.pair()
        Path(self.state, worker_image_upgrade.INTENT).write_text(json.dumps({"selection": {
            "worker": "impl-1", "from_image": "sha256:" + "1" * 64, "image": "sha256:" + "3" * 64, "cli_build": "2.1.248",
            "source": "/src"}}))
        before = self.snapshot()
        code, said = self.pool("set-resources", "impl-1", "--cpus", "4", "--instance", self.selector)
        self.assertEqual(code, 2, said)
        self.assertIn("retry the pending pool upgrade-image before publishing configuration", said)
        self.assertTrue(any(one[1:3] == ["pool", "upgrade-image"] for one in self.fixes(said)), said)
        self.assertEqual(self.snapshot(), before)

    def test_check_of_an_install_document_prints_every_workers_caps(self):
        """Review r1: `pool check --inputs` names each worker's caps like the installed check."""
        self.registered()
        self.assertEqual(self.first("--cpus", "3", "--memory", "6G")[0], 0)
        code, said = self.pool("check", "--inputs", os.path.join(self.state, "install-inputs.json"))
        self.assertEqual(code, 0, said)
        [line] = [one for one in said.splitlines() if one.startswith("worker    impl-1 ")]
        self.assertTrue(line.endswith(" worker.impl-1  caps 3 CPUs, 6 GiB"), line)
