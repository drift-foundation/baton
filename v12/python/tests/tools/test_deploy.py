"""Job 04A: `just deploy <instance> <version|staged-id>` and `just channel`, on stand-in instances.

DETERMINISTIC AND OFFLINE; NO LIVE DEPLOY. Each instance is a disposable
destination under a temporary directory with real SQLite stores carrying schema
versions. Its `status`, `stop` and `start` are answered by the injected runner
(`tests/tools/release_fixture.py`); `upgrade-runtime` runs the REAL
`runtime_upgrade.upgrade` against the unpacked runtime, with the durable status
read substituted. What is proved: the checksum is verified before anything
stops; executing work, a staged build on a release instance and a version older
than the stores are refused before anything stops, each naming its fix; the
order is stop -> upgrade-runtime -> start; and `identity` is checked against the
manifest afterwards.
"""
import io
import json
import os
from pathlib import Path
import sys
import unittest

_DISTRIBUTION = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_DISTRIBUTION))
sys.path.insert(1, str(_DISTRIBUTION / "src"))
from tools import instance, release, release_label  # noqa: E402
from tests.tools import release_fixture  # noqa: E402

VERSION = "12.0.0-rc.1"


class DeployFixture(release_fixture.Fixture):
    def setUp(self):
        super().setUp()
        self.released = self.release(VERSION)
        self.staged = self.base / "staged" / "snapshots" / json.loads(
            (self.released / "MANIFEST.json").read_text())["staged_build"]
        self.homes = self.top / "instances"
        self.environ = {release.INSTANCES_ENV: str(self.homes)}

    def deploy(self, place, target):
        return release.deploy(str(place), target, base=self.base, stream=self.stream, run=self.run,
                              environ=self.environ)

    def verbs(self):
        # The verb, under its noun when the runtime serves 01L S6e spellings.
        return [next(a for a in c[1:] if not a.startswith("-") and not a.startswith("/")
                     and a not in ("instance", "scheduler"))
                for c in self.run.calls if c[0] != "git"]

    def refused(self, place, target):
        before = (place.read_bytes(), instance.manifest(place.parent / "distro")["digest"])
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.deploy(place, target)
        self.assertEqual((place.read_bytes(), instance.manifest(place.parent / "distro")["digest"]), before)
        self.assertNotIn("stop", self.verbs())
        return str(refused.exception)


class ADeployReplacesTheRuntime(DeployFixture):
    def test_a_release_is_verified_unpacked_and_installed_stop_upgrade_start(self):
        place = self.instance()
        self.run.calls.clear()
        self.assertEqual(self.deploy(place, VERSION), 0)
        # The coming runtime is asked what it serves before anything stops.
        self.assertEqual(self.verbs(), ["status", "identity", "stop", "upgrade-runtime", "start", "identity"])
        upgrade = [c for c in self.run.calls if "upgrade-runtime" in c][0]
        # Run FROM the unpacked runtime, which is then removed.
        self.assertEqual(upgrade[0], upgrade[upgrade.index("--distro") + 1] + "/" + release.COMMAND)
        self.assertFalse(os.path.exists(upgrade[0]))
        manifest = json.loads((self.released / "MANIFEST.json").read_text())
        installed = instance.read(place)
        self.assertEqual(installed["runtime"]["digest"], manifest["runtime"]["digest"])
        self.assertEqual(installed["identity"]["release"], VERSION)
        self.assertEqual(release_label.stated(release_label.read(place.parent / "distro")), VERSION)
        self.assertEqual(installed["channel"] if "channel" in installed else "dev", "dev")
        self.assertIn("deployed " + VERSION, self.stream.getvalue())
        # Job 015: upgrade-runtime took the Authority's in-place step.
        self.assertEqual(self.run.stepped, [instance.layout(str(place.parent))["authority_store"]])
        # The stores are untouched and the retired runtime is kept.
        self.assertTrue(any(p.name.startswith("distro.retired-") for p in place.parent.iterdir()))

    def test_a_staged_build_deploys_to_a_dev_instance_and_by_directory_name(self):
        place = self.instance(channel="dev")
        self.assertEqual(release.deploy(place.parent.parent.name, self.staged.name, base=self.base,
                                        stream=self.stream, run=self.run, environ=self.environ), 0)
        self.assertEqual(instance.read(place)["identity"]["release"], "staged " + self.staged.name)

    def test_a_release_instance_accepts_a_release(self):
        place = self.instance(channel="release")
        self.assertEqual(self.deploy(place, VERSION), 0)

    def test_deploying_what_already_runs_changes_nothing(self):
        place = self.instance()
        self.deploy(place, VERSION)
        self.run.calls.clear()
        self.assertEqual(self.deploy(place, VERSION), 0)
        self.assertEqual(self.verbs(), [])

    def test_rollback_is_deploying_the_older_version(self):
        place = self.instance()
        self.deploy(place, VERSION)
        self.assertEqual(self.deploy(place, self.staged.name), 0)
        self.assertEqual(instance.read(place)["identity"]["release"], "staged " + self.staged.name)


class ADeployRefusesBeforeStopping(DeployFixture):
    def test_a_staged_build_on_a_release_instance_names_just_release(self):
        place = self.instance(channel="release")
        said = self.refused(place, self.staged.name)
        self.assertIn("with main at " + self.commit + ", just release <version>", said)
        self.assertIn("just deploy " + str(place.parent) + " <version>", said)

    def test_a_damaged_archive_is_refused_by_its_checksum(self):
        place = self.instance()
        archive = self.released / ("baton-" + VERSION + "-linux-x86_64.tar.gz")
        os.chmod(self.released, 0o755)
        os.chmod(archive, 0o644)
        archive.write_bytes(archive.read_bytes() + b"\0")
        said = self.refused(place, VERSION)
        self.assertIn("SHA256SUMS", said)
        self.assertIn("just release", said)

    def test_a_changed_staged_runtime_is_refused(self):
        place = self.instance()
        (self.staged / "distro" / "_internal" / "lib.so").write_text("tampered")
        said = self.refused(place, self.staged.name)
        self.assertIn("just build " + self.commit, said)

    def test_executing_work_is_refused_naming_the_drain(self):
        place = self.instance()
        self.run.status = {"canonical": True, "jobs": [{"job_id": "job-a", "stages": [
            {"stage_id": "job-a/implementation", "state": "running", "runtime": {"execution_runtime": "running"}}]}]}
        said = self.refused(place, VERSION)
        self.assertIn("job-a/implementation is running", said)
        self.assertIn("manager drain-admissions --instance " + str(place), said)
        # 035: the rc.1 runtime still takes its former retry operand.
        self.assertIn(" --operation-id deploy-", said)
        self.assertIn("just deploy " + str(place.parent) + " " + VERSION, said)

    def test_an_unreadable_status_is_refused(self):
        place = self.instance()
        self.run.fail["status"] = "the store is locked"
        said = self.refused(place, VERSION)
        self.assertIn("status --instance", said)

    def test_a_version_older_than_the_stores_is_refused_naming_the_converter(self):
        place = self.instance(schemas=dict(release_fixture.SCHEMAS, job_store=20))
        said = self.refused(place, VERSION)
        self.assertIn("job_store is at schema 20", said)
        self.assertIn("tools.job_store_conversion", said)
        self.assertIn("just build <sha> && just deploy", said)

    def test_stores_needing_a_forward_conversion_name_the_converting_upgrade(self):
        place = self.instance(schemas=dict(release_fixture.SCHEMAS, authority_store=9))
        said = self.refused(place, VERSION)
        self.assertIn("tools.authority_conversion", said)
        self.assertIn("upgrade --instance " + str(place) + " --distro <dir>/distro", said)

    def test_a_runtime_older_than_job_015_is_refused_for_a_schema_11_authority(self):
        # Owner ruling 2026-12-15 (b): rolling back to a runtime that serves
        # Authority 10 would nominate revision-1 text; it is refused, naming
        # a deploy that serves the store.
        place = self.instance(schemas=dict(release_fixture.SCHEMAS, authority_store=11))
        said = self.refused(place, VERSION)
        self.assertIn("authority_store is at schema 11", said)
        self.assertIn("in-place upgrade-runtime step", said)
        self.assertIn("no converter goes back", said)
        self.assertIn("just build <sha> && just deploy", said)

    def test_authority_10_to_11_needs_no_separate_conversion(self):
        # Forward, `upgrade-runtime` steps it in place, so deploy proceeds.
        serves = dict(release_fixture.SCHEMAS, authority_store=11)
        self.assertEqual(release.compatibility(dict(release_fixture.SCHEMAS), serves), ("ok", ""))
        self.assertEqual(release.compatibility(dict(release_fixture.SCHEMAS, authority_store=9), serves)[0], "converts")
        self.assertEqual(release.compatibility(dict(release_fixture.SCHEMAS, authority_store=11), release_fixture.SCHEMAS)[0], "too-old")

    def test_an_unknown_target_names_just_releases(self):
        place = self.instance()
        self.assertIn("just releases", self.refused(place, "12.9.9"))

    def test_an_unknown_instance_names_just_releases(self):
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.deploy(self.top / "nowhere", VERSION)
        self.assertIn("just releases", str(refused.exception))


class AFailedStepNamesTheWayOn(DeployFixture):
    def test_a_failed_start_leaves_the_new_runtime_and_names_both_ways_on(self):
        place = self.instance()
        self.run.fail["start"] = "port in use"
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.deploy(place, VERSION)
        said = str(refused.exception)
        self.assertIn("start failed (port in use)", said)
        self.assertIn("just start " + str(place.parent), said)
        self.assertIn("rerun just deploy " + str(place.parent) + " " + VERSION, said)

    def test_a_failed_upgrade_restarts_the_installed_runtime(self):
        place = self.instance()
        before = instance.read(place)["runtime"]
        self.run.fail["upgrade-runtime"] = "store busy"
        self.run.calls.clear()
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.deploy(place, VERSION)
        self.assertEqual(self.verbs(), ["status", "identity", "stop", "upgrade-runtime", "start"])
        # The restart addresses the runtime still installed, in its own spelling.
        self.assertEqual(self.run.spoken[-1], ("start", False))
        self.assertEqual(self.run.calls[-1][1], "start")
        self.assertIn("the installed runtime was started again", str(refused.exception))
        self.assertEqual(instance.read(place)["runtime"], before)
        # 04X: it names the step to run by hand, not "fix the cause".
        self.assertNotIn("fix the cause", str(refused.exception))
        self.assertIn("instance upgrade-runtime --instance " + str(place), str(refused.exception))
        self.assertIn("just start " + str(place.parent), str(refused.exception))

    def test_an_identity_that_disagrees_with_the_manifest_is_refused_naming_a_rollback(self):
        place = self.instance()
        original = self.run

        def lying(argv, **kw):
            done = original(argv, **kw)
            if argv[-1] == "identity":
                said = json.loads(done.stdout)
                said["release"] = "dev build"
                done.stdout = json.dumps(said)
            return done
        with self.assertRaises(release.ReleaseRefusal) as refused:
            release.deploy(str(place), VERSION, base=self.base, stream=self.stream, run=lying, environ=self.environ)
        self.assertIn("roll back: just deploy " + str(place.parent) + " <previous version>", str(refused.exception))


class AnInterruptedUpgradeIsFinishedByTheRerun(DeployFixture):
    """01L S6d (review of S6e): a deploy that fails between the runtime swap and
    the selector's republication leaves the stack stopped, the intent behind
    and a selector `status` refuses. The rerun it names resumes that upgrade
    instead of stopping at the status read."""

    def interrupted(self, place):
        from unittest import mock
        from tools import runtime_upgrade
        real = instance.publish
        calls = []

        def publish(where, document):
            calls.append(str(where))
            if str(where) == str(place):
                raise OSError("injected: the selector write failed after the swap")
            return real(where, document)
        with mock.patch.object(runtime_upgrade.instance, "publish", publish), \
                self.assertRaises(release.ReleaseRefusal) as refused:
            self.deploy(place, VERSION)
        intent = place.parent / runtime_upgrade.INTENT
        self.assertTrue(intent.exists())
        # Swapped, not published: the installed command now refuses its selector.
        self.assertNotEqual(instance.read(place)["runtime"]["digest"],
                            instance.manifest(place.parent / "distro")["digest"])
        return str(refused.exception), intent

    def test_the_rerun_resumes_the_recorded_upgrade_and_starts_the_new_runtime(self):
        place = self.instance()
        said, intent = self.interrupted(place)
        self.assertIn("restarting the installed runtime also failed", said)
        self.assertIn("just deploy " + str(place.parent) + " " + VERSION + " resumes a recorded upgrade", said)
        self.run.calls.clear()
        self.run.spoken.clear()
        self.assertEqual(self.deploy(place, VERSION), 0)
        # No status read and no stop: the stack is stopped and the selector
        # cannot be verified until the recorded upgrade publishes it.
        self.assertEqual(self.verbs(), ["identity", "upgrade-runtime", "start", "identity"])
        self.assertIn("resuming the runtime upgrade recorded at " + str(intent), self.stream.getvalue())
        self.assertFalse(intent.exists())
        manifest = json.loads((self.released / "MANIFEST.json").read_text())
        self.assertEqual(instance.read(place)["runtime"]["digest"], manifest["runtime"]["digest"])
        self.assertEqual(self.run.spoken[-2:], [("start", True), ("identity", True)])

    def test_another_target_is_refused_naming_the_command_that_finishes_it(self):
        place = self.instance()
        _, intent = self.interrupted(place)
        self.run.calls.clear()
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.deploy(place, self.staged.name)
        said = str(refused.exception)
        self.assertIn(str(intent) + " records an interrupted runtime upgrade", said)
        self.assertIn("instance upgrade-runtime --instance " + str(place) + " --distro '<distro>'", said)
        self.assertIn("just deploy " + str(place.parent), said)
        self.assertEqual(self.run.calls, [])
        self.assertTrue(intent.exists())


class AnUnreadableIntentIsRefusedNamingTheFix(DeployFixture):
    def test_a_non_object_or_torn_intent_refuses_without_a_traceback(self):
        from tools import runtime_upgrade
        for text in ("[1, 2]", "{\"to\": {\"runtime\": {}}}", "{torn", "{\"to\": {\"runtime\": {\"digest\": 7}}}"):
            with self.subTest(text=text):
                place = self.instance(name="T" + str(abs(hash(text)) % 10 ** 6))
                intent = place.parent / runtime_upgrade.INTENT
                intent.write_text(text)
                said = self.refused(place, VERSION)
                self.assertIn(str(intent) + " is not a runtime upgrade intent this deploy can read", said)
                self.assertIn("instance upgrade-runtime --instance " + str(place), said)
                self.assertIn("mv " + str(intent) + " " + str(intent) + ".unreadable", said)
                self.assertIn("rerun just deploy " + str(place.parent) + " " + VERSION, said)
                self.assertEqual(intent.read_text(), text)


class EachRuntimeInItsOwnSpelling(DeployFixture):
    """01L S6e, owner RULINGS 2026-12-15: `just deploy` addresses the runtime
    it stops and the one it installs each in the spelling that runtime serves,
    detected from the runtime's identity (never by trying one and reading a
    refusal), and rewrites the deployed justfile for the runtime installed."""

    def test_an_rc1_shaped_instance_deploys_to_the_new_runtime_and_its_justfile_follows(self):
        from tools import bootstrap
        place = self.instance()
        places = instance.layout(str(place.parent))
        old = bootstrap.deployed_justfile(places, instance.read(place)["identity"])
        Path(places["justfile"]).write_text(old)
        self.assertIn('" start --instance', old)
        self.run.calls.clear()
        self.assertEqual(self.deploy(place, VERSION), 0)
        lifecycle = [c[1:3] for c in self.run.calls if c[0] != "git" and "identity" not in c and "status" not in c]
        self.assertEqual(lifecycle, [["stop", "--instance"], ["instance", "upgrade-runtime"], ["instance", "start"]])
        self.assertEqual([one for one in self.run.spoken if one[0] in ("stop", "upgrade-runtime", "start")],
                         [("stop", False), ("upgrade-runtime", True), ("start", True)])
        text = Path(places["justfile"]).read_text()
        self.assertEqual(text, bootstrap.deployed_justfile(places))
        for verb in ("start", "stop", "repository"):
            self.assertIn('" instance ' + verb + ' --instance', text)
        self.assertEqual(instance.read(place)["identity"]["cli_spelling"], 2)
        # A second deploy of a newer runtime stops it in the new spelling too.
        self.run.calls.clear()
        self.run.spoken.clear()
        self.assertEqual(self.deploy(place, self.staged.name), 0)
        self.assertEqual([one for one in self.run.spoken if one[0] in ("stop", "upgrade-runtime", "start")],
                         [("stop", True), ("upgrade-runtime", True), ("start", True)])

    def test_the_drain_named_for_executing_work_is_the_installed_runtime_s(self):
        place = self.instance()
        self.assertEqual(self.deploy(place, VERSION), 0)
        self.run.calls.clear()
        self.run.status = {"canonical": True, "jobs": [{"job_id": "job-a", "stages": [
            {"stage_id": "job-a/implementation", "state": "running", "runtime": {"execution_runtime": "running"}}]}]}
        said = self.refused(place, self.staged.name)
        self.assertIn("scheduler drain --instance " + str(place), said)
        self.assertNotIn("manager drain-admissions", said)
        # 035: this fixture's installed runtime reports `cli_spelling` 2: the
        # S6 nouns with the former operand; spelling 3 takes `--request-id`.
        self.assertIn(" --operation-id deploy-", said)
        self.assertNotIn("--request-id", said)


class AnAdapterChangeDeploysTheReleaseImages(DeployFixture):
    """Job 04X, field incident 2026-12-15: release 38 reworded the worker
    instructions every adapter embeds, so the new runtime refused the stored
    adapters inside upgrade-runtime, after the stop. Deploy now asks the
    target's own provider policy (the probe that qualifies an image, run over
    the release's worker-context) before anything stops; on a change the
    target runtime builds its worker images (`pool install-images`, docker
    answered by the fixture) and upgrade-runtime gets the complete plan."""

    PIN = {"codex": "sha256:" + "1" * 64, "claude": "sha256:" + "2" * 64}
    BUILT = {"codex": "sha256:" + "c" * 64, "claude": "sha256:" + "d" * 64}

    def setUp(self):
        super().setUp()
        # The images the fixture "builds" do not exist; each one's qualification
        # (installed tree, CLI build, in-image adapter probe) is the real
        # `adapter_policy_upgrade.qualify` in the test that refuses on it, and a
        # labelled recorder here, keeping the row it was given.
        from unittest import mock
        from tools import adapter_policy_upgrade
        self.qualified = []
        self.real_qualify = adapter_policy_upgrade.qualify
        patcher = mock.patch.object(adapter_policy_upgrade, "qualify", side_effect=lambda worker, source, build: (
            self.qualified.append((worker["worker_id"], worker["deployment"]["image_digest"],
                                   worker["deployment"]["adapter_digest"], source, build))
            or self.prestop.append(worker) or {}))
        self.prestop = []
        patcher.start()
        self.addCleanup(patcher.stop)

    def workers(self, place, *, changed):
        from baton_v12 import provider_policy
        from tools import worker_image_install
        source = Path(release_fixture.__file__).resolve().parents[3]
        rows = []
        for provider, model, role in (("codex", "gpt-6-astra", "review"), ("claude", "claude-fable-5", "implementation")):
            build = worker_image_install.cli_build((source / "worker" / ("Dockerfile." + provider)).read_text())
            selection = dict(provider=provider, requested_model=model, reported_identity=model, cli_build=build)
            adapter = provider_policy.digest(provider_policy.adapter(selection, network="baton-net", design=False))
            rows.append({"worker_id": provider + "-worker", "role": role, "deployment": {
                "network": "baton-net", "image_digest": self.PIN[provider],
                "adapter_digest": "sha256:" + "0" * 64 if changed == provider or changed is True else adapter,
                "profile_name": provider + "-profile", "profile_digest": "sha256:" + "3" * 64,
                "input_manifest": {"worker_image_digest": self.PIN[provider], "manifest_digest": "sha256:" + "4" * 64},
                "provider_contract": {"selection": selection, "adapter": {"provider": provider},
                                      "runtime_profile": {"name": provider + "-profile", "provider": provider,
                                                          "image_reference": self.PIN[provider],
                                                          "image_digest": self.PIN[provider], "cli_build": build}}}})
        # A worker without a provider contract is not part of the plan.
        rows.append({"worker_id": "verifier", "role": "verification", "deployment": {"network": "baton-net"}})
        Path(instance.read(place)["deployment"]).write_text(json.dumps({"workers": rows}))
        return rows

    def kinds(self):
        def kind(call):
            if call[0] == sys.executable:
                return "probe"
            if call[0] == "docker":
                return "docker"
            if "install-images" in call:
                return "install-images"
            return next(a for a in call[1:] if not a.startswith("-") and not a.startswith("/")
                        and a not in ("instance", "scheduler"))
        return [kind(c) for c in self.run.calls if c[0] != "git"]

    def test_an_instructions_change_deploys_in_one_command_with_the_plan_passed(self):
        place = self.instance()
        rows = self.workers(place, changed="claude")
        self.run.calls.clear()
        self.assertEqual(self.deploy(place, VERSION), 0)
        # Asked and built before the stop; one plan for every provider worker.
        self.assertEqual(self.kinds(), ["status", "identity", "probe", "probe", "install-images", "docker", "docker",
                                        "stop", "upgrade-runtime", "start", "identity"])
        upgrade = [c for c in self.run.calls if "upgrade-runtime" in c][0]
        self.assertIn("--worker-images", upgrade)
        (plan,) = self.run.plans
        self.assertTrue(plan["source"].endswith("/" + release.WORKER_CONTEXT), plan["source"])
        self.assertEqual(plan["workers"], [
            {"worker": row["worker_id"], "from_image": self.PIN[p], "image": self.BUILT[p],
             "cli_build": row["deployment"]["provider_contract"]["selection"]["cli_build"]}
            for row, p in zip(rows, ("codex", "claude"))])
        install = [c for c in self.run.calls if "install-images" in c][0]
        self.assertEqual(install[0], upgrade[0])
        # Every planned image was qualified before the stop, against the
        # adapter the target realizes for that worker.
        from baton_v12 import provider_policy
        self.assertEqual([q[:2] + q[3:] for q in self.qualified], [
            (row["worker"], row["image"], plan["source"], row["cli_build"]) for row in plan["workers"]])
        for (worker, _, adapter, _, _), row in zip(self.qualified, rows):
            selection = row["deployment"]["provider_contract"]["selection"]
            self.assertEqual(adapter, provider_policy.digest(provider_policy.adapter(
                selection, network="baton-net", design=False)), worker)
        # The worker qualified before the stop is the one `prepare` composes
        # after it (`_replace_worker`: the deployment updated by `replacement`).
        from copy import deepcopy
        from tools import worker_image_upgrade
        for checked, row in zip(self.prestop, plan["workers"]):
            original = next(w for w in rows if w["worker_id"] == row["worker"])
            after = deepcopy(original)
            after["deployment"].update(worker_image_upgrade.replacement(original, row["image"], row["cli_build"]))
            self.assertEqual(checked, after)
            self.assertNotEqual(checked["deployment"]["profile_name"], original["deployment"]["profile_name"])
        self.assertTrue(install[install.index("--state") + 1].startswith(str(self.base / "worker-images") + "/"))
        self.assertIn("adapters change under " + VERSION + " for claude-worker", self.stream.getvalue())
        self.assertIn("upgraded   all selected worker policies and images", self.stream.getvalue())
        self.assertEqual(instance.read(place)["identity"]["release"], VERSION)
        # The image record is kept for the next deploy of the same release: no rebuild.
        place2 = self.instance(name="20261202T000000Z")
        self.workers(place2, changed=True)
        self.run.calls.clear()
        self.assertEqual(self.deploy(place2, VERSION), 0)
        self.assertNotIn("docker", self.kinds())
        self.assertEqual(len(self.run.plans), 2)

    def test_an_unchanged_adapter_adds_no_image_step(self):
        place = self.instance()
        self.workers(place, changed=None)
        self.run.calls.clear()
        self.assertEqual(self.deploy(place, VERSION), 0)
        self.assertEqual(self.kinds(), ["status", "identity", "probe", "probe", "stop", "upgrade-runtime", "start",
                                        "identity"])
        self.assertNotIn("--worker-images", [c for c in self.run.calls if "upgrade-runtime" in c][0])
        self.assertEqual(self.run.plans, [])
        self.assertIn("adapters unchanged for every worker", self.stream.getvalue())

    def test_a_failed_image_build_is_refused_before_stopping_naming_the_commands(self):
        place = self.instance()
        self.workers(place, changed=True)
        self.run.fail["install-images"] = "docker: cannot reach the daemon"
        said = self.refused(place, VERSION)
        self.assertIn("cannot reach the daemon", said)
        self.assertIn("nothing was stopped", said)
        self.assertIn("pool install-images --request-id <new-uuid> --state " + str(self.base / "worker-images"), said)
        self.assertIn('"from_image": "' + self.PIN["codex"] + '"', said)
        self.assertIn("<dir>/distro/baton-v12-stack pool install-images", said)
        self.assertIn("instance upgrade-runtime --instance " + str(place), said)
        self.assertIn("--worker-images <plan.json>", said)
        self.assertIn("just deploy " + str(place.parent) + " " + VERSION, said)

    def test_an_image_that_fails_qualification_is_refused_before_stopping(self):
        # The REAL qualification: the record replays an image the engine no
        # longer has (pruned since), which `docker image inspect` reports.
        from unittest import mock
        from tools import adapter_policy_upgrade, installed_worker
        place = self.instance()
        self.workers(place, changed=True)
        asked = []

        def engine(docker, *arguments):
            asked.append(arguments[:3])
            raise installed_worker.Unreadable("docker image inspect exited 1: Error: No such image: " + arguments[-1])
        with mock.patch.object(adapter_policy_upgrade, "qualify", self.real_qualify), \
                mock.patch.object(installed_worker, "_docker", side_effect=engine):
            said = self.refused(place, VERSION)
        self.assertEqual(asked, [("image", "inspect", self.BUILT["codex"])])
        self.assertIn("No such image: " + self.BUILT["codex"], said)
        self.assertIn("codex-worker", said)
        self.assertIn("nothing was stopped", said)
        self.assertIn("pool install-images --request-id <new-uuid>", said)
        self.assertIn("instance upgrade-runtime --instance " + str(place), said)
        self.assertIn("just deploy " + str(place.parent) + " " + VERSION, said)
        self.assertEqual(self.run.plans, [])

    def test_a_build_without_worker_context_is_refused_naming_the_commands(self):
        # A staged build of a commit from before 04T: runtime only, no context.
        release_fixture.git(self.repository, "rm", "--quiet", release.CONTEXT_WRITER)
        release_fixture.git(self.repository, "commit", "--quiet", "-m", "before 04T")
        self.commit = release_fixture.git(self.repository, "rev-parse", "HEAD")
        staged = self.build(self.commit, images=False)
        self.assertFalse((staged / release.WORKER_CONTEXT).exists())
        place = self.instance()
        self.workers(place, changed=None)
        said = self.refused(place, staged.name)
        self.assertIn("carries no worker-context", said)
        self.assertIn("docker build -f worker/Dockerfile.codex", said)
        self.assertIn('"source": "<that checkout>/v12"', said)
        self.assertIn("instance upgrade-runtime --instance " + str(place) + " --distro " + str(staged / "distro")
                      + " --worker-images <plan.json>", said)
        self.assertIn("just start " + str(place.parent), said)
        # An instance without provider workers has nothing to compare and deploys it.
        bare = self.instance(name="20261203T000000Z")
        self.assertEqual(self.deploy(bare, staged.name), 0)

    def test_a_selection_the_target_cannot_realize_is_refused_before_stopping(self):
        place = self.instance()
        self.workers(place, changed=True)
        self.run.fail["probe"] = "PolicyRefusal: selected provider has no supported policy realization"
        said = self.refused(place, VERSION)
        self.assertIn("no supported policy realization", said)
        self.assertIn("pool upgrade-image", said)
        self.assertIn("just deploy " + str(place.parent) + " " + VERSION, said)

    def test_a_resumed_worker_image_upgrade_still_resumes_with_its_recorded_plan(self):
        from unittest import mock
        from tools import runtime_upgrade
        place = self.instance()
        self.workers(place, changed=True)
        real = instance.publish

        def publish(where, document):
            if str(where) == str(place):
                raise OSError("injected: the selector write failed after the swap")
            return real(where, document)
        with mock.patch.object(runtime_upgrade.instance, "publish", publish), \
                self.assertRaises(release.ReleaseRefusal):
            self.deploy(place, VERSION)
        intent = place.parent / runtime_upgrade.INTENT
        recorded = json.loads(intent.read_text())["workers"]["request"]
        self.run.calls.clear()
        self.assertEqual(self.deploy(place, VERSION), 0)
        # No status, stop, probe or image build: the recorded selection is passed as it was.
        self.assertEqual(self.kinds(), ["identity", "upgrade-runtime", "start", "identity"])
        self.assertEqual(self.run.plans[-1], recorded)
        self.assertFalse(intent.exists())
        self.assertIn("resuming   the recorded upgrade", self.stream.getvalue())


class TheChannel(DeployFixture):
    def test_a_selector_without_a_channel_reads_as_dev_and_is_not_rewritten(self):
        place = self.instance()
        before = place.read_bytes()
        self.assertNotIn("channel", json.loads(before))
        self.assertEqual(instance.channel(instance.read(place)), "dev")
        self.assertEqual(place.read_bytes(), before)

    def test_channel_records_a_choice_and_a_bad_one_is_refused(self):
        place = self.instance()
        self.assertEqual(release.set_channel(str(place), "release", stream=self.stream, environ=self.environ), 0)
        self.assertEqual(instance.read(place)["channel"], "release")
        with self.assertRaises(release.ReleaseRefusal) as refused:
            release.set_channel(str(place), "beta", stream=self.stream, environ=self.environ)
        self.assertIn("just channel <instance> dev|release", str(refused.exception))
        document = dict(instance.read(place), channel="beta")
        self.assertIn("just channel", instance.malformed(document, place))

    def test_emit_records_the_channel_bootstrap_was_given(self):
        self.assertEqual(instance.emit("/srv/x", authority_uuid="a", identity={}, runtime={"files": 1, "digest": "d"},
                                       channel="release")["channel"], "release")
        self.assertEqual(instance.emit("/srv/x", authority_uuid="a", identity={},
                                       runtime={"files": 1, "digest": "d"})["channel"], "dev")

    def test_the_command_line_refuses_with_exit_two(self):
        place = self.instance(channel="release")
        stream = io.StringIO()
        code = release.main(["--root", str(self.base), "deploy", str(place), self.staged.name], stream=stream,
                            run=self.run, environ=self.environ)
        self.assertEqual(code, 2)


if __name__ == "__main__":                                  # pragma: no cover
    unittest.main()
