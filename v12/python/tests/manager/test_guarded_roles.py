"""05R: integration, managed apply and research get 05J's delivered temp space.

The 05J round-3 review, item 6. 05J delivered a disk-backed, reserved `TMPDIR`
to build, verify and review workers; these roles were left on the 64 MiB tmpfs
`/tmp` or met the delivery late:

  - the integration workload's accepted verification, and the whole managed
    apply (the materialized candidate, its Git children and the post-import
    command), had no disk `TMPDIR` and did not refuse a missing delivery;
  - research read its source with Git before its temp space was preflighted.

WHAT THE WORKER DOES, AND WHAT IT DOES NOT (owner 2026-12-16): it is given the
binds and a disk `TMPDIR` and REFUSES when the delivery is missing. It does no
enforcement: measuring an attempt's use and stopping its container are the
manager's (`tests.tools.test_integration_worker` drives that for integration).

THE INSTALLED ENTRY POINT, IN A PROCESS WITH NO HARNESS DEFAULT. Every in-process
suite gets `tests.manager.worker_temp`'s emulated delivery, which is exactly why
it cannot show what a runtime does WITHOUT one. `TheInstalledEntryOfEachRole`
stages one image's `/opt/baton/` (the recipe's own `COPY` lines), runs the real
entry in a child whose only import root is that directory, and omits one part
of the manager's delivery at a time. LABELLED SIMULATIONS: the verifier bind is
one synthetic mount-table line and the provider is a scripted child
(`tests/fixtures/guarded_roles_entry.py`). No engine, no model, no credential.
"""

import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

from baton_v12.worker_manager import temp_space

# The image's own import namespace, as `test_integration_worker` lays it out.
WORKER = pathlib.Path(__file__).resolve().parents[3] / "worker"
for _place in (str(WORKER), str(WORKER.parent / "python" / "src" / "baton_v12")):
    if _place not in sys.path:
        sys.path.insert(0, _place)

from tests.manager import disk_roots
from tests.manager import test_worker_packaging as packaging

FIXTURE = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "guarded_roles_entry.py"
OMISSIONS = (("scratch", "no-scratch"),
             ("document", "is absent"),
             ("verifier-mount", "is not a mount point"))
ENVIRONMENT_HARNESS = (
    "import json, os\n"
    "with open({place!r}, 'w') as stream:\n"
    "    json.dump({{'TMPDIR': os.environ.get('TMPDIR')}}, stream)\n")


def staged_image(case, name):
    """One recipe's `/opt/baton/` contents and nothing else, on disk."""
    root = pathlib.Path(tempfile.mkdtemp(prefix="v12-05r-installed-"))
    case.addCleanup(shutil.rmtree, root, ignore_errors=True)
    for source, target in packaging._directives(packaging.WORKER / name):
        if not target.startswith(packaging.INSTALL):
            continue
        place, origin = root / target[len(packaging.INSTALL):], packaging.CONTEXT[name] / source
        if origin.is_dir():
            shutil.copytree(origin, place)
        else:
            place.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(origin, place)
    return root


def delivery(case, root):
    """The manager's own delivery at `<root>/storage/attempt-1/scratch`."""
    storage = disk_roots.disk_backed_under(case)
    (root / "storage").symlink_to(storage)
    scratch = pathlib.Path(storage, "attempt-1", "scratch")
    scratch.mkdir(parents=True, mode=0o700)
    temp_space.deliver(storage, str(scratch), "attempt-1", temp_space.MIN_BYTES, None)
    return scratch


GIT_SHIM = (
    "#!{python} -I\n"
    "import json, os, sys\n"
    "place = {record!r}\n"
    "held = json.load(open(place)) if os.path.exists(place) else []\n"
    "held.append({{'argv': sys.argv[1:], 'TMPDIR': os.environ.get('TMPDIR')}})\n"
    "json.dump(held, open(place, 'w'))\n"
    "os.execv({git!r}, ['git', *sys.argv[1:]])\n")


def recording_git(root):
    """A PASS-THROUGH `git`, first on the child's PATH: it records its argv
    and its `TMPDIR` in `<root>/git-children.json` and then EXECUTES THE REAL
    GIT, so every Git child the installed workload starts is observed with
    the environment it was really given, and answers for real."""
    place = root / "bin"
    place.mkdir(exist_ok=True)
    (place / "git").write_text(GIT_SHIM.format(python=sys.executable, record=str(root / "git-children.json"),
                                               git=shutil.which("git")))
    (place / "git").chmod(0o755)
    return str(place)


def entered(installed, root, given, stdin=b""):
    """Run the installed entry in a child that can import ONLY the image."""
    config = root / "guarded-roles.json"
    config.write_text(json.dumps(dict(given, root=str(root))))
    from tests.manager import worker_temp
    worker_temp.for_child(root, root / "storage" / "attempt-1" / "scratch",
                          mounted=given.get("omitted") != "verifier-mount")
    return subprocess.run(
        [sys.executable, "-B", "-c", FIXTURE.read_text(), str(config)],
        cwd=installed, input=stdin, capture_output=True, timeout=180,
        env={"PATH": recording_git(root) + ":/usr/local/bin:/usr/bin:/bin", "PYTHONPATH": str(installed)})


def delivered_roots(scratch):
    return sorted(str(one) for one in scratch.glob(temp_space.TEMP_PREFIX + "*/delivered-*"))


class TheInstalledEntryOfEachRole(unittest.TestCase):
    """Each role's NORMAL entry, as the installed image runs it."""

    maxDiff = None

    # -- integration ---------------------------------------------------------

    def integration(self, omitted=None, revision=None):
        from tests.manager import test_integration_worker as integrating
        world = integrating.WorldCase("run")
        world.setUp()
        self.addCleanup(world.doCleanups)
        root = pathlib.Path(world.place("installed"))
        proof = root / "verification-environment.json"
        world.HARNESS = dict(world.HARNESS, environment=ENVIRONMENT_HARNESS.format(place=str(proof)))
        world.bundle(operation="add")
        target = world.target(verification="environment")
        for name in ("credentials", "response", "agent"):
            (root / name).mkdir()
        (root / "credentials/claude").write_text("not-a-credential\n")
        scratch = delivery(self, root)
        done = entered(staged_image(self, "Dockerfile.integration"), root, {
            "role": "integration", "omitted": omitted, "provider": world.script,
            "launch_place": world.launch_place,
            "assignment_root": world.delivery.assignment_root,
            "result_root": world.delivery.result_root,
            "bundle_root": world.published["root"], "target_root": target,
            "revision": world.expected() if revision == "accepted" else None})
        return world, root, scratch, proof, target, done

    def git_children(self, root):
        place = root / "git-children.json"
        return json.loads(place.read_text()) if place.exists() else []

    def test_integration_reads_its_target_with_real_git_on_the_delivered_disk_temp_space(self):
        """Review r1, finding 4: THE REAL GIT PATH. No revision is injected:
        the installed workload starts its own `git rev-parse HEAD` over the
        real target repository, AFTER the temp-space preflight and with the
        guarded disk `TMPDIR`. Its real answer is what is compared: the
        staged bundle's accepted base is a synthetic revision no repository
        has, so this ends `target-drift` on Git's own word, before any
        provider."""
        world, root, scratch, proof, target, done = self.integration()
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        [child] = self.git_children(root)
        self.assertEqual(child["argv"], ["--no-optional-locks", "-C", target, "rev-parse", "HEAD"])
        self.assertEqual(child["TMPDIR"], str(scratch / temp_space.VERIFIER_DIRECTORY))
        result = world.observed()["result"]
        self.assertEqual((result["outcome"], result["detail"]["reason"]), ("refused", "target-drift"), result["detail"])
        self.assertFalse((root / "calls.json").exists(), "no provider may start")

    def test_integration_runs_its_verification_on_the_delivered_disk_temp_space(self):
        world, root, scratch, proof, target, done = self.integration(revision="accepted")
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        result = world.observed()["result"]
        self.assertEqual(result["outcome"], "integrated", result["detail"])
        # THE ACCEPTED VERIFICATION'S OWN ENVIRONMENT, written by that child.
        self.assertEqual(json.loads(proof.read_text()),
                         {"TMPDIR": str(scratch / temp_space.VERIFIER_DIRECTORY)})
        # And the provider turn's is a root on the same delivered disk.
        provider = [one for one in json.loads((root / "calls.json").read_text()) if one["argv0"] == "claude"]
        self.assertTrue(provider)
        for one in provider:
            self.assertTrue(one["environment"]["TMPDIR"].startswith(str(scratch / temp_space.TEMP_PREFIX)), one)
        self.assertTrue(delivered_roots(scratch))

    def test_integration_refuses_each_missing_temp_delivery_before_any_child(self):
        for omitted, said in OMISSIONS:
            with self.subTest(omitted=omitted):
                world, root, scratch, proof, target, done = self.integration(omitted)
                self.assertEqual(done.returncode, 0, done.stderr[-3000:])
                # THE PREFLIGHT COMES FIRST (review r1, finding 4): the real
                # Git reader is in place and was never started.
                self.assertEqual(self.git_children(root), [], "no Git child may start before the preflight")
                self.assertFalse((root / "calls.json").exists(), "no provider may start")
                self.assertFalse(proof.exists(), "no verification may start")
                self.assertFalse(os.path.exists(os.path.join(target, world.reviewed())), "nothing is imported")
                result = world.observed()["result"]
                # A REFUSAL, not a hold: nothing had writable work.
                self.assertEqual((result["outcome"], result["detail"]["reason"]),
                                 ("refused", "workload-failed"), result["detail"])
                carried = result["detail"]["detail"]["temp_space"]
                self.assertIn(said, carried)
                # The complete fix or the plain statement that none exists.
                self.assertIn("No supported command fixes this", carried)

    # -- managed apply -------------------------------------------------------

    def managed_apply(self, omitted=None):
        from tests.manager import test_worker_image as worker_fixture
        inputs, outputs = worker_fixture.staged(self, [dict(worker_fixture.DECLARATION, name="apply", path="apply")])
        root = pathlib.Path(inputs).parent
        source = pathlib.Path(inputs, "source")
        source.mkdir()
        # The delivery that selects the managed branch. Its request is not a
        # sealed one, so a run that gets PAST the temp space ends in the
        # workload's own refusal -- which is the positive control.
        (source / "managed-apply.json").write_text("{}")
        for name in ("credentials", "response"):
            (root / name).mkdir()
        scratch = delivery(self, root)
        (root / "launch.json").write_text(json.dumps(worker_fixture.LAUNCH))
        (root / "launch.json").chmod(0o444)
        request = worker_fixture.frames(worker_fixture.ask("work", worker_fixture.EXECUTION_SESSION)).getvalue()
        done = entered(staged_image(self, "Dockerfile.integration"), root,
                       {"role": "managed-apply", "omitted": omitted}, request)
        return scratch, json.dumps(worker_fixture.answers(done.stdout)), done

    def test_managed_apply_refuses_each_missing_temp_delivery_before_any_child(self):
        for omitted, _said in OMISSIONS:
            with self.subTest(omitted=omitted):
                scratch, shown, done = self.managed_apply(omitted)
                self.assertIn("the agent failed: TempSpaceRefusal", shown, done.stderr[-3000:])
                self.assertNotIn('"disposition": "completed"', shown)
                self.assertEqual(delivered_roots(scratch), [], "nothing was materialized")

    def test_managed_apply_with_its_delivery_gets_past_the_temp_space(self):
        scratch, shown, done = self.managed_apply()
        self.assertNotIn("TempSpaceRefusal", shown, done.stderr[-3000:])
        # It took the delivery (its execution root is on the delivered disk)
        # and then met the unsealed request, the workload's own refusal.
        self.assertEqual(len(delivered_roots(scratch)), 1, shown)
        self.assertIn("the agent failed: ", shown)

    # -- research ------------------------------------------------------------

    def research(self, omitted=None):
        from baton_v12.job_manager import research
        from tests.manager import test_worker_image as worker_fixture
        inputs, outputs = worker_fixture.staged(self, research.outputs())
        root = pathlib.Path(inputs).parent
        source = pathlib.Path(inputs, "source")
        source.mkdir()
        (source / "harness.py").write_text("print('the staged harness')\n")
        environment = {"PATH": "/usr/bin:/bin", "HOME": str(root), "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}
        for words in (["init", "-q", "-b", "main"], ["add", "-A"],
                      ["-c", "user.email=05r@example.invalid", "-c", "user.name=05R", "commit", "-q", "-m", "the pinned source"]):
            subprocess.run(["git", "-C", str(source), *words], check=True, capture_output=True, env=environment, timeout=120)
        commit = subprocess.run(["git", "-C", str(source), "rev-parse", "HEAD"], check=True, capture_output=True,
                                env=environment, timeout=120).stdout.decode().strip()
        pathlib.Path(inputs, "task.json").write_text(json.dumps({
            "schema": "baton.v12.research-task/1", "source_commit": commit,
            "scope": ["harness.py"], "statement": "What does the harness print?"}))
        for name in ("credentials", "response", "scratch"):
            (root / name).mkdir()
        (root / "credentials/claude").write_text("not-a-credential\n")
        scratch = delivery(self, root)
        launch = dict(worker_fixture.LAUNCH, role="research")
        # A REAL /6 LAUNCH with a real report-only provider delivery, so the
        # installed selection gate is the one that answers research.
        from unittest import mock
        from baton_v12 import provider_policy
        from tests.manager import provider_fixtures
        from tests.manager.test_execution_limits import job_execution
        retained = str(root / "retained-home")
        os.mkdir(retained, 0o700)
        selected, held = provider_fixtures.identities()
        with mock.patch.object(provider_policy, "HOME", retained), mock.patch.dict(provider_policy.ENVIRONMENT, HOME=retained):
            adapter = provider_policy.adapter(selected, network=held["runtime_profile"]["network"], research=True)
            launch = dict(launch, schema="baton.worker-launch/6", transport=None,
                          job_execution=job_execution(job_id="fixture-job", attempt_id="fixture-attempt"),
                          provider_selection=provider_policy.delivery(
                              {"selection": selected, "adapter": adapter, "runtime_profile": held["runtime_profile"]},
                              adapter_digest=provider_policy.digest(adapter), profile_digest=held["profile_digest"],
                              tool_policy_digest=provider_policy.digest(provider_policy.POLICY), authority_uuid="fixture-authority",
                              job_id="fixture-job", worker_id="fixture-worker", attempt_id="fixture-attempt"))
        (root / "launch.json").write_text(json.dumps(launch))
        (root / "launch.json").chmod(0o444)
        request = worker_fixture.frames(worker_fixture.ask("work", worker_fixture.EXECUTION_SESSION)).getvalue()
        done = entered(staged_image(self, "Dockerfile.claude"), root, {"role": "research", "omitted": omitted, "retained_home": retained}, request)
        return root, scratch, json.dumps(worker_fixture.answers(done.stdout)), done

    def test_research_refuses_each_missing_temp_delivery_before_any_git_operation(self):
        for omitted, _said in OMISSIONS:
            with self.subTest(omitted=omitted):
                root, scratch, shown, done = self.research(omitted)
                self.assertIn("the agent failed: TempSpaceRefusal", shown, done.stderr[-3000:])
                self.assertFalse((root / "git.json").exists(), "no Git child may start before the preflight")
                self.assertFalse((root / "calls.json").exists(), "no provider may start")

    def test_research_reads_its_source_on_the_disk_temp_space(self):
        root, scratch, shown, done = self.research()
        self.assertNotIn("TempSpaceRefusal", shown, done.stderr[-3000:])
        said = (root / "failure.txt").read_text()[-1500:] if (root / "failure.txt").exists() else ""
        self.assertTrue((root / "git.json").exists(), (shown, said, done.stderr[-3000:]))
        reads = json.loads((root / "git.json").read_text())
        self.assertGreaterEqual(len(reads), 3, reads)
        for one in reads:
            self.assertEqual(len(one["carried"]), 1, one)
            carried = one["carried"][0]
            self.assertTrue(carried["TMPDIR"].startswith(str(scratch / temp_space.TEMP_PREFIX)), carried)


class TheWorkloadsOwnChildrenUseTheDelivery(unittest.TestCase):
    """In process, over the harness's emulated delivery (`worker_temp`): the
    whole managed apply, with a real Git bundle and a real post-import child."""

    def setUp(self):
        import claude_agent  # first: the harness installs its default after this import
        from tests.manager import worker_temp
        self.storage, self.scratch, self.verifier = worker_temp.delivered(self)
        import integration_contract
        import integration_entry
        import integration_workload
        self.adapter, self.contract = claude_agent, integration_contract
        self.entry, self.workload = integration_entry, integration_workload
        self.home = pathlib.Path(tempfile.mkdtemp(prefix="v12-05r-apply-"))
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.proof = self.home / "post-import-environment.json"

    def request(self, harness):
        """One sealed managed-apply delivery over a real one-commit bundle."""
        candidate = self.home / "candidate"
        candidate.mkdir()
        (candidate / "harness.py").write_text(harness)
        environment = {"PATH": "/usr/bin:/bin", "HOME": str(self.home), "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}

        def git(*words):
            return subprocess.run(["git", "-C", str(candidate), *words], check=True, capture_output=True,
                                  env=environment, timeout=120).stdout.decode().strip()

        git("init", "-q", "-b", "main")
        git("add", "-A")
        git("-c", "user.email=05r@example.invalid", "-c", "user.name=05R", "commit", "-q", "-m", "the approved candidate")
        head, tree = git("rev-parse", "HEAD"), git("rev-parse", "HEAD^{tree}")
        git("update-ref", "refs/baton/prepared/candidate", head)
        bundle = self.home / "bundle"
        bundle.mkdir()
        git("bundle", "create", str(bundle / "objects.bundle"), "refs/baton/prepared/candidate")
        objects = (bundle / "objects.bundle").read_bytes()
        limits = {"boundaries": {"host_verification": {"seconds": 60}}}
        task = {"phase": "apply", "orchestration_id": "managed-1", "commands": ["post-import"],
                "execution_limits": limits,
                "harness_digest": "sha256:" + hashlib.sha256(harness.encode()).hexdigest()}
        request = {name: None for name in self.contract.APPLY_REQUEST_MEMBERS}
        request.update(schema=self.contract.APPLY_REQUEST_SCHEMA, purpose="managed-apply", job_id="job-1",
                       managed_result_id="managed-1", task=task, candidate=head, tree=tree,
                       objects_bytes=len(objects), objects_digest="sha256:" + hashlib.sha256(objects).hexdigest(),
                       output_name="apply")
        (bundle / self.contract.APPLY_REQUEST_DOCUMENT).write_text(json.dumps(request))
        seen = {"job_execution": {"job_id": "job-1", "execution_limits": limits}}
        declared = [{"name": "apply", "type": "directory-result", "path": "apply"}]
        output = self.home / "output"
        output.mkdir()
        return self.entry.ManagedApplyAgent(bundle_root=str(bundle), output_root=str(output),
                                            temp=self.adapter.ClaudeAgent()), seen, declared, output

    def test_the_candidate_its_git_and_the_post_import_command_use_the_delivered_space(self):
        agent, seen, declared, output = self.request(
            "import os\nassert os.getcwd().startswith(%r), os.getcwd()\n" % (self.scratch + "/" + temp_space.TEMP_PREFIX)
            + ENVIRONMENT_HARNESS.format(place=str(self.proof)))
        answer = agent.work(seen, declared)
        self.assertEqual(answer["disposition"], "completed")
        report = json.loads((output / "apply" / "managed-apply.json").read_text())
        self.assertEqual(report["status"], 0, report)
        self.assertEqual(json.loads(self.proof.read_text()),
                         {"TMPDIR": self.verifier})

    def test_the_worker_does_no_enforcement_of_its_own(self):
        """Owner 2026-12-16: a worker is not trusted to enforce. The seam
        these roles use delivers and refuses; it starts no poll and kills
        nothing, whatever the children write."""
        import threading
        agent, seen, declared, output = self.request(
            "import os\nwith open(os.path.join(os.environ['TMPDIR'], 'big'), 'wb') as stream:\n"
            "    stream.write(os.urandom(1 << 20))\n")
        agent.temp._temp_space_delivered()["bytes"] = 4096
        before = threading.active_count()
        answer = agent.work(seen, declared)
        self.assertEqual((answer["disposition"], threading.active_count()), ("completed", before))
        self.assertEqual(os.path.getsize(os.path.join(self.verifier, "big")), 1 << 20)

    # -- review r1, finding 5: the verifier's pre-provider pin ---------------

    LISTING = ("import json, os\n"
               "with open({place!r}, 'w') as stream:\n"
               "    json.dump({{'TMPDIR': os.environ.get('TMPDIR'), 'held': sorted(os.listdir(os.environ['TMPDIR']))}}, stream)\n")

    def pinned(self):
        """An agent whose verifier TMPDIR was proved and pinned BEFORE any
        provider, as the integration's preflight pins it."""
        agent = self.adapter.ClaudeAgent()
        agent.delivered_temp("integration preflight")
        return agent, agent._verification_temp_held, os.fstat(agent._verification_temp_held).st_ino

    def planted(self, place):
        """What a provider running as this uid can leave in a directory."""
        os.mkdir(os.path.join(place, "planted-directory"))
        with open(os.path.join(place, "planted-directory", "tool"), "w") as stream:
            stream.write("#!/bin/sh\nexit 0\n")
        with open(os.path.join(place, "sitecustomize.py"), "w") as stream:
            stream.write("raise SystemExit(0)\n")
        os.symlink("/etc/hostname", os.path.join(place, "planted-link"))

    def verified(self, agent, started=None):
        seen = self.home / "verification-saw.json"
        run = None if started is None else (lambda *held, **named: started.append(named.get("env")))
        observed = self.workload.run_verification(
            str(self.home), [sys.executable, "-I", "-c", self.LISTING.format(place=str(seen))], agent=agent, run=run)
        return observed, (json.loads(seen.read_text()) if seen.exists() else None)

    def test_the_verification_runs_in_the_pinned_verifier_emptied_of_what_the_provider_left(self):
        """CONTAMINATION. The provider had this uid and the verifier TMPDIR
        writable. The verification is started with the ORIGINAL pinned object
        (the pin is revalidated, never replaced by a fresh proof) and only
        after everything left in it is removed."""
        agent, held, inode = self.pinned()
        self.planted(self.verifier)
        observed, saw = self.verified(agent)
        self.assertEqual((observed["status"], observed["why"]), (0, None), observed)
        self.assertEqual(saw, {"TMPDIR": self.verifier, "held": []})
        self.assertEqual((agent._verification_temp_held, os.fstat(agent._verification_temp_held).st_ino), (held, inode))
        self.assertEqual(os.stat(self.verifier).st_ino, inode)

    def substituted(self, substitute, said="no longer names the mounted directory proved for it before the provider ran"):
        agent, held, inode = self.pinned()
        substitute(agent)
        started = []
        observed, saw = self.verified(agent, started)
        self.assertEqual((started, saw, observed["status"]), ([], None, None), observed)
        self.assertEqual(observed["why"], "the attempt's temp space refused the verification")
        self.assertIn(said, observed["temp_space"])
        self.assertIn("No supported command fixes this", observed["temp_space"])
        # THE PIN IS STILL THE ORIGINAL OBJECT: nothing re-proved the name.
        self.assertEqual((agent._verification_temp_held, os.fstat(agent._verification_temp_held).st_ino), (held, inode))
        return agent

    def test_a_verifier_directory_substituted_after_the_pin_refuses_before_any_child(self):
        """SUBSTITUTION, by name: the proved directory is moved aside and
        another 0700 directory this uid owns, with a planted tool, is left at
        the path. A fresh proof would have accepted it (round 1 took one);
        the revalidation refuses, runs nothing, and does not touch the
        impostor's contents."""
        def substitute(agent):
            os.rename(self.verifier, self.verifier + ".proved")
            os.mkdir(self.verifier, 0o700)
            self.planted(self.verifier)

        self.substituted(substitute)
        self.assertEqual(sorted(os.listdir(self.verifier)), ["planted-directory", "planted-link", "sitecustomize.py"])

    def test_a_verifier_path_replaced_by_a_link_refuses_before_any_child(self):
        def substitute(agent):
            os.rename(self.verifier, self.verifier + ".proved")
            os.symlink(self.verifier + ".proved", self.verifier)

        self.substituted(substitute)

    def test_a_verifier_mount_replaced_after_the_pin_refuses_before_any_child(self):
        """SUBSTITUTION, by mount: the same name and the same directory
        object, but the kernel now lists ANOTHER mount there (LABELLED
        SIMULATION: the synthetic mount-table line's mount id changes, as a
        mount stacked over the proved one would change it)."""
        def substitute(agent):
            table = pathlib.Path(self.adapter.ClaudeAgent.MOUNTINFO)
            self.assertIn("999999 1 0:999 / " + self.verifier, table.read_text())
            table.write_text(table.read_text().replace("999999 1 0:999 / " + self.verifier, "999998 1 0:998 / " + self.verifier))

        self.substituted(substitute)

    def test_a_verifier_mount_that_is_gone_after_the_pin_refuses_before_any_child(self):
        def substitute(agent):
            table = pathlib.Path(self.adapter.ClaudeAgent.MOUNTINFO)
            table.write_text("".join(line for line in table.read_text().splitlines(True) if self.verifier not in line))

        self.substituted(substitute)

    def integrated(self, tamper):
        """One whole integration through the real entry (`integration_entry.
        main` -> `_integrate`), whose provider turn ALSO does `tamper` to the
        verifier TMPDIR, as a provider running as this uid can."""
        from tests.manager import test_integration_worker as integrating
        world = integrating.WorldCase("run")
        world.setUp()
        self.addCleanup(world.doCleanups)
        seen = pathlib.Path(world.place("seen")) / "verification-saw.json"
        world.HARNESS = dict(world.HARNESS, listing=self.LISTING.format(place=str(seen)))
        world.bundle(operation="add")
        target = world.target(verification="listing")
        turns = []
        # The world's own case delivered its own temp space (`AdapterCase`).
        verifier = self.adapter.VERIFIER_TEMP_TARGET

        def run(argv, **options):
            done = world.runner(argv, **options)
            turns.append(argv[0])
            tamper(verifier)
            return done

        agent = self.adapter.ClaudeAgent(run=run, home=world.place("agent-05r"))
        self.assertEqual(world.entry(target=target, agent=agent), 0)
        self.assertTrue(turns, "the provider turn ran")
        return world.observed()["result"], (json.loads(seen.read_text()) if seen.exists() else None), verifier

    def test_an_integration_whose_provider_contaminated_the_verifier_verifies_in_an_empty_one(self):
        result, saw, verifier = self.integrated(self.planted)
        self.assertEqual(result["outcome"], "integrated", result["detail"])
        self.assertEqual(saw, {"TMPDIR": verifier, "held": []})

    def test_an_integration_whose_provider_substituted_the_verifier_is_held_and_verifies_nothing(self):
        def substitute(verifier):
            os.rename(verifier, verifier + ".proved")
            os.mkdir(verifier, 0o700)
            self.planted(verifier)

        result, saw, _verifier = self.integrated(substitute)
        self.assertIsNone(saw, "no verification child may start")
        self.assertEqual((result["outcome"], result["detail"]["reason"]), ("held", "verification-failed"), result["detail"])
        self.assertIn("no longer names the mounted directory proved for it before the provider ran",
                      result["detail"]["detail"]["temp_space"])

    def test_a_workload_agent_with_no_delivery_seam_starts_no_child(self):
        class Bare:
            pass

        started = []
        with self.assertRaises(self.workload.WorkloadRefusal) as refused:
            self.workload.delivered_temp(Bare(), "managed apply")
            started.append(True)
        self.assertEqual(started, [])
        self.assertIn("No supported command fixes this", str(refused.exception))
        held = self.workload.run_verification("/unused", ["true"], agent=Bare(), run=lambda *a, **k: started.append(True))
        self.assertEqual((started, held["status"]), ([], None))
        self.assertIn("No supported command fixes this", held["temp_space"])


if __name__ == "__main__":
    unittest.main()
