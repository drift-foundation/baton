"""Owner archive/restore of a Job (code: Work); no execution action or history removal.

03H: archiving applies to Jobs, never Runs. `archive-work` hides a Job and
all of its Runs from the default view once the Job has a terminal outcome and
every one of its Runs has ended; `restore-work` brings them back. The retired
Run-level `archive-job` / `restore-job` verbs refuse and name these.
"""
from tools import command_errors
import json
import sys

from baton_v12.authority import Authority, Refusal
from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import JobStore, job_archive
from baton_v12.job_manager.reading import _ReadOnly
from baton_v12.worker_manager import ControlStore
from tools import instance

COMMANDS = ("archive-work", "restore-work")
RETIRED = {"archive-job": "archive-work", "restore-job": "restore-work"}


def retired(verb):
    raise ContractRefusal("refused", "precondition", "`manager " + verb + "` is retired: Runs are never archived, only Jobs, and a Job's Runs go with it; run `manager "
                          + RETIRED[verb] + " --instance INSTANCE --job JOB --request-id NEW_UUID` with the Job's display id (e.g. 037) or full Work id")


def main(argv, *, clock=None, stream=None):
    from tools.job_manager import _utc_clock
    from tools.manual_job import _owner_actor
    if argv and argv[0] in RETIRED:
        if any(word in ("-h", "--help") for word in argv):
            print("manager " + argv[0] + " is retired; use manager " + RETIRED[argv[0]] + " --help for Job visibility options.", file=stream or sys.stdout)
            return 0
        retired(argv[0])
    parser = command_errors.ArgumentParser(prog="manager", description=__doc__)
    parser.add_argument("command", choices=COMMANDS)
    parser.add_argument("--instance", required=True)
    parser.add_argument("--job", required=True, help="the Job: its display id (e.g. 037) or full Work id")
    command_errors.request_id(parser, dest="operation", required=True)
    args = parser.parse_args(argv)
    args.instance = instance.selector_path(args.instance)
    selector = instance.read(args.instance)
    instance.verify(selector)
    places = instance.layout(selector["destination"])
    actor = _owner_actor(selector, args.instance)
    clock = clock or _utc_clock()
    try:
        with Authority.open_readonly(places["authority_store"], expected_authority_uuid=selector["authority_uuid"]) as authority:
            work_id = authority.resolve_work(args.job)
            display = authority.work_display_id(work_id)
            work = authority.project_work(work_id)
            selection = authority.job_runs(work_id)
    except Refusal as refusal:
        raise ContractRefusal("refused", "precondition", str(refusal) + "; list Jobs with `baton-v12-stack status --instance INSTANCE --archive all`") from refusal
    # 057: the owner's archive of a Job with a terminal outcome ends its open
    # MANUAL host Runs; the Authority read authenticates that owner for them.
    with JobStore.open(selector["job_store"], authority_uuid=selector["authority_uuid"], incarnation="owner-archive", clock=clock) as store, \
            ControlStore.open_readonly(selector["control_store"], incarnation="owner-archive", clock=clock) as control, \
            Authority.open_readonly(places["authority_store"], expected_authority_uuid=selector["authority_uuid"]) as authority:
        selected = [selection["selected_job_id"]] if selection.get("selected_job_id") else []
        receipt = job_archive.change(store, work, display=display, archived=args.command == "archive-work", operation_id=args.operation,
                                     actor=actor, operations=_ReadOnly(control), selection=selection, run_ids=selected, authority=authority)
    print(json.dumps(receipt, sort_keys=True), file=stream or sys.stdout)
    return 0
