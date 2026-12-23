"""Write and approve a Run's owner approval document (DESIGN SCH-2n, generalised by 084E1), without dispatch.

`approval` prints the approval document: the approved stage, its exact checkpoint (and verdict, after a review), the
next assignment and the ruling snapshot. `approve` approves exactly that document (`--document FILE`)."""
from tools import command_errors
import json
import sys
from pathlib import Path

from baton_v12.authority import Authority
from baton_v12.job_manager import JobStore, design_approval
from baton_v12.worker_manager import ControlStore
from tools import instance
from tools.manual_job import _owner_actor

def main(argv, *, clock=None, stream=None):
    from tools.job_manager import _utc_clock
    parser = command_errors.ArgumentParser(description=__doc__)
    verbs = parser.add_subparsers(dest='action', required=True)
    for action, said in (('approval', 'Write the Run\'s owner approval document to standard output.'),
                         ('approve', 'Approve exactly the approval document `run approval R` wrote.')):
        verb = verbs.add_parser(action, description=said, help=said)
        verb.add_argument('--instance', required=True)
        verb.add_argument('--job', required=True)
        if action == 'approve':
            verb.add_argument('--document', required=True, help='the approval document `run approval R` wrote, unchanged')
    args = parser.parse_args(argv)
    selector = instance.read(args.instance)
    instance.verify(selector)
    actor = _owner_actor(selector, args.instance)
    places = instance.layout(selector['destination'])
    # The configured workers' own composed selections, as the deployment states them (the binding's `model@level`),
    # through the deployment's one configured-worker lookup (`worker_image_upgrade.worker_in`).
    import functools
    from tools import stopped_settlement, worker_image_upgrade
    worker_of = functools.partial(worker_image_upgrade.worker_in, stopped_settlement._document(selector['deployment']))
    document = json.loads(Path(args.document).read_bytes()) if args.action == 'approve' else None
    with JobStore.open(selector['job_store'], authority_uuid=selector['authority_uuid'], incarnation='design-client', clock=clock or _utc_clock()) as jobs:
        with ControlStore.open_readonly(places['control_store'], incarnation='design-reader', clock=clock or _utc_clock()) as control:
            with Authority.open_readonly(places['authority_store'], expected_authority_uuid=selector['authority_uuid']) as authority:
                if args.action == 'approval':
                    result = design_approval.proposal(jobs, control, args.job, worker_of=worker_of)
                else:
                    if type(document) is not dict or document.get('job_id') != args.job:
                        design_approval.refuse('the approval document names another Run; write this Run\'s with run approval R')
                    result = design_approval.approve(jobs, control, authority, document, actor=actor, worker_of=worker_of)
    print(json.dumps(result, sort_keys=True), file=stream or sys.stdout)
    return 0
