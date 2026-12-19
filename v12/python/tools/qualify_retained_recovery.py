"""Host-only qualification of an admitted recovery on disposable exported state.

The operator supplies the export/provisioning factory. This entry never imports
historical rows, approves a correction, creates a recovery, or launches a worker.
It runs the admitted verifier and retains the actual account for independent
review. No default image, storage provisioner, endpoint or field retry exists.
"""
import argparse
import importlib
import json
import os
from pathlib import Path

from baton_v12.contracts import digest
from baton_v12.job_manager import failure_analysis, retained_recovery, retained_verification
from baton_v12.worker_manager import private_verifier
from tools import private_verifier_engine, private_verifier_resources, private_verifier_source, private_verifier_storage
from tools.recovery_execution import ManagedCommandRunner


def contained(root, path):
    root, path = str(root), str(path)
    if not os.path.isabs(path) or os.path.realpath(path) != path or not path.startswith(root + os.sep):
        private_verifier.refuse("qualification state must be inside the disposable root", "path")


def qualify(jobs, seam, *, decision_id, expected, root, socket_path, provisioner):
    """Consume trusted host capabilities; return observed evidence, not acceptance."""
    root = os.path.realpath(root)
    contained(root, jobs.database)
    contained(root, seam.control.database)
    contained(root, seam.workspaces)
    runner = seam.runner
    if type(runner) is not ManagedCommandRunner:
        private_verifier.refuse("qualification requires the concrete managed runner")
    service = runner.service
    if (type(service) is not private_verifier.Service
            or service.store is not seam.control
            or type(service.engine) is not private_verifier_engine.Engine
            or type(service.resources) is not private_verifier_resources.Resources
            or type(service.custody) is not private_verifier_storage.Storage
            or type(service.custody.source) is not private_verifier_source.GitSource
            or type(service.engine.api) is not private_verifier_engine.DockerAPI
            or service.resources.api is not service.engine.api
            or service.engine.api.socket_path != socket_path
            or service.custody.provisioner is not provisioner
            or service.custody.source.provisioner is not provisioner):
        private_verifier.refuse("qualification requires real Docker and explicit enforced storage capabilities")
    for path in (service.custody.root, service.custody.source.root, service.resources.root):
        contained(root, path)
    held = retained_recovery.successor_of(jobs, decision_id)
    if held is None:
        private_verifier.refuse("qualify an already admitted disposable recovery")
    failure = failure_analysis.failure_of(jobs, held["failure_key"])
    producer = failure["selectors"]["attempt_id"]
    candidate = failure["candidate"]
    if (failure["job_id"] != expected["job"] or producer != expected["producer"]
            or any(candidate[k] != expected[k] for k in ("base", "head", "content_digest"))
            or held["correction"]["argv"] != expected["argv"]
            or seam.context["tool"] != {"kind": "oci-image", "selector": expected["image"]}
            or held["correction"]["context_digest"] != retained_verification.context_digest(seam.context)):
        private_verifier.refuse("qualification inputs differ from the admitted historical candidate or approval", "digest")
    if service.custody.source._record(producer) is not None:
        private_verifier.refuse("qualification requires an old producer without a managed source record")
    before = digest({"failure": failure, "decision": retained_recovery.decision_of(jobs, decision_id)})
    image = service.engine.api.call("GET", "/images/" + expected["image"] + "/json")
    if image is None or image.get("Id") != expected["image"]:
        private_verifier.refuse("approved immutable verifier image is not present", "digest")
    material = retained_verification.materialize(jobs, seam, decision_id=decision_id)
    result = retained_verification.execute(jobs, seam, decision_id=decision_id)
    # Replay the supported entry; it must return the exact retained account.
    if retained_verification.execute(jobs, seam, decision_id=decision_id) != result:
        private_verifier.refuse("qualification replay changed the verification account", "digest")
    handoff = None
    if result["outcome"] == "passed":
        handoff = retained_verification.hand_off(jobs, seam, decision_id=decision_id)
    after = digest({"failure": failure_analysis.failure_of(jobs, held["failure_key"]),
                    "decision": retained_recovery.decision_of(jobs, decision_id)})
    if before != after:
        private_verifier.refuse("qualification changed historical failure or approval", "digest")
    prepared = service.custody.source._record(held["verification_attempt_id"])
    if prepared is None:
        private_verifier.refuse("qualification produced no fresh-attempt source record")
    request = prepared["request"]
    observed = service._result(request)
    return {"schema": "baton.retained-recovery-qualification/1", "execution": "real-docker",
        "release_accepted": False, "expected": expected, "decision_id": decision_id,
        "verification_attempt_id": held["verification_attempt_id"], "image_id": image["Id"],
        "request": request, "observed": observed, "result": result, "handoff": handoff,
        "materialization_digest": digest(material), "historical_records_digest": before}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("factory", "configuration", "disposable-root", "docker-socket", "decision-id", "job", "producer",
                 "base", "head", "candidate-digest", "image", "approved-command", "report"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args(argv)
    configured = private_verifier_storage.configured_factory({"factory": args.factory,
        "configuration": json.loads(Path(args.configuration).read_bytes())})
    expected = {k: getattr(args, k) for k in ("job", "producer", "base", "head", "image")}
    expected.update(content_digest=args.candidate_digest, argv=json.loads(args.approved_command))
    # Exclusive report creation prevents accidental replacement of prior evidence.
    with open(args.report, "x") as report:
        try:
            module, name = configured["factory"].split(":")
            factory = getattr(importlib.import_module(module), name)
            # The trusted operator factory is a context manager that opens only
            # the selected disposable export and its quota provisioner.
            with factory(configuration=configured["configuration"], root=args.disposable_root,
                         socket_path=args.docker_socket) as ports:
                value = qualify(ports["jobs"], ports["seam"], decision_id=args.decision_id,
                    expected=expected, root=args.disposable_root, socket_path=args.docker_socket,
                    provisioner=ports["provisioner"])
            json.dump(value, report, indent=2)
            report.write("\n")
            return 0 if value["result"]["outcome"] == "passed" else 1
        except Exception as error:
            # No untrusted exception prose/credentials in the result. Detailed
            # diagnosis remains with the operator and durable service journal.
            json.dump({"schema": "baton.retained-recovery-qualification/1", "execution": "incomplete",
                "release_accepted": False, "expected": expected, "decision_id": args.decision_id,
                "error_type": type(error).__name__}, report, indent=2)
            report.write("\n")
            raise


if __name__ == "__main__":
    raise SystemExit(main())
