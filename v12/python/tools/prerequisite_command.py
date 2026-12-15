"""Installed owner prerequisite and successful-DONE commands.

Generate and retain a UUIDv4 request before dispatch. Retry the same operands and
request after interruption. Reads neither nominate nor schedule Work.
"""
from tools import command_errors
import argparse
import json
import sys
from baton_v12.authority import Authority
from baton_v12.job_manager import JobStore, successful_done, work_dependencies
from baton_v12.worker_manager import ControlStore
from tools import instance, project_catalog, manual_job


def main(argv, *, stream=None):
    from tools.job_manager import _utc_clock
    parser = command_errors.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    prerequisite = commands.add_parser('prerequisite', help='Add or remove a Work prerequisite').add_subparsers(dest='action', required=True)
    add = prerequisite.add_parser('add', help='Add a prerequisite edge')
    remove = prerequisite.add_parser('remove', help='Remove a prerequisite edge')
    read = commands.add_parser('prerequisites')
    inverse = commands.add_parser('dependents')
    done = commands.add_parser('mark-done')
    for command in (add, remove, read, inverse, done):
        command.add_argument('--instance', required=True)
    for command in (add, remove, done):
        command.add_argument('--operation-id', '--request', dest='request', required=True, help='retained UUIDv4 operation identity (--request is an alias)')
    for command in (add, read, inverse):
        command.add_argument('--work', required=True)
    add.add_argument('--requires', required=True)
    remove.add_argument('--edge', required=True)
    done.add_argument('--job', required=True)
    done.add_argument('--reason', required=True)
    args = parser.parse_args(argv)
    args.instance = instance.selector_path(args.instance)
    selector = instance.read(args.instance)
    instance.verify(selector)
    places = instance.layout(selector['destination'])
    reading = args.command in ('prerequisites', 'dependents')
    owner = None if reading else project_catalog._authenticate(selector, args.instance)
    authority_open = Authority.open_readonly if reading else Authority.open
    jobs_open = JobStore.open_readonly if reading else JobStore.open
    with authority_open(places['authority_store'], expected_authority_uuid=selector['authority_uuid']) as authority:
        # `--work` and `--requires` take the compact operator-facing Work ID or
        # the full canonical identity; receipts keep the canonical one.
        work = authority.resolve_work(args.work) if getattr(args, 'work', None) else None
        if args.command == 'prerequisite' and args.action == 'add':
            result = authority.add_prerequisite(owner, work_id=work, requires=authority.resolve_work(args.requires), operation_id=args.request)
        else:
            with jobs_open(selector['job_store'], authority_uuid=selector['authority_uuid'], incarnation='owner-prerequisites', clock=_utc_clock()) as store:
                if reading:
                    result = authority.dependents(work) if args.command == 'dependents' else work_dependencies.evaluate(store, authority, work)
                    if args.command == 'prerequisites':
                        result['work_id'] = work
                        result['display_id'] = authority.work_display_id(work)
                        for prerequisite in result['prerequisites']:
                            prerequisite['display_id'] = authority.work_display_id(prerequisite['work_id'])
                            prerequisite['state'] = authority.project_work(prerequisite['work_id']).get('phase') or 'terminal'
                elif args.command == 'mark-done':
                    actor = manual_job._owner_actor(selector, args.instance)
                    with ControlStore.open_readonly(selector['control_store'], incarnation='owner-done', clock=_utc_clock()) as control:
                        result = successful_done.mark(store, authority, control, args.job, operation_id=args.request, reason=args.reason, actor=actor)
                else:
                    result = work_dependencies.remove(store, authority, owner, edge_id=args.edge, operation_id=args.request)
                    # Use the scheduler's existing observer, including on replay
                    # after a cut between removal and refresh. Keep the receipt
                    # unchanged; current readiness belongs to the read verb.
                    work_dependencies.refresh(store, authority)
    print(json.dumps(result, sort_keys=True), file=stream or sys.stdout)
    return 0
