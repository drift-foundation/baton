"""Authenticated, replay-safe owner reassignment of one safely settled Job role."""
from tools import command_errors
import argparse
import json
import sys

from baton_v12.contracts import ContractRefusal, digest
from baton_v12.job_manager import JobStore, creation, scheduler, stage_roles, submission
from baton_v12.worker_manager import boundaries
from tools import instance, stage_execution, stopped_settlement
from tools.manual_job import _owner_actor


def reassign(selector_path, *, job_id, role, worker_id, expected_worker_id, operation_id, clock):
    for key, value in dict(job_id=job_id, role=role, worker_id=worker_id,
                           expected_worker_id=expected_worker_id, operation_id=operation_id).items():
        boundaries.identity(value, key)
    selected = instance.read(selector_path)
    instance.verify(selected)
    actor = _owner_actor(selected, selector_path)
    with JobStore.open(selected['job_store'], authority_uuid=selected['authority_uuid'], incarnation='owner-reassign', clock=clock) as jobs:
        operands = dict(operation_id=operation_id, job_id=job_id, role=role, worker_id=worker_id,
                        expected_worker_id=expected_worker_id, actor=actor)
        # Authenticated exact retries return the original decision even when a
        # later assignment/configuration supersedes it. Changed operands refuse.
        from baton_v12.job_manager.store import job_signature
        found, receipt = jobs.replay('role.reassign:' + operation_id,
            job_signature('role.reassign', {key: value for key, value in operands.items() if key != 'operation_id'}), kind='role.reassign')
        if found:
            return receipt
        given = stage_execution.held_configuration(stopped_settlement._document(selected['deployment']))
        if given['authority_uuid'] != selected['authority_uuid']:
            raise ContractRefusal('refused', 'precondition', 'reassignment deployment belongs to another Authority')
        generation = scheduler.active_generation(jobs)
        if generation is None or generation['digest'] != digest(scheduler.own_pool(stage_execution._pool(given, None))):
            raise ContractRefusal('refused', 'precondition', 'configured pool must be activated before reassignment')
        stage = next((s for s in submission.stages_of(jobs, job_id) if s['kind'] == role), None)
        if stage is None:
            raise ContractRefusal('refused', 'precondition', 'unknown Job role')
        if role == 'review' and any(s['kind'] == 'design-review' for s in submission.stages_of(jobs, job_id)):
            from baton_v12.job_manager.episodes import _stored_pair
            selected_stage = _stored_pair(jobs, job_id)['review']['stage_id']
            stage = next(s for s in submission.stages_of(jobs, job_id) if s['stage_id'] == selected_stage)
        binding = next((b for b in given["job_bindings"] if b["job_id"] in (None, job_id)), None)
        if binding is None:
            raise ContractRefusal("refused", "precondition", "reassignment Job has no installed binding")
        if (creation.project_source_of(jobs, job_id) != binding.get("project_source")
                or creation.project_pool_of(jobs, job_id) != binding.get("project_pool", False)):
            raise ContractRefusal("refused", "precondition", "deployment differs from retained project admission")
        compatible = stage_execution.servable_workers(given, binding, stage, submission.job_of(jobs, job_id),
            creation.job_task_of(jobs, job_id), execution_worker=worker_id if binding.get("project_source") else None,
            cap=creation.job_candidate_cap_of(jobs, job_id), record=scheduler.stage_record(jobs, stage),
            records=stage_roles.job_stages(jobs, job_id), outputs=stage_roles.job_outputs(jobs, job_id))
        keeping = {w['worker_id'] for w in compatible}
        excluded = {'worker_ids': [w['worker_id'] for w in given['workers'] if w['worker_id'] not in keeping]}
        return scheduler.reassign(jobs, **operands, excluded=excluded, expected_generation=generation["generation"])


def main(argv, *, clock=None, stream=None):
    from tools.job_manager import _utc_clock
    parser = command_errors.ArgumentParser(description=__doc__)
    for name in ('instance', 'job', 'role', 'worker', 'expected-worker'):
        parser.add_argument('--' + name, required=True)
    command_errors.request_id(parser, dest='operation', required=True)
    args = parser.parse_args(argv)
    receipt = reassign(args.instance, job_id=args.job, role=args.role, worker_id=args.worker,
                       expected_worker_id=args.expected_worker, operation_id=args.operation, clock=clock or _utc_clock())
    print(json.dumps(receipt, sort_keys=True), file=stream or sys.stdout)
    return 0
