"""Authenticated owner ending of one retained direct-integration attempt."""
import json
import re
import sys

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import JobStore, cancellation, episodes, scheduler, submission
from tools import command_errors, instance, owner_settlement


_GENERATION = re.compile(r":at-[0-9]+(?:-cancelled)?$")


def keyed(request, observation_seq, cancelled):
    """Round 2 (C-c): the operation one `attempt resolve-start` request selects: the request AND the attempt's generation."""
    return request + ':at-' + str(observation_seq) + ('-cancelled' if cancelled else '')


def request_of(operation):
    """Round 3: the request id a `resolve-start` operation was MADE under: `keyed` without the generation it appended."""
    return _GENERATION.sub("", operation, count=1)


def _settled(argv, *, verb, ending, help_attempt, clock, stream, description=None):
    from tools.job_manager import _utc_clock
    parser = command_errors.ArgumentParser(description=description or __doc__)
    parser.add_argument('--instance', help='installed instance.json; defaults to this installed command’s instance')
    parser.add_argument('--attempt', required=True, help=help_attempt)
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
            from baton_v12.worker_manager.integration_retirement import _exit, _refusal
            raise _refusal('refused', 'precondition', 'the attempt is not an allocated integration episode in this instance',
                           [_exit('status', command_errors.installed_argv(['status', '--instance', str(selector)]), "list this instance's Runs")])
        cancelled = cancellation.fence_of(jobs, stage['job_id']) is not None
    operation = args.operation or verb + ':' + args.attempt
    if ending == 'resolve-start':
        # Round 2 (C-c): THE REPLAY IS KEYED ON THE REQUEST AND THE ATTEMPT'S CURRENT
        # GENERATION: the count of observations its runtime row has accepted, and
        # whether its Job is cancelled. A repeated request id replays its recorded
        # answer only while neither has moved since; once one has, the same
        # request asks Docker again and answers what is true now, never an
        # earlier success.
        from baton_v12.worker_manager import ControlStore, attempts
        with ControlStore.open_readonly(selected['control_store'], incarnation='integration-ending-reader', clock=clock) as control:
            row = attempts._attempt_row(control, args.attempt)
        operation = keyed(operation, 0 if row is None else row['observation_seq'], cancelled)
    try:
        answer = owner_settlement.settle(selector, job_id=stage['job_id'], phase=stage['stage_id'], attempt_id=args.attempt,
            operation_id=operation, clock=clock, ending=ending)
    except ContractRefusal as refusal:
        # 05L, round 3: THE COMMANDS A REFUSAL CARRIES ARE DATA. They are completed
        # here, as data, for the selected instance (and a repeat of THIS request
        # carries the request id it was made under); the prose is left as written.
        from baton_v12.worker_manager.integration_retirement import _refusal
        # Round 5 (K): the completed refusal keeps the cause of the one it replaces (a failed stop), or none.
        raise _refusal(refusal.category, refusal.code, str(refusal),
                       command_errors.completed_exits(refusal, selector, verb=verb, request=args.operation)) from refusal.__cause__
    print(json.dumps(answer, sort_keys=True), file=stream or sys.stdout)
    return 0


def main(argv, *, clock=None, stream=None):
    return _settled(argv, verb='end-integration', ending='direct-integration',
                    help_attempt='exact integration attempt to end: a direct integration, or a managed apply stopped over its temp space', clock=clock, stream=stream,
                    # 05R: the same verb ends both, and its help says so; `resolve-start` keeps the module's own sentence.
                    description='Authenticated owner ending of one retained direct-integration attempt, or of one managed apply the manager stopped over its temp space.')


def resolve_main(argv, *, clock=None, stream=None):
    """05L-D: settle a direct integration start now, from Docker's answer for its container name; the answer says what this call did."""
    return _settled(argv, verb='resolve-start', ending='resolve-start',
                    help_attempt='exact direct integration attempt whose start to settle', clock=clock, stream=stream)
