"""Real host composition and Git bytes; simulated Docker/quota/mount boundary.

Producer-assignment and custody lookup owners are supplied fixture bindings;
ordinary-ending tests exercise those real owners. No engine or image qualification is claimed. The quota/mount doubles deliberately
stand at the deployment boundary that a disposable real engine must qualify.
"""
import copy
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from baton_v12.contracts import ContractRefusal, digest, digest_of_bytes
from baton_v12.worker_manager import private_verifier, tokens
from baton_v12.worker_manager.store import ControlStore
from baton_v12.worker_manager.workspaces import directory_manifest
from tests.manager import test_private_verifier
from tools import private_verifier_storage, private_verifier_engine, private_verifier_resources


class HostComposition(unittest.TestCase):
    def setUp(self):
        self.room = tempfile.TemporaryDirectory(prefix="managed-verifier-host-")
        self.addCleanup(self.room.cleanup)
        self.root = Path(self.room.name)
        self.control = ControlStore.open(str(self.root / "control.sqlite3"), incarnation="fixture", clock=lambda: "2026-12-04T00:00:00.000Z")
        self.addCleanup(lambda: self.control.close())
        for name in ("repo", "proposal", "source", "evidence", "locks", "runtime"):
            (self.root / name).mkdir(mode=0o700)
        self.repo = self.root / "repo"
        self.git("init", "-q")
        self.git("config", "user.name", "Verifier fixture")
        self.git("config", "user.email", "verifier-fixture@baton.invalid")
        (self.repo / "old.txt").write_text("removed\n")
        (self.repo / "v12/python").mkdir(parents=True)
        (self.repo / "v12/python/requirements.lock").write_text("fixture lock\n")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD").strip()
        (self.repo / "old.txt").unlink()
        (self.repo / "run.sh").write_text("#!/bin/sh\nexit 0\n")
        (self.repo / "run.sh").chmod(0o755)
        self.git("add", "-A")
        self.git("commit", "-qm", "candidate")
        self.head = self.git("rev-parse", "HEAD").strip()
        self.git("bundle", "create", str(self.root / "proposal/objects.bundle"), self.base + "..HEAD")
        context = {"working_directory": "candidate", "candidate_destination": "candidate",
            "candidate": {"profile": "git", "declared_base": self.base, "pins": []},
            "import_roots": [], "required_paths": ["run.sh"], "inputs": []}
        task = {"schema": "baton.dogfood-task/4", "task_id": "task", "instructions": "fixture",
            "source_root": "/input/source", "source_profile": "git", "declared_base": self.base,
            "verification": ["sh", "run.sh"], "verification_context": context}
        task_bytes = json.dumps(task).encode()
        (self.root / "proposal/result.json").write_text(json.dumps({"schema": "baton.dogfood-proposal/4",
            "base": self.base, "head": self.head, "entry_head": self.base,
            "candidate_changed": [{"path": "run.sh", "content_digest": digest_of_bytes((self.repo / "run.sh").read_bytes())}],
            "candidate_removed": ["old.txt"]}))
        measured = directory_manifest(str(self.root / "proposal"))
        request, _ = test_private_verifier.completed()
        request["identity"].update(producer_attempt="producer", task_digest=digest_of_bytes(task_bytes), input_digest="input")
        request["source"].update(base=self.base, head=self.head)
        request["command"].update(argv=["sh", "run.sh"], cwd="candidate", accounting_required=False)
        request["limits"].update(stage_deadline=1796342700, job_deadline=1796342700, command_seconds=60,
            preparation_seconds=60, lease_seconds=120, clock_origin="2026-12-04T00:00:00Z", output_bytes=4096)
        self.admission = {"task_bytes": task_bytes, "request": request, "sealed": {}, "pinned": {},
            "objects": str(self.repo / ".git"), "seal_root": str(self.root / "proposal")}
        self.held = {"frozen": {"result_id": "result", "manifest_digest": "seal", "disposition": "completed"},
            "manifest": {"input_manifest_digest": "input"},
            "pending": {"task_id": "task", "task_digest": digest_of_bytes(task_bytes), "argv": ["sh", "run.sh"],
                "base": self.base, "head": self.head, "state": "pending"},
            "output": {"artifact": {"artifact_id": "producer:proposal", "content_digest": measured["tree_digest"], "locator": "fixture"},
                "content_manifest": measured, "result_metadata": {"baton.git-proposal/1": {
                    "base": self.base, "head": self.head, "transport": "objects.bundle", "recap": "fixture"}}}}
        self.created, self.execs, self.stops = [], [], []
        self.status = 0
        self.lost = False
        self.container = None
        self.runtime_roots = {}
        self.root_sets = {}
        self.cancel_during_command = False
        self.accounting = None
        self.quota = request["limits"]["storage_bytes"]
        self.service = private_verifier_storage.compose(self.control, source_root=str(self.root / "source"),
            evidence_root=str(self.root / "evidence"), lock_root=str(self.root / "locks"),
            admission_for=lambda attempt: copy.deepcopy(self.admission), admitted=lambda request: True,
            provisioner=self, api=self, uid=65532, gid=65532)
        self.service.engine.clock = lambda: 1796342401
        self.addCleanup(mock.patch.stopall)
        mock.patch("baton_v12.worker_manager.private_verifier.validate_producer").start()
        mock.patch("baton_v12.job_manager.retained_verification._custody_place", return_value=(str(self.root / "proposal"), "fixture")).start()
        mock.patch("tools.private_verifier_storage.os.statvfs", return_value=SimpleNamespace(f_flag=os.ST_NODEV | os.ST_NOSUID)).start()
        mock.patch("tools.private_verifier_storage.source_boundary.check_disk_backed").start()

    def git(self, *args):
        result = subprocess.run(["git", "-C", str(self.repo), *args], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def roots(self, request, *, uid, gid):
        key = digest(request).split(":")[-1]
        if key not in self.root_sets:
            root = self.root / "runtime" / key
            root.mkdir(mode=0o700)
            self.root_sets[key] = {}
            for name in ("input", "work", "scratch", "home", "evidence"):
                path = root / name
                path.mkdir(mode=0o700)
                self.root_sets[key][name] = str(path)
        self.runtime_roots = self.root_sets[key]
        return self.runtime_roots

    def prepare_source(self, request, root):
        os.mkdir(root, 0o700)

    def quota_bytes(self, request, roots):
        return self.quota

    def call(self, method, path, body=None, **kwargs):
        if path.startswith("/images/") and path.endswith("/json"):
            return {"Id": "sha256:" + "a" * 64}
        if path.startswith("/containers/create"):
            self.created.append(body)
            self.container = {"Id": "container-" + str(len(self.created)), "Image": body["Image"], "Config": {"Labels": body["Labels"]}, "State": {"Running": False, "Status": "created", "ExitCode": 0}}
            return {"Id": self.container["Id"]}
        if path.startswith("/containers/") and path.endswith("/start"):
            self.container["State"].update(Running=True, Status="running")
            return {}
        if "/stop?" in path:
            self.stops.append(path)
            self.container["State"].update(Running=False, Status="exited")
            return {}
        if path.startswith("/containers/") and path.endswith("/json"):
            return copy.deepcopy(self.container)
        if path.startswith("/containers/") and path.endswith("/exec"):
            self.execs.append(body)
            return {"Id": str(len(self.execs))}
        if path.startswith("/exec/"):
            return {"ContainerID": self.container["Id"], "Running": False, "ExitCode": 0 if int(path.split("/")[2]) % 2 else self.status}
        self.fail("unexpected Docker operation " + path)

    def start_exec(self, execution, *, timeout, sink):
        sink(1, b"simulated child output\n")
        if self.accounting is not None and int(execution) % 2 == 0:
            (Path(self.runtime_roots["evidence"]) / "accounting.json").write_text(json.dumps(self.accounting))
        if self.cancel_during_command and execution == "2":
            self.cancel_during_command = False
            request = self.service.custody.source._record("producer")["request"]
            self.service.cancel(request)
        if self.lost and execution == "2":
            self.lost = False
            raise ContractRefusal("ambiguous", "operation", "simulated lost stream")

    def response_adapter(self):
        """Simulated HTTP transport, real DockerAPI response classification."""
        fixture = self
        self.http_statuses = []
        self.crash_after_stop = False
        class Connection:
            def __init__(self, *args):
                pass

            def request(self, method, path, body=None, headers=None):
                self.method, self.path = method, path
                self.body = None if body is None else json.loads(body)

            def getresponse(self):
                stopped = "/stop?" in self.path
                already = stopped and fixture.container["State"]["Running"] is False
                value = fixture.call(self.method, self.path, self.body)
                status = 304 if already else 204 if stopped else 200
                fixture.http_statuses.append((self.method, self.path, status))
                if stopped and fixture.crash_after_stop:
                    fixture.crash_after_stop = False
                    raise RuntimeError("simulated restart after Docker stopped, before reply")
                return SimpleNamespace(status=status, read=lambda size: b"" if stopped else json.dumps(value).encode())

            def close(self):
                pass
        transport = mock.patch.object(private_verifier_engine, "UnixConnection", Connection)
        transport.start()
        self.addCleanup(transport.stop)
        api = private_verifier_engine.DockerAPI("/simulated/docker.sock")
        api.start_exec = self.start_exec
        self.service.engine.api = self.service.resources.api = api

    def reopen(self):
        self.control.close()
        self.control = ControlStore.open(str(self.root / "control.sqlite3"), incarnation="restarted", clock=lambda: "2026-12-04T00:00:02.000Z")
        old = self.service
        self.service = private_verifier_storage.compose(self.control, source_root=str(self.root / "source"),
            evidence_root=str(self.root / "evidence"), lock_root=str(self.root / "locks"),
            admission_for=lambda attempt: copy.deepcopy(self.admission), admitted=lambda request: True,
            provisioner=self, api=old.engine.api, uid=65532, gid=65532)
        self.service.engine.clock = lambda: 1796342402

    def test_http_304_cancel_completion_and_restart_settle_once(self):
        self.response_adapter()
        self.cancel_during_command = True
        with mock.patch.object(tokens, "returned", wraps=tokens.returned) as returned:
            with self.assertRaises(ContractRefusal):
                self.verify()
            request = self.service.custody.source._record("producer")["request"]
            result = self.service._result(request)
            self.assertTrue(result["cancelled"])
            self.assertEqual(result["exit_status"], 0)
            retained = self.service.custody.read_streams(request, result)
            self.reopen()
            self.assertEqual(self.service.advance(request), result)
            self.assertEqual(self.service.custody.read_streams(request, result), retained)
            with self.assertRaises(ContractRefusal):
                self.service.review_handoff(request)
            self.assertEqual(returned.call_count, 1)
        self.assertEqual(len(self.created), 1)
        self.assertEqual(len(self.execs), 2)
        self.assertIn(304, [entry[2] for entry in self.http_statuses])

    def test_http_stop_reply_loss_reopens_and_replays_without_command(self):
        self.response_adapter()
        self.cancel_during_command = True
        self.crash_after_stop = True
        with self.assertRaises(RuntimeError):
            self.verify()
        request = self.service.custody.source._record("producer")["request"]
        lease = self.service.resources.lease(request)
        self.assertFalse(tokens.token_of(self.control, lease["domain"], lease["generation"])["returned"])
        self.reopen()
        with mock.patch.object(tokens, "returned", wraps=tokens.returned) as returned:
            result = self.service.advance(request)
            self.assertTrue(result["cancelled"])
            self.assertEqual(self.service.advance(request), result)
            self.assertEqual(returned.call_count, 1)
        self.assertEqual(len(self.created), 1)
        self.assertEqual(len(self.execs), 2)
        self.assertIn(304, [entry[2] for entry in self.http_statuses])

    def test_http_304_uncertain_or_foreign_inspection_keeps_token_held(self):
        self.response_adapter()
        self.cancel_during_command = True
        self.crash_after_stop = True
        with self.assertRaises(RuntimeError):
            self.verify()
        request = self.service.custody.source._record("producer")["request"]
        runtime = self.service._read(request, "runtime")
        lease = self.service.resources.lease(request)
        original = copy.deepcopy(self.container)
        variants = [None, {}, dict(original, Id="foreign")]
        for state in ({}, {"Running": True, "Status": "running"}, {"Running": False, "Status": "created"}, {"Running": False, "Status": "paused"}):
            variants.append(dict(original, State=state))
        for key in ("baton.verifier.request", "baton.verifier.operation"):
            value = copy.deepcopy(original)
            value["Config"]["Labels"][key] = "foreign"
            variants.append(value)
        original_call = self.call
        for value in variants:
            with self.subTest(observation=value):
                def call(method, path, body=None):
                    if method == "GET" and path.endswith("/json"):
                        return value
                    return original_call(method, path, body)
                with mock.patch.object(self, "call", side_effect=call):
                    with self.assertRaises(ContractRefusal):
                        self.service.engine.stop(request, runtime)
                self.assertFalse(tokens.token_of(self.control, lease["domain"], lease["generation"])["returned"])
                self.assertIsNone(self.service._result(request))
                with self.assertRaises(ContractRefusal):
                    tokens.acquire(self.control, lease["domain"], operation="conflicting", execution="other", permission=lease["permission"])
        self.assertEqual(len(self.execs), 2)

    def verify(self):
        return self.service.verify_candidate(attempt_id="producer", held=self.held)

    def test_joined_host_composition_preserves_deletion_mode_and_one_result(self):
        answer = self.verify()
        view = Path(self.runtime_roots["input"]) / "view/candidate"
        self.assertFalse((view / "old.txt").exists())
        self.assertTrue((view / "run.sh").stat().st_mode & 0o111)
        self.assertEqual(answer["result"]["exit_status"], 0)
        self.assertEqual(self.verify(), answer)
        self.assertEqual(len(self.created), 1)
        self.assertEqual(len(self.execs), 2)
        lease = self.service.resources.lease(answer["request"])
        self.assertTrue(tokens.token_of(self.control, lease["domain"], lease["generation"])["returned"])
        targets = {m["Target"] for m in self.created[0]["HostConfig"]["Mounts"]}
        self.assertEqual(targets, {"/input", "/work", "/scratch", "/home/verifier", "/evidence"})

    def test_required_ledger_is_retained_and_missing_accounting_refuses(self):
        from tools.parallel_test import account
        self.admission["request"]["command"]["accounting_required"] = True
        self.accounting = account(["fixture.test"], [{"label": "fixture", "executed": ["fixture.test"]}])
        answer = self.verify()
        self.assertEqual(answer["result"]["accounting"]["passed"], 1)
        self.assertEqual(self.verify(), answer)
        retained = Path(self.service.custody._evidence_root(answer["request"])) / "accounting.json"
        retained.write_text("{}")
        with self.assertRaises(ContractRefusal):
            self.verify()

    def test_required_missing_ledger_never_passes(self):
        self.admission["request"]["command"]["accounting_required"] = True
        with self.assertRaises(ContractRefusal):
            self.verify()
        self.assertEqual(len(self.execs), 2)

    def test_explicit_deployment_factory_shares_the_service(self):
        document = {"factory": "fixture:ports", "configuration": {"profile": "fixture"}}
        build = mock.Mock(return_value={"service": self.service, "retained_request_for": lambda **kw: None})
        with mock.patch("importlib.import_module", return_value=SimpleNamespace(ports=build)):
            ports = private_verifier_storage.deployment_ports(document, deployment=self)
        self.assertIs(ports["service"], self.service)
        build.assert_called_once_with(configuration=document["configuration"], deployment=self)
        with self.assertRaises(ContractRefusal):
            private_verifier_storage.configured_factory(dict(document, unexpected=True))

    def test_source_mode_drift_refuses_replay(self):
        answer = self.verify()
        source = self.service.custody.source.source(answer["request"])
        (Path(source["view"]) / "candidate/run.sh").chmod(0o600)
        with self.assertRaises(ContractRefusal):
            self.verify()
        self.assertEqual(len(self.created), 1)

    def test_missing_enforced_quota_refuses_before_container(self):
        self.quota = None
        with self.assertRaises(ContractRefusal):
            self.verify()
        self.assertFalse(self.created)

    def test_interrupted_exec_stops_and_cannot_pass_or_redispatch(self):
        self.lost = True
        with self.assertRaises(ContractRefusal):
            self.verify()
        with self.assertRaises(ContractRefusal):
            self.verify()
        self.assertEqual(len(self.execs), 2)
        self.assertTrue(self.stops)

    def test_cancel_during_command_fences_token_and_retains_cancelled_result(self):
        self.cancel_during_command = True
        with self.assertRaises(ContractRefusal):
            self.verify()
        request = self.service.custody.source._record("producer")["request"]
        result = self.service._result(request)
        self.assertTrue(result["cancelled"])
        lease = self.service.resources.lease(request)
        token = tokens.token_of(self.control, lease["domain"], lease["generation"])
        self.assertIsNotNone(token["settlement_fence"])
        self.assertTrue(token["returned"])
        with self.assertRaises(ContractRefusal):
            self.verify()
        self.assertEqual(len(self.execs), 2)

    def legacy_recovery(self):
        from tools.recovery_execution import ManagedCommandRunner
        from baton_v12.job_manager.retained_verification import context_digest
        task = json.loads(self.admission["task_bytes"])
        task["schema"] = "baton.dogfood-task/2"
        task["source_root"] = "source"
        del task["verification_context"]
        task["verification"] = ["sh", "historically-failed.sh"]
        self.admission["task_bytes"] = json.dumps(task).encode()
        self.admission["request"]["identity"]["task_digest"] = digest_of_bytes(self.admission["task_bytes"])
        proposal = self.root / "proposal/result.json"
        record = json.loads(proposal.read_bytes())
        record["schema"] = "baton.dogfood-proposal/2"
        del record["candidate_changed"], record["candidate_removed"]
        proposal.write_text(json.dumps(record))
        measured = directory_manifest(str(proposal.parent))
        self.held["output"]["artifact"]["content_digest"] = measured["tree_digest"]
        self.held["output"]["content_manifest"] = measured
        manifest = dict(self.held["manifest"], result_id="result", outputs=[self.held["output"]])
        mock.patch("baton_v12.worker_manager.output.frozen_output_of", return_value=self.held["frozen"]).start()
        mock.patch("baton_v12.worker_manager.manifests.load_manifest", return_value=manifest).start()
        context = {"schema": "baton.v12.recovery-verification-context/2", "working_directory": "candidate",
            "environment": {}, "tool": {"kind": "oci-image", "selector": self.admission["request"]["toolchain"]["image"]},
            "runtime": {"kind": "docker", "isolation": "private-verifier/1"}}
        held = {"job_id": "recovery-job", "verification_attempt_id": "fresh-verifier", "decision_id": "approval",
                "correction": {"argv": ["sh", "run.sh"], "context_digest": context_digest(context)}}
        candidate = {"base": self.base, "head": self.head, "content_digest": measured["tree_digest"],
                     "artifact_id": "producer:proposal", "output": "proposal"}
        wanted = copy.deepcopy(self.admission["request"])
        wanted["identity"].update(job=held["job_id"], attempt=held["verification_attempt_id"], operation="fresh-operation", purpose="retained-recovery")
        wanted["source"].update(seal="seal", manifest_digest=candidate["content_digest"])
        wanted["limits"]["decision_digest"] = digest({"decision_id": held["decision_id"], "correction": held["correction"]})
        runner = ManagedCommandRunner({}, service=self.service, request_for=lambda **kw: copy.deepcopy(wanted), streams=self.service.custody.read_streams)
        return runner, wanted, dict(held=held, candidate=candidate, context=context, ceiling=60)

    def test_legacy_source_without_managed_record_preserves_history_and_replays(self):
        runner, wanted, arguments = self.legacy_recovery()
        task = self.admission["task_bytes"]
        frozen = copy.deepcopy(self.held)
        self.assertIsNone(self.service.custody.source._record("producer"))
        answer = runner.run_managed(**arguments)
        self.assertEqual(answer["exit_status"], 0)
        source = self.service.custody.source._record("fresh-verifier")
        self.assertEqual(source["request"]["identity"]["attempt"], "fresh-verifier")
        self.assertEqual(source["request"]["source"]["tree"], self.git("rev-parse", "HEAD^{tree}").strip())
        view = Path(source["view"]) / "candidate"
        self.assertFalse((view / "old.txt").exists())
        self.assertTrue((view / "run.sh").stat().st_mode & 0o111)
        self.assertEqual(runner.run_managed(**arguments), answer)
        self.assertEqual(len(self.created), 1)
        self.assertEqual(len(self.execs), 2)
        self.assertEqual(self.admission["task_bytes"], task)
        self.assertEqual(self.held, frozen)
        self.assertIsNone(self.service.custody.source._record("producer"))
        self.assertIsNotNone(self.service._read(source["request"], "review-handoff"))

    def test_legacy_mismatches_refuse_before_execution(self):
        runner, wanted, arguments = self.legacy_recovery()
        for member, key, replacement in (("command", "argv", ["sh", "wrong.sh"]),
                ("source", "head", self.base), ("source", "manifest_digest", "wrong"),
                ("toolchain", "image", "sha256:" + "f" * 64),
                ("identity", "task_digest", "wrong")):
            with self.subTest(member=member, key=key):
                old = wanted[member][key]
                wanted[member][key] = replacement
                with self.assertRaises(ContractRefusal):
                    runner.run_managed(**arguments)
                wanted[member][key] = old
                self.assertFalse(self.created)
                self.assertIsNone(self.service.custody.source._record("fresh-verifier"))

    def test_legacy_failed_verifier_has_no_review_handoff(self):
        runner, wanted, arguments = self.legacy_recovery()
        self.status = 7
        self.assertEqual(runner.run_managed(**arguments)["exit_status"], 7)
        request = self.service.custody.source._record("fresh-verifier")["request"]
        self.assertIsNone(self.service._read(request, "review-handoff"))
        self.assertEqual(runner.run_managed(**arguments)["exit_status"], 7)
        self.assertEqual(len(self.execs), 2)

    def test_retained_adapter_uses_same_seal_and_fresh_engine_execution(self):
        from tools.recovery_execution import ManagedCommandRunner
        from baton_v12.job_manager.retained_verification import context_digest
        self.status = 7
        failed = self.verify()
        original = copy.deepcopy(failed["request"])
        context = {"schema": "baton.v12.recovery-verification-context/2", "working_directory": "candidate",
            "environment": {}, "tool": {"kind": "oci-image", "selector": original["toolchain"]["image"]},
            "runtime": {"kind": "docker", "isolation": "private-verifier/1"}}
        held = {"job_id": "recovery-job", "verification_attempt_id": "recovery-attempt", "decision_id": "owner-decision",
                "correction": {"argv": original["command"]["argv"], "context_digest": context_digest(context)}}
        candidate = {"base": self.base, "head": self.head, "content_digest": original["source"]["manifest_digest"],
                     "artifact_id": "producer:proposal", "output": "proposal"}
        def request_for(**kwargs):
            wanted = copy.deepcopy(original)
            wanted["identity"].update(job="recovery-job", attempt="recovery-attempt", operation="recovery-operation", purpose="retained-recovery")
            wanted["limits"]["decision_digest"] = digest({"decision_id": held["decision_id"], "correction": held["correction"]})
            return wanted
        runner = ManagedCommandRunner({}, service=self.service, request_for=request_for, streams=self.service.custody.read_streams)
        self.status = 0
        answer = runner.run_managed(held=held, candidate=candidate, context=context, ceiling=60)
        self.assertEqual(answer["exit_status"], 0)
        self.assertEqual(self.service._result(original)["exit_status"], 7)
        self.assertEqual(len(self.created), 2)
        self.assertEqual(len(self.execs), 4)
        recovered = self.service._result(request_for())
        self.assertNotEqual(recovered["runtime"]["id"], failed["result"]["runtime"]["id"])
        self.assertEqual(recovered["seal"], failed["result"]["seal"])
        self.assertEqual(runner.run_managed(held=held, candidate=candidate, context=context, ceiling=60), answer)
        self.assertEqual(len(self.execs), 4)


    def test_profile_base_materialization_is_separate_and_replayed(self):
        from tests.verification_profiles import modern
        # Add metadata to a new accepted base in this disposable repository.
        (self.repo / 'v12/python/pyproject.toml').write_text('requires-python = ">=3.13"\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'profile base')
        head = self.git('rev-parse', 'HEAD').strip()
        wanted = modern(copy.deepcopy(self.admission['request']), preflight=True)
        wanted['identity'].update(attempt='base-verifier', operation='base-operation', job='job', producer_attempt='coding-attempt')
        wanted['source'].update(head=head, tree=self.git('rev-parse', 'HEAD^{tree}').strip())
        admitted = copy.deepcopy(self.admission)
        task = json.loads(admitted['task_bytes'])
        wanted['source']['context_digest'] = digest(task['verification_context'])
        admitted['request'] = wanted
        class Admission:
            def preflight(inner, stage, job, profile):
                return copy.deepcopy(admitted)
        self.service.custody.source.admission_for = Admission()
        stage = {'attempt_id': 'coding-attempt', 'job_id': 'job'}
        measured = self.service.custody.prepare_base(stage, {}, wanted['profile'])
        self.assertNotEqual(measured['toolchain']['metadata_digest'], wanted['toolchain']['metadata_digest'])
        self.assertEqual(self.service.custody.prepare_base(stage, {}, wanted['profile']), measured)
        original_call = self.call
        def outside_transaction(*args, **kwargs):
            self.assertFalse(self.control._connection.in_transaction)
            return original_call(*args, **kwargs)
        with mock.patch.object(self, 'call', side_effect=outside_transaction):
            ready = self.service.preflight(measured)
        self.service.authorize_coding(measured, ready)
        expired = copy.deepcopy(measured)
        expired['limits']['stage_deadline'] = 1
        self.assertFalse(self.service.resources.dispatch_permitted(expired))
        self.assertEqual(len(self.execs), 1)  # preparation only, never a fake test command
        self.assertEqual(self.execs[0]['User'], '65532:65532')
        self.assertIn('JUST_TEMPDIR=/scratch/tmp', self.execs[0]['Env'])
        self.assertEqual(ready['invocation'], 'coding-attempt')
        admitted['request']['source']['head'] = self.base
        with self.assertRaises(ContractRefusal):
            self.service.custody.prepare_base(stage, {}, wanted['profile'])
        self.assertEqual(len(self.created), 1)

    def test_candidate_metadata_is_measured_and_missing_or_linked_inputs_refuse(self):
        from tests.verification_profiles import modern
        from tools.private_verifier_source import GitSource
        view = self.root / 'metadata-view'
        distribution = view / 'candidate/v12/python'
        distribution.mkdir(parents=True)
        wanted = modern(copy.deepcopy(self.admission['request']))
        context = {'candidate_destination': 'candidate'}
        for lock in ('old pin', 'new pin'):
            (distribution / 'requirements.lock').write_text(lock)
            (distribution / 'pyproject.toml').write_text('requires-python = ">=3.13"')
            GitSource._measure_environment(wanted, str(view), context)
            self.assertEqual(wanted['toolchain']['lock_digest'], digest_of_bytes(lock.encode()))
        (distribution / 'requirements.lock').unlink()
        with self.assertRaisesRegex(ContractRefusal, 'lock-invalid'):
            GitSource._measure_environment(wanted, str(view), context)
        (distribution / 'requirements.lock').symlink_to(distribution / 'pyproject.toml')
        with self.assertRaises(ContractRefusal):
            GitSource._measure_environment(wanted, str(view), context)


class DockerResponses(unittest.TestCase):
    def test_304_is_stop_specific_and_other_errors_remain_closed(self):
        api = private_verifier_engine.DockerAPI("/simulated/docker.sock")
        for method, path, status in (("POST", "/containers/exact/stop?t=30", 304),
                ("POST", "/containers/exact/start", 304), ("GET", "/containers/exact/json", 304),
                ("POST", "/exec/exact/start", 304), ("POST", "/containers/exact/stop?t=30", 409),
                ("POST", "/containers/exact/stop?t=30", 500), ("POST", "/containers/exact/stop?t=30", 404)):
            with self.subTest(method=method, path=path, status=status):
                connection = mock.Mock()
                connection.getresponse.return_value = SimpleNamespace(status=status, read=lambda size: b"")
                with mock.patch.object(private_verifier_engine, "UnixConnection", return_value=connection):
                    if status == 404:
                        self.assertIsNone(api.call(method, path))
                    elif status == 304 and "/stop?" in path:
                        self.assertEqual(api.call(method, path), {})
                    else:
                        with self.assertRaises(ContractRefusal):
                            api.call(method, path)
                connection.close.assert_called_once()
