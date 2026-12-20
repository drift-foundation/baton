"""W6632 — the constrained OCI adapter core.

The acceptance this file answers to, from the bound record:

  golden Docker argv/inspect vectors sharing ONE worker-control
  vocabulary and rejecting unknown or contradictory engine data; exact labels
  and digests surviving restart reconciliation; stop, quiescent, destroyed and
  positive absence all DISTINCT; duplicate starts, stale identities and
  ambiguous multi-match listings failing closed without inferring authority
  from engine state.

The engine is a fake that records every vector and answers whatever the case
needs. That is the point rather than a compromise: the adapter's own boundary
is the vector it builds and the answer it reads, and a real daemon proves the
same thing more slowly and less exactly. The isolated mutable smoke test that
drives a real engine is its own cut, as the acceptance itself separates it.
"""

import json
import os
import re
import shutil
import tempfile
import unittest
from unittest import mock

from baton_v12.contracts import ContractRefusal
from baton_v12.worker_manager import (ControlStore, attempt_logs,
                                      configure_workspace_group,
                                      configured_workspace_group, documents,
                                      exchange, launch, oci, source_boundary,
                                      workspaces)

from . import input_roots, scratch_fixture
from baton_v12.worker_manager.oci import (ENGINES, LABEL_PREFIX,
                                          MAX_DIAGNOSTIC, RESTRICTIONS,
                                          ROOT_NAMES, EnginePort,
                                          destroy_vector, inspect_vector,
                                          list_vector, stop_vector)

# 05R: every execution start delivers its attempt scratch, so this module's
# starts do too (`scratch_fixture`); the classes ABOUT the delivery and its
# absence name `oci.run_vector` / `oci.OciAdapter` themselves.
run_vector = scratch_fixture.run_vector
OciAdapter = scratch_fixture.Adapter

# A sentinel for "the fixture's own authorized root", so a case can ask for
# the default and a case can ask for none, and the two are different requests.
_UNSET = object()

IMAGE = "sha256:" + "a" * 64
# The assignment's own roots, as `assignment_workspace` answers with them, and
# the posture that decides which of them a container may see. Both are REQUIRED
# inputs since the 2026-08-25 ruling: roots alone cannot choose the topology.
# W33936: the deployment's configured workspace group. An execution start
# without one refuses before the engine, so every execution vector below names
# it -- and this module composes ARGV rather than touching a filesystem, so
# what it proves is the composition. The write itself is proved against a real
# daemon in `test_input_delivery`.
# The deployment's configured workspace group. Obtained per case from the
# manager's own record -- see `Adapting.setUp` -- because it is a capability
# rather than an integer; `GROUP` names the class attribute the vector cases
# read so they say which one they mean.
GROUP = None

ROOTS = {"inputs": "/srv/a-1/inputs", "workspace": "/srv/a-1/workspace",
         }
LABELS = {"runtime_attempt_id": "attempt-1",
          "authority_uuid": "2b077949c86e8bef24304f59c28ec398",
          "work_id": "2b077949-W4", "participant": "baton.claude",
          "generation": 1,
          # W16823: the principal and effective scope the claim was authorized
          # for, beside the four-part fence.
          "principal": "principal:org-a", "effective_scope": "scope:deployment",
          "profile_digest": "sha256:" + "b" * 64,
          "policy_digest": "sha256:" + "d" * 64,
          "adapter_digest": "sha256:" + "c" * 64}


class Engine:
    """A fake engine that records every vector and answers a script."""

    def __init__(self, answers=None):
        self.answers = list(answers or [])
        self.vectors = []

    def __call__(self, argv):
        self.vectors.append(list(argv))
        if self.answers:
            return self.answers.pop(0)
        return {"status": 0, "stdout": "", "stderr": ""}


class _Answering(Engine):
    """A recording engine that answers from the vector rather than a script."""

    def __init__(self, answering):
        super().__init__()
        self._answering = answering

    def __call__(self, argv):
        self.vectors.append(list(argv))
        return self._answering(list(argv))


def answer(status=0, stdout="", stderr=""):
    return {"status": status, "stdout": stdout, "stderr": stderr}


def listing(runtime_id="runtime-1", labels=None, engine="docker",
            image=None):
    """One engine listing entry.

    IT NAMES THE IMAGE, because the engine does. Review [P1] required the
    running image to survive restart reconciliation, and it is read from the
    listing rather than from a label -- so a fixture without one is a listing
    no real engine produces.
    """
    labels = LABELS if labels is None else labels
    image = IMAGE if image is None else image
    reported = {f"{LABEL_PREFIX}{name}": str(value)
                for name, value in labels.items()}
    return json.dumps({"ID": runtime_id, "Image": image,
                       "Labels": reported})


def inspection(running, runtime_id="runtime-1"):
    return json.dumps({"Id": runtime_id, "State": {"Running": running}})


class Configured(unittest.TestCase):
    """A case that holds the deployment's configured workspace group.

    W33936 review [P1] made that group a capability read from this manager's
    own record rather than an integer a caller composes -- so even a suite that
    proves ARGV without touching a filesystem needs the record, because the
    group is now a deployment fact and not an operand. The store here exists
    for exactly that one read.
    """

    def setUp(self):
        self._configured = tempfile.TemporaryDirectory(prefix="v12-w6632-cfg-")
        self.addCleanup(self._configured.cleanup)
        self.store = ControlStore.open(
            os.path.join(self._configured.name, "control.sqlite3"),
            incarnation="vector-1",
            clock=lambda: "2026-08-24T00:00:00.000Z")
        self.addCleanup(self.store.close)
        self.group = input_roots.configured_group(self.store)


class TheContextMountIsAnExactUse(unittest.TestCase):
    def setUp(self):
        from tests.manager.test_claude_context import ServingContextCase
        from baton_v12.worker_manager import context_delivery
        self.case = ServingContextCase()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        job, control, composed, attempt, roots = self.case.started()
        self.mount = context_delivery.context_mount_of(control, context_delivery.configured_context_storage(control), attempt_id=attempt)
        worker = self.case.worker_of(composed, "implementation")
        self.adapter = worker._adapter(roots, None, None, worker._adopted({"attempt_id": attempt, "job_id": "job-a"}))
        self.attempt = attempt

    def test_exact_root_and_fixed_target_exclude_storage_and_generation(self):
        from baton_v12.worker_manager import oci
        source, target, writable = self.mount.boundary()
        self.assertEqual(target, "/run/baton/context")
        self.assertTrue(writable)
        self.assertNotEqual(source, str(self.case.context_root))
        self.assertIn("/uses/", source)
        self.assertEqual(oci._context_mounts(self.mount, "execution", []), [(source, target, True)])
        starts = [one for one in self.case.engine.starts if "--entrypoint" not in one]
        self.assertEqual(len(starts), 1)
        # W194457: the shared execution identity, not the historical pair.
        self.assertIn("--user", starts[0])
        self.assertEqual(starts[0][starts[0].index("--user") + 1],
                         f"{os.geteuid()}:{starts[0][starts[0].index('--group-add') + 1]}")

    def test_untyped_wrong_purpose_and_both_overlap_directions_refuse(self):
        from baton_v12.worker_manager import oci
        source, target, unused = self.mount.boundary()
        for capability, posture, others in ((self.mount.boundary(), "execution", []), (self.mount, "consent", []), (self.mount, "execution", [(source + "/home", "/elsewhere", True)]), (self.mount, "execution", [(os.path.dirname(source), "/elsewhere", True)]), (self.mount, "execution", [("/tmp/elsewhere", target + "/home", True)]), (self.mount, "execution", [("/tmp/elsewhere", "/run/baton", True)])):
            with self.subTest(posture=posture, others=others):
                with self.assertRaises(ContractRefusal):
                    oci._context_mounts(capability, posture, others)

    def test_observation_refuses_changed_or_missing_context_mount(self):
        from baton_v12.worker_manager import oci, attempt_runtime_of
        from unittest import mock
        runtime = attempt_runtime_of(self.mount.control, self.attempt)["runtime_id"]
        original = oci._observed_mounts
        good = self.adapter.observe(runtime)
        self.assertNotEqual(good["state"], "uncertain", good)
        for change in (lambda mounts: [one for one in mounts if one["target"] != "/run/baton/context"], lambda mounts: [dict(one, source="/tmp/foreign-context") if one["target"] == "/run/baton/context" else one for one in mounts], lambda mounts: [dict(one, writable=False) if one["target"] == "/run/baton/context" else one for one in mounts]):
            with mock.patch.object(oci, "_observed_mounts", side_effect=lambda value: change(original(value))):
                self.assertEqual(self.adapter.observe(runtime)["state"], "uncertain")


class TheVectorsAreClosedAndOrdered(Configured):
    """GOLDEN VECTORS. No shell, so nothing to escape out of."""

    def test_the_run_vector_is_exact_for_both_engines(self):
        for engine in ENGINES:
            with self.subTest(engine=engine):
                argv = run_vector(engine, image_digest=IMAGE, labels=LABELS,
                                  assignment_roots=ROOTS, posture="execution", workspace_group=self.group,
                                  name="baton-op-1")
                self.assertEqual(argv[:5],
                                 [engine, "run", "--detach", "--name",
                                  "baton-op-1"])
                # THE IMAGE IS LAST and is a digest, so no caller value can be
                # read as an argument to the engine itself.
                self.assertEqual(argv[-1], IMAGE)
                # 5 for the head, 2 for the configured workspace group,
                # 22 for the restrictions (W202663 adds the disposable
                # legacy-log decoy tmpfs beside the two scratch tmpfs
                # entries), 20 for the TEN
                # labels, 1 for the image and 1 for `--read-only`, which is the
                # only flag carrying no value. Eight since review [P1] put the
                # policy digest among them: the engine reports the image it is
                # running and has never heard of a policy, so a label is the
                # only way that half of the resolved identity survives a
                # restart. TEN since W16823 put the principal and the effective
                # scope beside the four-part fence: two endpoint addresses the
                # authority maps to one principal produced two unrelated label
                # sets, so one principal's runtimes read as two independent
                # identities to anything listing them.
                # W33936 adds `--group-add <gid>`: an execution runtime is
                # given the deployment's configured workspace group, and one
                # without it refuses before the engine rather than starting a
                # worker that cannot write its own workspace.
                # W325695: UNCHANGED AT 51, and that is the correction. An
                # earlier cut of that Work put the four private verifier roots
                # into `SCRATCH_MOUNTS`, which this table composes for every
                # run, so this vector grew eight words with nothing selecting
                # them. The roots are now composed only for a runtime holding
                # a layout delivery -- see
                # `tests/manager/test_verifier_topology.py` -- and this
                # ordinary vector is argv-identical to before that Work.
                # 05R: 55 WITH THE TWO SCRATCH BINDS every execution start now
                # carries (the attempt scratch and the verifier's temp), which
                # are asserted exactly; the rest is still the 51.
                # Job 063: 56 and 52 with Docker's own `--init`.
                # 07X: 62, with the verifier's HOME, cache and bytecode binds.
                self.assertEqual(len(argv), 62)
                self.assertEqual(len(scratch_fixture.without(argv)), 52)
                self.assertEqual(
                    len([one for one in argv if one == "--tmpfs"]),
                    len(source_boundary.SCRATCH_MOUNTS) + 1)

    def test_every_restriction_is_present_and_unconditional(self):
        """A policy a caller can turn off is a default."""
        argv = run_vector("docker", image_digest=IMAGE, labels=LABELS,
                          assignment_roots=ROOTS, posture="execution", workspace_group=self.group,
                          name="baton-op-1")
        # PAIRWISE, because two restrictions share the `--security-opt` flag
        # and two share `--tmpfs`: asking for the first occurrence would let a
        # second one go missing without this noticing.
        pairs = [(argv[at], argv[at + 1] if at + 1 < len(argv) else None)
                 for at in range(len(argv))]
        # W194457: THE EXECUTION IDENTITY IS THE DEPLOYMENT'S SHARED ONE.
        # `--user` is substituted at composition from
        # `workspaces.identity_for`, whose uid is this manager's own
        # euid and whose gid is the minted workspace group. The pinned
        # pair in `RESTRICTIONS` is what a reader sees when nothing
        # overrides it, and a CONSENT runtime still gets exactly it.
        shared = f"{os.geteuid()}:{self.group.gid}"
        for flag, value in RESTRICTIONS:
            with self.subTest(flag=flag, value=value):
                if flag == "--user":
                    value = shared
                if value is None:
                    self.assertIn(flag, argv)
                else:
                    self.assertIn((flag, value), pairs)
        self.assertIn("--read-only", argv)
        self.assertEqual(argv[argv.index("--network") + 1], "none")
        self.assertEqual(argv[argv.index("--user") + 1], shared)
        self.assertEqual(argv[argv.index("--cap-drop") + 1], "ALL")

    def test_docker_init_is_pid_1_in_every_posture(self):
        """Job 063: `docker stop` ended a worker only at its timeout (137)
        because Python as PID 1 ignored SIGTERM. Docker's own init forwards
        it, so every started container carries `--init` exactly once, before
        the image."""
        for posture, group in (("execution", self.group), ("consent", None)):
            with self.subTest(posture=posture):
                argv = run_vector("docker", image_digest=IMAGE, labels=LABELS,
                                  assignment_roots=ROOTS, posture=posture,
                                  workspace_group=group, name="baton-op-1")
                self.assertEqual(argv.count("--init"), 1, argv)
                self.assertLess(argv.index("--init"), argv.index(IMAGE))

    def test_the_labels_are_the_frozen_contracts_own_set_in_its_own_order(self):
        argv = run_vector("docker", image_digest=IMAGE, labels=LABELS,
                          assignment_roots=ROOTS, posture="execution", workspace_group=self.group,
                          name="baton-op-1")
        written = [argv[at + 1] for at, piece in enumerate(argv)
                   if piece == "--label"]
        self.assertEqual(
            written,
            [f"{LABEL_PREFIX}{name}={LABELS[name]}"
             for name in documents.RUNTIME_LABELS],
            "the label order is the contract's, not a dict's")

    def test_a_label_set_that_is_not_the_contracts_is_refused(self):
        for what, labels in [("a missing member",
                              {name: value for name, value in LABELS.items()
                               if name != "work_id"}),
                             ("an invented member",
                              {**LABELS, "bearer": "secret"})]:
            with self.subTest(what=what):
                with self.assertRaises(ContractRefusal):
                    run_vector("docker", image_digest=IMAGE, labels=labels,
                               assignment_roots=ROOTS, posture="execution", workspace_group=self.group,
                               name="baton-op-1")

    def test_a_label_carrying_a_line_break_is_refused(self):
        with self.assertRaises(ContractRefusal) as caught:
            run_vector("docker", image_digest=IMAGE,
                       assignment_roots=ROOTS, posture="execution",
                       workspace_group=self.group,
                       labels={**LABELS, "work_id": "W4\nW5"},
                       name="baton-op-1")
        self.assertIn("line break", caught.exception.message)

    def test_an_image_that_is_not_a_digest_is_refused(self):
        """A tag is a name somebody can move, and a runtime started from a
        moved tag is one nobody can say the contents of afterwards."""
        for image in ("worker:latest", "sha256:short", "", "sha256:" + "A" * 64):
            with self.subTest(image=image):
                with self.assertRaises(ContractRefusal):
                    run_vector("docker", image_digest=image, labels=LABELS,
                               assignment_roots=ROOTS, posture="execution", workspace_group=self.group,
                               name="baton-op-1")

    def test_an_engine_this_adapter_does_not_speak_is_refused(self):
        # W384870: "podman" is refused like any other name since its removal.
        for engine in ("kubectl", "docker ", "DOCKER", "", "podman"):
            with self.subTest(engine=engine):
                with self.assertRaises(ContractRefusal):
                    list_vector(engine, labels=LABELS)

    def test_the_query_vectors_name_one_exact_identity(self):
        self.assertEqual(inspect_vector("docker", runtime_id="r-1"),
                         ["docker", "inspect", "--type", "container",
                          "--format", "{{json .}}", "r-1"])
        self.assertEqual(stop_vector("docker", runtime_id="r-1"),
                         ["docker", "stop", "--time", "30", "r-1"])
        self.assertEqual(destroy_vector("docker", runtime_id="r-1"),
                         ["docker", "rm", "--force", "--volumes", "r-1"])

    def test_the_listing_selects_candidates_and_never_pre_compares_identity(
            self):
        """REVISED under review [P0]'s explicit case-specific confirmation.

        It used to require a filter for EVERY label, which pinned the defect:
        a real engine applies every filter before returning a row, so a
        runtime from this exact attempt under an old policy never reached the
        adapter at all, and `start` read the empty result as "nothing exists".

        Discovery has to be broader than comparison. The engine answers which
        runtimes belong to this ATTEMPT; the adapter decides in process
        whether each one is this delivery's.
        """
        argv = list_vector("docker", labels=LABELS)
        filters = [argv[at + 1] for at, piece in enumerate(argv)
                   if piece == "--filter"]
        # REVISED A SECOND TIME under review [P0]'s explicit confirmation, and
        # the second revision is the general rule the first one missed. It
        # required the attempt AND the four parts of the assignment, which
        # still let the engine pre-compare `generation` — so a runtime under
        # an old generation was hidden exactly as the digests had been.
        #
        # ANY assignment fact used as a filter hides a runtime that
        # contradicts it, and a contradictory runtime is what this adapter
        # exists to refuse. The one label that selects is the one that answers
        # "is this runtime this attempt's".
        self.assertEqual(
            filters,
            [f"label={LABEL_PREFIX}runtime_attempt_id="
             f"{LABELS['runtime_attempt_id']}"],
            "the candidate selector is the attempt id and nothing else")
        # NOTHING ELSE IS AMONG THEM — not the digests, and not the four
        # assignment parts either. A label used as a filter is a runtime the
        # engine hides rather than one this adapter refuses.
        for name in documents.RUNTIME_LABELS:
            if name == "runtime_attempt_id":
                continue
            with self.subTest(label=name):
                self.assertNotIn(f"label={LABEL_PREFIX}{name}={LABELS[name]}",
                                 filters)

    def test_the_whole_label_set_is_still_owned_before_the_engine_is_asked(
            self):
        """Narrowing the FILTERS did not narrow the ownership. An invented or
        malformed label still refuses before anything is listed."""
        for what, labels in (("an invented member",
                              {**LABELS, "bearer": "secret"}),
                             ("a missing member",
                              {name: value for name, value in LABELS.items()
                               if name != "policy_digest"}),
                             ("a text-shaped digest",
                              dict(LABELS, policy_digest="policy-latest"))):
            with self.subTest(what=what):
                with self.assertRaises(ContractRefusal):
                    list_vector("docker", labels=labels)

    def test_digest_and_generation_labels_keep_their_semantic_types(self):
        """The adapter reconciles these values, so text-shaped substitutes
        are not the exact profile, adapter, or assignment generation."""
        for name, value in (("profile_digest", "profile-latest"),
                            ("adapter_digest", "adapter-latest"),
                            ("generation", -1)):
            with self.subTest(name=name, value=value):
                with self.assertRaises(ContractRefusal):
                    run_vector("docker", image_digest=IMAGE,
                               labels={**LABELS, name: value},
                               assignment_roots=ROOTS, posture="execution", workspace_group=self.group,
                               name="baton-op-1")


class AMountIsCanonicalAndNeverTheHosts(Configured):

    def mount(self, **overrides):
        one = {"source": "/srv/a-1/workspace", "target": "/workspace",
               "writable": True}
        one.update(overrides)
        return run_vector("docker", image_digest=IMAGE, labels=LABELS,
                          assignment_roots=ROOTS, posture="execution", workspace_group=self.group,
                          name="baton-op-1", mounts=[one])

    def test_the_assignment_root_contract_is_artifact_neutral(self):
        """The core adapter may know generic input and workspace roots, but
        must not require a Git-specific root from every assignment."""
        self.assertEqual(ROOT_NAMES, ("inputs", "workspace"))
        run_vector(
            "docker", image_digest=IMAGE, labels=LABELS,
            assignment_roots={"inputs": "/srv/a-1/inputs",
                              "workspace": "/srv/a-1/workspace"},
            posture="execution", workspace_group=self.group, name="baton-op-1")

    def test_a_writable_and_a_read_only_mount_are_spelled_apart(self):
        self.assertIn("type=bind,source=/srv/a-1/workspace,"
                      "target=/workspace,readonly=false",
                      self.mount())
        self.assertIn("type=bind,source=/srv/a-1/inputs,target=/inputs,readonly=true",
                      self.mount(source="/srv/a-1/inputs", target="/inputs",
                                 writable=False))

    def test_the_engine_and_the_hosts_own_state_are_never_mounted(self):
        """Each of these is a way to hand a worker the manager's own authority
        or the engine itself."""
        for source in ("/var/run/docker.sock", "/run/podman/podman.sock",
                       "/proc", "/sys/fs/cgroup", "/etc/shadow", "/root/.ssh",
                       "/dev/mem"):
            with self.subTest(source=source):
                with self.assertRaises(ContractRefusal) as caught:
                    self.mount(source=source)
                self.assertEqual(
                    (caught.exception.category, caught.exception.code),
                    ("policy", "denied"))

    def test_a_repository_outside_assignment_owned_roots_is_not_mountable(self):
        """A denylist cannot prove that a host path belongs to this assignment.

        Repository internals are explicitly outside the worker boundary even
        when their spelling does not happen to begin with a listed system
        prefix. The adapter needs the assignment-owned roots to distinguish
        them from legitimate inputs and workspace mounts.
        """
        with self.assertRaises(ContractRefusal) as caught:
            self.mount(source="/srv/repositories/baton/.git")
        self.assertEqual(
            (caught.exception.category, caught.exception.code),
            ("policy", "denied"))

    def test_a_path_that_is_not_canonical_is_refused(self):
        for what, one in [("a relative source", {"source": "ws"}),
                          ("a relative target", {"target": "workspace"}),
                          ("a traversal", {"source": "/srv/../etc"}),
                          ("an engine separator", {"source": "/srv/a:b"})]:
            with self.subTest(what=what):
                with self.assertRaises(ContractRefusal):
                    self.mount(**one)

    def test_a_target_traversal_is_not_normalized_into_another_location(self):
        """The spelling is checked before `normpath` erases the traversal.

        Accepting `/workspace/../etc` and emitting `/etc` silently moves the
        assignment's writable bind over the image filesystem rather than the
        target the topology named.
        """
        with self.assertRaises(ContractRefusal):
            self.mount(target="/workspace/../etc")

    def test_a_mount_reaches_the_engine_only_in_canonical_spelling(self):
        argv = self.mount(source="/srv/a-1//workspace/./",
                          target="/workspace/./")
        rendered = argv[argv.index("--mount") + 1]
        self.assertEqual(
            rendered,
            "type=bind,source=/srv/a-1/workspace,target=/workspace,"
            "readonly=false")

    def test_only_this_assignments_own_material_is_mountable(self):
        """PROVED TO BE OURS, not proved not to be theirs.

        Ruled 2026-08-25, replacing a denylist. A denylist answers "is this one
        of the bad ones" when the rule is "is this one of OURS" -- so a
        repository path that happened not to match a listed prefix was
        mountable, and every new spelling needed a new entry.
        """
        for what, source in [
                ("a repository", "/srv/repositories/baton/objects"),
                ("another assignment's inputs", "/srv/a-2/inputs"),
                ("a root that merely shares a prefix", "/srv/a-1/inputs-2"),
                ("the host's own state", "/etc/shadow"),
                ("the engine", "/var/run/docker.sock")]:
            with self.subTest(what=what):
                with self.assertRaises(ContractRefusal) as caught:
                    self.mount(source=source)
                self.assertEqual(
                    (caught.exception.category, caught.exception.code),
                    ("policy", "denied"))
                self.assertIn("not this assignment's material",
                              caught.exception.message)

    def test_delivered_inputs_are_evidence_rather_than_scratch(self):
        """Read-only under `inputs`, read/write only under `workspace`."""
        self.assertIn("source=/srv/a-1/inputs/tree,target=/inputs,"
                      "readonly=true",
                      "".join(self.mount(source="/srv/a-1/inputs/tree",
                                         target="/inputs", writable=False)))
        with self.assertRaises(ContractRefusal) as caught:
            self.mount(source="/srv/a-1/inputs/tree", target="/inputs",
                       writable=True)
        self.assertIn("writes only under its workspace",
                      caught.exception.message)

    def test_a_consent_container_mounts_nothing(self):
        """ROOTS ALONE CANNOT CHOOSE THE TOPOLOGY, which is why the posture is
        its own required input: a consent container that could see the inputs
        would be the promotion the two-container topology exists to prevent.
        """
        with self.assertRaises(ContractRefusal) as caught:
            run_vector("docker", image_digest=IMAGE, labels=LABELS,
                       assignment_roots=ROOTS, posture="consent",
                       name="baton-op-1",
                       mounts=[{"source": "/srv/a-1/inputs",
                                "target": "/inputs", "writable": False}])
        self.assertIn("mounts nothing", caught.exception.message)
        # ...and it still starts, with no mount at all.
        argv = run_vector("docker", image_digest=IMAGE, labels=LABELS,
                          assignment_roots=ROOTS, posture="consent",
                          name="baton-op-1")
        self.assertNotIn("--mount", argv)

    def test_both_roots_and_posture_are_required_and_closed(self):
        for what, call in [
                ("no roots", lambda: run_vector(
                    "docker", image_digest=IMAGE, labels=LABELS,
                    posture="execution", workspace_group=self.group, name="baton-op-1",
                    assignment_roots={"inputs": "/srv/a-1/inputs"})),
                ("a root that is not absolute", lambda: run_vector(
                    "docker", image_digest=IMAGE, labels=LABELS,
                    posture="execution", workspace_group=self.group, name="baton-op-1",
                    assignment_roots={**ROOTS, "workspace": "workspace"})),
                ("a posture this build does not have", lambda: run_vector(
                    "docker", image_digest=IMAGE, labels=LABELS,
                    assignment_roots=ROOTS, posture="admin",
                    name="baton-op-1"))]:
            with self.subTest(what=what):
                with self.assertRaises(ContractRefusal):
                    call()

    def test_assignment_roots_cannot_overlap(self):
        """A source inside two roots has no unique posture authority.

        The approved API explicitly refuses ambiguous/overlapping roots. If
        workspace sits below inputs, `_mounts` currently classifies it by the
        first matching root and silently changes whether it may be writable.
        """
        overlapping = {"inputs": "/srv/a-1", "workspace": "/srv/a-1/workspace",
                       }
        with self.assertRaises(ContractRefusal):
            run_vector("docker", image_digest=IMAGE, labels=LABELS,
                       assignment_roots=overlapping, posture="execution", workspace_group=self.group,
                       name="baton-op-1")

    def test_a_symlink_descendant_cannot_escape_an_assignment_root(self):
        """Lexical containment is not mount authority.

        The engine resolves a bind source on the host. A symlink planted under
        the writable workspace must not turn an apparently owned spelling into
        an arbitrary host mount.
        """
        with tempfile.TemporaryDirectory() as root:
            roots = {name: os.path.join(root, name)
                     for name in ("inputs", "workspace")}
            for place in roots.values():
                os.mkdir(place)
            outside = os.path.join(root, "outside")
            os.mkdir(outside)
            escape = os.path.join(roots["workspace"], "escape")
            os.symlink(outside, escape)
            with self.assertRaises(ContractRefusal):
                run_vector(
                    "docker", image_digest=IMAGE, labels=LABELS,
                    assignment_roots=roots, posture="execution", workspace_group=self.group,
                    name="baton-op-1",
                    mounts=[{"source": escape, "target": "/workspace",
                             "writable": True}])

    def test_the_engine_is_handed_what_this_adapter_proved(self):
        """The other half of resolving: proving the resolved path and then
        emitting the SPELLING would leave the engine free to resolve it again,
        which is the same defect with an extra step."""
        with tempfile.TemporaryDirectory() as root:
            real = os.path.join(root, "real")
            os.mkdir(real)
            for name in ROOT_NAMES:
                os.mkdir(os.path.join(real, name))
            linked = os.path.join(root, "linked")
            os.symlink(real, linked)
            roots = {name: os.path.join(linked, name) for name in ROOT_NAMES}
            tree = os.path.join(roots["workspace"], "tree")
            os.mkdir(tree)
            argv = run_vector(
                "docker", image_digest=IMAGE, labels=LABELS,
                assignment_roots=roots, posture="execution", workspace_group=self.group,
                name="baton-op-1",
                mounts=[{"source": tree, "target": "/workspace",
                         "writable": True}])
            rendered = argv[argv.index("--mount") + 1]
            self.assertIn(f"source={os.path.realpath(tree)},", rendered)
            self.assertNotIn(f"source={tree},", rendered)

    def test_two_roots_that_are_the_same_place_are_refused(self):
        """Equality is containment's degenerate case with the same defect: a
        source under it belongs to two roots at once."""
        same = dict(ROOTS)
        same["workspace"] = same["inputs"]
        with self.assertRaises(ContractRefusal) as caught:
            run_vector("docker", image_digest=IMAGE, labels=LABELS,
                       assignment_roots=same, posture="execution", workspace_group=self.group,
                       name="baton-op-1")
        self.assertIn("no unique posture authority", caught.exception.message)

    def test_a_symlinked_root_and_a_symlinked_source_agree(self):
        """Resolution is applied to BOTH sides or it decides nothing: a
        resolved source compared against an unresolved root would refuse every
        legitimate mount under a symlinked root."""
        with tempfile.TemporaryDirectory() as root:
            real = os.path.join(root, "real")
            os.makedirs(os.path.join(real, "workspace", "tree"))
            for name in ROOT_NAMES:
                if name != "workspace":
                    os.mkdir(os.path.join(real, name))
            linked = os.path.join(root, "linked")
            os.symlink(real, linked)
            roots = {name: os.path.join(linked, name) for name in ROOT_NAMES}
            argv = run_vector(
                "docker", image_digest=IMAGE, labels=LABELS,
                assignment_roots=roots, posture="execution", workspace_group=self.group,
                name="baton-op-1",
                mounts=[{"source": os.path.join(real, "workspace", "tree"),
                         "target": "/workspace", "writable": True}])
            self.assertIn("--mount", argv)

    def test_nested_mount_sources_and_targets_are_ambiguous(self):
        """No mount may hide or alias a second mount by containment."""
        cases = [
            ("sources",
             [{"source": "/srv/a-1/workspace/tree", "target": "/one",
               "writable": True},
              {"source": "/srv/a-1/workspace/tree/child", "target": "/two",
               "writable": True}]),
            ("targets",
             [{"source": "/srv/a-1/workspace/one", "target": "/workspace",
               "writable": True},
              {"source": "/srv/a-1/workspace/two",
               "target": "/workspace/child", "writable": True}]),
        ]
        for what, mounts in cases:
            with self.subTest(what=what):
                with self.assertRaises(ContractRefusal):
                    run_vector("docker", image_digest=IMAGE, labels=LABELS,
                               assignment_roots=ROOTS, posture="execution", workspace_group=self.group,
                               name="baton-op-1", mounts=mounts)

    def test_two_mounts_cannot_land_on_one_target(self):
        with self.assertRaises(ContractRefusal) as caught:
            run_vector("docker", image_digest=IMAGE, labels=LABELS,
                       assignment_roots=ROOTS, posture="execution", workspace_group=self.group,
                       name="baton-op-1",
                       mounts=[{"source": "/srv/a-1/workspace/a",
                                "target": "/w", "writable": True},
                               {"source": "/srv/a-1/inputs/b",
                                "target": "/w", "writable": False}])
        self.assertIn("would hide the first", caught.exception.message)


class Adapting(Configured):
    """The adapter's own doors, over a fake engine and REAL roots.

    RECERTIFIED, and the word matters. Approver ruling M34916 authorizes a
    fresh certification of this module because its uncommitted assertions were
    destroyed and no authoritative copy exists; nothing below is a
    reconstruction of what they said. What they were is recorded as
    unavailable and stays that way.

    What changed, and why the fixture grew two things it did not have:

      * W26291 made a launch document REQUIRED of every execution start. The
        adapter refuses without one, so a fixture that has none proves the
        refusal and nothing past it -- which is what the twelve stale cases
        were doing.
      * W33936 makes an execution start prove its workspace root's group and
        mode immediately before the engine. That is a question about a real
        directory, so this fixture allocates one through the canonical
        `assignment_workspace` rather than naming a path that does not exist.

    The ENGINE stays fake, which is this module's whole design: the adapter's
    boundary is the vector it composes and the answer it reads, and a real
    daemon proves the same thing more slowly and less exactly. What is real
    here is only what the adapter now insists on being real.
    """

    # ONE RESOLVED IDENTITY, and it AGREES with `LABELS` — because that is
    # the contract now: what a delivery is started under and what its runtime
    # is labelled with are one account, and a fixture whose two halves
    # disagreed would make every case here refuse for the mismatch.
    IDENTITY = {"image_digest": IMAGE,
                "profile_digest": LABELS["profile_digest"],
                "policy_digest": LABELS["policy_digest"],
                "adapter_digest": LABELS["adapter_digest"]}

    def setUp(self):
        super().setUp()
        self._home = tempfile.TemporaryDirectory(prefix="v12-w6632-")
        self.addCleanup(self._cleanup)
        self.home = self._home.name
        self.storage = os.path.join(self.home, "storage")
        os.makedirs(self.storage)
        self.live_roots = workspaces.assignment_workspace(
            self.group, self.storage, "attempt-1")
        self._launches = 0

    def _cleanup(self):
        for current, directories, files in os.walk(self.home):
            for name in directories + files:
                try:
                    os.chmod(os.path.join(current, name), 0o700)
                except OSError:
                    pass
            try:
                os.chmod(current, 0o700)
            except OSError:
                pass
        self._home.cleanup()

    def launched(self, attempt_id="attempt-1"):
        """One materialized launch document, authored by the manager.

        Per adapter rather than per attempt: a refused start DISCARDS the
        delivery, so handing a second adapter the same one would hand it a
        document the first tore down.

        The attempt is an operand because a start labels the runtime for one
        attempt and carries that attempt's launch document; a case about a
        DIFFERENT attempt's start needs the matching delivery or it measures
        the adapter's one-delivery-one-attempt refusal instead of its subject.
        """
        self._launches += 1
        home = os.path.join(self.home, f"launch-{self._launches}")
        os.makedirs(home, exist_ok=True)
        os.makedirs(os.path.join(home, "responses", attempt_id), exist_ok=True)
        return launch.materialize(
            home, attempt_id=attempt_id, session=f"session-{attempt_id}",
            contract="exercise the constrained OCI adapter",
            role="implementer")

    def adapter(self, *answers, engine="docker", identity=None, roots=None,
                launch_delivery=False, workspace_group=_UNSET,
                network=_UNSET, interactive=_UNSET, answering=None):
        """One adapter over a recording engine.

        `answering` replaces the scripted answer list with a CALLABLE over the
        vector, for the one case that needs the engine to behave like an
        engine rather than replay a fixed sequence: W83781's fresh-attempt
        start has to be handed a daemon that is still holding another
        Authority's container and honours the attempt-id selector, because a
        start against an empty engine would prove nothing about selection.
        """
        self.engine = Engine(answers) if answering is None \
            else _Answering(answering)
        # W38956's two start operands. `_UNSET` means "do not name it", which
        # is a DIFFERENT request from naming its default -- the whole property
        # under test is that an adapter which names neither composes exactly
        # what it composed before they existed.
        extra = {}
        if network is not _UNSET:
            extra["network"] = network
        if interactive is not _UNSET:
            extra["interactive"] = interactive
        # The identity is passed THROUGH rather than copied, so a case may
        # hand this door something that is not a document at all -- which is
        # one of the things the door has to refuse.
        return OciAdapter(engine, self.engine,
                          identity=self.IDENTITY if identity is None
                          else identity,
                          assignment_roots=dict(roots if roots is not None
                                                else self.live_roots),
                          posture="execution",
                          workspace_group=(self.group
                                           if workspace_group is _UNSET
                                           else workspace_group),
                          launch_delivery=(self.launched()
                                           if launch_delivery is False
                                           else launch_delivery),
                          **extra)


class AnExecutionStartWithoutItsScratchNeverReachesTheEngine(Adapting):
    """05R (the 05J round-3 review, item 6): the refusal at the OCI boundary,
    through the adapter's own `start`, for a composition that omitted the
    delivery. Zero `run` vectors, and the sentence says no command fixes it."""

    def test_the_start_is_refused_and_no_container_is_created(self):
        adapter = self.adapter(answer(stdout=""), answer(stdout="runtime-1\n"))
        adapter.scratch_delivery = None
        with self.assertRaises(ContractRefusal) as refused:
            adapter.start({"labels": dict(LABELS), "operation_id": "runtime.start:1"})
        self.assertIn(oci.MISSING_SCRATCH, refused.exception.message)
        self.assertIn("No supported command fixes this", refused.exception.message)
        # 05R round 4 (G3a): and the adapter's own start keeps it as the exit.
        self.assertEqual(refused.exception.exits, [{"label": "none", "command": None,
                                                    "text": oci.MISSING_SCRATCH[oci.MISSING_SCRATCH.index("No supported command"):]}])
        self.assertFalse([one for one in self.engine.vectors if one[1:2] == ["run"]], self.engine.vectors)

    def lost_verifier_start(self, integration_start=False):
        """LABELLED SIMULATION: the verifier's directory is gone from this case's own
        delivered scratch when the adapter's own `start` composes the vector (after
        the manager journalled the start)."""
        from baton_v12.worker_manager import temp_space
        adapter = self.adapter(answer(stdout=""), answer(stdout="runtime-1\n"))
        adapter.scratch_delivery = scratch_fixture.delivered(self)
        adapter.integration_start = integration_start
        os.rmdir(os.path.join(adapter.scratch_delivery, temp_space.VERIFIER_DIRECTORY))
        with self.assertRaises(ContractRefusal) as refused:
            adapter.start({"labels": dict(LABELS), "operation_id": "runtime.start:1"})
        self.assertFalse([one for one in self.engine.vectors if one[1:2] == ["run"]], self.engine.vectors)
        self.assertIn("the credential delivery is", refused.exception.message)
        return refused.exception

    def test_rc11_an_integration_start_states_05rs_remedy_for_a_lost_verifier_directory(self):
        """rc.11 batch (owner option C; merge review r1, B1/B2): through the
        adapter's own start, an INTEGRATION start's refusal says that no
        supported command fixes it and that `temp_space.deliver` delivers the
        scratch, after the credential settlement, with the `none` exit."""
        from baton_v12.worker_manager import temp_space
        refused = self.lost_verifier_start(integration_start=True)
        self.assertEqual((refused.category, refused.code), ("policy", "denied"))
        self.assertIn("carries no verifier temp directory " + temp_space.VERIFIER_DIRECTORY, refused.message)
        self.assertIn("No supported command fixes this", refused.message)
        self.assertIn("`temp_space.deliver`", refused.message)
        for phase in (temp_space.VERIFIER_EXIT, temp_space.VERIFIER_STARTED, "re-run its Job"):
            self.assertNotIn(phase, refused.message)
        self.assertEqual(refused.exits, [{"label": "none", "command": None, "text": oci._SCRATCH_REMEDY}])

    def test_rc11_a_phase_start_keeps_05ss_post_journal_refusal(self):
        """rc.11 batch: a phase start (the default) keeps 05S's: the verifier
        classification, `VERIFIER_STARTED`, and no promised re-run."""
        from baton_v12.worker_manager import temp_space
        refused = self.lost_verifier_start()
        self.assertEqual((refused.category, refused.code, refused.temp_space_new_run), ("integrity", "path", False))
        self.assertIn(temp_space.VERIFIER_STARTED, refused.message)
        self.assertNotIn(temp_space.VERIFIER_EXIT, refused.message)
        self.assertNotIn(oci._SCRATCH_REMEDY, refused.message)

    def test_the_same_start_with_its_delivery_runs_with_both_binds(self):
        adapter = self.adapter(answer(stdout=""), answer(stdout="runtime-1\n"))
        adapter.start({"labels": dict(LABELS), "operation_id": "runtime.start:1"})
        started = [one for one in self.engine.vectors if one[1:2] == ["run"]]
        self.assertEqual(len(started), 1)
        self.assertEqual([one for one in started[0] if "/scratch" in one], scratch_fixture.operands())


class TheRootThatWasProvedIsTheRootThatIsMounted(Adapting):
    """W19784 second review [P0], 2026-08-27.

    THE AUTHORIZATION AND THE MOUNT WERE TWO OPERATIONS. The manager proved
    one directory named the live assignment, this attempt and the claimed
    input digest -- and then called an adapter whose mount plan is owned at
    CONSTRUCTION and independent of that value. `_mounts` proves containment
    and writability, and none of that says WHICH of an assignment's two roots
    a bind names or where it lands: the sibling workspace is contained and
    readable too, and `/inputs` is a target this manager never fixes.

    So a worker could be started over material nothing had authorized, and
    every check that ran said yes, because each was about a different value.
    """

    def mounted(self, source, target="/input", writable=False):
        return {"source": source, "target": target, "writable": writable}

    def started(self, mounts, authorized=_UNSET, answers=None):
        # The duplicate probe runs FIRST and answers an empty listing, then the
        # run itself. Both are the ordinary shape; this rule sits before both,
        # so the refusing cases never consume either.
        engine = Engine(answers or [answer(stdout=""),
                                    answer(stdout="runtime-1\n")])
        self.engine = engine
        adapter = OciAdapter("docker", engine, identity=self.IDENTITY,
                             assignment_roots=dict(self.live_roots),
                             posture="execution", workspace_group=self.group,
                             launch_delivery=self.launched(), mounts=mounts)
        request = {"labels": LABELS, "operation_id": "runtime.start:1"}
        if authorized is _UNSET:
            authorized = self.live_roots["inputs"]
        if authorized is not None:
            request["input_root"] = authorized
        return adapter.start(request)

    def test_the_authorized_root_reaches_the_engine_argv_exactly(self):
        """The bytes, not the intention. This is the integration half the
        review asked for: what the engine is actually told."""
        self.started([self.mounted(self.live_roots["inputs"])])
        argv = self.engine.vectors[-1]
        binds = [argv[at + 1] for at, flag in enumerate(argv)
                 if flag == "--mount"]
        self.assertIn(
            f"type=bind,source={self.live_roots['inputs']},"
            f"target=/input,readonly=true", binds)
        # AND EXACTLY ONE lands there, so the engine is never the party
        # deciding which of two the worker reads.
        self.assertEqual([one for one in binds if ",target=/input," in one],
                         [f"type=bind,source={self.live_roots['inputs']},"
                          f"target=/input,readonly=true"])

    def test_a_plan_naming_the_sibling_workspace_never_reaches_the_engine(
            self):
        """The exact defect. `workspace` is this assignment's own root and
        passes containment; it is not the directory that was proved."""
        with self.assertRaises(ContractRefusal) as caught:
            self.started([self.mounted(ROOTS["workspace"])])
        self.assertEqual(caught.exception.category, "policy")
        self.assertEqual(self.engine.vectors, [],
                         "a refused plan still reached the engine")

    def test_a_plan_that_mounts_no_input_root_never_reaches_the_engine(self):
        """Omission is a way to be wrong too: a container with nothing at
        `/input` is one whose worker cannot read the assignment it was proved
        against, and the manager authorized a root that went nowhere."""
        with self.assertRaises(ContractRefusal):
            self.started([self.mounted(ROOTS["workspace"],
                                       target="/workspace", writable=True)])
        self.assertEqual(self.engine.vectors, [])

    def test_the_authorized_root_at_another_target_is_not_the_input_root(self):
        """`/inputs` is a path this manager never fixes and the worker never
        reads. A plan that lands the proved source there has mounted nothing
        at `/input`, whatever it looks like."""
        with self.assertRaises(ContractRefusal):
            self.started([self.mounted(ROOTS["inputs"], target="/inputs")])
        self.assertEqual(self.engine.vectors, [])

    def test_the_authorized_root_is_never_mounted_writable(self):
        """The input is the evidence the result is measured against, so a
        runtime that could edit it could edit what it is judged by."""
        with self.assertRaises(ContractRefusal):
            self.started([self.mounted(ROOTS["inputs"], writable=True)])
        self.assertEqual(self.engine.vectors, [])

    def test_a_spelling_that_normalizes_onto_the_fixed_path_is_not_it(self):
        """W19784 third review [P1], at this boundary too.

        `/else/../input` normalizes to `/input`, so a rule that normalized
        FIRST would accept a plan naming a path this manager never fixed and
        call it the fixed one. The spelling is refused before normalization can
        erase it, on both sides of the bind -- a caller writing `..` is asking
        this adapter to compute a path rather than name one.
        """
        for what, mount in (
                ("a target that traverses onto the fixed path",
                 self.mounted(ROOTS["inputs"], target="/else/../input")),
                ("a source that traverses onto the proved root",
                 self.mounted(ROOTS["inputs"] + "/../inputs")),
                ("a target carrying the engine's own separator",
                 self.mounted(ROOTS["inputs"], target="/input:2"))):
            with self.subTest(what=what):
                with self.assertRaises(ContractRefusal) as caught:
                    self.started([mount])
                self.assertEqual(caught.exception.code, "path")
                self.assertEqual(self.engine.vectors, [])

    def test_two_binds_on_the_fixed_path_leave_the_engine_deciding(self):
        with self.assertRaises(ContractRefusal):
            self.started([self.mounted(ROOTS["inputs"]),
                          self.mounted(ROOTS["inputs"] + "/nested")])
        self.assertEqual(self.engine.vectors, [])

    def test_without_an_authorized_root_nothing_may_claim_the_fixed_path(self):
        """ABSENCE IS DECIDED TOO. With nothing proved there is nothing a
        `/input` bind could be, and "the manager did not say" is not a reason
        to expose an unproved directory at the path the worker trusts."""
        with self.assertRaises(ContractRefusal) as caught:
            self.started([self.mounted(ROOTS["inputs"])], authorized=None)
        self.assertEqual(caught.exception.category, "policy")
        self.assertEqual(self.engine.vectors, [])

    def test_a_delivery_with_neither_starts_normally(self):
        """The runtime half of this adapter is constructible and startable
        without an input delivery at all -- that is what a consent container
        and every pre-W19784 case are -- so the new rule must not have made an
        empty plan unstartable."""
        started = self.started([], authorized=None)
        self.assertEqual(started["runtime_id"], "runtime-1")
        self.assertNotIn("/input", " ".join(self.engine.vectors[-1]))


class OneDeliveryCarriesOneResolvedIdentity(Adapting):
    """Review: the adapter held an image digest and `start` took labels
    independently, so what was STARTED and what the runtime was LABELLED with
    were two accounts nothing compared — and reconciliation after a restart
    reads the labels and reasons about the image from them.

    One record owned at construction is what makes them one account.
    """

    def test_the_started_image_comes_from_the_resolved_identity(self):
        adapter = self.adapter(answer(stdout=""), answer(stdout="runtime-1\n"))
        adapter.start({"labels": dict(LABELS),
                       "operation_id": "runtime.start:1"})
        started = self.engine.vectors[-1]
        self.assertIn(IMAGE, started)
        # And the labels the engine was told to write are the same digests.
        rendered = " ".join(started)
        self.assertIn(f"{LABEL_PREFIX}profile_digest="
                      f"{LABELS['profile_digest']}", rendered)
        self.assertIn(f"{LABEL_PREFIX}adapter_digest="
                      f"{LABELS['adapter_digest']}", rendered)

    def test_labels_that_disagree_with_the_identity_are_refused(self):
        """The mismatch probe. A runtime labelled with a profile or adapter
        digest other than the one it is started under is a runtime
        reconciliation would describe wrongly for the rest of its life."""
        for name in ("profile_digest", "adapter_digest"):
            with self.subTest(member=name):
                adapter = self.adapter(answer(stdout=""))
                with self.assertRaises(ContractRefusal) as caught:
                    adapter.start({
                        "labels": dict(LABELS, **{name: "sha256:" + "9" * 64}),
                        "operation_id": "runtime.start:1"})
                self.assertEqual(
                    (caught.exception.category, caught.exception.code),
                    ("policy", "denied"))
                self.assertIn("one delivery carries one identity",
                              caught.exception.message)

    def test_nothing_is_started_when_the_identity_disagrees(self):
        """Refused BEFORE the engine is asked to run anything: a start that
        had already created a container and then refused would leave exactly
        the state no later reconciliation can undo."""
        adapter = self.adapter(answer(stdout=""))
        with self.assertRaises(ContractRefusal):
            adapter.start({"labels": dict(LABELS,
                                          profile_digest="sha256:" + "9" * 64),
                           "operation_id": "runtime.start:1"})
        self.assertTrue(all("run" not in vector
                            for vector in self.engine.vectors),
                        self.engine.vectors)

    def test_a_restart_finds_the_runtime_by_the_identity_it_started_under(
            self):
        """The restart probe. A new adapter over the same resolved identity
        lists by the same labels and recognises what the first one started —
        which is what makes the labels a description of the image rather than
        an independent claim beside it."""
        first = self.adapter(answer(stdout=""), answer(stdout="runtime-1\n"))
        started = first.start({"labels": dict(LABELS),
                               "operation_id": "runtime.start:1"})
        listing = json.dumps({
            "ID": "runtime-1", "Image": IMAGE,
            "Labels": ",".join(f"{LABEL_PREFIX}{name}={LABELS[name]}"
                               for name in documents.RUNTIME_LABELS)})
        again = self.adapter(answer(stdout=listing))
        found = again.list({"labels": dict(LABELS)})
        self.assertEqual([entry["runtime_id"] for entry in found],
                         [started["runtime_id"]])
        self.assertEqual(found[0]["labels"]["profile_digest"],
                         again.identity["profile_digest"])
        self.assertEqual(found[0]["labels"]["adapter_digest"],
                         again.identity["adapter_digest"])

    def test_a_restart_refuses_a_runtime_from_another_resolved_image(self):
        """Labels alone cannot make a stale image this adapter's runtime.

        The dossier requires the exact image identity to survive restart
        reconciliation.  A new adapter resolved to another image must not
        adopt a listed runtime merely because its profile/adapter labels still
        match.
        """
        listing = json.dumps({
            "ID": "runtime-1", "ImageID": IMAGE,
            "Labels": ",".join(f"{LABEL_PREFIX}{name}={LABELS[name]}"
                               for name in documents.RUNTIME_LABELS)})
        identity = dict(self.IDENTITY,
                        image_digest="sha256:" + "9" * 64)
        again = self.adapter(answer(stdout=listing), identity=identity)
        with self.assertRaises(ContractRefusal):
            again.list({"labels": dict(LABELS)})

    def test_a_restart_refuses_a_runtime_labelled_for_another_policy(self):
        """The labelled half of the identity, for the member no engine
        reports. A runtime running the right image under the wrong policy is
        not this delivery's, and nothing but the label can say so."""
        other = dict(LABELS, policy_digest="sha256:" + "e" * 64)
        again = self.adapter(answer(stdout=listing(labels=other)))
        with self.assertRaises(ContractRefusal) as caught:
            again.list({"labels": dict(LABELS)})
        self.assertIn("one delivery carries one identity",
                      caught.exception.message)

    def test_a_listing_that_names_no_image_is_refused(self):
        """An engine that will not say which image is running has not proved
        the identity; the adapter refuses rather than adopting on the labels
        alone, which is the state review [P1] found."""
        entry = json.dumps({"ID": "runtime-1",
                            "Labels": {f"{LABEL_PREFIX}{name}": str(value)
                                       for name, value in LABELS.items()}})
        adapter = self.adapter(answer(stdout=entry))
        with self.assertRaises(ContractRefusal):
            adapter.list({"labels": dict(LABELS)})

    def test_a_tag_is_not_an_image_identity(self):
        """A tag is a pointer that was true when somebody last pushed. The
        comparison this feeds decides whether a restarted manager adopts a
        worker, so it is made against a digest or not at all."""
        adapter = self.adapter(answer(stdout=listing(image="worker:latest")))
        with self.assertRaises(ContractRefusal) as caught:
            adapter.list({"labels": dict(LABELS)})
        self.assertEqual(caught.exception.code, "digest")

    def test_the_engines_two_spellings_of_the_image_are_one_fact(self):
        """Docker answers `Image`, and the id may arrive with or without the
        `sha256:` prefix. One vocabulary for the manager, every spelling read
        here. (The Podman `ImageID` spelling left with Podman support, W384870.)"""
        for what, entry in (
                ("docker", listing()),
                ("a bare id", listing(image=IMAGE[len("sha256:"):]))):
            with self.subTest(spelling=what):
                adapter = self.adapter(answer(stdout=entry))
                found = adapter.list({"labels": dict(LABELS)})
                self.assertEqual([one["runtime_id"] for one in found],
                                 ["runtime-1"])

    def test_a_start_labelled_for_another_policy_is_refused(self):
        """The mismatch probe, extended to the member review [P1] restored."""
        adapter = self.adapter(answer(stdout=""))
        with self.assertRaises(ContractRefusal) as caught:
            adapter.start({
                "labels": dict(LABELS, policy_digest="sha256:" + "9" * 64),
                "operation_id": "runtime.start:1"})
        self.assertEqual((caught.exception.category, caught.exception.code),
                         ("policy", "denied"))
        self.assertIn("one delivery carries one identity",
                      caught.exception.message)

    def test_a_stale_policy_runtime_is_not_filtered_into_a_duplicate_start(
            self):
        """The candidate query must be broader than the identity comparison.

        A real engine applies every label filter before returning a row. If
        the query includes `policy_digest`, a runtime from this exact attempt
        under the old policy is invisible to the later mismatch check and the
        adapter proceeds to create a second runtime for one attempt.
        """
        stale = dict(LABELS, policy_digest="sha256:" + "e" * 64)

        class FilteringEngine:
            def __init__(self):
                self.vectors = []

            def __call__(self, argv):
                self.vectors.append(list(argv))
                if argv[1] == "ps":
                    exact_policy = (
                        f"label={LABEL_PREFIX}policy_digest="
                        f"{LABELS['policy_digest']}")
                    if exact_policy in argv:
                        return answer(stdout="")
                    return answer(stdout=listing(labels=stale))
                if argv[1] == "run":
                    return answer(stdout="runtime-new\n")
                return answer()

        engine = FilteringEngine()
        adapter = OciAdapter(
            "docker", engine, identity=self.IDENTITY,
            assignment_roots=ROOTS, posture="execution")
        with self.assertRaises(ContractRefusal):
            adapter.start({"labels": dict(LABELS),
                           "operation_id": "runtime.start:1"})
        self.assertFalse(any(vector[1] == "run" for vector in engine.vectors),
                         engine.vectors)

    def test_a_stale_assignment_runtime_is_not_filtered_into_a_duplicate_start(
            self):
        """Candidate discovery cannot pre-compare mutable assignment facts.

        A runtime carrying this exact attempt id but a stale generation is
        still a runtime for this attempt.  If the engine filters on the
        requested generation first, that runtime disappears before the
        adapter can refuse it and `start` creates the forbidden duplicate.
        """
        stale = dict(LABELS, generation=0)

        class FilteringEngine:
            def __init__(self):
                self.vectors = []

            def __call__(self, argv):
                self.vectors.append(list(argv))
                if argv[1] == "ps":
                    exact_generation = (
                        f"label={LABEL_PREFIX}generation="
                        f"{LABELS['generation']}")
                    if exact_generation in argv:
                        return answer(stdout="")
                    return answer(stdout=listing(labels=stale))
                if argv[1] == "run":
                    return answer(stdout="runtime-new\n")
                return answer()

        engine = FilteringEngine()
        adapter = OciAdapter(
            "docker", engine, identity=self.IDENTITY,
            assignment_roots=ROOTS, posture="execution")
        with self.assertRaises(ContractRefusal):
            adapter.start({"labels": dict(LABELS),
                           "operation_id": "runtime.start:1"})
        self.assertFalse(any(vector[1] == "run" for vector in engine.vectors),
                         engine.vectors)

    def test_a_returned_candidate_must_match_the_requested_assignment(self):
        """Engine filters select candidates; they do not prove their labels.

        A compatible engine may ignore a filter, and engine state may be
        stale or corrupted.  The complete returned label record therefore
        has to be compared in process before the runtime is adopted.
        """
        stale = dict(LABELS, generation=0)
        adapter = self.adapter(answer(stdout=listing(labels=stale)))
        with self.assertRaises(ContractRefusal) as caught:
            adapter.list({"labels": dict(LABELS)})
        self.assertIn("one delivery carries one identity",
                      caught.exception.message)

    def test_every_label_that_contradicts_the_request_is_refused(self):
        """The complete returned record, member by member. Engine-side
        selection is not proof that a returned row has the values requested:
        a compatible engine may ignore a filter and engine state may be stale
        or hand-edited."""
        for name in documents.RUNTIME_LABELS:
            if name == "runtime_attempt_id":
                continue
            other = 0 if name == "generation" else "sha256:" + "e" * 64
            if name in ("authority_uuid", "work_id", "participant"):
                other = "somebody-else"
            with self.subTest(label=name):
                stale = dict(LABELS, **{name: other})
                adapter = self.adapter(answer(stdout=listing(labels=stale)))
                with self.assertRaises(ContractRefusal) as caught:
                    adapter.list({"labels": dict(LABELS)})
                self.assertIn("one delivery carries one identity",
                              caught.exception.message)

    def test_a_foreign_authoritys_container_is_refused_and_stays_refused(self):
        """W83781, the negative control that must NOT change.

        This is the behaviour that was correct while the identity derivation
        was not: a fresh authority derived the same attempt id, the engine
        returned the retained container, and this comparison refused to adopt
        it because its immutable `authority_uuid` names somebody else. The
        namespace correction removes the collision; it does not relax this,
        and a build that started selecting containers by attempt id alone
        would have made the collision silent instead of fixing it.
        """
        stale = dict(LABELS, authority_uuid="26050b09a89ab20c0a0e631723fce6c0")
        adapter = self.adapter(answer(stdout=listing(labels=stale)))
        with self.assertRaises(ContractRefusal) as caught:
            adapter.list({"labels": dict(LABELS)})
        self.assertIn("one delivery carries one identity",
                      caught.exception.message)

    def test_a_namespaced_attempt_reaches_exactly_one_run(self):
        """The correction's own half, driven THROUGH `start`.

        Review 2026-09-04T09-07-42Z [P1]: the first version of this case
        derived two distinct attempts and proved only that `list` answered
        `[]`. Its own docstring said a start proceeds, and it never called
        `start` -- so it asserted the premise and skipped the acceptance.

        The engine double below RETAINS the old Authority's container and
        honours the attempt-id selector, which is what makes the answer mean
        something: the fresh attempt is not handed an empty engine, it is
        handed one that is still holding somebody else's runtime and simply
        does not match on the name it asks about.
        """
        from baton_v12.job_manager.episodes import identities

        mine = identities("e0cccafbe81ae8072de8e24b45091283",
                          "job-a/implementation", 1)[1]
        theirs = identities("26050b09a89ab20c0a0e631723fce6c0",
                            "job-a/implementation", 1)[1]
        self.assertNotEqual(mine, theirs)
        stranger = dict(LABELS,
                        authority_uuid="26050b09a89ab20c0a0e631723fce6c0",
                        runtime_attempt_id=theirs)
        retained = json.dumps({
            "ID": "runtime-retained", "Image": IMAGE,
            "Labels": ",".join(f"{LABEL_PREFIX}{name}={stranger[name]}"
                               for name in documents.RUNTIME_LABELS)})

        def engine(argv):
            if argv[1] == "ps":
                # THE SELECTOR IS HONOURED, as a real engine honours it: the
                # retained row is returned only to a caller asking for the
                # attempt it actually carries.
                asked = [one for one in argv
                         if one.startswith(f"{LABEL_PREFIX}"
                                           "runtime_attempt_id=")]
                wanted = asked[0].split("=", 1)[1] if asked else None
                return {"status": 0, "stderr": "",
                        "stdout": retained if wanted == theirs else ""}
            if argv[1] == "run":
                return {"status": 0, "stderr": "", "stdout": "runtime-fresh\n"}
            return {"status": 0, "stderr": "", "stdout": ""}

        adapter = self.adapter(answering=engine,
                               launch_delivery=self.launched(mine))
        started = adapter.start({"labels": dict(LABELS,
                                                runtime_attempt_id=mine),
                                 "operation_id": "runtime.start:w83781"})
        self.assertEqual(started["runtime_id"], "runtime-fresh")
        runs = [vector for vector in self.engine.vectors
                if "run" in vector]
        self.assertEqual(len(runs), 1, self.engine.vectors)

    def test_a_contradictory_candidate_stops_a_start_before_the_engine_creates(
            self):
        """The reason the whole-record comparison matters: a candidate this
        adapter cannot own has to refuse at the duplicate check rather than
        read as an empty set."""
        stale = dict(LABELS, generation=0)
        adapter = self.adapter(answer(stdout=listing(labels=stale)))
        with self.assertRaises(ContractRefusal):
            adapter.start({"labels": dict(LABELS),
                           "operation_id": "runtime.start:1"})
        self.assertTrue(all("run" not in vector
                            for vector in self.engine.vectors),
                        self.engine.vectors)

    def test_a_stale_candidate_is_refused_rather_than_filtered_away(self):
        """The module's own sentence, now true of the listing too: a stale
        identity is not ABSENT, it is WRONG, and dropping it leaves a
        mislabelled runtime running for this attempt."""
        for name in ("profile_digest", "policy_digest", "adapter_digest"):
            with self.subTest(stale=name):
                stale = dict(LABELS, **{name: "sha256:" + "e" * 64})
                adapter = self.adapter(answer(stdout=listing(labels=stale)))
                with self.assertRaises(ContractRefusal) as caught:
                    adapter.list({"labels": dict(LABELS)})
                self.assertIn("one delivery carries one identity",
                              caught.exception.message)

    def test_a_stale_candidate_stops_a_start_before_the_engine_creates(self):
        """The reason the discovery half matters at all. `start` asks what
        already carries this attempt's labels BEFORE it creates anything, so a
        candidate it cannot own has to refuse there rather than read as an
        empty set."""
        stale = dict(LABELS, policy_digest="sha256:" + "e" * 64)
        adapter = self.adapter(answer(stdout=listing(labels=stale)))
        with self.assertRaises(ContractRefusal):
            adapter.start({"labels": dict(LABELS),
                           "operation_id": "runtime.start:1"})
        self.assertTrue(all("run" not in vector
                            for vector in self.engine.vectors),
                        self.engine.vectors)

    def test_an_ordinary_start_still_finds_no_candidate_and_creates(self):
        """The other half. Broadening discovery must not make every start
        refuse: an attempt with no runtime yet still creates one."""
        adapter = self.adapter(answer(stdout=""), answer(stdout="runtime-1\n"))
        started = adapter.start({"labels": dict(LABELS),
                                 "operation_id": "runtime.start:1"})
        self.assertEqual(started["runtime_id"], "runtime-1")
        self.assertTrue(any(vector[1] == "run"
                            for vector in self.engine.vectors))

    def test_the_resolved_identity_includes_the_assignment_policy(self):
        """Image/profile/adapter is not the dossier's four-digest identity."""
        identity = dict(self.IDENTITY,
                        policy_digest="sha256:" + "d" * 64)
        adapter = self.adapter(identity=identity)
        self.assertEqual(adapter.identity["policy_digest"],
                         identity["policy_digest"])

    def test_a_resolved_identity_is_four_digests_and_nothing_else(self):
        """FOUR, and the count is the case.

        This method asserted THREE, and review [P1] was right that the number
        was a silent narrowing of a confirmed contract rather than a finding:
        the record says image, profile, policy and adapter, and a green test
        naming three is how a narrowing stops looking like one. The member
        list is asserted here so the next change to it has to come through
        this case.
        """
        self.assertEqual(
            tuple(oci.RESOLVED_IDENTITY),
            ("image_digest", "profile_digest", "policy_digest",
             "adapter_digest"))
        for spoiled in ({"image_digest": IMAGE},
                        {name: value for name, value in
                         Adapting.IDENTITY.items() if name != "policy_digest"},
                        dict(Adapting.IDENTITY, extra="x"),
                        dict(Adapting.IDENTITY, image_digest="latest"),
                        dict(Adapting.IDENTITY, policy_digest="latest"),
                        dict(Adapting.IDENTITY, profile_digest=""),
                        "not a document"):
            with self.subTest(identity=spoiled):
                with self.assertRaises(ContractRefusal):
                    self.adapter(identity=spoiled)


class TheEngineReportsFactsAndDecidesNothing(Adapting):

    def test_a_start_answers_what_was_started(self):
        adapter = self.adapter(answer(stdout=""),
                               answer(stdout="runtime-1\n"))
        started = adapter.start({"labels": LABELS, "operation_id": "op-1"})
        self.assertEqual(started, {"runtime_id": "runtime-1",
                                   "labels": LABELS})

    def test_the_managers_real_operation_identity_makes_a_valid_runtime_name(
            self):
        """`attempts._start_operation_id` includes `runtime.start:`. The
        adapter must derive an engine name rather than copy that colon into
        Docker/Podman's closed name grammar."""
        operation_id = "runtime.start:" + "a" * 64
        adapter = self.adapter(answer(stdout=""),
                               answer(stdout="runtime-1\n"))
        adapter.start({"labels": LABELS, "operation_id": operation_id})
        vector = self.engine.vectors[1]
        runtime_name = vector[vector.index("--name") + 1]
        self.assertRegex(runtime_name,
                         re.compile(r"\A[a-zA-Z0-9][a-zA-Z0-9_.-]*\Z"))

    def test_a_duplicate_start_fails_closed_before_anything_is_created(self):
        """Two runtimes for one assignment is the state no later
        reconciliation can undo, so the question is asked BEFORE the create."""
        adapter = self.adapter(answer(stdout=listing()))
        with self.assertRaises(ContractRefusal) as caught:
            adapter.start({"labels": LABELS, "operation_id": "op-1"})
        self.assertEqual((caught.exception.category, caught.exception.code),
                         ("policy", "denied"))
        # TWO VECTORS, and neither is a `run`: the duplicate probe, and the
        # launch delivery's own teardown when the refusal discards it. W26291
        # gave a refused start an ending, so counting vectors is no longer the
        # same question as "did anything start" -- which is what this case is
        # about, and it is now asked directly.
        self.assertEqual([one for one in self.engine.vectors
                          if "run" in one], [],
                         "a duplicate start reached the engine's run vector")

    def test_an_engine_that_names_nothing_started_nothing_nameable(self):
        """Not "started something unnamed": an answer this adapter cannot turn
        into an identity, and inventing one makes every later comparison
        meaningless."""
        adapter = self.adapter(answer(stdout=""), answer(stdout="  \n"))
        # W6634: the answer gained a `credentials` member, because a start that
        # produced no runtime id is a FAILURE ENDING for the delivery too --
        # nothing later could adopt or tear down a delivery it cannot name.
        # This adapter was built without a credential delivery, so it says so.
        #
        # W26291 added the second: an execution start REQUIRES a launch
        # document, so this fixture now has one -- and a start that produced
        # no runtime id ends that delivery for the same reason it ends the
        # credential one. `torn-down` is the ending, and reporting it is what
        # lets a caller tell a document that was cleaned up from one that was
        # never made.
        self.assertEqual(adapter.start({"labels": LABELS,
                                        "operation_id": "op-1"}),
                         {"runtime_id": None, "labels": None,
                          "credentials": {"lifecycle_state":
                                          "not-delivered"},
                          "launch": {"lifecycle_state": "torn-down"}})

    def test_a_refused_start_is_reported_with_bounded_prose(self):
        adapter = self.adapter(answer(stdout=""),
                               answer(status=125, stderr="x" * 10_000))
        with self.assertRaises(ContractRefusal) as caught:
            adapter.start({"labels": LABELS, "operation_id": "op-1"})
        self.assertLess(len(caught.exception.message), 500)

    def test_both_engines_listings_read_into_one_vocabulary(self):
        """RUNTIME-NEUTRAL: one vocabulary for the manager, two spellings read
        here."""
        for engine in ENGINES:
            with self.subTest(engine=engine):
                adapter = self.adapter(
                    answer(stdout=listing(engine=engine)), engine=engine)
                self.assertEqual(adapter.list({"labels": LABELS}),
                                 [{"runtime_id": "runtime-1",
                                   "labels": LABELS}])

    def test_a_listing_whose_labels_are_not_the_whole_set_is_refused(self):
        """A runtime whose labels this adapter had to guess at is one
        reconciliation cannot use."""
        short = {name: value for name, value in LABELS.items()
                 if name != "participant"}
        adapter = self.adapter(answer(stdout=listing(labels=short)))
        with self.assertRaises(ContractRefusal) as caught:
            adapter.list({"labels": LABELS})
        self.assertIn("reconciles on the whole label set",
                      caught.exception.message)

    def test_an_extra_manager_owned_label_is_not_silently_ignored(self):
        reported = {f"{LABEL_PREFIX}{name}": str(value)
                    for name, value in LABELS.items()}
        reported[f"{LABEL_PREFIX}bearer"] = "must-not-be-a-label"
        adapter = self.adapter(answer(stdout=json.dumps(
            {"ID": "runtime-1", "Labels": reported})))
        with self.assertRaises(ContractRefusal):
            adapter.list({"labels": LABELS})

    def test_engine_output_this_adapter_cannot_read_is_refused(self):
        for what, stdout in [("prose", "Error: daemon not running"),
                             ("half a document", '{"ID": "r-1"'),
                             ("a list where a record belongs", "[1, 2]"),
                             ("no identity member", '{"Labels": {}}')]:
            with self.subTest(what=what):
                adapter = self.adapter(answer(stdout=stdout))
                with self.assertRaises(ContractRefusal):
                    adapter.list({"labels": LABELS})

    def test_a_hostile_listing_never_escapes_as_a_fault(self):
        """Engine output is a caller input. Every one of these is ordinary."""
        for what, given in [("nothing at all", answer()),
                            ("a blank line", answer(stdout="\n\n")),
                            ("a refusal", answer(status=1, stderr="nope"))]:
            with self.subTest(what=what):
                adapter = self.adapter(given)
                try:
                    self.assertEqual(adapter.list({"labels": LABELS}), [])
                except ContractRefusal as refusal:
                    self.assertEqual(refusal.category, "policy")

    def test_the_generation_label_comes_back_as_the_number_it_was(self):
        """`1` and `"1"` are one fact spelled two ways, and a comparison that
        called them different would report every reconciliation as a
        mismatch."""
        adapter = self.adapter(answer(stdout=listing()))
        self.assertEqual(adapter.list({"labels": LABELS})[0]["labels"],
                         LABELS)
        self.assertIs(type(adapter.list.__self__), OciAdapter)

    def test_an_ambiguous_listing_is_returned_whole_for_the_manager_to_judge(
            self):
        """The adapter does not choose. `attempts.py` already refuses when more
        than one runtime carries an assignment's labels, and an adapter that
        picked one would be deciding authority from engine state.
        """
        adapter = self.adapter(answer(
            stdout=listing("runtime-1") + "\n" + listing("runtime-2")))
        found = adapter.list({"labels": LABELS})
        self.assertEqual([one["runtime_id"] for one in found],
                         ["runtime-1", "runtime-2"])


class AbsenceIsProvedRatherThanInferred(Adapting):

    def test_the_four_states_are_distinct(self):
        cases = [("running", answer(stdout=inspection(True)), "running"),
                 ("quiescent", answer(stdout=inspection(False)), "quiescent"),
                 ("absent", answer(status=1, stderr="Error: No such object: runtime-1"),
                  "absent"),
                 ("uncertain", answer(status=1, stderr="daemon unreachable"),
                  "uncertain")]
        for what, given, expected in cases:
            with self.subTest(what=what):
                adapter = self.adapter(given)
                self.assertEqual(adapter.observe("runtime-1")["state"],
                                 expected)

    def test_inspection_must_name_the_exact_runtime_it_describes(self):
        """State without identity, or state for another identity, cannot
        prove this runtime quiescent."""
        for what, document in (
                ("missing identity", {"State": {"Running": False}}),
                ("another identity", {"Id": "runtime-2",
                                      "State": {"Running": False}})):
            with self.subTest(what=what):
                adapter = self.adapter(answer(stdout=json.dumps(document)))
                try:
                    observed = adapter.observe("runtime-1")
                except ContractRefusal:
                    continue
                self.assertEqual(observed["state"], "uncertain")

    def test_unrelated_not_found_prose_is_not_positive_absence(self):
        adapter = self.adapter(answer(
            status=1,
            stderr="inspection helper not found while daemon is unavailable"))
        self.assertEqual(adapter.observe("runtime-1")["state"], "uncertain")

    def test_an_absence_sentence_for_another_runtime_is_not_this_one_absent(
            self):
        """The requested identity elsewhere in stderr is not association.

        Only the engine sentence that states absence may name the identity;
        two unrelated fragments cannot be combined into death evidence.
        """
        adapter = self.adapter(answer(
            status=1,
            stderr=("Error: No such container: runtime-2; "
                    "request was for runtime-1")))
        self.assertEqual(adapter.observe("runtime-1")["state"], "uncertain")

    def test_an_empty_listing_is_never_death(self):
        """It is one question answered about a filter. Absence is a question
        about an exact identity, and only the engine can answer it."""
        adapter = self.adapter(answer(stdout=""))
        self.assertEqual(adapter.list({"labels": LABELS}), [])
        adapter = self.adapter(answer(status=1, stderr="daemon unreachable"))
        self.assertEqual(adapter.observe("runtime-1")["state"], "uncertain")

    def test_engine_confusion_is_uncertain_and_never_quiescent(self):
        """A manager that treated confusion as death would release an
        assignment whose worker is still running."""
        for what, given in [
                ("a record with no state", answer(stdout='{"Id": "r"}')),
                ("a state that is not a record",
                 answer(stdout='{"State": "up"}')),
                ("Running as prose",
                 answer(stdout='{"State": {"Running": "yes"}}')),
                ("two runtimes for one identity",
                 answer(stdout=json.dumps([{"State": {"Running": True}},
                                           {"State": {"Running": False}}]))),
                ("output that is not JSON", answer(stdout="Up 3 minutes"))]:
            with self.subTest(what=what):
                adapter = self.adapter(given)
                try:
                    observed = adapter.observe("runtime-1")
                except ContractRefusal as refusal:
                    self.assertEqual(refusal.category, "integrity")
                    continue
                self.assertEqual(observed["state"], "uncertain", what)

    def test_a_stop_orders_and_then_proves(self):
        """A stop acknowledgement is the engine saying it accepted an ORDER."""
        adapter = self.adapter(answer(), answer(stdout=inspection(False)))
        settled = adapter.stop({"runtime_id": "runtime-1",
                                "operation_id": "op-1"})
        self.assertEqual(settled["ordered"], True)
        self.assertEqual(settled["state"], "quiescent")
        self.assertEqual(self.engine.vectors[0][:2], ["docker", "stop"])
        self.assertEqual(self.engine.vectors[1][:2], ["docker", "inspect"])

    def test_a_stop_the_engine_refused_still_reports_what_is_true(self):
        adapter = self.adapter(answer(status=1, stderr="no"),
                               answer(stdout=inspection(True)))
        settled = adapter.stop({"runtime_id": "runtime-1",
                                "operation_id": "op-1"})
        self.assertEqual(settled["ordered"], False)
        self.assertEqual(settled["state"], "running")

    @staticmethod
    def destroy_command(runtime_id="runtime-1"):
        """W6629 review [P1]: this core is handed `runtimeDestroyBody` now.

        The manager's authorization -- the assignment, the attempt, the intake
        receipt digest and the retention policy digest -- travels WITH the
        command instead of stopping at the boundary. Nothing here interprets
        it; the identity is what this core acts on."""
        return {"assignment_ref": {"work_ref": {"authority_uuid": "u" * 32,
                                                "work_id": "u" * 32 + "-W1"},
                                   "participant": "baton.claude",
                                   "generation": 1},
                "runtime_attempt_id": "attempt-1",
                "runtime_id": runtime_id,
                "intake_receipt_digest": "sha256:" + "6" * 64,
                "retention_policy_digest": "sha256:" + "7" * 64}

    def test_destruction_proves_absence_rather_than_assuming_it(self):
        adapter = self.adapter(answer(),
                               answer(status=1, stderr="Error: No such container: runtime-1"))
        self.assertEqual(
            adapter.destroy(self.destroy_command())["state"], "absent")
        adapter = self.adapter(answer(), answer(stdout=inspection(True)))
        self.assertEqual(
            adapter.destroy(self.destroy_command())["state"], "running")

    def test_the_diagnostic_is_bounded_however_loud_the_engine_is(self):
        adapter = self.adapter(answer(status=1, stderr="e" * 100_000))
        self.assertLessEqual(len(adapter.observe("runtime-1")["why"]),
                             MAX_DIAGNOSTIC + 60)


class TheEngineIsInjectedAndTyped(Adapting):

    def test_an_engine_answer_that_is_not_one_is_refused(self):
        for what, given in [("nothing", None), ("text", "ok"),
                            ("a missing stream", {"status": 0,
                                                  "stdout": "x"}),
                            ("a status that is not a number",
                             {"status": True, "stdout": "", "stderr": ""}),
                            ("a stream that is not text",
                             {"status": 0, "stdout": 1, "stderr": ""})]:
            with self.subTest(what=what):
                port = EnginePort(lambda argv, given=given: given)
                with self.assertRaises(ContractRefusal):
                    port(["docker", "ps"])

    def test_a_run_operation_that_is_not_callable_is_refused(self):
        for value in (None, "docker", 7):
            with self.subTest(value=repr(value)):
                with self.assertRaises(ContractRefusal):
                    EnginePort(value)

    def test_an_engine_deadline_is_positive_whole_seconds(self):
        reached = []
        port = EnginePort(lambda argv, **keywords:
                          reached.append((argv, keywords)) or answer())
        for seconds in (0, -1, True, 1.5, "30"):
            with self.subTest(seconds=seconds):
                with self.assertRaises(ContractRefusal):
                    port(["docker", "ps"], seconds=seconds)
        self.assertEqual(reached, [])

    def test_the_surface_is_exported(self):
        for name in oci.__all__:
            with self.subTest(name=name):
                self.assertTrue(hasattr(oci, name))


if __name__ == "__main__":
    unittest.main()


class TheTwoExplicitStartOperands(Adapting):
    """W39356 review [P2]: the network and interactive operands, held directly.

    The transport suite exercises the CONVERSATION and the exec vector; these
    two decide what the container it speaks to is, and until this class existed
    nothing drove them at their own boundary. They are the only two operands in
    this module a deployment may use to widen a runtime, so they are the two
    most worth a refusal case each.
    """

    def started(self, **operands):
        """One real start through the adapter, and the argv it composed.

        The adapter is built here rather than through `Adapting.adapter`
        because a start needs the mount plan the authorized input root is held
        against; the duplicate probe answers an empty listing first, which is
        the ordinary shape every start in this module has.
        """
        engine = Engine([answer(stdout=""), answer(stdout="runtime-1\n")])
        self.engine = engine
        adapter = OciAdapter("docker", engine, identity=self.IDENTITY,
                             assignment_roots=dict(self.live_roots),
                             posture="execution", workspace_group=self.group,
                             launch_delivery=self.launched(),
                             mounts=[{"source": self.live_roots["inputs"],
                                      "target": "/input", "writable": False}],
                             **operands)
        adapter.start({"labels": dict(LABELS),
                       "operation_id": "runtime.start:1",
                       "input_root": self.live_roots["inputs"]})
        return next(argv for argv in engine.vectors if "run" in argv)

    # -- the network posture -------------------------------------------------

    def test_naming_nothing_composes_exactly_the_accepted_vector(self):
        """The property that makes this operand safe to have added at all: an
        adapter that names neither operand starts the same container it started
        before either existed."""
        argv = self.started()
        self.assertEqual(argv[argv.index("--network") + 1], "none")
        self.assertNotIn("--interactive", argv)

    def test_an_explicit_posture_reaches_the_argv_exactly_once(self):
        """One `--network`, whatever was asked for. Two would leave the engine
        to decide which won, which is the one thing a closed vector must never
        do."""
        for named in ("none", "bridge", "baton-egress", "host"):
            with self.subTest(network=named):
                argv = run_vector("docker", image_digest=IMAGE, labels=LABELS,
                                  assignment_roots=ROOTS, posture="execution",
                                  workspace_group=self.group,
                                  name="baton-op-1", network=named)
                self.assertEqual(argv.count("--network"), 1, argv)
                self.assertEqual(argv[argv.index("--network") + 1], named)

    def test_a_posture_that_is_not_a_network_name_is_refused(self):
        """The grammar is what keeps this operand a network NAME rather than an
        opening for a second engine argument."""
        for wrong in ("", "-none", "none extra", "../etc", "a" * 200,
                      "net=work", None, 5, ["none"], True):
            with self.subTest(network=wrong):
                with self.assertRaises(ContractRefusal):
                    run_vector("docker", image_digest=IMAGE, labels=LABELS,
                               assignment_roots=ROOTS, posture="execution",
                               workspace_group=self.group, name="baton-op-1",
                               network=wrong)

    def test_the_adapter_refuses_a_bad_posture_before_it_is_built(self):
        """At CONSTRUCTION, like every other assignment-scoped operand here: an
        adapter that cannot say what it may reach should not exist."""
        with self.assertRaises(ContractRefusal):
            self.adapter(network="not a network")

    def test_an_explicit_posture_survives_to_the_started_container(self):
        argv = self.started(network="baton-egress")
        self.assertEqual(argv.count("--network"), 1, argv)
        self.assertEqual(argv[argv.index("--network") + 1], "baton-egress")

    # -- the interactive channel ---------------------------------------------

    def test_interactive_is_composed_only_when_it_is_asked_for(self):
        self.assertNotIn("--interactive", self.started())
        argv = self.started(interactive=True)
        self.assertIn("--interactive", argv)
        # BESIDE `--detach` AND BEFORE THE RESTRICTIONS, so the flag order a
        # reader sees is the order the vector is composed in.
        self.assertLess(argv.index("--interactive"), argv.index("--cap-drop"))

    def test_interactive_takes_a_boolean_and_not_a_number(self):
        """Review [P2]: this was `interactive not in (True, False)`, and
        membership compares by EQUALITY -- so `0` and `1` were accepted at
        construction and then met the vector's exact test one layer later.
        An adapter that builds and cannot start is a refusal in the wrong
        place."""
        for wrong in (0, 1, "true", "", None, [], 2):
            with self.subTest(interactive=wrong):
                with self.assertRaises(ContractRefusal):
                    self.adapter(interactive=wrong)
                with self.assertRaises(ContractRefusal):
                    run_vector("docker", image_digest=IMAGE, labels=LABELS,
                               assignment_roots=ROOTS, posture="execution",
                               workspace_group=self.group, name="baton-op-1",
                               interactive=wrong)

    def test_neither_operand_disturbs_any_other_restriction(self):
        """A widened network and a held-open stdin change those two things and
        nothing else: the capability, privilege, user, filesystem and resource
        posture is the same argv it always was."""
        argv = self.started(network="baton-egress", interactive=True)
        pairs = set(zip(argv, argv[1:]))
        for flag, value in RESTRICTIONS:
            if flag == "--network":
                continue
            if flag == "--user":
                # W194457: substituted with the shared execution identity, and
                # that substitution is what these two operands must not
                # disturb either.
                value = f"{os.geteuid()}:{self.group.gid}"
            with self.subTest(flag=flag, value=value):
                if value is None:
                    self.assertIn(flag, argv)
                else:
                    self.assertIn((flag, value), pairs)


class TheManagersProvedRootsSurviveToTheUse(Configured):
    """W39358 [P1]: an allocation's answer is adopted, never re-derived.

    `AllocatedRoots` is minted only by `assignment_workspace` and
    `adopted_assignment_workspace`, both of which prove each root is a real
    directory of this attempt's own -- not a link, resolving to its own path
    under the configured store. Flattening it to a plain mapping threw that
    away and left the adapter re-resolving pathnames a caller then held, which
    is the check-then-open interval this closes.
    """

    def storage(self):
        place = tempfile.mkdtemp(prefix="v12-proved-roots-")
        self.addCleanup(shutil.rmtree, place, True)
        from baton_v12.worker_manager.workspaces import (
            configure_workspace_storage)
        configure_workspace_storage(self.store, place)
        return place

    def allocated(self):
        from baton_v12.worker_manager.workspaces import assignment_workspace

        return assignment_workspace(self.group, self.storage(), "attempt-1")

    def test_a_nominal_answer_is_accepted_without_being_flattened(self):
        roots = self.allocated()

        held, posture = oci._roots(roots, "execution")

        self.assertEqual(posture, "execution")
        self.assertEqual(sorted(held), ["inputs", "workspace"])
        for name in ("inputs", "workspace"):
            self.assertEqual(held[name], roots[name],
                             "the adapter re-derived a root the manager proved")

    def test_the_answer_the_adapter_holds_is_the_one_it_was_given(self):
        """No second resolution: what the adapter uses is what was proved."""
        roots = self.allocated()

        made = OciAdapter(
            "docker", oci.EnginePort(lambda argv: {"status": 0, "stdout": "",
                                                   "stderr": ""}),
            identity={"image_digest": "sha256:" + "5" * 64,
                      "profile_digest": "sha256:" + "6" * 64,
                      "policy_digest": "sha256:" + "2" * 64,
                      "adapter_digest": "sha256:" + "3" * 64},
            assignment_roots=roots, posture="execution", mounts=[],
            workspace_group=self.group)

        for name in ("inputs", "workspace"):
            self.assertEqual(made.assignment_roots[name], roots[name])

    def test_the_adapter_retains_the_managers_nominal_answer(self):
        """A copied dict loses provenance and is re-resolved at start."""
        roots = self.allocated()

        made = OciAdapter(
            "docker", oci.EnginePort(lambda argv: {"status": 0, "stdout": "",
                                                   "stderr": ""}),
            identity={"image_digest": "sha256:" + "5" * 64,
                      "profile_digest": "sha256:" + "6" * 64,
                      "policy_digest": "sha256:" + "2" * 64,
                      "adapter_digest": "sha256:" + "3" * 64},
            assignment_roots=roots, posture="execution", mounts=[],
            workspace_group=self.group)

        self.assertIs(made.assignment_roots, roots,
                      "construction flattened the manager's nominal answer")

    def test_a_plain_mapping_is_still_proved_here(self):
        """Callers outside the allocation path legitimately hold one, and
        theirs is still canonicalized and contained by this owner."""
        with self.assertRaises(ContractRefusal):
            oci._roots({"inputs": "relative/inputs",
                        "workspace": "relative/workspace"}, "execution")


class ARecoveryEndingNeverClaimsNoCredentialWasDelivered(Adapting):
    """W55758: the false `not-delivered`, and the typed thing that ends it.

    `work/records/2026/08/finding-interrupted-dogfood-attempt-strands-runtime-
    credential/`.

    MEASURED, NOT SUPPOSED. A recovery process is exactly the shape in which
    the in-memory `Delivery` died with the process that materialized it, so a
    reconstructed adapter holds `credential_delivery is None` -- and the
    ending then answered `not-delivered`, positively recording that no
    credential was ever delivered for an attempt that left a readable bearer
    on the host for hours. `_torn_down` chooses that word so a reader cannot
    conclude a credential was torn down because a container was; unqualified
    it made the opposite mistake, and nothing distinguished the record from a
    genuine no-credential attempt.
    """

    def credential_home(self, name="granted"):
        from baton_v12.worker_manager import credentials

        place = os.path.join(self.home, name)
        os.makedirs(place, exist_ok=True)
        return credentials.CredentialHome(place)

    def materialized(self, home, attempt="attempt-1"):
        """One real delivery, whose owning object is then let go."""
        from baton_v12.contracts import forget_secret
        from baton_v12.worker_manager import credentials

        delivery = home.materialize(
            credentials.resolved_delivery(
                ["api"], profile={"api": {"provider": "vault",
                                          "reference": "kv/one"}}),
            attempt_id=attempt, workspace_group=self.group,
            credential_provider=lambda one, two: "c" * 48)
        home.written_state(attempt, delivery.record(runtime_id="runtime-1"))
        for value in delivery.bearers().values():
            forget_secret(value)
        return home

    def orphan(self, *homes, attempt="attempt-1"):
        from baton_v12.worker_manager import credentials

        return credentials.OrphanTeardown(attempt, homes=list(homes))

    def recovering(self, orphan, home=None):
        return OciAdapter(
            "docker", Engine([]), identity=self.IDENTITY,
            assignment_roots=dict(self.live_roots), posture="execution",
            workspace_group=self.group, launch_delivery=None,
            credential_orphan=orphan, credential_home=home)

    ABSENT = {"state": "absent", "why": "the exact runtime is absent"}

    def test_without_an_orphan_the_old_word_is_still_the_true_one(self):
        """An attempt that really delivered nothing says so, unchanged."""
        adapter = self.recovering(None)
        self.assertEqual(adapter._torn_down(self.ABSENT),
                         {"lifecycle_state": "not-delivered"})

    def test_a_recovered_orphan_ends_torn_down_after_positive_absence(self):
        home = self.materialized(self.credential_home())
        adapter = self.recovering(self.orphan(home), home=home)
        answered = adapter._torn_down(self.ABSENT)
        self.assertEqual(answered["lifecycle_state"], "torn-down")
        self.assertNotEqual(answered["lifecycle_state"], "not-delivered")
        self.assertFalse(os.path.lexists(home.volatile_root("attempt-1")))
        self.assertFalse(os.path.exists(home.state_path("attempt-1")))

    def test_a_runtime_not_proved_absent_stops_the_orphan_ending_too(self):
        """The order is the approved one whichever object owns the ending.

        A container this manager cannot say is gone may still be reading the
        mount, and removing the file under it would be reporting an ending
        that has not happened.
        """
        home = self.materialized(self.credential_home())
        adapter = self.recovering(self.orphan(home), home=home)
        answered = adapter._torn_down({"state": "uncertain",
                                       "why": "the engine did not answer"})
        self.assertEqual(answered["lifecycle_state"], "unresolved")
        self.assertTrue(os.path.lexists(home.volatile_root("attempt-1")))

    def test_an_attempt_has_one_credential_ending_and_not_two(self):
        from baton_v12.worker_manager import credentials

        home = self.materialized(self.credential_home())
        delivery = home.adopt(home.read_state("attempt-1"),
                              attempt_id="attempt-1", runtime_id="runtime-1",
                              workspace_group=self.group)
        try:
            with self.assertRaises(ContractRefusal):
                OciAdapter("docker", Engine([]), identity=self.IDENTITY,
                           assignment_roots=dict(self.live_roots),
                           posture="execution", workspace_group=self.group,
                           credential_delivery=delivery,
                           credential_orphan=self.orphan(home))
        finally:
            home.tear_down(delivery)
        del credentials

    def test_an_orphan_teardown_must_be_this_managers_own(self):
        with self.assertRaises(ContractRefusal):
            self.recovering("not a teardown")
        with self.assertRaises(ContractRefusal):
            self.recovering(None, home="/not/a/home/object")

    def test_the_owned_home_is_the_home_this_adapter_uses(self):
        """The one-owner correction, asked of the adapter directly.

        Without it `_credential_home` derived a home from the assignment
        workspace while the deployment materialized under the operator-granted
        one -- two `CredentialHome` objects each assuming the root and the
        record were siblings below themselves, which for a real attempt they
        were not.
        """
        granted = self.credential_home("granted-owner")
        adapter = self.recovering(None, home=granted)
        self.assertIs(adapter._credential_home(), granted)
        # AND AN ADAPTER GIVEN NONE STILL DERIVES ITS OWN, so every caller
        # that never had the split is untouched.
        self.assertEqual(self.recovering(None)._credential_home().place,
                         os.path.dirname(
                             self.live_roots["workspace"].rstrip("/")))


class OneAttemptsEndingNeverRemovesAnothersCredential(
        ARecoveryEndingNeverClaimsNoCredentialWasDelivered):
    """W55758 review (2026-09-01T04:57:06Z) [P1]: the binding that was missing.

    THE MEASURED DEFECT. `OrphanTeardown` carries its own attempt id and this
    adapter checked only its NOMINAL TYPE, so a recovery built over one
    assignment's roots with another attempt's teardown removed that other
    attempt's real credential material on positive absence. A type is not an
    identity, and nothing in the removal path compared the two.

    THE CHECK IS BEFORE THE ENGINE, because a refusal after the engine has
    acted is not a refusal: the mismatched attempt's container would already
    be gone and the wrong credential would be next.
    """

    def command(self, attempt="attempt-1", runtime="runtime-1"):
        return {"assignment_ref": {"authority_uuid": "a" * 32,
                                   "work_id": "w-1", "participant": "p.q",
                                   "generation": 1},
                "runtime_attempt_id": attempt, "runtime_id": runtime,
                "abandonment_record_digest": "sha256:" + "4" * 64,
                "retention_policy_digest": "sha256:" + "5" * 64}

    def removing(self, orphan, home=None, answers=None):
        """An adapter whose engine really answers, so the ORDER is testable."""
        self.engine = Engine(answers if answers is not None
                             else [{"stdout": "", "stderr": "", "status": 0},
                                   {"stdout": "", "stderr": "no such object",
                                    "status": 1}])
        return OciAdapter(
            "docker", self.engine, identity=self.IDENTITY,
            assignment_roots=dict(self.live_roots), posture="execution",
            workspace_group=self.group, launch_delivery=None,
            credential_orphan=orphan, credential_home=home)

    def test_a_teardown_for_another_attempt_refuses_before_the_engine(self):
        other = self.materialized(self.credential_home("other-home"),
                                  attempt="attempt-other")
        orphan = self.orphan(other, attempt="attempt-other")
        adapter = self.removing(orphan, home=other)
        with self.assertRaises(ContractRefusal):
            adapter.destroy_abandoned(self.command(attempt="attempt-1"))
        # NEITHER ATTEMPT WAS TOUCHED, and the engine was never called.
        self.assertTrue(os.path.lexists(
            other.volatile_root("attempt-other")))
        self.assertTrue(os.path.exists(other.state_path("attempt-other")))
        self.assertEqual(self.engine.vectors, [],
                         "a container was removed before the refusal")

    def test_the_matching_attempt_still_ends(self):
        """The positive half, so the refusal above is not passing because
        nothing works: the SAME command reaches the engine and the ending."""
        home = self.materialized(self.credential_home())
        orphan = self.orphan(home)
        adapter = self.removing(orphan, home=home)
        # W275774 inventory F3: THE `seconds` OPERAND, which this double predates. The
        # observe seam carries the ending's remaining allowance now, so a double with a
        # one-argument signature raised `TypeError` before the case reached its own
        # subject. Accepted and ignored: what this case measures is the removal and the
        # ending, not how the bound was spent.
        adapter.observe = lambda runtime_id, seconds=None: {
            "runtime_id": runtime_id, "state": "absent",
            "why": "the exact runtime is absent"}
        answered = adapter.destroy_abandoned(self.command())
        self.assertEqual(answered["credentials"]["lifecycle_state"],
                         "torn-down")
        self.assertFalse(os.path.lexists(home.volatile_root("attempt-1")))
        self.assertTrue(self.engine.vectors,
                        "the engine was never asked to remove anything")

    def test_a_removal_that_names_no_attempt_refuses_too(self):
        """An ending that cannot say whose material it is removing is not one
        this manager performs."""
        home = self.materialized(self.credential_home())
        adapter = self.removing(self.orphan(home), home=home)
        with self.assertRaises(ContractRefusal) as raised:
            adapter._removed("runtime-1", "an unnamed")
        # THE REFUSAL IS THIS RULE'S, not an identity door's downstream. A
        # missing operand refused by `boundaries.identity` would answer
        # `integrity/schema` and would leave the rule itself unproved.
        self.assertEqual((raised.exception.category, raised.exception.code),
                         ("refused", "precondition"))
        self.assertIn("names no attempt", raised.exception.message)
        self.assertTrue(os.path.lexists(home.volatile_root("attempt-1")))
        self.assertEqual(self.engine.vectors, [])


class StableLineLaunch(unittest.TestCase):
    """W106896 launch proof with real lifecycle roots and a recording engine."""

    def setUp(self):
        from . import test_review_cycles
        self.fixture = test_review_cycles.StableLineLifecycle()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(self.fixture.tearDown)
        self.line, self.writer, self.delivered = self.fixture.mounted_writer()
        self.labels = {**LABELS, **self.fixture.labels()}
        self.launch_number = 0

    def start(self, roots=None, labels=None, delivered=True):
        roots = self.delivered["roots"] if roots is None else roots
        labels = self.labels if labels is None else labels
        self.launch_number += 1
        home = os.path.join(self.fixture.temporary.name, f"launch-{self.launch_number}")
        os.mkdir(home)
        os.makedirs(os.path.join(home, "responses", labels["runtime_attempt_id"]))
        delivery = launch.materialize(home, attempt_id=labels["runtime_attempt_id"],
                                      session="session-1", contract="initial access",
                                      role="implementer")
        self.engine = Engine([answer(stdout=""), answer(stdout="runtime-1\n")])
        adapter = OciAdapter(
            "docker", self.engine, identity=Adapting.IDENTITY, assignment_roots=roots,
            posture="execution", workspace_group=self.fixture.group, launch_delivery=delivery,
            source_delivery=self.delivered["boundary"] if delivered else None,
            mounts=[{"source": roots["inputs"], "target": "/input", "writable": False},
                    {"source": roots["workspace"], "target": "/output", "writable": True}])
        return adapter.start({"labels": labels, "operation_id": f"start-{self.launch_number}",
                              "input_root": roots["inputs"]})

    def assert_no_runtime_start(self):
        self.assertFalse(any("run" in argv for argv in self.engine.vectors))

    def test_current_line_launch_reaches_engine_with_fixed_identity(self):
        self.start()
        argv = self.engine.vectors[-1]
        self.assertIn("run", argv)
        # W194457: an execution runtime runs AS the deployment's shared
        # identity -- this manager's own euid with the configured workspace
        # group -- which is what lets it write a line the manager owns and
        # lets the manager read back what it wrote.
        self.assertEqual(argv[argv.index("--user") + 1],
                         f"{os.geteuid()}:{self.fixture.group.gid}")
        self.assertIn(str(self.fixture.group.gid), argv)
        self.assertIn(f"type=bind,source={self.line['path']},target=/output,readonly=false", argv)
        self.assertEqual(os.stat(self.line["path"]).st_mode & 0o7777, 0o2775)

    def test_plain_copy_cannot_select_development_mode(self):
        with self.assertRaises(ContractRefusal):
            self.start(dict(self.delivered["roots"]))
        self.assert_no_runtime_start()

    def test_incorrect_modes_never_launch_or_repair(self):
        for mode in (0o2770, 0o775, 0o2777):
            with self.subTest(mode=mode):
                os.chmod(self.line["path"], mode)
                with self.assertRaises(ContractRefusal):
                    self.start()
                self.assert_no_runtime_start()
                self.assertEqual(os.stat(self.line["path"]).st_mode & 0o7777, mode)

    def test_stale_generation_and_revoked_grant_refuse_before_run(self):
        with self.assertRaises(ContractRefusal):
            self.start(labels={**self.labels, "generation": 2})
        self.assert_no_runtime_start()
        self.fixture.freeze(self.writer, 1)
        with self.assertRaises(ContractRefusal):
            self.start()
        self.assert_no_runtime_start()

    def test_copied_marker_with_crosswired_workspace_refuses_without_source_delivery(self):
        from types import MappingProxyType
        roots = self.delivered["roots"]
        alternate = os.path.join(self.fixture.storage, "crosswired")
        os.mkdir(alternate)
        os.chown(alternate, -1, self.fixture.group.gid)
        os.chmod(alternate, 0o2775)
        object.__setattr__(roots, "_members", MappingProxyType({**dict(roots), "workspace": alternate}))
        with self.assertRaisesRegex(ContractRefusal, "actual launch roots"):
            self.start(delivered=False)
        self.assert_no_runtime_start()

    def test_ordinary_workspace_keeps_02770_launch_contract(self):
        roots = workspaces.adopted_assignment_workspace(
            self.fixture.storage, "writer-attempt-1",
            control=self.fixture.store)
        self.assertEqual(os.stat(roots["workspace"]).st_mode & 0o7777, 0o2770)
        self.start(roots, delivered=False)
        self.assertIn("run", self.engine.vectors[-1])
        os.chmod(roots["workspace"], 0o2775)
        with self.assertRaises(ContractRefusal):
            self.start(roots, delivered=False)
        self.assert_no_runtime_start()


class TheAdapterBindsConsumptionToTheResolvedLine(unittest.TestCase):
    """W105982: a held root map is not durable authority for which line a
    result is sealed from.

    `AllocatedRoots` disclaims that guarantee in its own words, and the map an
    adapter carries was composed at launch. So the store answers WHICH line,
    the adapter's actual roots are compared against that answer, the filesystem
    is asked by opening, and the lifecycle is asked again afterwards.
    """

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="v12-consume-oci-")
        self.addCleanup(self.temporary.cleanup)
        home = os.path.realpath(os.path.join(self.temporary.name, "line-1"))
        self.line = os.path.join(home, "checkout")
        os.makedirs(self.line, 0o2775)
        with open(os.path.join(self.line, "harness.py"), "w",
                  encoding="utf-8") as handle:
            handle.write("print('base')\n")
        found = os.stat(self.line, follow_symlinks=False)
        self.subject = {
            "attempt_id": "attempt-1", "generation": 1,
            "writer_id": "writer-1", "line_id": "line-1",
            "line_path": self.line, "pinned": (found.st_dev, found.st_ino),
            "custody_path": os.path.join(home, "custody", "attempt-1"),
            "storage": self.temporary.name}
        self.resolved = []

    class _Adapter:
        """The one method under test, over roots a case supplies."""

        def __init__(self, workspace):
            self.assignment_roots = {"workspace": workspace,
                                     "inputs": workspace + "-inputs"}

        _custody = OciAdapter._custody
        _home = OciAdapter._home
        prove_line_consumable = OciAdapter.prove_line_consumable

    def adapter(self, workspace=None):
        return self._Adapter(workspace or self.line)

    def prove(self, adapter=None, answers=None):
        from baton_v12.worker_manager import review_cycles
        answers = answers or [dict(self.subject), dict(self.subject)]

        def resolve(store, *, attempt_id, generation):
            self.resolved.append((attempt_id, generation))
            answer = answers[min(len(self.resolved) - 1, len(answers) - 1)]
            if isinstance(answer, Exception):
                raise answer
            return answer

        with mock.patch.object(review_cycles, "consumption_subject", resolve):
            return (adapter or self.adapter()).prove_line_consumable(
                object(), assignment_id="attempt-1", generation=1)

    def test_the_resolved_line_is_proved_readable_and_answered(self):
        held = self.prove()
        self.assertEqual(held["line_id"], "line-1")
        self.assertGreater(held["observed"]["entries"], 0)
        # RESOLVED TWICE: the walk takes real time, and the state that
        # authorized it is state another act can move.
        self.assertEqual(self.resolved, [("attempt-1", 1), ("attempt-1", 1)])

    def test_a_cross_wired_workspace_refuses_before_it_is_read(self):
        elsewhere = os.path.realpath(
            os.path.join(self.temporary.name, "other-line"))
        os.makedirs(elsewhere, 0o2775)
        with self.assertRaises(ContractRefusal) as caught:
            self.prove(self.adapter(elsewhere))
        self.assertIn("held root map is not authority",
                      caught.exception.message)

    def test_a_custody_sibling_that_is_not_the_resolved_one_refuses(self):
        self.subject = dict(self.subject,
                            custody_path=os.path.join(self.temporary.name,
                                                      "elsewhere", "attempt-1"))
        with self.assertRaises(ContractRefusal) as caught:
            self.prove()
        self.assertIn("resolved line's sibling", caught.exception.message)

    def test_a_retained_locator_inside_the_writers_mount_refuses(self):
        """Bytes the worker can still reach are not retained."""
        inside = os.path.join(self.line, "custody", "attempt-1")
        self.subject = dict(self.subject, custody_path=inside)
        adapter = self.adapter()
        adapter.assignment_roots = {"workspace": self.line,
                                    "inputs": self.line + "-inputs"}
        with mock.patch.object(type(adapter), "_custody",
                               lambda _self, attempt: inside):
            with self.assertRaises(ContractRefusal) as caught:
                self.prove(adapter)
        self.assertIn("inside the writer's own mount",
                      caught.exception.message)

    def test_lifecycle_movement_during_the_walk_refuses(self):
        moved = dict(self.subject, writer_id="writer-2")
        with self.assertRaises(ContractRefusal) as caught:
            self.prove(answers=[dict(self.subject), moved])
        self.assertIn("changed while this manager was proving it readable",
                      caught.exception.message)

    def test_an_unreadable_line_refuses_and_is_not_repaired(self):
        private = os.path.join(self.line, "worker-private")
        os.mkdir(private, 0o700)
        os.chmod(private, 0o000)
        self.addCleanup(os.chmod, private, 0o755)
        with self.assertRaises(ContractRefusal) as caught:
            self.prove()
        self.assertIn("nothing is repaired", caught.exception.message)
        self.assertEqual(os.stat(private).st_mode & 0o777, 0o000)

    def test_an_ordinary_attempt_root_is_not_a_line_and_says_so(self):
        """Proof of the unused ordinary workspace cannot authorize the line."""
        ordinary = os.path.realpath(
            os.path.join(self.temporary.name, "attempt-1", "workspace"))
        os.makedirs(ordinary, 0o2775)
        with self.assertRaises(ContractRefusal):
            self.prove(self.adapter(ordinary))


class TheAttemptLogRoomIsItsOwnMount(unittest.TestCase):
    """W198667. Raw output is neither a result nor a protocol document, so it
    gets its own delivery, its own target and its own refusals.

    The owner selected durable capture for these private development
    deployments, and a stream discarded at creation cannot be captured later:
    the room has to be mounted when the container is made, like every other
    namespace a worker writes into.
    """

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.home = self.temporary.name
        self.logs = os.path.join(self.home, "logs", "attempt-1")
        os.makedirs(self.logs, 0o2770)
        self.control = ControlStore.open(
            os.path.join(self.home, "control.sqlite3"), incarnation="i-1",
            clock=lambda: "2026-09-18T00:00:00.000Z")
        self.addCleanup(self.control.close)
        configure_workspace_group(self.control, os.getgid())
        self.group = configured_workspace_group(self.control)

    def composed(self, delivered, **named):
        return run_vector("docker", image_digest=IMAGE, labels=LABELS,
                          assignment_roots=ROOTS, posture="execution",
                          workspace_group=self.group, name="baton-op-logs",
                          logs_delivered=delivered, **named)

    def mounts(self, argv):
        return [argv[at + 1] for at, one in enumerate(argv) if one == "--mount"]

    def test_the_room_is_mounted_WRITABLE_at_its_own_target(self):
        argv = self.composed(((self.logs, attempt_logs.LOG_TARGET, True),))
        wanted = (f"type=bind,source={self.logs},"
                  f"target={attempt_logs.LOG_TARGET},readonly=false")
        self.assertIn(wanted, self.mounts(argv))

    def test_no_delivery_mounts_nothing(self):
        """The delivery is a capability. A start that was given none composes
        no log mount at all, rather than a default room somewhere."""
        argv = self.composed(None)
        self.assertFalse([one for one in self.mounts(argv)
                          if attempt_logs.LOG_TARGET in one])

    def test_the_target_is_a_CONSTANT_and_never_an_operand(self):
        """A target a caller could vary is a container pointed somewhere
        else -- the same rule the launch document and the exchange have."""
        with self.assertRaisesRegex(ContractRefusal, "constant of this"):
            self.composed(((self.logs, "/output/logs", True),))

    def test_a_READ_ONLY_room_is_refused(self):
        """A worker that cannot write its log cannot leave the evidence."""
        with self.assertRaisesRegex(ContractRefusal, "cannot write its log"):
            self.composed(((self.logs, attempt_logs.LOG_TARGET, False),))

    def test_more_or_fewer_than_one_bind_is_refused(self):
        for delivered in ((), ((self.logs, attempt_logs.LOG_TARGET, True),
                               (self.logs, attempt_logs.LOG_TARGET, True))):
            with self.subTest(binds=len(delivered)):
                with self.assertRaisesRegex(ContractRefusal, "exactly one"):
                    self.composed(delivered)

    def test_a_bind_that_is_not_a_triple_is_refused(self):
        with self.assertRaises(ContractRefusal):
            self.composed(((self.logs, attempt_logs.LOG_TARGET),))

    def test_a_room_that_is_not_a_directory_is_refused(self):
        place = os.path.join(self.home, "not-a-room")
        with open(place, "w", encoding="utf-8") as handle:
            handle.write("a file is not a namespace")
        with self.assertRaisesRegex(ContractRefusal, "not a directory"):
            self.composed(((place, attempt_logs.LOG_TARGET, True),))

    def test_a_room_landing_INSIDE_another_family_is_refused(self):
        """Raw output and the surface it landed in would each be read as the
        other: an undeclared entry under `/output` is validated as a result,
        and a file under the exchange is read as a protocol event."""
        # The exchange's own targets, asked of the composer directly: a real
        # delivery is not needed to prove a target collision is refused.
        for taken in (exchange.EVENT_TARGET, exchange.COMMAND_TARGET):
            with self.subTest(taken=taken):
                argv = None
                try:
                    argv = run_vector(
                        "docker", image_digest=IMAGE, labels=LABELS,
                        assignment_roots=ROOTS, posture="execution",
                        workspace_group=self.group, name="baton-op-logs",
                        logs_delivered=((self.logs, taken, True),))
                except ContractRefusal:
                    continue
                self.fail(f"a log room was composed at {taken}: {argv}")

    def test_the_two_targets_are_DISTINCT_surfaces(self):
        """Said as a fact rather than left to the mount table: this is the
        whole reason the delivery exists rather than a subdirectory."""
        self.assertNotEqual(attempt_logs.LOG_TARGET, exchange.EVENT_TARGET)
        self.assertNotEqual(attempt_logs.LOG_TARGET, exchange.COMMAND_TARGET)
        self.assertFalse(attempt_logs.LOG_TARGET.startswith("/output"))


class TheScratchDeliveryIsOneWritableDiskBind(Configured):
    """W202663 (owner 2026-09-21T05:53:07Z) — the per-attempt scratch family.

    The verifier's deployment-setup tests refuse a fixture root inside the
    checkout or on a memory filesystem, and Job2 measured that the container
    offered no compliant place by mount contract. The delivery is one
    manager-allocated disk directory at the constant `/scratch`, execution
    only, absent by default.
    """

    def setUp(self):
        super().setUp()
        self._scratch = tempfile.TemporaryDirectory(prefix="v12-scratch-")
        self.addCleanup(self._scratch.cleanup)
        self.place = self._scratch.name
        # 05J/07X: the delivery makes the verifier's directories before any start.
        from baton_v12.worker_manager import temp_space
        for directory in temp_space.VERIFIER_DIRECTORIES:
            os.mkdir(os.path.join(self.place, directory), 0o700)

    def vector(self, **overrides):
        options = dict(image_digest=IMAGE, labels=LABELS,
                       assignment_roots=ROOTS, posture="execution",
                       workspace_group=self.group, name="baton-op-1",
                       scratch_delivered=self.place)
        options.update(overrides)
        return run_vector("docker", **options)

    def assert_no_command(self, refusal, remedy=None):
        """05R round 4 (G3a): the remedy NO SUPPORTED COMMAND EXISTS is the
        refusal's structured exit too (`[{label, argv, command, text}]`, no
        argv), stating the sentence the message ends with."""
        remedy = oci._SCRATCH_REMEDY if remedy is None else remedy
        self.assertEqual(refusal.exits, [{"label": "none", "command": None, "text": remedy}])
        self.assertTrue(refusal.message.endswith(remedy), refusal.message)
        self.assertTrue(remedy.startswith("No supported command fixes this"), remedy)

    def test_the_bind_is_composed_writable_at_the_constant_target(self):
        argv = self.vector()
        self.assertIn(f"type=bind,source={os.path.realpath(self.place)},"
                      f"target=/scratch,readonly=false", argv)

    def test_an_execution_start_without_it_is_refused_for_every_role(self):
        """05R: absent is a refusal, never an omission (was `absent means
        absent`, which let a start fall back to the tmpfs `/tmp`)."""
        with self.assertRaises(ContractRefusal) as refused:
            self.vector(scratch_delivered=None)
        said = str(refused.exception)
        self.assertEqual(refused.exception.message, oci.MISSING_SCRATCH)
        for word in ("/scratch", "/scratch-verifier", "every role", "No supported command fixes this", "scratch_delivery"):
            self.assertIn(word, said)
        self.assert_no_command(refused.exception, oci.MISSING_SCRATCH[oci.MISSING_SCRATCH.index("No supported command"):])

    def assert_verifier_split(self, refusal):
        """rc.11 batch (owner option C, 2026-12-17): THE VERIFIER REMEDY IS SPLIT BY ROLE. This
        composer serves every role, so it raises 05S's classified refusal; the adapter's own
        `start` states the role's remedy (an integration start: no supported command, and
        `temp_space.deliver`; `AnExecutionStartWithoutItsScratchNeverReachesTheEngine`)."""
        from baton_v12.worker_manager import temp_space
        self.assertEqual((refusal.category, refusal.code, refusal.temp_space_new_run), ("integrity", "path", True))
        self.assertTrue(refusal.message.endswith(temp_space.VERIFIER_EXIT), refusal.message)

    def test_both_binds_are_composed_or_neither_start_exists(self):
        """05R: the scratch and the verifier bind travel together."""
        argv = self.vector()
        self.assertEqual([one for one in argv if "/scratch" in one], scratch_fixture.operands(self.place))
        os.rmdir(os.path.join(self.place, ".baton-verifier-tmp"))
        with self.assertRaisesRegex(ContractRefusal, "carries no verifier temp directory") as refused:
            self.vector()
        # 05R round 2: and it says what ends it (rc.11 batch: by role).
        self.assert_verifier_split(refused.exception)

    def test_a_consent_runtime_still_composes_neither(self):
        argv = run_vector("docker", image_digest=IMAGE, labels=LABELS,
                          assignment_roots=ROOTS, posture="consent", name="baton-op-1")
        self.assertFalse([one for one in argv if "/scratch" in one])

    def test_a_missing_directory_refuses(self):
        with self.assertRaisesRegex(ContractRefusal, "not a directory") as refused:
            self.vector(scratch_delivered=os.path.join(self.place, "absent"))
        # 05R round 2: no dead end -- the refusal states that no command fixes it.
        self.assertIn("No supported command fixes this", refused.exception.message)
        self.assertIn("`temp_space.deliver`", refused.exception.message)
        self.assert_no_command(refused.exception)

    def test_a_delivery_that_is_not_one_canonical_path_refuses_with_the_same_remedy(self):
        """05R round 3 (G3; review r2 F6): the shared path owner
        (`canonical_source`) says what is wrong with a spelling and no more.
        Reached for THIS delivery, each of its refusals -- a relative path,
        a `..`, the engine's own separator, a value that is not text --
        carries the delivery's remedy: no command fixes it, and what does."""
        for place, said in ((os.path.relpath(self.place), "which is not an absolute path"),
                            (os.path.join(self.place, "..", "elsewhere"), "traverses with `..`"),
                            (self.place + ":ro", "carries a colon"),
                            (7, "")):
            with self.subTest(place=place):
                with self.assertRaises(ContractRefusal) as refused:
                    self.vector(scratch_delivered=place)
                self.assertIn(said, refused.exception.message)
                self.assertTrue(refused.exception.message.endswith(oci._SCRATCH_REMEDY), refused.exception.message)
                self.assert_no_command(refused.exception)
                self.assertIn("No supported command fixes this", refused.exception.message)
                self.assertIn("`temp_space.deliver`", refused.exception.message)

    def test_a_verifier_directory_that_is_a_link_refuses_with_the_same_remedy(self):
        """05R round 2: a link at the verifier's name is not the delivery's
        directory, and the refusal carries the no-command remedy too."""
        os.rmdir(os.path.join(self.place, ".baton-verifier-tmp"))
        os.symlink(self.place, os.path.join(self.place, ".baton-verifier-tmp"))
        # rc.11 batch: 05S says which it is (something that is not a directory holds the name).
        with self.assertRaisesRegex(ContractRefusal, "holds something that is not a directory") as refused:
            self.vector()
        self.assert_verifier_split(refused.exception)

    def test_a_consent_runtime_takes_no_scratch(self):
        with self.assertRaisesRegex(ContractRefusal, "consent runtime"):
            run_vector("docker", image_digest=IMAGE, labels=LABELS,
                       assignment_roots=ROOTS, posture="consent",
                       name="baton-op-1", scratch_delivered=self.place)

    def test_the_adapter_owns_it_at_construction_and_consent_refuses(self):
        adapter = OciAdapter(
            "docker", lambda argv, **_: None,
            identity={"image_digest": IMAGE,
                      "profile_digest": "sha256:" + "b" * 64,
                      "policy_digest": "sha256:" + "c" * 64,
                      "adapter_digest": "sha256:" + "d" * 64},
            assignment_roots=ROOTS, posture="execution",
            workspace_group=self.group, scratch_delivery=self.place)
        self.assertEqual(adapter.scratch_delivery, self.place)
        with self.assertRaisesRegex(ContractRefusal, "consent runtime"):
            OciAdapter(
                "docker", lambda argv, **_: None,
                identity={"image_digest": IMAGE,
                          "profile_digest": "sha256:" + "b" * 64,
                          "policy_digest": "sha256:" + "c" * 64,
                          "adapter_digest": "sha256:" + "d" * 64},
                assignment_roots=ROOTS, posture="consent",
                scratch_delivery=self.place)


class LaunchedImageEvidence(Adapting):
    """Synthetic engine facts; no daemon and no claim of image qualification."""
    def adapter(self, *answers, **kwargs):
        from baton_v12.worker_manager.oci import EnginePort
        adapter = super().adapter(*answers, **kwargs)
        engine = self.engine
        adapter.run = EnginePort(lambda argv, seconds=None: engine(argv))
        return adapter

    def document(self, *, image=IMAGE, started="2026-11-25T00:00:00Z", running=False):
        return {"Id": "runtime-1", "Image": image,
                "State": {"Running": running, "StartedAt": started},
                "Config": {"Labels": {LABEL_PREFIX + key: str(value) for key, value in LABELS.items()}}}

    def observed(self, document, *extra):
        adapter = self.adapter(answer(stdout=json.dumps(document)), *extra)
        adapter.codex_image_receipt = True
        return adapter.observe("runtime-1"), adapter

    def test_exact_image_and_fast_exited_start_evidence(self):
        for running in (True, False):
            observed, _ = self.observed(self.document(running=running))
            image = observed["image_observation"]
            self.assertEqual(image["image_id"], IMAGE)
            self.assertEqual(image["runtime_id"], "runtime-1")
            self.assertEqual(image["labels"], LABELS)
            self.assertEqual(image["started_at"], "2026-11-25T00:00:00Z")
            self.assertIsNone(image["resolution"])

    def test_bare_podman_image_ids_are_normalized_from_engine_evidence(self):
        observed, _ = self.observed(self.document(image=IMAGE[7:]))
        self.assertEqual(observed["image_observation"]["image_id"], IMAGE)
        image = "f"*64
        observed, _ = self.observed(self.document(image=image), answer(stdout=json.dumps({"Id": image, "RepoDigests": ["fixture@"+IMAGE]})))
        self.assertEqual(observed["image_observation"]["resolution"], {"image_id": "sha256:"+image, "registry_digest": IMAGE})
        for invalid in ("image-tag", "F"*64, "f"*63):
            observed, _ = self.observed(self.document(image=invalid))
            self.assertIsNone(observed["image_observation"])

    def test_created_only_or_malformed_start_has_no_receipt(self):
        for stamp in (None, "", "0001-01-01T00:00:00Z", "2026-11-25T00:00:00", "untrusted text"):
            observed, _ = self.observed(self.document(started=stamp))
            self.assertEqual(observed["state"], "quiescent")
            self.assertIsNone(observed["image_observation"])

    def test_missing_image_or_labels_does_not_change_cessation(self):
        for key in ("Image", "Config"):
            document = self.document(); del document[key]
            observed, _ = self.observed(document)
            self.assertEqual(observed["state"], "quiescent")
            self.assertIsNone(observed["image_observation"])

    def test_registry_digest_resolution_comes_from_engine(self):
        image_id = "sha256:" + "f" * 64
        observed, _ = self.observed(self.document(image=image_id),
            answer(stdout=json.dumps({"Id": image_id, "RepoDigests": ["example.invalid/fixture@" + IMAGE]})))
        self.assertEqual(observed["image_observation"]["resolution"], {"image_id": image_id, "registry_digest": IMAGE})
        self.assertEqual(self.engine.vectors[-1], ["docker", "inspect", "--type", "image", "--format", "{{json .}}", IMAGE])

    def test_wrong_image_cannot_be_resolved_by_labels_or_requested_echo(self):
        image_id = "sha256:" + "f" * 64
        for document in ({"Id": IMAGE, "RepoDigests": ["fixture@" + IMAGE]},
                         {"Id": image_id, "RepoDigests": ["fixture@sha256:" + "e" * 64]},
                         {"Id": image_id, "requested": IMAGE}, {}):
            observed, _ = self.observed(self.document(image=image_id), answer(stdout=json.dumps(document)))
            self.assertEqual(observed["image_observation"]["image_id"], image_id)
            self.assertIsNone(observed["image_observation"]["resolution"])

    def test_registry_digest_can_reconcile_listing_with_image_id(self):
        image_id = "sha256:" + "f" * 64
        adapter = self.adapter(answer(stdout=listing(image=image_id)),
            answer(stdout=json.dumps({"Id": image_id, "RepoDigests": ["fixture@" + IMAGE]})))
        adapter.codex_image_receipt = True
        self.assertEqual(adapter.list({"labels": LABELS})[0]["runtime_id"], "runtime-1")

    def test_foreign_inspection_and_missing_container_cannot_supply_image(self):
        document = self.document(); document["Id"] = "another-runtime"
        observed, _ = self.observed(document)
        self.assertEqual(observed["state"], "uncertain")
        self.assertNotIn("image_observation", observed)

    def test_legacy_observation_has_no_new_receipt_or_image_query(self):
        adapter = self.adapter(answer(stdout=json.dumps(self.document())))
        observed = adapter.observe("runtime-1")
        self.assertNotIn("image_observation", observed)
        self.assertEqual(len(self.engine.vectors), 1)
