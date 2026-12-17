"""Authenticated owner ending of one retained direct-integration attempt."""
import json
import shlex
import sys

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import JobStore, episodes, scheduler, submission
from tools import command_errors, instance, owner_settlement


def main(argv, *, clock=None, stream=None):
    from tools.job_manager import _utc_clock
    parser = command_errors.ArgumentParser(description=__doc__)
    parser.add_argument('--instance', help='installed instance.json; defaults to this installed command’s instance')
    parser.add_argument('--attempt', required=True, help='exact direct integration attempt to end')
    command_errors.request_id(parser, dest='operation')
    args = parser.parse_args(argv)
    selector = instance.selector_path(args.instance) if args.instance else instance.own_selector()
    selected = instance.read(selector)
    clock = clock or _utc_clock()
    with JobStore.open_readonly(selected['job_store'], authority_uuid=selected['authority_uuid'], incarnation='integration-ending-reader', clock=clock) as jobs:
        allocation = scheduler.allocation_of(jobs, args.attempt)
        stage = None if allocation is None else next((row for row in submission.stage_rows(jobs) if row['stage_id'] == allocation['stage_id']), None)
        episode = None if stage is None else episodes.episode_of(jobs, stage['stage_id'], allocation['episode'])
        if stage is None or stage['kind'] != 'integration' or episode is None or episode['attempt_id'] != args.attempt:
            raise ContractRefusal('refused', 'precondition', 'the attempt is not an allocated integration episode in this instance; run ' + command_errors.installed_line(['status', '--instance', shlex.quote(selector)]))
    answer = owner_settlement.settle(selector, job_id=stage['job_id'], phase=stage['stage_id'], attempt_id=args.attempt,
        operation_id=args.operation or 'end-integration:' + args.attempt, clock=clock, ending='direct-integration')
    print(json.dumps(answer, sort_keys=True), file=stream or sys.stdout)
    return 0
