"""Private verifier input/output custody and provisioned storage consumption.

The provisioner is a trusted deployment capability: it must establish and query
an enforced per-execution quota. This adapter independently checks containment,
mount properties and bytes. A free-space estimate cannot satisfy the capability.
"""
from contextlib import contextmanager
import json
import hashlib
import os

from baton_v12.contracts import canonical_bytes, digest, digest_of_bytes
from baton_v12.worker_manager import private_verifier as contract, source_boundary
from baton_v12.worker_manager.store import manager_signature, replayed_as_signed
from baton_v12.worker_manager.workspaces import copied_manifest, directory_manifest
from tools.private_verifier_resources import instant


class Storage:
    def __init__(self, control, *, root, source, provisioner):
        self.control, self.root, self.source, self.provisioner = control, root, source, provisioner
        if not os.path.isabs(root) or os.path.realpath(root) != root or not os.path.isdir(root) or os.stat(root).st_mode & 0o077:
            contract.refuse("verifier evidence storage must be manager-private", "path")

    def _id(self, request, phase):
        return "private-verifier-storage/1:" + digest(request).split(":")[-1] + ":" + phase

    def _read(self, request, phase):
        return replayed_as_signed(self.control, self._id(request, phase), "private-verifier-storage/1", what="verifier storage " + phase)

    def _write(self, request, phase, value):
        kind = "private-verifier-storage/1"
        return self.control.transact(self._id(request, phase), kind, manager_signature(kind, value), lambda connection: value)

    def _evidence_root(self, request):
        root = os.path.join(self.root, digest(request).split(":")[-1])
        os.makedirs(root, mode=0o700, exist_ok=True)
        if os.path.realpath(root) != root:
            contract.refuse("verifier evidence root is substituted", "path")
        return root

    def prepare_base(self, stage, job, profile):
        return self.source.prepare_base(stage, job, profile)

    def prepare_candidate(self, attempt, held):
        return self.source.prepare_candidate(attempt, held)

    def prepare_retained(self, request, *, candidate):
        return self.source.prepare_retained(request, candidate=candidate)

    def check_input(self, request):
        return self.source.check_input(request)

    def prepare_runtime(self, request, *, uid, gid):
        source = self.check_input(request)
        # Provisioning has its own idempotent operation and must return the
        # exact same roots after a lost reply. It may not allocate substitutes.
        roots = self.provisioner.roots(request, uid=uid, gid=gid)
        if set(roots) != {"input", "work", "scratch", "home", "evidence"}:
            contract.refuse("provisioner returned an unsupported root set", "schema")
        paths = list(roots.values())
        for path in paths:
            if not os.path.isabs(path) or os.path.realpath(path) != path or not os.path.isdir(path):
                contract.refuse("verifier runtime root is substituted", "path")
            if path == self.root or path.startswith(self.root + "/") or self.root.startswith(path + "/"):
                contract.refuse("container storage overlaps manager evidence", "path")
            source_root = self.source.root
            if path == source_root or path.startswith(source_root + "/") or source_root.startswith(path + "/"):
                contract.refuse("container storage overlaps sealed source custody", "path")
            source_boundary.check_disk_backed(path, what="private verifier storage")
            flags = os.statvfs(path).f_flag
            if (request["schema"] == contract.REQUEST_SCHEMA and flags & os.ST_NOEXEC) or not flags & os.ST_NODEV or not flags & os.ST_NOSUID:
                contract.refuse("verifier storage requires executable nodev,nosuid disk mounts")
        if any(a == b or a.startswith(b + "/") or b.startswith(a + "/") for i, a in enumerate(paths) for b in paths[i + 1:]):
            contract.refuse("verifier runtime roots overlap", "path")
        enforced = self.provisioner.quota_bytes(request, roots)
        if type(enforced) is not int or enforced <= 0 or enforced > request["limits"]["storage_bytes"]:
            contract.refuse("verifier storage has no matching enforced quota")
        previous = self._read(request, "prepared")
        if previous is not None:
            if previous["roots"] != roots or directory_manifest(roots["input"])["tree_digest"] != previous["input_digest"] or self.source._executables(os.path.join(roots["input"], "view")) != source["executable_paths"]:
                contract.refuse("verifier runtime input changed on replay", "digest")
            return roots
        if any(os.listdir(path) for path in paths):
            contract.refuse("unprepared verifier runtime roots must be empty")
        destination = os.path.join(roots["input"], "view")
        measured = copied_manifest(source["view"], destination)
        if measured["tree_digest"] != source["view_digest"]:
            contract.refuse("verifier input copy differs from the seal", "digest")
        for name, document in (("request.json", request), ("context.json", source["context"])):
            with open(os.path.join(roots["input"], name), "xb") as writing:
                writing.write(canonical_bytes(document))
        # Input is readable to the configured non-root verifier, never writable
        # through its bind. Writable roots are provisioned for that uid/gid.
        for root, directories, files in os.walk(roots["input"], followlinks=False):
            os.chmod(root, 0o755)
            for name in files:
                path = os.path.join(root, name)
                if os.path.islink(path):
                    contract.refuse("verifier source contains a symlink", "path")
                relative = os.path.relpath(path, os.path.join(roots["input"], "view"))
                os.chmod(path, 0o755 if relative in source["executable_paths"] else 0o644)
        self._write(request, "prepared", {"roots": roots, "quota_bytes": enforced, "view_digest": source["view_digest"], "input_digest": directory_manifest(roots["input"])["tree_digest"]})
        return roots

    @contextmanager
    def streams(self, request, phase):
        if phase not in ("prepare", "command"):
            contract.refuse("unsupported verifier stream phase", "schema")
        root = self._evidence_root(request)
        # Four bounded files across both execs. Container code cannot reach
        # these host spool files through any mounted root.
        limit = request["limits"]["output_bytes"] // 4
        counts = {1: 0, 2: 0}
        hashes = {1: hashlib.sha256(), 2: hashlib.sha256()}
        files = {number: open(os.path.join(root, phase + "-" + name), "xb") for number, name in ((1, "stdout"), (2, "stderr"))}
        def sink(number, block):
            if number not in files or type(block) is not bytes:
                contract.refuse("invalid verifier stream frame", "schema")
            remaining = max(0, limit - counts[number])
            files[number].write(block[:remaining])
            hashes[number].update(block[:remaining])
            counts[number] += len(block)
        try:
            yield sink
        finally:
            for opened in files.values():
                opened.flush()
                os.fsync(opened.fileno())
                opened.close()
            # Only credential-free verifier streams cross the observation boundary.
            # These host-owned files outlive the container; worker/provider logs do not.
            self._write(request, phase + "-stream-locators", {stream: {"locator": os.path.join(root, phase + "-" + stream), "digest": "sha256:" + hashes[number].hexdigest(), "bytes": min(counts[number], limit)} for number, stream in ((1, "stdout"), (2, "stderr"))})
            self._write(request, phase + "-streams", {"stdout_bytes": counts[1], "stderr_bytes": counts[2], "truncated": any(v > limit for v in counts.values())})

    def read_streams(self, request, result):
        root = self._evidence_root(request)
        values = {}
        for stream in ("stdout", "stderr"):
            path = os.path.join(root, "command-" + stream)
            with open(path, "rb") as reading:
                values[stream] = reading.read(request["limits"]["output_bytes"] + 1)
        return values

    def _evidence(self, request):
        root = self._evidence_root(request)
        values = {}
        for phase in ("prepare", "command"):
            streams = self._read(request, phase + "-streams")
            if streams is None:
                continue
            values[phase] = dict(streams)
            for stream in ("stdout", "stderr"):
                with open(os.path.join(root, phase + "-" + stream), "rb") as reading:
                    raw = reading.read(request["limits"]["output_bytes"] + 1)
                if len(raw) > request["limits"]["output_bytes"]:
                    contract.refuse("retained verifier output exceeds its bound")
                values[phase][stream + "_digest"] = digest_of_bytes(raw)
        accounting = os.path.join(root, "accounting.json")
        if os.path.isfile(accounting):
            with open(accounting, "rb") as reading:
                raw = reading.read(request["limits"]["output_bytes"] + 1)
            if len(raw) > request["limits"]["output_bytes"]:
                contract.refuse("retained accounting exceeds its bound")
            values["accounting"] = {"digest": digest_of_bytes(raw), "truncated": False}
        return values

    def result(self, request, runtime, *, prepared, command, container):
        # Copy accounting only after positive cessation. It is child evidence,
        # not an engine observation, and remains bound to the retained result.
        roots = self._read(request, "prepared")["roots"]
        path = os.path.join(roots["evidence"], "accounting.json")
        accounting = None
        if os.path.isfile(path) and not os.path.islink(path):
            with open(path, "rb") as reading:
                raw = reading.read(request["limits"]["output_bytes"] + 1)
            if len(raw) > request["limits"]["output_bytes"]:
                contract.refuse("verifier accounting exceeds its output limit")
            retained = os.path.join(self._evidence_root(request), "accounting.json")
            if os.path.exists(retained):
                with open(retained, "rb") as reading:
                    if reading.read(len(raw) + 1) != raw:
                        contract.refuse("verifier accounting changed on replay", "digest")
            else:
                with open(retained, "xb") as writing:
                    writing.write(raw)
            try:
                accounting = json.loads(raw)
            except (ValueError, TypeError):
                pass
        if request['schema'] != contract.REQUEST_SCHEMA and prepared['exit_status'] != 0:
            causes = ('tool-unavailable', 'python-incompatible', 'venv-absent', 'venv-incomplete',
                'venv-stale', 'venv-foreign', 'venv-broken', 'lock-invalid', 'wheels-unavailable',
                'dependency-invalid', 'scratch-not-disk', 'scratch-unwritable', 'scratch-noexec',
                'interpreter-probe-failed', 'shebang-probe-failed', 'setup-timed-out')
            status = prepared['exit_status']
            cause = causes[status - 80] if type(status) is int and 80 <= status < 80 + len(causes) else 'setup-unknown'
            if prepared.get('timed_out'):
                cause = 'setup-timed-out'
            self._write(request, 'setup-diagnostic', {'schema': 'baton.verifier-setup-diagnostic/1',
                'cause': cause, 'request_digest': digest(request), 'job': request['identity']['job'],
                'phase': request['identity']['stage'], 'profile_digest': request['toolchain']['profile_digest'],
                'source_digest': digest(request['source']), 'lock_digest': request['toolchain']['lock_digest'],
                'step': 'prepare-and-probe', 'prepare_exit_status': status, 'command_started': False,
                'action': 'repair-selected-verifier-and-start-new-settled-operation',
                'evidence_digest': digest(self._evidence(request))})
        evidence = self._evidence(request)
        command_streams = evidence.get("command", {})
        engine_origin = prepared.get("started_at", prepared["ended_at"])
        ended = prepared["ended_at"] if command is None else command["ended_at"]
        service = contract.Service(self.control, resources=None, engine=None, custody=None)
        lease = service._read(request, "lease")
        counts = {"required": request["command"]["accounting_required"], "collected": 0, "executed": 0, "passed": 0,
                  "failed": 0, "errors": 0, "skipped": 0, "unaccounted": 0}
        if type(accounting) is dict:
            if set(accounting) == set(contract.ACCOUNTING_MEMBERS):
                counts = dict(accounting, required=request["command"]["accounting_required"])
            elif type(accounting.get("ok")) is bool:
                # The supported parallel_test ledger preserves test identities;
                # counts summarize it, while custody retains the full ledger.
                sequences = ("collected", "executed", "passed", "failed", "errors", "stray_errors",
                             "expected_failures", "unexpected_successes", "duplicates", "unaccounted", "uncollected")
                mappings = ("optional_skipped", "required_skipped", "fixture_skipped", "fixture_errors")
                if all(type(accounting.get(k)) is list for k in sequences) and all(type(accounting.get(k)) is dict for k in mappings):
                    counts.update({k: len(accounting[k]) for k in ("collected", "executed", "passed", "failed", "errors")})
                    counts["errors"] += len(accounting["stray_errors"]) + len(accounting["fixture_errors"])
                    counts["skipped"] = sum(len(accounting[k]) for k in ("optional_skipped", "required_skipped", "fixture_skipped"))
                    counts["unaccounted"] = sum(len(accounting[k]) for k in ("duplicates", "unaccounted", "uncollected", "expected_failures", "unexpected_successes")) + int(not accounting["ok"])
        return contract.result({"schema": contract.RESULT_SCHEMA, "request_digest": digest(request),
            "seal": request["source"]["seal"], "runtime": {"id": runtime["id"], "operation": request["identity"]["operation"],
                "generation": lease["generation"], "container_exit_status": container["State"].get("ExitCode")},
            "context": "ready" if prepared["exit_status"] == 0 else "refused", "command_started": command is not None and command.get("command_started", True),
            "exit_status": None if command is None else command["exit_status"], "signal": None,
            "timed_out": bool(prepared.get("timed_out") or (command or {}).get("timed_out")), "cancelled": service._read(request, "fence") is not None, "interrupted": bool(prepared.get("interrupted") or (command or {}).get("interrupted")),
            "started_at": instant(engine_origin), "ended_at": instant(ended), "duration_millis": max(0, int((ended - engine_origin) * 1000)),
            "cessation": "confirmed", "cleanup": "pending",
            "evidence": {"manifest_digest": digest(evidence), "stdout_digest": command_streams.get("stdout_digest", digest_of_bytes(b"")),
                "stderr_digest": command_streams.get("stderr_digest", digest_of_bytes(b"")), "truncated": any(v["truncated"] for v in evidence.values())},
            "accounting": counts})

    def setup_diagnostic(self, request):
        return self._read(request, 'setup-diagnostic')

    def retain_result(self, request, seen):
        # Unknown-runtime observations remain separate from the settled result.
        self._write(request, "result-" + digest(seen).split(":")[-1], seen)

    def check_result(self, request, seen):
        if self._read(request, "result-" + digest(seen).split(":")[-1]) != seen:
            contract.refuse("verifier result has no retained custody", "digest")
        evidence = self._evidence(request)
        if digest(evidence) != seen["evidence"]["manifest_digest"]:
            contract.refuse("retained verifier evidence changed", "digest")
        return digest(evidence)


def compose(control, *, source_root, evidence_root, lock_root, admission_for, admitted, provisioner, api, uid, gid, temp_space=None):
    """Compose the same concrete service for ordinary and retained adapters.

    Provisioner and admission capabilities are explicit deployment inputs. This
    function neither installs an instance nor selects a live engine operation.
    `temp_space` (05J) is the capability answering the pool's (bytes,
    command) temp-space setting, resolved at each exec, that the engine polls
    the verifier's /scratch against. `deployment_ports` binds the deployment's
    own; an engine left without one refuses before executing anything.
    """
    from tools.private_verifier_source import GitSource
    from tools.private_verifier_resources import Resources
    from tools.private_verifier_engine import Engine
    source = GitSource(control, root=source_root, admission_for=admission_for, provisioner=provisioner)
    storage = Storage(control, root=evidence_root, source=source, provisioner=provisioner)
    resources = Resources(control, root=lock_root, api=api, admitted=admitted)
    engine = Engine(control, api=api, storage=storage, resources=resources, uid=uid, gid=gid, temp_space=temp_space)
    return contract.Service(control, resources=resources, engine=engine, custody=storage)


def configured_factory(document):
    """A trusted host factory, never a producer-selected module or path."""
    from baton_v12.worker_manager import boundaries
    held = boundaries.document(document, "private verifier deployment", required=("factory", "configuration"))
    name = held["factory"]
    if type(name) is not str or name.count(":") != 1 or any(not part or not all(word.isidentifier() for word in part.split(".")) for part in name.split(":")):
        contract.refuse("private verifier factory must name module:attribute", "schema")
    if type(held["configuration"]) is not dict:
        contract.refuse("private verifier factory configuration must be an object", "schema")
    return dict(held)


def deployment_ports(document, *, deployment):
    """Load explicit deployment capabilities for both execution paths.

    The selected host factory owns admission and physical provisioning, and may
    use compose above. It receives no worker input as configuration. Importing
    this factory is a trusted deployment operation, like the stage factory itself.
    """
    import importlib
    held = configured_factory(document)
    module, attribute = held["factory"].split(":")
    factory = getattr(importlib.import_module(module), attribute)
    ports = factory(configuration=held["configuration"], deployment=deployment)
    if type(ports) is not dict or set(ports) != {"service", "retained_request_for"} or not isinstance(ports["service"], contract.Service) or not callable(ports["retained_request_for"]):
        contract.refuse("private verifier factory must supply the shared Service and retained request admission", "schema")
    # 05J: THE DEPLOYMENT'S OWN TEMP-SPACE SETTING, resolved per exec from the
    # installed instance its Job store belongs to -- never a default size.
    engine = ports["service"].engine
    jobs = getattr(deployment, "jobs", None)
    if hasattr(engine, "temp_space") and jobs is not None:
        from tools.single_worker import temp_space_source
        engine.temp_space = lambda: temp_space_source(jobs)
    return ports
