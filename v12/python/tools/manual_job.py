"""Instance-addressed operator decisions for owner-paced Jobs."""
from tools import command_errors
import argparse
import contextlib
import json
import os
from pathlib import Path
import stat
import sys

from baton_v12 import command_line
from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import JobStore, manual
from tools import instance

COMMANDS = ("create", "add-phase", "start-phase", "finish-phase", "close-job")


def _phase_document(selector, store, job_id, phase, request):
    from baton_v12.contracts.manifest import job_input_identity
    from baton_v12.job_manager import research
    from baton_v12.worker_manager import boundaries
    from tools.creation_ports import DeploymentDerivation

    pins = ("source_commit", "profile_name", "profile_digest", "policy_digest", "input_digest")
    document = boundaries.document(request, "a research assignment",
                                   required=("kind", "statement", "scope", "depends_on"), optional=(*pins, "work_id"))
    execution = manual.execution_job_id(job_id, phase)
    if "work_id" not in document:
        document = dict(document, work_id=manual.generated_work_id(selector["authority_uuid"], execution),
                        work_origin="generated")
    earlier = manual.phase_for_execution(store, execution)
    if earlier:
        # Replay uses precisely the immutable pins accepted for this phase.
        return {key: value for key, value in earlier["document"].items() if key in pins} | document

    held = DeploymentDerivation(selector["destination"]).held()
    if held["authority_uuid"] != selector["authority_uuid"]:
        raise research.refusal("research deployment and installed instance disagree on the Authority")
    base = document.get("source_commit", held.get("line_declared_base"))
    if not base:
        raise research.refusal("this deployment has no declared base; select source_commit")
    if held.get("line_declared_base") and held["line_declared_base"] != base:
        raise research.refusal("source_commit differs from the deployment's declared base")
    document = dict(document, source_commit=base)
    candidates = []
    for worker in held["workers"]:
        if worker["role"] != "research":
            continue
        given = worker["deployment"]
        selection = {key: given[key] for key in ("profile_name", "profile_digest", "policy_digest")}
        if any(document.get(key, value) != value for key, value in selection.items()):
            continue
        material = research.delivery(given, document)
        selection["input_digest"] = job_input_identity(material["input_manifest"])
        if document.get("input_digest", selection["input_digest"]) != selection["input_digest"]:
            continue
        if selection not in candidates:
            candidates.append(selection)
    if not candidates:
        raise research.refusal("no configured research worker matches this phase's input, profile and policy")
    if len(candidates) > 1:
        raise research.refusal("multiple research inputs, profiles or policies match; select the required pins")
    return dict(document, **candidates[0])


def _missing_owner_path(selector, places, name):
    """The refusal for an absent owned name, with the command that supplies it."""
    if name == "job_store":
        # Job 003: installs before installation initialized the Job store.
        return ("owner commands require this instance's Job store, and " + places["job_store"] + " does not exist "
                "(this instance was installed before installation initialized it). Initialize it with the one-operand "
                "repeat: `" + command_line.own(["instance", "bootstrap", "--inputs", places["install_inputs"]], places["command"])
                + "`; then retry")
    from tools import instance_name
    return ("owner commands require an owner-controlled installation path: " + name + " at " + places[name]
            + " does not exist; this destination is not a complete installation. Install a new one with `"
            + instance_name.form(instance_name.INSTALLER_COMMAND)[1] + "`")


@contextlib.contextmanager
def owner_close_repair(authority, actor, selector_path):
    """08X: an owner closure (`owner_closure.close`/`complete`) refused because the installed owner lacks `close`
    is answered by `bootstrap.owner_refusal`, which carries the owner repair as argv; anything else passes."""
    try:
        yield
    except ContractRefusal as refusal:
        from baton_v12.job_manager import owner_closure
        if refusal.message != owner_closure.NO_CLOSE:
            raise
        from tools import bootstrap
        raise bootstrap.owner_refusal(authority, actor["participant"], "close", None, selector_path,
                                      "the installed owner " + actor["participant"] + " needs close authority in this "
                                      "Work scope", tail="nothing was closed") from None


def _owner_actor(selector, selector_path):
    """Authenticate the installing OS account and resolve its configured Authority endpoint."""
    from baton_v12.authority import Authority, Refusal

    uid = os.getuid()
    places = instance.layout(selector["destination"])
    # Job 078: the dispatcher hands the selector's real path (a project link resolved), so compare real paths.
    if uid != os.geteuid() or os.path.realpath(selector_path) != os.path.realpath(places["instance"]):
        raise ContractRefusal("refused", "precondition", "owner commands require the installed owner's account and canonical selector; "
                              "run as that account (not setuid) with --instance " + places["instance"])
    try:
        private_root = False
        for name in ("destination", "instance", "install_inputs", "stores", "authority_store", "job_store"):
            place = places[name]
            try:
                info = Path(place).lstat()
            except FileNotFoundError:
                raise ContractRefusal("refused", "precondition", _missing_owner_path(selector, places, name)) from None
            directory = name in ("destination", "stores")
            right_type = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
            # Every refusal names the path and its fix (Jobs 003/04F).
            if info.st_uid != uid:
                raise ContractRefusal("refused", "precondition", "owner commands require an owner-controlled installation path: "
                                      + name + " at " + place + " is owned by uid " + str(info.st_uid) + ", not this account (uid "
                                      + str(uid) + "); run this command as the account that installed the instance")
            if not right_type:
                raise ContractRefusal("refused", "precondition", "owner commands require an owner-controlled installation path: "
                                      + name + " at " + place + " is not a " + ("directory" if directory else "regular file")
                                      + "; restore the installed " + name + " there, or install a new destination")
            if not private_root and info.st_mode & 0o022:
                raise ContractRefusal("refused", "precondition", "owner commands require an owner-controlled installation path: "
                                      + name + " at " + place + " is writable by group or others (mode "
                                      + format(stat.S_IMODE(info.st_mode), "04o") + "); fix it with `chmod go-w " + place
                                      + "` and retry")
            if name == "destination":
                private_root = not info.st_mode & 0o011
        inputs = json.loads(Path(places["install_inputs"]).read_bytes())
        participant = inputs.get("owner_participant") if isinstance(inputs, dict) else None
        if not isinstance(participant, str) or not participant:
            # 04S: and names its fix (the instance's own install document, reapplied by the repeat).
            raise ContractRefusal("refused", "precondition", "the installed deployment has no configured owner_participant; "
                                  "add \"owner_participant\": \"<domain>.<owner>\" to a copy of " + places["install_inputs"]
                                  + " and apply it to the stopped instance with `" + command_errors.command_text(
                                      ["instance", "bootstrap", "--inputs", "<that copy>"]) + "`")
        with Authority.open_readonly(places["authority_store"], expected_authority_uuid=selector["authority_uuid"]) as authority:
            return {"participant": participant, "principal": authority.principal_of(participant),
                    "uid": uid, "authority_uuid": authority.authority_uuid}
    except (OSError, ValueError, Refusal) as exc:
        raise ContractRefusal("refused", "precondition", "could not verify the installed owner binding: " + str(exc)) from exc


def _template(named, argv):
    """080 (owner ruling 2026-12-19, review r3 G1): a MANUAL Run names its template like every Run, no default:
    `research.TEMPLATE`, the one its research phases are served under. Refused before anything is retained,
    carrying the same command naming it (the operator's own, `job_manager.SCHEDULING_COMMAND`; the last --template
    is the one parsed)."""
    from baton_v12.job_manager import research
    from baton_v12.worker_manager.integration_retirement import _exit
    from tools import job_manager, pool
    if named == research.TEMPLATE:
        return
    said, again = job_manager.SCHEDULING_COMMAND.get() or ("job create --schedule", lambda added: pool.template(
        ["job", "create", "--schedule", *argv[1:], *added]))
    refusal = command_errors.CommandRefusal(
        "`" + said + "` names its job template with --template; a MANUAL Run's is " + research.TEMPLATE + (
            "" if named is None else ", not " + repr(named)) + ". Nothing was created or scheduled")
    refusal.exits = [_exit("Template", again(["--template", research.TEMPLATE])[0], "the same command naming it")]
    raise refusal


def main(argv, *, clock=None, stream=None):
    from tools.job_manager import _read, _utc_clock

    parser = command_errors.ArgumentParser(prog="manager", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in COMMANDS:
        sub = commands.add_parser(command)
        sub.add_argument("--instance", required=True, help="installed instance.json selector")
        if command == "create":
            sub.add_argument("--mode", choices=["manual"], required=True)
            command_errors.request_id(sub, required=True)
            sub.add_argument("--request-file", required=True, help="retain exact operands before dispatch")
            sub.add_argument("--project", required=True)
            sub.add_argument("--source-commit", required=True)
            sub.add_argument("--route", required=True)
            from baton_v12.job_manager import research
            sub.add_argument("--template", default=None, help="required (080): the job template, " + research.TEMPLATE
                             + " -- the one a MANUAL Run's research phases are served under; there is no default")
        else:
            sub.add_argument("--job", required=True)
        if command in ("add-phase", "start-phase", "finish-phase"):
            sub.add_argument("--phase", required=True)
        if command == "close-job":
            sub.add_argument("--comment", help="exact nonblank owner comment for ordinary Job closure")
            command_errors.request_id(sub, dest="operation")
        if command == "finish-phase":
            sub.add_argument("--outcome", required=True, choices=["success", "failure"])
        if command in ("create", "add-phase"):
            sub.add_argument("--document", required=True, help="JSON object, or - for stdin")
    args = parser.parse_args(argv)
    selector = instance.read(args.instance)
    instance.verify(selector)
    actor = _owner_actor(selector, args.instance) if args.command == "finish-phase" else None
    document = None
    if args.command in ("create", "add-phase"):
        try:
            document = json.loads(_read(args.document))
        except (OSError, ValueError) as exc:
            raise ContractRefusal("refused", "precondition", "unreadable MANUAL document: " + type(exc).__name__) from exc
        if type(document) is not dict:
            parser.error("--document must contain a JSON object")
    if args.command == "add-phase" and document.get("kind") == "host":
        raise ContractRefusal("refused", "precondition", "a host phase is declared with run add-host-phase " + args.job + " --instance "
                              + args.instance + " --phase " + args.phase + " --statement <text>"
                              " (or started directly with run start-host-phase " + args.job + " ... --statement <text>)")
    if args.command == "create" and not document.get("job_id"):
        parser.error("the MANUAL Job document requires job_id")
    if args.command == "create":
        _template(args.template, argv)
    with JobStore.open(selector["job_store"], authority_uuid=selector["authority_uuid"],
                       incarnation="manual-operator", clock=clock or _utc_clock()) as store:
        if args.command == "create":
            from types import SimpleNamespace
            from baton_v12.worker_manager import ControlStore, workspaces
            from baton_v12.job_manager import request_acceptance
            from tools.job_manager import _document_request
            from tools.request_file import retain
            retain(args.request_file, dict(request_id=args.request_id, project_uuid=args.project, template=args.template,
                   source_commit=args.source_commit, instance=selector["destination"], route=args.route, document=document))
            places = instance.layout(selector["destination"])
            taken = SimpleNamespace(store=selector["job_store"], control=selector["control_store"],
                                    authority=places["authority_store"], authority_uuid=selector["authority_uuid"])
            with ControlStore.open_readonly(selector["control_store"], incarnation="manual-acceptance", clock=clock or _utc_clock()) as control:
                try:
                    answer = _document_request(taken, store, control, document, request_id=args.request_id,
                        project_uuid=args.project, source_commit=args.source_commit, root=selector["destination"],
                        route=args.route, manual_container=True)
                except workspaces.ManagerActive:
                    answer = request_acceptance.status(store, args.request_id)
        elif args.command == "add-phase":
            document = _phase_document(selector, store, args.job, args.phase, document)
            answer = manual.add_phase(store, args.job, args.phase, document)
        elif args.command == "start-phase":
            answer = manual.start_phase(store, args.job, args.phase)
        elif args.command == "finish-phase":
            from baton_v12.job_manager import manual_decision
            answer = manual_decision.finish(store, args.job, args.phase, args.outcome, actor=actor)
        else:
            from baton_v12.job_manager import host_phases
            if host_phases.host_run_of(store, args.job) is not None:
                from baton_v12.authority import Authority
                actor = _owner_actor(selector, args.instance)
                with Authority.open_readonly(instance.layout(selector["destination"])["authority_store"], expected_authority_uuid=selector["authority_uuid"]) as authority:
                    answer = host_phases.close_run(store, authority, args.job, comment=args.comment, actor=actor)
            elif store._connection.execute("SELECT 1 FROM manual_jobs WHERE job_id=?", (args.job,)).fetchone():
                if args.comment is not None or args.operation is not None:
                    raise ContractRefusal("refused", "precondition", "MANUAL container closure does not take ordinary closure operands")
                answer = manual.close_job(store, args.job)
            else:
                from baton_v12.authority import Authority
                from baton_v12.worker_manager import ControlStore
                from baton_v12.job_manager import owner_closure
                actor = _owner_actor(selector, args.instance)
                with Authority.open_readonly(instance.layout(selector["destination"])["authority_store"], expected_authority_uuid=selector["authority_uuid"]) as authority, \
                        ControlStore.open_readonly(selector["control_store"], incarnation="owner-closure", clock=clock or _utc_clock()) as control:
                    with owner_close_repair(authority, actor, args.instance):
                        answer = owner_closure.close(store, authority, control, args.job, operation_id=args.operation, comment=args.comment, actor=actor)
    print(json.dumps(answer, sort_keys=True), file=stream or sys.stdout)
    return 0
