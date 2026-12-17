"""Installed owner controls and read-only drain status."""
from tools import command_errors
from pathlib import Path
import argparse
import json
import os
import sys
from contextlib import ExitStack

from baton_v12.authority import Authority, Refusal
from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import JobStore, admission_drain
from baton_v12.worker_manager import ControlStore
from tools import instance, project_catalog

COMMANDS = ("drain-admissions", "resume-admissions", "drain-status", "prepare-stop", "lossless-stop", "resume-execution", "close-worker", "reopen-worker", "retire-worker")
# 02Y: new verbs served only under `pool`; no `manager` spelling ever existed.
POOL_ONLY = ("lock", "unlock")


def main(argv, *, stream=None, clock=None, prog=None, command=None):
    """`command` fixes the verb when the CLI rename table serves it under a new
    noun (`instance prepare-stop`, `pool close-worker`, 01L S6a); otherwise
    the verb is the first operand (`manager drain-admissions`)."""
    from tools.job_manager import _utc_clock
    from tools.fresh_attempt_ports import InstanceOwnership, instance_identity, DeploymentBinding
    parser = command_errors.ArgumentParser(prog=prog or "manager")
    if command is None:
        parser.add_argument("command", choices=COMMANDS)
    else:
        if command not in COMMANDS + POOL_ONLY:
            raise ValueError("no admission control verb named " + repr(command))
        parser.set_defaults(command=command)
    if command is None or command in ("close-worker", "reopen-worker", "retire-worker", "lock", "unlock"):
        parser.add_argument("worker_id", nargs="?", metavar="W")
    else:
        parser.set_defaults(worker_id=None)
    if command in ("lock", "unlock"):
        # 02Y: one worker, or every worker of one account across this instance's teams.
        parser.add_argument("--account", metavar="ACCOUNT",
                            help="lock or unlock every worker that delivers this account, including ones added later")
        parser.usage = ("%(prog)s [W] [--account ACCOUNT] --instance I " + ("--reason TEXT " if command == "lock" else "")
                        + "--request-id ID")
        parser.description = ("Name one worker W, or --account ACCOUNT for every worker of this instance that delivers "
                              "it (all teams and projects, and workers added later). "
                              + ("A locked worker gets no new admissions; running attempts finish. No broker or "
                                 "credential is touched." if command == "lock" else
                                 "Unlocking an account leaves a worker's own lock in place; nothing is recomposed."))
    else:
        parser.set_defaults(account=None)
    parser.add_argument("--instance", required=True)
    command_errors.request_id(parser, dest="operation_id")
    parser.add_argument("--reason")
    parser.add_argument("--epoch", type=int)
    parser.add_argument("--target-file", help="explicit same-instance target format, stores, pool and context profiles")
    args = parser.parse_args(argv)
    stream = stream or sys.stdout
    clock = clock or _utc_clock()
    try:
        selector = instance.read(args.instance)
        instance.verify(selector)
        root = selector["destination"]
        paths = instance.layout(root)
        readonly = args.command == "drain-status"
        if args.command in ("lock", "unlock"):
            _lock_preflight(args)
        if not readonly and not args.operation_id:
            raise ValueError("retain an operation ID before dispatch and supply --request-id")
        owner = None if readonly else project_catalog._authenticate(selector, args.instance)
        with ExitStack() as stack:
            authority = stack.enter_context((Authority.open_readonly if readonly else Authority.open)(paths["authority_store"], expected_authority_uuid=selector["authority_uuid"]))
            jobs = stack.enter_context((JobStore.open_readonly if readonly else JobStore.open)(paths["job_store"], authority_uuid=selector["authority_uuid"], incarnation="admission-control", clock=clock))
            control = stack.enter_context(ControlStore.open_readonly(paths["control_store"], incarnation="admission-control", clock=clock))
            common = dict(operation_id=args.operation_id, instance_id=root)
            if args.command == "drain-status":
                result = admission_drain.report(jobs, control, authority, root, authority_store=paths["authority_store"],
                    target=json.loads(Path(args.target_file).read_text()) if args.target_file else None)
            elif args.command == "drain-admissions":
                result = admission_drain.drain_admissions(jobs, owner, reason=args.reason, **common)
            elif args.command == "resume-admissions":
                if args.epoch is None:
                    raise ValueError("resume requires the observed --epoch")
                result = admission_drain.resume_admissions(jobs, owner, epoch=args.epoch, **common)
            elif args.command == "prepare-stop":
                from baton_v12.worker_manager import workspaces
                accepted = admission_drain.request_stop(jobs, owner, reason=args.reason, **common)
                identity = instance_identity(root)
                deployment = DeploymentBinding(root, identity=identity)
                ownership = InstanceOwnership.of(control, deployment.configuration(), identity=identity)
                try:
                    if jobs.operation_record(args.operation_id) is not None:
                        result = admission_drain.prepare_stop(jobs, owner, reason=args.reason, **common)
                    else:
                        with ownership.held():
                            result = admission_drain.prepare_stop(jobs, owner, reason=args.reason, **common)
                except workspaces.ManagerActive:
                    result = accepted
            elif args.command == "lossless-stop":
                from baton_v12.worker_manager import workspaces
                accepted = admission_drain.request_lossless_stop(jobs, owner, epoch=args.epoch, **common)
                identity = instance_identity(root)
                deployment = DeploymentBinding(root, identity=identity)
                ownership = InstanceOwnership.of(control, deployment.configuration(), identity=identity)
                try:
                    result = admission_drain.lossless_stop(jobs, control, owner, epoch=args.epoch, ownership=ownership, **common)
                except workspaces.ManagerActive:
                    result = accepted
                except ContractRefusal as refusal:
                    admission_drain.answer_lossless_refusal(jobs, accepted, refusal)
                    raise
            elif args.command == "resume-execution":
                from baton_v12.worker_manager import workspaces
                accepted = admission_drain.request_resume_execution(jobs, owner, epoch=args.epoch, **common)
                identity = instance_identity(root)
                deployment = DeploymentBinding(root, identity=identity)
                ownership = InstanceOwnership.of(control, deployment.configuration(), identity=identity)
                try:
                    if jobs.operation_record(args.operation_id) is not None:
                        result = admission_drain.resume_execution(jobs, owner, epoch=args.epoch, **common)
                    else:
                        with ownership.held():
                            admission_drain.reconcile_effects(jobs, control)
                            result = admission_drain.resume_execution(jobs, owner, epoch=args.epoch, **common)
                except workspaces.ManagerActive:
                    result = accepted
                except ContractRefusal as refusal:
                    admission_drain.answer_lossless_refusal(jobs, accepted, refusal, kind="instance.execution-resume-answer")
                    raise
            elif args.command == "close-worker":
                result = admission_drain.close_worker(jobs, owner, operation_id=args.operation_id, worker_id=args.worker_id, reason=args.reason)
            elif args.command in ("lock", "unlock"):
                from baton_v12.job_manager import worker_lock
                selector_text = os.path.abspath(args.instance)
                target = dict(worker_id=args.worker_id, account=args.account, selector=selector_text)
                try:
                    if args.command == "lock":
                        result = worker_lock.lock(jobs, owner, operation_id=args.operation_id, reason=args.reason, **target)
                    else:
                        result = worker_lock.unlock(jobs, owner, operation_id=args.operation_id, **target)
                except ContractRefusal as refusal:
                    if refusal.code != "operation-collision":
                        raise
                    # 02Y R2: a reused id with different operands is a DISTINCT act: the
                    # same requested command with a fresh id, never a replayed one.
                    import uuid
                    raise ValueError("request id " + repr(args.operation_id) + " already recorded a different act; this "
                                     + args.command + " needs its own: `" + _requested(args, str(uuid.uuid4())) + "`") from None
            elif args.command == "reopen-worker":
                result = admission_drain.reopen_worker(jobs, owner, operation_id=args.operation_id, worker_id=args.worker_id)
            else:
                identity = instance_identity(root)
                deployment = DeploymentBinding(root, identity=identity)
                ownership = InstanceOwnership.of(control, deployment.configuration(), identity=identity)
                result = admission_drain.retire_worker(jobs, control, owner, operation_id=args.operation_id, worker_id=args.worker_id, ownership=ownership)
        print(json.dumps(result, sort_keys=True), file=stream)
        return 0
    except (Refusal, ContractRefusal, OSError, ValueError, instance.InstanceRefusal) as exc:
        command_errors.diagnostic("refused: " + str(exc), file=stream)
        return 2


def _lock_preflight(args):
    """02Y: refusals before any store opens, each naming the pasteable command
    with the operator's own values (shell-quoted) and a fresh request id."""
    import shlex
    import uuid
    from baton_v12.job_manager import worker_lock
    from tools.account_command import NAME
    verb = args.command
    if not args.operation_id and (args.worker_id is None) == (args.account is None):
        raise ValueError("a " + verb + " is replayed by its request id: supply --request-id, and name exactly one "
                         "worker W or one --account ACCOUNT; the forms are in `"
                         + shlex.join([worker_lock.executable(), "pool", verb, "--help"]) + "`")
    if (args.worker_id is None) == (args.account is None):
        raise ValueError("name exactly one worker W or one --account ACCOUNT; the forms are in `"
                         + shlex.join([worker_lock.executable(), "pool", verb, "--help"]) + "`")
    if args.account is not None and not NAME.fullmatch(args.account):
        raise ValueError(repr(args.account) + " is not an account name (claude-NAME or codex-NAME); this instance's are "
                         "listed by `" + shlex.join([worker_lock.executable(), "account", "list", "--instance",
                                                     os.path.abspath(args.instance)]) + "`")
    target = [args.worker_id] if args.worker_id is not None else ["--account", args.account]
    if verb == "unlock" and args.reason is not None:
        raise ValueError("an unlock takes no --reason: `" + shlex.join(
            [worker_lock.executable(), "pool", "unlock", *target, "--instance", os.path.abspath(args.instance),
             "--request-id", args.operation_id or str(uuid.uuid4())]) + "`")
    if verb == "lock" and not (args.reason or "").strip():
        raise ValueError("a lock records why; give the reason as free text, e.g. `" + shlex.join(
            [worker_lock.executable(), "pool", "lock", *target, "--instance", os.path.abspath(args.instance),
             "--reason", "subscription exhausted", "--request-id", args.operation_id or str(uuid.uuid4())]) + "`")
    if not args.operation_id:
        raise ValueError("a " + verb + " is replayed by its request id; supply --request-id: rerun as `"
                         + _requested(args, str(uuid.uuid4())) + "`")


def _requested(args, request_id):
    """The operator's own lock/unlock, shell-quoted, under `request_id`."""
    import shlex
    from baton_v12.job_manager import worker_lock
    target = [args.worker_id] if args.worker_id is not None else ["--account", args.account]
    return shlex.join([worker_lock.executable(), "pool", args.command, *target, "--instance", os.path.abspath(args.instance),
                       *(["--reason", args.reason] if args.command == "lock" else []), "--request-id", request_id])


def answer_stop_requests(jobs, control):
    from tools.fresh_attempt_ports import InstanceOwnership, instance_identity, DeploymentBinding
    for held in admission_drain.pending_stops(jobs):
        path = instance.layout(held["instance_id"])["instance"]
        selector = instance.read(path)
        instance.verify(selector)
        owner = project_catalog._authenticate(selector, path)
        identity = instance_identity(held["instance_id"])
        if (str(jobs.database) != identity["job_store"] or str(control.database) != identity["control_store"]):
            raise ContractRefusal("refused", "precondition", "stop request belongs to another instance")
        deployment = DeploymentBinding(identity["root"], identity=identity)
        ownership = InstanceOwnership.of(control, deployment.configuration(), identity=identity)
        with ownership.held():
            admission_drain.prepare_stop(jobs, owner, operation_id=held["operation_id"],
                instance_id=identity["root"], reason=held["reason"])


def answer_lossless_requests(jobs, control, *, resume=False):
    """Called by the serving owner between sweeps; success ends its loop."""
    from tools.fresh_attempt_ports import InstanceOwnership, instance_identity, DeploymentBinding
    for request in (admission_drain.pending_execution_resumes(jobs) if resume else admission_drain.pending_lossless_stops(jobs)):
        path = instance.layout(request["instance_id"])["instance"]
        selector = instance.read(path)
        instance.verify(selector)
        owner = project_catalog._authenticate(selector, path)
        identity = instance_identity(request["instance_id"])
        if str(jobs.database) != identity["job_store"] or str(control.database) != identity["control_store"]:
            raise ContractRefusal("refused", "precondition", "lossless stop request belongs to another instance")
        deployment = DeploymentBinding(identity["root"], identity=identity)
        ownership = InstanceOwnership.of(control, deployment.configuration(), identity=identity)
        try:
            if resume:
                with ownership.held():
                    admission_drain.reconcile_effects(jobs, control)
                    admission_drain.resume_execution(jobs, owner, operation_id=request["operation_id"],
                        instance_id=identity["root"], epoch=request["epoch"])
            else:
                admission_drain.lossless_stop(jobs, control, owner, operation_id=request["operation_id"],
                    instance_id=identity["root"], epoch=request["epoch"], ownership=ownership)
        except ContractRefusal as refusal:
            admission_drain.answer_lossless_refusal(jobs, request, refusal,
                kind="instance.execution-resume-answer" if resume else admission_drain.LOSSLESS_ANSWER)
        else:
            if not resume:
                return True
    return False
