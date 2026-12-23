"""W6631 — the generic directory measurement and one private workspace per
assignment, as W15232 left them.

The acceptance this file answers to, from the bound records:

  deterministic manifest/digest vectors; symlink, hard-link/special-file,
  traversal, replacement-race and limit refusals that leave NO ACCEPTED
  PARTIAL WORKSPACE; concurrent assignments never share a writable workspace;
  cleanup concerns only what this component created, including the read-only
  trees it made read-only.

WHAT THIS FILE NO LONGER COVERS. W6631 also built source ACQUISITION here -- a
repository port and the operations that delivered a version-controlled or
copied source -- and W15232 removed it under the 2026-08-25 artifact-neutral
ruling: the Worker Manager receives an ALREADY STAGED read-only directory and
does not choose or execute an acquisition operation. Those cases went with the
behaviour, because a test of behaviour that no longer exists asserts nothing.

What stands in their place is `TheCoreManagerDoesNotAcquireSources`, which
asserts the ABSENCE: no acquisition operation on the module or the package, no
acquisition definition named in the module's code or as a string operand, no
acquisition-specific root, and the generic duties still present and callable.

The reasoning that was superseded lives in
`work/records/2026/08/finding-v12-artifact-neutral-source-stager/` and in
W6631's own record; it does not need to survive as this file's contract.
"""

import concurrent.futures
import contextlib
import errno
import json
import os
import pathlib
import signal
import tempfile
import unittest
from unittest import mock

# `check_content_manifest` stays in the TEST's imports and left the module's:
# checking a MEASURED manifest against the frozen `contentManifest` shape is a
# generic property of what this manager still produces. What went with the
# acquisition half was the module VALIDATING a claimed one it was handed.
from baton_v12.contracts import (ContractRefusal, check_content_manifest,
                                 digest)
from baton_v12 import durable
from baton_v12.worker_manager import workspaces
from baton_v12.worker_manager import ControlStore

from . import input_roots
from . import scratch_fixture  # 05R: execution starts deliver their scratch
from baton_v12.worker_manager.workspaces import (
    ASSIGNMENT_MANIFEST, INPUT_MANIFEST, MAX_DEPTH, MAX_ENTRIES,
    READ_ONLY_DIR, READ_ONLY_FILE, assignment_workspace, compose_input_root,
    directory_manifest, discard_execution_roots, discard_workspace,
    read_input_root)

VECTORS = pathlib.Path(__file__).resolve().parents[1] / "fixtures/worker-control/vectors.json"



# W33936: THE CONFIGURED WORKSPACE GROUP, for a fixture deployment.
#
# `os.getgid()` is what this process can actually `chgrp` to, so every case
# below exercises the real adoption rather than a mocked one. It is NOT a
# statement that a manager's own primary group is an acceptable production
# configuration -- approver ruling M34630 requires a DEDICATED non-authority
# group, and that is a property of a deployment which no code here can measure.
# What `check_workspace_group` can refuse, it does: gid 0, a gid this manager
# does not hold, and anything that is not a group id.
WORKSPACE_GROUP = os.getgid()


class Workspace(unittest.TestCase):

    def setUp(self):
        root = tempfile.TemporaryDirectory(prefix="v12-workspaces-")
        self.addCleanup(self._forcibly_remove, root)
        self.root = root.name
        self.storage = os.path.join(self.root, "storage")
        os.makedirs(self.storage)
        # W33936 review [P1]: the workspace group is the DEPLOYMENT's, read
        # from this manager's own record, so allocation needs the store that
        # holds it. A fixture configures it and then reads it, which is the
        # sequence a deployment performs.
        self.store = ControlStore.open(
            os.path.join(self.root, "control.sqlite3"),
            incarnation="workspaces-1",
            clock=lambda: "2026-08-24T00:00:00.000Z")
        self.addCleanup(self.store.close)
        self.group = input_roots.configured_group(self.store)
        # W257624 R3: THE DEPLOYMENT RECORDS ITS STORAGE, because the removal
        # guard asks the store whether this root's resources are held and a
        # store that configured nothing has no root to compare against. These
        # cases are about cleaning up a storage tree this fixture created, so
        # recording it is what the fixture always meant -- and the alternative,
        # letting the guard tolerate an unconfigured store, would reopen the
        # wrong-journal defect review 2026-09-25T02-49-44Z found. No assertion
        # changes; only the deployment's own act is now performed.
        workspaces.configure_workspace_storage(self.store, self.storage)

    def _forcibly_remove(self, root):
        # The component delivers READ-ONLY trees on purpose, so the fixture
        # has to be able to take them away again.
        for current, directories, _ in os.walk(root.name):
            os.chmod(current, 0o700)
            for name in directories:
                os.chmod(os.path.join(current, name), 0o700)
        root.cleanup()

    def origin(self, files, name="origin"):
        place = os.path.join(self.root, name)
        for path, content in files.items():
            full = os.path.join(place, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "wb") as handle:
                handle.write(content)
        os.makedirs(place, exist_ok=True)
        return place

    def staged(self, origin, roots, destination="src"):
        """An ALREADY STAGED read-only input tree, put there by nobody.

        W15232: this used to build a `directorySource` descriptor and hand it
        to `materialize_directory_source`, which is the acquisition duty the
        artifact-neutral ruling moved out of this manager. What the manager
        receives now is the RESULT of that duty -- a read-only directory under
        its inputs root -- so the fixture produces the result directly rather
        than calling an operation that no longer exists.

        Deliberately not a helper that pretends to be a stager: it copies
        nothing this component would have to understand, and the tests using it
        are about cleanup and containment rather than about how bytes arrive.
        """
        into = os.path.join(roots["inputs"], destination)
        os.makedirs(into, exist_ok=True)
        for name in sorted(os.listdir(origin)):
            with open(os.path.join(origin, name), "rb") as handle:
                content = handle.read()
            place = os.path.join(into, name)
            with open(place, "wb") as handle:
                handle.write(content)
            os.chmod(place, READ_ONLY_FILE)
        os.chmod(into, READ_ONLY_DIR)
        return into

    def workspace(self, assignment="assignment-1"):
        return assignment_workspace(self.group, self.storage, assignment)

    def open_descriptors_below(self, root):
        """This process's live descriptors into one fixture tree."""
        # 03Q: identity-based census that also works where /proc is denied.
        from tests import descriptors
        return descriptors.open_below(root)


class TheConfiguredWorkspaceStoreRecord(unittest.TestCase):
    """W36540 review [P0]: the workspace STORE is a deployment record too.

    The custody mint used to take `storage` as an ordinary path, so a caller
    could make a directory holding `attempt-1/workspace` and be handed a
    capability over an unrelated host tree. Deriving from a caller's root is
    still caller path selection -- it just looks one component deeper.

    The store is now recorded and read exactly as the group is, so these hold
    the same four properties over it: the two accounts must agree, a row of
    another kind at the derived identity is not a configuration, an edited
    result no longer agrees with its signature, and reconfiguration is refused.
    """

    def opened(self):
        root = tempfile.TemporaryDirectory(prefix="v12-workspace-store-")
        self.addCleanup(root.cleanup)
        store = ControlStore.open(
            os.path.join(root.name, "control.sqlite3"),
            incarnation="workspace-store-1",
            clock=lambda: "2026-08-29T00:00:00.000Z")
        self.addCleanup(store.close)
        place = os.path.join(root.name, "storage")
        os.makedirs(place)
        return store, place, root.name

    def refused(self, store):
        with self.assertRaises(ContractRefusal) as caught:
            workspaces.configured_workspace_storage(store)
        return caught.exception

    def test_the_configured_store_is_minted_from_the_deployments_record(self):
        store, place, _root = self.opened()
        workspaces.configure_workspace_storage(store, place)
        held = workspaces.configured_workspace_storage(store)
        self.assertEqual(held.place, place)
        self.assertEqual(json.loads(store.operation_record(
            workspaces.STORAGE_CONFIGURE_OPERATION)["result"]),
            {"workspace_storage": place})

    def test_a_store_cannot_be_constructed_by_a_caller(self):
        """The whole point: a path a caller can name is a path a caller
        chose."""
        with self.assertRaises(ContractRefusal):
            workspaces.WorkspaceStorage("/tmp")

    def test_an_unconfigured_manager_mints_nothing(self):
        store, _place, _root = self.opened()
        caught = self.refused(store)
        self.assertEqual((caught.category, caught.code), ("policy", "denied"))

    def test_the_projection_cannot_rewrite_the_journalled_store(self):
        """The exact defect the group's own case covers, one record over."""
        store, place, root = self.opened()
        workspaces.configure_workspace_storage(store, place)
        elsewhere = os.path.join(root, "elsewhere")
        os.makedirs(elsewhere)
        store._connection.execute(
            "UPDATE meta SET value = ? WHERE key = ?",
            (elsewhere, workspaces.WORKSPACE_STORAGE_KEY))
        caught = self.refused(store)
        self.assertEqual((caught.category, caught.code),
                         ("integrity", "schema"))

    def test_a_projection_with_no_committed_act_behind_it_is_refused(self):
        store, place, _root = self.opened()
        store._connection.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?)",
            (workspaces.WORKSPACE_STORAGE_KEY, place))
        caught = self.refused(store)
        self.assertEqual((caught.category, caught.code),
                         ("integrity", "schema"))

    def test_a_committed_act_whose_projection_is_gone_is_refused(self):
        store, place, _root = self.opened()
        workspaces.configure_workspace_storage(store, place)
        store._connection.execute("DELETE FROM meta WHERE key = ?",
                                  (workspaces.WORKSPACE_STORAGE_KEY,))
        caught = self.refused(store)
        self.assertEqual((caught.category, caught.code),
                         ("integrity", "schema"))

    def test_a_row_of_another_kind_is_not_a_configuration(self):
        store, place, _root = self.opened()
        workspaces.configure_workspace_storage(store, place)
        store._connection.execute(
            "UPDATE operations SET kind = ? WHERE operation_id = ?",
            ("something.else", workspaces.STORAGE_CONFIGURE_OPERATION))
        caught = self.refused(store)
        self.assertEqual((caught.category, caught.code),
                         ("integrity", "schema"))

    def test_a_rewritten_result_no_longer_agrees_with_its_signature(self):
        """The signature is a deterministic function of the operands, so an
        edited result is visible without a second copy of the value."""
        store, place, root = self.opened()
        workspaces.configure_workspace_storage(store, place)
        elsewhere = os.path.join(root, "elsewhere")
        os.makedirs(elsewhere)
        store._connection.execute(
            "UPDATE operations SET result = ? WHERE operation_id = ?",
            (json.dumps({"workspace_storage": elsewhere}),
             workspaces.STORAGE_CONFIGURE_OPERATION))
        caught = self.refused(store)
        self.assertEqual((caught.category, caught.code),
                         ("integrity", "schema"))

    def test_reconfiguring_to_another_store_is_refused(self):
        """Every attempt already allocated under the first store would become
        unfindable, so a changed store is a fresh store."""
        store, place, root = self.opened()
        workspaces.configure_workspace_storage(store, place)
        elsewhere = os.path.join(root, "elsewhere")
        os.makedirs(elsewhere)
        with self.assertRaises(ContractRefusal) as caught:
            workspaces.configure_workspace_storage(store, elsewhere)
        self.assertEqual((caught.exception.category, caught.exception.code),
                         ("policy", "denied"))
        # AND RE-AFFIRMING THE SAME ONE COMMITS, like the group's does.
        workspaces.configure_workspace_storage(store, place)
        self.assertEqual(
            workspaces.configured_workspace_storage(store).place, place)

    def test_a_store_that_is_not_a_manager_owned_directory_is_refused(self):
        store, _place, root = self.opened()
        link = os.path.join(root, "aliased")
        os.symlink(root, link)
        ordinary = os.path.join(root, "a-file")
        with open(ordinary, "w", encoding="utf-8") as handle:
            handle.write("not a directory")
        for wrong in (link, ordinary, os.path.join(root, "absent"),
                      "relative/path", "", None, 5):
            with self.subTest(storage=wrong):
                with self.assertRaises(ContractRefusal):
                    workspaces.configure_workspace_storage(store, wrong)


class TheConfiguredWorkspaceGroupRecord(unittest.TestCase):

    def test_the_projection_cannot_rewrite_the_journalled_group(self):
        """A second held service group is not a deployment configuration.

        The configuration operation is the independent durable account of
        what the deployment selected.  Editing only its `meta` projection to
        another usable group must fail closed rather than minting a capability
        that can adopt workspaces and cross `--group-add` for that group.
        """
        groups = set(os.getgroups()) | {os.getgid()}
        other = next((gid for gid in sorted(groups)
                      if gid not in (0, WORKSPACE_GROUP)), None)
        if other is None:
            self.fail("environment prerequisite: this process must hold a second usable group")
        root = tempfile.TemporaryDirectory(prefix="v12-workspace-group-")
        self.addCleanup(root.cleanup)
        store = ControlStore.open(
            os.path.join(root.name, "control.sqlite3"),
            incarnation="workspace-group-1",
            clock=lambda: "2026-08-29T00:00:00.000Z")
        self.addCleanup(store.close)
        workspaces.configure_workspace_group(store, WORKSPACE_GROUP)
        committed = store.operation_record("workspace-group.configure")
        self.assertEqual(json.loads(committed["result"]),
                         {"workspace_group": WORKSPACE_GROUP})
        store._connection.execute(
            "UPDATE meta SET value = ? WHERE key = ?",
            (str(other), workspaces.WORKSPACE_GROUP_KEY))
        with self.assertRaises(ContractRefusal) as caught:
            workspaces.configured_workspace_group(store)
        self.assertEqual((caught.exception.category, caught.exception.code),
                         ("integrity", "schema"))
        self.assertEqual(store.operation_record(
            "workspace-group.configure")["result"], committed["result"])

    # W33936 round 3 -- the guards the correction above added, each measured by
    # removal. The reviewer's case proves the reader refuses a projection that
    # was edited away from the journal; these prove the JOURNAL side is not
    # simply believed in its place, and that the reader still fails closed when
    # the two accounts are missing rather than merely different.

    def configured(self, gid=WORKSPACE_GROUP):
        """A store whose deployment really committed `gid`."""
        root = tempfile.TemporaryDirectory(prefix="v12-workspace-group-")
        self.addCleanup(root.cleanup)
        store = ControlStore.open(
            os.path.join(root.name, "control.sqlite3"),
            incarnation="workspace-group-1",
            clock=lambda: "2026-08-29T00:00:00.000Z")
        self.addCleanup(store.close)
        if gid is not None:
            workspaces.configure_workspace_group(store, gid)
        return store

    def second_group(self):
        groups = set(os.getgroups()) | {os.getgid()}
        other = next((gid for gid in sorted(groups)
                      if gid not in (0, WORKSPACE_GROUP)), None)
        if other is None:
            self.fail("environment prerequisite: this process must hold a second usable group")
        return other

    def corrupt(self, store, **columns):
        """Edit the committed row behind the build's back."""
        assignments = ", ".join(f"{column} = ?" for column in columns)
        store._connection.execute(
            f"UPDATE operations SET {assignments} WHERE operation_id = ?",
            (*columns.values(), workspaces.CONFIGURE_OPERATION))

    def refused(self, store):
        with self.assertRaises(ContractRefusal) as caught:
            workspaces.configured_workspace_group(store)
        return caught.exception

    def test_a_row_of_another_kind_is_not_a_configuration(self):
        """The identity is derived, so what sits at it must be asked.

        A committed row of some other kind reached through this identity would
        be read for a `workspace_group` member it never promised.
        """
        store = self.configured()
        self.corrupt(store, kind="workspace-group.something-else")
        refusal = self.refused(store)
        self.assertEqual((refusal.category, refusal.code),
                         ("integrity", "schema"))
        self.assertIn("another kind", refusal.message)

    def test_a_rewritten_result_no_longer_agrees_with_its_signature(self):
        """The journal is not believed just for being the journal.

        Editing `result` in place is the same edit as the projection one, made
        one table over. The signature was written for the operands the
        operation really ran with, so recomputing it from the answer is what
        makes the rewrite visible without keeping a second copy of the gid.
        """
        other = self.second_group()
        store = self.configured()
        self.corrupt(store, result=json.dumps({"workspace_group": other}))
        refusal = self.refused(store)
        self.assertEqual((refusal.category, refusal.code),
                         ("integrity", "schema"))
        self.assertIn("recorded signature", refusal.message)

    def test_a_rewritten_result_with_a_matching_signature_is_still_checked(self):
        """The gid rules apply to the journal's own answer.

        An edit that also recomputes the signature agrees with itself and
        still cannot name root: `check_workspace_group` runs on the COMMITTED
        value, not only on what a caller passes to `configure`.
        """
        from baton_v12.worker_manager.store import manager_signature
        store = self.configured()
        self.corrupt(
            store, result=json.dumps({"workspace_group": 0}),
            signature=manager_signature(workspaces.CONFIGURE_OPERATION,
                                        {"gid": 0}))
        refusal = self.refused(store)
        self.assertEqual((refusal.category, refusal.code),
                         ("integrity", "schema"))
        self.assertIn("root group", refusal.message)

    def test_a_committed_answer_of_another_shape_is_not_read_for_a_group(self):
        store = self.configured()
        self.corrupt(store, result=json.dumps({"group": WORKSPACE_GROUP}))
        refusal = self.refused(store)
        self.assertEqual((refusal.category, refusal.code),
                         ("integrity", "schema"))
        self.assertIn("workspace group configuration", refusal.message)

    def test_a_configuration_whose_record_is_gone_mints_nothing(self):
        """Fail closed in BOTH directions.

        Trusting the journal alone here would be the mirror of the defect: a
        deleted projection would be repaired silently, and an edit that should
        have been refused would become an edit that was tolerated.
        """
        store = self.configured()
        store._connection.execute("DELETE FROM meta WHERE key = ?",
                                  (workspaces.WORKSPACE_GROUP_KEY,))
        refusal = self.refused(store)
        self.assertEqual((refusal.category, refusal.code),
                         ("integrity", "schema"))
        self.assertIn("cannot cross-check", refusal.message)

    def test_a_record_nobody_configured_mints_nothing(self):
        """`meta` written directly, with no deployment act behind it."""
        store = self.configured(gid=None)
        store._connection.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?)",
            (workspaces.WORKSPACE_GROUP_KEY, str(WORKSPACE_GROUP)))
        refusal = self.refused(store)
        self.assertEqual((refusal.category, refusal.code),
                         ("integrity", "schema"))
        self.assertIn("nobody configured", refusal.message)

    def test_a_refused_configuration_replays_as_the_refusal_it_was(self):
        """The committed answer is decoded by the journal's own reader.

        A refused operation has no result to read, and reaching past `replay`
        for the `result` column would fault on that absence instead of
        reproducing the deployment's first answer.
        """
        store = self.configured()
        self.corrupt(store, state="refused", result=None,
                     refusal=json.dumps({"category": "policy",
                                         "code": "denied",
                                         "durable": True,
                                         "message": "the deployment refused "
                                                    "this configuration"},
                                        sort_keys=True))
        refusal = self.refused(store)
        self.assertEqual((refusal.category, refusal.code),
                         ("policy", "denied"))
        self.assertEqual(refusal.message,
                         "the deployment refused this configuration")

    def test_an_unconfigured_manager_is_denied_rather_than_faulted(self):
        """The ordinary un-provisioned case keeps its own answer.

        Neither account exists, which is not a disagreement -- it is a
        deployment that has not been provisioned, and it stays `policy/denied`
        so the two are distinguishable by a caller.
        """
        refusal = self.refused(self.configured(gid=None))
        self.assertEqual((refusal.category, refusal.code),
                         ("policy", "denied"))
        self.assertIn("no configured workspace group", refusal.message)

    def test_the_projection_cannot_unlock_reconfiguration(self):
        """The other door onto the same defect.

        `configure_workspace_group` refuses a CHANGED group, and it used to ask
        the projection whether one was already configured. Editing `meta` to
        the second group therefore also made configuring that group look like
        a first configuration rather than a change.
        """
        other = self.second_group()
        store = self.configured()
        store._connection.execute(
            "UPDATE meta SET value = ? WHERE key = ?",
            (str(other), workspaces.WORKSPACE_GROUP_KEY))
        with self.assertRaises(ContractRefusal) as caught:
            workspaces.configure_workspace_group(store, other)
        self.assertEqual((caught.exception.category, caught.exception.code),
                         ("policy", "denied"))
        self.assertIn(f"already configured with workspace group "
                      f"{WORKSPACE_GROUP}", caught.exception.message)

    def test_the_agreeing_accounts_still_mint_the_capability(self):
        """The correction refuses divergence and nothing else.

        Re-affirming the same group is still a committing no-op, and the
        capability the two agreeing accounts mint is the configured one.
        """
        store = self.configured()
        self.assertEqual(
            workspaces.configure_workspace_group(store, WORKSPACE_GROUP),
            {"workspace_group": WORKSPACE_GROUP})
        held = workspaces.configured_workspace_group(store)
        self.assertIsInstance(held, workspaces.WorkspaceGroup)
        self.assertEqual(held.gid, WORKSPACE_GROUP)


class AManifestIsMeasuredRatherThanDeclared(Workspace):

    def test_measuring_nested_directories_closes_every_descriptor(self):
        """Opened-directory identity is authority only while the walk runs."""
        origin = self.origin({"deep/deeper/a.txt": b"one"}, "descriptor-walk")
        before = self.open_descriptors_below(origin)
        directory_manifest(origin)
        self.assertEqual(self.open_descriptors_below(origin), before)

    def test_the_manifest_is_the_frozen_contracts_own_shape(self):
        origin = self.origin({"b.txt": b"two", "a/c.txt": b"three"})
        manifest = directory_manifest(origin)
        # It is not merely shaped like one: the exported §12 rule accepts it,
        # which is the same check every consumer of a manifest applies.
        self.assertEqual(check_content_manifest(manifest), manifest)
        self.assertEqual([entry["path"] for entry in manifest["entries"]],
                         ["a/c.txt", "b.txt"])
        self.assertEqual(manifest["entry_count"], 2)
        self.assertEqual(manifest["total_bytes"], 8)
        self.assertEqual(manifest["tree_digest"], digest(manifest["entries"]))

    def test_the_same_tree_measures_the_same_digest_twice_over(self):
        """DETERMINISTIC, and not merely stable within one process.

        The entries are sorted BYTEWISE rather than by whatever `sorted` does
        to text, because a manifest that recomputes differently under another
        collation is a manifest two conforming readers disagree about.
        """
        files = {"z.txt": b"z", "A.txt": b"A", "a/b.txt": b"b",
                 "é.txt": "e".encode("utf-8")}
        first = directory_manifest(self.origin(files, "one"))
        second = directory_manifest(self.origin(files, "two"))
        self.assertEqual(first, second)
        self.assertEqual([entry["path"] for entry in first["entries"]],
                         sorted((entry["path"] for entry in first["entries"]),
                                key=lambda path: path.encode("utf-8")))

    def test_an_empty_tree_is_a_manifest_and_not_a_refusal(self):
        manifest = directory_manifest(self.origin({}, "empty"))
        self.assertEqual(manifest["entry_count"], 0)
        self.assertEqual(manifest["total_bytes"], 0)
        self.assertEqual(check_content_manifest(manifest), manifest)


class NothingButRegularFilesIsDelivered(Workspace):

    def test_a_symbolic_link_is_refused_wherever_it_sits(self):
        """The lesson the frozen host's own module opens with.

        A link inside a source materializes as ORDINARY FILES in the worker's
        snapshot, and every downstream digest then faithfully describes content
        the assignment was never given.
        """
        for what, target in [("a file link", "b.txt"),
                             ("an absolute link outside", "/etc/hostname"),
                             ("a relative link outside", "../../elsewhere"),
                             ("a directory link", ".")]:
            with self.subTest(what=what):
                origin = self.origin({"b.txt": b"two"}, f"link-{hash(what)}")
                os.symlink(target, os.path.join(origin, "linked"))
                with self.assertRaises(ContractRefusal) as caught:
                    directory_manifest(origin)
                self.assertIn("symbolic link", caught.exception.message)

    def test_a_hard_link_is_refused_although_nothing_shows_on_the_entry(self):
        """The same disclosure as a symlink, with no link to see.

        `st_nlink` is a property of the inode, so this is asked of the
        DESCRIPTOR rather than of the directory entry -- there is nothing in
        the listing that distinguishes a second name for one inode from a file.
        """
        origin = self.origin({"a.txt": b"one"}, "hard")
        os.link(os.path.join(origin, "a.txt"), os.path.join(origin, "b.txt"))
        with self.assertRaises(ContractRefusal) as caught:
            directory_manifest(origin)
        self.assertIn("hard link", caught.exception.message)

    def test_a_special_file_is_neither_a_regular_file_nor_a_directory(self):
        origin = self.origin({}, "special")
        os.mkfifo(os.path.join(origin, "pipe"))
        with self.assertRaises(ContractRefusal) as caught:
            directory_manifest(origin)
        self.assertIn("neither a regular file nor a directory",
                      caught.exception.message)

    def test_a_root_that_is_itself_a_link_is_resolved_before_it_is_walked(self):
        """Lexical containment is not containment.

        The root is canonicalized, so a link standing in for the root is
        followed once, deliberately, and everything under it is then measured
        against the real place rather than the name.
        """
        real = self.origin({"a.txt": b"one"}, "real")
        linked = os.path.join(self.root, "linked-root")
        os.symlink(real, linked)
        self.assertEqual(directory_manifest(linked), directory_manifest(real))


class ALimitIsARefusalRatherThanAWalk(Workspace):

    def test_a_tree_deeper_than_the_limit_is_refused(self):
        origin = self.origin({"/".join(["d"] * (MAX_DEPTH + 2)) + "/a.txt":
                              b"deep"}, "deep")
        with self.assertRaises(ContractRefusal) as caught:
            directory_manifest(origin)
        self.assertEqual((caught.exception.category, caught.exception.code),
                         ("policy", "denied"))
        self.assertIn("nests deeper", caught.exception.message)

    def test_the_entry_and_byte_limits_are_the_frozen_contracts_own(self):
        """Stated rather than probed with a hundred thousand files.

        Building a tree at the limit would measure the machine rather than the
        rule. What matters is that the numbers this component enforces are the
        ones a `contentManifest` can hold -- so a manifest it produces is never
        one the frozen schema would then refuse.
        """
        self.assertEqual(MAX_ENTRIES, 100_000)
        self.assertLessEqual(MAX_ENTRIES, 100_000)
        self.assertLess(workspaces.MAX_BYTES, 9007199254740991)


class OneAssignmentOneWorkspace(Workspace):

    def test_the_two_roots_are_siblings_and_never_nested(self):
        """A worker that could write into its own inputs would make the seal
        over them describe a tree that has since changed.

        W15232 review [P1]: there were three. The acquisition-specific one is
        gone with the operations that consumed it."""
        roots = self.workspace()
        self.assertEqual(sorted(roots), ["inputs", "workspace"])
        for name, place in roots.items():
            for other, elsewhere in roots.items():
                if name == other:
                    continue
                with self.subTest(name=name, other=other):
                    self.assertFalse(place.startswith(elsewhere + os.sep))

    def test_two_assignments_share_nothing(self):
        first = self.workspace("assignment-a")
        second = self.workspace("assignment-b")
        for name in ("inputs", "workspace"):
            with self.subTest(name=name):
                self.assertNotEqual(first[name], second[name])
                self.assertFalse(first[name].startswith(second[name] + os.sep))
                self.assertFalse(second[name].startswith(first[name] + os.sep))

    def test_concurrent_assignments_never_share_a_root(self):
        """CONCURRENCY, measured rather than reasoned about.

        The roots are created with `makedirs(exist_ok=True)`, so two callers
        racing on the same parent is the ordinary case rather than the
        exceptional one; what must never happen is two ASSIGNMENTS answering
        with one root.
        """
        # W270664 F2, review 2026-09-26T11:04:20Z: EACH THREAD BRINGS ITS OWN HANDLE.
        #
        # Allocation now asks this manager's journal whether a cleanup, a removal or a
        # custody hold owns these roots, and a SQLite connection belongs to the thread that
        # opened it -- so a worker thread cannot ask through the fixture's main-thread
        # store. The alternatives were measured and rejected: letting allocation skip the
        # question off-thread is the fail-open the review refused, and reopening the
        # database on the worker's behalf cannot be attributed to the connection it
        # produced (descriptor numbers are reused, including across another thread's close).
        # A caller that allocates off-thread holds its own authority, so that is what this
        # case does now. The property under test is unchanged: 24 assignments, 8 threads,
        # and no two answering with one root.
        names = [f"assignment-{index}" for index in range(24)]

        def allocate(assignment):
            beside = ControlStore.open(
                os.path.join(self.root, "control.sqlite3"),
                incarnation="workspaces-1",
                clock=lambda: "2026-08-24T00:00:00.000Z")
            try:
                return assignment_workspace(self.group, self.storage, assignment,
                                            control=beside)
            finally:
                beside.close()

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            answers = list(pool.map(allocate, names))
        for name in ("inputs", "workspace"):
            places = [answer[name] for answer in answers]
            with self.subTest(name=name):
                self.assertEqual(len(set(places)), len(names))

    def test_the_original_shared_group_pattern_is_refused_off_thread(self):
        """THE OLD PATTERN'S COVERAGE, RETAINED AS THE COMPATIBILITY IT NOW IS.

        W270664 F2, review 2026-09-26T11:19:15Z asked for this rather than letting the
        adapted case above quietly replace it. Until allocation participated in the
        exclusion, a worker thread could allocate through this fixture's main-thread store
        and nothing asked the journal anything. It asks now, a SQLite connection belongs to
        the thread that opened it, and the three attempts to reopen that journal on the
        worker's behalf were each defeated by a replaced database -- so the old pattern is
        REFUSED rather than served.

        THIS IS A COMPATIBILITY BREAK AND IT IS DOCUMENTED HERE, at the shape that broke:
        an off-thread caller passes a control it can use on its own thread, exactly as the
        case above does and as the seven tool call sites already do. Nothing is created for
        the assignment it could not ask about.
        """
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            outcome = pool.submit(self._shared_group_allocation, "assignment-shared")
            refusal = outcome.result(10)
        self.assertIsInstance(refusal, ContractRefusal)
        self.assertEqual((refusal.category, refusal.code), ("policy", "denied"))
        self.assertIn("cannot be used from this thread", refusal.message)
        self.assertFalse(os.path.exists(
            os.path.join(self.storage, "assignment-shared")))

    def _shared_group_allocation(self, assignment):
        """Allocate the OLD way -- shared group, this fixture's main-thread store."""
        try:
            return assignment_workspace(self.group, self.storage, assignment)
        except ContractRefusal as refused:
            return refused

    def test_the_same_assignment_asked_twice_gets_the_same_roots(self):
        """Recoverable rather than exclusive: a manager that crashed after
        creating the roots must be able to ask again."""
        self.assertEqual(self.workspace("assignment-r"),
                         self.workspace("assignment-r"))

    def test_storage_this_manager_does_not_own_is_refused(self):
        for what, storage in [("a relative path", "storage"),
                              ("a file", __file__),
                              ("a path that does not exist",
                               os.path.join(self.root, "absent"))]:
            with self.subTest(what=what):
                with self.assertRaises(ContractRefusal):
                    assignment_workspace(self.group, storage, "assignment-x")


class CleanupTouchesOnlyWhatWasCreated(Workspace):

    def test_a_workspace_is_removed_including_its_read_only_trees(self):
        origin = self.origin({"a.txt": b"one"})
        roots = self.workspace()
        self.staged(origin, roots)
        self.assertTrue(discard_workspace(self.storage, "assignment-1", control=self.store))
        self.assertFalse(os.path.exists(os.path.dirname(roots["inputs"])))
        # And the ORIGIN is untouched: cleanup concerns only what this
        # component created.
        self.assertTrue(os.path.exists(os.path.join(origin, "a.txt")))

    def test_removing_what_is_already_gone_is_an_answer_not_a_fault(self):
        self.assertFalse(discard_workspace(self.storage, "never-created", control=self.store))

    def test_cleanup_never_reaches_outside_its_storage(self):
        with self.assertRaises(ContractRefusal):
            discard_workspace(self.storage, "../..", control=self.store)

    def test_execution_cleanup_refuses_a_home_alias_to_a_sibling(self):
        """Containment inside the store is not ownership of this attempt.

        Allocation refuses a symlinked attempt home even when its target is a
        sibling under the same configured store. The narrower destructive
        path must preserve that exact no-alias proof before it thaws or walks
        the name.
        """
        mine = self.workspace("assignment-1")
        sibling = self.workspace("assignment-2")
        sentinel = os.path.join(sibling["workspace"], "sibling.txt")
        with open(sentinel, "w", encoding="utf-8") as writing:
            writing.write("belongs to assignment-2")
        discard_workspace(self.storage, "assignment-1", control=self.store)
        os.symlink(os.path.dirname(sibling["workspace"]),
                   os.path.dirname(mine["workspace"]))

        refused = False
        try:
            discard_execution_roots(self.storage, "assignment-1", control=self.store)
        except ContractRefusal:
            refused = True
        except OSError:
            # A raw filesystem failure after following the alias is not the
            # required fail-closed answer; the survival assertion below keeps
            # the destructive consequence visible too.
            pass

        self.assertTrue(os.path.isfile(sentinel),
                        "execution cleanup entered a sibling attempt's root")
        self.assertTrue(refused, "the aliased attempt home was not refused")

    def test_execution_cleanup_does_not_follow_a_root_replaced_after_proof(
            self):
        """The ownership proof and destructive use are one boundary.

        A static no-link check is not enough when removal later reopens the
        same pathname.  Replacing a proved root with a sibling alias in that
        interval must not let cleanup traverse the sibling; the manager needs
        a descriptor-relative/no-follow use or an equivalent identity hold.
        """
        mine = self.workspace("assignment-1")
        sibling = self.workspace("assignment-2")
        sentinel = os.path.join(sibling["workspace"], "sibling.txt")
        with open(sentinel, "w", encoding="utf-8") as writing:
            writing.write("belongs to assignment-2")
        displaced = mine["workspace"] + ".displaced"
        emptied = workspaces._emptied

        def replace_after_proof(opened):
            emptied(opened)
            place = mine["workspace"]
            if os.path.isdir(place) and not os.path.islink(place):
                os.rename(place, displaced)
                os.symlink(sibling["workspace"], place)

        refused = False
        with mock.patch.object(workspaces, "_emptied",
                               side_effect=replace_after_proof):
            try:
                discard_execution_roots(self.storage, "assignment-1", control=self.store)
            except ContractRefusal:
                refused = True
            except OSError:
                # A raw filesystem error after following the replacement is
                # not the typed, non-destructive refusal required here.
                pass

        self.assertTrue(os.path.isfile(sentinel),
                        "execution cleanup followed a replaced root into a "
                        "sibling attempt")
        self.assertTrue(refused,
                        "the root replacement was not refused before use")

    def test_a_root_replaced_at_the_real_seam_is_a_typed_refusal(self):
        """The reviewer's property, at the seam the descriptor design leaves.

        Their witness injects the replacement through `workspaces._remove`,
        which the corrected removal no longer calls at all -- the identity is
        a descriptor now, so there is no pathname re-open to interpose on.
        The one place a NAME is still used is the final `rmdir`, and a
        replacement there must be a typed refusal rather than a raw
        `ENOTDIR`. This drives it at that seam and asserts both halves of what
        they asked for: the sibling survives, and the ending refuses.
        """
        mine = self.workspace("assignment-1")
        sibling = self.workspace("assignment-2")
        sentinel = os.path.join(sibling["workspace"], "sibling.txt")
        with open(sentinel, "w", encoding="utf-8") as writing:
            writing.write("belongs to assignment-2")
        emptied = workspaces._emptied

        def replace_after_the_walk(opened):
            emptied(opened)
            place = mine["workspace"]
            if os.path.isdir(place) and not os.path.islink(place):
                os.rename(place, place + ".displaced")
                os.symlink(sibling["workspace"], place)

        with mock.patch.object(workspaces, "_emptied",
                               side_effect=replace_after_the_walk):
            with self.assertRaises(ContractRefusal) as caught:
                discard_execution_roots(self.storage, "assignment-1", control=self.store)

        self.assertIn("replaced while its ending", str(caught.exception))
        self.assertTrue(os.path.isfile(sentinel),
                        "execution cleanup reached a sibling attempt")

    def test_execution_cleanup_proves_every_root_before_removing_one(self):
        """One invalid root refuses the whole selective removal up front.

        The review required the home and every surviving execution root to be
        proved before thaw or traversal.  Proving and deleting ``inputs``
        before discovering that ``workspace`` is a sibling alias leaves a
        partial destructive ending whose typed refusal says nothing started.
        """
        mine = self.workspace("assignment-1")
        sibling = self.workspace("assignment-2")
        sentinel = os.path.join(mine["inputs"], "mine.txt")
        with open(sentinel, "w", encoding="utf-8") as writing:
            writing.write("still belongs to assignment-1")
        home = os.path.dirname(mine["workspace"])
        displaced = mine["workspace"] + ".displaced"
        os.chmod(home, 0o700)
        os.rename(mine["workspace"], displaced)
        os.symlink(sibling["workspace"], mine["workspace"])

        with self.assertRaises(ContractRefusal):
            discard_execution_roots(self.storage, "assignment-1", control=self.store)

        self.assertTrue(os.path.isfile(sentinel),
                        "cleanup removed one root before proving the other")


    def test_the_thaw_is_skipped_for_a_directory_this_manager_does_not_own(
            self):
        """W39358, measured against a real daemon before it was written here.

        `_emptied` opened with an UNCONDITIONAL `os.fchmod`, and `chmod` is the
        OWNER's operation. `/output/proposal` is created by the CONTAINER, so
        it is owned by the runtime's fixed uid and this manager is not its
        owner: the first real worker tree this build ever tried to remove died
        `EPERM`, which made every ending after a completed worker turn
        unreachable.

        A directory this manager does not own is not one it may repair and
        does not need to -- `custody.normalize_directory` runs as the owner
        immediately before and grants the workspace GROUP rwx on every object,
        which is the access this walk actually uses.

        THE FOREIGN OWNER IS MODELLED BY MOVING THIS PROCESS'S IDENTITY rather
        than by making a file somebody else owns, which needs a privilege the
        suite must not have. The question `_emptied` asks is "am I the owner",
        and answering it `no` is the whole of the condition.
        """
        mine = self.workspace("assignment-1")
        below = os.path.join(mine["workspace"], "worker-made")
        os.makedirs(below)
        with open(os.path.join(below, "result.txt"), "w",
                  encoding="utf-8") as writing:
            writing.write("what the worker wrote")

        # WHICH DIRECTORY, and not merely how many times. The home's own thaw
        # is a different call site over material this manager plainly owns, so
        # a bare "never called" would be asserting something untrue about the
        # removal as a whole. The inode is what names the subject.
        foreign = os.stat(below).st_ino
        thawed = []
        real = os.fchmod

        def recorded(descriptor, mode):
            thawed.append(os.fstat(descriptor).st_ino)
            return real(descriptor, mode)

        # W257624 R3: THE FOREIGN IDENTITY IS NARROWED TO THE THAW BOUNDARY.
        #
        # This patch used to span the whole act, and the removal guard now reads
        # the deployment's configured store -- which refuses a store this
        # manager does not own, correctly and before `_emptied` is reached. That
        # refusal is production behaviour and is preserved; what was too broad
        # was the fixture. This case's own docstring says the question it asks
        # is `_emptied`'s -- "am I the owner" -- so the identity moves only
        # while the walk is deciding that, and every assertion below is
        # unchanged.
        owner = os.getuid
        foreign_uid = owner() + 1
        inside = {"walk": False}

        def answering():
            return foreign_uid if inside["walk"] else owner()

        real_walk = workspaces._execution_roots_removed

        def walking(*arguments, **operands):
            inside["walk"] = True
            try:
                return real_walk(*arguments, **operands)
            finally:
                inside["walk"] = False

        with mock.patch.object(os, "getuid", side_effect=answering), \
                mock.patch.object(os, "fchmod", side_effect=recorded), \
                mock.patch.object(workspaces, "_execution_roots_removed",
                                  side_effect=walking):
            removed = discard_execution_roots(self.storage, "assignment-1",
                                              control=self.store)

        self.assertNotIn(foreign, thawed,
                         "the walk tried to chmod a directory it does not own")
        self.assertEqual(sorted(removed), ["inputs", "workspace"])
        self.assertFalse(os.path.exists(mine["workspace"]),
                         "the worker's own tree survived the removal")

    def test_a_home_whose_every_directory_is_frozen_is_removed_deepest_first(self):
        """M384981 (W384944 review 2026-10-31T02:51:05Z): the parent is thawed before its child goes.

        A delivery freezes the home and every directory under it (0o555), not only
        the leaves. The removal pass unlinks a child's entry FROM ITS PARENT, so the
        parent has to be writable when the child is removed; the first shape thawed
        each admitted directory only on its own, later turn of the deepest-first pass
        and failed with EACCES at the first nested `rmdir`, leaving a half-emptied,
        still-frozen tree. The sibling's modes and content are untouched.
        """
        kept = self.workspace("assignment-kept")
        going = self.workspace("assignment-going")
        nested = os.path.join(going["inputs"], "deep", "deeper")
        os.makedirs(nested)
        with open(os.path.join(nested, "frozen.txt"), "w", encoding="utf-8") as writing:
            writing.write("a delivered byte")
        with open(os.path.join(kept["inputs"], "kept.txt"), "w", encoding="utf-8") as writing:
            writing.write("a kept byte")
        home = os.path.dirname(going["inputs"])
        for place in (nested, os.path.dirname(nested), going["inputs"], going["workspace"], home,
                      kept["inputs"]):
            os.chmod(place, workspaces.READ_ONLY_DIR)
        self.assertEqual(os.stat(home).st_mode & 0o777, workspaces.READ_ONLY_DIR)

        self.assertTrue(discard_workspace(self.storage, "assignment-going", control=self.store))

        self.assertFalse(os.path.exists(home), "the frozen home was not removed whole")
        self.assertEqual(os.stat(kept["inputs"]).st_mode & 0o777, workspaces.READ_ONLY_DIR)
        self.assertEqual(os.listdir(kept["inputs"]), ["kept.txt"])

    def test_the_thaw_still_happens_on_a_root_this_manager_does_own(self):
        """The other half: an owned directory is repaired, as it always was.

        A root frozen by a delivery is unwritable by design, and removing it
        is this manager's own act over its own material -- so the repair is
        not merely permitted, it is the only way the walk proceeds.
        """
        mine = self.workspace("assignment-1")
        with open(os.path.join(mine["inputs"], "frozen.txt"), "w",
                  encoding="utf-8") as writing:
            writing.write("a delivered byte")
        workspaces._frozen_delivery(mine["inputs"])
        self.assertEqual(os.stat(mine["inputs"]).st_mode & 0o777,
                         workspaces.READ_ONLY_DIR)

        removed = discard_execution_roots(self.storage, "assignment-1", control=self.store)

        self.assertEqual(sorted(removed), ["inputs", "workspace"])
        self.assertFalse(os.path.exists(mine["inputs"]),
                         "a frozen root this manager owns was not removed")


class TheInputRootIsComposedOnceAndThenFrozen(Workspace):
    """W19784, approved 2026-08-26.

    THE DEFECT. `completionManifest` requires the exact full `assignment_ref`
    including the authority generation; `inputManifest` is minted before any
    claim exists and carries none; nothing else inside the execution container
    carried one. So a worker obeying the input contract could not obey the
    output contract, and this manager had no step that put the missing
    document where the worker could read it.

    THE LIFECYCLE IS THE RULE, not a convenience. `input.json` is pre-claim
    evidence whose bytes never change; `assignment.json` is materialized after
    the claim commits; no container observes the root in between; and only
    then is the whole surface exposed read-only.
    """

    def documents(self, **spoiled):
        published = json.loads(VECTORS.read_text(encoding="utf-8"))
        by_schema = {one["document"].get("schema"): one["document"]
                     for one in published["valid"]}
        given = by_schema["baton.worker-manifest/input"]
        assignment = dict(by_schema["baton.worker-manifest/assignment"])
        assignment.update(spoiled)
        assignment.pop("manifest_digest", None)
        assignment["manifest_digest"] = digest(assignment)
        return given, assignment

    def inputs(self):
        return assignment_workspace(
            self.group, self.storage, "assignment-1")["inputs"]

    def owned(self, assignment):
        """The manager's own copy of the identity it is composing for.

        A SEPARATE VALUE rather than a reference into the document under test:
        `compose_input_root` compares the delivered manifest with what the
        manager holds, and a fixture that handed it the same object would be
        comparing a thing with itself.
        """
        return dict(assignment["assignment_ref"])

    def compose(self, inputs, given, delivered, **override):
        # `delivered` rather than `assignment`: the keyword operand under test
        # IS called `assignment`, and a helper whose positional shared the name
        # could not express "compose this document for a DIFFERENT identity",
        # which is the whole point of the override.
        operands = {"assignment": self.owned(delivered),
                    "runtime_attempt_id": delivered["runtime_attempt_id"]}
        operands.update(override)
        return compose_input_root(inputs, given, delivered, **operands)

    def bytes_under(self, root):
        found = {}
        for name in os.listdir(root):
            with open(os.path.join(root, name), "rb") as one:
                found[name] = one.read()
        return found

    def test_both_documents_land_at_their_fixed_names(self):
        inputs = self.inputs()
        given, assignment = self.documents()
        written = self.compose(inputs, given, assignment)
        self.assertEqual(
            [os.path.basename(one) for one in written],
            [INPUT_MANIFEST, ASSIGNMENT_MANIFEST])
        self.assertEqual(sorted(os.listdir(inputs)),
                         sorted([INPUT_MANIFEST, ASSIGNMENT_MANIFEST]))
        for place in written:
            with open(place, encoding="utf-8") as one:
                self.assertIn("schema", json.load(one))

    def test_a_composed_document_is_evidence_rather_than_scratch(self):
        """The mode says on disk what the contract says in prose. A read-only
        bind protects the CONTAINER's view; it does not protect the host copy
        from this manager's own later mistake."""
        inputs = self.inputs()
        for place in self.compose(inputs, *self.documents()):
            with self.subTest(place=os.path.basename(place)):
                self.assertEqual(os.stat(place).st_mode & 0o777,
                                 READ_ONLY_FILE)

    def test_a_mis_composed_pair_writes_NOTHING(self):
        """Two documents that are not one delivery must never exist together on
        disk. A mount is not the last chance to notice -- it is the first
        moment it is too late, because a worker may already have read them."""
        inputs = self.inputs()
        other = "sha256:" + "f" * 64
        for what, spoiled in (
                ("another Work",
                 {"assignment_ref": {
                     "work_ref": {"authority_uuid": "f" * 32,
                                  "work_id": "ffffffff-W9"},
                     "participant": "baton.claude", "generation": 3}}),
                ("another input manifest", {"input_manifest_digest": other}),
                ("another policy", {"policy_digest": other}),
                ("another runtime profile",
                 {"runtime_profile_digest": other})):
            with self.subTest(what=what):
                given, assignment = self.documents(**spoiled)
                with self.assertRaises(ContractRefusal):
                    self.compose(inputs, given, assignment)
                self.assertEqual(os.listdir(inputs), [],
                                 "a refused composition left a document "
                                 "behind")

    def test_the_root_is_composed_once(self):
        """Rewriting `input.json` after a claim was made against it would
        change the evidence the result is measured by; replacing
        `assignment.json` would move an identity a running worker may already
        have copied into a durable envelope."""
        inputs = self.inputs()
        given, assignment = self.documents()
        self.compose(inputs, given, assignment)
        before = self.bytes_under(inputs)
        with self.assertRaises(ContractRefusal) as caught:
            self.compose(inputs, given, assignment)
        self.assertEqual(caught.exception.code, "path")
        after = self.bytes_under(inputs)
        self.assertEqual(before, after)

    def test_a_half_composed_root_is_refused_rather_than_completed(self):
        """The interrupted case, and it is NOT repaired here. A manager that
        finished somebody else's half-composition would be asserting that the
        document already on disk is the one this pair belongs to, which is
        exactly the question `check_input_pair` exists to answer."""
        inputs = self.inputs()
        given, assignment = self.documents()
        with open(os.path.join(inputs, INPUT_MANIFEST), "w") as handle:
            handle.write("{}")
        with self.assertRaises(ContractRefusal):
            self.compose(inputs, given, assignment)
        self.assertEqual(os.listdir(inputs), [INPUT_MANIFEST])

    def test_no_partial_document_survives_under_a_final_name(self):
        """Publication is atomic: a half-written protocol document under its
        final name is indistinguishable from a complete one, and this root is
        handed to a container that reads exactly these two names."""
        inputs = self.inputs()
        for place in self.compose(inputs, *self.documents()):
            with open(place, "rb") as one:
                json.loads(one.read().decode("utf-8"))
        self.assertFalse([name for name in os.listdir(inputs)
                          if durable.is_staging(name)])

    def test_an_interrupted_write_publishes_no_protocol_document(self):
        """A half-written protocol document under its final name is
        indistinguishable from a complete one, and this root is about to be
        handed to a container that reads exactly these two names. So the bytes
        become visible under the final name only once they are all there."""
        inputs = self.inputs()
        real = workspaces.os.write

        def stops(handle, payload):
            real(handle, payload[:1])
            raise OSError(28, "no space left on device")

        workspaces.os.write = stops
        self.addCleanup(setattr, workspaces.os, "write", real)
        with self.assertRaises(OSError):
            self.compose(inputs, *self.documents())
        self.assertEqual(
            [name for name in os.listdir(inputs)
             if not durable.is_staging(name)], [],
            "an interrupted write left a document under its final name")

    def test_a_root_this_manager_did_not_allocate_is_refused(self):
        """A refusal rather than an `OSError` out of `os.open`. This boundary's
        contract is to refuse what it cannot do; a caller that received a raw
        errno would be reading this manager's implementation."""
        for what, place in (
                ("a root that does not exist",
                 os.path.join(self.storage, "never-allocated", "inputs")),
                ("a root that is a file", self.a_file())):
            with self.subTest(what=what):
                with self.assertRaises(ContractRefusal) as caught:
                    self.compose(place, *self.documents())
                self.assertEqual(caught.exception.category, "integrity")

    def a_file(self):
        place = os.path.join(self.storage, "not-a-directory")
        with open(place, "w") as handle:
            handle.write("x")
        return place

    def test_a_self_consistent_pair_for_another_delivery_writes_NOTHING(self):
        """W19784 review [P0]. THE PAIR RULE IS NOT AN AUTHORIZATION.

        Every document below is internally valid and the two agree with each
        other perfectly -- `check_input_pair` accepts them. What they are not
        is the delivery THIS manager is composing a root for. A superseded
        generation, another participant, another Work, another runtime
        attempt: each agrees with itself, and each would have been written,
        mounted, and caught only at the freeze, after the agent had already
        run against material nothing authorized.
        """
        inputs = self.inputs()
        given, assignment = self.documents()
        mine = self.owned(assignment)
        for what, override in (
                ("a superseded generation",
                 {"assignment": dict(mine, generation=mine["generation"] + 1)}),
                ("another participant",
                 {"assignment": dict(mine, participant="baton.someone")}),
                ("another Work",
                 {"assignment": dict(mine, work_ref={
                     "authority_uuid": "f" * 32, "work_id": "ffffffff-W9"})}),
                ("another runtime attempt",
                 {"runtime_attempt_id": "attempt-99"})):
            with self.subTest(what=what):
                with self.assertRaises(ContractRefusal) as caught:
                    self.compose(inputs, given, assignment, **override)
                self.assertIn(caught.exception.category,
                              ("stale-assignment", "runtime-observation"))
                self.assertEqual(os.listdir(inputs), [],
                                 "an unauthorized pair reached the disk")

    def test_the_composed_root_reads_back_as_the_pair_that_was_written(self):
        """The launch path proves the root off DISK, because what a runtime
        mounts is the disk rather than a value threaded down from whoever
        composed it."""
        inputs = self.inputs()
        given, assignment = self.documents()
        self.compose(inputs, given, assignment)
        back_input, back_assignment = read_input_root(inputs)
        self.assertEqual(back_input["manifest_digest"],
                         given["manifest_digest"])
        self.assertEqual(back_assignment["assignment_ref"],
                         assignment["assignment_ref"])

    def test_a_root_edited_after_composition_does_not_read_back_clean(self):
        """WHY THE READ REVALIDATES. Composition proved the pair; the disk is
        not the composition. A root whose assignment document was replaced
        after the fact -- same identity, minted against a DIFFERENT input
        manifest -- is a delivery no longer describing the material beside it,
        and the launch path reads the disk rather than a value threaded down
        from whoever composed it."""
        inputs = self.inputs()
        given, assignment = self.documents()
        self.compose(inputs, given, assignment)
        replaced = dict(assignment,
                        input_manifest_digest="sha256:" + "e" * 64)
        replaced.pop("manifest_digest", None)
        replaced["manifest_digest"] = digest(replaced)
        place = os.path.join(inputs, ASSIGNMENT_MANIFEST)
        os.chmod(place, 0o600)
        with open(place, "w", encoding="utf-8") as handle:
            json.dump(replaced, handle)
        with self.assertRaises(ContractRefusal) as caught:
            read_input_root(inputs)
        self.assertEqual(caught.exception.code, "digest")

    def test_a_root_that_is_not_a_composed_pair_cannot_be_read_back(self):
        inputs = self.inputs()
        given, assignment = self.documents()
        def wrote(**named):
            # Closed handles. The review flagged three leaking here: a
            # `ResourceWarning` in a suite about filesystem boundaries is
            # noise in exactly the place a real handle leak would show.
            for name, payload in named.items():
                with open(os.path.join(inputs, name), "w",
                          encoding="utf-8") as handle:
                    handle.write(payload)

        for what, prepare in (
                ("nothing composed yet", lambda: None),
                ("only the input side",
                 lambda: wrote(**{INPUT_MANIFEST: json.dumps(given)})),
                ("a document that is not a document",
                 lambda: wrote(**{INPUT_MANIFEST: "{oops",
                                  ASSIGNMENT_MANIFEST: "{oops"}))):
            with self.subTest(what=what):
                for name in os.listdir(inputs):
                    os.chmod(os.path.join(inputs, name), 0o600)
                    os.unlink(os.path.join(inputs, name))
                prepare()
                with self.assertRaises(ContractRefusal):
                    read_input_root(inputs)

    def test_the_generation_reaches_the_root_and_the_input_side_has_none(self):
        """The member the whole Work is about, observed where it lands."""
        inputs = self.inputs()
        self.compose(inputs, *self.documents())
        with open(os.path.join(inputs, ASSIGNMENT_MANIFEST)) as one:
            delivered = json.load(one)
        with open(os.path.join(inputs, INPUT_MANIFEST)) as one:
            staged = json.load(one)
        self.assertIn("generation", delivered["assignment_ref"])
        self.assertNotIn("assignment_ref", staged)




class TheCopyIsTheMeasurement(Workspace):
    """W26283: `copied_manifest` measures and copies in ONE no-follow pass.

    The defect this exists for was real and was driven before it was fixed:
    W6634's staging measured with `directory_manifest` -- which descends by
    opened directory identity and refuses links -- and then copied by
    REOPENING each path with a plain `open`, resolving every component a second
    time. That put material from outside the tree into manager custody, and one
    `mkfifo` blocked the copy forever.
    """

    def into(self, name="custody"):
        return os.path.join(self.root, name)

    def test_the_copy_answers_what_a_fresh_measurement_of_it_answers(self):
        """The one pass and the two passes agree, or the manifest describes
        something other than what was written."""
        place = self.origin({"a.txt": b"one", "deep/b.txt": b"two"})
        into = self.into()
        written = workspaces.copied_manifest(place, into)
        self.assertEqual(written, workspaces.directory_manifest(into))
        self.assertEqual(written["entry_count"], 2)
        self.assertEqual(written["total_bytes"], 6)
        with open(os.path.join(into, "deep", "b.txt"), "rb") as reading:
            self.assertEqual(reading.read(), b"two")

    def test_a_symbolic_link_is_refused_where_it_is_found(self):
        place = self.origin({"a.txt": b"one"})
        os.symlink("/etc/hostname", os.path.join(place, "link"))
        with self.assertRaises(ContractRefusal) as caught:
            workspaces.copied_manifest(place, self.into())
        self.assertIn("symbolic link", str(caught.exception))

    def test_a_directory_replaced_by_a_link_after_listing_is_not_entered(self):
        """THE HARM, at this boundary. A path-based copy resolves the whole
        string again, so an ancestor that became a link is a door out of the
        tree; this descends through the descriptor it opened."""
        place = self.origin({"deep/a.txt": b"legitimate"})
        outside = os.path.join(self.root, "elsewhere")
        os.makedirs(outside)
        with open(os.path.join(outside, "a.txt"), "wb") as handle:
            handle.write(b"HOST MATERIAL")
        os.rename(os.path.join(place, "deep"),
                  os.path.join(self.root, "deep-real"))
        os.symlink(outside, os.path.join(place, "deep"))
        into = self.into()
        with self.assertRaises(ContractRefusal):
            workspaces.copied_manifest(place, into)
        self.assertFalse(os.path.exists(os.path.join(into, "deep", "a.txt")))

    def test_a_named_pipe_is_refused_rather_than_opened(self):
        """A plain `open` on a FIFO blocks until somebody writes. The walk
        refuses a non-regular file where it lists it, so the open never
        happens -- and this case returning at all is half of what it
        asserts."""
        place = self.origin({"a.txt": b"one"})
        os.mkfifo(os.path.join(place, "pipe"))
        with self.assertRaises(ContractRefusal) as caught:
            workspaces.copied_manifest(place, self.into())
        self.assertIn("neither a regular file nor a directory",
                      str(caught.exception))

    def test_a_file_replaced_by_a_pipe_after_listing_does_not_block(self):
        """THE INTERVAL the case above does NOT establish.

        Review [P1]: creating the FIFO before the walk lists it proves only
        that the walk refuses what it SEES. The dangerous window is between the
        entry being accepted as a regular file and its name being opened --
        worker-owned storage, so the replacement is the worker's to make. A
        blocking open there never reaches the descriptor-level refusal, and the
        manager waits for a writer that never comes.

        The real walk runs; only the yield boundary is interposed on, so the
        entry really was accepted as a regular file by the code under test.
        The parent directory descriptor is unchanged by the replacement, which
        is what puts the FIFO exactly where the open will land.

        BOUNDED, because a regression here is a HANG rather than a failure, and
        a hanging case takes the whole gate with it. The alarm raises out of
        the blocked syscall, so this fails in three seconds instead of never.
        """
        place = self.origin({"answer.txt": b"regular when listed"})
        original = workspaces._walk

        def racing(real, what):
            for found, relative in original(real, what):
                if relative == "answer.txt":
                    os.unlink(os.path.join(real, relative))
                    os.mkfifo(os.path.join(real, relative))
                yield found, relative

        def ring(_number, _frame):
            raise TimeoutError("the post-listing FIFO blocked the open")

        workspaces._walk = racing
        previous = signal.signal(signal.SIGALRM, ring)
        signal.alarm(3)
        try:
            with self.assertRaises(ContractRefusal) as caught:
                workspaces.copied_manifest(place, self.into())
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous)
            workspaces._walk = original
        # The DESCRIPTOR's answer, which is the one the race cannot change.
        self.assertIn("is not a regular file", str(caught.exception))
        self.assertFalse(os.path.exists(
            os.path.join(self.into(), "answer.txt")))

    def test_a_destination_that_is_a_link_is_not_written_through(self):
        """The copy makes bytes the caller's OWN, so a link left at a
        destination name must not become the thing written to."""
        place = self.origin({"a.txt": b"one"})
        target = os.path.join(self.root, "elsewhere.txt")
        with open(target, "wb") as handle:
            handle.write(b"UNTOUCHED")
        into = self.into()
        os.makedirs(into)
        os.symlink(target, os.path.join(into, "a.txt"))
        with self.assertRaises(OSError):
            workspaces.copied_manifest(place, into)
        with open(target, "rb") as reading:
            self.assertEqual(reading.read(), b"UNTOUCHED")

    def test_a_declared_ceiling_refuses_as_a_limit_not_as_a_denial(self):
        """TWO CEILINGS, TWO REFUSALS. This module's own MAX_* are policy --
        what this build will handle at all. A caller's ceiling is part of a
        delivery's declared contract, and exceeding it is an integrity failure
        of that delivery. Callers already depend on which one they get."""
        place = self.origin({"a.txt": b"one", "b.txt": b"two"})
        with self.assertRaises(ContractRefusal) as caught:
            workspaces.copied_manifest(place, self.into(), max_entries=1)
        self.assertEqual(caught.exception.category, "integrity")
        self.assertEqual(caught.exception.code, "limit")
        with self.assertRaises(ContractRefusal) as caught:
            workspaces.copied_manifest(place, self.into("c2"), max_bytes=3)
        self.assertEqual(caught.exception.code, "limit")

    def test_a_ceiling_stops_the_pass_rather_than_the_whole_tree(self):
        """Enforced AS THE WALK RUNS. A tree copied whole and refused
        afterwards has already written every byte it was refused for."""
        place = self.origin({f"{index:03d}.txt": b"x" * 10
                             for index in range(20)})
        into = self.into()
        with self.assertRaises(ContractRefusal):
            workspaces.copied_manifest(place, into, max_entries=5)
        written = sum(len(files) for _b, _d, files in os.walk(into))
        self.assertLessEqual(written, 5)
        self.assertLess(written, 20)

    def test_the_caller_rule_runs_before_the_write_and_refusing_writes_none(
            self):
        """`admits` exists so a caller's own content rule runs at the one
        moment the content is in hand -- and refusing means the bytes never
        became the caller's, rather than being taken and then objected to."""
        place = self.origin({"a.txt": b"harmless", "b.txt": b"FORBIDDEN"})
        into = self.into()
        seen = []

        def admits(relative, content):
            seen.append(relative)
            if b"FORBIDDEN" in content:
                raise ContractRefusal("policy", "denied", "not this one")

        with self.assertRaises(ContractRefusal):
            workspaces.copied_manifest(place, into, admits=admits)
        self.assertIn("b.txt", seen)
        self.assertFalse(os.path.exists(os.path.join(into, "b.txt")))

    def test_a_hard_link_is_refused(self):
        """A second name for one inode delivers content the caller was never
        given, with nothing on the directory entry to see."""
        place = self.origin({"a.txt": b"one"})
        outside = os.path.join(self.root, "outside.txt")
        with open(outside, "wb") as handle:
            handle.write(b"HOST MATERIAL")
        os.link(outside, os.path.join(place, "linked.txt"))
        with self.assertRaises(ContractRefusal) as caught:
            workspaces.copied_manifest(place, self.into())
        self.assertIn("hard link", str(caught.exception))

    def test_an_entry_already_at_the_destination_refuses(self):
        """`O_EXCL`, and the reason is ownership rather than tidiness.

        This pass is what makes bytes the caller's own, so every entry it
        writes must be one it CREATED. A destination file already there is
        somebody else's -- an interrupted attempt's prefix, or another writer
        -- and overwriting it would publish a tree assembled from two passes.
        Callers clear custody first; this refuses if that did not happen.
        """
        place = self.origin({"a.txt": b"one"})
        into = self.into()
        os.makedirs(into)
        with open(os.path.join(into, "a.txt"), "wb") as handle:
            handle.write(b"SOMEBODY ELSE'S")
        with self.assertRaises(OSError):
            workspaces.copied_manifest(place, into)
        with open(os.path.join(into, "a.txt"), "rb") as reading:
            self.assertEqual(reading.read(), b"SOMEBODY ELSE'S")

    def test_this_builds_own_ceilings_refuse_as_policy(self):
        """The OTHER half of the two-ceilings rule.

        `MAX_ENTRIES` and `MAX_BYTES` are what this build will handle at all,
        whoever asked, and they refuse as `policy/denied` rather than as a
        delivery's integrity failure. Driven by lowering the module's own
        constants, because a case that wrote a hundred thousand files would
        be a case nobody runs.
        """
        place = self.origin({"a.txt": b"one", "b.txt": b"two"})
        original_entries = workspaces.MAX_ENTRIES
        original_bytes = workspaces.MAX_BYTES
        try:
            workspaces.MAX_ENTRIES = 1
            with self.assertRaises(ContractRefusal) as caught:
                workspaces.copied_manifest(place, self.into())
            self.assertEqual(caught.exception.category, "policy")
            self.assertEqual(caught.exception.code, "denied")
            workspaces.MAX_ENTRIES = original_entries
            workspaces.MAX_BYTES = 3
            with self.assertRaises(ContractRefusal) as caught:
                workspaces.copied_manifest(place, self.into("c2"))
            self.assertEqual(caught.exception.category, "policy")
        finally:
            workspaces.MAX_ENTRIES = original_entries
            workspaces.MAX_BYTES = original_bytes

    def test_an_empty_tree_copies_to_an_empty_manifest(self):
        place = self.origin({})
        into = self.into()
        written = workspaces.copied_manifest(place, into)
        self.assertEqual(written["entry_count"], 0)
        self.assertEqual(written["total_bytes"], 0)
        self.assertTrue(os.path.isdir(into))




class ACeilingBoundsTheWorkItRefuses(Workspace):
    """W26283 re-review [P1]: a guard AFTER an unbounded operation is not a
    bound on that operation.

    Both ceilings were checked on a file this component had already read
    whole. The entry ceiling therefore opened and held the very file it exists
    to refuse, and the byte ceiling was worse than late: `_read_exactly` took
    one `fstat` size and then read to EOF, and the size of a worker-controlled
    regular file is a fact about the instant it was taken. A worker that keeps
    appending to a file this manager is reading never reaches EOF, so the
    refusal is not merely late -- it is never reached at all, and the process
    grows for as long as the worker cares to write.

    The corrected order is: the entry ceilings answer with nothing opened, and
    the read is handed the SMALLER remaining global/declared allowance and
    takes at most that plus one byte. One byte past the line is what proves
    the line was crossed; anything further is work the crossing already made
    pointless.

    The growth cases BOUND THEMSELVES WITH AN ALARM for the same reason the
    post-listing FIFO case does: a regression here is a hang rather than a
    failure, and a hanging case takes the whole gate with it -- and an alarm
    is also what keeps the matching mutation measurable instead of stalling
    the harness.
    """

    def into(self, name="custody"):
        return os.path.join(self.root, name)

    def _recording(self):
        """Every file this component actually OPENS, in walk order."""
        original = workspaces._read_exactly
        read = []

        def observed(place, relative, what, **rest):
            read.append(relative)
            return original(place, relative, what, **rest)

        workspaces._read_exactly = observed
        self.addCleanup(setattr, workspaces, "_read_exactly", original)
        return read

    def _endlessly_growing(self, path):
        """The `os` THIS MODULE sees, over a file a worker never stops writing.

        The file grows after `fstat` returns and after every read, so the size
        this component measured is true when it is taken and false one
        instruction later -- which is the whole of the race. A reader with no
        bound of its own never reaches the end of this file.

        The interposition replaces the module's own `os` NAME rather than
        patching the `os` module itself, so nothing outside the component
        under test reads a different filesystem for the duration.
        """
        module = workspaces.os
        counted = []

        def grow():
            with open(path, "ab") as appending:
                appending.write(b"x" * 64)

        class Growing:

            def __getattr__(self, name):
                return getattr(module, name)

            def fstat(self, descriptor):
                stated = module.fstat(descriptor)
                grow()
                return stated

            def read(self, descriptor, amount):
                piece = module.read(descriptor, amount)
                counted.append(len(piece))
                grow()
                return piece

        workspaces.os = Growing()
        self.addCleanup(setattr, workspaces, "os", module)
        return counted

    def _lowered(self, **ceilings):
        for name, value in ceilings.items():
            self.addCleanup(setattr, workspaces, name,
                            getattr(workspaces, name))
            setattr(workspaces, name, value)

    def _within(self, seconds, complaint):
        """The case fails in `seconds` rather than hanging the gate."""
        def ring(_number, _frame):
            raise TimeoutError(complaint)

        previous = signal.signal(signal.SIGALRM, ring)
        signal.alarm(seconds)
        self.addCleanup(signal.signal, signal.SIGALRM, previous)
        self.addCleanup(signal.alarm, 0)

    def test_the_file_that_crosses_a_declared_entry_ceiling_is_never_read(self):
        """The over-limit file is not opened, not read and not held.

        Reading it first spends exactly the work and memory the ceiling exists
        to decline, on material a worker chose the size of.
        """
        place = self.origin({"a.txt": b"one", "b.txt": b"two"})
        read = self._recording()
        with self.assertRaises(ContractRefusal) as caught:
            workspaces.copied_manifest(place, self.into(), max_entries=1)
        self.assertEqual(read, ["a.txt"])
        self.assertEqual((caught.exception.category, caught.exception.code),
                         ("integrity", "limit"))

    def test_the_file_that_crosses_this_builds_entry_ceiling_is_never_read(
            self):
        """The same order for the POLICY ceiling, and the same taxonomy."""
        place = self.origin({"a.txt": b"one", "b.txt": b"two"})
        self._lowered(MAX_ENTRIES=1)
        read = self._recording()
        with self.assertRaises(ContractRefusal) as caught:
            workspaces.copied_manifest(place, self.into())
        self.assertEqual(read, ["a.txt"])
        self.assertEqual((caught.exception.category, caught.exception.code),
                         ("policy", "denied"))

    def test_the_measuring_pass_also_refuses_before_it_reads(self):
        """`directory_manifest` measures worker-controlled trees too.

        It had the same late check, one function above the copy, so fixing
        only the copy would leave the identical defect on the path that
        measures a delivered input root.
        """
        place = self.origin({"a.txt": b"one", "b.txt": b"two"})
        self._lowered(MAX_ENTRIES=1)
        read = self._recording()
        with self.assertRaises(ContractRefusal) as caught:
            directory_manifest(place)
        self.assertEqual(read, ["a.txt"])
        self.assertEqual((caught.exception.category, caught.exception.code),
                         ("policy", "denied"))

    def test_a_file_that_never_stops_growing_cannot_outrun_the_byte_ceiling(
            self):
        """The `fstat` size is an observation, and the read needs a BOUND.

        Unbounded, this case does not finish: the worker appends faster than
        the ceiling is consulted, so the refusal below is never reached and
        the bytes accumulate for as long as the writer continues.
        """
        place = self.origin({"answer.txt": b"x"})
        counted = self._endlessly_growing(os.path.join(place, "answer.txt"))
        self._lowered(MAX_BYTES=8)
        self._within(3, "the unbounded read never reached the byte ceiling")
        with self.assertRaises(ContractRefusal) as caught:
            workspaces.copied_manifest(place, self.into())
        self.assertEqual((caught.exception.category, caught.exception.code),
                         ("policy", "denied"))
        # THE CEILING PLUS ONE BYTE, which is what proves it was crossed.
        self.assertLessEqual(sum(counted), 9)

    def test_a_declared_ceiling_bounds_the_read_it_is_smaller_than(self):
        """The allowance is the SMALLER of the two remaining ones.

        A read bounded by only the global ceiling is unbounded with respect to
        a delivery that declared far less.
        """
        place = self.origin({"answer.txt": b"x"})
        counted = self._endlessly_growing(os.path.join(place, "answer.txt"))
        self._within(3, "the unbounded read never reached the declared limit")
        with self.assertRaises(ContractRefusal) as caught:
            workspaces.copied_manifest(place, self.into(), max_bytes=2)
        self.assertEqual((caught.exception.category, caught.exception.code),
                         ("integrity", "limit"))
        self.assertLessEqual(sum(counted), 3)

    def test_the_measuring_pass_is_bounded_by_the_same_allowance(self):
        place = self.origin({"answer.txt": b"x"})
        counted = self._endlessly_growing(os.path.join(place, "answer.txt"))
        self._lowered(MAX_BYTES=8)
        self._within(3, "the unbounded measurement never reached the ceiling")
        with self.assertRaises(ContractRefusal) as caught:
            directory_manifest(place)
        self.assertEqual((caught.exception.category, caught.exception.code),
                         ("policy", "denied"))
        self.assertLessEqual(sum(counted), 9)

    def test_an_equal_byte_crossing_still_answers_as_policy(self):
        """Precedence is preserved by the correction rather than reordered.

        What this build will not do at all is decided before what this
        delivery was allowed, so an equal crossing is `policy/denied` and
        callers that depend on the distinction still get the same answer.
        """
        place = self.origin({"a.txt": b"onetwothree"})
        self._lowered(MAX_BYTES=4)
        with self.assertRaises(ContractRefusal) as caught:
            workspaces.copied_manifest(place, self.into(), max_bytes=4)
        self.assertEqual((caught.exception.category, caught.exception.code),
                         ("policy", "denied"))

    def test_an_equal_entry_crossing_still_answers_as_policy(self):
        """The same precedence on the ceiling that now runs before the read.

        Two files and both ceilings at one, so the SECOND entry crosses each
        of them at the same moment and only the order decides the answer.
        """
        place = self.origin({"a.txt": b"one", "b.txt": b"two"})
        self._lowered(MAX_ENTRIES=1)
        read = self._recording()
        with self.assertRaises(ContractRefusal) as caught:
            workspaces.copied_manifest(place, self.into(), max_entries=1)
        self.assertEqual(read, ["a.txt"])
        self.assertEqual((caught.exception.category, caught.exception.code),
                         ("policy", "denied"))


class TheComponentIsOnThePublicSurface(Workspace):

    def test_every_operation_this_cut_adds_is_exported(self):
        for name in workspaces.__all__:
            with self.subTest(name=name):
                self.assertTrue(hasattr(workspaces, name))


class TheCoreManagerDoesNotAcquireSources(Workspace):
    """W15232, and the whole point of this Work.

    The 2026-08-25 ruling removed source ACQUISITION from the core Worker
    Manager: it receives an already staged read-only directory and its generic
    integrity envelope, and it does not understand where the bytes came from or
    choose an operation to fetch them.

    W6631's `GitPort`, `materialize_git_source` and
    `materialize_directory_source` performed exactly that duty here. They are
    gone rather than re-homed, because the assignment permits re-homing only
    behind an ALREADY PINNED stager or driver owner and there is none -- the
    ledger has no such Work and the records name no such boundary. Inventing
    one to keep the code would have been the second acquisition contract this
    Work exists to avoid.

    The cases they had are gone with them: a test of behaviour that no longer
    exists asserts nothing. What replaces them is this -- the ABSENCE, stated
    so that re-adding an acquisition operation to this manager has to fail
    here first.
    """

    def test_no_acquisition_operation_survives_on_the_manager(self):
        import baton_v12.worker_manager as manager
        for name in ("GitPort", "materialize_git_source",
                     "materialize_directory_source"):
            with self.subTest(name=name):
                self.assertNotIn(name, workspaces.__all__)
                self.assertFalse(hasattr(workspaces, name),
                                 f"{name} is still on the workspace module")
                self.assertNotIn(name, manager.__all__)
                self.assertFalse(hasattr(manager, name),
                                 f"{name} is still on the manager package")

    def test_no_acquisition_descriptor_is_interpreted_here(self):
        """The other half, and the one a re-added helper would trip.

        An operation could be spelled differently and still READ a `gitSource`
        or `directorySource` -- which is the coupling that made W14251's
        neutral schema refuse every request through this module. The module
        names neither definition now, and nothing in it reaches the fragment
        validator that would.
        """
        import ast
        import inspect
        # THE CODE, NOT THE PROSE. My first version read the raw source and
        # failed on the module's own comment explaining why these names are
        # gone -- a case that cannot tell an explanation from a use is a case
        # that punishes writing the explanation down.
        tree = ast.parse(inspect.getsource(workspaces))
        reached = {node.id for node in ast.walk(tree)
                   if isinstance(node, ast.Name)}
        reached |= {node.attr for node in ast.walk(tree)
                    if isinstance(node, ast.Attribute)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and type(node.value) is str:
                # A definition NAME reaching the fragment validator is a
                # string operand, so string literals count -- except the ones
                # that are documentation, which `ast` hands back as the body's
                # first statement rather than as an expression operand.
                continue
        for named in ("gitSource", "directorySource", "validate_fragment",
                      "check_content_manifest"):
            with self.subTest(named=named):
                self.assertNotIn(named, reached)
        # And no string operand names a removed definition either.
        literals = {node.value for node in ast.walk(tree)
                    if isinstance(node, ast.Constant)
                    and type(node.value) is str}
        self.assertEqual(
            sorted(literals & {"gitSource", "directorySource"}), [],
            "an acquisition definition is still named as an operand")

    def test_no_surface_still_describes_the_acquisition_specific_root(self):
        """W15232 review [P2], and the second time this campaign that I
        corrected code and left the prose beside it describing what was
        removed. A reader -- and a generated test description -- sees the old
        ownership after the executable boundary was corrected.

        Checked as a STRING OPERAND rather than as a word, which is the
        distinction that matters: a root name is a literal these modules act
        on, while an explanation of why that root is gone is prose which
        should be free to say so. An earlier attempt at this kind of case
        failed on the module's own comment, punishing the explanation it
        wanted written down.
        """
        import ast
        import inspect
        from baton_v12.worker_manager import oci
        removed = "git"
        for named, module in (("workspaces", workspaces), ("oci", oci)):
            tree = ast.parse(inspect.getsource(module))
            literals = {node.value for node in ast.walk(tree)
                        if isinstance(node, ast.Constant)
                        and type(node.value) is str}
            with self.subTest(module=named):
                self.assertNotIn(
                    removed, literals,
                    f"{named} still names the acquisition-specific root as an "
                    f"operand")
        self.assertEqual(oci.ROOT_NAMES, ("inputs", "workspace"))

    def test_the_generic_duties_this_manager_keeps_are_still_here(self):
        """Removal, not amputation. Assignment-private paths, the measured
        manifest over an already staged tree, and cleanup are the manager's
        own and say nothing about where bytes came from."""
        for name in ("assignment_workspace", "compose_input_root",
                     "directory_manifest", "discard_workspace"):
            with self.subTest(name=name):
                self.assertIn(name, workspaces.__all__)
                self.assertTrue(callable(getattr(workspaces, name)))

    def test_no_git_metadata_root_survives_the_acquisition_cut(self):
        """A retained helper cannot keep provisioning an acquisition-specific
        root after the core manager has stopped understanding Git."""
        roots = self.workspace("artifact-neutral")
        self.assertEqual(sorted(roots), ["inputs", "workspace"])
        self.assertFalse(os.path.exists(os.path.join(
            self.storage, "artifact-neutral", "git")))


if __name__ == "__main__":
    unittest.main()


class InitialStableLineAccess(unittest.TestCase):
    """W194457: access established AT CREATION, and integrity proved apart.

    WHAT SUPERSEDED WHAT. W106896 provisioned one initially materialized tree
    by holding a no-follow descriptor for every entry and then `fchown`/`fchmod`
    -ing each one. The owner's 2026-09-17 ruling removes that permission-only
    whole-tree pass: under a shared execution identity the tree already belongs
    to the identity that will use it, so the ROOT's group and mode are the whole
    of the permission work.

    WHAT IS KEPT. Every constraint that used to ride along with that pass --
    hardlinked files, special files, the entry/byte/depth ceilings, a foreign
    owner, the canonical root, the pin -- is still enforced, by
    `prove_line_integrity`, which performs NO permission act and is bounded by
    depth rather than by entry count. The superseded expectations are the
    per-entry MODES, and only those.
    """

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = pathlib.Path(self.temporary.name)
        self.line = self.root / "checkout"
        self.line.mkdir(mode=0o700)
        self.gid = os.getgid()
        self.pin = (self.line.stat().st_dev, self.line.stat().st_ino)
        self.identity = workspaces.WorkspaceIdentity(
            os.geteuid(), self.gid, workspaces._MINT)
        workspaces.PERMISSION_ACTS.update(chown=0, chmod=0)

    def prove(self, identity=None):
        return workspaces.prove_line_integrity(
            str(self.line), self.pin, identity or self.identity)

    def establish(self, identity=None):
        return workspaces.establish_line_access(
            str(self.line), self.pin, identity or self.identity)

    def acts(self):
        return dict(workspaces.PERMISSION_ACTS)

    @contextlib.contextmanager
    def watching_permission_syscalls(self):
        """COUNT WHAT THE KERNEL IS ASKED, not what the product says it asked.

        Review 2026-09-17T12-47-56Z finding 3: asserting `PERMISSION_ACTS`
        alone would miss a chmod or a chown added beside the counter rather
        than through it -- and the M3 reversal probe incremented the counter
        without restoring a syscall, so its kill did not cover that blind spot.
        These wrap `os.fchown`, `os.fchmod`, `os.chown` and `os.chmod` in the
        module under test and record every call.
        """
        observed = {"fchown": [], "fchmod": [], "chown": [], "chmod": []}
        originals = {name: getattr(workspaces.os, name) for name in observed}

        def watcher(name):
            def called(*operands, **named):
                observed[name].append(operands)
                return originals[name](*operands, **named)
            return called

        patches = [mock.patch.object(workspaces.os, name, watcher(name))
                   for name in observed]
        for one in patches:
            one.start()
        try:
            yield observed
        finally:
            for one in reversed(patches):
                one.stop()

    def syscall_total(self, observed):
        return sum(len(one) for one in observed.values())

    def test_a_shared_identity_is_MINTED_and_never_root(self):
        """The `WorkspaceGroup` shape, for the same reason: a pair a caller can
        construct is a pair a caller chose."""
        with self.assertRaisesRegex(ContractRefusal, "is not constructed"):
            workspaces.WorkspaceIdentity(os.geteuid(), self.gid)
        with self.assertRaisesRegex(ContractRefusal, "not an execution identity"):
            workspaces.WorkspaceIdentity(0, self.gid, workspaces._MINT)
        held = workspaces.WorkspaceIdentity(os.geteuid(), self.gid,
                                            workspaces._MINT)
        self.assertEqual((held.uid, held.gid), (os.geteuid(), self.gid))
        with self.assertRaises(ContractRefusal):
            held.uid = 1
        self.assertEqual(held, self.identity)

    def test_the_permission_work_is_TWO_ACTS_whatever_the_tree_holds(self):
        """THE PROPERTY THIS WORK EXISTS FOR, and it is a COUNT rather than a
        duration. The defect was a chown and a chmod per entry; 'it got faster'
        would be a different claim and a weaker one."""
        for index in range(200):
            below = self.line / f"dir{index % 7}"
            below.mkdir(exist_ok=True)
            (below / f"file{index}").write_bytes(b"x" * 16)
        with self.watching_permission_syscalls() as observed:
            self.prove()
        self.assertEqual(self.acts(), {"chown": 0, "chmod": 0},
                         "proving integrity performs no permission act")
        self.assertEqual(self.syscall_total(observed), 0,
                         f"proving integrity asked the kernel for {observed}")
        with self.watching_permission_syscalls() as observed:
            self.establish()
        self.assertEqual(self.acts(), {"chown": 1, "chmod": 1})
        # AND THE KERNEL AGREES WITH THE COUNTER.
        self.assertEqual(self.syscall_total(observed), 2, observed)
        self.assertEqual(len(observed["fchown"]), 1)
        self.assertEqual(len(observed["fchmod"]), 1)
        # AND IT DOES NOT GROW WITH THE TREE.
        for index in range(200, 600):
            (self.line / f"dir{index % 7}" / f"file{index}").write_bytes(b"y")
        workspaces.PERMISSION_ACTS.update(chown=0, chmod=0)
        with self.watching_permission_syscalls() as observed:
            self.establish()
        self.assertEqual(self.acts(), {"chown": 1, "chmod": 1})
        # THE SAME TWO SYSCALLS OVER A TREE THREE TIMES THE SIZE.
        self.assertEqual(self.syscall_total(observed), 2, observed)

    def test_NO_permission_walk_touches_unrelated_entries(self):
        """The other half of the same property: what the worker created keeps
        the mode it was created with, including owner-only."""
        (self.line / "metadata").mkdir(mode=0o700)
        (self.line / "metadata" / "index").write_bytes(b"opaque")
        os.chmod(self.line / "metadata" / "index", 0o600)
        (self.line / "run").write_bytes(b"executable")
        os.chmod(self.line / "run", 0o700)
        before = {p: (p.stat().st_mode & 0o7777, p.stat().st_ino, p.read_bytes())
                  for p in (self.line / "metadata" / "index", self.line / "run")}
        self.prove()
        self.establish()
        for place, (mode, inode, payload) in before.items():
            self.assertEqual(place.stat().st_mode & 0o7777, mode, place)
            self.assertEqual(place.stat().st_ino, inode)
            self.assertEqual(place.read_bytes(), payload)
        self.assertEqual((self.line / "metadata").stat().st_mode & 0o7777, 0o700)
        # THE ROOT, AND ONLY THE ROOT, CARRIES THE GRANT.
        self.assertEqual(self.line.stat().st_mode & 0o7777, 0o2775)
        self.assertEqual(self.line.stat().st_gid, self.gid)
        self.assertEqual((self.line.stat().st_dev, self.line.stat().st_ino),
                         self.pin)

    def test_the_peak_descriptor_count_is_bounded_by_DEPTH(self):
        """W194457 review finding 1: the removed pass peaked at one descriptor
        per ENTRY. A tree wider than any plausible soft limit is proved with a
        handful."""
        for index in range(1400):
            (self.line / f"file{index}").write_bytes(b"x")
        (self.line / "a" / "b" / "c").mkdir(parents=True)
        (self.line / "a" / "b" / "c" / "deep").write_bytes(b"x")
        held = self.prove()
        self.assertEqual(held["entries"], 1400 + 3 + 1 + 1)
        self.assertLessEqual(held["peak_descriptors"], 8, held)
        self.assertGreaterEqual(held["peak_descriptors"], 3, held)

    def test_it_runs_UNDER_a_soft_limit_the_old_pass_exhausted(self):
        """The incident's shape, in a child with the incident's limit."""
        import resource
        import subprocess
        import sys

        for index in range(1400):
            (self.line / f"file{index}").write_bytes(b"x")
        script = (
            "import json,os,resource,sys;"
            "resource.setrlimit(resource.RLIMIT_NOFILE, (1024, %d));"
            "sys.path[:0]=[%r,%r];"
            "from baton_v12.worker_manager import workspaces as w;"
            "line=sys.argv[1];"
            "pin=(os.stat(line).st_dev, os.stat(line).st_ino);"
            "identity=w.WorkspaceIdentity(os.geteuid(), os.getgid(), w._MINT);"
            "held=w.prove_line_integrity(line, pin, identity);"
            "w.establish_line_access(line, pin, identity);"
            "print(json.dumps({'held': held, 'acts': dict(w.PERMISSION_ACTS)}))"
            % (resource.getrlimit(resource.RLIMIT_NOFILE)[1],
               str(pathlib.Path(workspaces.__file__).resolve().parents[2]),
               str(pathlib.Path(workspaces.__file__).resolve().parents[3])))
        done = subprocess.run([sys.executable, "-c", script, str(self.line)],
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        said = json.loads(done.stdout)
        self.assertEqual(said["held"]["entries"], 1401)
        self.assertLessEqual(said["held"]["peak_descriptors"], 8)
        self.assertEqual(said["acts"], {"chown": 1, "chmod": 1})

    def test_REPEATED_preparation_is_idempotent_and_still_two_acts(self):
        (self.line / "file").write_bytes(b"x")
        self.establish()
        first = self.line.stat()
        workspaces.PERMISSION_ACTS.update(chown=0, chmod=0)
        self.assertEqual(self.establish(), str(self.line))
        self.assertEqual(self.acts(), {"chown": 1, "chmod": 1})
        self.assertEqual((self.line.stat().st_dev, self.line.stat().st_ino),
                         (first.st_dev, first.st_ino))
        self.assertEqual(self.line.stat().st_mode & 0o7777, 0o2775)

    def test_a_bad_identity_root_or_pin_refuses_before_any_act(self):
        with self.assertRaisesRegex(ContractRefusal, "minted execution identity"):
            workspaces.establish_line_access(str(self.line), self.pin,
                                             (os.geteuid(), self.gid))
        with self.assertRaises(ContractRefusal):
            workspaces.establish_line_access(
                str(self.line), (self.pin[0], self.pin[1] + 1), self.identity)
        alias = self.root / "alias"
        alias.symlink_to(self.line, target_is_directory=True)
        with self.assertRaises(ContractRefusal):
            workspaces.establish_line_access(str(alias), self.pin, self.identity)
        self.assertEqual(self.line.stat().st_mode & 0o7777, 0o700)
        self.assertEqual(self.acts(), {"chown": 0, "chmod": 0})

    def interleaving(self, act):
        """Run `act(first)` while the SECOND child is being opened.

        THE ORDER IS OBSERVED, NOT ASSUMED. `os.scandir` answers in directory
        order, which is not the order the names were created in -- a first cut
        of these cases hard-coded a name and fired the interleaving before that
        entry had been fingerprinted at all, which proved nothing. The first
        child actually opened is the one acted on, whichever it is.
        """
        opened = []
        fired = []
        original = workspaces.os.open

        def interleave(*operands, **named):
            handle = original(*operands, **named)
            if operands and isinstance(operands[0], str) and "/" not in operands[0]:
                opened.append(operands[0])
                if len(opened) == 2 and not fired:
                    fired.append(opened[0])
                    act(self.line / opened[0])
            return handle

        return mock.patch.object(workspaces.os, "open",
                                 side_effect=interleave), fired

    def test_a_link_added_AFTER_an_entry_was_checked_is_refused(self):
        """Review 2026-09-17T12-47-56Z finding 1, and it was a real regression.

        The removed pass re-`fstat`ed every RETAINED descriptor after the walk,
        so a file that acquired an outside hardlink while a later sibling was
        being opened was refused before anything was granted. Closing each
        child bounds the descriptors and threw that guard away with it.

        THE STATIC HARDLINK FIXTURE DOES NOT COVER THIS and the review says so:
        there the link exists when the entry is first seen. Here it is created
        DURING the walk, against an entry already checked, which is exactly the
        window the retained descriptors used to close.
        """
        for name in ("one", "two"):
            (self.line / name).write_bytes(b"payload")
        outside = self.root / "outside-link"
        patched, fired = self.interleaving(lambda place: os.link(place, outside))
        with patched:
            with self.assertRaisesRegex(ContractRefusal, "changed while it "
                                        "was proved"):
                self.prove()
        self.assertTrue(fired, "the interleaving never fired")
        self.assertEqual((self.line / fired[0]).stat().st_nlink, 2)
        # AND NOTHING WAS GRANTED.
        self.assertEqual(self.line.stat().st_mode & 0o7777, 0o700)
        self.assertEqual(self.acts(), {"chown": 0, "chmod": 0})

    def test_an_entry_REPLACED_during_the_walk_is_refused(self):
        """The other half of the same invariant: same path, different object."""
        for name in ("one", "two"):
            (self.line / name).write_bytes(b"payload")

        def replace(place):
            replacement = self.root / "replacement"
            replacement.write_bytes(b"another object")
            os.replace(replacement, place)

        patched, fired = self.interleaving(replace)
        with patched:
            with self.assertRaisesRegex(ContractRefusal, "changed while it "
                                        "was proved"):
                self.prove()
        self.assertTrue(fired)
        self.assertEqual(self.line.stat().st_mode & 0o7777, 0o700)

    def test_an_entry_that_APPEARS_during_the_walk_is_refused(self):
        for name in ("one", "two"):
            (self.line / name).write_bytes(b"payload")
        patched, fired = self.interleaving(
            lambda _place: (self.line / "arrived-late").write_bytes(b"new"))
        with patched:
            with self.assertRaises(ContractRefusal) as raised:
                self.prove()
        self.assertTrue(fired)
        self.assertIn("while it was proved", str(raised.exception))
        self.assertEqual(self.line.stat().st_mode & 0o7777, 0o700)

    def test_an_entry_that_DISAPPEARS_during_the_walk_is_refused(self):
        """A reversal probe earned this one. Removing the directory
        entry-count comparison changed nothing for an entry that APPEARS --
        a new name has no fingerprint, so the per-entry check already refuses
        it. What only the count catches is an entry that GOES: the second pass
        simply never visits it, and without the comparison the walk would
        answer as though the tree it proved were still there."""
        for name in ("one", "two"):
            (self.line / name).write_bytes(b"payload")
        patched, fired = self.interleaving(lambda place: place.unlink())
        with patched:
            with self.assertRaisesRegex(ContractRefusal, "gained or lost an "
                                        "entry"):
                self.prove()
        self.assertTrue(fired)
        self.assertEqual(self.line.stat().st_mode & 0o7777, 0o700)
        self.assertEqual(self.acts(), {"chown": 0, "chmod": 0})

    def test_an_entry_that_becomes_a_SYMLINK_during_the_walk_is_refused(self):
        """Review 2026-09-17T15-42-06Z finding 1, and it was the same
        regression in a shape the other interleavings did not reach.

        A symlink was SKIPPED before it was compared, so an entry already
        fingerprinted as a regular file and then replaced by one had nothing
        to fail against: the directory's entry count was unchanged, the second
        pass stepped over it, and the line was granted `02775` on a tree only
        the first pass had proved. The historical permission walk refused this
        exact interleaving. The fingerprint is taken of the LINK now, so the
        type transition is the mismatch.
        """
        for name in ("one", "two"):
            (self.line / name).write_bytes(b"payload")
        outside = self.root / "outside-target"
        outside.write_bytes(b"outside sentinel")

        def become_a_link(place):
            place.unlink()
            place.symlink_to(outside)

        patched, fired = self.interleaving(become_a_link)
        with patched:
            with self.assertRaisesRegex(ContractRefusal, "changed while it "
                                        "was proved"):
                self.prove()
        self.assertTrue(fired, "the interleaving never fired")
        self.assertTrue((self.line / fired[0]).is_symlink())
        # AND NOTHING WAS GRANTED, and the link's target was never touched.
        self.assertEqual(self.line.stat().st_mode & 0o7777, 0o700)
        self.assertEqual(self.acts(), {"chown": 0, "chmod": 0})
        self.assertEqual(outside.read_bytes(), b"outside sentinel")

    def test_a_symlink_that_becomes_a_REGULAR_FILE_is_refused_too(self):
        """The transition is refused in BOTH directions, because the recorded
        fingerprint carries the type.

        HONESTLY: this direction was ALREADY refused before the correction,
        but for the wrong reason and with the wrong sentence -- an unrecorded
        link that became a file had no fingerprint at all, so it was reported
        as an entry that "appeared while it was proved". A reversal probe
        showed exactly that. What is new here is that it is named as the
        change it is. A link whose TARGET was swapped under it is not this
        case: nothing here follows a link, so only the link's own identity is
        the subject.
        """
        for name in ("one", "two"):
            (self.line / name).write_bytes(b"payload")
        link = self.line / "link"
        link.symlink_to(self.root / "outside-target")

        def become_a_file(_place):
            link.unlink()
            link.write_bytes(b"no longer a link")

        patched, fired = self.interleaving(become_a_file)
        with patched:
            with self.assertRaisesRegex(ContractRefusal, "changed while it "
                                        "was proved"):
                self.prove()
        self.assertTrue(fired)
        self.assertEqual(self.line.stat().st_mode & 0o7777, 0o700)
        self.assertEqual(self.acts(), {"chown": 0, "chmod": 0})

    def test_a_STABLE_symlink_still_passes_and_is_still_NOT_followed(self):
        """The control for the two above: what is refused is a CHANGE, not a
        symlink. A link that stays put matches its own fingerprint, is counted
        once and is never opened -- if it were followed, the entries below its
        target would be counted and the number would say so."""
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        for index in range(20):
            (elsewhere / f"target{index}").write_bytes(b"not part of the line")
        (self.line / "one").write_bytes(b"payload")
        (self.line / "link-to-a-tree").symlink_to(elsewhere)
        (self.line / "link-to-a-file").symlink_to(elsewhere / "target0")
        held = self.prove()
        self.assertEqual(held["entries"], 4, "root, one file and two links")
        self.assertEqual(self.acts(), {"chown": 0, "chmod": 0})
        self.assertEqual(self.establish(), str(self.line))
        # AND A SECOND PREPARATION OVER THE SAME STABLE LINKS STILL PASSES,
        # which is what makes the fingerprints a comparison rather than a ban.
        self.assertEqual(self.prove()["entries"], 4)

    def test_an_unreadable_entry_NAMES_the_operation_and_the_entry(self):
        """Review 2026-09-17T15-42-06Z finding 2. This is the FIRST
        preparation path `create_line` takes, so its refusal is the one an
        operator reads first -- and it used to say `PermissionError (errno 13)`
        and name neither the failing operation nor the entry. On an
        18,078-entry checkout that is not a diagnostic.

        THE ENTRY GOES IN THE RENDERED SLOT and the root in the sentence after
        it, because a refusal renders a bounded prefix of a value and an
        absolute checkout path would spend it before reaching the name that
        matters. The root itself is rendered by the PATH rule (W384870 B5,
        review 2026-11-18T01-45-36Z): whole up to `_PATH_LIMIT`, so the
        `assertIn(str(self.line))` below holds under a long disk-backed
        fixture root too, where the sixty-code-point value rule cut it.
        """
        (self.line / "readable-entry").write_bytes(b"payload")
        blocked = self.line / "blocked-entry"
        blocked.write_bytes(b"retained")
        blocked.chmod(0)
        self.addCleanup(blocked.chmod, 0o600)
        with self.assertRaises(ContractRefusal) as raised:
            self.prove()
        said = str(raised.exception)
        self.assertIn("could not open", said)
        self.assertIn("blocked-entry", said)
        self.assertIn("EACCES", said)
        self.assertIn(os.strerror(errno.EACCES), said)
        self.assertIn(str(self.line), said)
        self.assertIn("materializing and ungranted", said)
        # THE HINT IS A HINT. A `0000` file the worker made is `EACCES` too.
        self.assertIn("before treating the entry itself as the fault", said)
        # AND NOTHING WAS CHANGED: no repair, no grant.
        self.assertEqual(blocked.stat().st_mode & 0o7777, 0)
        self.assertEqual(self.line.stat().st_mode & 0o7777, 0o700)
        self.assertEqual(self.acts(), {"chown": 0, "chmod": 0})

    def test_an_unreadable_line_ROOT_names_the_operation_and_the_root(self):
        """The same refusal one level up, where there is no relative entry to
        name and the root is the whole answer."""
        self.line.chmod(0)
        self.addCleanup(self.line.chmod, 0o700)
        with self.assertRaises(ContractRefusal) as raised:
            self.prove()
        said = str(raised.exception)
        self.assertIn("could not open the line root", said)
        self.assertIn(str(self.line), said)
        self.assertIn("EACCES", said)
        self.assertIn("materializing and ungranted", said)
        self.assertEqual(self.acts(), {"chown": 0, "chmod": 0})

    def test_a_directory_that_cannot_be_LISTED_names_that_operation(self):
        """The enumeration boundary, which no real fixture reaches on this
        host: a directory this manager can open and cannot read is the
        arrangement's other symptom, so the injection is bounded to one call
        and the refusal has to say `list` rather than `open`."""
        nested = self.line / "nested"
        nested.mkdir()
        (nested / "below").write_bytes(b"payload")
        original = workspaces.os.scandir
        calls = []

        def listing(descriptor):
            calls.append(descriptor)
            if len(calls) == 2:
                raise PermissionError(errno.EACCES, "injected list fault")
            return original(descriptor)

        with mock.patch.object(workspaces.os, "scandir", side_effect=listing):
            with self.assertRaises(ContractRefusal) as raised:
                self.prove()
        said = str(raised.exception)
        self.assertIn("could not list", said)
        self.assertIn("nested", said)
        self.assertIn("EACCES", said)
        self.assertIn(str(self.line), said)
        self.assertEqual(self.line.stat().st_mode & 0o7777, 0o700)
        self.assertEqual(self.acts(), {"chown": 0, "chmod": 0})

    def _long_line(self, components, width):
        """A line root `components` directories deep under the fixture root, each
        component `width` characters: the root's spelling exceeds the value rule's
        sixty code points however short TMPDIR is."""
        line = self.root
        for index in range(components):
            line = line / (chr(ord("a") + index) * width)
        line.mkdir(parents=True, mode=0o700)
        self.assertGreater(len(str(line)), 60)
        return line, (line.stat().st_dev, line.stat().st_ino)

    def test_a_long_line_root_is_named_in_full_by_every_access_refusal(self):
        """W384870 B5, review 2026-11-18T01-45-36Z: the four refusals above
        asserted the whole root and the product rendered sixty code points of
        it, so they held only under a short fixture root. The root is a path
        an operator acts on by spelling it exactly; it is rendered by the path
        rule now, whole up to its bound, under ANY root this test can make."""
        from baton_v12.contracts.errors import MESSAGE_LIMIT
        line, pin = self._long_line(3, 40)
        prove = lambda: workspaces.prove_line_integrity(str(line), pin, self.identity)
        said = {}
        # the root cannot be opened
        line.chmod(0)
        with self.assertRaises(ContractRefusal) as raised:
            prove()
        said["could not open the line root"] = str(raised.exception)
        line.chmod(0o700)
        # an entry cannot be opened; the root is in the sentence after it
        blocked = line / "blocked-entry"
        blocked.write_bytes(b"retained")
        blocked.chmod(0)
        self.addCleanup(blocked.chmod, 0o600)
        with self.assertRaises(ContractRefusal) as raised:
            prove()
        said["could not open 'blocked-entry'"] = str(raised.exception)
        blocked.chmod(0o600)
        # a directory cannot be listed
        nested = line / "nested"
        nested.mkdir()
        (nested / "below").write_bytes(b"payload")
        original = workspaces.os.scandir
        calls = []

        def listing(descriptor):
            calls.append(descriptor)
            if len(calls) == 2:
                raise PermissionError(errno.EACCES, "injected list fault")
            return original(descriptor)

        with mock.patch.object(workspaces.os, "scandir", side_effect=listing):
            with self.assertRaises(ContractRefusal) as raised:
                prove()
        said["could not list 'nested'"] = str(raised.exception)
        # the group and mode cannot be set while establishing
        def failing(descriptor, mode):
            raise PermissionError(errno.EPERM, "injected permission fault")

        with mock.patch.object(workspaces.os, "fchmod", side_effect=failing):
            with self.assertRaises(ContractRefusal) as raised:
                workspaces.establish_line_access(str(line), pin, self.identity)
        said["could not set the group and mode of"] = str(raised.exception)
        for operation, message in said.items():
            with self.subTest(operation=operation):
                self.assertIn(operation, message)
                self.assertIn(str(line), message)
                self.assertNotIn("\u2026", message)
                self.assertIn("E", message)  # an errno NAME survives beside the whole path
                self.assertLessEqual(len(message), MESSAGE_LIMIT)
        self.assertIn("EACCES", said["could not open the line root"])
        self.assertIn("EPERM", said["could not set the group and mode of"])
        # the three proofs performed no permission act; establishing set the group once before its mode failed
        self.assertEqual(self.acts(), {"chown": 1, "chmod": 0})

    def test_a_line_root_beyond_the_path_bound_is_named_by_its_prefix(self):
        """The path rule is a RULE: a root longer than its bound is cut and
        marked, the message stays under the message limit, and what survives
        is the prefix an operator can still start from."""
        from baton_v12.contracts import errors as errors_module
        line, pin = self._long_line(6, 200)
        self.assertGreater(len(str(line)), errors_module._PATH_LIMIT)
        line.chmod(0)
        self.addCleanup(line.chmod, 0o700)
        with self.assertRaises(ContractRefusal) as raised:
            workspaces.prove_line_integrity(str(line), pin, self.identity)
        said = str(raised.exception)
        self.assertIn("could not open the line root", said)
        self.assertIn(str(line)[:errors_module._PATH_LIMIT - 2], said)
        self.assertNotIn(str(line), said)
        self.assertIn("\u2026", said)
        self.assertIn("EACCES", said)
        self.assertLessEqual(len(said), errors_module.MESSAGE_LIMIT)


    def test_a_proof_failure_that_is_NOT_a_permission_one_gets_no_hint(self):
        """An `ENOSPC` while walking is not an identity arrangement either."""
        original = workspaces.os.scandir
        calls = []

        def listing(descriptor):
            calls.append(descriptor)
            if len(calls) == 1:
                raise OSError(errno.ENOSPC, "injected no space")
            return original(descriptor)

        with mock.patch.object(workspaces.os, "scandir", side_effect=listing):
            with self.assertRaisesRegex(ContractRefusal, "ENOSPC") as raised:
                self.prove()
        self.assertNotIn("id mapping", str(raised.exception))

    def test_an_unchanged_tree_still_passes_BOTH_passes(self):
        """The control: revalidation refuses change, not stability."""
        for index in range(50):
            (self.line / f"file{index}").write_bytes(b"x")
        (self.line / "nested").mkdir()
        (self.line / "nested" / "deep").write_bytes(b"y")
        held = self.prove()
        self.assertEqual(held["entries"], 53)
        self.assertLessEqual(held["peak_descriptors"], 8)
        self.assertEqual(self.establish(), str(self.line))

    def test_hardlinks_and_special_files_are_STILL_refused(self):
        """Kept from the removed pass, and still changing nothing."""
        good = self.line / "good"
        good.write_bytes(b"unchanged")
        good.chmod(0o600)
        linked = self.line / "linked"
        os.link(good, linked)
        with self.assertRaisesRegex(ContractRefusal, "hardlinked"):
            self.prove()
        self.assertEqual(good.stat().st_mode & 0o7777, 0o600)
        self.assertEqual(self.line.stat().st_mode & 0o7777, 0o700)
        linked.unlink()
        os.mkfifo(linked)
        with self.assertRaisesRegex(ContractRefusal, "special"):
            self.prove()
        self.assertEqual(good.stat().st_mode & 0o7777, 0o600)
        self.assertEqual(self.acts(), {"chown": 0, "chmod": 0})

    def test_the_ceilings_and_a_foreign_owner_are_STILL_refused(self):
        (self.line / "child").mkdir()
        for name, ceiling in (("MAX_ENTRIES", 1), ("MAX_DEPTH", 0),
                              ("MAX_BYTES", 0)):
            (self.line / "file").write_bytes(b"x")
            with mock.patch.object(workspaces, name, ceiling), \
                    self.assertRaises(ContractRefusal):
                self.prove()
            self.assertEqual(self.line.stat().st_mode & 0o7777, 0o700)
        foreign = workspaces.WorkspaceIdentity(os.geteuid() + 1, self.gid,
                                               workspaces._MINT)
        with self.assertRaisesRegex(ContractRefusal, "does not own"):
            self.prove(foreign)
        with self.assertRaisesRegex(ContractRefusal, "is not one it grants"):
            self.establish(foreign)
        self.assertEqual(self.line.stat().st_mode & 0o7777, 0o700)
        self.assertEqual(self.acts(), {"chown": 0, "chmod": 0})

    def test_a_failure_while_establishing_NAMES_its_errno(self):
        """The incident lost the errno. The refusal carries all of it now.

        W194457, owner decision 2026-09-17: the arrangement is trusted rather
        than probed, so an ACTUAL access failure is the whole diagnostic. It
        names the operation, the path, the exception, the errno NAME and the
        kernel's own sentence -- and for `EPERM`/`EACCES` it points at the
        engine's id mapping, which is the thing an operator can act on.
        """
        def failing(descriptor, mode):
            raise PermissionError(1, "injected permission fault")

        with mock.patch.object(workspaces.os, "fchmod", side_effect=failing):
            with self.assertRaisesRegex(ContractRefusal, "EPERM") as raised:
                self.establish()
        said = str(raised.exception)
        self.assertIn("keep the line materializing and ungranted", said)
        self.assertIn("group and mode", said)
        self.assertIn(str(self.line), said)
        self.assertIn("Operation not permitted", said)
        self.assertIn("id mapping", said)
        # AND IT DOES NOT CLAIM A CAUSE IT DID NOT MEASURE: the hint says what
        # to CHECK, and says the entry itself may still be the fault.
        self.assertIn("before treating the entry itself as the fault", said)

    def test_a_failure_that_is_NOT_a_permission_one_gets_no_mapping_hint(self):
        """An `ENOSPC` is not an identity arrangement, and saying so would send
        an operator to read engine settings about a full disk."""
        def failing(descriptor, gid, uid=None):
            raise OSError(28, "injected no space")

        with mock.patch.object(workspaces.os, "fchown", side_effect=failing):
            with self.assertRaisesRegex(ContractRefusal, "ENOSPC") as raised:
                self.establish()
        self.assertNotIn("id mapping", str(raised.exception))
        # AND A RETRY FINISHES, because nothing partial was left per entry.
        self.assertEqual(self.establish(), str(self.line))

    def test_the_proof_does_not_retrofit_an_unestablished_line(self):
        with self.assertRaises(ContractRefusal):
            workspaces._prove_line_access(str(self.line), self.pin, self.gid)
        self.assertEqual(self.line.stat().st_mode & 0o7777, 0o700)
        self.establish()
        with self.assertRaises(ContractRefusal):
            workspaces.prove_workspace_group(str(self.line), self.gid)
        with self.assertRaises(ContractRefusal):
            workspaces._prove_execution_workspace(
                {"workspace": str(self.line)}, self.gid, {})


class PathValueIsTheBoundedPathRule(unittest.TestCase):
    """`contracts.errors.path_value` (W384870 B5): the inert rendering of a
    filesystem path under a path-sized bound, so a refusal names a path whole
    enough to act on and is still bounded by a rule rather than by the value."""

    def test_a_path_within_the_bound_is_rendered_whole(self):
        from baton_v12.contracts import errors as errors_module
        for path in ("/var/tmp/x", "/" + "a" * (errors_module._PATH_LIMIT - 3)):
            with self.subTest(length=len(path)):
                shown = errors_module.path_value(path)
                self.assertEqual(shown, ascii(path))
                self.assertIn(path, shown)
                self.assertNotIn("\u2026", shown)
        self.assertGreater(errors_module._PATH_LIMIT, 60, "wider than the value rule, or it changes nothing")

    def test_a_path_beyond_the_bound_is_cut_and_marked_in_the_escaped_unit(self):
        from baton_v12.contracts import errors as errors_module
        path = "/" + "b" * (errors_module._PATH_LIMIT * 2)
        shown = errors_module.path_value(path)
        self.assertTrue(shown.endswith("\u2026"))
        self.assertLessEqual(len(shown), errors_module._PATH_LIMIT + 1)
        self.assertTrue(shown.startswith(ascii(path)[:errors_module._PATH_LIMIT - 2]))
        # the ESCAPED form is bounded too: an astral code point escapes to ten
        astral = "/" + "\U0001f600" * errors_module._PATH_LIMIT
        self.assertLessEqual(len(errors_module.path_value(astral)), errors_module._PATH_LIMIT + 1)

    def test_a_path_is_rendered_inertly_and_a_non_path_as_a_value(self):
        from baton_v12.contracts import errors as errors_module
        self.assertEqual(errors_module.path_value("/x/\ud800"), ascii("/x/\ud800"))  # a lone surrogate does not raise
        self.assertEqual(errors_module.path_value(None), "none")
        self.assertEqual(errors_module.path_value(7), "7")
        self.assertEqual(errors_module.path_value(b"/x"), errors_module.name_value(b"/x"))
        self.assertIn("path_value", errors_module.__all__)
        # and two whole paths plus this package's longest access prose fit the message limit
        self.assertLess(2 * (errors_module._PATH_LIMIT + 1) + 1200, errors_module.MESSAGE_LIMIT)


class TheSharedExecutionIdentityReachesTheVECTORS(unittest.TestCase):
    """W194457 finding 2: the identity has to arrive where the worker runs.

    THE UID IS NOT AN OPERAND ANYWHERE. `identity_for` derives it from
    `os.geteuid()` behind the deployment's own minted group, so no signature
    grew a uid a caller could choose -- which is the property the pinned
    `65532:65532` was protecting, kept.

    AND THE ARRANGEMENT IS TRUSTED RATHER THAN MEASURED. Owner decision
    2026-09-17: a deliberately configured UID/GID, documented at
    `workspaces.SUPPORTED_IDENTITY_MAPPING`, checked structurally by
    `declared_identity_mapping`, and contradicted -- if it ever is -- by an
    actual access failure that names the operation, the path and the errno.
    """

    def setUp(self):
        # THE CONFIGURED ROOT OR THE INTERPRETER'S OWN DEFAULT.
        # Review 2026-09-17T13-22-50Z: a hard-coded /var/tmp is
        # read-only on the reviewer's host and cost 13 fixture errors.
        outside = os.environ.get("BATON_V12_STACK_TEST_ROOT") or None
        self.temporary = tempfile.TemporaryDirectory(dir=outside)
        self.addCleanup(self.temporary.cleanup)
        self.gid = os.getgid()
        self.group = workspaces.WorkspaceGroup(self.gid, workspaces._MINT)
        self.identity = workspaces.identity_for(self.group)

    def test_it_is_derived_from_the_MINTED_group_and_this_manager(self):
        self.assertEqual((self.identity.uid, self.identity.gid),
                         (os.geteuid(), self.gid))
        with self.assertRaisesRegex(ContractRefusal, "not from an integer"):
            workspaces.identity_for(self.gid)
        with self.assertRaisesRegex(ContractRefusal, "not from an integer"):
            workspaces.identity_for((os.geteuid(), self.gid))

    def test_a_root_manager_gets_no_shared_identity(self):
        with mock.patch.object(workspaces.os, "geteuid", return_value=0):
            with self.assertRaisesRegex(ContractRefusal, "may not be root"):
                workspaces.identity_for(self.group)

    def test_a_DECLARED_pair_that_is_not_the_minted_one_is_refused(self):
        """The owner's cheap structural check, and the only one there is now.

        W194457, owner decision 2026-09-17: the arrangement is TRUSTED
        deployment configuration. What a manager can still catch for free is
        its own two spellings disagreeing -- a vector declaring an identity the
        workspace was not created under -- and that refusal names the remedy
        rather than claiming a measurement.
        """
        with self.assertRaises(ContractRefusal) as raised:
            workspaces.declared_identity_mapping(self.identity, "65532:65532")
        said = str(raised.exception)
        self.assertIn("65532:65532", said)
        self.assertIn(f"{self.identity.uid}:{self.identity.gid}", said)
        self.assertIn("share ONE configured identity", said)
        # AND IT DOES NOT CLAIM THE MAPPING WAS PROVED.
        self.assertNotIn("observ", said)
        self.assertIn("trusts", said)

    def test_a_DECLARATION_that_is_not_a_pair_at_all_is_refused(self):
        for bad in (None, 65532, "65532", "65532:", ":65532", "a:b",
                    "65532:65532:65532", "-1:0"):
            with self.assertRaises(ContractRefusal):
                workspaces.declared_identity_mapping(self.identity, bad)

    def test_the_minted_pair_is_ACCEPTED_and_answered_back(self):
        declared = f"{self.identity.uid}:{self.identity.gid}"
        self.assertEqual(
            workspaces.declared_identity_mapping(self.identity, declared),
            declared)

    def test_it_is_asked_of_the_MINTED_capability_and_not_an_integer(self):
        with self.assertRaisesRegex(ContractRefusal, "minted execution"):
            workspaces.declared_identity_mapping(
                (os.geteuid(), self.gid), f"{os.geteuid()}:{self.gid}")

    def test_the_check_reaches_NO_ENGINE_AND_NO_FILESYSTEM(self):
        """It is a string comparison, and the owner's word for that is cheap.

        The superseded design started a container here. Nothing this function
        does can reach one: `subprocess` and `os.open` are both made to raise,
        and the accepted call still answers.
        """
        def never(*args, **named):
            raise AssertionError("the declared check reached the system")

        with mock.patch.object(workspaces.os, "open", side_effect=never):
            with mock.patch.object(workspaces.os, "stat", side_effect=never):
                self.assertEqual(
                    workspaces.declared_identity_mapping(
                        self.identity,
                        f"{self.identity.uid}:{self.identity.gid}"),
                    f"{self.identity.uid}:{self.identity.gid}")

    def test_the_SUPPORTED_ARRANGEMENT_is_written_down_where_it_is_used(self):
        """The owner asked for the mapping to be DOCUMENTED and trusted."""
        said = workspaces.SUPPORTED_IDENTITY_MAPPING
        self.assertIn("without an id mapping", said)
        self.assertIn("trusts", said)
        # AND THE PROBE IT REPLACED IS GONE, not merely unwired.
        from baton_v12.worker_manager import oci

        for name in ("observe_runtime_identity", "UNRESOLVED",
                     "_reclaim_probe", "_probe_owner", "_remove_probe"):
            self.assertFalse(hasattr(oci, name), name)
        for name in ("activate_execution_identity", "require_execution_identity",
                     "proved_execution_identity", "forget_execution_identity",
                     "ExecutionIdentityMapping", "supported_identity_mapping"):
            self.assertFalse(hasattr(workspaces, name), name)

    def test_an_EXECUTION_vector_runs_as_the_shared_identity(self):
        from baton_v12.worker_manager import oci

        argv = scratch_fixture.run_vector(
            "docker", image_digest="sha256:" + "a" * 64,
            labels={"runtime_attempt_id": "attempt-1",
                    "authority_uuid": "0" * 31 + "a", "work_id": "0000000a-W1",
                    "participant": "baton.one", "generation": 1,
                    "principal": "principal:one",
                    "effective_scope": "scope:deployment",
                    "profile_digest": "sha256:" + "b" * 64,
                    "policy_digest": "sha256:" + "c" * 64,
                    "adapter_digest": "sha256:" + "d" * 64},
            assignment_roots={"inputs": "/var/tmp/w194457-inputs",
                              "workspace": "/var/tmp/w194457-workspace"},
            posture="execution", workspace_group=self.group, name="baton-one")
        self.assertEqual(argv[argv.index("--user") + 1],
                         f"{os.geteuid()}:{self.gid}")
        # THE SUPPLEMENTARY GROUP IS KEPT, and revalidated rather than dropped:
        # under the shared identity the PRIMARY gid is already the workspace
        # group, so the add is redundant -- and it is the grant that survives
        # if a future deployment ever runs the manager under another primary
        # group, which is the case it was written for.
        self.assertEqual(argv[argv.index("--group-add") + 1], str(self.gid))

    def test_a_CONSENT_vector_keeps_the_pinned_pair(self):
        """It mounts nothing and writes nothing this manager reads back, so it
        needs no share in anything and this Work does not give it one."""
        from baton_v12.worker_manager import oci

        argv = scratch_fixture.run_vector(
            "docker", image_digest="sha256:" + "a" * 64,
            labels={"runtime_attempt_id": "attempt-1",
                    "authority_uuid": "0" * 31 + "a", "work_id": "0000000a-W1",
                    "participant": "baton.one", "generation": 1,
                    "principal": "principal:one",
                    "effective_scope": "scope:deployment",
                    "profile_digest": "sha256:" + "b" * 64,
                    "policy_digest": "sha256:" + "c" * 64,
                    "adapter_digest": "sha256:" + "d" * 64},
            assignment_roots={"inputs": "/var/tmp/w194457-inputs",
                              "workspace": "/var/tmp/w194457-workspace"},
            posture="consent", name="baton-consent")
        self.assertEqual(argv[argv.index("--user") + 1], "65532:65532")
        self.assertNotIn("--group-add", argv)


class TheConsumptionWalkIsBoundedToo(unittest.TestCase):
    """W194457 review finding 2, and a reversal probe found the gap in my own
    coverage: I bounded `_prove_line_consumable`'s descriptors and then checked
    it only against small fixtures, where holding every one costs nothing. The
    bound is a property of a WIDE tree, so it is asked of one."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.line = pathlib.Path(self.temporary.name) / "checkout"
        self.line.mkdir()
        self.pin = (self.line.stat().st_dev, self.line.stat().st_ino)

    def test_a_wide_tree_is_consumed_with_a_handful_of_descriptors(self):
        for index in range(1400):
            (self.line / f"file{index}").write_bytes(b"x")
        (self.line / "a" / "b").mkdir(parents=True)
        (self.line / "a" / "b" / "deep").write_bytes(b"x")
        held = workspaces._prove_line_consumable(str(self.line), self.pin)
        self.assertEqual(held["entries"], 1400 + 2 + 1 + 1)
        self.assertLessEqual(held["peak_descriptors"], 8, held)
        self.assertGreaterEqual(held["peak_descriptors"], 3, held)

    def test_it_reads_the_wide_tree_UNDER_the_incident_soft_limit(self):
        import resource
        import subprocess
        import sys

        for index in range(1400):
            (self.line / f"file{index}").write_bytes(b"x")
        script = (
            "import json,os,resource,sys;"
            "resource.setrlimit(resource.RLIMIT_NOFILE, (1024, %d));"
            "sys.path[:0]=[%r,%r];"
            "from baton_v12.worker_manager import workspaces as w;"
            "line=sys.argv[1];"
            "pin=(os.stat(line).st_dev, os.stat(line).st_ino);"
            "print(json.dumps(w._prove_line_consumable(line, pin)))"
            % (resource.getrlimit(resource.RLIMIT_NOFILE)[1],
               str(pathlib.Path(workspaces.__file__).resolve().parents[2]),
               str(pathlib.Path(workspaces.__file__).resolve().parents[3])))
        done = subprocess.run([sys.executable, "-c", script, str(self.line)],
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        said = json.loads(done.stdout)
        self.assertEqual(said["entries"], 1401)
        self.assertLessEqual(said["peak_descriptors"], 8)


class TheManagerProvesItCanReadTheLineItConsumes(unittest.TestCase):
    """W105982: the proof is the open, and it repairs nothing.

    Initial provisioning established the tree the manager MATERIALIZED. It says
    nothing about a directory the worker created afterwards with its own umask,
    and every read that matters -- the seal, the checkpoint profile, the next
    serial writer's entry check -- happens before ordinary cleanup ever runs.
    """

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="v12-consume-")
        self.addCleanup(self.temporary.cleanup)
        self.line = os.path.realpath(os.path.join(self.temporary.name, "line"))
        os.mkdir(self.line, 0o2775)
        os.makedirs(os.path.join(self.line, ".git", "objects"), 0o2775)
        self.write(os.path.join(self.line, "harness.py"), "print('base')\n")
        self.write(os.path.join(self.line, ".git", "objects", "pack"), "x")
        self.write(os.path.join(self.line, "nested", "deep.txt"), "deep\n")

    @staticmethod
    def write(place, body):
        os.makedirs(os.path.dirname(place), 0o2775, exist_ok=True)
        with open(place, "w", encoding="utf-8") as handle:
            handle.write(body)

    def pin(self, place=None):
        found = os.stat(place or self.line, follow_symlinks=False)
        return (found.st_dev, found.st_ino)

    def snapshot(self):
        held = {}
        for base, directories, files in os.walk(self.line):
            for name in directories + files:
                full = os.path.join(base, name)
                found = os.lstat(full)
                held[os.path.relpath(full, self.line)] = (
                    found.st_mode, found.st_size)
        return held

    def prove(self, place=None, pinned=None):
        return workspaces._prove_line_consumable(
            place or self.line, pinned or self.pin(place))

    def test_a_readable_line_including_its_private_metadata_is_proved(self):
        walked = self.prove()
        # THE PRIVATE METADATA IS PART OF THE SUBJECT: the checkpoint profile
        # reads the repository, not only the payload.
        self.assertGreaterEqual(walked["entries"], 6)
        self.assertGreater(walked["bytes"], 0)

    def test_the_proof_changes_no_mode_and_no_byte(self):
        before = self.snapshot()
        self.prove()
        self.assertEqual(self.snapshot(), before)

    def test_an_unreadable_worker_directory_refuses_and_is_left_alone(self):
        """Exactly the case initial provisioning cannot cover: the worker made
        it, after the manager provisioned the tree."""
        private = os.path.join(self.line, "worker-private")
        os.mkdir(private, 0o700)
        os.chmod(private, 0o000)
        self.addCleanup(os.chmod, private, 0o755)
        before = self.snapshot()
        with self.assertRaises(ContractRefusal) as caught:
            self.prove()
        self.assertIn("nothing is repaired", caught.exception.message)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(os.stat(private).st_mode & 0o777, 0o000)

    def test_an_unreadable_worker_file_refuses_too(self):
        secret = os.path.join(self.line, "worker-private.txt")
        self.write(secret, "held\n")
        os.chmod(secret, 0o000)
        self.addCleanup(os.chmod, secret, 0o644)
        with self.assertRaises(ContractRefusal) as caught:
            self.prove()
        self.assertIn("cannot open", caught.exception.message)

    def test_an_OWNER_ONLY_worker_file_is_consumed_under_the_shared_identity(self):
        """THE DIRECTION THIS WORK EXISTS TO FIX, and it is the whole point.

        W194457. Before the shared identity the worker ran as 65532 and the
        manager as somebody else, so a `0600` file the worker created was one
        this manager could `stat` and could not open -- which is why the old
        code walked the tree normalizing permissions, and why that walk held a
        descriptor per entry. Under ONE configured identity the owner bit is
        this manager's own, so the entry is simply readable and there is
        nothing to repair.

        `0700` for the directory is the same statement one level up: a private
        directory the worker made is one the manager can traverse.
        """
        private = os.path.join(self.line, "worker-owner-only")
        os.mkdir(private, 0o700)
        secret = os.path.join(private, "state.json")
        self.write(secret, '{"held": true}\n')
        os.chmod(secret, 0o600)
        before = self.snapshot()
        acts = dict(workspaces.PERMISSION_ACTS)
        walked = self.prove()
        self.assertGreaterEqual(walked["entries"], 8)
        # NOTHING WAS REPAIRED TO ACHIEVE IT. The modes are still the worker's.
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(os.stat(private).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(secret).st_mode & 0o777, 0o600)
        self.assertEqual(dict(workspaces.PERMISSION_ACTS), acts)

    def test_an_OWNER_ONLY_manager_file_is_reachable_by_the_worker_identity(self):
        """AND THE OTHER DIRECTION, which is the one a reviewer asked twice for.

        The manager writes `0600`/`0700` into the line and the worker must
        still reach them. Under a shared identity that is an OWNERSHIP fact
        rather than a mode fact, and this asserts the fact the worker's access
        actually depends on: the entries are owned by the very uid the
        execution vector declares, so the worker's own owner bits apply.

        It cannot run as another uid to prove it -- that needs privilege this
        suite does not have and an engine the owner ruled out starting -- so it
        proves the thing that IS decidable here, and says so rather than
        implying a measurement.
        """
        from baton_v12.worker_manager import oci

        group = workspaces.WorkspaceGroup(os.getgid(), workspaces._MINT)
        identity = workspaces.identity_for(group)
        held = os.path.join(self.line, "manager-owner-only")
        os.mkdir(held, 0o700)
        document = os.path.join(held, "seal.json")
        self.write(document, '{"sealed": true}\n')
        os.chmod(document, 0o600)
        for place in (held, document):
            self.assertEqual(os.stat(place).st_uid, identity.uid)
        argv = scratch_fixture.run_vector(
            "docker", image_digest="sha256:" + "a" * 64,
            labels={"runtime_attempt_id": "attempt-1",
                    "authority_uuid": "0" * 31 + "a", "work_id": "0000000a-W1",
                    "participant": "baton.one", "generation": 1,
                    "principal": "principal:one",
                    "effective_scope": "scope:deployment",
                    "profile_digest": "sha256:" + "b" * 64,
                    "policy_digest": "sha256:" + "c" * 64,
                    "adapter_digest": "sha256:" + "d" * 64},
            assignment_roots={"inputs": os.path.join(self.temporary.name, "i"),
                              "workspace": self.line},
            posture="execution", workspace_group=group, name="baton-one")
        # THE DECLARED IDENTITY IS THE OWNER OF WHAT THE MANAGER WROTE.
        self.assertEqual(argv[argv.index("--user") + 1],
                         f"{identity.uid}:{identity.gid}")

    def test_the_workers_PRIVATE_HOME_AND_CACHE_do_not_depend_on_the_identity(self):
        """The scope item, and the answer is that it is PRESERVED, not rebuilt.

        W194457. The reference images own `/home/nonroot` at 65532, so moving
        `--user` would break a worker that relied on an image-owned home. It
        does not: `claude_agent` makes its home with `tempfile.mkdtemp` under
        the adapter's `/tmp` tmpfs at mode `0700` and composes `HOME`,
        `TMPDIR`, `XDG_CACHE_HOME` and `PYTHONPYCACHEPREFIX` for its children
        member by member. A tmpfs is world-writable and sticky, so that home is
        private and writable for ANY uid the vector declares.

        What this asserts is the part the adapter owns: both bounded private
        scratch mounts are still composed, with their sizes and their
        `noexec,nosuid,nodev`, under the shared identity.
        """
        from baton_v12.worker_manager import oci, source_boundary

        group = workspaces.WorkspaceGroup(os.getgid(), workspaces._MINT)
        argv = scratch_fixture.run_vector(
            "docker", image_digest="sha256:" + "a" * 64,
            labels={"runtime_attempt_id": "attempt-1",
                    "authority_uuid": "0" * 31 + "a", "work_id": "0000000a-W1",
                    "participant": "baton.one", "generation": 1,
                    "principal": "principal:one",
                    "effective_scope": "scope:deployment",
                    "profile_digest": "sha256:" + "b" * 64,
                    "policy_digest": "sha256:" + "c" * 64,
                    "adapter_digest": "sha256:" + "d" * 64},
            assignment_roots={"inputs": os.path.join(self.temporary.name, "i"),
                              "workspace": self.line},
            posture="execution", workspace_group=group, name="baton-one")
        composed = [one for flag, one in zip(argv, argv[1:])
                    if flag == "--tmpfs"]
        for target, size in source_boundary.SCRATCH_MOUNTS:
            self.assertIn(
                f"{target}:rw,noexec,nosuid,nodev,size={size >> 20}m",
                composed)
        # AND THE ROOT FILESYSTEM IS STILL EVIDENCE RATHER THAN SCRATCH, which
        # is what makes the private home have to be on the tmpfs at all.
        self.assertIn("--read-only", argv)

    def test_a_symlink_is_counted_and_never_followed(self):
        outside = os.path.join(self.temporary.name, "outside")
        os.makedirs(os.path.join(outside, "secret"), 0o700)
        os.chmod(os.path.join(outside, "secret"), 0o000)
        self.addCleanup(os.chmod, os.path.join(outside, "secret"), 0o755)
        os.symlink(outside, os.path.join(self.line, "away"))
        # THE PROOF DOES NOT REACH THROUGH IT. If it did, the unreadable
        # directory in the other tree would refuse this line.
        self.assertGreaterEqual(self.prove()["entries"], 7)

    def test_a_replaced_line_object_refuses_before_the_walk(self):
        with self.assertRaises(ContractRefusal) as caught:
            self.prove(pinned=(self.pin()[0], self.pin()[1] + 1))
        self.assertIn("object identity", caught.exception.message)

    def test_a_line_that_is_not_its_own_canonical_directory_refuses(self):
        aliased = os.path.join(self.temporary.name, "aliased")
        os.symlink(self.line, aliased)
        with self.assertRaises(ContractRefusal):
            workspaces._prove_line_consumable(aliased, self.pin())

    def test_a_special_file_in_the_line_is_counted_and_skipped(self):
        """06O rule B: capture skips special files, so the consumability
        proof counts one without opening it (a FIFO would block) and never
        refuses the ending over it."""
        before = self.prove()["entries"]
        os.mkfifo(os.path.join(self.line, "pipe"))
        self.assertEqual(self.prove()["entries"], before + 1)

    def test_the_walk_is_bounded_by_this_managers_own_ceiling(self):
        with mock.patch.object(workspaces, "MAX_ENTRIES", 2):
            with self.assertRaises(ContractRefusal) as caught:
                self.prove()
        self.assertEqual(caught.exception.code, "limit")
        with mock.patch.object(workspaces, "MAX_BYTES", 1):
            with self.assertRaises(ContractRefusal) as caught:
                self.prove()
        self.assertEqual(caught.exception.code, "limit")

    def test_a_trailing_run_of_links_cannot_outrun_the_ceiling(self):
        """W105982 candidate review: the bound was tested only for entries the
        walk OPENS, so however many symlinks followed the last real entry, none
        of them was ever measured against it."""
        for number in range(3):
            os.symlink("missing", os.path.join(self.line, f"link-{number}"))
        with mock.patch.object(workspaces, "MAX_ENTRIES", 2):
            with self.assertRaises(ContractRefusal) as caught:
                self.prove()
        self.assertEqual(caught.exception.code, "limit")
        # STILL NEVER FOLLOWED, and still nothing changed.
        self.assertTrue(os.path.islink(os.path.join(self.line, "link-0")))


class ReadonlyConfiguredGroup(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory(prefix='v12-readonly-group-')
        self.addCleanup(self.root.cleanup)
        self.path = os.path.join(self.root.name, 'control.sqlite3')
        self.writer = ControlStore.open(self.path, incarnation='group-writer', clock=lambda: '2026-09-12T00:00:00.000Z')
        self.addCleanup(self.writer.close)
        workspaces.configure_workspace_group(self.writer, WORKSPACE_GROUP)
        self.reader = ControlStore.open_readonly(self.path, incarnation='group-reader', clock=lambda: '2026-09-12T00:00:00.000Z')
        self.addCleanup(self.reader.close)

    def test_real_group_capability_is_read_in_a_coherent_snapshot(self):
        original = workspaces._configured_gid
        def interleaved(store):
            answer = original(store)
            # Deliberate fixture corruption by another connection between the
            # two owner reads. The reader must keep its original snapshot.
            self.writer._connection.execute('UPDATE meta SET value=? WHERE key=?', (str(WORKSPACE_GROUP + 1), workspaces.WORKSPACE_GROUP_KEY))
            return answer
        with self.reader.snapshot(), mock.patch.object(workspaces, '_configured_gid', side_effect=interleaved):
            group = workspaces.configured_workspace_group(self.reader)
            self.assertIsInstance(group, workspaces.WorkspaceGroup)
            self.assertEqual(WORKSPACE_GROUP, group.gid)
        with self.reader.snapshot(), self.assertRaises(ContractRefusal):
            workspaces.configured_workspace_group(self.reader)

    def test_missing_configuration_is_not_minted_or_repaired(self):
        self.writer._connection.execute('DELETE FROM meta WHERE key=?', (workspaces.WORKSPACE_GROUP_KEY,))
        with self.reader.snapshot(), self.assertRaises(ContractRefusal):
            workspaces.configured_workspace_group(self.reader)
        with self.assertRaises(ContractRefusal):
            workspaces.configure_workspace_group(self.reader, WORKSPACE_GROUP)
        self.assertIsNone(self.writer._connection.execute('SELECT value FROM meta WHERE key=?', (workspaces.WORKSPACE_GROUP_KEY,)).fetchone())


class CleanupSettlementRunsInItsEndingsTransaction(Workspace):
    """Owner selection 2026-11-17 (SETTLE-CLEANUP-DECISION.md option 1), B2 Case H.

    `settle_cleanup`'s `connection` is now a proof: this store's connection, with an open
    transaction, or nothing is read or written. `in_transaction` proves the open
    transaction; the write-lock mode is the accepted `transact` path's BEGIN IMMEDIATE.
    """
    ADMISSION = {"attempt_id": "attempt-1", "ordinal": 1, "act": "a probe", "owner": "owner-1",
                 "settlement": {"operation": "op-1", "signature": "sig", "incarnation": "workspaces-1"}}

    def admitted(self):
        from baton_v12.worker_manager.store import _recorded, manager_signature
        self.store._record(workspaces._cleanup_admission_id("attempt-1", 1), workspaces.CLEANUP_ADMISSION_KIND,
                           manager_signature(workspaces.CLEANUP_ADMISSION_KIND, self.ADMISSION), "committed",
                           _recorded(self.ADMISSION), None)
        return dict(self.ADMISSION)

    def settled_record(self):
        return self.store.operation_record(workspaces._cleanup_settled_id("attempt-1", 1))

    def in_transaction(self, action, operation="probe.settle:1"):
        from baton_v12.worker_manager.store import manager_signature
        return self.store.transact(operation, "probe.settle", manager_signature("probe.settle", {"probe": operation}), action)

    def test_a_foreign_connection_is_refused_before_anything_is_read_or_written(self):
        import sqlite3
        admission = self.admitted()
        foreign = sqlite3.connect(":memory:")
        self.addCleanup(foreign.close)
        foreign.execute("BEGIN")
        with self.assertRaises(ContractRefusal) as caught:
            workspaces.settle_cleanup(self.store, foreign, "attempt-1", admission, "a test")
        self.assertIn("this store's connection", caught.exception.message)
        self.assertIsNone(self.settled_record())

    def test_the_stores_own_connection_outside_a_transaction_is_refused(self):
        admission = self.admitted()
        self.assertFalse(self.store._connection.in_transaction)
        with self.assertRaises(ContractRefusal) as caught:
            workspaces.settle_cleanup(self.store, self.store._connection, "attempt-1", admission, "a test")
        self.assertIn("no open transaction", caught.exception.message)
        self.assertIsNone(self.settled_record())

    def test_a_missing_connection_is_refused_the_same_way(self):
        admission = self.admitted()
        with self.assertRaises(ContractRefusal):
            workspaces.settle_cleanup(self.store, None, "attempt-1", admission, "a test")
        self.assertIsNone(self.settled_record())

    def test_inside_the_endings_transaction_it_settles_and_commits_with_it(self):
        admission = self.admitted()
        seen = []

        def ending(connection):
            seen.append((connection is self.store._connection, connection.in_transaction))
            return workspaces.settle_cleanup(self.store, connection, "attempt-1", admission, "a test")
        document = self.in_transaction(ending)
        self.assertEqual(seen, [(True, True)])
        self.assertEqual(document["owner"], "owner-1")
        self.assertIsNotNone(self.settled_record())
        self.assertFalse(self.store._connection.in_transaction)
        # a replayed ending settles nothing twice: the committed record is the answer
        self.assertEqual(self.in_transaction(ending, operation="probe.settle:2")["owner"], "owner-1")
        self.assertEqual(self.store._connection.execute(
            "SELECT COUNT(*) FROM operations WHERE kind = ?", (workspaces.CLEANUP_SETTLED_KIND,)).fetchone()[0], 1)

    def test_a_fault_after_the_settlement_rolls_it_back_with_the_ending(self):
        admission = self.admitted()

        def ending(connection):
            workspaces.settle_cleanup(self.store, connection, "attempt-1", admission, "a test")
            raise RuntimeError("the ending failed after settling")
        with self.assertRaises(RuntimeError):
            self.in_transaction(ending)
        self.assertIsNone(self.settled_record(), "the settlement does not outlive the ending's transaction")
        self.assertFalse(self.store._connection.in_transaction)
        self.assertIsNotNone(self.in_transaction(lambda connection: workspaces.settle_cleanup(
            self.store, connection, "attempt-1", admission, "a test"), operation="probe.settle:3"))
        self.assertIsNotNone(self.settled_record())


class IgnoredPathsAreNeitherWalkedCountedNorCopied(unittest.TestCase):
    """09A (Drift D59, DESIGN FILE-3): the ceilings apply only to what capture
    copies. A path the line's .gitignore rules exclude -- as Baton's own Git
    reads them, never the worker's `.git` -- is neither walked, counted nor
    copied; an ignored directory is not entered. Every ceiling is patched low,
    so no large file is written. Real Git, no Docker."""

    def setUp(self):
        from baton_v12 import host_git
        self.host_git = host_git
        self.temporary = tempfile.TemporaryDirectory(prefix="v12-09a-")
        self.addCleanup(self.temporary.cleanup)
        home = os.path.join(os.path.realpath(self.temporary.name), ".baton-review-lines", "line-1")
        self.line = os.path.join(home, "checkout")
        self.repository = os.path.join(home, "baton-line")
        os.makedirs(self.line, 0o2775)
        host_git.run(host_git.fresh("init", "-q", self.repository), check=True)
        tracked = {".gitignore": "build/\n*.bin\n!keep.bin\n", "sub/.gitignore": "gen/\n",
                   "src/main.py": "print('x')\n", "vend/vendored.bin": "v\n"}
        for relative, body in tracked.items():
            for root in (self.repository, self.line):
                self.write(root, relative, body)
        # A path Baton's commit tracks is never ignored, even under a pattern.
        self.git("add", "--all")
        self.git("add", "--force", "vend/vendored.bin")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "base")
        # The worker's own `.git` (Baton's fresh one, then whatever it did).
        self.write(self.line, ".git/HEAD", "ref: refs/heads/main\n")

    def git(self, *words):
        return self.host_git.run(self.host_git.worktree(self.repository, *words), check=True,
                                 capture_output=True, text=True).stdout

    @staticmethod
    def write(root, relative, body):
        place = os.path.join(root, relative)
        os.makedirs(os.path.dirname(place), exist_ok=True)
        with open(place, "w", encoding="utf-8") as handle:
            handle.write(body)

    def pin(self):
        found = os.stat(self.line, follow_symlinks=False)
        return (found.st_dev, found.st_ino)

    def prove(self):
        return workspaces._prove_line_consumable(self.line, self.pin())

    def integrity(self):
        group = workspaces.WorkspaceGroup(os.getgid(), workspaces._MINT)
        return workspaces.prove_line_integrity(self.line, self.pin(), workspaces.identity_for(group))

    def capture(self):
        from baton_v12.checkpoint_profiles import GitCheckpointProfile
        from tools import stage_execution
        return GitCheckpointProfile(stage_execution._git_run).capture(self.line)

    def committed(self):
        return set(self.git("ls-tree", "-r", "--name-only", "HEAD").split())

    def build_output(self, files=3, size=64):
        for number in range(files):
            self.write(self.line, f"build/deep/out-{number}.o", "o" * size)
        # Not even listed: an unreadable directory inside an ignored one
        # would refuse the walk if the walk entered it.
        locked = os.path.join(self.line, "build", "locked")
        os.mkdir(locked, 0o700)
        os.chmod(locked, 0o000)
        self.addCleanup(self.unlock, locked)

    @staticmethod
    def unlock(place):
        with contextlib.suppress(FileNotFoundError):
            os.chmod(place, 0o700)

    def test_an_ignored_build_dir_over_the_byte_ceiling_concludes_and_is_not_captured(self):
        self.build_output(files=4, size=4096)
        self.write(self.line, "src/new.py", "print('new')\n")
        with mock.patch.object(workspaces, "MAX_BYTES", 4096):
            walked = self.prove()
            self.integrity()
        self.assertLess(walked["bytes"], 4096)
        self.capture()
        committed = self.committed()
        self.assertIn("src/new.py", committed)
        self.assertIn("vend/vendored.bin", committed)
        self.assertFalse([one for one in committed if one.startswith("build/")])
        # Neither copied into Baton's line repository.
        self.assertFalse(os.path.lexists(os.path.join(self.repository, "build")))

    def test_a_non_ignored_oversize_file_still_refuses_naming_paths_and_exits(self):
        self.build_output()
        self.write(self.line, "data/huge.dat", "h" * 5000)
        with mock.patch.object(workspaces, "MAX_BYTES", 4096):
            with self.assertRaises(ContractRefusal) as caught:
                self.prove()
        refusal = caught.exception
        self.assertEqual((refusal.category, refusal.code), ("integrity", "limit"))
        self.assertIn("exceeds the byte ceiling", refusal.message)
        self.assertIn("data/", refusal.message)
        self.assertIn("data/huge.dat", refusal.message)
        self.assertNotIn("build", refusal.message)
        from baton_v12 import exits
        given = exits.exits_of(refusal)
        self.assertEqual([one["label"] for one in given], ["cancel", "replace"])
        self.assertEqual(given[0]["command"][1:3], ["job", "cancel"])
        self.assertEqual(given[1]["command"][1:3], ["job", "replace-run"])
        self.assertIn("<run>", given[0]["fill"])
        # The integrity walk refuses the same way.
        with mock.patch.object(workspaces, "MAX_BYTES", 4096):
            with self.assertRaises(ContractRefusal) as caught:
                self.integrity()
        self.assertIn("data/huge.dat", caught.exception.message)
        self.assertTrue(exits.exits_of(caught.exception))

    def test_an_ignored_dir_over_the_entry_ceiling_is_skipped(self):
        self.build_output(files=40)
        with mock.patch.object(workspaces, "MAX_ENTRIES", 30):
            walked = self.prove()
            self.integrity()
        self.assertLess(walked["entries"], 30)
        # Not ignored, the same entries refuse with the paths that hold them.
        self.unlock(os.path.join(self.line, "build", "locked"))
        os.rename(os.path.join(self.line, "build"), os.path.join(self.line, "made"))
        with mock.patch.object(workspaces, "MAX_ENTRIES", 30):
            with self.assertRaises(ContractRefusal) as caught:
                self.prove()
        self.assertIn("exceeds the filesystem ceiling", caught.exception.message)
        self.assertIn("made/", caught.exception.message)

    def test_a_negated_pattern_is_counted_and_copied(self):
        self.write(self.line, "drop.bin", "d" * 3500)
        with mock.patch.object(workspaces, "MAX_BYTES", 3000):
            self.prove()
        self.write(self.line, "keep.bin", "k" * 3500)
        with mock.patch.object(workspaces, "MAX_BYTES", 3000):
            with self.assertRaises(ContractRefusal) as caught:
                self.prove()
        self.assertIn("keep.bin", caught.exception.message)
        self.assertNotIn("drop.bin", caught.exception.message)
        self.capture()
        self.assertIn("keep.bin", self.committed())
        self.assertNotIn("drop.bin", self.committed())
        self.assertFalse(os.path.lexists(os.path.join(self.repository, "drop.bin")))

    def test_a_nested_gitignore_is_honoured(self):
        self.write(self.line, "sub/gen/big.txt", "g" * 5000)
        self.write(self.line, "gen/big.txt", "n" * 100)
        with mock.patch.object(workspaces, "MAX_BYTES", 4096):
            self.prove()
        self.capture()
        committed = self.committed()
        self.assertIn("gen/big.txt", committed)
        self.assertNotIn("sub/gen/big.txt", committed)

    def test_the_workers_git_never_decides_what_is_ignored(self):
        """Only Baton's line repository's rules and the workspace's
        .gitignore files count: an exclude file planted in the worker's
        `.git` changes nothing."""
        self.write(self.line, ".git/info/exclude", "src/\n")
        self.write(self.line, "src/extra.py", "e" * 5000)
        with mock.patch.object(workspaces, "MAX_BYTES", 4096):
            with self.assertRaises(ContractRefusal) as caught:
                self.prove()
        self.assertIn("src/extra.py", caught.exception.message)

    def test_git_entries_reserved_outputs_and_special_files_are_not_counted(self):
        """Review r1 item 2: what capture does not copy does not count."""
        self.write(self.line, "pkg/.git/objects/blob", "b" * 5000)
        self.write(self.line, ".git/objects/pack", "p" * 5000)
        self.write(self.line, "output.json", "{" + " " * 5000 + "}")
        os.mkfifo(os.path.join(self.line, "pipe"))
        with mock.patch.object(workspaces, "MAX_BYTES", 4096):
            self.prove()
            self.integrity_without_specials()

    def integrity_without_specials(self):
        os.unlink(os.path.join(self.line, "pipe"))
        self.integrity()

    def test_an_embedded_repositorys_ignored_output_is_not_counted_or_copied(self):
        """Review r1 item 1: Git does not enter a directory holding its own
        `.git`; it is asked again as its own work tree."""
        embedded = os.path.join(self.line, "vendor", "lib")
        os.makedirs(embedded)
        self.host_git.run(self.host_git.fresh("init", "-q", embedded), check=True)
        self.write(self.line, "vendor/lib/.gitignore", "out/\n")
        self.write(self.line, "vendor/lib/src.c", "int x;\n")
        self.write(self.line, "vendor/lib/out/big.o", "o" * 5000)
        # Review r2 item 1: the line root's own `build/` rule reaches inside.
        self.write(self.line, "vendor/lib/build/big.o", "b" * 5000)
        self.write(self.line, "vendor/lib/keep.bin", "k\n")
        # Git's own listing does not enter it: this is a real repository.
        listed = self.host_git.run(self.host_git.beside(self.repository, self.line, "ls-files", "--others",
                                                        "--exclude-standard"), capture_output=True, text=True).stdout
        self.assertIn("vendor/lib/\n", listed)
        with mock.patch.object(workspaces, "MAX_BYTES", 4096):
            self.prove()
        self.capture()
        committed = self.committed()
        self.assertIn("vendor/lib/src.c", committed)
        self.assertIn("vendor/lib/keep.bin", committed)
        self.assertNotIn("vendor/lib/out/big.o", committed)
        self.assertNotIn("vendor/lib/build/big.o", committed)

    def test_an_ignored_gitignore_still_carries_its_rules_into_staging(self):
        """Review r1 item 3: a `.gitignore` is always copied, so a negation in
        an ignored one still re-includes its file in Baton's commit."""
        self.write(self.line, ".gitignore", "build/\n*.bin\n!keep.bin\n*.dat\nextra/.gitignore\n")
        self.write(self.line, "extra/.gitignore", "!x.dat\n")
        self.write(self.line, "extra/x.dat", "x\n")
        self.write(self.line, "extra/y.dat", "y\n")
        self.capture()
        committed = self.committed()
        self.assertIn("extra/x.dat", committed)
        self.assertNotIn("extra/y.dat", committed)

    def test_the_byte_refusal_names_the_largest_file_wherever_it_is(self):
        """Review r1 item 4: judged after the whole walk."""
        # The first file alone is over the ceiling, so a walk that refused
        # at the first overage would never name the larger last one.
        self.write(self.line, "a-first/small.dat", "s" * 5000)
        self.write(self.line, "z-last/large.dat", "l" * 9000)
        with mock.patch.object(workspaces, "MAX_BYTES", 4096):
            with self.assertRaises(ContractRefusal) as caught:
                self.prove()
        message = caught.exception.message
        self.assertIn("z-last/large.dat", message)
        self.assertLess(message.index("z-last/"), message.index("a-first/"))

    def test_long_worker_names_keep_the_refusal_bounded_with_its_exits(self):
        """Review r1 concern: worker-chosen names never push the refusal over
        the message bound (which would raise instead of refusing)."""
        for number in range(8):
            parts = [f"{number}" + "d" * 200, "e" * 200, "f" * 200]
            self.write(self.line, "/".join(parts + ["g" * 200]), "x" * 1000)
        from baton_v12 import exits
        with mock.patch.object(workspaces, "MAX_BYTES", 4096):
            with self.assertRaises(ContractRefusal) as caught:
                self.prove()
        self.assertEqual(caught.exception.code, "limit")
        self.assertEqual(len(exits.exits_of(caught.exception)), 2)
        with mock.patch.object(workspaces, "MAX_BYTES", 4096):
            with self.assertRaises(ContractRefusal) as again:
                self.prove()
        # A template carries a placeholder request id, so a repeated refusal
        # journals the same exits (no fresh id per tick).
        self.assertEqual(exits.exits_of(again.exception), exits.exits_of(caught.exception))

    def test_declared_outputs_are_counted_by_the_reservations_capture_uses(self):
        """Review r2 item 2: the profile records its reservations at delivery,
        and the walks count by them, as capture copies by them."""
        from baton_v12.checkpoint_profiles import GitCheckpointProfile
        from tools import stage_execution
        profile = GitCheckpointProfile(stage_execution._git_run, reserved=("handoff/handoff.json",))
        profile.deliver(self.line)
        self.write(self.line, "handoff/handoff.json", "h" * 5000)
        with mock.patch.object(workspaces, "MAX_BYTES", 4096):
            self.prove()
            self.integrity()
        profile.capture(self.line)
        self.assertNotIn("handoff/handoff.json", self.committed())

    def test_the_depth_ceiling_bounds_only_what_is_copied(self):
        """Review r2 item 2: a deep `.git` is not refused for depth; a deep
        copied path still is, naming it."""
        self.write(self.line, ".git/a/b/c/d/e/f/g", "x")
        with mock.patch.object(workspaces, "MAX_DEPTH", 3):
            self.prove()
            self.integrity()
            self.write(self.line, "src/a/b/c/d/e/deep.py", "x")
            with self.assertRaises(ContractRefusal) as caught:
                self.prove()
        self.assertIn("depth ceiling", caught.exception.message)
        self.assertIn("src/a/b/c", caught.exception.message)

    def test_the_workers_git_archive_is_bounded_and_never_blocks_the_turn(self):
        """Review r2 concern: the evidence archive stops at the byte ceiling
        and records the gap; the turn's files are still captured."""
        self.write(self.line, ".git/objects/huge", "z" * 5000)
        self.write(self.line, "src/new.py", "print('n')\n")
        with mock.patch.object(workspaces, "MAX_BYTES", 4096):
            self.capture()
        self.assertIn("src/new.py", self.committed())
        evidence = os.path.join(os.path.dirname(self.repository), "worker-git")
        notes = [one for one in os.listdir(evidence) if one.endswith(".incomplete")]
        self.assertEqual(len(notes), 1)
        with open(os.path.join(evidence, notes[0])) as note:
            self.assertIn("byte ceiling", note.read())
