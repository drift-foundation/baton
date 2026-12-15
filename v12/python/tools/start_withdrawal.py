"""Authenticated owner withdrawal of one exact unadmitted Start."""
from tools import command_errors
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import sys

from baton_v12.authority import Authority
from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import JobStore, start_withdrawal as owner
from baton_v12.worker_manager import ControlStore, workspaces
from tools import instance, stack, stopped_settlement
from tools.fresh_attempt_ports import InstanceOwnership
from tools.manual_job import _owner_actor


def _withdraw(selector_path, *, job_id, start_operation, operation_id, reason, clock):
    selected = instance.read(selector_path)
    with stack.admission(Path(selected['state'])), ExitStack() as opened:
        instance.verify(selected)
        actor = _owner_actor(selected, selector_path)
        configuration = stopped_settlement._document(selected['deployment'])
        places = instance.layout(selected['destination'])
        if configuration['authority_uuid'] != selected['authority_uuid'] or Path(configuration['authority_store']).resolve() != Path(places['authority_store']).resolve():
            owner.start.refuse('withdrawal deployment and installed Authority differ')
        options = dict(incarnation='owner-withdraw-start', clock=clock)
        jobs = opened.enter_context(JobStore.open(selected['job_store'], authority_uuid=selected['authority_uuid'], **options))
        control = opened.enter_context(ControlStore.open(selected['control_store'], **options))
        authority = opened.enter_context(Authority.open_readonly(places['authority_store'], expected_authority_uuid=selected['authority_uuid']))
        # Same shared instance/admission ownership as Start, including serving
        # manager borrowing. No custody observation happens without this guard.
        opened.enter_context(InstanceOwnership.of(control, configuration).held())
        intent = owner.reserve(jobs, authority, job_id=job_id, start_operation=start_operation,
                               operation_id=operation_id, reason=reason, actor=actor)
        result = owner.reconcile(jobs, control, authority, intent)
        if result['state'] == 'withdrawn':
            retire_requests(jobs, result)
        return result


def retire_requests(jobs, result):
    from baton_v12.job_manager import owner_phase_start as start
    for request in start.queued(jobs):
        operands = request['operands']
        if owner.target_operation(operands['job_id'], operands['operation_id']) == result['start_operation']:
            start.answer_request(jobs, request, {'refusal': dict(category='refused', code='precondition',
                message='Start permanently fenced: withdrawn; recovery ' + result['operation_id'])})


def withdraw(selector_path, *, job_id, start_operation, operation_id, reason, clock):
    operands = dict(job_id=job_id, start_operation=start_operation, operation_id=operation_id, reason=reason)
    try:
        return _withdraw(selector_path, **operands, clock=clock)
    except workspaces.ManagerActive:
        pass
    selected = instance.read(selector_path)
    with JobStore.open(selected['job_store'], authority_uuid=selected['authority_uuid'], incarnation='withdraw-start-client', clock=clock) as jobs:
        request = owner.enqueue(jobs, selector_path, operands)
        import time
        until = time.monotonic() + 30
        while True:
            answer = owner.request_answer(jobs, request)
            if answer is not None:
                if 'refusal' in answer:
                    refusal = answer['refusal']
                    raise ContractRefusal(refusal['category'], refusal['code'], refusal['message'])
                return answer['receipt']
            if time.monotonic() >= until:
                return dict(state='pending', request_id=request['request_id'], job_id=job_id,
                            message='The serving manager owns this request; no withdrawal completion is asserted.')
            time.sleep(0.2)


def answer_requests(jobs, control, *, clock):
    for request in owner.queued(jobs):
        try:
            selected = instance.read(request['instance'])
            if Path(selected['job_store']).resolve() != Path(jobs.database).resolve() or Path(selected['control_store']).resolve() != Path(control.database).resolve():
                owner.start.refuse('withdrawal request names another serving instance')
            result = _withdraw(request['instance'], **request['operands'], clock=clock)
        except ContractRefusal as error:
            answer = {'refusal': dict(category=error.category, code=error.code, message=str(error))}
        except Exception as error:
            import traceback
            traceback.print_exc(file=sys.stderr)
            answer = {'refusal': dict(category='ambiguous', code='operation', message=f'Withdrawal stopped on {type(error).__name__}: {error}; its fence remains durable.')}
        else:
            answer = {'receipt': result} if result['state'] == 'withdrawn' else {'refusal': dict(category='refused', code='precondition', message=result['unresolved']['reason'])}
        owner.start.acknowledge(jobs, request, answer, owner.answer_request, what='withdrawal')


def main(argv, *, clock=None, stream=None):
    from tools.job_manager import _utc_clock
    parser = command_errors.ArgumentParser(description=__doc__)
    for name in ('instance', 'job', 'start-operation', 'reason'):
        parser.add_argument('--' + name, required=True)
    command_errors.request_id(parser, dest='operation', required=True)
    args = parser.parse_args(argv)
    args.instance = instance.selector_path(args.instance)
    result = withdraw(args.instance, job_id=args.job, start_operation=args.start_operation,
                      operation_id=args.operation, reason=args.reason, clock=clock or _utc_clock())
    print(json.dumps(result, sort_keys=True), file=stream or sys.stdout)
    return 0
