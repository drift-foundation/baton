"""Owner archive/restore by UUID; no execution action or history removal."""
from tools import command_errors
import argparse
import json
import sys

from baton_v12.job_manager import JobStore, job_archive
from baton_v12.job_manager.reading import _ReadOnly
from baton_v12.worker_manager import ControlStore
from tools import instance


def main(argv, *, clock=None, stream=None):
    from tools.job_manager import _utc_clock
    from tools.manual_job import _owner_actor
    parser = command_errors.ArgumentParser(prog="manager", description=__doc__)
    parser.add_argument("command", choices=("archive-job", "restore-job"))
    parser.add_argument("--instance", required=True)
    parser.add_argument("--job", required=True, help="exact Job UUID")
    parser.add_argument("--operation", required=True, help="unique request identity; retain for exact retries")
    args = parser.parse_args(argv)
    args.instance = instance.selector_path(args.instance)
    selector = instance.read(args.instance)
    instance.verify(selector)
    actor = _owner_actor(selector, args.instance)
    clock = clock or _utc_clock()
    with JobStore.open(selector["job_store"], authority_uuid=selector["authority_uuid"], incarnation="owner-archive", clock=clock) as store, \
            ControlStore.open_readonly(selector["control_store"], incarnation="owner-archive", clock=clock) as control:
        receipt = job_archive.change(store, args.job, archived=args.command == "archive-job",
                                     operation_id=args.operation, actor=actor, operations=_ReadOnly(control))
    print(json.dumps(receipt, sort_keys=True), file=stream or sys.stdout)
    return 0
