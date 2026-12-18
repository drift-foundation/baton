"""Instance-addressed retained failure settlement; no serving composition."""
from tools import command_errors
import argparse
import hashlib
from contextlib import ExitStack
import json
from pathlib import Path
import sys

from baton_v12.authority import Authority
from baton_v12.contracts import ContractRefusal, digest
from baton_v12.job_manager import JobStore, episodes, scheduler, submission
from baton_v12.worker_manager import ControlStore, attempts, boundaries, intake, tokens, frozen_output_of
from baton_v12.worker_manager import stopped_settlement as owner
from tools import instance, single_worker, stage_execution
from tools.fresh_attempt_ports import InstanceOwnership

SCHEMA = "baton.v12.installed-settlement/1"
COMMANDS = ("settlement-preview", "settle-stopped", "settlement-status",
            "settlement-remove")
REMOVAL_SCHEMA = "baton.v12.installed-settlement-removal/1"


def _refuse(message):
    raise ContractRefusal("refused", "precondition", message)


def _document(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError) as fault:
        _refuse("settlement document is unreadable: " + type(fault).__name__)


def _binding(selector, configuration):
    return {"instance": selector["destination"], "authority_uuid": selector["authority_uuid"],
            "runtime_digest": selector["runtime"]["digest"], "deployment_digest": "sha256:" + hashlib.sha256(json.dumps(configuration, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("utf-8")).hexdigest(),
            "job_store": selector["job_store"], "control_store": selector["control_store"]}


def _request(document, binding):
    held = boundaries.document(document, "an installed settlement request", required=("schema", "binding", "job_id", "stage_id", "episode", "operation_id", "request"))
    if held["schema"] != SCHEMA or held["binding"] != binding:
        _refuse("settlement request names another instance, package or deployment")
    for key in ("job_id", "stage_id", "operation_id"):
        boundaries.identity(held[key], "an installed settlement identity")
    if type(held["episode"]) is not int or held["episode"] < 1:
        _refuse("settlement episode counts from one")
    expected = _operation(held)
    if type(held["request"]) is not dict or held["request"].get("operation_id") != expected:
        _refuse("settlement core operation does not bind this installed selection")
    return held


def _operation(held):
    return "installed-settlement:" + digest({key: held[key] for key in ("binding", "job_id", "stage_id", "episode", "operation_id")})[7:]


def _stage(jobs, held):
    with jobs.read_snapshot():
        if submission.job_of(jobs, held["job_id"]) is None:
            _refuse("settlement Job does not exist in this instance")
        rows = [row for row in submission.stages_of(jobs, held["job_id"]) if row["stage_id"] == held["stage_id"]]
        episode = episodes.episode_of(jobs, held["stage_id"], held["episode"])
        if len(rows) != 1 or episode is None:
            _refuse("settlement stage or episode does not belong to this Job")
        stage = episodes.attempting(rows[0], episode)
        allocation = scheduler.allocation_of(jobs, stage["attempt_id"])
    if allocation is None or allocation["stage_id"] != stage["stage_id"] or allocation["episode"] != stage["episode"]:
        _refuse("settlement episode has no exact recorded worker allocation")
    if held.get("request") is not None and held["request"].get("attempt_id") != stage["attempt_id"]:
        _refuse("settlement request names another attempt")
    return stage, allocation


def _worker(configuration, allocation):
    # Validate the whole deployment with its existing owner, without starting it.
    given = stage_execution.held_configuration(configuration)
    if allocation["generation"] != given["pool_generation"]:
        _refuse("settlement allocation belongs to another deployment generation")
    workers = [one for one in configuration["workers"] if one["worker_id"] == allocation["worker_id"]]
    if len(workers) != 1:
        _refuse("settlement worker is no longer configured")
    return workers[0]["deployment"]


class _AssignmentReader:
    def __init__(self, authority):
        self.authority = authority

    def assignment_of(self, work_id, authority_uuid):
        if authority_uuid != self.authority.authority_uuid:
            _refuse("settlement assignment belongs to another Authority")
        return self.authority.assignment_of(work_id)


def _runtime(deployment):
    # Only read capabilities escape this composition. No stop/remove/normalize.
    from tools.job_manager import _ReclaimAdapter
    source = _ReclaimAdapter(deployment["engine"], single_worker.effective_engine_run(),
                             deployment.get("custodian_image_digest"))
    class Observation:
        observe = staticmethod(source.observe)
    if deployment.get("custodian_image_digest") is not None:
        Observation.surviving_helpers = staticmethod(source.surviving_helpers)
    return Observation()


def _core_request(control, stage, held, delivery):
    with control.snapshot():
        records = [one for one in attempts.runtime_recovery_inventory(control) if one["attempt_id"] == stage["attempt_id"]]
    if len(records) != 1 or records[0]["token"] is None:
        _refuse("settlement attempt has no exact retained runtime and token")
    runtime, token = records[0]["runtime"], records[0]["token"]
    return {"schema": owner.SCHEMA, "operation_id": _operation(held),
            "attempt_id": stage["attempt_id"], "runtime_id": runtime["runtime_id"],
            "assignment": runtime["assignment"], "start_operation_id": token["operation"],
            "token": {key: token[key] for key in ("domain", "generation", "owner", "launch")},
            "failure_digest": owner.failure_digest(delivery)}


def _composed(configuration, jobs, control):
    """The instance's own serving composition, built and never served."""
    return stage_execution.operations_from(
        configuration, jobs, control,
        lifetime_policy=stage_execution.native_lifetime_policy(configuration))


REMOVAL_PREVIEW_SCHEMA = "baton.v12.installed-settlement-removal-preview/1"
REMOVAL_KIND = "owner.settlement-remove"


def _removal_stage(jobs, job_id, attempt_id, phase):
    """The exact stage episode of ONE attempt of ONE Job, from recorded state.

    02U: the owner names the Job and the attempt (and optionally the phase);
    the stage and episode are derived from the attempt's own allocation and
    never supplied by hand. A foreign attempt refuses before anything else.
    """
    from baton_v12.job_manager.owner_phase_start import phase_matches
    with jobs.read_snapshot():
        if submission.job_of(jobs, job_id) is None:
            _refuse("removal Job does not exist in this instance")
        allocation = scheduler.allocation_of(jobs, attempt_id)
        if allocation is None:
            _refuse(f"attempt {attempt_id!r} has no recorded worker allocation in this instance")
        rows = [row for row in submission.stages_of(jobs, job_id) if row["stage_id"] == allocation["stage_id"]]
        if len(rows) != 1:
            _refuse(f"attempt {attempt_id!r} does not belong to Job {job_id!r}")
        if phase is not None and rows[0]["stage_id"] not in {row["stage_id"] for row in phase_matches(jobs, job_id, phase)}:
            _refuse(f"attempt {attempt_id!r} does not belong to phase {phase!r} of Job {job_id!r}")
        episode = episodes.episode_of(jobs, allocation["stage_id"], allocation["episode"])
        if episode is None or episode["attempt_id"] != attempt_id:
            _refuse(f"attempt {attempt_id!r} is not the recorded attempt of its stage episode")
        stage = episodes.attempting(rows[0], episode)
    return stage, allocation


def _removal_plan(configuration, jobs, control, binding, *, job_id, attempt_id, phase, selector="<instance.json>"):
    """WHAT A REMOVAL WOULD DO, AND WHY, derived only from recorded state and
    (for an uncertain runtime) one read-only engine observation of the exact
    recorded runtime. Answers `(plan, refusal, observation)`; eligibility
    never raises here, so a stale preview can be told from a refused one.
    """
    stage, allocation = _removal_stage(jobs, job_id, attempt_id, phase)
    before = attempts.attempt_runtime_of(control, attempt_id)
    runtime_id = None if before is None else before["runtime_id"]
    declared = None if runtime_id is None else intake.abandonment_declared(control, attempt_id=attempt_id)
    plan = {"schema": REMOVAL_PREVIEW_SCHEMA, "binding": binding, "job_id": job_id,
            "phase": stage["kind"], "stage_id": stage["stage_id"], "episode": stage["episode"],
            "attempt_id": attempt_id, "worker_id": allocation["worker_id"],
            "allocation_state": allocation["allocation_state"], "runtime_id": runtime_id,
            "recorded": None if before is None else {"execution_runtime": before["execution_runtime"], "cleanup": before["cleanup"]},
            "observed": None, "declared": declared is not None, "action": None}
    # 03Y: WHICH OWNER ENDS A STOPPED RUNTIME. An attempt whose worker never
    # answered is abandoned (`intake.abandon_attempt`, which refuses an
    # answered one); an ANSWERED attempt -- its output frozen, possibly sealed
    # and offered with cleanup pending -- is retired by the ordinary settlement
    # owner (`settle_ended_attempt(retire_stopped=True)`), which removes the
    # exact stopped runtime and retains every output byte. Named in the plan,
    # so the digest binds the owner the removal will use.
    if declared is None and runtime_id is not None and frozen_output_of(control, attempt_id) is not None:
        plan["owner"] = "settlement"
    refusal, observation = None, None
    recorded = None if before is None else before["execution_runtime"]
    if _direct_integration(configuration, stage) and (declared is not None or allocation["allocation_state"] in scheduler.LIVE_STATES):
        # 05L-D (owner ruling 2026-12-17): A DIRECT INTEGRATION IS NEVER SETTLED
        # HERE. Whether its container exists is Docker's answer for the start's
        # journalled name, which the serving manager's reconciler records and
        # acts on; no owner confirms an absence, and the ordinary removal ends
        # on a workspace token a direct integration never had. The refusal
        # names the integration's own complete command, so there is no dead end.
        # Round 3: the integration's own command is DATA (`exits`), beside a sentence that names none.
        if recorded in ("quiescent", "destroyed", "not-started"):
            refusal = (f"integration attempt {attempt_id!r} is recorded {recorded!r} and is retired and released by its "
                       f"own ending, never by this removal")
            plan["exits"] = [_end_integration(attempt_id, selector)]
        else:
            refusal = (f"integration attempt {attempt_id!r} is recorded {recorded!r} and is not settled by this removal: "
                       f"the serving manager settles an integration from Docker's answer for its start's container "
                       f"name (a running one is stopped by cancelling its Job)")
            plan["exits"] = [_resolve_start(attempt_id, selector)]
    elif declared is not None:
        # A DECLARED REMOVAL IS FINISHED OR ANSWERED, never declared twice,
        # whatever the allocation reads since.
        plan["action"] = "finish-declared-removal"
    elif allocation["allocation_state"] not in scheduler.LIVE_STATES:
        refusal = (f"attempt {attempt_id!r} holds no worker allocation (it is "
                   f"{allocation['allocation_state']}); there is nothing to recover")
    elif before is not None and recorded == "destroyed" and before["cleanup"] == "pending":
        try:
            deployment = _worker(configuration, allocation)
            delivery = single_worker.settlement_delivery(deployment, jobs, control, stage, worker_id=allocation["worker_id"])
            if delivery is None:
                _refuse("removal has no validated retained faulted exchange")
            selection = {"binding": binding, "job_id": job_id, "stage_id": stage["stage_id"],
                         "episode": stage["episode"], "operation_id": "expired-removal"}
            owner.require_expired_removal(control, _core_request(control, stage, selection, delivery))
            plan["action"] = "settle-expired-removal"
        except ContractRefusal as refused:
            refusal = refused.message
    elif runtime_id is not None and recorded == "quiescent":
        plan["action"] = "remove-stopped-runtime"
    elif runtime_id is not None and recorded == "uncertain":
        # THE ENGINE IS ASKED, READ-ONLY, about the exact recorded container,
        # BY ID. A listing is never asked: an empty one proves nothing.
        state, _, observation = attempts._observed(_runtime(_worker(configuration, allocation)), runtime_id)
        plan["observed"] = state
        plan["state"] = "UNCERTAIN"
        check = (f"Runtime state is UNCERTAIN: Baton cannot establish where runtime {runtime_id!r} is. "
                 f"Check the host (for example `sudo docker inspect {runtime_id}`), then run "
                 f"`run settlement-preview {job_id} --instance {selector} --attempt {attempt_id}`")
        if state == "quiescent":
            plan["action"] = "record-stopped-then-remove"
        elif state == "absent":
            # 02U owner ruling: the engine answered, by this exact id, that the
            # container does not exist. Recorded as that observation, then the
            # cleanup is settled and the allocation discharged.
            plan["action"] = "confirm-absent-then-discharge"
        elif state == "running":
            refusal = (f"runtime {runtime_id!r} is running: removal is not a way to stop work. "
                       f"Use `job cancel <job>`, or take-manual-control and stop the exact container "
                       f"through the engine, then preview again")
        else:
            refusal = (f"{check}. The engine cannot describe it ({observation}); "
                       f"the allocation is kept")
    else:
        refusal = (f"removal is for a positively stopped attempt: this one's runtime is recorded "
                   f"{recorded!r} and no removal of it was declared. A running attempt is "
                   f"stopped by cancellation or its deadline first; an attempt with no runtime "
                   f"has nothing to remove")
    plan["refusal"] = refusal
    return plan, stage, observation


def _end_integration(attempt_id, selector):
    """The integration's own ending, as an exit: its command is an argv built with the installed renderer."""
    from baton_v12.worker_manager.integration_retirement import _exit
    from tools import command_errors
    return _exit("end", command_errors.installed_argv(["attempt", "end-integration", "--attempt", attempt_id, "--instance", str(selector)]),
                 "end this integration attempt, which retires it and releases its capacity")


def _resolve_start(attempt_id, selector):
    """The integration start's own settlement, as an exit."""
    from baton_v12.worker_manager.integration_retirement import _exit
    from tools import command_errors
    return _exit("settle", command_errors.installed_argv(["attempt", "resolve-start", "--attempt", attempt_id, "--instance", str(selector)]),
                 "settle this integration start now, from Docker's answer")


def _refuse_plan(plan):
    """Refuse with a removal plan's own refusal; the commands it names travel as data."""
    from baton_v12.worker_manager.integration_retirement import _refusal
    raise _refusal("refused", "precondition", plan["refusal"], plan.get("exits") or [])


def _direct_integration(configuration, stage):
    """An integration attempt its own owner ends (`attempt end-integration`), as `stage_execution._prepares` decides it."""
    return stage["kind"] == "integration" and configuration.get("integration_preparation") is not True


def removal_commands(job_id, attempt_id, selector="<instance.json>"):
    """The owner's two supported commands for one attempt's removal (02U)."""
    return {"command": ["run", "settlement-preview", job_id, "--instance", selector,
                        "--attempt", attempt_id],
            "then": ["run", "settlement-remove", job_id, "--instance", selector,
                     "--attempt", attempt_id, "--digest", "<digest from settlement-preview>",
                     "--reason", "<why>"]}


def _removal_identity(attempt_id, given):
    return REMOVAL_KIND + ":" + attempt_id + ":" + given[7:]


def _open_selection(selector_path):
    selector = instance.read(selector_path)
    instance.verify(selector)
    configuration = _document(selector["deployment"])
    places = instance.layout(selector["destination"])
    if configuration.get("authority_uuid") != selector["authority_uuid"] or Path(configuration.get("authority_store", "")).resolve() != Path(places["authority_store"]).resolve():
        _refuse("removal deployment and instance Authority do not agree")
    return selector, configuration


def _removal_operands(job_id, attempt_id, phase):
    boundaries.identity(job_id, "an installed removal Job")
    boundaries.identity(attempt_id, "an installed removal attempt")
    if phase is not None:
        boundaries.identity(phase, "an installed removal phase")


def preview_removal(selector_path, *, job_id, attempt_id, phase=None, clock=None):
    """02U: SHOW EXACTLY WHAT `settlement-remove` WOULD REMOVE, AND WHY.

    Read-only: both stores are opened read-only and the engine is only asked
    to describe the exact recorded runtime. The answer carries a digest of
    the plan; `settlement-remove` requires that digest and refuses when the
    recorded or observed state no longer produces it.
    """
    from tools.job_manager import _utc_clock
    clock = clock or _utc_clock()
    _removal_operands(job_id, attempt_id, phase)
    selector, configuration = _open_selection(selector_path)
    binding = _binding(selector, configuration)
    with ExitStack() as opened:
        jobs = opened.enter_context(JobStore.open_readonly(selector["job_store"], authority_uuid=selector["authority_uuid"], incarnation="settlement-reader", clock=clock))
        control = opened.enter_context(ControlStore.open_readonly(selector["control_store"], incarnation="settlement-reader", clock=clock))
        plan, _, observation = _removal_plan(configuration, jobs, control, binding, job_id=job_id, attempt_id=attempt_id, phase=phase, selector=selector_path)
    if plan["refusal"] is not None:
        _refuse_plan(plan)
    given = digest(plan)
    return {"schema": REMOVAL_PREVIEW_SCHEMA, "plan": plan, "digest": given, "observation": observation,
            "command": ["run", "settlement-remove", job_id, "--instance", str(selector_path),
                        "--attempt", attempt_id, "--digest", given, "--reason", "<why>"],
            "requires": "the manager stopped"}


def remove(selector_path, *, job_id, attempt_id, digest_given, reason, phase=None,
           clock=None, compose=None):
    """REMOVE ONE POSITIVELY STOPPED ATTEMPT'S RUNTIME, through the
    composition's own supported abandonment ending, EXACTLY AS PREVIEWED.

    02U (recovery audit G3): the owner names the Job and the attempt; the
    stage, episode, runtime and allocation are derived from recorded state
    by `preview_removal`, whose digest this requires. A changed state is a
    stale digest and refuses; nothing is removed blind.

    W385695 (review 2026-11-24T00-28-00Z C4). `settle-stopped` is retain-only
    by design; the removal that establishes positive absence is the serving
    composition's `abandon_attempt`, which removes the exact runtime, proves
    it absent, retains the workspace and returns the exact token.

    WHAT IT ACCEPTS: a runtime recorded `quiescent`; a faulted exchange whose
    exact runtime is destroyed with cleanup pending and its token expired; a
    removal already declared (finished, never declared twice); and -- 02U --
    a runtime recorded `uncertain` (engine/runtime loss, allocation
    `recovery-required`) whose exact container the engine NOW positively
    reports stopped. That observation is recorded through the ordinary
    reconciliation owner first (`uncertain` -> `quiescent` is a positive
    observation, never an inference), then removed. Once cleanup is settled
    a `recovery-required` allocation is released exactly as the scheduler's
    own reconciliation releases it, so `settle-attempt` and `start-phase`
    (or `cancel-job`) then proceed as for any ended attempt. A running,
    unobservable, absent-while-uncertain or never-started runtime refuses,
    naming why.

    REPLAY: the completed act is journalled under the attempt and digest; the
    identical command answers that record with no new effect. An act cut
    after its intent finishes on the identical command.

    THE MANAGER MUST BE STOPPED. The composition takes the instance's
    workspace guard exactly as serving does.
    """
    from tools.job_manager import _utc_clock
    from baton_v12.job_manager.store import job_signature
    clock = clock or _utc_clock()
    _removal_operands(job_id, attempt_id, phase)
    boundaries.text(digest_given, "a settlement removal preview digest")
    if not digest_given.startswith("sha256:") or len(digest_given) != 71:
        _refuse("settlement-remove needs the digest printed by settlement-preview")
    boundaries.text(reason, "an installed removal reason")
    if not reason.strip():
        _refuse("settlement-remove needs the operator's own reason")
    selector, configuration = _open_selection(selector_path)
    binding = _binding(selector, configuration)
    operation = _removal_identity(attempt_id, digest_given)
    # THE REASON IS NOT AN OPERAND OF THE REPLAY: a repeat chooses nothing,
    # and the first committed declaration's reason is the one answered.
    operands = {"job_id": job_id, "attempt_id": attempt_id, "phase": phase, "digest": digest_given}
    with ExitStack() as opened:
        jobs = opened.enter_context(JobStore.open(selector["job_store"], authority_uuid=selector["authority_uuid"], incarnation="settlement-remove", clock=clock))
        control = opened.enter_context(ControlStore.open(selector["control_store"], incarnation="settlement-remove", clock=clock))
        found, answered = jobs.replay(operation, job_signature(REMOVAL_KIND, operands), kind=REMOVAL_KIND)
        if found:
            return answered
        intent = jobs.operation_record(operation + ":intent")

        def selected():
            plan, stage, _ = _removal_plan(configuration, jobs, control, binding, job_id=job_id, attempt_id=attempt_id, phase=phase, selector=selector_path)
            if intent is not None and _direct_integration(configuration, stage):
                # 05L-D round 2 (D): AN INTERRUPTED REMOVAL DECLARED BEFORE THE UPGRADE
                # is not finished by its old plan. The current plan is returned
                # (it names no removal for an integration) and `remove` routes the
                # attempt to the reconciler below, before any other code runs.
                return plan, stage
            if intent is not None:
                # THE SAME ACT, CUT AFTER ITS INTENT: finish it. Its recorded
                # plan is the one previewed; the state has moved by this act.
                recorded = jobs.replay(operation + ":intent", job_signature(REMOVAL_KIND + ".intent", operands), kind=REMOVAL_KIND + ".intent")[1]
                return recorded["plan"], stage
            if plan["refusal"] is not None and plan.get("exits"):
                # Round 4: A DIRECT INTEGRATION'S REFUSAL IS NOT REPLACED BY "STALE". A
                # digest previewed before the upgrade, repeated with no journalled
                # removal intent, never matches the current plan; the plan's own
                # refusal carries the integration's command as data, and sending
                # the owner to preview again would only refuse with it there.
                _refuse_plan(plan)
            if digest(plan) != digest_given:
                now = plan["refusal"] or ("current action " + str(plan["action"]))
                _refuse(f"stale settlement preview: {digest_given} no longer describes attempt "
                        f"{attempt_id!r} ({now}); run settlement-preview again")
            if plan["refusal"] is not None:
                _refuse_plan(plan)
            return plan, stage

        # Reject obvious ineligibility before serving composition can configure
        # stores or credentials. Repeat the complete selection under exclusion.
        selected()
        ownership = InstanceOwnership.of(control, configuration)
        opened.enter_context(ownership.held())
        opened.enter_context(ownership.invocation("settlement-remove:" + job_id))
        if _binding(instance.read(selector_path), _document(selector["deployment"])) != binding:
            _refuse("removal instance or deployment changed before exclusion was acquired")
        plan, stage = selected()
        if _direct_integration(configuration, stage):
            # 05L-D round 2 (D): THE UPGRADE PATH. Reached only by a removal whose
            # intent an older manager journalled and never finished (a fresh
            # request for a direct integration is refused above). Whether this
            # integration's container exists is Docker's answer for its start's
            # journalled name, so the attempt is handed to the reconciler here,
            # BEFORE the owner absence confirmation, the removal and the
            # abandonment below: none of them is reachable for an integration.
            operations = (compose or _composed)(configuration, jobs, control)
            opened.callback(getattr(operations, "close", lambda: None))
            settled = operations.refresh_runtime(stage) or {}
            after = attempts.attempt_runtime_of(control, attempt_id)
            ended = after["cleanup"] in ("complete", "retained")
            # Round 3: WHAT THE RECONCILIATION ACTUALLY DID, from its own answer. A
            # cancelled integration's container is removed by it, and that is
            # reported as `removed`; a container found gone is `absent`; one
            # found and kept is `attached`. Reaching here means the
            # reconciliation succeeded (a refusal leaves as the refusal), so
            # the command exits successfully (`reconciled`).
            outcome = ("removed" if settled.get("removal") == "removed"
                       else "attached" if settled.get("outcome") == "attached"
                       else "absent" if settled.get("removal") == "absent" or settled.get("outcome") in ("not-started", "destroyed")
                       else "nothing-to-settle")
            return {"schema": REMOVAL_SCHEMA, "selection": {key: plan[key] for key in ("job_id", "phase", "stage_id", "episode", "attempt_id")},
                    "attempt_id": attempt_id, "digest": digest_given, "action": "integration-start-reconciled",
                    "reconciled": True, "outcome": outcome,
                    "before": plan["recorded"], "after": {"execution_runtime": after["execution_runtime"], "cleanup": after["cleanup"]},
                    "removed": outcome == "removed", "allocation_state": scheduler.allocation_of(jobs, attempt_id)["allocation_state"],
                    "why": "this removal was declared before integrations were settled from Docker's answer for the start's "
                           "container name; its recorded plan was not replayed and no owner absence confirmation ran: the "
                           "integration start was reconciled instead, and `outcome` says what that did to its container",
                    # What is still owed, as data: nothing for an ended attempt or for an
                    # attached container that runs on (the Run continues).
                    "next": None if ended or (outcome == "attached" and after["execution_runtime"] == "running")
                            else _end_integration(attempt_id, selector_path) if after["execution_runtime"] in ("quiescent", "destroyed", "not-started")
                            else _resolve_start(attempt_id, selector_path)}
        before = attempts.attempt_runtime_of(control, attempt_id)
        if intent is None:
            record = {"operands": operands, "plan": plan}
            jobs.transact(operation + ":intent", REMOVAL_KIND + ".intent", job_signature(REMOVAL_KIND + ".intent", operands), lambda _: record)
        operations = (compose or _composed)(configuration, jobs, control)
        opened.callback(getattr(operations, "close", lambda: None))
        expected = {"record-stopped-then-remove": ("quiescent", "quiescent"),
                    "confirm-absent-then-discharge": ("absent", "destroyed")}.get(plan["action"])
        if expected is not None and attempts.attempt_runtime_of(control, attempt_id)["execution_runtime"] == "uncertain":
            # ASKED AGAIN, BY ID, UNDER THE INSTANCE GUARD -- also on a resumed
            # intent -- before anything is recorded or removed.
            state, _, why = attempts._observed(_runtime(_worker(configuration, scheduler.allocation_of(jobs, attempt_id))), plan["runtime_id"])
            if state != expected[0]:
                _refuse(f"Runtime state is UNCERTAIN: runtime {plan['runtime_id']!r} was previewed "
                        f"{expected[0]} and the engine now answers {state} ({why}); nothing was "
                        f"recorded or removed. Check the host, then run `run settlement-preview "
                        f"{job_id} --instance {selector_path} --attempt {attempt_id}`")
            workers = getattr(operations, "workers", None)
            worker = operations if workers is None else next((one["operations"] for one in workers if one["worker_id"] == plan["worker_id"]), None)
            if worker is None:
                _refuse(f"removal worker {plan['worker_id']!r} is not composed by this deployment")
            if plan["action"] == "confirm-absent-then-discharge":
                # THE OWNER'S EXPLICIT CONFIRMATION, bound to the previewed
                # digest and the exact runtime id: the only way out of
                # `uncertain` to `destroyed` (owner ruling 2026-12-12).
                attempts.confirm_owner_absence(control, _runtime(_worker(configuration, scheduler.allocation_of(jobs, attempt_id))), attempt_id=attempt_id,
                    confirmation={"schema": attempts.OWNER_ABSENCE_CONFIRMATION, "runtime_id": plan["runtime_id"], "preview_digest": digest_given})
            else:
                # RECORDED THROUGH THE ORDINARY RECONCILIATION OWNER.
                worker.refresh_runtime(stage)
            observed = attempts.attempt_runtime_of(control, attempt_id)["execution_runtime"]
            if observed != expected[1]:
                _refuse(f"Runtime state is UNCERTAIN: runtime {plan['runtime_id']!r} is now recorded "
                        f"{observed!r}, not {expected[1]!r}; nothing was removed. Check the host, then "
                        f"run `run settlement-preview {job_id} --instance {selector_path} "
                        f"--attempt {attempt_id}`")
        declared = intake.abandonment_declared(control, attempt_id=attempt_id)
        # THE DECLARATION DECIDES, NOT THIS CALL: a removal already declared
        # replays its own reason.
        used = reason if declared is None else declared["reason"]
        if plan.get("owner") == "settlement":
            # THE ALLOCATION'S OWN WORKER, as the uncertain branch above: the
            # pooled entry refuses a recovery-required allocation for Start,
            # and this removal is that allocation's recovery owner.
            workers = getattr(operations, "workers", None)
            worker = operations if workers is None else next((one["operations"] for one in workers if one["worker_id"] == plan["worker_id"]), None)
            if worker is None:
                _refuse(f"removal worker {plan['worker_id']!r} is not composed by this deployment")
            worker.settle_ended_attempt(stage=stage, retire_stopped=True)
            # And, as owner Start does after the same settlement, the stopped
            # review's attachment is released (no verdict is authored); a
            # non-review attempt has none and this answers None.
            from baton_v12.worker_manager import review_cycles
            review_cycles.end_retained_review(control, attempt_id=attempt_id)
            abandoned = None
        else:
            abandoned = operations.abandon_attempt(attempt_id=attempt_id, stage=stage, reason=used)
        after = attempts.attempt_runtime_of(control, attempt_id)
        removed = after["execution_runtime"] == "destroyed" and after["cleanup"] in ("complete", "retained")
        allocation = scheduler.allocation_of(jobs, attempt_id)
        if removed and allocation["allocation_state"] == "recovery-required":
            # THE SCHEDULER'S OWN RELEASE, under its own reason and operation
            # identity: positive settled cleanup ends the quarantine.
            allocation = scheduler.release(jobs, attempt_id, "cleanup-" + after["cleanup"])
        result = {"schema": REMOVAL_SCHEMA, "selection": {key: plan[key] for key in ("job_id", "phase", "stage_id", "episode", "attempt_id")},
                  "attempt_id": attempt_id, "digest": digest_given, "action": plan["action"],
                  # WHETHER THIS CALL FOUND THE REMOVAL ALREADY DECLARED, and the
                  # reason that declaration carries -- the one that was used.
                  "replayed": declared is not None, "reason": used,
                  "before": plan["recorded"],
                  "after": {"execution_runtime": after["execution_runtime"], "cleanup": after["cleanup"]},
                  "removed": removed, "allocation_state": allocation["allocation_state"],
                  "abandonment": {name: (abandoned or {}).get(name) for name in ("outcome", "cleanup", "disposition")} if type(abandoned) is dict else None}
        if not removed:
            return result
        _captured(configuration, control, attempt_id)
        return jobs.transact(operation, REMOVAL_KIND, job_signature(REMOVAL_KIND, operands), lambda _: result)


def _captured(configuration, control, attempt_id):
    """06R (DESIGN FILE-3/FILE-4): Docker has answered that this attempt's
    runtime is gone, so a development turn's files become Baton's commit now,
    exactly as an ordinary ending's do; an ending that faulted before it could
    run never captured them. No line writer, or a turn that changed nothing,
    commits nothing. Replays capture again and commit nothing."""
    return stage_execution.capture_stopped_turn(
        control, stage_execution._profile_of(configuration, None), attempt_id,
        message=SETTLED_TURN)


SETTLED_TURN = "Files of a stopped turn retained by settlement"


def execute(command, selector_path, *, document=None, job_id=None, stage_id=None,
            episode=None, operation_id=None, clock=None):
    """Compose public owners over the stores derived by the installed selector."""
    from tools.job_manager import _utc_clock
    clock = clock or _utc_clock()
    if command not in COMMANDS or command == "settlement-remove":
        _refuse("unknown installed settlement command")
    selector = instance.read(selector_path)
    instance.verify(selector)
    configuration = _document(selector["deployment"])
    places = instance.layout(selector["destination"])
    if configuration.get("authority_uuid") != selector["authority_uuid"] or Path(configuration.get("authority_store", "")).resolve() != Path(places["authority_store"]).resolve():
        _refuse("settlement deployment and instance Authority do not agree")
    binding = _binding(selector, configuration)
    if command == "settlement-preview":
        held = {"schema": SCHEMA, "binding": binding, "job_id": job_id, "stage_id": stage_id,
                "episode": episode, "operation_id": operation_id}
        for key in ("job_id", "stage_id", "operation_id"):
            boundaries.identity(held[key], "an installed settlement identity")
        if type(episode) is not int or episode < 1:
            _refuse("settlement episode counts from one")
    else:
        held = _request(document, binding)
    with ExitStack() as opened:
        jobs = opened.enter_context(JobStore.open_readonly(selector["job_store"], authority_uuid=selector["authority_uuid"], incarnation="settlement-reader", clock=clock))
        control = opened.enter_context(ControlStore.open_readonly(selector["control_store"], incarnation="settlement-reader", clock=clock))
        report = owner.status(control, held["request"]) if command != "settlement-preview" else {"state": "not-selected"}
        # A writable opener is reached only after the existing database has
        # passed read-only recognition and the instance guard has been acquired.
        if command == "settle-stopped":
            ownership = InstanceOwnership.of(control, configuration)
            opened.enter_context(ownership.held())
            opened.enter_context(ownership.invocation("settlement:" + held["request"]["attempt_id"]))
            if _binding(instance.read(selector_path), _document(selector["deployment"])) != binding:
                _refuse("settlement instance or deployment changed before exclusion was acquired")
        stage, allocation = _stage(jobs, held)
        deployment = _worker(configuration, allocation)
        if command == "settlement-status":
            return {"schema": "baton.v12.installed-settlement-status/1", "selection": held, "settlement": owner.status(control, held["request"])}
        # Replay must not reopen Authority or depend on launch files.
        delivery = None
        port = None
        if report["state"] == "not-selected":
            delivery = single_worker.settlement_delivery(deployment, jobs, control, stage, worker_id=allocation["worker_id"])
            if delivery is None:
                _refuse("settlement has no validated retained exchange delivery")
            authority = opened.enter_context(Authority.open_readonly(places["authority_store"], expected_authority_uuid=selector["authority_uuid"]))
            port = _AssignmentReader(authority)
        if command == "settlement-preview":
            held["request"] = _core_request(control, stage, held, delivery)
            answer = owner.preview(control, port, _runtime(deployment), tokens.Governance("workspace", tokens.workspace_identity), request=held["request"], delivery=delivery)
            return {"schema": "baton.v12.installed-settlement-preview/1", "request": held, "eligibility": answer}
        writable = opened.enter_context(ControlStore.open(selector["control_store"], incarnation="settlement", clock=clock))
        answer = owner.settle_stopped(writable, port, _runtime(deployment), tokens.Governance("workspace", tokens.workspace_identity), request=held["request"], delivery=delivery)
        return {"schema": "baton.v12.installed-settlement-status/1", "selection": held, "settlement": answer}


def main(argv, *, clock=None, stream=None):
    parser = command_errors.ArgumentParser(prog="manager settlement")
    parser.add_argument("command", choices=COMMANDS)
    parser.add_argument("--instance", required=True, help="installed instance.json selector")
    parser.add_argument("--document", help="exact request emitted by preview")
    parser.add_argument("--job")
    parser.add_argument("--attempt", help="settlement-preview/settlement-remove: the exact attempt whose runtime is removed")
    parser.add_argument("--phase", help="settlement-preview/settlement-remove: optional declared phase the attempt must belong to")
    parser.add_argument("--digest", help="settlement-remove: the digest printed by settlement-preview --attempt")
    parser.add_argument("--stage")
    parser.add_argument("--episode", type=int)
    command_errors.request_id(parser, dest="operation_id")
    parser.add_argument("--reason", help="settlement-remove: the operator's own reason")
    args = parser.parse_args(argv)
    removal = (args.attempt, args.phase, args.digest)
    if args.command == "settlement-remove":
        if any(value is not None for value in (args.document, args.operation_id, args.stage, args.episode)) \
                or any(value is None for value in (args.job, args.attempt, args.digest, args.reason)):
            parser.error("settlement-remove needs --job, --attempt, --digest (from settlement-preview --attempt) and --reason, optionally --phase")
        answer = remove(args.instance, job_id=args.job, attempt_id=args.attempt, phase=args.phase,
                        digest_given=args.digest, reason=args.reason, clock=clock)
        print(json.dumps(answer, sort_keys=True), file=stream or sys.stdout)
        # Round 3: an interrupted pre-upgrade removal of an integration is finished by
        # reconciling its start; that work succeeding is this command succeeding.
        return 0 if answer["removed"] or answer.get("reconciled") is True else 1
    if args.reason is not None or args.digest is not None:
        parser.error("--reason and --digest belong to settlement-remove")
    if args.command == "settlement-preview" and args.attempt is not None:
        if any(value is not None for value in (args.document, args.operation_id, args.stage, args.episode)) or args.job is None:
            parser.error("a removal preview needs --job and --attempt, optionally --phase")
        answer = preview_removal(args.instance, job_id=args.job, attempt_id=args.attempt, phase=args.phase, clock=clock)
        print(json.dumps(answer, sort_keys=True), file=stream or sys.stdout)
        return 0
    if any(value is not None for value in removal):
        parser.error("--attempt and --phase select a removal preview or settlement-remove")
    if args.command == "settlement-preview":
        if args.document is not None or any(value is None for value in (args.job, args.stage, args.episode, args.operation_id)):
            parser.error("preview needs --job, --stage, --episode and --request-id, without --document (or --job and --attempt for a removal preview)")
    elif args.document is None or any(value is not None for value in (args.job, args.stage, args.episode, args.operation_id)):
        parser.error("settlement and status need --document, without selection overrides")
    answer = execute(args.command, args.instance, document=_document(args.document) if args.document else None,
                     job_id=args.job, stage_id=args.stage, episode=args.episode, operation_id=args.operation_id, clock=clock)
    print(json.dumps(answer, sort_keys=True), file=stream or sys.stdout)
    return 0
