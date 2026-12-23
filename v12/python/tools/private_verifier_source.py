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
from baton_v12.job_manager import failure_analysis, retained_verification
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

    def prepare_base(self, stage, job, profile):
        """Admission owns the selected checkpoint, never a provider workspace.

        The deployment capability reads current phase/line authority and returns
        exact sealed task/context and immutable Git objects for this invocation.
        Calling it again before dispatch detects cancellation and selection drift.
        """
        admission = getattr(self.admission_for, 'preflight', None)
        if admission is None:
            contract.refuse('Verifier setup error: profile-unavailable; configure selected-base admission', 'precondition')
        admitted = admission(stage, job, profile)
        wanted = contract.request(admitted['request'])
        if (wanted['schema'] != contract.PREFLIGHT_SCHEMA or wanted['profile'] != profile
                or wanted['identity']['producer_attempt'] != stage['attempt_id']
                or wanted['identity']['job'] != stage['job_id']):
            contract.refuse('base preflight differs from selected invocation', 'digest')
        task_bytes = admitted['task_bytes']
        if digest_of_bytes(task_bytes) != wanted['identity']['task_digest']:
            contract.refuse('base task differs from admission', 'digest')
        task = json.loads(task_bytes)
        # 084D1: the producer's own journalled assignment context says whether its checkpoint delivers; an
        # intermediate one takes no verification gate, so no context is built for it.
        from baton_v12.job_manager import native_handoffs
        assigned = native_handoffs.delivered_stage(self.control, stage['attempt_id'])
        verification_context.held(task, sealed=admitted['sealed'], pinned=admitted['pinned'], pairing=dogfood_operator._task_pairing,
                                  checkpoint=None if assigned is None else assigned['checkpoint'])
        context = task['verification_context']
        if digest(context) != wanted['source']['context_digest']:
            contract.refuse('base preflight context changed', 'digest')
        key = wanted['identity']['attempt']
        name = digest(key).split(':')[-1]
        with self._locked(name):
            previous = self._record(key)
            if previous is not None:
                self._measure_environment(wanted, previous['view'], context)
                if previous['request'] != wanted:
                    contract.refuse('base preflight binding changed', 'digest')
                self.check_input(wanted)
                return wanted
            root = os.path.join(self.root, name)
            if os.path.lexists(root):
                contract.refuse('partial base preparation requires settlement', 'operation')
            self.provisioner.prepare_source(wanted, root)
            if os.path.realpath(root) != root or not os.path.isdir(root) or os.listdir(root):
                contract.refuse('base preparation requires an empty owned root', 'path')
            quota = self.provisioner.quota_bytes(wanted, {'source': root})
            if type(quota) is not int or not 0 < quota <= wanted['limits']['storage_bytes']:
                contract.refuse('base source requires enforced storage quota')
            now = datetime.fromisoformat(self.control._now().replace('Z', '+00:00')).timestamp()
            deadline = time.monotonic() + min(wanted['limits']['preparation_seconds'], wanted['limits']['stage_deadline'] - now, wanted['limits']['job_deadline'] - now)
            view = os.path.join(root, 'view')
            os.mkdir(view, 0o700)
            destination = os.path.join(view, contract._relative(context['candidate_destination']))
            os.makedirs(destination, mode=0o700)
            metadata = os.path.join(root, 'objects')
            env = {'HOME': root, 'PATH': '/usr/local/bin:/usr/bin:/bin', 'LANG': 'C.UTF-8',
                   'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_TERMINAL_PROMPT': '0'}
            def run(words):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    contract.refuse('base preparation deadline expired')
                done = self.run(words, env=env, capture_output=True, text=True, timeout=remaining)
                if done.returncode:
                    contract.refuse('base Git materialization failed')
                return done.stdout.strip()
            run(['git', 'init', '--bare', metadata])
            git = ['git', '--git-dir', metadata, '--work-tree', destination, '-c', 'core.hooksPath=/dev/null']
            run(git + ['fetch', '--no-tags', '--no-recurse-submodules', admitted['objects'], wanted['source']['head']])
            tree = run(git + ['rev-parse', 'FETCH_HEAD^{tree}'])
            if tree != wanted['source']['tree']:
                contract.refuse('selected base tree changed', 'digest')
            run(git + ['merge-base', '--is-ancestor', wanted['source']['base'], wanted['source']['head']])
            run(git + ['checkout', '--force', '--detach', wanted['source']['head']])
            self._regular_view(view)
            # The view has no Git metadata. Declared inputs are separately sealed.
            import shutil
            for entry in context['inputs']:
                held = admitted['sealed'][entry['name']]
                into = os.path.join(view, contract._relative(entry['destination']))
                os.makedirs(os.path.dirname(into), exist_ok=True)
                shutil.copyfile(os.path.join(admitted['seal_root'], contract._relative(held['place'])), into)
                with open(into, 'rb') as reading:
                    if digest_of_bytes(reading.read()) != held['content_digest']:
                        contract.refuse('declared preflight input changed', 'digest')
            verification_context.answered(verification_context.view_plan(context, observation={'changed': [], 'removed': []}), isdir=lambda path: os.path.isdir(os.path.join(view, path)), exists=lambda path: os.path.lexists(os.path.join(view, path)), digest=lambda path: dogfood_operator._view_digest(view, path))
            self._measure_environment(wanted, view, context)
            value = {'request': wanted, 'view': view, 'view_digest': directory_manifest(view)['tree_digest'],
                     'context': context, 'executable_paths': self._executables(view)}
            self.control.transact(self._id(key), 'private-verifier-source/1', manager_signature('private-verifier-source/1', value), lambda connection: value)
            return wanted

    @staticmethod
    def _regular_view(view):
        import stat
        for root, directories, files in os.walk(view, followlinks=False):
            for name in directories + files:
                mode = os.lstat(os.path.join(root, name)).st_mode
                if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                    contract.refuse('verifier view contains a nonregular entry', 'path')

    @staticmethod
    def _measure_environment(wanted, view, context):
        if wanted['schema'] == contract.REQUEST_SCHEMA:
            return
        GitSource._regular_view(view)
        distribution = os.path.join(view, contract._relative(context['candidate_destination']), 'v12/python')
        for name, member in (('requirements.lock', 'lock_digest'), ('pyproject.toml', 'metadata_digest')):
            try:
                with open(os.path.join(distribution, name), 'rb') as reading:
                    measured = digest_of_bytes(reading.read())
            except OSError:
                contract.refuse('Verifier setup error: lock-invalid; restore candidate metadata through review', 'precondition')
            wanted['toolchain'][member] = measured

    def prepare_candidate(self, attempt, held):
        return self._prepare(attempt, held, self.admission_for(attempt))

    def prepare_retained(self, wanted, *, candidate):
        """Prepare an old frozen Git proposal for a fresh admitted verification.

        The original task stays /2. The layout below belongs only to this new
        source record; it is never written into producer or failure evidence.
        """
        from baton_v12.worker_manager.output import frozen_output_of
        from baton_v12.worker_manager.manifests import load_manifest
        wanted = contract.request(wanted)
        attempt = wanted["identity"]["producer_attempt"]
        if self._record(attempt) is not None:
            self.check_input(wanted)
            return wanted
        admitted = dict(self.admission_for(attempt))
        original = contract.request(admitted["request"])
        task = dogfood_operator.held_task(json.loads(admitted["task_bytes"]))
        if task["schema"] != verification_context.LEGACY_TASK_SCHEMA:
            contract.refuse("retained source preparation requires the historical /2 task")
        frozen = frozen_output_of(self.control, attempt)
        if frozen is None:
            contract.refuse("retained source preparation requires frozen producer custody")
        manifest = load_manifest(self.control, frozen["manifest_digest"], "resultManifest")
        outputs = [one for one in manifest["outputs"] if one["artifact"] is not None and one["artifact"]["artifact_id"] == candidate["artifact_id"]]
        if len(outputs) != 1:
            contract.refuse("retained source requires one frozen candidate")
        output = outputs[0]
        claim = output["result_metadata"]["baton.git-proposal/1"]
        # 06R (DESIGN FILE-6): Baton's line base and commit, never the claim's.
        objects = failure_analysis.baton_candidate(self.control, attempt, None, claim)
        if (wanted["identity"]["purpose"] != "retained-recovery"
                or wanted["identity"]["attempt"] == attempt
                or any(wanted["identity"][k] != original["identity"][k] for k in ("authority", "work", "generation", "line", "checkpoint", "task_digest", "input_digest", "producer_attempt"))
                or digest_of_bytes(admitted["task_bytes"]) != wanted["identity"]["task_digest"]
                or manifest["input_manifest_digest"] != wanted["identity"]["input_digest"]
                or manifest["result_id"] != frozen["result_id"]
                or wanted["source"]["seal"] != frozen["manifest_digest"]
                or task["declared_base"] != objects["base"]
                or task["source_profile"] not in ("git", "git-line")
                or any(wanted["source"][k] != objects[k] or candidate[k] != objects[k] for k in ("base", "head"))
                or wanted["source"]["manifest_digest"] != output["artifact"]["content_digest"]
                or candidate["content_digest"] != output["artifact"]["content_digest"]):
            contract.refuse("retained source differs from the frozen producer and admission", "digest")
        held = {"frozen": frozen, "manifest": manifest, "output": output}
        contract.validate_producer(self.control, attempt, wanted, held)
        if wanted["command"]["cwd"] != "candidate" or wanted["command"]["import_roots"]:
            contract.refuse("legacy retained Git verification requires the candidate root and no import roots")
        context = {"working_directory": "candidate", "candidate_destination": "candidate",
            "candidate": {"profile": "git", "declared_base": objects["base"], "pins": []},
            "import_roots": [], "required_paths": [], "inputs": []}
        admitted["request"] = wanted
        return self._prepare(attempt, held, admitted, recovery_context=context)

    def _baton_bundle(self, attempt, base, head, into, run):
        """06R: a bundle of Baton's commit `head` over `base`, made by Baton
        from its own line repository (never a worker's)."""
        from baton_v12.checkpoint_profiles import closed_vector
        _line, repository = failure_analysis.baton_line_repository(self.control, attempt)
        current = run(closed_vector(repository, "rev-parse", "--verify", "HEAD^{commit}"), capture_output=True, text=True)
        if current.returncode or current.stdout.strip() != head:
            contract.refuse("Baton's line has moved past the candidate commit; inspect the Run again", "digest")
        made = run(closed_vector(repository, "bundle", "create", into, "HEAD", "^" + base), capture_output=True, text=True)
        if made.returncode:
            contract.refuse("Baton could not bundle its candidate commit from its line repository")
        return into

    def _prepare(self, attempt, held, admitted, *, recovery_context=None):
        admitted_request = contract.request(admitted["request"])
        limits = admitted_request["limits"]
        now = datetime.fromisoformat(self.control._now().replace("Z", "+00:00")).timestamp()
        ceiling = min(limits["preparation_seconds"], limits["stage_deadline"] - now, limits["job_deadline"] - now)
        deadline = time.monotonic() + ceiling
        task_bytes = admitted["task_bytes"]
        task = json.loads(task_bytes)
        if recovery_context is None and (task.get("schema") != verification_context.MANAGED_TASK_SCHEMA or digest_of_bytes(task_bytes) != held["pending"]["task_digest"]):
            contract.refuse("verifier task differs from the producer admission", "digest")
        context = task["verification_context"] if recovery_context is None else recovery_context
        if recovery_context is None:
            verification_context.held(task, sealed=admitted["sealed"], pinned=admitted["pinned"], pairing=dogfood_operator._task_pairing)
        output = held["output"]
        claim = output["result_metadata"]["baton.git-proposal/1"]
        # 06R (DESIGN FILE-6): Baton's line base and commit, never the claim's.
        objects = failure_analysis.baton_candidate(self.control, attempt, None, claim)
        base, head = objects["base"], objects["head"]
        if recovery_context is None and any(objects[k] != held["pending"][k] for k in ("base", "head")):
            contract.refuse("sealed candidate claim differs from pending verification", "digest")
        artifact, measured = output["artifact"], output["content_manifest"]
        candidate = {"base": base, "head": head, "transport": objects["transport"],
            "artifact_id": artifact["artifact_id"], "content_digest": artifact["content_digest"],
            "tree_digest": measured["tree_digest"], "entry_count": measured["entry_count"], "locator": artifact["locator"]}
        retained_verification.candidate_source_profile(candidate)
        place, _ = retained_verification._custody_place(self.control, candidate, attempt_id=attempt)
        if directory_manifest(place)["tree_digest"] != artifact["content_digest"]:
            contract.refuse("sealed candidate bytes changed before source consumption", "digest")
        record_key = attempt if recovery_context is None else admitted_request["identity"]["attempt"]
        name = digest(record_key).split(":")[-1]
        with self._locked(name):
            previous = self._record(record_key)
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
                from baton_v12 import host_git
                if isinstance(argv, host_git.Command):
                    # 07C: Baton's line repository is read only through host_git.
                    return host_git.run(argv, **kwargs)
                answer = self.run(argv, env=env, **kwargs)
                if "checkout" in argv and answer.returncode == 0:
                    metadata = argv[argv.index("--git-dir") + 1]
                    resolved = self.run(["git", "--git-dir", metadata, "rev-parse", "HEAD^{tree}"],
                                       env=env, capture_output=True, text=True, timeout=max(0.001, deadline - time.monotonic()))
                    if resolved.returncode:
                        contract.refuse("candidate tree could not be resolved")
                    if self.run(["git", "--git-dir", metadata, "merge-base", "--is-ancestor", base, head],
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
            # 06R/06O rule D: always Baton's own bundle of its commit, from
            # Baton's line repository (`baton_candidate` refused a line with no
            # Baton capture); the worker's record names no objects to check.
            record = dict(record, entry_head=None)
            transport = self._baton_bundle(attempt, base, head, os.path.join(root, "baton-candidate.bundle"), run)
            if recovery_context is None:
                observation = verification_context.held_observation({"changed": record.get("candidate_changed"), "removed": record.get("candidate_removed")})
                observation = dict(observation, head=head, entry_head=record.get("entry_head"))
                dogfood_operator.operator_view(view, task=task, sealed=admitted["sealed"], seal_root=admitted["seal_root"],
                    observation=observation, objects=admitted["objects"], transport=transport, runner=run)
            else:
                # /2 has no per-file context observations. Git transport and
                # the exact head tree prove the complete source, including
                # removals and executable modes; do not invent /3 observations.
                dogfood_operator._view_resolved(os.path.join(view, "candidate"), context=context,
                    observation={"head": head, "entry_head": record.get("entry_head")},
                    objects=admitted["objects"], transport=transport, runner=run)
            if len(tree) != 1:
                contract.refuse("verifier source driver resolved no unique Git tree")
            manifest = directory_manifest(view)
            wanted = contract.request(admitted["request"])
            wanted["source"].update(seal=held["frozen"]["manifest_digest"], base=base, head=head, tree=tree[0],
                manifest_digest=artifact["content_digest"], context_digest=digest(context))
            self._measure_environment(wanted, view, context)
            if wanted["command"]["cwd"] != context["working_directory"] or wanted["command"]["import_roots"] != context["import_roots"]:
                contract.refuse("verifier command layout differs from the admitted task")
            value = {"producer_manifest": held["frozen"]["manifest_digest"], "request": wanted,
                     "admission_digest": digest({k: v for k, v in admitted.items() if k != "task_bytes"}),
                     "view": view, "view_digest": manifest["tree_digest"], "context": context,
                     "executable_paths": self._executables(view)}
            self.control.transact(self._id(record_key), "private-verifier-source/1",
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
        identity = request["identity"]
        key = identity["attempt"] if identity["purpose"] in ("retained-recovery", "base-preflight") else identity["producer_attempt"]
        value = self._record(key)
        if value is None and identity["purpose"] == "retained-recovery":
            value = self._record(identity["producer_attempt"])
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
