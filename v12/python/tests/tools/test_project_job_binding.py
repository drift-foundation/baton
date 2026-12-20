"""Project admission through real disposable host, Authority and Job stores.

The installer runtime is the existing inert fixture. No providers or engines run.
Fault injection interrupts real operations; it never supplies owner receipts.
"""
import io
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest import mock
from uuid import uuid4

from baton_v12.authority import Authority
from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import creation, creation_requests
from baton_v12.worker_manager import ControlStore
from tools import instance, job_manager, project_catalog
from tests.tools import test_connected_creation


class ProjectJobBinding(test_connected_creation.ConnectedCreationCase):
    def setUp(self):
        super().setUp()
        self.installed(owner_participant="baton.slaw")
        store, _ = self.rows()
        self.selector = instance.layout(self.state)["instance"]
        self.team = str(uuid4())
        self.projects = [str(uuid4()), str(uuid4())]
        self.source = next(w["deployment"]["nominated_source"] for w in self.configuration()["workers"] if w["role"] == "implementation")
        self.catalog("register-team", team=self.team, name="Baton", operation_id="team")
        for number, project in enumerate(self.projects, 12):
            self.catalog("register-project", project=project, name=f"Baton-v{number}",
                         team=self.team, source=self.source, operation_id=f"project-{number}")

    def catalog(self, command, **operands):
        argv = [command, "--instance", self.selector]
        for name, value in operands.items():
            argv += ["--request-id" if name == "operation_id" else "--" + name.replace("_", "-"), str(value)]
        stream = io.StringIO()
        self.assertEqual(project_catalog.main(argv, stream=stream), 0, stream.getvalue())
        return json.loads(stream.getvalue())

    def argv(self, *args, **kwargs):
        kwargs.setdefault("project", self.projects[0])
        return super().argv(*args, **kwargs)

    def binding(self, receipt):
        bound = receipt["project_binding"]
        self.assertEqual(bound["team_uuid"], self.team)
        self.assertEqual(bound["source"], self.source)
        self.assertEqual(bound["job_id"], receipt["job_id"])
        self.assertEqual(bound["work_id"], receipt["work_id"])
        with Authority.open_readonly(self.owned["authority_store"]) as authority:
            self.assertEqual(authority.work_project(receipt["work_id"]), bound)
        store, _ = self.rows()
        self.assertEqual(creation.project_binding_of(store, receipt["job_id"]), bound)
        return bound

    def test_project_views_restart_readonly_shared_source_and_empty_catalog(self):
        from baton_v12.job_manager import read_status, project_views
        from tools import job_tui, job_viewer, job_status
        ids = [str(uuid4()), str(uuid4()), str(uuid4())]
        selected = [self.projects[0], self.projects[1], self.projects[0]]
        receipts = [self.answered(task="Design review", job_id=job, project=project)
                    for job, project in zip(ids, selected)]
        empty = str(uuid4())
        self.catalog("register-project", project=empty, name="Empty", team=self.team,
                     source=self.source, operation_id="empty-project")
        def read():
            return read_status(self.owned["job_store"], authority_uuid=self.owned["authority_uuid"],
                incarnation="project-reader", clock=lambda: "2026-11-29T00:00:00.000Z",
                authority_store=self.owned["authority_store"])
        # Reopen the actual stores for every observation: no service, provider or writable reader.
        from baton_v12.job_manager import JobStore
        with mock.patch.object(Authority, "open", side_effect=AssertionError("writable authority")), mock.patch.object(JobStore, "open", side_effect=AssertionError("writable jobs")):
            doc = read()
            self.assertEqual(read(), doc)
        self.assertEqual(len(doc["jobs"]), 3)
        self.assertEqual({job["project_binding"]["team_name"] for job in doc["jobs"]}, {"Baton"})
        self.assertEqual({job["project_binding"]["receipt"]["source"] for job in doc["jobs"]}, {self.source})
        for project in self.projects:
            self.assertEqual({job["job_id"] for job in project_views.select(doc, project)["jobs"]},
                             {job for job, selected_project in zip(ids, selected) if selected_project == project})
        self.assertEqual(project_views.select(doc, empty)["jobs"], [])
        self.assertEqual(project_views.select(doc, "unassigned")["jobs"], [])
        out = io.StringIO()
        self.assertEqual(job_viewer.main(["--project", self.projects[1]], source=read, stream=out), 0)
        self.assertIn("Baton-v13", out.getvalue())
        self.assertNotIn("Baton-v12", out.getvalue())
        settings = {"BATON_V12_JOB_STORE": self.owned["job_store"], "BATON_V12_CONTROL_STORE": self.owned["control_store"],
                    "BATON_V12_AUTHORITY_UUID": self.owned["authority_uuid"],
                    "BATON_V12_STAGE_EXECUTION_CONFIG": instance.layout(self.state)["deployment"]}
        # The inert installer intentionally has no execution workspace group.
        # Simulate only the unused exchange reader; project reads remain real.
        observer = SimpleNamespace(observe_exchange=lambda stage: None)
        with mock.patch("tools.stage_execution.observation_from", return_value=observer):
            self.assertEqual({row["project_binding"]["project_id"] for row in job_status.read(settings)["jobs"]}, set(self.projects))
        session = job_tui.Session(read, project=self.projects[0])
        from tests.tools.test_job_tui import read as read_session
        read_session(session)
        session.key("down")
        chosen = session.state.job_id
        from tests.tools.test_job_tui import read as read_session
        read_session(session)
        self.assertEqual(session.state.job_id, chosen)
        self.assertEqual(len(job_tui.view_of(session.snapshot, self.projects[0]).jobs), 2)
        with mock.patch.object(Authority, "open_readonly", side_effect=OSError("unavailable")):
            missing = read()
        self.assertEqual({row["project_binding"]["state"] for row in missing["jobs"]}, {"unavailable"})
        self.assertEqual(project_views.select(missing, "unassigned")["jobs"], [])
        self.assertEqual(len(project_views.select(missing, self.projects[0])["jobs"]), 2)
        for job, project, receipt in zip(ids, selected, receipts):
            self.assertEqual(self.answered(task="Design review", job_id=job, project=project), receipt)

    def test_binding_read_spans_concurrent_creation(self):
        job = str(uuid4())
        store, _ = self.rows()
        read = store.operation_record
        def admit_after_binding_read(key):
            value = read(key)
            if key == f"{creation.PROJECT_BIND_KIND}:{job}" and value is None:
                self.answered(job_id=job)
            return value

        with mock.patch.object(store, "operation_record", admit_after_binding_read):
            self.assertIsNone(creation.project_binding_of(store, job))
        self.assertEqual(creation.project_binding_of(store, job)["project_uuid"], self.projects[0])

    def test_same_name_distinct_projects_restart_exact_receipts(self):
        ids = [str(uuid4()), str(uuid4())]
        receipts = [self.answered(task="Design review", job_id=job, project=project)
                    for job, project in zip(ids, self.projects)]
        self.assertNotEqual(receipts[0]["work_id"], receipts[1]["work_id"])
        for receipt, project in zip(receipts, self.projects):
            self.assertEqual(self.binding(receipt)["project_uuid"], project)
        # Every command reopens the stores. Rename cannot rewrite an admission.
        self.catalog("rename-project", project=self.projects[0], name="New name", operation_id="rename")
        for job, project, receipt in zip(ids, self.projects, receipts):
            self.assertEqual(self.answered(task="Design review", job_id=job, project=project), receipt)
        store, _ = self.rows()
        self.assertEqual(len(creation.created_job_rows(store)), 2)

    def test_invalid_omitted_foreign_and_conflicting_project_refuse(self):
        for project in ("invalid", str(uuid4())):
            with self.assertRaises(ContractRefusal):
                self.created(project=project, job_id=str(uuid4()))
        argv = self.argv(job_id=str(uuid4()))
        index = argv.index("--project")
        del argv[index:index + 2]
        with self.assertRaisesRegex(ContractRefusal, "project"):
            job_manager.main(argv, stream=io.StringIO())
        made = self.answered()
        with self.assertRaises(ContractRefusal):
            self.created(project=self.projects[1])
        self.assertEqual(self.answered(), made)
        store, _ = self.rows()
        self.assertEqual(len(creation.created_job_rows(store)), 1)

    def test_interruption_after_reservation_and_authority_binding_resumes(self):
        from tools.creation_ports import ProjectAdmission
        for cut in ("reservation", "authority"):
            job = str(uuid4())
            original = ProjectAdmission.bind
            def interrupted(port, operands):
                if cut == "authority":
                    original(port, operands)
                raise RuntimeError("simulated process interruption")
            with mock.patch.object(ProjectAdmission, "bind", interrupted):
                with self.assertRaisesRegex(RuntimeError, "interruption"):
                    self.created(job_id=job, label="test-project")
            self.assertFalse(self.submitted(job))
            with self.assertRaises(ContractRefusal):
                self.created(job_id=job, project=self.projects[1], label="test-project")
            receipt = self.answered(job_id=job, label="test-project")
            self.binding(receipt)
            self.assertEqual(receipt, self.answered(job_id=job, label="test-project"))

    def test_serving_consumer_uses_same_binding_and_refuses_missing_selection(self):
        # Stop just before the direct consumer, retaining the real host queue.
        with mock.patch.object(job_manager, "_performed", side_effect=RuntimeError("cut")):
            with self.assertRaises(RuntimeError):
                self.created()
        store, _ = self.rows()
        held = creation_requests.pending(store)[0]
        omitted = json.loads(json.dumps(held["request"]))
        omitted["schema"] = creation.templates.REQUEST_SCHEMA
        omitted.pop("project_uuid")
        omitted["task"]["job_id"] = str(uuid4())
        creation_requests.record(store, omitted, held["place"])
        taken = SimpleNamespace(authority_uuid=self.owned["authority_uuid"], store=self.owned["job_store"], control=self.owned["control_store"])
        with ControlStore.open_readonly(self.owned["control_store"], incarnation="serving", clock=job_manager._utc_clock()) as control:
            self.assertIsNotNone(job_manager._answer_requests(taken, store, control))
        receipt = self.answered()
        self.binding(receipt)
        self.assertEqual(creation_requests.pending(store), [])
        self.assertFalse(self.submitted(omitted["task"]["job_id"]))

    def test_concurrent_exact_host_commands_create_once(self):
        job = str(uuid4())
        root = Path(__file__).resolve().parents[2]
        children = [subprocess.Popen([sys.executable, "-m", "tools.job_manager", *self.argv(job_id=job)],
                    cwd=root, env=dict(os.environ, PYTHONPATH=str(root / "src") + os.pathsep + str(root)),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
        results = []
        try:
            for child in children:
                out, err = child.communicate(timeout=45)
                self.assertEqual(child.returncode, 0, err)
                results.append(json.loads(out))
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                    child.wait()
        self.assertEqual(results[0], results[1])
        self.binding(results[0])
        store, _ = self.rows()
        self.assertEqual(len(creation.created_job_rows(store)), 1)

    def test_incompatible_source_and_foreign_owner_refuse_before_submission(self):
        from dataclasses import replace
        from baton_v12.authority import Refusal
        # Simulate withdrawal of a previously installed source. Registration
        # and refusal still use the real catalog/host boundaries and receipts.
        deployment_path = Path(instance.layout(self.state)["deployment"])
        original = deployment_path.read_bytes()
        configuration = json.loads(original)
        alternative = str(Path(self.root) / "other-installed-source")
        Path(alternative).mkdir()
        configuration["workers"][1]["deployment"]["nominated_source"] = alternative
        deployment_path.write_text(json.dumps(configuration))
        other = str(uuid4())
        try:
            self.catalog("register-project", project=other, name="Other source", team=self.team,
                         source=alternative, operation_id="other-source")
        finally:
            deployment_path.write_bytes(original)
        with self.assertRaisesRegex(ContractRefusal, "incompatible"):
            self.created(project=other)
        owner = project_catalog._authenticate(instance.read(self.selector), self.selector)
        with Authority.open(self.owned["authority_store"]) as authority:
            with self.assertRaises(Refusal):
                authority.select_job_project(replace(owner, authority_uuid=uuid4().hex), self.projects[0], self.source)
            with self.assertRaises(Refusal):
                authority.select_job_project({"participant": "baton.impl-a"}, self.projects[0], self.source)
        store, _ = self.rows()
        self.assertEqual(creation.created_job_rows(store), [])

    def test_authority_binding_uses_atomic_work_creation_and_arbitrary_operation_id(self):
        from baton_v12.authority import Refusal
        owner = project_catalog._authenticate(instance.read(self.selector), self.selector)
        job_id = str(uuid4())
        work_id = creation.generated_work_id(self.owned["authority_uuid"], job_id)
        operands = dict(instance_id=self.source, project_uuid=self.projects[0], source=self.source, job_id=job_id,
                        work_id=work_id, request_digest="sha256:" + "a" * 64,
                        route="impl", contract="v12-assignment-1", labels=["invalid label"], operation_id="ordinary-create")
        with Authority.open(self.owned["authority_store"]) as authority:
            with self.assertRaises(Refusal):
                authority.create_project_work(owner, **operands)
            self.assertIsNone(authority.work_creation(work_id))
            self.assertIsNone(authority.work_project(work_id))
            operands["labels"] = ["v12"]
            receipt = authority.create_project_work(owner, **operands)
            self.assertEqual(authority.create_project_work(owner, **operands), receipt)
            self.assertEqual(authority.work_project(work_id), receipt)
            self.assertEqual(authority.work_creation(work_id)["operation_id"], "ordinary-create")
            with self.assertRaises(Refusal):
                authority.create_project_work(owner, **dict(operands, project_uuid=self.projects[1]))
            self.assertEqual(authority.work_project(work_id), receipt)

    def test_project_registered_only_in_foreign_authority_is_refused(self):
        from baton_v12.authority.catalog import _Owner
        project = str(uuid4())
        namespace = uuid4().hex
        owner = _Owner(namespace, "fixture.owner", "fixture-owner", os.getuid(), (self.source,))
        with Authority.create(str(Path(self.root) / "foreign.sqlite3"), authority_uuid=namespace) as foreign:
            foreign.register_team(owner, self.team, "Foreign team", operation_id="team")
            foreign.register_project(owner, project, "Foreign project", self.team, self.source, operation_id="project")
        with self.assertRaisesRegex(ContractRefusal, "unknown catalog project"):
            self.created(project=project)
        store, _ = self.rows()
        self.assertEqual(creation.created_job_rows(store), [])

    def test_host_authentication_is_required_on_command_and_serving_paths(self):
        with mock.patch("tools.manual_job.os.getuid", return_value=os.getuid() + 1):
            with self.assertRaises(ContractRefusal):
                self.created()
        store, _ = self.rows()
        self.assertEqual(creation_requests.pending(store), [])
        with mock.patch.object(job_manager, "_performed", side_effect=RuntimeError("cut")):
            with self.assertRaises(RuntimeError):
                self.created()
        taken = SimpleNamespace(authority_uuid=self.owned["authority_uuid"], store=self.owned["job_store"], control=self.owned["control_store"])
        with ControlStore.open_readonly(self.owned["control_store"], incarnation="serving", clock=job_manager._utc_clock()) as control:
            with mock.patch("tools.manual_job.os.getuid", return_value=os.getuid() + 1):
                self.assertIsNone(job_manager._answer_requests(taken, store, control))
        self.assertFalse(self.submitted(test_connected_creation.fixture_job_id("job-cli-first")))
        self.binding(self.answered())

    def test_offline_binding_read_does_not_need_catalog(self):
        from baton_v12.job_manager import JobStore
        receipt = self.answered()
        authority_path = Path(self.owned["authority_store"])
        authority_path.rename(authority_path.with_suffix(".offline"))
        with JobStore.open_readonly(self.owned["job_store"], authority_uuid=self.owned["authority_uuid"],
                                   incarnation="offline", clock=job_manager._utc_clock()) as store:
            self.assertEqual(creation.project_binding_of(store, receipt["job_id"]), receipt["project_binding"])

    def test_missing_bound_snapshot_is_integrity_failure_not_unassigned(self):
        receipt = self.answered()
        store, _ = self.rows()
        # Explicit corruption fixture; no replacement receipt is minted.
        with store._connection:
            store._connection.execute("DELETE FROM operations WHERE operation_id=?", (f"{creation.PROJECT_BIND_KIND}:{receipt['job_id']}",))
        with self.assertRaisesRegex(ContractRefusal, "missing.*snapshot"):
            creation.project_binding_of(store, receipt["job_id"])
        from baton_v12.job_manager import project_views
        self.assertEqual(project_views.binding(store, receipt["job_id"])["state"], "unavailable")

    def test_pre_drain_creation_replay_at_three_cut_points_keeps_request(self):
        from baton_v12.authority import catalog, drain
        from tools.creation_ports import ProjectAdmission
        original_signature = catalog.signature_of
        original_bind = ProjectAdmission.bind
        def old_signature(kind, operands):
            return original_signature(kind, {key: value for key, value in operands.items() if key != 'instance_id'})
        for cut in ('reservation', 'authority', 'completed'):
            with self.subTest(cut=cut):
                job = str(uuid4())
                def old_bind(port, operands):
                    if cut == 'reservation':
                        raise RuntimeError('legacy interruption')
                    result = original_bind(port, operands)
                    if cut == 'authority':
                        raise RuntimeError('legacy interruption')
                    return result
                # The old catalog transaction had no permit and signed only
                # these historical operands. All receipts still come from its owner.
                with mock.patch.object(catalog, 'signature_of', old_signature), mock.patch.object(drain, 'permit', return_value=None), mock.patch.object(ProjectAdmission, 'bind', old_bind):
                    if cut == 'completed':
                        original = self.answered(job_id=job)
                    else:
                        with self.assertRaisesRegex(RuntimeError, 'legacy interruption'):
                            self.created(job_id=job)
                store, _ = self.rows()
                before = creation_requests.status(store, job)
                result = self.answered(job_id=job)
                after = creation_requests.status(store, job)
                self.assertEqual(after['request_id'], before['request_id'])
                self.assertEqual(after['request_digest'], before['request_digest'])
                self.assertEqual(result, self.answered(job_id=job))
                if cut == 'completed':
                    self.assertEqual(result, original)
                with Authority.open_readonly(self.owned['authority_store']) as authority:
                    permits = [p for p in authority.admission_permits(self.state) if p['job_id'] == job]
                    self.assertEqual(len(permits), 1 if cut == 'reservation' else 0)

    def test_original_unbound_receipt_replays_without_historical_binding(self):
        from baton_v12.job_manager import submission
        legacy = json.loads(Path(__file__).with_name("legacy_project_creation.json").read_text())
        store, _ = self.rows()
        # Import a retained baseline store record, not a newly invented receipt.
        row = legacy["reservation"]
        from tests.job_manager.fixtures import admitted_submit
        admitted_submit(store, json.loads(row["resolution"])["submission"])
        with store._connection:
            store._connection.execute("INSERT INTO template_jobs (" + ",".join(row) + ") VALUES (" + ",".join("?" for _ in row) + ")", tuple(row.values()))
        operation = legacy["operation"]
        store.transact(operation["operation_id"], operation["kind"], operation["signature"], lambda connection: legacy["receipt"])
        self.assertEqual(creation.recorded_creation(store, legacy["request"]), (True, legacy["receipt"]))
        self.assertIsNone(creation.project_binding_of(store, row["job_id"]))
        from baton_v12.job_manager import project_views, read_status
        projected = read_status(self.owned["job_store"], authority_uuid=self.owned["authority_uuid"],
                                incarnation="legacy-reader", clock=job_manager._utc_clock())
        self.assertEqual([job["job_id"] for job in project_views.select(projected, "unassigned")["jobs"]], [row["job_id"]])
        self.assertEqual(projected["jobs"][0]["project_binding"]["state"], "unassigned")
        argv = self.argv(task=legacy["request"]["task"]["task_id"], statement=legacy["request"]["task"]["statement"], job_id=row["job_id"])
        index = argv.index("--project")
        del argv[index:index + 2]
        stream = io.StringIO()
        self.assertEqual(job_manager.main(argv, stream=stream), 0)
        self.assertEqual(json.loads(stream.getvalue()), legacy["receipt"])
        # J141: that repeat names `/1`, the template the receipt resolved from the configured default (07U requires
        # one); naming any other template is a changed intent and is refused, the receipt untouched.
        changed = self.argv(task=legacy["request"]["task"]["task_id"], statement=legacy["request"]["task"]["statement"],
                            job_id=row["job_id"], template="implementation-review/2")
        index = changed.index("--project")
        del changed[index:index + 2]
        with self.assertRaisesRegex(ContractRefusal, "already the creation of a DIFFERENT request"):
            job_manager.main(changed, stream=io.StringIO())
        self.assertEqual(creation.recorded_creation(store, legacy["request"]), (True, legacy["receipt"]))
        with Authority.open_readonly(self.owned["authority_store"]) as authority:
            self.assertIsNone(authority.work_project(row["work_id"]))


if __name__ == "__main__":
    unittest.main()
