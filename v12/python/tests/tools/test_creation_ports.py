"""W361912 — the deployment derivation, against a REAL deployment document.

WHY THIS SUITE EXISTS SEPARATELY FROM `test_creation`. Those cases drive the
operation with a stand-in derivation, which proves the operation. This one
proves the DERIVATION: that the four facts an operator must not be asked for
can really be read off a document `stage_execution.held_configuration` owns,
and -- the part that matters -- that a Job resolved from them is one the
scheduler's own rule says the configured workers can serve.

THAT ROUND TRIP IS THE WHOLE CLAIM. `_disagreements` compares a worker's
`launch_role`, its manifest Work, its profile name and digest, the Job-scoped
projection of its input manifest and its policy digest against the stage and
the Job. A derivation that got any one of them wrong would produce a
configuration that validates cleanly and whose stages no worker can ever be
selected for, which is the failure the pilot recorded. So the cases below
derive, resolve, and then ask `servable_workers` -- the scheduler's function,
not a restatement of it.

The fixture is `tests.tools.test_stage_execution.StageCase`'s own document,
reused rather than rebuilt for the reason that suite gives: the launch
document's rules have one owner, and a test that hand-rolled a second valid
document would be asserting against its own idea of one.
"""

import json
import unittest

from baton_v12.contracts.manifest import job_input_identity
from baton_v12.job_manager import templates

from tools import stage_execution
from tools.creation_ports import BindingRefusal, DeploymentDerivation

from tests.tools.test_stage_execution import StageCase

TASK_WORK_SCOPE = ("v12/python/src/baton_v12/job_manager/creation.py",)


class _Derivation(DeploymentDerivation):
    """The real port over a document this case holds rather than a file.

    EVERYTHING BELOW `configuration` IS THE PRODUCT'S. `held` still runs
    `stage_execution.held_configuration`, and `derived` still reads only what
    that owner answered -- so what is substituted here is where the bytes come
    from and nothing about how they are proved.
    """

    def __init__(self, document, *, checkout=None, **named):
        super().__init__("/unused", **named)
        self._document = document
        self._checkout = checkout

    def configuration(self):
        return self._document

    def held(self):
        return stage_execution.held_configuration(self._document,
                                                  checkout=self._checkout)


class DerivationCase(StageCase):

    def derivation(self, document=None, **named):
        return _Derivation(self.document() if document is None else document,
                           checkout=self.checkout, **named)

    def refused(self, document=None, **named):
        with self.assertRaises(BindingRefusal) as caught:
            self.derivation(document, **named).derived()
        return str(caught.exception)


class TheFourDerivedFacts(DerivationCase):

    def test_each_one_is_the_configured_workers_own(self):
        held = self.derivation().derived()
        given = stage_execution.held_configuration(self.document(),
                                                   checkout=self.checkout)
        producer = next(one for one in given["workers"]
                        if one["role"] == "implementation")
        self.assertEqual(
            held["work_id"],
            producer["deployment"]["input_manifest"]["work_ref"]["work_id"])
        self.assertEqual(
            held["input_digest"],
            job_input_identity(producer["deployment"]["input_manifest"],
                               what="a configured worker's input"))
        self.assertEqual(held["policy_digest"],
                         producer["deployment"]["policy_digest"])
        self.assertEqual(sorted(held["profiles"]),
                         ["implementation", "review"])
        for kind in ("implementation", "review"):
            worker = next(one for one in given["workers"]
                          if one["role"] == kind)
            self.assertEqual(
                held["profiles"][kind],
                {"profile_name": worker["deployment"]["profile_name"],
                 "profile_digest": worker["deployment"]["profile_digest"],
                 "resource_bounds": {"cpu_millis": 2000, "memory_bytes": 4 * 1024**3}})

    def test_the_integration_role_is_not_derived_for_a_two_stage_template(
            self):
        """ONLY THE LANES THIS CREATION NEEDS.

        This deployment configures an integration worker too. A port that
        derived every configured role would have to agree with it about a
        stage the implementation-review template does not carry.
        """
        held = self.derivation().derived()
        self.assertNotIn("integration", held["profiles"])

    def test_a_malformed_deployment_document_refuses_through_its_owner(self):
        """THE OWNER'S REFUSAL, not a second validator here.

        `held_configuration` is what proves a deployment document, and a port
        that pre-checked it would be a copy of that rule.
        """
        from baton_v12.contracts import ContractRefusal

        document = self.document()
        del document["workers"]
        with self.assertRaises(ContractRefusal):
            self.derivation(document).derived()


class TheOwnerRefusesIncoherenceBeforeThePortSeesIt(DerivationCase):
    """WHERE THE DISAGREEMENT REFUSALS ACTUALLY LIVE, measured.

    I wrote the port's `_agreed` check expecting to drive it with a document
    whose review worker disagreed about the policy or the Work. It cannot be
    driven that way, and the reason is better than the test I meant to write:
    `stage_execution.held_configuration` ALREADY refuses such a document, so a
    port reading its answer never sees one. These cases record that, because
    an unreachable refusal somebody believes is load-bearing is worse than one
    whose owner is named.
    """

    def owner_refuses(self, document):
        from baton_v12.contracts import ContractRefusal

        with self.assertRaises(ContractRefusal) as caught:
            stage_execution.held_configuration(document,
                                               checkout=self.checkout)
        return caught.exception.message

    def test_a_worker_whose_policy_disagrees_with_its_manifest_is_refused(
            self):
        document = self.document()
        for one in document["workers"]:
            if one["role"] == "review":
                one["deployment"]["policy_digest"] = "sha256:" + "9" * 64
        self.assertIn("another policy", self.owner_refuses(document))

    def test_a_worker_whose_manifest_was_edited_is_refused(self):
        document = self.document()
        for one in document["workers"]:
            if one["role"] == "review":
                one["deployment"]["input_manifest"]["work_ref"]["work_id"] = \
                    "0000000a-W9"
        self.assertIn("does not identify itself",
                      self.owner_refuses(document))

    def test_a_deployment_missing_a_role_is_held_and_creation_names_it(self):
        """OWNER RULING 2026-12-15: no constraint on the roles a pool holds.

        A pool without a reviewer is a valid configuration; the owner holds
        it. What refuses is creating a Job whose stage no worker can serve,
        and that refusal names the missing role and the line that adds it
        (implementation choice (04S), pending owner confirmation).
        """
        document = self.document()
        document["workers"] = [one for one in document["workers"]
                               if one["role"] != "review"]
        held = stage_execution.held_configuration(document,
                                                  checkout=self.checkout)
        self.assertNotIn("review", {one["role"] for one in held["workers"]})
        message = self.refused(document)
        # 084L3 (owner Round 12): no role is required either -- what refuses is a Run no worker set can serve.
        self.assertIn("no configured worker can take", message)
        self.assertIn("pool add-worker", message)
        self.assertIn("nothing was created", message)


class TheDerivationsOwnRefusals(DerivationCase):
    """And the port's checks, driven against what an owner may answer.

    `held_configuration` refuses the document-level incoherence above, and it
    does NOT decide that two workers of one role must carry one profile -- so
    that is the port's own rule and this is where it is driven.

    EVERY WORKER HERE IS A REAL OWNED ONE with one member moved. A hand-made
    minimal manifest does not survive `job_input_identity`, which validates
    against the frozen schema -- so these start from the fixture's own owned
    document and change exactly the fact under test.
    """

    def owned(self):
        return stage_execution.held_configuration(self.document(),
                                                  checkout=self.checkout)

    def port(self, workers, **named):
        class _Answered(DeploymentDerivation):
            def held(self):
                return {"workers": workers}

        return _Answered("/unused", **named)

    def of(self, role, **moved):
        worker = next(one for one in self.owned()["workers"]
                      if one["role"] == role)
        return {"worker_id": worker["worker_id"], "role": role,
                "deployment": dict(worker["deployment"], **moved)}

    def refused(self, workers, **named):
        with self.assertRaises(BindingRefusal) as caught:
            self.port(workers, **named).derived()
        return str(caught.exception)

    def test_two_workers_of_one_role_with_two_profiles_refuse(self):
        second = self.of("review", profile_digest="sha256:" + "7" * 64)
        second["worker_id"] = "review-worker-2"
        message = self.refused([self.of("implementation"),
                                self.of("review"), second])
        self.assertIn("different runtime profiles", message)
        self.assertIn("will not choose", message)

    def test_lanes_disagreeing_about_the_policy_refuse(self):
        message = self.refused([
            self.of("implementation"),
            self.of("review", policy_digest="sha256:" + "9" * 64)])
        self.assertIn("the submitted policy", message)
        self.assertIn("will not choose", message)

    def test_a_missing_lane_refuses_naming_it(self):
        # 084L3 (owner Round 12): no role is missing -- a lone worker cannot review its own production, so the Run
        # is refused with each worker's reason and the command that adds another.
        message = self.refused([self.of("implementation")])
        self.assertIn("no configured worker can take the implementation stage", message)
        self.assertIn("its other stages have no eligible worker independent of it", message)
        self.assertIn("pool add-worker", message)
        self.assertIn("nothing was created", message)
        message = self.refused([self.of("integration")])
        self.assertIn("configures no worker that takes template stages", message)
        self.assertIn("would never run", message)

    def test_only_the_requested_lanes_have_to_agree(self):
        """AN INTEGRATION WORKER ON ANOTHER PROFILE IS NOT A DISAGREEMENT.

        The template says which stages a Job owes, so a role this creation
        does not need is not asked to agree about anything.
        """
        held = self.port([
            self.of("implementation"), self.of("review"),
            self.of("integration", policy_digest="sha256:" + "8" * 64,
                    profile_digest="sha256:" + "4" * 64)]).derived()
        self.assertEqual(sorted(held["profiles"]),
                         ["implementation", "review"])
        self.assertEqual(
            held["policy_digest"],
            self.of("implementation")["deployment"]["policy_digest"])

    def test_creation_takes_each_stage_by_the_one_eligibility(self):
        """084L (owner Round 12, 2026-12-22): creation reads `scheduler.eligible` through `scheduler.eligible_among`;
        a configured role restricts nothing within its lane, so a design-role worker, an implementation-role one or a
        worker with no role each hold design-code/2's one producer binding. A worker is never its own reviewer."""
        design = dict(self.of("implementation"), worker_id="design-worker", role="design")
        stage = dict(self.of("implementation"), worker_id="stage-worker", role=None)
        kinds = ("design", "implementation", "review")
        for pool in ([design, self.of("review")], [self.of("implementation"), self.of("review")],
                     [design, self.of("implementation"), self.of("review")], [stage, self.of("review")]):
            with self.subTest(workers=[one["worker_id"] for one in pool]):
                self.assertEqual(sorted(self.port(pool, kinds=kinds).derived()["profiles"]),
                                 ["design", "implementation", "review"])
        message = self.refused([stage], kinds=kinds)
        self.assertIn("no configured worker can take the design stage of this Run (its binding: design, "
                      "implementation): stage-worker -- once it takes 'design', no binding set runs every stage", message)

    def test_discovery_reads_the_one_eligibility(self):
        """084L (review r2 EDGE): `served_templates` asks `scheduler.eligible` -- a lone stage worker cannot also be
        reviewed independently, so it serves no template; beside a reviewer it serves what an implementer would."""
        from tools.creation_ports import served_templates
        stage = dict(self.of("implementation"), worker_id="stage-worker", role=None)
        self.assertEqual(served_templates([stage]), [])
        self.assertTrue(set(served_templates([self.of("implementation"), self.of("review")]))
                        <= set(served_templates([stage, self.of("review")])))

    def test_the_lanes_a_port_derives_are_an_operand(self):
        held = self.port([self.of("implementation")],
                         kinds=("implementation",)).derived()
        self.assertEqual(sorted(held["profiles"]), ["implementation"])


class TheDerivedJobIsServable(DerivationCase):
    """The round trip: derive, resolve, and ask the scheduler's own rule."""

    def resolved(self, held):
        return templates.resolve(
            {"schema": templates.REQUEST_SCHEMA,
             "task": {"job_id": "job-w361912-servable",
                      "work_id": held["work_id"],
                      "statement": "one bounded creation"},
             "source": {"input_digest": held["input_digest"],
                        "policy_digest": held["policy_digest"]},
             "scope": {"work": list(TASK_WORK_SCOPE), "tests": []},
             "acceptance": ["the derived Job is servable"]},
            configuration={"schema": templates.CONFIGURATION_SCHEMA,
                           "profiles": held["profiles"]})

    def binding_for(self, job_id, held, document):
        """The binding this deployment would publish for a created Job.

        Composed here the way `bootstrap._compose` emits one, because what is
        being tested is the DERIVATION against the selector -- installing an
        instance to obtain the same five members would be testing `bootstrap`.
        """
        producer = next(one for one in document["workers"]
                        if one["role"] == "implementation")
        return {"job_id": job_id, "job_work_id": held["work_id"],
                "review_work_id": held["work_id"],
                "line_declared_base": document["line_declared_base"],
                "canonical_target_id": document["canonical_target_id"],
                "source_worker_id": producer["worker_id"]}

    def test_every_resolved_stage_is_servable_by_a_configured_worker(self):
        document = self.document()
        held = self.derivation(document).derived()
        resolution = self.resolved(held)
        entry = resolution["submission"]["jobs"][0]
        given = stage_execution.held_configuration(document,
                                                   checkout=self.checkout)
        binding = self.binding_for(entry["job_id"], held, document)
        for stage in entry["stages"]:
            with self.subTest(kind=stage["kind"]):
                compatible = stage_execution.servable_workers(
                    given, binding, dict(stage, job_id=entry["job_id"]),
                    entry)
                self.assertTrue(compatible)
                self.assertEqual(
                    [one["role"] for one in compatible], [stage["kind"]],
                    "a stage is served by a worker of its own lane")

    def test_one_wrong_derived_digest_makes_every_stage_unservable(self):
        """THE CONTROL CASE, so the pass above is not a coincidence.

        This is the pilot's failure in one assertion: a Job whose input
        digest an operator typed differently from the installed worker's
        validates cleanly and can never be selected.
        """
        document = self.document()
        held = dict(self.derivation(document).derived(),
                    input_digest="sha256:" + "0" * 64)
        resolution = self.resolved(held)
        entry = resolution["submission"]["jobs"][0]
        given = stage_execution.held_configuration(document,
                                                   checkout=self.checkout)
        binding = self.binding_for(entry["job_id"], held, document)
        from baton_v12.contracts import ContractRefusal

        for stage in entry["stages"]:
            with self.subTest(kind=stage["kind"]):
                with self.assertRaises(ContractRefusal) as caught:
                    stage_execution.servable_workers(
                        given, binding, dict(stage, job_id=entry["job_id"]),
                        entry)
                self.assertIn("the submitted input",
                              caught.exception.message)

    def test_a_wrong_derived_profile_makes_that_stage_unservable(self):
        document = self.document()
        held = self.derivation(document).derived()
        held["profiles"]["review"] = dict(held["profiles"]["review"],
                                          profile_digest="sha256:" + "6" * 64)
        resolution = self.resolved(held)
        entry = resolution["submission"]["jobs"][0]
        given = stage_execution.held_configuration(document,
                                                   checkout=self.checkout)
        binding = self.binding_for(entry["job_id"], held, document)
        from baton_v12.contracts import ContractRefusal

        review = next(one for one in entry["stages"]
                      if one["kind"] == "review")
        with self.assertRaises(ContractRefusal) as caught:
            stage_execution.servable_workers(
                given, binding, dict(review, job_id=entry["job_id"]), entry)
        self.assertIn("the workload profile digest", caught.exception.message)
        # AND THE IMPLEMENTATION STAGE IS UNAFFECTED, which is what makes the
        # per-stage derivation worth having.
        implementation = next(one for one in entry["stages"]
                              if one["kind"] == "implementation")
        self.assertTrue(stage_execution.servable_workers(
            given, binding, dict(implementation, job_id=entry["job_id"]),
            entry))


class TheRequestedTaskDoesNotReachTheWorker(DerivationCase):
    """R3, REPRODUCED. The reviewer's inference is correct and it is load-
    bearing: a created Job executes the task the DEPLOYMENT installed, not
    the one the request stated.

    review-2026-10-26T19-22-51Z: "selecting a new task may still execute the
    previously installed task. No execution reproduction of that inference is
    claimed." These cases claim it, from the owning code, and name why it is
    a specification gap rather than a bug in this candidate.

    THE MECHANISM, IN THREE OWNED FACTS.

      1. `single_worker._task_bytes(given["task_document"],
         manifest["human_contract"])` reads the task from the DEPLOYMENT's
         configured `task_document` path, at static preflight, and holds it as
         immutable bytes -- "a change to the configured path afterwards cannot
         change what a later composition publishes".
      2. `stage_execution._Stage.prepare_context` delivers exactly
         `worker.given["task_bytes"]` to the provider.
      3. `contracts.manifest` classifies `human_contract` as JOB INTENT --
         "which task, by content digest" -- so it is INSIDE
         `job_input_identity`, which is what `_disagreements` compares
         against the Job's `input_digest`.

    (1) and (2) mean the worker runs the installed task. (3) means the gap
    cannot be closed by deriving a different `input_digest`: a Job whose
    input identity named the REQUESTED task would be unservable by every
    installed worker. Both halves are asserted below.
    """

    def with_another_task(self, manifest):
        """One real manifest naming a DIFFERENT task, and still a manifest.

        The `human_contract` artifact moves and `manifest_digest` is
        RECOMPUTED by §12's own rule -- the digest over the document without
        that member -- because `job_input_identity` verifies it. Leaving the
        declared digest behind would make these cases about a malformed
        manifest rather than about a different task.
        """
        from baton_v12.contracts import digest as canonical_digest

        held = json.loads(json.dumps(manifest))
        held["human_contract"] = dict(held["human_contract"],
                                      content_digest="sha256:" + "3" * 64)
        held["manifest_digest"] = canonical_digest(
            {name: value for name, value in held.items()
             if name != "manifest_digest"})
        return held

    def test_the_task_bytes_come_from_the_deployment_not_from_any_job(self):
        """FACT 1, from the owner's own signature and docstring."""
        import inspect

        from tools import single_worker

        source = inspect.getsource(single_worker)
        self.assertIn('given["task_bytes"] = _task_bytes('
                      'given["task_document"],', source)
        self.assertIn('manifest["human_contract"])', source)
        # AND NOTHING ABOUT A JOB REACHES THAT READ. `_task_bytes` takes a
        # configured path and a manifest artifact; there is no Job operand.
        held = inspect.signature(single_worker._task_bytes)
        self.assertEqual(list(held.parameters), ["place", "contract"])

    def test_the_provider_is_handed_this_stages_own_bytes(self):
        """FACT 2, AND THE ONE THING THIS WORK CHANGED ABOUT IT.

        The defect was that this read `worker.given["task_bytes"]` -- the
        shared installed configuration -- so every Job a worker served got one
        task. It now asks the worker's own per-stage composition, which
        answers the installed pair for a Job with no own task, so a legacy
        delivery is unchanged and a created Job's is its own.
        """
        import inspect

        source = inspect.getsource(stage_execution)
        self.assertNotIn('task_bytes=worker.given["task_bytes"]', source)
        self.assertIn('worker._given_for(stage)["task_bytes"]', source)
        self.assertIn("task_bytes=held_task", source)

    def test_the_task_is_inside_the_job_input_identity(self):
        """FACT 3, and this is what makes it a specification gap.

        `human_contract` is deliberately NOT projected out: the contracts
        layer classifies it as "which task, by content digest". So a Job
        carrying a different task has a different Job input identity.
        """
        from baton_v12.contracts.manifest import JOB_INPUT_EXCLUDED

        self.assertNotIn("human_contract", JOB_INPUT_EXCLUDED)
        given = stage_execution.held_configuration(self.document(),
                                                   checkout=self.checkout)
        producer = next(one for one in given["workers"]
                        if one["role"] == "implementation")
        manifest = producer["deployment"]["input_manifest"]
        self.assertIn("human_contract", manifest)
        before = job_input_identity(manifest,
                                    what="a configured worker's input")
        moved = self.with_another_task(manifest)
        self.assertNotEqual(
            job_input_identity(moved, what="a configured worker's input"),
            before,
            "a different task is a different Job input identity")

    def test_a_job_naming_the_requested_task_is_unservable(self):
        """THE CONSEQUENCE, driven through the scheduler's own rule.

        If a creation derived an input identity that reflected the REQUESTED
        task rather than the installed one, every configured worker would
        disagree about "the submitted input" -- so the Job would be admitted,
        bound, and selectable by nobody. That is the same failure mode the
        pilot recorded, reached from the opposite direction.
        """
        from baton_v12.contracts import ContractRefusal

        document = self.document()
        held = self.derivation(document).derived()
        given = stage_execution.held_configuration(document,
                                                   checkout=self.checkout)
        producer = next(one for one in given["workers"]
                        if one["role"] == "implementation")
        moved = self.with_another_task(
            producer["deployment"]["input_manifest"])
        requested = job_input_identity(
            moved, what="a configured worker's input")
        self.assertNotEqual(requested, held["input_digest"])
        resolution = templates.resolve(
            {"schema": templates.REQUEST_SCHEMA,
             "task": {"job_id": "job-w361912-requested-task",
                      "work_id": held["work_id"],
                      "statement": "a task nobody installed"},
             "source": {"input_digest": requested,
                        "policy_digest": held["policy_digest"]},
             "scope": {"work": list(TASK_WORK_SCOPE), "tests": []},
             "acceptance": ["the requested task reaches the worker"]},
            configuration={"schema": templates.CONFIGURATION_SCHEMA,
                           "profiles": held["profiles"]})
        entry = resolution["submission"]["jobs"][0]
        binding = {"job_id": entry["job_id"],
                   "job_work_id": held["work_id"],
                   "review_work_id": held["work_id"],
                   "line_declared_base": document["line_declared_base"],
                   "canonical_target_id": document["canonical_target_id"],
                   "source_worker_id": producer["worker_id"]}
        for one in entry["stages"]:
            with self.subTest(kind=one["kind"]):
                with self.assertRaises(ContractRefusal) as caught:
                    stage_execution.servable_workers(
                        given, binding,
                        dict(one, job_id=entry["job_id"]), entry)
                self.assertIn("the submitted input",
                              caught.exception.message)

    def test_what_the_creation_actually_derives_is_the_installed_task(self):
        """AND SO THE CREATED JOB RUNS THE INSTALLED TASK.

        This is the finding stated as an assertion rather than as prose: the
        input identity a creation derives is the one whose `human_contract`
        is the deployment's configured task document, whatever the request
        said. The statement, the acceptance criteria and the selected work
        scope are retained as provenance in `template_jobs` and reach no
        worker.
        """
        document = self.document()
        held = self.derivation(document).derived()
        given = stage_execution.held_configuration(document,
                                                   checkout=self.checkout)
        producer = next(one for one in given["workers"]
                        if one["role"] == "implementation")
        self.assertEqual(
            held["input_digest"],
            job_input_identity(producer["deployment"]["input_manifest"],
                               what="a configured worker's input"))
        self.assertEqual(
            producer["deployment"]["input_manifest"]["human_contract"],
            next(one for one in given["workers"]
                 if one["role"] == "review")["deployment"]["input_manifest"]
            ["human_contract"],
            "both installed lanes carry the one installed task")


class TwoDistinctTasksOnOnePool(DerivationCase):
    """W363066: each created Job gets its OWN immutable task and identity.

    The parent's R3 established that a created Job executed the task the
    DEPLOYMENT installed, and that deriving a different Job digest alone makes
    the selector refuse -- because `human_contract` is inside
    `job_input_identity` and the manifest and the task move together.

    THESE CASES DRIVE THE COMPOSITION AND THE SCHEDULER'S OWN RULE. Two
    distinct selections over ONE configured pool; the delivered task CONTENT
    is inspected rather than a source string; and the per-Job manifest is the
    one `stage_execution.servable_workers` is asked about.
    """

    def selection(self, job_id, statement, *, acceptance=None, scope=None,
                  version="baton.v12.job-template.implementation-review/1"):
        return {"job_id": job_id, "statement": statement,
                "acceptance": acceptance or [f"{job_id} is accepted"],
                "scope": scope or {"work": list(TASK_WORK_SCOPE),
                                   "tests": []},
                "template_version": version}

    def derived_for(self, selection, document=None):
        return self.derivation(document).derived(selection=selection)

    def test_each_job_receives_its_own_task_content(self):
        """THE DELIVERED CONTENT, not a source string."""
        first = self.derived_for(self.selection(
            "job-one", "Close the first finding."))
        second = self.derived_for(self.selection(
            "job-two", "Close the second finding."))
        one = json.loads(first["task_document"])
        two = json.loads(second["task_document"])
        self.assertEqual(one["task_id"], "job-one")
        self.assertEqual(two["task_id"], "job-two")
        self.assertIn("Close the first finding.", one["instructions"])
        self.assertIn("Close the second finding.", two["instructions"])
        self.assertIn("job-one is accepted", one["instructions"])
        self.assertNotIn("job-two", one["instructions"])
        self.assertNotIn("job-one", two["instructions"])

    def test_the_deployments_own_members_travel_unchanged(self):
        """EXACTLY TWO MEMBERS ARE SUBSTITUTED.

        `verification` is the deployment's command, `source_root` is a
        constant of the contract, and the profile and declared base are the
        source profile's. A composer that moved one of those would be
        choosing a deployment operand for a Job.
        """
        from tools import job_task, single_worker

        given = stage_execution.held_configuration(self.document(),
                                                   checkout=self.checkout)
        producer = next(one for one in given["workers"]
                        if one["role"] == "implementation")
        installed = json.loads(producer["deployment"]["task_bytes"])
        held = json.loads(self.derived_for(self.selection(
            "job-one", "Close the first finding."))["task_document"])
        self.assertEqual(sorted(held), sorted(installed))
        for name in sorted(installed):
            if name in job_task.SUBSTITUTED:
                continue
            self.assertEqual(held[name], installed[name],
                             f"{name} is the deployment's")
        del single_worker

    def test_the_input_identity_names_the_delivered_task(self):
        """THE HALF THAT MAKES IT SERVABLE AT ALL."""
        from tools import job_task

        held = self.derived_for(self.selection("job-one", "A first task."))
        self.assertEqual(
            held["input_digest"],
            job_input_identity(held["input_manifest"],
                               what="a created Job's own input"))
        contract = held["input_manifest"]["human_contract"]
        raw = job_task.delivered_bytes(held["task_document"])
        from baton_v12.contracts import digest_of_bytes

        self.assertEqual(contract["bytes"], len(raw))
        self.assertEqual(contract["content_digest"], digest_of_bytes(raw))

    def test_two_tasks_give_two_identities_and_neither_is_the_installed_one(
            self):
        installed = self.derivation().derived()
        first = self.derived_for(self.selection("job-one", "A first task."))
        second = self.derived_for(self.selection("job-two", "A second task."))
        self.assertNotEqual(first["input_digest"], second["input_digest"])
        self.assertNotEqual(first["input_digest"], installed["input_digest"])
        self.assertNotEqual(second["input_digest"], installed["input_digest"])

    def test_a_job_naming_its_own_verification_is_derived_with_it(self):
        """W321608: the request's verification reaches the composed task and
        its identity; a Job naming none is derived with the installed argv."""
        own = ["python3", "-m", "unittest", "tests.tools.test_creation_ports"]
        verified = self.derived_for(dict(
            self.selection("job-one", "A verified task."), verification=own))
        plain = self.derived_for(self.selection("job-two", "A plain task."))
        same = self.derived_for(self.selection("job-one", "A verified task."))
        installed = json.loads(self.derivation().held()["workers"][0]
                               ["deployment"]["task_bytes"].decode("utf-8"))
        self.assertEqual(json.loads(verified["task_document"])["verification"],
                         own)
        self.assertEqual(json.loads(plain["task_document"])["verification"],
                         installed["verification"])
        self.assertEqual(json.loads(same["task_document"])["verification"],
                         installed["verification"])
        self.assertNotEqual(verified["input_digest"], same["input_digest"])
        self.assertEqual(verified["input_digest"], job_input_identity(
            verified["input_manifest"], what="a created Job's own input"))

    def test_both_stages_of_each_job_are_servable_with_its_own_task(self):
        """THE SCHEDULER'S OWN RULE, asked with the per-Job manifest.

        This is the case the parent's R3 proved impossible before: a Job whose
        input identity names its own task IS servable, because the document
        the worker would serve it under names the same task.
        """
        document = self.document()
        given = stage_execution.held_configuration(document,
                                                   checkout=self.checkout)
        producer = next(one for one in given["workers"]
                        if one["role"] == "implementation")
        for job_id, statement in (("job-one", "A first task."),
                                  ("job-two", "A second task.")):
            held = self.derived_for(self.selection(job_id, statement),
                                    document)
            resolution = templates.resolve(
                {"schema": templates.REQUEST_SCHEMA,
                 "task": {"job_id": job_id, "work_id": held["work_id"],
                          "statement": statement},
                 "source": {"input_digest": held["input_digest"],
                            "policy_digest": held["policy_digest"]},
                 "scope": {"work": list(TASK_WORK_SCOPE), "tests": []},
                 "acceptance": [f"{job_id} is accepted"]},
                configuration={"schema": templates.CONFIGURATION_SCHEMA,
                               "profiles": held["profiles"]})
            entry = resolution["submission"]["jobs"][0]
            binding = {"job_id": job_id, "job_work_id": held["work_id"],
                       "review_work_id": held["work_id"],
                       "line_declared_base": document["line_declared_base"],
                       "canonical_target_id":
                           document["canonical_target_id"],
                       "source_worker_id": producer["worker_id"]}
            for one in entry["stages"]:
                with self.subTest(job=job_id, kind=one["kind"]):
                    compatible = stage_execution.servable_workers(
                        given, binding, dict(one, job_id=job_id), entry,
                        held["task_document"])
                    self.assertTrue(compatible)
                    self.assertEqual([w["role"] for w in compatible],
                                     [one["kind"]])

    def test_a_job_with_no_own_task_still_serves_the_installed_one(self):
        """THE PRESERVED BEHAVIOUR, asserted rather than assumed.

        `servable_workers` with `job_task=None` is every Job that existed
        before this Work: submitted by hand, created earlier, or created
        against a deployment that composes no per-Job task.
        """
        document = self.document()
        held = self.derivation(document).derived()
        given = stage_execution.held_configuration(document,
                                                   checkout=self.checkout)
        producer = next(one for one in given["workers"]
                        if one["role"] == "implementation")
        resolution = templates.resolve(
            {"schema": templates.REQUEST_SCHEMA,
             "task": {"job_id": "job-installed", "work_id": held["work_id"],
                      "statement": "the installed task"},
             "source": {"input_digest": held["input_digest"],
                        "policy_digest": held["policy_digest"]},
             "scope": {"work": list(TASK_WORK_SCOPE), "tests": []},
             "acceptance": ["the installed task runs"]},
            configuration={"schema": templates.CONFIGURATION_SCHEMA,
                           "profiles": held["profiles"]})
        entry = resolution["submission"]["jobs"][0]
        binding = {"job_id": "job-installed",
                   "job_work_id": held["work_id"],
                   "review_work_id": held["work_id"],
                   "line_declared_base": document["line_declared_base"],
                   "canonical_target_id": document["canonical_target_id"],
                   "source_worker_id": producer["worker_id"]}
        for one in entry["stages"]:
            with self.subTest(kind=one["kind"]):
                self.assertTrue(stage_execution.servable_workers(
                    given, binding, dict(one, job_id="job-installed"),
                    entry, None))

    def test_the_composition_is_deterministic(self):
        """ONE SELECTION COMPOSES ONE DOCUMENT, byte for byte.

        `single_worker._proved_task` compares the bytes on disk with the bytes
        this deployment holds on every restart, so two renderings of one
        selection would make that comparison fail on a resumed attempt.
        """
        selection = self.selection("job-one", "A first task.")
        first = self.derived_for(selection)
        second = self.derived_for(selection)
        self.assertEqual(first["task_document"], second["task_document"])
        self.assertEqual(first["input_manifest"], second["input_manifest"])
        self.assertEqual(first["input_digest"], second["input_digest"])

    def test_a_mismatched_or_malformed_selection_refuses(self):
        from baton_v12.contracts import ContractRefusal
        from tools import job_task

        for named in ({"statement": ""}, {"statement": None},
                      {"acceptance": []}, {"acceptance": [None]},
                      {"job_id": ""}, {"template_version": None}):
            held = self.selection("job-one", "A first task.")
            held.update(named)
            with self.subTest(named=sorted(named)):
                with self.assertRaises(ContractRefusal):
                    self.derived_for(held)
        for member in job_task.CALLER_SELECTION:
            held = self.selection("job-one", "A first task.")
            del held[member]
            with self.subTest(missing=member):
                with self.assertRaises(ContractRefusal) as caught:
                    self.derived_for(held)
                self.assertIn("Job id" if member == "job_id" else member, caught.exception.message)

    def test_a_composed_task_the_adapter_would_refuse_is_still_its_refusal(
            self):
        """THE RECEIVING ADAPTER REMAINS THE ONLY VALIDATOR.

        This composer substitutes two members and interprets nothing else, so
        a document the worker's own reader refuses is refused THERE. The case
        asserts the composition does not quietly repair or re-validate the
        vocabulary: a task id the worker's regex rejects is composed, and the
        worker's own reader is what says no.
        """
        import re
        import sys
        from pathlib import Path as _Path

        from tools import job_task

        held = self.derived_for(self.selection(
            "job one with spaces", "A first task."))
        self.assertEqual(json.loads(held["task_document"])["task_id"],
                         "job one with spaces")
        # AND THE WORKER'S OWN RULE IS WHAT REFUSES IT. Read from the
        # adapter's source rather than imported: `claude_agent` imports
        # `source_profiles` as a top-level package the way the container lays
        # it out, and reproducing that layout on `sys.path` for this one
        # assertion would change the whole suite's import environment.
        source = (_Path(stage_execution.__file__).resolve().parents[2]
                  / "worker" / "claude_agent.py").read_text(encoding="utf-8")
        found = re.search(r'^_TASK_ID = re\.compile\(r"([^"]+)"\)',
                          source, re.M)
        self.assertIsNotNone(found, "the adapter's task-id rule moved")
        self.assertIsNone(re.compile(found.group(1))
                          .match("job one with spaces"))
        del sys, job_task


if __name__ == "__main__":
    unittest.main()


class WorkerLocalResourcePolicyIsNotAJobFact(DerivationCase):
    """02O (owner ruling 2026-12-12): workers selected for one Job agree on
    Job facts only. A worker's resource policy is composed from its OWN
    runtime profile, so an older-composition implementer (no CPU/memory caps)
    pairs with a pooled reviewer composed later with caps, and each stage is
    still served under that worker's own manifest and resource bounds."""

    OTHER_RESOURCE_POLICY = "sha256:" + "3" * 64

    def resealed(self, deployment, **moved):
        from baton_v12.contracts import digest

        manifest = dict(deployment["input_manifest"], **moved)
        manifest.pop("manifest_digest")
        manifest["manifest_digest"] = digest(manifest)
        return dict(deployment, input_manifest=manifest)

    def mixed(self, *, review_participant="baton.reviewer", **review_moved):
        document = self.document()
        for worker in document["workers"]:
            if worker["role"] == "implementation":
                # THE OLDER COMPOSITION: no worker resource caps.
                worker["deployment"].pop("resource_bounds", None)
            if worker["role"] == "review":
                worker["deployment"] = self.resealed(
                    worker["deployment"],
                    resource_policy_digest=self.OTHER_RESOURCE_POLICY,
                    **review_moved)
                worker["deployment"]["participant"] = review_participant
                worker["deployment"]["resource_bounds"] = {
                    "cpu_millis": 2000, "memory_bytes": 4 * 1024**3}
        return document

    def selection(self):
        return {"job_id": "job-02o", "statement": "One mixed pool Job.",
                "acceptance": ["job-02o is accepted"],
                "scope": {"work": list(TASK_WORK_SCOPE), "tests": []},
                "template_version":
                    "baton.v12.job-template.implementation-review/1"}

    def test_an_older_implementer_and_a_capped_reviewer_create_one_job(self):
        document = self.mixed()
        held = self.derivation(document).derived(selection=self.selection())
        given = stage_execution.held_configuration(document,
                                                   checkout=self.checkout)
        workers = {one["role"]: one for one in given["workers"]}
        implementer = workers["implementation"]["deployment"]
        reviewer = workers["review"]["deployment"]
        self.assertNotEqual(
            implementer["input_manifest"]["resource_policy_digest"],
            reviewer["input_manifest"]["resource_policy_digest"])
        resolution = templates.resolve(
            {"schema": templates.REQUEST_SCHEMA,
             "task": {"job_id": "job-02o", "work_id": held["work_id"],
                      "statement": "One mixed pool Job."},
             "source": {"input_digest": held["input_digest"],
                        "policy_digest": held["policy_digest"]},
             "scope": {"work": list(TASK_WORK_SCOPE), "tests": []},
             "acceptance": ["job-02o is accepted"]},
            configuration={"schema": templates.CONFIGURATION_SCHEMA,
                           "profiles": held["profiles"]})
        entry = resolution["submission"]["jobs"][0]
        binding = {"job_id": "job-02o", "job_work_id": held["work_id"],
                   "review_work_id": held["work_id"],
                   "line_declared_base": document["line_declared_base"],
                   "canonical_target_id": document["canonical_target_id"],
                   "source_worker_id": workers["implementation"]["worker_id"]}
        for stage in entry["stages"]:
            with self.subTest(kind=stage["kind"]):
                compatible = stage_execution.servable_workers(
                    given, binding, dict(stage, job_id="job-02o"), entry,
                    held["task_document"])
                self.assertEqual([one["role"] for one in compatible],
                                 [stage["kind"]])
                own = workers[stage["kind"]]
                served = stage_execution._served_deployment(
                    given, own, binding, held["task_document"])
                # EACH WORKER RUNS UNDER ITS OWN RESOURCE POLICY AND BOUNDS.
                self.assertEqual(
                    served["input_manifest"]["resource_policy_digest"],
                    own["deployment"]["input_manifest"]
                    ["resource_policy_digest"])
                self.assertEqual(served.get("resource_bounds"),
                                 own["deployment"].get("resource_bounds"))
        self.assertNotIn("resource_bounds", implementer)
        self.assertEqual(reviewer["resource_bounds"]["cpu_millis"], 2000)

    def test_a_mismatch_in_a_real_job_fact_still_refuses(self):
        from baton_v12.contracts import ContractRefusal

        document = self.mixed()
        review = next(one for one in document["workers"]
                      if one["role"] == "review")
        record = dict(review["deployment"]["input_manifest"]["record_binding"],
                      plan_digest="sha256:" + "1" * 64)
        review["deployment"] = self.resealed(review["deployment"],
                                             record_binding=record)
        with self.assertRaises((BindingRefusal, ContractRefusal)) as caught:
            self.derivation(document).derived(selection=self.selection())
        self.assertIn("the submitted input", str(caught.exception))

    def test_a_reviewer_sharing_the_implementers_participant_still_refuses(
            self):
        from baton_v12.contracts import ContractRefusal

        document = self.mixed(review_participant=self.config["participant"])
        with self.assertRaises((BindingRefusal, ContractRefusal)) as caught:
            self.derivation(document).derived(selection=self.selection())
        self.assertIn("participant", str(caught.exception))

    def lane(self, given, bounds_by_reviewer):
        """A pool's review lane: workers that differ ONLY in their bounds.

        The one-worker-per-role launch document refuses two reviewers, so the
        lane is composed on the HELD form a pool deployment answers."""
        review = next(one for one in given["workers"]
                      if one["role"] == "review")
        workers = [one for one in given["workers"] if one["role"] != "review"]
        for index, bounds in enumerate(bounds_by_reviewer):
            worker = dict(review, worker_id=f"review-worker-{index + 1}",
                          deployment=dict(review["deployment"],
                                          resource_bounds=bounds))
            workers.append(worker)
        return dict(given, workers=workers)

    def test_each_worker_in_one_lane_runs_under_its_own_bounds(self):
        small = {"cpu_millis": 2000, "memory_bytes": 4 * 1024**3}
        large = {"cpu_millis": 4000, "memory_bytes": 8 * 1024**3}
        document = self.document()
        given = self.lane(stage_execution.held_configuration(
            document, checkout=self.checkout), [small, large])

        class _Pool(_Derivation):
            def held(inner):
                return given

        held = _Pool(document, checkout=self.checkout).derived(
            selection=self.selection())
        # THE LANE CEILING IS NOT ONE WORKER'S BOUNDS CLAMPED ONTO ANOTHER.
        self.assertEqual(held["profiles"]["review"]["resource_bounds"], large)
        stage = {"kind": "review", "job_id": "job-02o",
                 "work_id": held["work_id"],
                 "profile_name": held["profiles"]["review"]["profile_name"],
                 "profile_digest": held["profiles"]["review"]["profile_digest"]}
        job = {"input_digest": held["input_digest"],
               "policy_digest": held["policy_digest"]}
        binding = {"job_id": "job-02o", "job_work_id": held["work_id"],
                   "review_work_id": held["work_id"],
                   "line_declared_base": document["line_declared_base"],
                   "canonical_target_id": document["canonical_target_id"],
                   "source_worker_id": "implementation-worker"}
        both = stage_execution.servable_workers(
            given, binding, stage, job, held["task_document"],
            worker_request=small)
        self.assertEqual(sorted(one["worker_id"] for one in both),
                         ["review-worker-1", "review-worker-2"])
        only = stage_execution.servable_workers(
            given, binding, stage, job, held["task_document"],
            worker_request=large)
        self.assertEqual([one["worker_id"] for one in only], ["review-worker-2"])
        for one in both:
            self.assertEqual(one["deployment"]["resource_bounds"],
                             small if one["worker_id"] == "review-worker-1"
                             else large)

    def test_a_codex_implementer_pairs_with_a_claude_reviewer(self):
        """SIMULATED providers: the two workers differ in image, toolchain,
        credential policy and TOOL POLICY (each validated against its own
        provider adapter), as a Codex implementer and a Claude reviewer do."""
        document = self.mixed(
            tool_policy_digest="sha256:" + "4" * 64,
            worker_image_digest="sha256:" + "5" * 64,
            toolchain_digest="sha256:" + "6" * 64,
            credential_policy_digest="sha256:" + "7" * 64)
        held = self.derivation(document).derived(selection=self.selection())
        given = stage_execution.held_configuration(document,
                                                   checkout=self.checkout)
        workers = {one["role"]: one["deployment"]["input_manifest"]
                   for one in given["workers"]}
        self.assertNotEqual(workers["implementation"]["tool_policy_digest"],
                            workers["review"]["tool_policy_digest"])
        self.assertEqual(held["input_digest"], job_input_identity(
            held["input_manifest"], what="a created Job's own input"))

    def test_a_job_recorded_under_the_old_projection_is_still_recognized(self):
        from baton_v12.contracts import digest
        from baton_v12.contracts.manifest import names_job_input
        from baton_v12.contracts.manifest import JOB_INPUT_EXCLUDED

        manifest = self.document()["workers"][0]["deployment"]["input_manifest"]
        legacy = digest({name: value for name, value in manifest.items()
                         if name not in JOB_INPUT_EXCLUDED
                         or name in ("resource_policy_digest",
                                     "tool_policy_digest")})
        self.assertNotEqual(legacy, job_input_identity(manifest))
        self.assertTrue(names_job_input(manifest, legacy))
        self.assertTrue(names_job_input(manifest, job_input_identity(manifest)))
        moved = self.resealed({"input_manifest": manifest},
                              resource_policy_digest=self.OTHER_RESOURCE_POLICY)
        self.assertFalse(names_job_input(moved["input_manifest"], legacy))
