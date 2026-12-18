"""Deterministic profile/template admission, durable replay and Docker caps."""
import copy
import json
import os
import unittest
from unittest.mock import patch

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import execution_limits, submission, templates, episodes, episodes_of, worker_resources
from baton_v12.worker_manager import launch, oci, workspaces
from tests.job_manager import fixtures, test_templates
from tests.manager import scratch_fixture, test_oci  # 05R: execution starts deliver their scratch
from tests.tools import test_execution_limits


class ResourceCaps(fixtures.JobManagerCase):
    def setUp(self):
        super().setUp()
        self.vector = test_oci.Configured()
        self.vector.setUp()
        self.addCleanup(self.vector.doCleanups)
        self.counter = 0

    def resolve(self, requested=None, ceiling=None, template=None):
        config = test_templates.configuration()
        if ceiling is not None:
            for profile in config["profiles"].values():
                profile["resource_bounds"] = ceiling
        request = test_templates.request()
        if requested is not None:
            request["overrides"] = {"execution_limits": {"worker_resources": requested}}
        if template is not None:
            request["template"] = template
        return templates.resolve(request, configuration=config)

    def vector_for(self, store, phase, ceiling=None):
        stage = next(s for s in submission.stages_of(store, test_templates.JOB) if s["kind"] == phase)
        episode = episodes_of(store, stage["stage_id"])[-1]
        context = submission.job_execution_context(store, test_templates.JOB, attempt_id=episode["attempt_id"], runtime_input_digest=test_templates.INPUT, runtime_policy_digest=test_templates.POLICY)
        self.counter += 1
        home = os.path.join(self.root, str(self.counter))
        os.mkdir(home)
        delivery = launch.materialize(home, attempt_id=episode["attempt_id"], session="session", contract="contract", role="review" if phase == "design-review" else phase, job_execution=context)
        test_execution_limits.baton_worker.launched(delivery.document, place="fixture")
        os.makedirs(os.path.join(home, "responses", episode["attempt_id"]))
        storage = os.path.join(home, "storage")
        os.mkdir(storage)
        roots = workspaces.assignment_workspace(self.vector.group, storage, episode["attempt_id"])
        labels = dict(test_oci.LABELS, runtime_attempt_id=episode["attempt_id"])
        engine = test_oci.Engine([test_oci.answer(stdout=""), test_oci.answer(stdout="runtime-resource\n")])
        self.last_engine = engine
        adapter = scratch_fixture.Adapter("docker", engine, identity={"image_digest": test_oci.IMAGE, **{key: labels[key] for key in ("profile_digest", "policy_digest", "adapter_digest")}}, assignment_roots=roots, posture="execution", workspace_group=self.vector.group, launch_delivery=delivery, resource_bounds=ceiling)
        self.last_adapter = adapter
        adapter.start({"labels": labels, "operation_id": "resources"})
        argv = next(vector for vector in engine.vectors if vector[1] in ("run", "create"))
        self.assertNotIn("--memory-swap", argv)
        return (argv[argv.index("--cpus") + 1], int(argv[argv.index("--memory") + 1])), context

    def test_same_job_distinct_phase_caps_survive_restart_and_replay(self):
        asked = {"implementation": {"cpu_millis": 1500, "memory_bytes": 3 * 1024**3}, "review": {"cpu_millis": 500, "memory_bytes": 1024**3}}
        resolved = self.resolve(asked)
        document = templates.submission_for_admission(resolved)
        store = self.store()
        receipt = fixtures.admitted_submit(store, document)
        first, context = self.vector_for(store, "implementation")
        self.assertEqual(first, ("1.5", 3 * 1024**3))
        self.assertEqual(self.vector_for(store, "review")[0], ("0.5", 1024**3))
        self.assertEqual(context["execution_limits"]["requested"]["worker_resources"], asked)
        store.close()
        store = self.store("reopened")
        with patch.object(worker_resources, "DEFAULT", {"cpu_millis": 4000, "memory_bytes": 8 * 1024**3}):
            self.assertEqual(fixtures.admitted_submit(store, document), receipt)
            repeated, repeated_context = self.vector_for(store, "implementation")
            self.assertEqual(repeated, first)
            self.assertEqual(repeated_context, context)

    def test_default_future_and_historical_admissions(self):
        for generation in (0, 1, 2, 3):
            with self.subTest(generation=generation):
                # Separate real store per historical build; no row rewriting.
                self.job_path = os.path.join(self.root, f"generation-{generation}.sqlite3")
                store = self.store()
                document = test_templates.resolve(test_templates.request(), configuration=test_templates.configuration())["submission"]
                if generation < 3:
                    document["jobs"][0].pop("execution_limits", None)
                with patch.object(execution_limits, "CURRENT_GENERATION", generation):
                    receipt = fixtures.admitted_submit(store, document)
                store.close()
                store = self.store("restart")
                self.assertEqual(fixtures.admitted_submit(store, document), receipt)
                vector, context = self.vector_for(store, "implementation")
                self.assertEqual(vector, ("2", (4 if generation == 3 else 2) * 1024**3))
                self.assertEqual(context["execution_limits"]["compatibility_generation"], generation)
                stage_id = submission.stages_of(store, test_templates.JOB)[0]["stage_id"]
                prior = episodes_of(store, stage_id)[-1]
                episodes.end_episode(store, prior, "expired", 1)
                ended = episodes_of(store, stage_id)[-1]
                episodes.open_next(store, stage_id, ended)
                retried, retry_context = self.vector_for(store, "implementation")
                self.assertEqual(retried, vector)
                self.assertNotEqual(retry_context["attempt_id"], context["attempt_id"])
                self.assertEqual(retry_context["execution_limits"], context["execution_limits"])

    def test_design_review_uses_its_phase_not_shared_review_role(self):
        from baton_v12.job_manager import role_contract
        config = test_templates.configuration()
        config["profiles"]["design"] = dict(config["profiles"]["implementation"])
        request = test_templates.request(template=role_contract.DESIGN_TEMPLATE_2,
            overrides={"execution_limits": {"worker_resources": {
                "design-review": {"cpu_millis": 250, "memory_bytes": 1024**3},
                "review": {"cpu_millis": 1000, "memory_bytes": 2 * 1024**3}}}})
        held = templates.resolve(request, configuration=config)
        store = self.store()
        fixtures.admitted_submit(store, templates.submission_for_admission(held))
        self.assertEqual(self.vector_for(store, "design-review")[0], ("0.25", 1024**3))
        self.assertEqual(self.vector_for(store, "review")[0], ("1", 2 * 1024**3))

    def test_invalid_and_excessive_requests_refuse_before_admission(self):
        for key, value in (("cpu_millis", 0), ("cpu_millis", True), ("cpu_millis", 0.5), ("cpu_millis", "2"), ("cpu_millis", 2001), ("memory_bytes", -1), ("memory_bytes", 4 * 1024**3 + 1), ("memory_bytes", None), ("memory_bytes", 2**54)):
            with self.subTest(key=key, value=value), self.assertRaises(ContractRefusal):
                self.resolve({"implementation": {key: value}})
        for bad in ({"unknown": {}}, {"implementation": {"memory_swap": 123}}, {"integration": {"cpu_millis": 1}}):
            with self.subTest(bad=bad), self.assertRaises(ContractRefusal):
                self.resolve(bad)
        with self.assertRaises(ContractRefusal):
            self.resolve(ceiling={"cpu_millis": True, "memory_bytes": 1024**3})

    def test_profile_ceiling_and_partial_request(self):
        bound = {"cpu_millis": 6000, "memory_bytes": 8 * 1024**3}
        held = self.resolve({"implementation": {"cpu_millis": 4500, "memory_bytes": 6 * 1024**3}, "review": {"cpu_millis": 250}}, bound)
        store = self.store()
        fixtures.admitted_submit(store, templates.submission_for_admission(held))
        self.assertEqual(self.vector_for(store, "implementation")[0], ("4.5", 6 * 1024**3))
        self.assertEqual(self.vector_for(store, "review")[0], ("0.25", 4 * 1024**3))
        forged = copy.deepcopy(held["submission"])
        forged["jobs"][0]["execution_limits"]["worker_resources"]["implementation"]["cpu_millis"] = 6001
        self.job_path = os.path.join(self.root, "refusal.sqlite3")
        empty = self.store()
        with self.assertRaisesRegex(ContractRefusal, "worker cpu_millis exceeds profile ceiling 6000"):
            fixtures.admitted_submit(empty, forged)
        self.assertEqual(submission.job_rows(empty), [])

    def test_changed_pool_ceiling_refuses_launch_but_keeps_recovery_adapter(self):
        store = self.store()
        fixtures.admitted_submit(store, templates.submission_for_admission(self.resolve()))
        with self.assertRaisesRegex(ContractRefusal, "exceeds profile ceiling"):
            self.vector_for(store, "implementation", {"cpu_millis": 1000, "memory_bytes": 2 * 1024**3})
        self.assertEqual(self.last_engine.vectors, [])
        self.assertEqual(self.last_adapter.resource_caps, worker_resources.DEFAULT)
        # Recovery inspection is still available: the new launch refusal must
        # not strand an existing runtime behind a constructor failure.
        self.last_adapter.list({"labels": dict(test_oci.LABELS)})
        self.assertTrue(self.last_engine.vectors)

    def test_template_roles_can_choose_different_caps_for_same_role(self):
        base = templates.template_document(templates.IMPLEMENTATION_REVIEW)
        registry = dict(templates.TEMPLATES)
        for name, cpu in (("small", 500), ("large", 1750)):
            definition = copy.deepcopy(base)
            definition["version"] = name
            definition["roles"][0]["resource_limits"] = {"cpu_millis": cpu}
            # A custom template names its own phases (SCH-1b, verify-001).
            for role, phase in zip(definition["roles"], ("Implementation", "Review")):
                role["phase"] = phase
            templates.check_template(definition)
            registry[name] = definition
        with patch.object(templates, "TEMPLATES", registry):
            small = self.resolve(template="small")
            large = self.resolve(template="large")
            self.assertEqual(small["execution_limits"]["requested"]["worker_resources"]["implementation"]["cpu_millis"], 500)
            self.assertEqual(large["execution_limits"]["requested"]["worker_resources"]["implementation"]["cpu_millis"], 1750)
            override = self.resolve({"implementation": {"cpu_millis": 1000}}, template="small")
            self.assertEqual(override["execution_limits"]["requested"]["worker_resources"]["implementation"]["cpu_millis"], 1000)


class InstalledProfiles(unittest.TestCase):
    def test_pool_composition_pins_bounds_and_changes_profile_digest(self):
        from tests.tools import test_pool
        fixture = test_pool.ComposingCase()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        default = fixture.composing()["worker"]["deployment"]
        bound = {"cpu_millis": 6000, "memory_bytes": 8 * 1024**3}
        custom_worker = fixture.composing(resource_bounds=bound)["worker"]
        custom = custom_worker["deployment"]
        self.assertEqual(default["resource_bounds"], worker_resources.DEFAULT)
        self.assertEqual(custom["resource_bounds"], bound)
        self.assertNotEqual(default["profile_digest"], custom["profile_digest"])
        from tools import pool
        with self.assertRaises(pool.PoolRefusal):
            fixture.composing(resource_bounds={"cpu_millis": True, "memory_bytes": 4 * 1024**3})
        from tools import single_worker
        from tools import pool
        configured = pool.admitted(fixture.held, custom_worker, "principal:resource-test")["deployment"]
        configured["nominated_source"] = fixture.checkout
        self.assertEqual(single_worker._held(configured)["resource_bounds"], bound)

    def test_serving_uses_each_jobs_admitted_caps(self):
        fixture = test_execution_limits.TheComposedObservationAdoptsTwoJobsConfiguredLaunches()
        fixture.A = {"worker_resources": {"implementation": {"cpu_millis": 750, "memory_bytes": 1024**3}}}
        fixture.B = {"worker_resources": {"implementation": {"cpu_millis": 1250, "memory_bytes": 3 * 1024**3}}}
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        held, stages, exchanges = fixture._served()
        for job, cpu, ram in (("job-a", "0.75", 1024**3), ("job-b", "1.25", 3 * 1024**3)):
            attempt = stages[job]["attempt_id"]
            vectors = [argv for argv in fixture.case.engine.starts if f"baton.v12.runtime_attempt_id={attempt}" in argv]
            self.assertEqual(len(vectors), 1)
            argv = vectors[0]
            self.assertEqual(argv[argv.index("--cpus") + 1], cpu)
            self.assertEqual(argv[argv.index("--memory") + 1], str(ram))
