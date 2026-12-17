"""Authenticated standalone settlement of one exact ended attempt."""
from tools import command_errors
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import sys
import time

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import JobStore, owner_phase_start, owner_settlement as owner
from baton_v12.worker_manager import ControlStore, workspaces
from tools import instance, stack, stopped_settlement
from tools.fresh_attempt_ports import InstanceOwnership
from tools.manual_job import _owner_actor


def _perform(selector_path, operands, *, clock, expected_actor=None):
    selected = instance.read(selector_path)
    with stack.admission(Path(selected['state'])), ExitStack() as opened:
        instance.verify(selected)
        actor = _owner_actor(selected, selector_path)
        if expected_actor is not None and actor != expected_actor:
            owner.refuse('settlement requester differs from the authenticated installed owner')
        configuration = stopped_settlement._document(selected['deployment'])
        places = instance.layout(selected['destination'])
        if configuration['authority_uuid'] != selected['authority_uuid'] or Path(configuration['authority_store']).resolve() != Path(places['authority_store']).resolve():
            owner.refuse('settlement deployment and installed Authority differ')
        jobs = opened.enter_context(JobStore.open(selected['job_store'], authority_uuid=selected['authority_uuid'], incarnation='owner-settlement', clock=clock))
        control = opened.enter_context(ControlStore.open(selected['control_store'], incarnation='owner-settlement', clock=clock))
        # Reserve original operands even when the serving owner must do the work.
        request = owner.enqueue(jobs, selector_path, operands, actor)
        ownership = InstanceOwnership.of(control, configuration)
        opened.enter_context(ownership.held())
        opened.enter_context(ownership.invocation('owner-settlement'))
        binding = stopped_settlement._binding(selected, configuration)
        found, result = owner.replay(jobs, operands, actor, binding)
        if found:
            owner.answer_request(jobs, request, {'receipt': result})
            return result
        try:
            owner.select(jobs, operands)
            operations = stopped_settlement._composed(configuration, jobs, control)
            opened.callback(operations.close)
            result = owner.settle(jobs, control, operations, operands, actor, binding)
            owner.answer_request(jobs, request, {'receipt': result})
            return result
        except ContractRefusal as error:
            owner.answer_request(jobs, request, {'refusal': dict(category=error.category, code=error.code, message=str(error))})
            raise



def settle(selector_path, *, job_id, phase, attempt_id, operation_id, clock, accept_attribution=None, ending=None):
    from baton_v12.worker_manager import boundaries
    operands = dict(job_id=job_id, phase=phase, attempt_id=attempt_id, operation_id=operation_id,
                    **({'accept_attribution': accept_attribution} if accept_attribution else {}))
    if ending is not None:
        operands['ending'] = ending
    for key, value in operands.items():
        boundaries.identity(value, 'settlement ' + key)
    try:
        return _perform(selector_path, operands, clock=clock)
    except workspaces.ManagerActive:
        pass
    selected = instance.read(selector_path)
    actor = _owner_actor(selected, selector_path)
    with JobStore.open(selected['job_store'], authority_uuid=selected['authority_uuid'], incarnation='settlement-client', clock=clock) as jobs:
        request = owner.enqueue(jobs, selector_path, operands, actor)
        until = time.monotonic() + 30
        while True:
            answer = owner.request_answer(jobs, request)
            if answer is not None:
                if 'refusal' in answer:
                    refusal = answer['refusal']
                    raise ContractRefusal(refusal['category'], refusal['code'], refusal['message'])
                binding = stopped_settlement._binding(selected, stopped_settlement._document(selected['deployment']))
                found, receipt = owner.replay(jobs, operands, actor, binding)
                if not found or receipt != answer['receipt']:
                    owner.refuse('settlement answer has no matching committed receipt')
                return receipt
            if time.monotonic() >= until:
                return dict(state='pending', request_id=request['request_id'], job_id=job_id,
                            message='Retry identical operands for the serving manager settlement receipt.')
            time.sleep(0.2)


def answer_requests(jobs, control, *, clock):
    for request in owner.queued(jobs):
        try:
            selected = instance.read(request['instance'])
            if (Path(selected['job_store']).resolve() != Path(jobs.database).resolve()
                    or Path(selected['control_store']).resolve() != Path(control.database).resolve()):
                owner.refuse('settlement request names another serving instance')
            result = _perform(request['instance'], request['operands'], clock=clock, expected_actor=request['actor'])
        except ContractRefusal as error:
            answer = {'refusal': dict(category=error.category, code=error.code, message=str(error))}
        except Exception as error:
            answer = {'refusal': dict(category='ambiguous', code='operation',
                message=f'Settlement interrupted on {type(error).__name__}: {error}; retry the exact operation.')}
        else:
            answer = {'receipt': result}
        owner_phase_start.acknowledge(jobs, request, answer, owner.answer_request, what='settlement')


def main(argv, *, clock=None, stream=None):
    from tools.job_manager import _utc_clock
    parser = command_errors.ArgumentParser(description=__doc__)
    for name in ('instance', 'job', 'phase', 'attempt'):
        parser.add_argument('--' + name, required=True)
    command_errors.request_id(parser, dest='operation', required=True)
    # Work 02P: explicit owner acceptance of a held result whose model use is
    # unconfirmed (attribution incomplete/missing). Never for a provider failure.
    parser.add_argument('--accept-unconfirmed-attribution', action='store_true')
    args = parser.parse_args(argv)
    args.instance = instance.selector_path(args.instance)
    result = settle(args.instance, job_id=args.job, phase=args.phase, attempt_id=args.attempt,
                    operation_id=args.operation, clock=clock or _utc_clock(),
                    accept_attribution='unconfirmed' if args.accept_unconfirmed_attribution else None)
    print(json.dumps(result, sort_keys=True), file=stream or sys.stdout)
    return 0
