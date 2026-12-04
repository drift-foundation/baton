"""Git-aware sealed input driver for the manager's private verifier.

Admission supplies the exact task bytes, immutable input seal, accepted object
source and verifier pins. No provider workspace or candidate-selected host path
is used. This adapter performs only source preparation, never verification.
"""
from contextlib import contextmanager
import fcntl
import json
import os
import subprocess
import time
from datetime import datetime

from baton_v12.contracts import digest, digest_of_bytes
from baton_v12 import verification_context
from baton_v12.source_profiles import checkout
from baton_v12.worker_manager import private_verifier as contract
from baton_v12.worker_manager.store import manager_signature, replayed_as_signed
from baton_v12.worker_manager.workspaces import directory_manifest
from baton_v12.job_manager import retained_verification
from tools import dogfood_operator


class GitSource:
    def __init__(self, control, *, root, admission_for, provisioner, run=subprocess.run):
        self.control, self.root, self.admission_for, self.run = control, root, admission_for, run
        self.provisioner = provisioner
        if not os.path.isabs(root) or os.path.realpath(root) != root or not os.path.isdir(root) or os.stat(root).st_mode & 0o077:
            contract.refuse("verifier source storage must be provisioned manager-private storage", "path")

    def _id(self, attempt):
        return "private-verifier-source/1:" + attempt

    def _record(self, attempt):
        return replayed_as_signed(self.control, self._id(attempt), "private-verifier-source/1", what="sealed verifier source")

    def prepare_candidate(self, attempt, held):
        admitted = self.admission_for(attempt)
        admitted_request = contract.request(admitted["request"])
        limits = admitted_request["limits"]
        now = datetime.fromisoformat(self.control._now().replace("Z", "+00:00")).timestamp()
        ceiling = min(limits["preparation_seconds"], limits["stage_deadline"] - now, limits["job_deadline"] - now)
        deadline = time.monotonic() + ceiling
        task_bytes = admitted["task_bytes"]
        task = json.loads(task_bytes)
        if task.get("schema") != verification_context.MANAGED_TASK_SCHEMA or digest_of_bytes(task_bytes) != held["pending"]["task_digest"]:
            contract.refuse("verifier task differs from the producer admission", "digest")
        context = task["verification_context"]
        verification_context.held(task, sealed=admitted["sealed"], pinned=admitted["pinned"], pairing=dogfood_operator._task_pairing)
        output = held["output"]
        claim = output["result_metadata"]["baton.git-proposal/1"]
        if any(claim[k] != held["pending"][k] for k in ("base", "head")):
            contract.refuse("sealed candidate claim differs from pending verification", "digest")
        artifact, measured = output["artifact"], output["content_manifest"]
        candidate = {"base": claim["base"], "head": claim["head"], "transport": claim["transport"],
            "artifact_id": artifact["artifact_id"], "content_digest": artifact["content_digest"],
            "tree_digest": measured["tree_digest"], "entry_count": measured["entry_count"], "locator": artifact["locator"]}
        retained_verification.candidate_source_profile(candidate)
        place, _ = retained_verification._custody_place(self.control, candidate, attempt_id=attempt)
        if directory_manifest(place)["tree_digest"] != artifact["content_digest"]:
            contract.refuse("sealed candidate bytes changed before source consumption", "digest")
        name = digest(attempt).split(":")[-1]
        with self._locked(name):
            previous = self._record(attempt)
            if previous is not None:
                if previous["producer_manifest"] != held["frozen"]["manifest_digest"] or previous["admission_digest"] != digest({k: v for k, v in admitted.items() if k != "task_bytes"}):
                    contract.refuse("verifier source admission changed on replay", "digest")
                self.check_input(previous["request"])
                return previous["request"]
            if ceiling <= 0:
                contract.refuse("verifier source preparation deadline has elapsed")
            root = os.path.join(self.root, name)
            # Partial preparation is retained for diagnosis. It cannot become
            # sealed input merely because the next process found a directory.
            if os.path.lexists(root):
                contract.refuse("partial verifier source preparation requires disposition", "operation")
            self.provisioner.prepare_source(admitted_request, root)
            if not os.path.isdir(root) or os.path.realpath(root) != root or os.listdir(root):
                contract.refuse("source provisioner did not return the empty owned source root")
            source_quota = self.provisioner.quota_bytes(admitted_request, {"source": root})
            if type(source_quota) is not int or not 0 < source_quota <= limits["storage_bytes"]:
                contract.refuse("source preparation requires an enforced quota")
            view = os.path.join(root, "view")
            home = os.path.join(root, "home")
            os.mkdir(home, 0o700)
            tree = []

            def run(argv, **kwargs):
                env = {"HOME": home, "PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8",
                       "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0"}
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    contract.refuse("verifier source preparation deadline has elapsed")
                kwargs["timeout"] = min(kwargs.get("timeout", remaining), remaining)
                answer = self.run(argv, env=env, **kwargs)
                if "checkout" in argv and answer.returncode == 0:
                    metadata = argv[argv.index("--git-dir") + 1]
                    resolved = self.run(["git", "--git-dir", metadata, "rev-parse", "HEAD^{tree}"],
                                       env=env, capture_output=True, text=True, timeout=max(0.001, deadline - time.monotonic()))
                    if resolved.returncode:
                        contract.refuse("candidate tree could not be resolved")
                    if self.run(["git", "--git-dir", metadata, "merge-base", "--is-ancestor", claim["base"], claim["head"]],
                                env=env, capture_output=True, text=True, timeout=max(0.001, deadline - time.monotonic())).returncode:
                        contract.refuse("candidate head does not descend from the declared base")
                    tree.append(resolved.stdout.strip())
                return answer

            # The operator's source driver checks base/bundle prerequisites,
            # materializes the complete candidate (including deletions/modes),
            # and checks the declared immutable inputs and layout.
            record_path = os.path.join(place, "result.json")
            with open(record_path, "rb") as reading:
                record = json.loads(reading.read(1 << 20))
            if record.get("head") != claim["head"] or record.get("base") != claim["base"]:
                contract.refuse("sealed proposal differs from its candidate claim", "digest")
            observation = verification_context.held_observation({"changed": record.get("candidate_changed"), "removed": record.get("candidate_removed")})
            observation = dict(observation, head=claim["head"], entry_head=record.get("entry_head"))
            transport = os.path.join(place, contract._relative(claim["transport"]))
            dogfood_operator.operator_view(view, task=task, sealed=admitted["sealed"], seal_root=admitted["seal_root"],
                observation=observation, objects=admitted["objects"], transport=transport, runner=run)
            if len(tree) != 1:
                contract.refuse("verifier source driver resolved no unique Git tree")
            manifest = directory_manifest(view)
            wanted = contract.request(admitted["request"])
            wanted["source"].update(seal=held["frozen"]["manifest_digest"], base=claim["base"], head=claim["head"], tree=tree[0],
                manifest_digest=artifact["content_digest"], context_digest=digest(context))
            if wanted["command"]["cwd"] != context["working_directory"] or wanted["command"]["import_roots"] != context["import_roots"]:
                contract.refuse("verifier command layout differs from the admitted task")
            value = {"producer_manifest": held["frozen"]["manifest_digest"], "request": wanted,
                     "admission_digest": digest({k: v for k, v in admitted.items() if k != "task_bytes"}),
                     "view": view, "view_digest": manifest["tree_digest"], "context": context,
                     "executable_paths": self._executables(view)}
            self.control.transact(self._id(attempt), "private-verifier-source/1",
                manager_signature("private-verifier-source/1", value), lambda connection: value)
            return wanted

    @contextmanager
    def _locked(self, name):
        fd = os.open(os.path.join(self.root, name + ".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def source(self, request):
        value = self._record(request["identity"]["producer_attempt"])
        if value is None or any(value["request"]["source"][k] != request["source"][k] for k in ("seal", "base", "head", "tree", "manifest_digest", "inputs_digest", "context_digest")):
            contract.refuse("verifier request has no matching immutable source", "digest")
        return value

    def check_input(self, request):
        value = self.source(request)
        if directory_manifest(value["view"])["tree_digest"] != value["view_digest"] or self._executables(value["view"]) != value["executable_paths"]:
            contract.refuse("sealed verification input changed", "digest")
        return value

    @staticmethod
    def _executables(root):
        return sorted(os.path.relpath(os.path.join(place, name), root)
            for place, directories, files in os.walk(root, followlinks=False) for name in files
            if os.stat(os.path.join(place, name), follow_symlinks=False).st_mode & 0o111)
