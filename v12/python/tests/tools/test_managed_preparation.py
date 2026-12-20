"""W161230 slice2 CHECKPOINT A.1: the preparation input, at both ends.

THE PRODUCER AND THE CONSUMER ARE DRIVEN TOGETHER HERE, because that is the
only place their agreement is a fact rather than an intention.
`integration_bundle.compose_preparation_input` runs in the manager and imports
its contracts; `reconciliation_task` runs in a container and imports no
manager. Each therefore spells the source-tree measurement separately, and a
restatement nobody checks is how two readers come to disagree -- so these cases
publish a REAL input with the real producer and measure it with the REAL
consumer.
"""
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import inspect
import tempfile
import unittest
from unittest import mock

from tests.manager import disk_roots

from baton_v12.contracts import ContractRefusal

WORKER = pathlib.Path(__file__).resolve().parents[3] / "worker"
sys.path.insert(0, str(WORKER))

import reconciliation_entry as entry                      # noqa: E402
import reconciliation_task as task                        # noqa: E402

# W384870 (review 2026-11-18T06-49-00Z): THE SUPPORTED MODULE IMPORT, as `test_integration_bundle`
# and `test_managed_apply` already spell it and as `tools/*` import each other (`from . import
# integration_bundle`). The bare `import integration_bundle` resolved only because the runner starts
# every shard as `python tools/parallel_test.py ...`, which puts `tools/` first on `sys.path`; under
# `just test-one` the module could not be imported at all. One module object either way now.
from tools import integration_bundle as bundle            # noqa: E402


class ThePublishedInputIsMeasuredTheSameWayAtBothEnds(unittest.TestCase):
    """The producer and the consumer, driven together.

    `integration_bundle.compose_preparation_input` runs in the manager and
    imports its contracts; `reconciliation_task` runs in a container and
    imports no manager. Each therefore spells the source-tree measurement
    separately, and a restatement nobody checks is how two readers come to
    disagree -- so these cases publish a REAL export and measure it with the
    REAL consumer.
    """

    def setUp(self):
        self.root = tempfile.TemporaryDirectory(prefix="v12-preparation-in-")
        self.addCleanup(_release, self.root)
        self.place = os.path.join(self.root.name, "input")
        self.line = RealLine(os.path.join(self.root.name, "line"))
        self.line.write("feature.py", "VALUE = 1\n")
        base = self.line.commit("base")
        self.line.write("fix.py", "VALUE = 2\n")
        candidate = self.line.commit("candidate")
        self.line.run(["checkout", "--quiet", "-b", "target", base])
        self.line.write("other.py", "OTHER = 1\n")
        target = self.line.commit("target")
        self.revisions = {"base": base, "candidate": candidate,
                          "target_revision": target}

    def request(self, **changed):
        held = {"schema": task.REQUEST_SCHEMA, "source": dict(self.revisions),
                "commands": ["combined"]}
        held.update(changed)
        return held

    def published(self, request=None):
        return bundle.compose_preparation_input(
            self.place,
            request=self.request() if request is None else request,
            runner=_runner, repository=self.line.place)

    def test_the_producer_and_the_worker_measure_one_digest(self):
        """Neither side is trusted to describe the other's measurement."""
        answer = self.published()
        measured = task.measure(os.path.join(self.place,
                                             task.SOURCE_DIRECTORY))
        self.assertEqual(answer["input_digest"], measured["tree_digest"])

    def test_the_two_spellings_of_the_published_names_are_equal(self):
        """A name spelled twice is a name that can drift."""
        self.assertEqual(bundle.PREPARATION_SOURCE_DIRECTORY,
                         task.SOURCE_DIRECTORY)
        self.assertEqual(bundle.PREPARATION_REQUEST_DOCUMENT,
                         task.REQUEST_NAME)
        self.assertEqual(bundle.PREPARATION_OBJECTS, task.OBJECTS_NAME)

    def test_the_embedded_request_does_not_hash_itself(self):
        """THE FLAGGED DIGEST CYCLE, broken by ORDER rather than by a rule."""
        answer = self.published()
        self.assertEqual(answer["request"]["input_digest"],
                         answer["input_digest"])
        self.assertNotEqual(answer["bundle_digest"], answer["input_digest"])
        published = [one["path"] for one in answer["manifest"]]
        sourced = [one["path"] for one in answer["source_manifest"]]
        self.assertIn(task.REQUEST_NAME, published)
        self.assertNotIn(task.REQUEST_NAME, sourced)

    def test_the_input_digest_is_measured_and_never_supplied(self):
        """A caller that passed one would be asserting a measurement it did
        not take."""
        with self.assertRaises(Exception) as caught:
            self.published(self.request(input_digest="sha256:" + "0" * 64))
        self.assertIn("MEASURED here", str(caught.exception))

    def test_a_revision_expression_refuses_before_anything_is_written(self):
        with self.assertRaises(Exception):
            self.published(self.request(
                source=dict(self.revisions, candidate="HEAD~1")))
        self.assertFalse(os.path.exists(self.place))

    def test_the_worker_verifies_the_published_artifacts(self):
        answer = self.published()
        measured = task.verify_input(self.place, answer["request"])
        self.assertTrue(measured["entry_count"])

    def test_a_changed_published_artifact_refuses(self):
        answer = self.published()
        victim = os.path.join(self.place, task.SOURCE_DIRECTORY,
                              task.OBJECTS_NAME)
        os.chmod(os.path.join(self.place, task.SOURCE_DIRECTORY), 0o755)
        os.chmod(victim, 0o644)
        with open(victim, "ab") as handle:
            handle.write(b"tampered")
        with self.assertRaises(task.PreparationRefusal) as caught:
            task.verify_input(self.place, answer["request"])
        self.assertIn("not the ones this request was composed over",
                      str(caught.exception))

    def test_an_input_with_no_source_tree_refuses(self):
        empty = os.path.join(self.root.name, "empty")
        os.mkdir(empty)
        with self.assertRaises(task.PreparationRefusal) as caught:
            task.verify_input(empty, {"input_digest": "sha256:" + "0" * 64})
        self.assertIn("publishes no source", str(caught.exception))

    def test_a_publication_is_written_once(self):
        self.published()
        with self.assertRaises(Exception):
            self.published()

    def test_the_published_tree_is_immutable(self):
        answer = self.published()
        for one in answer["manifest"]:
            mode = os.stat(os.path.join(self.place, one["path"])).st_mode
            self.assertEqual(mode & 0o777, bundle.BUNDLE_FILE)


V = "git"

HARNESS = ("import os\n"
           "raise SystemExit(0 if os.path.exists('fix.py') else 1)\n")


def _release(root):
    """The publication is 0555/0444, so ordinary cleanup cannot remove it."""
    for where, _, names in os.walk(root.name):
        os.chmod(where, 0o755)
        for one in names:
            try:
                os.chmod(os.path.join(where, one), 0o644)
            except OSError:
                pass
    root.cleanup()


def _runner(argv, *, directory):
    from tests.host_git_support import spawn  # 07C: a host_git Command carries its own directory
    answered = spawn(argv, cwd=directory, capture_output=True, timeout=120)
    return {"returncode": answered.returncode, "stdout": answered.stdout,
            "stderr": answered.stderr}


class RealLine:
    """A disposable retained line with REAL history.

    The whole point of review claim168049 is that preassembled state files
    cannot establish where a combined candidate came from. So these cases build
    an actual base, an actual candidate and a target that moved INDEPENDENTLY,
    and let the worker derive the combination itself.
    """

    def __init__(self, place):
        self.place = place
        os.makedirs(place, exist_ok=True)
        self.run(["init", "--quiet", "-b", "main", "."])
        self.run(["config", "user.email", "preparation@example.invalid"])
        self.run(["config", "user.name", "preparation"])

    def run(self, argv):
        answered = subprocess.run([V] + argv, cwd=self.place,
                                  capture_output=True, timeout=120)
        if answered.returncode:
            raise AssertionError(argv + [answered.stderr.decode()[:400]])
        return answered.stdout.decode().strip()

    def write(self, name, body):
        with open(os.path.join(self.place, name), "w", encoding="utf-8") as h:
            h.write(body)

    def commit(self, message):
        self.run(["add", "-A"])
        self.run(["commit", "--quiet", "-m", message])
        return self.run(["rev-parse", "HEAD"])

    def tree_of(self, revision):
        return self.run(["rev-parse", revision + "^{tree}"])


class OnePreparationRunsThroughTheOrdinaryWorker(unittest.TestCase):
    """CHECKPOINT A.2 -- the configured preparation, end to end, over a REAL
    line.

    The real producer exports the accepted objects, the real request composer
    builds the document, and the real agent the image injects into
    `baton_worker.main` derives the combination itself. Nothing here is
    preassembled and nothing here is a status-only stand-in.
    """

    TARGET_FILE = "target_only.py"

    def setUp(self):
        from baton_v12.integration import managed_execution as managed
        from baton_v12.job_manager import execution_limits

        self.managed = managed
        self.root = tempfile.TemporaryDirectory(prefix="v12-preparation-run-")
        self.addCleanup(_release, self.root)
        self.limits = execution_limits.resolved(
            None, execution_limits.CURRENT_GENERATION)
        self.line = RealLine(os.path.join(self.root.name, "line"))
        self.input = os.path.join(self.root.name, "input")
        self.output = os.path.join(self.root.name, "output")
        self.scratch = os.path.join(self.root.name, "scratch")
        os.makedirs(self.output)
        self.revisions = self.history()
        self.published = bundle.compose_preparation_input(
            self.input, request=self.request(), runner=_runner,
            repository=self.line.place)

    def history(self, conflicting=False):
        """base -> candidate (adds the fix), and a target that moved on its
        own. `conflicting` makes both sides change the SAME line."""
        line = self.line
        line.write("feature.py", "VALUE = 1\n")
        line.write("harness.py", HARNESS)
        base = line.commit("base")
        line.write("fix.py", "VALUE = 2\n")
        if conflicting:
            line.write("feature.py", "VALUE = 2  # candidate\n")
        candidate = line.commit("candidate adds the fix")
        line.run(["checkout", "--quiet", "-b", "target", base])
        if conflicting:
            line.write("feature.py", "VALUE = 99  # target\n")
        else:
            line.write(self.TARGET_FILE, "TARGET = True\n")
        target = line.commit("the target moved independently")
        return {"base": base, "candidate": candidate,
                "target_revision": target}

    def request(self, **changed):
        held = {"orchestration_id": "o1", "canonical_target_id": "t1",
                "job_id": "job-a", "line_id": "line-b",
                "source_proposal_id": "p1", "source": dict(self.revisions),
                "authority": {"path_set_digest": "sha256:" + "1" * 64,
                              "test_scope_digest": "sha256:" + "2" * 64},
                "harness_digest": "sha256:" + "h" * 64,
                "profile_digest": "sha256:" + "p" * 64,
                "input_digest": "sha256:" + "0" * 64,
                "execution_limits": self.limits,
                "commands": list(task.CAUSAL_ORDER)}
        held.update(changed)
        composed = self.managed.preparation_request(**held)
        composed.pop("input_digest")
        return composed

    def launch(self, limits=None):
        return {"contract": "prepare this",
                "job_execution": {"execution_limits":
                                  self.limits if limits is None else limits}}

    def agent(self, **changed):
        held = {"input_root": self.input, "output_root": self.output,
                "scratch": self.scratch}
        held.update(changed)
        return entry.PreparationAgent(**held)

    def declared(self):
        return [{"name": entry.REPORT_OUTPUT, "path": "report"},
                {"name": entry.CANDIDATE_OUTPUT, "path": "candidate"},
                {"name": entry.OBJECTS_OUTPUT, "path": "objects"}]

    def report(self, output=None):
        with open(os.path.join(output or self.output, "report",
                               "report.json")) as one:
            return json.load(one)

    # -- what the coordinator is allowed to send -----------------------------

    def test_only_accepted_objects_are_published_not_prepared_trees(self):
        """REVIEW claim168049 [P1]. A container handed a finished combined tree
        derives nothing and can never meet a conflict, so its success would say
        nothing about where that content came from. What travels is OBJECTS."""
        self.assertEqual([one["path"] for one in
                          self.published["source_manifest"]],
                         [bundle.PREPARATION_OBJECTS])
        self.assertEqual(bundle.PREPARATION_OBJECTS, task.OBJECTS_NAME)

    # -- what the worker derives ---------------------------------------------

    def test_the_worker_derives_the_combination_and_runs_the_sequence(self):
        answered = self.agent().work(self.launch(), self.declared())
        self.assertEqual(answered["disposition"], "completed")
        report = self.report()
        self.assertEqual(report["kind"], "measured")
        # THE BASE FAILS BECAUSE THE FIX IS ABSENT, under the COMBINED
        # content's own harness, carried in.
        self.assertEqual(
            {one["name"]: (one["status"], one["harness_added"])
             for one in report["completed"]},
            {"combined": (0, False), "base": (1, True), "isolated": (0, False)})
        self.assertEqual(report["not_run"], [])

    def test_the_derived_candidate_is_not_the_original_candidate(self):
        """`_CausalObserver.observe` uses `basis[candidate]` for the prepared
        workspace and `self._candidate` for the original isolated line. Those
        are two identities, and a copied state label does not make them one."""
        self.agent().work(self.launch(), self.declared())
        derived = self.report()["derived_candidate"]
        self.assertNotEqual(derived["revision"], self.revisions["candidate"])
        self.assertNotEqual(derived["tree"],
                            self.line.tree_of(self.revisions["candidate"]))
        # AND THE ORIGINALS TRAVEL BESIDE IT, not instead of it.
        self.assertEqual(derived["candidate"], self.revisions["candidate"])
        self.assertEqual(derived["base"], self.revisions["base"])
        self.assertEqual(derived["target_revision"],
                         self.revisions["target_revision"])

    def test_the_targets_own_changes_survive_the_combination(self):
        """A preparation that took the candidate's tree wholesale would
        silently discard everything the target gained since the base -- and
        would still look like a success."""
        self.agent().work(self.launch(), self.declared())
        produced = os.listdir(os.path.join(self.output, "candidate"))
        self.assertIn(self.TARGET_FILE, produced)
        self.assertIn("fix.py", produced)
        # The original candidate does NOT contain the target's file, so this
        # could only have come from a real combination.
        self.assertNotIn(
            self.TARGET_FILE,
            self.line.run(["ls-tree", "--name-only",
                           self.revisions["candidate"]]).split())

    def test_a_real_conflict_refuses_and_is_reported_as_one(self):
        """Two independent changes to one region cannot be combined, and
        resolving that by preferring a side would invent a candidate nobody
        wrote."""
        root = tempfile.TemporaryDirectory(prefix="v12-preparation-clash-")
        self.addCleanup(_release, root)
        self.line = RealLine(os.path.join(root.name, "line"))
        self.revisions = self.history(conflicting=True)
        self.input = os.path.join(root.name, "input")
        self.output = os.path.join(root.name, "output")
        os.makedirs(self.output)
        bundle.compose_preparation_input(
            self.input, request=self.request(), runner=_runner,
            repository=self.line.place)
        answered = self.agent(scratch=os.path.join(root.name,
                                                   "scratch")).work(
            self.launch(), self.declared())
        report = self.report()
        self.assertEqual(report["kind"], "not-collected")
        self.assertEqual(report["tag"], "conflict")
        self.assertEqual(report["phase"], "combined")
        self.assertEqual(report["completed"], [])
        self.assertEqual(report["not_run"], list(task.CAUSAL_ORDER))
        self.assertIsNone(report["derived_candidate"])
        # NO PREPARED CANDIDATE IS HANDED BACK, because there is not one.
        self.assertEqual(
            [one["status"] for one in answered["outputs"]
             if one["name"] == entry.CANDIDATE_OUTPUT], ["absent"])

    def test_a_revision_outside_the_published_objects_refuses(self):
        """The bundle is the whole object supply: there is no remote and no
        other line reachable from this container, so what a preparation can
        derive from is bounded by what was accepted."""
        stranger = dict(self.revisions, candidate="f" * 40)
        with self.assertRaises(task.PreparationRefusal) as caught:
            task.materialize(self.input,
                             dict(self.published["request"], source=stranger),
                             self.scratch)
        self.assertIn("do not contain", str(caught.exception))

    # -- the boundary --------------------------------------------------------

    def test_the_states_are_private_and_the_publication_is_untouched(self):
        self.agent().work(self.launch(), self.declared())
        for state in task.CAUSAL_ORDER:
            place = os.path.join(self.scratch, state)
            self.assertTrue(os.path.isdir(place))
            self.assertEqual(os.stat(place).st_mode & 0o777, 0o700)
        self.assertEqual(
            task.measure(os.path.join(self.input,
                                      task.SOURCE_DIRECTORY))["tree_digest"],
            self.published["input_digest"])

    def test_a_tampered_published_artifact_never_reaches_execution(self):
        """A helper that refuses when called proves nothing about a
        composition that forgot to call it."""
        victim = os.path.join(self.input, task.SOURCE_DIRECTORY,
                              task.OBJECTS_NAME)
        os.chmod(os.path.join(self.input, task.SOURCE_DIRECTORY), 0o755)
        os.chmod(victim, 0o644)
        with open(victim, "ab") as handle:
            handle.write(b"tampered")
        with self.assertRaises(task.PreparationRefusal) as caught:
            self.agent().work(self.launch(), self.declared())
        self.assertIn("not the ones this request was composed over",
                      str(caught.exception))
        self.assertFalse(os.path.exists(self.scratch))
        self.assertFalse(os.path.exists(os.path.join(self.output, "report")))

    def test_a_request_disagreeing_with_the_launch_never_runs(self):
        other = dict(self.limits, compatibility_generation=999)
        with self.assertRaises(task.PreparationRefusal):
            self.agent().work(self.launch(limits=other), self.declared())
        self.assertFalse(os.path.exists(self.scratch))

    def test_a_launch_without_sealed_limits_declines_rather_than_starting(self):
        answered = self.agent().consider({"contract": "prepare"}, {})
        self.assertEqual(answered["decision"], "decline")
        self.assertIn("no verified limits", answered["reason"])

    def test_the_command_bound_comes_from_the_launch_and_is_not_invented(self):
        self.assertEqual(entry._bound(self.limits), 300)
        self.assertEqual({name: held["seconds"] for name, held in self.limits["boundaries"].items()},
                         {"provider_turn": 7200, "ordinary_verification": 900,
                          "integration_verification": 1800, "host_verification": 300})
        with self.assertRaises(task.PreparationRefusal) as caught:
            entry._bound(dict(self.limits, boundaries={}))
        self.assertIn("will not invent one", str(caught.exception))

    def test_a_job_override_reaches_the_relocated_command_boundary(self):
        from baton_v12.job_manager import execution_limits
        owned = execution_limits.resolved({"verification_command_seconds": 77},
                                          execution_limits.CURRENT_GENERATION)
        self.assertEqual(entry._bound(owned), 77)
        self.assertEqual(owned["boundaries"]["provider_turn"]["seconds"], 7200)

    def test_the_worker_holds_no_manager_or_target_capability(self):
        """The derivation happens here, which makes "what else can it reach"
        the question. It reaches the published objects and nothing further."""
        import ast
        import pathlib

        for module in (task, entry):
            tree = ast.parse(pathlib.Path(module.__file__)
                             .read_text(encoding="utf-8"))
            names = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names.update(one.name.split(".")[0]
                                 for one in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names.add(node.module.split(".")[0])
            self.assertNotIn("baton_v12", names)
        # THE STRING LITERALS THE CODE ACTUALLY USES, not the prose. This
        # module's own docstring says "there is no remote, no network and no
        # other line reachable from this container" -- so a text search finds
        # the sentence promising the absence, exactly as it did for `serve` in
        # the viewer and for `baton_v12` here earlier. Docstrings are excluded
        # and what remains is what the program can actually pass to a command.
        tree = ast.parse(pathlib.Path(task.__file__)
                         .read_text(encoding="utf-8"))
        spoken = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef)):
                held = ast.get_docstring(node, clean=False)
                if held is not None:
                    spoken.add(held)
        literals = {node.value for node in ast.walk(tree)
                    if isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and node.value not in spoken}
        for absent in ("remote", "clone", "push", "pull", "http://",
                       "https://", "ssh://"):
            self.assertNotIn(absent, literals)
        # AND NOTHING IT PASSES CONTAINS A URL SCHEME.
        self.assertFalse([one for one in literals if "://" in one])

    def test_the_entry_is_baton_workers_main_and_not_a_second_serve_loop(self):
        import ast
        import pathlib

        source = (pathlib.Path(entry.__file__)).read_text(encoding="utf-8")
        tree = ast.parse(source)
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(one.name.split(".")[0] for one in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module.split(".")[0])
        self.assertEqual(names, {"os", "sys", "baton_worker",
                                 "reconciliation_task"})
        called = {node.func.attr for node in ast.walk(tree)
                  if isinstance(node, ast.Call)
                  and isinstance(node.func, ast.Attribute)}
        self.assertIn("main", called)
        for absent in ("serve", "read_launch", "launched"):
            self.assertNotIn(absent, called)


class TheCoordinatorHostNeverPrepares(unittest.TestCase):
    """W161230 slice2: THE COORDINATOR-HOST PREPARATION TRAP.

    A finite acceptance case in its own right -- "trap legacy `prepare_result`/
    `_CausalObserver`/`_ConfiguredExecution` or actual merge/harness runner
    calls in the managed coordinator process; fail if preparation escapes the
    worker seam; allow only declared read-only identity/object export; show the
    trap catches an intentionally invoked forbidden boundary."

    WHY IT IS BUILT BEFORE THE BRANCH IT GUARDS. The managed branch's whole
    claim is that preparation happens at the WORKER, and a branch is the worst
    possible place to discover that claim is false: by then a merge has already
    run on the coordinator's host, in the coordinator's workspace, under the
    coordinator's capabilities. The trap is what makes "it did not happen here"
    a measurement rather than a reading of the code, and A.5's proving test is
    written to run inside it.

    WHAT IT INTERCEPTS, STATED NARROWLY. Each forbidden owner's MODULE
    ATTRIBUTE is replaced with something that raises, so a call that resolves
    the name at call time is caught however the call site spells it. Review
    claim168871 corrected the broader sentence that used to be here: this does
    NOT intercept a reference captured before the trap was armed, nor a
    pre-existing class base, so "every reachable coordinator execution path is
    intercepted" is more than these cases measure. The consequence is an
    ORDERING REQUIREMENT rather than a weaker guard -- A.5's composed test must
    arm the trap BEFORE it constructs or captures the managed call path, and
    instrument that path's own execution boundaries.

    AND THE ONE THING IT MUST NOT TRAP is the declared read-only export. The
    selected composition allows exactly that on the coordinator -- identity
    reads and one bounded object export -- so a trap that forbade it would
    forbid the accepted design rather than the defect, and every managed branch
    would have to disable it to work. `compose_preparation_input` takes its
    runner by injection, which is what makes the distinction expressible: the
    trap closes `stage_execution._git_run`, the coordinator's own harness and
    merge runner, and leaves an explicitly supplied read-only runner alone.
    """

    FORBIDDEN = ("prepare_result", "record_causal_observations")

    def setUp(self):
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
        from baton_v12.integration import reconciliation
        from tools import stage_execution

        self.reconciliation = reconciliation
        self.stage_execution = stage_execution
        self.reached = []

    def trapped(self):
        """Every forbidden coordinator-host boundary, replaced by a refusal."""
        import contextlib
        from unittest import mock

        def refuse(name):
            def caught(*arguments, **keywords):
                self.reached.append(name)
                raise AssertionError(
                    "coordinator-host preparation escaped the worker seam: "
                    + name)
            return caught

        held = contextlib.ExitStack()
        for name in self.FORBIDDEN:
            held.enter_context(mock.patch.object(
                self.reconciliation, name, refuse(
                    "reconciliation." + name)))
        for name in ("_CausalObserver", "_ConfiguredExecution", "_git_run"):
            held.enter_context(mock.patch.object(
                self.stage_execution, name,
                refuse("stage_execution." + name)))
        return held

    # -- the trap catches what it is for ----------------------------------

    def test_the_trap_catches_an_intentionally_invoked_boundary(self):
        """THE TRAP IS SHOWN TO WORK, which is the half a trap usually skips.

        Each forbidden boundary is invoked ON PURPOSE inside the trap and must
        be caught. A trap nobody demonstrated is a trap nobody knows is armed:
        every case below rests on this one.
        """
        for name, invoke in (
                ("reconciliation.prepare_result",
                 lambda: self.reconciliation.prepare_result(None, None, None,
                                                            None, None)),
                ("reconciliation.record_causal_observations",
                 lambda: self.reconciliation.record_causal_observations(
                     None, None, result_id="result-1")),
                ("stage_execution._CausalObserver",
                 lambda: self.stage_execution._CausalObserver()),
                ("stage_execution._ConfiguredExecution",
                 lambda: self.stage_execution._ConfiguredExecution()),
                ("stage_execution._git_run",
                 lambda: self.stage_execution._git_run(("merge",)))):
            with self.subTest(boundary=name):
                self.reached = []
                with self.trapped():
                    with self.assertRaises(AssertionError) as caught:
                        invoke()
                self.assertIn("escaped the worker seam", str(caught.exception))
                self.assertEqual(self.reached, [name])

    # -- and the declared read-only export is NOT trapped -------------------

    def test_the_declared_read_only_export_runs_inside_the_trap(self):
        """THE ONE COORDINATOR ACT THE DESIGN ALLOWS, proved to survive.

        `compose_preparation_input` performs one bounded read-only export over
        the retained line through a runner it is GIVEN. That injection is what
        makes the boundary expressible: the coordinator's own merge and harness
        runner is closed, and this is not it.
        """
        line = RealLine(tempfile.mkdtemp(prefix="w161230-trap-line-"))
        self.addCleanup(shutil.rmtree, line.place, ignore_errors=True)
        # A REAL LINE, the same shape the derivation cases build: a base, a
        # candidate that adds the fix, and a target that moved on its own.
        line.write("feature.py", "VALUE = 1\n")
        base = line.commit("base")
        line.write("fix.py", "VALUE = 2\n")
        candidate = line.commit("candidate adds the fix")
        line.run(["checkout", "--quiet", "-b", "target", base])
        line.write("moved.py", "TARGET = True\n")
        target = line.commit("the target moved independently")
        # THE BUNDLE IS PUBLISHED ONCE AND NEVER APPENDED TO, so the
        # destination must NOT exist: only its parent is made here.
        home = tempfile.mkdtemp(prefix="w161230-trap-input-")
        # W384870: the publication under here is 0555/0444 on purpose (see `_release`).
        self.addCleanup(disk_roots.remove_owned_root, home)
        destination = os.path.join(home, "published")

        request = {
            "schema": "baton.v12.managed-preparation-request/1",
            "orchestration_id": "integration-trap-1",
            "canonical_target_id": "target:mainline",
            "job_id": "job-a", "line_id": "line-1",
            "source_proposal_id": "proposal-1",
            "source": {"base": base, "candidate": candidate,
                       "target_revision": target},
            "authority": {"path_set_digest": "sha256:" + "1" * 64,
                          "test_scope_digest": "sha256:" + "2" * 64},
            "harness_digest": "sha256:" + "h" * 64,
            "profile_digest": "sha256:" + "p" * 64,
            "execution_limits": None,
            "commands": ["combined", "base", "isolated"]}
        request.pop("execution_limits")

        with self.trapped():
            published = bundle.compose_preparation_input(
                destination, request=request, runner=_runner,
                repository=line.place)
        # IT REALLY EXPORTED, and the trap was armed while it did.
        self.assertTrue(published["input_digest"].startswith("sha256:"))
        self.assertEqual(self.reached, [])
        # AND THE COORDINATOR'S OWN RUNNER WAS NEVER THE ONE USED.
        with self.trapped():
            with self.assertRaises(AssertionError):
                self.stage_execution._git_run(("merge",))

    def test_the_legacy_host_branch_is_preserved_beside_the_managed_seam(self):
        """THE DIRECT AND LEGACY PATHS SURVIVE, which is a standing product
        requirement rather than a temporary baseline.

        The previous form of this case asserted that `adopt_prepared_candidate`
        was ABSENT from `stage_execution.py` -- a baseline that would have made
        successful implementation fail, which review claim168871 called out.
        The historical fact is preserved in this Work's record; what is
        asserted here is the invariant that outlives the wiring: the legacy
        host branch still reaches its own owners, so a managed deployment is an
        addition rather than a replacement.
        """
        import inspect

        source = inspect.getsource(self.stage_execution.Integration.reconciled)
        self.assertIn("prepare_result", source)
        self.assertIn("_CausalObserver", source)


class TheResolverCallsItsOwnersCorrectly(unittest.TestCase):
    """W161230: the two API mismatches review claim169477 reproduced.

    Both were call-shape defects that only a real call could find, and both
    were mine: `required_tests` belongs to `Integration` and I reached for it
    on the deployment, which has no such member; and
    `job_execution_reader`'s reader takes four KEYWORD-ONLY operands and I
    called it positionally. The reviewer's diagnostic probe is preserved
    history -- it constructs the old signature and cannot run against the
    corrected one -- so these are the typed checks that replace it.
    """

    def setUp(self):
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
        from tools import stage_execution

        self.stage_execution = stage_execution

    def resolver(self, jobs=None, required=None):
        held = self.stage_execution.StageDeployment.__new__(
            self.stage_execution.StageDeployment)
        held.jobs = jobs
        return self.stage_execution.PreparationResolver(
            # THE INTEGRATION WORKER'S OWN HELD DEPLOYMENT, whose shape this
            # stub had stated incompletely. `_held_integration` derives
            # `input_manifest` for this role and `_held` already proved the
            # adapter, image and toolchain, so a stub omitting them was
            # asserting over a document the composition never sees.
            held, worker={"participant": "baton.impl-a",
                          "profile_digest": "sha256:" + "p" * 64,
                          "policy_digest": "sha256:" + "q" * 64,
                          "profile_name": "reference",
                          "adapter_name": "reference",
                          "adapter_digest": "sha256:" + "a" * 64,
                          "image_digest": "sha256:" + "m" * 64,
                          "input_manifest": {
                              "manifest_digest": "sha256:" + "i" * 64,
                              "toolchain_digest": "sha256:" + "t" * 64},
                          "task_bytes": b'{"apply": "instructions"}'},
            required_tests=required or (lambda job_id: {"job": job_id}))

    def composed(self, given, integrator=None, deployment=None,
                 authority=None, closed=None):
        """Drive the ACTUAL construction, with the resource constructors the
        review's probe used. Nothing here asserts syntax."""
        from tools import stage_execution

        closed = [] if closed is None else closed

        class Ordinary:
            def __init__(self, job_id):
                self.job_id = job_id

            def close(self):
                closed.append(self.job_id)

        def compose(*arguments, **keywords):
            return Ordinary(len(closed))

        with mock.patch.object(stage_execution.single_worker,
                               "worker_operations", compose):
            answer = stage_execution._integration_operations(
                given, {"role": "integration",
                        "deployment": {"participant": "baton.impl-a",
                                       "profile_digest": "sha256:" + "p" * 64,
                                       "policy_digest": "sha256:" + "q" * 64,
                                       "profile_name": "reference",
                                       "task_bytes": b'{"apply": "x"}'}},
                object(), object(), authority,
                engine_run=None, clock=None, checkpoint=None,
                job_store=object(), integrator=integrator,
                deployment=deployment)
        return answer, closed

    def given(self, **changed):
        # A BINDING WITH NO JOB is the shape `_served_deployment` returns
        # early on, so this drives the construction without needing a producer
        # worker that this case is not about.
        held = {"job_bindings": [{"job_id": None}], "workers": []}
        held.update(changed)
        return held

    # -- the closed selection, driven rather than inspected -----------------

    def test_an_unselected_deployment_composes_no_preparation(self):
        answer, closed = self.composed(self.given())
        self.assertIsNone(answer._preparation)
        self.assertEqual(closed, [])

    def test_a_selection_this_build_cannot_place_refuses(self):
        """A STRING IS NOT A DECISION. Review claim169661: `given.get(...)`
        accepted the string "false" as a selection, so a deployment spelling
        its refusal would have been opted in BY THE SPELLING. The vocabulary is
        closed, and a value outside it refuses rather than being guessed."""
        for held in ("false", "true", 1, 0, "", None if False else "yes"):
            with self.subTest(configured=held):
                with self.assertRaises(ContractRefusal) as caught:
                    self.composed(self.given(integration_preparation=held))
                self.assertIn("cannot place", str(caught.exception))

    def test_a_malformed_selection_refuses_at_STATIC_PREFLIGHT(self):
        """THE RIGHT MOMENT, which review claim169721 measured me getting
        wrong.

        I validated the selection in `_integration_operations`, so seven
        malformed values were ADMITTED by `held_configuration` and refused only
        once workers and resources were being composed.
        `held_configuration`'s own docstring says why that is wrong: the later
        refusal happens with an Authority open and a workspace group
        configured, and it describes a different failure than the one the
        operator actually made. The proof is that the configuration document
        itself is now refused.
        """
        from tools import stage_execution
        from tests.tools import test_stage_execution

        fixture = test_stage_execution.StageCase()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        for value in ("false", "true", 1, 0, "", None, "yes"):
            with self.subTest(configured=value):
                with self.assertRaises(stage_execution.ContractRefusal) as held:
                    fixture.held(integration_preparation=value)
                self.assertIn("cannot place", str(held.exception))
        # AND THE TWO IT CAN PLACE ARE ACCEPTED, so this is a vocabulary rather
        # than a refusal of the member.
        for value in (True, False):
            with self.subTest(configured=value):
                self.assertEqual(
                    fixture.held(integration_preparation=value)[
                        "integration_preparation"], value)

    def test_a_selected_deployment_with_no_integrator_refuses(self):
        """A SELECTED PATH THAT SILENTLY BECAME THE ORDINARY ONE would run the
        unmanaged branch under a managed configuration. It refuses -- and the
        ordinary operations already composed are CLOSED on the way out."""
        with self.assertRaises(ContractRefusal) as caught:
            self.composed(self.given(integration_preparation=True))
        self.assertIn("supplies no integrator", str(caught.exception))

    def test_a_refusal_while_constructing_releases_what_it_built(self):
        """`operations_from`'s rule applies to the WHOLE composition. The first
        form wrapped and returned outside the guard, so a port-construction
        refusal left every already-composed ordinary operations object with
        nobody holding a reference to close it."""
        from tools import integration_worker, stage_execution

        # THE LIST IS HELD OUTSIDE THE CALL, because the refusal never
        # returns -- and a case that only asserted "it raised" would pass
        # whether or not anything was released. Measured: it did.
        closed = []
        # `integration_worker` is imported INSIDE the function, so the patch
        # goes on that module rather than on a name `stage_execution` does not
        # hold at rest.
        with mock.patch.object(integration_worker, "authority_port",
                               side_effect=ContractRefusal(
                                   "refused", "capability", "no port here")):
            with self.assertRaises(ContractRefusal):
                self.composed(self.given(integration_preparation=True),
                              integrator=mock.Mock(), deployment=mock.Mock(),
                              closed=closed)
        # EVERY ORDINARY OPERATIONS OBJECT ALREADY COMPOSED WAS CLOSED.
        self.assertEqual(closed, [0])

    def test_the_apply_digest_measures_the_configured_workload_bytes(self):
        """THE OWNERSHIP ANSWER, measured rather than substituted.

        The digest names STABLE TASK MATERIAL -- what the apply is asked to
        execute -- and that material is this deployment's own configured
        integration workload document, held as exact immutable bytes by
        `single_worker._task_bytes` during static configuration. It is not the
        producer's task (that is the material being INTEGRATED), not the
        required-test digest, not a constant and not a future collected digest.
        """
        from baton_v12.contracts import digest_of_bytes

        held = self.resolver()
        self.assertEqual(held.apply_task_digest(),
                         digest_of_bytes(b'{"apply": "instructions"}'))
        # AND CHANGED MATERIAL IS A CHANGED IDENTITY, which is the whole
        # reason it is measured: a later reconstruction must reach the same
        # digest from the same bytes and a different one from different bytes.
        other = self.resolver()
        other._worker = dict(other._worker,
                             task_bytes=b'{"apply": "other instructions"}')
        self.assertNotEqual(other.apply_task_digest(),
                            held.apply_task_digest())

    def test_a_deployment_with_no_configured_workload_refuses(self):
        """Absence refuses rather than defaulting. A phase label, a constant or
        the required-test digest is not the material an apply must obey."""
        held = self.resolver()
        held._worker = dict(held._worker, task_bytes=None)
        with self.assertRaises(ContractRefusal) as caught:
            held.apply_task_digest()
        self.assertIn("no configured task bytes", str(caught.exception))

    def test_the_required_test_selection_is_the_integrators(self):
        """`Integration` owns that derivation and the deployment does not, so
        it is INJECTED rather than reached for. The old form raised
        AttributeError at the first real call."""
        asked = []
        held = self.resolver(required=lambda job_id: asked.append(job_id)
                             or {"task_digest": "sha256:" + "a" * 64})
        answer = held.required({}, "job-a")
        self.assertEqual(asked, ["job-a"])
        self.assertEqual(answer["task_digest"], "sha256:" + "a" * 64)
        self.assertTrue(hasattr(self.stage_execution.Integration,
                                "required_tests"))
        self.assertFalse(hasattr(self.stage_execution.StageDeployment,
                                 "required_tests"))

    def test_the_job_limits_reader_gets_every_operand_it_requires(self):
        """Four keyword-only operands, from the stage and the Job. The old
        form called it positionally and raised TypeError."""
        from baton_v12.job_manager import execution_limits

        seen = {}

        class Jobs:
            pass

        def reader(job_store):
            def held(*, job_id, attempt_id, runtime_input_digest,
                     runtime_policy_digest):
                seen.update({"job_id": job_id, "attempt_id": attempt_id,
                             "input": runtime_input_digest,
                             "policy": runtime_policy_digest})
                return {"execution_limits": execution_limits.resolved({}, 1)}
            return held

        held = self.resolver(jobs=Jobs())
        with mock.patch.object(self.stage_execution.single_worker,
                               "job_execution_reader", reader):
            answer = held.limits({"attempt_id": "attempt-1"},
                                 {"input_digest": "sha256:" + "i" * 64,
                                  "policy_digest": "sha256:" + "y" * 64},
                                 "job-a")
        self.assertEqual(seen, {"job_id": "job-a", "attempt_id": "attempt-1",
                                "input": "sha256:" + "i" * 64,
                                "policy": "sha256:" + "y" * 64})
        self.assertEqual(answer, execution_limits.resolved({}, 1))

    def test_a_resumed_sweep_reads_no_owner_but_its_own_intent(self):
        """"Resolves nothing" was FALSE of my first form -- line, checkpoint
        and required tests all ran before the intent branch. The deployment
        here would raise on any of those, so reaching one fails this case."""
        held = self.resolver(jobs=None, required=self.refuse)
        held._deployment.integration_root = tempfile.mkdtemp(
            prefix="w161230-resumed-")
        self.addCleanup(shutil.rmtree, held._deployment.integration_root,
                        ignore_errors=True)
        intent = {"orchestration_id": "integration:attempt-1",
                  "execution_work_id": "0123abcd-W2",
                  "execution_route": "integration-preparation",
                  "plan": [{"phase": "prepare",
                            "execution_attempt_id": "a-1",
                            "execution_offer_id": "o-1",
                            "participant": "baton.impl-a",
                            "task_digest": "sha256:" + "a" * 64,
                            "profile_digest": "sha256:" + "p" * 64},
                           {"phase": "apply",
                            "execution_attempt_id": "a-2",
                            "execution_offer_id": "o-2",
                            "participant": "baton.impl-a",
                            "task_digest": "sha256:" + "b" * 64,
                            "profile_digest": "sha256:" + "p" * 64}]}
        answer = held({"attempt_id": "attempt-1"}, None, intent)
        self.assertEqual(answer["execution_work_id"], "0123abcd-W2")
        self.assertEqual(answer["execution_attempt_id"], "a-1")
        self.assertEqual(answer["apply_task_digest"], "sha256:" + "b" * 64)
        # AND THE REQUEST IS LEFT FOR RECOVERY, not composed here.
        self.assertIsNone(answer["request"])
        self.assertIsNone(answer["task_digest"])

    @staticmethod
    def refuse(job_id):
        raise AssertionError("a resumed sweep asked an owner: " + repr(job_id))


class TheOperandsAreResolvedFromOwnerAnswers(unittest.TestCase):
    """W161230 A.4: what a managed preparation is ASKED for, and whose answer
    each operand is.

    THE REQUEST IS NOT A DOCUMENT THIS COMPOSITION AUTHORS. Every member is
    somebody else's committed answer -- the development line's accepted
    integration checkpoint for the base and candidate, the producer's published
    proposal, the Authority's canonical target pinned at intent time, the Job's
    own resolved limits, and the measurement `compose_preparation_input` took
    over the bundle it wrote. These cases drive the resolver with real owner
    SHAPES and a real published bundle rather than with a hand-written request.
    """

    # THE TEST SCOPE IS A SEPARATE OWNER'S ANSWER, not a checkpoint field. In
    # the deployment it is the required-test selection's own task digest; here
    # it stands for that answer and is passed as its own operand, which is the
    # point: a checkpoint cannot supply it and nothing invents one.
    TEST_SCOPE = "sha256:" + "2" * 64

    def setUp(self):
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
        from tools import integration_worker

        self.worker = integration_worker
        self.line = RealLine(tempfile.mkdtemp(prefix="w161230-operands-"))
        self.addCleanup(shutil.rmtree, self.line.place, ignore_errors=True)
        self.line.write("feature.py", "VALUE = 1\n")
        self.base = self.line.commit("base")
        self.line.write("fix.py", "VALUE = 2\n")
        self.candidate = self.line.commit("candidate adds the fix")
        self.line.run(["checkout", "--quiet", "-b", "target", self.base])
        self.line.write("moved.py", "TARGET = True\n")
        self.target = self.line.commit("the target moved independently")
        self.home = tempfile.mkdtemp(prefix="w161230-operands-input-")
        # W384870: the publications under here are 0555/0444 on purpose (see `_release`).
        self.addCleanup(disk_roots.remove_owned_root, self.home)
        self.published = 0

    # THE OWNER'S ACTUAL ANSWER SHAPE, and review claim169146 is why it is
    # written out here. My first fixture invented `path_set_digest` and
    # `test_scope_digest` as TOP-LEVEL members, which is a shape
    # `review_cycles.integration_checkpoint` never answers with -- so the
    # resolver read fields that do not exist and the fixture hid it. The real
    # answer is these five members with the path set NESTED in the evidence,
    # and there is no test scope on a checkpoint at all.
    CHECKPOINT_MEMBERS = ("line_id", "checkpoint_id", "verdict_id",
                          "checkpoint_digest", "evidence")

    def accepted(self, **changed):
        """The line's accepted checkpoint, in the shape its reader answers."""
        held = {"line_id": "line-1", "checkpoint_id": "checkpoint-1",
                "verdict_id": "verdict-1",
                "checkpoint_digest": "sha256:" + "3" * 64,
                "evidence": {"base": self.base, "head": self.candidate,
                             "tree": "t" * 40, "profile": "git",
                             "reference": "checkpoint/line-1/1",
                             "paths": ["fix.py"],
                             "path_set_digest": "sha256:" + "1" * 64}}
        held.update(changed)
        return held

    def publish(self, accepted, target):
        """A REAL bundle, measured by its own producer."""
        from baton_v12.job_manager import execution_limits

        self.published += 1
        request = {
            "schema": "baton.v12.managed-preparation-request/1",
            "orchestration_id": "orch-1",
            "canonical_target_id": "target:mainline",
            "job_id": "job-a", "line_id": "line-1",
            "source_proposal_id": "proposal-1",
            "source": {"base": accepted["evidence"]["base"],
                       "candidate": accepted["evidence"]["head"],
                       "target_revision": target},
            "authority": {
                "path_set_digest": accepted["evidence"]["path_set_digest"],
                "test_scope_digest": self.TEST_SCOPE},
            "harness_digest": "sha256:" + "h" * 64,
            "profile_digest": "sha256:" + "p" * 64,
            "execution_limits": execution_limits.resolved({}, 1),
            "commands": list(self.worker.CAUSAL_COMMANDS)}
        # THE ROOT IS REMEMBERED, not recomputed: the recovery reads back
        # exactly where this publication landed.
        self.last_root = os.path.join(self.home,
                                      f"published-{self.published}")
        return bundle.compose_preparation_input(
            self.last_root, request=request, runner=_runner,
            repository=self.line.place)

    def resolved(self, accepted=None, target=None, **changed):
        from baton_v12.job_manager import execution_limits

        accepted = self.accepted() if accepted is None else accepted
        target = self.target if target is None else target
        held = {"orchestration_id": "orch-1",
                "execution_work_id": "0123abcd-W2",
                "execution_route": "integration-preparation",
                "participant": "baton.impl-a", "accepted": accepted,
                "proposal_id": "proposal-1",
                "canonical_target_id": "target:mainline",
                "job_id": "job-a", "line_id": "line-1",
                "target_revision": target,
                "test_scope_digest": self.TEST_SCOPE,
                "harness_digest": "sha256:" + "h" * 64,
                "profile_digest": "sha256:" + "p" * 64,
                "policy_digest": "sha256:" + "q" * 64,
                "profile_name": "reference",
                "apply_task_digest": "sha256:" + "d" * 64,
                "limits": execution_limits.resolved({}, 1),
                "published": self.publish(accepted, target),
                # AND THE IDENTITY its runtime attempt is recorded under,
                # likewise an operand: the configured child worker's own.
                "identity": {"adapter_name": "reference",
                             "adapter_digest": "sha256:" + "a" * 64,
                             "profile_digest": "sha256:" + "p" * 64,
                             "input_digest": "sha256:" + "i" * 64,
                             "policy_digest": "sha256:" + "q" * 64,
                             "image_digest": "sha256:" + "m" * 64,
                             "toolchain_digest": "sha256:" + "t" * 64},
                # THE WORKER'S OWN ACCEPTANCE, an operand rather than a thing
                # this composition performs. These cases are about the
                # operands; `ChildAcceptance` has its own.
                "accept": lambda issued: None}
        held["published_root"] = self.last_root
        held.update(changed)
        return self.worker.preparation_operands(**held)

    def held_identity(self):
        """The configured child worker's recorded identity."""
        return {"adapter_name": "reference",
                "adapter_digest": "sha256:" + "a" * 64,
                "profile_digest": "sha256:" + "p" * 64,
                "input_digest": "sha256:" + "i" * 64,
                "policy_digest": "sha256:" + "q" * 64,
                "image_digest": "sha256:" + "m" * 64,
                "toolchain_digest": "sha256:" + "t" * 64}

    # -- whose answer each operand is --------------------------------------

    def test_the_resolver_consumes_the_real_readers_answer(self):
        """THE ACTUAL OWNER, not my idea of it.

        Review claim169146 [P1]: the resolver read `path_set_digest` and
        `test_scope_digest` off the top of the checkpoint and my fixture
        invented both, so nothing measured the mismatch. This drives
        `review_cycles.integration_checkpoint` itself: five members, the path
        set NESTED in the evidence, and no test scope anywhere on it. The
        resolver consumes that answer and reaches its own bundle rule -- as far
        as an inert published placeholder can go, named rather than dressed up
        as a full composition.
        """
        from baton_v12.job_manager import execution_limits
        from baton_v12.worker_manager import review_cycles
        from tests.tools import test_integration_bundle as owner_fixture

        world = owner_fixture.ProducerCase("run")
        world.setUp()
        self.addCleanup(world.doCleanups)
        accepted = review_cycles.integration_checkpoint(
            world.world.manager, world.world.line_id)
        self.assertEqual(sorted(accepted), sorted(self.CHECKPOINT_MEMBERS))
        self.assertIn("path_set_digest", accepted["evidence"])
        self.assertNotIn("test_scope_digest", accepted)
        self.assertNotIn("test_scope_digest", accepted["evidence"])
        with self.assertRaises(ContractRefusal) as caught:
            self.worker.preparation_operands(
                orchestration_id="orch-real", execution_work_id="0123abcd-W2",
                execution_route="integration-preparation",
                participant="baton.impl-a", accepted=accepted,
                proposal_id=world.world.proposal_id,
                canonical_target_id=world.world.target, job_id="job-a",
                line_id=world.world.line_id,
                target_revision=accepted["evidence"]["base"],
                test_scope_digest=self.TEST_SCOPE,
                harness_digest="sha256:" + "h" * 64,
                profile_digest="sha256:" + "p" * 64,
                policy_digest="sha256:" + "q" * 64, profile_name="reference",
                apply_task_digest="sha256:" + "d" * 64,
                limits=execution_limits.resolved({}, 1),
                published={"input_digest": "sha256:" + "e" * 64,
                           "request": {}},
                published_root=self.home,
                accept=lambda issued: None,
                identity=self.held_identity())
        # IT GOT PAST THE OWNER READS and stopped at the bundle rule.
        self.assertIn("one document", str(caught.exception))

    def test_a_checkpoint_without_evidence_paths_refuses(self):
        """A preparation runs the paths an accepted verdict authorized. A
        checkpoint answer carrying no evidence path set names none."""
        from baton_v12.job_manager import execution_limits

        stripped = dict(self.accepted(),
                        evidence={"base": self.base, "head": self.candidate})
        with self.assertRaises(ContractRefusal) as caught:
            self.worker.preparation_operands(
                orchestration_id="orch-1", execution_work_id="0123abcd-W2",
                execution_route="integration-preparation",
                participant="baton.impl-a", accepted=stripped,
                proposal_id="proposal-1",
                canonical_target_id="target:mainline", job_id="job-a",
                line_id="line-1", target_revision=self.target,
                test_scope_digest=self.TEST_SCOPE,
                harness_digest="sha256:" + "h" * 64,
                profile_digest="sha256:" + "p" * 64,
                policy_digest="sha256:" + "q" * 64, profile_name="reference",
                apply_task_digest="sha256:" + "d" * 64,
                limits=execution_limits.resolved({}, 1),
                published=self.publish(self.accepted(), self.target),
                published_root=self.last_root,
                accept=lambda issued: None,
                identity=self.held_identity())
        self.assertIn("no evidence path set", str(caught.exception))

    def test_the_published_request_is_recoverable(self):
        """THE BUNDLE IS THE DURABLE RECORD OF WHAT WAS ASKED.

        Review claim169283: the committed intent persists the child Work and
        the request's DIGEST, not the document and not the target it pinned.
        So a resumed sweep that RECOMPOSED from a newer canonical target would
        be refused by that digest forever and never resume -- the refusal
        correct, the orchestration stuck behind it. What it must do is recover
        the request it already published, which is this read.
        """
        published = self.publish(self.accepted(), self.target)
        recovered = bundle.published_preparation_request(
            os.path.join(self.home, "published-" + str(self.published)))
        self.assertEqual(recovered, published["request"])
        # AND IT COMES BACK THROUGH THE REQUEST'S OWN COMPOSER, so what is
        # recovered has passed the same rules it passed going in.
        from baton_v12.integration import managed_execution

        self.assertEqual(managed_execution.adopt_preparation_request(recovered),
                         recovered)

    def test_an_absent_publication_is_an_answer_rather_than_an_empty_request(
            self):
        """A published input that is not there is not an empty request: it
        means there is nothing to recover, which a caller holding a committed
        intent must treat as a missing durable record."""
        empty = os.path.join(self.home, "never-published")
        os.makedirs(empty, exist_ok=True)
        self.assertIsNone(bundle.published_preparation_request(empty))

    def test_a_tampered_published_request_does_not_survive_its_composer(self):
        """Recovery is not a trusting read. The document is adopted through
        the composer, so bytes that do not rebuild into the request they claim
        to be are refused rather than returned."""
        self.publish(self.accepted(), self.target)
        place = os.path.join(self.home, "published-" + str(self.published))
        document = os.path.join(place, bundle.PREPARATION_REQUEST_DOCUMENT)
        os.chmod(place, 0o700)
        os.chmod(document, 0o600)
        with open(document, encoding="utf-8") as reading:
            held = json.loads(reading.read())
        # A MEMBER THE CLOSED DOCUMENT DOES NOT HAVE. The composer owns an
        # exact member set, so an addition is refused rather than ignored --
        # which is the difference between adopting a document and reading one.
        held["smuggled"] = "not a request member"
        with open(document, "w", encoding="utf-8") as writing:
            writing.write(json.dumps(held, sort_keys=True))
        with self.assertRaises(ContractRefusal):
            bundle.published_preparation_request(place)

    def preparing(self, store=None):
        """A ManagedPreparation with no owners but the recovery path."""
        return self.worker.ManagedPreparation(
            jobs=None, control=None, authority=None, port=None,
            mint_bearer=lambda: "bearer-1",
            orchestration=lambda _stage, _job: "orch-1",
            operands=lambda _stage, _job, _intent: {})

    def test_a_resumed_sweep_RECOVERS_rather_than_being_refused(self):
        """THE WHOLE POINT OF RECOVERING, and what my earlier guard got wrong.

        Review claim169347: comparing a RECOMPOSED request against the intent's
        digest refuses a moved target forever and never resumes. So a sweep
        that resolved a fresh target -- which is what a later sweep naturally
        does -- must have its request REPLACED by the one this orchestration
        already published, not be turned away for having resolved it.
        """
        held = self.resolved()
        place = held["published_root"]
        moved = dict(held["request"])
        moved["source"] = dict(moved["source"], target_revision=self.base)
        intent = {"request_digest": held["task_digest"],
                  "execution_work_id": held["execution_work_id"]}
        recovered = self.preparing()._recovered(
            intent, dict(held, request=moved,
                         task_digest="sha256:" + "0" * 64))
        # THE PUBLISHED REQUEST WINS, and the derived task digest follows it.
        self.assertEqual(recovered["request"], held["request"])
        self.assertEqual(recovered["task_digest"], held["task_digest"])
        self.assertEqual(recovered["input_digest"], held["input_digest"])
        self.assertEqual(
            bundle.published_preparation_request(place), held["request"])

    def test_a_resumed_sweep_naming_another_child_work_still_refuses(self):
        """A DISTINCT INVARIANT FROM RECOVERY, and review claim169416 caught me
        collapsing the two.

        Recovering a moved target and refusing a changed child Work are not the
        same rule: the first says the REQUEST is whatever this orchestration
        published, the second says the CHILD is whatever its intent created.
        When I replaced the old refusal cases, the recovery case I put in their
        place exercised `_recovered` alone and never reached `_preserved`'s
        child comparison at all. This drives the whole of `_preserved` with a
        VALID published input, so recovery succeeds and the child identity is
        what refuses.
        """
        held = self.resolved()
        intent = {"request_digest": held["task_digest"],
                  "execution_work_id": held["execution_work_id"]}
        with self.assertRaises(ContractRefusal) as caught:
            self.preparing()._preserved(
                intent, dict(held, execution_work_id="0123abcd-W9"))
        self.assertIn("already decided child Work", str(caught.exception))

    def test_an_agreeing_resumed_sweep_passes_through(self):
        """RESUME AGREEMENT, which is the case that has to keep working.

        Review claim169416: my capacity-side "unchanged sweep" case passed
        `None` for the intent even though it had created one, so it proved
        absence passthrough rather than agreement. This one holds a real
        intent, a real published input and operands that match both -- the
        ordinary resumed sweep -- and asserts it is carried rather than
        refused. A guard that only ever refuses would pass every refusal test
        and break every resume.
        """
        held = self.resolved()
        intent = {"request_digest": held["task_digest"],
                  "execution_work_id": held["execution_work_id"]}
        carried = self.preparing()._preserved(intent, dict(held))
        self.assertEqual(carried["request"], held["request"])
        self.assertEqual(carried["task_digest"], held["task_digest"])
        self.assertEqual(carried["execution_work_id"],
                         held["execution_work_id"])

    def test_a_published_input_disagreeing_with_the_intent_refuses(self):
        """The durable record and the decision must name ONE request. A
        publication composed for another snapshot is not this orchestration's
        recovered request however well-formed it is."""
        held = self.resolved()
        intent = {"request_digest": "sha256:" + "9" * 64,
                  "execution_work_id": held["execution_work_id"]}
        with self.assertRaises(ContractRefusal) as caught:
            self.preparing()._recovered(intent, dict(held))
        self.assertIn("must name one request", str(caught.exception))

    def test_a_committed_intent_with_no_publication_refuses(self):
        """An intent whose publication is gone is a missing durable record,
        not permission to decide the request again."""
        held = self.resolved()
        intent = {"request_digest": held["task_digest"],
                  "execution_work_id": held["execution_work_id"]}
        # THE PUBLICATION IS IMMUTABLE ON PURPOSE -- read-only directories --
        # so removing it for this case means restoring write first. That is a
        # statement about the bundle rather than about this case: a
        # publication is not meant to be taken back.
        place = held["published_root"]
        for root, directories, names in os.walk(place):
            os.chmod(root, 0o700)
            for one in names:
                os.chmod(os.path.join(root, one), 0o600)
        shutil.rmtree(place)
        # A PUBLICATION THAT IS GONE refuses at the bundle owner's own
        # reachability boundary, which is a different fact from a publication
        # that is there and holds no request -- and the two are kept apart.
        with self.assertRaises(ContractRefusal) as caught:
            self.preparing()._recovered(intent, dict(held))
        self.assertIn("not reachable", str(caught.exception))
        # AND A PUBLICATION PRESENT BUT EMPTY is the missing durable record
        # this composition refuses in its own words.
        os.makedirs(place, exist_ok=True)
        with self.assertRaises(ContractRefusal) as empty:
            self.preparing()._recovered(intent, dict(held))
        self.assertIn("no published preparation input", str(empty.exception))

    def test_the_source_is_the_accepted_checkpoints_own_evidence(self):
        """The base and the candidate are the checkpoint's, not this
        composition's. A preparation that chose its own revisions would be
        preparing something nobody accepted."""
        held = self.resolved()
        self.assertEqual(held["request"]["source"],
                         {"base": self.base, "candidate": self.candidate,
                          "target_revision": self.target})
        # TWO OWNERS: the path set is the checkpoint's, nested where that
        # reader keeps it, and the test scope is the selected configuration's.
        self.assertEqual(held["request"]["authority"],
                         {"path_set_digest":
                              self.accepted()["evidence"]["path_set_digest"],
                          "test_scope_digest": self.TEST_SCOPE})

    def test_the_input_digest_is_the_producers_measurement(self):
        """`compose_preparation_input` measures the bundle it wrote; a caller
        that supplied one would be asserting a measurement it did not take."""
        published = self.publish(self.accepted(), self.target)
        held = self.resolved(published=published)
        self.assertEqual(held["input_digest"], published["input_digest"])
        self.assertEqual(held["request"]["input_digest"],
                         published["input_digest"])

    def test_a_published_bundle_for_another_request_refuses(self):
        """THE BUNDLE A WORKER READS AND THE REQUEST ITS INTENT COMMITS ARE ONE
        DOCUMENT. A published input composed for a different snapshot would
        hand the worker one request while the intent recorded another."""
        other = self.publish(self.accepted(), self.base)
        with self.assertRaises(ContractRefusal) as caught:
            self.resolved(published=other)
        self.assertIn("one document", str(caught.exception))

    # -- and the identities a restart has to reach again -------------------

    def test_the_child_identities_are_derived_and_not_minted(self):
        """A restart must reach the SAME three. Identities minted on a second
        sweep would name a different child each time, which is exactly the
        protection `record_preparation_intent`'s derived operation id exists to
        provide."""
        first = self.resolved()
        again = self.resolved()
        for name in ("execution_attempt_id", "execution_offer_id"):
            self.assertEqual(first[name], again[name])
        self.assertEqual(self.worker.preparation_identities("orch-1"),
                         {"execution_attempt_id": first[
                             "execution_attempt_id"],
                          "execution_offer_id": first["execution_offer_id"]})

    def test_the_task_digest_is_the_requests_own_name(self):
        """A membership's task digest is what a later adoption compares the
        task against, so deriving it from the request means the plan and the
        request cannot disagree about what was asked for."""
        from baton_v12.integration import managed_execution

        held = self.resolved()
        self.assertEqual(held["task_digest"],
                         managed_execution.request_digest(held["request"]))
        # AND THE APPLY'S IS A DIFFERENT ACT'S, not this one's.
        self.assertNotEqual(held["apply_task_digest"], held["task_digest"])

    def test_a_moved_target_is_a_different_preparation(self):
        """The target revision is PINNED at intent time. A preparation is about
        an immutable snapshot, so a target that moved is a different request
        with a different name rather than the same run retargeted."""
        first = self.resolved()
        moved = self.resolved(target=self.base)
        self.assertNotEqual(moved["task_digest"], first["task_digest"])
        self.assertEqual(moved["request"]["source"]["target_revision"],
                         self.base)


class ASelectedDeploymentComposesTheManagedPath(unittest.TestCase):
    """W161230 checkpoint A: a REAL deployment that selects managed
    preparation, composed through the ordinary public entry point.

    Every earlier case in this module drove the resolver or the wrapper
    directly. This one composes `operations_from` over real Job and control
    stores with `integration_preparation` SELECTED, so what is exercised is the
    composition an operator would actually get -- and whatever it stops at is
    the real next blocker rather than an inference from a helper.
    """

    def setUp(self):
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
        from tests.tools import test_stage_execution

        self.case = test_stage_execution.ServingCase("run")
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.addCleanup(self.case.tearDown)

    def composed(self, **members):
        return self.case.serving(integration_preparation=True, **members)

    def test_a_selected_deployment_composes_and_engages_the_wrapper(self):
        """THE SELECTED PATH, COMPOSED FOR REAL.

        `operations_from` opens the Authority, certifies profiles, configures
        the workspace group and composes every worker; the integration role's
        operations come back WRAPPED, with a managed preparation attached
        rather than `None`. That is the first fact about this path that does
        not depend on me driving a helper.
        """
        from tools import integration_worker

        _job, _control, composed = self.composed()
        held = composed.deployment._integration_operations
        self.assertIsInstance(held, integration_worker.PreparationAdmission)
        self.assertIsNotNone(held._preparation)
        self.assertIsInstance(held._preparation,
                              integration_worker.ManagedPreparation)

    def test_an_unselected_deployment_composes_the_ordinary_path(self):
        """The same composition without the selection carries no preparation,
        which is what makes the selection a choice rather than a migration."""
        from tools import integration_worker

        _job, _control, composed = self.case.serving()
        held = composed.deployment._integration_operations
        self.assertIsInstance(held, integration_worker.PreparationAdmission)
        self.assertIsNone(held._preparation)

    def test_the_resolver_holds_this_deployments_own_apply_material(self):
        """The apply digest measures the INTEGRATION worker's configured
        workload bytes -- a real configured document from this composition
        rather than the fixture bytes the unit cases supply."""
        from baton_v12.contracts import digest_of_bytes

        _job, _control, composed = self.composed()
        preparation = composed.deployment._integration_operations._preparation
        resolver = preparation._operands
        held = resolver._worker["task_bytes"]
        self.assertIsInstance(held, bytes)
        self.assertTrue(held)
        self.assertEqual(resolver.apply_task_digest(), digest_of_bytes(held))


def installed_status(case, held, job_id="job-a"):
    """06A r6: one Job as INSTALLED status reads it -- `job status`, `status --json` and the
    TUI. 07F r4 (join): through THE status read, `tools.job_status.read`, over read-only opens of
    the stores with the installed observation (`stage_execution.observation_from`), never the
    serving composition: Job-scoped as `job status J` reads it and whole as `status --json` does,
    and both say the same word and reason. The Job-scoped Run is returned."""
    import json as _json
    import os as _os
    from unittest import mock as _mock
    from tests.job_manager import fixtures
    from tools import job_status, stage_execution
    document = case.installed_document
    place = _os.path.join(case.root, "installed-status.json")
    with open(place, "w") as handle:
        handle.write(_json.dumps(document))
    settings = {"BATON_V12_JOB_STORE": held.job.database, "BATON_V12_CONTROL_STORE": held.control.database,
                "BATON_V12_AUTHORITY_UUID": document["authority_uuid"], "BATON_V12_STAGE_EXECUTION_CONFIG": place}
    with _mock.patch.object(stage_execution, "_checkout", return_value=case.checkout):
        scoped = job_status.read(settings, clock=lambda: fixtures.NOW, job_ids=[job_id])
        whole = job_status.read(settings, clock=lambda: fixtures.NOW)
    said = job_status.run_words(scoped, [job_id])
    assert said == job_status.run_words(whole, [job_id]), (said, job_status.run_words(whole, [job_id]))
    return next(one for one in scoped["jobs"] if one["job_id"] == job_id)


class OneManagedPreparationCompletes(unittest.TestCase):
    delivered_children = ()
    def test_ordinary_sweeps_retain_and_adopt_one_real_preparation(self):
        self.complete()

    def test_publication_before_intent_recovers_the_same_request(self):
        # Group1's accepted case, unchanged. `test_window_2_...` asserts the
        # same cut's committed prefix under the selected ordering; this one
        # keeps group1's own accepted meaning.
        self.complete("decide")

    def test_accepted_offer_recovers_without_a_second_bearer(self):
        self.complete("submit_claim")

    def test_committed_claim_recovers_before_attempt_recording(self):
        self.complete("record_attempt")

    def test_admitted_capacity_recovers_before_runtime_start(self):
        self.complete("start")

    def test_unexpected_pre_intent_fault_recovers_the_held_allocation(self):
        self.complete("unexpected-decide")

    # -- 05U round 3 (rule U1): the child is its own physical attempt ---------
    #
    # A managed preparation child runs on the integration worker INSIDE the
    # parent stage's reservation, and it is still a fresh physical attempt
    # (ID-4): a paused account admits none. Both cases run the whole ordinary
    # preparation above (real stores, version control, worker child) and add
    # only a pause. SIMULATED, and nothing else: the registry resolution of
    # the fixture workers' credentials (`account_identities.of_deployment`;
    # a fixture credential provider has no registry) and the installed
    # instance a printed command names (`worker_lock.selector_of`).

    def paused(self, script):
        import baton_v12.job_manager as product
        from baton_v12.authority.catalog import _Owner
        from baton_v12.job_manager import account_pause, worker_lock
        from tools import account_identities, stage_execution

        seen = {"sweeps": [], "selector": "/installed/instance.json", "pause": account_pause}
        real_sweep, real_configure = product.sweep, stage_execution.PreparationRuntime.configure

        def configure(runtime, held):
            if "child" not in seen:
                jobs = runtime.deployment.jobs
                seen.update(child=held["execution_attempt_id"], orchestration=held["orchestration_id"], jobs=jobs,
                            owner=_Owner(jobs.authority_uuid, "fixture.owner", "principal:owner", 0, ("/installed",)))
                script("before-child", seen)
            return real_configure(runtime, held)

        def sweep(store, operations, **given):
            answer = real_sweep(store, operations, **given)
            if "child" in seen:
                script("swept", dict(seen, store=store, operations=operations))
            return answer

        resolved = lambda deployment, **given: dict(accounts=["claude-team"], unresolved=[])
        # int-r47 merge (05U x 05J): the fixture selector above names no real instance and serves the printed
        # pause commands only. 05J's temp-space setting also derives the destination from `selector_of`; it keeps
        # this store's own answer (not inside an installed instance: the default size and no command).
        from baton_v12.job_manager import temp_space_ledger
        installed = temp_space_ledger.installed_setting

        def setting(store):
            with mock.patch.object(worker_lock, "selector_of", lambda store: None):
                return installed(store)
        with mock.patch.object(account_identities, "of_deployment", resolved), \
                mock.patch.object(worker_lock, "selector_of", lambda store: seen["selector"]), \
                mock.patch.object(temp_space_ledger, "installed_setting", setting), \
                mock.patch.object(stage_execution.PreparationRuntime, "configure", configure), \
                mock.patch.object(product, "sweep", sweep):
            self.complete()
        return seen

    def test_a_paused_account_admits_no_fresh_preparation_child_inside_its_parents_reservation(self):
        from baton_v12.job_manager import account_pause, status, worker_lock
        from baton_v12.job_manager.integration_capacity import integration_capacity_of, preparation_intent_of
        from baton_v12.job_manager.scheduler import allocation_of
        from tools import job_observation

        observed = []

        def script(moment, seen):
            if moment == "before-child":
                # The parent stage HOLDS its reservation; the pause arrives before its child is admitted.
                account_pause.pause(seen["jobs"], seen["owner"], operation_id="pause-team", account="claude-team", reason="weekly limit")
                return
            if len(observed) >= 3:
                return
            store = seen["store"]
            members = {one["phase"]: one for one in integration_capacity_of(store, seen["orchestration"])["members"]}
            doc = status(store, seen["operations"], observed_at=store._now())
            job = next(one for one in doc["jobs"] if any(type(stage.get("capacity_wait")) is dict for stage in one["stages"]))
            stage = next(one for one in job["stages"] if type(one.get("capacity_wait")) is dict)
            view = job_observation.job_view(doc, job)
            observed.append(dict(
                member=members["prepare"]["state"], intent=preparation_intent_of(store, seen["orchestration"]),
                admitted=account_pause.admission_of(store, seen["child"]), held=account_pause.held_attempts(store),
                parent=(allocation_of(store, stage["attempt_id"]) or {}).get("allocation_state"),
                stage=stage, headline=(view["headline"], view["headline_reason"]),
                facts=[fact for phase in view["phases"] for fact in phase["facts"]]))
            if len(observed) == 3:
                account_pause.resume(seen["jobs"], seen["owner"], operation_id="resume-team", account="claude-team")

        seen = self.paused(script)
        resume = worker_lock.line(seen["selector"], ["account", "resume", "claude-team"], "pause-team")
        self.assertEqual(len(observed), 3)
        for one in observed:
            # NOTHING OF THE CHILD EXISTS: no admission, no intent, its capacity member only planned; the parent
            # keeps the reservation it already had.
            self.assertEqual((one["member"], one["intent"], one["admitted"], one["parent"]), ("planned", None, None, "reserved"))
            held, = one["held"]
            self.assertEqual((held["attempt_id"], held["role"], held["stage_id"]),
                             (seen["child"], "integration preparation", one["stage"]["stage_id"]))
            # AND THE RUN SAYS SO: WAITING, the paused account, the exact resume.
            wait = one["stage"]["capacity_wait"]
            self.assertEqual((one["stage"]["kind"], wait["state"], wait["reason"], wait["fixes"]),
                             ("integration", "WAITING", "account claude-team is paused", [resume]))
            self.assertEqual(wait["attempt"], dict(attempt_id=seen["child"], role="integration preparation", worker_id=held["worker_id"]))
            self.assertEqual(one["headline"], ("WAITING", "account claude-team is paused"))
            said = next(at for at, fact in enumerate(one["facts"]) if fact.startswith(
                "WAITING: integration preparation on worker " + held["worker_id"] + ": account claude-team is paused (by "
                "fixture.owner at ") and fact.endswith(": weekly limit)"))
            self.assertEqual(one["facts"][said + 1], job_observation.COMMAND_FACT + resume)
        # Said once in the journal, however many sweeps asked; and (round 4, U4') the pass that admitted the
        # child journalled the wait's clearance before anything was delivered.
        self.assertEqual([one.get("cause") for one in account_pause._records(seen["jobs"], account_pause.WAIT_KIND)], [None, "cleared"])
        self.assertFalse(account_pause.undelivered(seen["jobs"], seen["child"]))
        # RESUMED: `complete` above proved the one ordinary preparation ran to its adoption. Its admission is
        # journalled for the child attempt, bound to the role and the actual integration worker.
        admitted = account_pause.admission_of(seen["jobs"], seen["child"])
        self.assertEqual((admitted["role"], admitted["worker_id"], admitted["accounts"]),
                         ("integration preparation", observed[0]["held"][0]["worker_id"], ["claude-team"]))
        self.assertEqual(account_pause.held_attempts(seen["jobs"]), [])

    def test_a_preparation_child_already_admitted_finishes_under_a_later_pause(self):
        from baton_v12.job_manager import account_pause

        def script(moment, seen):
            if moment == "swept" and not account_pause.state(seen["jobs"]) \
                    and account_pause.admission_of(seen["store"], seen["child"]) is not None:
                account_pause.pause(seen["jobs"], seen["owner"], operation_id="pause-team", account="claude-team")

        seen = self.paused(script)
        # `complete` proved one child Work, one runtime, one adoption; the pause never ended and never held it.
        self.assertEqual(sorted(account_pause.state(seen["jobs"])), ["claude-team"])
        # 05U round 8 (P1): a pool reservation's selection is journalled at its first validating delivery gate even
        # when it binds no pair (`bound: []`, never "no binding"), so the pooled attempts have documents too.
        decided = account_pause._records(seen["jobs"], account_pause.ADMISSION_KIND)
        self.assertEqual([one["attempt_id"] for one in decided if not one.get("pooled")], [seen["child"]])
        self.assertEqual({tuple(one["bound"]) for one in decided if one.get("pooled")}, {()})
        self.assertEqual((account_pause._records(seen["jobs"], account_pause.WAIT_KIND), account_pause.held_attempts(seen["jobs"])),
                         ([], []))

    # -- W170382 group2: the rest of the selected restart matrix -----------
    #
    # ONE CASE PER SELECTED CUT, each on the ordinary path group1 accepted and
    # each asserting the same finish: one child Work, one claim, one runtime,
    # one harness run, one attachment, the parent still queued, the root still
    # held and apply still planned. `complete` already proves all of that; what
    # each case adds is the position the interruption lands in.

    # -- the four selected registration/intent/create/offer windows ---------
    #
    # Owner decision M172097 selects early planned-capacity registration and
    # explicitly supersedes the original "creation before registration" cut,
    # which is unreachable in the accepted composition. These four are its
    # replacement, in the order REGISTRATION-ORDER-PROPOSAL-170867.md fixes.

    def test_window_1_before_registration_commits_nothing(self):
        """WINDOW 1. No capacity root, no preparation intent, no child Work."""
        self.complete("register")

    def test_window_2_after_registration_has_a_plan_and_no_intent(self):
        """WINDOW 2. One root and both members planned; no intent, no child
        Work, no child or parent offer and no runtime. Registration issues no
        offer, invents no assignment and grants no execution permission."""
        self.complete("decide")

    def test_window_3_after_intent_resumes_its_own_child_creation(self):
        """WINDOW 3. The immutable intent is committed and the Work it names
        does not exist. The intent carries the `work_operation_id` the
        Authority is then called with, so a sweep interrupted here RESUMES
        that creation; a second child Work is what this window excludes."""
        self.complete("create")

    def test_window_4_after_child_creation_resumes_before_its_offer(self):
        """WINDOW 4. Matching intent, creation and plan, with no issued,
        accepted or claimed child offer and no runtime."""
        self.complete("child_admit")

    def test_committed_claim_resumes_before_capacity_admission(self):
        """CLAIM BEFORE ADMISSION -- the window a runtime must never start
        in, which is why admission is committed before anything starts."""
        self.complete("admit")

    def test_an_unstarted_runtime_resumes_without_starting_a_second(self):
        """BEFORE THE ORDINARY START. Review claim170764 measured that this
        cut interrupts a not-started runtime with no runtime id and no
        exchange, so it is named for that rather than for the committed start
        intent it does not reach. The committed boundary is inside
        `attempts.request_runtime_start`, whose `store.transact` precedes
        `adapter.start`; injecting uncertainty THERE is still owed."""
        self.complete("launch")

    def test_the_worker_answer_resumes_before_output_is_frozen(self):
        """WORKER ANSWER BEFORE FREEZE, on `request_freeze` -- the committed
        boundary `_SingleWorker` reaches only with a terminal in hand."""
        self.complete("freeze")

    def test_frozen_output_resumes_before_its_intake(self):
        """FREEZE BEFORE INTAKE, on `request_intake`."""
        self.complete("intake")

    def test_accepted_intake_resumes_before_the_phase_is_attached(self):
        """ACCEPTED INTAKE BEFORE ATTACHMENT, on the selected owner."""
        self.complete("attach")

    def test_cleanup_resumes_before_the_membership_is_ended(self):
        """CLEANUP BEFORE MEMBERSHIP ENDING."""
        self.complete("end")

    def test_an_ended_membership_resumes_before_its_candidate_is_adopted(self):
        """ENDING BEFORE ADOPTION. The retained result is already the owner's;
        the adoption that consumes it is the last thing to resume."""
        self.complete("adopt")

    def ended_after_failed_start(self, held, preparation, processes,
                                 uncertainty, orchestration, target_before,
                                 target_revision, target_tree, case):
        """A KNOWN FAILED START IS ENDED, not held as an unknown.

        I CALLED THIS AN UNKNOWN START AND IT IS NOT ONE. Review claim172256
        measured the difference: `attempts.request_runtime_start` catches the
        engine exception, `_settled_and_recorded` identifies the exact runtime
        and atomically attaches it beside a durable `runtime.start-failed`
        record. So the manager already asked and already knows. My previous
        case asserted only the snapshot taken at the instant of the fault and
        the scheduler holds, and passed while a known live worker sat
        cleanup-pending forever -- terminated only by fixture teardown, which
        is not the product ending anything.

        WHAT IS PROVED HERE is the ordinary failed-start ending: the assignment
        fenced at the Authority first, then `authorize_failed_start_cleanup`
        authorized by this manager's own failure record, then the capacity
        membership ended. The runtime reaches `destroyed`, its result directory
        stays `retained`, and the failure record still names the same runtime
        so the identity is preserved rather than overwritten.

        Group3 now settles this known failure: root capacity releases, planned
        apply is cancelled and the unclaimed parent becomes exceptional.
        "Unknown start remains held" still applies where observation is
        genuinely inconclusive; that case is owed and is NOT this one.
        """
        from baton_v12.job_manager.integration_capacity import (
            integration_capacity_of)
        from baton_v12.job_manager.scheduler import allocation_of

        from baton_v12.worker_manager import (attempt_runtime_of,
                                              attempt_start_failure_of)

        # THE JOURNAL EXISTED AT THAT INSTANT, which is what makes the outcome
        # answerable rather than lost, and nothing had reported it started yet.
        self.assertEqual(len(uncertainty), 1)
        self.assertIsNotNone(uncertainty[0], "no runtime row to answer for")
        self.assertIsNone(uncertainty[0]["runtime_id"])
        # ONE RUNTIME, and no second one from any later sweep.
        self.assertEqual(len(processes), 1)
        self.assertFalse(preparation.adopted)
        capacity = integration_capacity_of(held.job, orchestration)
        attempt = next(one["execution_attempt_id"]
                       for one in capacity["members"]
                       if one["phase"] == "prepare")
        # THE ENDING ACTUALLY HAPPENED, read from the owners rather than from
        # the fact that nothing raised.
        failure = attempt_start_failure_of(held.control, attempt)
        self.assertIsNotNone(failure, "no start-failure record to end against")
        runtime = attempt_runtime_of(held.control, attempt)
        self.assertEqual(runtime["execution_runtime"], "destroyed")
        self.assertEqual(runtime["cleanup"], "retained")
        # AND THE FAILURE STILL NAMES THE SAME RUNTIME: an ending may not
        # overwrite the identity it was authorized by.
        self.assertEqual(failure["runtime_id"], runtime["runtime_id"])
        self.assertIsNotNone(runtime["runtime_id"])
        # THE WORKER IS GONE, proved against the process rather than a record.
        self.assertIsNotNone(processes[0].poll(),
                             "the destroyed runtime's worker is still alive")
        # AND SO ARE ITS DELIVERIES. Review claim172346 measured that an
        # observing adapter settles cleanup through the not-delivered branches
        # of `_torn_down` and `_launch_ended`, ending the member while both
        # roots stayed on disk. `cleanup=retained` is result custody and
        # authorizes retaining neither of these, so the roots are read
        # directly -- before this case's fixture removes its own tree, which
        # is test resource ownership and proves nothing about the product.
        worker = preparation._runtime.operations[attempt]._worker
        credentials = pathlib.Path(
            worker.credential_home.volatile_root(attempt))
        launched = pathlib.Path(worker.given["launch_home"], attempt)
        self.assertFalse(credentials.exists(),
                         "the ended failed start retained its credential "
                         "delivery root")
        self.assertFalse(launched.exists(),
                         "the ended failed start retained its launch "
                         "delivery root")
        allocation = allocation_of(held.job,
                                   capacity["root"]["root_assignment_id"])
        # Group3 settles the known failure after the actual cleanup.
        self.assertEqual(allocation["allocation_state"], "released")
        self.assertEqual(capacity["root"]["lifecycle"], "ended")
        members = {one["phase"]: one for one in capacity["members"]}
        self.assertEqual(members["prepare"]["state"], "ended")
        self.assertEqual(members["apply"]["state"], "cancelled")
        self.assertIsNone(attempt_runtime_of(held.control, capacity["root"]["root_assignment_id"]))
        self.assertIsNone(held.composed.deployment.authority.assignment_of(case.work))
        # The target remains unchanged and the parent cannot satisfy a gate.
        self.assertEqual(case.states(held.job, held.composed)["integration"],
                         "exceptional")
        from baton_v12.job_manager.projection import gates_of, stage_states
        gate = gates_of({"stage_id": "dependent/implementation", "depends_on": json.dumps([{"job_id": "job-a", "kind": "integration"}])}, stage_states(held.job, held.composed))[0]
        self.assertFalse(gate["open"])
        self.assertEqual(pathlib.Path(case.source, "harness.py").read_bytes(),
                         target_before)
        self.assertEqual(held.composed.deployment.authority.canonical_target(),
                         target_revision)
        self.assertEqual(case.vcs("status", "--porcelain"), target_tree)
        print(json.dumps({"proof": "known-failed-start-is-ended",
                          "fixture_processes": len(processes),
                          "runtime": runtime["execution_runtime"],
                          "cleanup": runtime["cleanup"],
                          "credential_root": credentials.exists(),
                          "launch_root": launched.exists(),
                          "prepare": members["prepare"]["state"],
                          "adopted": bool(preparation.adopted),
                          "allocation": allocation["allocation_state"],
                          "root": capacity["root"]["lifecycle"],
                          "apply": members["apply"]["state"],
                          "parent": "exceptional-unclaimed"}, sort_keys=True))

    def test_05r_a_preparation_over_its_temp_space_is_stopped_settled_and_releases_its_parent(self):
        self.complete(over="over")

    def test_05r_a_preparation_whose_temp_space_cannot_be_measured_is_settled_the_same_way(self):
        self.complete(over="unmeasurable")

    def test_05r_a_preparation_ending_cut_at_any_step_resumes_after_a_restart(self):
        for step in ("retired", "unassigned", "ended", "settled"):
            with self.subTest(cut=step):
                OneManagedPreparationCompletes("run").cut_ending(self, step)

    def test_05r_status_advertises_no_owner_ending_while_the_automatic_settlement_is_interrupted(self):
        """Round 3 (G3; review r2 concern, `projection` and
        `integration_capacity.settle_failed_integration`): the failed
        attempt is the PREPARATION child, which the manager settles itself.
        The settlement is cut after its failed account was recorded and its
        ending begun, before the parent's allocation is released -- the
        window in which status advertised `attempt end-integration` for the
        PARENT attempt, a command that does not end it. Status now says
        that no command is needed; the next sweep finishes the settlement."""
        self.complete(over="interrupted")

    def refused_delivery(self, stack, held, tick, reopen, arrange):
        """05R round 7 (F6; review r5): THE PARENT'S ADMISSION SAYS THE CHILD'S
        RECORDED REMEDY EVERY TIME IT IS ASKED. The preparation child's
        temp-space delivery is refused with a structured exit (`arrange`);
        the first parent admission reports that refusal, and every later one
        -- the next sweep, and a restarted manager's -- meets the child's
        recorded ending instead. Each reports the SAME `detail.exits`, read
        from the record (`failure.exits`), through the manager's own
        `_delegate`. Answers (the exits, every admission's detail)."""
        from baton_v12.worker_manager import attempt_preparation_failure_of
        arrange(stack)
        said = []

        def swept():
            report = tick()
            said.extend(one["detail"] for one in report["acts"] if one["act"] == "admit" and one["stage_id"] == "job-a/integration"
                        and type(one.get("detail")) is dict)

        for _ in range(4):
            swept()
        self.assertGreaterEqual(len(said), 2, said)
        before = len(said)
        reopen()
        for _ in range(3):
            swept()
        self.assertGreater(len(said), before, "the restarted manager asked the admission again")
        # The child is the one that started; one whose start was refused is named by the denial over it, or by its delivery.
        [child] = {answered["execution_attempt_id"] for answered in self.preparing} or set(
            re.findall(r'attempt "(prepare-[0-9a-f]{64})"', " ".join(one.get("message", "") for one in said))) or set(self.delivered_children)
        from baton_v12.worker_manager import attempt_start_failure_of
        self.recorded_start = attempt_start_failure_of(held.control, child)
        recorded = self.recorded_start if self.recorded_start is not None else attempt_preparation_failure_of(held.control, child)
        self.assertIsNotNone(recorded)
        exits = recorded["failure"].get("exits")
        self.assertTrue(exits, recorded)
        self.assertEqual([one.get("exits") for one in said], [exits] * len(said), [one.get("message") for one in said])
        return exits, said

    def planted_child_scratch(self, stack):
        """LABELLED SIMULATION: something that is not the manager's directory
        stands at the verifier's name in the child's scratch when it is adopted."""
        from baton_v12.worker_manager import temp_space
        from tools import single_worker
        honest = single_worker._SingleWorker._attempt_scratch

        def adopted(worker, attempt):
            place = honest(worker, attempt)
            if not os.path.lexists(os.path.join(place, temp_space.VERIFIER_DIRECTORY)):
                with open(os.path.join(place, temp_space.VERIFIER_DIRECTORY), "w", encoding="utf-8") as writing:
                    writing.write("not the manager's directory\n")
            return place

        stack.enter_context(mock.patch.object(single_worker._SingleWorker, "_attempt_scratch", adopted))

    def test_05r_a_repeated_parent_admission_keeps_the_childs_none_exit_across_a_restart(self):
        from baton_v12.worker_manager import temp_space
        exits, _said = self.complete(undelivered=self.planted_child_scratch)
        self.assertEqual(exits, [{"label": "none", "command": None, "text": temp_space.NO_DELIVERY_COMMAND}])

    def test_05r_a_repeated_parent_admission_keeps_the_none_exit_of_a_start_the_oci_plan_refused_with_no_runtime_id(self):
        """05R round 8 (review r6, item 9): ONE DENIAL OVER A RECORDED FAILED
        START (`integration_worker._denied_over`), WITH OR WITHOUT A RUNTIME
        ID ON IT. LABELLED SIMULATION: the verifier's directory is gone from
        the child's scratch after its delivery, so the OCI mount plan refuses
        the START before any container exists (`none`: no command repairs a
        delivery). The failed start is recorded with no runtime id. Every
        parent admission over it -- the next sweeps and a restarted
        manager's -- says that same recorded `none` exit."""
        from baton_v12.worker_manager import temp_space
        from tools import single_worker

        def unverifiable(stack):
            honest = single_worker._SingleWorker._temp_space

            def delivered(worker, attempt_id, scratch):
                answered = honest(worker, attempt_id, scratch)
                if attempt_id.startswith("prepare-"):
                    os.rmdir(os.path.join(scratch, temp_space.VERIFIER_DIRECTORY))
                return answered

            stack.enter_context(mock.patch.object(single_worker._SingleWorker, "_temp_space", delivered))

        exits, said = self.complete(undelivered=unverifiable)
        self.assertEqual((self.recorded_start is not None, (self.recorded_start or {}).get("runtime_id")), (True, None))
        self.assertEqual([(one["label"], one["command"]) for one in exits], [("none", None)])
        # rc.11 batch (owner option C; merge review r1, B1/B2): THE REAL POST-JOURNAL REFUSAL of a
        # preparation child states 05R's remedy, not a phase attempt's, in the recorded sentence and
        # exit, and every replayed admission says that same exit (`complete` asserts the replay).
        from baton_v12.worker_manager import oci
        self.assertEqual(exits, [{"label": "none", "command": None, "text": oci._SCRATCH_REMEDY}])
        recorded = self.recorded_start["failure"]["message"]
        for stated in ("carries no verifier temp directory " + temp_space.VERIFIER_DIRECTORY, oci._SCRATCH_REMEDY, "`temp_space.deliver`",
                       "the credential delivery is"):
            self.assertIn(stated, recorded)
        for phase in (temp_space.VERIFIER_EXIT, temp_space.VERIFIER_STARTED, "re-run its Job", "replace-run"):
            self.assertNotIn(phase, recorded)
            self.assertFalse([one for one in said if phase in one.get("message", "")], phase)
        self.assertTrue(any("the failed start initially identified no runtime" in one["message"] for one in said), [one["message"][:160] for one in said])

    def test_06m_a_repeated_parent_admission_keeps_the_none_exit_of_a_failed_start_whose_cleanup_is_unfinished(self):
        """06M class 2: EVERY FAILED-START DENIAL GOES THROUGH `_denied_over`,
        including a runtime identity attached and its failed-start cleanup
        unfinished. The OCI plan really refuses the child's start (`none`: no
        command repairs a delivery). LABELLED SIMULATION on top: the start
        record reads as having identified a runtime, and the failed-start
        cleanup answers unfinished. Every parent admission over it -- the next
        sweeps and a restarted manager's, through `_delegate` -- says that same
        recorded `none` exit and that the cleanup is unfinished."""
        from baton_v12 import worker_manager
        from baton_v12.worker_manager import intake, temp_space
        from tools import single_worker

        def unfinished(stack):
            honest = single_worker._SingleWorker._temp_space
            recorded = worker_manager.attempt_start_failure_of

            def delivered(worker, attempt_id, scratch):
                answered = honest(worker, attempt_id, scratch)
                if attempt_id.startswith("prepare-"):
                    os.rmdir(os.path.join(scratch, temp_space.VERIFIER_DIRECTORY))
                return answered

            def attached(control, attempt_id):
                failure = recorded(control, attempt_id)
                return failure if failure is None or not attempt_id.startswith("prepare-") else {**failure, "runtime_id": "runtime-simulated"}

            stack.enter_context(mock.patch.object(single_worker._SingleWorker, "_temp_space", delivered))
            stack.enter_context(mock.patch.object(worker_manager, "attempt_start_failure_of", attached))
            stack.enter_context(mock.patch.object(intake, "authorize_failed_start_cleanup", lambda *_a, **_k: {"why": "simulated: removal unconfirmed"}))

        exits, said = self.complete(undelivered=unfinished)
        self.assertEqual([(one["label"], one["command"]) for one in exits], [("none", None)])
        self.assertTrue(any("unfinished failed-start cleanup" in one["message"] for one in said), [one["message"][:160] for one in said])

    def test_06m_a_raised_cleanup_refusal_over_an_attached_uncertain_failed_start_keeps_the_none_exit(self):
        """06M class 2 (review r1, F6): A FAILED-START DENIAL KEEPS ITS RECORDED
        EXITS WHETHER IT IS RETURNED OR RAISED. The OCI plan really refuses the
        child's start (`none`). LABELLED SIMULATION on top: the start record
        the attempt row and the journalled record read as having attached a
        runtime id, and the runtime stays `uncertain`, so the real failed-start cleanup itself
        RAISES (`quiescence-unknown`). Every parent admission -- the next
        sweeps and a restarted manager's, through `_delegate` -- says the
        recorded `none` exit, and says the runtime's state is unknown rather
        than that no identity was attached."""
        from baton_v12 import worker_manager
        from baton_v12.worker_manager import intake, temp_space
        from tools import single_worker

        def uncertain(stack):
            honest = single_worker._SingleWorker._temp_space
            recorded, row = worker_manager.attempt_start_failure_of, intake._attempt_of

            def delivered(worker, attempt_id, scratch):
                answered = honest(worker, attempt_id, scratch)
                if attempt_id.startswith("prepare-"):
                    self.delivered_children.append(attempt_id)
                    os.rmdir(os.path.join(scratch, temp_space.VERIFIER_DIRECTORY))
                return answered

            def attached(control, attempt_id):
                failure = recorded(control, attempt_id)
                return failure if failure is None or not attempt_id.startswith("prepare-") else {**failure, "runtime_id": "runtime-simulated"}

            def attempt_of(connection, attempt_id):
                found = row(connection, attempt_id)
                return found if not attempt_id.startswith("prepare-") else dict(found, runtime_id="runtime-simulated", execution_runtime="uncertain")

            stack.enter_context(mock.patch.object(single_worker._SingleWorker, "_temp_space", delivered))
            stack.enter_context(mock.patch.object(worker_manager, "attempt_start_failure_of", attached))
            stack.enter_context(mock.patch.object(intake, "_attempt_of", attempt_of))
            # and the journalled failed-start record authorizes that attached id (its digest is all the cleanup reads of it)
            stack.enter_context(mock.patch.object(intake, "_failed_start_record", lambda store, attempt, attempt_id: {"digest": "sha256:" + "0" * 64}))

        self.delivered_children = []
        exits, said = self.complete(undelivered=uncertain)
        self.assertEqual([(one["label"], one["command"]) for one in exits], [("none", None)])
        self.assertTrue(any("runtime-simulated is attached but its state is unknown" in one["message"] for one in said), [one["message"][:200] for one in said])
        self.assertFalse(any("attached no identity" in one["message"] for one in said))

    POOL_WORDS = ["/opt/baton instance/distro/baton-v12-stack", "pool", "set-temp-space", "--instance", "/opt/baton instance/instance.json", "--bytes"]

    def test_05r_a_repeated_parent_admission_keeps_the_childs_fix_argv_across_a_restart(self):
        from baton_v12.worker_manager import temp_space
        from tools import single_worker

        def unset(stack):
            # SIMULATED: the installed setting answers a size below the floor
            # when the CHILD's temp space is delivered (the parent's own
            # reservation was made under the valid setting).
            honest = single_worker._SingleWorker._temp_space

            def delivered(worker, attempt_id, scratch):
                if not attempt_id.startswith("prepare-"):
                    return honest(worker, attempt_id, scratch)
                with mock.patch.object(single_worker, "temp_space_source", lambda store: (temp_space.MIN_BYTES - 1, shlex.join(self.POOL_WORDS))):
                    return honest(worker, attempt_id, scratch)

            stack.enter_context(mock.patch.object(single_worker._SingleWorker, "_temp_space", delivered))

        exits, _said = self.complete(undelivered=unset)
        self.assertEqual([(one["label"], one["command"]) for one in exits], [("fix", self.POOL_WORDS + [str(temp_space.DEFAULT_BYTES)])])

    def interrupted_status(self, held, orchestration):
        from baton_v12.job_manager import integration_capacity, projection, temp_space_ledger
        from baton_v12.job_manager.scheduler import allocation_of
        from tests.job_manager import fixtures
        from tools import job_observation
        capacity = integration_capacity.integration_capacity_of(held.job, orchestration)
        root = capacity["root"]
        account = integration_capacity.failed_integration_of(held.job, root["stage_id"], root["episode"])
        # THE WINDOW: the failure is on record, unsettled, and the parent's
        # allocation is still held.
        self.assertEqual((account["phase"], account["settled"]), ("prepare", False))
        self.assertNotEqual(allocation_of(held.job, root["root_assignment_id"])["allocation_state"], "released")
        document = projection.status(held.job, held.composed, observed_at=fixtures.NOW)
        stage = next(one for job in document["jobs"] for one in job["stages"] if one["kind"] == "integration")
        child = temp_space_ledger.failure_of(held.job, account["execution_attempt_id"])
        self.assertNotEqual(stage["attempt_id"], account["execution_attempt_id"])
        self.assertIsNone(temp_space_ledger.failure_of(held.job, stage["attempt_id"]))
        self.assertEqual(stage["temp_space_failure"], child)
        # NO OWNER ENDING IS ADVERTISED for the parent; the explicit statement stands in its place.
        self.assertEqual(stage["temp_space_exits"], [{"label": "automatic", "command": None,
                                                      "text": temp_space_ledger.AUTOMATIC_SETTLEMENT}])
        facts = job_observation._stage_line(stage, fixtures.NOW)["facts"]
        self.assertIn("Exit (automatic): " + temp_space_ledger.AUTOMATIC_SETTLEMENT, facts)
        self.assertFalse([one for one in facts if "end-integration" in one], facts)
        self.interrupted_seen = True

    def rerun_exit_survives(self, held, reports, before_restart, attempt, selector, over):
        """Round 4 (G3a, G3b; review r3, items 9 and C-a). THE JOB'S RE-RUN
        IS A STRUCTURED EXIT THAT SURVIVES THE MANAGER'S REPORT AND A REPLAY.

        The refusal that ended the preparation reaches the sweep's own
        launch document with its `exits` (argv), not only its sentence; a
        settlement interrupted after the failed account was written resumes
        on the branch that finds that account, and emits THE SAME exit. (The
        argv of this exit is run through the real installed command, against
        a real installed instance, in
        `test_stage_execution.OrdinaryTerminalLifecycle.test_05r_the_other_printed_commands_*`.)"""
        import shlex
        from baton_v12.job_manager import temp_space_ledger
        said = [(at, one["detail"]) for at, report in enumerate(reports) for one in report["started"] + report["acts"] + report["spoken"]
                if type(one.get("detail")) is dict and [exit for exit in one["detail"].get("exits", ()) if exit["label"] == "re-run"]]
        # STATUS CARRIES IT WHATEVER THE SWEEPS REPORTED (asserted by the
        # caller): a manager that died right after the settlement completed
        # (the `settled` cut) reported nothing, and no later sweep launches
        # an exceptional stage -- the records are where the exit is durable.
        [exit] = temp_space_ledger.rerun_exits(held.job, "job-a", attempt)
        self.assertEqual(bool(said), over != "settled", [one.get("detail") for report in reports for one in report["started"]][-3:])
        job = exit["command"][3]
        argv = ["baton-v12-stack", "job", "replace-run", job, "--instance", selector, "--expect-run", "job-a",
                "--request-id", exit["command"][exit["command"].index("--request-id") + 1], "--reason", temp_space_ledger.PREPARATION_FAILED]
        self.assertEqual((exit["label"], exit["command"], sorted(exit)), ("re-run", argv, ["command", "label", "text"]))
        # The sentence says the same command, and every pass said the same exit.
        for _at, detail in said:
            self.assertEqual(detail["exits"], [exit])
            self.assertIn("To run the Job again, as the installed owner run exactly: " + shlex.join(exit["command"]), detail["message"])
            self.assertIn("ended on a terminal temp-space (capacity) failure", detail["message"])
        if over == "interrupted":
            # G3b: THE SETTLEMENT WAS CUT AFTER ITS FAILED ACCOUNT WAS WRITTEN,
            # so the pass that finished it found that account first -- and
            # said the same exit, after the restart.
            self.assertTrue([at for at, _detail in said if at >= before_restart], (before_restart, [at for at, _ in said]))

    def cut_ending(self, outer, step):
        outer.addCleanup(self.doCleanups)
        self.complete(over=step)

    def ended_over_temp_space(self, stack, case, held, runaways, tick, reopen, orchestrating, failures, over,
                              target_before, target_revision, target_tree):
        """05R (review r1, finding 3, the other managed phase): A PREPARATION
        THE MANAGER STOPPED OVER ITS TEMP SPACE HAS AN EXIT. Its failure is a
        Job-store row, its exact container is stopped and retired, its child
        assignment ended, its membership ended `failed`, and the parent's
        root and reservation are released with the apply cancelled. `over`
        is the verdict to reach, or the step of the ending that is cut
        (the process dies right after it committed) before a restart."""
        from baton_v12.job_manager import integration_capacity, projection, temp_space_ledger
        from baton_v12.job_manager.scheduler import allocation_of
        from baton_v12.worker_manager import attempt_runtime_of, temp_space
        from tests.job_manager import fixtures
        from tools import job_observation, single_worker

        # Round 4 (G3a, G3b). LABELLED SIMULATION: this Job store answers as
        # one inside an installed instance (`worker_lock.selector_of`; the
        # selector is a real file in an otherwise empty destination, so the
        # pool setting stays the default), which is what makes the Job's
        # re-run a printable command. Every sweep's own report is kept.
        import shutil
        import tempfile
        from baton_v12.job_manager import worker_lock
        installed = tempfile.mkdtemp(prefix="v12-installed-")
        self.addCleanup(shutil.rmtree, installed, ignore_errors=True)
        selector = os.path.join(installed, "instance.json")
        pathlib.Path(selector).write_text("{}")
        stack.enter_context(mock.patch.object(worker_lock, "selector_of", lambda store: selector))
        reports, swept = [], tick
        tick = lambda: reports.append(swept()) or reports[-1]

        real = single_worker._TempSpaceOwner.reservation
        prepares = lambda attempt_id: attempt_id.startswith("prepare-")
        stack.enter_context(mock.patch.object(
            single_worker._TempSpaceOwner, "reservation", lambda owner, attempt_id:
            (lambda found: found if found is None or over == "unmeasurable" or not prepares(attempt_id)
             else dict(found, bytes=4096))(real(owner, attempt_id))))
        if over == "unmeasurable":
            measured = temp_space.attempt_usage
            stack.enter_context(mock.patch.object(
                temp_space, "attempt_usage", lambda storage, attempt_id:
                None if runaways and prepares(attempt_id) else measured(storage, attempt_id)))
        owners = {"unassigned": (single_worker._SingleWorker, "_temp_space_settled"),
                  "ended": (integration_capacity, "end_integration_execution"),
                  "settled": (integration_capacity, "settle_failed_integration"),
                  "interrupted": (integration_capacity, "begin_integration_ending"),
                  "retired": (single_worker._SingleWorker, "settle_ended_attempt")}
        cuts = []
        if over in owners:
            owner, name = owners[over]
            original = getattr(owner, name)

            def performed(*operands, **named):
                answer = original(*operands, **named)
                # "unassigned" is cut at the last settling act, which follows
                # the end of the child's own assignment.
                unassigned = lambda: prepares(operands[1]) and held.composed.deployment.authority.slot_holder("baton.integrator") is None
                if not cuts and (over != "unassigned" or unassigned()):
                    cuts.append(over)
                    raise ContractRefusal("refused", "precondition", "selected process loss after " + over)
                return answer

            stack.enter_context(mock.patch.object(owner, name, performed))
        restarted = False
        before_restart = None
        for _ in range(40):
            tick()
            if cuts and not restarted:
                if over == "interrupted":
                    self.interrupted_status(held, orchestrating[0])
                restarted = True
                before_restart = len(reports)
                reopen()
            if runaways and case.states(held.job, held.composed)["integration"] == "exceptional" \
                    and integration_capacity.integration_capacity_of(held.job, orchestrating[0])["root"]["lifecycle"] == "ended":
                break
        self.assertEqual((cuts, restarted), ([over], True) if over in owners else ([], False), failures[-3:])
        self.assertEqual(getattr(self, "interrupted_seen", False), over == "interrupted")
        # ONE RUNTIME, stopped by its exact identity and positively gone.
        self.assertEqual(len(runaways), 1, failures[-3:])
        capacity = integration_capacity.integration_capacity_of(held.job, orchestrating[0])
        members = {one["phase"]: one for one in capacity["members"]}
        attempt = members["prepare"]["execution_attempt_id"]
        runtime = attempt_runtime_of(held.control, attempt)
        self.assertEqual((runtime["runtime_id"], runtime["execution_runtime"], runtime["cleanup"]),
                         (runaways[0][0], "destroyed", "retained"), failures[-3:])
        container = runaways[0][0]
        self.assertFalse(case.quiescing().records[container]["running"])
        self.assertEqual(len([one for one in case.quiescing().vectors if one[1] == "stop" and one[-1] == container]), 1)
        # THE MANAGER'S RECORD IS WHY, with its final verdict.
        failure = temp_space_ledger.failure_of(held.job, attempt)
        source, verdict = (("manager-unmeasurable", "unmeasurable") if over == "unmeasurable" else ("manager-measured", "over"))
        self.assertEqual((failure["classification"], failure["source"]), ("temp-space", source))
        self.assertEqual(temp_space_ledger.verdict_of(held.job, attempt), verdict)
        # CAPACITY: the member ended failed, the apply was never admitted,
        # the root ended and the parent's reservation is back.
        self.assertEqual((members["prepare"]["state"], members["prepare"]["outcome"], members["apply"]["state"], capacity["root"]["lifecycle"]),
                         ("ended", "failed", "cancelled", "ended"))
        allocation = allocation_of(held.job, capacity["root"]["root_assignment_id"])
        self.assertEqual((allocation["allocation_state"], allocation["release_reason"]), ("released", "managed-integration-failed"))
        account = integration_capacity.failed_integration_of(held.job, capacity["root"]["stage_id"], capacity["root"]["episode"])
        self.assertEqual((account["phase"], account["settled"], account["evidence"]["temp_space"]),
                         ("prepare", True, {"classification": "temp-space", "source": source, "verdict": verdict}))
        # NO CLAIM IS LEFT, on the child's Work or the parent's.
        authority = held.composed.deployment.authority
        self.assertIsNone(authority.slot_holder("baton.integrator"))
        self.assertIsNone(authority.assignment_of(case.work))
        # STATUS SAYS WHY, from the child's own recorded failure.
        document = projection.status(held.job, held.composed, observed_at=fixtures.NOW)
        stage = next(one for job in document["jobs"] for one in job["stages"] if one["kind"] == "integration")
        self.assertEqual((stage["state"], stage["temp_space_failure"]), ("exceptional", failure))
        # Round 4 (G3a, G3b): AND WHAT TO DO NEXT, as the structured exit the
        # settlement's refusal carried, read from the records on every status:
        # no owner ending (there is nothing left to end), the Job's re-run.
        rerun = temp_space_ledger.rerun_exits(held.job, "job-a", attempt)
        self.assertEqual(stage["temp_space_exits"], rerun)
        facts = job_observation._stage_line(stage, fixtures.NOW)["facts"]
        self.assertTrue(any(one.startswith("Temp space: FAILED (capacity, " + source) for one in facts))
        self.assertIn("Exit (re-run): " + rerun[0]["text"], facts)
        self.assertIn(job_observation.COMMAND_FACT + shlex.join(rerun[0]["command"]), facts)
        self.assertFalse([one for one in facts if "end-integration" in one], facts)
        # REPLAY: later sweeps start nothing and change nothing.
        for _ in range(3):
            tick()
        self.assertEqual(len(runaways), 1)
        self.rerun_exit_survives(held, reports, before_restart, attempt, selector, over)
        self.assertEqual(integration_capacity.integration_capacity_of(held.job, orchestrating[0]), capacity)
        # The target was never touched.
        self.assertEqual(pathlib.Path(case.source, "harness.py").read_bytes(), target_before)
        self.assertEqual(authority.canonical_target(), target_revision)
        self.assertEqual(case.vcs("status", "--porcelain"), target_tree)

    def test_a_restart_across_a_failed_start_still_ends_it_once(self):
        """THE FAILED START SURVIVES LOSING THE COORDINATOR. The composition
        and both stores are closed and rebuilt after the fault, so everything
        the ending knows it read back from an owner: the committed intent, the
        fixed assignment, the current runtime and this manager's own
        start-failure record. The same single ending follows -- one runtime
        destroyed, both delivery roots gone, one membership ended, holds
        preserved."""
        self.complete(uncertain=True, restart=True)

    def test_a_start_that_failed_after_creating_a_runtime_is_ended(self):
        """THE COMMITTED START whose adapter call fails after the runtime
        exists. The manager has already identified that runtime, so this is a
        KNOWN failed start and it is ended -- fenced at the Authority, cleaned
        up through its own failure record, membership ended -- with every hold
        preserved."""
        self.complete(uncertain=True)

    def test_an_initially_unknown_start_reports_required_human_cleanup(self):
        self.manual_recovery()

    def test_an_initially_unknown_start_reports_and_holds_across_restart(self):
        self.manual_recovery(restart=True)

    def test_failed_start_retries_an_unfinished_credential_teardown(self):
        self.unfinished_delivery("_torn_down")

    def test_failed_start_retries_an_unfinished_launch_teardown(self):
        self.unfinished_delivery("_launch_ended")

    def test_reopened_failed_start_retries_unfinished_credential_teardown(self):
        self.unfinished_delivery("_torn_down", restart=True)

    def test_reopened_failed_start_retries_unfinished_launch_teardown(self):
        self.unfinished_delivery("_launch_ended", restart=True)

    def unfinished_delivery(self, method, restart=False):
        from baton_v12.worker_manager.oci import OciAdapter
        original = getattr(OciAdapter, method)
        deferred = []
        active = []
        destroy = OciAdapter.destroy_failed_start

        def failing_start(adapter, command):
            self.assertTrue(command["runtime_attempt_id"].startswith("prepare-"))
            active.append(command["runtime_attempt_id"])
            try:
                return destroy(adapter, command)
            finally:
                active.clear()

        def once(adapter, *args):
            absent = args[0]["state"] == "absent" if method == "_torn_down" else args[0]
            if active and absent and not deferred:
                deferred.append(adapter)
                return {"lifecycle_state": "unresolved", "why": "selected interrupted delivery teardown"}
            return original(adapter, *args)

        with mock.patch.object(OciAdapter, method, once), \
                mock.patch.object(OciAdapter, "destroy_failed_start", failing_start):
            self.complete(uncertain=True, restart=restart)
        self.assertEqual(len(deferred), 1)

    # -- 06A: job cancel cleans up a managed integration's workers -----------

    def test_06a_cancelling_during_preparation_removes_its_worker_and_releases_its_capacity(self):
        self.complete(cancelled=self.cancel_while_preparing)

    def test_06a_a_crash_inside_the_cleanup_replays_to_one_outcome_after_a_restart(self):
        self.complete(cancelled=lambda *operands: self.cancel_while_preparing(*operands, crash=True))

    def test_06a_docker_unavailable_leaves_the_cleanup_pending_and_the_manager_finishes_it(self):
        self.complete(cancelled=lambda *operands: self.cancel_while_preparing(*operands, unavailable_first=True))

    def cancel_while_preparing(self, held, case, tick, reopen, orchestrating, vectors, unavailable,
                               target_before, target_revision, target_tree, *, crash=False, unavailable_first=False):
        from baton_v12.integration import reconciliation
        from baton_v12.job_manager import cancellation, integration_capacity, scheduler, status as projected
        from baton_v12.worker_manager import attempts, attempt_runtime_of
        from tests.job_manager import fixtures

        def capacity():
            return integration_capacity.integration_capacity_of(held.job, orchestrating[0])

        def status():
            return next(one for one in projected(held.job, held.composed, observed_at=fixtures.NOW)["jobs"]
                        if one["job_id"] == "job-a")

        def cleaned(report):
            return [one["outcome"] for one in report.get("cancelled", [])
                    if one["effect"] == "clean-up" and one["stage_id"] == "job-a/integration"]

        state = None
        for _ in range(60):
            tick()
            if orchestrating:
                prep = {one["phase"]: one for one in capacity()["members"]}["prepare"]["execution_attempt_id"]
                state = attempt_runtime_of(held.control, prep)
                if state is not None and state["execution_runtime"] == "running":
                    break
        self.assertEqual(state["execution_runtime"], "running", "the preparation never started")
        runtime_id, root = state["runtime_id"], capacity()["root"]["root_assignment_id"]
        self.assertNotEqual(scheduler.allocation_of(held.job, root)["allocation_state"], "released")
        first = cancellation.request(held.job, job_id="job-a", reason="the owner cancels")
        # A4: THE SAME REQUEST REPLAYS ITS ONE RECORD.
        self.assertEqual(cancellation.request(held.job, job_id="job-a", reason="the owner cancels"), first)
        if unavailable_first:
            unavailable.append(True)
            report = tick()
            self.assertEqual(cleaned(report), ["pending"])
            # 06A r6: READ AS INSTALLED STATUS READS IT (`job status`, `status --json`, the TUI).
            job = installed_status(case, held)
            self.assertNotEqual(job["cancellation"]["shutdown"], "complete")
            # H3: NEEDS ATTENTION, never cleaned up: the preparation's container (found by its
            # label, removed by its id) and the integration's capacity, each with its commands.
            cleanup = job["cancellation"]["cleanup"]
            self.assertEqual(cleanup["state"], "needs-attention", job["cancellation"])
            [worker, stage] = cleanup["leftovers"]
            # 06A r5 (H4): THE PREPARATION WORKER'S WHOLE HOLD -- its container, its custody and
            # its workspace token (the real state: Docker never answered, nothing was settled).
            self.assertEqual((worker["phase"], worker["attempt_id"], worker["holds"]), ("prepare", prep, ["container", "custody", "token"]))
            self.assertEqual(attempt_runtime_of(held.control, prep)["cleanup"], "pending")
            [token] = [one["token"] for one in attempts.runtime_recovery_inventory(held.control) if one["attempt_id"] == prep]
            self.assertFalse(token["returned"], token)
            self.assertEqual([one["command"] for one in worker["exits"]][:2], [
                ["docker", "ps", "--all", "--no-trunc", "--filter", "label=baton.v12.runtime_attempt_id=" + prep, "--format", "{{.ID}}"],
                ["docker", "rm", "--force", runtime_id]])
            self.assertIn("capacity", stage["holds"])
            settle = stage["exits"][-1]["command"]
            self.assertEqual(settle[:3], ["baton-v12-stack", "run", "settle-attempt"])
            # The worker's custody and token are released by that same stage command.
            self.assertEqual(worker["exits"][-1]["command"][:8], settle[:8])
            # AND `job cancel` / `cancel-status` SAY THE SAME, from the stores alone.
            from baton_v12.job_manager import projection
            answered = cancellation.report(held.job, "job-a", now=fixtures.NOW, observed_of=lambda entry: cancellation.observed_from(
                held.control, entry["attempt"]["attempt_id"]), facts_of=projection.facts_reader(held.control))
            self.assertEqual(answered["cleanup"]["state"], "needs-attention")
            self.assertNotEqual(answered["shutdown"], "complete")
            # AND THE STATUS LINE AND THE TUI SAY IT (one reader, `job_view`), with each command verbatim.
            from tools import job_observation
            shown = job_observation.job_view({}, job)
            self.assertEqual(shown["headline"], "CANCELLED -- cleanup needs attention")
            self.assertIn("Prepare worker " + prep + " still holds container", shown["headline_reason"])
            facts = [fact for phase in shown["phases"] for fact in phase["facts"]]
            self.assertIn(job_observation.COMMAND_FACT + "docker rm --force " + runtime_id, facts)
            self.assertEqual(attempt_runtime_of(held.control, prep)["cleanup"], "pending")
            self.assertNotEqual(scheduler.allocation_of(held.job, root)["allocation_state"], "released")
            unavailable.clear()
            # THE PRINTED BATON COMMAND, RUN AS PRINTED (through the owner settlement with this
            # composition): it runs the same cleanup again, now that Docker answers.
            from baton_v12.job_manager import owner_settlement
            owner_settlement.settle(held.job, held.control, held.composed, {
                "job_id": settle[3], "phase": settle[settle.index("--phase") + 1],
                "attempt_id": settle[settle.index("--attempt") + 1], "operation_id": settle[settle.index("--request-id") + 1]},
                {"participant": "baton.slaw"}, {"runtime_digest": "sha256:" + "0" * 64})
            self.assertEqual(status()["cancellation"]["cleanup"], {"state": "done"})
            unavailable.clear()
        if crash:
            # A CRASH AFTER DOCKER REMOVED THE WORKER AND BEFORE ITS MEMBERSHIP ENDED.
            original = integration_capacity.end_integration_execution
            with mock.patch.object(integration_capacity, "end_integration_execution",
                                   side_effect=RuntimeError("selected crash inside the cleanup")):
                with self.assertRaisesRegex(RuntimeError, "selected crash"):
                    tick()
            self.assertIs(integration_capacity.end_integration_execution, original)
            self.assertEqual(attempt_runtime_of(held.control, prep)["execution_runtime"], "destroyed")
            reopen()
        for _ in range(6):
            report = tick()
            if status()["cancellation"]["shutdown"] == "complete":
                break
        job = status()
        self.assertEqual(job["cancellation"]["shutdown"], "complete", job["cancellation"])
        self.assertEqual(job["cancellation"]["cleanup"], {"state": "done"})
        # THE WORKER IS GONE, found by its label and removed by its id, once.
        ended = attempt_runtime_of(held.control, prep)
        self.assertEqual((ended["runtime_id"], ended["execution_runtime"]), (runtime_id, "destroyed"))
        self.assertIn(ended["cleanup"], ("retained", "complete"))
        removals = [one for one in vectors if one[1] == "rm" and one[-1] == runtime_id]
        self.assertEqual(len(removals), 1, removals)
        # THE MEMBERSHIPS ARE ENDED ON THAT PROOF AND THE CAPACITY IS RELEASED.
        members = {one["phase"]: one for one in capacity()["members"]}
        self.assertEqual((members["prepare"]["state"], members["prepare"]["exclusion"]), ("ended", "runtime-destroyed"))
        self.assertEqual(members["apply"]["state"], "cancelled")
        self.assertEqual(capacity()["root"]["lifecycle"], "ended")
        self.assertEqual(scheduler.allocation_of(held.job, root)["allocation_state"], "released")
        # NOTHING WAS PUBLISHED OR FABRICATED.
        self.assertIsNone(reconciliation.publication_of(held.composed.deployment.integration, orchestrating[0], "apply"))
        self.assertEqual(pathlib.Path(case.source, "harness.py").read_bytes(), target_before)
        self.assertEqual(held.composed.deployment.authority.canonical_target(), target_revision)
        self.assertEqual(case.vcs("status", "--porcelain"), target_tree)
        # IDEMPOTENT: a later tick removes nothing again and reports nothing new.
        before = len(vectors)
        report = tick()
        self.assertEqual(cleaned(report), [])
        self.assertEqual([one for one in vectors[before:] if one[1] == "rm"], [])

    def told_what_works(self, held, case, root):
        """05L-D round 4 (C-d), IN THE GENUINE STATE: the phase attempt names no runtime, so the
        settlement removal refuses it and is never advertised; `run settle-attempt` and
        status both name the Job's cancellation, and that cancellation completes."""
        from baton_v12.job_manager import cancellation, owner_settlement, scheduler, status as projected, sweep
        from tests.job_manager import fixtures
        from tools import job_observation, stopped_settlement
        given = held.composed.deployment.given
        plan = stopped_settlement._removal_plan(given, held.job, held.control, {}, job_id="job-a", attempt_id=root, phase=None)[0]
        self.assertIsNone(plan["action"])
        self.assertIn("an attempt with no runtime has nothing to remove", plan["refusal"])
        with self.assertRaises(ContractRefusal) as caught:
            owner_settlement.select(held.job, {"job_id": "job-a", "phase": "integration", "attempt_id": root}, control=held.control, managed_integration=True)
        self.assertEqual([(one["command"], one["fill"]) for one in caught.exception.exits],
                         [(["baton-v12-stack", "job", "cancel", case.work, "--reason", "<why>"], ["<why>"])])
        job = next(one for one in projected(held.job, held.composed, observed_at=fixtures.NOW)["jobs"] if one["job_id"] == "job-a")
        phases = job_observation.job_view({}, job)["phases"]
        [action] = job_observation.recovery_actions({}, job, phases, installed=lambda words: " ".join(["baton", *words, "--instance", "/i"]), managed_integration=True)
        self.assertEqual((action["command"], action["template"]), (f"baton job cancel {case.work} --reason <why> --instance /i", ["<why>"]))
        # THE ADVERTISED COMMAND'S OWN ACT, on a second look at the same stores.
        # 06A (R1, review r1 C-a): the cancellation asks Docker for the start's container
        # BY ITS LABEL; the one Docker names is attached, stopped and removed by its id, and
        # Docker then listing nothing releases its custody (its token's lost activation is
        # answered by Docker), its membership and the capacity: no permanent hold.
        from baton_v12.job_manager.integration_capacity import integration_capacity_of, root_of_allocation
        from baton_v12.worker_manager import attempt_runtime_of, attempts
        orchestration = root_of_allocation(held.job, root)["orchestration_id"]
        prep = next(one for one in integration_capacity_of(held.job, orchestration)["members"]
                    if one["phase"] == "prepare")["execution_attempt_id"]
        cancellation.request(held.job, job_id="job-a", reason="the owner cancels")
        outcomes = []
        for _ in range(6):
            ticked = sweep(held.job, held.composed, now=fixtures.NOW)
            outcomes += [one["outcome"] for one in ticked.get("cancelled", [])
                         if one["effect"] == "clean-up" and one["stage_id"] == "job-a/integration"]
            job = next(one for one in projected(held.job, held.composed, observed_at=fixtures.NOW)["jobs"] if one["job_id"] == "job-a")
            if job["cancellation"]["shutdown"] == "complete":
                break
        self.assertEqual(outcomes[-1], "released", outcomes)
        self.assertEqual(job["cancellation"]["shutdown"], "complete", job["cancellation"])
        self.assertEqual(job["cancellation"]["cleanup"], {"state": "done"})
        named = attempt_runtime_of(held.control, prep)
        self.assertIsNotNone(named["runtime_id"])
        self.assertEqual(named["execution_runtime"], "destroyed")
        self.assertIn(named["cleanup"], ("retained", "complete"))
        [record] = [one for one in attempts.runtime_recovery_inventory(held.control) if one["attempt_id"] == prep]
        self.assertTrue(record["token"] is None or record["token"]["returned"], record)
        self.assertEqual(integration_capacity_of(held.job, orchestration)["root"]["lifecycle"], "ended")
        self.assertEqual(scheduler.allocation_of(held.job, root)["allocation_state"], "released")
        # AND THE STATUS NEVER PROMISED A REMOVAL THAT DID NOT HAPPEN: it is complete.
        self.assertEqual(job_observation.job_view({}, job)["headline"], "CANCELLED")

    def manual_recovery(self, restart=False):
        from baton_v12.worker_manager import attempts, attempt_runtime_of
        from baton_v12.worker_manager.oci import OciAdapter
        from baton_v12.job_manager.integration_capacity import integration_capacity_of
        from baton_v12.job_manager.scheduler import allocation_of

        settlement = attempts._settled_and_recorded
        listing = OciAdapter.list
        originals, adapters, selectors = [], [], []

        def inconclusive(store, adapter, attempt_id, failure):
            def empty(instance, request):
                adapters.append(instance)
                selectors.append(request)
                return []
            with mock.patch.object(OciAdapter, "list", empty):
                answer = settlement(store, adapter, attempt_id, failure)
            originals.append(attempts.attempt_start_failure_of(store, attempt_id))
            return answer

        def unresolved(held, preparation, processes, uncertainty, orchestration,
                       target_before, target_revision, target_tree, case):
            capacity = integration_capacity_of(held.job, orchestration)
            members = {one["phase"]: one for one in capacity["members"]}
            attempt = members["prepare"]["execution_attempt_id"]
            failure = attempts.attempt_start_failure_of(held.control, attempt)
            current = attempt_runtime_of(held.control, attempt)
            self.assertEqual(len(originals), 1)
            self.assertEqual(failure, originals[0])
            self.assertIsNone(failure["runtime_id"])
            self.assertIsNone(current["runtime_id"])
            self.assertEqual(current["execution_runtime"], "uncertain")
            self.assertEqual(current["cleanup"], "pending")
            self.assertEqual(len(processes), 1)
            self.assertIsNone(processes[0].poll())
            self.assertFalse(preparation.adopted)
            self.assertEqual(members["prepare"]["state"], "admitted")
            self.assertEqual(members["apply"]["state"], "planned")
            self.assertEqual(capacity["root"]["lifecycle"], "open")
            allocation = allocation_of(held.job, capacity["root"]["root_assignment_id"])
            self.assertEqual(allocation["allocation_state"], "recovery-required")
            self.assertEqual(case.states(held.job, held.composed)["integration"], "queued")
            self.assertIsNone(held.control.operation_record("offer.issue:" + members["apply"]["execution_offer_id"]))
            self.assertEqual(pathlib.Path(case.source, "harness.py").read_bytes(), target_before)
            self.assertEqual(held.composed.deployment.authority.canonical_target(), target_revision)
            self.assertEqual(case.vcs("status", "--porcelain"), target_tree)
            # The existing outward sweep report, not the exception spy, must
            # carry the action and exact identity through ordinary deferral.
            report = json.dumps(self.last_failed_start_sweep)
            for text in ("Human inspection and cleanup are required", "a worker may still exist",
                         "automatic cleanup is unresolved", "runtime identity is unknown",
                         attempt, failure["start_operation_id"], failure["expect"]["work_ref"]["work_id"]):
                self.assertIn(text, report)
            self.assertIn("Job ", report)
            # Before the cancellation, Docker's exact evidence is available and nothing
            # attached or destroyed it automatically (the selected finish is the owner's).
            self.assertEqual(len(selectors), 1)
            available = listing(adapters[0], selectors[0])
            self.assertEqual(len(available), 1)
            self.assertEqual(failure, attempts.attempt_start_failure_of(held.control, attempt))
            self.told_what_works(held, case, capacity["root"]["root_assignment_id"])
            # 06A: the cancellation stopped the worker Docker named (the fixture's SIGTERM),
            # removed it by its id, and Docker lists nothing under its labels any more.
            self.assertIsNotNone(processes[0].poll())
            self.assertEqual(listing(adapters[0], selectors[0]), [])
            print(json.dumps({"proof": "unknown-start-manual-recovery", "restart": restart,
                              "report": self.last_failed_start_sweep,
                              "earlier_available_runtime": available[0]["runtime_id"],
                              "allocation": allocation["allocation_state"],
                              "cleanup": current["cleanup"], "worker_alive": processes[0].poll() is None}, sort_keys=True))

        with mock.patch.object(attempts, "_settled_and_recorded", inconclusive), \
                mock.patch.object(self, "ended_after_failed_start", unresolved), \
                mock.patch.object(OciAdapter, "destroy_failed_start", side_effect=AssertionError("unknown start must not be automatically destroyed")):
            self.complete(uncertain=True, restart=restart)

    # -- and a changed identity is refused at those windows -----------------

    def test_window_3_refuses_a_changed_request_before_any_effect(self):
        """The intent decided ONE request, and the published input is the
        durable record of it. A sweep whose publication reader answers a
        different request member is refused before any new effect."""
        self.complete("create", perturb="request")

    def test_window_4_refuses_a_changed_request_before_any_effect(self):
        """Same rule one window later."""
        self.complete("child_admit", perturb="request")

    def test_window_3_refuses_a_changed_root_before_any_effect(self):
        self.complete("create", perturb="root")

    def test_window_3_refuses_a_changed_plan_before_any_effect(self):
        self.complete("create", perturb="plan")

    def test_window_4_refuses_a_changed_job_before_any_effect(self):
        self.complete("child_admit", perturb="request_job")

    def test_window_4_refuses_a_changed_profile_before_any_effect(self):
        self.complete("child_admit", perturb="request_profile")

    def test_window_3_refuses_a_changed_child_work_before_any_effect(self):
        """The committed intent is authoritative once it exists. A sweep whose
        operands name a different child Work is REFUSED, and refused before
        creating, offering or starting anything -- the witness before and after
        the refused sweep must be identical."""
        self.complete("create", perturb="execution_work_id")

    # -- the restart group1 does not own -----------------------------------
    #
    # Every case above loses an in-flight step and keeps its composition. These
    # lose the COMPOSITION AND BOTH STORES at the same step, so what the next
    # sweep knows it read back from a durable owner. The finish is the same
    # one: exactly one child Work, one claim, one runtime, one harness run and
    # one attachment survive the restart.

    def test_a_restart_in_window_3_creates_one_child_work(self):
        self.complete("create", restart=True)

    def test_a_restart_in_window_1_registers_one_plan(self):
        self.complete("register", restart=True)

    def test_a_restart_in_window_2_commits_one_intent(self):
        self.complete("decide", restart=True)

    def test_a_restart_in_window_4_issues_one_offer(self):
        self.complete("child_admit", restart=True)

    def test_a_restart_before_admission_starts_no_second_runtime(self):
        self.complete("admit", restart=True)

    def test_a_restart_before_the_ordinary_start_starts_one_runtime(self):
        self.complete("launch", restart=True)

    def test_a_restart_before_the_freeze_runs_one_harness(self):
        self.complete("freeze", restart=True)

    def test_a_restart_before_intake_makes_one_intake(self):
        self.complete("intake", restart=True)

    def test_a_restart_before_attachment_attaches_once(self):
        self.complete("attach", restart=True)

    def test_a_restart_before_the_ending_ends_the_membership_once(self):
        self.complete("end", restart=True)

    def test_a_restart_before_adoption_adopts_the_same_candidate(self):
        self.complete("adopt", restart=True)

    def test_pre_intent_recovery_refuses_an_existing_child_work(self):
        self.complete("unexpected-decide", obstruct=True)

    # W170382 group2: WHERE EACH SELECTED CUT ACTUALLY LIVES.
    #
    # Group1 resolved this inline and knew three placements, which was exactly
    # enough for the five cuts it owned. The remaining selected cuts fall on
    # owners that inline expression cannot name -- the capacity registrar, the
    # ordinary manager operations, the ending and the adoption -- so the
    # placement becomes a table rather than growing a longer conditional.
    #
    # EVERY ENTRY NAMES A REAL OWNER ON THE ORDINARY PATH. Nothing here
    # introduces a hook, a checkpoint or a test-only seam to interrupt: each is
    # the public operation the preparation actually calls, patched where the
    # caller resolves it. `poll` imports `end_integration_execution` and
    # `reconciliation` INSIDE the method, so those are patched on their
    # defining modules, which is where that import reads them from.
    CUT_OWNERS = {
        # -- group1's five, unchanged in placement and meaning ---------------
        # WINDOW 2: one root and both members planned, no intent, no child.
        "decide": ("execution", "decide"),
        "unexpected-decide": ("execution", "decide"),
        "start": ("execution", "start"),
        "submit_claim": ("module", "submit_claim"),
        "record_attempt": ("module", "record_attempt"),
        # -- group2: the rest of the selected sequence ----------------------
        # WINDOW 3: the immutable intent is committed and the Work it names
        # does not exist, so a resumed sweep RESUMES that creation under the
        # intent's own operation identity rather than minting a second child.
        "create": ("execution", "create"),
        # THE FOUR SELECTED WINDOWS, owner decision M172097: early planned
        # capacity registration is the selected ordering, and it explicitly
        # supersedes the original packet's "creation before registration".
        # `REGISTRATION-ORDER-PROPOSAL-170867.md` replaces that unreachable cut
        # with these four, which are the composition's real crash windows:
        #
        #   1. before registration ................. "register"
        #   2. after registration, before intent ... "decide"
        #   3. after intent, before child creation . "create"
        #   4. after child creation, before offer .. "offer"
        #
        # WINDOW 1: nothing is committed.
        "register": ("capacity", "register_integration_capacity"),
        # WINDOW 4: after child creation, before the offer.
        #
        # NOT `PreparationExecution.offer`. Review claim170764's accepted P2
        # moved issuing and accepting to the CONFIGURED CHILD: `prepare` calls
        # the injected `admit`, which is `PreparationRuntime.admit` ->
        # `_SingleWorker.admit`, and that helper is unreached on the selected
        # path. Measured: a cut placed on it never fires. The boundary before
        # the offer exists is therefore the child's ordinary admission.
        "child_admit": ("runtime", "admit"),
        # Claim before admission: the claim is committed and capacity is not
        # admitted, which is the window a runtime must never start in.
        "admit": ("execution", "admit"),
        # THREE POSITIONS I HAD PLACED WRONG, corrected to the owners review
        # claim170764 measured. `ManagerOperations.launch/dispatch/conclude`
        # are the wrong boundaries: the probe showed `launch` interrupting a
        # not-started runtime, `dispatch` interrupting BEFORE the worker is
        # commanded, and `conclude` interrupting after the answer but before
        # any freeze -- so none of them proved the position its name claimed.
        #
        # Before the ordinary start. Measured as: admitted, runtime not
        # started, no runtime id and no exchange. That is a real position and a
        # distinct owner from group1's `start`, but it is NOT the committed
        # start intent with an uncertain adapter outcome, which remains owed.
        "launch": ("operations", "launch"),
        # Worker answer before freeze: `request_freeze` is the committed
        # boundary, and `_SingleWorker` reaches it only with a terminal answer
        # already in hand.
        "freeze": ("single_worker", "request_freeze"),
        # Freeze before intake: the frozen output is durable and no intake
        # receipt exists.
        "intake": ("single_worker", "request_intake"),
        # Accepted intake before attachment, on the selected owner.
        "attach": ("reconciliation", "attach_managed_phase"),
        # Cleanup before membership ending.
        "end": ("capacity", "end_integration_execution"),
        # And the ending before the adoption that consumes it.
        "adopt": ("reconciliation", "adopt_prepared_candidate"),
    }

    def reopen(self, case, held, held_runtime, engine, live):
        """CLOSE AND REBUILD every coordinator owner, mid-preparation.

        This is the restart group1 explicitly does not own. Group1 drops the
        local worker cache with `runtime.close()` and keeps the JobStore, the
        ControlStore and the composed deployment; nothing there proves the
        preparation survives losing the composition itself.

        THE RUNTIME UNDER RECONCILIATION IS NOT REPLACED. Only the coordinator
        handles go: the fixture's external worker process and its engine state
        deliberately survive, because a restart whose runtime vanished with it
        would never have to reconcile anything.

        The durable files are untouched -- that is the point. Everything the
        next sweep knows, it read back from an owner, and `held.job` /
        `held.control` / `held.composed` are rebound so the loop cannot keep
        driving handles that are gone. The old Authority is PROVED closed and
        the new one PROVED live, so "reopened" is measured rather than assumed.
        """
        import sqlite3

        retired, old_job, old_control = held.composed, held.job, held.control
        old_authority = retired.deployment.authority
        held_runtime[0].close()
        retired.close()
        old_job.close()
        old_control.close()
        with self.assertRaises(sqlite3.ProgrammingError):
            old_authority.project_work(case.work)
        job, control, composed = case.serving()
        self.assertIsNot(composed.deployment.authority, old_authority)
        self.assertIsNot(job, old_job)
        self.assertIsNot(control, old_control)
        self.assertIsNotNone(composed.deployment.authority.project_work(case.work))
        held.job, held.control, held.composed = job, control, composed
        preparation = composed.deployment._integration_operations._preparation
        runtime = preparation._runtime
        # The fixture's engine boundary belongs to the RUN, not to the
        # composition that happened to be alive when it was installed.
        runtime.engine_run = engine
        held_runtime[0] = runtime
        self.preparing = preparation.started
        live[0] = preparation
        return preparation

    # THE COMMITTED PREFIX AT EACH CUT, read from public owners.
    #
    # Review claim170764 corrected the shapes my first attempt invented: the
    # preparation intent carries `plan`, the prepare MEMBER carries the attempt
    # and the offer, and the claim's outcome is the existing
    # `offer.settle:<offer>` receipt rather than a `claim.submit:<attempt>` key
    # that no owner writes. Frozen output, intake and attachment are each read
    # from their own owner instead of being collapsed into "runtime present".
    POSITION = {
        # The capacity plan is registered BEFORE `prepare` runs, so it is
        # already committed at the cuts inside `prepare` -- which is the packet
        # mismatch this child records rather than papers over.
        "decide": ("plan",),
        "unexpected-decide": ("plan",),
        # And `register` itself is before its own effect, so nothing is.
        "register": (),
        "create": ("plan", "intent"),
        "child_admit": ("plan", "intent", "work"),
        "submit_claim": ("plan", "intent", "work", "offered"),
        "record_attempt": ("plan", "intent", "work", "offered", "settled"),
        "admit": ("plan", "intent", "work", "offered", "settled", "assigned"),
        "start": ("plan", "intent", "work", "offered", "settled", "assigned", "admitted"),
        "launch": ("plan", "intent", "work", "offered", "settled", "assigned", "admitted"),
        "freeze": ("plan", "intent", "work", "offered", "settled", "assigned", "admitted",
                   "runtime"),
        "intake": ("plan", "intent", "work", "offered", "settled", "assigned", "admitted",
                   "runtime", "frozen"),
        # The membership is ENDED before the phase is attached, which the
        # witness measured; the selected order is ending then attachment.
        "attach": ("plan", "intent", "work", "offered", "settled", "assigned", "admitted",
                   "runtime", "frozen", "intake", "ended"),
        "end": ("plan", "intent", "work", "offered", "settled", "assigned", "admitted",
                "runtime", "frozen", "intake"),
        "adopt": ("plan", "intent", "work", "offered", "settled", "assigned", "admitted",
                  "runtime", "frozen", "intake", "ended"),
    }

    # WHAT THE REFUSAL MUST SAY, so a case cannot pass on any refusal.
    DENIAL = {"execution_work_id": "already decided child Work",
              "request": "must name one request",
              "request_job": "must name one request",
              "request_profile": "must name one request",
              "root": "integration-capacity.register:",
              "plan": "integration-capacity.register:"}

    def disagreeing(self, preparation, member):
        """DISAGREE WITH THE COMMITTED INTENT ON EXACTLY ONE IDENTITY.

        Everything else stays the composition's own answer, so a refusal
        cannot come from a wholesale substitution.

        WHERE THE DISAGREEMENT HAS TO BE INJECTED IS THE WHOLE POINT, and I
        got it wrong the first time. I changed a top-level `request_digest`
        field on the resolver's answer, which NOTHING READS: review claim172173
        diagnosed that `_recovered` derives the real digest from the immutable
        PUBLISHED request and compares that against the intent. So an unused
        field changes nothing, the sweep advances normally, and the case passed
        on the ordinary deferral. The request disagreement therefore goes in at
        the publication reader, which is where the authoritative answer comes
        from. No product guard is added to reject unused fixture metadata.
        """
        from tools import integration_worker

        if member == "root":
            from baton_v12.job_manager import integration_capacity
            register = integration_capacity.register_integration_capacity

            def different_root(store, **operands):
                return register(store, **dict(operands, root_assignment_id="another-root"))
            return mock.patch.object(integration_capacity, "register_integration_capacity", different_root)

        if member == "plan":
            planned = integration_worker.ManagedPreparation.planned

            def different_plan(instance, stage, held):
                result = planned(instance, stage, held)
                result[0] = dict(result[0], task_digest="sha256:" + "0" * 64)
                return result
            return mock.patch.object(integration_worker.ManagedPreparation, "planned", different_plan)

        if member == "execution_work_id":
            original = preparation._operands

            def operands(stage, job, intent):
                held = original(stage, job, intent)
                return dict(held, **{member: held[member][:9] + "9" * (
                    len(held[member]) - 9)})
            return mock.patch.object(preparation, "_operands", operands)

        published = integration_worker.ManagedPreparation._published

        def changed(instance, place):
            # A VALID request member changed at the normal publication reader.
            # This is simulated reader disagreement, not on-disk tamper or
            # custody evidence, and this case claims nothing about those.
            key, value = {"request": ("harness_digest", "sha256:" + "0" * 64),
                          "request_job": ("job_id", "another-job"),
                          "request_profile": ("profile_digest", "sha256:" + "0" * 64)}[member]
            return dict(published(instance, place), **{key: value})
        return mock.patch.object(integration_worker.ManagedPreparation,
                                 "_published", changed)

    def witness(self, held, orchestration):
        """WHAT IS DURABLY COMMITTED RIGHT NOW, from each fact's own owner.

        Nothing is derived from the composition's bookkeeping. A capacity
        reader that refuses because no root exists yet is an ABSENCE, not a
        failure -- review claim170764 measured that swallowing that refusal as
        an ordinary retryable one is how a position silently stops being
        checked, so it is caught here and recorded rather than raised into the
        sweep.
        """
        from baton_v12.contracts.errors import ContractRefusal
        from baton_v12.job_manager.integration_capacity import (
            integration_capacity_of, preparation_intent_of)
        from baton_v12.worker_manager import (assignment_of, attempt_runtime_of,
                                              frozen_output_of)
        from baton_v12.worker_manager.intake import intake_receipt_of

        seen = []
        try:
            capacity = integration_capacity_of(held.job, orchestration)
        except ContractRefusal:
            capacity = None
        if capacity is None:
            return tuple(seen)
        seen.append("plan")
        intent = preparation_intent_of(held.job, orchestration)
        if intent is None:
            return tuple(seen)
        seen.append("intent")
        member = next(one for one in capacity["members"]
                      if one["phase"] == "prepare")
        attempt, offer = member["execution_attempt_id"], member["execution_offer_id"]
        # `project_work` REFUSES on absence rather than answering None, which
        # group1 already measured; `work_creation` is the reader that answers
        # the absence question, so it is the one asked here.
        if held.composed.deployment.authority.work_creation(
                intent["execution_work_id"]) is None:
            return tuple(seen)
        seen.append("work")
        # ISSUED AND SETTLED ARE TWO FACTS. Without the first, window 4
        # (after creation, before the offer) and the claim window witness the
        # same prefix and stop discriminating each other.
        if held.control.operation_record("offer.issue:" + offer) is None:
            return tuple(seen)
        seen.append("offered")
        if held.control.operation_record("offer.settle:" + offer) is None:
            return tuple(seen)
        seen.append("settled")
        # `assignment_of` is another reader that REFUSES rather than
        # answering an absence, so the question is asked the way it answers.
        try:
            assigned = assignment_of(held.control, attempt)
        except ContractRefusal:
            assigned = None
        if assigned is None:
            return tuple(seen)
        seen.append("assigned")
        if member["state"] not in ("admitted", "ended"):
            return tuple(seen)
        seen.append("admitted")
        runtime = attempt_runtime_of(held.control, attempt)
        if runtime is None or runtime["runtime_id"] is None:
            return tuple(seen)
        seen.append("runtime")
        if frozen_output_of(held.control, attempt) is None:
            return tuple(seen)
        seen.append("frozen")
        receipt = intake_receipt_of(held.control, attempt)
        if receipt is None or receipt["custody"] != "accepted":
            return tuple(seen)
        seen.append("intake")
        if member["state"] == "ended":
            seen.append("ended")
        return tuple(seen)

    def interrupts(self, cut, args, kwargs):
        """WHETHER THIS CALL IS THE PREPARATION'S, and not another worker's.

        The operations cuts land on `ManagerOperations`, which the ordinary
        producer and reviewer workers use too. Cutting the FIRST call of that
        name would have interrupted whatever ran first and then asserted a
        recovery that had nothing to do with a preparation -- the shape of
        false attribution this Work has already paid for twice. So the
        placement is checked against the preparation's own child attempt.

        The owners that only a preparation ever calls need no discrimination,
        and saying so explicitly is cheaper than a check that always answers
        yes.
        """
        started = [one["execution_attempt_id"] for one in self.preparing]
        if cut == "launch":
            stage = args[1] if len(args) > 1 else kwargs.get("stage")
            return bool(stage) and stage.get("attempt_id") in started
        if cut in ("freeze", "intake"):
            # `request_freeze`/`request_intake` are the ordinary worker's, so
            # the producer and reviewer reach them too. The attempt is the
            # discriminator, exactly as `stage` is for `launch`.
            return kwargs.get("attempt_id") in started
        return True

    def interruption(self, cut):
        """The ACTUAL owner and attribute this cut interrupts."""
        from baton_v12.integration import reconciliation
        from baton_v12.job_manager import integration_capacity
        from baton_v12.job_manager import delegation
        from tools import integration_worker, single_worker, stage_execution
        where, method = self.CUT_OWNERS[cut]
        return {"execution": integration_worker.PreparationExecution,
                "module": integration_worker,
                "capacity": integration_capacity,
                "operations": delegation.ManagerOperations,
                "single_worker": single_worker,
                "runtime": stage_execution.PreparationRuntime,
                "reconciliation": reconciliation}[where], method

    def complete(self, cut=None, obstruct=False, restart=False, perturb=None,
                 uncertain=False, completed=None, configured=None, base_harness=None, over=None, undelivered=None,
                 cancelled=None):
        import time
        from tests.tools import test_stage_execution as fixtures_stage
        from tests.job_manager import fixtures
        from baton_v12.job_manager import sweep
        from baton_v12.job_manager.integration_capacity import integration_capacity_of
        from baton_v12.worker_manager import attempt_runtime_of
        from tools import stage_execution

        class Selected(fixtures_stage.TheComposedJobTraversesReviewAndAcceptance):
            def composed_document(self, **members):
                # 06A r6: KEPT, so the installed status read is given the deployment's own document.
                self.installed_document = super().composed_document(**members)
                return self.installed_document

            def implemented(self, **operands):
                if base_harness is not None:
                    operands["edits"] = {"harness.py": base_harness}
                return super().implemented(**operands)

            def serving(self, **members):
                if configured is not None:
                    members.update(configured(self))
                from baton_v12.authority import Authority
                authority = Authority.open(self.authority_path, expected_authority_uuid=self.config["authority_uuid"])
                try:
                    if not getattr(self, "preparation_route_configured", False):
                        authority.add_route_handler("integration-preparation", "baton.integrator")
                        self.preparation_route_configured = True
                    generation = authority.policy_generation()
                finally:
                    authority.dispose()
                return super().serving(integration_preparation=True, policy_generation=generation, **members)

        case = Selected("test_the_implementation_handoff_moves_the_work_to_the_review_route")
        case.setUp()
        self.addCleanup(case.doCleanups)
        if over is not None or cancelled is not None:
            # One engine across restarts, and one that lists its containers
            # by name: retiring a stopped runtime asks it who still mounts.
            one_engine = fixtures_stage._ConcurrentEngine()
            case.quiescing = lambda: one_engine
        held = case.reviewed()
        deployment = held.composed.deployment
        parent_operations = deployment._integration_operations
        if isinstance(parent_operations, stage_execution._PerJobIntegration):
            parent_operations = parent_operations.held["job-a"]
        preparation = parent_operations._preparation
        runtime = preparation._runtime
        original_engine = runtime.engine_run
        # THE LIVE PREPARATION, not the one that happened to be composed when
        # the engine spy was written. A restart replaces it, and a spy reading
        # the retired object would answer about a composition that is gone.
        live = [preparation]
        processes = []
        outputs = []
        runaways = []

        def cleanup():
            for process in processes:
                if process.poll() is None:
                    process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            for handle in outputs:
                handle.close()
        self.addCleanup(cleanup)

        # W285465 review 2026-09-28T14-07-35Z: THE REAL BOUNDARY IS THE DEFERRED PAIR.
        #
        # This fake launched its reconciliation subprocess only on `run`, which is the
        # ACTIVATE_IMMEDIATELY vector. The governed token runtime composes
        # `ACTIVATE_DEFERRED` -- `create` first, journalled and inert, then `start` as a
        # separate act (oci.py:1250 and the `activation_vector` at 1262) -- so on the current
        # path no `run` ever arrives, the child never started, and the ordinary case sat with
        # the child running-and-pending and the exchange waiting.
        #
        # So the composition is read off the CREATE, which is the vector carrying the mounts and
        # the labels, and the subprocess is launched on the START that activates it. Exactly one
        # launch per created container, keyed by the runtime id the create named, so a replayed
        # start cannot double it and the generation is untouched.
        #
        # AND THE DISPATCH IS ONE DECISION, corrected by review 2026-09-28T14-15-52Z. My first
        # cut returned early for everything that was not a launch, which made the terminate/wait
        # handler for `stop` and `rm` below UNREACHABLE -- so the child was started and never
        # reaped, and I wrongly read that as the owner's no-deletion policy showing through. It
        # is a fixture dispatch defect and nothing about production cessation.
        created = {}
        unavailable = []

        vectors = []

        def engine(argv, **options):
            vectors.append(list(argv))
            if unavailable:
                # LABELLED SIMULATION (06A): the engine cannot be asked at all, as a missing daemon socket.
                raise OSError("selected unavailable engine")
            answer = original_engine(argv, **options)
            launching = None
            if argv[1] == "create" and "--entrypoint" not in argv:
                # INERT: recorded, nothing started.
                created[answer["stdout"].strip() or argv[-1]] = list(argv)
            elif argv[1] == "start" and argv[-1] in created:
                # THE ACTIVATION of an exact created runtime, once: the composition is popped, so
                # a replayed start finds nothing and launches nothing.
                started_id = argv[-1]
                launching = created.pop(argv[-1])
            elif argv[1] == "run" and "--entrypoint" not in argv:
                started_id = answer["stdout"].strip()
                # THE IMMEDIATE ACTIVATION, kept for the paths that still compose it.
                launching = list(argv)
            if launching is not None:
                argv = launching
                started = [live[0].started[-1]["execution_attempt_id"]]
                admitted = integration_capacity_of(held.job, live[0].started[-1]["intent"]["orchestration_id"])
                phases = {one["phase"]: one for one in admitted["members"]}
                self.assertEqual(phases["prepare"]["state"], "admitted")
                self.assertEqual(phases["apply"]["state"], "planned")
                self.assertIsNone(held.control.operation_record("offer.issue:" + phases["apply"]["execution_offer_id"]))
                self.assertEqual(phases["prepare"]["participant"], phases["apply"]["participant"])
                mounts = {}
                for index, arg in enumerate(argv[:-1]):
                    if arg == "--mount":
                        parts = dict(part.split("=", 1) for part in argv[index + 1].split(",") if "=" in part)
                        mounts[parts["target"]] = parts["source"]
                if cancelled is not None:
                    # LABELLED SIMULATION at the engine boundary (06A): a
                    # preparation container that runs and never answers, so
                    # the Run is cancelled while it is still preparing.
                    return answer
                if over is not None:
                    # LABELLED SIMULATION at the engine boundary (05R): a
                    # preparation container that fills its delivered temp
                    # space and never answers. No body runs; the bytes are real.
                    runaways.append((started_id, mounts["/scratch"]))
                    os.mkdir(os.path.join(mounts["/scratch"], "runaway"))
                    with open(os.path.join(mounts["/scratch"], "runaway", "big"), "wb") as stream:
                        stream.write(os.urandom(1 << 20))
                    return answer
                code = r"""
import functools, json, os, sys
sys.path.insert(0, sys.argv[1])
import baton_worker, reconciliation_entry
mounts = json.loads(sys.argv[2])
baton_worker.INPUT_ROOT = mounts['/input']
baton_worker.OUTPUT_ROOT = mounts['/output']
reconciliation_entry.PreparationAgent = functools.partial(
    reconciliation_entry.PreparationAgent, input_root=mounts['/input/source'],
    output_root=mounts['/output'], scratch=sys.argv[3])
from pathlib import Path
launch = next((target, source) for target, source in mounts.items() if target.endswith('launch.json'))
command = next(source for target, source in mounts.items() if target.endswith('/command'))
event = next(source for target, source in mounts.items() if target.endswith('/events'))
sys.exit(reconciliation_entry.main(place=launch[1], command_root=command, event_root=event))
"""
                log = tempfile.TemporaryFile()
                outputs.append(log)
                processes.append(subprocess.Popen(
                    [sys.executable, "-c", code, str(WORKER), json.dumps(mounts),
                     os.path.join(case.root, "preparation-scratch")],
                    stdout=log, stderr=log))
                if uncertain and not uncertainty:
                    # THE COMMITTED START WITH AN UNCERTAIN ADAPTER OUTCOME.
                    # `attempts.request_runtime_start` commits its signed
                    # `runtime.start` operation and ONLY THEN calls the
                    # adapter, so this is the window the journal exists for: a
                    # real runtime is now running and the caller never learned
                    # its answer. Raising here rather than before the process
                    # starts is the whole point -- an adapter that never ran is
                    # not uncertain, it is simply not started.
                    uncertainty.append(
                        attempt_runtime_of(held.control, started[-1]))
                    raise RuntimeError("selected uncertain adapter outcome")
            if argv[1] in ("stop", "rm"):
                # `rm` IS THE FAILED-START DESTROY, and the fixture honours it
                # for the same reason it honours `stop`: a destroy that left
                # this deployment's own worker running would be a removal
                # proved only against a record. `stop` follows the ordinary
                # answered ending, so the process is already exiting; `rm`
                # follows a failed start, where nothing asked it to stop.
                # 06A: and `stop` is Docker's SIGTERM, so a cancelled Run's
                # worker that never answered is stopped by it too.
                for process in processes:
                    if process.poll() is None:
                        process.terminate()
                    process.wait(timeout=10)
            return answer
        runtime.engine_run = engine
        held_runtime = [runtime]
        failures = []
        # THE UNBOUND CLASS METHOD, not a bound one. Review claim170764 found
        # the defect I could not: binding this to the preparation that happened
        # to exist when the tracer was installed made `traced` ignore its own
        # `instance` and keep driving the RETIRED object after a restart -- so
        # the sweep operated on a closed Authority and JobStore, and adoption
        # was written to an object the loop no longer inspected. There is no
        # evidence that disposing one Authority closes an independent
        # successor; that was my misreading of my own bug.
        original_admit = type(preparation).admit
        # Class-level hook because ManagedPreparation deliberately has slots.
        def traced(instance, *args):
            if not orchestrating:
                orchestrating.append("integration:" + args[1]["attempt_id"])
            try:
                return original_admit(instance, *args)
            except BaseException as failure:
                failures.append(repr(failure))
                raise
        from tools import integration_worker
        import contextlib
        trap = TheCoordinatorHostNeverPrepares()
        trap.setUp()
        target_before = pathlib.Path(case.source, "harness.py").read_bytes()
        target_revision = deployment.authority.canonical_target()
        target_tree = case.vcs("status", "--porcelain")
        cut_reached, recovered_cuts, reopened, owed_restart = [], [], [], []
        orchestrating, witnessed = [], []
        owed_perturb, refused, denials = [], [], []
        uncertainty = []
        self.preparing = preparation.started
        child_admits, child_deliveries = [], []
        from tools import single_worker
        from baton_v12.job_manager.scheduler import allocation_of
        original_worker_admit = single_worker._SingleWorker.admit
        original_delivery = single_worker._SingleWorker.delivered

        def ordinary_admit(worker, perform, stage, inputs):
            child_admits.append(stage["attempt_id"])
            answer = original_worker_admit(worker, perform, stage, inputs)
            self.assertIsNone(worker.expected_offer)
            with self.assertRaisesRegex(ContractRefusal, "outside its one admission"):
                original_delivery(worker, {})
            return answer

        def ordinary_delivery(worker, issued):
            child_deliveries.append(issued["runtime_attempt_id"])
            self.assertIsNotNone(worker.expected_offer)
            for member in ("offer_id", "runtime_attempt_id", "work_id", "participant"):
                with self.assertRaisesRegex(ContractRefusal, "does not match"):
                    original_delivery(worker, dict(issued, **{member: "different"}))
            return original_delivery(worker, issued)

        with contextlib.ExitStack() as stack:
            # This fixture stops at the accepted preparation boundary. The
            # group3 callback runs after this patch and exercises continuation.
            stack.enter_context(mock.patch.object(stage_execution.PreparationRuntime, "parent_ready", return_value=False))
            stack.enter_context(mock.patch.object(single_worker._SingleWorker, "admit", ordinary_admit))
            stack.enter_context(mock.patch.object(single_worker._SingleWorker, "delivered", ordinary_delivery))
            stack.enter_context(mock.patch.object(integration_worker, "ChildAcceptance", side_effect=AssertionError("duplicate acceptance reached")))
            stack.enter_context(mock.patch.object(integration_worker.ManagedPreparation, "admit", traced))
            stack.enter_context(trap.trapped())
            # Prove the trap itself before trusting its silence in the run.
            with self.assertRaisesRegex(AssertionError, "coordinator-host preparation"):
                stage_execution._git_run(["git", "merge", "forbidden"])
            trap.reached.clear()
            if cut is not None:
                owner, method = self.interruption(cut)
                original = getattr(owner, method)
                def interrupted(*args, **kwargs):
                    # A CALL BEFORE THE PREPARATION HAS EVEN BEEN ASKED FOR
                    # IS NOT THE PREPARATION'S. `record_attempt` and friends
                    # are reached on ordinary paths too, and a cut that fired
                    # there would witness nothing and then be silently counted
                    # as reached -- which is how the first form of this ended
                    # up asserting an empty witness against a real position.
                    if (not cut_reached and orchestrating
                            and self.interrupts(cut, args, kwargs)):
                        cut_reached.append(cut)
                        # A WITNESS THAT RAISES MUST NOT VANISH. Measured:
                        # an exception here is absorbed by the sweep as an
                        # ordinary refusal, `cut_reached` stays filled, and the
                        # position silently stops being checked -- which is the
                        # failure mode review claim170764 warned about in its
                        # own register probe. So it is recorded either way.
                        try:
                            witnessed.append(
                                self.witness(held, orchestrating[0]))
                        except BaseException as why:
                            witnessed.append(("witness-failed", repr(why)))
                        if cut == "unexpected-decide":
                            recovered_cuts.append(kwargs["orchestration_id"])
                            if obstruct:
                                from baton_v12.authority.identity import V12
                                deployment.authority.create_work(kwargs["execution_work_id"], kwargs["execution_route"], operation_id="fixture-existing-child", contract=V12)
                            raise RuntimeError("selected unexpected pre-intent fault")
                        # THE RESTART IS OWED, NOT PERFORMED HERE. Closing
                        # the composition inside the cut tears the stores out
                        # from under the sweep that is still unwinding, and
                        # measured, that is exactly what happens: "Cannot
                        # operate on a closed database" from
                        # `_Serving.account`, several frames above. A process
                        # that died does not finish its own stack, so the
                        # restart is taken once this sweep has fully returned.
                        if restart:
                            owed_restart.append(cut)
                        if perturb:
                            owed_perturb.append(perturb)
                        raise ContractRefusal("refused", "precondition", "selected interruption before " + cut)
                    return original(*args, **kwargs)
                stack.enter_context(mock.patch.object(owner, method, interrupted))
            if undelivered is not None:
                return self.refused_delivery(stack, held, lambda: sweep(held.job, held.composed, now=fixtures.NOW),
                                             lambda: self.reopen(case, held, held_runtime, engine, live), undelivered)
            if over is not None:
                return self.ended_over_temp_space(
                    stack, case, held, runaways, lambda: sweep(held.job, held.composed, now=fixtures.NOW),
                    lambda: self.reopen(case, held, held_runtime, engine, live), orchestrating, failures, over,
                    target_before, target_revision, target_tree)
            if cancelled is not None:
                return cancelled(held, case, lambda: sweep(held.job, held.composed, now=fixtures.NOW),
                                 lambda: self.reopen(case, held, held_runtime, engine, live),
                                 orchestrating, vectors, unavailable, target_before, target_revision, target_tree)
            for _ in range(8 if obstruct else 150):
                try:
                    last = sweep(held.job, held.composed, now=fixtures.NOW)
                except RuntimeError as failure:
                    if str(failure) == "selected uncertain adapter outcome":
                        # NOT `continue`. Review claim172346 caught that
                        # skipping the rest of the body skipped the owed
                        # restart too, so `uncertain` could never be combined
                        # with one. The fault is recorded and the loop body
                        # runs on, which is what a real sweep would do.
                        last = {"uncertain": True}
                        if restart:
                            owed_restart.append("uncertain")
                    elif str(failure) != "selected unexpected pre-intent fault":
                        raise
                    else:
                        last = {"interrupted": True}
                        capacity = integration_capacity_of(held.job, recovered_cuts[0])
                        self.assertEqual(allocation_of(held.job, capacity["root"]["root_assignment_id"])["allocation_state"], "recovery-required")
                if owed_perturb:
                    # A CHANGED IDENTITY IS REFUSED BEFORE ANY NEW EFFECT.
                    # The committed intent is authoritative once it exists, so
                    # a sweep whose operands disagree with it must refuse
                    # rather than reconcile -- and must do so before creating,
                    # offering or starting anything. The perturbation lasts one
                    # sweep; what it must not do is leave a trace.
                    owed_perturb.clear()
                    before = self.witness(held, orchestrating[0])
                    # PATCHED ON THE INSTANCE. `_operands` is a slot holding
                    # the resolver this deployment composed, not a method on
                    # the class -- patching the class replaces a member
                    # descriptor and the call fails before reaching any guard.
                    # THE SWEEP ABSORBS THE REFUSAL, so it is observed where
                    # it is actually recorded rather than around `sweep`.
                    # Measured: `assertRaises(ContractRefusal)` around the
                    # sweep never fires -- the delegation records the refused
                    # admit and carries on, which is the ordinary behaviour
                    # this deferral relies on.
                    seen = len(failures)
                    with self.disagreeing(preparation, perturb):
                        sweep(held.job, held.composed, now=fixtures.NOW)
                    # AND IT MUST BE THE IDENTITY REFUSAL, not the ordinary
                    # deferral. Measured: `failures` collects every admit
                    # exception including the nondurable "this admit stays
                    # owed" one that fires on every sweep, so counting
                    # failures accepted a sweep that advanced normally.
                    self.assertGreater(len(failures), seen)
                    self.assertNotIn("stays owed", failures[-1],
                                     "this is the ordinary deferral, not a "
                                     "refusal of the changed identity")
                    refused.append(perturb)
                    denials.append(failures[-1])
                    self.assertEqual(self.witness(held, orchestrating[0]),
                                     before, "a refused sweep changed state")
                if owed_restart:
                    # THE STORES AND THE COMPOSITION GO AWAY, not just the
                    # local worker cache. Group1's accepted restart is
                    # `runtime.close()`, which keeps both durable handles and
                    # the whole composed deployment alive; that proves a cache
                    # miss recovers, not that a PROCESS does. Here the
                    # composition is closed and rebuilt from the same durable
                    # files, so whatever the next sweep knows, it read back
                    # from an owner.
                    owed_restart.clear()
                    preparation = self.reopen(case, held, held_runtime,
                                              engine, live)
                    reopened.append(preparation)
                    deployment = held.composed.deployment
                    runtime = preparation._runtime
                if preparation.adopted:
                    break
                time.sleep(0.01)
        if restart and not uncertain:
            self.assertEqual(len(reopened), 1)
            preparation = reopened[0]
            self.assertTrue(preparation.adopted, failures[-3:])
        if uncertain:
            # BEFORE the ordinary finish, which asserts an adoption this case
            # deliberately never reaches.
            # THE RESTART, WHEN ONE WAS ASKED FOR, IS PROVED HERE. Measured:
            # without this the failed-start restart case passed with the
            # reopen removed, so it discriminated nothing about restarting.
            if restart:
                self.assertEqual(len(reopened), 1, "no restart was taken")
                preparation = reopened[0]
            self.last_failed_start_sweep = last
            return self.ended_after_failed_start(
                held, preparation, processes, uncertainty, orchestrating[0],
                target_before, target_revision, target_tree, case)
        if obstruct:
            self.assertFalse(preparation.adopted)
            self.assertEqual(processes, [])
            self.assertIn("preparation Work already exists", failures[-1])
            self.assertIsNone(held.job.operation_record("integration-capacity.recover-pre-intent:" + recovered_cuts[0]))
            capacity = integration_capacity_of(held.job, recovered_cuts[0])
            self.assertEqual(allocation_of(held.job, capacity["root"]["root_assignment_id"])["allocation_state"], "recovery-required")
            return
        for log in outputs:
            log.seek(0)
        logs = [log.read().decode(errors="replace") for log in outputs]
        self.assertTrue(preparation.adopted, (failures[:3], failures[-1:], logs, last))
        self.assertEqual(len(processes), 1)
        self.assertEqual(len(child_admits), 1)
        self.assertEqual(child_deliveries, child_admits)
        self.assertEqual(processes[0].returncode, 0)
        self.assertEqual(trap.reached, [])
        self.assertEqual(refused, [] if perturb is None else [perturb])
        if perturb is not None:
            self.assertIn(self.DENIAL[perturb], denials[0],
                          f"the refusal does not name {perturb}: {denials[0]}")
        self.assertEqual(cut_reached, [] if cut is None else [cut])
        # AND THE CUT LANDED WHERE ITS NAME SAYS. Measured before this: moving
        # the `intake` cut onto the freeze owner left every case green, because
        # "interrupt one step and recover" is true of every step on this path.
        # A case that cannot tell its own position from its neighbour's is not
        # evidence for that position, so each cut states the COMMITTED PREFIX
        # and the ABSENT SUFFIX that are true only there, read from the public
        # owners at the instant of interruption.
        self.assertEqual(witnessed, [] if cut is None else [self.POSITION[cut]],
                         f"{cut} did not interrupt where its name claims")
        self.assertEqual(pathlib.Path(case.source, "harness.py").read_bytes(), target_before)
        self.assertEqual(deployment.authority.canonical_target(), target_revision)
        self.assertEqual(case.vcs("status", "--porcelain"), target_tree)
        [orchestration] = preparation.adopted
        capacity = integration_capacity_of(held.job, orchestration)
        self.assertEqual(capacity["root"]["lifecycle"], "open")
        if cut == "unexpected-decide":
            self.assertEqual(allocation_of(held.job, capacity["root"]["root_assignment_id"])["allocation_state"], "recovery-required")
            self.assertIsNotNone(held.job.operation_record("integration-capacity.recover-pre-intent:" + orchestration))
        members = {one["phase"]: one for one in capacity["members"]}
        self.assertEqual(members["prepare"]["state"], "ended")
        self.assertEqual(members["apply"]["state"], "planned")
        state = attempt_runtime_of(held.control, members["prepare"]["execution_attempt_id"])
        self.assertEqual(state["execution_runtime"], "destroyed")
        self.assertEqual(state["cleanup"], "retained")
        original_result = preparation.adopted[orchestration]
        preparation.adopted.clear()
        runtime.close()  # Lose the local worker cache; durable owners remain.
        with trap.trapped(), mock.patch.object(stage_execution.PreparationRuntime, "parent_ready", return_value=False):
            for _ in range(3):
                sweep(held.job, held.composed, now=fixtures.NOW)
        self.assertEqual(preparation.adopted[orchestration], original_result)
        self.assertEqual(len(processes), 1)
        self.assertEqual(case.states(held.job, held.composed)["integration"], "queued")
        self.assertIsNone(deployment.authority.slot_holder("baton.integrator"))
        if completed is not None:
            completed(case, held, original_result)
        print(json.dumps({"proof": "ordinary-managed-preparation", "cut": cut,
                          "fixture_processes": len(processes),
                          "worker_exit": processes[0].returncode,
                          "request_digest": original_result["request_digest"],
                          "harness_digest": original_result["harness_digest"],
                          "candidate_digest": original_result["candidate"]["content_digest"],
                          "runtime": state["execution_runtime"], "cleanup": state["cleanup"],
                          "root": capacity["root"]["lifecycle"], "apply": members["apply"]["state"],
                          "parent": "queued-unclaimed", "cache_recovery": "same-adoption",
                          "host_trap": "proved-and-unreached"}, sort_keys=True))
