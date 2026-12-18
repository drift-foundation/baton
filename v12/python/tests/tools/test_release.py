"""Job 04A: `just build <sha>`, batch evidence, `just release`, `just releases` and the identity label.

DETERMINISTIC AND OFFLINE. A disposable Git repository made here stands in for
the protected checkout; the bundle build, `identity` and `docker build` are
answered by an injected runner (`tests/tools/release_fixture.py`). What is proved
is the contract in v12/docs/RELEASING.md "Installation and releases": where a build
lands, what a release refuses and names as the fix, that the archive is
deterministic and read-only, what MANIFEST.json and SHA256SUMS hold, that the
tag command is printed and never run, and what `identity` reports.
"""
import hashlib
import io
import json
import os
import re
from pathlib import Path
import shutil
import sys
import tarfile
import unittest
from unittest import mock

_DISTRIBUTION = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_DISTRIBUTION))
sys.path.insert(1, str(_DISTRIBUTION / "src"))
from tools import broker_contract, instance, release, release_label, stack_command  # noqa: E402
from tools import worker_image_context, worker_image_install  # noqa: E402
from tests.tools import release_fixture  # noqa: E402

# 061 (review r2, R3): a printed source recipe names this checkout's v12 justfile by absolute path.
JUST = "just --justfile " + str(_DISTRIBUTION.parent / "justfile") + " "

Fixture = release_fixture.Fixture


class ABuildLandsInStaged(Fixture):
    def test_the_exact_commit_is_built_in_a_disposable_clone_into_staged(self):
        target = self.build()
        self.assertEqual(target.parent, self.base / "staged" / "snapshots")
        self.assertRegex(target.name, r"^\d{8}T\d{6}Z-baton-" + self.commit[:8] + "$")
        record = json.loads((target / "BUILD.json").read_text())
        self.assertEqual((record["commit"], record["tree"]), (self.commit, self.tree))
        self.assertEqual(record["store_schema_versions"], release_fixture.SCHEMAS)
        self.assertEqual(record["broker_contract_version"], 2)
        self.assertEqual(sorted(record["worker_images"]), ["claude", "codex"])
        self.assertTrue(record["worker_images"]["codex"]["digest"].startswith("sha256:c"))
        self.assertEqual(release_label.stated(release_label.read(target / "distro")), "staged " + target.name)
        self.assertEqual(instance.manifest(target / "distro")["digest"], record["runtime"]["digest"])
        self.assertEqual(release.verify_sums(target), ["BUILD.json", "INSTALL.md", "build.log"])
        # The clone was checked out in the disposable work area, and removed.
        clone = [c for c in self.run.calls if c[:2] == ["git", "clone"]][0]
        self.assertIn("--no-hardlinks", clone)
        self.assertEqual(list((self.base / "work").iterdir()), [])
        # 061 round 7: the next command is the recipe's fixed form; the staged id is on the line above it.
        self.assertIn("staged   " + target.name + " at " + str(target) + "\n", self.stream.getvalue())
        self.assertIn("next     " + JUST + "deploy <project> <version|staged-id>   (a release: ", self.stream.getvalue())

    def test_the_protected_repository_is_only_read(self):
        before = release_fixture.git(self.repository, "status", "--porcelain")
        refs = release_fixture.git(self.repository, "show-ref")
        self.build()
        for argv in self.run.calls:
            if argv[0] == "git" and argv[1] == "-C" and argv[2] == str(self.repository):
                self.assertIn(argv[3], ("rev-parse", "show", "status", "symbolic-ref", "merge-base"), argv)
        self.assertEqual(release_fixture.git(self.repository, "status", "--porcelain"), before)
        self.assertEqual(release_fixture.git(self.repository, "show-ref"), refs)

    def test_an_unknown_commit_is_refused_with_how_to_list_commits(self):
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.build("deadbeef")
        self.assertIn("log --oneline", str(refused.exception))

    def test_a_dirty_or_foreign_build_stamp_is_refused(self):
        original = self.run

        def dirty(argv, **kw):
            done = original(argv, **kw)
            if argv[-1] == "identity":
                said = json.loads(done.stdout)
                said["build_stamp"]["dirty"] = True
                done.stdout = json.dumps(said)
            return done
        with self.assertRaises(release.ReleaseRefusal) as refused:
            release.build(self.commit, base=self.base, repository=self.repository, stream=self.stream, run=dirty)
        self.assertIn("and rerun `" + JUST + "build <sha>`.", str(refused.exception))
        self.assertIn("built from " + self.commit[:8], str(refused.exception))
        self.assertEqual(list((self.base / "staged" / "snapshots").iterdir()), [])

    def test_a_group_writable_caller_umask_does_not_reach_the_build_or_the_suite(self):
        """The owner's shell had umask 0002; the clone and test-all must still run under 022."""
        seen = []
        original = self.run

        def observing(argv, **kw):
            current = os.umask(0)
            os.umask(current)
            seen.append(current)
            return original(argv, **kw)
        previous = os.umask(0o002)
        try:
            release.release("12.0.0-rc.1", base=self.base, repository=self.repository, stream=self.stream,
                            run=observing)
            self.assertEqual(os.umask(0o002), 0o002)             # restored afterwards
        finally:
            os.umask(previous)
        self.assertEqual(set(seen), {0o022})
        for place in (self.base / "staged" / "snapshots").rglob("*"):
            if place.is_dir() and not place.is_symlink():
                self.assertFalse(place.stat().st_mode & 0o020, place)

    def test_images_can_be_skipped(self):
        target = self.build(images=False)
        record = json.loads((target / "BUILD.json").read_text())
        self.assertIsNone(record["worker_images"])
        self.assertFalse([c for c in self.run.calls if c[0] == "docker"])
        # 04T: the context still ships, and the runtime's record still states
        # each recipe's CLI build and marker, with no reference or digest.
        shipped = worker_image_install.read(target / "distro" / worker_image_install.RECORD)
        self.assertEqual({p: (e["reference"], e["digest"], e["cli_build"]) for p, e in shipped["providers"].items()},
                         {"claude": (None, None, "2.1.351"), "codex": (None, None, "0.178.0")})
        self.assertEqual(shipped["context_sha256"], record["worker_context"]["context_sha256"])


class TheBuildShipsWorkerImages(Fixture):
    """04T: every build carries its worker-context and each provider's image record,
    and its images are built by the one owner from that context."""

    def test_the_build_records_reference_digest_cli_build_and_marker_per_provider(self):
        target = self.build()
        record = json.loads((target / "BUILD.json").read_text())
        context = target / release.WORKER_CONTEXT
        manifest = worker_image_context.verify(context)
        identity = worker_image_context.digest(context / "CONTEXT.json")
        self.assertEqual(record["worker_context"], {"context_sha256": identity})
        shipped = worker_image_install.read(target / "distro" / worker_image_install.RECORD)
        self.assertEqual(shipped, {"schema": worker_image_install.SCHEMA, "context_sha256": identity,
                                   "providers": record["worker_images"]})
        marker = json.loads((_DISTRIBUTION.parent / "worker" / "verifier-layout-marker.json").read_text())
        expected = {"codex": ("c", "0.178.0"), "claude": ("d", "2.1.351")}
        for provider, entry in shipped["providers"].items():
            self.assertEqual(sorted(entry), ["cli_build", "digest", "marker", "reference"])
            self.assertEqual(entry["reference"], "baton-v12-worker:" + provider + "-" + identity[:16])
            self.assertEqual(entry["digest"], "sha256:" + expected[provider][0] * 64)
            self.assertEqual(entry["cli_build"], expected[provider][1])
            self.assertEqual(entry["marker"], marker)
        # Built from the CONTEXT, through the one owner's argv, once per provider.
        builds = [c for c in self.run.calls if c[0] == "docker"]
        self.assertEqual(sorted(c[3] for c in builds), sorted(r["dockerfile"] for r in manifest["providers"].values()))
        for argv in builds:
            self.assertEqual(argv[:3] + argv[4:5] + argv[6:], ["docker", "build", "-f", "--iidfile", "-t",
                                                               argv[7], "."])
        self.assertEqual(self.run.contexts, 1)
        # 04Z: the commit's own guide, its links rewritten to the archive's layout.
        self.assertEqual((target / release.INSTALL).read_text().splitlines()[0], "# Installing a Baton release")
        self.assertIn(release.INSTALL, release.verify_sums(target))
        record = json.loads((target / "BUILD.json").read_text())
        self.assertEqual(sorted(record["docs"]), sorted(p for _, p in release.SHIPPED_DOCS if p != release.INSTALL))

    def test_the_staged_context_is_verified_against_the_build_record(self):
        target = self.build()
        release.verify_staged(target)
        place = target / release.WORKER_CONTEXT / "worker" / "baton_worker.py"
        place.write_text("changed")
        with self.assertRaises(release.ReleaseRefusal) as refused:
            release.verify_staged(target)
        self.assertIn("worker/baton_worker.py", str(refused.exception))
        self.assertIn("rebuild commit " + self.commit + " with `" + JUST + "build <sha>`.", str(refused.exception))

    def test_a_failed_image_build_names_its_fix_and_stages_nothing(self):
        self.run.fail["docker"] = "engine said no"
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.build()
        said = str(refused.exception)
        self.assertIn("worker image build failed", said)
        self.assertIn("rerun " + JUST + "build <sha> (or build without images, from v12/python: python3 -m tools.release build --no-images <sha>)", said)
        self.assertEqual(list((self.base / "staged" / "snapshots").iterdir()), [])

    def test_a_failed_context_names_its_fix_and_stages_nothing(self):
        self.run.fail["context"] = "no index"
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.build()
        self.assertIn("worker-context of " + self.commit[:8], str(refused.exception))
        self.assertIn("then rerun `" + JUST + "build <sha>`.", str(refused.exception))
        self.assertFalse([c for c in self.run.calls if c[0] == "docker"])
        self.assertEqual(list((self.base / "staged" / "snapshots").iterdir()), [])

    def predating(self):
        """A commit made before 04T: its tree has no tools.worker_image_context."""
        release_fixture.git(self.repository, "rm", "--quiet", "v12/python/tools/worker_image_context.py")
        release_fixture.git(self.repository, "commit", "--quiet", "-m", "pre-04T")
        self.commit = release_fixture.git(self.repository, "rev-parse", "HEAD")
        return self.commit

    def test_a_commit_before_the_worker_context_is_refused_by_name(self):
        commit = self.predating()
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.build(commit)
        said = str(refused.exception)
        self.assertIn("commit " + commit[:8] + " predates the worker-context (04T)", said)
        self.assertIn("build it with that commit's release tool", said)
        self.assertIn("--no-images " + commit, said)
        self.assertNotIn("network", said)
        self.assertEqual(self.run.contexts, 0)
        self.assertFalse([c for c in self.run.calls if c[0] == "docker"])
        self.assertEqual(list((self.base / "staged" / "snapshots").iterdir()), [])

    def test_a_commit_before_the_worker_context_builds_runtime_only_without_images(self):
        commit = self.predating()
        target = self.build(commit, images=False)
        record = json.loads((target / "BUILD.json").read_text())
        self.assertIsNone(record["worker_images"])
        self.assertIsNone(record["worker_context"])
        self.assertFalse((target / release.WORKER_CONTEXT).exists())
        self.assertFalse((target / "distro" / worker_image_install.RECORD).exists())
        self.assertEqual(self.run.contexts, 0)
        self.assertEqual(release.verify_staged(target)["commit"], commit)

    def test_a_commit_before_the_worker_context_is_not_released(self):
        commit = self.predating()
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.release(images=False)
        self.assertIn("commit " + commit[:8] + " predates the worker-context (04T)", str(refused.exception))
        self.assertFalse((self.base / "releases" / "12.0.0-rc.1").exists())

    def test_a_staged_build_without_a_context_is_rebuilt_before_a_release(self):
        """A staged build from before 04T has no worker-context; a release cannot ship it."""
        target = self.build()
        record = json.loads((target / "BUILD.json").read_text())
        del record["worker_context"]
        (target / "BUILD.json").write_text(json.dumps(record))
        # Its sums are rewritten as a pre-04T build's would be.
        names = ["BUILD.json", "build.log", release.INSTALL]
        (target / "SHA256SUMS").write_text("".join("%s  %s\n" % (release._sha256(target / n), n) for n in names))
        import datetime
        self.release(now=lambda: datetime.datetime(2026, 12, 16, tzinfo=datetime.timezone.utc))
        self.assertEqual(len(release.staged_builds(self.base)), 2)
        self.assertNotIn("reusing  staged build " + target.name, self.stream.getvalue())


class TestAllEvidence(Fixture):
    """`batch-evidence` from one `just test-all` run's own log, ledger and source identity."""

    def run_suite(self, **suite):
        log = self.top / "runs" / "test-all.log"
        release_fixture.write_test_all(log, self.commit, **suite)
        return log

    def record(self, log, checkout=None):
        return release.record_evidence(log, checkout or self.repository, base=self.base, stream=self.stream,
                                       run=self.run)

    def test_a_green_run_is_recorded_for_the_tree_it_tested(self):
        path = self.record(self.run_suite())
        self.assertEqual(path, self.base / "evidence" / (self.tree + ".json"))
        held = json.loads(path.read_text())
        self.assertEqual(held["schema"], release.EVIDENCE_SCHEMA)
        self.assertEqual((held["tree"], held["commit"], held["green"]), (self.tree, self.commit, True))
        # The required groups are the TESTED commit's GROUPS, not a list kept here.
        self.assertEqual(held["required_groups"], ["alpha", "beta"])
        alpha = held["groups"]["alpha"]
        self.assertEqual((alpha["collected"], alpha["started"], alpha["passed"], alpha["optional_skipped"]),
                         (2, 2, 1, 1))
        self.assertEqual(held["optional_skips"], {"tests.alpha.test_a.C.test_optional":
                                                  "owner ruling: needs a host feature"})
        self.assertEqual(held["source_before"]["head"], self.commit)
        self.assertEqual(release.check_evidence(path, self.tree, self.commit, ("alpha", "beta"))["tree"], self.tree)

    def test_a_run_on_X_recorded_with_the_checkout_on_Y_is_refused(self):
        log = self.run_suite()                       # tested X = self.commit
        (self.repository / "y.txt").write_text("y")
        release_fixture.git(self.repository, "add", "-A")
        release_fixture.git(self.repository, "commit", "--quiet", "-m", "y")
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.record(log)
        said = str(refused.exception)
        self.assertIn("ran on " + self.commit, said)
        self.assertIn("checkout --detach " + self.commit, said)
        self.assertFalse((self.base / "evidence").exists())

    def test_a_dirty_run_is_refused(self):
        log = self.run_suite()
        source = Path(str(log)[:-4] + ".source.json")
        source.write_text(json.dumps(dict(json.loads(source.read_text()), changed_count=3)))
        log.write_text(log.read_text().replace("changed-files 0", "changed-files 3"))
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.record(log)
        self.assertIn("3 changed files", str(refused.exception))

    def test_source_drift_during_the_run_is_refused(self):
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.record(self.run_suite(drift=True))
        self.assertIn("source changed during the run", str(refused.exception))
        self.assertIn(JUST + "release <version> --retest", str(refused.exception))

    def test_a_failed_group_or_a_skip_outside_optional_skips_is_not_green(self):
        self.assertIsNone(self.record(self.run_suite(fail="beta")))
        with self.assertRaises(release.ReleaseRefusal):
            release.check_evidence(self.base / "evidence" / (self.tree + ".json"), self.tree, self.commit)
        self.assertIsNone(self.record(self.run_suite(skip="tests.beta.test_b.C.test_two")))
        held = json.loads((self.base / "evidence" / (self.tree + ".json")).read_text())
        self.assertFalse(held["groups"]["beta"]["passed_group"])
        self.assertEqual(held["groups"]["beta"]["required_skipped"], 1)

    def test_a_changed_log_voids_the_evidence(self):
        log = self.run_suite()
        path = self.record(log)
        log.write_text(log.read_text() + "edited\n")
        with self.assertRaises(release.ReleaseRefusal) as refused:
            release.check_evidence(path, self.tree, self.commit)
        self.assertIn("changed since it was recorded", str(refused.exception))

    def test_a_missing_group_is_refused(self):
        path = self.record(self.run_suite())
        with self.assertRaises(release.ReleaseRefusal) as refused:
            release.check_evidence(path, self.tree, self.commit, ("alpha", "beta", "gamma"))
        self.assertIn("group gamma", str(refused.exception))

    def test_the_real_groups_are_the_nine_required_and_are_derived(self):
        from tools import parallel_test
        held = release.declared_groups((_DISTRIBUTION / "tools" / "parallel_test.py").read_text())
        self.assertEqual(held, parallel_test.REQUIRED_GROUPS)
        self.assertEqual(len(parallel_test.GROUPS), 10)
        self.assertEqual(len(held), 9)
        self.assertNotIn("verifier-qualification", held)
        self.assertEqual(release.required_groups(parallel_test), list(held))

    def test_selected_only_groups_are_not_required_and_older_commits_require_all(self):
        both = 'GROUPS = ("alpha", "beta", "gamma")\nSELECTED_ONLY_GROUPS = ("gamma",)\n'
        self.assertEqual(release.declared_groups(both), ("alpha", "beta"))
        self.assertEqual(release.declared_groups('GROUPS = ("alpha", "beta")\n'), ("alpha", "beta"))


class OneReleaseCommand(Fixture):
    """`just release <version>`: refuse unless clean main, test-all (or reuse), build, certify, print the tag."""

    def test_the_release_directory_holds_archive_manifest_evidence_and_sums(self):
        target = self.release()
        archive = "baton-12.0.0-rc.1-linux-x86_64.tar.gz"
        self.assertEqual(sorted(p.name for p in target.iterdir()),
                         sorted([archive, "MANIFEST.json", "SHA256SUMS", "evidence.json"]))
        self.assertEqual(sorted(release.verify_sums(target)), sorted([archive, "MANIFEST.json", "evidence.json"]))
        manifest = json.loads((target / "MANIFEST.json").read_text())
        self.assertEqual((manifest["version"], manifest["commit"], manifest["tree"]),
                         ("12.0.0-rc.1", self.commit, self.tree))
        self.assertEqual(manifest["broker_contract_version"], 2)
        self.assertEqual(manifest["store_schema_versions"], release_fixture.SCHEMAS)
        self.assertEqual(sorted(manifest["worker_images"]), ["claude", "codex"])
        self.assertEqual(manifest["certifying_evidence"]["tree"], self.tree)
        self.assertEqual(sorted(manifest["certifying_evidence"]["groups"]), ["alpha", "beta"])
        self.assertEqual(manifest["identity"]["release"], "12.0.0-rc.1")
        # Read-only on disk.
        self.assertEqual(target.stat().st_mode & 0o777, 0o555)
        self.assertEqual((target / archive).stat().st_mode & 0o777, 0o444)
        self.assertEqual(os.readlink(self.base / "releases" / "current"), "12.0.0-rc.1")
        # The archive: distro/, worker-context/ and INSTALL.md (04T), sorted, fixed
        # mtimes, no owners, labelled.
        with tarfile.open(target / archive) as held:
            members = held.getmembers()
            names = [m.name for m in members]
            self.assertEqual({n.split("/")[0] for n in names}, {"distro", "worker-context", "INSTALL.md", "docs"})
            self.assertEqual(names, sorted(names))
            context = held.extractfile("worker-context/CONTEXT.json").read()
            self.assertEqual(manifest["worker_context"], {"context_sha256": hashlib.sha256(context).hexdigest(),
                                                          "directory": "worker-context"})
            shipped = json.loads(held.extractfile("distro/worker-images.json").read())
            self.assertEqual(shipped["context_sha256"], hashlib.sha256(context).hexdigest())
            self.assertEqual(shipped["providers"], manifest["worker_images"])
            self.assertEqual({m.mtime for m in members}, {int(release_fixture.git(
                self.repository, "show", "-s", "--format=%ct", self.commit))})
            self.assertEqual({(m.uid, m.gid, m.uname, m.gname) for m in members}, {(0, 0, "", "")})
            self.assertTrue(held.getmember("distro/_internal/lib-link.so").issym())
            label = json.loads(held.extractfile("distro/release.json").read())
        self.assertEqual(release_label.stated(label), "12.0.0-rc.1")
        out = self.stream.getvalue()
        self.assertIn("tag it (owner): git -C " + str(self.repository) + " tag -a v12.0.0-rc.1 " + self.commit, out)
        # Printed, never run.
        self.assertFalse([c for c in self.run.calls if "tag" in c])
        self.assertEqual(release_fixture.git(self.repository, "tag"), "")

    def test_green_is_released_after_one_test_all_in_a_disposable_clone(self):
        self.release()
        self.assertEqual(self.run.test_runs, 1)
        suite = [c for c in self.run.calls if "test-all" in c][0]
        self.assertNotIn(str(self.repository), suite[2])           # never the protected checkout
        self.assertTrue((self.base / "evidence" / (self.tree + ".json")).is_file())
        self.assertEqual(list((self.base / "work").iterdir()), [])

    def test_a_failed_group_is_not_released(self):
        self.run.suite["fail"] = "beta"
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.release()
        self.assertIn("not green", str(refused.exception))
        self.assertFalse((self.base / "releases" / "12.0.0-rc.1").exists())
        self.assertFalse([c for c in self.run.calls if c[0] == "just" and "build" in c])

    def test_a_skip_outside_optional_skips_is_not_released(self):
        self.run.suite["skip"] = "tests.beta.test_b.C.test_two"
        with self.assertRaises(release.ReleaseRefusal):
            self.release()
        self.assertFalse((self.base / "releases" / "12.0.0-rc.1").exists())

    def test_existing_green_evidence_is_reused_and_retest_reruns(self):
        self.release("12.0.0-rc.1")
        self.release("12.0.0-rc.2")
        self.assertEqual(self.run.test_runs, 1)
        self.assertIn("reusing  green test-all evidence", self.stream.getvalue())
        self.assertIn("reusing  staged build", self.stream.getvalue())
        self.release("12.0.0-rc.3", retest=True)
        self.assertEqual(self.run.test_runs, 2)

    def test_changed_evidence_logs_force_a_rerun(self):
        self.release("12.0.0-rc.1")
        held = json.loads((self.base / "evidence" / (self.tree + ".json")).read_text())
        Path(held["log"]["file"]).chmod(0o644)
        Path(held["log"]["file"]).write_text("edited")
        self.release("12.0.0-rc.2")
        self.assertEqual(self.run.test_runs, 2)

    def test_a_dirty_tree_is_refused_before_tests_start(self):
        (self.repository / "scratch.txt").write_text("x")
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.release()
        self.assertIn("git -C " + str(self.repository) + " status", str(refused.exception))
        self.assertEqual(self.run.test_runs, 0)

    def test_another_branch_is_refused_naming_the_switch(self):
        release_fixture.git(self.repository, "checkout", "--quiet", "-b", "topic")
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.release()
        self.assertIn("switch main", str(refused.exception))
        self.assertEqual(self.run.test_runs, 0)

    def test_identical_inputs_give_identical_archives(self):
        first = self.release("12.0.0-rc.1")
        second = self.release("12.0.0-rc.2")
        archive = "baton-%s-linux-x86_64.tar.gz"
        self.assertNotEqual((first / (archive % "12.0.0-rc.1")).read_bytes(),
                            (second / (archive % "12.0.0-rc.2")).read_bytes())          # the label differs
        third_root = self.top / "other-root"
        shutil.copytree(self.base / "staged", third_root / "staged", symlinks=True)
        shutil.copytree(self.base / "evidence", third_root / "evidence", symlinks=True)
        again = release.release("12.0.0-rc.1", base=third_root, repository=self.repository,
                                stream=io.StringIO(), run=self.run)
        self.assertEqual((again / (archive % "12.0.0-rc.1")).read_bytes(),
                         (first / (archive % "12.0.0-rc.1")).read_bytes())
        self.assertEqual((again / "MANIFEST.json").read_bytes(), (first / "MANIFEST.json").read_bytes())

    def test_a_malformed_version_is_refused_with_an_example(self):
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.release("v12")
        self.assertIn(JUST + "release 12.0.0-rc.1", str(refused.exception))

    def test_a_version_is_cut_once(self):
        self.release()
        self.assertEqual(self.release(), self.base / "releases" / "12.0.0-rc.1")      # same commit: a repeat
        (self.repository / "next.txt").write_text("x")
        release_fixture.git(self.repository, "add", "-A")
        release_fixture.git(self.repository, "commit", "--quiet", "-m", "next")
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.release()
        self.assertIn(JUST + "release <next-version>", str(refused.exception))

    def test_current_points_at_the_highest_version(self):
        self.release("12.0.0")
        self.release("12.0.0-rc.1")
        self.assertEqual(os.readlink(self.base / "releases" / "current"), "12.0.0")
        self.assertLess(release.version_key("12.0.0-rc.9"), release.version_key("12.0.0"))
        self.assertLess(release.version_key("12.0.0-rc.2"), release.version_key("12.0.0-rc.10"))

    def test_the_command_line_takes_one_version(self):
        stream = io.StringIO()
        code = release.main(["--root", str(self.base), "release", "12.0.0-rc.1", "--repository",
                             str(self.repository)], stream=stream, run=self.run)
        self.assertEqual(code, 0)
        self.assertIn("tag -a v12.0.0-rc.1 " + self.commit, stream.getvalue())


class TheReleaseIsSelfContained(Fixture):
    """Job 04Z: a team using a release never needs, or is pointed at, Baton's
    source tree. The archive carries the user documentation (`SHIPPED_DOCS`)
    with links rewritten to its own layout; certification refuses a shipped
    page whose link leaves the archive or that names a host or source path."""

    ARCHIVE = "baton-12.0.0-rc.1-linux-x86_64.tar.gz"

    def unpacked(self, target):
        into = self.top / "unpacked"
        with tarfile.open(target / self.ARCHIVE) as held:
            held.extractall(into, filter="data")
        return into

    def change(self, page, text):
        place = self.repository / page
        place.write_text(place.read_text() + text)
        release_fixture.git(self.repository, "commit", "--quiet", "-am", "doc change")
        self.commit = release_fixture.git(self.repository, "rev-parse", "HEAD")
        self.tree = release_fixture.git(self.repository, "rev-parse", "HEAD^{tree}")

    def test_the_archive_lists_and_resolves_every_shipped_doc(self):
        into = self.unpacked(self.release())
        shipped = sorted(place for _, place in release.SHIPPED_DOCS)
        found = sorted(p.relative_to(into).as_posix() for p in [into / release.INSTALL, *(into / "docs").rglob("*")]
                       if p.is_file())
        self.assertEqual(found, shipped)
        self.assertIn("docs/EFFECTIVE-BATON.md", shipped)
        self.assertIn("docs/V12-WORKER-INSTRUCTIONS.md", shipped)
        self.assertIn("docs/README.md", shipped)
        # Every relative link resolves inside the archive, and no page names the source tree.
        self.assertEqual(release.check_docs(into), [])
        links = [(page, link) for page in found for link in release.LINK.findall((into / page).read_text())]
        self.assertGreater(len(links), 20)
        # A link between shipped pages is rewritten to the archive's layout.
        self.assertIn("](../INSTALL.md#prerequisites)", (into / "docs/README.md").read_text())
        self.assertIn("](BROKER-ACCOUNTS.md)", (into / "docs/README.md").read_text())
        # The worker instructions ship byte for byte: every adapter embeds them.
        self.assertEqual((into / "docs/V12-WORKER-INSTRUCTIONS.md").read_bytes(),
                         (self.repository / "docs/V12-WORKER-INSTRUCTIONS.md").read_bytes())

    def test_install_lists_the_copilot_guide_first(self):
        into = self.unpacked(self.release())
        text = (into / release.INSTALL).read_text()
        section = text.split("## Documentation in this release", 1)[1].split("\n## ", 1)[0]
        listed = [link for _, link, _ in release.LINK.findall(section)]
        self.assertEqual(listed[0], "docs/EFFECTIVE-BATON.md")
        self.assertIn("copilot", section.split("\n- ")[1])
        self.assertEqual(sorted(listed), ["docs/BROKER-ACCOUNTS.md", "docs/EFFECTIVE-BATON.md", "docs/README.md",
                                          "docs/V12-WORKER-INSTRUCTIONS.md", "docs/effective_baton/README.md"])
        # And every shipped page is reachable from INSTALL.md by links.
        reached, todo = set(), [release.INSTALL]
        while todo:
            page = todo.pop()
            if page in reached:
                continue
            reached.add(page)
            for _, link, _ in release.LINK.findall((into / page).read_text()):
                target = release._doc_target(page, link)
                if target is not None and target[0].endswith(".md"):
                    todo.append(target[0])
        self.assertEqual(sorted(reached), sorted(place for _, place in release.SHIPPED_DOCS))

    def test_a_broken_link_refuses_naming_the_page_and_link(self):
        self.change("v12/docs/EFFECTIVE-BATON.md", "\nSee [the stack](STACK.md).\n")
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.release()
        said = str(refused.exception)
        self.assertIn("docs/EFFECTIVE-BATON.md:", said)
        self.assertIn("(source-tree-only/v12/docs/STACK.md) does not resolve to a file inside the release", said)
        self.assertIn("SHIPPED_DOCS", said)
        self.assertFalse((self.base / "releases" / "12.0.0-rc.1").exists())

    def test_a_doc_naming_a_home_path_refuses(self):
        self.change("v12/docs/BROKER-ACCOUNTS.md", "\nThe root is /home/someone/.config/baton/broker.\n")
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.release()
        said = str(refused.exception)
        self.assertIn("docs/BROKER-ACCOUNTS.md:", said)
        self.assertIn("names a home directory path ('/home/')", said)
        self.assertFalse((self.base / "releases" / "12.0.0-rc.1").exists())

    def test_source_tree_phrases_are_named(self):
        for line, what in (("cd ~/src/baton", "a source directory path"),
                           ("git clone https://example.invalid/baton.git", "a clone of Baton"),
                           ("Start from a clone of Baton.", "a clone of Baton"),
                           ("run python3 v12/python/tools/provider_checks.py", "a path into Baton's source tree"),
                           ("then `just build <sha>`", "a source-only recipe")):
            with self.subTest(line=line):
                root = self.top / ("check-" + str(abs(hash(line))))
                (root / "docs").mkdir(parents=True)
                (root / release.INSTALL).write_text("# Guide\n" + line + "\n")
                problems = release.check_docs(root)
                self.assertEqual(len(problems), 1, problems)
                self.assertIn("INSTALL.md:2: names " + what, problems[0])

    def test_the_worker_instructions_are_checked_like_every_page(self):
        # Job 051: no exemption; shipped verbatim still means checked.
        root = self.top / "check-verbatim"
        (root / "docs").mkdir(parents=True)
        (root / "docs" / "V12-WORKER-INSTRUCTIONS.md").write_text("# W\nVerify with `just test-one`.\n")
        problems = release.check_docs(root)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("docs/V12-WORKER-INSTRUCTIONS.md:2: names a source-only recipe", problems[0])


class TheWorkerInstructionsAreProjectNeutral(unittest.TestCase):
    """Job 051: every worker adapter embeds these bytes, for any project (a
    pushcoin trial as much as Baton itself). A worker verifies with its Job's
    declared gate and acceptance; Baton-product guidance is only conditional."""

    BATON_ONLY = re.compile(r"TESTING\.md|DESIGN\.md|\bjust [a-z]|\bv12/|baton_v12|PYTHONPATH|-m tools\.")
    CONDITION = "For Baton product changes (only when the project is Baton itself)"

    def text(self):
        canonical = (Path(__file__).resolve().parents[4] / "docs/V12-WORKER-INSTRUCTIONS.md").read_bytes()
        packaged = (Path(__file__).resolve().parents[2] / "src/baton_v12/provider_policy/worker_instructions.md")
        self.assertEqual(packaged.read_bytes(), canonical)
        return canonical.decode()

    def test_no_unconditional_baton_only_command_or_path(self):
        text = self.text()
        for number, line in enumerate(text.splitlines(), 1):
            for what, pattern in release.HOST_PATHS:
                self.assertIsNone(pattern.search(line), "line " + str(number) + " names " + what)
        sentences = re.split(r"(?<=[.;])\s+", " ".join(text.split()))
        named = [sentence for sentence in sentences if self.BATON_ONLY.search(sentence)]
        self.assertGreater(len(named), 1)
        for sentence in named:
            self.assertIn(self.CONDITION.lower(), sentence.lower(), sentence)

    def test_verification_is_the_jobs_declared_gate_and_acceptance(self):
        text = " ".join(self.text().split())
        self.assertIn("verify against the Job's declared verification gate and acceptance for the project the Job names",
                      text)


class TheListing(Fixture):
    def test_releases_lists_versions_instances_and_compatibility(self):
        self.release()
        homes = self.top / "instances"
        self.instance("acme", homes=homes)
        self.instance("other-team", channel="release", homes=homes,
                      schemas=dict(release_fixture.SCHEMAS, job_store=99))
        found = release.listing(base=self.base, environ={release.INSTANCES_ENV: str(homes)})
        self.assertEqual([r["version"] for r in found["releases"]], ["12.0.0-rc.1"])
        self.assertEqual(len(found["staged"]), 1)
        # 061 review r3: a staged row says when it was built and which stores it serves, from its own BUILD.json
        # (`built_at`; it was read as `created_at`, which no build record has, and the stores were dropped).
        ((build_id, record),) = release.staged_builds(self.base)
        self.assertEqual(found["staged"], [{"id": build_id, "commit": record["commit"], "built_at": record["built_at"],
                                            "store_schema_versions": record["store_schema_versions"]}])
        self.assertTrue(record["built_at"] and record["store_schema_versions"] == release_fixture.SCHEMAS, record)
        rows = {r["name"]: r for r in found["instances"]}
        self.assertEqual(rows["acme"]["channel"], "dev")
        self.assertEqual(rows["acme"]["directory"], "acme")
        self.assertNotIn("current", rows["acme"])
        self.assertEqual(rows["acme"]["compatibility"], {"12.0.0-rc.1": "ok"})
        self.assertEqual(rows["other-team"]["channel"], "release")
        self.assertEqual(rows["other-team"]["compatibility"], {"12.0.0-rc.1": "too-old"})
        self.assertTrue(rows["acme"]["runs"].startswith("dev build"))
        self.assertEqual(found["retired_links"], [])
        self.assertEqual(rows["acme"]["project"], "acme")
        stream = io.StringIO()
        self.assertEqual(release.main(["--root", str(self.base), "releases"], stream=stream, run=self.run,
                                      environ={release.INSTANCES_ENV: str(homes)}), 0)
        self.assertIn("older than its stores", stream.getvalue())
        self.assertIn("broker contract 2", stream.getvalue())
        self.assertIn("\n  acme  channel dev  runs dev build", stream.getvalue())
        self.assertNotIn("(current)", stream.getvalue())
        self.assertNotIn("retired", stream.getvalue())

    def test_a_timestamp_installation_is_listed_by_its_project_link_and_current_is_reported(self):
        """061: an installation kept at its timestamp directory is named by the <project> link beside it; the
        retired `current` link marks nothing and is reported once with the command that removes it."""
        self.release()
        homes = self.top / "instances"
        place = self.instance("20261201T000000Z", homes=homes)
        os.symlink("20261201T000000Z", homes / "acme")
        os.symlink("20261201T000000Z", homes / "current")
        environ = {release.INSTANCES_ENV: str(homes)}
        found = release.listing(base=self.base, environ=environ)
        (row,) = found["instances"]
        self.assertEqual((row["name"], row["directory"], row["instance"]), ("acme", "20261201T000000Z", str(place)))
        self.assertNotIn("current", row)
        self.assertEqual(found["retired_links"], [str(homes / "current")])
        self.assertEqual(row["project"], "acme")
        stream = io.StringIO()
        self.assertEqual(release.main(["--root", str(self.base), "releases"], stream=stream, run=self.run,
                                      environ=environ), 0)
        self.assertIn("\n  acme (kept at 20261201T000000Z)  channel dev  runs dev build", stream.getvalue())
        self.assertNotIn("(current)", stream.getvalue())
        self.assertIn("  retired: " + str(homes / "current") + " is followed by no recipe (061): instances are named by "
                      "project and upgraded in place.\n", stream.getvalue())
        # Review r2: removed only after a search that RAN and found nothing; `pgrep ... || rm ...` removed it
        # on a failed search too.
        self.assertIn("\n      pgrep -af -- " + str(homes / "current") + "/; [ $? -eq 1 ] && [ -L " + str(homes / "current")
                      + " ] && rm -- " + str(homes / "current") + "\n", stream.getvalue())
        self.assertNotIn("|| rm", stream.getvalue())
        self.assertNotIn("no project name yet", stream.getvalue())
        # Without a project link the directory's own name is the listed name.
        os.unlink(homes / "acme")
        (row,) = release.listing(base=self.base, environ=environ)["instances"]
        self.assertEqual((row["name"], row["directory"], row["project"]), ("20261201T000000Z", "20261201T000000Z", None))
        # No recipe takes that name, so the listing says how to give it one.
        stream = io.StringIO()
        release.show(release.listing(base=self.base, environ=environ), stream)
        self.assertIn("ln -s -- 20261201T000000Z " + str(homes) + "/<project>\n", stream.getvalue())

    def test_an_installation_under_an_invalid_name_is_listed_as_that_and_nothing_renames_it(self):
        """061 round 7 (owner 2026-12-17: "we don't need rename feature, we can just say 'invalid name and explain
        why'"): an installation in a directory whose name is no project name is listed with that one sentence.
        Nothing in the listing moves, renames or links it."""
        self.release()
        homes = self.top / "instances"
        self.instance("Team_A", homes=homes)
        self.instance("acme", homes=homes)
        environ = {release.INSTANCES_ENV: str(homes)}
        found = release.listing(base=self.base, environ=environ)
        self.assertEqual([(row["name"], row["project"]) for row in found["instances"]], [("Team_A", None), ("acme", "acme")])
        stream = io.StringIO()
        release.show(found, stream)
        self.assertIn("\n      invalid project name 'Team_A': it does not start with a lowercase letter or a digit (a project name is one "
                      "directory name matching [a-z0-9][a-z0-9._-]{0,62}, not 'current'); no recipe selects it\n", stream.getvalue())
        for word in ("mv ", "ln -s", "rename", "Team_A/", "<project>"):
            self.assertNotIn(word, stream.getvalue())

    def test_the_listing_is_the_same_walk_and_follows_no_retired_link(self):
        """Review r2 (R1): discovery follows no link but a project's legacy link. A link named like a timestamp, a `<project>/current`
        of the layout before and a project whose `instance` links through `current` are reported or left out,
        never followed; each installation is listed once, at its real directory."""
        self.release()
        homes = self.top / "instances"
        place = self.instance("20261201T000000Z", homes=homes)
        other = self.instance("other", homes=homes)
        os.symlink("20261201T000000Z", homes / "current")
        os.symlink("20261201T000000Z", homes / "20261205T000000Z")
        os.symlink("instance", homes / "other" / "current")
        (homes / "broken").mkdir()
        os.symlink("../current/instance", homes / "broken" / "instance")
        environ = {release.INSTANCES_ENV: str(homes)}
        found = release.listing(base=self.base, environ=environ)
        self.assertEqual([(row["name"], row["project"], row["instance"]) for row in found["instances"]],
                         [("20261201T000000Z", None, str(place)), ("other", "other", str(other))])
        self.assertEqual(found["retired_links"], [str(homes / "20261205T000000Z"), str(homes / "current"),
                                                  str(homes / "other" / "current")])
        # A relative instances root is refused as it stands (round 7): nothing is resolved to say what it meant.
        with self.assertRaises(release.ReleaseRefusal) as refused:
            release.listing(base=self.base, environ={release.INSTANCES_ENV: "instances"})
        self.assertIn("BATON_INSTANCES_ROOT='instances' is not an absolute path.", str(refused.exception))
        self.assertTrue(str(refused.exception).endswith("\n    export BATON_INSTANCES_ROOT=<absolute-directory>"), str(refused.exception))


class ARetiredLinkIsRemovedOnlyAfterASearchThatFoundNoUser(unittest.TestCase):
    """Review r2 (data loss): the removal line `just releases` prints, and the one in STACK.md, PASTED into a
    shell with a stand-in `pgrep`. The link goes only when the search ran and reported no process (exit 1): not
    when it lists users (0), not when it fails (2, 3) and not when there is no `pgrep` at all (127).

    Review r3 (data loss): and only while the path IS STILL A LINK. A regular file or a directory that has taken
    the remembered path since is not the retired link, and is left alone whatever the search says."""

    def setUp(self):
        import tempfile
        self.top = Path(tempfile.mkdtemp(prefix="retired-link-"))
        self.addCleanup(shutil.rmtree, self.top, ignore_errors=True)
        (self.top / "home" / "baton-instances" / "20261201T000000Z").mkdir(parents=True)
        self.link = self.top / "home" / "baton-instances" / "current"

    def pasted(self, text, code, replaced=None):
        """Whether the link is still there after `text` ran with a `pgrep` that exits `code`. `replaced` is what
        took the link's place before it ran: a "file" or a "directory"."""
        if self.link.is_dir() and not self.link.is_symlink():
            shutil.rmtree(self.link)
        elif os.path.lexists(self.link):
            os.unlink(self.link)
        if replaced == "file":
            self.link.write_text("kept")
        elif replaced == "directory":
            (self.link / "inside").mkdir(parents=True)
        else:
            os.symlink("20261201T000000Z", self.link)
        tools = self.top / ("bin-" + str(code))
        tools.mkdir(exist_ok=True)
        for name in ("rm", "bash"):
            os.symlink(shutil.which(name), tools / name) if not (tools / name).exists() else None
        if code != 127:
            (tools / "pgrep").write_text("#!/bin/sh\nexit " + str(code) + "\n")
            (tools / "pgrep").chmod(0o755)
        # On standard input and without `-e`: each line runs as it does at a prompt.
        import subprocess
        subprocess.run([str(tools / "bash")], input=text, text=True, capture_output=True, timeout=60, cwd=str(self.top),
                       env={"HOME": str(self.top / "home"), "PATH": str(tools)})
        return self.link.is_symlink()

    def lines(self):
        from tools import instance_name
        yield "just releases", instance_name.removal(str(self.link)) + "\n"
        text = (_DISTRIBUTION.parent / "docs" / "STACK.md").read_text()
        found = [block for block in re.findall(r"```sh\n(.*?)```", text, re.S) if "pgrep" in block]
        self.assertEqual(len(found), 1)
        yield "STACK.md", found[0]

    def test_only_a_search_that_ran_and_found_nothing_removes_the_link(self):
        for source, text in self.lines():
            self.assertNotIn("|| rm", text, source)
            for code in (0, 2, 3, 127):
                self.assertTrue(self.pasted(text, code), (source, code, "the link was removed"))
            self.assertFalse(self.pasted(text, 1), (source, "the link is still there"))

    def test_what_has_replaced_the_link_is_never_removed(self):
        for source, text in self.lines():
            self.assertIn(" && [ -L ", text, source)
            self.assertFalse(self.pasted(text, 1, "file"))
            self.assertEqual(self.link.read_text(), "kept", source)
            self.assertFalse(self.pasted(text, 1, "directory"))
            self.assertTrue((self.link / "inside").is_dir(), source)

    def test_the_search_pattern_is_the_literal_path(self):
        from tools import instance_name
        self.assertEqual(instance_name.removal("/h/a.b+c/current"),
                         "pgrep -af -- '/h/a\\.b\\+c/current/'; [ $? -eq 1 ] && [ -L /h/a.b+c/current ] && rm -- /h/a.b+c/current")


class TheIdentityLabel(unittest.TestCase):
    def test_release_staged_and_dev_answers(self):
        self.assertEqual(release_label.stated(release_label.released("12.0.0-rc.1", "a" * 40)), "12.0.0-rc.1")
        self.assertEqual(release_label.stated(release_label.staged("20261214T000000Z-baton-aaaaaaaa", "a" * 40)),
                         "staged 20261214T000000Z-baton-aaaaaaaa")
        self.assertEqual(release_label.stated(None), "dev build")

    def test_identity_from_source_says_dev_build(self):
        stream = io.StringIO()
        with mock.patch("sys.stdout", stream):
            stack_command.main(["identity"])
        self.assertEqual(json.loads(stream.getvalue())["release"], "dev build")

    def test_a_frozen_runtime_reads_the_label_beside_itself(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temporary:
            release_label.write(temporary, release_label.released("12.0.0", "b" * 40))
            with mock.patch.object(stack_command, "frozen", return_value=True), \
                    mock.patch.object(stack_command, "executable",
                                      return_value=os.path.join(temporary, release.COMMAND)):
                self.assertEqual(release_label.stated(release_label.running()), "12.0.0")

    def test_the_broker_contract_is_one_constant(self):
        self.assertEqual(broker_contract.BROKER_CONTRACT_VERSION, 2)
        checkout = Path(__file__).resolve().parents[4]
        self.assertEqual(release.declared(checkout)[1], broker_contract.BROKER_CONTRACT_VERSION)


if __name__ == "__main__":                                  # pragma: no cover
    unittest.main()
