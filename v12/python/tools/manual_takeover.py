"""Authenticated takeover, serialized with the serving manager's dispatch."""
from tools import command_errors
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import sys

from baton_v12.authority import Authority
from baton_v12.job_manager import JobStore, manual_takeover as owner
from baton_v12.worker_manager import ControlStore
from tools import instance, stack, stopped_settlement
from tools.fresh_attempt_ports import InstanceOwnership
from tools.manual_job import _owner_actor


def _start(selector_path, *, job_id, operation_id, clock):
    selected = instance.read(selector_path)
    with stack.admission(Path(selected['state'])), ExitStack() as opened:
        instance.verify(selected)
        actor = _owner_actor(selected, selector_path)
        configuration = stopped_settlement._document(selected['deployment'])
        places = instance.layout(selected['destination'])
        if configuration['authority_uuid'] != selected['authority_uuid'] or Path(configuration['authority_store']).resolve() != Path(places['authority_store']).resolve():
            owner.refuse('takeover deployment and installed Authority differ')
        options = dict(incarnation='owner-takeover', clock=clock)
        jobs = opened.enter_context(JobStore.open(selected['job_store'], authority_uuid=selected['authority_uuid'], **options))
        control = opened.enter_context(ControlStore.open(selected['control_store'], **options))
        authority = opened.enter_context(Authority.open(places['authority_store'], expected_authority_uuid=selected['authority_uuid']))
        operands = dict(job_id=job_id, operation_id=operation_id)
        if jobs.operation_record(owner.request_identity(operands)) is not None:
            owner.enqueue(jobs, selector_path, operands)
        opened.enter_context(InstanceOwnership.of(control, configuration).held())
        return owner.take(jobs, authority, job_id, operation_id=operation_id, actor=actor)


def start(selector_path, *, job_id, operation_id, clock):
    """Perform under the instance guard, or ask its serving owner to perform."""
    from baton_v12.worker_manager import workspaces
    operands = dict(job_id=job_id, operation_id=operation_id)
    try:
        return _start(selector_path, **operands, clock=clock)
    except workspaces.ManagerActive:
        pass
    selected = instance.read(selector_path)
    with JobStore.open(selected['job_store'], authority_uuid=selected['authority_uuid'], incarnation='owner-takeover-client', clock=clock) as jobs:
        request = owner.enqueue(jobs, selector_path, operands)
        import time
        until = time.monotonic() + 30
        while True:
            answer = owner.request_answer(jobs, request)
            if answer is not None:
                if 'refusal' in answer:
                    from baton_v12.contracts import ContractRefusal
                    refusal = answer['refusal']
                    raise ContractRefusal(refusal['category'], refusal['code'], refusal['message'])
                return answer['receipt']
            if time.monotonic() >= until:
                return dict(state='pending', request_id=request['request_id'], job_id=job_id,
                            message='The serving manager will perform this request; retry identical operands for its receipt.')
            time.sleep(0.2)


def answer_requests(jobs, control, *, clock):
    """Called by the sole serving manager between sweeps, borrowing its guard."""
    from baton_v12.contracts import ContractRefusal
    for request in owner.queued(jobs):
        try:
            selected = instance.read(request['instance'])
            if (Path(selected['job_store']).resolve() != Path(jobs.database).resolve()
                    or Path(selected['control_store']).resolve() != Path(control.database).resolve()):
                owner.refuse('Takeover request names another serving instance')
            result = _start(request['instance'], **request['operands'], clock=clock)
        except ContractRefusal as error:
            answer = {'refusal': dict(category=error.category, code=error.code, message=str(error))}
        except Exception as error:
            # Retain the committed takeover receipt. One
            # failed request must not terminate the serving manager.
            import traceback
            traceback.print_exc(file=sys.stderr)
            answer = {'refusal': dict(category='ambiguous', code='operation',
                message=f'Takeover stopped on {type(error).__name__}: {error}; its durable state is retained.')}
        else:
            answer = {'receipt': result}
        owner.owner_phase_start.acknowledge(jobs, request, answer, owner.answer_request, what='Takeover')


def main(argv, *, clock=None, stream=None):
    from tools.job_manager import _utc_clock
    parser = command_errors.ArgumentParser(description=__doc__)
    for name in ('instance', 'job'):
        parser.add_argument('--' + name, required=True)
    command_errors.request_id(parser, dest='operation', required=True)
    args = parser.parse_args(argv)
    args.instance = instance.selector_path(args.instance)
    result = start(args.instance, job_id=args.job, operation_id=args.operation, clock=clock or _utc_clock())
    print(json.dumps(result, sort_keys=True), file=stream or sys.stdout)
    return 0
