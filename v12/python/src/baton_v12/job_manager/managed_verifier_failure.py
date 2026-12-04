"""Retained-only recovery basis for a completed pending producer.

Historical producer-declared failures and same-Job implementation recovery keep
using failure_analysis.classified_failure. This reader never changes their rules.
"""
from ..contracts import digest
from ..worker_manager import attempts, boundaries, failure_cause, private_verifier
from . import failure_analysis

INPUT_SCHEMA = "baton.v12.managed-verifier-analysis-input/1"


def classified(control, attempt_id, *, declaration=None):
    binding = private_verifier.failure_of(control, attempt_id)
    if binding is None:
        private_verifier.refuse("producer has no managed verifier failure")
    held = private_verifier.pending_output(control, attempt_id)
    frozen, manifest, output = held["frozen"], held["manifest"], held["output"]
    fixed = attempts.assignment_of(control, attempt_id)
    if declaration is not None and fixed["participant"] == failure_analysis.check_analysis_declaration(declaration)["participant"]:
        private_verifier.refuse("analysis-role failure cannot trigger another analysis")
    artifact, content = output.get("artifact"), output.get("content_manifest")
    if type(artifact) is not dict or type(content) is not dict:
        private_verifier.refuse("managed failure requires measured candidate custody")
    rows = [row for row in frozen["artifacts"] if row["output_name"] == output["name"]]
    if (output.get("type") != failure_analysis.CANDIDATE_OUTPUT_TYPE or output.get("status") != "present"
            or artifact.get("artifact_id") != attempt_id + ":" + output["name"]
            or artifact.get("content_digest") != content.get("tree_digest") or len(rows) != 1
            or any(rows[0][k] != artifact.get(k) for k in ("artifact_id", "content_digest", "locator"))):
        private_verifier.refuse("managed failure candidate differs from measured custody", "digest")
    claim = boundaries.document(output["result_metadata"].get(failure_analysis.CANDIDATE_CLAIM),
                                "managed failure candidate", required=failure_analysis.CLAIM_MEMBERS)
    pending, wanted, seen = held["pending"], binding["request"], binding["result"]
    if any(claim[k] != pending[k] for k in ("base", "head")):
        private_verifier.refuse("managed failure candidate differs from pending producer", "digest")
    if (wanted["identity"]["authority"] != fixed["authority_uuid"]
            or wanted["identity"]["work"] != fixed["work_id"]
            or wanted["identity"]["generation"] != fixed["generation"]):
        private_verifier.refuse("managed failure request belongs to another assignment", "digest")
    composed = failure_cause.attempt_failure_cause_of(control, attempt_id)
    if composed is None:
        private_verifier.refuse("original producer settlement is unavailable")
    declaration = failure_cause.declaration_of(composed)
    known, ending = (failure_cause.decode(declaration["declared_ending"])
                     if declaration is not None else (False, None))
    return {"analysis_schema": INPUT_SCHEMA, "attempt_id": attempt_id,
            "authority_uuid": fixed["authority_uuid"], "work_id": fixed["work_id"],
            "participant": fixed["participant"], "principal": fixed["principal"],
            "generation": fixed["generation"], "result_id": frozen["result_id"],
            "manifest_digest": frozen["manifest_digest"], "frozen_at": frozen["frozen_at"],
            "disposition": "completed", "declared_ending": ending if known else None,
            "input_manifest_digest": manifest["input_manifest_digest"],
            "candidate": {"output": output["name"], "base": claim["base"], "head": claim["head"],
                "transport": claim["transport"], "artifact_id": artifact["artifact_id"],
                "content_digest": artifact["content_digest"], "tree_digest": content["tree_digest"],
                "entry_count": content["entry_count"], "locator": artifact["locator"]},
            "verification": {"schema": private_verifier.FAILURE_SCHEMA, "binding_digest": digest(binding),
                "request": wanted, "result": seen, "task_id": pending["task_id"],
                "task_digest": pending["task_digest"], "argv": wanted["command"]["argv"],
                "attempted": True, "status": seen["exit_status"]},
            "cessation": failure_analysis._cessation(composed)}


def retained_classification(control, attempt_id, *, declaration=None):
    if private_verifier.failure_of(control, attempt_id) is not None:
        return classified(control, attempt_id, declaration=declaration)
    return failure_analysis.classified_failure(control, attempt_id, declaration=declaration)
