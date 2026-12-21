"""Manager-owned verification facts; never a producer claim or review verdict.

The engine and source driver are ports. Effects happen outside transactions;
intent is durable before dispatch and an uncertain dispatch is never retried.
Old producer and retained-verification records are deliberately not widened.
"""
import json

from ..contracts import ContractRefusal, canonical, digest, errors, own
from . import boundaries

REQUEST_SCHEMA = "baton.private-verifier-request/1"
PROFILE_REQUEST_SCHEMA = "baton.private-verifier-request/2"
PREFLIGHT_SCHEMA = "baton.verifier-base-preflight/1"
RESULT_SCHEMA = "baton.private-verifier-result/1"
REQUEST_MEMBERS = ("schema", "identity", "source", "toolchain", "command", "limits")
IDENTITY_MEMBERS = ("authority", "work", "job", "stage", "producer_attempt", "generation", "line", "checkpoint", "task_digest", "input_digest", "attempt", "operation", "purpose")
SOURCE_MEMBERS = ("seal", "driver", "base", "head", "tree", "manifest_digest", "inputs_digest", "context_digest")
TOOLCHAIN_MEMBERS = ("image", "platform", "entrypoint_digest", "adapter_digest", "profile_digest", "provenance_digest", "python_requirement", "lock_digest", "environment_digest")
COMMAND_MEMBERS = ("argv", "cwd", "import_roots", "environment_policy", "accounting_required")
LIMIT_MEMBERS = ("command_seconds", "preparation_seconds", "stage_deadline", "job_deadline", "clock_origin", "lease_seconds", "shutdown_seconds", "cpu_millis", "memory_bytes", "pids", "storage_bytes", "output_bytes", "network", "decision_digest")
RESULT_MEMBERS = ("schema", "request_digest", "seal", "runtime", "context", "command_started", "exit_status", "signal", "timed_out", "cancelled", "interrupted", "started_at", "ended_at", "duration_millis", "cessation", "cleanup", "evidence", "accounting")
RUNTIME_MEMBERS = ("id", "operation", "generation", "container_exit_status")
EVIDENCE_MEMBERS = ("manifest_digest", "stdout_digest", "stderr_digest", "truncated")
ACCOUNTING_MEMBERS = ("required", "collected", "executed", "passed", "failed", "errors", "skipped", "unaccounted")


def refuse(message, code="precondition"):
    category = "integrity" if code in ("schema", "digest", "path") else "ambiguous" if code == "operation" else "refused"
    errors.refuse(message, category=category, code=code)


def _closed(value, members, what):
    return boundaries.document(value, what, required=members)


def _text(value, what):
    return boundaries.text(value, what)


def _natural(value, what, minimum=0):
    if type(value) is not int or value < minimum:
        refuse(what + " must be a bounded whole number", "schema")
    return value


def _relative(value):
    _text(value, "verifier relative path")
    if value != "." and (value.startswith("/") or any(p in ("", ".", "..") for p in value.split("/"))):
        refuse("verifier path is not canonical and relative", "path")
    return value


def request(document):
    modern = isinstance(document, dict) and document.get("schema") in (PROFILE_REQUEST_SCHEMA, PREFLIGHT_SCHEMA)
    held = _closed(document, REQUEST_MEMBERS + (("profile",) if modern else ()), "private verifier request")
    if held["schema"] not in (REQUEST_SCHEMA, PROFILE_REQUEST_SCHEMA, PREFLIGHT_SCHEMA):
        refuse("unsupported private verifier request", "schema")
    for name, members in (("identity", IDENTITY_MEMBERS), ("source", SOURCE_MEMBERS), ("toolchain", TOOLCHAIN_MEMBERS), ("command", COMMAND_MEMBERS), ("limits", LIMIT_MEMBERS)):
        held[name] = _closed(held[name], members + (("metadata_digest",) if modern and name == "toolchain" else ()), "verifier " + name)
    identity = held["identity"]
    for key in IDENTITY_MEMBERS:
        if key != "generation" and not (key == "checkpoint" and identity[key] is None):
            _text(identity[key], "verifier " + key)
    _natural(identity["generation"], "producer generation", 1)
    if modern:
        from ..job_manager import verification_profiles
        profile = held["profile"]
        boundaries.document(profile, "resolved verification profile", required=("name", "revision", "digest", "origin", "configuration_digest", "configuration_revision", "project", "profile"))
        verification_profiles.registry(dict(schema=verification_profiles.REGISTRY_SCHEMA, revision=profile["configuration_revision"], project=profile["project"], profiles=[profile["profile"]], template_defaults={}, project_default=None))
        if type(profile["revision"]) is not int or any(profile[k] != profile["profile"][k] for k in ("name", "revision")) or profile["digest"] != digest(profile["profile"]) or held["toolchain"]["profile_digest"] != profile["digest"] or any(held["toolchain"][k] != profile["profile"][k] for k in ("image", "platform", "entrypoint_digest", "adapter_digest", "provenance_digest")):
            refuse("selected verifier toolchain differs from the frozen profile", "digest")
        if held["toolchain"]["environment_digest"] != digest(verification_profiles.ENVIRONMENT) or held["limits"]["decision_digest"] != profile["profile"]["limits_digest"]:
            refuse("verifier environment or limits decision differs from the selected profile", "digest")
        if profile["origin"] not in ("job", "template-default", "project-default"):
            refuse("unsupported verification origin", "schema")
    purposes = ("base-preflight",) if held["schema"] == PREFLIGHT_SCHEMA else ("ordinary", "independent-review", "retained-recovery")
    if identity["purpose"] not in purposes:
        refuse("unsupported verification purpose", "schema")
    for name in ("source", "toolchain"):
        for key, value in held[name].items():
            _text(value, name + " " + key)
    image = held["toolchain"]["image"]
    if not image.startswith("sha256:") or len(image) != 71 or any(c not in "0123456789abcdef" for c in image[7:]):
        refuse("verifier image must be an immutable sha256 image identity", "schema")
    command = held["command"]
    if type(command["argv"]) is not list or not command["argv"] or any(type(w) is not str or not w or "\0" in w for w in command["argv"]):
        refuse("verification argv is an exact nonempty word array", "schema")
    if type(command["accounting_required"]) is not bool:
        refuse("required accounting is an admission boolean", "schema")
    _relative(command["cwd"])
    if type(command["import_roots"]) is not list:
        refuse("import roots must be a list", "schema")
    for path in command["import_roots"]:
        _relative(path)
    if command["environment_policy"] != "private-verifier/1":
        refuse("unsupported verifier environment policy", "schema")
    limits = held["limits"]
    for key in LIMIT_MEMBERS:
        if key not in ("network", "decision_digest", "clock_origin"):
            _natural(limits[key], key, 1)
    _text(limits["clock_origin"], "clock origin")
    _text(limits["decision_digest"], "verification decision digest")
    if limits["network"] != "none":
        refuse("private verifier has no network", "schema")
    return held


def result(document):
    held = _closed(document, RESULT_MEMBERS, "private verifier result")
    if held["schema"] != RESULT_SCHEMA:
        refuse("unsupported private verifier result", "schema")
    for key in ("request_digest", "seal", "started_at", "ended_at"):
        _text(held[key], key)
    held["runtime"] = _closed(held["runtime"], RUNTIME_MEMBERS, "verifier runtime")
    for key in ("id", "operation"):
        _text(held["runtime"][key], "runtime " + key)
    _natural(held["runtime"]["generation"], "runtime generation", 1)
    for value in (held["exit_status"], held["signal"], held["runtime"]["container_exit_status"]):
        if value is not None:
            _natural(value, "observed exit or signal")
    for key in ("command_started", "timed_out", "cancelled", "interrupted"):
        if type(held[key]) is not bool:
            refuse(key + " is a boolean fact", "schema")
    _natural(held["duration_millis"], "duration")
    if held["context"] not in ("ready", "refused") or held["cessation"] not in ("confirmed", "unknown") or held["cleanup"] not in ("pending", "complete", "failed"):
        refuse("unsupported verifier ending", "schema")
    held["evidence"] = _closed(held["evidence"], EVIDENCE_MEMBERS, "verifier evidence")
    for key in EVIDENCE_MEMBERS:
        if key != "truncated":
            _text(held["evidence"][key], "evidence " + key)
    if type(held["evidence"]["truncated"]) is not bool:
        refuse("truncation is a boolean fact", "schema")
    held["accounting"] = _closed(held["accounting"], ACCOUNTING_MEMBERS, "verifier accounting")
    if type(held["accounting"]["required"]) is not bool:
        refuse("accounting requirement is boolean", "schema")
    for key in ACCOUNTING_MEMBERS:
        if key != "required":
            _natural(held["accounting"][key], "accounting " + key)
    return held


def consume(expected, observed, *, runtime_id, generation, evidence_digest):
    """Production result intake. Expected operands come from manager custody.

    The runtime and evidence operands MUST be manager observations, never fields
    adopted from a child-authored result. This function grants review eligibility,
    not acceptance. Incomplete facts fail closed even with container exit zero.
    """
    wanted, seen = validate_binding(expected, observed, runtime_id=runtime_id,
                                     generation=generation, evidence_digest=evidence_digest)
    if wanted["schema"] == PREFLIGHT_SCHEMA:
        refuse("base preflight is not a candidate verification result", "schema")
    if seen["context"] != "ready" or not seen["command_started"] or seen["exit_status"] != 0 or seen["signal"] is not None:
        refuse("verification has no completed passing command")
    if any(seen[k] for k in ("timed_out", "cancelled", "interrupted")) or seen["cessation"] != "confirmed":
        refuse("verification execution is unsettled or interrupted")
    accounting = seen["accounting"]
    if accounting["required"] != wanted["command"]["accounting_required"]:
        refuse("verifier accounting requirement differs from admission")
    if accounting["required"] and (not accounting["collected"] or accounting["collected"] != accounting["executed"] or accounting["executed"] != accounting["passed"] or any(accounting[k] for k in ("failed", "errors", "skipped", "unaccounted"))):
        refuse("required test accounting is incomplete")
    return {"request_digest": digest(wanted), "result_digest": digest(seen), "seal": seen["seal"], "attempt": wanted["identity"]["attempt"], "purpose": wanted["identity"]["purpose"]}


def validate_binding(expected, observed, *, runtime_id, generation, evidence_digest):
    """Identity intake shared by passing and failed completed commands."""
    wanted, seen = request(expected), result(observed)
    if seen["request_digest"] != digest(wanted) or seen["seal"] != wanted["source"]["seal"]:
        refuse("verification does not bind the sealed request", "digest")
    runtime = seen["runtime"]
    if runtime["id"] != runtime_id or runtime["generation"] != generation or runtime["operation"] != wanted["identity"]["operation"]:
        refuse("verification belongs to another runtime or launch generation", "operation-collision")
    if seen["evidence"]["manifest_digest"] != evidence_digest:
        refuse("verification evidence differs from retained custody", "digest")
    return wanted, seen


FAILURE_SCHEMA = "baton.managed-verifier-failure/1"
FAILURE_KIND = "private-verifier-producer-failure/1"
FAILURE_OUTCOME = "managed-verification-failed"
FAILURE_MEMBERS = ("schema", "attempt_id", "producer", "request", "result", "attribution")


def completed_failure(seen):
    return (seen["context"] == "ready" and seen["command_started"]
            and type(seen["exit_status"]) is int and seen["exit_status"] != 0
            and seen["signal"] is None and seen["cessation"] == "confirmed"
            and not any(seen[k] for k in ("timed_out", "cancelled", "interrupted")))


def bind_failure(control, attempt_id, held, wanted, seen):
    """Keep the unchanged producer and manager failure as separate facts."""
    from . import model_attribution
    from .store import manager_signature
    if not completed_failure(result(seen)):
        refuse("manager failure requires a settled nonzero completed command")
    attribution = model_attribution.assessment_of(control, attempt_id)
    if model_attribution.selection_of(control, attempt_id) is not None and not model_attribution.accepted_producer(control, attempt_id, attribution):
        refuse("managed failure requires original producer attribution")
    value = {"schema": FAILURE_SCHEMA, "attempt_id": attempt_id,
             "producer": {"result_id": held["frozen"]["result_id"],
                          "manifest_digest": held["frozen"]["manifest_digest"],
                          "disposition": held["frozen"]["disposition"],
                          "pending": held["pending"]},
             "request": wanted, "result": seen, "attribution": attribution}
    return control.transact(FAILURE_KIND + ":" + attempt_id, FAILURE_KIND,
                            manager_signature(FAILURE_KIND, value), lambda connection: value)


def failure_of(control, attempt_id):
    """Read and revalidate the new basis; never classify historical failures."""
    from . import model_attribution
    from .store import replayed_as_signed
    value = replayed_as_signed(control, FAILURE_KIND + ":" + attempt_id,
                               FAILURE_KIND, what="managed verifier failure")
    if value is None:
        return None
    value = _closed(value, FAILURE_MEMBERS, "managed verifier failure")
    held = pending_output(control, attempt_id)
    wanted, seen = request(value["request"]), result(value["result"])
    if (value["schema"] != FAILURE_SCHEMA or value["attempt_id"] != attempt_id or held is None
            or value["producer"] != {"result_id": held["frozen"]["result_id"],
                "manifest_digest": held["frozen"]["manifest_digest"],
                "disposition": "completed", "pending": held["pending"]}
            or wanted["identity"]["producer_attempt"] != attempt_id
            or wanted["source"]["seal"] != held["frozen"]["manifest_digest"]
            or wanted["identity"]["input_digest"] != held["manifest"]["input_manifest_digest"]
            or wanted["identity"]["task_digest"] != held["pending"]["task_digest"]
            or wanted["command"]["argv"] != held["pending"]["argv"]
            or any(wanted["source"][k] != held["pending"][k] for k in ("base", "head"))
            or not completed_failure(seen)):
        refuse("managed failure no longer binds the unchanged producer", "digest")
    validate_producer(control, attempt_id, wanted, held)
    # Revalidate against the service's immutable runtime, lease and result,
    # rather than trusting a copied result inside this association.
    service = Service(control, resources=None, engine=None, custody=None)
    runtime, lease = service._read(wanted, "runtime"), service._read(wanted, "lease")
    if runtime is None or lease is None or service._result(wanted) != seen:
        refuse("managed failure lacks its committed service result", "digest")
    validate_binding(wanted, seen, runtime_id=runtime["id"], generation=lease["generation"], evidence_digest=seen["evidence"]["manifest_digest"])
    if value["attribution"] != model_attribution.assessment_of(control, attempt_id):
        refuse("managed failure producer attribution changed", "digest")
    return value


def request_of(control, operation):
    """Durable admission evidence, including an interrupted private launch.

    Absence in the ordinary attempt inventory does not prove a private verifier
    never started. Recovery must consult this owner before retiring its identity.
    """
    from .store import replayed_as_signed
    identity = 'private-verifier-' + digest({'operation': operation, 'phase': 'request'}).split(':')[-1]
    return replayed_as_signed(control, identity, 'private-verifier-request', what='private verification request')


class Service:
    """One journalled execution shared by ordinary and retained verification.

    `resources` owns exclusive reservation, permission and positive runtime
    settlement. `engine` reconciles exact operations; it must not infer absence
    from a missing process-local handle. `custody` owns sealed input and evidence.
    No I/O port is called while a journal transaction is held.
    """

    def __init__(self, store, *, resources, engine, custody):
        self.store = store
        self.resources = resources
        self.engine = engine
        self.custody = custody

    def _id(self, held, phase):
        return "private-verifier-" + digest({"operation": held["identity"]["operation"], "phase": phase}).split(":")[-1]

    def _read(self, held, phase):
        from .store import replayed_as_signed
        return replayed_as_signed(self.store, self._id(held, phase), "private-verifier-" + phase,
                                  what="private verification " + phase)

    def _write(self, held, phase, value):
        from .store import manager_signature
        kind = "private-verifier-" + phase
        return self.store.transact(self._id(held, phase), kind, manager_signature(kind, value), lambda connection: value)

    def _result(self, held):
        settled = self._read(held, "settled-result")
        if settled is not None:
            return settled
        historical = self._read(held, "result")
        return historical if historical is not None and historical["cessation"] == "confirmed" else None

    def advance(self, document):
        held = request(document)
        # Compare the entire admitted request on EVERY replay, including after
        # success. A changed command/image/limit never adopts a prior result.
        self._write(held, "request", held)
        with self.resources.exclusive(held):
            committed = self._result(held)
            if committed is not None:
                self.custody.check_result(held, committed)
                if committed["cessation"] == "confirmed":
                    self.resources.settle(held, self._read(held, "lease"), self._read(held, "runtime"))
                return committed
            self.custody.check_input(held)
            lease = self._read(held, "lease")
            if lease is None:
                lease = self.resources.reserve(held)
                self._write(held, "lease", lease)
            allowed = self._read(held, "fence") is None and self.resources.permitted(held, lease)
            intended = self._read(held, "launch")
            if intended is None:
                if not allowed:
                    refuse("verification permission ended before launch")
                self._write(held, "launch", {"request_digest": digest(held), "lease": lease})
                runtime = self.engine.launch(held, lease)
            else:
                # This operation MAY have reached the daemon. An empty listing
                # cannot authorize another create or another command execution.
                runtime = self.engine.reconcile(held, lease)
            if runtime is None:
                refuse("verifier launch is uncertain; reconcile the original operation", "operation")
            self._write(held, "runtime", runtime)
            if not allowed:
                self._write(held, "fence", {"request_digest": digest(held), "reason": "permission-ended"})
                self.engine.stop(held, runtime)
            observed = self.engine.observe(held, runtime)
            if observed is None:
                refuse("verifier is running or command completion is unknown", "operation")
            seen = result(observed)
            if seen["request_digest"] != digest(held) or seen["seal"] != held["source"]["seal"] or seen["runtime"]["id"] != runtime["id"] or seen["runtime"]["operation"] != held["identity"]["operation"] or seen["runtime"]["generation"] != lease["generation"]:
                refuse("engine result does not bind the reserved verifier", "digest")
            if (not allowed or self._read(held, "fence") is not None) and not seen["cancelled"]:
                refuse("fenced verification cannot report uncancelled completion")
            self.custody.retain_result(held, seen)
            self.custody.check_result(held, seen)
            # Preserve failure/unknown evidence, but never return uncertain
            # runtime resources. Runtime settlement is not candidate acceptance.
            if seen["cessation"] != "confirmed":
                # Keep each observation without making uncertainty terminal.
                # A later pass observes the SAME launch; it cannot redispatch.
                self._write(held, "observation-" + digest(seen).split(":")[-1], seen)
                refuse("verifier cessation remains unknown; original execution is held", "operation")
            self._write(held, "settled-result", seen)
            self.resources.settle(held, lease, runtime)
            return seen

    def cancel(self, document):
        """Fence without waiting behind a blocking engine observation lock."""
        held = request(document)
        self._write(held, "request", held)
        self._write(held, "fence", {"request_digest": digest(held), "reason": "permission-ended"})
        lease = self._read(held, "lease")
        if lease is not None:
            self.resources.revoke(held, lease)
        runtime = self._read(held, "runtime")
        if runtime is not None:
            self.engine.stop(held, runtime)
        return {"request_digest": digest(held), "fenced": True, "cessation": "unknown"}

    def review_handoff(self, document):
        held = request(document)
        self._write(held, "request", held)
        prior = self._read(held, "review-handoff")
        if prior is None and self._read(held, "fence") is not None:
            refuse("fenced verification cannot create a review handoff")
        seen = self.advance(held)
        lease, runtime = self._read(held, "lease"), self._read(held, "runtime")
        evidence_digest = self.custody.check_result(held, seen)
        answer = consume(held, seen, runtime_id=runtime["id"], generation=lease["generation"], evidence_digest=evidence_digest)
        return self._write(held, "review-handoff", answer)


    def authorize_coding(self, document, ready):
        held = request(document)
        current = getattr(self.resources, 'dispatch_permitted', None)
        seen = self._result(held)
        if (held['schema'] != PREFLIGHT_SCHEMA or ready != self._read(held, 'base-ready')
                or ready.get('request_digest') != digest(held) or seen is None
                or ready.get('result_digest') != digest(seen) or self._read(held, 'fence') is not None
                or current is None or not current(held)):
            refuse('preflight readiness or current coding permission is stale')
        self.custody.check_input(held)
        self.custody.check_result(held, seen)

    def preflight(self, document):
        held = request(document)
        if held['schema'] != PREFLIGHT_SCHEMA:
            refuse('coding requires a separately typed base preflight', 'schema')
        seen = self.advance(held)
        lease, runtime = self._read(held, 'lease'), self._read(held, 'runtime')
        validate_binding(held, seen, runtime_id=runtime['id'], generation=lease['generation'],
                         evidence_digest=self.custody.check_result(held, seen))
        if (seen['context'] != 'ready' or seen['command_started'] or seen['exit_status'] is not None
                or seen['cessation'] != 'confirmed' or any(seen[k] for k in ('timed_out', 'cancelled', 'interrupted'))):
            diagnostic = getattr(self.custody, 'setup_diagnostic', lambda wanted: None)(held)
            refuse('Verifier setup error: ' + (diagnostic['cause'] if diagnostic else 'runtime-uncertain') + '; repair selected verifier and use a new settled preflight operation', 'precondition')
        from .store import manager_signature
        binding = {'producer_attempt': held['identity']['producer_attempt'], 'profile': held['profile']}
        self.store.transact('verifier-producer-profile:' + binding['producer_attempt'], 'verifier-producer-profile', manager_signature('verifier-producer-profile', binding), lambda connection: binding)
        return self._write(held, 'base-ready', {'schema': 'baton.verifier-base-ready/1',
            'request_digest': digest(held), 'result_digest': digest(seen), 'invocation': held['identity']['producer_attempt'],
            'source': held['source'], 'profile_digest': held['toolchain']['profile_digest']})

    def verify_candidate(self, *, attempt_id, held):
        # The source driver must prove transport/base/head/tree and seal the
        # complete candidate before constructing this request. It receives only
        # manager custody, never a writable producer workspace.
        wanted = request(self.custody.prepare_candidate(attempt_id, held))
        from .store import replayed_as_signed
        profile = replayed_as_signed(self.store, 'verifier-producer-profile:' + attempt_id, 'verifier-producer-profile', what='producer verifier profile')
        if (profile is not None and wanted.get('profile') != profile['profile']) or (wanted['schema'] == PROFILE_REQUEST_SCHEMA and profile is None):
            refuse('candidate verifier differs from admitted producer profile', 'digest')
        pending = held["pending"]
        if (wanted["identity"]["producer_attempt"] != attempt_id
                or wanted["identity"]["task_digest"] != pending["task_digest"]
                or wanted["identity"]["input_digest"] != held["manifest"]["input_manifest_digest"]
                or wanted["source"]["seal"] != held["frozen"]["manifest_digest"]
                or any(wanted["source"][k] != pending[k] for k in ("base", "head"))
                or wanted["command"]["argv"] != pending["argv"]):
            refuse("managed verifier request differs from the frozen producer")
        validate_producer(self.store, attempt_id, wanted, held)
        seen = self.advance(wanted)
        lease, runtime = self._read(wanted, "lease"), self._read(wanted, "runtime")
        evidence = self.custody.check_result(wanted, seen)
        validate_binding(wanted, seen, runtime_id=runtime["id"], generation=lease["generation"], evidence_digest=evidence)
        if seen['context'] == 'refused' and wanted['schema'] != REQUEST_SCHEMA:
            diagnostic = self.custody.setup_diagnostic(wanted)
            refuse('Verifier setup error: ' + (diagnostic['cause'] if diagnostic else 'setup-unknown') + '; test command not started; repair selected verifier under a new settled operation')
        if completed_failure(seen):
            return bind_failure(self.store, attempt_id, held, wanted, seen)
        handoff = self.review_handoff(wanted)
        value = {"request": wanted, "result": seen, "handoff": handoff}
        from .store import manager_signature
        kind = "private-verifier-producer"
        return self.store.transact(kind + ":" + attempt_id, kind, manager_signature(kind, value), lambda connection: value)


PENDING_NAMESPACE = "baton.managed-verification-pending/1"
PENDING_MEMBERS = ("task_id", "task_digest", "argv", "base", "head", "state")


def pending_output(control, attempt_id):
    """Read pending verification only from the manager's frozen output."""
    from .output import frozen_output_of
    from .manifests import load_manifest
    frozen = frozen_output_of(control, attempt_id)
    if frozen is None:
        refuse("verification requires a frozen producer result")
    manifest = load_manifest(control, frozen["manifest_digest"], "resultManifest")
    from . import attempts
    fixed = attempts.assignment_of(control, attempt_id)
    expected = {"work_ref": {"authority_uuid": fixed["authority_uuid"], "work_id": fixed["work_id"]},
                "participant": fixed["participant"], "generation": fixed["generation"]}
    if manifest["result_id"] != frozen["result_id"] or manifest["assignment_ref"] != expected:
        refuse("pending result differs from its frozen assignment", "digest")
    matches = [o for o in manifest["outputs"] if PENDING_NAMESPACE in o.get("result_metadata", {})]
    if not matches:
        return None
    if len(matches) != 1 or frozen["disposition"] != "completed":
        refuse("managed verification requires one completed candidate")
    pending = _closed(matches[0]["result_metadata"][PENDING_NAMESPACE], PENDING_MEMBERS, "pending verification")
    if pending["state"] != "pending" or "baton.git-ordinary-tests/1" in matches[0]["result_metadata"]:
        refuse("pending verification cannot claim a historical producer result")
    # 06R (DESIGN FILE-6): the candidate is Baton's line base and commit; a
    # worker-reported base or head is never read; a line without Baton's
    # capture is refused with its cancel/re-run exits (06O rule D).
    from ..job_manager.failure_analysis import baton_candidate
    objects = baton_candidate(control, attempt_id, fixed["generation"], pending)
    pending = dict(pending, base=objects["base"], head=objects["head"])
    return {"frozen": frozen, "manifest": manifest, "output": matches[0], "pending": pending}


def require_candidate(control, attempt_id, verifier):
    """Joined ordinary ending gate, after custody and before publication."""
    held = pending_output(control, attempt_id)
    if held is None:
        from .store import replayed_as_signed
        if replayed_as_signed(control, 'verifier-producer-profile:' + attempt_id, 'verifier-producer-profile', what='producer verifier profile') is not None:
            refuse('selected verification profile requires a managed candidate task/output; configure the managed task contract')
        return None
    if verifier is None:
        refuse("pending candidate requires the configured manager-owned verifier")
    answer = verifier.verify_candidate(attempt_id=attempt_id, held=held)
    validate_producer(control, attempt_id, answer["request"], held)
    return answer



def validate_producer(control, attempt_id, wanted, held):
    from . import attempts, review_cycles
    fixed = attempts.assignment_of(control, attempt_id)
    writer = review_cycles.writer_for_attempt(control, attempt_id=attempt_id, generation=fixed["generation"])
    if (writer is None or wanted["identity"]["authority"] != fixed["authority_uuid"]
            or wanted["identity"]["work"] != fixed["work_id"]
            or wanted["identity"]["generation"] != fixed["generation"]
            or wanted["identity"]["line"] != writer["line_id"]
            or wanted["identity"]["checkpoint"] != writer["based_checkpoint_id"]):
        refuse("verifier request differs from the producer assignment and historical checkpoint", "digest")
    if held is None or wanted["source"]["seal"] != held["frozen"]["manifest_digest"]:
        refuse("verifier request differs from producer custody", "digest")

def producer_result(control, attempt_id):
    from .store import replayed_as_signed
    value = replayed_as_signed(control, "private-verifier-producer:" + attempt_id,
                               "private-verifier-producer", what="managed producer verification")
    if value is None:
        refuse("producer has no manager-bound verifier handoff")
    wanted, seen = request(value["request"]), result(value["result"])
    if wanted["identity"]["producer_attempt"] != attempt_id:
        refuse("managed result belongs to another producer")
    validate_producer(control, attempt_id, wanted, pending_output(control, attempt_id))
    if digest(seen) != value["handoff"]["result_digest"] or digest(wanted) != value["handoff"]["request_digest"]:
        refuse("managed result changed after handoff", "digest")
    return value


def review_input(control, checkpoint_id):
    """Deliver the producer and manager facts beside the exact review source."""
    from . import model_attribution, review_cycles
    from .store import replayed_as_signed
    checkpoint = review_cycles.checkpoint_of(control, checkpoint_id)
    writer = review_cycles.writer_of(control, checkpoint["writer_id"])
    producer = writer["runtime_attempt_id"]
    if replayed_as_signed(control, "private-verifier-producer:" + producer,
                          "private-verifier-producer", what="managed producer verification") is None:
        return None
    value = producer_result(control, producer)
    if any(value["request"]["source"][k] != checkpoint["evidence"][k] for k in ("base", "head", "tree")):
        refuse("review checkpoint differs from the verified sealed candidate", "digest")
    return {"schema": "baton.managed-review-input/1", "checkpoint_id": checkpoint_id,
            "producer_attempt": producer, "producer_attribution": model_attribution.assessment_of(control, producer),
            "verification": value}
