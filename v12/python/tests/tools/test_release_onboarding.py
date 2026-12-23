"""04S S5: from a release tarball to a checked pool and a scheduled first Job, with installed commands only.

THE OWNER'S GATE FOR A SECOND TEAM (2026-12-15), driven end to end through the REAL frozen bundle. The
release archive is assembled as `test_packaged_worker_images` assembles it (the built bundle with its
worker-image record and release label, a worker-context written by the real context writer from synthetic
wheels, `release._deterministic_tar`); it is unpacked into a fresh root, and from then on every step is the
unpacked (later the installed) `baton-v12-stack` run as a subprocess with `cwd=/`, `HOME` inside the case
root and nothing of this checkout in its environment:

  pool install-images -> instance bootstrap --example-inputs -> instance bootstrap (no --distro)
  -> account add -> pool add-worker (implementation) -> pool add-worker (review), each applied on its own
  -> pool check --instance -> catalog register-team / register-project -> job create --schedule

SIMULATED, AND SAID SO: `docker` on PATH is a script that writes an image ID (no engine); `claude` on PATH is
the fake login CLI of `test_broker_accounts` (no provider) writing a fixture credential. The project is a
disposable git repository made here; `git` is the host's. The instance is never started, so no Run executes:
`job create --schedule` on a stopped instance creates and admits the Run, which is what this proves. Dispatch
through an engine is `test_connected_startup`'s (in process, simulated engine) and is not claimed here.
"""
import json
import os
from pathlib import Path
import subprocess
import uuid

from tests.manager import disk_roots
from tests.tools import test_broker_accounts as broker_fixtures
from tests.tools import test_packaged_worker_images as release_fixture
from tools import instance, worker_image_install

WORKSPACE_GROUP = "4242"
NETWORK = "baton-onboarding-net"


class FromTheReleaseTarballToAScheduledJob(release_fixture.ReleaseTarballInstall):
    # The inherited image-install cases run in their own module; this one only borrows the release it builds.
    test_the_unpacked_command_builds_the_shipped_context_and_records_each_provider = None
    test_a_failed_build_names_the_provider_log_and_installed_rerun = None
    test_a_runtime_without_its_context_names_the_operand = None

    def setUp(self):
        super().setUp()
        self.disk = Path(disk_roots.disk_backed_under(self))
        self.home = self.disk / "home"
        self.home.mkdir()
        self.broker = self.disk / "broker"
        self.instances = self.disk / "instances"
        self.instances.mkdir()
        # 061: installed where the guide says, <instances root>/<project>/instance, a real directory.
        self.destination = self.instances / "team-b" / "instance"
        self.selector = str(self.destination / instance.FILENAME)
        self.images = self.disk / "image-state"
        (self.bin / "claude").write_text(broker_fixtures.FAKE_CLI)
        (self.bin / "claude").chmod(0o755)
        self.newdoc = self.disk / "new-login.json"
        self.newdoc.write_text(json.dumps(broker_fixtures.claude_doc(broker_fixtures.T0 + 10 ** 9)))
        self.logins = self.disk / "logins.log"
        self.project = self.disk / "project"
        self.git_project()

    def git_project(self):
        environment = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "GIT_AUTHOR_NAME": "fixture",
                       "GIT_AUTHOR_EMAIL": "fixture@example.invalid", "GIT_COMMITTER_NAME": "fixture",
                       "GIT_COMMITTER_EMAIL": "fixture@example.invalid"}
        self.project.mkdir()
        (self.project / "tests").mkdir()
        (self.project / "tests" / "verify.sh").write_text("#!/bin/sh\nexit 0\n")
        for argv in (["git", "init", "-q", "-b", "main"], ["git", "add", "-A"],
                     ["git", "commit", "-q", "-m", "fixture project"]):
            subprocess.run(argv, cwd=self.project, env=environment, check=True, capture_output=True)

    def baton(self, command, *operands):
        done = subprocess.run([str(command), *operands], capture_output=True, text=True, timeout=600, cwd="/",
                              env={"HOME": str(self.home), "PATH": str(self.bin) + ":/usr/bin:/bin",
                                   "ENGINE_CALLS": str(self.calls), "BATON_BROKER_ROOT": str(self.broker),
                                   "BATON_INSTANCES_ROOT": str(self.instances), "LOG": str(self.logins),
                                   "VAR": "CLAUDE_CONFIG_DIR", "FILE": ".credentials.json",
                                   "NEWDOC": str(self.newdoc)})
        self.assertNotIn("Traceback", done.stderr)
        self.assertNotIn(broker_fixtures.SECRET, done.stdout + done.stderr)
        return done

    def ok(self, command, *operands):
        done = self.baton(command, *operands)
        self.assertEqual(done.returncode, 0, " ".join(operands[:2]) + ": " + done.stdout + done.stderr)
        return done

    def test_a_release_user_reaches_a_checked_pool_and_schedules_a_job(self):
        unpacked = self.unpacked / "distro" / "baton-v12-stack"
        # 1. This machine's worker images, from the unpacked release (simulated engine).
        self.ok(unpacked, "pool", "install-images", "--request-id", str(uuid.uuid4()), "--state", str(self.images))
        # 2. The minimal inputs document, printed by the bundle itself, and an empty-pool install of the RUNNING
        #    bundle (no --distro) with the team's repository.
        #    06J: a first-time user without the document is told how to write one and the command to run next, by
        #    the bundle itself (STACK.md is not shipped). The printed line, filled in, writes the document.
        inputs = self.disk / "inputs.json"
        refused = self.baton(unpacked, "instance", "bootstrap", "--inputs", str(inputs), "--project", "team-b")
        said = refused.stdout + refused.stderr
        self.assertNotEqual(refused.returncode, 0, said)
        self.assertIn("there is no input document at " + str(inputs), said)
        self.assertNotIn("STACK.md", said)
        self.assertIn(" instance bootstrap --inputs <inputs.json> --project <project> --repository-source <repository>`", said)
        example = said.split("Write a minimal one: `", 1)[1].split("`", 1)[0]
        self.assertTrue(example.endswith(" instance bootstrap --example-inputs > <inputs.json>"), example)
        subprocess.run(["sh", "-c", example.replace("<inputs.json>", '"$1"'), "sh", str(inputs)], cwd="/", check=True,
                       env={"HOME": str(self.home), "PATH": "/usr/bin:/bin"}, capture_output=True, timeout=600)
        self.assertEqual(json.loads(inputs.read_text()), json.loads(self.ok(unpacked, "instance", "bootstrap", "--example-inputs").stdout))
        done = self.ok(unpacked, "instance", "bootstrap", "--inputs", str(inputs), "--destination",
                       str(self.instances), "--project", "team-b", "--channel", "release", "--repository-source", str(self.project))
        # The starting revision is the project's HEAD, derived and said (owner 2026-12-15).
        head = subprocess.run(["git", "-C", str(self.project), "rev-parse", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip()
        self.assertIn("base          " + head, done.stdout)
        kept = json.loads((self.destination / "install-inputs.json").read_text())
        self.assertEqual((kept["line_declared_base"], kept["canonical_target_id"]), (head, head))
        installed = self.destination / "distro" / "baton-v12-stack"
        self.assertEqual(json.loads(Path(self.selector).read_text())["command"], str(installed))
        # 3. The provider account: logged in through the (fake) CLI because the broker lacks it, then registered.
        done = self.ok(installed, "account", "add", "claude-team", "--instance", self.selector,
                       "--request-id", str(uuid.uuid4()))
        self.assertIn("[claude-team] registered in", done.stdout)
        self.assertEqual(len(self.logins.read_text().splitlines()), 1)
        self.ok(installed, "account", "check", "--instance", self.selector)
        # 4. Two workers with the release defaults, each installed on its own by the bootstrap repeat.
        done = self.ok(installed, "pool", "add-worker", "claude-team-impl", "--instance", self.selector,
                       "--request-id", str(uuid.uuid4()), "--role", "implementation", "--account", "claude-team",
                       "--model", "claude-sonnet-5-5", "--reasoning-level", "medium", "--reported-identity", "claude-sonnet-5-5",
                       "--images", str(self.images), "--network", NETWORK, "--workspace-group", WORKSPACE_GROUP,
                       "--verification", "sh tests/verify.sh", "--template", "implementation-review/4")
        self.assertIn("added     claude-team-impl", done.stdout)
        done = self.ok(installed, "pool", "add-worker", "claude-team-review", "--instance", self.selector,
                       "--request-id", str(uuid.uuid4()), "--role", "review", "--account", "claude-team",
                       "--model", "claude-opus-5-5", "--reasoning-level", "medium", "--reported-identity", "claude-opus-5-5",
                       "--template", "implementation-review/4")
        self.assertIn("added     claude-team-review", done.stdout)
        configured = json.loads((self.destination / "deployment.json").read_text())
        workers = {one["worker_id"]: one for one in configured["workers"]}
        self.assertEqual(sorted(workers), ["claude-team-impl", "claude-team-review"])
        installation = json.loads((self.images / worker_image_install.RECORD).read_text())["providers"]["claude"]
        for worker in workers.values():
            self.assertEqual(worker["deployment"]["image_digest"], installation["digest"])
            self.assertTrue(os.path.isdir(worker["deployment"]["nominated_source"]))
        # 5. The pool is checked and ready.
        done = self.ok(installed, "pool", "check", "--instance", self.selector)
        self.assertIn("ready to schedule", done.stdout)
        # 6. The project, and the first Job scheduled on the stopped instance.
        team, project = str(uuid.uuid4()), str(uuid.uuid4())
        self.ok(installed, "catalog", "register-team", "--instance", self.selector, "--team", team,
                "--name", "Team B", "--request-id", "first-team")
        self.ok(installed, "catalog", "register-project", "--instance", self.selector, "--project", project,
                "--team", team, "--name", "Project B", "--source",
                workers["claude-team-impl"]["deployment"]["nominated_source"], "--request-id", "first-project")
        selector = json.loads(Path(self.selector).read_text())
        done = self.ok(installed, "job", "create", "--schedule", "--instance", str(self.destination),
                       "--store", selector["job_store"], "--incarnation", "first-run-client",
                       "--authority-uuid", selector["authority_uuid"],
                       "--authority", str(self.destination / "db" / "authority.sqlite3"),
                       "--control", selector["control_store"], "--project", project, "--source", "installed",
                       "--template", "implementation-review/4", "--task", "First change", "--statement", "Make the agreed first change.",
                       "--acceptance", "The change is implemented and verified.", "--job-scope", "tests",
                       "--verification", "sh tests/verify.sh",
                       "--request-file", str(self.disk / "first-run-request.json"))
        created = json.loads(done.stdout)
        # 09I (as 09H for `test_connected_startup`): any worker serves any stage (084L5), so each lane lists both.
        self.assertEqual(created["servable"], {"implementation": ["claude-team-impl", "claude-team-review"],
                                               "review": ["claude-team-impl", "claude-team-review"]})
        # The Job (code: Work) the Run (code: Job) was created for: queued and ready on the implementation route.
        status = json.loads(self.ok(installed, "job", "status", created["work_id"], "--instance",
                                    self.selector).stdout)
        self.assertEqual((status["work"]["status"], status["work"]["phase"], status["work"]["ready"]),
                         ("open", "queued", True))
        # A Run id given where a Job is expected is refused naming the Job that owns it.
        named = self.baton(installed, "job", "status", created["job_id"], "--instance", self.selector)
        self.assertIn("that Run belongs to Job " + status["display_id"], named.stderr)
