"""Retain-only ending of a direct integration runtime.

The tools composition selects the ending from the coordinator's terminal grant
or an explicit operator act. This owner journals and proves physical retirement;
it neither changes coordinator state nor invents an intake/Authority receipt.
"""
from ..contracts import ContractRefusal, digest
from . import attempts, boundaries, intake
from .store import manager_signature

KIND = "runtime.integration-retirement"


# 05L-D, OWNER RULING 2026-12-17 (DOCKER IS THE SOURCE OF TRUTH): the journalled
# word that an integration start started nothing. The reconciler
# (`tools/integration_worker.IntegrationRuntimePort.reconcile_start`) writes it
# once the start's submitting process is gone and Docker, asked by the start's
# journalled container name, answers that no such container exists (or held one
# of ours that was created and never started, which was removed by its id first).
# Retirement then ends the attempt like a never-started one and gives back the
# lane the journalled start took.
NOTHING_STARTED = "runtime.not-submitted"


# The launch record of an integration start: its container name and the process
# submitting it, journalled before any create is sent (`tools/integration_worker`).
LAUNCH_NAME = "runtime.launch-name"


def _sequence(store, prefix, kind):
    """The last of a numbered family of signed records, as (number, record)."""
    from .store import replayed_as_signed
    number, last = 0, None
    while True:
        held = replayed_as_signed(store, prefix + str(number + 1), kind, what="an integration " + kind)
        if held is None:
            return number, last
        number, last = number + 1, held


def launch_record_of(store, start):
    """The last launch record journalled for this start operation, or None (a start launched before names were journalled)."""
    boundaries.identity(start, "an integration start operation")
    return _sequence(store, start + ":launch-name:", LAUNCH_NAME)[1]


def _nothing_started_id(operation_id):
    return operation_id + ":nothing-started"


def _nothing_started(store, attempt_id):
    """Whether this attempt's start is a recorded, returned non-start: the
    reconciler's journalled "nothing started", or the signed reservation-refusal
    non-submission."""
    row = attempts._require_attempt(store, attempt_id)
    if row["runtime_id"] is not None or row["execution_runtime"] != "destroyed":
        return False
    if not attempts.start_submission_returned(store, row):
        return False
    start = attempts._start_operation_id(row)
    held = store.operation_record(_nothing_started_id(start))
    if held is not None and held.get("state") == "committed" and held.get("kind") == NOTHING_STARTED:
        return True
    # THE EXISTING SIGNED NON-SUBMISSION, too: a governed start whose reservation
    # was refused journals `runtime.start-failed` after proving nothing crossed the
    # adapter, settling the axis `destroyed` with no runtime (`_proved_non_launch`).
    failure = attempts.start_failure_operation_id(row)
    record = store.operation_record(failure)
    if record is None or record.get("state") != "committed" or record.get("kind") != "runtime.start-failed":
        return False
    found, failed = store.replay(failure, record["signature"], kind="runtime.start-failed")
    return (found and type(failed) is dict and failed.get("start_operation_id") == start
            and failed.get("runtime_id") is None and failed.get("execution_runtime") == "destroyed")


def _destroyed(store, attempt_id):
    """Move the execution axis to `destroyed` on Docker's answer by name.

    OWNER RULING 2026-12-17: for an integration, the configured engine's answer
    by the journalled name is the fact, so absence there ends the runtime from
    any state, a legacy `uncertain` row included. That one move is withheld by
    the frozen table (02U still governs every other stage kind) and is made
    here exactly as the owner's absence confirmation makes it.
    """
    current = attempts._require_attempt(store, attempt_id)["execution_runtime"]
    if current == "uncertain":
        moves = dict(attempts.TRANSITIONS["execution_runtime"])
        moves["uncertain"] = tuple(moves["uncertain"]) + ("destroyed",)
        incarnation, source_seq = attempts._source_identity(store, None)
        attempts._decide(store, attempt_id, "execution_runtime", "destroyed", moves, incarnation, source_seq, None)
    elif current != "destroyed":
        attempts.observe(store, attempt_id=attempt_id, axis="execution_runtime", value="destroyed")


def _record_nothing_started(store, attempt_id, why):
    """Journal "nothing started" for a start that named no runtime, in ONE write with its axis.

    The caller is the reconciler, after Docker answered by the start's name
    that no such container exists. Accepted for a journalled start that names
    no runtime, whatever its axis reads (`start-requested`, the
    `cancel-requested` of a cancellation, a legacy `uncertain`): all move to
    `destroyed`. An exact repeat replays. An attempt that named a runtime
    meanwhile refuses and records nothing.
    """
    from . import documents
    row = attempts._require_attempt(store, attempt_id)
    start = attempts._start_operation_id(row)

    def act(_connection):
        current = attempts._require_attempt(store, attempt_id)
        if (current["runtime_id"] is not None or attempts._start_operation_id(current) != start
                or store.operation_record(start) is None or current["execution_runtime"] == "not-started"):
            raise ContractRefusal("refused", "precondition",
                                  "the attempt named a runtime or left its journalled start while Docker was asked; "
                                  "nothing started is not recorded over another writer's act")
        _destroyed(store, attempt_id)
        return documents.runtime_not_submitted(attempt_id=attempt_id, decision="not-submitted", why=why)
    return store.transact(_nothing_started_id(start), NOTHING_STARTED,
                          manager_signature(NOTHING_STARTED, {"attempt_id": attempt_id, "operation_id": start}), act)


def _record_absent(store, attempt_id, runtime_id):
    """The attached container is absent (Docker's answer for its name, or for its id after a removal): the runtime is `destroyed`."""
    current = attempts._require_attempt(store, attempt_id)
    if current["runtime_id"] != runtime_id:
        raise ContractRefusal("refused", "precondition",
                              "the attempt names another runtime than the one Docker was asked about; nothing is recorded")
    _destroyed(store, attempt_id)


def _record_unsettled_start_failure(store, attempt_id, fault, unsettled):
    """Round 2 (C-e): the typed failure of an integration start that FAULTED AND IS NOT SETTLED YET.

    The adapter's own failure (`fault`) and the reconciliation that then
    refused to decide (`unsettled`: the engine did not answer for the start's
    name, say, or something foreign holds it) are both the cause, and both are
    journalled as this start's one failure record, under the start act's own
    failure identity. So the serving sweep finds a recorded failed start and
    contains the fault instead of being ended by it.

    THE AXIS IS LEFT WHERE IT IS. The shared recorder ends an unestablished
    start as `uncertain`; an integration is never recorded `uncertain` (owner
    ruling 2026-12-17), and nothing is established here: the next tick asks
    Docker by the start's name and settles it. Never raises, for the shared
    recorder's reason: it runs while the start's own failure is on its way out.
    """
    from . import documents
    try:
        attempt = attempts._require_attempt(store, attempt_id)
        expect = attempts._fixed_assignment(attempt)
        start = attempts._start_operation_id(attempt)
        failure = dict(attempts._refusal_failure(fault) if isinstance(fault, ContractRefusal) else attempts._fault_failure(fault),
                       cause="both", reconciliation={"category": unsettled.category, "code": unsettled.code, "message": unsettled.message})
        signature = manager_signature("runtime.start-failed", {
            "attempt_id": attempt_id, "expect": expect, "start_operation_id": start,
            "failure": failure, "identified": attempts._plan_identity(None)})

        def act(_connection):
            now = attempts._require_attempt(store, attempt_id)
            return documents.runtime_start_failed(
                attempt_id=attempt_id, expect=expect, start_operation_id=start, runtime_id=now["runtime_id"],
                execution_runtime=now["execution_runtime"], failure=failure)
        return store.transact(attempts.start_failure_operation_id(attempt), "runtime.start-failed", signature, act)
    except Exception:                                        # noqa: BLE001
        return None


def _release_nothing_started(store, connection, attempt_id, why):
    """Retire a start recorded as having started nothing: cleanup retained, lane returned."""
    from .attempts import observe
    from . import lanes
    row = attempts._require_attempt(store, attempt_id)
    observe(store, attempt_id=attempt_id, axis="cleanup", value="retained")
    lanes._release_lane(connection, attempt_id=attempt_id, reference=lanes.lane_reference(row), why=why)


# 05L-D round 3 (owner ruling: COMMANDS AS DATA). An owner command is never
# extracted from prose. A refusal that names commands carries them as `exits`:
# `[{"label", "command", "text"}]`, where `command` is one ARGV (a list of exact
# words, or None when no command can be given) and `text` is prose with no
# command in it. Readers print each command verbatim on its own line and never
# cut it; nothing reads a command back out of a message. A Baton command built
# below the CLI starts with `BATON` and names no instance: the command that
# knows the selected instance completes it, as data, before it is printed.
#
# Round 4: A TEMPLATE SAYS IT IS ONE. A command the owner must complete first (a
# reason only they have) carries `fill`: the placeholder words of its argv.
# Readers print it under a template label that names those words, never under
# the label that says a line runs exactly as shown.
BATON = "baton-v12-stack"


def _exit(label, command, text, fill=None):
    """One exit: its label, its command as an argv (or None), what it does in prose, and `fill` for a template."""
    one = {"label": label, "command": None if command is None else [str(word) for word in command], "text": text}
    if fill:
        one["fill"] = [str(word) for word in fill]
    return one


def _refusal(category, code, message, exits):
    """A refusal carrying its commands as data (`exits`); the prose is whatever the caller wrote."""
    refusal = ContractRefusal(category, code, message)
    refusal.exits = [_exit(one["label"], one["command"], one["text"], one.get("fill")) for one in exits]
    return refusal


def _exits_of(error):
    """The exits an error carries as data, each a fresh copy; [] when it carries none."""
    held = getattr(error, "exits", None)
    return [_exit(one["label"], one["command"], one["text"], one.get("fill")) for one in held] if type(held) is list else []


def remediation(attempt_id):
    import shlex
    return ("; as the installed owner run `baton-v12-stack attempt end-integration --attempt "
            + shlex.quote(attempt_id) + "` (add --instance when using another instance)")


def _remediation_exits(attempt_id):
    """`remediation` as data."""
    return [_exit("end", [BATON, "attempt", "end-integration", "--attempt", attempt_id],
                  "end this integration attempt as the installed owner")]


def _resolve_step(attempt_id):
    """What clears a start that is not settled yet (05L-D)."""
    import shlex
    return ("; an integration start that is not settled yet is settled by the serving manager's next tick, which "
            "asks Docker for the start's container by name once the process that submitted it has gone: keep the "
            "manager serving, then repeat the same ending. To settle it now, run "
            "`baton-v12-stack attempt resolve-start --attempt " + shlex.quote(attempt_id)
            + "` (add --instance when using another instance)")


def _step_exits(attempt_id, runtime_id, engine=None):
    """`stop_step` followed by `_resolve_step`, as data."""
    stop = [] if runtime_id is None or not engine else [
        _exit("inspect", [engine, "inspect", runtime_id], "inspect the exact runtime"),
        _exit("stop", [engine, "stop", runtime_id], "stop the exact runtime")]
    return stop + [_exit("settle", [BATON, "attempt", "resolve-start", "--attempt", attempt_id],
                         "settle an integration start that is not settled yet, now")]


def stop_step(runtime_id, engine=None):
    """The next step when ending is refused because the runtime has not stopped.

    Reached from `attempt end-integration` itself, so it must not send the
    operator back to that command first. Every command named is runnable as
    printed: the exact runtime inspected and stopped through its engine. It
    takes no attempt id (04L); a caller whose refusal can also mean an
    unresolved start submission appends `_resolve_step`.
    """
    import shlex
    if runtime_id is None:
        return "; this attempt has no recorded runtime to stop"
    runtime = shlex.quote(runtime_id)
    if engine:
        engine = shlex.quote(engine)
        return ("; inspect the exact runtime with `" + engine + " inspect " + runtime + "` and stop it with `"
                + engine + " stop " + runtime + "`")
    return "; inspect and stop the exact runtime " + runtime + " through its container engine"


def _refuse(category, code, message, attempt_id, step=None, exits=None):
    """Refuse an ending with its next step in prose and, round 3, the same commands as data."""
    raise _refusal(category, code, message + (remediation(attempt_id) if step is None else step),
                   _remediation_exits(attempt_id) if step is None else exits or [])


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
    step = stop_step(row["runtime_id"], getattr(adapter, "engine", None)) + _resolve_step(attempt_id)
    step_exits = _step_exits(attempt_id, row["runtime_id"], getattr(adapter, "engine", None))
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
            _refuse("refused", "precondition", "integration retirement requires a positively stopped or never-started attempt", attempt_id, step, step_exits)
        if current["runtime_id"] is None:
            if _nothing_started(store, attempt_id):
                return current
            if (current["execution_runtime"] != "not-started" and not cancelled_unstarted) or store.operation_record(attempts._start_operation_id(current)) is not None:
                _refuse("refused", "precondition", "integration retirement has no positive never-started proof", attempt_id, step, step_exits)
        elif not attempts.start_submission_returned(store, current):
            _refuse("refused", "precondition", "integration start submission remains unresolved", attempt_id, step, step_exits)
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
            if _nothing_started(store, attempt_id):
                # 05L: THE JOURNALLED START TOOK THE LANE, and its recorded
                # "nothing started" gives it back here, in this retirement's own
                # write, so it is returned exactly once.
                _release_nothing_started(store, connection, attempt_id,
                                         "integration start started nothing; retired")
                _owe_discharge(store, operands, operation)
                return dict(operands, execution_runtime="destroyed", cleanup="retained")
            attempts.observe(store, attempt_id=attempt_id, axis="cleanup", value="retained")
            _owe_discharge(store, operands, operation)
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
        _refuse("refused", "precondition", "integration runtime cessation is unproved", attempt_id, step, step_exits)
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
        settled = intake._settle_recordless_cleanup(store, connection, attempt_id, observed, operation,
                                                   why="integration runtime retired; evidence retained", custody=adapter)
        if settled.get("cleanup") == "retained":
            _owe_discharge(store, operands, operation)
        return settled
    answer = store.transact(operation["operation_id"], KIND, signature, settle)
    _discharge(store, port, operands, operation, answer)
    return answer


# Round 2 (item 9): CLEANUP AND THE GATE DISCHARGE ARE ONE JOURNALLED STEP. The
# write that commits a retirement's cleanup also journals that its Authority
# gate discharge is owed. A manager that stops between the cleanup and the
# discharge therefore leaves the debt on record, and `discharge_owed` pays it
# on the next tick. Nothing else of the ending repeats.
OWED = KIND + ".discharge-owed"


def _owed_id(attempt_id):
    return KIND + ":" + attempt_id + ":discharge-owed"


def _owe_discharge(store, operands, operation):
    """Journal "gate discharge owed" INSIDE the transaction that commits this retirement's cleanup."""
    if operands["reason"] == "integrated":
        return
    from .store import _recorded
    owed = {"attempt_id": operands["attempt_id"], "operands": dict(operands), "cleanup_operation": dict(operation),
            "gate_discharge": "owed"}
    store._record(_owed_id(operands["attempt_id"]), OWED, manager_signature(OWED, owed), "committed", _recorded(owed), None)


def discharge_owed(store, port, attempt_id):
    """Discharge the Authority gate an ended integration attempt still owes, or answer None when it owes none.

    Idempotent, and reached on every tick for an ended attempt: the owed
    record names the committed retirement, the discharge is journalled under
    its own identity, and once that record exists this only reads it back.
    """
    from .store import replayed_as_signed
    boundaries.identity(attempt_id, "an integration attempt")
    owed = replayed_as_signed(store, _owed_id(attempt_id), OWED, what="an integration gate discharge owed")
    if owed is None:
        return None
    operands, operation = owed["operands"], owed["cleanup_operation"]
    found, answer = store.replay(operation["operation_id"], manager_signature(KIND, operands), kind=KIND)
    if not found:
        return None
    require_capabilities(port, attempt_id)
    return _discharge(store, port, operands, operation, answer)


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
