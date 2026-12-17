"""Retain-only ending of a direct integration runtime.

The tools composition selects the ending from the coordinator's terminal grant
or an explicit operator act. This owner journals and proves physical retirement;
it neither changes coordinator state nor invents an intake/Authority receipt.
"""
from ..contracts import ContractRefusal, digest
from . import attempts, boundaries, intake
from .store import manager_signature

KIND = "runtime.integration-retirement"


def remediation(attempt_id):
    import shlex
    return ("; as the installed owner run `baton-v12-stack attempt end-integration --attempt "
            + shlex.quote(attempt_id) + "` (add --instance when using another instance)")


def stop_step(runtime_id, engine=None):
    """The next step when ending is refused because the runtime has not stopped.

    Reached from `attempt end-integration` itself, so it must not send the
    operator back to that command first. Every command named is runnable as
    printed: the exact runtime inspected and stopped through its engine. An
    unresolved start submission has no operator command (only the submitting
    manager can record its return; `job cancel` cannot, see 04Lh cancel-gap), so
    the step is to keep that manager serving.
    """
    import shlex
    serving = ("; if the start submission is unresolved, keep the manager that submitted the start serving "
               "so it returns the start, then repeat the same ending; if that manager has stopped, "
               "no supported command resolves this yet (Baton Job 05L)")
    if runtime_id is None:
        return "; this attempt has no recorded runtime to stop" + serving
    runtime = shlex.quote(runtime_id)
    if engine:
        engine = shlex.quote(engine)
        return ("; inspect the exact runtime with `" + engine + " inspect " + runtime + "` and stop it with `"
                + engine + " stop " + runtime + "`" + serving)
    return "; inspect and stop the exact runtime " + runtime + " through its container engine" + serving


def _refuse(category, code, message, attempt_id, step=None):
    raise ContractRefusal(category, code, message + (remediation(attempt_id) if step is None else step))


def require_capabilities(port, attempt_id):
    try:
        boundaries.capability(getattr(port, "assignment_of", None), "integration Authority assignment_of")
        boundaries.capability(getattr(port, "cancel", None), "integration Authority cancel")
        boundaries.capability(getattr(port, "satisfy_gate", None), "integration Authority satisfy_gate")
        boundaries.capability(getattr(port, "require_ending_capabilities", None), "integration Authority require_ending_capabilities")
        port.require_ending_capabilities()
    except ContractRefusal as refused:
        _refuse(refused.category, refused.code, str(refused), attempt_id)


def intent_id(attempt_id):
    return KIND + ":" + attempt_id + ":intent"


def retire(store, port, adapter, *, attempt_id, reason, retention_policy_digest):
    boundaries.identity(attempt_id, "an integration attempt")
    if reason not in ("integrated", "refused", "operator-abandoned"):
        _refuse("refused", "precondition", "unknown direct integration ending", attempt_id)
    require_capabilities(port, attempt_id)
    boundaries.text(retention_policy_digest, "the retention policy")
    row = attempts._require_attempt(store, attempt_id)
    step = stop_step(row["runtime_id"], getattr(adapter, "engine", None))
    operands = dict(attempt_id=attempt_id, runtime_id=row["runtime_id"],
                    assignment=attempts._fixed_assignment(row), reason=reason,
                    retention_policy_digest=retention_policy_digest)
    expect = operands["assignment"]
    intake._require_participant(port, expect, attempt_id)
    signature = manager_signature(KIND, operands)
    operation = {"operation_id": KIND + ":" + attempt_id}
    operation["signature_digest"] = digest({"kind": KIND, "operands": dict(operands, **operation)})
    found, answer = store.replay(operation["operation_id"], signature, kind=KIND)
    if found:
        _discharge(store, port, operands, operation, answer)
        return answer

    def eligible():
        current = attempts._require_attempt(store, attempt_id)
        if current["runtime_id"] != operands["runtime_id"] or attempts._fixed_assignment(current) != operands["assignment"]:
            _refuse("refused", "precondition", "integration retirement identity changed", attempt_id)
        cancelled_unstarted = (current["runtime_id"] is None and current["execution_runtime"] == "cancel-requested"
                               and intake._committed_cancellation(store, current, attempt_id, expect) is not None)
        if (current["execution_runtime"] not in ("not-started", "quiescent", "destroyed") and not cancelled_unstarted) or current["cleanup"] not in ("pending", "blocked-on-intake"):
            _refuse("refused", "precondition", "integration retirement requires a positively stopped or never-started attempt", attempt_id, step)
        if current["runtime_id"] is None:
            if (current["execution_runtime"] != "not-started" and not cancelled_unstarted) or store.operation_record(attempts._start_operation_id(current)) is not None:
                _refuse("refused", "precondition", "integration retirement has no positive never-started proof", attempt_id)
        elif not attempts.start_submission_returned(store, current):
            _refuse("refused", "precondition", "integration start submission remains unresolved", attempt_id, step)
        return current

    eligible()
    # Atomic with the never-started check; the start owner checks this intent
    # in its own transaction, so an ended preparation cannot subsequently run.
    store.transact(intent_id(attempt_id), KIND + ".intent", manager_signature(KIND + ".intent", operands),
                   lambda _: (eligible(), operands)[1])
    if reason != "integrated":
        cancelled = intake._committed_cancellation(store, row, attempt_id, expect)
        fence_id = KIND + ":" + attempt_id + ":fence" if cancelled is None else cancelled["authority_operation_id"]
        fence_reason = reason if cancelled is None else cancelled["reason"]
        port.cancel(dict(expect), fence_id, fence_reason, expect["work_ref"]["work_id"], expect["work_ref"]["authority_uuid"])
    # A remote fence can race reconciliation. Re-read all mutable gates before
    # the engine, and never retire an assignment the Authority still calls live.
    row = eligible()
    if port.assignment_of(expect["work_ref"]["work_id"], expect["work_ref"]["authority_uuid"]) == expect:
        _refuse("refused", "precondition", "integration retirement refuses a live Authority assignment", attempt_id)
    row = eligible()
    if row["runtime_id"] is None:
        def never_started(connection):
            eligible()
            if row["execution_runtime"] == "cancel-requested":
                attempts.observe(store, attempt_id=attempt_id, axis="execution_runtime", value="destroyed")
            attempts.observe(store, attempt_id=attempt_id, axis="cleanup", value="retained")
            # NO LANE TO GIVE BACK: the lane is taken only in the same write
            # that journals `runtime.start`, and `eligible` has just proved no
            # such record exists, so this attempt never held one.
            return dict(operands, execution_runtime="destroyed" if row["execution_runtime"] == "cancel-requested" else "not-started", cleanup="retained")
        answer = store.transact(operation["operation_id"], KIND, signature, never_started)
        _discharge(store, port, operands, operation, answer)
        return answer

    intake._ending_capable(adapter, attempt_id)
    state = attempts._observed(adapter, row["runtime_id"])[0]
    if state not in ("quiescent", "absent"):
        _refuse("refused", "precondition", "integration runtime cessation is unproved", attempt_id, step)
    # The adapter preserves the log before removal and refuses if it cannot.
    adapter.retain_integration_log(row["runtime_id"], retention_policy_digest)
    # The stopped runtime's one retirement owner (shared with owner settlement).
    observed = intake.retire_stopped_runtime(adapter, dict(attempt_id=attempt_id, runtime_id=row["runtime_id"],
                                                           assignment=operands["assignment"]), operation, what="integration")
    if intake.historical_writer_cessation(store, operation) is None:
        intake._record_writer_cessation(store, adapter, attempt_id, attempt=row,
                                       operation=operation, observed=observed)
    def settle(connection):
        eligible()
        return intake._settle_recordless_cleanup(store, connection, attempt_id, observed, operation,
                                                why="integration runtime retired; evidence retained", custody=adapter)
    answer = store.transact(operation["operation_id"], KIND, signature, settle)
    _discharge(store, port, operands, operation, answer)
    return answer


def _discharge(store, port, operands, operation, answer):
    """Only this family's committed retirement proves this family's gate."""
    attempt_id = operands["attempt_id"]
    if operands["reason"] == "integrated":
        return
    found, committed = store.replay(operation["operation_id"], manager_signature(KIND, operands), kind=KIND)
    if not found or committed != answer or answer.get("cleanup") != "retained":
        _refuse("refused", "precondition", "integration gate requires committed retirement", attempt_id)
    runtime_id = operands["runtime_id"]
    if runtime_id is None:
        if answer.get("execution_runtime") not in ("not-started", "destroyed"):
            _refuse("refused", "precondition", "integration never-started proof is absent", attempt_id)
    elif answer.get("state") != "absent":
        _refuse("refused", "precondition", "integration runtime absence is unproved", attempt_id)
    expect = operands["assignment"]
    gate = intake._quiescence_gate_token(expect)
    evidence = {"kind": intake.RUNTIME_ABSENT, "runtime": runtime_id or "never-started:" + operands["attempt_id"]}
    kind = KIND + ".discharge"
    identity = operation["operation_id"] + ":discharge"
    signature = manager_signature(kind, dict(operands, cleanup_operation=operation, gate=gate, evidence=evidence))
    found, prior = store.replay(identity, signature, kind=kind)
    if found:
        return prior
    intake._same_authority(port, expect, operands["attempt_id"])
    receipt = port.satisfy_gate(expect["work_ref"]["work_id"], identity, gate, evidence)
    if receipt["kind"] != intake.RUNTIME_ABSENT:
        _refuse("integrity", "schema", "integration discharge answered another evidence kind", attempt_id)
    return store.transact(identity, kind, signature, lambda _: dict(operands, gate=gate, evidence=evidence, authority_receipt=receipt))
