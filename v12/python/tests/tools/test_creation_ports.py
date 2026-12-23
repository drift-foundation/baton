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
import os
import unittest

from baton_v12.contracts.manifest import job_input_identity
from baton_v12.job_manager import templates

from tools import stage_execution
from tools.creation_ports import BindingRefusal, DeploymentDerivation

from tests.job_manager import fixtures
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


def run_outputs():
    """084B2e: the outputs a `/1` Run's workers are served (`stage_roles.declared_outputs`), which every product
    caller of the selector passes (`creation._servable`, `stage_execution`'s dispatch) and a case asking it directly
    passes too."""
    from baton_v12.job_manager import stage_roles
    return stage_roles.declared_outputs((), templates.IMPLEMENTATION_REVIEW)


class DerivationCase(fixtures.PoolComposedWorkers, StageCase):
    """084B2e: over a pool composed as a real one is (`fixtures.PoolComposedWorkers`)."""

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

        def served(*workers):
            return set(served_templates(dict(self.owned(), workers=list(workers))))
        self.assertEqual(served(stage), set())
        self.assertTrue(served(self.of("implementation"), self.of("review")) <= served(stage, self.of("review")))

    def test_two_workers_of_one_principal_never_review_each_other(self):
        """Review r1 2/3: the pool an up-front check reads (`pool_of`) carries each worker's principal
        (`scheduler.worker_shape`), so two workers of one principal -- distinct ids and participants -- cannot be a
        producer and its reviewer: no template is served, and the check refuses on independence."""
        from baton_v12.job_manager import stage_roles
        from tools import creation_ports
        held = self.owned()
        principal = self.of("implementation")["deployment"]["principal"]
        self.assertIsNone(creation_ports.infeasible(creation_ports.pool_of(held),
                                                    stage_roles.template_stages(templates.IMPLEMENTATION_REVIEW)))
        alias = dict(held, workers=[self.of("implementation"), self.of("review", principal=principal)])
        cause = creation_ports.infeasible(creation_ports.pool_of(alias),
                                          stage_roles.template_stages(templates.IMPLEMENTATION_REVIEW))
        self.assertIn("a review's worker must not be a producer's", cause)
        self.assertEqual(creation_ports.served_templates(alias), [])

    def test_the_derivation_keys_the_templates_stages_by_stage_key(self):
        """Review r1 C-b: a selection naming design-code/2 judges its four stage records -- design-review is its own
        stage, never folded into the review role -- through `scheduler.run_slots` and the one eligibility, while the
        lanes stay per role."""
        from unittest import mock
        from baton_v12.job_manager import scheduler
        from baton_v12.job_manager import role_contract
        version = role_contract.DESIGN_TEMPLATE_2
        with mock.patch.object(scheduler, "run_slots", wraps=scheduler.run_slots) as slots:
            try:
                self.port([self.of("implementation"), self.of("review")]).derived(
                    selection={"template_version": version})
            except Exception:  # noqa: BLE001 -- a selection without its task is refused after the stages are judged
                pass
        self.assertEqual([one["key"] for one in slots.call_args.args[0]],
                         ["design", "design-review", "implementation", "review"])

    def test_the_up_front_selection_is_the_derivations_own(self):
        """Review r3 K/5 (owner round 4): ONE selection calculation (`DeploymentDerivation._lanes`) for the up-front
        check (`_selected_slots`) and the derivation. The reviewer's repro: producer A pinned and review profiles
        p-A,p-B both installed -- A cannot review its own production, so p-A is on no worker eligible for the review
        stage; the up-front check (run before a refused request is requeued) refuses exactly as the derivation does,
        naming the profile, the stage and the fix. A selection both admit gives the same workers."""
        from baton_v12.job_manager import stage_roles
        a = dict(self.of("implementation"), worker_id="worker-a",
                 deployment=dict(self.of("implementation")["deployment"], profile_name="p-a"))
        b = dict(self.of("review"), worker_id="worker-b",
                 deployment=dict(self.of("review")["deployment"], profile_name="p-b"))
        port = self.port([a, b])
        records = stage_roles.template_stages(templates.IMPLEMENTATION_REVIEW)
        request = {"implementation_worker": "worker-a", "eligible_profiles": {"review": ["p-a", "p-b"]}}
        with self.assertRaises(BindingRefusal) as up_front:
            port._selected_slots(port.held(), records, request)
        with self.assertRaises(BindingRefusal) as derived:
            port.derived(selection=dict(request))
        self.assertEqual(str(up_front.exception), str(derived.exception))
        self.assertIn("--review-profile p-a is on no worker eligible for the review stage (eligible there: p-b). Fix: "
                      "change or drop --review-profile; nothing was created or scheduled", str(up_front.exception))
        admitted = dict(request, eligible_profiles={"review": ["p-b"]})
        self.assertEqual(port._selected_slots(port.held(), records, admitted),
                         ({"review": {"worker-b"}, "implementation": {"worker-a"}}, {"implementation": "worker-a"}))
        self.assertEqual(port._selected_slots(port.held(), records, {}), (None, None))
        for chosen, refused in (({"review": []}, "nonempty unique list"),
                                ({"integration": ["p-b"]}, "eligible_profiles must map")):
            with self.subTest(chosen=chosen), self.assertRaisesRegex(BindingRefusal, refused):
                port._selected_slots(port.held(), records, {"eligible_profiles": chosen})

    def test_084B2c_a_profile_flag_for_a_stage_the_template_lacks_still_names_installed_profiles(self):
        """084B2b r4 EDGE: implementation-review/1 has no design stage, yet --design-profile naming a profile no worker
        carries is refused -- naming the profile, the stage and the fix -- never silently ignored; an installed one is
        accepted (it selects nothing on this template)."""
        from baton_v12.job_manager import stage_roles
        a = dict(self.of("implementation"), worker_id="worker-a",
                 deployment=dict(self.of("implementation")["deployment"], profile_name="p-a"))
        b = dict(self.of("review"), worker_id="worker-b",
                 deployment=dict(self.of("review")["deployment"], profile_name="p-b"))
        port = self.port([a, b])
        records = stage_roles.template_stages(templates.IMPLEMENTATION_REVIEW)
        with self.assertRaises(BindingRefusal) as caught:
            port._selected_slots(port.held(), records, {"eligible_profiles": {"design": ["p-missing"]}})
        self.assertIn("--design-profile p-missing is on no configured worker (installed: p-a, p-b), and this template "
                      "has no design stage. Fix: drop --design-profile; nothing was created or scheduled",
                      str(caught.exception))
        self.assertEqual(port._selected_slots(port.held(), records, {"eligible_profiles": {"design": ["p-a"]}})[1], None)

    def test_the_lanes_a_port_derives_are_an_operand(self):
        held = self.port([self.of("implementation")],
                         kinds=("implementation",)).derived()
        self.assertEqual(sorted(held["profiles"]), ["implementation"])


class TheDerivedJobIsServable(DerivationCase):
    """The round trip: derive, resolve, and ask the scheduler's own rule."""

    def resolved(self, held):
        return templates.resolve(
            {"schema": templates.REQUEST_SCHEMA, "template": templates.IMPLEMENTATION_REVIEW,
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
                # 084B2e (r2 K): ITS FIX TRAVELS AS DATA (`exits`), in order: cancel this Run, THEN create the work
                # again -- two steps, never alternatives, each the template the prose names.
                from baton_v12 import exits
                held_exits = exits.carried(caught.exception)
                self.assertEqual([one["command"][one["command"].index("job") + 1] for one in held_exits],
                                 ["cancel", "create"])
                self.assertTrue(all(one["fill"] for one in held_exits))
                self.assertIn("`, then ", caught.exception.message)
                self.assertNotIn("` or `", caught.exception.message)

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
            {"schema": templates.REQUEST_SCHEMA, "template": templates.IMPLEMENTATION_REVIEW,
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
                {"schema": templates.REQUEST_SCHEMA, "template": templates.IMPLEMENTATION_REVIEW,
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
                        held["task_document"], outputs=run_outputs())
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
            {"schema": templates.REQUEST_SCHEMA, "template": templates.IMPLEMENTATION_REVIEW,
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
            {"schema": templates.REQUEST_SCHEMA, "template": templates.IMPLEMENTATION_REVIEW,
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
                    held["task_document"], outputs=run_outputs())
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
            worker_request=small, outputs=run_outputs())
        self.assertEqual(sorted(one["worker_id"] for one in both),
                         ["review-worker-1", "review-worker-2"])
        only = stage_execution.servable_workers(
            given, binding, stage, job, held["task_document"],
            worker_request=large, outputs=run_outputs())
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


def stand_in_pool(tier_map=None, *, workers=(("impl-c", "implementation", "claude"), ("review-x", "review", "codex"))):
    """A pool document in the shape `stage_execution._pool` freezes (084B2b: what `creation_ports.instance_pool`
    answers): each worker's id, lane, provider and participant, and the catalog's start tier and tier map. A stand-in
    for an instance's configured pool; `test_connected_creation` drives the real one."""
    held = {"start_tier": 1, **({"tier_map": tier_map} if tier_map else {})}
    return {"workers": [{"worker_id": one, "lane": lane, "provider": provider, "participant": "baton." + one}
                        for one, lane, provider in workers], "catalog": held}


def entry(model):
    return {"model": model, "level": "high", "reported_identity": model}


class EveryStageIsCheckedUpFront(unittest.TestCase):
    """084B2b (proposal 2.7): the one up-front check -- `creation_ports.infeasible` / `refuse_infeasible` over 084T's
    feasibility function -- shared by creation, `template check --instance` and `template add`."""

    def stages(self, *more):
        from baton_v12.job_manager import stage_roles
        held = {"stages": [{"id": "implementation", "name": "Implementation", "role": "implementation",
                            "kind": "produce", "depends_on": []},
                           {"id": "review", "name": "Review", "role": "review", "kind": "review",
                            "depends_on": ["implementation"], **dict(more)}]}
        return stage_roles.file_stages(held)

    def test_a_feasible_pair_passes(self):
        from tools import creation_ports
        pool = stand_in_pool({"claude": {"1": entry("opus")}, "codex": {"1": entry("gpt")}})
        self.assertIsNone(creation_ports.infeasible(pool, self.stages()))
        creation_ports.refuse_infeasible(pool, self.stages(), "team/1", "/abs/instance.json")

    def test_the_infeasible_pair_is_refused_naming_stage_tier_and_provider_with_its_fix(self):
        from tools import creation_ports
        pool = stand_in_pool({"claude": {"1": entry("opus")}, "codex": {"1": entry("gpt")}})
        with self.assertRaises(BindingRefusal) as caught:
            creation_ports.refuse_infeasible(pool, self.stages(("tier", 2), ("provider", "codex")), "team/1",
                                             "/abs/instance.json")
        text = str(caught.exception)
        self.assertIn("this instance's pool cannot run team/1: stage review (Review) runs at tier 2, and no tier map "
                      "entry serves it for codex", text)
        self.assertIn("nothing was created or scheduled", text)
        commands = [one["command"][-9:] for one in caught.exception.exits]
        self.assertIn(["pool", "set-tier", "codex", "2", "<model>@<level>", "--reported-identity", "<identity>",
                       "--instance", "/abs/instance.json"], commands)

    def test_a_stage_naming_a_provider_no_worker_runs_is_refused_with_add_worker(self):
        from tools import creation_ports
        pool = stand_in_pool({"claude": {"1": entry("opus")}, "codex": {"1": entry("gpt")}})
        with self.assertRaises(BindingRefusal) as caught:
            creation_ports.refuse_infeasible(pool, self.stages(("provider", "gemini")), "team/1", "/i.json")
        self.assertIn("stage review (Review) names provider gemini, and the pool has no review worker of it",
                      str(caught.exception))
        self.assertTrue(any(one["label"] == "Worker gemini" and "add-worker" in one["command"]
                            for one in caught.exception.exits), caught.exception.exits)

    def test_one_provider_reviews_its_own_production_unless_diversity_is_required(self):
        """Owner Round 13: the delivery review on another provider is preferred, required only under
        `--provider-diversity required` (`cost_tier.binding_sets`, through the one function)."""
        from tools import creation_ports
        pool = stand_in_pool({"claude": {"1": entry("opus")}},
                             workers=(("impl-c", "implementation", "claude"), ("review-c", "review", "claude")))
        self.assertIsNone(creation_ports.infeasible(pool, self.stages()))
        cause = creation_ports.infeasible(pool, self.stages(), diverse=True)
        self.assertIn("the delivery review review must run on a provider other than every producer's", cause)

    def test_the_jobs_default_tier_checks_stages_without_their_own(self):
        from tools import creation_ports
        pool = stand_in_pool({"claude": {"1": entry("opus")}, "codex": {"1": entry("gpt")}})
        self.assertIsNone(creation_ports.infeasible(pool, self.stages()))
        self.assertIn("runs at tier 2", creation_ports.infeasible(pool, self.stages(), tier=2))

    def test_a_stages_tier_is_a_floor(self):
        """Owner Round 13 decision 2 (DESIGN *Tier per assignment*): any worker at or above a stage's tier serves
        it -- a map holding only tier 3 serves tier-1 and tier-2 stages, never a tier-4 one; the assignment runs the
        nearest mapped tier at or above the floor (`model_catalog.serving_tier`, the interim answer)."""
        from baton_v12.job_manager import model_catalog
        from tools import creation_ports
        pool = stand_in_pool({"claude": {"3": entry("opus")}, "codex": {"3": entry("gpt"), "5": entry("gpt-x")}})
        self.assertIsNone(creation_ports.infeasible(pool, self.stages(("tier", 2))))
        self.assertIn("runs at tier 6, and no tier map entry serves it for claude, codex",
                      creation_ports.infeasible(pool, self.stages(), tier=6))
        held = pool["catalog"]["tier_map"]
        self.assertEqual([model_catalog.serving_tier(held, "codex", one) for one in (1, 3, 4, 6)], [3, 3, 5, None])
        self.assertEqual(model_catalog.tier_selection(held, "codex", 4)["tier"], 5)
        self.assertEqual(model_catalog.tier_selection(held, "codex", 4)["requested_model"], "gpt-x")

    def test_the_requests_pin_and_profiles_bind_the_check(self):
        """Review r1 5: the up-front check binds only the workers the request lets this Run bind
        (`selected_slots`): a pinned Claude producer and a Claude-only review profile under required diversity are
        refused although the pool holds a Codex reviewer the profiles exclude (the selection itself is computed by
        the derivation's one calculation: `TheDerivationsOwnRefusals`)."""
        from tools import creation_ports
        named = (("impl-c", "implementation", "claude"), ("review-c", "review", "claude"), ("review-x", "review", "codex"))
        pool = stand_in_pool({"claude": {"1": entry("opus")}, "codex": {"1": entry("gpt")}}, workers=named)
        candidates, fixed = {"review": {"review-c"}}, {"implementation": "impl-c"}
        self.assertIsNone(creation_ports.infeasible(pool, self.stages(), diverse=True))
        self.assertIsNone(creation_ports.infeasible(pool, self.stages(), candidates=candidates, fixed=fixed))
        with self.assertRaises(BindingRefusal) as caught:
            creation_ports.refuse_infeasible(pool, self.stages(), "team/1", "/i.json", diverse=True,
                                             candidates=candidates, fixed=fixed)
        self.assertIn("must run on a provider other than every producer's", str(caught.exception))

    def test_084B2c_a_pin_only_another_tier_serves_is_refused_naming_tier(self):
        """09G item 2: `--implementation-worker` naming a worker whose provider's tier map serves the Run only at
        another tier than its frozen start tier is refused up front naming each `--tier` that runs it."""
        from unittest import mock
        from tools import creation_ports
        pool = stand_in_pool({"claude": {"0": entry("opus")}, "codex": {"0": entry("gpt"), "1": entry("gpt")}},
                             workers=(("impl-c", "implementation", "claude"), ("review-x", "review", "codex"),
                                      ("impl-x", "implementation", "codex")))
        port = object.__new__(DeploymentDerivation)
        records = self.stages()
        with mock.patch.object(DeploymentDerivation, "_selected_slots", return_value=(None, {"implementation": "impl-c"})), \
                self.assertRaises(BindingRefusal) as caught:
            port._selection_runs({}, pool, records, {"implementation_worker": "impl-c"}, "team/1", "/i.json", tier=None,
                                 diverse=False)
        self.assertIn("Fix: change or drop --implementation-worker, or set a tier that runs this selection (0) with "
                      "--tier on a parked `job create` (without --schedule) or on `job revise` of the parked Job, then "
                      "schedule it,", str(caught.exception))
        # Unpinned, the codex producer serves the start tier: nothing is refused.
        with mock.patch.object(DeploymentDerivation, "_selected_slots", return_value=(None, None)):
            port._selection_runs({}, pool, records, {}, "team/1", "/i.json", tier=None, diverse=False)
        # Review r1 5: where the pinned worker is the pool's only producer the pool itself fails at the start tier;
        # the pin's own refusal still comes first and names --tier, and with no tier to name it leaves the pool's.
        alone = stand_in_pool({"claude": {"0": entry("opus")}, "codex": {"0": entry("gpt"), "1": entry("gpt")}},
                              workers=(("impl-c", "implementation", "claude"), ("review-x", "review", "codex")))
        self.assertIsNotNone(creation_ports.infeasible(alone, records))
        with mock.patch.object(DeploymentDerivation, "_selected_slots", return_value=(None, {"implementation": "impl-c"})), \
                self.assertRaises(BindingRefusal) as caught:
            port._selection_runs({}, alone, records, {"implementation_worker": "impl-c"}, "team/1", "/i.json",
                                 tier=None, diverse=False, pool_runs=False)
        self.assertIn("selection (0) with --tier", str(caught.exception))
        # Review r2 5: every tier the map serves is tried whole -- start tier 3, the pinned producer's provider maps
        # tier 2 alone, the reviewer's tier 1 alone: --tier 1 runs both (a tier is a floor), tier 2 does not.
        floors = stand_in_pool({"claude": {"2": entry("opus")}, "codex": {"1": entry("gpt")}},
                               workers=(("impl-c", "implementation", "claude"), ("review-x", "review", "codex")))
        floors["catalog"]["start_tier"] = 3
        with mock.patch.object(DeploymentDerivation, "_selected_slots", return_value=(None, {"implementation": "impl-c"})), \
                self.assertRaises(BindingRefusal) as caught:
            port._selection_runs({}, floors, records, {"implementation_worker": "impl-c"}, "team/1", "/i.json",
                                 tier=None, diverse=False, pool_runs=False)
        self.assertIn("selection (1) with --tier", str(caught.exception))
        alone["catalog"]["tier_map"]["claude"] = {}
        with mock.patch.object(DeploymentDerivation, "_selected_slots", return_value=(None, {"implementation": "impl-c"})):
            port._selection_runs({}, alone, records, {"implementation_worker": "impl-c"}, "team/1", "/i.json",
                                 tier=None, diverse=False, pool_runs=False)

    def test_084B2c_a_team_role_is_slotted_through_its_own_record(self):
        """Review r1 1: an installed `writer -> review` template's lanes are slotted through the Run's own records
        (`stage_roles.stage_of`; 084B2d: the one reader, `lane_record` retired), never a built-in key -- `writer`
        raised KeyError before."""
        from baton_v12.job_manager import cost_tier, stage_roles
        from tools import creation_ports
        records = stage_roles.file_stages({"stages": [
            {"id": "writer", "name": "Writer", "role": "writer", "kind": "produce", "depends_on": []},
            {"id": "review", "name": "Review", "role": "review", "kind": "review", "depends_on": ["writer"]}]})
        candidates, slots = creation_ports.selection_slots({"writer": [{"worker_id": "w"}], "review": [{"worker_id": "r"}]},
                                                           records)
        self.assertEqual(slots, {"writer": cost_tier.slot(records[0]), "review": cost_tier.slot(records[1])})
        self.assertEqual(candidates, {slots["writer"]: {"w"}, slots["review"]: {"r"}})

    def test_084B2c_every_key_spelling_is_slotted_and_paired_by_its_frozen_record(self):
        """Review r2 1 / round-3 rule: TABLE-DRIVEN over key spellings -- non-built-in keys and built-in keys used for
        other kinds (a producer keyed `review`, a review keyed `implementation`) -- a review bound to `provider` codex
        pairs independent codex workers at creation (`_admissible_review`), shaped as dispatch shapes them (the
        provider the selection runs, never the catalog vendor), and the creation pin holds the producer's own slot."""
        from unittest import mock
        from baton_v12.job_manager import cost_tier, stage_roles
        from tools import creation_ports

        def worker(worker_id, provider):
            return {"worker_id": worker_id, "role": None, "deployment": {
                "participant": "baton." + worker_id, "principal": "principal:" + worker_id, "profile_name": worker_id,
                "provider_contract": {"selection": {"provider": provider}}}}
        port = object.__new__(DeploymentDerivation)
        for producer, review in (("writer", "audit"), ("review", "implementation"), ("draft", "check")):
            with self.subTest(producer=producer, review=review):
                records = stage_roles.file_stages({"stages": [
                    {"id": producer, "name": "P", "role": producer, "kind": "produce", "depends_on": []},
                    {"id": review, "name": "R", "role": review, "kind": "review", "depends_on": [producer],
                     "provider": "codex"}]})
                lanes = {producer: [worker("p-codex", "codex")], review: [worker("r-codex", "codex"), worker("r-claude", "claude")]}
                with mock.patch.object(DeploymentDerivation, "_provider_of", return_value="openai"):
                    answered = port._admissible_review(records, lanes, {}, None)
                self.assertEqual([one["worker_id"] for one in answered[review]], ["r-codex"])
                self.assertEqual(creation_ports.pin_of("p-codex", records), {cost_tier.slot(records[0]): "p-codex"})
                self.assertEqual(creation_ports.selection_slots(lanes, records)[1],
                                 {producer: cost_tier.slot(records[0]), review: "review@codex"})

    def per_stage(self, stages):
        """A checked team file of STAGES `(key, kind, role, provider)` (each depending on the one before), its frozen
        records, and a pool of one producer-configured and one reviewer-configured worker per provider."""
        from baton_v12.job_manager import stage_roles, templates
        from tests.tools.test_template_command import WRITES
        before, held = [], []
        for key, kind, role, provider in stages:
            held.append({"id": key, "name": key.title(), "role": role, "kind": kind, "depends_on": before,
                         "consumes": ["proposal"] if kind == "review" else [], "produces": WRITES[kind],
                         **({"provider": provider} if provider else {})})
            before = [key]
        checked = templates.check_file({"schema": "baton.v12.job-template/1", "template": "team-split/1", "stages": held})
        workers = [{"worker_id": name + "-" + provider, "role": None, "deployment": {
            "participant": "baton." + name + "-" + provider, "principal": "principal:" + name + "-" + provider,
            "profile_name": "profile-" + name + "-" + provider, "profile_digest": "sha256:" + name + provider,
            "provider_contract": {"selection": {"provider": provider}}}}
            for provider in ("claude", "codex") for name in ("maker", "checker")]
        return checked, stage_roles.file_stages(checked), {"workers": workers}

    def test_084B2c_stages_sharing_a_role_label_are_bound_and_frozen_each_on_its_own(self):
        """Review r3 1 (owner round 4): a Claude producer and a Codex reviewer BOTH labelled `implementation` -- and a
        three-stage Run whose two producers share that label but bind different providers -- are bound one lane per
        stage key (`_lanes`), judged up front on each stage's own slot (`_selected_slots`), and frozen each with its
        own profile (`templates._stages`), never collapsed into the first stage's binding."""
        from unittest import mock
        from baton_v12.job_manager import templates
        port = object.__new__(DeploymentDerivation)
        for stages in ((("make", "produce", "implementation", "claude"), ("check", "review", "implementation", "codex")),
                       (("draft", "produce", "implementation", "claude"), ("build", "produce", "implementation", "codex"),
                        ("check", "review", "review", None))):
            with self.subTest(stages=[one[0] for one in stages]):
                checked, records, held = self.per_stage(stages)
                lanes = port._lanes(held, records, None, {}, None, "team-split/1")
                self.assertEqual(list(lanes), [one[0] for one in stages])
                providers = {key: {one["deployment"]["provider_contract"]["selection"]["provider"] for one in found}
                             for key, found in lanes.items()}
                for key, _, _, provider in stages:
                    if provider:
                        self.assertEqual(providers[key], {provider}, key)
                # Preflight, pinning the first producer: each stage is judged on its own slot, holding its own
                # provider's workers.
                with mock.patch.object(DeploymentDerivation, "_vendor", return_value=None):
                    candidates, fixed = port._selected_slots(held, records, {"implementation_worker": "maker-claude"})
                self.assertEqual(fixed, {"implementation@claude": "maker-claude"})
                for key, _, _, provider in stages:
                    if provider:
                        named = [name for name in candidates if name.endswith("@" + provider)]
                        self.assertEqual(len(named), 1, candidates)
                        self.assertTrue(candidates[named[0]] and all(one.endswith("-" + provider) for one in candidates[named[0]]))
                # Freeze: each stage resolves its own lane's profile, keyed by its stage key.
                profiles = {key: {"profile_name": found[0]["deployment"]["profile_name"],
                                  "profile_digest": found[0]["deployment"]["profile_digest"]} for key, found in lanes.items()}
                frozen = templates._stages(templates.run_template(checked["version"], checked),
                                           {"job_id": "job-a", "work_id": "work-a"}, profiles, records, by_key=True)
                self.assertEqual({one["kind"]: one["profile_name"] for one in frozen},
                                 {key: profiles[key]["profile_name"] for key in lanes})
                self.assertEqual(len({one["profile_name"] for one in frozen if one["stage"].get("provider")}),
                                 len([one for one in stages if one[3]]))

    SPELLINGS = (("writer", "audit"), ("draft", "check"), ("make", "implementation"), ("implementation", "design"))

    def team_file(self, producer, review, *, roles=None):
        """A checked team file PRODUCER -> REVIEW, the review writing its findings at 4 KiB; ROLES its role labels."""
        from baton_v12.job_manager import templates
        roles = roles or (producer, review)
        return templates.check_file({"schema": "baton.v12.job-template/1", "template": "team-limit/1", "stages": [
            {"id": producer, "name": "P", "role": roles[0], "kind": "produce", "depends_on": [], "consumes": [],
             "produces": [{"output": "proposal"}, {"output": "handoff"}]},
            {"id": review, "name": "R", "role": roles[1], "kind": "review", "depends_on": [producer],
             "consumes": ["proposal"], "produces": [{"output": "findings", "max_bytes": 4096}, {"output": "logs"},
                                                    {"output": "response"}]}]})

    def test_084B2d_the_stages_frozen_output_limits_are_carried_and_govern(self):
        """084B2d (084B2c r1 C-a), TABLE-DRIVEN over key spellings: a team file's `produces` limits are frozen in its
        records (`stage_roles.file_stages`), carried through the resolution (`templates._stages`) and the pinned file a
        replacement Run is resolved from (`templates._pinned_file`), and govern: the Run's declaration (what every
        worker is served, `stage_roles.declared_outputs`) and the review's own assignment (`stage_roles.stage_outputs`)
        say 4 KiB, never the 100 MiB a worker's manifest declares."""
        from baton_v12.job_manager import role_contract, stage_roles, templates
        worker = [dict(one, constraints=dict(one["constraints"], max_bytes=role_contract.MAX_PROPOSAL_BYTES))
                  for one in role_contract.contract_for(role_contract.PROPOSAL100M_TEMPLATE)["outputs"]]

        def sizes(outputs):
            return {one["name"]: one["constraints"]["max_bytes"] for one in outputs}
        for producer, review in self.SPELLINGS + (("review", "implementation"),):
            with self.subTest(producer=producer, review=review):
                checked = self.team_file(producer, review)
                records = stage_roles.file_stages(checked)
                self.assertEqual([dict(one["outputs"]).get("findings") for one in records], [None, 4096])
                declared = stage_roles.declared_outputs(records)
                self.assertEqual(sizes(declared)["findings"], 4096)
                self.assertEqual(sizes(declared)["proposal"], role_contract.MAX_OUTPUT_BYTES)
                self.assertEqual(stage_roles.stage_outputs(records[1], worker), [
                    {"output": "findings", "max_bytes": 4096},
                    {"output": "logs", "max_bytes": role_contract.MAX_OUTPUT_BYTES},
                    {"output": "response", "max_bytes": role_contract.MAX_OUTPUT_BYTES}])
                profiles = {key: {"profile_name": "p", "profile_digest": "sha256:p"} for key in (producer, review)}
                resolved = templates._stages(templates.run_template(checked["version"], checked),
                                             {"job_id": "job-a", "work_id": "work-a"}, profiles, records, by_key=True)
                carried = stage_roles.carried(resolved, "the resolved stages")
                self.assertEqual(stage_roles.declared_outputs(carried), declared)
                pinned = templates._pinned_file({"template": {"version": checked["version"]}, "stages": resolved,
                                                 "submission": {"jobs": [{}]}})
                self.assertEqual(stage_roles.declared_outputs(stage_roles.file_stages(pinned)), declared)
        # A built-in Run's records freeze none: it is served its pinned version's handoff contract -- 084B2e (084B2d r2
        # 1): a baseline one (`/1`, `/2`) its own file's outputs too, never its workers' -- and a raw submission its
        # workers' own declarations.
        self.assertEqual(stage_roles.declared_outputs(stage_roles.template_stages(role_contract.HANDOFF_TEMPLATE),
                                                      role_contract.HANDOFF_TEMPLATE),
                         [dict(one) for one in role_contract.contract_for(role_contract.HANDOFF_TEMPLATE)["outputs"]])
        for version in (templates.IMPLEMENTATION_REVIEW, role_contract.BASELINE_TEMPLATE):
            self.assertEqual(stage_roles.declared_outputs(stage_roles.template_stages(version), version),
                             [dict(one) for one in role_contract.contract_for(role_contract.BASELINE_TEMPLATE)["outputs"]])
        self.assertIsNone(stage_roles.declared_outputs([stage_roles.key_stage("implementation")]))

    def test_084B2d_a_role_keyed_configuration_answers_by_role_whatever_a_key_spells(self):
        """084B2c r4 EDGE, 084B2d r1 5: A TABLE'S PROVENANCE IS STATED, never inferred from the keys it names. An
        unmarked table for a team template answers each stage by its ROLE, even when a review's KEY spells another
        stage's role (`make -> implementation`, roles `implementation -> review`: the review keyed `implementation`
        takes the review profile) and even when the table also names a legitimate profile for a stage key (`make`);
        one marked `keyed: stage` (creation's, `_configuration_of`'s) answers by key, crossed role labels included. A
        `keyed` other than `stage` is refused with its fix. Table-driven over key spellings."""
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import stage_roles, templates
        for producer, review in self.SPELLINGS + (("review", "implementation"),):
            with self.subTest(producer=producer, review=review):
                checked = self.team_file(producer, review, roles=("implementation", "review"))
                records = stage_roles.file_stages(checked)
                definition = templates.run_template(checked["version"], checked)

                def frozen(profiles, **marked):
                    held = templates._configuration(dict({"schema": templates.CONFIGURATION_SCHEMA, "profiles": profiles}, **marked))
                    return [one["profile_name"] for one in templates._stages(
                        definition, {"job_id": "job-a", "work_id": "work-a"}, held["profiles"], records,
                        by_key=held["per_stage"])]
                by_role = {"implementation": {"profile_name": "made", "profile_digest": "sha256:m"},
                           "review": {"profile_name": "checked", "profile_digest": "sha256:c"}}
                self.assertEqual(frozen(by_role), ["made", "checked"])
                # A role-keyed table that also names a stage key (one no role label spells) still answers by role.
                if producer not in by_role:
                    extra = dict(by_role, **{producer: {"profile_name": "other", "profile_digest": "sha256:o"}})
                    self.assertEqual(frozen(extra), ["made", "checked"])
                by_stage = {producer: {"profile_name": "p-own", "profile_digest": "sha256:p"},
                            review: {"profile_name": "r-own", "profile_digest": "sha256:r"}}
                self.assertEqual(frozen(by_stage, keyed=templates.PER_STAGE), ["p-own", "r-own"])
        with self.assertRaises(ContractRefusal) as refused:
            templates._configuration({"schema": templates.CONFIGURATION_SCHEMA, "profiles": {}, "keyed": "role"})
        self.assertIn("Fix: remove keyed", str(refused.exception))

    def test_084B2c_a_successor_inherits_the_profiles_its_stages_were_resolved_with(self):
        """084B2b r3 EDGE: `job replace-run`'s up-front check binds the profiles the successor inherits (it is resolved
        with them, `replace_run._successor_resolution`): a Codex-only review profile limited to tier 1 refuses the
        successor at tier 2, which the pool's Claude reviewer alone would have passed. Review r1 5: a worker is admitted
        by its profile's name AND frozen digest (`profile_choices.matches`), so a same-named profile whose digest moved
        is not inherited."""
        from unittest import mock
        from baton_v12.job_manager import creation, stage_roles
        from tools import creation_ports
        named = (("impl-c", "implementation", "claude"), ("review-c", "review", "claude"), ("review-x", "review", "codex"))
        pool = stand_in_pool({"claude": {"1": entry("opus"), "2": entry("opus")}, "codex": {"1": entry("gpt")}},
                             workers=named)
        for one in pool["workers"]:
            one.update(profile_name="p-" + one["worker_id"], profile_digest="d-" + one["worker_id"])
        resolution = {"stages": [{"kind": "implementation", "profile_name": "p-impl-c", "profile_digest": "d-impl-c"},
                                 {"kind": "review", "profile_name": "p-review-x", "profile_digest": "d-review-x",
                                  "eligible_profiles": [{"profile_name": "p-review-x", "profile_digest": "d-review-x"}]}]}
        with mock.patch.object(stage_roles, "origin_job", return_value="job"), \
                mock.patch.object(creation, "resolution_of", return_value=resolution):
            candidates = creation_ports.inherited_candidates(object(), "job", pool, self.stages())
            self.assertEqual(candidates, {"implementation": {"impl-c"}, "review": {"review-x"}})
            pool["workers"][2]["profile_digest"] = "d-moved"
            self.assertEqual(creation_ports.inherited_candidates(object(), "job", pool, self.stages())["review"], set())
        self.assertIsNone(creation_ports.infeasible(pool, self.stages(), tier=2))
        self.assertIsNotNone(creation_ports.infeasible(pool, self.stages(), tier=2, candidates=candidates))

    def test_without_a_tier_map_every_record_goes_to_the_shared_function_with_none(self):
        """Review r3 9/K: no filter and no copy here -- every stage record and the map (None when unset) go to
        `cost_tier.infeasible`, whose transitional policy checks no tier without a map; a provider no worker runs is
        still refused."""
        from unittest import mock
        from baton_v12.job_manager import cost_tier
        from tools import creation_ports
        pool = stand_in_pool()
        with mock.patch.object(cost_tier, "infeasible", wraps=cost_tier.infeasible) as asked:
            self.assertIsNone(creation_ports.infeasible(pool, self.stages(("tier", 2))))
        records, workers, held_map, default = asked.call_args.args
        self.assertEqual(([one["key"] for one in records], held_map, default["tier"]),
                         (["implementation", "review"], None, 1))
        with self.assertRaises(BindingRefusal) as caught:
            creation_ports.refuse_infeasible(pool, self.stages(("provider", "gemini")), "team/1", "/i.json")
        self.assertEqual([one["label"] for one in caught.exception.exits], ["Worker gemini"])

    def test_stage_keys_never_collapse_into_roles(self):
        """Review r3 EDGE: a producer keyed `design-review` before a review keyed `review` stays two stages -- the
        refusal names the review's missing codex tier, not a missing reviewer."""
        from baton_v12.job_manager import stage_roles
        from tools import creation_ports
        held = {"stages": [{"id": "design-review", "name": "Draft", "role": "writer", "kind": "produce",
                            "depends_on": []},
                           {"id": "review", "name": "Review", "role": "critic", "kind": "review",
                            "depends_on": ["design-review"], "tier": 2, "provider": "codex"}]}
        pool = stand_in_pool({"claude": {"1": entry("opus")}, "codex": {"1": entry("gpt")}})
        cause = creation_ports.infeasible(pool, stage_roles.file_stages(held))
        self.assertEqual(cause, "stage review (Review) runs at tier 2, and no tier map entry serves it for codex")

    def test_the_fixes_name_only_what_the_cause_lacks(self):
        """Review r1: a lacking codex tier 2 names codex tier 2 only; when every tier is mapped and independence is
        the cause (one worker), the fix is another worker."""
        from tools import creation_ports
        pool = stand_in_pool({"claude": {"1": entry("opus"), "2": entry("opus")}, "codex": {"1": entry("gpt")}})
        exits = creation_ports.infeasible_exits(pool, self.stages(("tier", 2)), "/i.json")
        self.assertEqual([one["label"] for one in exits], ["Tier codex 2"])
        self.assertEqual(exits[0]["fill"], ["<model>@<level>", "<identity>"])
        pool = stand_in_pool({"claude": {"1": entry("opus")}}, workers=(("impl-c", "implementation", "claude"),))
        self.assertIn("a review's worker must not be a producer's", creation_ports.infeasible(pool, self.stages()))
        exits = creation_ports.infeasible_exits(pool, self.stages(), "/i.json")
        self.assertEqual([one["label"] for one in exits], ["Worker"])
        self.assertIn("add-worker", exits[0]["command"])

    def test_an_installed_team_template_is_read_from_its_installed_file(self):
        import tempfile
        from baton_v12.job_manager import templates as owned
        from tests.manager import disk_roots
        from tests.tools.test_template_command import drift
        from tools import creation_ports
        root = tempfile.mkdtemp(prefix="installed-records-", dir=disk_roots.disk_backed_root())
        self.addCleanup(disk_roots.remove_owned_root, root)
        place = os.path.join(root, "config", "templates")
        os.makedirs(place)
        with open(os.path.join(place, owned.file_name("drift-staged/1")), "w") as writing:
            json.dump(drift(), writing)
        records = creation_ports.template_records("drift-staged/1", root)
        self.assertEqual([one["key"] for one in records], ["research", "design", "implementation", "review"])
        self.assertEqual((records[0]["tier"], records[-1]["provider"]), (2, "codex"))
        self.assertEqual(creation_ports.template_records(templates.IMPLEMENTATION_REVIEW, root)[0]["key"],
                         "implementation")
        from baton_v12.contracts import ContractRefusal
        with self.assertRaises(ContractRefusal):
            creation_ports.template_records("nobody/1", root)

    def test_a_successor_run_is_checked_at_the_owners_tier(self):
        """Review r1 7/8: `refuse_infeasible_run` reads the Job's frozen records and its default tier -- the given
        tier, else the Work's recorded owner tier, else the start tier."""
        from unittest import mock
        from baton_v12.job_manager import JobStore, cost_tier
        from tests.job_manager import fixtures
        from tools import creation_ports
        import tempfile
        from tests.manager import disk_roots
        root = tempfile.mkdtemp(prefix="successor-", dir=disk_roots.disk_backed_root())
        self.addCleanup(disk_roots.remove_owned_root, root)
        jobs = JobStore.open(os.path.join(root, "jobs.sqlite3"), authority_uuid="0" * 32, incarnation="t",
                             clock=lambda: fixtures.NOW)
        self.addCleanup(jobs.close)
        fixtures.template_row(jobs, "job-a", templates.IMPLEMENTATION_REVIEW)
        pool = stand_in_pool({"claude": {"1": entry("opus")}, "codex": {"1": entry("gpt")}})
        # The profiles a successor inherits bind it too (`inherited_candidates`, its own case below); none here.
        self.enterContext(mock.patch.object(creation_ports, "inherited_candidates", return_value=None))
        with mock.patch.object(creation_ports, "instance_pool", return_value=pool):
            creation_ports.refuse_infeasible_run(jobs, "job-a", fixtures.WORK_A, root, "/i.json",
                                                 effect="nothing was replaced")
            with self.assertRaises(BindingRefusal) as caught:
                creation_ports.refuse_infeasible_run(jobs, "job-a", fixtures.WORK_A, root, "/i.json", tier=2,
                                                     effect="nothing was replaced")
            self.assertIn("runs at tier 2", str(caught.exception))
            self.assertIn("nothing was replaced", str(caught.exception))
            with mock.patch.object(cost_tier, "owner_tier", return_value={"tier": 2}), \
                    self.assertRaises(BindingRefusal):
                creation_ports.refuse_infeasible_run(jobs, "job-a", fixtures.WORK_A, root, "/i.json",
                                                     effect="nothing was replaced")
        # Review r1 8: and under the provider diversity the Job's Runs were created with.
        from baton_v12.job_manager import scheduler
        alike = stand_in_pool({"claude": {"1": entry("opus")}},
                              workers=(("impl-c", "implementation", "claude"), ("review-c", "review", "claude")))
        with mock.patch.object(creation_ports, "instance_pool", return_value=alike):
            creation_ports.refuse_infeasible_run(jobs, "job-a", fixtures.WORK_A, root, "/i.json",
                                                 effect="nothing was replaced")
            with mock.patch.object(scheduler, "run_diversity", return_value="required"), \
                    self.assertRaises(BindingRefusal) as caught:
                creation_ports.refuse_infeasible_run(jobs, "job-a", fixtures.WORK_A, root, "/i.json",
                                                     effect="nothing was replaced")
            self.assertIn("required provider diversity", str(caught.exception))
