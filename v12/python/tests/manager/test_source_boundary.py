"""W71917 — the source/workspace boundary, from both sides of it.

WHAT THE RULING ASKS FOR, and each clause is a class below:

  one manager-validated nominated source, mounted READ-ONLY at
  `/input/source`, and a separate manager-created, manager-custodied,
  DISK-BACKED workspace mounted writable;
  an ordinary local path that does not walk, copy, snapshot, enumerate, hash
  or Git-process the nominated source;
  a Git-agnostic manager, with the version-control profile owned outside it;
  a declared workspace capacity proved at admission and bounded tmpfs
  scratch, with checkout, build/cache, test artifacts, output and logs not
  relying on scratch;
  restart adopting the EXACT manager-owned workspace, while foreign,
  symlinked or replaced source/workspace paths refuse before runtime start.

WHY THE NO-COPY CASE IS A SABOTAGE RATHER THAN AN INSPECTION. "This code does
not enumerate the source" is the kind of claim a reading proves badly: a walk
three calls down is still a walk, and an assertion about the module's text
would pass the day somebody adds one through a helper. So
`NothingReadsTheNominatedSource` REMOVES the ability to walk -- `os.walk`,
`os.listdir`, `os.scandir`, `directory_manifest` and `copied_manifest` all
raise -- and then drives the whole delivery. A path that enumerates anything
fails; a path that does not, cannot.

AND THE SOURCE IS BOOBY-TRAPPED BESIDES, because a sabotage proves the
manager's own frames and not the interpreter's. The nominated tree carries a
FIFO, an unreadable file and a directory the manager may not enter: a copier
would block on the first, fail on the second and refuse on the third, and a
delivery that stays green over all three is one that did not look.
"""

import os
import subprocess
import tempfile
import unittest
from unittest import mock

from baton_v12.contracts import ContractRefusal, digest
from baton_v12.worker_manager import ControlStore, oci, source_boundary
from baton_v12.worker_manager import workspaces
from baton_v12.worker_manager.source_boundary import (
    BACKING, DELIVERY, MEMORY_FILESYSTEMS, MIN_WORKSPACE_BYTES,
    NON_SCRATCH_USES, SCRATCH_BYTES, SOURCE_NAME, SOURCE_TARGET,
    WORKSPACE_TARGET, adopt_source_boundary, boundary_mounts,
    check_disk_backed, compose_source_boundary, declared_profile,
    filesystem_of, nominate_source, source_consumption, workspace_capacity)

from . import disk_roots, input_roots, source_scopes
from . import scratch_fixture  # 05R: execution starts deliver their scratch

ATTEMPT = "attempt-w71917-1"
IMAGE = "sha256:" + "e" * 64


# -- the bind-mount capability, probed rather than assumed -------------------
#
# W71917 run7 review [P0] asks for a REAL same-filesystem bind mount "at the
# authorized boundary where the required namespace capability is available",
# and that qualifier is the whole reason this probe exists: establishing one
# needs either privilege or an unprivileged mount namespace, and a managed
# turn has neither on every host.
#
# WHAT IS NOT SKIPPED IS THE BOUNDARY ITSELF. The refusal is proved without any
# capability by the case that reports the mountpoint through the kernel's own
# table, which is the fact the corrected code reads and which fails against the
# device-only implementation. The real bind adds that the kernel agrees with
# the model; it is not the only thing standing between this defect and a
# regression, so a host that cannot create one still runs a discriminating
# test rather than a green blank.

def _bind_argv(source, target):
    return ["unshare", "--mount", "--map-root-user",
            "mount", "--bind", source, target]


def _can_bind_mount():
    try:
        answer = subprocess.run(
            ["unshare", "--mount", "--map-root-user", "true"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return False
    return answer.returncode == 0


def _bind(source, target):
    subprocess.run(_bind_argv(source, target), check=True, timeout=60)


def _unbind(target):
    subprocess.run(["unshare", "--mount", "--map-root-user",
                    "umount", target],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   timeout=60)


class BoundaryCase(unittest.TestCase):
    """One manager-owned storage root on real disk, and one nominated tree.

    THE STORAGE IS DISK-BACKED DELIBERATELY AND THE NOMINATION IS NOT
    NECESSARILY, which is the asymmetry the ruling creates: the workspace is
    this manager's and must be storage, while the nominated source is somebody
    else's directory and this manager takes no view of what it is on.
    """

    def setUp(self):
        self.root = disk_roots.disk_backed_under(self)
        self.storage = os.path.join(self.root, "storage")
        os.makedirs(self.storage)
        self.store = ControlStore.open(
            os.path.join(self.root, "control.sqlite3"),
            incarnation="source-boundary-1",
            clock=lambda: "2026-08-24T00:00:00.000Z")
        self.addCleanup(self.store.close)
        # W257624 R3: THE DEPLOYMENT'S OWN RECORD, performed here because these
        # cases adopt and remove roots under a storage tree this fixture
        # created. The guard reads the configured store rather than trusting
        # the operand, so a fixture that never recorded one is a deployment
        # nobody wired -- which is the state the guard exists to refuse.
        workspaces.configure_workspace_storage(self.store, self.storage)
        self.group = input_roots.configured_group(self.store)
        self.source = os.path.join(self.root, "nominated")
        os.makedirs(os.path.join(self.source, "pkg"))
        with open(os.path.join(self.source, "pkg", "one.py"), "w",
                  encoding="utf-8") as writing:
            writing.write("# a file no manager reads\n")

    def roots(self, attempt=ATTEMPT):
        return workspaces.assignment_workspace(self.group, self.storage,
                                               attempt)

    def capacity(self):
        return workspace_capacity(MIN_WORKSPACE_BYTES + 1)

    def composed(self, attempt=ATTEMPT):
        roots = self.roots(attempt)
        return roots, compose_source_boundary(nominate_source(self.source),
                                              roots, self.capacity())


class TheRuntimeReceivesOneMountedSourceAndOneWritableWorkspace(BoundaryCase):
    """The positive path, end to end, down to the argv the engine receives."""

    def test_the_boundary_names_the_two_roots_and_the_mountpoint(self):
        roots, boundary = self.composed()
        self.assertEqual(boundary.source.place, self.source)
        self.assertEqual(boundary.workspace,
                         os.path.realpath(roots["workspace"]))
        self.assertEqual(boundary.mountpoint,
                         os.path.join(os.path.realpath(roots["inputs"]),
                                      SOURCE_NAME))
        self.assertTrue(os.path.isdir(boundary.mountpoint))

    def test_the_mountpoint_is_established_empty_and_nothing_is_copied(self):
        """The whole difference from the retired bootstrap, on disk.

        The copied bootstrap wrote the nominated tree into this directory. The
        replacement establishes it and leaves it alone, so what the manifest
        declares at that destination -- the empty tree -- is what is actually
        there.
        """
        _roots, boundary = self.composed()
        self.assertEqual(os.listdir(boundary.mountpoint), [])
        self.assertEqual(
            workspaces.directory_manifest(boundary.mountpoint),
            {"entries": [], "entry_count": 0, "total_bytes": 0,
             "tree_digest": digest([])})

    def test_the_two_binds_are_read_only_source_and_writable_workspace(self):
        _roots, boundary = self.composed()
        self.assertEqual(
            boundary_mounts(boundary),
            ((self.source, SOURCE_TARGET, False),
             (boundary.workspace, WORKSPACE_TARGET, True)))

    def test_the_start_vector_carries_the_read_only_source_bind(self):
        roots, boundary = self.composed()
        argv = scratch_fixture.run_vector(
            "docker", image_digest=IMAGE, labels=_labels(),
            assignment_roots=roots, posture="execution",
            mounts=[{"source": roots["inputs"], "target": "/input",
                     "writable": False},
                    {"source": roots["workspace"], "target": "/output",
                     "writable": True}],
            source_delivered=boundary, name="runtime-1",
            workspace_group=self.group)
        self.assertIn(
            f"type=bind,source={self.source},target={SOURCE_TARGET},"
            f"readonly=true", argv)
        # AND THE WORKSPACE IS THE ONE WRITABLE BIND. A vector in which the
        # source were writable, or the workspace were not, would be the
        # boundary inverted rather than composed.
        # 05R: beside the attempt's scratch and verifier temp, which every
        # execution start carries and `without` requires to be exactly those.
        writable = [one for one in scratch_fixture.without(argv)
                    if one.startswith("type=bind,") and "readonly=false" in one]
        self.assertEqual(
            writable,
            [f"type=bind,source={os.path.realpath(roots['workspace'])},"
             f"target=/output,readonly=false"])

    def test_an_assignment_mount_at_the_source_target_is_refused(self):
        """Two binds on one path: the second hides the first, and neither this
        manager nor the engine says which the worker reads."""
        roots, boundary = self.composed()
        with self.assertRaises(ContractRefusal) as caught:
            scratch_fixture.run_vector(
                "docker", image_digest=IMAGE, labels=_labels(),
                assignment_roots=roots, posture="execution",
                mounts=[{"source": roots["inputs"], "target": SOURCE_TARGET,
                         "writable": False}],
                source_delivered=boundary, name="runtime-collision",
                workspace_group=self.group)
        self.assertEqual(caught.exception.category, "policy")
        self.assertIn("already mounts", caught.exception.message)

    def test_a_source_landing_under_no_read_only_mount_is_refused(self):
        """A bind onto the image filesystem, or under something the worker may
        write, is not a delivery this adapter composes."""
        roots, boundary = self.composed()
        with self.assertRaises(ContractRefusal) as caught:
            scratch_fixture.run_vector(
                "docker", image_digest=IMAGE, labels=_labels(),
                assignment_roots=roots, posture="execution",
                mounts=[{"source": roots["workspace"], "target": "/output",
                         "writable": True}],
                source_delivered=boundary, name="runtime-bare",
                workspace_group=self.group)
        self.assertEqual(caught.exception.category, "policy")
        self.assertIn("read-only mount", caught.exception.message)

    def test_a_boundary_from_another_assignment_is_refused(self):
        """W71917 second review [P1]: the cross-wire, and it is a real one.

        Every rule this family had passed while the read-only claim was false.
        Attempt A's boundary is composed GENUINELY, over a source that happens
        to be attempt B's workspace -- which is nothing to A, because B's roots
        are not A's and containment is asked about A's own. That boundary is
        then handed to a start carrying B's own genuinely allocated roots, so
        the same host directory reaches the container writable at `/output`
        and read-only at `/input/source`, and the worker can rewrite the Work
        it was given through the other name.

        The target rules cannot see this: the target is the constant, it is
        inside a read-only assignment mount, and the capability is one this
        manager minted. What was missing is the only question that separates
        them -- whose assignment it was proved over.
        """
        other = self.roots("attempt-w71917-cross")
        alias = os.path.realpath(other["workspace"])
        mine = self.roots(ATTEMPT)
        crossed = compose_source_boundary(nominate_source(alias), mine,
                                          self.capacity())
        with self.assertRaises(ContractRefusal) as caught:
            scratch_fixture.run_vector(
                "docker", image_digest=IMAGE, labels=_labels(),
                assignment_roots=other, posture="execution",
                mounts=[{"source": other["inputs"], "target": "/input",
                         "writable": False},
                        {"source": other["workspace"], "target": "/output",
                         "writable": True}],
                source_delivered=crossed, name="runtime-crosswire",
                workspace_group=self.group)
        self.assertEqual(caught.exception.category, "policy")
        self.assertIn("proved over the workspace", caught.exception.message)

    def test_a_boundary_proved_over_another_input_root_is_refused(self):
        """The mountpoint half of the same question.

        A boundary whose workspace matched but whose mountpoint was
        established inside a different assignment's input root would bind over
        a directory this start never created.
        """
        roots, boundary = self.composed()
        other = self.roots("attempt-w71917-other-inputs")
        with self.assertRaises(ContractRefusal) as caught:
            scratch_fixture.run_vector(
                "docker", image_digest=IMAGE, labels=_labels(),
                assignment_roots={"workspace": roots["workspace"],
                                  "inputs": other["inputs"]},
                posture="execution",
                mounts=[{"source": other["inputs"], "target": "/input",
                         "writable": False},
                        {"source": roots["workspace"], "target": "/output",
                         "writable": True}],
                source_delivered=boundary, name="runtime-other-inputs",
                workspace_group=self.group)
        self.assertEqual(caught.exception.category, "policy")
        self.assertIn("input root establishes", caught.exception.message)

    def test_a_source_replaced_after_adoption_never_reaches_the_argv(self):
        """W71917 second review [P1]: adoption proved an object and the argv
        was composed from a NAME.

        The directory is unlinked and recreated after the boundary is adopted,
        which is the substitution `nominate_source` cannot see by spelling and
        `adopt_source_boundary` has already run past. The last comparison this
        manager can make is where the binds are derived, so it is made there.
        """
        roots, boundary = self.composed()
        adopted = adopt_source_boundary(boundary, roots)
        replacement = os.path.join(self.root, "replacement")
        os.makedirs(replacement, exist_ok=True)
        os.rename(self.source, os.path.join(self.root, "displaced"))
        os.rename(replacement, self.source)
        self.assertNotEqual(os.lstat(self.source).st_ino, adopted.inode)
        with self.assertRaises(ContractRefusal) as caught:
            boundary_mounts(adopted)
        self.assertEqual(caught.exception.category, "integrity")
        self.assertIn("re-pointed", caught.exception.message)

    def test_a_start_composes_no_source_bind_without_a_boundary(self):
        """The pre-W71917 shape is an addition rather than a migration."""
        roots = self.roots()
        argv = scratch_fixture.run_vector(
            "docker", image_digest=IMAGE, labels=_labels(),
            assignment_roots=roots, posture="execution",
            mounts=[{"source": roots["inputs"], "target": "/input",
                     "writable": False}],
            name="runtime-2", workspace_group=self.group)
        self.assertEqual([one for one in argv if SOURCE_TARGET in one], [])


class NothingReadsTheNominatedSource(BoundaryCase):
    """The no-copy, no-enumeration rule, proved by taking the ability away."""

    WALKERS = ("walk", "listdir", "scandir")

    def setUp(self):
        super().setUp()
        # A TREE THAT PUNISHES A COPIER, beside the sabotage. Each entry
        # defeats a different half of the retired bootstrap: an unreadable
        # file fails an `open`, a directory with no execute bit fails a
        # descent, and a FIFO makes a blocking `open` hang forever -- which is
        # the failure a test cannot even report, so it is the one most worth
        # making impossible.
        os.mkfifo(os.path.join(self.source, "pipe"))
        unreadable = os.path.join(self.source, "unreadable.txt")
        with open(unreadable, "w", encoding="utf-8") as writing:
            writing.write("nobody reads this\n")
        os.chmod(unreadable, 0o000)
        closed = os.path.join(self.source, "closed")
        os.makedirs(closed)
        os.chmod(closed, 0o000)
        self.addCleanup(os.chmod, closed, 0o700)

    def sabotaged(self):
        """Every way to enumerate a tree, replaced with a refusal.

        THE PATCHES LAND ON `os` AND ON THE MANAGER'S OWN COPIERS, which are
        two different escapes: a direct `os.walk` in this module, and a call
        into `workspaces` that walks on its behalf. Patching only the first
        would leave "the manager did not walk, its helper did", which is the
        distinction with no difference this Work exists to close.
        """
        patches = [mock.patch.object(os, name, side_effect=_walked)
                   for name in self.WALKERS]
        patches += [
            mock.patch.object(workspaces, "directory_manifest",
                              side_effect=_measured),
            mock.patch.object(workspaces, "copied_manifest",
                              side_effect=_measured)]
        for one in patches:
            one.start()
            self.addCleanup(one.stop)

    def test_the_whole_delivery_composes_with_no_walker_available(self):
        roots = self.roots()
        capacity = self.capacity()
        self.sabotaged()
        boundary = compose_source_boundary(nominate_source(self.source),
                                           roots, capacity)
        adopted = adopt_source_boundary(boundary, roots)
        self.assertEqual(boundary_mounts(adopted)[0],
                         (self.source, SOURCE_TARGET, False))

    def test_the_start_vector_composes_with_no_walker_available(self):
        roots, boundary = self.composed()
        self.sabotaged()
        argv = scratch_fixture.run_vector(
            "docker", image_digest=IMAGE, labels=_labels(),
            assignment_roots=roots, posture="execution",
            mounts=[{"source": roots["inputs"], "target": "/input",
                     "writable": False},
                    {"source": roots["workspace"], "target": "/output",
                     "writable": True}],
            source_delivered=boundary, name="runtime-3",
            workspace_group=self.group)
        self.assertIn(
            f"type=bind,source={self.source},target={SOURCE_TARGET},"
            f"readonly=true", argv)

    def test_the_sabotage_can_actually_fail(self):
        """A walker that is not really disabled passes the cases above for the
        wrong reason, which is the failure mode of every check like this."""
        self.sabotaged()
        with self.assertRaises(AssertionError):
            os.listdir(self.source)
        with self.assertRaises(AssertionError):
            workspaces.directory_manifest(self.source)

    def test_the_cost_does_not_depend_on_what_is_in_the_tree(self):
        """One `lstat` and one `fstat`, whatever is behind the mount.

        Counting the syscalls a nomination makes is how "this is O(1) in the
        size of the source" becomes a measured fact rather than a claim about
        the code's shape.
        """
        for name in ("small", "large"):
            place = os.path.join(self.root, name)
            os.makedirs(place)
            for index in range(1 if name == "small" else 200):
                with open(os.path.join(place, f"{index}.txt"), "w",
                          encoding="utf-8") as writing:
                    writing.write("x" * 64)
        counted = {}
        for name in ("small", "large"):
            place = os.path.join(self.root, name)
            with mock.patch.object(os, "lstat",
                                   side_effect=os.lstat) as watching:
                nominate_source(place)
            counted[name] = watching.call_count
        self.assertEqual(counted["small"], counted["large"])


class TheManagerTakesNoViewOfVersionControl(BoundaryCase):
    """Git-agnostic, and the boundary is structural rather than a promise."""

    def test_a_tree_carrying_version_control_metadata_is_treated_the_same(
            self):
        """The one case a Git-aware manager would behave differently on."""
        plain = self.composed("attempt-plain")[1]
        os.makedirs(os.path.join(self.source, ".git", "objects"))
        with open(os.path.join(self.source, ".git", "HEAD"), "w",
                  encoding="utf-8") as writing:
            writing.write("ref: refs/heads/main\n")
        versioned = self.composed("attempt-versioned")[1]
        self.assertEqual(boundary_mounts(plain)[0],
                         boundary_mounts(versioned)[0])

    # `checkout` IS DELIBERATELY NOT ON THIS LIST, and the omission is the
    # distinction the whole class is about. It appears in `NON_SCRATCH_USES`
    # as the ruling's own name for one of the five things that must not rely
    # on scratch -- a property of a workspace, stated by a manager that has no
    # idea how a checkout is produced. The words below are version-control
    # ACTS and OBJECTS; naming one would be an inference, and naming a use is
    # not.
    VOCABULARY = ("git", "clone", "rev-parse", "refs", "hardlink", "worktree",
                  "submodule", "fetch")

    def test_the_boundary_module_names_no_version_control_vocabulary(self):
        """Read off the module, and off the RUNTIME pieces of it.

        SCANNED WITH `ast`, NOT AS TEXT, for the reason
        `tests/authority/test_boundary` gives about its own reach scan: this
        module's prose says, correctly, that the manager is Git-agnostic and
        that a Git-aware profile is somebody else's, and a checker that cannot
        tell a claim from a reach is a checker that punishes documentation. So
        what is scanned is every identifier and every string literal that is
        NOT a docstring -- the pieces the running code can actually use.

        WORD BOUNDARIES, because `isdigit` contains `git` and is not version
        control. The three-letter substring is exactly the kind of match that
        makes a word list untrustworthy, and untrustworthy is worse than
        absent.

        SCOPED TO THIS MODULE rather than the package, and the scope is the
        claim. W71917 is what introduced a nominated source, so this module is
        where a version-control inference would have been added; the manager's
        pre-existing vocabulary elsewhere -- a declared OUTPUT TYPE an
        assignment may name, for one -- is not this Work's to relitigate. The
        package-wide half of the same claim is
        `TheProfilesAreOwnedOutsideTheManager`, which proves the manager
        cannot reach the code where these words mean something.
        """
        import ast
        import pathlib
        import re
        place = pathlib.Path(source_boundary.__file__)
        tree = ast.parse(place.read_text(encoding="utf-8"), str(place))
        for piece in _runtime_pieces(tree):
            for word in self.VOCABULARY:
                with self.subTest(word=word, piece=piece[:60]):
                    self.assertIsNone(
                        re.search(rf"\b{word}\b", piece, re.IGNORECASE),
                        f"{place.name} names {word!r} in running code; the "
                        f"manager carries the profile as opaque text and "
                        f"reads nothing into it")

    def test_the_vocabulary_sweep_is_not_vacuous(self):
        """A sweep that resolves nothing passes the case above for the wrong
        reason -- and the words really are found where they DO belong."""
        import ast
        import pathlib
        import re
        from baton_v12.source_profiles import checkout
        place = pathlib.Path(checkout.__file__)
        pieces = list(_runtime_pieces(
            ast.parse(place.read_text(encoding="utf-8"), str(place))))
        self.assertGreater(len(pieces), 20)
        found = {word for word in self.VOCABULARY for piece in pieces
                 if re.search(rf"\b{word}\b", piece, re.IGNORECASE)}
        self.assertIn("git", found)
        self.assertIn("clone", found)

    def test_the_profile_word_crosses_without_being_interpreted(self):
        for profile in ("git", "generic", "svn", "something-nobody-wrote-yet"):
            with self.subTest(profile=profile):
                declared = source_consumption(profile)
                self.assertEqual(
                    declared[source_boundary.CONSUMPTION_KEY],
                    {"delivery": DELIVERY, "workspace": BACKING,
                     "profile": profile})
                self.assertEqual(
                    declared_profile({"consumption": declared}), profile)

    def test_a_descriptor_that_declares_no_boundary_is_refused(self):
        with self.assertRaises(ContractRefusal) as caught:
            declared_profile({"consumption": {"baton.directory/1": {}}})
        self.assertEqual(caught.exception.code, "schema")

    def test_a_declaration_naming_another_delivery_is_refused(self):
        for member, value in (("delivery", "staged-copy"),
                              ("workspace", "tmpfs")):
            with self.subTest(member=member):
                declared = source_consumption("generic")
                declared[source_boundary.CONSUMPTION_KEY][member] = value
                with self.assertRaises(ContractRefusal) as caught:
                    declared_profile({"consumption": declared})
                self.assertEqual((caught.exception.category,
                                  caught.exception.code),
                                 ("policy", "denied"))


class TheProfilesAreOwnedOutsideTheManager(unittest.TestCase):
    """The Git-aware and non-Git profiles, and the separation between them.

    IMPORTED HERE AND NOWHERE IN THE MANAGER, which is the property under
    test as much as anything either profile does.
    """

    def test_the_manager_does_not_import_the_profile_package(self):
        import ast
        import pathlib
        import baton_v12.worker_manager as package
        root = pathlib.Path(package.__file__).resolve().parent
        for place in sorted(root.rglob("*.py")):
            tree = ast.parse(place.read_text(encoding="utf-8"), str(place))
            for node in ast.walk(tree):
                named = []
                if isinstance(node, ast.Import):
                    named = [one.name for one in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    named = [node.module or ""]
                for one in named:
                    with self.subTest(source=place.name, module=one):
                        self.assertNotIn("source_profiles", one)

    def test_a_git_profile_clones_copy_safely_and_verifies_the_base(self):
        from baton_v12 import source_profiles
        base = "b" * 40
        plan = source_profiles.checkout_plan(
            SOURCE_TARGET, WORKSPACE_TARGET,
            profile=source_profiles.GIT_PROFILE, declared=base)
        clone, detach, verify = (one["argv"] for one in plan["steps"])
        # COPY-SAFE. Without these the clone hardlinks its objects to the
        # read-only mount's inodes, so the workspace and the nominated source
        # become two names for one object -- the aliasing the read-only bind
        # exists to prevent.
        self.assertIn("--no-hardlinks", clone)
        self.assertIn("--no-local", clone)
        # INSIDE THE WRITABLE WORKSPACE, never beside the mount.
        self.assertTrue(clone[-1].startswith(WORKSPACE_TARGET + "/"))
        self.assertEqual(clone[-2], SOURCE_TARGET)
        self.assertEqual(plan["source_root"], clone[-1])
        # THE WORKTREE IS PUT AT THE DECLARED COMMIT. W71917 run7 review [P1]:
        # cloning takes the source's CURRENT HEAD, so without this step the
        # worker edits whatever the mount happened to be on.
        self.assertEqual(detach[:2], ("git", "-C"))
        self.assertEqual(detach[2], clone[-1])
        self.assertEqual(detach[3:5], ("checkout", "--detach"))
        self.assertEqual(detach[-1], f"{base}^{{commit}}")
        # AND THE ACTIVE HEAD IS WHAT IS THEN CONFIRMED, against the declared
        # base. Asking whether the base EXISTS is what the superseded plan did,
        # and a repository can answer that yes while its worktree is elsewhere.
        self.assertEqual(verify[:2], ("git", "-C"))
        self.assertEqual(verify[2], clone[-1])
        self.assertEqual(verify[-3:], ("rev-parse", "--verify", "HEAD"))
        self.assertEqual([one["expect_stdout"] for one in plan["steps"]],
                         [None, None, base])

    def test_the_plan_lands_on_the_declared_base_when_source_head_moved_on(
            self):
        """W71917 run7 review [P1], against a REAL repository.

        The argv-shape case above cannot see this defect: clone-then-`rev-parse`
        composes perfectly well and both commands succeed. What distinguishes
        the plans is what the worktree ends up being, so this builds a source
        whose HEAD is a SECOND commit while the assignment declares the first,
        runs the plan's steps for real, and requires the checkout to be at the
        declared base with the declared base's content.

        Against the superseded plan the clone lands on the newer commit, both
        steps still exit zero, and this fails on the content assertion -- which
        is the worker editing the wrong revision.
        """
        import shutil
        import subprocess as run

        if shutil.which("git") is None:                  # pragma: no cover
            self.skipTest("this run has no git, so the real-repository "
                          "checkout cannot be exercised")
        from baton_v12 import source_profiles

        root = disk_roots.disk_backed_under(self)
        source = os.path.join(root, "source")
        os.makedirs(source)

        def git(*argv, where=source):
            answer = run.run(["git", "-C", where, *argv], check=True,
                             capture_output=True, text=True, timeout=120)
            return answer.stdout.strip()

        git("init", "--quiet", "-b", "main")
        git("config", "user.email", "w71917@example.invalid")
        git("config", "user.name", "W71917")
        with open(os.path.join(source, "file.txt"), "w",
                  encoding="utf-8") as writing:
            writing.write("the declared base\n")
        git("add", "file.txt")
        git("commit", "--quiet", "-m", "declared base")
        declared = git("rev-parse", "HEAD")
        # THE SOURCE MOVES ON, which is the whole point: it still CONTAINS the
        # declared commit, so an existence check is satisfied by it.
        with open(os.path.join(source, "file.txt"), "w",
                  encoding="utf-8") as writing:
            writing.write("somebody else's later work\n")
        git("commit", "--quiet", "-am", "later work")
        self.assertNotEqual(git("rev-parse", "HEAD"), declared)

        workspace = os.path.join(root, "workspace")
        os.makedirs(workspace)
        plan = source_profiles.checkout_plan(
            source, workspace, profile=source_profiles.GIT_PROFILE,
            declared=declared)
        for step in plan["steps"]:
            answer = run.run(list(step["argv"]), capture_output=True,
                             text=True, timeout=300)
            self.assertEqual(answer.returncode, 0,
                             f"{step['argv']} failed: {answer.stderr}")
            if step["expect_stdout"] is not None:
                self.assertEqual(answer.stdout.strip(), step["expect_stdout"],
                                 "the checkout is not at the declared base")
        # THE WORKTREE IS THE DECLARED COMMIT, by its content and not only by
        # a ref: a plan that resolved the ref while leaving the tree alone
        # would pass the step above and fail here.
        with open(os.path.join(plan["source_root"], "file.txt"),
                  encoding="utf-8") as reading:
            self.assertEqual(reading.read(), "the declared base\n")
        # AND THE MOUNT IS UNTOUCHED, still on its own later commit.
        self.assertNotEqual(git("rev-parse", "HEAD"), declared)

    def test_a_generic_profile_uses_the_same_boundary_with_no_inference(self):
        from baton_v12 import source_profiles
        plan = source_profiles.checkout_plan(
            SOURCE_TARGET, WORKSPACE_TARGET,
            profile=source_profiles.GENERIC_PROFILE)
        # NO STEPS AT ALL, and the mount IS the source root: the generic
        # profile is not a degraded Git one, it is the same delivery with no
        # version-control act in it.
        self.assertEqual(plan["steps"], ())
        self.assertEqual(plan["source_root"], SOURCE_TARGET)
        self.assertEqual(plan["workspace"], WORKSPACE_TARGET)
        self.assertNotIn("base", plan)

    def test_a_generic_profile_carrying_a_base_is_refused(self):
        from baton_v12 import source_profiles
        with self.assertRaises(source_profiles.ProfileRefusal):
            source_profiles.checkout_plan(
                SOURCE_TARGET, WORKSPACE_TARGET,
                profile=source_profiles.GENERIC_PROFILE, declared="c" * 40)

    def test_a_git_profile_without_a_base_is_refused(self):
        from baton_v12 import source_profiles
        with self.assertRaises(source_profiles.ProfileRefusal):
            source_profiles.checkout_plan(
                SOURCE_TARGET, WORKSPACE_TARGET,
                profile=source_profiles.GIT_PROFILE)

    def test_an_abbreviated_base_is_refused_rather_than_resolved(self):
        """Expanding one would make this composer ask the mount a question,
        and the answer would decide which object gets verified."""
        from baton_v12 import source_profiles
        for declared in ("b" * 7, "b" * 39, "B" * 40, "z" * 40, ""):
            with self.subTest(declared=declared):
                with self.assertRaises(source_profiles.ProfileRefusal):
                    source_profiles.check_declared_base(declared)

    def test_both_object_widths_are_accepted_and_never_converted(self):
        from baton_v12 import source_profiles
        for width, kind in source_profiles.BASE_KINDS.items():
            with self.subTest(width=width):
                base = "a" * width
                plan = source_profiles.checkout_plan(
                    SOURCE_TARGET, WORKSPACE_TARGET,
                    profile=source_profiles.GIT_PROFILE, declared=base)
                self.assertEqual(plan["base"], base)
                self.assertEqual(plan["base_kind"], kind)

    # -- W105575: the prepared persistent development line -------------------

    def test_a_prepared_line_plans_no_step_and_consumes_the_workspace(self):
        """The line was materialized before the runtime existed.

        Its plan is therefore empty for the same reason the generic one is --
        there is nothing to turn into somewhere the worker may work -- but its
        source root is the WORKSPACE rather than the mount, because the
        workspace already IS the checkout.
        """
        from baton_v12.source_profiles import checkout
        base = "d" * 40
        plan = checkout.checkout_plan(
            SOURCE_TARGET, WORKSPACE_TARGET,
            profile=checkout.GIT_LINE_PROFILE, declared=base)
        self.assertEqual(plan["steps"], ())
        self.assertEqual(plan["source_root"], WORKSPACE_TARGET)
        self.assertEqual(plan["workspace"], WORKSPACE_TARGET)
        self.assertEqual(plan["base"], base)
        self.assertEqual(plan["base_kind"], "sha1")
        # NOT THE MOUNT. A prepared line's material came from the manager's own
        # materialization; a plan that also named the mount as a source root
        # would be a second, unreviewed route for bytes into the candidate.
        self.assertNotEqual(plan["source_root"], SOURCE_TARGET)

    def test_a_prepared_line_without_a_base_is_refused(self):
        from baton_v12.source_profiles import checkout
        with self.assertRaises(checkout.ProfileRefusal):
            checkout.checkout_plan(SOURCE_TARGET, WORKSPACE_TARGET,
                                   profile=checkout.GIT_LINE_PROFILE)

    def test_the_prepared_line_is_a_third_word_and_not_a_git_variant(self):
        """Selection is what the assignment SAYS, so the word is in the set.

        And it is not the checkpoint profile's word: `GitCheckpointProfile`
        keeps its own `git` identity for the LINE, while this names how a
        worker consumes the source it was mounted.
        """
        from baton_v12.source_profiles import checkout
        from baton_v12.checkpoint_profiles import GitCheckpointProfile
        self.assertIn(checkout.GIT_LINE_PROFILE, checkout.PROFILES)
        self.assertNotEqual(checkout.GIT_LINE_PROFILE, checkout.GIT_PROFILE)
        self.assertEqual(GitCheckpointProfile.name, checkout.GIT_PROFILE)
        with self.assertRaises(checkout.ProfileRefusal):
            checkout.checkout_plan(SOURCE_TARGET, WORKSPACE_TARGET,
                                   profile="git-lines", declared="d" * 40)

    def test_both_object_widths_are_accepted_for_a_prepared_line_too(self):
        from baton_v12.source_profiles import checkout
        for width, kind in checkout.BASE_KINDS.items():
            with self.subTest(width=width):
                base = "e" * width
                plan = checkout.checkout_plan(
                    SOURCE_TARGET, WORKSPACE_TARGET,
                    profile=checkout.GIT_LINE_PROFILE, declared=base)
                self.assertEqual(plan["base"], base)
                self.assertEqual(plan["base_kind"], kind)


class TheWorkspaceIsStorageAndScratchIsBounded(BoundaryCase):
    """Kernel-bounded scratch, a DECLARED capacity, and the rule that
    separates them.

    W71917's approved ruling: scratch is bounded and the workspace is not. The
    two used to be described as one thing, and the cases below hold each to
    what it actually does -- the tmpfs mounts carry a size the kernel applies,
    and the workspace declaration is proved once at admission and applied to
    nothing afterwards.
    """

    def test_the_runtime_gets_exactly_the_declared_bounded_scratch(self):
        composed = [value for flag, value in oci.RESTRICTIONS
                    if flag == "--tmpfs"]
        # THE DECLARED SCRATCH, AND ONE DECOY BESIDE IT. W202663 (owner
        # 2026-09-21T05:54:40Z): the legacy attempt-log spelling is mounted as
        # a 16 MiB private tmpfs so an old-byte writer lands in memory that
        # dies with the container; it is deliberately NOT in `SCRATCH_MOUNTS`,
        # which feeds the declared workspace-capacity floor
        # (`test_verifier_topology` keeps the floor at 80 MiB and the total
        # tmpfs at 96). W384870: this expectation named only the scratch
        # table, so it failed on the accepted decoy; it now names the whole
        # composed posture exactly, decoy included, with its size pinned.
        from baton_v12.worker_manager import attempt_logs
        decoy = f"{attempt_logs.LEGACY_LOG_TARGET}:rw,noexec,nosuid,nodev,size=16m"
        self.assertEqual(
            composed,
            [f"{target}:rw,noexec,nosuid,nodev,size={one >> 20}m"
             for target, one in source_boundary.SCRATCH_MOUNTS] + [decoy])
        self.assertNotIn(attempt_logs.LEGACY_LOG_TARGET,
                         [target for target, _ in source_boundary.SCRATCH_MOUNTS],
                         "the decoy is nobody's capacity")
        # AND IT IS SMALL, PRIVATE AND NON-EXECUTABLE, which is what makes it
        # scratch rather than a workspace.
        for value in composed:
            self.assertIn("noexec", value)
            self.assertIn("nosuid", value)
            self.assertIn("nodev", value)

    def test_a_workspace_on_a_memory_filesystem_is_refused(self):
        """The ruled uses do not rely on scratch, and this is where that is
        enforced rather than documented."""
        memory = _memory_backed_directory(self)
        with self.assertRaises(ContractRefusal) as caught:
            check_disk_backed(memory)
        self.assertEqual((caught.exception.category, caught.exception.code),
                         ("policy", "denied"))
        for use in NON_SCRATCH_USES:
            self.assertIn(use, caught.exception.message)

    def test_the_composed_workspace_is_proved_to_be_storage(self):
        roots = self.roots()
        capacity = self.capacity()
        with mock.patch.object(source_boundary, "filesystem_of",
                               return_value="tmpfs"):
            with self.assertRaises(ContractRefusal) as caught:
                compose_source_boundary(nominate_source(self.source), roots,
                                        capacity)
        self.assertEqual(caught.exception.category, "policy")

    def test_a_capacity_no_larger_than_the_scratch_bound_is_refused(self):
        """THE DETERMINISTIC >64 MiB PROOF, as a rule rather than a run.

        A workspace declared no larger than the private scratch beside it is a
        workspace whose entire contents would have fitted in that scratch --
        so a checkout, a build cache, test artifacts, the output and the logs
        could all have lived in memory and nothing about the delivery would
        say otherwise. The floor is the whole scratch bound and the comparison
        is strict, so the smallest admissible workspace is already one byte
        more than every memory filesystem the runtime has.
        """
        self.assertGreater(MIN_WORKSPACE_BYTES, SCRATCH_BYTES)
        for value in (1, SCRATCH_BYTES, MIN_WORKSPACE_BYTES):
            with self.subTest(max_bytes=value):
                with self.assertRaises(ContractRefusal) as caught:
                    workspace_capacity(value)
                self.assertEqual(caught.exception.category, "policy")
        self.assertEqual(workspace_capacity(MIN_WORKSPACE_BYTES + 1).max_bytes,
                         MIN_WORKSPACE_BYTES + 1)

    def test_a_declared_capacity_is_one_positive_whole_number(self):
        for max_bytes in (None, True, -1, 0, "many", 1.5):
            with self.subTest(max_bytes=max_bytes):
                with self.assertRaises(ContractRefusal):
                    workspace_capacity(max_bytes)

    def test_a_declared_capacity_carries_no_entry_ceiling(self):
        """The [P1] the run7 review found, as a rule rather than a docstring.

        `max_entries` was declared beside `max_bytes`, validated against this
        build's own bound, carried into the composed boundary -- and then
        reached no mount, no runtime and no sweep. A number nothing applies is
        a limit's name over no mechanism, which is the one shape the ruling
        does not permit, so the member is GONE rather than documented as
        inert. This fails against an implementation that keeps it.
        """
        declared = self.capacity()
        self.assertEqual(source_boundary.WorkspaceCapacity.__slots__,
                         ("max_bytes",))
        self.assertFalse(hasattr(declared, "max_entries"))
        with self.assertRaises(TypeError):
            workspace_capacity(MIN_WORKSPACE_BYTES + 1, 2000)
        # AND IT DOES NOT REAPPEAR ONE LAYER ALONG. The composed boundary is
        # what every later component reads, and the runtime binds are what the
        # engine receives; neither may carry a ceiling the delivery cannot
        # apply.
        _roots, boundary = self.composed()
        self.assertEqual(boundary.capacity, declared)
        self.assertFalse(hasattr(boundary.capacity, "max_entries"))
        workspace = [one for one in boundary_mounts(boundary) if one[2]]
        self.assertEqual(workspace, [(boundary.workspace, WORKSPACE_TARGET,
                                      True)])

    def test_the_declared_capacity_is_proved_and_not_reserved(self):
        """Admission evidence about an INSTANT, which is what the ruling says
        it is.

        A reservation would make the second assignment's proof answer against
        what the first one took. Nothing is taken, so the filesystem reports
        the same free bytes to both and both are admitted -- which is the
        deployment exposure `DEPLOYMENT.md` states out loud rather than the
        bound the old name implied. An implementation that deducted an
        admitted declaration from a pool would refuse the second here.

        The filesystem's answer is FIXED for the duration rather than read for
        real, because a host with room to spare would admit both whatever this
        component did and the case would prove nothing.
        """
        declared = self.capacity()
        allocated = [self.roots("attempt-w71917-capacity-a"),
                     self.roots("attempt-w71917-capacity-b")]

        class Exactly:
            f_bavail = declared.max_bytes
            f_frsize = 1

        with mock.patch.object(os, "statvfs", return_value=Exactly()):
            for roots in allocated:
                with self.subTest(workspace=roots["workspace"]):
                    boundary = compose_source_boundary(
                        nominate_source(self.source), roots, declared)
                    self.assertEqual(boundary.capacity, declared)

    def test_a_capacity_the_storage_cannot_meet_is_refused_before_the_start(
            self):
        roots = self.roots()
        capacity = self.capacity()

        class Full:
            f_bavail = 1
            f_frsize = 512

        with mock.patch.object(os, "statvfs", return_value=Full()):
            with self.assertRaises(ContractRefusal) as caught:
                compose_source_boundary(nominate_source(self.source), roots,
                                        capacity)
        self.assertEqual(caught.exception.code, "limit")

    @unittest.skipUnless(
        os.environ.get("BATON_V12_LARGE_WORKSPACE_PROOF") == "1",
        "the >64 MiB disk-workspace proof writes more than the bootstrap "
        "container's whole 64 MiB tmpfs; set "
        "BATON_V12_LARGE_WORKSPACE_PROOF=1 on a host with room to run it")
    def test_more_than_the_scratch_bound_really_fits_in_the_workspace(self):
        """The rule above, executed rather than argued.

        DELIBERATELY GATED. This writes `MIN_WORKSPACE_BYTES + 1` bytes -- more
        than the runtime's entire private scratch -- which is the point of it
        and also why it must not run inside a bootstrap container whose own
        `/tmp` is that size. The rule it demonstrates is checked
        unconditionally by the case above; this is the demonstration that the
        rule is about real bytes on real storage.

        WHAT IT PROVES THAT THE RULE CANNOT. That the workspace the boundary
        composed actually accepts the declared volume, and that writing it
        touches no memory filesystem: the scratch directories are measured
        before and after and must not have moved.
        """
        _roots, boundary = self.composed()
        scratch = tempfile.gettempdir()
        before = os.statvfs(scratch).f_bavail
        place = os.path.join(boundary.workspace, "large-proof.bin")
        block = b"\0" * (1024 * 1024)
        written = 0
        with open(place, "wb") as writing:
            while written <= MIN_WORKSPACE_BYTES:
                writing.write(block)
                written += len(block)
        self.addCleanup(os.unlink, place)
        self.assertGreater(os.stat(place).st_size, MIN_WORKSPACE_BYTES)
        self.assertGreater(os.stat(place).st_size, SCRATCH_BYTES)
        self.assertNotIn(filesystem_of(place), MEMORY_FILESYSTEMS)
        if filesystem_of(scratch) in MEMORY_FILESYSTEMS:
            # A MEMORY SCRATCH THAT DID NOT SHRINK is the evidence that none of
            # this went through it. Compared with slack, because an unrelated
            # process on the host may also be using `/tmp`.
            self.assertGreater(os.statvfs(scratch).f_bavail,
                               before - (SCRATCH_BYTES // 4096))


class ForeignSymlinkedOrReplacedPathsRefuseBeforeTheStart(BoundaryCase):
    """The negative half, and every case refuses with no runtime started."""

    def test_a_symlinked_nominated_source_is_refused(self):
        linked = os.path.join(self.root, "linked")
        os.symlink(self.source, linked)
        with self.assertRaises(ContractRefusal) as caught:
            nominate_source(linked)
        self.assertEqual(caught.exception.code, "path")
        self.assertIn("link", caught.exception.message)

    def test_a_nominated_source_with_a_linked_ancestor_is_refused(self):
        """The escape that looks perfectly ordinary until it is followed."""
        os.makedirs(os.path.join(self.root, "real", "tree"))
        os.symlink(os.path.join(self.root, "real"),
                   os.path.join(self.root, "alias"))
        with self.assertRaises(ContractRefusal) as caught:
            nominate_source(os.path.join(self.root, "alias", "tree"))
        self.assertEqual(caught.exception.code, "path")

    def test_a_nominated_source_that_is_not_a_directory_is_refused(self):
        place = os.path.join(self.root, "a-file")
        with open(place, "w", encoding="utf-8") as writing:
            writing.write("not a tree\n")
        with self.assertRaises(ContractRefusal) as caught:
            nominate_source(place)
        self.assertEqual(caught.exception.code, "file-type")

    def test_a_relative_traversing_or_colon_bearing_path_is_refused(self):
        for place in ("relative/source", "/srv/../etc", "/srv/a:b",
                      "/srv/source/", "/srv//source"):
            with self.subTest(place=place):
                with self.assertRaises(ContractRefusal):
                    nominate_source(place)

    def test_a_source_replaced_after_the_proof_refuses_at_adoption(self):
        """A path re-pointed at another tree resolves to the same characters
        and a different inode, which is what the pinned identity is for."""
        roots, boundary = self.composed()
        replacement = os.path.join(self.root, "replacement")
        os.makedirs(replacement)
        os.rename(self.source, os.path.join(self.root, "moved-aside"))
        os.rename(replacement, self.source)
        with self.assertRaises(ContractRefusal) as caught:
            adopt_source_boundary(boundary, roots)
        self.assertEqual(caught.exception.code, "path")
        self.assertIn("another tree", caught.exception.message)

    def test_a_source_that_became_a_link_refuses_at_adoption(self):
        roots, boundary = self.composed()
        os.rename(self.source, os.path.join(self.root, "moved"))
        os.symlink(os.path.join(self.root, "moved"), self.source)
        with self.assertRaises(ContractRefusal):
            adopt_source_boundary(boundary, roots)

    def test_a_source_that_vanished_refuses_at_adoption(self):
        roots, boundary = self.composed()
        os.rename(self.source, os.path.join(self.root, "gone"))
        with self.assertRaises(ContractRefusal):
            adopt_source_boundary(boundary, roots)

    def test_a_source_inside_the_manager_s_own_roots_is_refused(self):
        """Two names for one directory with two writabilities."""
        roots = self.roots()
        capacity = self.capacity()
        for name in ("workspace", "inputs"):
            with self.subTest(root=name):
                inside = os.path.join(os.path.realpath(roots[name]), "nested")
                os.makedirs(inside, exist_ok=True)
                with self.assertRaises(ContractRefusal) as caught:
                    compose_source_boundary(nominate_source(inside), roots,
                                            capacity)
                self.assertEqual(caught.exception.category, "policy")

    def test_a_source_containing_the_manager_s_own_roots_is_refused(self):
        roots = self.roots()
        with self.assertRaises(ContractRefusal) as caught:
            compose_source_boundary(nominate_source(self.storage), roots,
                                    self.capacity())
        self.assertEqual(caught.exception.category, "policy")

    def test_roots_a_caller_composed_are_refused(self):
        """`AllocatedRoots` is what makes the workspace manager-created; a
        plain mapping would let a caller name any two directories."""
        roots = self.roots()
        with self.assertRaises(ContractRefusal) as caught:
            compose_source_boundary(nominate_source(self.source),
                                    dict(roots), self.capacity())
        self.assertEqual(caught.exception.category, "policy")

    def test_a_nomination_a_caller_minted_is_refused(self):
        roots = self.roots()
        with self.assertRaises(ContractRefusal):
            source_boundary.NominatedSource(self.source, 1, 1)
        with self.assertRaises(ContractRefusal) as caught:
            compose_source_boundary(self.source, roots, self.capacity())
        self.assertEqual(caught.exception.category, "policy")

    def test_a_boundary_a_caller_minted_is_refused(self):
        with self.assertRaises(ContractRefusal):
            source_boundary.SourceBoundary(None, "/w", "/m", None, 1, 1,
                                           2, 2)
        with self.assertRaises(ContractRefusal):
            source_boundary.WorkspaceCapacity(1 << 30)

    def test_a_composed_boundary_cannot_be_retargeted(self):
        _roots, boundary = self.composed()
        for name, value in (("source", None), ("workspace", "/elsewhere"),
                            ("mountpoint", "/elsewhere")):
            with self.subTest(member=name):
                with self.assertRaises(ContractRefusal):
                    setattr(boundary, name, value)

    def test_a_workspace_replaced_by_a_link_refuses_at_adoption(self):
        """A workspace that moved between composition and start is not the one
        this manager holds custody of."""
        roots, boundary = self.composed()
        elsewhere = os.path.join(self.root, "elsewhere")
        os.makedirs(elsewhere)
        os.rename(roots["workspace"], os.path.join(self.root, "moved-away"))
        os.symlink(elsewhere, roots["workspace"])
        with self.assertRaises(ContractRefusal) as caught:
            adopt_source_boundary(boundary, roots)
        self.assertEqual(caught.exception.code, "path")
        self.assertIn("custody", caught.exception.message)

    def test_a_workspace_that_vanished_refuses_at_adoption(self):
        roots, boundary = self.composed()
        os.rename(roots["workspace"], os.path.join(self.root, "gone-away"))
        with self.assertRaises(ContractRefusal) as caught:
            adopt_source_boundary(boundary, roots)
        self.assertEqual(caught.exception.code, "path")

    def test_a_mountpoint_replaced_by_a_link_refuses_at_adoption(self):
        roots, boundary = self.composed()
        elsewhere = os.path.join(self.root, "somewhere-else")
        os.makedirs(elsewhere)
        os.chmod(os.path.realpath(roots["inputs"]), 0o700)
        os.rmdir(boundary.mountpoint)
        os.symlink(elsewhere, boundary.mountpoint)
        with self.assertRaises(ContractRefusal) as caught:
            adopt_source_boundary(boundary, roots)
        self.assertEqual(caught.exception.code, "path")

    def test_a_link_at_the_mountpoint_name_is_never_established_over(self):
        roots = self.roots()
        inputs = os.path.realpath(roots["inputs"])
        os.symlink(self.source, os.path.join(inputs, SOURCE_NAME))
        with self.assertRaises(ContractRefusal) as caught:
            compose_source_boundary(nominate_source(self.source), roots,
                                    self.capacity())
        self.assertEqual(caught.exception.code, "path")


class ARestartAdoptsTheExactManagerOwnedWorkspace(BoundaryCase):
    """Reopening an attempt is not reusing an identity."""

    def test_a_second_incarnation_adopts_the_same_roots_and_mountpoint(self):
        first_roots, first = self.composed()
        # A FRESH INCARNATION: the store is reopened and the roots are ADOPTED
        # rather than allocated, which is what a restarted manager does.
        adopted_roots = workspaces.adopted_assignment_workspace(self.storage,
                                                               ATTEMPT,
                                                               control=self.store)
        second = compose_source_boundary(nominate_source(self.source),
                                         adopted_roots, self.capacity())
        self.assertEqual(second.workspace, first.workspace)
        self.assertEqual(second.mountpoint, first.mountpoint)
        self.assertEqual((second.device, second.inode),
                         (first.device, first.inode))
        again = adopt_source_boundary(second, adopted_roots)
        self.assertEqual(again.workspace, first.workspace)

    def test_a_source_replaced_while_the_manager_was_down_is_refused(self):
        """W71917 run7 review [P1], and it is the case the class was missing.

        The case above nominates the SAME unchanged directory in both
        incarnations, so it cannot see this: a second incarnation recomposes
        its boundary from configuration, and comparing that fresh reading with
        itself always agrees. What catches a replacement is the identity an
        EARLIER incarnation durably recorded.

        Here the nominated directory is genuinely replaced between the two
        incarnations -- unlinked and recreated at the same path, which is what
        a checkout being re-made looks like -- so every question about its
        spelling still passes and the object is different. Without the pinned
        pair this passes and a runtime starts over material nobody nominated.
        """
        _first_roots, first = self.composed()
        # BOTH PAIRS, SOURCE FIRST. W71917 third review [P1] made the pinned
        # evidence cover both roots; this case is still about the source half
        # and passes the workspace's real identity beside it so that the half
        # under test is the only thing that can refuse.
        pinned = ((first.device, first.inode),
                  (first.workspace_device, first.workspace_inode))
        replaced = self.source + "-replacement"
        os.rename(self.source, replaced)
        os.makedirs(self.source)
        with open(os.path.join(self.source, "somebody-elses.txt"), "w",
                  encoding="utf-8") as writing:
            writing.write("a different tree at the same path\n")
        adopted_roots = workspaces.adopted_assignment_workspace(self.storage,
                                                                ATTEMPT,
                                                                control=self.store)
        second = compose_source_boundary(nominate_source(self.source),
                                         adopted_roots, self.capacity())
        # THE RECOMPOSED BOUNDARY AGREES WITH ITSELF, which is the whole point:
        # the in-memory gate cannot tell that anything happened.
        self.assertNotEqual((second.device, second.inode), pinned[0])
        adopt_source_boundary(second, adopted_roots)
        # AND THE PINNED PAIR REFUSES IT.
        with self.assertRaises(ContractRefusal) as caught:
            adopt_source_boundary(second, adopted_roots, pinned=pinned)
        # THE SAME CATEGORY AND CODE THE NEIGHBOURING SOURCE-REPLACEMENT
        # REFUSAL CARRIES, because it is the same fact arriving by the other
        # route: the path names an object this manager did not prove.
        self.assertEqual((caught.exception.category, caught.exception.code),
                         ("integrity", "path"))
        self.assertIn("earlier incarnation", caught.exception.message)

    def test_a_real_directory_replacing_the_workspace_is_refused(self):
        """W71917 third review [P1]: the writable half had only a PATHNAME.

        The source carried a proved object and the workspace carried its
        spelling, so a real directory created at the workspace's path after
        composition passed every question adoption asked -- it resolves to the
        same characters, it is a directory of its own, and it is on real
        storage. The only existing replacement case substitutes a SYMLINK,
        which the spelling checks already catch; a real directory is the shape
        that distinguishes path identity from object identity.

        This is the half an assignment's answer is collected out of, so a
        runtime started over it would write into material this manager never
        took custody of.
        """
        roots, boundary = self.composed()
        held = os.path.realpath(roots["workspace"])
        os.rename(held, held + "-displaced")
        os.makedirs(held)
        self.assertNotEqual(os.lstat(held).st_ino, boundary.workspace_inode)
        with self.assertRaises(ContractRefusal) as caught:
            adopt_source_boundary(boundary, roots)
        self.assertEqual((caught.exception.category, caught.exception.code),
                         ("integrity", "path"))
        self.assertIn("names another directory", caught.exception.message)

    def test_a_workspace_replaced_while_the_manager_was_down_is_refused(self):
        """The restart half of the same question, and the one the in-memory
        gate cannot answer.

        A second incarnation recomposes its boundary from the roots it
        allocates, so it proves whatever directory is there and agrees with
        itself. What catches the replacement is the object an EARLIER
        incarnation durably recorded -- the same argument the source pair is
        under, now applied to the root the acceptance clause names beside it.
        """
        _roots, first = self.composed()
        pinned = ((first.device, first.inode),
                  (first.workspace_device, first.workspace_inode))
        held = os.path.realpath(first.workspace)
        os.rename(held, held + "-displaced")
        os.makedirs(held)
        adopted_roots = workspaces.adopted_assignment_workspace(self.storage,
                                                                ATTEMPT,
                                                                control=self.store)
        second = compose_source_boundary(nominate_source(self.source),
                                         adopted_roots, self.capacity())
        # THE RECOMPOSED BOUNDARY AGREES WITH ITSELF, which is the point.
        self.assertNotEqual(
            (second.workspace_device, second.workspace_inode), pinned[1])
        adopt_source_boundary(second, adopted_roots)
        # AND THE PINNED PAIR REFUSES IT.
        with self.assertRaises(ContractRefusal) as caught:
            adopt_source_boundary(second, adopted_roots, pinned=pinned)
        self.assertEqual((caught.exception.category, caught.exception.code),
                         ("integrity", "path"))
        self.assertIn("earlier incarnation", caught.exception.message)

    def test_a_workspace_replaced_after_adoption_never_reaches_the_argv(self):
        """The last manager-owned boundary, for the writable root.

        `boundary_mounts` re-proves the source object there because adoption
        is not the last moment anything can change. The workspace is bound by
        the same argv and is subject to the same interval, so it is proved in
        the same place.
        """
        roots, boundary = self.composed()
        adopted = adopt_source_boundary(boundary, roots)
        held = os.path.realpath(adopted.workspace)
        os.rename(held, held + "-displaced")
        os.makedirs(held)
        with self.assertRaises(ContractRefusal) as caught:
            boundary_mounts(adopted)
        self.assertEqual(caught.exception.category, "integrity")
        self.assertIn("re-pointed", caught.exception.message)

    def test_an_unchanged_source_still_adopts_against_its_pinned_identity(
            self):
        """The ordinary restart, which must not be made to refuse by the gate
        that catches the replacement."""
        _roots, first = self.composed()
        adopted_roots = workspaces.adopted_assignment_workspace(self.storage,
                                                                ATTEMPT,
                                                                control=self.store)
        second = compose_source_boundary(nominate_source(self.source),
                                         adopted_roots, self.capacity())
        again = adopt_source_boundary(
            second, adopted_roots,
            pinned=((first.device, first.inode),
                    (first.workspace_device, first.workspace_inode)))
        self.assertEqual((again.device, again.inode),
                         (first.device, first.inode))
        self.assertEqual((again.workspace_device, again.workspace_inode),
                         (first.workspace_device, first.workspace_inode))

    def test_a_same_incarnation_substitution_refuses_before_the_start(self):
        """The window between composition and start, in one process.

        The in-memory pair catches this one, and the case exists because the
        review named the window explicitly: everything between composition and
        the runtime start -- the input root, the retained manifest, the launch
        document, the credential delivery -- takes time a host is free to
        change things in.
        """
        roots, boundary = self.composed()
        replaced = self.source + "-substituted"
        os.rename(self.source, replaced)
        os.makedirs(self.source)
        with open(os.path.join(self.source, "substituted.txt"), "w",
                  encoding="utf-8") as writing:
            writing.write("swapped in after composition\n")
        with self.assertRaises(ContractRefusal) as caught:
            adopt_source_boundary(boundary, roots)
        self.assertIn("not the directory this manager proved",
                      caught.exception.message)

    def test_the_mountpoint_is_adopted_rather_than_created_twice(self):
        _roots, first = self.composed()
        marker = os.path.join(os.path.dirname(first.mountpoint), "marker")
        with open(marker, "w", encoding="utf-8") as writing:
            writing.write("still the same root\n")
        adopted_roots = workspaces.adopted_assignment_workspace(self.storage,
                                                               ATTEMPT,
                                                               control=self.store)
        second = compose_source_boundary(nominate_source(self.source),
                                         adopted_roots, self.capacity())
        self.assertEqual(second.mountpoint, first.mountpoint)
        self.assertTrue(os.path.exists(marker))

    def test_another_attempt_never_receives_this_attempt_s_workspace(self):
        _roots, mine = self.composed("attempt-mine")
        _other_roots, theirs = self.composed("attempt-theirs")
        self.assertNotEqual(mine.workspace, theirs.workspace)
        self.assertNotEqual(mine.mountpoint, theirs.mountpoint)

    def test_a_foreign_workspace_root_is_refused_rather_than_adopted(self):
        """A home whose entry is a link to another attempt's root is still
        contained by manager storage, and is still not this attempt's."""
        self.composed("attempt-first")
        home = os.path.join(self.storage, "attempt-second")
        os.makedirs(home)
        os.symlink(os.path.join(self.storage, "attempt-first", "workspace"),
                   os.path.join(home, "workspace"))
        with self.assertRaises(ContractRefusal) as caught:
            workspaces.adopted_assignment_workspace(self.storage,
                                                    "attempt-second",
                                                    control=self.store)
        # `policy/denied`, which is the pair this manager already answers a
        # foreign root with. The code is read off the behaviour rather than
        # asserted from this file's expectation of it: what matters here is
        # that adoption REFUSES, and which closed pair it uses is
        # `workspaces`' own long-standing decision.
        self.assertEqual((caught.exception.category, caught.exception.code),
                         ("policy", "denied"))


class CleanupNeverRemovesMaterialThisManagerDidNotCreate(BoundaryCase):
    """The hazard the mountpoint introduces, and the guard that closes it."""

    def test_a_foreign_mount_under_a_root_refuses_before_anything_is_removed(
            self):
        """A mountpoint is not a symbolic link, so `followlinks=False` does
        not stop a removal walk descending through one."""
        _roots, boundary = self.composed()
        inputs = os.path.dirname(boundary.mountpoint)
        os.chmod(inputs, 0o700)
        kept = os.path.join(boundary.mountpoint, "somebody-elses-file")
        with open(kept, "w", encoding="utf-8") as writing:
            writing.write("material this manager did not create\n")
        # THE DEVICE IS WHAT A MOUNT CHANGES, so a foreign mount is simulated
        # by making the mountpoint answer another one. Actually mounting would
        # need privilege this test does not have and should not want.
        # W270664 F2, review 2026-09-26T07:45:20Z: THE OBSERVATION MOVED, SO THE INJECTION
        # HAD TO. `discard_workspace` now walks RETAINED DIRECTORY HANDLES and compares
        # devices with `os.fstat` on the handle, so patching `os.lstat` by pathname no longer
        # reaches the comparison this case is about -- the refusal stopped arriving because
        # the injection stopped firing, not because the protection weakened. The same
        # foreign-device simulation is therefore applied at BOTH observations, and the case
        # now PROVES its injection fired instead of trusting that it did.
        target = os.lstat(boundary.mountpoint)
        fired = []
        real = os.lstat
        real_fstat = os.fstat

        def elsewhere(place, *rest, **named):
            held = real(place, *rest, **named)
            if str(place) == boundary.mountpoint:
                fired.append("lstat")
                return os.stat_result(
                    tuple(held)[:2] + (held.st_dev + 1,) + tuple(held)[3:])
            return held

        def elsewhere_by_handle(handle, *rest, **named):
            held = real_fstat(handle, *rest, **named)
            if (held.st_dev, held.st_ino) == (target.st_dev, target.st_ino):
                fired.append("fstat")
                return os.stat_result(
                    tuple(held)[:2] + (held.st_dev + 1,) + tuple(held)[3:])
            return held

        with mock.patch.object(os, "lstat", side_effect=elsewhere), \
                mock.patch.object(os, "fstat", side_effect=elsewhere_by_handle):
            with self.assertRaises(ContractRefusal) as caught:
                workspaces.discard_workspace(self.storage, ATTEMPT, control=self.store)
        self.assertTrue(fired, "the foreign-device simulation never reached the walk")
        self.assertEqual(caught.exception.category, "policy")
        self.assertTrue(os.path.exists(kept),
                        "the removal touched material behind the mountpoint")

    def test_a_same_filesystem_mount_is_refused_though_its_device_matches(
            self):
        """W71917 run7 review [P0]: the device number cannot see a bind mount.

        The case above simulates a mount by changing `st_dev`, which is what a
        CROSS-DEVICE mount changes. A bind mount from the same filesystem keeps
        the bound directory's device number, so the tree it exposes has exactly
        the device the removal walk is comparing against -- and the old check
        walked straight into it.

        Here the device is left alone and the KERNEL'S TABLE is what names the
        mountpoint, which is the fact the corrected boundary reads. This case
        fails against the device-only implementation: it would find nothing
        wrong and unlink the file below.
        """
        _roots, boundary = self.composed()
        inputs = os.path.dirname(boundary.mountpoint)
        os.chmod(inputs, 0o700)
        kept = os.path.join(boundary.mountpoint, "somebody-elses-file")
        with open(kept, "w", encoding="utf-8") as writing:
            writing.write("material this manager did not create\n")
        # THE DEVICE IS DELIBERATELY UNTOUCHED. Anything that made it differ
        # would be re-testing the case above.
        self.assertEqual(os.lstat(boundary.mountpoint).st_dev,
                         os.lstat(self.storage).st_dev)
        held = workspaces.mount_table

        def also_mounted(**named):
            return list(held(**named)) + [(boundary.mountpoint, "ext4")]

        with mock.patch.object(workspaces, "mount_table",
                               side_effect=also_mounted):
            with self.assertRaises(ContractRefusal) as caught:
                workspaces.discard_workspace(self.storage, ATTEMPT, control=self.store)
        self.assertEqual(caught.exception.category, "policy")
        self.assertIn("mount point", caught.exception.message)
        self.assertTrue(os.path.exists(kept),
                        "the removal walked into a same-filesystem mount")

    def test_a_mount_holding_a_nested_directory_loses_nothing(self):
        """W71917 second review [P0]: the refusal arrived after the deletion.

        The two cases above put their file DIRECTLY at the mount root, and
        that shape is the one a bottom-up walk happens to get right: `os.walk`
        yields the mount itself before that file is unlinked. A mount holding
        a SUBDIRECTORY is the shape it gets wrong -- the subdirectory is
        yielded first, its files go, and only then does the walk reach the
        mount root it was going to refuse.

        So the boundary is asked about the tree a real source actually has.
        Everything under the mount must survive, and the refusal must arrive
        with the whole of it still there rather than with the deepest of it
        already gone.
        """
        _roots, boundary = self.composed()
        os.chmod(os.path.dirname(boundary.mountpoint), 0o700)
        nested = os.path.join(boundary.mountpoint, "pkg", "deeper")
        os.makedirs(nested)
        kept = [os.path.join(boundary.mountpoint, "at-the-root"),
                os.path.join(boundary.mountpoint, "pkg", "one-level-down"),
                os.path.join(nested, "two-levels-down")]
        for place in kept:
            with open(place, "w", encoding="utf-8") as writing:
                writing.write("material this manager did not create\n")
        # THE DEVICE IS DELIBERATELY UNTOUCHED, as in the case above: this is
        # the same-filesystem bind the kernel's table is the only witness to.
        held = workspaces.mount_table

        def also_mounted(**named):
            return list(held(**named)) + [(boundary.mountpoint, "ext4")]

        with mock.patch.object(workspaces, "mount_table",
                               side_effect=also_mounted):
            with self.assertRaises(ContractRefusal) as caught:
                workspaces.discard_workspace(self.storage, ATTEMPT, control=self.store)
        self.assertEqual(caught.exception.category, "policy")
        for place in kept:
            self.assertTrue(os.path.exists(place),
                            f"the removal reached {place} behind the mount")
        self.assertTrue(os.path.isdir(nested))

    def test_nothing_is_removed_anywhere_when_a_mount_is_found(self):
        """The refusal precedes EVERY unlink, not merely the ones under the
        mount.

        A guard that refuses on reaching the mount still leaves whatever the
        walk had already passed through deleted, and a cleanup that half-ran
        is a cleanup an operator cannot reason about. The admitted directories
        are therefore collected before anything is removed, so a mount
        anywhere in the tree leaves the whole tree alone.
        """
        _roots, boundary = self.composed()
        roots = workspaces.assignment_workspace(self.group, self.storage,
                                                ATTEMPT)
        elsewhere = os.path.join(os.path.realpath(roots["workspace"]),
                                 "ours", "own")
        os.makedirs(elsewhere)
        mine = os.path.join(elsewhere, "this-manager-made-it")
        with open(mine, "w", encoding="utf-8") as writing:
            writing.write("the manager's own material\n")
        os.chmod(os.path.dirname(boundary.mountpoint), 0o700)
        held = workspaces.mount_table

        def also_mounted(**named):
            return list(held(**named)) + [(boundary.mountpoint, "ext4")]

        with mock.patch.object(workspaces, "mount_table",
                               side_effect=also_mounted):
            with self.assertRaises(ContractRefusal):
                workspaces.discard_workspace(self.storage, ATTEMPT, control=self.store)
        self.assertTrue(os.path.exists(mine),
                        "a refused cleanup removed material in another "
                        "subtree before it reached the mount")

    def test_an_unreadable_mount_table_refuses_before_anything_is_removed(
            self):
        """A build that cannot ask the kernel does not guess.

        An empty table read as "no mounts here" is exactly the reading that
        restores the defect, so the refusal is proved rather than assumed --
        and it is proved to happen BEFORE the walk removes anything.
        """
        _roots, boundary = self.composed()
        inside = os.path.join(boundary.mountpoint, "kept-by-the-refusal")
        os.chmod(os.path.dirname(boundary.mountpoint), 0o700)
        with open(inside, "w", encoding="utf-8") as writing:
            writing.write("still here\n")
        with mock.patch.object(workspaces, "MOUNTINFO",
                               "/proc/self/there-is-no-such-file"):
            with self.assertRaises(ContractRefusal) as caught:
                workspaces.discard_workspace(self.storage, ATTEMPT, control=self.store)
        self.assertEqual(caught.exception.category, "integrity")
        self.assertTrue(os.path.exists(inside),
                        "the removal ran before it could read the table")

    @unittest.skipUnless(_can_bind_mount(),
                         "this run cannot create a mount namespace, so the "
                         "REAL same-filesystem bind mount is not exercised "
                         "here; test_a_same_filesystem_mount_is_refused_"
                         "though_its_device_matches proves the same boundary "
                         "from the kernel's table without the capability")
    def test_a_real_same_filesystem_bind_mount_is_refused(self):
        """The same proof with an actual bind, where the capability exists.

        Everything the simulated case models is real here: the bind is
        established from the same filesystem, the device number is identical by
        construction, and the entry behind it must still be there afterwards.
        """
        _roots, boundary = self.composed()
        inputs = os.path.dirname(boundary.mountpoint)
        os.chmod(inputs, 0o700)
        foreign = os.path.join(self.root, "foreign")
        os.makedirs(foreign, exist_ok=True)
        kept = os.path.join(foreign, "somebody-elses-file")
        with open(kept, "w", encoding="utf-8") as writing:
            writing.write("material this manager did not create\n")
        _bind(foreign, boundary.mountpoint)
        self.addCleanup(_unbind, boundary.mountpoint)
        self.assertEqual(os.lstat(boundary.mountpoint).st_dev,
                         os.lstat(foreign).st_dev)
        with self.assertRaises(ContractRefusal) as caught:
            workspaces.discard_workspace(self.storage, ATTEMPT, control=self.store)
        self.assertEqual(caught.exception.category, "policy")
        self.assertTrue(os.path.exists(kept),
                        "the removal walked into a real bind mount")

    def test_an_ordinary_empty_mountpoint_is_removed_with_the_root(self):
        """The ordinary arc: the bind lives in the container's own namespace,
        so what cleanup finds on the host is an empty directory."""
        _roots, boundary = self.composed()
        self.assertTrue(workspaces.discard_workspace(self.storage, ATTEMPT, control=self.store))
        self.assertFalse(os.path.exists(boundary.mountpoint))
        # AND THE NOMINATED SOURCE IS UNTOUCHED, which is the whole point of
        # it never having been this manager's material.
        self.assertTrue(os.path.isdir(os.path.join(self.source, "pkg")))


def _runtime_pieces(tree):
    """Every identifier and every NON-DOCSTRING string literal in one module.

    `tests/authority/test_boundary._runtime_strings`' distinction, widened to
    identifiers: a docstring is documentation ABOUT a boundary and only the
    other kind can be a use of one.
    """
    import ast
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef)):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) \
                    and isinstance(first.value, ast.Constant) \
                    and isinstance(first.value.value, str):
                docstrings.add(id(first.value))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                and id(node) not in docstrings:
            yield node.value
        elif isinstance(node, ast.Name):
            yield node.id
        elif isinstance(node, ast.Attribute):
            yield node.attr
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                               ast.ClassDef)):
            yield node.name


def _walked(*args, **named):
    raise AssertionError(
        "the W71917 delivery enumerated a directory; the ordinary local path "
        "does not walk, copy, snapshot, enumerate or hash the nominated "
        "source")


def _measured(*args, **named):
    raise AssertionError(
        "the W71917 delivery measured a tree through the manager's own "
        "copier; the retired bootstrap is what did that")


def _labels():
    """The full runtime label set, borrowed from `test_oci`'s own fixture.

    A second hand-built label set here would be a second account of the
    contract's own vocabulary, and this file's subject is the mount rather
    than the labels.
    """
    from .test_oci import LABELS
    return dict(LABELS)


def _memory_backed_directory(case):
    """A directory that really is on a memory filesystem, or a skip.

    NOT A MOCK. The refusal under test is about what the kernel says a path is
    stored on, and a stubbed `filesystem_of` would prove this file's own
    stubbing. `/dev/shm` is a tmpfs on every host this runs on that has one;
    where there is none, there is nothing to prove and the case says so rather
    than passing.
    """
    for place in ("/dev/shm", tempfile.gettempdir()):
        try:
            if filesystem_of(place) in MEMORY_FILESYSTEMS:
                return place
        except ContractRefusal:
            continue
    raise unittest.SkipTest(
        "no memory-backed directory is available to prove the refusal "
        "against; this host has neither a tmpfs /dev/shm nor a tmpfs "
        "temporary directory")


def _python_sources(root):
    """(path relative to `root`, text) of every Python module under `root`'s `src/` and `tools/`, in a stable
    order: the one walk every source scan below reads."""
    for top in ("src", "tools"):
        for directory, subdirectories, names in os.walk(os.path.join(root, top)):
            subdirectories.sort()
            for name in sorted(names):
                if name.endswith(".py"):
                    place = os.path.join(directory, name)
                    with open(place, encoding="utf-8") as handle:
                        yield os.path.relpath(place, root), handle.read()


class HostGitIsTheOnlyGitSpawner(unittest.TestCase):
    """07C (owner rule 2026-12-18): `baton_v12.host_git` is the ONLY module
    that builds or spawns a Git command; every other module asks it for a
    `worktree`/`bare`/`owner`/`fresh`/`here` Command, which only `host_git.run`
    / `spawn` / `run_at` accept. This scan is the safety net behind that
    construction: in `src/` and `tools/` outside host_git, every Git spawn SITE
    is counted -- an argv list, tuple or call whose first operand is Git
    (`git`, `/usr/bin/git`, a name bound to it, or `env`/`/usr/bin/env` with any
    flags and assignments before it), `which("git")`, or a name bound to "git".

    REMAINING maps each not-yet-routed module to its EXACT site count: a module
    above its count fails, one below must lower its count, and an unlisted
    module with any site fails."""

    ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ALLOWED = {"src/baton_v12/host_git.py"}
    REMAINING = {
        # module: exact spawn-site count (07C round 3; the owner splits the rest)
        "src/baton_v12/integration/git_profile.py": 19,     # preparation stores, the dedicated target
        "src/baton_v12/job_manager/run_replacement.py": 2,  # review K: the nominated source
        "src/baton_v12/source_profiles/checkout.py": 3,     # plan vectors built before the clone exists
        "tools/bootstrap.py": 7,                            # review 10: mirror reads
        "tools/build_stamp.py": 3,                          # the developer checkout (owner)
        "tools/creation_ports.py": 2,                       # review K: the nominated source
        "tools/dogfood_operator.py": 8,                     # dogfood fixture repositories
        "tools/landlock_sweep.py": 4,                       # the developer checkout (owner)
        "tools/owner_phase_start.py": 1,                    # review C-d: the review clone
        "tools/pool_apply.py": 1,                           # review 10: the target head read
        "tools/private_verifier_source.py": 4,              # verifier base materialization
        "tools/release.py": 4,                              # the developer checkout, the release clone
        "tools/source_identity.py": 1,                      # the developer checkout (owner)
    }
    # Profile WORDS, not commands.
    WORDS = {"GIT_PROFILE"}

    @classmethod
    def spawns(cls, text, named=frozenset()):
        """The (line, why) of every Git spawn site the scan finds in `text`."""
        import ast

        def program(node, name):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                return node.value == name or node.value.endswith("/" + name)
            return name == "git" and (isinstance(node, ast.Name) and node.id in named
                                      or isinstance(node, ast.Attribute) and node.attr in named)

        def runs_git(operands):
            """`operands` (an argv's words, or a call's positional arguments)
            start Git directly or under `env` with flags/assignments first."""
            operands = list(operands)
            if not operands:
                return False
            if program(operands[0], "git"):
                return True
            if not program(operands[0], "env"):
                return False
            operand_of = False
            for one in operands[1:]:
                if operand_of:          # the operand of env's -u/-C/-S
                    operand_of = False
                    continue
                if program(one, "git"):
                    return True
                if isinstance(one, ast.Constant) and isinstance(one.value, str) \
                        and (one.value.startswith("-") or "=" in one.value):
                    operand_of = one.value in ("-u", "--unset", "-C", "--chdir", "-S", "--split-string")
                    continue
                if isinstance(one, (ast.Starred, ast.Name, ast.Attribute, ast.JoinedStr)):
                    continue
                return False
            return False

        tree = ast.parse(text)
        compared = {id(one) for node in ast.walk(tree) if isinstance(node, ast.Compare)
                    for one in node.comparators}
        found = []
        for node in ast.walk(tree):
            if isinstance(node, (ast.List, ast.Tuple)) and id(node) not in compared and runs_git(node.elts):
                found.append((node.lineno, "argv"))
            elif isinstance(node, ast.Call) and runs_git(node.args):
                found.append((node.lineno, "call"))
            elif isinstance(node, ast.Assign) and program(node.value, "git") and isinstance(node.value, ast.Constant) \
                    and not any(getattr(one, "id", None) in cls.WORDS for one in node.targets):
                found.append((node.lineno, "name"))
        return found

    def scan(self):
        import ast
        sources = dict(_python_sources(self.ROOT))
        named = set()
        for text in sources.values():
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) \
                        and isinstance(node.value.value, str) \
                        and (node.value.value == "git" or node.value.value.endswith("/git")):
                    named.update(one.id for one in node.targets if isinstance(one, ast.Name) and one.id not in self.WORDS)
        return {relative: hits for relative, text in sources.items()
                if relative not in self.ALLOWED and (hits := self.spawns(text, frozenset(named)))}

    def test_only_host_git_spawns_git(self):
        counted = {relative: len(hits) for relative, hits in self.scan().items()}
        unrouted = {relative: hits for relative, hits in self.scan().items() if relative not in self.REMAINING}
        self.assertEqual(unrouted, {}, "build every Git command with baton_v12.host_git (worktree/bare/owner/fresh/here)")
        changed = {relative: (allowed, counted.get(relative, 0)) for relative, allowed in self.REMAINING.items()
                   if counted.get(relative, 0) != allowed}
        self.assertEqual(changed, {}, "REMAINING is exact (allowed, found): a module above its count spawns Git "
                                      "outside host_git; one below must lower its count (or leave REMAINING at 0)")

    def test_the_scan_finds_every_spelling(self):
        for text in ('subprocess.run(["git", "-C", place, "status"])', 'runner(("git", "show"))',
                     'X = ["env", "GIT_DIR=/x", "git", "status"]', 'shutil.which("git")',
                     'TOOL = "g" "it"', 'run(["/usr/bin/git", "status"])',
                     'run(["/usr/bin/env", "git", "-C", inner, "rev-parse"])',
                     'run(["env", "-i", "-u", "GIT_DIR", "git", "status"])', 'run(["env", *flags, "git", "status"])',
                     '_ran("git", "--git-dir", store, "rev-parse")', 'os.execvp("git", ["git", "status"])',
                     'run(["/usr/bin/env", "PATH=/bin", "/usr/bin/git", "log"])'):
            self.assertTrue(self.spawns(text), text)
        self.assertTrue(self.spawns('run([bootstrap.REPOSITORY_COMMAND, "-C", t])', frozenset({"REPOSITORY_COMMAND"})))
        self.assertTrue(self.spawns('run([TOOL, "-C", where, "rev-parse"])', frozenset({"TOOL"})))
        self.assertEqual(len(self.spawns('a = ["git", "x"]\nb = ("git", "y")\n_ran("git", "z")')), 3)
        for text in ('profile in ("git", "git-line")', 'GIT_PROFILE = "git"', 'host_git.worktree(place, "status")',
                     'run(["env", "python3", "git"])', 'run(["python3", "-m", "pytest"])'):
            self.assertFalse(self.spawns(text), text)


class DurableIsTheOnlyFileReplacer(unittest.TestCase):
    """08E (07O D1; owner rule 2026-12-19: no duplicated code): `baton_v12.durable`
    is the ONE durable file replacement -- staged, written whole, synced,
    replaced, the directory synced. In `src/` and `tools/` outside it this counts
    every SITE of the intention, by the rules of 07O's `sites.py` D1:
    `os.replace`/`os.rename`; a one-operand `<x>.replace(..)`/`<x>.rename(..)`
    (`Path.replace`; `str.replace` takes two); a directory-fsync helper (a
    function named `*sync_dir*`/`*sync_directory*`/`*durable_directory*`, or one
    of at most 15 lines holding both an `O_DIRECTORY` and an `fsync(`); and an
    inline directory fsync (a larger function holding both).

    REMAINING maps each not-yet-routed module to its EXACT site count: a module
    above its count fails, one below must lower its count, and an unlisted
    module with any site fails. F1b and F1c (07O SITES.md) lower it.

    NOT COUNTED BY ANY RULE, AND DEFERRED TO F1b WITH THE IMAGE-SIDE SITES:
    `tools/environment.py` `_publish` writes its marker in place. It runs as the
    verifier image's `/opt/baton/environment.py` against a candidate's source, so
    it may use the facility only once F1b ships `durable.py` into that image."""

    ROOT = HostGitIsTheOnlyGitSpawner.ROOT
    ALLOWED = {"src/baton_v12/durable.py"}
    REMAINING = {
        # F1b, IMAGE-SIDE (owner, 08E r2): these travel ALONE into worker/verifier images (Dockerfile
        # COPY to /opt/baton), where `baton_v12` does not exist. They are routed once F1b ships
        # `durable.py` INTO those images; until then they cannot import it, and they must never load it
        # from a candidate's source (PYTHON-VERIFIER-PROFILE.md: the verifier prepares with image-owned
        # code only). They are not exempt: each is a counted F1b site.
        "src/baton_v12/attempt_log_format.py": 2,           # write_declaration, _write_carried
        "src/baton_v12/worker_response.py": 1,              # reserve_repair: exclusive create
        "src/baton_v12/provider_policy/home.py": 5,         # credential seed/state/mount/managed writers
        # Kept with a reason: DIRECTORY moves, not file replacements.
        "src/baton_v12/job_manager/publication_execution.py": 1,  # an interrupted staging tree set aside
        "src/baton_v12/worker_manager/context_delivery.py": 1,    # a staged generation tree published
        # Kept with a reason: the carried transcript's staging is synced as a FILE while its validating
        # sink runs, before the destination HOME is opened; `durable.move` publishes it. The rule counts
        # that function's file fsync beside its O_DIRECTORY opens.
        "src/baton_v12/worker_manager/provider_home.py": 1,
        # F1b (07O SITES.md): routed by the next slice.
        "tools/authoring_enforcement.py": 3,
        "tools/authoring_shutdown.py": 1,
        "tools/authority_conversion.py": 3,
        "tools/bootstrap.py": 2,
        "tools/creation_ports.py": 1,
        "tools/credential_broker.py": 3,
        "tools/dogfood_operator.py": 1,
        "tools/fresh_attempt_ports.py": 1,
        "tools/instance.py": 1,
        "tools/instance_maintenance.py": 3,
        "tools/integration_bundle.py": 3,
        "tools/integration_placement.py": 1,
        "tools/integration_worker.py": 2,
        "tools/job_finish.py": 1,
        "tools/job_manager.py": 1,
        "tools/job_store_conversion.py": 4,
        "tools/next_run.py": 1,
        "tools/next_run_managed.py": 2,
        "tools/parallel_test.py": 1,
        # F1c (07O SITES.md): routed by the slice after.
        "tools/pool_apply.py": 1,
        "tools/qualification_credentials.py": 1,
        "tools/release.py": 5,
        "tools/request_file.py": 1,
        "tools/runtime_upgrade.py": 3,
        "tools/stack.py": 1,
        "tools/stage_execution.py": 1,
        "tools/worker_image_install.py": 2,
        "tools/worker_image_upgrade.py": 1,
    }

    @staticmethod
    def sites(text):
        """The (line, class) of every durable-replacement site in `text`."""
        import ast
        import re
        tree = ast.parse(text)
        lines = text.splitlines()
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}

        def dotted(node):
            if isinstance(node, ast.Name):
                return node.id
            if isinstance(node, ast.Attribute):
                inner = dotted(node.value)
                return None if inner is None else inner + "." + node.attr
            return None

        def innermost(node):
            node = parents.get(node)
            while node is not None and not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                node = parents.get(node)
            return node

        found = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("replace", "rename"):
                if dotted(node.func) in ("os.replace", "os.rename"):
                    found.append((node.lineno, "os.replace/os.rename"))
                elif len(node.args) == 1 and not node.keywords and not isinstance(node.func.value, ast.Constant) \
                        and not isinstance(node.args[0], ast.Starred):
                    found.append((node.lineno, "Path.replace/rename"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                source = "\n".join(lines[node.lineno - 1:node.end_lineno])
                directory = [one for one in ast.walk(node) if isinstance(one, ast.Attribute) and one.attr == "O_DIRECTORY"
                             and innermost(one) is node]
                small = node.end_lineno - node.lineno + 1 <= 15
                named = re.search(r"(fsync|sync)_?(directory|dir|parent)|durable_directory", node.name) is not None
                if named or (directory and "fsync(" in source and small):
                    found.append((node.lineno, "directory fsync helper def"))
                elif directory and "fsync(" in source:
                    found.append((directory[0].lineno, "directory fsync inline"))
        return found

    def scan(self):
        found = {}
        for top in ("src", "tools"):
            for directory, _subdirectories, names in os.walk(os.path.join(self.ROOT, top)):
                for name in names:
                    if name.endswith(".py"):
                        place = os.path.join(directory, name)
                        relative = os.path.relpath(place, self.ROOT)
                        with open(place, encoding="utf-8") as handle:
                            hits = self.sites(handle.read())
                        if relative not in self.ALLOWED and hits:
                            found[relative] = hits
        return found

    def test_only_durable_replaces_files(self):
        found = self.scan()
        unrouted = {relative: hits for relative, hits in found.items() if relative not in self.REMAINING}
        self.assertEqual(unrouted, {}, "replace a file with baton_v12.durable (replace/create/move/sync_directory/"
                                       "make_directory)")
        changed = {relative: (allowed, len(found.get(relative, ()))) for relative, allowed in self.REMAINING.items()
                   if len(found.get(relative, ())) != allowed}
        self.assertEqual(changed, {}, "REMAINING is exact (allowed, found): a module above its count replaces files "
                                      "outside baton_v12.durable; one below must lower its count")

    def test_the_scan_finds_every_spelling(self):
        for text in ("os.replace(a, b)", "os.rename(a, b, src_dir_fd=d, dst_dir_fd=d)", "Path(a).replace(b)",
                     "staged.rename(place)",
                     "def _sync_dir(p):\n    pass",
                     "def f(p):\n    h = os.open(p, os.O_RDONLY | os.O_DIRECTORY)\n    os.fsync(h)"):
            self.assertTrue(self.sites(text), text)
        for text in ("text.replace('a', 'b')", "field.replace(*pair)", "'x'.replace(y)",
                     "durable.replace(place, b'x', mode=0o600)",
                     "def f(p):\n    h = os.open(p, os.O_RDONLY | os.O_DIRECTORY)\n    os.close(h)"):
            self.assertFalse(self.sites(text), text)


class OneStatusReader(unittest.TestCase):
    """07F (owner ruling R1/R3, 2026-12-19): `tools.job_status.read` is THE status read. `status` and
    `status --json`, the publisher behind the TUI and the viewer, `job status J` and the report `job cancel`
    prints all read through it; no other module calls `read_status` or composes the status projection over
    stores and an observation itself. In `src/` and `tools/` this counts every such SITE: an import of
    `read_status`/`_read_status` or of the projection's `status` from `baton_v12.job_manager` (or its
    `reading`/`projection` modules), an attribute call `<x>.read_status(...)` / `reading.status(...)` /
    `projection.status(...)`, and a constructed `_Observing(...)`.

    OWNERS may hold sites: job_status (the read), `reading` (its composition) and the package's re-export.
    DECIDERS hold exactly the sites listed, each with why: they decide inside an act over stores they
    already hold and print no Run word."""

    ROOT = HostGitIsTheOnlyGitSpawner.ROOT
    OWNERS = {"tools/job_status.py", "src/baton_v12/job_manager/reading.py", "src/baton_v12/job_manager/__init__.py"}
    DECIDERS = {
        "tools/replace_run.py": 1,         # live_reason: is this Run still live, inside `job replace-run`
        "tools/authoring_baseline.py": 1,  # _attempts_of: the attempts a supervisor act fences, under its own read
        "src/baton_v12/job_manager/job_archive.py": 1,     # job_document: the Runs an archive act checks, in its transaction
        "src/baton_v12/job_manager/admission_drain.py": 1,  # report: `drain-status`'s admission report, unless handed the read's Jobs
    }
    # What a status composition calls, by the fully qualified name Python binds it to.
    TARGETS = {"baton_v12.job_manager.read_status", "baton_v12.job_manager._read_status", "baton_v12.job_manager.status",
               "baton_v12.job_manager.reading.read_status", "baton_v12.job_manager.reading._read_status",
               "baton_v12.job_manager.reading.status", "baton_v12.job_manager.projection.status"}

    @staticmethod
    def module_of(relative):
        """`(module, is a package)`: the dotted module a file under `src/` or `tools/` is imported as."""
        parts = relative[:-len(".py")].split(os.sep)
        parts = parts[1:] if parts[0] == "src" else parts
        return ".".join(parts[:-1] if parts[-1] == "__init__" else parts), parts[-1] == "__init__"

    @classmethod
    def sites(cls, text, module="tools.example", package=False):
        """Each status-composition site in `text`, the source of `module`. 07F round 5 (R3): imports resolve as
        Python resolves them -- absolute, package-relative (`from ..job_manager import read_status`) and aliased
        (`import baton_v12.job_manager.reading as r`, `from .. import job_manager as jm`) -- so an import of a
        target, or a call through an attribute chain that resolves to one, is a site whatever its spelling."""
        import ast
        here = module.split(".") if package else module.split(".")[:-1]
        found = []

        def absolute(node):
            if not node.level:
                return node.module or ""
            base = here[:len(here) - (node.level - 1)] if node.level - 1 <= len(here) else []
            return ".".join(base + ([node.module] if node.module else []))

        def own(scope):
            """The nodes of `scope`'s own body (the shared `source_scopes` walk), and the parts of each nested scope
            Python evaluates here: its decorators, defaults and bases."""
            nodes = list(source_scopes.scope_nodes(scope))
            for nested in [node for node in nodes if isinstance(node, source_scopes.SCOPES)]:
                body = nested.body if isinstance(nested.body, list) else [nested.body]
                nodes.extend(piece for child in ast.iter_child_nodes(nested) if all(child is not one for one in body) for piece in ast.walk(child))
            return nodes

        def scan(scope, outer):
            # 07Q: ONE BINDING PER SCOPE, as Python binds an import: a function's `import x as api` names `api` in
            # that function (and the scopes nested in it) only, so two functions importing different modules
            # `as api` never hide each other's calls. A class body's names are not seen by its methods.
            bound, nodes = {}, own(scope)
            chain = [bound] + outer
            inner = outer if isinstance(scope, ast.ClassDef) else chain

            def lookup(name):
                return next((one[name] for one in chain if name in one), None)

            def resolved(expression):
                if isinstance(expression, ast.Name):
                    return lookup(expression.id) or expression.id
                if isinstance(expression, ast.Attribute):
                    owner = resolved(expression.value)
                    return owner and owner + "." + expression.attr
                return None
            for node in nodes:
                if isinstance(node, ast.Import):
                    for one in node.names:
                        bound[one.asname or one.name.split(".")[0]] = one.name if one.asname else one.name.split(".")[0]
                elif isinstance(node, ast.ImportFrom):
                    source = absolute(node)
                    for one in node.names:
                        bound[one.asname or one.name] = source + "." + one.name
                        if source + "." + one.name in cls.TARGETS:
                            found.append((node.lineno, "import " + source + "." + one.name))
            for node in nodes:
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    target = resolved(node.func)
                    # A name bound nowhere in this text (a fragment) is read as the module it spells.
                    loose = (node.func.attr == "status" and isinstance(node.func.value, ast.Name)
                             and lookup(node.func.value.id) is None and node.func.value.id in ("reading", "projection", "job_manager"))
                    if target in cls.TARGETS or loose or node.func.attr in ("read_status", "_read_status"):
                        found.append((node.lineno, "call " + (target or "?." + node.func.attr)))
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_Observing":
                    found.append((node.lineno, "_Observing"))
                if isinstance(node, source_scopes.SCOPES):
                    scan(node, inner)
        scan(ast.parse(text), [])
        return found

    def scan(self):
        found = {}
        for relative, text in _python_sources(self.ROOT):
            hits = self.sites(text, *self.module_of(relative))
            if hits and relative not in self.OWNERS:
                found[relative] = hits
        return found

    def test_only_job_status_reads_status(self):
        found = self.scan()
        composing = {relative: hits for relative, hits in found.items() if relative not in self.DECIDERS}
        self.assertEqual(composing, {}, "read status through tools.job_status.read(settings, job_ids=...), never read_status "
                                        "or the projection over stores of your own")
        changed = {relative: (allowed, len(found.get(relative, ()))) for relative, allowed in self.DECIDERS.items()
                   if len(found.get(relative, ())) != allowed}
        self.assertEqual(changed, {}, "DECIDERS is exact (allowed, found)")

    def test_the_scan_finds_every_spelling(self):
        tool, manager = ("tools.example", False), ("baton_v12.worker_manager.example", False)
        for text, where in (("from baton_v12.job_manager import read_status", tool), ("from baton_v12.job_manager.reading import read_status", tool),
                            ("from baton_v12.job_manager import Unobserved, status", tool), ("document = projection.status(jobs, ops, observed_at=now)", ("baton_v12.job_manager.example", False)),
                            ("operations = _Observing(control, observed)", tool), ("job_manager.read_status(store)", tool),
                            # resolved as Python resolves them: package-relative and aliased (r4 review R3)
                            ("from ..job_manager import read_status\nread_status(store)", manager),
                            ("from ..job_manager import read_status as fetch\nfetch(store)", manager),
                            ("from .. import job_manager as jm\njm.status(jobs, ops, observed_at=now)", manager),
                            ("from ..job_manager import reading as r\nr.status(jobs, ops, observed_at=now)", manager),
                            ("import baton_v12.job_manager.reading as r\nr.status(jobs, ops, observed_at=now)", tool),
                            ("import baton_v12.job_manager\nbaton_v12.job_manager.status(jobs, ops, observed_at=now)", tool),
                            ("from .reading import _read_status", ("baton_v12.job_manager.example", False)),
                            ("from . import status", ("baton_v12.job_manager", True))):
            with self.subTest(text=text):
                self.assertTrue(self.sites(text, *where), text)
        for text, where in (("from baton_v12.job_manager import cancellation", tool), ("worker_visibility.rows_of(x)", tool),
                            ("job_status.read(settings, job_ids=[run])", tool), ("request_acceptance.status(store, request)", tool),
                            ("from . import status", tool), ("from .. import status\nstatus.rows(x)", manager),
                            ("from ..worker_manager import status as s\ns.status(x)", manager)):
            with self.subTest(text=text):
                self.assertFalse(self.sites(text, *where), text)

    def test_the_scan_binds_an_import_in_its_own_scope(self):
        """07Q: as Python binds names -- per function, and a class body's names unseen by its methods -- with the
        real modules: `projection.status` composes status, `request_acceptance.status` does not."""
        job_manager = ("baton_v12.job_manager.example", False)
        siblings = ("def a():\n    from . import projection as api\n    return api.status(jobs, ops, observed_at=now)\n"
                    "def b():\n    from . import request_acceptance as api\n    return api.status(jobs, request)\n")
        self.assertEqual(self.sites(siblings, *job_manager), [(3, "call baton_v12.job_manager.projection.status")])
        in_class = ("from . import projection as api\nclass C:\n    from . import request_acceptance as api\n"
                    "    def m(self):\n        return api.status(jobs, ops, observed_at=now)\n")
        self.assertEqual(self.sites(in_class, *job_manager), [(5, "call baton_v12.job_manager.projection.status")])
        nested = ("def a():\n    from . import projection as api\n    async def b():\n        return api.status(jobs, ops, observed_at=now)\n"
                  "    return b\ndef c():\n    return api.status(jobs, request)\n")
        self.assertEqual(self.sites(nested, *job_manager), [(4, "call baton_v12.job_manager.projection.status")])

    def test_the_scan_resolves_a_real_package_relative_reader(self):
        """The r4 review's repro, as a file of the real tree would hold it."""
        relative = os.path.join("src", "baton_v12", "worker_manager", "example.py")
        self.assertEqual(self.module_of(relative), ("baton_v12.worker_manager.example", False))
        self.assertEqual(self.sites("from ..job_manager import read_status\nread_status(store)", *self.module_of(relative)),
                         [(1, "import baton_v12.job_manager.read_status")])


class ExitsAreBuiltByTheOneFacility(unittest.TestCase):
    """08I (07O F5, owner rule 2026-12-19: no duplicated code): `baton_v12.exits`
    is the ONLY place an exit is built or attached. Every other module calls
    `exits.exit` for one exit and `exits.attach` / `exits.refusal` to give a
    holder its exits. In `src/` and `tools/` outside that module, every SITE is
    counted: a dict literal or `dict(...)` call with both `label` and `command`
    keys, an own constructor (`def _exit` / `def exit_of`), and any assignment
    to `<x>.exits` (a tuple target too).

    REMAINING maps each not-yet-routed module to its EXACT site count: a module
    above its count fails, one below must lower its count, and an unlisted
    module with any site fails."""

    ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ALLOWED = {"src/baton_v12/exits.py"}
    REMAINING = {
        # module: exact site count (08I = F5a; F5b and the modules other Jobs held then route the rest)
        # R144 (084 on 12.14.3): three modules 084 held (projection, creation_ports, job_command) and
        # 084's own template_command and pool_apply `set_tier` site are routed.
        "src/baton_v12/job_manager/cost_tier.py": 3,         # F5a (SITES.md): 12.14.3's `nomination_exits`, whose
                                                             # commands are `worker_lock.leave`'s shell lines, not argv
        "src/baton_v12/job_manager/account_pause.py": 4,     # held by 08Q
        "src/baton_v12/job_manager/cancellation.py": 2,      # held by 08Q: `_exit` drops str() and fill
        "tools/job_observation.py": 1,                       # F5b: readers copying an exit for display (R144: shown_exits only)
        "tools/manual_job.py": 1,                            # F5b
        "tools/pool.py": 3,                                  # F5b
        "tools/pool_apply.py": 8,                            # F5b
        "tools/single_worker.py": 3,                         # F5b
        "tools/stack_command.py": 5,                         # F5b
        "tools/stage_execution.py": 1,                       # F5b
    }

    @staticmethod
    def sites(text):
        import ast
        found = []
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in ("_exit", "exit_of"):
                found.append((node.lineno, "constructor"))
            elif isinstance(node, ast.Dict) and {"label", "command"} <= {getattr(key, "value", None) for key in node.keys}:
                found.append((node.lineno, "dict"))
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "dict" \
                    and {"label", "command"} <= {one.arg for one in node.keywords}:
                found.append((node.lineno, "dict"))
            elif isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                if any(isinstance(one, ast.Attribute) and one.attr == "exits"
                       for target in targets for one in (target.elts if isinstance(target, ast.Tuple) else [target])):
                    found.append((node.lineno, "attach"))
        return found

    def scan(self):
        return {relative: hits for relative, text in _python_sources(self.ROOT)
                if relative not in self.ALLOWED and (hits := self.sites(text))}

    def test_only_the_facility_builds_or_attaches_exits(self):
        found = self.scan()
        unrouted = {relative: hits for relative, hits in found.items() if relative not in self.REMAINING}
        self.assertEqual(unrouted, {}, "build every exit with baton_v12.exits.exit and give it to its holder with "
                                       "exits.attach (or exits.refusal)")
        changed = {relative: (allowed, len(found.get(relative, ()))) for relative, allowed in self.REMAINING.items()
                   if len(found.get(relative, ())) != allowed}
        self.assertEqual(changed, {}, "REMAINING is exact (allowed, found): a module above its count builds or "
                                      "attaches exits by hand; one below must lower its count (or leave REMAINING)")

    def test_the_scan_finds_every_spelling(self):
        for text in ('x = {"label": "a", "command": ["b"], "text": "c"}', 'x = dict(label="a", command=None, text="c")',
                     'refusal.exits = []', 'self.why, self.exits = why, list(exits)', 'said.exits += more',
                     'def _exit(label, command, text):\n    pass', 'def exit_of(label, text, argv=None):\n    pass'):
            self.assertEqual(len(self.sites(text)), 1, text)
        for text in ('x = {"label": "a", "text": "c"}', 'attach(refusal, [])', 'exits = []', 'x = one["exits"]'):
            self.assertEqual(self.sites(text), [], text)

    def test_every_instance_name_template_reaches_the_shared_readers(self):
        """instance_name's refusals carry plain argv exits (their Blanks as `fill`), which the manager's reader keeps
        whole and `command_errors.exit_lines` prints as templates; their own lines keep each Blank's position."""
        import re
        import shlex
        from baton_v12.job_manager import manager
        from tools import command_errors, instance_name
        with tempfile.TemporaryDirectory() as made:
            root = os.path.join(made, "team instances")
            os.mkdir(root)
            environ = {instance_name.INSTANCES_ENV: root}
            refusals = [instance_name.promote(environ, "/j f/justfile")]
            for chosen, environ_of in (("Bad", environ), ("absent", environ), ("p", {instance_name.INSTANCES_ENV: "relative"})):
                for verb in instance_name.VERBS:
                    with self.assertRaises(instance_name.Refusal) as refused:
                        instance_name.select(chosen, verb, environ_of)
                    refusals.append(refused.exception)
        seen, blank = 0, re.compile(r"<[^<>\s][^<>]*>")
        for refusal in refusals:
            self.assertTrue(refusal.exits)
            self.assertEqual(manager._shaped(refusal.exits), refusal.exits)
            printed = command_errors.exit_lines(refusal)
            for one, (text, line) in zip(refusal.exits, refusal.printed()):
                seen += 1
                self.assertEqual(text, one["text"])
                self.assertTrue(all(type(word) is str for word in one["command"] + one.get("fill", [])), one)
                self.assertTrue(any(shlex.join(one["command"]) in said for said in printed), (one, printed))
                # filled in the same way, the printed line splits back into exactly the carried argv
                self.assertEqual(shlex.split(blank.sub("X", line)), [blank.sub("X", word) for word in one["command"]], line)
        self.assertGreater(seen, 20)
        self.assertEqual(refusals[0].exits[-1]["command"][-1], root + "/" + instance_name.PROJECT)

    def test_the_facility_copies_in_the_one_shape(self):
        from baton_v12 import exits
        from baton_v12.contracts import ContractRefusal
        one = exits.exit("fix", ["baton-v12-stack", 7], "fix it", ["<why>"])
        self.assertEqual(one, {"label": "fix", "command": ["baton-v12-stack", "7"], "text": "fix it", "fill": ["<why>"]})
        self.assertEqual(exits.exit("none", None, "nothing"), {"label": "none", "command": None, "text": "nothing"})
        held = [one]
        refusal = exits.refusal("refused", "precondition", "said", held)
        self.assertIsInstance(refusal, ContractRefusal)
        self.assertEqual(exits.exits_of(refusal), held)
        self.assertIsNot(refusal.exits[0], one)
        self.assertIsNot(exits.exits_of(refusal)[0], refusal.exits[0])
        self.assertEqual(exits.exits_of(ValueError("no exits")), [])
        self.assertEqual(ContractRefusal("refused", "precondition", "said", exits=held).exits, held)


class NoHandBuiltCommandText(unittest.TestCase):
    """07Z (owner, release 14.2): a command an operator is told to run is an argv rendered by THE ONE renderer --
    `baton_v12.command_line` (`text`, `own`), through `tools.command_errors` (`command_text`, `named`, `shown`,
    `installed_argv`) and `tools.pool.template` -- never text assembled by hand, and no release operator is ever
    handed a `just` line: `instance.lifecycle_argv` decides a lifecycle command by channel, and only named dev-only
    recipes print one.

    In `src/` and `tools/` this finds, by AST and per enclosing function: a non-docstring string holding a `just`
    command -- `just --justfile` or `just` before a recipe of a v12 or root justfile -- (JUST); a call of
    `instance_name.command`/`recipe_argv` (RECIPE); any use of the pre-quoted `installed_line` (RAW); an instance's
    own command path joined to words by `+` (CONCAT, `x["command"] + " verb ..."`); a string spelling an installed
    command with words (LITERAL) unless it is a parser's own name (a `prog=` argument, a `prog` parameter's default
    or `PROG = ...`); and a string ending in a `--flag ` that `+` or an f-string completes with a value (FLAG).

    JUST/RECIPE/RAW sites are allowed per function, each with why. CONCAT has none. LITERAL and FLAG sites that
    predate this rule (owner ruling 2026-12-20: their migration is Job 082) are PINNED one by one by file,
    enclosing function and the sha256 of the whole command expression holding the string (the outermost `+` chain
    or f-string, its literal suffixes too; review r2): a new one fails, a changed one fails (the old pin goes
    stale and the new string is unpinned), and a removed one must be dropped from PINNED (a stale pin fails)."""

    ROOT = HostGitIsTheOnlyGitSpawner.ROOT
    JUST = {
        ("src/baton_v12/authority/store.py", ""): "SOURCE_DEPLOY: the dev-only `deploy` recipe, printed only on a source "
                                                  "run ('from a Baton source checkout'); this package knows no checkout",
        ("tools/bootstrap.py", ""): "DEPLOYED_JUSTFILE: the text of a dev instance's own justfile",
        ("tools/instance_name.py", "promote"): "the retired dev recipe `just promote`, refused by name",
        ("tools/instance_name.py", "main"): "help of the dev `bootstrap` recipe's helper",
    }
    RECIPE = {
        ("tools/instance.py", "lifecycle_argv"): "THE channel decision: a dev instance keeps its own justfile",
        ("tools/stack.py", "_lifecycle"): "a source run with no installed instance: the checkout's dev recipe",
        ("tools/bootstrap.py", "_unusable_runtime"): "`build`, dev-only: printed only when not frozen",
        ("tools/bootstrap.py", "prepare"): "a checkout deployment (no selector): the checkout's dev `start`",
        ("tools/environment.py", "_just"): "`setup` and the environment recipes, dev-only",
        ("tools/release.py", "_just"): "`build`/`release`/`deploy`, the dev-only release recipes",
    }
    RAW = {
        ("tools/job_status.py", "installed_for"): "the `installed` renderer handed to src owners (pre-quoted words)",
        ("tools/owner_settlement.py", "_installed"): "the `installed` renderer handed to src owners (pre-quoted words)",
    }
    # PINNED: `PINNED_COMMAND_TEXT` below this class -- (kind, file, enclosing function, sha256[:16] of the string),
    # the pre-existing hand-built forms, Job 082's list.

    @classmethod
    def recipes(cls):
        """Every recipe name of the root and v12 justfiles."""
        import re
        found = set()
        for place in ("../../justfile", "../justfile", "justfile"):
            path = os.path.join(cls.ROOT, place)
            if os.path.isfile(path):
                with open(path, encoding="utf-8") as handle:
                    found |= set(re.findall(r"(?m)^@?([a-z][a-z0-9-]*)\b[^:\n]*:(?!=)", handle.read()))
        return found

    @staticmethod
    def sites(text, recipes=("start", "stop", "status", "build", "deploy", "setup")):
        """Every (kind, enclosing function, line, sha256[:16] of the whole command expression or '') in `text`."""
        import ast
        import hashlib
        import re
        just = re.compile(r"\bjust\s+(?:--justfile\b|(?:" + "|".join(sorted(map(re.escape, recipes))) + r")\b)")
        installed = re.compile(r"baton-v12-stack\s+[a-z]")
        flag = re.compile(r"(?:^|[\s`(])--[a-z][\w-]*[ =]$")
        tree = ast.parse(text)
        docstrings = {id(node.body[0].value) for node in ast.walk(tree)
                      if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                      and node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)}
        parsers = set()
        for node in ast.walk(tree):
            held = []
            if isinstance(node, ast.Call):
                held = [one.value for one in node.keywords if one.arg == "prog"]
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                named = node.args.args[len(node.args.args) - len(node.args.defaults):] + node.args.kwonlyargs
                given = node.args.defaults + node.args.kw_defaults
                held = [value for arg, value in zip(named, given) if arg.arg == "prog" and value is not None]
            elif isinstance(node, ast.Assign) and any(isinstance(one, ast.Name) and one.id == "PROG" for one in node.targets):
                held = [node.value]
            parsers |= {id(one) for value in held for one in ast.walk(value)}
        digest = lambda value: hashlib.sha256(value.encode()).hexdigest()[:16]  # noqa: E731
        found = []

        def tail(expression):
            while isinstance(expression, ast.BinOp) and isinstance(expression.op, ast.Add):
                expression = expression.right
            return expression

        def visit(node, where, outer=None):
            for child in ast.iter_child_nodes(node):
                inside = where
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    inside = (where + "." if where else "") + child.name
                # (review r2, C-e) a pin covers the WHOLE command expression -- the outermost `+` chain or f-string
                # holding the string, its literal suffixes too -- so no part of it changes unnoticed.
                joined = isinstance(child, ast.JoinedStr) or (isinstance(child, ast.BinOp) and isinstance(child.op, ast.Add))
                within = (outer or child) if joined else outer if isinstance(child, (ast.Constant, ast.FormattedValue)) else None
                whole = lambda: digest(ast.unparse(within or child))  # noqa: E731
                if isinstance(child, ast.Constant) and type(child.value) is str and id(child) not in docstrings:
                    if just.search(child.value):
                        found.append(("JUST", where, child.lineno, ""))
                    if installed.search(child.value) and id(child) not in parsers:
                        found.append(("LITERAL", where, child.lineno, whole()))
                if isinstance(child, (ast.Attribute, ast.Name)) and getattr(child, "attr", getattr(child, "id", None)) == "installed_line":
                    found.append(("RAW", where, child.lineno, ""))
                if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute) \
                        and child.func.attr in ("command", "recipe_argv") \
                        and isinstance(child.func.value, ast.Name) and child.func.value.id == "instance_name":
                    found.append(("RECIPE", where, child.lineno, ""))
                if isinstance(child, ast.BinOp) and isinstance(child.op, ast.Add):
                    if isinstance(child.left, ast.Subscript) and isinstance(child.left.slice, ast.Constant) \
                            and child.left.slice.value == "command":
                        found.append(("CONCAT", where, child.lineno, ""))
                    left = tail(child.left)
                    if isinstance(left, ast.Constant) and type(left.value) is str and flag.search(left.value) \
                            and not isinstance(child.right, ast.Constant):
                        found.append(("FLAG", where, child.lineno, whole()))
                if isinstance(child, ast.JoinedStr):
                    for before, after in zip(child.values, child.values[1:]):
                        if isinstance(before, ast.Constant) and flag.search(before.value) and isinstance(after, ast.FormattedValue):
                            found.append(("FLAG", where, child.lineno, whole()))
                visit(child, inside, within)
        visit(tree, "")
        return found

    def scan(self):
        found, recipes = [], self.recipes()
        for relative, text in _python_sources(self.ROOT):
            found += [(kind, relative, where, line, held) for kind, where, line, held in self.sites(text, recipes)]
        return found

    def test_every_printed_command_is_rendered_from_an_argv(self):
        from collections import Counter
        found = self.scan()
        allowed = {"JUST": self.JUST, "RECIPE": self.RECIPE, "RAW": self.RAW, "CONCAT": {}}
        hand = [one for one in found if one[0] in allowed and (one[1], one[2]) not in allowed[one[0]]]
        self.assertEqual(hand, [], "render the argv: command_errors.command_text/shown(words) (installed command), "
                                   "baton_v12.command_line.text/own (src, an instance's own command), "
                                   "instance.lifecycle_argv (start/stop/status), exits carried as data")
        for table in (self.JUST, self.RECIPE, self.RAW):
            for key in table:
                with self.subTest(stale=key):
                    self.assertTrue(any((one[1], one[2]) == key for one in found), "an allowed site no longer exists")
        held = Counter((kind, relative, where, digest) for kind, relative, where, _line, digest in found
                       if kind in ("LITERAL", "FLAG"))
        pinned = Counter(PINNED_COMMAND_TEXT)
        lines = {(kind, relative, where, digest): line for kind, relative, where, line, digest in found}
        self.assertEqual(sorted((key, lines[key]) for key in held - pinned), [],
                         "a new hand-built command: build it from an argv (command_errors.shown / command_line.text)")
        self.assertEqual(sorted(pinned - held), [], "a stale pin: its string changed or is gone; drop it from PINNED")

    def test_the_scan_finds_every_kind(self):
        for text, kind in (('x = "run `just --justfile /j status`"', "JUST"), ('x = "just stop"', "JUST"),
                           ('x = "run just --justfile /j status"', "JUST"), ('x = "then run just start here"', "JUST"),
                           ('x = "restart (`just stop`, then `just start`)"', "JUST"),
                           ("instance_name.command(['build'])", "RECIPE"),
                           ("command_errors.installed_line(['status'])", "RAW"), ("f = installed or installed_line", "RAW"),
                           ('x = places["command"] + " pool refresh --instance " + y', "CONCAT"),
                           ('x = "fix: baton-v12-stack job cancel J --run R"', "LITERAL"),
                           ('print("baton-v12-stack status")', "LITERAL"), ('NAME = "baton-v12-stack pool"', "LITERAL"),
                           ("x = 'pool install-images --request-id ' + request + ' --state ' + state", "FLAG"),
                           ('x = f"job cancel {job} --run {run}"', "FLAG")):
            with self.subTest(text=text):
                self.assertIn(kind, [one[0] for one in self.sites(text)])
        for text in ('"""Run `just start` (a docstring)."""', 'x = "it should just work"', 'x = "just a moment"',
                     'parser = argparse.ArgumentParser(prog="baton-v12-stack pool")', 'PROG = "baton-v12-stack account"',
                     'def main(argv, prog="baton-v12-stack attempt logs"): pass',
                     'run(prog=prog or "baton-v12-stack job create")',
                     "command_errors.command_text(['status'])", 'x = "Run exactly as shown: " + one["command"]',
                     "shlex.join([places['command'], 'pool'])", 'x = "--instance " + "fixed"'):
            with self.subTest(text=text):
                self.assertEqual(self.sites(text), [])
        a, b = (self.sites('def f():\n    return "fix: baton-v12-stack job cancel ' + one + '"') for one in ("J", "K"))
        self.assertNotEqual(a, b, "a pin is by content: a replaced literal is a new one")
        # (review r2, C-e) the whole expression: a changed literal suffix or operand changes the pin too.
        shape = 'def f(d):\n    return "baton-v12-stack job candidate " + (d if d else "J") + %r'
        a, b = (self.sites(shape % one) for one in (" --diff <file>", " --json"))
        self.assertNotEqual(a, b, "a changed suffix of a pinned command is a new one")
        a, b = (self.sites('def f(r, s):\n    return "install-images --request-id " + r + %s' % one)
                for one in ('" --state " + s', '" --context " + s'))
        self.assertNotEqual(a, b, "a changed suffix of a pinned FLAG command is a new one")
        a, b = (self.sites('def f(r, s):\n    return f"job cancel {r} --run {s}%s"' % one) for one in ("", " --force"))
        self.assertNotEqual(a, b)


# 07Z, owner ruling 2026-12-20: each pre-existing hand-built command string, by its whole expression, deferred to
# Job 082 (see the class). Every string is as the release before 07Z has it; two whole expressions are 07Z's own rewrites of the
# message around one (cost_tier.no_choice_fix "--tier ", pool_apply._add_worker "--worker ": prose naming a flag).
PINNED_COMMAND_TEXT = [
    ('FLAG', 'src/baton_v12/integration/git_profile.py', 'merge_tree_vector', '8dc71bcbc998cafd'),
    # 08W: correction_hold.commands renders its argv exits (`exits`) through command_line; its pins are gone.
    ('FLAG', 'src/baton_v12/job_manager/cost_tier.py', 'check_fit', '2a5e32dae60c944b'),
    ('FLAG', 'src/baton_v12/job_manager/cost_tier.py', 'check_fit', 'de5bf2e02a0e1caa'),
    ('FLAG', 'src/baton_v12/job_manager/cost_tier.py', 'empty_cause', 'a75fa1bee580a081'),
    ('FLAG', 'src/baton_v12/job_manager/cost_tier.py', 'no_choice_fix', 'ac83da430618fb2c'),
    ('FLAG', 'src/baton_v12/job_manager/cost_tier.py', 'nomination_exits', 'a963cdb28de23b50'),
    ('FLAG', 'src/baton_v12/job_manager/cost_tier.py', 'replayed_owner_tier', '88c4413d4687b043'),
    ('FLAG', 'src/baton_v12/job_manager/cost_tier.py', 'replayed_owner_tier', '88c4413d4687b043'),
    ('FLAG', 'src/baton_v12/job_manager/creation.py', '_fitting_templates', 'b22fdad08c999687'),
    ('FLAG', 'src/baton_v12/job_manager/creation.py', '_own_work_changed', '32344e91d5078cbc'),
    ('FLAG', 'src/baton_v12/job_manager/creation.py', '_own_work_changed', '32344e91d5078cbc'),
    ('FLAG', 'src/baton_v12/job_manager/manual.py', 'add_phase', 'ec20609997a52f40'),
    ('FLAG', 'src/baton_v12/job_manager/owner_settlement.py', '_refuse_recovery_required', '70388cd13e94af3c'),
    ('FLAG', 'src/baton_v12/job_manager/publication_execution.py', 'deliver_review_item', '813ca6fc596cdc2f'),
    ('FLAG', 'src/baton_v12/job_manager/publication_execution.py', 'deliver_review_item', '813ca6fc596cdc2f'),
    ('FLAG', 'src/baton_v12/job_manager/scheduler.py', '_reassign_fix', '52367e6efd58ff5d'),
    ('FLAG', 'src/baton_v12/job_manager/scheduler.py', '_reassign_fix', '52367e6efd58ff5d'),
    ('FLAG', 'src/baton_v12/worker_manager/intake.py', 'settle_ended_attempt', 'e2e0af96835b01e4'),
    ('FLAG', 'src/baton_v12/worker_manager/integration_retirement.py', '_resolve_step', 'ddd79162edc84b57'),
    ('FLAG', 'src/baton_v12/worker_manager/integration_retirement.py', 'remediation', '0510fd377a1aa91f'),
    ('FLAG', 'src/baton_v12/worker_manager/review_cycles.py', '_cleaned_review', '2c921321b82bd2fc'),
    ('FLAG', 'src/baton_v12/worker_manager/review_cycles.py', '_cleaned_review', '5347b0e91ef490d2'),
    ('FLAG', 'src/baton_v12/worker_manager/review_cycles.py', '_cleaned_review', '5347b0e91ef490d2'),
    ('FLAG', 'src/baton_v12/worker_manager/writer_trust.py', '_properties', '5c1696abceece38f'),
    ('FLAG', 'src/baton_v12/worker_response.py', 'preflight_instruction', '2a2c96156b5c0755'),
    ('FLAG', 'tools/account_command.py', 'Context._root', '52e7e9aefd4064e2'),
    ('FLAG', 'tools/attempt_logs_command.py', '_follow', 'dadd895a1f251f46'),
    ('FLAG', 'tools/cli_renames.py', 'former_request', '2644506ff9ed89f8'),
    ('FLAG', 'tools/host_phase.py', '_threads', '2bcff43f70d91b92'),
    ('FLAG', 'tools/host_phase.py', '_threads', '2bcff43f70d91b92'),
    ('FLAG', 'tools/host_phase.py', 'main', 'a38060434094e3a3'),
    ('FLAG', 'tools/instance_name.py', '_folder', '281214bf56a52128'),
    ('FLAG', 'tools/instance_name.py', '_folder', 'dab34c08c0fb48d5'),
    ('FLAG', 'tools/integration_worker.py', 'ManagedPreparation.clean_up', 'ed6ace25ae1f0c2a'),
    # 08W: the same two strings, moved unchanged from `_candidate` into the shared `_export` (accepted and --draft).
    ('FLAG', 'tools/job_finish.py', '_export', '6e25cb77bfd29ff8'),
    ('FLAG', 'tools/job_finish.py', '_export', 'd54f56602bbe6592'),
    ('FLAG', 'tools/job_finish.py', '_finish_open', 'e263ab0b5972a054'),
    ('FLAG', 'tools/job_finish.py', 'repositories', 'c6d360cad28170e9'),
    ('FLAG', 'tools/job_observation.py', 'decision_actions', '15f75e6de7d35b65'),
    ('FLAG', 'tools/job_observation.py', 'decision_actions', '15f75e6de7d35b65'),
    ('FLAG', 'tools/job_observation.py', 'decision_actions', '1d776d65e90010a6'),
    ('FLAG', 'tools/job_observation.py', 'decision_actions', '2823dedbff83a300'),
    ('FLAG', 'tools/job_observation.py', 'decision_actions', '2823dedbff83a300'),
    ('FLAG', 'tools/job_observation.py', 'decision_actions', '2e5df0c9e836a129'),
    ('FLAG', 'tools/job_observation.py', 'decision_actions', '2e5df0c9e836a129'),
    ('FLAG', 'tools/job_observation.py', 'decision_actions', '2e5df0c9e836a129'),
    ('FLAG', 'tools/job_observation.py', 'decision_actions', '63d28bb988b1e456'),
    ('FLAG', 'tools/job_observation.py', 'decision_actions', '88013fb8b1533707'),
    ('FLAG', 'tools/job_observation.py', 'decision_actions', '88013fb8b1533707'),
    ('FLAG', 'tools/job_observation.py', 'decision_actions', 'c9b16186edb3de82'),
    ('FLAG', 'tools/job_observation.py', 'decision_actions', 'c9b16186edb3de82'),
    ('FLAG', 'tools/job_observation.py', 'decision_actions', 'df2e0990dcb64e60'),
    ('FLAG', 'tools/job_observation.py', 'decision_actions', 'fe730edc97cc0778'),
    ('FLAG', 'tools/job_observation.py', 'decision_actions', 'fe730edc97cc0778'),
    ('FLAG', 'tools/job_observation.py', 'decision_actions.review_replacement', '12c0e04e3fc6d246'),
    ('FLAG', 'tools/job_observation.py', 'recovery_actions', '682cc4ae33a967b8'),
    ('FLAG', 'tools/job_observation.py', 'recovery_actions', '682cc4ae33a967b8'),
    ('FLAG', 'tools/job_observation.py', 'recovery_actions', '682cc4ae33a967b8'),
    ('FLAG', 'tools/job_observation.py', 'recovery_actions', 'ad4ccf17950b1c69'),
    ('FLAG', 'tools/job_observation.py', 'recovery_actions', 'b9602df523e20306'),
    ('FLAG', 'tools/job_observation.py', 'recovery_actions', 'b9602df523e20306'),
    ('FLAG', 'tools/job_observation.py', 'recovery_actions', 'f2e4b0ef736b1a44'),
    ('FLAG', 'tools/job_observation.py', 'recovery_actions', 'ff58b0c2b9485818'),
    ('FLAG', 'tools/job_observation.py', 'run_actions', '6fe8a7843e50dc7b'),
    ('FLAG', 'tools/job_observation.py', 'run_actions', '6fe8a7843e50dc7b'),
    ('FLAG', 'tools/job_observation.py', 'run_actions', 'c0b7c1d96d1bfb95'),
    ('FLAG', 'tools/manual_job.py', '_owner_actor', 'af52a7f2d0855fa8'),
    ('FLAG', 'tools/manual_job.py', 'main', '207d20da7ff45a3f'),
    ('FLAG', 'tools/manual_job.py', 'main', '207d20da7ff45a3f'),
    ('FLAG', 'tools/pool_apply.py', '_add_worker', '49f4b555fac97642'),
    ('FLAG', 'tools/pool_apply.py', '_add_worker', '5d269cf5561cc9d7'),
    ('FLAG', 'tools/pool_apply.py', '_add_worker', '7437ba776f0051dc'),
    # 084B1a, moved by 084T to the one spelling: `set_tier_argv` returns argv words; the scan reads its
    # `--reported-identity=` + identity list element (the attached spelling any identity parses as) as a hand-built FLAG.
    ('FLAG', 'src/baton_v12/job_manager/model_catalog.py', 'set_tier_argv', '2e61387684751ffe'),
    ('FLAG', 'tools/release.py', '_main_checks', '2a34db12692a901b'),
    ('FLAG', 'tools/release.py', '_worker_images', '6596d21f8d4c19c6'),
    ('FLAG', 'tools/release.py', 'record_evidence', 'd43e7d213df7d203'),
    ('FLAG', 'tools/repository_update.py', 'update', '0dd56d70e568c723'),
    ('FLAG', 'tools/stage_execution.py', 'StageComposition.correction_exit_for', 'a02a51305de86143'),
    ('FLAG', 'tools/stage_execution.py', 'StageComposition.correction_exit_for', 'a02a51305de86143'),
    ('FLAG', 'tools/stage_execution.py', 'StageDeployment.line_for', '2ffce4401b16c5fe'),
    ('FLAG', 'tools/stage_execution.py', 'StageDeployment.line_for', '2ffce4401b16c5fe'),
    ('FLAG', 'tools/stage_execution.py', 'StageDeployment.line_for', 'd27c7f36ca66511f'),
    ('FLAG', 'tools/stage_execution.py', 'StageDeployment.line_for', 'd27c7f36ca66511f'),
    ('FLAG', 'tools/stage_execution.py', 'StageDeployment.line_for', 'ecc99017dad0455a'),
    ('FLAG', 'tools/stopped_settlement.py', '_removal_plan', '1b06f966cf784cf9'),
    ('FLAG', 'tools/stopped_settlement.py', '_removal_plan', '1b06f966cf784cf9'),
    ('FLAG', 'tools/stopped_settlement.py', 'remove', '8c00e87ed0d1fbda'),
    ('FLAG', 'tools/stopped_settlement.py', 'remove', '8c00e87ed0d1fbda'),
    ('FLAG', 'tools/stopped_settlement.py', 'remove', 'ca867b4bcc2fa5f0'),
    ('FLAG', 'tools/stopped_settlement.py', 'remove', 'ca867b4bcc2fa5f0'),
    ('FLAG', 'tools/work_annotations.py', '_check_progress', 'b7a0734d160993b8'),
    ('FLAG', 'tools/work_command.py', '_resolve', 'b7a5cf534c8a973c'),
    ('FLAG', 'tools/work_command.py', 'main', '0fdc9b4dcc3b1786'),
    ('FLAG', 'tools/work_command.py', 'main', 'ebea8cfff1ef0d75'),
    ('FLAG', 'tools/worker_image_install.py', 'install', '5795d8f5ca93a202'),
    ('FLAG', 'tools/worker_image_install.py', 'install', '5795d8f5ca93a202'),
    ('LITERAL', 'src/baton_v12/job_manager/creation.py', '_own_work_changed', '76c98168df36e618'),
    ('LITERAL', 'src/baton_v12/job_manager/creation.py', '_own_work_changed', 'de47f9d972ba6900'),
    ('LITERAL', 'src/baton_v12/job_manager/creation.py', '_relabel_sentence', 'fb6bc02ae62c997c'),
    ('LITERAL', 'src/baton_v12/job_manager/creation.py', '_unrelated_after_reservation', 'e6d4755470b2b276'),
    ('LITERAL', 'src/baton_v12/worker_manager/attempts.py', '_settled', '49034072eb2c8fb3'),
    ('LITERAL', 'src/baton_v12/worker_manager/integration_retirement.py', '_resolve_step', 'ddd79162edc84b57'),
    ('LITERAL', 'src/baton_v12/worker_manager/integration_retirement.py', 'remediation', '0510fd377a1aa91f'),
    ('LITERAL', 'src/baton_v12/worker_manager/provider_context.py', '', '7729b25359ed497f'),
    ('LITERAL', 'src/baton_v12/worker_manager/provider_context.py', '_verdict_attachments', '3536cb6e59045509'),
    ('LITERAL', 'tools/attempt_diagnostics.py', '', 'df38a0a31b36cb1e'),
    ('LITERAL', 'tools/broker_custody.py', 'custody_faults', 'd8f358e1a8910113'),
    ('LITERAL', 'tools/credential_broker.py', 'HttpRefresher.__call__', '3ca86ac9295ea2cc'),
    ('LITERAL', 'tools/host_phase.py', '_threads', '2bcff43f70d91b92'),
    ('LITERAL', 'tools/host_phase.py', 'main', 'a38060434094e3a3'),
    ('LITERAL', 'tools/item_selector.py', 'job', '20854e6349c5d203'),
    ('LITERAL', 'tools/item_selector.py', 'job', '7ee26e339478de4c'),
    ('LITERAL', 'tools/item_selector.py', 'job', '8bc47a5ef0bcd79e'),
    ('LITERAL', 'tools/item_selector.py', 'run', '6562234640a6afd5'),
    ('LITERAL', 'tools/job_archive_command.py', 'main', '007f6b6c69c804e8'),
    ('LITERAL', 'tools/job_archive_command.py', 'retired', 'fd4955fd2132a3bb'),
    ('LITERAL', 'tools/job_manager.py', 'main', 'f762cd2cf256f5e8'),
    ('LITERAL', 'tools/job_observation.py', 'candidate_command', '055ebc1f0c6a9a82'),
    ('LITERAL', 'tools/job_observation.py', 'decision_actions', '66a2735533266063'),
    ('LITERAL', 'tools/job_store_conversion.py', '_complete', '6ef5e7043fa65057'),
    ('LITERAL', 'tools/job_store_conversion.py', '_settled', '0c25a9bb4b902b3f'),
    ('LITERAL', 'tools/stack.py', 'admin_main', 'deb0b7f35919a72f'),
    ('LITERAL', 'tools/stack_command.py', '_identity', '3ff2aa0b68651a64'),
    ('LITERAL', 'tools/stage_execution.py', 'StageComposition.correction_exit_for', 'a02a51305de86143'),
    ('LITERAL', 'tools/stage_execution.py', 'StageComposition.correction_exit_for', 'a02a51305de86143'),
    ('LITERAL', 'tools/stage_execution.py', '_pool_generation', 'd923e3d4f843036f'),
]


class RefusalHelpersLiveOnce(unittest.TestCase):
    """07O D13 (Job 08Q, F13): the refusal and answer ASSEMBLY lives once.

    `contracts.errors.refuse`/`refuse_schema` raise the manager refusal (a
    module imports one as its `_refuse`); `command_errors.refused`/`say` print
    the CLI refusal line and the JSON answer. In `src/` and `tools/` outside
    the owners, the scan counts every helper named `_refuse`/`refuse` that
    raises `ContractRefusal` itself, `_refused` that hands a `refused: ` text to
    `diagnostic`, or `_say` that dumps JSON -- by the AST, so neither quoting nor
    an f-string hides one. REMAINING is exact, with the F13 slice that folds
    each entry; it only shrinks, and the last slice empties it."""

    ROOT = HostGitIsTheOnlyGitSpawner.ROOT
    ALLOWED = {"src/baton_v12/contracts/errors.py", "tools/command_errors.py"}
    REMAINING = {
        # module: (exact helper names, the slice that folds them)
        "src/baton_v12/job_manager/cost_tier.py": (('_refuse',), "F13b"),
        "src/baton_v12/job_manager/creation.py": (('_refuse',), "F13b"),
        "src/baton_v12/job_manager/design_approval.py": (('refuse',), "F13b"),
        "src/baton_v12/job_manager/documents.py": (('_refuse',), "F13b"),
        "src/baton_v12/job_manager/main_thread.py": (('_refuse',), "F13b"),
        "src/baton_v12/job_manager/owner_phase_start.py": (('refuse',), "F13b"),
        "src/baton_v12/job_manager/role_capability.py": (('_refuse',), "F13c"),
        "src/baton_v12/job_manager/role_contract.py": (('_refuse',), "F13c"),
        "src/baton_v12/job_manager/scheduler.py": (('_refuse', 'refuse'), "F13c"),
        "src/baton_v12/job_manager/templates.py": (('_refuse',), "F13c"),
        "src/baton_v12/worker_manager/owner_phase_start.py": (('refuse',), "F13d"),
        "tools/integration_bundle.py": (('_refuse',), "F13d"),
        "tools/job_finish.py": (('_say',), "F13d, keeps its own (human form, stream, request-id note)"),
        "tools/owner_request.py": (('_refuse',), "F13e"),
        "tools/publication_decision.py": (('_refused', '_say'), "F13e"),
        "tools/publication_worker.py": (('_refuse',), "F13e"),
        "tools/recovery_decision.py": (('_refused', '_say'), "F13e"),
        "tools/recovery_execution.py": (('_refuse',), "F13e"),
        "tools/replace_run.py": (('_refuse',), "F13e"),
        "tools/replacement_withdrawal.py": (('_refuse',), "F13e"),
        "tools/single_worker.py": (('_refuse',), "F13e"),
        "tools/stage_execution.py": (('_refuse',), "F13e"),
        "tools/stopped_settlement.py": (('_refuse',), "F13e"),
        "tools/work_command.py": (('_refused', '_say'), "F13e"),
    }

    @staticmethod
    def helpers(text):
        """The sorted names of the refusal and answer helpers `text` writes itself."""
        import ast

        def called(node, *names):
            function = node.func if isinstance(node, ast.Call) else None
            return (isinstance(function, ast.Name) and function.id in names
                    or isinstance(function, ast.Attribute) and function.attr in names)

        def refused_text(node):
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
                return refused_text(node.left)
            if isinstance(node, ast.JoinedStr):
                return bool(node.values) and refused_text(node.values[0])
            return isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.startswith("refused: ")

        found = []
        for node in ast.walk(ast.parse(text)):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            inner = list(ast.walk(node))
            if node.name in ("_refuse", "refuse") and any(
                    isinstance(one, ast.Raise) and called(one.exc, "ContractRefusal") for one in inner):
                found.append(node.name)
            elif node.name == "_refused" and any(
                    called(one, "diagnostic") and one.args and refused_text(one.args[0]) for one in inner):
                found.append(node.name)
            elif node.name == "_say" and any(
                    called(one, "dump", "dumps") and isinstance(one.func, ast.Attribute)
                    and isinstance(one.func.value, ast.Name) and one.func.value.id == "json" for one in inner):
                found.append(node.name)
        return sorted(found)

    def test_no_module_but_the_owners_writes_a_helper_beyond_remaining(self):
        found = {}
        for relative, text in _python_sources(self.ROOT):
            relative = relative.replace(os.sep, "/")
            helpers = () if relative in self.ALLOWED else tuple(self.helpers(text))
            if helpers:
                found[relative] = helpers
        self.assertEqual(found, {path: names for path, (names, _) in self.REMAINING.items()})

    def test_the_scan_sees_each_shape_in_any_spelling(self):
        for copy in ('def _refuse(message):\n    raise ContractRefusal("refused", "precondition", message)\n',
                     'def refuse(message):\n    raise errors.ContractRefusal("integrity", "schema", message)\n',
                     'def _refused(message):\n    command_errors.diagnostic("refused: " + message, file=sys.stderr)\n    return 2\n',
                     "def _refused(message):\n    command_errors.diagnostic('refused: ' + message, file=sys.stderr)\n    return 1\n",
                     'def _refused(message):\n    diagnostic(f"refused: {message}", file=sys.stderr)\n    return 2\n',
                     'def _refused(message):\n    diagnostic("refused: " + message + ".", file=sys.stderr)\n    return 2\n',
                     'def _say(value):\n    print(json.dumps(value, indent=2, sort_keys=True))\n',
                     'def _say(value, stream):\n    json.dump(value, stream, sort_keys=True)\n    return 0\n'):
            with self.subTest(copy=copy):
                self.assertEqual(len(self.helpers(copy)), 1)
        routed = ("from ..contracts.errors import refuse_schema as _refuse\n"
                  "def _denied(message):\n    raise ContractRefusal('policy', 'denied', message)\n"
                  "def _refused(message):\n    return command_errors.refused(message, code=2)\n"
                  "def _say(value):\n    return command_errors.say(value)\n")
        self.assertEqual(self.helpers(routed), [])

    def test_refuse_raises_the_pair_each_module_defaulted_to(self):
        from baton_v12.contracts.errors import refuse, refuse_schema
        for helper, operands, pair, durable in (
                (refuse, {}, ("refused", "precondition"), False),
                (refuse_schema, {}, ("integrity", "schema"), False),
                (refuse_schema, {"category": "refused", "code": "operation-collision"},
                 ("refused", "operation-collision"), False),
                (refuse, {"category": "integrity", "code": "schema"}, ("integrity", "schema"), False),
                (refuse_schema, {"durable": True}, ("integrity", "schema"), True)):
            with self.subTest(helper=helper.__name__, operands=operands):
                with self.assertRaises(ContractRefusal) as raised:
                    helper("the queue entry is gone", **operands)
                self.assertEqual((raised.exception.category, raised.exception.code), pair)
                self.assertEqual(str(raised.exception), "the queue entry is gone")
                self.assertIs(raised.exception.durable, durable)

    def test_refused_keeps_the_callers_exit_code_and_say_the_answer_bytes(self):
        import contextlib
        import io
        import json
        from tools import command_errors
        for code in (1, 2):
            err = io.StringIO()
            with self.subTest(code=code), contextlib.redirect_stderr(err):
                self.assertEqual(command_errors.refused("no such Job", code=code), code)
            self.assertEqual(err.getvalue(), "refused: no such Job\n")
        with self.assertRaises(TypeError):
            command_errors.refused("no such Job")
        answer = {"b": "\u00e9", "a": [1]}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(command_errors.say(answer), 0)
        self.assertEqual(out.getvalue(), json.dumps(answer, indent=2, sort_keys=True) + "\n")
        stream = io.StringIO()
        self.assertEqual(command_errors.say(answer, stream=stream, ensure_ascii=False), 0)
        self.assertEqual(stream.getvalue(), json.dumps(answer, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
